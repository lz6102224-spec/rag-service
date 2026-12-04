"""全局配置：从 .env 读取环境变量。"""

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",  # .env 里多出来的键不报错
    )

    pg_dsn: str
    emb_base_url: str
    emb_api_key: str
    emb_model: str = "text-embedding-v3"
    emb_dim: int = 1024
    rerank_model: str = "gte-rerank-v2"
    llm_model: str = "qwen-plus"


settings = Settings()
