"""LLM 调用：DashScope 的 OpenAI 兼容接口，流式返回。

只做一件事：把 messages 发过去，逐块吐出文本。
重试只在"连接阶段失败"时做——一旦开始吐字就不能重试，否则用户会看到重复内容。
"""
from __future__ import annotations

import json
from collections.abc import Iterator

from app.core.config import settings
from app.core.http import client


def stream_chat(
    messages: list[dict],
    model: str | None = None,
    timeout: float = 60.0,
) -> Iterator[str]:
    """逐块产出文本增量。调用方负责拼装。"""
    payload = {
        "model": model or settings.llm_model,
        "messages": messages,
        "stream": True,
        "temperature": 0.2,  # 医疗问答不需要发散
    }
    with client.stream(
        "POST",
        f"{settings.emb_base_url}/chat/completions",
        headers={
            "Authorization": f"Bearer {settings.emb_api_key}",
            "Content-Type": "application/json",
        },
        json=payload,
        timeout=timeout,
    ) as r:
        r.raise_for_status()
        for line in r.iter_lines():
            if not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if data == "[DONE]":
                break
            try:
                chunk = json.loads(data)
            except json.JSONDecodeError:
                continue
            choices = chunk.get("choices") or []
            if not choices:
                continue
            text = (choices[0].get("delta") or {}).get("content")
            if text:
                yield text


def complete(messages: list[dict], model: str | None = None, timeout: float = 60.0) -> str:
    """非流式调用，压测和离线评测用。"""
    r = client.post(
        f"{settings.emb_base_url}/chat/completions",
        headers={
            "Authorization": f"Bearer {settings.emb_api_key}",
            "Content-Type": "application/json",
        },
        json={"model": model or settings.llm_model, "messages": messages, "temperature": 0.2},
        timeout=timeout,
    )
    r.raise_for_status()
    return r.json()["choices"][0]["message"]["content"]
