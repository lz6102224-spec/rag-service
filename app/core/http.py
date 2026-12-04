"""共享的 HTTP 连接池。

为什么必须复用连接：
  每次 httpx.post() 都会新建 TCP 连接 + 重新做 TLS 握手。
  实测对 DashScope：每次新建约 1000 ms，复用连接约 200 ms。
  也就是说**一秒钟里有一大半花在握手，不是在算 embedding**。

  这不是模型慢，是连接慢。改了这一点，检索链路直接从 1.2 s 降到 0.3 s。

  注意：httpx.Client 是线程安全的，可以被多个请求共享。
"""
from __future__ import annotations

import httpx

# 连接池：并发 20 够用，keepalive 复用空闲连接
client = httpx.Client(
    timeout=httpx.Timeout(60.0, connect=10.0),
    limits=httpx.Limits(max_connections=20, max_keepalive_connections=10),
    headers={"User-Agent": "rag-service/0.3"},
)


def close() -> None:
    client.close()
