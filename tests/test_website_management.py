import os
import unittest

from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

os.environ["DATABASE_URL"] = "sqlite://"

from fastapi.testclient import TestClient

from app.db.base import Base
from app.db.session import get_db
from app.main import app
from auth_test_support import create_test_user, login_test_client


class WebsiteManagementAPITests(unittest.TestCase):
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
        self.user = create_test_user(self.db)
        login_test_client(self.client)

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

    def create_website(self, url: str) -> dict:
        response = self.client.post(
            "/api/v1/websites",
            json={"url": url},
        )
        self.assertIn(response.status_code, {200, 201})
        return response.json()

    def test_registration_duplicate_detection_and_validation(self) -> None:
        first = self.create_website("https://www.example.com/path")
        duplicate = self.client.post(
            "/api/v1/websites",
            json={"url": "http://example.com/another-path"},
        )
        invalid = self.client.post(
            "/api/v1/websites",
            json={"url": "file://example.com"},
        )

        self.assertEqual(first["domain"], "example.com")
        self.assertEqual(duplicate.status_code, 200)
        self.assertEqual(duplicate.json()["id"], first["id"])
        self.assertEqual(invalid.status_code, 422)

    def test_list_search_status_and_allowlisted_sort(self) -> None:
        first = self.create_website("https://alpha-example.test")
        second = self.create_website("https://beta-example.test")
        self.client.patch(
            f"/api/v1/websites/{second['id']}",
            json={"status": "inactive"},
        )

        response = self.client.get(
            "/api/v1/websites"
            "?page=1&limit=1&search=example&status=inactive"
            "&sort_by=domain&sort_order=asc"
        )
        invalid_sort = self.client.get(
            "/api/v1/websites?sort_by=password_hash"
        )
        invalid_status = self.client.get(
            "/api/v1/websites?status=unknown"
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["total"], 1)
        self.assertEqual(response.json()["items"][0]["id"], second["id"])
        self.assertEqual(response.json()["total_pages"], 1)
        self.assertEqual(invalid_sort.status_code, 422)
        self.assertEqual(invalid_status.status_code, 422)
        self.assertNotEqual(first["id"], second["id"])

    def test_update_metadata_url_status_and_conflict(self) -> None:
        first = self.create_website("https://first.example")
        second = self.create_website("https://second.example")

        updated = self.client.patch(
            f"/api/v1/websites/{first['id']}",
            json={
                "url": "https://first.example/products",
                "name": "First Site",
                "description": "Updated description",
                "status": "analyzed",
            },
        )
        conflict = self.client.patch(
            f"/api/v1/websites/{first['id']}",
            json={"url": "https://second.example/new-path"},
        )
        invalid_status = self.client.patch(
            f"/api/v1/websites/{first['id']}",
            json={"status": "unknown"},
        )

        self.assertEqual(updated.status_code, 200)
        self.assertEqual(updated.json()["url"], "https://first.example/products")
        self.assertEqual(updated.json()["name"], "First Site")
        self.assertEqual(updated.json()["status"], "analyzed")
        self.assertEqual(conflict.status_code, 409)
        self.assertEqual(invalid_status.status_code, 422)
        self.assertNotEqual(first["id"], second["id"])

    def test_read_and_delete_existing_website(self) -> None:
        website = self.create_website("https://delete-me.example")

        detail = self.client.get(f"/api/v1/websites/{website['id']}")
        deleted = self.client.delete(f"/api/v1/websites/{website['id']}")
        missing = self.client.get(f"/api/v1/websites/{website['id']}")

        self.assertEqual(detail.status_code, 200)
        self.assertIn("created_at", detail.json())
        self.assertEqual(deleted.status_code, 200)
        self.assertEqual(missing.status_code, 404)


if __name__ == "__main__":
    unittest.main()
