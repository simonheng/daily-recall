"""App settings, read from environment variables and the .env file."""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


def default_database_url() -> str:
    """data/daily_recall.db, or the file from when the app was called Book Recall if only that is there."""
    database_file = Path("data/daily_recall.db")
    old_file = Path("data/book_recall.db")
    if old_file.exists() and not database_file.exists():
        database_file = old_file
    return f"sqlite:///{database_file}"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = Field(default_factory=default_database_url)

    # See docs/SETUP-LLM.md. "mock" makes cards and grades without any LLM, to try the app out.
    llm_provider: Literal["ollama", "anthropic", "mock"] = "ollama"
    # Can also be another computer in the home network, such as http://192.168.1.20:11434.
    ollama_url: str = "http://localhost:11434"
    ollama_model: str = "gemma4:12b"
    anthropic_api_key: str = ""
    anthropic_model: str = "claude-haiku-5-5"


@lru_cache
def get_settings() -> Settings:
    return Settings()
