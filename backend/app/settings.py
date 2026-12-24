from functools import lru_cache
from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict

class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    data_dir: Path = Path("data")

    embedding_model: str = "BAAI/bge-small-en-v1.5"
    embedding_batch_size: int = 32
    embedding_backend: str = "sentence-transformers"   # or "hashing" for offline/tests

    qdrant_url: str | None = None   # unset -> embedded Qdrant stored under data_dir
    qdrant_api_key: str | None = None

    llm_provider: str = "groq"
    groq_api_key: str | None = None
    # free-tier model lineups change; these are config, never hard-coded in logic
    generation_model: str = "openai/gpt-oss-120b"
    grader_model: str = "openai/gpt-oss-20b"
    generation_reasoning_effort: str | None = "medium"
    grader_reasoning_effort: str | None = "low"
    llm_temperature: float = 0.0
    llm_timeout_seconds: float = 60.0

    retrieval_top_k: int = 8
    graph_hops: int = 1
    graph_neighbors_per_seed: int = 6
    max_context_chunks: int = 12
    max_corrections: int = 2

    api_key: str | None = None   # when set, every request needs X-API-Key
    rate_limit_per_minute: int = 30
    allow_local_paths: bool = True
    cors_origins: list[str] = ["*"]
    log_level: str = "INFO"

    @property
    def metadata_db_path(self) -> Path:
        return self.data_dir / "metadata.db"

    @property
    def qdrant_path(self) -> Path:
        return self.data_dir / "qdrant"

    @property
    def graphs_dir(self) -> Path:
        return self.data_dir / "graphs"

    @property
    def repos_dir(self) -> Path:
        return self.data_dir / "repos"

@lru_cache
def get_settings() -> Settings:
    return Settings()
