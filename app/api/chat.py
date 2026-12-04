"""POST /chat —— 检索 + 生成，SSE 流式返回。

事件顺序（每行一个 `data: {...}`）：
  1. refs  —— 先把检索到的片段编号发出去，前端能立刻显示引用列表
  2. delta —— 正文逐块吐字
  3. done  —— 引用校验结果（哪些编号有效、有没有越界、有没有一个引用都没写）

为什么要先发 refs：首字延迟是体感的关键。检索完就发引用，
用户 0.3 秒内就能看到"找到了这几段"，而不是盯着空白等第一个字。
"""
from __future__ import annotations

import asyncio
import json
import threading
import time

from fastapi import APIRouter
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.core import cite
from app.core.llm import stream_chat
from app.rag.prompt import build_messages
from app.rag.retrieve import retrieve

router = APIRouter(tags=["chat"])


class ChatRequest(BaseModel):
    question: str = Field(min_length=1, max_length=500)
    k: int = Field(default=5, ge=1, le=10)
    cfg: str = "B"
    rerank: bool = False


def _sse(obj: dict) -> str:
    return f"data: {json.dumps(obj, ensure_ascii=False)}\n\n"


@router.post("/chat")
async def chat(req: ChatRequest):
    t0 = time.perf_counter()

    # 检索是同步的（psycopg + httpx），扔到线程池，别阻塞事件循环
    hits = await asyncio.to_thread(
        retrieve, req.question, req.k, req.cfg, req.rerank
    )
    messages = build_messages(req.question, hits)

    async def gen():
        yield _sse({
            "type": "refs",
            "items": [
                {"n": i, "uid": h.uid, "score": round(h.score, 4), "head": h.head(120)}
                for i, h in enumerate(hits, 1)
            ],
        })

        if not hits:
            yield _sse({"type": "delta", "text": "没有检索到相关片段。"})
            yield _sse({"type": "done", "citations": [], "invalid_citations": [],
                        "missing_citation": True, "elapsed_ms": 0})
            return

        # 同步生成器跑在线程里，用队列回传，才能真正边生成边发
        loop = asyncio.get_running_loop()
        q: asyncio.Queue = asyncio.Queue()
        stop = threading.Event()

        def worker() -> None:
            try:
                for tok in stream_chat(messages):
                    if stop.is_set():
                        break
                    loop.call_soon_threadsafe(q.put_nowait, ("tok", tok))
                loop.call_soon_threadsafe(q.put_nowait, ("end", None))
            except Exception as e:  # noqa: BLE001
                loop.call_soon_threadsafe(q.put_nowait, ("err", f"{type(e).__name__}: {e}"))

        threading.Thread(target=worker, daemon=True).start()

        parts: list[str] = []
        try:
            while True:
                kind, payload = await q.get()
                if kind == "tok":
                    parts.append(payload)
                    yield _sse({"type": "delta", "text": payload})
                elif kind == "end":
                    break
                else:
                    yield _sse({"type": "error", "message": payload})
                    break
        finally:
            # 客户端断开时（GeneratorExit）通知线程别再拉了，
            # 否则还在为没人看的 token 付钱
            stop.set()

        answer = "".join(parts)
        check = cite.validate(answer, hits)
        yield _sse({
            "type": "done",
            "citations": check["cited"],
            "invalid_citations": check["invalid"],
            "missing_citation": check["missing"],
            "elapsed_ms": round((time.perf_counter() - t0) * 1000),
        })

    return StreamingResponse(
        gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
