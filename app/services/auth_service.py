import hashlib
import hmac
import re
import secrets
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.security import SESSION_SECRET_KEY
from app.models.auth_attempt import AuthAttempt
from app.models.user import User


PBKDF2_ITERATIONS = 600_000
PASSWORD_HASH_PREFIX = "pbkdf2_sha256"
EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
AUTH_RETENTION = timedelta(hours=24)


class RateLimitExceededError(RuntimeError):
    """Raised when authentication attempts exceed the configured budget."""


class InvalidCredentialsError(ValueError):
    """Raised for invalid login credentials without revealing which failed."""


def normalize_email(email: str) -> str:
    normalized = email.strip().casefold()
    if len(normalized) > 255 or not EMAIL_PATTERN.fullmatch(normalized):
        raise ValueError("Enter a valid email address.")
    return normalized


def hash_password(password: str) -> str:
    if not 12 <= len(password) <= 128:
        raise ValueError("Password must contain between 12 and 128 characters.")

    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        salt,
        PBKDF2_ITERATIONS,
        dklen=32,
    )
    return (
        f"{PASSWORD_HASH_PREFIX}${PBKDF2_ITERATIONS}$"
        f"{salt.hex()}${digest.hex()}"
    )


def verify_password(password: str, stored_hash: str) -> bool:
    try:
        algorithm, raw_iterations, salt_hex, digest_hex = stored_hash.split("$")
        iterations = int(raw_iterations)
        if (
            algorithm != PASSWORD_HASH_PREFIX
            or not 100_000 <= iterations <= 2_000_000
        ):
            return False
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(digest_hex)
        actual = hashlib.pbkdf2_hmac(
            "sha256",
            password.encode("utf-8"),
            salt,
            iterations,
            dklen=len(expected),
        )
    except (ValueError, TypeError, UnicodeError):
        return False

    return hmac.compare_digest(actual, expected)


def _subject_hash(value: str) -> str:
    return hmac.new(
        SESSION_SECRET_KEY.encode("utf-8"),
        value.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def _check_rate_limit(
    db: Session,
    action: str,
    email: str,
    client_ip: str,
) -> tuple[str, str]:
    email_hash = _subject_hash(email)
    ip_hash = _subject_hash(client_ip)
    window_start = datetime.now(timezone.utc) - timedelta(
        seconds=settings.AUTH_RATE_LIMIT_WINDOW_SECONDS
    )
    limit_conditions = [
        AuthAttempt.action == action,
        AuthAttempt.created_at >= window_start,
        or_(
            AuthAttempt.email_hash == email_hash,
            AuthAttempt.ip_hash == ip_hash,
        ),
    ]
    if action == "login":
        limit_conditions.append(AuthAttempt.succeeded.is_(False))

    attempts = db.scalar(
        select(func.count(AuthAttempt.id)).where(*limit_conditions)
    ) or 0
    if attempts >= settings.AUTH_RATE_LIMIT_ATTEMPTS:
        raise RateLimitExceededError(
            "Too many attempts. Try again after the rate-limit window."
        )
    return email_hash, ip_hash


def _record_attempt(
    db: Session,
    action: str,
    email_hash: str,
    ip_hash: str,
    succeeded: bool,
) -> None:
    cutoff = datetime.now(timezone.utc) - AUTH_RETENTION
    db.execute(delete(AuthAttempt).where(AuthAttempt.created_at < cutoff))
    db.add(
        AuthAttempt(
            action=action,
            email_hash=email_hash,
            ip_hash=ip_hash,
            succeeded=succeeded,
        )
    )
    db.commit()


def register_user(
    db: Session,
    email: str,
    password: str,
    client_ip: str,
) -> User:
    normalized_email = normalize_email(email)
    email_hash, ip_hash = _check_rate_limit(
        db,
        "register",
        normalized_email,
        client_ip,
    )
    password_hash = hash_password(password)
    user = User(
        email=normalized_email,
        password_hash=password_hash,
        is_active=True,
    )
    db.add(user)

    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        _record_attempt(
            db,
            "register",
            email_hash,
            ip_hash,
            succeeded=False,
        )
        raise ValueError("An account with this email already exists.") from exc

    _record_attempt(
        db,
        "register",
        email_hash,
        ip_hash,
        succeeded=True,
    )
    db.refresh(user)
    return user


def authenticate_user(
    db: Session,
    email: str,
    password: str,
    client_ip: str,
) -> User:
    normalized_email = normalize_email(email)
    email_hash, ip_hash = _check_rate_limit(
        db,
        "login",
        normalized_email,
        client_ip,
    )
    user = db.scalar(
        select(User).where(User.email == normalized_email)
    )
    # Verify a dummy hash for unknown users to reduce timing-based enumeration.
    dummy_hash = _dummy_password_hash()
    candidate_hash = user.password_hash if user is not None else dummy_hash
    password_matches = verify_password(password, candidate_hash)
    succeeded = bool(
        user is not None
        and user.is_active
        and password_matches
    )
    _record_attempt(
        db,
        "login",
        email_hash,
        ip_hash,
        succeeded=succeeded,
    )
    if not succeeded or user is None:
        raise InvalidCredentialsError("Email or password is incorrect.")
    return user


_cached_dummy_hash: str | None = None


def _dummy_password_hash() -> str:
    global _cached_dummy_hash
    if _cached_dummy_hash is None:
        _cached_dummy_hash = hash_password("fixed-dummy-password-value")
    return _cached_dummy_hash
