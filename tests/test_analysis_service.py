import json
import os
import unittest
from datetime import datetime, timezone
from unittest.mock import patch

from sqlalchemy import create_engine, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.db.base import Base
from app.models import Analysis, Page, Website
from app.services import analysis_service
from app.services.seo_service import analyze_website_seo

os.environ["DATABASE_URL"] = "sqlite://"

from fastapi.testclient import TestClient

from app.db.session import get_db
from app.main import app
from auth_test_support import create_test_user, login_test_client


class AnalysisServiceTests(unittest.TestCase):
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
        self.website = Website(
            domain="example.com",
            url="https://example.com",
            owner_user_id=self.user.id,
        )
        self.db.add(self.website)
        self.db.flush()

        self.page = Page(
            website_id=self.website.id,
            url=self.website.url,
            last_crawled_at=datetime.now(timezone.utc),
        )
        self.db.add(self.page)
        self.db.commit()
        login_test_client(self.client)

    def override_get_db(self):
        yield self.db

    def tearDown(self) -> None:
        if self.previous_db_override is None:
            app.dependency_overrides.pop(get_db, None)
        else:
            app.dependency_overrides[get_db] = self.previous_db_override

        self.db.close()
        Base.metadata.drop_all(self.engine)
        self.engine.dispose()

    def test_analysis_saves_seo_findings_and_preserves_history(self) -> None:
        first_result = analysis_service.analyze_website(
            self.db,
            self.website.id,
        )
        first_findings = first_result["findings"]
        seo_analysis = first_findings["seo_analysis"]
        seo_summary = seo_analysis["summary"]
        content_analysis = first_findings["content_analysis"]

        self.assertEqual(first_result["version"], 1)
        self.assertEqual(seo_summary["total_pages_analyzed"], 1)
        self.assertEqual(seo_summary["pages_with_issues"], 1)
        self.assertEqual(seo_summary["healthy_pages"], 0)
        self.assertGreater(seo_summary["total_issues"], 0)
        self.assertEqual(seo_summary["seo_health_percentage"], 0)
        self.assertEqual(content_analysis["summary"]["total_pages_analyzed"], 1)
        self.assertEqual(content_analysis["summary"]["empty_pages"], 1)
        self.assertTrue(seo_analysis["pages"][0]["issues"])
        self.assertTrue(seo_analysis["pages"][0]["recommendations"])
        self.assertIn("not a search engine ranking", first_result["summary"])
        json.dumps(first_findings)

        saved_first = analysis_service.get_analysis_by_id(
            self.db,
            self.website.id,
            first_result["analysis_id"],
        )
        self.assertEqual(saved_first["findings"], first_findings)

        separate_seo_result = analyze_website_seo(
            self.db,
            self.website.id,
        )
        self.assertEqual(separate_seo_result["summary"], seo_summary)

        second_result = analysis_service.analyze_website(
            self.db,
            self.website.id,
        )
        history = analysis_service.get_analysis_history(
            self.db,
            self.website.id,
        )

        self.assertEqual(second_result["version"], 2)
        self.assertEqual(history["total"], 2)
        self.assertEqual(
            [item["version"] for item in history["analyses"]],
            [2, 1],
        )
        self.assertEqual(
            analysis_service.get_analysis_by_id(
                self.db,
                self.website.id,
                first_result["analysis_id"],
            )["findings"],
            first_findings,
        )

    def test_analysis_history_detail_and_seo_endpoints(self) -> None:
        analyze_response = self.client.post(
            f"/api/v1/websites/{self.website.id}/analyze"
        )
        self.assertEqual(analyze_response.status_code, 200)

        analysis_data = analyze_response.json()
        self.assertIn("seo_analysis", analysis_data["findings"])
        self.assertIn("content_analysis", analysis_data["findings"])
        self.assertIn(
            "total_pages_analyzed",
            analysis_data["findings"]["seo_analysis"]["summary"],
        )
        self.assertTrue(
            analysis_data["findings"]["seo_analysis"]["pages"][0]["issues"]
        )

        history_response = self.client.get(
            f"/api/v1/websites/{self.website.id}/analyses"
        )
        self.assertEqual(history_response.status_code, 200)
        self.assertEqual(history_response.json()["total"], 1)

        detail_response = self.client.get(
            f"/api/v1/websites/{self.website.id}/analyses/"
            f"{analysis_data['analysis_id']}"
        )
        self.assertEqual(detail_response.status_code, 200)
        self.assertIn("seo_analysis", detail_response.json()["findings"])

        seo_response = self.client.get(
            f"/api/v1/websites/{self.website.id}/seo"
        )
        self.assertEqual(seo_response.status_code, 200)
        self.assertEqual(
            seo_response.json()["summary"]["total_pages_analyzed"],
            1,
        )

        missing_website_response = self.client.post(
            "/api/v1/websites/999999/analyze"
        )
        self.assertEqual(missing_website_response.status_code, 404)

    def test_seo_failure_rolls_back_analysis_record(self) -> None:
        with patch.object(
            analysis_service,
            "analyze_website_seo",
            side_effect=RuntimeError("SEO analysis failed."),
        ):
            with self.assertRaisesRegex(RuntimeError, "SEO analysis failed"):
                analysis_service.analyze_website(
                    self.db,
                    self.website.id,
                )

        analysis_count = self.db.scalar(
            select(func.count(Analysis.id))
        )
        self.assertEqual(analysis_count, 0)

    def test_analysis_version_comparison_tracks_report_changes(self) -> None:
        page_url = self.page.url
        first = Analysis(
            website_id=self.website.id,
            version=1,
            status="completed",
            findings={
                "technologies": [{"name": "React"}],
                "features": [{"name": "Search"}],
                "seo_analysis": {
                    "summary": {"seo_health_score": 60},
                    "page_results": [
                        {
                            "url": page_url,
                            "title": None,
                            "meta_description": "Old description",
                            "canonical_url": None,
                            "robots_directives": None,
                            "http_status": 200,
                            "findings": [
                                {
                                    "issue_code": "title-missing",
                                    "severity": "critical",
                                    "description": "Title missing",
                                    "affected_url": page_url,
                                    "recommended_fix": "Add a page title.",
                                }
                            ],
                        }
                    ],
                },
            },
        )
        second = Analysis(
            website_id=self.website.id,
            version=2,
            status="completed",
            findings={
                "technologies": [
                    {"name": "React"},
                    {"name": "WordPress"},
                ],
                "features": [{"name": "Booking"}],
                "seo_analysis": {
                    "summary": {"seo_health_score": 78},
                    "page_results": [
                        {
                            "url": page_url,
                            "title": "New title",
                            "meta_description": "New description",
                            "canonical_url": None,
                            "robots_directives": None,
                            "http_status": 200,
                            "findings": [
                                {
                                    "issue_code": "meta-description-missing",
                                    "severity": "warning",
                                    "description": "Description missing",
                                    "affected_url": page_url,
                                    "recommended_fix": "Add a description.",
                                }
                            ],
                        }
                    ],
                },
            },
        )
        self.db.add_all([first, second])
        self.db.commit()
        original_first_findings = json.loads(json.dumps(first.findings))

        response = self.client.get(
            f"/api/v1/websites/{self.website.id}/analyses/compare",
            params={"from_version": 1, "to_version": 2},
        )
        comparison = response.json()

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            [
                issue["issue_code"]
                for issue in comparison["issue_changes"]["newly_introduced"]
            ],
            ["meta-description-missing"],
        )
        self.assertEqual(
            [
                issue["issue_code"]
                for issue in comparison["issue_changes"]["resolved"]
            ],
            ["title-missing"],
        )
        self.assertEqual(
            comparison["technology_changes"]["added"],
            ["WordPress"],
        )
        self.assertEqual(
            comparison["feature_changes"]["removed"],
            ["Search"],
        )
        self.assertEqual(
            comparison["seo_score_change"]["delta"],
            18,
        )
        self.assertEqual(
            comparison["changed_metadata"][0]["changes"]["title"],
            {"previous": None, "current": "New title"},
        )
        self.assertEqual(first.findings, original_first_findings)
        json.dumps(comparison)

    def test_analysis_versions_are_unique_per_website(self) -> None:
        self.db.add(
            Analysis(
                website_id=self.website.id,
                version=1,
                status="completed",
                findings={},
            )
        )
        self.db.commit()
        self.db.add(
            Analysis(
                website_id=self.website.id,
                version=1,
                status="completed",
                findings={},
            )
        )

        with self.assertRaises(IntegrityError):
            self.db.commit()
        self.db.rollback()


if __name__ == "__main__":
    unittest.main()
