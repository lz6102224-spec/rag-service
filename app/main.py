"""FastAPI 入口。运行：uvicorn app.main:app --reload --port 8000"""

from contextlib import asynccontextmanager

import psycopg
from fastapi import FastAPI

from app.api.chat import router as chat_router
from app.api.search import router as search_router
from app.core import http
from app.core.config import settings


@asynccontextmanager
async def lifespan(_app: FastAPI):
    yield
    http.close()  # 关闭共享连接池，避免进程退出时连接泄漏


app = FastAPI(title="rag-service", version="0.3.0", lifespan=lifespan)
app.include_router(search_router)
app.include_router(chat_router)


@app.get("/health")
def health():
    """探活：同时验证 Web 层和数据库层。

    只返回 ok 而不查库是不够的——数据库断了照样能返回 ok，
    这个接口就失去了意义。
    """
    with psycopg.connect(settings.pg_dsn) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM chunks")
            n = cur.fetchone()[0]
    return {"ok": True, "chunks": n}
