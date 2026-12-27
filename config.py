import os
from functools import lru_cache
from pathlib import Path
from typing import Optional

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # LLM-Provider
    GOOGLE_API_KEY: str
    LLM_MODEL: str = "gemini-3.5-flash-lite"
    OPENAI_API_KEY: Optional[str] = None

    # LangSmith Tracing
    LANGSMITH_TRACING: bool = True
    LANGSMITH_ENDPOINT: str = "https://api.smith.langchain.com"
    LANGSMITH_API_KEY: str
    LANGSMITH_PROJECT: str = "fixflow-voice-agent"

    # Databases
    POSTGRES_URI: str
    POSTGRES_POOL_MIN: int = 1
    POSTGRES_POOL_MAX: int = 10
    MONGO_URI: str
    MONGO_DB: str = "fixflow"
    MONGO_POOL_MAX: int = 10

    # RAG (Chroma)
    CHROMA_PERSIST_DIR: Path = Field(default=Path("./data/chroma_db"))

    def export_tracing_env(self) -> None:
        """Ensure LangChain/LangSmith and Gemini SDKs see these in os.environ."""
        os.environ.setdefault("GOOGLE_API_KEY", self.GOOGLE_API_KEY)
        os.environ.setdefault("LANGSMITH_TRACING", str(self.LANGSMITH_TRACING).lower())
        os.environ.setdefault("LANGSMITH_ENDPOINT", self.LANGSMITH_ENDPOINT)
        os.environ.setdefault("LANGSMITH_API_KEY", self.LANGSMITH_API_KEY)
        os.environ.setdefault("LANGSMITH_PROJECT", self.LANGSMITH_PROJECT)


@lru_cache
def get_settings() -> Settings:
    settings = Settings()
    settings.export_tracing_env()
    return settings


settings = get_settings()