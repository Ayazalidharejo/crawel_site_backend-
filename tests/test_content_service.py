import json
import os
import unittest
from datetime import datetime, timezone

from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

os.environ["DATABASE_URL"] = "sqlite://"

from fastapi.testclient import TestClient

from app.db.base import Base
from app.db.session import get_db
from app.main import app
from app.models import Page, Website
from app.services.content_service import analyze_website_content
from app.services.crawler_service import extract_page_data
from auth_test_support import create_test_user, login_test_client


class ContentServiceTests(unittest.TestCase):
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
            domain="content.test",
            url="https://content.test/",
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

    def add_page(self, url: str, content: str) -> Page:
        page = Page(
            website_id=self.website.id,
            url=url,
            content=content,
            last_crawled_at=datetime.now(timezone.utc),
        )
        self.db.add(page)
        self.db.flush()
        return page

    def test_content_report_counts_thin_empty_duplicate_and_terms(self) -> None:
        duplicate_text = ("Product research offers useful comparisons. " * 45)
        self.add_page(
            "https://content.test/blog/article",
            duplicate_text,
        )
        self.add_page(
            "https://content.test/blog/copy",
            duplicate_text.upper(),
        )
        self.add_page("https://content.test/empty", "   ")
        self.db.commit()

        response = self.client.get(
            f"/api/v1/websites/{self.website.id}/content"
        )
        report = response.json()

        self.assertEqual(response.status_code, 200)
        self.assertEqual(report["summary"]["total_pages_analyzed"], 3)
        self.assertEqual(report["summary"]["empty_pages"], 1)
        self.assertEqual(report["summary"]["thin_pages"], 2)
        self.assertEqual(report["summary"]["duplicate_content_groups"], 1)
        self.assertEqual(report["duplicate_content"][0]["count"], 2)
        self.assertEqual(
            report["page_results"][0]["content_type"],
            "article_candidate",
        )
        self.assertEqual(report["page_results"][0]["freshness_status"], "unknown")
        self.assertTrue(report["page_results"][0]["frequent_terms"])
        self.assertIsNone(report["page_results"][0]["source_modified_at"])
        self.assertEqual(
            report["language_detection"]["status"],
            "unavailable",
        )
        json.dumps(report)

    def test_main_extraction_prefers_main_or_article_content(self) -> None:
        extracted = extract_page_data(
            (
                "<html><body><nav>Navigation-only words</nav>"
                "<main><h1>Main heading</h1><p>Main content words.</p></main>"
                "</body></html>"
            ),
            "https://content.test/article",
            "content.test",
        )

        self.assertIn("Main content words", extracted["content"])
        self.assertNotIn("Navigation-only", extracted["content"])

    def test_empty_and_missing_website_responses(self) -> None:
        empty_report = analyze_website_content(self.db, self.website.id)
        missing_response = self.client.get(
            "/api/v1/websites/999999/content"
        )

        self.assertEqual(empty_report["summary"]["total_pages_analyzed"], 0)
        self.assertEqual(empty_report["page_results"], [])
        self.assertEqual(missing_response.status_code, 404)


if __name__ == "__main__":
    unittest.main()
