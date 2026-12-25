
import logging
from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.analysis import Analysis
from app.models.crawl_history import CrawlHistory
from app.models.page import Page
from app.models.page_link import PageLink
from app.models.technology import Technology, website_technologies
from app.models.website import Website
from app.models.website_feature import WebsiteFeature

from app.services.content_service import analyze_website_content
from app.services.seo_service import analyze_website_seo
from app.services.website_structure_service import (
    analyze_website_structure,
)


logger = logging.getLogger(__name__)


def get_latest_crawl(db: Session, website_id: int):
    """
    Retrieve the most recent crawl history record.

    This helps associate an analysis with the latest
    available crawling attempt.
    """

    return db.scalar(
        select(CrawlHistory)
        .where(CrawlHistory.website_id == website_id)
        .order_by(
            CrawlHistory.created_at.desc(),
            CrawlHistory.id.desc(),
        )
        .limit(1)
    )


def get_website_technologies(db: Session, website_id: int) -> list[dict]:
    """
    Retrieve technologies already detected and linked to the website.

    No additional HTTP requests are made here.
    """

    statement = (
        select(
            Technology,
            website_technologies.c.evidence,
            website_technologies.c.confidence,
            website_technologies.c.confidence_level,
            website_technologies.c.detection_source,
            website_technologies.c.first_detected_at,
            website_technologies.c.last_detected_at,
        )
        .join(
            website_technologies,
            website_technologies.c.technology_id == Technology.id,
        )
        .where(
            website_technologies.c.website_id == website_id
        )
        .order_by(Technology.name)
    )

    technologies = db.execute(statement).all()

    return [
        {
            "id": row[0].id,
            "name": row[0].name,
            "category": row[0].category,
            "vendor": row[0].vendor,
            "evidence": row[1],
            "confidence": row[2],
            "confidence_level": row[3] or "unknown",
            "confidence_method": (
                "Heuristic based on matching signatures; "
                "not a calibrated probability."
            ),
            "detection_source": row[4],
            "first_detected_at": (
                row[5].isoformat() if row[5] is not None else None
            ),
            "last_detected_at": (
                row[6].isoformat() if row[6] is not None else None
            ),
        }
        for row in technologies
    ]


def get_website_features(db: Session, website_id: int) -> list[dict]:
    """
    Retrieve previously detected website features.

    Feature records are reused instead of running detection again.
    """

    statement = (
        select(WebsiteFeature)
        .where(WebsiteFeature.website_id == website_id)
        .order_by(WebsiteFeature.name)
    )

    features = db.scalars(statement).all()

    return [
        {
            "id": item.id,
            "name": item.name,
            "category": item.category,
            "description": item.description,
            "source_page_id": item.source_page_id,
            "evidence": item.evidence,
            "confidence": item.confidence,
            "confidence_level": item.confidence_level or "unknown",
            "confidence_method": (
                "Heuristic based on matching signatures; "
                "not a calibrated probability."
            ),
            "detection_source": item.detection_source,
            "first_detected_at": (
                item.first_detected_at.isoformat()
                if item.first_detected_at is not None
                else None
            ),
            "last_detected_at": (
                item.last_detected_at.isoformat()
                if item.last_detected_at is not None
                else None
            ),
        }
        for item in features
    ]


def get_page_statistics(db: Session, website_id: int) -> dict:
    """
    Calculate page statistics directly from stored page records.

    Placeholder pages are included in total_pages but not
    in crawled_pages.
    """

    total_pages = db.scalar(
        select(func.count(Page.id)).where(
            Page.website_id == website_id
        )
    ) or 0

    crawled_pages = db.scalar(
        select(func.count(Page.id)).where(
            Page.website_id == website_id,
            Page.last_crawled_at.is_not(None),
        )
    ) or 0

    pending_pages = total_pages - crawled_pages

    return {
        "total_pages": total_pages,
        "crawled_pages": crawled_pages,
        "pending_pages": pending_pages,
    }


def get_internal_link_statistics(
    db: Session,
    website_id: int,
) -> dict:
    """
    Calculate the total number of stored internal links.

    Both source and destination pages must belong to
    the requested website.
    """

    statement = (
        select(func.count(PageLink.id))
        .join(
            Page,
            Page.id == PageLink.source_page_id,
        )
        .where(
            Page.website_id == website_id,
            PageLink.target_page_id.in_(
                select(Page.id).where(
                    Page.website_id == website_id
                )
            ),
        )
    )

    total_links = db.scalar(statement) or 0

    return {
        "total_internal_links": total_links,
    }


def build_analysis_summary(
    website: Website,
    page_statistics: dict,
    technologies: list[dict],
    features: list[dict],
    seo_analysis: dict,
    content_analysis: dict,
) -> str:
    """
    Generate a factual summary from collected website and SEO data.

    This is a data-based summary, not an AI-generated evaluation.
    """

    seo_summary = seo_analysis["summary"]
    content_summary = content_analysis["summary"]

    return (
        f"Analysis completed for {website.domain}. "
        f"Found {page_statistics['total_pages']} pages, "
        f"including {page_statistics['crawled_pages']} crawled "
        f"and {page_statistics['pending_pages']} pending pages. "
        f"Detected {len(technologies)} technologies and "
        f"{len(features)} website features. "
        f"SEO checks analyzed {seo_summary['total_pages_analyzed']} pages: "
        f"{seo_summary['healthy_pages']} healthy and "
        f"{seo_summary['pages_with_issues']} with issues "
        f"({seo_summary['total_issues']} total). "
        f"SEO check health is {seo_summary['seo_health_percentage']}% "
        "of analyzed pages without detected issues; this is not a search "
        "engine ranking. "
        f"Content analysis covered {content_summary['total_pages_analyzed']} "
        f"pages, with {content_summary['thin_pages']} thin and "
        f"{content_summary['empty_pages']} empty pages."
    )


def analyze_website(db: Session, website_id: int) -> dict:
    """
    Create and permanently save a website analysis.

    Analysis workflow:
    1. Validate website existence.
    2. Create a versioned analysis record.
    3. Retrieve existing website research data.
    4. Build consolidated findings.
    5. Save the completed analysis.
    6. Update the website's last analysis timestamp.

    All findings and the completed status are committed together.
    Failures before that commit roll back the pending analysis data.
    """

    # --------------------------------------------------------
    # STEP 1: Find the requested website.
    # --------------------------------------------------------

    website = db.scalar(
        select(Website)
        .where(Website.id == website_id)
        .with_for_update()
    )

    if website is None:
        raise ValueError("Website not found.")

    analysis = None

    try:
        # ----------------------------------------------------
        # STEP 2: Determine the next analysis version.
        # ----------------------------------------------------

        latest_version = db.scalar(
            select(func.max(Analysis.version)).where(
                Analysis.website_id == website_id
            )
        ) or 0

        next_version = latest_version + 1

        # Identify the most recent crawl attempt.
        latest_crawl = get_latest_crawl(db, website_id)

        # ----------------------------------------------------
        # STEP 3: Create a pending analysis record.
        # ----------------------------------------------------

        analysis = Analysis(
            website_id=website_id,
            crawl_history_id=(
                latest_crawl.id if latest_crawl else None
            ),
            version=next_version,
            status="processing",
        )

        db.add(analysis)

        # Obtain the generated analysis ID before saving findings.
        db.flush()

        # ----------------------------------------------------
        # STEP 4: Collect existing website research data.
        # ----------------------------------------------------

        page_statistics = get_page_statistics(
            db,
            website_id,
        )

        technologies = get_website_technologies(
            db,
            website_id,
        )

        features = get_website_features(
            db,
            website_id,
        )

        link_statistics = get_internal_link_statistics(
            db,
            website_id,
        )

        seo_analysis = analyze_website_seo(
            db,
            website_id,
        )

        content_analysis = analyze_website_content(
            db,
            website_id,
        )

        structure = analyze_website_structure(
            db,
            website,
        )

        # Convert datetime values into JSON-compatible strings.
        # PostgreSQL JSON columns cannot directly store Python datetime objects.
        for page_result in structure.get("pages", []):
            crawled_at = page_result.get("last_crawled_at")

            if crawled_at is not None:
                page_result["last_crawled_at"] = crawled_at.isoformat()
        # ----------------------------------------------------
        # STEP 5: Prepare consolidated analysis findings.
        # ----------------------------------------------------

        findings = {
            "overview": {
                "website_id": website.id,
                "domain": website.domain,
                "url": website.url,
                "name": website.name,
                "description": website.description,
                "website_status": website.status,
            },
            "pages": page_statistics,
            "internal_links": link_statistics,
            "structure": structure,
            "technologies": technologies,
            "features": features,
            "seo_analysis": seo_analysis,
            "content_analysis": content_analysis,
            "crawl_history": (
                {
                    "crawl_id": latest_crawl.id,
                    "status": latest_crawl.status,
                    "pages_discovered": latest_crawl.pages_discovered,
                    "pages_processed": latest_crawl.pages_processed,
                    "pages_failed": latest_crawl.pages_failed,
                    "pages_skipped": latest_crawl.pages_skipped,
                    "robots_status": latest_crawl.robots_status,
                    "sitemap_status": latest_crawl.sitemap_status,
                    "sitemap_locations": latest_crawl.sitemap_locations,
                    "sitemap_page_count": len(
                        latest_crawl.sitemap_page_urls or []
                    ),
                    "sitemap_error": latest_crawl.sitemap_error,
                    "error_message": latest_crawl.error_message,
                    "started_at": (
                        latest_crawl.started_at.isoformat()
                        if latest_crawl.started_at else None
                    ),
                    "completed_at": (
                        latest_crawl.completed_at.isoformat()
                        if latest_crawl.completed_at else None
                    ),
                }
                if latest_crawl else None
            ),
        }

        # ----------------------------------------------------
        # STEP 6: Generate a factual analysis summary.
        # ----------------------------------------------------

        summary = build_analysis_summary(
            website,
            page_statistics,
            technologies,
            features,
            seo_analysis,
            content_analysis,
        )

        # ----------------------------------------------------
        # STEP 7: Save the completed analysis.
        # ----------------------------------------------------

        completed_at = datetime.now(timezone.utc)

        analysis.summary = summary
        analysis.findings = findings
        analysis.status = "completed"
        analysis.completed_at = completed_at

        # Update the website's latest successful analysis time.
        website.last_analyzed_at = completed_at

        db.commit()

        # Refresh records so database-generated values are available.
        db.refresh(analysis)

        logger.info(
            "Website analysis completed: website_id=%s, analysis_id=%s",
            website_id,
            analysis.id,
        )

        return {
            "success": True,
            "analysis_id": analysis.id,
            "website_id": website_id,
            "version": analysis.version,
            "status": analysis.status,
            "summary": analysis.summary,
            "findings": analysis.findings,
            "created_at": analysis.created_at,
            "completed_at": analysis.completed_at,
        }

    except Exception:
        # Roll back incomplete database operations first.
        db.rollback()

        # Preserve a failed analysis record for debugging.
        if analysis is not None and analysis.id is not None:
            try:
                failed_analysis = db.get(Analysis, analysis.id)

                if failed_analysis is not None:
                    failed_analysis.status = "failed"
                    failed_analysis.completed_at = datetime.now(
                        timezone.utc
                    )

                    db.commit()

            except Exception:
                db.rollback()

        logger.exception(
            "Website analysis failed for website_id=%s",
            website_id,
        )

        raise

def get_analysis_history(
    db: Session,
    website_id: int,
    page: int = 1,
    limit: int = 20,
) -> dict:
    """
    Retrieve paginated analysis history for a website.

    Newest analysis versions appear first.
    """

    # Verify that the requested website exists.
    website = db.get(Website, website_id)

    if website is None:
        raise ValueError("Website not found.")

    # Calculate pagination offset.
    offset = (page - 1) * limit

    # Count all saved analyses for this website.
    total = db.scalar(
        select(func.count(Analysis.id)).where(
            Analysis.website_id == website_id
        )
    ) or 0

    # Retrieve the requested page of analysis records.
    statement = (
        select(Analysis)
        .where(Analysis.website_id == website_id)
        .order_by(
            Analysis.version.desc(),
            Analysis.id.desc(),
        )
        .offset(offset)
        .limit(limit)
    )

    analyses = db.scalars(statement).all()

    return {
        "success": True,
        "website_id": website_id,
        "total": total,
        "page": page,
        "limit": limit,
        "analyses": [
            {
                "analysis_id": item.id,
                "version": item.version,
                "status": item.status,
                "summary": item.summary,
                "crawl_history_id": item.crawl_history_id,
                "created_at": item.created_at,
                "completed_at": item.completed_at,
            }
            for item in analyses
        ],
    }


def get_analysis_by_id(
    db: Session,
    website_id: int,
    analysis_id: int,
) -> dict:
    """
    Retrieve one complete analysis report.

    The analysis must belong to the requested website.
    """

    # Verify that the website exists.
    website = db.get(Website, website_id)

    if website is None:
        raise ValueError("Website not found.")

    # Find the requested analysis under the specified website.
    analysis = db.scalar(
        select(Analysis).where(
            Analysis.id == analysis_id,
            Analysis.website_id == website_id,
        )
    )

    if analysis is None:
        raise ValueError("Analysis not found.")

    return {
        "success": True,
        "analysis_id": analysis.id,
        "website_id": analysis.website_id,
        "version": analysis.version,
        "status": analysis.status,
        "summary": analysis.summary,
        "findings": analysis.findings,
        "crawl_history_id": analysis.crawl_history_id,
        "created_at": analysis.created_at,
        "completed_at": analysis.completed_at,
    }


def _structured_issues(
    findings: dict | None,
) -> dict[tuple[str, str], dict] | None:
    seo_analysis = (findings or {}).get("seo_analysis") or {}
    page_results = seo_analysis.get("page_results")
    if not isinstance(page_results, list):
        return None

    issues = {}
    for page_result in page_results:
        if not isinstance(page_result, dict):
            continue
        for issue in page_result.get("findings") or []:
            if not isinstance(issue, dict):
                continue
            code = issue.get("issue_code")
            url = issue.get("affected_url") or page_result.get("url")
            if code and url:
                issues[(str(code), str(url))] = issue
    return issues


def _metadata_by_url(
    findings: dict | None,
) -> dict[str, dict] | None:
    page_results = (
        ((findings or {}).get("seo_analysis") or {}).get("page_results")
    )
    if not isinstance(page_results, list):
        return None

    fields = (
        "title",
        "meta_description",
        "canonical_url",
        "robots_directives",
        "http_status",
    )
    return {
        str(page["url"]): {field: page.get(field) for field in fields}
        for page in page_results
        if isinstance(page, dict) and page.get("url")
    }


def _technology_or_feature_names(
    findings: dict | None,
    field: str,
) -> set[str] | None:
    items = (findings or {}).get(field)
    if not isinstance(items, list):
        return None
    return {
        str(item["name"])
        for item in items
        if isinstance(item, dict) and item.get("name")
    }


def compare_analysis_versions(
    db: Session,
    website_id: int,
    from_version: int,
    to_version: int,
) -> dict:
    """Compare two immutable saved analysis reports for one website."""

    if from_version < 1 or to_version < 1:
        raise ValueError("Analysis versions must be positive integers.")
    if from_version == to_version:
        raise ValueError("Choose two different analysis versions.")
    if db.get(Website, website_id) is None:
        raise LookupError("Website not found.")

    analyses = db.scalars(
        select(Analysis).where(
            Analysis.website_id == website_id,
            Analysis.version.in_([from_version, to_version]),
            Analysis.status == "completed",
        )
    ).all()
    by_version = {analysis.version: analysis for analysis in analyses}
    if from_version not in by_version or to_version not in by_version:
        raise LookupError("One or both completed analysis versions were not found.")

    before = by_version[from_version]
    after = by_version[to_version]
    before_findings = before.findings or {}
    after_findings = after.findings or {}

    before_issues = _structured_issues(before_findings)
    after_issues = _structured_issues(after_findings)
    newly_introduced = None
    resolved = None
    if before_issues is not None and after_issues is not None:
        newly_introduced = [
            after_issues[key]
            for key in sorted(after_issues.keys() - before_issues.keys())
        ]
        resolved = [
            before_issues[key]
            for key in sorted(before_issues.keys() - after_issues.keys())
        ]

    before_metadata = _metadata_by_url(before_findings)
    after_metadata = _metadata_by_url(after_findings)
    changed_metadata = None
    if before_metadata is not None and after_metadata is not None:
        changed_metadata = []
        for url in sorted(before_metadata.keys() | after_metadata.keys()):
            old_page = before_metadata.get(url)
            new_page = after_metadata.get(url)
            field_changes = {}
            for field in (
                "title",
                "meta_description",
                "canonical_url",
                "robots_directives",
                "http_status",
            ):
                old_value = old_page.get(field) if old_page else None
                new_value = new_page.get(field) if new_page else None
                if old_value != new_value:
                    field_changes[field] = {
                        "previous": old_value,
                        "current": new_value,
                    }
            if field_changes or old_page is None or new_page is None:
                changed_metadata.append(
                    {
                        "url": url,
                        "page_added": old_page is None,
                        "page_removed": new_page is None,
                        "changes": field_changes,
                    }
                )

    technology_changes = {}
    feature_changes = {}
    for field, output in (
        ("technologies", technology_changes),
        ("features", feature_changes),
    ):
        old_names = _technology_or_feature_names(before_findings, field)
        new_names = _technology_or_feature_names(after_findings, field)
        if old_names is None or new_names is None:
            output["available"] = False
        else:
            old_by_normalized = {name.casefold(): name for name in old_names}
            new_by_normalized = {name.casefold(): name for name in new_names}
            output.update(
                {
                    "available": True,
                    "added": sorted(
                        (
                            new_by_normalized[key]
                            for key in new_by_normalized.keys()
                            - old_by_normalized.keys()
                        ),
                        key=str.casefold,
                    ),
                    "removed": sorted(
                        (
                            old_by_normalized[key]
                            for key in old_by_normalized.keys()
                            - new_by_normalized.keys()
                        ),
                        key=str.casefold,
                    ),
                }
            )

    before_seo = before_findings.get("seo_analysis") or {}
    after_seo = after_findings.get("seo_analysis") or {}
    before_seo_summary = before_seo.get("summary") or {}
    after_seo_summary = after_seo.get("summary") or {}
    before_score = before_seo_summary.get("seo_health_score")
    after_score = after_seo_summary.get("seo_health_score")
    score_change = {
        "previous": before_score,
        "current": after_score,
        "delta": (
            round(after_score - before_score, 2)
            if isinstance(before_score, (int, float))
            and isinstance(after_score, (int, float))
            else None
        ),
        "interpretation": (
            "Get Idea audit score change; not a search ranking change."
        ),
    }

    recommendations = []
    if newly_introduced:
        recommendations.extend(
            sorted(
                {
                    issue["recommended_fix"]
                    for issue in newly_introduced
                    if issue.get("recommended_fix")
                }
            )
        )

    return {
        "success": True,
        "website_id": website_id,
        "from_analysis": {
            "id": before.id,
            "version": before.version,
            "created_at": (
                before.created_at.isoformat()
                if before.created_at is not None
                else None
            ),
        },
        "to_analysis": {
            "id": after.id,
            "version": after.version,
            "created_at": (
                after.created_at.isoformat()
                if after.created_at is not None
                else None
            ),
        },
        "issue_changes": {
            "newly_introduced": newly_introduced,
            "resolved": resolved,
            "available": (
                before_issues is not None and after_issues is not None
            ),
        },
        "changed_metadata": changed_metadata,
        "metadata_comparison_available": (
            before_metadata is not None and after_metadata is not None
        ),
        "technology_changes": technology_changes,
        "feature_changes": feature_changes,
        "seo_score_change": score_change,
        "recommendations": recommendations,
    }
