"""冒烟测试：一次验四件事——Key 有效 / 维度对 / 能写入 / 能检索回来。

运行：python scripts/smoke.py
"""

import os
import sys

# 让 `python scripts/smoke.py` 也能 import 到项目根目录下的 app 包
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import httpx
import psycopg

from app.core.config import settings

# 1) 调一次 embedding
r = httpx.post(
    f"{settings.emb_base_url}/embeddings",
    headers={"Authorization": f"Bearer {settings.emb_api_key}"},
    json={"model": settings.emb_model, "input": ["二甲双胍的起始剂量"]},
    timeout=30,
)
r.raise_for_status()
vec = r.json()["data"][0]["embedding"]
assert len(vec) == settings.emb_dim, f"维度不符: {len(vec)} != {settings.emb_dim}"
print("embedding ok, dim =", len(vec))

# 2) 写入一条（先清掉上次的 smoke 行，保证可重复运行）
with psycopg.connect(settings.pg_dsn) as conn:
    with conn.cursor() as cur:
        cur.execute("DELETE FROM chunks WHERE doc_id = %s", ("smoke",))
        cur.execute(
            "INSERT INTO chunks (doc_id, chunk_no, content, embedding) VALUES (%s,%s,%s,%s)",
            ("smoke", 0, "二甲双胍起始剂量为每次 0.5g，每日两次", str(vec)),
        )
    conn.commit()
print("insert ok")

# 3) 检索回来
q = httpx.post(
    f"{settings.emb_base_url}/embeddings",
    headers={"Authorization": f"Bearer {settings.emb_api_key}"},
    json={"model": settings.emb_model, "input": ["二甲双胍怎么吃"]},
    timeout=30,
).json()["data"][0]["embedding"]

with psycopg.connect(settings.pg_dsn) as conn:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT content, 1 - (embedding <=> %s::vector) AS score "
            "FROM chunks ORDER BY embedding <=> %s::vector LIMIT 1",
            (str(q), str(q)),
        )
        row = cur.fetchone()
print("search ok:", row[0][:20], "score =", round(row[1], 4))
