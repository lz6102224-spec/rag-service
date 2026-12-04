"""条件重排：只在向量检索没把握时才重排。

为什么做这个实验：
  主表里 C 组（全量重排）相对 B 组净收益接近零，但逐题看是
  「10 题变好、15 题变差」——重排救回了错别字和跨章节的难例，
  却把原本排第一的简单题挤下去了。

  于是问题变成：能不能只对没把握的查询重排？
  判据用向量 top-1 的余弦相似度——分低说明召回本身不确定，
  这时重排的边际收益最大；分高说明向量已经很确定，重排只会添乱。

  **阈值只在 dev 上选，报数只在 holdout 上报。**
  在同一批题上选阈值又报成绩，等于自己给自己发合格证。

    python scripts/conditional_rerank.py
"""
from __future__ import annotations

import csv
import statistics
import sys
from pathlib import Path

import psycopg

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from app.core.config import settings  # noqa: E402
from app.rag.embed import embed_texts  # noqa: E402
from app.rag.rerank import rerank  # noqa: E402
from grid import first_gold_rank, load_testset, map_gold, split_rows  # noqa: E402

SQL = """
SELECT uid, content, 1 - (embedding <=> %s::vector) AS score
FROM chunks
WHERE cfg = %s AND uid IS NOT NULL
ORDER BY embedding <=> %s::vector
LIMIT 20
"""

THRESHOLDS = [0.0, 0.45, 0.50, 0.55, 0.60, 0.65, 0.70, 0.75, 1.0]
TOPK = 5


def probe(rows: list[dict]) -> list[dict]:
    """每题只算一次：向量 top-20、重排后顺序、gold。"""
    out = []
    with psycopg.connect(settings.pg_dsn) as conn, conn.cursor() as cur:
        for r in rows:
            vec = str(embed_texts([r["question"]])[0])
            cur.execute(SQL, (vec, "B", vec))
            cand = cur.fetchall()
            base = [c[0] for c in cand]
            top1 = cand[0][2] if cand else 0.0

            order = rerank(r["question"], [c[1] for c in cand], top_n=TOPK)
            rr = [cand[i][0] for i, _s in order]

            out.append({"base": base, "rr": rr, "top1": top1,
                        "gold": map_gold(r["gold"], 512, 64, "overlap")})
    return out


def score(items: list[dict], threshold: float) -> tuple[float, float]:
    hits, rrs = [], []
    for it in items:
        uids = it["rr"] if it["top1"] < threshold else it["base"]
        rank = first_gold_rank(uids, it["gold"], TOPK)
        hits.append(1 if rank else 0)
        rrs.append(1.0 / rank if rank else 0.0)
    return statistics.fmean(hits), statistics.fmean(rrs)


def main() -> None:
    rows = load_testset(Path("eval/testset.csv"))
    dev, hold = split_rows(rows, 15, 2026)

    print(f"dev {len(dev)} 题 / holdout {len(hold)} 题，候选 20，top{TOPK}\n")
    print("在 dev 上扫阈值（重排触发条件：向量 top-1 相似度 < 阈值）")
    print(f"{'阈值':>6} {'hit@5':>7} {'MRR@5':>7} {'重排比例':>9}")

    dev_items = probe(dev)
    best_t, best_mrr = None, -1.0
    sweep = []
    for t in THRESHOLDS:
        h, m = score(dev_items, t)
        ratio = sum(1 for it in dev_items if it["top1"] < t) / len(dev_items)
        tag = "  ← 永不重排" if t == 0.0 else ("  ← 全量重排" if t == 1.0 else "")
        print(f"{t:>6.2f} {h:>7.3f} {m:>7.3f} {ratio:>8.0%}{tag}")
        sweep.append({"split": "dev", "threshold": f"{t:.2f}",
                      "hit@5": f"{h:.4f}", "mrr@5": f"{m:.4f}",
                      "rerank_ratio": f"{ratio:.2f}"})
        if t not in (0.0, 1.0) and m > best_mrr:
            best_t, best_mrr = t, m

    print(f"\n按 dev 的 MRR 选出阈值 = {best_t:.2f}，现在到 holdout 上报数（不回头再调）\n")

    hold_items = probe(hold)
    print(f"{'策略':<14} {'hit@5':>7} {'MRR@5':>7}")
    report = []
    for name, t in (("永不重排", 0.0), (f"条件重排<{best_t:.2f}", best_t), ("全量重排", 1.0)):
        h, m = score(hold_items, t)
        print(f"{name:<14} {h:>7.3f} {m:>7.3f}")
        report.append({"split": "holdout", "strategy": name, "threshold": f"{t:.2f}",
                       "hit@5": f"{h:.4f}", "mrr@5": f"{m:.4f}",
                       "rerank_ratio": f"{sum(1 for i in hold_items if i['top1'] < t)/len(hold_items):.2f}"})

    out = Path("results/conditional_rerank.csv")
    with out.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["split", "strategy", "threshold", "hit@5",
                                          "mrr@5", "rerank_ratio"])
        w.writeheader()
        for row in sweep:
            row.setdefault("strategy", "扫阈值")
            w.writerow(row)
        w.writerows(report)
    print(f"\n已写入 {out}")


if __name__ == "__main__":
    main()
