from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    gemini_api_key: str = ""
    gemini_model: str = "gemini-2.5-flash"
    apify_api_token: str = ""
    apify_actor_id: str = ""
    serper_api_key: str = ""
    mock_mode: bool = True
    database_url: str = "sqlite:///./leadhunter.db"
    min_score: int = 70
    max_results_per_mission: int = 100
    max_concurrent_tasks: int = 2
    api_timeout: int = 30
    cors_origins: str = "http://localhost:3000"

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")


settings = Settings()
