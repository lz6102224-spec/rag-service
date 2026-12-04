"""重排：把向量召回的 top-N 候选交给 gte-rerank 重新打分。

为什么需要重排：
  向量检索是「双塔」结构——问题和文档各自独立编码，再算距离。
  它擅长快速从几千片里捞出大致相关的一批，但排序精度有限，
  因为问题和文档在编码时从没见过对方。

  重排是「交叉编码」——把问题和每个候选拼在一起送进模型，
  逐对算相关性，精度高但慢，所以只能用在召回后的少量候选上。

  典型收益：hit@5 提升有限（召回阶段该找到的都找到了），
  MRR 提升明显（正确答案从第 3 名挪到第 1 名）。
  这正是 W2 要验证的：C 组相对 B 组，MRR 应该涨、hit@5 涨得少。
"""

import httpx
from tenacity import retry, stop_after_attempt, wait_exponential

from app.core.config import settings
from app.core.http import client

RERANK_URL = "https://dashscope.aliyuncs.com/api/v1/services/rerank/text-rerank/text-rerank"


@retry(
    stop=stop_after_attempt(3),
    wait=wait_exponential(multiplier=1, min=1, max=8),
    reraise=True,
)
def rerank(query: str, docs: list[str], top_n: int | None = None) -> list[tuple[int, float]]:
    """返回 [(原索引, 相关性分数)]，按分数降序。

    docs 为空时直接返回空列表，避免无谓的 API 调用。
    """
    if not docs:
        return []

    r = client.post(
        RERANK_URL,
        headers={
            "Authorization": f"Bearer {settings.emb_api_key}",
            "Content-Type": "application/json",
        },
        json={
            "model": settings.rerank_model,
            "input": {"query": query, "documents": docs},
            "parameters": {"return_documents": False, "top_n": top_n or len(docs)},
        },
    )
    r.raise_for_status()
    results = r.json()["output"]["results"]
    return [(item["index"], item["relevance_score"]) for item in results]
