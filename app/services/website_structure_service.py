
from collections import Counter, deque
from urllib.parse import urlsplit

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.website import Website
from app.models.page import Page
from app.models.page_link import PageLink


# ============================================================
# 1. URL NORMALIZATION HELPERS
# ============================================================

def normalize_url(url: str) -> str:
    """
    Normalize URLs for comparison.

    This helps identify the homepage even when URLs contain
    www, uppercase hostnames, or trailing slashes.
    """

    parsed = urlsplit(url)

    hostname = (parsed.hostname or "").lower().removeprefix("www.")
    path = parsed.path.rstrip("/") or "/"

    # Query parameters are retained because they can identify
    # different pages in some website architectures.
    return f"{parsed.scheme.lower()}://{hostname}{path}?{parsed.query}"


def get_url_category(url: str) -> str:
    """
    Identify a basic page category from its URL path.

    Examples:
        /about-us       -> about-us
        /blog/article   -> blog
        /tour-packages  -> tour-packages

    This is URL-based classification, not confirmed semantic
    classification of the page content.
    """

    path_parts = [
        part
        for part in urlsplit(url).path.strip("/").split("/")
        if part
    ]

    if not path_parts:
        return "homepage"

    return path_parts[0].lower()


# ============================================================
# 2. WEBSITE STRUCTURE ANALYZER
# ============================================================

def analyze_website_structure(db: Session, website: Website) -> dict:
    """
    Analyze the stored pages and internal link relationships.

    Calculates:
    - Total and successfully crawled pages.
    - Homepage identification.
    - Incoming and outgoing internal links.
    - Parent page candidates.
    - Page depth from homepage.
    - Orphan pages.
    - Unreachable pages.
    - URL-based page categories.

    IMPORTANT:
    This service only reads existing database records.
    It does not create, update, or delete pages or links.
    """

    # --------------------------------------------------------
    # STEP 1: Load all page records belonging to this website.
    # --------------------------------------------------------

    pages = db.scalars(
        select(Page).where(Page.website_id == website.id)
    ).all()

    if not pages:
        return {
            "success": True,
            "website_id": website.id,
            "domain": website.domain,
            "message": "No pages have been discovered for this website.",
            "summary": {
                "total_pages": 0,
                "crawled_pages": 0,
                "pending_pages": 0,
                "failed_pages": 0,
                "total_internal_links": 0,
                "broken_internal_links": 0,
                "orphan_pages": 0,
                "pages_without_incoming_links": 0,
                "unreachable_pages": 0,
                "maximum_depth": 0,
                "average_depth": 0,
                "redirect_pages": 0,
            },
            "homepage": None,
            "categories": [],
            "pages": [],
        }

    # Create a lookup dictionary so pages can be accessed by ID.
    pages_by_id = {
        page.id: page
        for page in pages
    }

    page_ids = set(pages_by_id.keys())

    # --------------------------------------------------------
    # STEP 2: Load internal links for these website pages.
    # --------------------------------------------------------

    links = db.scalars(
        select(PageLink).where(
            PageLink.source_page_id.in_(page_ids)
        )
    ).all()

    # Ignore any relationship whose destination does not belong
    # to the same website. This protects the graph from invalid
    # cross-website relationships.
    valid_links = [
        link
        for link in links
        if link.target_page_id in page_ids
    ]
    broken_links = [
        link
        for link in valid_links
        if pages_by_id[link.target_page_id].http_status is not None
        and pages_by_id[link.target_page_id].http_status >= 400
    ]

    # --------------------------------------------------------
    # STEP 3: Build the incoming/outgoing link graph.
    # --------------------------------------------------------

    outgoing = {
        page_id: []
        for page_id in page_ids
    }

    incoming = {
        page_id: []
        for page_id in page_ids
    }

    for link in valid_links:

        outgoing[link.source_page_id].append(link.target_page_id)
        incoming[link.target_page_id].append(link.source_page_id)

    # --------------------------------------------------------
    # STEP 4: Identify the homepage.
    # --------------------------------------------------------

    normalized_homepage_url = normalize_url(website.url)

    homepage = next(
        (
            page
            for page in pages
            if normalize_url(page.url) == normalized_homepage_url
        ),
        None,
    )

    # If the registered URL does not match, use the root page
    # from the same domain as a fallback.
    if homepage is None:

        homepage = next(
            (
                page
                for page in pages
                if urlsplit(page.url).path in {"", "/"}
                and (
                    urlsplit(page.url).hostname or ""
                ).lower().removeprefix("www.") == website.domain.lower().removeprefix("www.")
            ),
            None,
        )

    # --------------------------------------------------------
    # STEP 5: Calculate shortest depth from the homepage.
    # --------------------------------------------------------

    depths = {}
    parent_candidates = {}

    if homepage is not None:

        # Homepage starts at depth zero.
        depths[homepage.id] = 0

        # BFS processes pages level by level.
        queue = deque([homepage.id])

        while queue:

            current_page_id = queue.popleft()
            current_depth = depths[current_page_id]

            for target_id in outgoing[current_page_id]:

                # Only the first visit records the shortest depth.
                if target_id not in depths:

                    depths[target_id] = current_depth + 1

                    # This is one shortest-path parent candidate,
                    # not necessarily the website's semantic parent.
                    parent_candidates[target_id] = current_page_id

                    queue.append(target_id)

    # --------------------------------------------------------
    # STEP 6: Calculate page-level statistics and categories.
    # --------------------------------------------------------

    category_counts = Counter()

    page_results = []

    orphan_pages = []
    unreachable_pages = []

    for page in pages:

        outgoing_count = len(outgoing[page.id])
        incoming_count = len(incoming[page.id])

        category = get_url_category(page.url)
        category_counts[category] += 1

        # A page is an orphan when no other stored page links to it.
        # The homepage is excluded from orphan classification.
        is_orphan = (
            page.id != homepage.id if homepage else True
        ) and incoming_count == 0

        # A page is unreachable when BFS cannot reach it from homepage.
        is_unreachable = (
            homepage is not None
            and page.id not in depths
        )

        if is_orphan:
            orphan_pages.append(page)

        if is_unreachable:
            unreachable_pages.append(page)

        parent_id = parent_candidates.get(page.id)

        parent_page = (
            pages_by_id.get(parent_id)
            if parent_id is not None
            else None
        )

        page_results.append({
            "id": page.id,
            "url": page.url,
            "title": page.title,
            "category": category,
            "http_status": page.http_status,
            "is_crawled": page.last_crawled_at is not None,
            "last_crawled_at": page.last_crawled_at,
            "incoming_links": incoming_count,
            "outgoing_links": outgoing_count,
            "depth": depths.get(page.id),
            "parent_page_id": parent_id,
            "parent_page_url": (
                parent_page.url if parent_page else None
            ),
            "is_orphan": is_orphan,
            "is_unreachable": is_unreachable,
        })

    # Sort pages by depth, placing unreachable pages at the end.
    page_results.sort(
        key=lambda item: (
            item["depth"] is None,
            item["depth"] if item["depth"] is not None else 0,
            item["url"],
        )
    )

    # --------------------------------------------------------
    # STEP 7: Build category summary.
    # --------------------------------------------------------

    categories = [
        {
            "name": category,
            "page_count": count,
        }
        for category, count in sorted(
            category_counts.items(),
            key=lambda item: item[0],
        )
    ]

    # --------------------------------------------------------
    # STEP 8: Calculate final website structure summary.
    # --------------------------------------------------------

    crawled_pages = sum(
        1
        for page in pages
        if page.last_crawled_at is not None
    )

    maximum_depth = max(depths.values(), default=0)
    average_depth = (
        round(sum(depths.values()) / len(depths), 2)
        if depths
        else 0
    )
    failed_pages = [
        page
        for page in pages
        if page.http_status is not None and page.http_status >= 400
    ]
    redirect_pages = [
        page
        for page in pages
        if page.http_status is not None
        and 300 <= page.http_status < 400
    ]

    return {
        "success": True,
        "website_id": website.id,
        "domain": website.domain,

        "summary": {
            "total_pages": len(pages),
            "crawled_pages": crawled_pages,
            "pending_pages": len(pages) - crawled_pages,
            "failed_pages": len(failed_pages),
            "total_internal_links": len(valid_links),
            "broken_internal_links": len(broken_links),
            "orphan_pages": len(orphan_pages),
            "pages_without_incoming_links": len(orphan_pages),
            "unreachable_pages": len(unreachable_pages),
            "maximum_depth": maximum_depth,
            "average_depth": average_depth,
            "redirect_pages": len(redirect_pages),
        },

        "homepage": (
            {
                "id": homepage.id,
                "url": homepage.url,
                "title": homepage.title,
            }
            if homepage else None
        ),

        "categories": categories,

        # All page records include their calculated structure data.
        "pages": page_results,

        # Return the actual orphan and unreachable page details.
        "orphan_page_urls": [
            page.url
            for page in orphan_pages
        ],

        "unreachable_page_urls": [
            page.url
            for page in unreachable_pages
        ],
        "failed_page_urls": [page.url for page in failed_pages],
        "broken_internal_link_urls": [
            pages_by_id[link.target_page_id].url
            for link in broken_links
        ],
        "hierarchy_note": (
            "Parent candidates and depths are shortest paths through stored "
            "internal links; URL categories are path-based, not semantic."
        ),
    }
