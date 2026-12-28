from contextlib import contextmanager
import ipaddress
import json
import logging
import socket
import xml.etree.ElementTree as ET
from collections import deque
from datetime import datetime, timezone
from time import sleep
from typing import Any, Callable
from urllib.parse import urljoin, urlsplit, urlunsplit
from urllib.robotparser import RobotFileParser

import httpcore
import httpx
from bs4 import BeautifulSoup
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.website import Website
from app.models.page import Page
from app.models.crawl_history import CrawlHistory
from app.models.page_link import PageLink

# ============================================================
# CRAWLER CONFIGURATION
# ============================================================
# These settings control crawler performance and protect both
# our server and the target website from excessive requests.

REQUEST_TIMEOUT = 10.0
MAX_RESPONSE_SIZE = 2 * 1024 * 1024  # Maximum HTML response: 2 MB
ROBOTS_MAX_RESPONSE_SIZE = 512 * 1024
MAX_PAGES_PER_CRAWL = 30  # High-value pages per site (fast crawl + controlled DB size)
MAX_DEPTH = 4  # Maximum depth for newly discovered pages

REQUEST_DELAY = 0.6  # Delay between page requests
MAX_REDIRECTS = 5  # Maximum allowed redirects
MAX_SITEMAP_FILES = 2
MAX_SITEMAP_URLS = 2000
MAX_SITEMAP_RESPONSE_SIZE = 2 * 1024 * 1024

USER_AGENT = "GetIdeaBot/1.0 (+website research crawler)"
logger = logging.getLogger(__name__)


class RobotsDisallowedError(ValueError):
    """Raised when robots.txt disallows a URL before it is requested."""


def _resolve_public_addresses(hostname: str, port: int) -> list[str]:
    try:
        literal_ip = ipaddress.ip_address(hostname)
        addresses = [str(literal_ip)]
    except ValueError:
        try:
            resolved = socket.getaddrinfo(
                hostname,
                port,
                type=socket.SOCK_STREAM,
            )
        except socket.gaierror as exc:
            raise ValueError("Hostname could not be resolved.") from exc
        addresses = list(dict.fromkeys(item[4][0] for item in resolved))

    if not addresses:
        raise ValueError("Hostname could not be resolved.")
    if any(not ipaddress.ip_address(address).is_global for address in addresses):
        raise ValueError("Private network addresses are not allowed.")
    return addresses


class _PinnedNetworkBackend(httpcore.SyncBackend):
    """Connect to the public IP validated for the request's host."""

    def __init__(self) -> None:
        self._pinned_addresses: dict[str, str] = {}

    def pin(self, hostname: str, address: str) -> None:
        self._pinned_addresses[hostname.rstrip(".").casefold()] = address

    def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options=None,
    ):
        normalized_host = host.rstrip(".").casefold()
        address = self._pinned_addresses.get(normalized_host)
        if address is None:
            raise OSError("Unvalidated network host blocked.")

        return super().connect_tcp(
            address,
            port,
            timeout=timeout,
            local_address=local_address,
            socket_options=socket_options,
        )


class _HTTPcoreStream(httpx.SyncByteStream):
    def __init__(
        self,
        response: httpcore.Response,
        request: httpx.Request,
    ) -> None:
        self._response = response
        self._request = request

    def __iter__(self):
        try:
            yield from self._response.iter_stream()
        except httpcore.TimeoutException as exc:
            raise httpx.ReadTimeout(str(exc), request=self._request) from exc
        except httpcore.NetworkError as exc:
            raise httpx.ReadError(str(exc), request=self._request) from exc
        except httpcore.ProtocolError as exc:
            raise httpx.ProtocolError(str(exc), request=self._request) from exc

    def close(self) -> None:
        self._response.close()


class _PublicPinnedTransport(httpx.BaseTransport):
    """Route HTTP requests only to the public IP validated for each URL."""

    def __init__(self) -> None:
        self._network_backend = _PinnedNetworkBackend()
        self._pool = httpcore.ConnectionPool(
            network_backend=self._network_backend,
        )

    def pin_url(self, url: str) -> str:
        validated_url = validate_public_url(url)
        parsed = urlsplit(validated_url)
        hostname = (parsed.hostname or "").encode("idna").decode("ascii").lower()
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        addresses = _resolve_public_addresses(hostname, port)
        self._network_backend.pin(hostname, addresses[0])
        return validated_url

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        try:
            response = self._pool.handle_request(
                httpcore.Request(
                    method=request.method,
                    url=str(request.url).encode("ascii"),
                    headers=request.headers.raw,
                    content=request.stream,
                    extensions=request.extensions,
                )
            )
        except httpcore.TimeoutException as exc:
            raise httpx.TimeoutException(str(exc), request=request) from exc
        except httpcore.NetworkError as exc:
            raise httpx.NetworkError(str(exc), request=request) from exc
        except httpcore.ProtocolError as exc:
            raise httpx.ProtocolError(str(exc), request=request) from exc

        return httpx.Response(
            status_code=response.status,
            headers=response.headers,
            stream=_HTTPcoreStream(response, request),
            extensions=response.extensions,
            request=request,
        )

    def close(self) -> None:
        self._pool.close()


@contextmanager
def _safe_http_client():
    transport = _PublicPinnedTransport()
    with httpx.Client(
        transport=transport,
        timeout=REQUEST_TIMEOUT,
        follow_redirects=False,
        headers={"User-Agent": USER_AGENT},
    ) as client:
        yield client, transport.pin_url


# ============================================================
# 1. PUBLIC URL VALIDATION
# ============================================================
def validate_public_url(url: str) -> str:
    """
    Validate a URL before making an HTTP request.

    Security:
    - Only HTTP and HTTPS URLs are accepted.
    - URLs containing username/password are rejected.
    - Localhost and private network destinations are blocked.
    - DNS results are checked to prevent requests to private IPs.
    """

    parsed = urlsplit(url)

    if parsed.scheme.lower() not in {"http", "https"}:
        raise ValueError("Only HTTP and HTTPS URLs are supported.")

    if not parsed.hostname:
        raise ValueError("Invalid website hostname.")

    if parsed.username or parsed.password:
        raise ValueError("URLs containing credentials are not allowed.")

    # Convert international domain names into standard ASCII format.
    hostname = parsed.hostname.encode("idna").decode("ascii").lower()

    if hostname == "localhost" or hostname.endswith(".localhost"):
        raise ValueError("Localhost cannot be crawled.")

    try:
        # Resolve the hostname to check its destination IP addresses.
        addresses = socket.getaddrinfo(
            hostname,
            parsed.port or (443 if parsed.scheme.lower() == "https" else 80),
            type=socket.SOCK_STREAM,
        )

        if not addresses:
            raise ValueError("Hostname could not be resolved.")

        # Reject private, reserved, loopback, and other non-public IPs.
        for address in addresses:
            ip = ipaddress.ip_address(address[4][0])

            if not ip.is_global:
                raise ValueError("Private network addresses are not allowed.")

    except socket.gaierror as exc:
        raise ValueError("Hostname could not be resolved.") from exc

    # Remove fragments because they do not identify separate pages.
    return urlunsplit(
        (
            parsed.scheme.lower(),
            parsed.netloc,
            parsed.path or "/",
            parsed.query,
            "",
        )
    )


# ============================================================
# 2. FETCH HTML
# ============================================================
def fetch_html(
    url: str,
    url_allowed: Callable[[str], bool] | None = None,
):
    """
    Download an HTML page while enforcing security and resource limits.

    Returns:
        html: Downloaded HTML content.
        current_url: Final URL after redirects.
        status_code: HTTP response status.
    """

    with _safe_http_client() as (client, pin_url):
        current_url = pin_url(url)

        for redirect_number in range(MAX_REDIRECTS + 1):
            if url_allowed is not None and not url_allowed(current_url):
                raise RobotsDisallowedError(
                    "URL is disallowed by robots.txt."
                )

            with client.stream("GET", current_url) as response:

                # Validate every redirect destination before following it.
                if response.status_code in {301, 302, 303, 307, 308}:
                    location = response.headers.get("location")

                    if not location or redirect_number >= MAX_REDIRECTS:
                        raise ValueError("Invalid or excessive redirects.")

                    current_url = pin_url(urljoin(current_url, location))
                    continue

                response.raise_for_status()

                # Only process HTML documents.
                content_type = response.headers.get("content-type", "").lower()

                if "text/html" not in content_type:
                    raise ValueError("URL did not return an HTML document.")

                # Read response in chunks to enforce the maximum size.
                chunks = []
                total_size = 0

                for chunk in response.iter_bytes():
                    total_size += len(chunk)

                    if total_size > MAX_RESPONSE_SIZE:
                        raise ValueError("Page exceeds the 2 MB limit.")

                    chunks.append(chunk)

                # Decode HTML safely, replacing invalid characters.
                html = b"".join(chunks).decode(
                    response.encoding or "utf-8",
                    errors="replace",
                )

                return html, current_url, response.status_code

    raise ValueError("Unable to fetch the page.")


def fetch_robots_txt(website_url: str) -> tuple[str, str]:
    """Fetch robots.txt with the crawler's URL, redirect, and size guards."""

    with _safe_http_client() as (client, pin_url):
        validated_url = pin_url(website_url)
        parsed = urlsplit(validated_url)
        robots_url = urlunsplit(
            (parsed.scheme, parsed.netloc, "/robots.txt", "", "")
        )
        current_url = pin_url(robots_url)

        for redirect_number in range(MAX_REDIRECTS + 1):
            with client.stream("GET", current_url) as response:
                if response.status_code in {301, 302, 303, 307, 308}:
                    location = response.headers.get("location")
                    if not location or redirect_number >= MAX_REDIRECTS:
                        raise ValueError("Invalid or excessive robots.txt redirects.")
                    current_url = pin_url(
                        urljoin(current_url, location)
                    )
                    continue

                if response.status_code == 404:
                    return "", "not_found"
                if response.status_code in {401, 403}:
                    return "User-agent: *\nDisallow: /\n", "forbidden"
                response.raise_for_status()

                chunks = []
                total_size = 0
                for chunk in response.iter_bytes():
                    total_size += len(chunk)
                    if total_size > ROBOTS_MAX_RESPONSE_SIZE:
                        raise ValueError("robots.txt exceeds the size limit.")
                    chunks.append(chunk)

                text = b"".join(chunks).decode(
                    response.encoding or "utf-8",
                    errors="replace",
                )
                return text, "available"

    raise ValueError("Unable to fetch robots.txt.")


def fetch_sitemap_data(
    website_url: str,
    robots_text: str,
) -> dict[str, Any]:
    """Fetch a bounded set of public sitemap files and extract same-site URLs."""

    website = urlsplit(validate_public_url(website_url))
    website_domain = (website.hostname or "").lower().removeprefix("www.")
    root_sitemap = urlunsplit(
        (website.scheme, website.netloc, "/sitemap.xml", "", "")
    )
    sitemap_queue = []
    for line in robots_text.splitlines():
        directive, separator, value = line.partition(":")
        if separator and directive.strip().casefold() == "sitemap":
            sitemap_queue.append(value.strip())
    if not sitemap_queue:
        sitemap_queue.append(root_sitemap)

    locations = []
    page_urls = []
    seen_locations = set()
    seen_page_urls = set()
    errors = []
    found_urlset = False
    saw_not_found = False

    with _safe_http_client() as (client, pin_url):
        while sitemap_queue and len(locations) < MAX_SITEMAP_FILES:
            candidate = sitemap_queue.pop(0)
            try:
                current_url = pin_url(candidate)
                if current_url in seen_locations:
                    continue
                seen_locations.add(current_url)
                locations.append(current_url)

                payload = bytearray()
                for redirect_number in range(MAX_REDIRECTS + 1):
                    with client.stream("GET", current_url) as response:
                        if response.status_code in {301, 302, 303, 307, 308}:
                            location = response.headers.get("location")
                            if (
                                not location
                                or redirect_number >= MAX_REDIRECTS
                            ):
                                raise ValueError(
                                    "Invalid or excessive sitemap redirects."
                                )
                            current_url = pin_url(
                                urljoin(current_url, location)
                            )
                            continue

                        if response.status_code == 404:
                            saw_not_found = True
                            break
                        response.raise_for_status()
                        for chunk in response.iter_bytes():
                            payload.extend(chunk)
                            if len(payload) > MAX_SITEMAP_RESPONSE_SIZE:
                                raise ValueError(
                                    "Sitemap exceeds the size limit."
                                )
                        break
                else:
                    raise ValueError("Unable to fetch sitemap.")

                if not payload:
                    continue

                root = ET.fromstring(payload)
                root_name = root.tag.rsplit("}", 1)[-1].casefold()
                if root_name == "sitemapindex":
                    for entry in root:
                        if entry.tag.rsplit("}", 1)[-1].casefold() != "sitemap":
                            continue
                        loc = next(
                            (
                                child.text.strip()
                                for child in entry
                                if child.tag.rsplit("}", 1)[-1].casefold()
                                == "loc"
                                and child.text
                                and child.text.strip()
                            ),
                            None,
                        )
                        if loc and loc not in seen_locations:
                            sitemap_queue.append(loc)
                elif root_name == "urlset":
                    found_urlset = True
                    for entry in root:
                        if entry.tag.rsplit("}", 1)[-1].casefold() != "url":
                            continue
                        loc = next(
                            (
                                child.text.strip()
                                for child in entry
                                if child.tag.rsplit("}", 1)[-1].casefold()
                                == "loc"
                                and child.text
                                and child.text.strip()
                            ),
                            None,
                        )
                        if not loc:
                            continue
                        parsed_url = urlsplit(loc)
                        loc_domain = (
                            (parsed_url.hostname or "")
                            .lower()
                            .removeprefix("www.")
                        )
                        if (
                            parsed_url.scheme.lower() in {"http", "https"}
                            and loc_domain == website_domain
                            and loc not in seen_page_urls
                        ):
                            seen_page_urls.add(loc)
                            page_urls.append(loc)
                            if len(page_urls) >= MAX_SITEMAP_URLS:
                                break
                else:
                    errors.append("Sitemap XML root is not urlset or sitemapindex.")
            except (
                ET.ParseError,
                httpx.HTTPError,
                UnicodeError,
                ValueError,
            ) as exc:
                errors.append(str(exc)[:300])

    if found_urlset:
        status = "available"
    elif errors:
        status = "error"
    elif saw_not_found:
        status = "not_found"
    else:
        status = "unavailable"

    return {
        "status": status,
        "locations": locations,
        "page_urls": page_urls,
        "error": "; ".join(errors[:5]) or None,
    }


# ============================================================
# 3. EXTRACT PAGE DATA AND INTERNAL LINKS
# ============================================================


def extract_page_data(html: str, page_url: str, website_domain: str):
    """
    Extract page content, internal links, and SEO metadata.

    All SEO information is extracted from the HTML already downloaded
    by the crawler, avoiding additional HTTP requests.
    """

    soup = BeautifulSoup(html, "lxml")

    # --------------------------------------------------------
    # 1. BASIC PAGE INFORMATION
    # --------------------------------------------------------

    title = soup.title.get_text(" ", strip=True) if soup.title else None

    description_tag = soup.find(
        "meta",
        attrs={"name": lambda value: value and value.lower() == "description"},
    )

    description = (
        description_tag.get("content", "").strip() if description_tag else None
    )

    # --------------------------------------------------------
    # 2. CANONICAL URL
    # --------------------------------------------------------

    canonical_tag = soup.find(
        "link",
        rel=lambda value: value
        and "canonical"
        in [
            item.lower()
            for item in (value if isinstance(value, list) else value.split())
        ],
    )

    canonical_url = None

    if canonical_tag and canonical_tag.get("href"):
        canonical_url = urljoin(
            page_url,
            canonical_tag["href"].strip(),
        )

    # --------------------------------------------------------
    # 3. ROBOTS DIRECTIVES
    # --------------------------------------------------------

    robots_tag = soup.find(
        "meta",
        attrs={"name": lambda value: value and value.lower() == "robots"},
    )

    robots_directives = robots_tag.get("content", "").strip() if robots_tag else None

    # --------------------------------------------------------
    # 4. OPEN GRAPH METADATA
    # --------------------------------------------------------

    def get_meta_content(property_name: str):
        """Return the content of an Open Graph meta property."""

        tag = soup.find(
            "meta",
            attrs={"property": property_name},
        )

        return tag.get("content", "").strip() if tag else None

    og_title = get_meta_content("og:title")
    og_description = get_meta_content("og:description")

    og_image_value = get_meta_content("og:image")

    og_image = urljoin(page_url, og_image_value) if og_image_value else None

    def get_named_meta_content(name: str) -> str | None:
        tag = soup.find(
            "meta",
            attrs={"name": lambda value: value and value.casefold() == name},
        )
        return tag.get("content", "").strip() if tag else None

    twitter_card = get_named_meta_content("twitter:card")
    twitter_title = get_named_meta_content("twitter:title")
    twitter_description = get_named_meta_content("twitter:description")
    twitter_image_value = get_named_meta_content("twitter:image")
    twitter_image = (
        urljoin(page_url, twitter_image_value)
        if twitter_image_value
        else None
    )

    structured_data_types = set()
    structured_data_invalid_count = 0

    def collect_structured_types(value: Any) -> None:
        if isinstance(value, dict):
            schema_type = value.get("@type")
            if isinstance(schema_type, str) and schema_type.strip():
                structured_data_types.add(schema_type.strip())
            elif isinstance(schema_type, list):
                structured_data_types.update(
                    item.strip()
                    for item in schema_type
                    if isinstance(item, str) and item.strip()
                )
            for nested in value.values():
                if isinstance(nested, (dict, list)):
                    collect_structured_types(nested)
        elif isinstance(value, list):
            for nested in value:
                collect_structured_types(nested)

    for structured_script in soup.find_all(
        "script",
        attrs={"type": lambda value: value and value.casefold() == "application/ld+json"},
    ):
        try:
            collect_structured_types(
                json.loads(structured_script.string or structured_script.get_text())
            )
        except (json.JSONDecodeError, TypeError, RecursionError):
            structured_data_invalid_count += 1

    # --------------------------------------------------------
    # 5. HEADING STRUCTURE
    # --------------------------------------------------------

    heading_structure = []

    for heading in soup.find_all(["h1", "h2", "h3", "h4", "h5", "h6"]):
        heading_structure.append(
            {
                "tag": heading.name,
                "text": heading.get_text(" ", strip=True)[:500],
            }
        )

    h1_count = len(soup.find_all("h1"))

    # --------------------------------------------------------
    # 6. IMAGE SEO STATISTICS
    # --------------------------------------------------------

    images = soup.find_all("img")

    image_count = len(images)
    image_details = []
    for image in images[:100]:
        image_source = image.get("src")
        image_details.append(
            {
                "src": (
                    urljoin(page_url, str(image_source).strip())
                    if image_source
                    else None
                ),
                "alt": (
                    str(image.get("alt") or "")
                    if image.has_attr("alt")
                    else None
                ),
                "alt_attribute_present": image.has_attr("alt"),
            }
        )

    # Keep the existing aggregate for callers that count both cases together.
    images_missing_alt = sum(
        1 for image in images if not image.get("alt") or not image.get("alt").strip()
    )
    images_empty_alt = sum(
        1
        for image in images
        if image.has_attr("alt")
        and not str(image.get("alt") or "").strip()
    )

    # --------------------------------------------------------
    # 7. INTERNAL LINKS
    # --------------------------------------------------------

    links = {}
    external_links = set()

    for anchor in soup.find_all("a", href=True):

        absolute_url = urljoin(page_url, anchor["href"].strip())
        parsed = urlsplit(absolute_url)

        if parsed.scheme.lower() not in {"http", "https"}:
            continue

        if not parsed.hostname:
            continue

        link_domain = parsed.hostname.lower().removeprefix("www.")

        if link_domain != website_domain:
            if len(external_links) < 100:
                external_links.add(
                    urlunsplit(
                        (
                            parsed.scheme.lower(),
                            parsed.netloc.lower(),
                            parsed.path or "/",
                            parsed.query,
                            "",
                        )
                    )
                )
            continue

        clean_url = urlunsplit(
            (
                parsed.scheme.lower(),
                parsed.netloc.lower(),
                parsed.path or "/",
                parsed.query,
                "",
            )
        )

        link_text = anchor.get_text(" ", strip=True)[:500] or None

        if len(links) < MAX_PAGES_PER_CRAWL:
            links[clean_url] = link_text

    # --------------------------------------------------------
    # 8. READABLE PAGE CONTENT
    # --------------------------------------------------------

    # Remove elements that do not contain useful readable text.
    for element in soup(["script", "style", "noscript", "svg"]):
        element.decompose()

    main_content = soup.find("main") or soup.find("article") or soup.body or soup
    content = main_content.get_text(" ", strip=True)

    return {
        "title": title,
        "description": description,
        "content": content[:100000],
        "links": links,
        # SEO metadata.
        "h1_count": h1_count,
        "canonical_url": canonical_url,
        "robots_directives": robots_directives,
        "og_title": og_title,
        "og_description": og_description,
        "og_image": og_image,
        "twitter_card": twitter_card,
        "twitter_title": twitter_title,
        "twitter_description": twitter_description,
        "twitter_image": twitter_image,
        "structured_data_types": sorted(structured_data_types),
        "structured_data_invalid_count": structured_data_invalid_count,
        "image_count": image_count,
        "images_missing_alt": images_missing_alt,
        "images_empty_alt": images_empty_alt,
        "images": image_details,
        "external_links": sorted(external_links)[:100],
        "heading_structure": heading_structure,
    }


# ============================================================
# 4. SAVE PAGE-TO-PAGE RELATIONSHIPS
# ============================================================
def save_page_links(
    db: Session,
    source_page: Page,
    discovered_links: dict,
    website_id: int,
):
    """
    Save relationships between source pages and destination pages.

    - Create destination Page records when they do not exist.
    - Save relationships in the page_links table.
    - Avoid duplicate source-to-target relationships.
    - Refresh anchor text when the relationship is discovered again.
    """

    # Ensure the source page has a database ID before creating relationships.
    db.flush()

    for link_url, link_text in discovered_links.items():

        # Find the destination page or create a placeholder record.
        target_page = db.scalar(
            select(Page).where(
                Page.website_id == website_id,
                Page.url == link_url,
            )
        )

        if target_page is None:
            target_page = Page(
                website_id=website_id,
                url=link_url,
            )

            db.add(target_page)

            # Generate the destination page ID for its relationship.
            db.flush()

        # Check whether this source-to-target relationship already exists.
        existing_link = db.scalar(
            select(PageLink).where(
                PageLink.source_page_id == source_page.id,
                PageLink.target_page_id == target_page.id,
            )
        )

        if existing_link is None:

            # Create a new internal link relationship.
            db.add(
                PageLink(
                    source_page_id=source_page.id,
                    target_page_id=target_page.id,
                    link_text=link_text,
                )
            )

        else:

            # Refresh visible anchor text when the page is crawled again.
            existing_link.link_text = link_text


# ============================================================
# 5. INITIALIZE PENDING PAGE QUEUE
# ============================================================
def get_initial_crawl_queue(db: Session, website: Website):
    """
    Build the initial crawl queue.

    Priority:
    1. Previously discovered pages that have not been crawled.
    2. The registered homepage.

    Pending pages are assigned MAX_DEPTH because they are already
    discovered destinations. We fetch them but do not expand their
    outgoing links further in this resume pass.

    One slot is reserved for the homepage so it is not starved when
    the database contains many pending pages.
    """

    # Reserve one processing slot for the registered homepage.
    pending_limit = max(0, MAX_PAGES_PER_CRAWL - 1)

    # Retrieve previously discovered pages that remain uncrawled.
    pending_pages = db.scalars(
        select(Page.url)
        .where(
            Page.website_id == website.id,
            Page.last_crawled_at.is_(None),
            Page.url != website.url,
        )
        .order_by(Page.discovered_at.asc(), Page.id.asc())
        .limit(pending_limit)
    ).all()

    # Use deque for efficient removal from the beginning of the queue.
    queue = deque()

    # Add pending pages first so unfinished work gets priority.
    for page_url in pending_pages:
        queue.append((page_url, MAX_DEPTH))

    # Always add the homepage to refresh the website and discover new links.
    queue.append((website.url, 0))

    # Track queued URLs so duplicates are not added during traversal.
    queued = {page_url for page_url, _ in queue}

    return queue, queued


# ============================================================
# 6. MAIN WEBSITE CRAWLER
# ============================================================
def crawl_website(
    db: Session,
    website: Website,
    progress_callback: Callable[[dict], None] | None = None,
    cancel_check: Callable[[], bool] | None = None,
):
    """
    Crawl internal website pages using breadth-first traversal.

    Main responsibilities:
    1. Create a crawl history record.
    2. Resume previously discovered pending pages.
    3. Fetch pages within configured limits.
    4. Extract page content and metadata.
    5. Save or update Page records.
    6. Save internal page relationships.
    7. Avoid duplicate page visits and link relationships.
    8. Update crawl history and report errors.

    Pending pages are retried in later crawl operations if they fail.
    """

    # Create a new crawl history record for this operation.
    crawl = CrawlHistory(
        website_id=website.id,
        status="processing",
        started_at=datetime.now(timezone.utc),
    )

    db.add(crawl)
    db.commit()
    db.refresh(crawl)

    # Keep the ID separately so it remains available after a rollback.
    crawl_id = crawl.id

    # Normalize the registered domain for internal-link comparisons.
    domain = website.domain.lower().removeprefix("www.")

    try:
        robots_text, robots_status = fetch_robots_txt(website.url)
        robots_parser = RobotFileParser()
        robots_parser.set_url(website.url)
        try:
            robots_parser.parse(robots_text.splitlines())
        except (TypeError, ValueError, UnicodeError) as exc:
            raise ValueError("Could not parse robots.txt policy.") from exc
        robots_crawl_delay = (
            robots_parser.crawl_delay(USER_AGENT)
            or robots_parser.crawl_delay("*")
            or 0
        )
        request_delay = max(REQUEST_DELAY, robots_crawl_delay)
        sitemap_data = fetch_sitemap_data(website.url, robots_text)

        crawl_record = db.get(CrawlHistory, crawl_id)
        if crawl_record is not None:
            crawl_record.robots_status = robots_status
            crawl_record.sitemap_status = sitemap_data["status"]
            crawl_record.sitemap_locations = sitemap_data["locations"]
            crawl_record.sitemap_page_urls = sitemap_data["page_urls"]
            crawl_record.sitemap_error = sitemap_data["error"]
            db.commit()

        existing_page_urls = set(
            db.scalars(
                select(Page.url).where(Page.website_id == website.id)
            ).all()
        )
        for sitemap_page_url in sitemap_data["page_urls"]:
            if sitemap_page_url not in existing_page_urls:
                db.add(
                    Page(
                        website_id=website.id,
                        url=sitemap_page_url,
                    )
                )
                existing_page_urls.add(sitemap_page_url)
        db.commit()

        # Initialize the queue with existing pending pages and homepage.
        queue, queued = get_initial_crawl_queue(db, website)

        # Track visited URLs to avoid duplicate requests in this crawl.
        visited = set()

        processed = 0
        errors = []
        skipped = 0
        skipped_urls = []
        cancelled = False

        def report_progress() -> None:
            if progress_callback is None:
                return

            attempted = processed + len(errors) + skipped
            progress_callback(
                {
                    "pages_discovered": len(visited) + len(queue),
                    "pages_processed": processed,
                    "pages_failed": len(errors),
                    "pages_skipped": skipped,
                    "progress": min(
                        94,
                        int(attempted / MAX_PAGES_PER_CRAWL * 90) + 5,
                    ),
                    "progress_message": "Crawling website pages",
                }
            )

        # Continue while URLs remain and the page limit has not been reached.
        while (
            queue
            and processed + len(errors) + skipped < MAX_PAGES_PER_CRAWL
        ):
            if cancel_check is not None and cancel_check():
                cancelled = True
                break

            current_url, depth = queue.popleft()
            queued.discard(current_url)

            # Do not process the same URL more than once per crawl.
            if current_url in visited:
                continue

            visited.add(current_url)

            # Do not follow links beyond the configured crawl depth.
            if depth > MAX_DEPTH:
                continue

            if not robots_parser.can_fetch(USER_AGENT, current_url):
                skipped += 1
                skipped_urls.append(current_url)
                crawl_record = db.get(CrawlHistory, crawl_id)
                if crawl_record is not None:
                    crawl_record.pages_skipped = skipped
                    crawl_record.pages_discovered = len(visited) + len(queue)
                    db.commit()
                report_progress()
                continue

            try:

                # Fetch the page and validate its final redirect destination.
                html, final_url, http_status = fetch_html(
                    current_url,
                    url_allowed=lambda url: robots_parser.can_fetch(
                        USER_AGENT,
                        url,
                    ),
                )

                final_hostname = urlsplit(final_url).hostname

                if not final_hostname:
                    raise ValueError("Final page URL has no hostname.")

                final_domain = final_hostname.lower().removeprefix("www.")

                # Never save redirected pages belonging to another domain.
                if final_domain != domain:
                    raise ValueError("Redirect destination belongs to another domain.")

                # Extract page metadata, content, and internal links.
                page_data = extract_page_data(
                    html,
                    final_url,
                    domain,
                )

                # Find the page by website and final URL.
                statement = select(Page).where(
                    Page.website_id == website.id,
                    Page.url == final_url,
                )

                page = db.scalar(statement)

                if page is None:

                    # Create a new page only when it does not already exist.
                    page = Page(
                        website_id=website.id,
                        url=final_url,
                    )

                    db.add(page)

                # Update the page's latest extracted information.
                page.title = page_data["title"]
                page.meta_description = page_data["description"]
                page.content = page_data["content"]
                page.http_status = http_status

                # Update SEO metadata extracted from the same HTML response.
                page.h1_count = page_data["h1_count"]
                page.canonical_url = page_data["canonical_url"]
                page.robots_directives = page_data["robots_directives"]
                page.og_title = page_data["og_title"]
                page.og_description = page_data["og_description"]
                page.og_image = page_data["og_image"]
                page.twitter_card = page_data["twitter_card"]
                page.twitter_title = page_data["twitter_title"]
                page.twitter_description = page_data["twitter_description"]
                page.twitter_image = page_data["twitter_image"]
                page.structured_data_types = page_data[
                    "structured_data_types"
                ]
                page.structured_data_invalid_count = page_data[
                    "structured_data_invalid_count"
                ]
                page.image_count = page_data["image_count"]
                page.images_missing_alt = page_data["images_missing_alt"]
                page.images_empty_alt = page_data["images_empty_alt"]
                page.images = page_data["images"]
                page.external_links = page_data["external_links"]
                page.heading_structure = page_data["heading_structure"]

                # Update the successful crawl timestamp.
                page.last_crawled_at = datetime.now(timezone.utc)

                # Ensure the source page has an ID before saving its links.
                db.flush()

                # Save internal page relationships.
                # This also creates placeholder records for new destinations.
                save_page_links(
                    db=db,
                    source_page=page,
                    discovered_links=page_data["links"],
                    website_id=website.id,
                )

                # Only expand links from normal BFS pages.
                # Resumed pending pages use MAX_DEPTH and therefore do not
                # expand their outgoing links further in this crawl.
                if depth < MAX_DEPTH:

                    for link_url in page_data["links"]:

                        # Do not queue a URL already visited or waiting in queue.
                        if link_url not in visited and link_url not in queued:
                            queue.append((link_url, depth + 1))
                            queued.add(link_url)

                # Use the homepage title as the website name.
                # Checking depth ensures a subpage cannot become the site name.
                if depth == 0 and page_data["title"]:
                    website.name = page_data["title"][:255]

                processed += 1

                # Save progress after each successfully processed page.
                crawl_record = db.get(CrawlHistory, crawl_id)

                if crawl_record:
                    crawl_record.pages_processed = processed
                    crawl_record.pages_discovered = len(visited) + len(queue)

                db.commit()

            except RobotsDisallowedError:
                skipped += 1
                skipped_urls.append(current_url)
                db.rollback()
                crawl_record = db.get(CrawlHistory, crawl_id)
                if crawl_record is not None:
                    crawl_record.pages_processed = processed
                    crawl_record.pages_skipped = skipped
                    crawl_record.pages_failed = len(errors)
                    crawl_record.pages_discovered = len(visited) + len(queue)
                    db.commit()

            except Exception as exc:

                # Record the individual page error without stopping the full crawl.
                errors.append(
                    {
                        "url": current_url,
                        "error": str(exc)[:500],
                    }
                )

                # Roll back only the failed page's pending database changes.
                db.rollback()

                # Reload crawl history because rollback expires ORM objects.
                crawl_record = db.get(CrawlHistory, crawl_id)

                if crawl_record:
                    crawl_record.pages_processed = processed
                    crawl_record.pages_failed = len(errors)
                    crawl_record.error_message = str(errors[:20])[:2000]

                    response = getattr(exc, "response", None)
                    status_code = getattr(response, "status_code", None)
                    if isinstance(status_code, int):
                        failed_page = db.scalar(
                            select(Page).where(
                                Page.website_id == website.id,
                                Page.url == current_url,
                            )
                        )
                        if failed_page is None:
                            failed_page = Page(
                                website_id=website.id,
                                url=current_url,
                            )
                            db.add(failed_page)
                        failed_page.http_status = status_code

                    db.commit()

                # Failed pages are not marked as crawled.
                # Their last_crawled_at remains NULL, allowing the next
                # crawl operation to pick them up again.

            report_progress()

            if (
                queue
                and processed + len(errors) + skipped
                < MAX_PAGES_PER_CRAWL
            ):
                sleep(request_delay)

        # Reload crawl history before setting its final status.
        crawl_record = db.get(CrawlHistory, crawl_id)
        sitemap_coverage = None

        if crawl_record:
            sitemap_page_urls = set(sitemap_data["page_urls"])
            crawled_page_urls = set(
                db.scalars(
                    select(Page.url).where(
                        Page.website_id == website.id,
                        Page.last_crawled_at.is_not(None),
                    )
                ).all()
            )
            sitemap_coverage = (
                {
                    "sitemap_urls_not_crawled": sorted(
                        sitemap_page_urls - crawled_page_urls
                    )[:MAX_SITEMAP_URLS],
                    "crawled_urls_missing_from_sitemap": sorted(
                        crawled_page_urls - sitemap_page_urls
                    )[:MAX_SITEMAP_URLS],
                }
                if sitemap_data["status"] == "available"
                else None
            )
            crawl_record.status = (
                "cancelled"
                if cancelled
                else (
                    "completed"
                    if not errors
                    else "completed_with_errors"
                )
            )

            crawl_record.pages_processed = processed
            crawl_record.pages_skipped = skipped
            crawl_record.pages_discovered = len(visited)
            crawl_record.error_message = str(errors[:20])[:2000] if errors else None
            crawl_record.completed_at = datetime.now(timezone.utc)

            db.commit()

        # Return a summary of the crawl operation.
        return {
            "success": not cancelled,
            "cancelled": cancelled,
            "website_id": website.id,
            "crawl_id": crawl_id,
            "pages_discovered": len(visited),
            "pages_processed": processed,
            "pages_failed": len(errors),
            "pages_skipped": skipped,
            "pages_remaining": len(queue),
            "errors": errors[:20],
            "robots_status": robots_status,
            "robots_disallowed_urls": skipped_urls[:20],
            "sitemap": {
                "status": sitemap_data["status"],
                "locations": sitemap_data["locations"],
                "page_count": len(sitemap_data["page_urls"]),
                "coverage": sitemap_coverage,
                "error": sitemap_data["error"],
            },
        }

    except Exception as exc:

        # Roll back pending changes if the complete crawl operation fails.
        db.rollback()

        # Mark the crawl history as failed.
        crawl_record = db.get(CrawlHistory, crawl_id)

        if crawl_record:
            crawl_record.status = "failed"
            crawl_record.error_message = str(exc)[:2000]
            crawl_record.completed_at = datetime.now(timezone.utc)
            db.commit()

        logger.exception(
            "Website crawl failed before completion: website_id=%s",
            website.id,
        )
        raise
