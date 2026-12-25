import secrets

from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    Request,
    status,
)
from sqlalchemy.orm import Session

from app.api.dependencies import get_current_user, require_csrf
from app.db.session import get_db
from app.models.user import User
from app.schemas.auth import LoginRequest, UserCreate, UserResponse
from app.services.auth_service import (
    InvalidCredentialsError,
    RateLimitExceededError,
    authenticate_user,
    register_user,
)


router = APIRouter(prefix="/auth", tags=["Authentication"])


def _client_ip(request: Request) -> str:
    if request.client is None:
        return "unknown"
    return request.client.host


def _public_user(user: User) -> dict:
    return {
        "id": user.id,
        "email": user.email,
        "is_active": user.is_active,
    }


@router.post(
    "/register",
    response_model=UserResponse,
    status_code=status.HTTP_201_CREATED,
)
def register(
    payload: UserCreate,
    request: Request,
    db: Session = Depends(get_db),
):
    try:
        user = register_user(
            db,
            payload.email,
            payload.password,
            _client_ip(request),
        )
        return _public_user(user)
    except RateLimitExceededError as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from exc
    except ValueError as exc:
        detail = str(exc)
        code = 409 if "already exists" in detail else 422
        raise HTTPException(status_code=code, detail=detail) from exc


@router.post("/login")
def login(
    payload: LoginRequest,
    request: Request,
    db: Session = Depends(get_db),
):
    try:
        user = authenticate_user(
            db,
            payload.email,
            payload.password,
            _client_ip(request),
        )
    except RateLimitExceededError as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from exc
    except InvalidCredentialsError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    request.session.clear()
    request.session["user_id"] = user.id
    request.session["csrf_token"] = secrets.token_urlsafe(32)
    return {
        "success": True,
        "user": _public_user(user),
    }


@router.get("/me", response_model=UserResponse)
def current_user(
    user: User = Depends(get_current_user),
):
    return _public_user(user)


@router.get("/csrf")
def get_csrf_token(
    request: Request,
    user: User = Depends(get_current_user),
):
    token = request.session.get("csrf_token")
    if not isinstance(token, str):
        token = secrets.token_urlsafe(32)
        request.session["csrf_token"] = token
    return {"csrf_token": token}


@router.post(
    "/logout",
    dependencies=[Depends(get_current_user), Depends(require_csrf)],
)
def logout(
    request: Request,
):
    request.session.clear()
    return {"success": True}
