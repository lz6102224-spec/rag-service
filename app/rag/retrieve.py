"""检索层：向量召回 →（可选）重排 → 返回带分数的片段。

这一层被 /search、/chat、评测脚本共用，所以不要在里面塞 HTTP 相关的东西。
"""
from __future__ import annotations

from dataclasses import dataclass

import psycopg

from app.core.config import settings
from app.rag.embed import embed_texts
from app.rag.rerank import rerank

SQL = """
SELECT uid, content, 1 - (embedding <=> %s::vector) AS score
FROM chunks
WHERE cfg = %s AND uid IS NOT NULL
ORDER BY embedding <=> %s::vector
LIMIT %s
"""


@dataclass
class Hit:
    uid: str
    content: str
    score: float

    def head(self, n: int = 120) -> str:
        return " ".join(self.content.split())[:n]


def retrieve(
    question: str,
    k: int = 5,
    cfg: str = "B",
    use_rerank: bool = False,
    candidate_k: int = 20,
) -> list[Hit]:
    """返回 top-k 片段。

    use_rerank=True 时先召回 candidate_k 条再重排——重排模型只能看少量候选，
    直接喂全部会让延迟线性增长，而收益在 20 条之后基本饱和。
    """
    vec = str(embed_texts([question])[0])

    with psycopg.connect(settings.pg_dsn) as conn, conn.cursor() as cur:
        cur.execute(SQL, (vec, cfg, vec, candidate_k if use_rerank else k))
        rows = cur.fetchall()

    hits = [Hit(uid=u, content=c, score=float(s)) for u, c, s in rows]

    if use_rerank and hits:
        order = rerank(question, [h.content for h in hits], top_n=k)
        return [hits[i] for i, _s in order]

    return hits[:k]
