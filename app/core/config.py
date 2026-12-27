import json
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
    FRONTEND_ORIGIN: str = (
        "https://crawel-site.vercel.app,http://localhost:3000,http://127.0.0.1:3000"
    )
    AUTH_RATE_LIMIT_ATTEMPTS: int = 10
    AUTH_RATE_LIMIT_WINDOW_SECONDS: int = 900
    OPENAI_API_KEY: str = ""
    OPENAI_MODEL: str = "gpt-4o-mini"

    # Phase 4: Configurable 100-point Opportunity Scoring Weights (total = 100)
    OPPORTUNITY_SCORING_VERSION: str = "v1.0"
    SCORE_WEIGHT_MARKET_DEMAND: int = 20
    SCORE_WEIGHT_PROBLEM_SEVERITY: int = 15
    SCORE_WEIGHT_WILLINGNESS_TO_PAY: int = 15
    SCORE_WEIGHT_COMPETITION_GAP: int = 15
    SCORE_WEIGHT_MARKET_ACCESSIBILITY: int = 10
    SCORE_WEIGHT_DEVELOPMENT_FEASIBILITY: int = 10
    SCORE_WEIGHT_MONETIZATION_POTENTIAL: int = 10
    SCORE_WEIGHT_DIFFERENTIATION: int = 5

    # Phase 6: Configurable method-aware Validation Lab evidence-quality thresholds
    VALIDATION_MIN_INTERVIEW_PARTICIPANTS: int = 5
    VALIDATION_MIN_LANDING_PAGE_PARTICIPANTS: int = 50
    VALIDATION_MIN_PRICING_COMMITMENTS: int = 2

    @property
    def opportunity_scoring_weights(self) -> dict[str, int]:
        return {
            "market_demand": self.SCORE_WEIGHT_MARKET_DEMAND,
            "problem_severity": self.SCORE_WEIGHT_PROBLEM_SEVERITY,
            "willingness_to_pay": self.SCORE_WEIGHT_WILLINGNESS_TO_PAY,
            "competition_gap": self.SCORE_WEIGHT_COMPETITION_GAP,
            "market_accessibility": self.SCORE_WEIGHT_MARKET_ACCESSIBILITY,
            "development_feasibility": self.SCORE_WEIGHT_DEVELOPMENT_FEASIBILITY,
            "monetization_potential": self.SCORE_WEIGHT_MONETIZATION_POTENTIAL,
            "differentiation": self.SCORE_WEIGHT_DIFFERENTIATION,
        }

    # Settings configuration: read environment variables from .env.
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    @property
    def cors_origins(self) -> list[str]:
        raw = (self.FRONTEND_ORIGIN or "").strip()
        parsed: list[str] = []
        if raw.startswith("["):
            try:
                items = json.loads(raw)
                if isinstance(items, list):
                    parsed = [str(x).strip().rstrip("/") for x in items if str(x).strip()]
            except Exception:
                parsed = []
        if not parsed and raw:
            parsed = [part.strip().rstrip("/") for part in raw.split(",") if part.strip()]

        defaults = [
            "https://crawel-site.vercel.app",
            "http://localhost:3000",
            "http://127.0.0.1:3000",
        ]
        seen: list[str] = []
        for origin in [*parsed, *defaults]:
            if origin and origin not in seen:
                seen.append(origin)
        return seen


@lru_cache
def get_settings() -> Settings:
    """
    Create settings once and reuse them.

    This avoids repeatedly reading and parsing configuration
    every time another module requests application settings.
    """
    return Settings()


settings = get_settings()