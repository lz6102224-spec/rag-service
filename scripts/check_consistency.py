"""算一致性：把你填好的盲测卷和 testset.csv 对比，输出一致率和分歧清单。

    python scripts/check_consistency.py
    python scripts/check_consistency.py --md eval/consistency_check.md

盲测卷里每题写 `**我的标注**：pharmacotherapy#0569`（多个用 | 分隔），
脚本按「有交集即算一致」的宽松口径统计，同时给出严格口径。

分歧题会把两边原文都打出来——**判断谁对才是这步的重点**，
一致率只是副产品。
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

import psycopg

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from app.core.config import settings  # noqa: E402
from csvutil import load_rows  # noqa: E402

RE_QID = re.compile(r"^## Q(\d+)", re.M)
RE_MARK = re.compile(r"\*\*我的标注\*\*[:：]\s*(.*)")
RE_UID = re.compile(r"pharmacotherapy#\d+")


def parse(md_path: Path) -> dict[str, list[str]]:
    text = md_path.read_text(encoding="utf-8")
    blocks = re.split(r"\n(?=## Q)", text)
    out: dict[str, list[str]] = {}
    for b in blocks:
        m = RE_QID.search(b)
        if not m:
            continue
        mark = RE_MARK.search(b)
        uids = RE_UID.findall(mark.group(1)) if mark else []
        out[m.group(1)] = uids
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--md", default="eval/consistency_check.md")
    ap.add_argument("--testset", default="eval/testset.csv")
    args = ap.parse_args()

    mine = parse(Path(args.md))
    testset = load_rows(args.testset)
    gold = {r["qid"]: [g.strip() for g in r["gold_chunk_ids"].split("|") if g.strip()]
            for r in testset}
    question = {r["qid"]: r["question"] for r in testset}

    empty = [q for q, u in mine.items() if not u]
    if empty:
        print(f"⚠️ 还有 {len(empty)} 题没填：{', '.join('Q' + q for q in empty)}")
        print("   填完再跑一次。\n")

    rows = [(q, mine[q], gold.get(q, [])) for q in mine if mine[q]]
    if not rows:
        print("没有可统计的标注。")
        return

    loose = sum(1 for _q, u, g in rows if set(u) & set(g))
    strict = sum(1 for _q, u, g in rows if set(u) == set(g))
    n = len(rows)

    print(f"题数 {n}（未填 {len(empty)}）")
    print(f"宽松一致（有交集）{loose}/{n} = {loose / n:.2f}")
    print(f"严格一致（完全相同）{strict}/{n} = {strict / n:.2f}")
    print(f"合格线 0.9 → {'通过' if loose / n >= 0.9 else '未通过'}\n")

    diff = [(q, u, g) for q, u, g in rows if not (set(u) & set(g))]
    if not diff:
        print("没有分歧。")
        return

    print(f"分歧 {len(diff)} 题，逐条判断「谁对」：\n")
    with psycopg.connect(settings.pg_dsn) as conn, conn.cursor() as cur:
        for q, u, g in diff:
            print(f"--- Q{q}  {question.get(q, '')} ---")
            for label, uids in (("你标的", u), ("原 gold", g)):
                for uid in uids:
                    cur.execute("SELECT content FROM chunks WHERE cfg='B' AND uid=%s", (uid,))
                    r = cur.fetchone()
                    body = " ".join(r[0].split())[:150] if r else "（库里不存在）"
                    print(f"  {label} {uid}: {body}")
            print()


if __name__ == "__main__":
    main()
