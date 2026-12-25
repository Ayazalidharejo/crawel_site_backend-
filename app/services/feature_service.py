
import logging
import re

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.page import Page
from app.models.website import Website
from app.models.website_feature import WebsiteFeature


logger = logging.getLogger(__name__)


# Define recognizable patterns for common website features.
FEATURE_SIGNATURES = [
    {
        "name": "Navigation Menu",
        "category": "Navigation",
        "description": "Website navigation menu or header links.",
        "patterns": [
            r"<nav\b",
            r"role=[\"']navigation[\"']",
            r"navbar",
        ],
    },
    {
        "name": "Contact Form",
        "category": "Forms",
        "description": "A form that may allow visitors to contact the business.",
        "patterns": [
            r"contact[-_ ]?form",
            r"mailto:",
            r"name=[\"']message[\"']",
        ],
    },
    {
        "name": "Search Functionality",
        "category": "Search",
        "description": "Search input or search interface.",
        "patterns": [
            r"type=[\"']search[\"']",
            r"role=[\"']search[\"']",
            r"search-form",
        ],
    },
    {
        "name": "Booking / Reservation",
        "category": "Booking",
        "description": "Booking or reservation interface.",
        "patterns": [
            r"book now",
            r"reservation",
            r"booking",
            r"check availability",
        ],
    },
    {
        "name": "Login / Registration",
        "category": "Authentication",
        "description": "Login or account registration interface.",
        "patterns": [
            r"sign in",
            r"log in",
            r"login",
            r"register",
            r"create account",
        ],
    },
    {
        "name": "Newsletter Subscription",
        "category": "Marketing",
        "description": "Newsletter or email subscription interface.",
        "patterns": [
            r"newsletter",
            r"subscribe",
            r"email subscription",
        ],
    },
    {
        "name": "Social Media Links",
        "category": "Social",
        "description": "Links to social media platforms.",
        "patterns": [
            r"facebook\.com",
            r"instagram\.com",
            r"linkedin\.com",
            r"youtube\.com",
            r"x\.com",
        ],
    },
    {
        "name": "E-commerce / Shopping Cart",
        "category": "E-commerce",
        "description": "Shopping cart or online purchasing interface.",
        "patterns": [
            r"add to cart",
            r"shopping cart",
            r"woocommerce",
            r"shopify",
        ],
    },
    {
        "name": "Image Gallery",
        "category": "Media",
        "description": "Image gallery or lightbox interface.",
        "patterns": [
            r"image-gallery",
            r"photo-gallery",
            r"lightbox",
            r"data-gallery",
        ],
    },
    {
        "name": "FAQ Section",
        "category": "Content",
        "description": "Frequently asked questions section.",
        "patterns": [
            r"frequently asked questions",
            r"\bfaq\b",
            r"accordion",
        ],
    },
    {
        "name": "Video Content",
        "category": "Media",
        "description": "Embedded or hosted video content.",
        "patterns": [
            r"<video\b",
            r"youtube\.com/embed",
            r"vimeo\.com/video",
        ],
    },
    {
        "name": "Testimonials / Reviews",
        "category": "Social Proof",
        "description": "Customer testimonials or review sections.",
        "patterns": [
            r"testimonial",
            r"customer reviews",
            r"client reviews",
        ],
    },
]


def detect_page_features(html: str) -> list[dict]:
    """Identify feature signatures in stored text or HTML source."""

    source = html
    detected = []

    for feature in FEATURE_SIGNATURES:
        evidence = []
        for pattern in feature["patterns"]:
            match = re.search(pattern, source, flags=re.IGNORECASE)
            if match:
                evidence.append(match.group(0)[:120])

        if evidence:
            corroborated = len(evidence) > 1
            detected.append(
                {
                    "name": feature["name"],
                    "category": feature["category"],
                    "description": feature["description"],
                    "evidence": evidence,
                    "confidence": min(0.5 + 0.15 * len(evidence), 0.95),
                    "confidence_level": (
                        "corroborated" if corroborated else "probable"
                    ),
                    "detection_source": "stored_page_text_signature",
                    "confidence_method": (
                        "Heuristic based on the number of matching signatures; "
                        "not a calibrated probability."
                    ),
                }
            )

    return detected


def save_website_features(
    db: Session,
    website: Website,
    page: Page,
    detected_features: list[dict],
) -> list[str]:
    """Save detected features and avoid duplicate records."""

    saved_features = []

    for item in detected_features:
        # Each feature name must be unique within its website.
        existing_feature = db.scalar(
            select(WebsiteFeature).where(
                WebsiteFeature.website_id == website.id,
                WebsiteFeature.name == item["name"],
            )
        )

        if existing_feature is None:
            existing_feature = WebsiteFeature(
                website_id=website.id,
                source_page_id=page.id,
                name=item["name"],
                category=item["category"],
                description=item["description"],
                evidence=item.get("evidence"),
                confidence=item.get("confidence"),
                confidence_level=item.get("confidence_level"),
                detection_source=item.get("detection_source"),
                first_detected_at=func.now(),
                last_detected_at=func.now(),
            )
            db.add(existing_feature)
        else:
            # Update the source page when the same feature is found again.
            existing_feature.source_page_id = page.id
            existing_feature.category = item["category"]
            existing_feature.description = item["description"]
            existing_feature.evidence = item.get("evidence")
            existing_feature.confidence = item.get("confidence")
            existing_feature.confidence_level = item.get("confidence_level")
            existing_feature.detection_source = item.get("detection_source")
            existing_feature.last_detected_at = func.now()

        saved_features.append(item["name"])

    return saved_features


def analyze_website_features(
    db: Session,
    website: Website,
) -> dict:
    """Analyze crawled pages and save each website feature only once."""

    # Load all successfully crawled pages for this website.
    statement = (
        select(Page)
        .where(
            Page.website_id == website.id,
            Page.last_crawled_at.is_not(None),
        )
        .order_by(Page.id)
    )

    pages = db.scalars(statement).all()

    if not pages:
        return {
            "success": True,
            "website_id": website.id,
            "pages_scanned": 0,
            "pages_with_features": 0,
            "features_detected": 0,
            "features": [],
            "feature_details": [],
        }

    # Load existing features once to prevent duplicate database inserts.
    existing_statement = select(WebsiteFeature).where(
        WebsiteFeature.website_id == website.id
    )

    existing_features = {
        feature.name: feature
        for feature in db.scalars(existing_statement).all()
    }

    all_features = set()
    pages_with_features = 0

    try:
        for page in pages:

            # Analyze the saved title, description and readable content.
            source = " ".join([
                page.title or "",
                page.meta_description or "",
                page.content or "",
            ])

            detected = detect_page_features(source)

            if not detected:
                continue

            pages_with_features += 1

            for item in detected:
                feature_name = item["name"]

                # Reuse an existing feature instead of inserting a duplicate.
                existing_feature = existing_features.get(feature_name)

                if existing_feature is None:
                    existing_feature = WebsiteFeature(
                        website_id=website.id,
                        source_page_id=page.id,
                        name=feature_name,
                        category=item["category"],
                        description=item["description"],
                        evidence=item.get("evidence"),
                        confidence=item.get("confidence"),
                        confidence_level=item.get("confidence_level"),
                        detection_source=item.get("detection_source"),
                        first_detected_at=func.now(),
                        last_detected_at=func.now(),
                    )

                    db.add(existing_feature)

                    # Add it to memory immediately so later pages reuse it.
                    existing_features[feature_name] = existing_feature

                else:
                    # Keep the latest page where this feature was detected.
                    existing_feature.source_page_id = page.id
                    existing_feature.category = item["category"]
                    existing_feature.description = item["description"]
                    existing_feature.evidence = item.get("evidence")
                    existing_feature.confidence = item.get("confidence")
                    existing_feature.confidence_level = item.get(
                        "confidence_level"
                    )
                    existing_feature.detection_source = item.get(
                        "detection_source"
                    )
                    existing_feature.last_detected_at = func.now()

                all_features.add(feature_name)

        # Commit only after processing all pages successfully.
        db.commit()

    except Exception:
        db.rollback()

        logger.exception(
            "Feature detection failed for website %s",
            website.id,
        )

        raise

    return {
        "success": True,
        "website_id": website.id,
        "pages_scanned": len(pages),
        "pages_with_features": pages_with_features,
        "features_detected": len(all_features),
        "features": sorted(all_features),
        "feature_details": [
            {
                "id": feature.id,
                "name": feature.name,
                "category": feature.category,
                "description": feature.description,
                "source_page_id": feature.source_page_id,
                "evidence": feature.evidence,
                "confidence": feature.confidence,
                "confidence_level": feature.confidence_level or "unknown",
                "confidence_method": (
                    "Heuristic based on matching signatures; "
                    "not a calibrated probability."
                ),
                "detection_source": feature.detection_source,
                "first_detected_at": (
                    feature.first_detected_at.isoformat()
                    if feature.first_detected_at is not None
                    else None
                ),
                "last_detected_at": (
                    feature.last_detected_at.isoformat()
                    if feature.last_detected_at is not None
                    else None
                ),
            }
            for feature in sorted(
                existing_features.values(),
                key=lambda item: item.name,
            )
        ],
    }
