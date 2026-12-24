from functools import lru_cache
from pathlib import Path

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=Path(__file__).resolve().parents[1] / ".env",
        extra="ignore",
    )

    cors_origins: str = "http://localhost:3000"
    google_api_key: SecretStr = SecretStr("")
    llm_model: str = "gemini-2.0-flash"
    clone_timeout_seconds: float = 60
    analysis_timeout_seconds: float = 60
    max_repo_bytes: int = 100_000_000
    max_files: int = 5000
    max_file_bytes: int = 1_000_000
    max_repositories: int = 50
    max_concurrent_analyses: int = 2
    git_binary: str = "git"
    code_health_complexity_threshold: int = Field(default=10, ge=1)
    code_health_long_function_lines: int = Field(default=50, ge=1)
    code_health_incoming_coupling_threshold: int = Field(default=10, ge=0)
    code_health_outgoing_coupling_threshold: int = Field(default=10, ge=0)
    code_health_cycle_min_files: int = Field(default=2, ge=2)
    code_health_duplicate_min_functions: int = Field(default=2, ge=2)
    code_health_duplicate_min_statements: int = Field(default=2, ge=2)


@lru_cache
def get_settings() -> Settings:
    return Settings()
