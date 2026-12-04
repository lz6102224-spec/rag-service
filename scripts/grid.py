"""四组切片策略对比实验（第 2 周核心交付物）。

    python scripts/grid.py                              # 全部 50 题
    python scripts/grid.py --split holdout              # 只看 holdout 15 题
    python scripts/grid.py --config configs/grid.yaml --out results/grid.csv

三件事必须做对，否则这张表没有说服力：

1. **调参与报数分离。** 固定种子抽 15 条 holdout，不参与任何决策，
   最后只在这 15 条上报告。否则就是"在同一批题上调参又报数"。

2. **C 组和 B 组用同一批切片。** C 只多一步重排。若 C 重新切一遍，
   涨跌就分不清是重排的功劳还是切片的功劳。

3. **延迟用 p95，不用平均值。** 平均值会把慢请求藏起来，
   而用户感受到的永远是慢的那一次。
"""
from __future__ import annotations

import argparse
import csv
import random
import statistics
import sys
import time
from pathlib import Path

import psycopg
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from app.core.config import settings  # noqa: E402
from app.rag.embed import embed_texts  # noqa: E402
from app.rag.rerank import rerank  # noqa: E402
from csvutil import load_rows  # noqa: E402

SQL = """
SELECT uid, content
FROM chunks
WHERE cfg = %s AND uid IS NOT NULL
ORDER BY embedding <=> %s::vector
LIMIT %s
"""

# 基线切片的参数。testset.csv 里的 gold uid 是按这组参数切出来的，
# 换成别的参数（A 组 256、D 组 1024）时，同一个 uid 指向的是完全不同的文字。
BASE_SIZE, BASE_OVERLAP = 512, 64


def span_of_uid(uid: str, size: int = BASE_SIZE, overlap: int = BASE_OVERLAP) -> tuple[str, int, int]:
    """把 gold uid 还原成原文的字符区间。

    切片是固定滑窗：第 i 片覆盖 [i*step, i*step+size)。
    所以 uid 里的编号本身就是偏移量，不用去库里查原文。
    """
    doc, no = uid.rsplit("#", 1)
    step = size - overlap
    start = int(no) * step
    return doc, start, start + size


def uid_at_offset(doc: str, pos: int, size: int, overlap: int) -> str:
    """给定原文位置，返回该位置落在哪一片。"""
    step = size - overlap
    return f"{doc}#{pos // step:04d}"


def map_gold(gold: list[str], size: int, overlap: int, mode: str = "midpoint") -> list[str]:
    """把基线 gold 映射到目标切片粒度下的 gold。

    mode="midpoint"（默认）：用原文区间中点定位，中点落在哪片算哪片。
        好处是每组 gold 数量恒等于原 gold 数量，四组横向可比。

    mode="overlap"：凡是与 gold 区间重叠 ≥100 字的片都算。
        更宽松，用来做稳健性检验——如果两种口径下结论一致，
        说明结论不是判定方式造出来的。
    """
    out: list[str] = []
    for uid in gold:
        doc, start, end = span_of_uid(uid)
        if mode == "midpoint":
            out.append(uid_at_offset(doc, (start + end) // 2, size, overlap))
            continue

        step = size - overlap
        first = max(0, (start - size) // step + 1)
        last = (end - 1) // step
        for i in range(first, last + 1):
            lo, hi = i * step, i * step + size
            if min(hi, end) - max(lo, start) >= 100:
                out.append(f"{doc}#{i:04d}")
    return sorted(set(out))


def load_testset(path: Path) -> list[dict]:
    rows = []
    for r in load_rows(path):
        q = (r.get("question") or "").strip()
        gold = [g.strip() for g in (r.get("gold_chunk_ids") or "").split("|") if g.strip()]
        if q and gold:
            rows.append({"qid": r["qid"], "question": q, "gold": gold,
                         "kind": (r.get("note") or "").split("-")[0].split("｜")[0]})
    return rows


def split_rows(rows: list[dict], size: int, seed: int) -> tuple[list[dict], list[dict]]:
    """固定种子切 holdout，保证每次跑出来是同一批题。"""
    idx = list(range(len(rows)))
    random.Random(seed).shuffle(idx)
    hold = {idx[i] for i in range(min(size, len(idx)))}
    dev = [r for i, r in enumerate(rows) if i not in hold]
    ho = [r for i, r in enumerate(rows) if i in hold]
    return dev, ho


def first_gold_rank(uids: list[str], gold: list[str], k: int) -> int | None:
    """gold 在 top-k 里的最好名次（1 起）；没进前 k 返回 None。"""
    gs = set(gold)
    for i, uid in enumerate(uids[:k], 1):
        if uid in gs:
            return i
    return None


def p95(values: list[float]) -> float:
    if not values:
        return 0.0
    s = sorted(values)
    return s[min(len(s) - 1, int(0.95 * len(s)))]


def run_group(group: dict, rows: list[dict], candidate_k: int, topk: int,
              gold_mode: str = "midpoint") -> dict:
    hits, rrs, lats = [], [], []
    with psycopg.connect(settings.pg_dsn) as conn, conn.cursor() as cur:
        for r in rows:
            t0 = time.perf_counter()

            vec = embed_texts([r["question"]])[0]
            cur.execute(SQL, (group["cfg"], str(vec), candidate_k))
            cand = cur.fetchall()

            if group["rerank"]:
                order = rerank(r["question"], [c[1] for c in cand], top_n=topk)
                uids = [cand[i][0] for i, _s in order]
            else:
                uids = [c[0] for c in cand]

            lats.append((time.perf_counter() - t0) * 1000)

            gold = map_gold(r["gold"], group["size"], group["overlap"], gold_mode)
            rank = first_gold_rank(uids, gold, topk)
            hits.append(1 if rank else 0)
            rrs.append(1.0 / rank if rank else 0.0)

    return {
        "n": len(rows),
        "hit5": statistics.fmean(hits),
        "mrr5": statistics.fmean(rrs),
        "p95_ms": p95(lats),
        "mean_ms": statistics.fmean(lats),
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default="configs/grid.yaml")
    ap.add_argument("--testset", default="eval/testset.csv")
    ap.add_argument("--out", default="results/grid.csv")
    ap.add_argument("--split", choices=["all", "dev", "holdout"], default="all")
    ap.add_argument("--groups", help="只跑指定组，逗号分隔，如 A,C")
    ap.add_argument("--gold-mode", choices=["midpoint", "overlap"], default="midpoint",
                    help="gold 映射口径；overlap 用于稳健性检验")
    ap.add_argument("--check-gold", action="store_true",
                    help="只校验 gold 映射：基线参数下应还原成原 uid")
    args = ap.parse_args()

    conf = yaml.safe_load(Path(args.config).read_text(encoding="utf-8"))
    groups = conf["groups"]
    if args.groups:
        want = {g.strip().upper() for g in args.groups.split(",")}
        groups = [g for g in groups if g["name"] in want]
    candidate_k = conf.get("candidate_k", 20)
    topk = conf.get("topk", 5)
    ho_size = conf["holdout"]["size"]
    ho_seed = conf["holdout"]["seed"]

    rows = load_testset(Path(args.testset))

    if args.check_gold:
        bad = 0
        for r in rows:
            back = map_gold(r["gold"], BASE_SIZE, BASE_OVERLAP)
            if back != r["gold"]:
                bad += 1
                print(f"  Q{r['qid']}: {r['gold']} -> {back}")
        print(f"gold 映射自检：{len(rows)} 题，{bad} 题不一致")
        return

    dev, hold = split_rows(rows, ho_size, ho_seed)
    splits = {"dev": dev, "holdout": hold}
    todo = ["dev", "holdout"] if args.split == "all" else [args.split]

    print(f"题集 {len(rows)} 条：dev {len(dev)} / holdout {len(hold)}（seed={ho_seed}）")
    print(f"口径 hit@{topk} / MRR@{topk}，候选 {candidate_k} 条\n")

    out_rows = []
    for name in todo:
        subset = splits[name]
        print(f"===== {name}（{len(subset)} 题）=====")
        print(f"{'组':<3} {'size':>5} {'ovl':>4} {'重排':<4} {'hit@5':>7} {'MRR@5':>7} "
              f"{'p95':>9} {'mean':>9}")
        for g in groups:
            m = run_group(g, subset, candidate_k, topk, args.gold_mode)
            print(f"{g['name']:<3} {g['size']:>5} {g['overlap']:>4} "
                  f"{'是' if g['rerank'] else '否':<4} "
                  f"{m['hit5']:>7.3f} {m['mrr5']:>7.3f} "
                  f"{m['p95_ms']:>8.0f}ms {m['mean_ms']:>8.0f}ms")
            out_rows.append({
                "split": name, "group": g["name"], "cfg": g["cfg"],
                "size": g["size"], "overlap": g["overlap"],
                "rerank": int(g["rerank"]), "n": m["n"],
                "gold_mode": args.gold_mode,
                "hit@5": f"{m['hit5']:.4f}", "mrr@5": f"{m['mrr5']:.4f}",
                "p95_ms": f"{m['p95_ms']:.0f}", "mean_ms": f"{m['mean_ms']:.0f}",
            })
        print()

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(out_rows[0].keys()))
        w.writeheader()
        w.writerows(out_rows)
    print(f"已写入 {out}")


if __name__ == "__main__":
    main()
