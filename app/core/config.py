from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """
    Central application configuration.

    Values are loaded from the .env file.
    Keeping settings here avoids hardcoding configuration
    throughout the backend.
    """

    APP_NAME: str = "Get Idea API"
    APP_VERSION: str = "1.0.0"

    # Development mode enables useful debugging information.
    DEBUG: bool = True

    # Database connection will be configured when PostgreSQL is connected.
    DATABASE_URL: str = ""
    SESSION_SECRET_KEY: str = ""
    SESSION_MAX_AGE_SECONDS: int = 43200
    SESSION_COOKIE_NAME: str = "getidea_session"
    SESSION_COOKIE_SAME_SITE: str = "lax"
    SESSION_COOKIE_SECURE: bool = False
    FRONTEND_ORIGIN: str = "http://localhost:3000"
    AUTH_RATE_LIMIT_ATTEMPTS: int = 10
    AUTH_RATE_LIMIT_WINDOW_SECONDS: int = 900
    OPENAI_API_KEY: str = ""
    OPENAI_MODEL: str = "gpt-4o-mini"

    # Settings configuration: read environment variables from .env.
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )


@lru_cache
def get_settings() -> Settings:
    """
    Create settings once and reuse them.

    This avoids repeatedly reading and parsing configuration
    every time another module requests application settings.
    """
    return Settings()


settings = get_settings()