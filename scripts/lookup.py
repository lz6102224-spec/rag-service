"""全文关键词定位：在**全部切片**里做字面检索，不走向量。

用途：标 gold 时如果 top-k 里没有能回答问题的片段，用它跳出向量检索的候选池，
按关键词在 711 片里穷举，找到真正的那一片。

    python scripts/lookup.py 二甲双胍 起始剂量          # 同时含这几个词
    python scripts/lookup.py 阿司匹林 哮喘 -n 20        # 最多列 20 条
    python scripts/lookup.py 二甲双胍 --uid             # 只列 uid，方便复制
    python scripts/lookup.py 二甲双胍 --near 2          # 连带显示相邻 2 片

为什么要 `--near`：512 字窗口会把药名和剂量切开。查「二甲双胍」命中 `#0568`，
但「起始剂量 0.5g」在 `#0569`——那片里没有"二甲双胍"四个字，关键词搜不到。
所以命中后要顺带看邻居。

和 search.py 的区别：
  search.py  向量相似度排序，返回「语义最像的」，可能漏掉字面对不上的
  lookup.py  字面穷举，返回「包含这些词的全部」，不看语义，不会漏字面命中
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import psycopg

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.config import settings  # noqa: E402

COUNT_SQL = """
SELECT count(*) FROM chunks
WHERE cfg = %s AND uid IS NOT NULL {where}
"""

SQL = """
SELECT uid, doc_id, chunk_no, content
FROM chunks
WHERE cfg = %s AND uid IS NOT NULL {where}
ORDER BY uid
LIMIT %s
"""


def build_where(words: list[str]) -> tuple[str, list[str]]:
    clauses = []
    params = []
    for w in words:
        clauses.append("content ILIKE %s")
        params.append(f"%{w}%")
    return (" AND " + " AND ".join(clauses) if clauses else ""), params


def snippet(text: str, words: list[str], width: int = 90) -> str:
    """截取第一个关键词附近的一段，把换行压平。"""
    flat = " ".join(text.split())
    low = flat.lower()
    pos = min((low.find(w.lower()) for w in words if low.find(w.lower()) >= 0), default=0)
    start = max(0, pos - width // 2)
    body = flat[start:start + width]
    return ("…" if start > 0 else "") + body + ("…" if start + width < len(flat) else "")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("words", nargs="+", help="关键词，多个表示同时包含")
    ap.add_argument("-n", "--limit", type=int, default=12, help="最多列出几条")
    ap.add_argument("--width", type=int, default=90, help="每条显示多少字")
    ap.add_argument("--cfg", default="default")
    ap.add_argument("--uid", action="store_true", help="只输出 uid 列表")
    ap.add_argument("--near", type=int, default=0,
                    help="连带显示相邻 N 片（应对切片把药名和剂量切开的情况）")
    args = ap.parse_args()

    where, params = build_where(args.words)

    with psycopg.connect(settings.pg_dsn) as conn, conn.cursor() as cur:
        cur.execute(COUNT_SQL.format(where=where), (args.cfg, *params))
        total = cur.fetchone()[0]

        if total == 0:
            print(f"未找到同时包含 {args.words} 的切片。")
            print("建议：减少关键词（先只留药名）、换同义词、或检查是否用了异体字。")
            return

        cur.execute(SQL.format(where=where), (args.cfg, *params, args.limit))
        rows = cur.fetchall()

        # 相邻片：命中的那片只是窗口的一部分，答案常在前后一片
        neighbours: list[tuple] = []
        if args.near > 0:
            seen = {r[0] for r in rows}
            for _uid, doc_id, no, _c in rows:
                cur.execute(
                    "SELECT uid, doc_id, chunk_no, content FROM chunks "
                    "WHERE cfg = %s AND doc_id = %s AND chunk_no BETWEEN %s AND %s "
                    "ORDER BY chunk_no",
                    (args.cfg, doc_id, max(0, no - args.near), no + args.near),
                )
                for n in cur.fetchall():
                    if n[0] not in seen:
                        seen.add(n[0])
                        neighbours.append(n)

    print(f"命中 {total} 片，显示前 {len(rows)} 片（cfg={args.cfg}）")
    print()
    if args.uid:
        for uid, _doc, _no, _c in rows:
            print(uid)
        return

    for uid, doc_id, no, content in rows:
        print(f"{uid}  [{doc_id} #{no:04d}]")
        print(f"  {snippet(content, args.words, args.width)}")
        print()

    if neighbours:
        print(f"--- 相邻 {args.near} 片（不含关键词，但可能是答案所在）---")
        print()
        for uid, doc_id, no, content in sorted(neighbours, key=lambda x: (x[1], x[2])):
            print(f"{uid}  [{doc_id} #{no:04d}]")
            print(f"  {' '.join(content.split())[:args.width]}")
            print()

    if total > len(rows):
        print(f"…还有 {total - len(rows)} 片，用 -n {total} 全部列出")


if __name__ == "__main__":
    main()
