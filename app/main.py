"""FastAPI 入口。运行：uvicorn app.main:app --reload --port 8000"""

import psycopg
from fastapi import FastAPI

from app.core.config import settings

app = FastAPI(title="rag-service")


@app.get("/health")
def health():
    with psycopg.connect(settings.pg_dsn) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM chunks")
            n = cur.fetchone()[0]
    return {"ok": True, "chunks": n}
