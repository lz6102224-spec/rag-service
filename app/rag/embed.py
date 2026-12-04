"""向量化：走 DashScope 的 OpenAI 兼容接口，批量 + 重试。"""

from tenacity import retry, stop_after_attempt, wait_exponential

from app.core.config import settings
from app.core.http import client

BATCH_SIZE = 10


@retry(
    stop=stop_after_attempt(3),
    wait=wait_exponential(multiplier=1, min=1, max=8),
    reraise=True,
)
def _embed_batch(texts: list[str]) -> list[list[float]]:
    r = client.post(
        f"{settings.emb_base_url}/embeddings",
        headers={"Authorization": f"Bearer {settings.emb_api_key}"},
        json={"model": settings.emb_model, "input": texts},
    )
    r.raise_for_status()
    data = sorted(r.json()["data"], key=lambda d: d["index"])
    vecs = [d["embedding"] for d in data]
    for v in vecs:
        if len(v) != settings.emb_dim:
            raise ValueError(f"维度不符: {len(v)} != {settings.emb_dim}")
    return vecs


def embed_texts(texts: list[str]) -> list[list[float]]:
    """按 BATCH_SIZE 分批调用，返回与输入同序的向量列表。"""
    out: list[list[float]] = []
    for i in range(0, len(texts), BATCH_SIZE):
        out.extend(_embed_batch(texts[i:i + BATCH_SIZE]))
    return out
