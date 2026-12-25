import json
import os
import unittest
from datetime import datetime, timezone
from unittest.mock import patch

from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

os.environ["DATABASE_URL"] = "sqlite://"

from fastapi.testclient import TestClient

from app.db.base import Base
from app.db.session import get_db
from app.main import app
from app.models import Page, Website
from auth_test_support import create_test_user, login_test_client


class DetectionMetadataTests(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        Base.metadata.create_all(self.engine)
        self.db = Session(self.engine)
        self.user = create_test_user(self.db)
        self.website = Website(
            domain="signals.test",
            url="https://signals.test/",
            owner_user_id=self.user.id,
        )
        self.db.add(self.website)
        self.db.commit()

        self.previous_db_override = app.dependency_overrides.get(get_db)
        app.dependency_overrides[get_db] = self.override_get_db
        self.client = TestClient(app)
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

    def test_technology_scan_returns_stored_evidence_and_timestamps(self) -> None:
        html = (
            '<html><script src="/wp-content/app.js"></script>'
            '<link href="/wp-includes/style.css"></html>'
        )
        with patch(
            "app.services.technology_service.fetch_html",
            return_value=(html, self.website.url, 200),
        ):
            response = self.client.post(
                f"/api/v1/websites/{self.website.id}/technologies"
            )

        payload = response.json()
        wordpress = next(
            item
            for item in payload["technology_details"]
            if item["name"] == "WordPress"
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(payload["technologies"], ["WordPress"])
        self.assertEqual(wordpress["confidence_level"], "corroborated")
        self.assertEqual(wordpress["detection_source"], "html_signature")
        self.assertEqual(len(wordpress["evidence"]), 2)
        self.assertIsNotNone(wordpress["first_detected_at"])
        self.assertIsNotNone(wordpress["last_detected_at"])
        json.dumps(payload)

    def test_feature_scan_returns_text_evidence_and_timestamps(self) -> None:
        page = Page(
            website_id=self.website.id,
            url=self.website.url,
            content="Book now. Reservation available. Check availability.",
            last_crawled_at=datetime.now(timezone.utc),
        )
        self.db.add(page)
        self.db.commit()

        response = self.client.post(
            f"/api/v1/websites/{self.website.id}/features"
        )
        payload = response.json()
        booking = next(
            item
            for item in payload["feature_details"]
            if item["name"] == "Booking / Reservation"
        )

        self.assertEqual(response.status_code, 200)
        self.assertIn("Booking / Reservation", payload["features"])
        self.assertEqual(
            booking["detection_source"],
            "stored_page_text_signature",
        )
        self.assertEqual(booking["confidence_level"], "corroborated")
        self.assertGreaterEqual(len(booking["evidence"]), 2)
        self.assertEqual(booking["source_page_id"], page.id)
        self.assertIsNotNone(booking["first_detected_at"])
        self.assertIsNotNone(booking["last_detected_at"])
        json.dumps(payload)


if __name__ == "__main__":
    unittest.main()
