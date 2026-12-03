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
import sys
from pathlib import Path

import psycopg

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from csvutil import load_rows  # noqa: E402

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
    ap.add_argument("--out", help="输出路径，默认 gold_review.md；抽样时默认 consistency_check.md")
    ap.add_argument("--only-suspect", action="store_true",
                    help="只列 gold 没排第一的（复核用，不要用于一致性检验）")
    ap.add_argument("--sample", type=int, help="随机抽 N 题（一致性检验用）")
    ap.add_argument("--seed", type=int, default=42, help="随机种子，保证可复现")
    ap.add_argument("--chars", type=int, default=260, help="原文显示字数")
    args = ap.parse_args()
    if not args.out:
        args.out = "eval/consistency_check.md" if args.sample else "eval/gold_review.md"

    rows = [r for r in load_rows(args.testset) if (r.get("question") or "").strip()]

    if args.sample:
        import random
        random.seed(args.seed)
        rows = random.sample(rows, min(args.sample, len(rows)))
        rows.sort(key=lambda r: int(r["qid"]))

    # 随机抽样时进入盲测：不显示 gold、不显示排名，只给 top-k 原文，
    # 否则测出来的不是「标注是否自洽」，而是「你记不记得昨天的答案」。
    blind = bool(args.sample)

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
            if blind:
                # 盲测：只给 top-k 原文，不透露哪个是 gold
                for uid in got:
                    cur.execute(TEXT_SQL, (args.cfg, uid))
                    r = cur.fetchone()
                    texts.append((uid, r[0] if r else "（库中不存在）"))
            else:
                for uid in gold:
                    cur.execute(TEXT_SQL, (args.cfg, uid))
                    r = cur.fetchone()
                    texts.append((uid, r[0] if r else "（库中不存在）"))
            items.append({"row": row, "gold": gold, "rank": rank, "got": got, "texts": texts})

    if blind:
        lines = ["# 一致性检验（盲测）", "",
                 f"随机抽 {len(items)} 题（seed={args.seed}），**不显示原 gold，也不显示排名**", "",
                 "做法：每题判断「哪片原文能回答这个问题」，把 uid 写进下面的空行。",
                 "全部标完后，再和 `eval/testset.csv` 对比，算出 `一致率 = 一致题数 / 总题数`。", "",
                 "**候选原文只是线索，不是候选池边界。** 如果这 5 片都不像能答，不要硬挑一片，",
                 "去全文找：`python scripts/lookup.py 关键词`（字面穷举，不走向量）。", "",
                 "合格线：≥ 0.9。低于 0.8 说明标注标准本身不稳，回去改第 1 节的边界约定。", ""]
        for it in items:
            row = it["row"]
            lines.append("---")
            lines.append("")
            lines.append(f"## Q{row['qid']}  {row['difficulty']}  {row['note']}")
            lines.append("")
            lines.append(f"**问题**：{row['question']}")
            lines.append("")
            lines.append("**候选原文**：")
            lines.append("")
            for uid, text in it["texts"]:
                body = " ".join(text.split())[: args.chars]
                lines.append(f"- `{uid}` — {body}")
                lines.append("")
            lines.append("**我的标注**：______")
            lines.append("")
    else:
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
    if blind:
        print(f"已写入 {out}：盲测 {len(items)} 题（不含 gold 与排名）")
    else:
        suspect = sum(1 for i in items if i["rank"] != 1)
        print(f"已写入 {out}：{len(items)} 题，其中 {suspect} 题需要重点看")


if __name__ == "__main__":
    main()
