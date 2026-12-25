import json
import unittest
from datetime import datetime, timezone

from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.db.base import Base
from app.models import Page, Website
from app.services.crawler_service import extract_page_data
from app.services.seo_service import (
    ISSUE_SEVERITIES,
    SEO_CHECK_WEIGHTS,
    analyze_website_seo,
)


class SEOServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        Base.metadata.create_all(self.engine)
        self.db = Session(self.engine)
        self.website = Website(
            domain="example.com",
            url="https://example.com/",
        )
        self.db.add(self.website)
        self.db.commit()

    def tearDown(self) -> None:
        self.db.close()
        Base.metadata.drop_all(self.engine)
        self.engine.dispose()

    def add_page(self, path: str, **overrides: object) -> Page:
        page_data: dict[str, object] = {
            "website_id": self.website.id,
            "url": f"https://example.com/{path}",
            "title": f"Useful page title about {path} content",
            "meta_description": (
                f"This detailed description explains the {path} page and "
                "provides helpful information for visitors and search users."
            ),
            "content": "Page content",
            "http_status": 200,
            "h1_count": 1,
            "canonical_url": f"https://example.com/{path}",
            "robots_directives": "index, follow",
            "og_title": f"Share {path}",
            "og_description": f"Social description for {path}",
            "og_image": f"https://example.com/{path}.png",
            "image_count": 2,
            "images_missing_alt": 0,
            "images_empty_alt": 0,
            "heading_structure": [
                {"tag": "h1", "text": f"{path} main heading"},
                {"tag": "h2", "text": "Details"},
            ],
            "last_crawled_at": datetime.now(timezone.utc),
        }
        page_data.update(overrides)
        page = Page(**page_data)
        self.db.add(page)
        self.db.flush()
        return page

    def analyze(self) -> dict:
        self.db.commit()
        return analyze_website_seo(self.db, self.website.id)

    def findings_for(self, report: dict, url: str) -> list[dict]:
        page_result = next(
            item for item in report["page_results"] if item["url"] == url
        )
        return page_result["findings"]

    def test_detects_duplicate_titles_descriptions_and_canonicals(self) -> None:
        shared = "https://example.com/preferred"
        first = self.add_page(
            "first",
            title="A shared title that is long enough",
            meta_description=(
                "A shared description with enough detail to satisfy the "
                "recommended description length."
            ),
            canonical_url=shared,
        )
        second = self.add_page(
            "second",
            title="  A shared title   that is long enough ",
            meta_description=(
                " A shared description with enough detail to satisfy the "
                "recommended description length. "
            ),
            canonical_url=shared,
        )
        self.add_page("third")

        report = self.analyze()

        self.assertEqual(report["duplicate_metadata"]["titles"][0]["count"], 2)
        self.assertEqual(
            set(report["duplicate_metadata"]["titles"][0]["affected_urls"]),
            {first.url, second.url},
        )
        self.assertEqual(
            report["duplicate_metadata"]["meta_descriptions"][0]["count"],
            2,
        )
        self.assertEqual(
            report["duplicate_metadata"]["canonical_urls"][0]["count"],
            2,
        )
        self.assertIn(
            "title-duplicate",
            {issue["issue_code"] for issue in self.findings_for(report, first.url)},
        )

    def test_title_and_description_length_and_empty_checks(self) -> None:
        missing = self.add_page(
            "missing-title",
            title=None,
            meta_description="",
        )
        empty = self.add_page("empty-title", title="   ")
        short = self.add_page(
            "short",
            title="Tiny",
            meta_description="Too short",
        )
        long = self.add_page(
            "long",
            title="T" * 75,
            meta_description="D" * 180,
        )

        report = self.analyze()

        codes_by_url = {
            page["url"]: {item["issue_code"] for item in page["findings"]}
            for page in report["page_results"]
        }
        self.assertIn("title-missing", codes_by_url[missing.url])
        self.assertIn("meta-description-missing", codes_by_url[missing.url])
        self.assertIn("title-empty", codes_by_url[empty.url])
        self.assertIn("title-too-short", codes_by_url[short.url])
        self.assertIn("meta-description-too-short", codes_by_url[short.url])
        self.assertIn("title-too-long", codes_by_url[long.url])
        self.assertIn("meta-description-too-long", codes_by_url[long.url])

    def test_heading_h1_hierarchy_and_robots_findings(self) -> None:
        missing_h1 = self.add_page(
            "no-h1",
            h1_count=0,
            heading_structure=[],
            robots_directives="noindex, nofollow, index, follow",
        )
        multiple_h1 = self.add_page(
            "multiple-h1",
            h1_count=2,
            heading_structure=[
                {"tag": "h1", "text": "First"},
                {"tag": "h3", "text": "Skipped level"},
            ],
        )

        report = self.analyze()
        missing_codes = {
            issue["issue_code"] for issue in self.findings_for(report, missing_h1.url)
        }
        multiple_codes = {
            issue["issue_code"] for issue in self.findings_for(report, multiple_h1.url)
        }

        self.assertTrue(
            {
                "h1-missing",
                "heading-structure-missing",
                "robots-noindex",
                "robots-nofollow",
                "robots-conflict",
            }.issubset(missing_codes)
        )
        self.assertTrue(
            {"h1-multiple", "heading-hierarchy-skip"}.issubset(multiple_codes)
        )
        self.assertEqual(ISSUE_SEVERITIES["robots-noindex"], "warning")

    def test_canonical_validation_and_missing_is_informational(self) -> None:
        missing = self.add_page("canonical-missing", canonical_url=None)
        invalid = self.add_page("canonical-invalid", canonical_url="javascript:alert(1)")
        external = self.add_page(
            "canonical-external",
            canonical_url="https://other.example/path",
        )

        report = self.analyze()
        missing_issue = next(
            issue
            for issue in self.findings_for(report, missing.url)
            if issue["issue_code"] == "canonical-missing"
        )

        self.assertEqual(missing_issue["severity"], "informational")
        self.assertIn(
            "canonical-invalid",
            {issue["issue_code"] for issue in self.findings_for(report, invalid.url)},
        )
        self.assertIn(
            "canonical-cross-domain",
            {issue["issue_code"] for issue in self.findings_for(report, external.url)},
        )

    def test_image_alt_counts_separate_missing_and_empty_values(self) -> None:
        page = self.add_page(
            "images",
            image_count=4,
            images_missing_alt=3,
            images_empty_alt=2,
        )
        report = self.analyze()
        result = next(item for item in report["page_results"] if item["url"] == page.url)
        issue_codes = {item["issue_code"] for item in result["findings"]}

        self.assertEqual(result["images_missing_alt_attribute"], 1)
        self.assertEqual(result["images_empty_alt"], 2)
        self.assertEqual(result["image_count"], 4)
        self.assertIn("image-alt-missing", issue_codes)
        self.assertIn("image-alt-empty", issue_codes)

    def test_crawler_extracts_empty_alt_count_without_changing_aggregate(self) -> None:
        extracted = extract_page_data(
            (
                "<html><body><h1>Title</h1><img><img alt=''>"
                "<img alt='   '><img alt='descriptive'></body></html>"
            ),
            "https://example.com/images",
            "example.com",
        )

        self.assertEqual(extracted["images_missing_alt"], 3)
        self.assertEqual(extracted["images_empty_alt"], 2)

    def test_http_statuses_are_severity_coded_without_claiming_redirect_chains(self) -> None:
        not_found = self.add_page("not-found", http_status=404)
        redirect = self.add_page("redirect", http_status=302)
        report = self.analyze()

        not_found_issue = next(
            issue
            for issue in self.findings_for(report, not_found.url)
            if issue["issue_code"] == "http-status-error"
        )
        redirect_issue = next(
            issue
            for issue in self.findings_for(report, redirect.url)
            if issue["issue_code"] == "http-redirect-status"
        )

        self.assertEqual(not_found_issue["severity"], "critical")
        self.assertEqual(redirect_issue["severity"], "warning")
        self.assertNotIn("chain", redirect_issue["description"].lower())

    def test_weighted_score_and_severity_are_transparent(self) -> None:
        missing_title = self.add_page("no-title", title=None)
        healthy = self.add_page("healthy")
        report = self.analyze()

        title_issue = next(
            issue
            for issue in self.findings_for(report, missing_title.url)
            if issue["issue_code"] == "title-missing"
        )
        expected_penalty = sum(
            SEO_CHECK_WEIGHTS[issue["issue_code"]]
            for page in report["page_results"]
            for issue in page["findings"]
        )
        expected_score = round(
            max(0, 100 - expected_penalty / report["summary"]["total_pages_analyzed"]),
            2,
        )

        self.assertEqual(title_issue["severity"], "critical")
        self.assertEqual(report["seo_health_score"], expected_score)
        self.assertEqual(report["summary"]["seo_health_score"], expected_score)
        self.assertEqual(report["issue_breakdown"]["total"], report["summary"]["total_issues"])
        self.assertTrue(report["scoring_methodology"]["weights"])
        self.assertIn("not a Google", report["scoring_methodology"]["interpretation"])
        self.assertLess(
            next(page for page in report["page_results"] if page["url"] == missing_title.url)[
                "page_score"
            ],
            next(page for page in report["page_results"] if page["url"] == healthy.url)[
                "page_score"
            ],
        )

    def test_legacy_image_data_is_reported_without_false_separation(self) -> None:
        page = self.add_page(
            "legacy-images",
            images_missing_alt=2,
            images_empty_alt=None,
        )
        report = self.analyze()
        result = next(item for item in report["page_results"] if item["url"] == page.url)

        self.assertIsNone(result["images_empty_alt"])
        self.assertIsNone(result["images_missing_alt_attribute"])
        self.assertIn(
            "image-alt-legacy-unknown",
            {issue["issue_code"] for issue in result["findings"]},
        )

    def test_empty_site_has_an_unscored_zero_score(self) -> None:
        report = self.analyze()

        self.assertEqual(report["seo_health_score"], 0)
        self.assertEqual(report["summary"]["score_status"], "insufficient_data")
        self.assertEqual(report["page_results"], [])
        self.assertEqual(report["issue_breakdown"]["total"], 0)

    def test_missing_website_raises_value_error(self) -> None:
        with self.assertRaisesRegex(ValueError, "Website not found"):
            analyze_website_seo(self.db, 999999)

    def test_report_is_json_serializable_and_legacy_fields_remain(self) -> None:
        self.add_page("json", title=None)
        report = self.analyze()

        json.dumps(report)
        self.assertIn("pages", report)
        self.assertIn("seo_health_percentage", report["summary"])
        self.assertEqual(
            set(report["pages"][0]),
            {
                "page_id",
                "url",
                "title",
                "score_status",
                "issue_count",
                "issues",
                "recommendations",
            },
        )
        self.assertIn("affected_url", report["page_results"][0]["findings"][0])
        self.assertIn(
            "recommended_fix",
            report["page_results"][0]["findings"][0],
        )

    def test_thousand_pages_use_two_select_queries(self) -> None:
        pages = [
            Page(
                website_id=self.website.id,
                url=f"https://example.com/page-{index}",
                title=f"Unique page title {index} with enough characters",
                meta_description=(
                    f"Unique description for page {index} contains enough "
                    "information to satisfy the expected meta description length."
                ),
                http_status=200,
                h1_count=1,
                canonical_url=f"https://example.com/page-{index}",
                robots_directives="index, follow",
                og_title=f"Share page {index}",
                og_description=f"Social description for page {index}",
                og_image=f"https://example.com/page-{index}.png",
                image_count=0,
                images_missing_alt=0,
                images_empty_alt=0,
                heading_structure=[{"tag": "h1", "text": f"Page {index}"}],
                last_crawled_at=datetime.now(timezone.utc),
            )
            for index in range(1000)
        ]
        self.db.add_all(pages)
        self.db.commit()
        website_id = self.website.id
        self.db.expunge_all()

        select_count = 0

        def count_selects(
            connection: object,
            cursor: object,
            statement: str,
            parameters: object,
            context: object,
            executemany: bool,
        ) -> None:
            nonlocal select_count
            if statement.lstrip().upper().startswith("SELECT"):
                select_count += 1

        event.listen(self.engine, "before_cursor_execute", count_selects)
        try:
            report = analyze_website_seo(self.db, website_id)
        finally:
            event.remove(self.engine, "before_cursor_execute", count_selects)

        self.assertEqual(len(report["page_results"]), 1000)
        self.assertEqual(select_count, 2)


if __name__ == "__main__":
    unittest.main()
