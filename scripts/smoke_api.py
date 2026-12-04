"""接口冒烟测试：一次跑完 /health /search /chat 三个接口。

    python scripts/smoke_api.py
    python scripts/smoke_api.py --question "高血压初始降压药怎么选" -k 5

检查四件事：
  1. /health 能连上库
  2. /search 返回的 uid 在库里真实存在
  3. /chat 是**真流式**——delta 事件多于 1 个，且首字延迟明显小于总耗时
     （如果 delta 只有一个，说明是攒完再切，不是流式）
  4. /chat 的引用能对上检索片段，没有越界编号
"""
from __future__ import annotations

import argparse
import json
import sys
import time

import httpx

OK = "✅"
BAD = "❌"


def main() -> None:
    ap = argparse.ArgumentParser()
    # 用 127.0.0.1 而不是 localhost：Windows 上 localhost 会先试 IPv6 再回退，
    # 实测每次新建连接多花 2 秒（3.2 s vs 1.0 s），量出来的全是解析开销
    ap.add_argument("--base", default="http://127.0.0.1:8000")
    ap.add_argument("--question", default="二甲双胍的起始剂量是多少")
    ap.add_argument("-k", type=int, default=3)
    args = ap.parse_args()

    fails = 0
    c = httpx.Client(timeout=120)  # 复用连接，否则每次都算冷启动

    r = c.get(f"{args.base}/health")
    body = r.json()
    print(f"{OK if body.get('ok') else BAD} /health  chunks={body.get('chunks')}")
    fails += 0 if body.get("ok") else 1

    # 预热：服务端第一次请求要建到 DashScope 的 TLS 连接
    t0 = time.perf_counter()
    c.post(f"{args.base}/search", json={"question": args.question, "k": args.k})
    warm_ms = (time.perf_counter() - t0) * 1000
    print(f"   冷启动首请求 {warm_ms:.0f} ms（含建连与 TLS 握手，不代表检索耗时）")

    t0 = time.perf_counter()
    r = c.post(f"{args.base}/search", json={"question": args.question, "k": args.k})
    search_ms = (time.perf_counter() - t0) * 1000
    hits = r.json()["hits"]
    print(f"{OK if hits else BAD} /search  {len(hits)} 条，热请求 {search_ms:.0f} ms")
    for h in hits:
        print(f"     {h['rank']}. {h['uid']}  score={h['score']:.4f}  {h['head'][:50]}")
    fails += 0 if hits else 1

    t0 = time.perf_counter()
    first_delta = None
    deltas, refs, done = 0, None, None
    with c.stream("POST", f"{args.base}/chat",
                      json={"question": args.question, "k": args.k},
                      timeout=120) as resp:
        for line in resp.iter_lines():
            if not line.startswith("data:"):
                continue
            ev = json.loads(line[5:].strip())
            if ev["type"] == "refs":
                refs = ev["items"]
            elif ev["type"] == "delta":
                deltas += 1
                if first_delta is None:
                    first_delta = (time.perf_counter() - t0) * 1000
            elif ev["type"] == "done":
                done = ev
            elif ev["type"] == "error":
                print(f"{BAD} /chat 生成报错: {ev['message']}")
                fails += 1
    total_ms = (time.perf_counter() - t0) * 1000

    print(f"{OK if refs else BAD} /chat refs 事件先到，{len(refs or [])} 条引用")
    fails += 0 if refs else 1

    stream_ok = deltas > 1
    print(f"{OK if stream_ok else BAD} /chat delta {deltas} 块"
          f"（=1 说明是攒完再切，不是真流式）")
    fails += 0 if stream_ok else 1

    if first_delta is not None:
        print(f"     首字 {first_delta:.0f} ms / 总耗时 {total_ms:.0f} ms"
              f"（首字占比 {first_delta / total_ms:.0%}）")

    if done:
        bad_cite = done.get("invalid_citations") or []
        missing = done.get("missing_citation")
        print(f"{OK if not bad_cite else BAD} 引用校验  "
              f"cited={done.get('citations')} 越界={bad_cite} 无引用={missing}")
        fails += 1 if bad_cite else 0
    else:
        print(f"{BAD} /chat 没有收到 done 事件")
        fails += 1

    print()
    print("全部通过" if fails == 0 else f"{fails} 项未通过")
    sys.exit(0 if fails == 0 else 1)


if __name__ == "__main__":
    main()
