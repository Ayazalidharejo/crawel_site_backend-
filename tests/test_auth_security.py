import os
import unittest
from unittest.mock import patch

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

os.environ["DATABASE_URL"] = "sqlite://"

from fastapi.testclient import TestClient

from app.core.config import settings
from app.db.base import Base
from app.db.session import get_db
from app.main import app
from app.models import User, Website


class AuthenticationSecurityTests(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        Base.metadata.create_all(self.engine)
        self.db = Session(self.engine)
        self.previous_db_override = app.dependency_overrides.get(get_db)
        app.dependency_overrides[get_db] = self.override_get_db
        self.client = TestClient(app)

    def tearDown(self) -> None:
        if self.previous_db_override is None:
            app.dependency_overrides.pop(get_db, None)
        else:
            app.dependency_overrides[get_db] = self.previous_db_override
        self.db.close()
        Base.metadata.drop_all(self.engine)
        self.engine.dispose()

    def override_get_db(self):
        yield self.db

    def register(
        self,
        client: TestClient,
        email: str,
        password: str = "correct-horse-battery-staple",
    ):
        return client.post(
            "/api/v1/auth/register",
            json={"email": email, "password": password},
        )

    def login(
        self,
        client: TestClient,
        email: str,
        password: str = "correct-horse-battery-staple",
    ) -> str:
        response = client.post(
            "/api/v1/auth/login",
            json={"email": email, "password": password},
        )
        if response.status_code != 200:
            raise AssertionError(f"Login failed: {response.status_code}")
        self.login_response = response
        return client.get("/api/v1/auth/csrf").json()["csrf_token"]

    def test_password_hash_cookie_session_csrf_and_logout(self) -> None:
        registration = self.register(self.client, "one@example.test")
        self.assertEqual(registration.status_code, 201)
        self.assertNotIn("password_hash", registration.json())

        user = self.db.scalar(
            select(User).where(User.email == "one@example.test")
        )
        self.assertIsNotNone(user)
        self.assertNotIn(
            "correct-horse-battery-staple",
            user.password_hash,
        )
        self.assertTrue(user.password_hash.startswith("pbkdf2_sha256$"))

        csrf_token = self.login(self.client, "one@example.test")
        cookie = self.client.cookies.get("getidea_session")
        self.assertTrue(cookie)
        set_cookie = self.login_response.headers.get("set-cookie", "")
        self.assertIn("httponly", set_cookie.casefold())
        self.assertEqual(
            self.client.get("/api/v1/auth/me").json()["email"],
            "one@example.test",
        )

        no_csrf = self.client.post(
            "/api/v1/websites",
            json={"url": "https://owned.test"},
        )
        created = self.client.post(
            "/api/v1/websites",
            json={"url": "https://owned.test"},
            headers={"X-CSRF-Token": csrf_token},
        )
        self.assertEqual(no_csrf.status_code, 403)
        self.assertEqual(created.status_code, 201)

        logout = self.client.post(
            "/api/v1/auth/logout",
            headers={"X-CSRF-Token": csrf_token},
        )
        self.assertEqual(logout.status_code, 200)
        self.assertEqual(self.client.get("/api/v1/auth/me").status_code, 401)

    def test_websites_are_isolated_by_owner(self) -> None:
        self.register(self.client, "owner-a@example.test")
        token_a = self.login(self.client, "owner-a@example.test")
        created = self.client.post(
            "/api/v1/websites",
            json={"url": "https://private.test"},
            headers={"X-CSRF-Token": token_a},
        )
        website_id = created.json()["id"]

        second_client = TestClient(app)
        self.register(second_client, "owner-b@example.test")
        token_b = self.login(second_client, "owner-b@example.test")
        self.assertEqual(
            second_client.get(
                f"/api/v1/websites/{website_id}"
            ).status_code,
            404,
        )
        self.assertEqual(
            second_client.get("/api/v1/websites").json()["total"],
            0,
        )
        self.assertEqual(
            second_client.post(
                "/api/v1/websites",
                json={"url": "https://private.test"},
                headers={"X-CSRF-Token": token_b},
            ).status_code,
            409,
        )

    def test_login_errors_are_generic_and_rate_limited(self) -> None:
        self.register(self.client, "limited@example.test")
        with patch.object(settings, "AUTH_RATE_LIMIT_ATTEMPTS", 2):
            first = self.client.post(
                "/api/v1/auth/login",
                json={
                    "email": "limited@example.test",
                    "password": "incorrect-password",
                },
            )
            second = self.client.post(
                "/api/v1/auth/login",
                json={
                    "email": "limited@example.test",
                    "password": "incorrect-password",
                },
            )
            third = self.client.post(
                "/api/v1/auth/login",
                json={
                    "email": "limited@example.test",
                    "password": "incorrect-password",
                },
            )

        self.assertEqual(first.status_code, 401)
        self.assertEqual(second.status_code, 401)
        self.assertEqual(first.json(), second.json())
        self.assertEqual(third.status_code, 429)


if __name__ == "__main__":
    unittest.main()
