import hashlib
import re
from collections import Counter, defaultdict
from urllib.parse import urlsplit
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.page import Page
from app.models.website import Website


THIN_CONTENT_WORD_THRESHOLD = 300
CONTENT_EXCERPT_LENGTH = 240
TERM_LIMIT = 10
STOP_WORDS = frozenset(
    {
        "about",
        "after",
        "also",
        "and",
        "are",
        "because",
        "been",
        "before",
        "being",
        "but",
        "can",
        "could",
        "for",
        "from",
        "had",
        "has",
        "have",
        "into",
        "its",
        "more",
        "not",
        "our",
        "out",
        "over",
        "that",
        "the",
        "their",
        "them",
        "then",
        "there",
        "these",
        "they",
        "this",
        "those",
        "through",
        "under",
        "was",
        "were",
        "what",
        "when",
        "where",
        "which",
        "who",
        "will",
        "with",
        "would",
        "you",
        "your",
    }
)


def _classify_url_path(url: str) -> str:
    """Return a URL-pattern candidate, not a semantic content assertion."""

    segments = [
        part.casefold()
        for part in urlsplit(url).path.strip("/").split("/")
        if part
    ]
    if not segments:
        return "homepage_candidate"
    if segments[0] in {"blog", "news", "articles", "posts"}:
        return "article_candidate"
    if segments[0] in {"product", "products", "shop"}:
        return "product_candidate"
    if segments[0] in {"category", "categories", "collections"}:
        return "category_candidate"
    return "other"


def analyze_website_content(
    db: Session,
    website_id: int,
) -> dict[str, Any]:
    """Analyze persisted crawl text without fetching pages or using paid AI."""

    website = db.get(Website, website_id)
    if website is None:
        raise ValueError("Website not found.")

    pages = db.scalars(
        select(Page)
        .where(
            Page.website_id == website_id,
            Page.last_crawled_at.is_not(None),
        )
        .order_by(Page.id.asc())
    ).all()

    page_results: list[dict[str, Any]] = []
    duplicate_groups: dict[str, list[dict[str, Any]]] = defaultdict(list)

    for page in pages:
        content = (page.content or "").strip()
        normalized_content = " ".join(content.casefold().split())
        words = re.findall(r"[^\W_]+(?:['’][^\W_]+)*", content.casefold())
        term_counts = Counter(
            word
            for word in words
            if len(word) >= 3 and word not in STOP_WORDS
        )
        first_sentence = re.split(r"(?<=[.!?])\s+", content, maxsplit=1)[0]
        excerpt = first_sentence[:CONTENT_EXCERPT_LENGTH].strip()

        result = {
            "page_id": page.id,
            "url": page.url,
            "word_count": len(words),
            "content_type": _classify_url_path(page.url),
            "classification_source": "url_path_heuristic",
            "is_empty": not bool(content),
            "is_thin": 0 < len(words) < THIN_CONTENT_WORD_THRESHOLD,
            "thin_content_word_threshold": THIN_CONTENT_WORD_THRESHOLD,
            "content_excerpt": excerpt,
            "excerpt_method": "first_sentence_or_truncated_text",
            "frequent_terms": [
                {"term": term, "count": count}
                for term, count in term_counts.most_common(TERM_LIMIT)
            ],
            "content_hash": (
                hashlib.sha256(normalized_content.encode("utf-8")).hexdigest()
                if normalized_content
                else None
            ),
            "duplicate_content": False,
            "source_modified_at": None,
            "freshness_status": "unknown",
        }
        page_results.append(result)

        if normalized_content:
            duplicate_groups[result["content_hash"]].append(result)

    duplicate_content = []
    for content_hash, matching_pages in sorted(duplicate_groups.items()):
        if len(matching_pages) < 2:
            continue

        affected_urls = sorted(page["url"] for page in matching_pages)
        duplicate_content.append(
            {
                "content_hash": content_hash,
                "count": len(matching_pages),
                "affected_urls": affected_urls,
            }
        )
        for page_result in matching_pages:
            page_result["duplicate_content"] = True

    return {
        "success": True,
        "website_id": website.id,
        "domain": website.domain,
        "summary": {
            "total_pages_analyzed": len(page_results),
            "empty_pages": sum(page["is_empty"] for page in page_results),
            "thin_pages": sum(page["is_thin"] for page in page_results),
            "duplicate_content_groups": len(duplicate_content),
            "pages_in_duplicate_groups": sum(
                group["count"] for group in duplicate_content
            ),
        },
        "content_source": (
            "Stored crawler-extracted text; no live fetch or external AI."
        ),
        "freshness_note": (
            "Crawl timestamps are not source modification dates; freshness "
            "cannot be determined from the stored fields."
        ),
        "language_detection": {
            "status": "unavailable",
            "reason": "The stored page model has no declared or detected language.",
        },
        "duplicate_content": duplicate_content,
        "page_results": page_results,
    }
