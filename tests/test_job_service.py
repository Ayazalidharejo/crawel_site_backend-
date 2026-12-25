import os
import tempfile
import time
import unittest
from contextlib import contextmanager
from threading import Event
from unittest.mock import patch

import httpx
import httpcore
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

os.environ["DATABASE_URL"] = "sqlite://"

from fastapi.testclient import TestClient

from app.db.base import Base
from app.db.session import get_db
from app.main import app
from app.models import Analysis, AnalysisJob, CrawlHistory, Page, Website
from app.services.crawler_service import (
    _PublicPinnedTransport,
    RobotsDisallowedError,
    crawl_website,
    extract_page_data,
    fetch_html,
    fetch_sitemap_data,
)
from app.services.website_structure_service import analyze_website_structure
from auth_test_support import create_test_user, login_test_client


class JobServiceTests(unittest.TestCase):
    EMPTY_SITEMAP = {
        "status": "not_found",
        "locations": [],
        "page_urls": [],
        "error": None,
    }

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        database_path = os.path.join(self.temp_dir.name, "jobs.sqlite")
        self.engine = create_engine(
            f"sqlite:///{database_path}",
            connect_args={"check_same_thread": False},
        )
        Base.metadata.create_all(self.engine)
        with Session(self.engine) as db:
            self.user = create_test_user(db)
            self.website = Website(
                domain="jobs.test",
                url="https://jobs.test/",
                owner_user_id=self.user.id,
            )
            db.add(self.website)
            db.commit()
            db.refresh(self.website)
            self.website_id = self.website.id

        self.previous_db_override = app.dependency_overrides.get(get_db)
        app.dependency_overrides[get_db] = self.override_get_db
        self.client = TestClient(app)
        login_test_client(self.client)

    def tearDown(self) -> None:
        if self.previous_db_override is None:
            app.dependency_overrides.pop(get_db, None)
        else:
            app.dependency_overrides[get_db] = self.previous_db_override
        Base.metadata.drop_all(self.engine)
        self.engine.dispose()
        self.temp_dir.cleanup()

    def override_get_db(self):
        with Session(self.engine) as db:
            yield db

    def wait_for_terminal_job(self, job_id: int) -> dict:
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            response = self.client.get(
                f"/api/v1/websites/{self.website_id}/jobs/{job_id}"
            )
            self.assertEqual(response.status_code, 200)
            job = response.json()
            if job["status"] in {"completed", "failed", "cancelled"}:
                return job
            time.sleep(0.02)
        self.fail("Background job did not reach a terminal state in time.")

    def patched_session_factory(self):
        return patch(
            "app.services.job_service.SessionLocal",
            side_effect=lambda: Session(self.engine),
        )

    def test_analysis_job_completes_and_is_listed(self) -> None:
        with self.patched_session_factory():
            response = self.client.post(
                f"/api/v1/websites/{self.website_id}/jobs",
                json={"job_type": "analysis"},
            )
            self.assertEqual(response.status_code, 202)
            job_id = response.json()["id"]
            completed = self.wait_for_terminal_job(job_id)

        self.assertEqual(completed["status"], "completed")
        self.assertEqual(completed["progress"], 100)
        self.assertEqual(completed["result"]["analysis"]["version"], 1)
        self.assertEqual(
            self.client.get(
                f"/api/v1/websites/{self.website_id}/jobs"
            ).json()["total"],
            1,
        )
        with Session(self.engine) as db:
            self.assertEqual(
                db.scalar(
                    select(Analysis.version).where(
                        Analysis.website_id == self.website_id
                    )
                ),
                1,
            )

    def test_legacy_crawl_route_queues_job_without_crawling_inline(self) -> None:
        from app.api.v1.endpoints import websites

        queued_job = {
            "id": 42,
            "website_id": self.website_id,
            "job_type": "crawl",
            "status": "queued",
        }
        with patch.object(
            websites,
            "start_job",
            return_value={"created": True, "job": queued_job},
        ) as start_job, patch.object(
            websites,
            "crawl_website",
            side_effect=AssertionError("Crawl must not run in the API worker."),
            create=True,
        ):
            response = self.client.post(
                f"/api/v1/websites/{self.website_id}/crawl"
            )

        self.assertEqual(response.status_code, 202)
        self.assertEqual(response.json(), queued_job)
        start_job.assert_called_once()

    def test_active_job_deduplicates_and_crawl_can_be_cancelled(self) -> None:
        crawl_started = Event()

        def wait_for_cancellation(
            db,
            website,
            progress_callback=None,
            cancel_check=None,
        ):
            progress_callback(
                {
                    "pages_discovered": 1,
                    "pages_processed": 0,
                    "pages_failed": 0,
                    "pages_skipped": 0,
                    "progress": 10,
                    "progress_message": "Crawling website pages",
                }
            )
            crawl_started.set()
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline:
                if cancel_check():
                    return {
                        "cancelled": True,
                        "crawl_id": 1,
                        "pages_discovered": 1,
                        "pages_processed": 0,
                        "pages_skipped": 0,
                        "pages_remaining": 1,
                    }
                time.sleep(0.02)
            raise TimeoutError("Cancellation request was not observed.")

        with self.patched_session_factory(), patch(
            "app.services.job_service.crawl_website",
            side_effect=wait_for_cancellation,
        ):
            first_response = self.client.post(
                f"/api/v1/websites/{self.website_id}/jobs",
                json={"job_type": "crawl"},
            )
            self.assertEqual(first_response.status_code, 202)
            job_id = first_response.json()["id"]
            self.assertTrue(crawl_started.wait(2))

            duplicate_response = self.client.post(
                f"/api/v1/websites/{self.website_id}/jobs",
                json={"job_type": "full"},
            )
            self.assertEqual(duplicate_response.status_code, 200)
            self.assertEqual(duplicate_response.json()["id"], job_id)

            cancel_response = self.client.post(
                f"/api/v1/websites/{self.website_id}/jobs/{job_id}/cancel"
            )
            self.assertEqual(cancel_response.status_code, 200)
            cancelled = self.wait_for_terminal_job(job_id)

        self.assertEqual(cancelled["status"], "cancelled")
        self.assertTrue(cancelled["cancel_requested"])
        self.assertEqual(cancelled["pages_discovered"], 1)

    def test_job_status_cannot_be_read_through_another_website(self) -> None:
        response = self.client.get(
            "/api/v1/websites/999999/jobs/1"
        )
        self.assertEqual(response.status_code, 404)

    def test_crawler_reports_progress_and_records_cancellation(self) -> None:
        progress = []
        html = (
            "<html><head><title>Home</title></head>"
            "<body><main><h1>Home</h1><p>Home content.</p></main></body></html>"
        )
        with Session(self.engine) as db:
            website = db.get(Website, self.website_id)
            with patch(
                "app.services.crawler_service.fetch_html",
                return_value=(html, website.url, 200),
            ), patch(
                "app.services.crawler_service.fetch_robots_txt",
                return_value=("", "not_found"),
            ), patch(
                "app.services.crawler_service.fetch_sitemap_data",
                return_value=self.EMPTY_SITEMAP,
            ), patch("app.services.crawler_service.REQUEST_DELAY", 0):
                result = crawl_website(
                    db,
                    website,
                    progress_callback=progress.append,
                    cancel_check=lambda: False,
                )

            self.assertFalse(result["cancelled"])
            self.assertEqual(result["pages_processed"], 1)
            self.assertEqual(progress[-1]["pages_processed"], 1)
            self.assertEqual(progress[-1]["pages_failed"], 0)
            self.assertEqual(progress[-1]["pages_skipped"], 0)

            with patch(
                "app.services.crawler_service.fetch_robots_txt",
                return_value=("", "not_found"),
            ), patch(
                "app.services.crawler_service.fetch_sitemap_data",
                return_value=self.EMPTY_SITEMAP,
            ), patch(
                "app.services.crawler_service.fetch_html",
                side_effect=AssertionError("Cancelled crawl fetched a page."),
            ):
                cancelled = crawl_website(
                    db,
                    website,
                    cancel_check=lambda: True,
                )

            self.assertTrue(cancelled["cancelled"])
            self.assertFalse(cancelled["success"])
            histories = db.scalars(
                select(CrawlHistory)
                .where(CrawlHistory.website_id == self.website_id)
                .order_by(CrawlHistory.id)
            ).all()
            self.assertEqual(histories[-1].status, "cancelled")

    def test_crawler_skips_disallowed_pages_and_tracks_count(self) -> None:
        progress = []
        html = (
            "<html><head><title>Home</title></head><body>"
            "<main><h1>Home</h1><a href='/private'>Private</a></main>"
            "</body></html>"
        )
        with Session(self.engine) as db:
            website = db.get(Website, self.website_id)
            with patch(
                "app.services.crawler_service.fetch_robots_txt",
                return_value=(
                    "User-agent: *\nDisallow: /private",
                    "available",
                ),
            ), patch(
                "app.services.crawler_service.fetch_sitemap_data",
                return_value=self.EMPTY_SITEMAP,
            ), patch(
                "app.services.crawler_service.fetch_html",
                return_value=(html, website.url, 200),
            ) as fetch_html, patch(
                "app.services.crawler_service.REQUEST_DELAY",
                0,
            ):
                result = crawl_website(
                    db,
                    website,
                    progress_callback=progress.append,
                    cancel_check=lambda: False,
                )

            self.assertEqual(result["pages_processed"], 1)
            self.assertEqual(result["pages_skipped"], 1)
            self.assertEqual(result["robots_status"], "available")
            self.assertEqual(
                result["robots_disallowed_urls"],
                ["https://jobs.test/private"],
            )
            fetch_html.assert_called_once()
            self.assertEqual(progress[-1]["pages_skipped"], 1)
            history = db.get(CrawlHistory, result["crawl_id"])
            self.assertEqual(history.pages_skipped, 1)
            self.assertEqual(history.robots_status, "available")

    def test_crawler_records_http_failures_for_structure_analysis(self) -> None:
        html = (
            "<html><head><title>Home</title></head><body>"
            "<main><h1>Home</h1><a href='/missing'>Missing page</a></main>"
            "</body></html>"
        )
        response = httpx.Response(
            404,
            request=httpx.Request("GET", "https://jobs.test/missing"),
        )

        def fake_fetch(url, url_allowed=None):
            if url.endswith("/missing"):
                raise httpx.HTTPStatusError(
                    "404 Not Found",
                    request=response.request,
                    response=response,
                )
            return html, url, 200

        with Session(self.engine) as db:
            website = db.get(Website, self.website_id)
            with patch(
                "app.services.crawler_service.fetch_robots_txt",
                return_value=("", "not_found"),
            ), patch(
                "app.services.crawler_service.fetch_sitemap_data",
                return_value=self.EMPTY_SITEMAP,
            ), patch(
                "app.services.crawler_service.fetch_html",
                side_effect=fake_fetch,
            ), patch(
                "app.services.crawler_service.REQUEST_DELAY",
                0,
            ):
                result = crawl_website(
                    db,
                    website,
                    cancel_check=lambda: False,
                )

            self.assertEqual(result["pages_failed"], 1)
            self.assertEqual(result["pages_processed"], 1)
            history = db.get(CrawlHistory, result["crawl_id"])
            self.assertEqual(history.pages_failed, 1)
            missing_page = db.scalar(
                select(Page).where(
                    Page.website_id == self.website_id,
                    Page.url == "https://jobs.test/missing",
                )
            )
            self.assertEqual(missing_page.http_status, 404)
            structure = analyze_website_structure(db, website)
            self.assertEqual(structure["summary"]["failed_pages"], 1)
            self.assertEqual(
                structure["summary"]["broken_internal_links"],
                1,
            )

    def test_crawler_extracts_social_structured_and_external_metadata(self) -> None:
        page_data = extract_page_data(
            """
            <html><head>
              <meta name="twitter:card" content="summary_large_image">
              <meta name="twitter:title" content="A title">
              <script type="application/ld+json">
                {"@context":"https://schema.org","@type":"Article"}
              </script>
              <script type="application/ld+json">{invalid}</script>
            </head><body><main>
              <img src="/photo.jpg" alt="Photo">
              <img src="/decorative.png" alt="">
              <a href="https://outside.example/resource">External</a>
            </main></body></html>
            """,
            "https://jobs.test/",
            "jobs.test",
        )

        self.assertEqual(page_data["twitter_card"], "summary_large_image")
        self.assertEqual(page_data["twitter_title"], "A title")
        self.assertEqual(page_data["structured_data_types"], ["Article"])
        self.assertEqual(page_data["structured_data_invalid_count"], 1)
        self.assertEqual(page_data["images"][0]["alt"], "Photo")
        self.assertFalse(page_data["images"][1]["alt"])
        self.assertEqual(
            page_data["external_links"],
            ["https://outside.example/resource"],
        )

    def test_robots_failure_fails_crawl_without_fetching_pages(self) -> None:
        with Session(self.engine) as db:
            website = db.get(Website, self.website_id)
            with patch(
                "app.services.crawler_service.fetch_robots_txt",
                side_effect=ValueError("robots policy unavailable"),
            ), patch(
                "app.services.crawler_service.fetch_html",
                side_effect=AssertionError("Crawler fetched without robots policy."),
            ):
                with self.assertRaisesRegex(
                    ValueError,
                    "robots policy unavailable",
                ):
                    crawl_website(db, website)

            history = db.scalar(
                select(CrawlHistory)
                .where(CrawlHistory.website_id == self.website_id)
                .order_by(CrawlHistory.id.desc())
            )
            self.assertEqual(history.status, "failed")
            self.assertIn("robots policy unavailable", history.error_message)

    def test_page_redirect_is_checked_against_robots_before_following(self) -> None:
        requested_paths = []

        def handler(request):
            requested_paths.append(request.url.path)
            return httpx.Response(
                302,
                headers={"Location": "/blocked"},
                request=request,
            )

        from app.services import crawler_service

        @contextmanager
        def mock_http_client():
            with httpx.Client(
                transport=httpx.MockTransport(handler)
            ) as client:
                yield client, lambda url: url

        with patch.object(
            crawler_service,
            "validate_public_url",
            side_effect=lambda url: url,
        ), patch.object(
            crawler_service,
            "_safe_http_client",
            mock_http_client,
        ):
            with self.assertRaises(RobotsDisallowedError):
                fetch_html(
                    "https://jobs.test/",
                    url_allowed=lambda url: not url.endswith("/blocked"),
                )

        self.assertEqual(requested_paths, ["/"])

    def test_http_transport_pins_only_validated_public_addresses(self) -> None:
        from app.services import crawler_service

        transport = _PublicPinnedTransport()
        address_info = [
            (
                2,
                1,
                6,
                "",
                ("8.8.8.8", 443),
            )
        ]
        with patch.object(
            crawler_service,
            "validate_public_url",
            side_effect=lambda url: url,
        ), patch.object(
            crawler_service.socket,
            "getaddrinfo",
            return_value=address_info,
        ):
            transport.pin_url("https://jobs.test/")

        self.assertEqual(
            transport._network_backend._pinned_addresses["jobs.test"],
            "8.8.8.8",
        )
        with patch.object(
            httpcore.SyncBackend,
            "connect_tcp",
            autospec=True,
            return_value=object(),
        ) as connect_tcp:
            transport._network_backend.connect_tcp("jobs.test", 443)
        self.assertEqual(connect_tcp.call_args.args[1], "8.8.8.8")

        with self.assertRaises(OSError):
            transport._network_backend.connect_tcp("unvalidated.test", 443)
        transport.close()

    def test_http_transport_adapts_httpcore_response_to_httpx_stream(self) -> None:
        transport = _PublicPinnedTransport()

        class StubPool:
            def handle_request(self, request):
                self.request = request
                return httpcore.Response(
                    status=200,
                    headers=[(b"content-type", b"text/plain")],
                    content=b"transport-ok",
                )

            def close(self):
                pass

        pool = StubPool()
        transport._pool = pool

        with httpx.Client(transport=transport) as client:
            response = client.get("https://example.test/")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.text, "transport-ok")
        self.assertEqual(pool.request.method, b"GET")

    def test_sitemap_parsing_is_bounded_and_same_domain_only(self) -> None:
        from app.services import crawler_service

        sitemap_xml = b"""<?xml version="1.0"?>
        <urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
          <url><loc>https://jobs.test/</loc></url>
          <url><loc>https://jobs.test/about</loc></url>
          <url><loc>https://other.example/</loc></url>
        </urlset>"""

        def handler(request):
            return httpx.Response(
                200,
                content=sitemap_xml,
                request=request,
            )

        @contextmanager
        def mock_http_client():
            with httpx.Client(
                transport=httpx.MockTransport(handler)
            ) as client:
                yield client, lambda url: url

        with patch.object(
            crawler_service,
            "validate_public_url",
            side_effect=lambda url: url,
        ), patch.object(
            crawler_service,
            "_safe_http_client",
            mock_http_client,
        ):
            report = fetch_sitemap_data(
                "https://jobs.test/",
                "",
            )

        self.assertEqual(report["status"], "available")
        self.assertEqual(
            report["page_urls"],
            ["https://jobs.test/", "https://jobs.test/about"],
        )


if __name__ == "__main__":
    unittest.main()
