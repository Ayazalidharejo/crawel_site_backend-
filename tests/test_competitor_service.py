import json
import os
import unittest

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

os.environ["DATABASE_URL"] = "sqlite://"

from fastapi.testclient import TestClient

from app.db.base import Base
from app.db.session import get_db
from app.main import app
from app.models import Analysis, Website
from app.models.website_competitor import WebsiteCompetitor
from auth_test_support import create_test_user, login_test_client


class CompetitorServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        Base.metadata.create_all(self.engine)
        self.db = Session(self.engine)
        self.user = create_test_user(self.db)
        self.primary = Website(
            domain="primary.test",
            url="https://primary.test/",
            owner_user_id=self.user.id,
        )
        self.db.add(self.primary)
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

    def add_analysis(
        self,
        website_id: int,
        version: int,
        pages: int,
        technologies: list[str],
        features: list[str],
        seo_health: int,
    ) -> Analysis:
        report = Analysis(
            website_id=website_id,
            version=version,
            status="completed",
            findings={
                "pages": {
                    "total_pages": pages,
                    "crawled_pages": pages,
                },
                "technologies": [
                    {"name": name} for name in technologies
                ],
                "features": [{"name": name} for name in features],
                "seo_analysis": {
                    "summary": {
                        "seo_health_percentage": seo_health,
                        "seo_health_score": seo_health,
                    }
                },
                "content_analysis": {
                    "summary": {
                        "total_pages_analyzed": pages,
                        "thin_pages": 1,
                        "empty_pages": 0,
                        "duplicate_content_groups": 0,
                    }
                },
                "internal_links": {"total_internal_links": pages * 2},
                "structure": {
                    "summary": {
                        "orphan_pages": 0,
                        "unreachable_pages": 0,
                        "maximum_depth": 3,
                    }
                },
            },
            summary=f"Version {version} for {pages} pages",
        )
        self.db.add(report)
        self.db.commit()
        return report

    def test_registration_is_normalized_idempotent_and_isolated(self) -> None:
        create_response = self.client.post(
            f"/api/v1/websites/{self.primary.id}/competitors",
            json={
                "url": "https://www.rival.test/pricing?campaign=summer",
                "name": "Rival",
            },
        )
        duplicate_response = self.client.post(
            f"/api/v1/websites/{self.primary.id}/competitors",
            json={"url": "https://rival.test/"},
        )

        self.assertEqual(create_response.status_code, 201)
        self.assertEqual(duplicate_response.status_code, 200)
        first = create_response.json()["competitor"]
        second = duplicate_response.json()["competitor"]
        self.assertEqual(first["id"], second["id"])
        self.assertEqual(first["domain"], "rival.test")
        self.assertEqual(
            self.db.scalar(
                select(WebsiteCompetitor.competitor_website_id)
            ),
            first["id"],
        )
        self.assertEqual(
            self.client.post(
                f"/api/v1/websites/{self.primary.id}/competitors",
                json={"url": "https://primary.test"},
            ).status_code,
            422,
        )

    def test_comparison_uses_latest_saved_reports_and_finds_gaps(self) -> None:
        create_response = self.client.post(
            f"/api/v1/websites/{self.primary.id}/competitors",
            json={"url": "https://rival.test"},
        )
        competitor_id = create_response.json()["competitor"]["id"]
        self.add_analysis(
            self.primary.id,
            1,
            4,
            ["React"],
            ["Search Functionality"],
            70,
        )
        self.add_analysis(
            self.primary.id,
            2,
            5,
            ["React"],
            ["Search Functionality"],
            72,
        )
        self.add_analysis(
            competitor_id,
            1,
            8,
            ["React", "WordPress"],
            ["Search Functionality", "Booking / Reservation"],
            88,
        )

        compare_response = self.client.get(
            f"/api/v1/websites/{self.primary.id}/competitors/compare",
            params={"competitor_ids": competitor_id},
        )
        report_response = self.client.get(
            f"/api/v1/websites/{self.primary.id}/competitors/{competitor_id}"
        )
        comparison = compare_response.json()

        self.assertEqual(compare_response.status_code, 200)
        self.assertEqual(report_response.status_code, 200)
        self.assertEqual(comparison["primary"]["analysis"]["version"], 2)
        self.assertEqual(comparison["primary"]["metrics"]["page_count"], 5)
        self.assertEqual(
            comparison["competitors"][0]["metrics"]["page_count"],
            8,
        )
        self.assertEqual(
            comparison["comparisons"]["seo_audit_health"]["primary"],
            72,
        )
        self.assertEqual(
            comparison["comparisons"]["technologies"][0][
                "competitor_has_not_primary"
            ],
            ["WordPress"],
        )
        self.assertEqual(
            comparison["comparisons"]["features"][0][
                "competitor_has_not_primary"
            ],
            ["Booking / Reservation"],
        )
        self.assertTrue(
            any(
                finding["code"] == "competitor_feature_not_detected"
                for finding in comparison["findings"]
            )
        )
        self.assertEqual(
            report_response.json()["findings"]["pages"]["total_pages"],
            8,
        )
        json.dumps(comparison)
        json.dumps(report_response.json())

    def test_unanalyzed_competitor_has_unknown_metrics_and_unlink_preserves_it(
        self,
    ) -> None:
        response = self.client.post(
            f"/api/v1/websites/{self.primary.id}/competitors",
            json={"url": "https://unscanned.test"},
        )
        competitor_id = response.json()["competitor"]["id"]
        compare_response = self.client.get(
            f"/api/v1/websites/{self.primary.id}/competitors/compare"
        )
        self.assertIsNone(
            compare_response.json()["competitors"][0]["metrics"]
        )

        delete_response = self.client.delete(
            f"/api/v1/websites/{self.primary.id}/competitors/{competitor_id}"
        )
        self.assertEqual(delete_response.status_code, 204)
        self.assertIsNotNone(self.db.get(Website, competitor_id))
        self.assertIsNone(
            self.db.scalar(
                select(WebsiteCompetitor).where(
                    WebsiteCompetitor.competitor_website_id == competitor_id
                )
            )
        )


if __name__ == "__main__":
    unittest.main()
