
from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_env: str = "development"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    guard_mode: Literal["enforce", "log", "off"] = "enforce"
    cors_allowed_origins: str = "http://localhost:8501,http://127.0.0.1:8501"

    database_url: str | None = None
    voiceops_eval_database_url: SecretStr | None = None

    jwt_secret_key: str | None = None
    jwt_algorithm: Literal["HS256"] = "HS256"
    jwt_access_token_expire_minutes: int = Field(default=30, gt=0)
    livekit_url: str | None = None
    livekit_api_key: SecretStr | None = None
    livekit_api_secret: SecretStr | None = None
    voice_worker_secret: SecretStr | None = None
    voiceops_backend_url: str | None = None

    mcp_server_name: str = "VoiceOps MCP"

    gemini_api_key: SecretStr | None = None
    gemini_embedding_model: str = "gemini-embedding-2"
    gemini_embedding_dimensions: int = Field(default=768, gt=0, le=3072)
    gemini_generation_model: str = "gemini-3.5-flash-lite"
    eval_judge_model: str | None = None
    gemini_realtime_model: str = "gemini-3.8-live"
    gemini_audio_model: str = "gemini-3.5-transcribe"

    langsmith_tracing: bool = False
    langsmith_api_key: SecretStr | None = None
    langsmith_project: str = "voiceops-dev"


@lru_cache
def get_settings() -> Settings:
    return Settings()
