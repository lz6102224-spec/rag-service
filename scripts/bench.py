"""压测：并发打 /chat，看首字延迟和总耗时的 p50 / p95。

    python scripts/bench.py --n 20 --concurrency 1
    python scripts/bench.py --n 20 --concurrency 5

为什么报 p95 不报平均：平均值会把慢请求藏起来，而用户感受到的永远是慢的那一次。

为什么同时记首字延迟：流式接口的体感由首字决定。
总耗时 1.2 s 但首字 0.4 s，用户觉得"挺快"；总耗时 1.2 s 但首字 1.1 s，用户觉得"卡住了"。
"""
from __future__ import annotations

import argparse
import json
import statistics
import time
from concurrent.futures import ThreadPoolExecutor

import httpx


def pct(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    s = sorted(values)
    return s[min(len(s) - 1, int(p * len(s)))]


def one(client: httpx.Client, base: str, question: str, k: int) -> dict:
    t0 = time.perf_counter()
    first = None
    deltas = 0
    bad_cite = 0
    with client.stream(
        "POST", f"{base}/chat", json={"question": question, "k": k}
    ) as r:
        for line in r.iter_lines():
            if not line.startswith("data:"):
                continue
            ev = json.loads(line[5:].strip())
            if ev["type"] == "delta":
                deltas += 1
                if first is None:
                    first = (time.perf_counter() - t0) * 1000
            elif ev["type"] == "done":
                bad_cite = len(ev.get("invalid_citations") or [])
    return {
        "ttft": first if first is not None else -1,
        "total": (time.perf_counter() - t0) * 1000,
        "deltas": deltas,
        "bad_cite": bad_cite,
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8000")
    ap.add_argument("--n", type=int, default=20)
    ap.add_argument("--concurrency", type=int, default=1)
    ap.add_argument("--question", default="二甲双胍的起始剂量是多少")
    ap.add_argument("-k", type=int, default=3)
    args = ap.parse_args()

    # 共享连接池。每请求新建连接在本机要 ~1 s（Windows 上 TCP 建连 + uvicorn 接入），
    # 不共用会把建连时间算进检索耗时，量出来的数没有意义。
    client = httpx.Client(timeout=180, limits=httpx.Limits(max_connections=args.concurrency + 2))

    # 预热一次，把 TLS 握手排除在统计之外
    one(client, args.base, args.question, args.k)

    t0 = time.perf_counter()
    with ThreadPoolExecutor(max_workers=args.concurrency) as pool:
        results = list(pool.map(
            lambda _: one(client, args.base, args.question, args.k), range(args.n)
        ))
    wall = time.perf_counter() - t0
    client.close()

    ttft = [r["ttft"] for r in results if r["ttft"] > 0]
    total = [r["total"] for r in results]
    ok = sum(1 for r in results if r["deltas"] > 1)
    bad = sum(r["bad_cite"] for r in results)

    print(f"n={args.n} 并发={args.concurrency} 墙钟={wall:.1f}s "
          f"QPS={args.n / wall:.2f}")
    print(f"  首字延迟  p50 {pct(ttft, .50):.0f}ms  p95 {pct(ttft, .95):.0f}ms  "
          f"max {max(ttft):.0f}ms")
    print(f"  总耗时    p50 {pct(total, .50):.0f}ms  p95 {pct(total, .95):.0f}ms  "
          f"max {max(total):.0f}ms  mean {statistics.fmean(total):.0f}ms")
    print(f"  流式正常  {ok}/{args.n}    越界引用 {bad} 处")


if __name__ == "__main__":
    main()
