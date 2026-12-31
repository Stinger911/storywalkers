from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    APP_NAME: str = "Personalized Learning Pathways API"
    APP_VERSION: str = "0.1.0"
    ENV: str = "local"
    FIREBASE_PROJECT_ID: str | None = None
    AUTH_REQUIRED: bool = True
    GIT_COMMIT: str | None = None
    BUILD_TIME: str | None = None
    TELEGRAM_BOT_TOKEN: str | None = None
    TELEGRAM_ADMIN_CHAT_ID: str | None = None
    TELEGRAM_WEBHOOK_SECRET: str | None = None
    GMAIL_REFRESH_TOKEN: str | None = None
    GMAIL_CLIENT_ID: str | None = None
    GMAIL_CLIENT_SECRET: str | None = None
    GMAIL_PUBSUB_TOPIC: str | None = None
    GMAIL_WEBHOOK_SECRET: str | None = None
    BOOSTY_EMAIL_FILTER: str = "Boosty"
    BOOSTY_SENDER_DOMAINS: str = "boosty.to"
    GMAIL_WEBHOOK_MAX_MESSAGES: int = 20
    JOB_TOKEN: str | None = None
    PAYMENT_REJECT_NOTIFY: bool = True
    PAYMENT_AUTO_ACTIVATE_NOTIFY: bool = True
    FX_RATES_URL: str = "https://open.er-api.com/v6/latest/USD"
    FX_RATES_TIMEOUT_SECONDS: float = 10.0
    YOUTUBE_API_KEY: str | None = None
    YOUTUBE_LOOKUP_TIMEOUT_SECONDS: float = 10.0
    YOUTUBE_CHANNEL_CACHE_HOURS: int = 24
    YOUTUBE_LOOKUP_RATE_LIMIT_PER_MINUTE: int = 20


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
