"""All settings come from environment variables (or a local .env file)."""

from functools import lru_cache
from typing import Literal

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Platform settings. The defaults are safe for a local laptop only."""

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # The app role is not a superuser, so Row-Level Security always applies to it.
    database_url: SecretStr = SecretStr("postgresql+psycopg://app:app@localhost:5432/platform")
    # The owner role is for Alembic only. Application code must never use it.
    migration_database_url: SecretStr = SecretStr(
        "postgresql+psycopg://owner:owner@localhost:5432/platform"
    )
    s3_endpoint_url: str = "http://localhost:9000"
    valkey_url: str = "redis://localhost:6379/0"
    llm_mode: Literal["fake", "ollama", "vllm"] = "fake"
    llm_base_url: str = "http://localhost:11434"
    llm_model: str = "qwen3:4b-instruct"
    embeddings_url: str = ""
    smtp_url: str = "smtp://localhost:1025"
    langfuse_host: str = ""
    send_kill_switch: bool = False


@lru_cache
def get_settings() -> Settings:
    """Return the settings, read once per process."""
    return Settings()
