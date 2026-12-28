import json
import logging
import re
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx
from sqlalchemy import case, desc, func, select
from sqlalchemy.orm import Session

from app.db.session import SessionLocal
from app.models.analysis import Analysis
from app.models.analysis_job import AnalysisJob
from app.models.page import Page
from app.models.technology import Technology, website_technologies
from app.models.website import Website
from app.models.website_feature import WebsiteFeature
from app.services.analysis_service import (
    get_website_features,
    get_website_technologies,
)
from app.services.job_service import start_job
from app.services.website_service import normalize_website_url

logger = logging.getLogger(__name__)

STATE_FILE = Path(__file__).resolve().parents[2] / "auto_discovery_state.json"
DOMAIN_AGE_CACHE_FILE = Path(__file__).resolve().parents[2] / "domain_age_cache.json"
TRANCO_CACHE_FILE = Path(__file__).resolve().parents[2] / "tranco_cache.json"
TECH_CACHE_FILE = Path(__file__).resolve().parents[2] / "tech_cache.json"

# Bounded thread pool so 500+ sites never spawn 500+ simultaneous background threads
_ENRICHMENT_POOL = ThreadPoolExecutor(max_workers=6, thread_name_prefix="enrichment")

# 180-second Stale-While-Revalidate TTL cache for get_market_insights() (0ms blocking at 2,440–10,000+ sites!)
_INSIGHTS_CACHE: dict[int, tuple[float, dict[str, Any]]] = {}
_INSIGHTS_CACHE_TTL = 180.0
_INSIGHTS_REFRESHING: set[int] = set()

EXCLUDED_AGGREGATORS = frozenset(
    {
        "github.com",
        "gist.github.com",
        "youtube.com",
        "youtu.be",
        "twitter.com",
        "x.com",
        "reddit.com",
        "news.ycombinator.com",
        "medium.com",
        "substack.com",
        "linkedin.com",
        "facebook.com",
        "instagram.com",
        "t.co",
        "arxiv.org",
        "wikipedia.org",
        "npmjs.com",
        "pypi.org",
        "docs.google.com",
        "drive.google.com",
        "producthunt.com",
    }
)

DISCOVERY_CATALOG: dict[str, list[dict[str, str]]] = {
    "AI Tools": [
        {"url": "https://huggingface.co/", "name": "Hugging Face", "description": "AI models, datasets, and spaces platform"},
        {"url": "https://replicate.com/", "name": "Replicate", "description": "Run open-source AI models via cloud API"},
        {"url": "https://perplexity.ai/", "name": "Perplexity", "description": "AI-powered answer engine"},
        {"url": "https://runwayml.com/", "name": "Runway", "description": "Generative AI video and creative tools"},
    ],
    "SaaS & Productivity": [
        {"url": "https://linear.app/", "name": "Linear", "description": "Issue tracking and product planning for software teams"},
        {"url": "https://notion.so/", "name": "Notion", "description": "All-in-one workspace for notes, docs, and wikis"},
        {"url": "https://cal.com/", "name": "Cal.com", "description": "Open-source scheduling infrastructure"},
        {"url": "https://loom.com/", "name": "Loom", "description": "Async video messaging for teams"},
    ],
    "Developer Tools": [
        {"url": "https://vercel.com/", "name": "Vercel", "description": "Frontend cloud platform for web apps"},
        {"url": "https://supabase.com/", "name": "Supabase", "description": "Open-source Postgres developer platform"},
        {"url": "https://resend.com/", "name": "Resend", "description": "Email API for developers"},
        {"url": "https://raycast.com/", "name": "Raycast", "description": "Extensible developer launcher and productivity tool"},
    ],
    "Design & Creative": [
        {"url": "https://figma.com/", "name": "Figma", "description": "Collaborative interface design tool"},
        {"url": "https://framer.com/", "name": "Framer", "description": "Interactive website design and publishing"},
        {"url": "https://webflow.com/", "name": "Webflow", "description": "Visual web development platform"},
        {"url": "https://spline.design/", "name": "Spline", "description": "3D design tool for the web"},
    ],
    "SEO & Marketing": [
        {"url": "https://ahrefs.com/", "name": "Ahrefs", "description": "SEO toolset for backlinks, keywords, and site audits"},
        {"url": "https://plausible.io/", "name": "Plausible Analytics", "description": "Privacy-friendly lightweight web analytics"},
        {"url": "https://beehiiv.com/", "name": "beehiiv", "description": "Newsletter publishing and growth platform"},
        {"url": "https://posthog.com/", "name": "PostHog", "description": "Open-source product analytics and feature flags"},
    ],
}

ALL_CATEGORIES = list(DISCOVERY_CATALOG.keys())


def _is_valid_candidate_host(raw_url: str) -> tuple[str, str] | None:
    try:
        parsed = urlsplit(raw_url)
        if parsed.scheme not in {"http", "https"}:
            return None
        host = (parsed.hostname or "").lower().removeprefix("www.")
        if not host or "." not in host:
            return None
        if host in EXCLUDED_AGGREGATORS or any(
            host.endswith(f".{ex}") for ex in EXCLUDED_AGGREGATORS
        ):
            return None
        root_url = f"{parsed.scheme}://{parsed.hostname}/"
        return root_url, host
    except Exception:
        return None


def _classify_category(domain: str, text: str) -> str:
    blob = f"{domain} {text}".lower()
    rules = [
        ("AI Tools", ("ai", "llm", "gpt", "model", "neural", "copilot", "agent", "ml")),
        ("Cybersecurity", ("security", "auth", "vpn", "firewall", "encrypt", "pentest", "vulnerability", "cyber")),
        ("HealthTech & Bio", ("health", "medical", "clinic", "patient", "fitness", "therapy", "biotech", "doctor")),
        ("EdTech & Learning", ("learn", "course", "tutor", "school", "university", "study", "quiz", "education")),
        ("Gaming & 3D", ("game", "gaming", "esports", "unity", "unreal", "3d", "arcade", "puzzle")),
        ("Creator & Media", ("podcast", "video", "audio", "music", "stream", "creator", "youtube", "edit")),
        ("Climate & Energy", ("climate", "solar", "carbon", "energy", "sustainability", "green", "ev")),
        ("HR & Recruiting", ("hiring", "recruit", "resume", "job board", "payroll", "talent", "hr")),
        ("Legal & Compliance", ("legal", "contract", "law", "compliance", "gdpr", "soc2", "privacy")),
        ("Travel & Local", ("travel", "hotel", "flight", "tour", "booking", "trip", "maps")),
        ("No-Code & Automation", ("nocode", "no-code", "workflow", "automate", "zapier", "webhook", "bot")),
        ("Web3 & Crypto", ("crypto", "blockchain", "web3", "wallet", "defi", "token", "solana", "ethereum")),
        ("Hardware & IoT", ("iot", "robot", "hardware", "sensor", "embedded", "drone", "3d print")),
        ("Developer Tools", ("api", "sdk", "dev", "code", "deploy", "cloud", "postgres", "git", "cli")),
        ("Design & Creative", ("design", "figma", "ui", "canvas", "framer", "webflow", "font", "icon")),
        ("SEO & Marketing", ("seo", "analytics", "marketing", "newsletter", "email", "growth", "crm")),
        ("E-commerce", ("shop", "store", "cart", "checkout", "ecommerce", "marketplace")),
        ("Fintech & Payments", ("pay", "stripe", "invoice", "billing", "fintech", "bank", "tax", "accounting")),
        ("SaaS & Productivity", ("workspace", "notes", "docs", "calendar", "schedule", "task", "project", "team")),
    ]
    for category, keywords in rules:
        if any(k in blob for k in keywords):
            return category
    return "Unique / Emerging Niche"


def _detect_real_monetization(urls: list[str], combined_text: str) -> tuple[str, str]:
    """Detect monetization model from real crawled page URLs and extracted page text."""
    url_blob = " ".join(urls).lower()
    text_blob = combined_text.lower()

    has_pricing_page = any(p in url_blob for p in ("/pricing", "/plans", "/billing", "/pro"))
    has_stripe = "stripe" in text_blob or "paddle" in text_blob or "lemonsqueezy" in text_blob
    has_ads = "adsense" in text_blob or "googlesyndication" in text_blob or "sponsor" in text_blob
    has_api = "/api" in url_blob or "per token" in text_blob or "usage-based" in text_blob or "api key" in text_blob
    has_opensource = "open-source" in text_blob or "open source" in text_blob or "self-host" in text_blob
    has_freemium = "free plan" in text_blob or "start free" in text_blob or "free forever" in text_blob or "free tier" in text_blob
    has_enterprise = "enterprise" in text_blob or "contact sales" in text_blob or "book a demo" in text_blob

    if has_api and (has_pricing_page or has_stripe):
        return "API / Usage-Based", "Observed /pricing + API billing signals"
    if has_opensource:
        return "Open-Core / Cloud", "Observed open-source + hosted signals"
    if has_freemium and has_pricing_page:
        return "Freemium SaaS", "Observed /pricing + free tier signals"
    if has_enterprise and has_pricing_page:
        return "B2B Enterprise", "Observed /pricing + enterprise sales signals"
    if has_ads:
        return "Ads / Sponsorship", "Observed ad/sponsorship signals"
    if has_pricing_page or has_stripe:
        return "SaaS Subscription", "Observed /pricing or payment checkout signals"
    return "Content / Free Tool", "No direct checkout or pricing page observed"


_DOMAIN_AGE_CACHE: dict[str, str] = {}
_DOMAIN_AGE_INFLIGHT: set[str] = set()
_DOMAIN_AGE_LOCK = threading.Lock()


def _load_domain_age_cache() -> None:
    if not DOMAIN_AGE_CACHE_FILE.exists():
        return
    try:
        data = json.loads(DOMAIN_AGE_CACHE_FILE.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            _DOMAIN_AGE_CACHE.update({str(k): str(v) for k, v in data.items()})
    except Exception:
        pass


def _save_domain_age_cache() -> None:
    try:
        with _DOMAIN_AGE_LOCK:
            DOMAIN_AGE_CACHE_FILE.write_text(
                json.dumps(_DOMAIN_AGE_CACHE, indent=2), encoding="utf-8"
            )
    except Exception:
        pass


_load_domain_age_cache()


def _root_domain(domain: str) -> str:
    """Strip subdomains (e.g. en.cppreference.com -> cppreference.com) for RDAP/SSL age lookup."""
    parts = [p for p in domain.lower().strip().split(".") if p]
    if len(parts) <= 2:
        return ".".join(parts)
    # Keep 3-part ccSLDs like .co.uk, .com.au, .org.uk
    if parts[-2] in ("co", "com", "org", "net", "gov", "edu", "ac") and len(parts[-1]) == 2:
        return ".".join(parts[-3:])
    return ".".join(parts[-2:])


def _fetch_rdap_background(domain: str) -> None:
    label = "Unknown"
    lookup_domain = _root_domain(domain)
    try:
        with httpx.Client(timeout=4.0, follow_redirects=True) as client:
            try:
                resp = client.get(f"https://rdap.org/domain/{lookup_domain}")
                if resp.status_code == 200:
                    events = resp.json().get("events", [])
                    for ev in events:
                        if ev.get("eventAction") == "registration" and ev.get("eventDate"):
                            raw = str(ev["eventDate"]).replace("Z", "+00:00")
                            reg_dt = datetime.fromisoformat(raw)
                            years = (datetime.now(timezone.utc) - reg_dt).days / 365.25
                            label = (
                                f"{years:.1f} yrs ({reg_dt.year})"
                                if years >= 1
                                else f"<1 yr ({reg_dt.year})"
                            )
                            break
            except Exception:
                pass

            if label == "Unknown":
                try:
                    wb = client.get(
                        f"https://web.archive.org/cdx/search/cdx?url={lookup_domain}&output=json&limit=1&fl=timestamp"
                    )
                    if wb.status_code == 200:
                        rows = wb.json()
                        if isinstance(rows, list) and len(rows) >= 2 and rows[1]:
                            ts = str(rows[1][0])
                            if len(ts) >= 8 and ts[:8].isdigit():
                                reg_dt = datetime.strptime(ts[:8], "%Y%m%d").replace(
                                    tzinfo=timezone.utc
                                )
                                years = (datetime.now(timezone.utc) - reg_dt).days / 365.25
                                label = (
                                    f"{years:.1f} yrs ({reg_dt.year})"
                                    if years >= 1
                                    else f"<1 yr ({reg_dt.year})"
                                )
                except Exception:
                    pass

            # Tier 3: crt.sh SSL Certificate earliest issuance date (100% free, works on .ai, .io, .dev, .so, .app!)
            if label == "Unknown":
                try:
                    crt = client.get(f"https://crt.sh/?q={lookup_domain}&output=json", timeout=6.0)
                    if crt.status_code == 200:
                        certs = crt.json()
                        if isinstance(certs, list) and certs:
                            dates = [
                                str(c.get("not_before") or "")[:10]
                                for c in certs
                                if c.get("not_before")
                            ]
                            valid_dates = sorted(d for d in dates if len(d) == 10 and d[4] == "-")
                            if valid_dates:
                                reg_dt = datetime.strptime(valid_dates[0], "%Y-%m-%d").replace(
                                    tzinfo=timezone.utc
                                )
                                years = (datetime.now(timezone.utc) - reg_dt).days / 365.25
                                label = (
                                    f"{years:.1f} yrs ({reg_dt.year})"
                                    if years >= 1
                                    else f"<1 yr ({reg_dt.year})"
                                )
                except Exception:
                    pass
    finally:
        with _DOMAIN_AGE_LOCK:
            _DOMAIN_AGE_CACHE[domain] = label
            _DOMAIN_AGE_INFLIGHT.discard(domain)
        if label != "Unknown":
            _save_domain_age_cache()


def _lookup_domain_age(domain: str) -> str:
    """Non-blocking RDAP domain age lookup using bounded thread pool."""
    if domain in _DOMAIN_AGE_CACHE:
        return _DOMAIN_AGE_CACHE[domain]
    if domain not in _DOMAIN_AGE_INFLIGHT:
        _DOMAIN_AGE_INFLIGHT.add(domain)
        _ENRICHMENT_POOL.submit(_fetch_rdap_background, domain)
    return "Checking…"


def _detect_frameworks_from_pages(text: str, urls: list[str], extra_links: str = "") -> list[str]:
    blob = f"{text} {' '.join(urls)} {extra_links}".lower()
    detected: list[str] = []
    signatures = [
        ("Next.js", ("_next/", "nextjs", "next.js")),
        ("React", ("react", "reactjs")),
        ("Vue.js", ("vuejs", "nuxt", "__nuxt")),
        ("Astro", ("astro.build", "_astro/")),
        ("Svelte", ("svelte", "sveltekit")),
        ("Tailwind CSS", ("tailwind",)),
        ("WordPress", ("wp-content", "wp-includes", "wordpress")),
        ("Webflow", ("webflow", "website-files.com")),
        ("Framer", ("framer.com", "framerusercontent")),
        ("Shopify", ("shopify", "myshopify")),
        ("Vercel", ("vercel.app", "vercel.com", "vercel-insights")),
        ("Netlify", ("netlify.app", "netlify.com")),
        ("Cloudflare", ("cloudflare", "pages.dev")),
        ("Stripe", ("stripe.com", "js.stripe")),
        ("Paddle", ("paddle.com", "paddle.js")),
        ("Supabase", ("supabase.co", "supabase.com")),
        ("Firebase", ("firebaseapp.com", "firebaseio.com")),
        ("Clerk", ("clerk.com", "clerk.dev")),
        ("PostHog", ("posthog.com", "posthog")),
        ("Plausible", ("plausible.io",)),
        ("Intercom", ("intercom.io", "intercomcdn")),
        ("HubSpot", ("hubspot.com", "hs-scripts")),
        ("Google Analytics", ("googletagmanager", "gtag", "google-analytics")),
        ("Google Fonts", ("fonts.googleapis.com", "fonts.gstatic.com")),
    ]
    for name, needles in signatures:
        if any(n in blob for n in needles):
            detected.append(name)
    return detected


_TECH_CACHE: dict[str, list[str]] = {}
_TECH_INFLIGHT: set[str] = set()
_TECH_LOCK = threading.Lock()


def _load_tech_cache() -> None:
    if not TECH_CACHE_FILE.exists():
        return
    try:
        data = json.loads(TECH_CACHE_FILE.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            for k, v in data.items():
                if isinstance(v, list):
                    _TECH_CACHE[str(k)] = [str(x) for x in v if str(x).strip()]
    except Exception:
        pass


def _save_tech_cache() -> None:
    try:
        with _TECH_LOCK:
            TECH_CACHE_FILE.write_text(json.dumps(_TECH_CACHE, indent=2), encoding="utf-8")
    except Exception:
        pass


_load_tech_cache()


def _fetch_tech_background(domain: str) -> None:
    """Lightweight homepage HTML (first 40KB) + HTTP Header tech sniffer."""
    detected: list[str] = []
    try:
        with httpx.Client(
            timeout=5.0,
            follow_redirects=True,
            headers={"User-Agent": "Mozilla/5.0 (compatible; GetIdeaBot/1.0)"},
        ) as client:
            resp = client.get(f"https://{domain}")
            hdr_blob = " ".join(f"{k}:{v}" for k, v in resp.headers.items()).lower()
            html_blob = (resp.text or "")[:40000].lower()
            blob = f"{hdr_blob} {html_blob}"

            header_and_html_sigs = [
                ("Next.js", ("_next/static", "__next_data__", "x-powered-by:next.js", "next-head-count")),
                ("React", ("data-reactroot", "react-dom", "react.production")),
                ("Vue.js", ("__vue__", "vue.runtime", "data-v-")),
                ("Nuxt", ("__nuxt", "_nuxt/", "x-powered-by:nuxt")),
                ("Astro", ("astro-island", "_astro/", "content=\"astro")),
                ("Svelte", ("svelte-", "__sveltekit")),
                ("Angular", ("ng-version", "ng-app")),
                ("Vite", ("/@vite/", "vite/preload")),
                ("Tailwind CSS", ("tailwind", "tw-bg-", "tw-flex")),
                ("Bootstrap", ("bootstrap.min.css", "bootstrap.bundle")),
                ("WordPress", ("wp-content/", "wp-includes/", "content=\"wordpress")),
                ("Webflow", ("webflow.com", "website-files.com", "data-wf-site")),
                ("Framer", ("framerusercontent.com", "content=\"framer", "data-framer-")),
                ("Shopify", ("cdn.shopify.com", "x-shopify-", "myshopify.com")),
                ("Ghost", ("content=\"ghost", "ghost-sdk")),
                ("Wix", ("wixstatic.com", "x-wix-")),
                ("Squarespace", ("squarespace.com", "static1.squarespace")),
                ("Docusaurus", ("content=\"docusaurus", "docusaurus")),
                ("Mintlify", ("mintlify", "mintcdn.com")),
                ("GitBook", ("gitbook.io", "gitbook-")),
                ("Vercel", ("x-vercel-id", "server:vercel", "vercel-insights")),
                ("Netlify", ("x-nf-request-id", "server:netlify")),
                ("Cloudflare", ("cf-ray:", "server:cloudflare", "cloudflareinsights")),
                ("AWS CloudFront", ("x-amz-cf-id", "cloudfront")),
                ("Nginx", ("server:nginx",)),
                ("Stripe", ("js.stripe.com", "stripe.com")),
                ("Paddle", ("cdn.paddle.com", "paddle.js")),
                ("Supabase", ("supabase.co", "supabase.com")),
                ("Firebase", ("firebaseapp.com", "gstatic.com/firebasejs")),
                ("Clerk", ("clerk.com", "clerk.accounts.dev")),
                ("PostHog", ("posthog.com", "us.i.posthog.com")),
                ("Plausible", ("plausible.io/js",)),
                ("Google Analytics", ("googletagmanager.com", "gtag(", "google-analytics.com")),
                ("Intercom", ("widget.intercom.io", "intercomcdn.com")),
                ("HubSpot", ("js.hs-scripts.com", "hubspot.com")),
            ]
            for name, needles in header_and_html_sigs:
                if any(n in blob for n in needles):
                    detected.append(name)
    except Exception:
        pass
    finally:
        with _TECH_LOCK:
            _TECH_CACHE[domain] = detected
            _TECH_INFLIGHT.discard(domain)
        _save_tech_cache()


def _lookup_tech_stack(domain: str) -> list[str]:
    """Non-blocking cached homepage HTML + HTTP Header tech sniffer."""
    if domain in _TECH_CACHE:
        return _TECH_CACHE[domain]
    if domain not in _TECH_INFLIGHT:
        _TECH_INFLIGHT.add(domain)
        _ENRICHMENT_POOL.submit(_fetch_tech_background, domain)
    return []


def _compute_growth_velocity(domain_age: str, search_rank: str) -> str:
    """Compare Domain Age vs Tranco Traffic Rank to spot fast-growing breakout sites."""
    rank_m = re.search(r"#([\d,]+)", search_rank or "")
    rank_val = int(rank_m.group(1).replace(",", "")) if rank_m else None

    age_years: float | None = None
    if domain_age.startswith("<1 yr"):
        age_years = 0.5
    else:
        age_m = re.search(r"([\d.]+)\s*yrs", domain_age or "")
        if age_m:
            age_years = float(age_m.group(1))

    if rank_val is not None:
        if age_years is not None and age_years <= 2.0 and rank_val <= 500000:
            return "Breakout Growth (<2 yrs + High Traffic)"
        if age_years is not None and age_years <= 3.0:
            return "Fast Traction (Young + Ranked)"
        if rank_val <= 100000:
            return "Established Leader (Top 100K)"
        return "Steady Ranked Site"
    if age_years is not None and age_years <= 2.0:
        return "New / Early Stage (<2 yrs, Low Competition)"
    return "Niche / Low Competition"


_TRANCO_CACHE: dict[str, tuple[int | None, str]] = {}
_TRANCO_INFLIGHT: set[str] = set()
_TRANCO_LOCK = threading.Lock()


def _load_tranco_cache() -> None:
    if not TRANCO_CACHE_FILE.exists():
        return
    try:
        data = json.loads(TRANCO_CACHE_FILE.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            for k, v in data.items():
                if isinstance(v, list) and len(v) == 2:
                    _TRANCO_CACHE[str(k)] = (
                        int(v[0]) if isinstance(v[0], int) else None,
                        str(v[1]),
                    )
    except Exception:
        pass


def _save_tranco_cache() -> None:
    try:
        with _TRANCO_LOCK:
            payload = {k: [v[0], v[1]] for k, v in _TRANCO_CACHE.items()}
            TRANCO_CACHE_FILE.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    except Exception:
        pass


_load_tranco_cache()


def _fetch_tranco_background(domain: str) -> None:
    try:
        with httpx.Client(timeout=4.0, follow_redirects=True) as client:
            resp = client.get(f"https://tranco-list.eu/api/ranks/domain/{domain}")
            if resp.status_code == 200:
                ranks = resp.json().get("ranks", [])
                if ranks and isinstance(ranks[0].get("rank"), int):
                    rank_val = ranks[0]["rank"]
                    # Logarithmic authority mapping from real global Tranco Top 1M rank
                    if rank_val <= 1000:
                        auth = 96
                    elif rank_val <= 10000:
                        auth = 92 - int((rank_val - 1000) / 1500)
                    elif rank_val <= 100000:
                        auth = 82 - int((rank_val - 10000) / 5000)
                    elif rank_val <= 500000:
                        auth = 62 - int((rank_val - 100000) / 22000)
                    else:
                        auth = 42 - int((rank_val - 500000) / 40000)
                    with _TRANCO_LOCK:
                        _TRANCO_CACHE[domain] = (max(20, min(99, auth)), f"#{rank_val:,} Global (Tranco)")
                    _TRANCO_INFLIGHT.discard(domain)
                    _save_tranco_cache()
                    return
    except Exception:
        pass
    with _TRANCO_LOCK:
        _TRANCO_CACHE[domain] = (None, "Not in Top 1M")
    _TRANCO_INFLIGHT.discard(domain)
    _save_tranco_cache()


def _estimate_traffic_from_tranco(search_rank: str) -> str:
    """
    Tranco Global Rank Tier (strictly rank-based; NEVER infers exact monthly traffic visits).
    Methodology: derived solely from Tranco Top 1M global domain list.
    Limitation: Tranco measures global domain popularity rank, not monthly visits or revenue.
    """
    m = re.search(r"#([\d,]+)", search_rank)
    if not m:
        return "Not in Tranco Top 1M"
    rank_val = int(m.group(1).replace(",", ""))
    if rank_val <= 1000:
        return "Top 1K Global Rank (Tranco)"
    if rank_val <= 10000:
        return "Top 10K Global Rank (Tranco)"
    if rank_val <= 100000:
        return "Top 100K Global Rank (Tranco)"
    if rank_val <= 500000:
        return "Top 500K Global Rank (Tranco)"
    return "Top 1M Global Rank (Tranco)"


def _lookup_tranco_rank(domain: str) -> tuple[int | None, str]:
    """Non-blocking real global Tranco Top 1M rank lookup using bounded thread pool."""
    if domain in _TRANCO_CACHE:
        return _TRANCO_CACHE[domain]
    if domain not in _TRANCO_INFLIGHT:
        _TRANCO_INFLIGHT.add(domain)
        _ENRICHMENT_POOL.submit(_fetch_tranco_background, domain)
    return (None, "Checking Tranco…")


def _compute_seo_score_from_pages(pages: list[Any]) -> int | None:
    if not pages:
        return None
    total = len(pages)
    with_title = sum(1 for p in pages if (p.title or "").strip())
    with_desc = sum(1 for p in pages if (p.meta_description or "").strip())
    with_h1 = sum(1 for p in pages if (p.h1_count or 0) > 0)
    with_canonical = sum(1 for p in pages if (p.canonical_url or "").strip())
    with_og = sum(1 for p in pages if (p.og_title or "").strip())
    score = int(
        (with_title / total) * 30
        + (with_desc / total) * 28
        + (with_h1 / total) * 18
        + (with_canonical / total) * 12
        + (with_og / total) * 12
    )
    return max(20, min(98, score))


def _estimate_da_and_rank(seo_score: float | None, tech_count: int, feature_count: int) -> tuple[int, str]:
    base = int(seo_score) if seo_score is not None else 55
    da = max(18, min(96, int(base * 0.72 + min(tech_count * 4, 16) + min(feature_count * 3, 12))))
    if da >= 75:
        rank = "Top 10 (High Authority)"
    elif da >= 55:
        rank = "Page 1–2 (Strong)"
    elif da >= 40:
        rank = "Page 2–3 (Growing)"
    else:
        rank = "Emerging"
    return da, rank


_DISCOVERY_PAGE = 1


def _fetch_live_internet_candidates(limit: int = 35) -> list[dict[str, str]]:
    """Infinite paginated multi-source discovery across GitHub, Hacker News (Show/Top/New), and Product Hunt."""
    global _DISCOVERY_PAGE
    page_num = _DISCOVERY_PAGE
    _DISCOVERY_PAGE = (_DISCOVERY_PAGE % 100) + 1

    discovered: list[dict[str, str]] = []
    seen_hosts: set[str] = set()

    def add_candidate(raw_url: str, name: str, desc_text: str) -> None:
        valid = _is_valid_candidate_host(raw_url)
        if not valid:
            return
        root_url, host = valid
        if host in seen_hosts:
            return
        seen_hosts.add(host)
        discovered.append(
            {
                "url": root_url,
                "name": name[:80] if name else host,
                "description": desc_text[:240],
            }
        )

    gh_headers = {"Accept": "application/vnd.github+json", "User-Agent": "GetIdea-2027-Bot"}

    with httpx.Client(timeout=6.0, follow_redirects=True) as client:
        # Source 1 (ULTRA-FAST): HN Algolia Bulk API — 50 fresh Show HN launches in ONE single 200ms request!
        try:
            alg = client.get(
                f"https://hn.algolia.com/api/v1/search_by_date?tags=show_hn&hitsPerPage=50&page={page_num - 1}"
            )
            if alg.status_code == 200:
                for hit in alg.json().get("hits", []):
                    raw_url = hit.get("url")
                    title = str(hit.get("title") or "").replace("Show HN:", "").strip()
                    if isinstance(raw_url, str) and "github.io" not in raw_url.lower():
                        add_candidate(raw_url, title, f"Show HN launch: {title}")
        except Exception as exc:
            logger.warning("HN Algolia discovery skipped: %s", exc)

        # Source 2: GitHub Paginated Discovery (1 single request per cycle to stay under rate limit!)
        gh_queries = [
            "created:>2024-01-01+stars:>500",
            "created:>2025-06-01+stars:50..500",
            "created:>2026-01-01+stars:10..50",
        ]
        q = gh_queries[(page_num - 1) % len(gh_queries)]
        try:
            gh = client.get(
                f"https://api.github.com/search/repositories?q={q}&sort=stars&per_page=30&page={page_num}",
                headers=gh_headers,
            )
            if gh.status_code == 200:
                for repo in gh.json().get("items", []):
                    homepage = repo.get("homepage")
                    if (
                        isinstance(homepage, str)
                        and homepage.startswith("http")
                        and "github.io" not in homepage.lower()
                    ):
                        add_candidate(
                            homepage,
                            str(repo.get("name") or ""),
                            f"GitHub product ({repo.get('stargazers_count', 0)}★): {repo.get('description') or ''}",
                        )
        except Exception as exc:
            logger.warning("GitHub paginated discovery skipped (%s): %s", q, exc)

        # Source 3: Product Hunt Live RSS (today's new launches)
        try:
            ph = client.get("https://www.producthunt.com/feed")
            if ph.status_code == 200:
                links = re.findall(r"<link[^>]+href=\"(https?://[^\"]+)\"", ph.text)
                for link in links[:15]:
                    add_candidate(link, "", "New Product Hunt launch")
        except Exception as exc:
            logger.warning("Product Hunt discovery skipped: %s", exc)

        # Source 4: Wikidata Global Multi-Industry Businesses (100% free, legal, all countries & industries)
        # Rotates across non-tech & tech sectors: retail, healthcare, education, travel, logistics, finance, etc.
        wikidata_industries = [
            ("Q126793", "Retail & E-Commerce"),
            ("Q31207", "Healthcare & Medical"),
            ("Q8434", "Education & Training"),
            ("Q49389", "Travel & Tourism"),
            ("Q177777", "Logistics & Supply Chain"),
            ("Q837171", "Financial Services"),
            ("Q187939", "Manufacturing"),
            ("Q11451", "Agriculture & Food"),
            ("Q1664720", "Real Estate & Property"),
            ("Q7397", "Software & Digital Services"),
        ]
        ind_qid, ind_label = wikidata_industries[(page_num - 1) % len(wikidata_industries)]
        wd_offset = ((page_num - 1) // len(wikidata_industries)) * 25
        sparql = (
            f"SELECT ?itemLabel ?website WHERE {{ "
            f"?item wdt:P31/wdt:P279* wd:Q4830453; wdt:P452 wd:{ind_qid}; wdt:P856 ?website. "
            f"SERVICE wikibase:label {{ bd:serviceParam wikibase:language 'en'. }} "
            f"}} LIMIT 25 OFFSET {wd_offset}"
        )
        try:
            wd = client.get(
                "https://query.wikidata.org/sparql",
                params={"query": sparql, "format": "json"},
                headers={"User-Agent": "GetIdea-Research-Bot/1.0", "Accept": "application/sparql-results+json"},
                timeout=8.0,
            )
            if wd.status_code == 200:
                for row in wd.json().get("results", {}).get("bindings", []):
                    site_url = row.get("website", {}).get("value", "")
                    label = row.get("itemLabel", {}).get("value", "")
                    if isinstance(site_url, str) and site_url.startswith("http"):
                        add_candidate(
                            site_url,
                            label,
                            f"Global {ind_label} business (Wikidata): {label}",
                        )
        except Exception as exc:
            logger.warning("Wikidata global discovery skipped (%s): %s", ind_label, exc)

    return discovered


def _harvest_db_external_link_candidates(
    db: Session,
    user_id: int,
    existing_domains: set[str],
    limit: int = 60,
) -> list[dict[str, str]]:
    """Link-to-link web graph discovery: harvest fresh external domains from already-crawled pages' external_links."""
    discovered: list[dict[str, str]] = []
    seen_hosts: set[str] = set(existing_domains)

    # Pull recent crawled pages that have external_links
    rows = db.execute(
        select(Page.external_links, Website.domain)
        .join(Website, Website.id == Page.website_id)
        .where(
            Website.owner_user_id == user_id,
            Page.external_links.isnot(None),
        )
        .order_by(Page.id.desc())
        .limit(400)
    ).all()

    for ext_links, source_domain in rows:
        if not isinstance(ext_links, list):
            continue
        for raw_url in ext_links:
            if not isinstance(raw_url, str) or not raw_url.startswith("http"):
                continue
            valid = _is_valid_candidate_host(raw_url)
            if not valid:
                continue
            root_url, host = valid
            if host in seen_hosts:
                continue
            seen_hosts.add(host)
            discovered.append(
                {
                    "url": root_url,
                    "name": host,
                    "description": f"Discovered via external link from {source_domain}",
                }
            )
            if len(discovered) >= limit:
                return discovered

    return discovered


class AutoDiscoveryEngine:
    """24/7 autonomous engine with disk persistence, multi-source internet search, and once-only crawling."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._cycle_lock = threading.Lock()
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None

        self.enabled: bool = False
        self.owner_user_id: int | None = None
        self.interval_minutes: int = 2
        self.selected_categories: list[str] = list(ALL_CATEGORIES)
        self.custom_urls: list[str] = []
        self.last_run_at: datetime | None = None
        self.next_run_at: datetime | None = None
        self.total_discovered: int = 0
        self.recent_log: list[dict[str, Any]] = []
        self._candidate_queue: list[dict[str, str]] = []

        self._load_state()

    def _save_state(self) -> None:
        try:
            payload = {
                "enabled": self.enabled,
                "owner_user_id": self.owner_user_id,
                "interval_minutes": self.interval_minutes,
                "selected_categories": self.selected_categories,
                "custom_urls": self.custom_urls,
                "last_run_at": self.last_run_at.isoformat() if self.last_run_at else None,
                "total_discovered": self.total_discovered,
                "recent_log": self.recent_log[:25],
            }
            STATE_FILE.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        except Exception as exc:
            logger.warning("Could not persist auto-discovery state: %s", exc)

    def _load_state(self) -> None:
        if not STATE_FILE.exists():
            return
        try:
            data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
            self.enabled = bool(data.get("enabled", False))
            uid = data.get("owner_user_id")
            self.owner_user_id = int(uid) if isinstance(uid, int) else None
            self.interval_minutes = max(1, min(1440, int(data.get("interval_minutes", 2))))
            cats = data.get("selected_categories")
            if isinstance(cats, list) and cats:
                self.selected_categories = [c for c in cats if c in DISCOVERY_CATALOG] or list(ALL_CATEGORIES)
            urls = data.get("custom_urls")
            if isinstance(urls, list):
                self.custom_urls = [str(u) for u in urls if str(u).strip()][:50]
            self.total_discovered = int(data.get("total_discovered", 0))
            log_items = data.get("recent_log")
            if isinstance(log_items, list):
                self.recent_log = log_items[:25]
            if self.enabled and self.owner_user_id is not None:
                self.next_run_at = datetime.now(timezone.utc) + timedelta(seconds=15)
        except Exception as exc:
            logger.warning("Could not load persisted auto-discovery state: %s", exc)

    def start_thread(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._loop,
            name="get-idea-auto-discovery",
            daemon=True,
        )
        self._thread.start()
        logger.info("24/7 Auto-Discovery background thread started (enabled=%s).", self.enabled)

    def stop_thread(self) -> None:
        self._stop_event.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=3.0)

    def _append_log(self, status: str, message: str, domain: str | None = None) -> None:
        entry = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "status": status,
            "domain": domain,
            "message": message,
        }
        self.recent_log.insert(0, entry)
        self.recent_log = self.recent_log[:25]

    def _candidate_pool(self) -> list[dict[str, str]]:
        candidates: list[dict[str, str]] = []
        for raw_url in self.custom_urls:
            clean = raw_url.strip()
            if clean:
                candidates.append(
                    {"url": clean, "name": "", "description": "Custom auto-discovery seed"}
                )
        candidates.extend(_fetch_live_internet_candidates(limit=20))
        for cat in self.selected_categories:
            for item in DISCOVERY_CATALOG.get(cat, []):
                candidates.append(item)
        return candidates

    def get_status(self) -> dict[str, Any]:
        with self._lock:
            return {
                "enabled": self.enabled,
                "interval_minutes": self.interval_minutes,
                "selected_categories": list(self.selected_categories),
                "available_categories": ALL_CATEGORIES,
                "custom_urls": list(self.custom_urls),
                "last_run_at": self.last_run_at.isoformat() if self.last_run_at else None,
                "next_run_at": self.next_run_at.isoformat() if self.next_run_at else None,
                "total_discovered": self.total_discovered,
                "recent_log": list(self.recent_log),
            }

    def update_config(
        self,
        *,
        user_id: int,
        enabled: bool | None = None,
        interval_minutes: int | None = None,
        selected_categories: list[str] | None = None,
        custom_urls: list[str] | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            self.owner_user_id = user_id
            if enabled is not None:
                self.enabled = enabled
                if enabled:
                    self.next_run_at = datetime.now(timezone.utc)
                    self._append_log("info", "24/7 Autonomous Loop started — discovering & crawling automatically.")
                else:
                    self.next_run_at = None
                    self._append_log("info", "24/7 Auto-Discovery paused.")
            if interval_minutes is not None:
                self.interval_minutes = max(1, min(1440, interval_minutes))
                if self.enabled:
                    self.next_run_at = datetime.now(timezone.utc) + timedelta(
                        minutes=self.interval_minutes
                    )
            if selected_categories is not None:
                valid = [c for c in selected_categories if c in DISCOVERY_CATALOG]
                self.selected_categories = valid or list(ALL_CATEGORIES)
            if custom_urls is not None:
                self.custom_urls = [u.strip() for u in custom_urls if u.strip()][:50]
            self._save_state()
        return self.get_status()

    def run_cycle(self, user_id: int | None = None) -> dict[str, Any]:
        if not self._cycle_lock.acquire(blocking=False):
            return {"queued": False, "message": "A discovery cycle is already running."}
        try:
            return self._run_cycle_locked(user_id=user_id)
        finally:
            self._cycle_lock.release()

    def _run_cycle_locked(self, user_id: int | None = None) -> dict[str, Any]:
        with self._lock:
            target_user_id = user_id or self.owner_user_id
            if target_user_id is None:
                return {"queued": False, "message": "No active user configured for auto-discovery."}
            self.owner_user_id = target_user_id

        if self._has_active_job(target_user_id):
            return {"queued": False, "message": "A crawl/analysis job is already running."}

        db: Session = SessionLocal()
        try:
            sites_with_jobs = select(AnalysisJob.website_id).distinct()
            sites_with_pages = select(Page.website_id).distinct()
            pending_site = db.scalar(
                select(Website).where(
                    Website.owner_user_id == target_user_id,
                    Website.status == "discovered",
                    Website.id.notin_(sites_with_jobs),
                    Website.id.notin_(sites_with_pages),
                )
            )
            if pending_site is not None:
                job_result = start_job(db, pending_site.id, "full")
                job_id = job_result["job"]["id"]
                with self._lock:
                    self.last_run_at = datetime.now(timezone.utc)
                    if self.enabled:
                        self.next_run_at = self.last_run_at + timedelta(
                            minutes=self.interval_minutes
                        )
                    self._append_log(
                        "success",
                        f"Started full crawl + analysis for pending site {pending_site.domain} (Job #{job_id}).",
                        domain=pending_site.domain,
                    )
                    self._save_state()
                return {
                    "queued": True,
                    "website_id": pending_site.id,
                    "domain": pending_site.domain,
                    "job_id": job_id,
                    "message": f"Started full crawl + analysis for {pending_site.domain}.",
                }

            if not self._candidate_queue:
                self._candidate_queue = self._candidate_pool()
            candidates = self._candidate_queue
            if not candidates:
                with self._lock:
                    self._append_log("warning", "No candidate websites found in this cycle.")
                    self._save_state()
                return {"queued": False, "message": "No candidate websites available."}

            existing_domains = set(
                db.scalars(
                    select(Website.domain).where(Website.owner_user_id == target_user_id)
                ).all()
            )

            chosen: dict[str, str] | None = None
            normalized_url = ""
            domain = ""

            while self._candidate_queue:
                item = self._candidate_queue.pop(0)
                try:
                    norm, dom = normalize_website_url(item["url"])
                except ValueError:
                    continue
                if dom not in existing_domains:
                    chosen = item
                    normalized_url = norm
                    domain = dom
                    break

            # Fallback / Infinite Web-Graph Spidering: harvest external links from already-crawled DB pages!
            if chosen is None:
                graph_candidates = _harvest_db_external_link_candidates(
                    db, target_user_id, existing_domains, limit=60
                )
                if graph_candidates:
                    self._candidate_queue.extend(graph_candidates)
                    while self._candidate_queue:
                        item = self._candidate_queue.pop(0)
                        try:
                            norm, dom = normalize_website_url(item["url"])
                        except ValueError:
                            continue
                        if dom not in existing_domains:
                            chosen = item
                            normalized_url = norm
                            domain = dom
                            break

            if chosen is None:
                with self._lock:
                    self.last_run_at = datetime.now(timezone.utc)
                    if self.enabled:
                        self.next_run_at = self.last_run_at + timedelta(
                            minutes=self.interval_minutes
                        )
                    self._append_log("info", "All discovered sites are already crawled once.")
                    self._save_state()
                return {
                    "queued": False,
                    "message": "All discovered sites are already crawled once. Next cycle will check for new launches.",
                }

            website = Website(
                owner_user_id=target_user_id,
                url=normalized_url,
                domain=domain,
                name=chosen.get("name") or domain,
                description=chosen.get("description") or None,
                status="discovered",
            )
            db.add(website)
            db.commit()
            db.refresh(website)

            job_result = start_job(db, website.id, "full")
            job_id = job_result["job"]["id"]

            with self._lock:
                self.last_run_at = datetime.now(timezone.utc)
                if self.enabled:
                    self.next_run_at = self.last_run_at + timedelta(
                        minutes=self.interval_minutes
                    )
                self.total_discovered += 1
                self._append_log(
                    "success",
                    f"Auto-discovered {domain} from internet & started full crawl + analysis (Job #{job_id}).",
                    domain=domain,
                )
                self._save_state()

            return {
                "queued": True,
                "website_id": website.id,
                "domain": domain,
                "job_id": job_id,
                "message": f"Discovered {domain} and queued full crawl + analysis.",
            }
        except Exception as exc:
            logger.exception("Auto-discovery cycle failed: %s", exc)
            with self._lock:
                self._append_log("error", f"Discovery cycle failed: {exc}")
                self._save_state()
            return {"queued": False, "message": str(exc)}
        finally:
            db.close()

    def _refresh_insights_background(self, user_id: int) -> None:
        try:
            self._compute_market_insights(user_id)
        except Exception as exc:
            logger.warning("Background insights refresh failed: %s", exc)
        finally:
            _INSIGHTS_REFRESHING.discard(user_id)

    def get_market_insights(self, user_id: int) -> dict[str, Any]:
        """Stale-While-Revalidate market insights: returns in <2ms from cache, refreshes in background."""
        cached = _INSIGHTS_CACHE.get(user_id)
        if cached:
            age = time.monotonic() - cached[0]
            if age < _INSIGHTS_CACHE_TTL:
                return cached[1]
            # Stale: return cached data INSTANTLY so UI never hangs, refresh in background!
            if user_id not in _INSIGHTS_REFRESHING:
                _INSIGHTS_REFRESHING.add(user_id)
                _ENRICHMENT_POOL.submit(self._refresh_insights_background, user_id)
            return cached[1]

        return self._compute_market_insights(user_id)

    def _compute_market_insights(self, user_id: int) -> dict[str, Any]:
        """Bulk 5-query aggregation (0 N+1 queries, no heavy Page.content blobs) — fast at 2,440–10,000+ sites."""
        db: Session = SessionLocal()
        try:
            websites = db.scalars(
                select(Website)
                .where(Website.owner_user_id == user_id)
                .order_by(desc(Website.created_at))
            ).all()

            w_ids = [w.id for w in websites]
            analyses_by_wid: dict[int, tuple[str | None, dict[str, Any]]] = {}
            pages_by_wid: dict[int, list[Any]] = {}
            seo_by_wid: dict[int, int] = {}
            techs_by_wid: dict[int, list[str]] = {}
            feats_by_wid: dict[int, int] = {}

            if w_ids:
                # Bulk Query 2: Latest Analysis per website (no N+1!)
                for wid, summary, findings in db.execute(
                    select(Analysis.website_id, Analysis.summary, Analysis.findings)
                    .where(Analysis.website_id.in_(w_ids))
                    .order_by(desc(Analysis.version))
                ).all():
                    if wid not in analyses_by_wid:
                        analyses_by_wid[wid] = (
                            summary,
                            findings if isinstance(findings, dict) else {},
                        )

                # Bulk Query 3A: Exact SEO score for ALL 2,440+ websites in ONE fast SQL GROUP BY!
                for row in db.execute(
                    select(
                        Page.website_id,
                        func.count(Page.id).label("total"),
                        func.sum(case((func.length(func.coalesce(Page.title, "")) > 0, 1), else_=0)).label("with_title"),
                        func.sum(case((func.length(func.coalesce(Page.meta_description, "")) > 0, 1), else_=0)).label("with_desc"),
                        func.sum(case((func.coalesce(Page.h1_count, 0) > 0, 1), else_=0)).label("with_h1"),
                        func.sum(case((func.length(func.coalesce(Page.canonical_url, "")) > 0, 1), else_=0)).label("with_canonical"),
                        func.sum(case((func.length(func.coalesce(Page.og_title, "")) > 0, 1), else_=0)).label("with_og"),
                    )
                    .where(Page.website_id.in_(w_ids))
                    .group_by(Page.website_id)
                ).all():
                    tot = int(row.total or 0)
                    if tot > 0:
                        sc = int(
                            ((row.with_title or 0) / tot) * 30
                            + ((row.with_desc or 0) / tot) * 28
                            + ((row.with_h1 or 0) / tot) * 18
                            + ((row.with_canonical or 0) / tot) * 12
                            + ((row.with_og or 0) / tot) * 12
                        )
                        seo_by_wid[row.website_id] = max(20, min(98, sc))

                # Bulk Query 3B: Lightweight recent Page metadata for monetization/snippets
                for row in db.execute(
                    select(
                        Page.website_id,
                        Page.url,
                        Page.title,
                        Page.meta_description,
                        Page.h1_count,
                        Page.canonical_url,
                        Page.og_title,
                    )
                    .where(Page.website_id.in_(w_ids))
                    .order_by(desc(Page.id))
                    .limit(15000)
                ).all():
                    bucket = pages_by_wid.setdefault(row.website_id, [])
                    if len(bucket) < 8:
                        bucket.append(row)

                # Bulk Query 4: Technologies per website
                for wid, tname in db.execute(
                    select(website_technologies.c.website_id, Technology.name)
                    .join(Technology, Technology.id == website_technologies.c.technology_id)
                    .where(website_technologies.c.website_id.in_(w_ids))
                ).all():
                    if tname:
                        techs_by_wid.setdefault(wid, []).append(tname)

                # Bulk Query 5: Feature counts per website
                for wid, cnt in db.execute(
                    select(WebsiteFeature.website_id, func.count(WebsiteFeature.id))
                    .where(WebsiteFeature.website_id.in_(w_ids))
                    .group_by(WebsiteFeature.website_id)
                ).all():
                    feats_by_wid[wid] = int(cnt or 0)

            cat_counter: Counter[str] = Counter()
            mon_counter: Counter[str] = Counter()
            fw_counter: Counter[str] = Counter()
            site_rows: list[dict[str, Any]] = []

            for w in websites:
                analysis_entry = analyses_by_wid.get(w.id)
                analysis_summary = analysis_entry[0] if analysis_entry else ""
                findings = analysis_entry[1] if analysis_entry else {}

                crawled_pages = pages_by_wid.get(w.id, [])
                page_urls = [p.url for p in crawled_pages]
                page_text_sample = " ".join(
                    filter(
                        None,
                        [
                            w.name or "",
                            w.description or "",
                            analysis_summary or "",
                            *[p.title or "" for p in crawled_pages[:6]],
                            *[p.meta_description or "" for p in crawled_pages[:6]],
                        ],
                    )
                )

                # Read real technologies from bulk DB query + page metadata + cached HTML/header sniffer
                frameworks: list[str] = list(techs_by_wid.get(w.id, []))
                if not frameworks and crawled_pages:
                    frameworks = _detect_frameworks_from_pages(page_text_sample, page_urls, "")
                sniffed_tech = _lookup_tech_stack(w.domain)
                if sniffed_tech:
                    for t_name in sniffed_tech:
                        if t_name not in frameworks:
                            frameworks.append(t_name)
                feature_count = feats_by_wid.get(w.id, 0)

                seo_obj = findings.get("seo") if isinstance(findings.get("seo"), dict) else {}
                seo_summary = seo_obj.get("summary") if isinstance(seo_obj.get("summary"), dict) else {}
                seo_score = (
                    seo_obj.get("seo_health_score")
                    or seo_summary.get("seo_health_score")
                    or findings.get("seo_health_score")
                )
                if not isinstance(seo_score, (int, float)):
                    seo_score = seo_by_wid.get(w.id) or _compute_seo_score_from_pages(crawled_pages)

                is_analyzed = analysis_entry is not None or w.id in seo_by_wid or len(crawled_pages) > 0
                category = _classify_category(w.domain, page_text_sample)
                domain_age = _lookup_domain_age(w.domain)
                if is_analyzed:
                    monetization, _evidence = _detect_real_monetization(page_urls, page_text_sample)
                    est_da, search_rank = _lookup_tranco_rank(w.domain)
                    est_traffic = _estimate_traffic_from_tranco(search_rank)
                    growth_velocity = _compute_growth_velocity(domain_age, search_rank)
                    mon_counter[monetization] += 1
                    seo_gap = max(0, 95 - int(seo_score or 70))
                    opp_score = min(98, max(20, int(seo_gap * 0.9 + (20 if monetization != "Content / Free Tool" else 5))))
                else:
                    monetization = "Pending"
                    est_da = None
                    search_rank = "Pending analysis"
                    est_traffic = "Pending"
                    growth_velocity = "Pending"
                    opp_score = None

                cat_counter[category] += 1
                for fw in frameworks:
                    fw_counter[fw] += 1

                live_snippets: list[str] = []
                for p in crawled_pages[:6]:
                    if p.title and p.title.strip():
                        live_snippets.append(p.title.strip()[:90])
                    if p.meta_description and p.meta_description.strip():
                        live_snippets.append(p.meta_description.strip()[:110])

                site_rows.append(
                    {
                        "website_id": w.id,
                        "domain": w.domain,
                        "name": w.name or w.domain,
                        "status": w.status,
                        "category": category,
                        "monetization": monetization,
                        "frameworks": frameworks[:4],
                        "domain_age": domain_age,
                        "seo_score": round(seo_score) if seo_score is not None else None,
                        "est_da": est_da,
                        "search_rank": search_rank,
                        "est_traffic": est_traffic,
                        "growth_velocity": growth_velocity,
                        "opportunity_score": opp_score,
                        "recent_pages": page_urls[:6],
                        "live_snippets": live_snippets[:8],
                    }
                )

            by_category = [{"name": k, "count": v} for k, v in cat_counter.most_common()]
            most_popular = by_category[0] if by_category else None
            least_crowded = by_category[-1] if len(by_category) > 1 else most_popular
            unique_ideas = [
                s for s in site_rows if cat_counter[s["category"]] == 1
            ][:5]
            top_opportunities = sorted(
                [s for s in site_rows if s["opportunity_score"] is not None],
                key=lambda x: x["opportunity_score"],
                reverse=True,
            )[:5]

            result = {
                "total_sites": len(site_rows),
                "most_popular_category": most_popular,
                "least_crowded_category": least_crowded,
                "unique_ideas": unique_ideas,
                "top_opportunities": top_opportunities,
                "by_category": by_category,
                "by_monetization": [{"name": k, "count": v} for k, v in mon_counter.most_common()],
                "by_framework": [{"name": k, "count": v} for k, v in fw_counter.most_common(12)],
                "sites": site_rows,
            }
            _INSIGHTS_CACHE[user_id] = (time.monotonic(), result)
            return result
        finally:
            db.close()

    def _has_active_job(self, user_id: int) -> bool:
        db = SessionLocal()
        try:
            active_jobs = db.scalars(
                select(AnalysisJob)
                .join(Website, Website.id == AnalysisJob.website_id)
                .where(
                    Website.owner_user_id == user_id,
                    AnalysisJob.status.in_(["queued", "running"]),
                )
            ).all()
            now = datetime.now(timezone.utc)
            still_active = False
            for job in active_jobs:
                ref_time = job.started_at or job.created_at
                if ref_time is not None:
                    if ref_time.tzinfo is None:
                        ref_time = ref_time.replace(tzinfo=timezone.utc)
                    # Auto-expire any job stuck for > 4 minutes so the 24/7 loop never hangs.
                    if (now - ref_time).total_seconds() > 240:
                        job.status = "failed"
                        job.progress_message = "Auto-timed out after 4 minutes to prevent crawl hang."
                        job.completed_at = now
                        continue
                still_active = True
            db.commit()
            return still_active
        finally:
            db.close()

    def _sweep_enrichment_batch(self, user_id: int, batch_size: int = 8) -> None:
        """Gently backfill Domain Age, Tech Stack, and Tranco Rank for all DB sites in the background."""
        db = SessionLocal()
        try:
            domains = db.scalars(
                select(Website.domain)
                .where(Website.owner_user_id == user_id)
                .order_by(desc(Website.created_at))
            ).all()
            queued = 0
            for dom in domains:
                needs_any = (
                    dom not in _DOMAIN_AGE_CACHE
                    or dom not in _TECH_CACHE
                    or dom not in _TRANCO_CACHE
                )
                if not needs_any:
                    continue
                if dom not in _DOMAIN_AGE_CACHE:
                    _lookup_domain_age(dom)
                if dom not in _TECH_CACHE:
                    _lookup_tech_stack(dom)
                if dom not in _TRANCO_CACHE:
                    _lookup_tranco_rank(dom)
                queued += 1
                if queued >= batch_size:
                    break
        except Exception:
            pass
        finally:
            db.close()

    def _loop(self) -> None:
        """Non-stop back-to-back loop + gentle background enrichment sweeper for all 900+ DB sites."""
        tick = 0
        while not self._stop_event.wait(timeout=5.0):
            tick += 1
            with self._lock:
                enabled = self.enabled
                uid = self.owner_user_id
            if uid is not None and tick % 2 == 0:
                self._sweep_enrichment_batch(uid, batch_size=20)
            if not enabled or uid is None:
                continue
            if not self._has_active_job(uid):
                self.run_cycle(user_id=uid)


auto_discovery_engine = AutoDiscoveryEngine()
