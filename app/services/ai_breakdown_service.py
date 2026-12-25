import json
import logging
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy import select

from app.core.config import settings
from app.db.session import SessionLocal
from app.models.page import Page
from app.models.website import Website

logger = logging.getLogger(__name__)

AI_CACHE_FILE = Path(__file__).resolve().parents[2] / "ai_breakdowns_cache.json"


def _load_cache() -> dict[str, dict[str, Any]]:
    if not AI_CACHE_FILE.exists():
        return {}
    try:
        data = json.loads(AI_CACHE_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_cache(cache: dict[str, dict[str, Any]]) -> None:
    try:
        AI_CACHE_FILE.write_text(json.dumps(cache, indent=2), encoding="utf-8")
    except Exception as exc:
        logger.warning("Could not save AI breakdown cache: %s", exc)


def generate_ai_business_breakdown(website_id: int, user_id: int) -> dict[str, Any]:
    """Use OpenAI API (gpt-4o-mini) to generate a 3-part business & opportunity breakdown from real crawled pages."""
    cache = _load_cache()
    cache_key = str(website_id)
    if cache_key in cache:
        return cache[cache_key]

    api_key = (settings.OPENAI_API_KEY or "").strip()
    if not api_key:
        raise ValueError(
            "OPENAI_API_KEY is not set in backend/.env. Add OPENAI_API_KEY=sk-... and restart the backend."
        )

    db = SessionLocal()
    try:
        website = db.scalar(
            select(Website).where(
                Website.id == website_id,
                Website.owner_user_id == user_id,
            )
        )
        if website is None:
            raise LookupError("Website not found.")

        pages = db.scalars(
            select(Page).where(Page.website_id == website.id).limit(10)
        ).all()

        page_snippets = "\n".join(
            f"- URL: {p.url} | Title: {p.title or ''} | Desc: {p.meta_description or ''} | Text: {(p.content or '')[:260]}"
            for p in pages
        )
    finally:
        db.close()

    prompt = (
        f"You are a startup & SaaS market analyst. Analyze this crawled website: {website.domain} ({website.url}).\n"
        f"Crawled pages evidence:\n{page_snippets or 'Homepage only.'}\n\n"
        "Return ONLY valid JSON with these exact 4 string keys:\n"
        '{"what_it_does": "...", "why_users_pay": "...", "how_to_beat_it": "...", "target_audience": "..."}'
    )

    with httpx.Client(timeout=25.0) as client:
        resp = client.post(
            "https://api.openai.com/v1/chat/completions",
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            json={
                "model": settings.OPENAI_MODEL or "gpt-4o-mini",
                "response_format": {"type": "json_object"},
                "messages": [
                    {"role": "system", "content": "You output concise, actionable JSON only."},
                    {"role": "user", "content": prompt},
                ],
                "temperature": 0.4,
            },
        )
        if resp.status_code != 200:
            raise RuntimeError(f"OpenAI API error ({resp.status_code}): {resp.text[:240]}")

        content = resp.json()["choices"][0]["message"]["content"]
        parsed = json.loads(content)

    result = {
        "website_id": website_id,
        "domain": website.domain,
        "what_it_does": str(parsed.get("what_it_does", "")),
        "why_users_pay": str(parsed.get("why_users_pay", "")),
        "how_to_beat_it": str(parsed.get("how_to_beat_it", "")),
        "target_audience": str(parsed.get("target_audience", "")),
    }
    cache[cache_key] = result
    _save_cache(cache)
    return result


def generate_master_idea_blueprint(user_id: int) -> dict[str, Any]:
    """Analyze ALL crawled sites together using OpenAI and return the #1 best startup idea, full blueprint, and missing data gaps."""
    from app.services.auto_discovery_service import auto_discovery_engine

    api_key = (settings.OPENAI_API_KEY or "").strip()
    if not api_key:
        raise ValueError(
            "OPENAI_API_KEY is not set in backend/.env. Add OPENAI_API_KEY=sk-... and restart the backend."
        )

    insights = auto_discovery_engine.get_market_insights(user_id=user_id)
    sites = insights.get("sites", [])
    if not sites:
        raise ValueError("No websites in database yet. Run Auto Discovery first.")

    compact_sites = [
        {
            "domain": s["domain"],
            "category": s["category"],
            "monetization": s["monetization"],
            "frameworks": s["frameworks"],
            "domain_age": s["domain_age"],
            "seo_score": s["seo_score"],
            "est_da": s["est_da"],
            "opportunity_score": s["opportunity_score"],
        }
        for s in sites[:40]
    ]

    prompt = (
        f"You are an elite SaaS & startup strategist. Below is real crawled market intelligence from {len(compact_sites)} websites:\n"
        f"Category distribution: {json.dumps(insights.get('by_category', []))}\n"
        f"Monetization distribution: {json.dumps(insights.get('by_monetization', []))}\n"
        f"Top frameworks: {json.dumps(insights.get('by_framework', []))}\n"
        f"Sites dataset:\n{json.dumps(compact_sites)}\n\n"
        "Analyze ALL of these sites together and return ONLY valid JSON with these exact keys:\n"
        "{\n"
        '  "idea_name": "Short catchy product name",\n'
        '  "tagline": "One-line value proposition",\n'
        '  "why_this_idea": "Detailed explanation referencing the crawled market trends, low competition, and SEO gaps",\n'
        '  "target_audience": "Exact buyer persona",\n'
        '  "monetization_plan": "Exact pricing tiers and revenue strategy",\n'
        '  "mvp_features": ["Feature 1", "Feature 2", "Feature 3", "Feature 4", "Feature 5"],\n'
        '  "recommended_tech_stack": ["Tech 1", "Tech 2", "Tech 3"],\n'
        '  "data_gaps_missing": ["Missing data point 1 we should add to our crawler", "Missing data point 2", "Missing data point 3"]\n'
        "}"
    )

    with httpx.Client(timeout=35.0) as client:
        resp = client.post(
            "https://api.openai.com/v1/chat/completions",
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            json={
                "model": settings.OPENAI_MODEL or "gpt-4o-mini",
                "response_format": {"type": "json_object"},
                "messages": [
                    {
                        "role": "system",
                        "content": "You are a data-driven startup strategist. Output valid JSON only.",
                    },
                    {"role": "user", "content": prompt},
                ],
                "temperature": 0.45,
            },
        )
        if resp.status_code != 200:
            raise RuntimeError(f"OpenAI API error ({resp.status_code}): {resp.text[:240]}")

        parsed = json.loads(resp.json()["choices"][0]["message"]["content"])

    return {
        "sites_analyzed": len(compact_sites),
        "idea_name": str(parsed.get("idea_name", "")),
        "tagline": str(parsed.get("tagline", "")),
        "why_this_idea": str(parsed.get("why_this_idea", "")),
        "target_audience": str(parsed.get("target_audience", "")),
        "monetization_plan": str(parsed.get("monetization_plan", "")),
        "mvp_features": parsed.get("mvp_features", []) if isinstance(parsed.get("mvp_features"), list) else [],
        "recommended_tech_stack": parsed.get("recommended_tech_stack", []) if isinstance(parsed.get("recommended_tech_stack"), list) else [],
        "data_gaps_missing": parsed.get("data_gaps_missing", []) if isinstance(parsed.get("data_gaps_missing"), list) else [],
    }
