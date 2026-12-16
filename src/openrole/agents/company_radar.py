"""Company radar: keep the board rotation pointed at the employers that matter.

The hand-written list in data/scout_targets.yaml covered 37% of the strong roles
(Qualify 4.0+, no dealbreaker) in December 2026; the rest came from 158 companies
open search happened to find. Startups were the blind spot: they post on Ashby,
Greenhouse or Lever under titles like "Member of Technical Staff - Security", which
the quoted role-term searches never match, and many announce themselves with a
funding or launch post rather than a job-board listing. Of 25 startups a handful of
such searches surfaced, 21 were missing (Runlayer and SF Data among them).

Each daily Scout run therefore:

1. ``find_new_companies`` searches the ATS sites with startup title wording and
   recent funding/launch news, finds each new company's job board, and adds it to
   the rotation (never-scanned boards are scanned first).
2. ``update_company_list`` adds the board of any employer behind a strong Qualify
   role, and pauses boards whose roles keep failing Qualify (60 days, reason saved).

Companies are matched by normalized name, so "Palantir Technologies" and
"Palantir" count as one employer.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import select

from openrole.config import get_settings
from openrole.db.models import Company, Job, JobStatus
from openrole.db.session import session_scope

RADAR_GROUP = "radar"
PAUSE_DAYS = 60
RECHECK_DAYS = 14  # a name whose board wasn't found is tried again after this long

# Startup title wording x the areas you apply in. One query per pair; a few run each day.
_STARTUP_TITLES = ("member of technical staff", "founding engineer", "forward deployed engineer")
_FOCUS = ("security", "AI agents", "machine learning", "research", "AI safety")
_ATS_SITES = "(site:jobs.ashbyhq.com OR site:job-boards.greenhouse.io OR site:jobs.lever.co)"
NEWS_QUERIES = (
    "AI security startup raises seed funding",
    "AI agent security startup raises funding",
    "AI safety startup raises funding",
    "AI infrastructure startup raises seed round",
    "AI startup emerges from stealth with funding",
    "AI research lab startup launches hiring engineers",
    "LLM startup raises Series A",
)
_ATS_URL = re.compile(
    r"https?://(?:jobs\.ashbyhq\.com/(?P<ashby_org>[^/?#\s]+)"
    r"|(?:boards|job-boards)\.greenhouse\.io/(?P<greenhouse_token>[^/?#\s]+)"
    r"|jobs\.lever\.co/(?P<lever_slug>[^/?#\s]+))",
    re.I,
)
_NOT_EMPLOYERS = {"embed", "api", "jobs", "careers", "v1", "boards", "job-boards"}
_SUFFIXES = re.compile(
    r"\b(?:inc|llc|ltd|limited|corp|corporation|co|company|technologies|technology|holdings|group|"
    r"usa|us|plc|gmbh)\b\.?",
)


def normalize_company_name(name: str | None) -> str:
    """ "Palantir Technologies Inc." → "palantir"; "Amazon.com" → "amazon"."""
    text = (name or "").lower().replace("&", " and ")
    text = re.sub(r"\.(?:com|ai|io|dev|co)\b", " ", text)
    text = _SUFFIXES.sub(" ", text)
    joined = "".join(re.findall(r"[a-z0-9]+", text))
    # Board slugs glue the suffix on: "microsoftcorporation", "acmeinc"
    return re.sub(r"(?<=[a-z0-9]{3})(?:corporation|technologies|inc|llc|hq)$", "", joined)


def board_queries() -> list[str]:
    return [f'"{title}" {focus} {_ATS_SITES}' for title in _STARTUP_TITLES for focus in _FOCUS]


def _rotate(items: list[str] | tuple[str, ...], n: int, day: int) -> list[str]:
    """``n`` items, a different slice each day, so every query runs every few days."""
    items = list(items)
    if n <= 0 or not items:
        return []
    if n >= len(items):
        return items
    start = (day * n) % len(items)
    return [items[(start + i) % len(items)] for i in range(n)]


_CACHE_PATH = Path(__file__).resolve().parents[3] / "data" / "company_radar.json"


def _cache_path() -> Path:
    return _CACHE_PATH


def _load_cache() -> dict[str, Any]:
    try:
        return json.loads(_cache_path().read_text())
    except (OSError, ValueError):
        return {}


def _save_cache(cache: dict[str, Any]) -> None:
    path = _cache_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(cache, indent=1, sort_keys=True))


def _recently_checked(cache: dict[str, Any], key: str, now: datetime) -> bool:
    raw = (cache.get(key) or {}).get("checked_at")
    try:
        return bool(raw) and now - datetime.fromisoformat(raw) < timedelta(days=RECHECK_DAYS)
    except ValueError:
        return False


def _known(session) -> tuple[set[str], set[str]]:
    """Normalized names and ATS slugs of every company already in the database."""
    names: set[str] = set()
    slugs: set[str] = set()
    for company in session.scalars(select(Company)):
        names.add(normalize_company_name(company.name))
        meta = company.metadata_json or {}
        for key in (
            "ashby_org",
            "greenhouse_token",
            "lever_slug",
            "ashby_board",
            "greenhouse_board",
        ):
            if meta.get(key):
                slugs.add(str(meta[key]).lower())
    names.discard("")
    return names, slugs


def _add_board(
    session,
    *,
    name: str,
    domain: str | None,
    key: str,
    slug: str,
    source: str,
    evidence: str,
    now: datetime,
    tier: str = RADAR_GROUP,
) -> Company:
    from openrole.db.repository import upsert_company

    company = upsert_company(session, name=name, domain=domain)
    meta = dict(company.metadata_json or {})
    meta.setdefault(key, slug)
    meta.setdefault("tier", tier)
    # Boards added because an employer had strong roles are not necessarily startups.
    meta.setdefault("group", "promoted" if tier == "promoted" else RADAR_GROUP)
    meta.setdefault("priority", 1)
    meta["radar"] = {"source": source, "found_at": now.isoformat(), "evidence": evidence[:300]}
    company.metadata_json = meta  # reassign so the JSON column is saved
    return company


def _company_name_from_result(row: dict[str, Any], slug: str) -> str:
    title = row.get("title") or ""
    # Ashby: "Member of Technical Staff, Security @ Mount Thor";
    # Greenhouse: "Job Application for Deployment Safety at Microsoft AI"
    for marker in ("@", " at "):
        if marker in title:
            candidate = title.rsplit(marker, 1)[1].strip(" -|")
            if 1 < len(candidate) <= 60:
                return candidate
    from openrole.scrapers.ats_apis import _title_case_board

    return _title_case_board(re.sub(r"%20", " ", slug))


def _extract_news_companies(rows: list[dict[str, Any]]) -> list[dict[str, str | None]]:
    """Ask the ingestion model which startups the news results are about."""
    if not rows:
        return []
    from langchain_core.messages import HumanMessage, SystemMessage

    from openrole.llm import get_chat_model

    listing = "\n".join(
        f"- {(r.get('title') or '')[:160]} | {(r.get('content') or '')[:240]} | "
        f"{r.get('url') or ''}"
        for r in rows[:40]
    )
    model = get_chat_model(ingestion=True, temperature=0, max_tokens=1200)
    reply = model.invoke(
        [
            SystemMessage(
                content=(
                    "From news search results, list the startups that raised money, launched, "
                    "or came out of stealth. Only companies named in the results; skip investors, "
                    "big public companies "
                    "and roundup articles. Reply with JSON only: "
                    '[{"company": "Name", "domain": "example.com or null"}]'
                )
            ),
            HumanMessage(content=listing),
        ]
    )
    text = getattr(reply, "content", "") or ""
    if isinstance(text, list):
        text = " ".join(
            str(part.get("text", part)) if isinstance(part, dict) else str(part) for part in text
        )
    match = re.search(r"\[.*\]", text, re.S)
    if not match:
        return []
    try:
        items = json.loads(match.group(0))
    except ValueError:
        return []
    out = []
    for item in items if isinstance(items, list) else []:
        if isinstance(item, dict) and str(item.get("company") or "").strip():
            domain = item.get("domain")
            out.append(
                {
                    "company": str(item["company"]).strip()[:80],
                    "domain": str(domain).strip().lower()
                    if domain and str(domain) != "null"
                    else None,
                }
            )
    return out


def _probe_many(names: list[tuple[str, str | None]]) -> list[dict[str, Any] | None]:
    from openrole.tools.ats_token_probe import probe_company_board

    def one(item: tuple[str, str | None]) -> dict[str, Any] | None:
        try:
            return probe_company_board(item[0], item[1])
        except Exception:  # noqa: BLE001
            return None

    if not names:
        return []
    with ThreadPoolExecutor(
        max_workers=min(8, len(names)), thread_name_prefix="radar-probe"
    ) as pool:
        return list(pool.map(one, names))


def find_new_companies(
    *,
    board_queries_per_run: int | None = None,
    news_queries_per_run: int | None = None,
    max_probes: int | None = None,
    on_progress: Callable[[str], None] | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Search for startups hiring in your areas and add their job boards to the rotation."""
    from openrole.tools.web_search import is_configured, search_web

    settings = get_settings()
    now = now or datetime.now(UTC)
    result: dict[str, Any] = {"queries": 0, "added": [], "checked": 0, "warnings": []}
    if not is_configured():
        result["warnings"].append("company radar: Tavily is not configured")
        return result
    day = now.toordinal()
    n_board = (
        settings.radar_board_queries_per_run
        if board_queries_per_run is None
        else board_queries_per_run
    )
    n_news = (
        settings.radar_news_queries_per_run
        if news_queries_per_run is None
        else news_queries_per_run
    )
    probe_cap = settings.radar_max_probes if max_probes is None else max_probes
    cache = _load_cache()

    def search(query: str) -> list[dict[str, Any]]:
        result["queries"] += 1
        try:
            return search_web(query, max_results=20, days=30, include_answer=False)
        except Exception as exc:  # noqa: BLE001
            result["warnings"].append(f"company radar search failed: {exc}")
            return []

    with session_scope() as session:
        names, slugs = _known(session)

        # 1. Job-board links name the board directly.
        for query in _rotate(board_queries(), n_board, day):
            for row in search(query):
                match = _ATS_URL.search(row.get("url") or "")
                if not match:
                    continue
                key = next(k for k, v in match.groupdict().items() if v)
                slug = match.group(key).lower()
                if slug in slugs or slug in _NOT_EMPLOYERS:
                    continue
                name = _company_name_from_result(row, slug)
                if normalize_company_name(name) in names:
                    continue
                _add_board(
                    session,
                    name=name,
                    domain=None,
                    key=key,
                    slug=slug,
                    source="job board search",
                    evidence=f"{row.get('title') or ''} {row.get('url') or ''}",
                    now=now,
                )
                slugs.add(slug)
                names.add(normalize_company_name(name))
                result["added"].append(name)

        # 2. Funding and launch news name the company; find its board.
        news_rows: list[dict[str, Any]] = []
        for query in _rotate(NEWS_QUERIES, n_news, day):
            news_rows += search(query)
        try:
            found = _extract_news_companies(news_rows)
        except Exception as exc:  # noqa: BLE001
            found = []
            result["warnings"].append(f"company radar: reading the news failed: {exc}")
        to_probe: list[tuple[str, str | None]] = []
        for item in found:
            key = normalize_company_name(item["company"])
            if not key or key in names or _recently_checked(cache, key, now):
                continue
            if len(to_probe) < probe_cap:
                to_probe.append((item["company"], item["domain"]))
        for (name, domain), board in zip(to_probe, _probe_many(to_probe)):
            key = normalize_company_name(name)
            cache[key] = {
                "checked_at": now.isoformat(),
                "board": board and f"{board['key']}:{board['slug']}",
            }
            result["checked"] += 1
            if not board or str(board["slug"]).lower() in slugs:
                continue
            _add_board(
                session,
                name=name,
                domain=domain,
                key=board["key"],
                slug=board["slug"],
                source="funding or launch news",
                evidence=f"{board['jobs']} open postings",
                now=now,
            )
            slugs.add(str(board["slug"]).lower())
            names.add(key)
            result["added"].append(name)
    _save_cache(cache)
    if on_progress:
        on_progress(
            f"Company radar: {len(result['added'])} new board(s) from {result['queries']} searches"
            + (f": {', '.join(result['added'][:12])}" if result["added"] else "")
        )
    return result


def _score(job: Job) -> tuple[float | None, list[str]]:
    ev = (job.raw_payload or {}).get("evaluation")
    if not isinstance(ev, dict) or ev.get("error"):
        return None, []
    try:
        return float(ev.get("score")), list(ev.get("hard_stops") or [])
    except (TypeError, ValueError):
        return None, []


def update_company_list(
    *,
    max_probes: int | None = None,
    min_roles_to_pause: int = 6,
    on_progress: Callable[[str], None] | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Promote employers behind strong roles; pause boards whose roles keep failing Qualify."""
    from openrole.agents.scout_rotation import company_has_ats_metadata

    settings = get_settings()
    now = now or datetime.now(UTC)
    probe_cap = settings.radar_max_probes if max_probes is None else max_probes
    cache = _load_cache()
    result: dict[str, Any] = {"promoted": [], "paused": [], "checked": 0}
    with session_scope() as session:
        companies = list(session.scalars(select(Company)))
        by_name: dict[str, list[Company]] = {}
        for company in companies:
            by_name.setdefault(normalize_company_name(company.name), []).append(company)
        stats: dict[str, dict[str, Any]] = {}
        for job in session.scalars(select(Job).where(Job.status != JobStatus.ARCHIVED)):
            score, stops = _score(job)
            if score is None or not job.company_id:
                continue
            s = stats.setdefault(job.company_id, {"n": 0, "low": 0, "strong": 0, "stop": None})
            s["n"] += 1
            if score < 3 or stops:
                s["low"] += 1
                s["stop"] = s["stop"] or (stops[0] if stops else None)
            elif score >= 4:
                s["strong"] += 1

        # Pause: enough scored roles, none strong, nearly all failing.
        for company in companies:
            meta = company.metadata_json or {}
            s = stats.get(company.id)
            if not company_has_ats_metadata(meta) or not s or meta.get("scout_paused_until"):
                continue
            if s["n"] >= min_roles_to_pause and s["strong"] == 0 and s["low"] / s["n"] >= 0.7:
                reason = f"{s['low']} of {s['n']} scored roles below 3 or with a dealbreaker"
                if s["stop"]:
                    reason += f" (e.g. {s['stop'][:120]})"
                company.metadata_json = {
                    **meta,
                    "scout_paused_until": (now + timedelta(days=PAUSE_DAYS)).isoformat(),
                    "scout_paused_reason": reason,
                }
                result["paused"].append(company.name)

        # Promote: an employer with a strong role and no known board gets its board found.
        candidates: list[Company] = []
        for company in companies:
            s = stats.get(company.id)
            if not s or not s["strong"]:
                continue
            key = normalize_company_name(company.name)
            variants = by_name.get(key, [company])
            if any(company_has_ats_metadata(c.metadata_json) for c in variants):
                continue  # "Palantir Technologies" when "Palantir" already has its board
            if _recently_checked(cache, key, now) or len(candidates) >= probe_cap:
                continue
            candidates.append(company)
        boards = _probe_many([(c.name, c.domain) for c in candidates])
        for company, board in zip(candidates, boards):
            key = normalize_company_name(company.name)
            cache[key] = {
                "checked_at": now.isoformat(),
                "board": board and f"{board['key']}:{board['slug']}",
            }
            result["checked"] += 1
            if board:
                _add_board(
                    session,
                    name=company.name,
                    domain=company.domain,
                    key=board["key"],
                    slug=board["slug"],
                    source="strong Qualify role",
                    evidence=f"{board['jobs']} postings",
                    now=now,
                    tier="promoted",
                )
                result["promoted"].append(company.name)
    _save_cache(cache)
    if on_progress and (result["promoted"] or result["paused"]):
        on_progress(
            f"Company list: {len(result['promoted'])} board(s) added for strong employers, "
            f"{len(result['paused'])} paused"
            + (f" ({', '.join(result['paused'][:8])})" if result["paused"] else "")
        )
    return result


def is_paused(company: Company, now: datetime | None = None) -> bool:
    raw = (company.metadata_json or {}).get("scout_paused_until")
    if not raw:
        return False
    try:
        return (now or datetime.now(UTC)) < datetime.fromisoformat(str(raw))
    except ValueError:
        return False
