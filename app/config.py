from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings, loaded from environment variables or a .env file."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_name: str = "PharmaStock API"
    database_url: str = "sqlite:///./pharmastock.db"

    jwt_secret: str = "change-me-in-production-use-a-long-random-string"
    jwt_algorithm: str = "HS256"
    access_token_minutes: int = 60

    # Batches expiring within this many days raise an "expiring soon" alert.
    expiry_warning_days: int = 60

    # Background alert scanner.
    enable_scheduler: bool = True
    alert_scan_interval_minutes: int = 60

    # Optional: POST new alerts to a Slack/Teams/Discord-style webhook.
    alert_webhook_url: str | None = None


settings = Settings()
