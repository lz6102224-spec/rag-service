"""导出 gold 复核表：每题列出问题、gold、以及 gold 那几片的原文。

复核时只需要回答一个问题：这段原文，能不能回答这个问题？

    python scripts/review_gold.py                    # 输出 eval/gold_review.md
    python scripts/review_gold.py --only-suspect     # 只列检索没命中的

标记说明：
  [首位命中]  gold 排在检索第 1 名，基本可信
  [第N名命中] gold 排在第 N 名，值得看一眼
  [未命中]    top-5 里没有 gold，重点复核
"""
from __future__ import annotations

import argparse
import csv
import sys
from pathlib import Path

import psycopg

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.config import settings  # noqa: E402
from app.rag.embed import embed_texts  # noqa: E402

RANK_SQL = """
SELECT uid FROM chunks
WHERE cfg = %s AND uid IS NOT NULL
ORDER BY embedding <=> %s::vector
LIMIT %s
"""
TEXT_SQL = "SELECT content FROM chunks WHERE cfg = %s AND uid = %s"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cfg", default="default")
    ap.add_argument("-k", "--topk", type=int, default=5)
    ap.add_argument("--testset", default="eval/testset.csv")
    ap.add_argument("--out", default="eval/gold_review.md")
    ap.add_argument("--only-suspect", action="store_true")
    ap.add_argument("--chars", type=int, default=260, help="原文显示字数")
    args = ap.parse_args()

    with Path(args.testset).open(encoding="utf-8-sig") as f:
        rows = [r for r in csv.DictReader(f) if (r.get("question") or "").strip()]

    vecs = embed_texts([r["question"] for r in rows])
    items = []
    with psycopg.connect(settings.pg_dsn) as conn, conn.cursor() as cur:
        for row, vec in zip(rows, vecs):
            gold = [g.strip() for g in (row.get("gold_chunk_ids") or "").split("|") if g.strip()]
            cur.execute(RANK_SQL, (args.cfg, str(vec), args.topk))
            got = [x[0] for x in cur.fetchall()]
            rank = next((i + 1 for i, uid in enumerate(got) if uid in gold), None)
            if args.only_suspect and rank == 1:
                continue
            texts = []
            for uid in gold:
                cur.execute(TEXT_SQL, (args.cfg, uid))
                r = cur.fetchone()
                texts.append((uid, r[0] if r else "（库中不存在）"))
            items.append({"row": row, "gold": gold, "rank": rank, "got": got, "texts": texts})

    lines = ["# gold 复核表", "",
             f"cfg={args.cfg}  k={args.topk}  共 {len(items)} 题", "",
             "复核标准只有一条：**这段原文能不能回答这个问题**。",
             "能答 → 保留；不能答 → 换成真能答的那片；教材没覆盖 → 删题或降级。", ""]

    for it in items:
        row = it["row"]
        if it["rank"] == 1:
            tag = "首位命中"
        elif it["rank"]:
            tag = f"第{it['rank']}名命中"
        else:
            tag = "未命中"
        lines.append("---")
        lines.append("")
        lines.append(f"## Q{row['qid']}  [{tag}]  {row['difficulty']}  {row['note']}")
        lines.append("")
        lines.append(f"**问题**：{row['question']}")
        lines.append("")
        for uid, text in it["texts"]:
            body = " ".join(text.split())[: args.chars]
            lines.append(f"**gold** `{uid}`")
            lines.append("")
            lines.append(f"> {body}")
            lines.append("")
        lines.append(f"检索 top{args.topk}：{', '.join(it['got'])}")
        lines.append("")

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines), encoding="utf-8")
    suspect = sum(1 for i in items if i["rank"] != 1)
    print(f"已写入 {out}：{len(items)} 题，其中 {suspect} 题需要重点看")


if __name__ == "__main__":
    main()
