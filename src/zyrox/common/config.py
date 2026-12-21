"""All settings come from environment variables (or a local .env file)."""

from functools import lru_cache
from typing import Literal

from pydantic import SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Platform settings. The defaults are safe for a local laptop only."""

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    environment: Literal["local", "staging", "production"] = "local"
    # Encrypts authenticator secrets and signs CSRF tokens. Outside `local` it must be set.
    app_secret_key: SecretStr = SecretStr("local-only-not-a-secret")
    # Where the dashboard is reached by people. Google sends them back here after sign-in.
    public_base_url: str = "http://localhost:3000"
    google_client_id: str = ""
    google_client_secret: SecretStr = SecretStr("")
    # Gmail push (docs/07-google-cloud-setup.md, Part 4). Empty means: poll only, no push.
    gmail_pubsub_topic: str = ""
    gmail_pubsub_audience: str = ""
    gmail_pubsub_service_account: str = ""
    # Local stand-in for a secrets manager (`file:` references). Refused outside `local`.
    secrets_dir: str = ".secrets/store"

    # The app role is not a superuser, so Row-Level Security always applies to it.
    database_url: SecretStr = SecretStr("postgresql+psycopg://app:app@127.0.0.1:5432/platform")
    # The owner role is for Alembic only. Application code must never use it.
    migration_database_url: SecretStr = SecretStr(
        "postgresql+psycopg://owner:owner@127.0.0.1:5432/platform"
    )
    s3_endpoint_url: str = "http://127.0.0.1:9000"
    # Fake local credentials (infra/local/s3.json). Real AWS uses its role, not these.
    s3_access_key: str = "zyroxlocal"
    s3_secret_key: SecretStr = SecretStr("zyroxlocal-secret")
    s3_bucket: str = "zyrox-local"
    valkey_url: str = "redis://127.0.0.1:6379/0"
    llm_mode: Literal["fake", "ollama", "vllm"] = "fake"
    llm_base_url: str = "http://localhost:11434"
    llm_model: str = "qwen3:4b-instruct"
    llm_timeout_seconds: float = 60.0
    # Empty means the same Ollama server as LLM_BASE_URL.
    embeddings_url: str = ""
    embeddings_model: str = "bge-m3"
    embeddings_dimensions: int = 1024
    smtp_url: str = "smtp://127.0.0.1:1025"
    langfuse_host: str = ""
    # Prometheus presents this as a bearer token. Empty switches /metrics off (404).
    metrics_token: SecretStr = SecretStr("")
    worker_metrics_port: int = 9102
    send_kill_switch: bool = False
    # Shown read-only in Settings > Security and data. Real values come from the deployment.
    data_region: str = "local development"
    kms_key_alias: str = "local development"

    @model_validator(mode="after")
    def _no_default_secret_outside_local(self) -> "Settings":
        default = Settings.model_fields["app_secret_key"].default.get_secret_value()
        if self.environment != "local" and self.app_secret_key.get_secret_value() == default:
            raise ValueError("APP_SECRET_KEY must be set when ENVIRONMENT is not local")
        return self


@lru_cache
def get_settings() -> Settings:
    """Return the settings, read once per process."""
    return Settings()
