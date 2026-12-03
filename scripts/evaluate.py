"""跑评测：hit@k 与 MRR，按问法和难度分组。

W1 用它检验评测集是否合理，W2 用它出四组对比表。

    python scripts/evaluate.py                      # 默认 cfg，k=5
    python scripts/evaluate.py --cfg B -k 10
    python scripts/evaluate.py --out results/grid.csv

判定口径：gold 里任意一个 uid 出现在 top-k 里，该题算命中（多 gold 取最优）。
"""
from __future__ import annotations

import argparse
import csv
import sys
from collections import defaultdict
from pathlib import Path

import psycopg

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from app.core.config import settings  # noqa: E402
from app.rag.embed import embed_texts  # noqa: E402
from csvutil import load_rows  # noqa: E402

SQL = """
SELECT uid
FROM chunks
WHERE cfg = %s AND uid IS NOT NULL
ORDER BY embedding <=> %s::vector
LIMIT %s
"""


def load_testset(path: Path) -> list[dict]:
    rows = [r for r in load_rows(path) if (r.get("question") or "").strip()]
    for r in rows:
        r["gold"] = [g.strip() for g in (r.get("gold_chunk_ids") or "").split("|") if g.strip()]
    return [r for r in rows if r["gold"]]


def run(rows: list[dict], cfg: str, k: int) -> list[dict]:
    # 批量向量化，10 条一批，比逐条快得多
    vecs = embed_texts([r["question"] for r in rows])
    out = []
    with psycopg.connect(settings.pg_dsn) as conn, conn.cursor() as cur:
        for row, vec in zip(rows, vecs):
            cur.execute(SQL, (cfg, str(vec), k))
            got = [x[0] for x in cur.fetchall()]
            hit_rank = next((i + 1 for i, uid in enumerate(got) if uid in row["gold"]), None)
            out.append({
                **row,
                "hit": hit_rank is not None,
                "rank": hit_rank,
                "rr": 1.0 / hit_rank if hit_rank else 0.0,
                "retrieved": got,
            })
    return out


def summarize(results: list[dict], group_key: str | None = None) -> dict[str, tuple[int, float, float]]:
    """返回 {分组: (题数, hit率, MRR)}"""
    buckets: dict[str, list[dict]] = defaultdict(list)
    for r in results:
        key = r.get(group_key, "全部") if group_key else "全部"
        buckets[str(key)].append(r)
    return {
        k: (len(v), sum(x["hit"] for x in v) / len(v), sum(x["rr"] for x in v) / len(v))
        for k, v in buckets.items()
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cfg", default="default")
    ap.add_argument("-k", "--topk", type=int, default=5)
    ap.add_argument("--testset", default="eval/testset.csv")
    ap.add_argument("--out", help="把逐题结果写到 csv")
    args = ap.parse_args()

    rows = load_testset(Path(args.testset))
    if not rows:
        print("评测集为空，或所有行都没有 gold")
        return
    results = run(rows, args.cfg, args.topk)

    n = len(results)
    hit = sum(r["hit"] for r in results) / n
    mrr = sum(r["rr"] for r in results) / n
    print(f"cfg={args.cfg}  k={args.topk}  题数={n}")
    print(f"总体   hit@{args.topk} = {hit:.3f}   MRR = {mrr:.3f}\n")

    for group, title in (("note", "按问法"), ("difficulty", "按难度")):
        # 带噪问的 note 形如「带噪问-错别字」，只取前缀分组
        if group == "note":
            for r in results:
                r["kind"] = r["note"].split("-")[0]
            stat = summarize(results, "kind")
        else:
            stat = summarize(results, group)
        print(title)
        for k in sorted(stat, key=lambda x: -stat[x][1]):
            cnt, h, m = stat[k]
            bar = "█" * round(h * 20)
            print(f"  {k:<8} {cnt:>3} 题  hit={h:.3f}  MRR={m:.3f}  {bar}")
        print()

    miss = [r for r in results if not r["hit"]]
    if miss:
        print(f"未命中 {len(miss)} 题（这些是 W2 要重点看的）")
        for r in miss:
            print(f"  Q{r['qid']:<3} [{r['note']}] {r['question'][:34]}")
            print(f"        gold={r['gold']}  top3={r['retrieved'][:3]}")

    if args.out:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, fieldnames=["qid", "question", "difficulty", "note",
                                              "gold_chunk_ids", "hit", "rank", "rr"])
            w.writeheader()
            for r in results:
                w.writerow({k: r[k] for k in w.fieldnames})
        print(f"\n逐题结果已写入 {out}")


if __name__ == "__main__":
    main()
