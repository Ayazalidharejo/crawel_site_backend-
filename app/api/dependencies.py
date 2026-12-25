import hmac

from fastapi import Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.models.user import User
from app.models.website import Website


def get_current_user(
    request: Request,
    db: Session = Depends(get_db),
) -> User:
    user_id = request.session.get("user_id")
    if not isinstance(user_id, int):
        raise HTTPException(
            status_code=401,
            detail="Authentication is required.",
        )

    user = db.get(User, user_id)
    if user is None or not user.is_active:
        request.session.clear()
        raise HTTPException(
            status_code=401,
            detail="Authentication is required.",
        )
    return user


def require_csrf(request: Request) -> None:
    if request.method in {"GET", "HEAD", "OPTIONS"}:
        return

    expected = request.session.get("csrf_token")
    provided = request.headers.get("X-CSRF-Token")
    if (
        not isinstance(expected, str)
        or not isinstance(provided, str)
        or not hmac.compare_digest(expected, provided)
    ):
        raise HTTPException(
            status_code=403,
            detail="A valid CSRF token is required.",
        )


def require_website_owner(
    website_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Website:
    website = db.scalar(
        select(Website).where(
            Website.id == website_id,
            Website.owner_user_id == current_user.id,
        )
    )
    if website is None:
        raise HTTPException(
            status_code=404,
            detail="Website not found.",
        )
    return website
