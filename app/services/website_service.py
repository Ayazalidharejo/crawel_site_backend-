from urllib.parse import urlsplit, urlunsplit

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.website import Website


class WebsiteAlreadyExistsError(ValueError):
    """Raised when an update would reuse another website's domain."""


WEBSITE_STATUSES = frozenset(
    {"discovered", "crawling", "crawled", "analyzed", "inactive"}
)


def normalize_website_url(raw_url: str) -> tuple[str, str]:
    """
    Validate and normalize a submitted website URL.

    Returns:
        A tuple containing the normalized URL and its domain.
    """

    # Remove accidental whitespace before validating the URL.
    raw_url = raw_url.strip()

    # Add HTTPS when the user submits a domain without a protocol.
    if "://" not in raw_url:
        raw_url = f"https://{raw_url}"

    try:
        parsed = urlsplit(raw_url)

        # Only allow HTTP and HTTPS website addresses.
        scheme = parsed.scheme.lower()

        if scheme not in {"http", "https"}:
            raise ValueError("Only HTTP and HTTPS URLs are supported.")

        # A valid website URL must contain a hostname.
        hostname = parsed.hostname

        if not hostname:
            raise ValueError("Please enter a valid website URL.")

        # Do not allow credentials inside submitted URLs.
        if parsed.username or parsed.password:
            raise ValueError("URLs containing login credentials are not allowed.")

        # Validate the port if the URL contains one.
        port = parsed.port

        # Convert international domain names into their ASCII form.
        hostname = hostname.encode("idna").decode("ascii").lower()

        # Remove www for duplicate-domain detection.
        domain = hostname.removeprefix("www.")

        # Keep a non-default port in the normalized URL.
        netloc = hostname

        if port and not (
            (scheme == "https" and port == 443)
            or (scheme == "http" and port == 80)
        ):
            netloc = f"{hostname}:{port}"

        # Preserve the submitted path but remove query strings and fragments.
        path = parsed.path.rstrip("/") or "/"

        normalized_url = urlunsplit(
            (scheme, netloc, path, "", "")
        )

        return normalized_url, domain

    except (ValueError, UnicodeError) as exc:
        # Convert URL parsing errors into clear validation messages.
        raise ValueError(str(exc)) from exc


def create_or_get_website(
    db: Session,
    raw_url: str,
    owner_user_id: int,
) -> tuple[Website, bool]:
    """
    Find an existing website or create a new database record.

    Returns:
        Website record and a boolean indicating whether it was created.
    """

    # Normalize the URL before checking the database.
    normalized_url, domain = normalize_website_url(raw_url)

    # Look up the website using its unique domain.
    statement = select(Website).where(Website.domain == domain)
    existing_website = db.scalar(statement)

    # Return the existing record instead of creating a duplicate.
    if existing_website:
        if existing_website.owner_user_id != owner_user_id:
            raise WebsiteAlreadyExistsError(
                "This domain is already registered by another account."
            )
        return existing_website, False

    # Create a new website record when the domain is not registered.
    website = Website(
        domain=domain,
        url=normalized_url,
        status="discovered",
        owner_user_id=owner_user_id,
    )

    try:
        db.add(website)
        db.commit()
        db.refresh(website)

        return website, True

    except IntegrityError as exc:
        # Roll back the transaction if database insertion fails.
        db.rollback()
        existing_website = db.scalar(
            select(Website).where(Website.domain == domain)
        )
        if existing_website is not None:
            if existing_website.owner_user_id != owner_user_id:
                raise WebsiteAlreadyExistsError(
                    "This domain is already registered by another account."
                ) from exc
            return existing_website, False
        raise exc


def get_websites(
    db: Session,
    owner_user_id: int,
    page: int = 1,
    limit: int = 10,
    search: str | None = None,
    status: str | None = None,
    sort_by: str = "created_at",
    sort_order: str = "desc",
):
    """
    Retrieve websites with pagination, filtering, search, and safe sorting.
    """

    if page < 1:
        raise ValueError("Page must be greater than or equal to 1.")
    if not 1 <= limit <= 100:
        raise ValueError("Limit must be between 1 and 100.")
    if sort_by not in {"created_at", "updated_at", "domain", "status"}:
        raise ValueError("Unsupported website sort field.")
    if sort_order not in {"asc", "desc"}:
        raise ValueError("Sort order must be 'asc' or 'desc'.")
    if status is not None and status not in WEBSITE_STATUSES:
        raise ValueError("Unsupported website status.")

    # Start with a query that selects all website records.
    statement = select(Website).where(
        Website.owner_user_id == owner_user_id
    )

    # Search by domain, website name or URL.
    if search:
        escaped_search = (
            search.strip()
            .replace("\\", "\\\\")
            .replace("%", "\\%")
            .replace("_", "\\_")
        )
        search_term = f"%{escaped_search}%"

        statement = statement.where(
            (Website.domain.ilike(search_term, escape="\\"))
            | (Website.url.ilike(search_term, escape="\\"))
            | (Website.name.ilike(search_term, escape="\\"))
        )

    # Filter websites by their current status.
    if status:
        statement = statement.where(Website.status == status)

    # Count matching records before applying pagination.
    count_statement = select(func.count()).select_from(
        statement.order_by(None).subquery()
    )
    total = db.scalar(count_statement) or 0

    sort_column = getattr(Website, sort_by)
    ordering = sort_column.asc() if sort_order == "asc" else sort_column.desc()
    statement = statement.order_by(ordering, Website.id.asc())
    statement = statement.offset((page - 1) * limit).limit(limit)

    websites = db.scalars(statement).all()

    return {
        "items": websites,
        "total": total,
        "page": page,
        "limit": limit,
        "total_pages": (total + limit - 1) // limit,
    }


def get_website_by_id(db: Session, website_id: int):
    """
    Retrieve a single website using its database ID.
    """

    # Return None when the requested website does not exist.
    return db.get(Website, website_id)


def update_website(
    db: Session,
    website: Website,
    updates: dict[str, str | None],
) -> Website:
    """Update permitted website fields and reject duplicate domains."""

    if not updates:
        raise ValueError("Provide at least one field to update.")

    old_domain = website.domain
    new_domain = old_domain
    if "url" in updates:
        raw_url = updates["url"]
        if raw_url is None:
            raise ValueError("Website URL cannot be null.")

        normalized_url, new_domain = normalize_website_url(raw_url)
        existing_website = db.scalar(
            select(Website).where(
                Website.domain == new_domain,
                Website.id != website.id,
            )
        )
        if existing_website is not None:
            raise WebsiteAlreadyExistsError(
                "A website with this domain is already registered."
            )
        website.url = normalized_url
        website.domain = new_domain

    for field in ("name", "description", "status"):
        if field in updates:
            value = updates[field]
            if field == "status" and value is None:
                raise ValueError("Website status cannot be null.")
            if (
                field == "status"
                and value is not None
                and value not in WEBSITE_STATUSES
            ):
                raise ValueError("Unsupported website status.")
            setattr(website, field, value)

    try:
        db.commit()
        db.refresh(website)
        return website
    except IntegrityError as exc:
        db.rollback()
        if new_domain != old_domain:
            raise WebsiteAlreadyExistsError(
                "A website with this domain is already registered."
            ) from exc
        raise


def delete_website(db: Session, website: Website):
    """
    Delete a website and its dependent records.

    Foreign-key CASCADE rules handle related database records.
    """

    # Delete the selected website and commit the transaction.
    db.delete(website)
    db.commit()