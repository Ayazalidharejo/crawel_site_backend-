from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.analysis import Analysis
from app.models.website import Website
from app.models.website_competitor import WebsiteCompetitor
from app.services.website_service import normalize_website_url


class CompetitorNotAssociatedError(LookupError):
    """Raised when a requested website is not a linked competitor."""


def _serialize_website(website: Website) -> dict[str, Any]:
    return {
        "id": website.id,
        "domain": website.domain,
        "url": website.url,
        "name": website.name,
        "description": website.description,
        "status": website.status,
    }


def add_competitor(
    db: Session,
    primary_website_id: int,
    url: str,
    name: str | None = None,
    description: str | None = None,
) -> dict[str, Any]:
    """Register or reuse a website, then associate it as a competitor."""

    primary = db.get(Website, primary_website_id)
    if primary is None:
        raise LookupError("Primary website not found.")

    normalized_url, domain = normalize_website_url(url)
    if domain == primary.domain:
        raise ValueError("A website cannot be its own competitor.")

    competitor = db.scalar(
        select(Website).where(Website.domain == domain)
    )
    competitor_created = competitor is None
    if (
        competitor is not None
        and competitor.owner_user_id != primary.owner_user_id
    ):
        raise ValueError(
            "Competitor website belongs to a different or unassigned account."
        )

    try:
        if competitor is None:
            competitor = Website(
                domain=domain,
                url=normalized_url,
                name=name,
                description=description,
                status="discovered",
                owner_user_id=primary.owner_user_id,
            )
            db.add(competitor)
            db.flush()

        relation = db.scalar(
            select(WebsiteCompetitor).where(
                WebsiteCompetitor.primary_website_id == primary.id,
                WebsiteCompetitor.competitor_website_id == competitor.id,
            )
        )
        if relation is not None:
            return {
                "created": False,
                "competitor_created": False,
                "competitor": _serialize_website(competitor),
            }

        db.add(
            WebsiteCompetitor(
                primary_website_id=primary.id,
                competitor_website_id=competitor.id,
            )
        )
        db.commit()
        db.refresh(competitor)
        return {
            "created": True,
            "competitor_created": competitor_created,
            "competitor": _serialize_website(competitor),
        }
    except IntegrityError as exc:
        db.rollback()

        # A concurrent request may have created the domain or relation.
        competitor = db.scalar(
            select(Website).where(Website.domain == domain)
        )
        if competitor is not None:
            relation = db.scalar(
                select(WebsiteCompetitor).where(
                    WebsiteCompetitor.primary_website_id == primary_website_id,
                    WebsiteCompetitor.competitor_website_id == competitor.id,
                )
            )
            if relation is not None:
                return {
                    "created": False,
                    "competitor_created": False,
                    "competitor": _serialize_website(competitor),
                }

        raise exc


def list_competitors(
    db: Session,
    primary_website_id: int,
    page: int = 1,
    limit: int = 20,
) -> dict[str, Any]:
    """Return a paginated list of competitor profiles for one website."""

    if page < 1:
        raise ValueError("Page must be greater than or equal to 1.")
    if not 1 <= limit <= 100:
        raise ValueError("Limit must be between 1 and 100.")
    if db.get(Website, primary_website_id) is None:
        raise LookupError("Primary website not found.")

    base = (
        select(Website, WebsiteCompetitor.created_at)
        .join(
            WebsiteCompetitor,
            WebsiteCompetitor.competitor_website_id == Website.id,
        )
        .where(
            WebsiteCompetitor.primary_website_id == primary_website_id
        )
    )
    total = db.scalar(
        select(func.count(WebsiteCompetitor.id)).where(
            WebsiteCompetitor.primary_website_id == primary_website_id
        )
    ) or 0
    rows = db.execute(
        base.order_by(Website.domain, Website.id)
        .offset((page - 1) * limit)
        .limit(limit)
    ).all()

    return {
        "items": [
            {
                **_serialize_website(row[0]),
                "associated_at": (
                    row[1].isoformat() if row[1] is not None else None
                ),
            }
            for row in rows
        ],
        "total": total,
        "page": page,
        "limit": limit,
        "total_pages": (total + limit - 1) // limit,
    }


def _latest_analyses(
    db: Session,
    website_ids: list[int],
) -> dict[int, Analysis]:
    if not website_ids:
        return {}

    latest_rank = func.row_number().over(
        partition_by=Analysis.website_id,
        order_by=(Analysis.created_at.desc(), Analysis.id.desc()),
    ).label("latest_rank")
    latest_ids = (
        select(Analysis.id, latest_rank)
        .where(
            Analysis.website_id.in_(website_ids),
            Analysis.status == "completed",
        )
        .subquery()
    )
    analyses = db.scalars(
        select(Analysis)
        .join(latest_ids, latest_ids.c.id == Analysis.id)
        .where(latest_ids.c.latest_rank == 1)
    ).all()
    return {analysis.website_id: analysis for analysis in analyses}


def _analysis_metrics(analysis: Analysis | None) -> dict[str, Any] | None:
    if analysis is None:
        return None

    findings = analysis.findings or {}
    page_stats = findings.get("pages") or {}
    structure_summary = (findings.get("structure") or {}).get("summary") or {}
    seo_summary = (
        (findings.get("seo_analysis") or {}).get("summary") or {}
    )
    content_summary = (
        (findings.get("content_analysis") or {}).get("summary") or {}
    )

    technologies = sorted(
        {
            item["name"]
            for item in (findings.get("technologies") or [])
            if isinstance(item, dict) and item.get("name")
        },
        key=str.casefold,
    )
    features = sorted(
        {
            item["name"]
            for item in (findings.get("features") or [])
            if isinstance(item, dict) and item.get("name")
        },
        key=str.casefold,
    )

    return {
        "page_count": page_stats.get("total_pages"),
        "crawled_pages": page_stats.get("crawled_pages"),
        "seo_audit_health_percentage": seo_summary.get(
            "seo_health_percentage"
        ),
        "seo_audit_score": seo_summary.get("seo_health_score"),
        "technologies": technologies,
        "features": features,
        "content": {
            key: content_summary.get(key)
            for key in (
                "total_pages_analyzed",
                "thin_pages",
                "empty_pages",
                "duplicate_content_groups",
            )
        },
        "internal_link_structure": {
            "total_internal_links": (
                (findings.get("internal_links") or {}).get(
                    "total_internal_links"
                )
            ),
            "orphan_pages": structure_summary.get("orphan_pages"),
            "unreachable_pages": structure_summary.get("unreachable_pages"),
            "maximum_depth": structure_summary.get("maximum_depth"),
        },
    }


def _snapshot(
    website: Website,
    analysis: Analysis | None,
) -> dict[str, Any]:
    return {
        **_serialize_website(website),
        "analysis": (
            {
                "id": analysis.id,
                "version": analysis.version,
                "created_at": (
                    analysis.created_at.isoformat()
                    if analysis.created_at is not None
                    else None
                ),
                "summary": analysis.summary,
            }
            if analysis is not None
            else None
        ),
        "metrics": _analysis_metrics(analysis),
    }


def get_competitor_report(
    db: Session,
    primary_website_id: int,
    competitor_website_id: int,
) -> dict[str, Any]:
    """Return a competitor's independent profile and latest saved report."""

    relation = db.scalar(
        select(WebsiteCompetitor).where(
            WebsiteCompetitor.primary_website_id == primary_website_id,
            WebsiteCompetitor.competitor_website_id
            == competitor_website_id,
        )
    )
    if relation is None:
        raise CompetitorNotAssociatedError(
            "Competitor is not associated with this website."
        )

    competitor = db.get(Website, competitor_website_id)
    if competitor is None:
        raise CompetitorNotAssociatedError(
            "Competitor website no longer exists."
        )

    latest = _latest_analyses(db, [competitor_website_id]).get(
        competitor_website_id
    )
    report = _snapshot(competitor, latest)
    report["findings"] = latest.findings if latest is not None else None
    return report


def compare_competitors(
    db: Session,
    primary_website_id: int,
    competitor_website_ids: list[int] | None = None,
) -> dict[str, Any]:
    """Compare saved website analyses without merging their records."""

    primary = db.get(Website, primary_website_id)
    if primary is None:
        raise LookupError("Primary website not found.")

    relation_ids = db.scalars(
        select(WebsiteCompetitor.competitor_website_id)
        .where(WebsiteCompetitor.primary_website_id == primary_website_id)
        .order_by(WebsiteCompetitor.competitor_website_id)
    ).all()
    associated_ids = set(relation_ids)

    total_associated = len(associated_ids)
    comparison_truncated = False
    if competitor_website_ids is None:
        selected_ids = sorted(associated_ids)[:10]
        comparison_truncated = total_associated > len(selected_ids)
    else:
        selected_ids = list(dict.fromkeys(competitor_website_ids))
        if len(selected_ids) > 10:
            raise ValueError("Compare at most 10 competitors at a time.")
        if any(website_id not in associated_ids for website_id in selected_ids):
            raise CompetitorNotAssociatedError(
                "Every requested competitor must be associated with this website."
            )

    if len(selected_ids) > 10:
        raise ValueError("Compare at most 10 competitors at a time.")

    competitor_websites = db.scalars(
        select(Website)
        .where(Website.id.in_(selected_ids))
        .order_by(Website.domain)
    ).all() if selected_ids else []
    websites_by_id = {website.id: website for website in competitor_websites}
    analysis_by_website = _latest_analyses(
        db,
        [primary_website_id, *selected_ids],
    )

    primary_snapshot = _snapshot(
        primary,
        analysis_by_website.get(primary_website_id),
    )
    competitor_snapshots = [
        _snapshot(
            websites_by_id[website_id],
            analysis_by_website.get(website_id),
        )
        for website_id in selected_ids
        if website_id in websites_by_id
    ]

    primary_metrics = primary_snapshot["metrics"]
    technology_differences = []
    feature_differences = []
    findings = []

    primary_technologies = set(
        primary_metrics["technologies"] if primary_metrics else []
    )
    primary_features = set(
        primary_metrics["features"] if primary_metrics else []
    )

    for competitor in competitor_snapshots:
        metrics = competitor["metrics"]
        if metrics is None:
            continue

        competitor_technologies = set(metrics["technologies"])
        competitor_features = set(metrics["features"])

        technology_gap = (
            sorted(
                competitor_technologies - primary_technologies,
                key=str.casefold,
            )
            if primary_metrics is not None
            else None
        )
        feature_gap = (
            sorted(
                competitor_features - primary_features,
                key=str.casefold,
            )
            if primary_metrics is not None
            else None
        )
        technology_differences.append(
            {
                "competitor_domain": competitor["domain"],
                "competitor_has_not_primary": technology_gap,
                "primary_has_not_competitor": (
                    sorted(
                        primary_technologies - competitor_technologies,
                        key=str.casefold,
                    )
                    if primary_metrics is not None
                    else None
                ),
            }
        )
        feature_differences.append(
            {
                "competitor_domain": competitor["domain"],
                "competitor_has_not_primary": feature_gap,
                "primary_has_not_competitor": (
                    sorted(
                        primary_features - competitor_features,
                        key=str.casefold,
                    )
                    if primary_metrics is not None
                    else None
                ),
            }
        )

        for feature_name in feature_gap or []:
            findings.append(
                {
                    "code": "competitor_feature_not_detected",
                    "severity": "informational",
                    "competitor_domain": competitor["domain"],
                    "description": (
                        f"{feature_name} was detected for {competitor['domain']} "
                        "but not for the primary website."
                    ),
                    "recommendation": (
                        "Review whether this capability is relevant; detection "
                        "does not confirm that the feature is functional."
                    ),
                }
            )
        for technology_name in technology_gap or []:
            findings.append(
                {
                    "code": "competitor_technology_not_detected",
                    "severity": "informational",
                    "competitor_domain": competitor["domain"],
                    "description": (
                        f"{technology_name} was detected for "
                        f"{competitor['domain']} but not for the primary website."
                    ),
                    "recommendation": (
                        "Review the evidence and relevance before considering "
                        "this technology; signature detection can be incomplete."
                    ),
                }
            )

    def comparable(metric_key: str) -> dict[str, Any]:
        return {
            "primary": (
                primary_metrics.get(metric_key)
                if primary_metrics is not None
                else None
            ),
            "competitors": [
                {
                    "domain": competitor["domain"],
                    "value": (
                        competitor["metrics"].get(metric_key)
                        if competitor["metrics"] is not None
                        else None
                    ),
                }
                for competitor in competitor_snapshots
            ],
        }

    comparisons = {
        "page_counts": comparable("page_count"),
        "seo_audit_health": comparable("seo_audit_health_percentage"),
        "technologies": technology_differences,
        "features": feature_differences,
        "content_statistics": {
            "primary": (
                primary_metrics.get("content")
                if primary_metrics is not None
                else None
            ),
            "competitors": [
                {
                    "domain": competitor["domain"],
                    "value": (
                        competitor["metrics"].get("content")
                        if competitor["metrics"] is not None
                        else None
                    ),
                }
                for competitor in competitor_snapshots
            ],
        },
        "internal_link_structures": {
            "primary": (
                primary_metrics.get("internal_link_structure")
                if primary_metrics is not None
                else None
            ),
            "competitors": [
                {
                    "domain": competitor["domain"],
                    "value": (
                        competitor["metrics"].get("internal_link_structure")
                        if competitor["metrics"] is not None
                        else None
                    ),
                }
                for competitor in competitor_snapshots
            ],
        },
    }

    return {
        "primary": primary_snapshot,
        "competitors": competitor_snapshots,
        "competitor_selection": {
            "total_associated": total_associated,
            "truncated": comparison_truncated,
            "maximum_per_comparison": 10,
        },
        "comparisons": comparisons,
        "findings": findings,
        "score_note": (
            "SEO values are Get Idea audit health measures, not search ranking "
            "scores. Missing analysis data is reported as null."
        ),
        "data_limitations": [
            "Only saved analysis data is compared; comparison does not crawl sites.",
            "Traffic, conversion, and private analytics data are not available.",
        ],
    }


def remove_competitor(
    db: Session,
    primary_website_id: int,
    competitor_website_id: int,
) -> None:
    relation = db.scalar(
        select(WebsiteCompetitor).where(
            WebsiteCompetitor.primary_website_id == primary_website_id,
            WebsiteCompetitor.competitor_website_id == competitor_website_id,
        )
    )
    if relation is None:
        raise CompetitorNotAssociatedError(
            "Competitor is not associated with this website."
        )

    db.delete(relation)
    db.commit()
