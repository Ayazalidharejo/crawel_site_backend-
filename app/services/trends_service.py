import logging
import re
import time
from typing import Any
from urllib.parse import quote_plus

import httpx

logger = logging.getLogger(__name__)

_CACHE: dict[str, tuple[float, Any]] = {}
CACHE_TTL_SECONDS = 900  # 15 minutes

NICHE_SEED_KEYWORDS = [
    ("AI Tools", "ai tools"),
    ("SaaS & Productivity", "saas productivity tool"),
    ("Developer Tools", "developer tools"),
    ("Design & Creative", "ui design tool"),
    ("SEO & Marketing", "seo audit tool"),
    ("Fintech", "invoicing software"),
]


def _get_cached(key: str) -> Any | None:
    item = _CACHE.get(key)
    if item and (time.time() - item[0]) < CACHE_TTL_SECONDS:
        return item[1]
    return None


def _set_cached(key: str, value: Any) -> Any:
    _CACHE[key] = (time.time(), value)
    return value


def fetch_google_suggestions(query: str) -> list[str]:
    """Fetch real-time Google Search Autocomplete suggestions (100% real user search queries)."""
    q = query.strip()
    if not q:
        return []
    cache_key = f"suggest:{q.lower()}"
    cached = _get_cached(cache_key)
    if cached is not None:
        return cached

    try:
        url = f"https://suggestqueries.google.com/complete/search?client=firefox&q={quote_plus(q)}"
        with httpx.Client(timeout=5.0) as client:
            resp = client.get(url)
            if resp.status_code == 200:
                payload = resp.json()
                if isinstance(payload, list) and len(payload) > 1 and isinstance(payload[1], list):
                    suggestions = [str(s) for s in payload[1][:10]]
                    return _set_cached(cache_key, suggestions)
    except Exception as exc:
        logger.warning("Google suggest fetch failed for %s: %s", q, exc)
    return []


def fetch_google_trending_topics() -> list[str]:
    """Fetch live Google Trends daily trending topics from official Google Trends RSS."""
    cached = _get_cached("gtrends_rss")
    if cached is not None:
        return cached

    try:
        with httpx.Client(timeout=6.0, follow_redirects=True) as client:
            resp = client.get("https://trends.google.com/trending/rss?geo=US")
            if resp.status_code == 200:
                titles = re.findall(r"<title><!\[CDATA\[([^\]]+)\]\]></title>|<title>([^<]+)</title>", resp.text)
                cleaned: list[str] = []
                for t1, t2 in titles:
                    val = (t1 or t2).strip()
                    if val and val.lower() != "daily search trends":
                        cleaned.append(val)
                return _set_cached("gtrends_rss", cleaned[:12])
    except Exception as exc:
        logger.warning("Google Trends RSS fetch failed: %s", exc)
    return []


def get_keyword_demand(custom_query: str = "") -> dict[str, Any]:
    """Return live Google Search demand for core niches + optional custom keyword + Google Trends RSS."""
    niche_demand: list[dict[str, Any]] = []
    for label, seed in NICHE_SEED_KEYWORDS:
        suggs = fetch_google_suggestions(seed)
        # More long-tail autocomplete expansions = higher active Google search breadth
        demand_score = min(98, max(35, len(suggs) * 9 + (8 if len(suggs) >= 8 else 0)))
        trend = "Rising ↑" if demand_score >= 85 else "Strong Demand" if demand_score >= 65 else "Steady"
        niche_demand.append(
            {
                "niche": label,
                "seed_keyword": seed,
                "demand_score": demand_score,
                "trend": trend,
                "top_queries": suggs[:5],
            }
        )

    custom_result = None
    if custom_query.strip():
        custom_suggs = fetch_google_suggestions(custom_query.strip())
        score = min(98, max(20, len(custom_suggs) * 9 + (8 if len(custom_suggs) >= 8 else 0)))
        custom_result = {
            "query": custom_query.strip(),
            "demand_score": score,
            "trend": "Rising ↑" if score >= 85 else "Strong Demand" if score >= 65 else "Niche / Low",
            "suggestions": custom_suggs,
        }

    return {
        "source": "Google Search Suggest & Google Trends RSS (Live)",
        "niches": niche_demand,
        "custom": custom_result,
        "trending_now": fetch_google_trending_topics(),
    }
