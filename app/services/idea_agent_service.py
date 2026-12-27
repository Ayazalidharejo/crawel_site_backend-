import json
import logging
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy import func, select

from app.core.config import settings
from app.db.session import SessionLocal
from app.models.analysis import Analysis
from app.models.page import Page
from app.models.website import Website
from app.services.auto_discovery_service import auto_discovery_engine
from app.services.trends_service import get_keyword_demand

logger = logging.getLogger(__name__)

AGENT_MEMORY_FILE = Path(__file__).resolve().parents[2] / "agent_memory.json"

AGENT_SYSTEM_PROMPT = """
Tum "Get Idea Master Strategist Agent" ho — ek senior SaaS, SEO, aur Startup Market Analyst.

STRICT RULES & GUARDRAILS:
1. Hamesha **Roman Urdu** me clear, detailed, aur actionable jawab do.
2. Kabhi bhi bina proof ke hawa me idea mat do! Pehle `get_database_overview`, `get_global_niche_monetization_map`, aur `search_sites_by_category` tools call karo taake pooray database (chahe 1,000 hon ya 5,000+ sites) ke **real facts, real domains, real age, real traffic, aur real monetization models** check kar sako.
3. Tumhara access **READ-ONLY** hai — tum koi site delete ya crawl modify nahi kar sakte.
4. Har report me yeh 5 sections zaroor do:
   - **1. Dunia Ke Tamam Topics & Paise Banane Ka Map (DB Facts & Proof)**: Database me ab tak kis kis topic/category par sites bani hain, har topic me kitni sites hain, aur log **paise kaise bana rahe hain** (SaaS Subscription, Freemium, API/Usage-Based, Open-Core, Ads, etc.) real example domains ke sath.
   - **2. Deep Competitor Proof (Jis Topic Par Idea De Rahe Ho)**: `search_sites_by_category` use karke us topic ki zyada se zyada real sites dekho — unke domain names, Domain Age, Traffic/Rank, Monetization, aur weaknesses/gaps proof ke sath dikhao.
   - **3. #1 Best Startup / Tool Idea (100% Facts & Proof Ke Sath)**: Original idea + kyun 100% chalega (DB proof) + Monetization Model + MVP Features + Tech Stack.
   - **4. Database Data Gaps & Mujhe Aur Kya Tools Chahiye**: Kaun se columns missing hain aur kaun sa naya tool/data helpful hoga.
   - **5. Aap Se Yeh Info Chahiye (Human-in-the-Loop)**: Agar koi decision/preference chahiye ho toh pooch lo.
""".strip()

AGENT_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "get_database_overview",
            "description": "Read complete database summary: total websites, total crawled pages, total analyses, category counts, monetization counts, and top frameworks.",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_top_opportunities",
            "description": "Get top websites ranked by opportunity score, including domain, category, monetization, SEO score, Est. DA, Est. Traffic, and Domain Age.",
            "parameters": {
                "type": "object",
                "properties": {
                    "limit": {"type": "integer", "description": "Number of sites to return (default 20, max 40)"}
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_data_gaps",
            "description": "Audit all columns in the database and find exact data gaps: sites missing SEO score, missing frameworks, missing domain age, not in Tranco Top 1M, or pending crawl.",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_global_niche_monetization_map",
            "description": "Get a complete world map of EVERY topic/category in the database: total sites per topic, exact monetization breakdown (how each niche makes money), average SEO score, young fast-growing sites (<2 yrs), and real example domains.",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_sites_by_category",
            "description": "Deep-dive into a specific topic/category and return up to 40 real crawled websites with domain age, traffic, monetization, frameworks, SEO score, and growth velocity.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Category name or keyword (e.g. 'AI Tools', 'Fintech', 'SaaS')"}
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "check_keyword_search_demand",
            "description": "Check live Google Search Demand, autocomplete queries, and Google Trends for any niche or startup idea keyword to verify real user demand before recommending an idea.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Keyword or niche to verify search demand (e.g. 'ai invoice generator', 'pdf converter')"}
                },
                "required": ["query"],
            },
        },
    },
]


def _load_memory() -> dict[str, list[dict[str, Any]]]:
    if not AGENT_MEMORY_FILE.exists():
        return {}
    try:
        data = json.loads(AGENT_MEMORY_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_memory(memory: dict[str, list[dict[str, Any]]]) -> None:
    try:
        AGENT_MEMORY_FILE.write_text(json.dumps(memory, indent=2, ensure_ascii=False), encoding="utf-8")
    except Exception as exc:
        logger.warning("Could not save agent memory: %s", exc)


def _execute_tool(name: str, args: dict[str, Any], user_id: int) -> dict[str, Any]:
    insights = auto_discovery_engine.get_market_insights(user_id=user_id)
    sites = insights.get("sites", [])

    if name == "get_database_overview":
        db = SessionLocal()
        try:
            total_pages = db.scalar(
                select(func.count(Page.id))
                .join(Website, Website.id == Page.website_id)
                .where(Website.owner_user_id == user_id)
            ) or 0
            total_analyses = db.scalar(
                select(func.count(Analysis.id))
                .join(Website, Website.id == Analysis.website_id)
                .where(Website.owner_user_id == user_id)
            ) or 0
        finally:
            db.close()
        return {
            "total_websites": insights.get("total_sites", 0),
            "total_crawled_pages": total_pages,
            "total_analyses": total_analyses,
            "most_popular_category": insights.get("most_popular_category"),
            "least_crowded_category": insights.get("least_crowded_category"),
            "by_category": insights.get("by_category", []),
            "by_monetization": insights.get("by_monetization", []),
            "by_framework": insights.get("by_framework", []),
        }

    if name == "get_top_opportunities":
        limit = min(40, max(5, int(args.get("limit", 20))))
        ranked = sorted(
            [s for s in sites if s.get("opportunity_score") is not None],
            key=lambda x: x["opportunity_score"],
            reverse=True,
        )[:limit]
        return {
            "count": len(ranked),
            "sites": [
                {
                    "domain": s["domain"],
                    "category": s["category"],
                    "monetization": s["monetization"],
                    "seo_score": s["seo_score"],
                    "est_da": s["est_da"],
                    "est_traffic": s.get("est_traffic"),
                    "domain_age": s["domain_age"],
                    "frameworks": s["frameworks"],
                    "opportunity_score": s["opportunity_score"],
                }
                for s in ranked
            ],
        }

    if name == "get_data_gaps":
        total = len(sites)
        missing_seo = sum(1 for s in sites if s.get("seo_score") is None)
        missing_fw = sum(1 for s in sites if not s.get("frameworks"))
        missing_age = sum(1 for s in sites if s.get("domain_age") in (None, "Unknown", "Pending", "Checking…"))
        missing_da = sum(1 for s in sites if s.get("est_da") is None)
        pending_mon = sum(1 for s in sites if s.get("monetization") == "Pending")
        return {
            "total_sites": total,
            "gaps": {
                "missing_seo_score": missing_seo,
                "missing_frameworks": missing_fw,
                "missing_domain_age": missing_age,
                "not_in_tranco_top_1m_or_missing_da": missing_da,
                "pending_monetization": pending_mon,
            },
            "sample_incomplete_domains": [
                s["domain"] for s in sites if s.get("seo_score") is None or not s.get("frameworks")
            ][:10],
        }

    if name == "get_global_niche_monetization_map":
        by_cat: dict[str, list[dict[str, Any]]] = {}
        for s in sites:
            by_cat.setdefault(s.get("category") or "Other", []).append(s)

        niche_map = []
        for cat, items in sorted(by_cat.items(), key=lambda kv: len(kv[1]), reverse=True):
            mon_counts: dict[str, int] = {}
            seo_vals: list[float] = []
            young_sites: list[str] = []
            for it in items:
                m = it.get("monetization") or "Pending"
                mon_counts[m] = mon_counts.get(m, 0) + 1
                if isinstance(it.get("seo_score"), (int, float)):
                    seo_vals.append(float(it["seo_score"]))
                age = str(it.get("domain_age") or "")
                if age.startswith("<1 yr") or age.startswith("1.") or "Breakout" in str(it.get("growth_velocity") or ""):
                    if len(young_sites) < 5:
                        young_sites.append(f"{it['domain']} ({age}, {it.get('est_traffic') or 'N/A'})")
            niche_map.append(
                {
                    "topic": cat,
                    "total_sites": len(items),
                    "how_they_make_money": dict(sorted(mon_counts.items(), key=lambda x: x[1], reverse=True)),
                    "avg_seo_score": round(sum(seo_vals) / len(seo_vals), 1) if seo_vals else None,
                    "young_or_fast_growing": young_sites,
                    "example_domains": [it["domain"] for it in items[:6]],
                }
            )
        return {"total_sites_analyzed": len(sites), "total_topics": len(niche_map), "niche_map": niche_map}

    if name == "search_sites_by_category":
        q = str(args.get("query") or "").strip().lower()
        matched = [
            {
                "domain": s["domain"],
                "category": s["category"],
                "monetization": s["monetization"],
                "seo_score": s["seo_score"],
                "est_da": s["est_da"],
                "est_traffic": s.get("est_traffic"),
                "domain_age": s["domain_age"],
                "growth_velocity": s.get("growth_velocity"),
                "frameworks": s["frameworks"],
                "opportunity_score": s["opportunity_score"],
            }
            for s in sites
            if q in s["category"].lower()
            or q in s["domain"].lower()
            or q in s["monetization"].lower()
        ][:40]
        return {"query": q, "matched_count": len(matched), "sites": matched}

    if name == "check_keyword_search_demand":
        q = str(args.get("query") or "").strip()
        return get_keyword_demand(custom_query=q)

    return {"error": f"Unknown tool: {name}"}


def get_agent_history(user_id: int) -> list[dict[str, Any]]:
    memory = _load_memory()
    return memory.get(str(user_id), [])


def clear_agent_history(user_id: int) -> None:
    memory = _load_memory()
    memory[str(user_id)] = []
    _save_memory(memory)


def run_idea_agent_turn(user_id: int, user_message: str) -> dict[str, Any]:
    """Run one Human-in-the-Loop turn of the Get Idea Agent with DB tools & persistent memory."""
    api_key = (settings.OPENAI_API_KEY or "").strip()
    if not api_key:
        raise ValueError(
            "OPENAI_API_KEY backend/.env me set nahi hai. OPENAI_API_KEY=sk-... add karke backend restart karein."
        )

    memory = _load_memory()
    history = memory.get(str(user_id), [])

    messages: list[dict[str, Any]] = [{"role": "system", "content": AGENT_SYSTEM_PROMPT}]
    for item in history[-10:]:
        messages.append({"role": item["role"], "content": item["content"]})
    messages.append({"role": "user", "content": user_message})

    tools_used: list[str] = []

    with httpx.Client(timeout=45.0) as client:
        # Allow up to 4 tool-calling hops per human turn (strict guardrail: no infinite loop!)
        final_reply = ""
        for _ in range(4):
            resp = client.post(
                "https://api.openai.com/v1/chat/completions",
                headers={
                    "Authorization": f"Bearer {api_key}",
                    "Content-Type": "application/json",
                },
                json={
                    "model": settings.OPENAI_MODEL or "gpt-4o-mini",
                    "messages": messages,
                    "tools": AGENT_TOOLS,
                    "tool_choice": "auto",
                    "temperature": 0.4,
                },
            )
            if resp.status_code != 200:
                raise RuntimeError(f"OpenAI API error ({resp.status_code}): {resp.text[:240]}")

            choice_msg = resp.json()["choices"][0]["message"]
            tool_calls = choice_msg.get("tool_calls") or []

            if not tool_calls:
                final_reply = str(choice_msg.get("content") or "").strip()
                break

            messages.append(choice_msg)
            for tc in tool_calls:
                fn_name = tc["function"]["name"]
                try:
                    fn_args = json.loads(tc["function"].get("arguments") or "{}")
                except Exception:
                    fn_args = {}
                tools_used.append(fn_name)
                tool_result = _execute_tool(fn_name, fn_args, user_id=user_id)
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tc["id"],
                        "content": json.dumps(tool_result, ensure_ascii=False),
                    }
                )

    if not final_reply:
        final_reply = "Database read kar liya hai, lekin final summary generate nahi ho saki. Dobara try karein."

    now_iso = datetime.now(timezone.utc).isoformat()
    history.append({"role": "user", "content": user_message, "timestamp": now_iso})
    history.append(
        {
            "role": "assistant",
            "content": final_reply,
            "tools_used": list(dict.fromkeys(tools_used)),
            "timestamp": now_iso,
        }
    )
    memory[str(user_id)] = history[-40:]
    _save_memory(memory)

    return {
        "reply": final_reply,
        "tools_used": list(dict.fromkeys(tools_used)),
        "history": memory[str(user_id)],
    }


class OvernightBriefingScheduler:
    """Optional opt-in scheduler that generates a complete Roman Urdu briefing every N hours while you sleep."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.enabled: bool = False
        self.owner_user_id: int | None = None
        self.interval_hours: int = 6
        self.next_run_at: datetime | None = None
        self._thread: threading.Thread | None = None

    def get_status(self) -> dict[str, Any]:
        with self._lock:
            return {
                "enabled": self.enabled,
                "interval_hours": self.interval_hours,
                "next_run_at": self.next_run_at.isoformat() if self.next_run_at else None,
            }

    def configure(self, user_id: int, enabled: bool, interval_hours: int = 6) -> dict[str, Any]:
        with self._lock:
            self.owner_user_id = user_id
            self.enabled = enabled
            self.interval_hours = max(1, min(24, interval_hours))
            self.next_run_at = (
                datetime.now(timezone.utc) + timedelta(hours=self.interval_hours)
                if enabled
                else None
            )
            if enabled and (self._thread is None or not self._thread.is_alive()):
                self._thread = threading.Thread(target=self._loop, daemon=True)
                self._thread.start()
        return self.get_status()

    def _loop(self) -> None:
        import time
        while True:
            time.sleep(60)
            should_run = False
            uid = None
            with self._lock:
                if (
                    self.enabled
                    and self.owner_user_id is not None
                    and self.next_run_at is not None
                    and datetime.now(timezone.utc) >= self.next_run_at
                ):
                    should_run = True
                    uid = self.owner_user_id
                    self.next_run_at = datetime.now(timezone.utc) + timedelta(
                        hours=self.interval_hours
                    )
            if should_run and uid is not None:
                try:
                    run_idea_agent_turn(
                        user_id=uid,
                        user_message=(
                            "Overnight Auto-Briefing: Poore updated database ko analyze karo, "
                            "facts & proof ke sath #1 best missing startup/tool idea do, "
                            "saare data gaps batao, aur batao ke tumhein aur kaun se tools/data chahiye."
                        ),
                    )
                except Exception as exc:
                    logger.warning("Overnight briefing failed: %s", exc)


overnight_scheduler = OvernightBriefingScheduler()
