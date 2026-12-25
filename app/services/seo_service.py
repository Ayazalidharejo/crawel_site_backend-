import re
from collections import defaultdict
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.crawl_history import CrawlHistory
from app.models.page import Page
from app.models.website import Website


TITLE_MIN_LENGTH = 30
TITLE_MAX_LENGTH = 60
DESCRIPTION_MIN_LENGTH = 70
DESCRIPTION_MAX_LENGTH = 160

# Weights are point deductions per affected page. Core indexing and
# availability checks carry more weight than presentation-only metadata.
SEO_CHECK_WEIGHTS: dict[str, int] = {
    "title-missing": 18,
    "title-empty": 18,
    "title-too-short": 4,
    "title-too-long": 4,
    "title-duplicate": 6,
    "meta-description-missing": 10,
    "meta-description-too-short": 3,
    "meta-description-too-long": 3,
    "meta-description-duplicate": 5,
    "h1-missing": 8,
    "h1-multiple": 4,
    "heading-hierarchy-skip": 3,
    "heading-structure-missing": 2,
    "canonical-missing": 2,
    "canonical-invalid": 8,
    "canonical-cross-domain": 6,
    "canonical-duplicate": 4,
    "robots-noindex": 12,
    "robots-nofollow": 4,
    "robots-conflict": 8,
    "image-alt-missing": 5,
    "image-alt-empty": 3,
    "image-alt-legacy-unknown": 4,
    "og-title-missing": 1,
    "og-description-missing": 1,
    "og-image-missing": 1,
    "http-status-error": 18,
    "http-redirect-status": 6,
    "http-status-non-success": 12,
    "twitter-card-missing": 1,
    "structured-data-invalid": 3,
}

ISSUE_SEVERITIES: dict[str, str] = {
    "title-missing": "critical",
    "title-empty": "critical",
    "title-too-short": "warning",
    "title-too-long": "warning",
    "title-duplicate": "warning",
    "meta-description-missing": "warning",
    "meta-description-too-short": "warning",
    "meta-description-too-long": "warning",
    "meta-description-duplicate": "warning",
    "h1-missing": "warning",
    "h1-multiple": "warning",
    "heading-hierarchy-skip": "warning",
    "heading-structure-missing": "informational",
    "canonical-missing": "informational",
    "canonical-invalid": "warning",
    "canonical-cross-domain": "warning",
    "canonical-duplicate": "warning",
    "robots-noindex": "warning",
    "robots-nofollow": "warning",
    "robots-conflict": "warning",
    "image-alt-missing": "warning",
    "image-alt-empty": "warning",
    "image-alt-legacy-unknown": "warning",
    "og-title-missing": "informational",
    "og-description-missing": "informational",
    "og-image-missing": "informational",
    "http-status-error": "critical",
    "http-redirect-status": "warning",
    "http-status-non-success": "warning",
    "twitter-card-missing": "informational",
    "structured-data-invalid": "warning",
}


def _add_issue(
    result: dict[str, Any],
    code: str,
    description: str,
    recommended_fix: str,
) -> None:
    """Add a structured finding while retaining legacy string lists."""

    issue = {
        "issue_code": code,
        "severity": ISSUE_SEVERITIES[code],
        "description": description,
        "affected_url": result["url"],
        "recommended_fix": recommended_fix,
    }
    result["findings"].append(issue)
    result["issues"].append(description)
    result["recommendations"].append(recommended_fix)
    result["issue_count"] += 1


def _normalized_text(value: str) -> str:
    return " ".join(value.split()).casefold()


def _normalized_domain(domain: str) -> str:
    return domain.strip().lower().removeprefix("www.")


def _canonical_details(value: str) -> tuple[str, str] | None:
    """Return a normalized HTTP(S) canonical URL and its hostname."""

    try:
        parsed = urlsplit(value.strip())
        port = parsed.port
        hostname = parsed.hostname
    except (UnicodeError, ValueError):
        return None

    if (
        parsed.scheme.lower() not in {"http", "https"}
        or not hostname
        or parsed.username is not None
        or parsed.password is not None
    ):
        return None

    try:
        normalized_hostname = hostname.encode("idna").decode("ascii").lower()
    except UnicodeError:
        return None

    if ":" in normalized_hostname:
        netloc = f"[{normalized_hostname}]"
    else:
        netloc = normalized_hostname

    if port is not None and not (
        (parsed.scheme.lower() == "http" and port == 80)
        or (parsed.scheme.lower() == "https" and port == 443)
    ):
        netloc = f"{netloc}:{port}"

    normalized_url = urlunsplit(
        (
            parsed.scheme.lower(),
            netloc,
            parsed.path or "/",
            parsed.query,
            "",
        )
    )
    return normalized_url, normalized_hostname


def analyze_page_seo(
    page: Page,
    website_domain: str | None = None,
) -> dict[str, Any]:
    """
    Analyze stored SEO metadata for one crawled page.

    No HTTP requests are made. The optional domain keeps the original
    one-argument call compatible while enabling cross-domain canonical checks.
    """

    title = page.title or ""
    trimmed_title = title.strip()
    description = page.meta_description or ""
    trimmed_description = description.strip()
    canonical_url = page.canonical_url or ""
    image_count = page.image_count or 0
    images_without_alt = page.images_missing_alt or 0
    empty_alt_count = page.images_empty_alt

    if empty_alt_count is None:
        missing_alt_count = 0 if images_without_alt == 0 else None
    else:
        empty_alt_count = min(max(empty_alt_count, 0), images_without_alt)
        missing_alt_count = max(images_without_alt - empty_alt_count, 0)

    result: dict[str, Any] = {
        "page_id": page.id,
        "url": page.url,
        "title": page.title,
        "score_status": "good",
        "issue_count": 0,
        "issues": [],
        "recommendations": [],
        "findings": [],
        "meta_description": page.meta_description,
        "canonical_url": page.canonical_url,
        "robots_directives": page.robots_directives,
        "http_status": page.http_status,
        "image_count": image_count,
        "images_missing_alt": images_without_alt,
        "images_missing_alt_attribute": missing_alt_count,
        "images_empty_alt": empty_alt_count,
        "twitter_card": page.twitter_card,
        "twitter_title": page.twitter_title,
        "twitter_description": page.twitter_description,
        "twitter_image": page.twitter_image,
        "structured_data_types": page.structured_data_types or [],
        "structured_data_invalid_count": (
            page.structured_data_invalid_count or 0
        ),
        "images": page.images or [],
        "external_links": page.external_links or [],
    }

    if page.title is None:
        _add_issue(
            result,
            "title-missing",
            "Page title is missing.",
            "Add a unique, descriptive title for this page.",
        )
    elif not trimmed_title:
        _add_issue(
            result,
            "title-empty",
            "Page title is empty.",
            "Add a unique, descriptive title for this page.",
        )
    elif len(trimmed_title) < TITLE_MIN_LENGTH:
        _add_issue(
            result,
            "title-too-short",
            "Page title is shorter than the recommended length.",
            "Expand the title with concise, page-specific information.",
        )
    elif len(trimmed_title) > TITLE_MAX_LENGTH:
        _add_issue(
            result,
            "title-too-long",
            "Page title is longer than the recommended length.",
            "Shorten the title while keeping its main topic clear.",
        )

    if not trimmed_description:
        _add_issue(
            result,
            "meta-description-missing",
            "Meta description is missing or empty.",
            "Add a unique meta description that summarizes this page.",
        )
    elif len(trimmed_description) < DESCRIPTION_MIN_LENGTH:
        _add_issue(
            result,
            "meta-description-too-short",
            "Meta description is shorter than the recommended length.",
            "Add useful page-specific detail to the meta description.",
        )
    elif len(trimmed_description) > DESCRIPTION_MAX_LENGTH:
        _add_issue(
            result,
            "meta-description-too-long",
            "Meta description is longer than the recommended length.",
            "Shorten the meta description without losing its main information.",
        )

    h1_count = page.h1_count or 0
    if h1_count == 0:
        _add_issue(
            result,
            "h1-missing",
            "Page has no H1 heading.",
            "Add one clear H1 heading that describes the page's main topic.",
        )
    elif h1_count > 1:
        _add_issue(
            result,
            "h1-multiple",
            f"Page has {h1_count} H1 headings.",
            "Review the heading structure and use one primary H1 heading.",
        )

    heading_structure = page.heading_structure or []
    meaningful_headings: list[tuple[int, str]] = []
    for heading in heading_structure:
        if not isinstance(heading, dict):
            continue
        tag = str(heading.get("tag") or "").lower()
        text = str(heading.get("text") or "").strip()
        if len(tag) == 2 and tag[0] == "h" and tag[1] in "123456" and text:
            meaningful_headings.append((int(tag[1]), text))

    if not meaningful_headings:
        _add_issue(
            result,
            "heading-structure-missing",
            "No meaningful heading structure is stored for this page.",
            "Add descriptive headings in a logical H1-to-H6 hierarchy.",
        )
    else:
        previous_level: int | None = None
        for current_level, _ in meaningful_headings:
            if (
                previous_level is not None
                and current_level > previous_level + 1
            ):
                _add_issue(
                    result,
                    "heading-hierarchy-skip",
                    (
                        f"Heading hierarchy skips from H{previous_level} "
                        f"to H{current_level}."
                    ),
                    "Use heading levels in order without skipping levels.",
                )
                break
            previous_level = current_level

    if not canonical_url.strip():
        _add_issue(
            result,
            "canonical-missing",
            "Canonical URL is not set.",
            (
                "Add a self-referencing or preferred canonical URL where "
                "appropriate; some pages legitimately omit canonical tags."
            ),
        )
    else:
        canonical = _canonical_details(canonical_url)
        if canonical is None:
            _add_issue(
                result,
                "canonical-invalid",
                "Canonical URL is not a valid absolute HTTP(S) URL.",
                "Set the canonical URL to a valid absolute HTTP(S) URL.",
            )
        elif website_domain is not None and _normalized_domain(
            canonical[1]
        ) != _normalized_domain(website_domain):
            _add_issue(
                result,
                "canonical-cross-domain",
                "Canonical URL points to a different domain.",
                (
                    "Confirm that the cross-domain canonical is intentional "
                    "and points to the preferred page."
                ),
            )

    robots_tokens = {
        token.split(":", 1)[0].strip().lower()
        for token in re.split(r"[\s,]+", page.robots_directives or "")
        if token.strip()
    }
    has_noindex = "noindex" in robots_tokens or "none" in robots_tokens
    has_nofollow = "nofollow" in robots_tokens or "none" in robots_tokens

    if has_noindex:
        _add_issue(
            result,
            "robots-noindex",
            "Robots directives prevent this page from being indexed.",
            "Confirm that excluding this page from search indexing is intended.",
        )
    if has_nofollow:
        _add_issue(
            result,
            "robots-nofollow",
            "Robots directives prevent search engines from following links.",
            "Confirm that blocking link following on this page is intended.",
        )

    has_conflict = (
        ("noindex" in robots_tokens and "index" in robots_tokens)
        or ("nofollow" in robots_tokens and "follow" in robots_tokens)
        or (
            "none" in robots_tokens
            and bool({"all", "index", "follow"} & robots_tokens)
        )
        or (
            "all" in robots_tokens
            and bool({"noindex", "nofollow", "none"} & robots_tokens)
        )
    )
    if has_conflict:
        _add_issue(
            result,
            "robots-conflict",
            "Robots directives contain conflicting index or follow rules.",
            "Remove contradictory robots directives and confirm the intended policy.",
        )

    if empty_alt_count is None:
        if images_without_alt > 0:
            _add_issue(
                result,
                "image-alt-legacy-unknown",
                (
                    f"{images_without_alt} images lack usable alt text, but "
                    "this older crawl cannot separate absent and empty alt attributes."
                ),
                "Recrawl the page to distinguish missing alt attributes from empty ones.",
            )
    else:
        if missing_alt_count:
            _add_issue(
                result,
                "image-alt-missing",
                f"{missing_alt_count} images are missing the alt attribute.",
                "Add suitable alt text to informative images.",
            )
        if empty_alt_count:
            _add_issue(
                result,
                "image-alt-empty",
                f"{empty_alt_count} images have an empty alt attribute.",
                "Add suitable alt text, or use empty alt only for decorative images.",
            )

    if not (page.og_title or "").strip():
        _add_issue(
            result,
            "og-title-missing",
            "Open Graph title is missing or empty.",
            "Add og:title metadata for social sharing previews.",
        )
    if not (page.og_description or "").strip():
        _add_issue(
            result,
            "og-description-missing",
            "Open Graph description is missing or empty.",
            "Add og:description metadata for social sharing previews.",
        )
    if not (page.og_image or "").strip():
        _add_issue(
            result,
            "og-image-missing",
            "Open Graph image is missing or empty.",
            "Add an appropriate og:image URL for social sharing previews.",
        )
    if not (page.twitter_card or "").strip():
        _add_issue(
            result,
            "twitter-card-missing",
            "Twitter card metadata is missing.",
            "Add a Twitter card type and matching title, description, and image.",
        )
    if page.structured_data_invalid_count:
        _add_issue(
            result,
            "structured-data-invalid",
            (
                f"{page.structured_data_invalid_count} JSON-LD script(s) "
                "could not be parsed."
            ),
            "Fix invalid JSON-LD syntax and validate structured data.",
        )

    if page.http_status is not None and not 200 <= page.http_status < 300:
        if 300 <= page.http_status < 400:
            _add_issue(
                result,
                "http-redirect-status",
                f"Stored HTTP status is {page.http_status} (redirect).",
                (
                    "Verify the redirect destination and update internal links "
                    "to the final URL where appropriate."
                ),
            )
        elif page.http_status >= 400:
            _add_issue(
                result,
                "http-status-error",
                f"Page returned non-success HTTP status {page.http_status}.",
                "Resolve the page error or remove/update links to this URL.",
            )
        else:
            _add_issue(
                result,
                "http-status-non-success",
                f"Stored HTTP status {page.http_status} is not successful.",
                "Verify that the URL returns a successful HTTP response.",
            )

    result["score_status"] = (
        "needs_improvement" if result["issue_count"] else "good"
    )
    return result


def _duplicate_groups(
    page_results: list[dict[str, Any]],
    field: str,
    canonical: bool = False,
) -> list[tuple[str, list[dict[str, Any]]]]:
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)

    for result in page_results:
        value = result.get(field)
        if not isinstance(value, str) or not value.strip():
            continue

        if canonical:
            details = _canonical_details(value)
            if details is None:
                continue
            normalized = details[0]
            display_value = value.strip()
        else:
            normalized = _normalized_text(value)
            display_value = " ".join(value.split())

        result.setdefault("_duplicate_values", {})[field] = display_value
        groups[normalized].append(result)

    return [
        (normalized, group)
        for normalized, group in sorted(groups.items())
        if len(group) > 1
    ]


def _add_duplicate_issues(
    page_results: list[dict[str, Any]],
    field: str,
    issue_code: str,
    label: str,
    recommended_fix: str,
    canonical: bool = False,
) -> list[dict[str, Any]]:
    duplicate_metadata = []

    for _, group in _duplicate_groups(page_results, field, canonical):
        affected_urls = sorted(result["url"] for result in group)
        value = group[0].get("_duplicate_values", {}).get(field)
        duplicate_metadata.append(
            {
                "value": value,
                "count": len(group),
                "affected_urls": affected_urls,
            }
        )
        description = f"{label} is duplicated across {len(group)} pages."
        for result in group:
            _add_issue(
                result,
                issue_code,
                description,
                recommended_fix,
            )

    return duplicate_metadata


def _build_recommendations(
    findings: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    grouped: dict[str, dict[str, Any]] = {}

    for finding in findings:
        code = finding["issue_code"]
        item = grouped.setdefault(
            code,
            {
                "issue_code": code,
                "severity": finding["severity"],
                "recommendation": finding["recommended_fix"],
                "affected_urls": set(),
            },
        )
        item["affected_urls"].add(finding["affected_url"])

    return [
        {
            **item,
            "affected_urls": sorted(item["affected_urls"]),
            "affected_count": len(item["affected_urls"]),
        }
        for _, item in sorted(grouped.items())
    ]


def analyze_website_seo(db: Session, website_id: int) -> dict[str, Any]:
    """
    Analyze saved page data without making HTTP requests or per-page queries.

    Page rows are loaded in one query; duplicate detection and score
    aggregation are performed in memory, suitable for 1,000-page sites.
    """

    latest_crawl_id = (
        select(CrawlHistory.id)
        .where(CrawlHistory.website_id == website_id)
        .order_by(
            CrawlHistory.created_at.desc(),
            CrawlHistory.id.desc(),
        )
        .limit(1)
        .scalar_subquery()
    )
    website_and_crawl = db.execute(
        select(Website, CrawlHistory)
        .outerjoin(CrawlHistory, CrawlHistory.id == latest_crawl_id)
        .where(Website.id == website_id)
    ).one_or_none()
    if website_and_crawl is None:
        raise ValueError("Website not found.")
    website, latest_crawl = website_and_crawl

    pages = db.scalars(
        select(Page)
        .where(
            Page.website_id == website_id,
            Page.last_crawled_at.is_not(None),
        )
        .order_by(Page.id.asc())
    ).all()

    page_results = [
        analyze_page_seo(page, website.domain)
        for page in pages
    ]

    duplicate_metadata = {
        "titles": _add_duplicate_issues(
            page_results,
            "title",
            "title-duplicate",
            "Page title",
            "Write a distinct, descriptive title for each affected page.",
        ),
        "meta_descriptions": _add_duplicate_issues(
            page_results,
            "meta_description",
            "meta-description-duplicate",
            "Meta description",
            "Write a distinct description that accurately summarizes each page.",
        ),
        "canonical_urls": _add_duplicate_issues(
            page_results,
            "canonical_url",
            "canonical-duplicate",
            "Canonical URL",
            "Review duplicate canonicals and point each page to its intended preferred URL.",
            canonical=True,
        ),
    }

    for result in page_results:
        result["issue_count"] = len(result["findings"])
        result["score_status"] = (
            "needs_improvement" if result["issue_count"] else "good"
        )
        result["page_score"] = max(
            0,
            100
            - sum(
                SEO_CHECK_WEIGHTS[finding["issue_code"]]
                for finding in result["findings"]
            ),
        )
        result.pop("_duplicate_values", None)

    findings = [
        finding
        for result in page_results
        for finding in result["findings"]
    ]
    critical_issues = [
        finding for finding in findings if finding["severity"] == "critical"
    ]
    warnings = [
        finding for finding in findings if finding["severity"] == "warning"
    ]
    informational_issues = [
        finding
        for finding in findings
        if finding["severity"] == "informational"
    ]
    issue_breakdown = {
        "critical": len(critical_issues),
        "warning": len(warnings),
        "informational": len(informational_issues),
        "total": len(findings),
    }

    total_pages = len(page_results)
    pages_with_issues = sum(
        1 for result in page_results if result["issue_count"] > 0
    )
    healthy_pages = total_pages - pages_with_issues
    total_score_penalty = sum(
        SEO_CHECK_WEIGHTS[finding["issue_code"]]
        for finding in findings
    )
    seo_health_score = (
        round(max(0, 100 - total_score_penalty / total_pages), 2)
        if total_pages
        else 0
    )
    seo_health_percentage = (
        round((healthy_pages / total_pages) * 100, 2)
        if total_pages
        else 0
    )

    legacy_pages = [
        {
            "page_id": result["page_id"],
            "url": result["url"],
            "title": result["title"],
            "score_status": result["score_status"],
            "issue_count": result["issue_count"],
            "issues": result["issues"],
            "recommendations": result["recommendations"],
        }
        for result in page_results
    ]
    recommendations = _build_recommendations(findings)
    scoring_methodology = {
        "formula": (
            "max(0, 100 - total weighted issue deductions / analyzed pages)"
        ),
        "weight_unit": "points deducted per affected page",
        "weights": SEO_CHECK_WEIGHTS,
        "interpretation": (
            "Get Idea audit score only; it is not a Google or search-engine ranking."
        ),
        "empty_site": (
            "Score is 0 with status insufficient_data when no crawled pages exist."
        ),
    }

    summary = {
        "total_pages_analyzed": total_pages,
        "pages_with_issues": pages_with_issues,
        "healthy_pages": healthy_pages,
        "total_issues": len(findings),
        "seo_health_percentage": seo_health_percentage,
        "seo_health_score": seo_health_score,
        "score_status": "scored" if total_pages else "insufficient_data",
    }
    sitemap_urls = set(
        latest_crawl.sitemap_page_urls or []
        if latest_crawl is not None
        else []
    )
    crawled_urls = {page.url for page in pages}
    sitemap_available = (
        latest_crawl is not None
        and latest_crawl.sitemap_status == "available"
    )
    sitewide_technical = {
        "robots_status": (
            latest_crawl.robots_status if latest_crawl is not None else None
        ),
        "sitemap": {
            "status": (
                latest_crawl.sitemap_status
                if latest_crawl is not None
                else None
            ),
            "locations": (
                latest_crawl.sitemap_locations or []
                if latest_crawl is not None
                else []
            ),
            "url_count": len(sitemap_urls),
            "urls_not_crawled": (
                sorted(sitemap_urls - crawled_urls)[:1000]
                if sitemap_available
                else None
            ),
            "crawled_urls_missing_from_sitemap": (
                sorted(crawled_urls - sitemap_urls)[:1000]
                if sitemap_available
                else None
            ),
            "error": (
                latest_crawl.sitemap_error
                if latest_crawl is not None
                else None
            ),
        },
    }

    return {
        "success": True,
        "website_id": website.id,
        "domain": website.domain,
        "summary": summary,
        "seo_health_score": seo_health_score,
        "issue_breakdown": issue_breakdown,
        "critical_issues": critical_issues,
        "warnings": warnings,
        "informational_issues": informational_issues,
        "duplicate_metadata": duplicate_metadata,
        "page_results": page_results,
        "recommendations": recommendations,
        "scoring_methodology": scoring_methodology,
        "sitewide_technical": sitewide_technical,
        # Preserve the original endpoint fields and their string issue lists.
        "pages": legacy_pages,
    }
