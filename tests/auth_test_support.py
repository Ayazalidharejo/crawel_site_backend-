from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.models.user import User
from app.services.auth_service import hash_password


TEST_EMAIL = "owner@example.test"
TEST_PASSWORD = "correct-horse-battery-staple"


def create_test_user(db: Session) -> User:
    user = User(
        email=TEST_EMAIL,
        password_hash=hash_password(TEST_PASSWORD),
        is_active=True,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def login_test_client(client: TestClient) -> None:
    login_response = client.post(
        "/api/v1/auth/login",
        json={"email": TEST_EMAIL, "password": TEST_PASSWORD},
    )
    if login_response.status_code != 200:
        raise AssertionError(
            f"Test login failed with status {login_response.status_code}."
        )

    csrf_response = client.get("/api/v1/auth/csrf")
    if csrf_response.status_code != 200:
        raise AssertionError(
            f"Test CSRF bootstrap failed with status "
            f"{csrf_response.status_code}."
        )
    client.headers.update(
        {"X-CSRF-Token": csrf_response.json()["csrf_token"]}
    )
