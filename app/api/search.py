"""POST /search —— 只检索，不生成。调试和标 gold 用。"""
from __future__ import annotations

from fastapi import APIRouter
from pydantic import BaseModel, Field

from app.rag.retrieve import retrieve

router = APIRouter(tags=["search"])


class SearchRequest(BaseModel):
    question: str = Field(min_length=1, max_length=500)
    k: int = Field(default=5, ge=1, le=20)
    cfg: str = Field(default="B", description="切片配置：A/B/D")
    rerank: bool = False


@router.post("/search")
def search(req: SearchRequest):
    hits = retrieve(req.question, k=req.k, cfg=req.cfg, use_rerank=req.rerank)
    return {
        "question": req.question,
        "cfg": req.cfg,
        "rerank": req.rerank,
        "hits": [
            {"rank": i, "uid": h.uid, "score": round(h.score, 4), "head": h.head(160)}
            for i, h in enumerate(hits, 1)
        ],
    }
