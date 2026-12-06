"""命令行问一句，看流式回答 —— /chat 接口的终端客户端。

为什么不直接用 curl：Windows 的 curl.exe 是原生程序，Git Bash 把命令行参数
交给它时会按系统代码页（cp936/GBK）转码，中文字符串到服务端就不是合法
UTF-8 了，Starlette 解析 JSON 失败 → 400 "There was an error parsing the body"。
Python 源码本身是 UTF-8，httpx 的 json= 参数也按 UTF-8 编码，绕开了这层转换。

用法：
    python scripts/ask.py "二甲双胍的起始剂量是多少"
    python scripts/ask.py "二甲双胍的起始剂量是多少" -k 5
    python scripts/ask.py "..." --no-stream     # 不要打字机效果，等全文
    python scripts/ask.py "..." --quiet-refs    # 不打印检索到的片段
"""
from __future__ import annotations

import argparse
import json
import sys
import time

import httpx

DEFAULT_URL = "http://127.0.0.1:8000"


def _safe_stdout() -> None:
    """GBK 终端遇到生僻字（康熙部首、①②等）会抛 UnicodeEncodeError，降级成 ? 别崩。"""
    for stream in (sys.stdout,):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(errors="replace")
            except Exception:
                pass


def ask(question: str, url: str, k: int, cfg: str, stream: bool,
        show_refs: bool, rerank: bool) -> int:
    payload = {"question": question, "k": k, "cfg": cfg, "rerank": rerank}
    t0 = time.perf_counter()
    first_token_at: float | None = None
    done: dict | None = None
    printed_any = False

    try:
        with httpx.stream("POST", f"{url}/chat", json=payload, timeout=120.0) as r:
            if r.status_code != 200:
                r.read()
                print(f"[错误] HTTP {r.status_code}: {r.text}", file=sys.stderr)
                return 1

            for line in r.iter_lines():
                if not line or not line.startswith("data:"):
                    continue
                evt = json.loads(line[5:].strip())
                kind = evt.get("type")

                if kind == "refs":
                    items = evt.get("items") or []
                    if show_refs:
                        print(f"[检索] {len(items)} 片，{_ms(t0)}")
                        for it in items:
                            head = (it.get("head") or "").replace("\n", " ")
                            print(f"  [{it['n']}] {it['uid']:<26} {it['score']:.3f}  {head}")
                        print()
                    if stream:
                        print("[回答] ", end="", flush=True)

                elif kind == "delta":
                    text = evt.get("text") or ""
                    if not text:
                        continue
                    if first_token_at is None:
                        first_token_at = time.perf_counter()
                    if stream:
                        sys.stdout.write(text)
                        sys.stdout.flush()
                    else:
                        sys.stdout.write(text)
                    printed_any = True

                elif kind == "done":
                    done = evt

    except httpx.ConnectError:
        print(f"[错误] 连不上 {url} —— 服务起了吗？"
              f"\n      另开终端跑：uvicorn app.main:app --reload --port 8000",
              file=sys.stderr)
        return 2
    except httpx.ReadTimeout:
        print("\n[错误] 读超时（120s），模型侧可能卡住了", file=sys.stderr)
        return 3

    if not printed_any:
        print("\n[错误] 一个 delta 都没收到，检查服务日志", file=sys.stderr)
        return 4

    print()  # 流式输出后补个换行
    total_ms = (time.perf_counter() - t0) * 1000
    ttft = (first_token_at - t0) * 1000 if first_token_at else float("nan")

    print()
    print(f"[首字] {ttft:.0f} ms   [总耗时] {total_ms:.0f} ms")

    if done:
        cites = done.get("citations") or []
        invalid = done.get("invalid_citations") or []
        missing = done.get("missing_citation")

        if missing:
            print("[引用] ✗ 回答里一个引用都没写（missing_citation）")
        elif invalid:
            print(f"[引用] ✗ 越界编号 {invalid}（只给了 {k} 片）")
        elif cites:
            print(f"[引用] ✓ {len(cites)} 处，全部有效：{', '.join(cites)}")
        else:
            print("[引用] ✗ 没有引用")
    return 0


def _ms(t0: float) -> str:
    return f"{(time.perf_counter() - t0) * 1000:.0f} ms"


def main() -> int:
    _safe_stdout()
    ap = argparse.ArgumentParser(description="向 /chat 问一句话，流式打印回答")
    ap.add_argument("question", help="问题原文")
    ap.add_argument("-k", "--topk", type=int, default=3, help="检索几片（默认 3）")
    ap.add_argument("--cfg", default="B", help="切片配置 A/B/D（默认 B）")
    ap.add_argument("--url", default=DEFAULT_URL, help=f"服务地址（默认 {DEFAULT_URL}）")
    ap.add_argument("--no-stream", action="store_true", help="关掉打字机，等全文一次打印")
    ap.add_argument("--quiet-refs", action="store_true", help="不打印检索片段")
    ap.add_argument("--rerank", action="store_true", help="检索后加重排（更慢）")
    args = ap.parse_args()

    return ask(
        question=args.question,
        url=args.url.rstrip("/"),
        k=args.topk,
        cfg=args.cfg,
        stream=not args.no_stream,
        show_refs=not args.quiet_refs,
        rerank=args.rerank,
    )


if __name__ == "__main__":
    sys.exit(main())
