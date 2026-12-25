
import logging
import re
from time import sleep

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.models.page import Page
from app.models.technology import Technology, website_technologies
from app.models.website import Website
from app.services.crawler_service import fetch_html


logger = logging.getLogger(__name__)

# Limit the number of pages rechecked during one technology scan.
MAX_PAGES_TO_SCAN = 100

# Keep a short delay between requests to avoid overloading target websites.
REQUEST_DELAY = 0.5


# Each technology has recognizable patterns in its HTML source.
TECHNOLOGY_SIGNATURES = [
    {
        "name": "WordPress",
        "category": "CMS",
        "vendor": "Automattic",
        "patterns": [r"wp-content", r"wp-includes", r"wp-json"],
    },
    {
        "name": "Next.js",
        "category": "Framework",
        "vendor": "Vercel",
        "patterns": [r"_next/static", r"__NEXT_DATA__", r"next-router"],
    },
    {
        "name": "React",
        "category": "JavaScript Library",
        "vendor": "Meta",
        "patterns": [r"react\.production", r"react-dom", r"data-reactroot"],
    },
    {
        "name": "Vue.js",
        "category": "JavaScript Framework",
        "vendor": "Evan You",
        "patterns": [r"vue\.runtime", r"data-v-[a-f0-9]+", r"__vue__"],
    },
    {
        "name": "Angular",
        "category": "JavaScript Framework",
        "vendor": "Google",
        "patterns": [r"ng-version=", r"angular\.js", r"ng-app"],
    },
    {
        "name": "jQuery",
        "category": "JavaScript Library",
        "vendor": "OpenJS Foundation",
        "patterns": [r"jquery(?:\.min)?\.js", r"jquery-[0-9]"],
    },
    {
        "name": "Bootstrap",
        "category": "CSS Framework",
        "vendor": "The Bootstrap Authors",
        "patterns": [r"bootstrap(?:\.min)?\.css", r"bootstrap\.bundle"],
    },
    {
        "name": "Tailwind CSS",
        "category": "CSS Framework",
        "vendor": "Tailwind Labs",
        "patterns": [r"tailwindcss", r"tailwind\.min\.css"],
    },
    {
        "name": "Google Analytics",
        "category": "Analytics",
        "vendor": "Google",
        "patterns": [r"google-analytics\.com", r"googletagmanager\.com/gtag"],
    },
    {
        "name": "Google Tag Manager",
        "category": "Tag Manager",
        "vendor": "Google",
        "patterns": [r"googletagmanager\.com/gtm\.js"],
    },
    {
        "name": "Cloudflare",
        "category": "CDN / Security",
        "vendor": "Cloudflare",
        "patterns": [r"cdnjs\.cloudflare\.com", r"cdn-cgi"],
    },
    {
        "name": "Shopify",
        "category": "E-commerce",
        "vendor": "Shopify",
        "patterns": [r"cdn\.shopify\.com", r"Shopify\.theme"],
    },
    {
        "name": "Webflow",
        "category": "Website Builder",
        "vendor": "Webflow",
        "patterns": [r"webflow\.com", r"data-wf-page"],
    },
    {
        "name": "Wix",
        "category": "Website Builder",
        "vendor": "Wix",
        "patterns": [r"wixstatic\.com", r"wix-code"],
    },
]


def detect_from_html(html: str) -> list[dict]:
    """Identify technologies using recognizable HTML source patterns."""

    # Normalize source once so matching is case-insensitive.
    source = html.lower()
    detected = []

    for technology in TECHNOLOGY_SIGNATURES:
        evidence = []
        for pattern in technology["patterns"]:
            match = re.search(pattern.lower(), source)
            if match:
                evidence.append(match.group(0)[:120])

        if evidence:
            corroborated = len(evidence) > 1
            detected.append(
                {
                    "name": technology["name"],
                    "category": technology["category"],
                    "vendor": technology["vendor"],
                    "evidence": evidence,
                    "confidence": min(0.5 + 0.15 * len(evidence), 0.95),
                    "confidence_level": (
                        "corroborated" if corroborated else "probable"
                    ),
                    "detection_source": "html_signature",
                    "confidence_method": (
                        "Heuristic based on the number of matching signatures; "
                        "not a calibrated probability."
                    ),
                }
            )

    return detected


def save_detected_technologies(
    db: Session,
    website: Website,
    detected: list[dict],
) -> list[str]:
    """Save technologies and link them to the website without duplicates."""

    saved_names = []

    for item in detected:
        # Reuse the shared technology catalog whenever possible.
        technology = db.scalar(
            select(Technology).where(
                Technology.name == item["name"]
            )
        )

        if technology is None:
            technology = Technology(
                name=item["name"],
                category=item["category"],
                vendor=item["vendor"],
            )
            db.add(technology)
            db.flush()

        # Avoid creating duplicate website-technology relationships.
        existing_link = db.execute(
            select(website_technologies).where(
                website_technologies.c.website_id == website.id,
                website_technologies.c.technology_id == technology.id,
            )
        ).first()

        if existing_link is None:
            db.execute(
                website_technologies.insert().values(
                    website_id=website.id,
                    technology_id=technology.id,
                    evidence=item.get("evidence"),
                    confidence=item.get("confidence"),
                    confidence_level=item.get("confidence_level"),
                    detection_source=item.get("detection_source"),
                    first_detected_at=func.now(),
                    last_detected_at=func.now(),
                )
            )
        else:
            db.execute(
                update(website_technologies)
                .where(
                    website_technologies.c.website_id == website.id,
                    website_technologies.c.technology_id == technology.id,
                )
                .values(
                    evidence=item.get("evidence"),
                    confidence=item.get("confidence"),
                    confidence_level=item.get("confidence_level"),
                    detection_source=item.get("detection_source"),
                    last_detected_at=func.now(),
                )
            )

        saved_names.append(technology.name)

    return saved_names


def analyze_website_technologies(
    db: Session,
    website: Website,
) -> dict:
    """Scan previously crawled pages and save detected technologies."""

    # Only scan pages that the crawler has successfully processed.
    statement = (
        select(Page.url)
        .where(
            Page.website_id == website.id,
            Page.last_crawled_at.is_not(None),
        )
        .order_by(Page.id)
        .limit(MAX_PAGES_TO_SCAN)
    )

    page_urls = db.scalars(statement).all()

    # Fall back to the registered homepage if no pages are available.
    if not page_urls:
        page_urls = [website.url]

    all_detected = {}

    for index, page_url in enumerate(page_urls):
        try:
            # Fetch HTML again because the crawler currently stores extracted
            # text, not the original HTML source.
            html, final_url, status_code = fetch_html(page_url)

            for item in detect_from_html(html):
                all_detected[item["name"]] = item

        except Exception as exc:
            # One failed page should not stop the remaining technology scan.
            logger.warning(
                "Technology scan failed for %s: %s",
                page_url,
                str(exc)[:300],
            )

        # Respect the request delay between page scans.
        if index < len(page_urls) - 1:
            sleep(REQUEST_DELAY)

    detected_items = list(all_detected.values())

    try:
        saved_names = save_detected_technologies(
            db,
            website,
            detected_items,
        )
        db.commit()

    except Exception:
        db.rollback()
        raise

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
        .where(website_technologies.c.website_id == website.id)
        .order_by(Technology.name)
    )
    technology_details = []
    for row in db.execute(statement).all():
        technology = row[0]
        technology_details.append(
            {
                "id": technology.id,
                "name": technology.name,
                "category": technology.category,
                "vendor": technology.vendor,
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
        )

    return {
        "success": True,
        "website_id": website.id,
        "pages_scanned": len(page_urls),
        "technologies_detected": len(saved_names),
        "technologies": saved_names,
        "technology_details": technology_details,
    }
