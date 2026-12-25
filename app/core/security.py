import secrets

from app.core.config import settings


if settings.SESSION_SECRET_KEY:
    if len(settings.SESSION_SECRET_KEY) < 32:
        raise ValueError("SESSION_SECRET_KEY must contain at least 32 characters.")
    SESSION_SECRET_KEY = settings.SESSION_SECRET_KEY
elif settings.DEBUG:
    SESSION_SECRET_KEY = "get-idea-local-dev-session-secret-key-do-not-use-in-prod-0001"
else:
    raise ValueError(
        "SESSION_SECRET_KEY must be configured when DEBUG is disabled."
    )

if settings.SESSION_COOKIE_SAME_SITE not in {"lax", "strict", "none"}:
    raise ValueError(
        "SESSION_COOKIE_SAME_SITE must be 'lax', 'strict', or 'none'."
    )

