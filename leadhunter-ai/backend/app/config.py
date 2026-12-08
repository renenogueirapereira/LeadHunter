from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    gemini_api_key: str = ""
    gemini_model: str = "gemini-3.5-flash-lite"
    gemini_max_calls_per_mission: int = Field(default=40, ge=1, le=500)
    gemini_max_tokens_per_mission: int = Field(default=80000, ge=1000, le=2000000)
    gemini_max_input_tokens_per_call: int = Field(default=12000, ge=1000, le=1000000)
    gemini_max_output_tokens_per_call: int = Field(default=1800, ge=64, le=8192)
    gemini_batch_size: int = Field(default=8, ge=1, le=20)
    gemini_max_retries: int = Field(default=2, ge=0, le=5)
    gemini_json_recovery_attempts: int = Field(default=1, ge=0, le=2)
    gemini_retry_base_seconds: float = Field(default=0.5, ge=0.1, le=10)
    gemini_timeout_seconds: int = Field(default=45, ge=5, le=300)
    gemini_cache_ttl_days: int = Field(default=30, ge=1, le=365)
    gemini_input_price_per_million_usd: float | None = Field(default=None, ge=0)
    gemini_output_price_per_million_usd: float | None = Field(default=None, ge=0)
    apify_api_token: str = ""
    apify_actor_id: str = ""
    serper_api_key: str = ""
    mock_mode: bool = False
    database_url: str = "sqlite:///./leadhunter.db"
    min_score: int = 70
    max_results_per_mission: int = 100
    max_concurrent_tasks: int = 2
    api_timeout: int = 30
    apify_run_timeout_seconds: int = Field(default=500, ge=30, le=500)
    apify_poll_interval_seconds: float = Field(default=2, ge=0.5, le=30)
    cors_origins: str = "http://localhost:3000"

    model_config = SettingsConfigDict(
        env_file=Path(__file__).resolve().parents[1] / ".env",
        extra="ignore",
    )


settings = Settings()
