"""把 data/raw 下的文档切片、向量化、写入 pgvector。

用法：
  python scripts/ingest.py --dry-run              # 只切片，不调 API、不写库
  python scripts/ingest.py --size 512 --overlap 64
"""

import argparse
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import psycopg

from app.core.config import settings
from app.rag.chunk import split_text
from app.rag.embed import embed_texts

SUPPORTED = {".txt", ".md"}

INSERT_SQL = """
INSERT INTO chunks (cfg, uid, doc_id, chunk_no, content, embedding, meta)
VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb)
ON CONFLICT (cfg, uid) DO UPDATE
SET content   = EXCLUDED.content,
    embedding = EXCLUDED.embedding,
    meta      = EXCLUDED.meta
"""


def load_files(raw_dir: Path) -> list[Path]:
    if not raw_dir.exists():
        raise SystemExit(f"目录不存在: {raw_dir}")
    files = sorted(
        p for p in raw_dir.rglob("*")
        if p.suffix.lower() in SUPPORTED and not p.name.lower().startswith("readme")
    )
    if not files:
        raise SystemExit(f"{raw_dir} 下没有 .txt / .md 文件")
    return files


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--raw", default="data/raw")
    ap.add_argument("--size", type=int, default=512)
    ap.add_argument("--overlap", type=int, default=64)
    ap.add_argument("--dry-run", action="store_true", help="只切片，不调 API、不写库")
    ap.add_argument("--cfg", default="B", help="实验配置标签，W2 四组实验各用一个，互不覆盖")
    args = ap.parse_args()

    files = load_files(Path(args.raw))
    summary = []

    for path in files:
        doc_id = path.stem
        text = path.read_text(encoding="utf-8", errors="ignore")
        chunks = split_text(text, size=args.size, overlap=args.overlap)
        if not chunks:
            print(f"[跳过] {path.name} 内容为空")
            continue

        summary.append((doc_id, len(chunks), len(text)))

        if args.dry_run:
            print(f"[dry-run] {path.name} -> {len(chunks)} 片，首片 {len(chunks[0].content)} 字")
            print("          " + chunks[0].content[:60].replace("\n", " ") + " ...")
            continue

        vecs = embed_texts([c.content for c in chunks])

        with psycopg.connect(settings.pg_dsn) as conn:
            with conn.cursor() as cur:
                for c, v in zip(chunks, vecs):
                    uid = f"{doc_id}#{c.chunk_no:04d}"
                    meta = {
                        "source": path.as_posix(),
                        "size": args.size,
                        "overlap": args.overlap,
                        "cfg": args.cfg,
                    }
                    cur.execute(
                        INSERT_SQL,
                        (args.cfg, uid, doc_id, c.chunk_no, c.content, str(v),
                         json.dumps(meta, ensure_ascii=False)),
                    )
                # 重新切片后片数变少时，清掉同一 cfg 下残留的旧片
                cur.execute(
                    "DELETE FROM chunks WHERE cfg = %s AND doc_id = %s AND chunk_no >= %s",
                    (args.cfg, doc_id, len(chunks)),
                )
            conn.commit()
        print(f"[入库] {path.name} -> {len(chunks)} 片")

    print("-" * 52)
    for doc_id, n, chars in summary:
        print(f"{doc_id:<30} {n:>4} 片  {chars:>6} 字")
    print(f"合计 {sum(n for _, n, _ in summary)} 片")


if __name__ == "__main__":
    main()
