"""检索预览工具，给标注 gold 用。

单条查询：
    python scripts/search.py "二甲双胍起始剂量"

批量预览整个评测集（标 gold 时最常用）：
    python scripts/search.py --csv eval/testset.csv -k 10 > eval/retrieval_preview.txt

输出里每行开头的 uid 就是 gold 该填的值，直接复制。
"""
from __future__ import annotations

import argparse
import csv
import sys
from pathlib import Path

import psycopg

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from app.core.config import settings  # noqa: E402
from app.rag.embed import embed_texts  # noqa: E402
from csvutil import load_rows  # noqa: E402

SQL = """
SELECT uid, 1 - (embedding <=> %s::vector) AS score, content
FROM chunks
WHERE cfg = %s AND uid IS NOT NULL
ORDER BY embedding <=> %s::vector
LIMIT %s
"""


def search(question: str, topk: int, cfg: str) -> list[tuple[str, float, str]]:
    vec = str(embed_texts([question])[0])
    with psycopg.connect(settings.pg_dsn) as conn, conn.cursor() as cur:
        cur.execute(SQL, (vec, cfg, vec, topk))
        return cur.fetchall()


def show(question: str, rows: list[tuple[str, float, str]], width: int) -> None:
    print(f"\n{'=' * 70}\n【{question}】")
    if not rows:
        print("  （无结果，检查库里是否有数据）")
        return
    for uid, score, content in rows:
        body = " ".join(content.split())[:width]
        print(f"  {score:.4f}  {uid:<24} {body}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("question", nargs="?", help="单条查询")
    ap.add_argument("--csv", help="批量：对 testset.csv 每行查询")
    ap.add_argument("-k", "--topk", type=int, default=10)
    ap.add_argument("--cfg", default="default")
    ap.add_argument("--width", type=int, default=180, help="每片显示多少字")
    args = ap.parse_args()

    if args.csv:
        path = Path(args.csv)
        for row in load_rows(path):
            q = (row.get("question") or "").strip()
            if not q:
                continue
            print(f"\n[Q{row.get('qid', '?')}] difficulty={row.get('difficulty', '')} "
                  f"当前gold={row.get('gold_chunk_ids', '') or '(空)'}")
            show(q, search(q, args.topk, args.cfg), args.width)
        return

    if not args.question:
        ap.error("要么给一个问题，要么用 --csv")
    show(args.question, search(args.question, args.topk, args.cfg), args.width)


if __name__ == "__main__":
    main()
