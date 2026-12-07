"""Re-read the employer's own posting so the shortlist gate can judge it.

The gate (agents/shortlist.py) only clears a role when the employer's original
requirement text is stored (``raw_payload.source_job_description``). Scout
saves it for new postings and re-sightings, but jobs saved earlier never got
it, so strong new-grad roles (Nvidia NCG, Perpay, IXL, Garner) sat on hold as
"Full source requirements need to be checked". This fetches the posting from
its public ATS (Greenhouse, Ashby, Lever, Workday) and stores the original
HTML and locations. It never changes a job's status.
"""

from __future__ import annotations

import html
import re
import threading
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import parse_qs, urlparse

_FETCHABLE_HOSTS = ("greenhouse.io", "lever.co", "ashbyhq.com", "myworkdayjobs.com")


def _candidate_urls(job) -> list[str]:
    raw = job.raw_payload or {}
    urls = [job.apply_url, job.source_url, (raw.get("jd_enriched") or {}).get("url"), (raw.get("ats") or {}).get("apply_url")]
    out: list[str] = []
    for url in urls:
        if isinstance(url, str) and url.startswith("http") and url not in out:
            out.append(url)
    return out


def _greenhouse_from_company_page(url: str, company) -> str | None:
    """www.ixl.com/company/jobs?gh_jid=123 -> boards.greenhouse.io/<token>/jobs/123."""
    gh_jid = (parse_qs(urlparse(url).query).get("gh_jid") or [None])[0]
    token = (company.metadata_json or {}).get("greenhouse_token") if company is not None else None
    if gh_jid and token:
        return f"https://boards.greenhouse.io/{token}/jobs/{gh_jid}"
    return None


def fetch_source_posting(url: str, company=None) -> dict[str, Any] | None:
    """Original posting HTML + locations from a public ATS URL, or None."""
    from openrole.scrapers.ats_apis import _lever_full_html, fetch_from_ats
    from openrole.scrapers.url_detect import JobPlatform, detect_job_url
    from openrole.scrapers.workday import fetch_from_workday

    if not any(h in (urlparse(url).netloc or "").lower() for h in _FETCHABLE_HOSTS):
        url = _greenhouse_from_company_page(url, company) or ""
        if not url:
            return None
    info = detect_job_url(url)
    if info.platform in (JobPlatform.GREENHOUSE, JobPlatform.LEVER, JobPlatform.ASHBY):
        parsed = fetch_from_ats(info)
    elif info.platform == JobPlatform.WORKDAY:
        parsed = fetch_from_workday(info)
    else:
        return None
    raw = parsed.raw_payload or {}
    if info.platform == JobPlatform.LEVER:
        html = _lever_full_html(raw)
    else:
        html = (
            raw.get("content")
            or raw.get("descriptionHtml")
            or (raw.get("jobPostingInfo") or {}).get("jobDescription")
            or parsed.description
            or ""
        )
    posting = raw.get("jobPostingInfo") if isinstance(raw.get("jobPostingInfo"), dict) else {}
    closed = posting.get("canApply") is False  # Workday keeps closed postings readable
    return {"title": parsed.title, "html": str(html), "locations": list(parsed.locations or []), "url": url,
            "closed": closed}


def refresh_job_source(session, job) -> dict[str, Any]:
    """Store the employer's original text on the job (locked write). Status untouched."""
    from openrole.agents.jd_enrich import is_placeholder_jd, title_match
    from openrole.db.repository import job_for_payload_update

    last_error = None
    found = None
    for url in _candidate_urls(job):
        try:
            found = fetch_source_posting(url, job.company)
        except Exception as exc:  # noqa: BLE001 - closed postings 404, boards rename
            last_error = f"{type(exc).__name__}: {str(exc)[:160]}"
            found = None
        if found:
            break
    now = datetime.now(timezone.utc).isoformat()
    job_title = job.title or ""
    job = job_for_payload_update(session, job.id) or job
    raw = dict(job.raw_payload or {})
    text = re.sub(r"<[^>]+>", " ", (found or {}).get("html") or "")
    if not found:
        raw["source_refresh"] = {"status": "unavailable", "error": last_error, "checked_at": now}
        job.raw_payload = raw
        return {"status": "unavailable", "error": last_error}
    if len(text.split()) < 60 or is_placeholder_jd(text):
        raw["source_refresh"] = {"status": "thin", "url": found["url"], "checked_at": now}
        job.raw_payload = raw
        return {"status": "thin"}
    match = title_match(job_title, found["title"] or "")
    if match < 0.6:
        # The URL now points at a different requisition; do not attach its text.
        raw["source_refresh"] = {"status": "title_mismatch", "url": found["url"], "found_title": found["title"],
                                 "match": round(match, 2), "checked_at": now}
        job.raw_payload = raw
        return {"status": "title_mismatch", "found_title": found["title"]}
    raw["source_job_description"] = found["html"]
    raw["source_job_employer_verified"] = True
    if found["locations"]:
        raw["source_job_locations"] = found["locations"]
    raw.pop("jd_missing", None)
    if not found.get("closed"):
        # Read live from the employer's own board: it is still open. Autopilot
        # ranks by last-seen, and these had aged out while still posted.
        scout = dict(raw.get("scout") or {})
        scout["last_seen_at"] = now
        raw["scout"] = scout
    if is_placeholder_jd(job.description):
        # The stored description was a "not available" stub: use the real one,
        # and retire the evaluation that was made on the stub.
        job.description = " ".join(text.split())
        if raw.get("evaluation"):
            raw["evaluation_before_jd"] = raw.pop("evaluation")
    status = "closed" if found.get("closed") else "ok"
    raw["source_refresh"] = {"status": status, "url": found["url"], "checked_at": now}
    job.raw_payload = raw
    return {"status": status}


def _last_seen_at(raw: dict[str, Any]) -> datetime | None:
    refresh = raw.get("source_refresh") or {}
    value = refresh.get("checked_at") if refresh.get("status") == "ok" else (raw.get("scout") or {}).get("last_seen_at")
    try:
        parsed = datetime.fromisoformat(str(value)) if value else None
    except ValueError:
        return None
    if parsed is not None and parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def refresh_open_jobs(*, limit: int = 40, min_relevance: int = 55, stale_days: int = 10,
                      max_workers: int = 8) -> dict[str, int]:
    """Re-read the best open jobs from their employer boards (runs after Scout).

    Picks DISCOVERED / REVIEWING jobs at or above ``min_relevance`` that have a
    public ATS link and either lack the employer's requirement text or were last
    seen more than ``stale_days`` ago. Keeps live roles inside Autopilot's
    freshness window and gives the shortlist gate the original requirements.
    """
    from collections import Counter
    from datetime import timedelta

    from sqlalchemy import select

    from openrole.agents.shortlist import JOB_BOARD_PLATFORMS, has_verified_employer_text
    from openrole.db.models import Job, JobStatus
    from openrole.db.session import session_scope
    from openrole.util.parallel import parallel_map

    cutoff = datetime.now(timezone.utc) - timedelta(days=stale_days)
    picked: list[tuple[int, str]] = []
    with session_scope() as session:
        for job in session.scalars(select(Job).where(Job.status.in_((JobStatus.DISCOVERED, JobStatus.REVIEWING)))):
            raw = job.raw_payload or {}
            relevance = int(((raw.get("scout") or {}).get("relevance_score")) or 0)
            if relevance < min_relevance:
                continue
            urls = _candidate_urls(job)
            if not any(any(h in u for h in _FETCHABLE_HOSTS) or "gh_jid=" in u for u in urls):
                continue
            seen = _last_seen_at(raw)
            verified = has_verified_employer_text(raw) or (
                job.source_platform not in JOB_BOARD_PLATFORMS and raw.get("source_job_description")
            )
            if verified and seen is not None and seen >= cutoff:
                continue
            picked.append((relevance, job.id))
    picked.sort(reverse=True)

    def one(job_id: str) -> str:
        with session_scope() as session:
            job = session.get(Job, job_id)
            status = refresh_job_source(session, job)["status"] if job else "gone"
            session.commit()
            return status

    statuses = parallel_map(one, [jid for _, jid in picked[:limit]], max_workers=max_workers,
                            on_error=lambda _j, _e: "error", thread_name_prefix="source-refresh")
    return dict(Counter(statuses))


# ------------------------------------------------------------------ board copies

_SEARCH_HOSTS = "site:myworkdayjobs.com OR site:greenhouse.io OR site:lever.co OR site:ashbyhq.com"
_TITLE_NOISE = re.compile(r"\((?:general hire|remote|hybrid)[^)]*\)|\(#?[a-z]*-?\d[\w-]*\)|"
                         r"\s+[-\u2013]\s+20\d\d start\b|\bjob id[: ]*\S+", re.I)


def _tenant(url: str) -> str:
    """The employer part of an ATS URL: 'tiktok' from tiktok.wd1.myworkdayjobs.com, 'perplexity' from jobs.ashbyhq.com/perplexity."""
    parsed = urlparse(url)
    host = (parsed.netloc or "").lower()
    if "myworkdayjobs.com" in host:
        return host.split(".", 1)[0]
    parts = [p for p in (parsed.path or "").split("/") if p]
    return parts[0].lower() if parts else ""


def _same_employer(company: str, url: str, html: str) -> bool:
    from openrole.agents.employment_verify import _aliases

    names = [a for a in _aliases(company) if len(a) >= 3]
    tenant = re.sub(r"[^a-z0-9]", "", _tenant(url))
    squashed = [re.sub(r"[^a-z0-9]", "", n) for n in names]
    if tenant and any(s and (s in tenant or tenant in s) for s in squashed):
        return True
    head = re.sub(r"<[^>]+>", " ", html or "")[:3000].lower()
    return any(re.search(rf"\b{re.escape(n)}\b", head) for n in names)


_BOARD_URL = (
    ("greenhouse_token", re.compile(r"(?:job-boards|boards)(?:\.eu)?\.greenhouse\.io/([a-z0-9_-]+)", re.I)),
    ("lever_slug", re.compile(r"jobs\.lever\.co/([a-z0-9_.-]+)", re.I)),
    ("ashby_org", re.compile(r"jobs\.ashbyhq\.com/([a-z0-9_.%-]+)", re.I)),
)
_GENERIC_SUFFIX = ("", "inc", "hq", "ai", "labs", "careers", "jobs", "io", "app", "co")


def _employer_keys(company) -> set[str]:
    from openrole.agents.employment_verify import _aliases

    keys = {re.sub(r"[^a-z0-9]", "", a) for a in _aliases(company.name or "")}
    domain = (company.domain or "").lower().removeprefix("www.")
    if domain:
        keys.add(re.sub(r"[^a-z0-9]", "", domain.split(".")[0]))
    return {k for k in keys if len(k) >= 3}


def boards_in_results(rows: list[dict[str, Any]], company) -> list[dict[str, str]]:
    """Greenhouse/Lever/Ashby boards in search results whose slug is this employer's.

    The slug must equal the brand or domain stem, optionally plus a generic
    suffix ("lyrahealth" for lyrahealth.com, "perplexityai"); "lyratechgroup"
    is a different company and is not accepted for "Lyra".
    """
    keys = _employer_keys(company)
    out: list[dict[str, str]] = []
    for row in rows:
        url = str(row.get("url") or "")
        for key, pattern in _BOARD_URL:
            m = pattern.search(url)
            if not m:
                continue
            slug = m.group(1).lower()
            squashed = re.sub(r"[^a-z0-9]", "", slug)
            if any(squashed == k + suffix for k in keys for suffix in _GENERIC_SUFFIX):
                board = {"key": key, "slug": slug}
                if board not in out:
                    out.append(board)
    return out


_AGGREGATOR_HOSTS = (
    "linkedin.", "indeed.", "glassdoor.", "ziprecruiter.", "joinhandshake.", "simplify.jobs", "jobright.",
    "dice.com", "wellfound.", "builtin", "gradconnection.", "newgrad.ai", "purpose.jobs", "welcometothejungle.",
    "ventureloop.", "monster.", "careerbuilder.", "lensa.", "talent.com", "jooble.", "adzuna.", "otta.",
    "levels.fyi", "getro", "workatastartup", "ycombinator.", "jobs.coatue", "jobs.venrock", "themuse.",
    "tealhq.", "hiring.cafe", "remoterocketship.", "jobgether.", "careerjet.", "trueup.", "speedyapply.",
    "devsunite.", "github.com", "reddit.com", "intern-list.", "newgrad-jobs.",
)
_TENANT_IN_PATH = ("jobs.smartrecruiters.com", "careers.smartrecruiters.com", "apply.workable.com",
                   "jobs.jobvite.com")
_CLOSED_RE = re.compile(r"no longer (?:accepting|available|open)|position (?:has been )?filled|"
                        r"this job (?:has )?(?:expired|closed)|job is closed", re.I)


def employer_page(url: str, company) -> bool:
    """The employer's own careers site, or a public ATS whose tenant is this employer."""
    parsed = urlparse(url)
    host = (parsed.netloc or "").lower().removeprefix("www.")
    if not host or host.endswith(".edu") or any(a in host for a in _AGGREGATOR_HOSTS):
        return False
    keys = _employer_keys(company)

    def is_tenant(name: str) -> bool:
        squashed = re.sub(r"[^a-z0-9]", "", name.lower().removeprefix("careers-"))
        return any(squashed == k + suffix for k in keys for suffix in _GENERIC_SUFFIX)

    if any(h in host for h in _TENANT_IN_PATH):
        parts = [x for x in (parsed.path or "").split("/") if x]
        return bool(parts) and is_tenant(parts[0])
    if host.endswith(".icims.com") or host.endswith(".myworkdayjobs.com"):
        return is_tenant(host.split(".", 1)[0])
    labels = [re.sub(r"[^a-z0-9]", "", x) for x in host.split(".")[:-1]]
    return any(k in label for label in labels for k in keys if len(k) >= 4)


_TITLE_FILLER = {"2025", "2026", "2027", "2028", "start", "st", "bs", "ms", "phd", "us", "usa"}
_LEVEL_WORDS = {"senior", "sr", "staff", "principal", "lead", "manager", "director", "intern", "internship",
                "ii", "iii", "iv", "head"}


_RESULT_NOISE = {"job", "jobs", "application", "for", "at", "careers", "career", "we", "are", "apply", "now",
                 "hiring", "in", "details", "position", "opening", "id", "req", "life", "join", "us", "remote",
                 "hybrid", "onsite", "full", "time", "team"}


def _place_words() -> set[str]:
    from openrole.agents.fit_model import fit_config

    cfg = fit_config().get("location") or {}
    return {w for marker in (*cfg.get("us_markers", ()), *cfg.get("foreign_markers", ()))
            for w in re.findall(r"[a-z]+", str(marker).lower())}


def same_role_title(job_title: str, other: str, company: str | None = None) -> bool:
    """The same role: nearly all its title words appear, no level word was added
    ("Senior", "Intern"), and at most a quarter extra words name something else.

    Jaccard similarity scored "ML Engineer Graduate (TikTok Trust and Safety)"
    against "... - 2027 Start" at 0.78, so close copies were missed; extra
    years, "start", places and the site's own words don't change the role. An
    added "Senior" does, and so does "(Embedded Systems)" on a generic
    "Software Development Engineer, Early Career".
    """
    from openrole.agents.jd_enrich import _title_tokens

    mine = _title_tokens(job_title)
    want = mine - _TITLE_FILLER
    have = _title_tokens(other)
    if not want or not have:
        return False
    if (have & _LEVEL_WORDS) - mine:
        return False
    if len(want & have) / len(want) < 0.85:
        return False
    brand = set(re.findall(r"[a-z0-9]+", (company or "").lower()))
    extra = {w for w in have - mine - _TITLE_FILLER - _RESULT_NOISE - brand - _place_words() if not w.isdigit()}
    return len(extra) <= max(1, len(want) // 4)


def _usable_text(page: dict[str, Any] | None) -> str | None:
    from openrole.agents.jd_enrich import is_placeholder_jd

    text = " ".join(str((page or {}).get("raw_content") or "").split())
    if len(text.split()) < 150 or is_placeholder_jd(text) or _CLOSED_RE.search(text[:4000]):
        return None
    return text


_SOURCES_LOCK = threading.Lock()
_BOARD_HOSTS = "site:jobs.lever.co OR site:greenhouse.io OR site:ashbyhq.com"


def employer_sources(company, *, search) -> dict[str, Any]:
    """The company's public ATS board (looked up once) and the careers host a past match came from."""
    with _SOURCES_LOCK:
        meta = dict(company.metadata_json or {})
        board = next(({"key": k, "slug": str(meta[k])} for k in ("greenhouse_token", "lever_slug", "ashby_org")
                      if meta.get(k)), None)
        if not board and not meta.get("board_probed_at"):
            rows = search(f'"{company.name}" careers jobs {_BOARD_HOSTS}', max_results=8, include_answer=False) or []
            boards = boards_in_results(rows, company)
            meta["board_probed_at"] = datetime.now(timezone.utc).isoformat()
            if boards:
                board = boards[0]
                meta[board["key"]] = board["slug"]
            company.metadata_json = meta
        return {"board": board, "host": meta.get("careers_host")}


def _remember_host(company, url: str) -> None:
    host = urlparse(url).netloc.lower().removeprefix("www.")
    if not host or any(h in host for h in _FETCHABLE_HOSTS):
        return
    with _SOURCES_LOCK:
        meta = dict(company.metadata_json or {})
        if meta.get("careers_host") != host:
            meta["careers_host"] = host
            company.metadata_json = meta


_PAGE_LOCATION = re.compile(r"\blocations?\s*:\s*([A-Za-z .,'/-]{2,60}?)\s+(?=employment|job|team|"
                            r"department|responsibilities|about|category|type|#)", re.I)


def _foreign_only(locations: list[str]) -> bool:
    """Every location is outside the US (Sydney, London), by the fit model's place lists."""
    from openrole.agents.fit_model import fit_config

    cfg = fit_config().get("location") or {}

    def hits(text: str, markers) -> bool:
        return any(re.search(rf"\b{re.escape(str(m).lower())}\b", text.lower()) for m in markers)

    places = [str(x) for x in locations or [] if str(x).strip()]
    return bool(places) and all(hits(x, cfg.get("foreign_markers", ())) and not hits(x, cfg.get("us_markers", ()))
                                for x in places)


def _read_posting(url: str, company, title: str, *, extract, shown: str | None = None,
                  wanted: list[str] | None = None) -> dict[str, Any] | str | None:
    """Read one candidate page: ATS pages through their JSON, other pages through extraction.

    Returns the posting, None when it is closed or empty, or "elsewhere" when it
    is the same title in a non-US office (TikTok lists one requisition per city)
    and the saved role is not itself abroad.
    """
    abroad_ok = _foreign_only(list(wanted or []))
    if any(h in url for h in _FETCHABLE_HOSTS):
        try:
            found = fetch_source_posting(url, company)
        except Exception:  # noqa: BLE001 - closed postings 404
            return None
        if not found or found.get("closed") or not same_role_title(title, found.get("title") or "", company.name):
            return None
        text = re.sub(r"<[^>]+>", " ", html.unescape(found.get("html") or ""))
        if len(text.split()) < 60 or not _same_employer(company.name, url, found.get("html") or ""):
            return None
        if not abroad_ok and _foreign_only(found.get("locations") or []):
            return "elsewhere"
        return found
    text = _usable_text(extract(url))
    if not text:
        return None
    m = _PAGE_LOCATION.search(text[:800])
    locations = [m.group(1).strip(" ,")] if m else []
    if not abroad_ok and _foreign_only(locations):
        return "elsewhere"
    return {"title": shown or title, "html": text, "locations": locations, "url": url, "closed": False}


def find_employer_posting(job, *, search=None, extract=None,
                          trace: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """The same role on the employer's own board or careers site, found by search.

    Handshake sits behind a Cloudflare check and LinkedIn copies carry no
    employer link, so 117 Handshake roles had only a placeholder and 64 LinkedIn
    copies could not be verified. Order:

    1. the company's public Greenhouse/Lever/Ashby board, listed through its API
       (found once per company by a search restricted to those hosts);
    2. the careers site an earlier match came from (lifeattiktok.com): a site search;
    3. a title search across public ATS hosts (Workday, Greenhouse, Lever, Ashby);
    4. an open search for the company and title, kept only on the employer's own
       site or ATS tenant; a match there teaches step 2 for the next role.

    A posting counts only when the title is the same role
    (:func:`same_role_title`), the board or host is the employer's, and the
    page reads as open with real text.
    """
    from openrole.agents.jd_enrich import find_on_board

    if search is None:
        from openrole.tools.web_search import search_web as search
    if extract is None:
        from openrole.tools.web_search import extract_url as extract
    company = job.company
    title = " ".join(_TITLE_NOISE.sub(" ", job.title or "").split())
    if company is None or not company.name or not title:
        return None
    sources = employer_sources(company, search=search)
    if trace is not None:
        trace["sources"] = _sources_key(company)
    if sources["board"]:
        hit = find_on_board(sources["board"], title, locations=list(job.locations or []), min_match=0.5)
        if hit and hit.get("url") and same_role_title(title, hit.get("title") or "", company.name):
            return {"title": hit["title"], "html": hit["description"], "locations": hit.get("locations") or [],
                    "url": hit["url"], "closed": False, "via": "board", "board": sources["board"]}

    def ruled_out(found: dict[str, Any]) -> bool:
        from openrole.agents.shortlist import assess_shortlist

        raw = {"source_job_description": found.get("html") or "", "source_job_employer_verified": True,
               "source_job_locations": found.get("locations") or []}
        return assess_shortlist(title=job.title, description=getattr(job, "description", None), locations=job.locations,
                                raw=raw).status == "ineligible"

    def first_match(rows: list[dict[str, Any]], *, own_site: bool) -> dict[str, Any] | None:
        """The first open same-title posting; with several requisitions of one title
        (TikTok: one per city, PhD and MS tracks), the first that doesn't rule him out."""
        fallback = None
        reads = 0
        for row in rows:
            url = str(row.get("url") or "").split("#")[0]
            if not url or not same_role_title(title, str(row.get("title") or ""), company.name):
                continue
            if own_site and not employer_page(url, company):
                continue
            if not own_site and not any(h in url for h in _FETCHABLE_HOSTS):
                continue
            if reads >= 3:
                break
            reads += 1
            found = _read_posting(url, company, title, extract=extract, shown=str(row.get("title") or "") or None,
                                  wanted=list(job.locations or []))
            if found == "elsewhere" or not found:
                continue  # another country, closed or empty: try the next requisition
            if not ruled_out(found):
                return found
            fallback = fallback or found
        return fallback

    if sources["host"]:
        rows = search(f'"{title}" site:{sources["host"]}', max_results=6, include_answer=False) or []
        found = first_match(rows, own_site=True)
        if found:
            return {**found, "via": "employer_site"}
    rows = search(f'"{company.name}" "{title}" {_SEARCH_HOSTS}', max_results=8, include_answer=False) or []
    found = first_match(rows, own_site=False)
    if found:
        return {**found, "via": "ats_search"}
    rows = search(f'"{company.name}" "{title}" careers', max_results=8, include_answer=False) or []
    found = first_match(rows, own_site=True)
    if found:
        _remember_host(company, found["url"])  # later roles here search this site first
        return {**found, "via": "employer_site"}
    return None


def store_employer_posting(job, raw: dict[str, Any], found: dict[str, Any], *, now: str) -> None:
    """Same fields as a successful :func:`refresh_job_source`, for a posting found by search."""
    from openrole.agents.jd_enrich import is_placeholder_jd

    text = " ".join(re.sub(r"<[^>]+>", " ", html.unescape(found.get("html") or "")).split())
    raw["source_job_description"] = found["html"]
    raw["source_job_employer_verified"] = True
    if found.get("locations"):
        raw["source_job_locations"] = found["locations"]
    raw.pop("jd_missing", None)
    raw["ats"] = {**(raw.get("ats") or {}), "apply_url": found["url"], "found_by": found.get("via") or "employer_search"}
    if not job.apply_url:
        job.apply_url = found["url"]
    scout = dict(raw.get("scout") or {})
    scout["last_seen_at"] = now
    raw["scout"] = scout
    if is_placeholder_jd(job.description):
        job.description = text
        if raw.get("evaluation"):
            raw["evaluation_before_jd"] = raw.pop("evaluation")
    raw["source_refresh"] = {"status": "ok", "url": found["url"], "checked_at": now,
                             "via": found.get("via") or "employer_search"}


RETRY_DAYS = 14


def _sources_key(company) -> str:
    meta = (company.metadata_json or {}) if company is not None else {}
    board = next((f"{k}:{meta[k]}" for k in ("greenhouse_token", "lever_slug", "ashby_org") if meta.get(k)), "")
    return f"{board}|{meta.get('careers_host') or ''}"


def _due_for_search(job, raw: dict[str, Any], now: datetime) -> bool:
    """Never tried, or tried before this company's board/careers site was known, or 14+ days ago."""
    tried = raw.get("employer_search") or {}
    if not tried:
        return True
    if tried.get("url"):
        return False
    if tried.get("sources") is not None and tried["sources"] != _sources_key(job.company):
        return True
    try:
        at = datetime.fromisoformat(str(tried.get("at")))
    except ValueError:
        return True
    return now - (at if at.tzinfo else at.replace(tzinfo=timezone.utc)) > timedelta(days=RETRY_DAYS)


def recover_board_copies(*, limit: int = 30, min_relevance: int = 40, search=None, extract=None,
                         max_workers: int = 4) -> dict[str, int]:
    """Find employer postings for open roles saved from job boards without employer text.

    A found posting is stored like a successful Scout re-read (employer-verified
    text, apply link, last seen) and the fit score is recomputed on the real
    text; nothing changes status. A role that was not found is tried again once
    its company's board or careers site becomes known (often from another role
    at the same company in the same run), or after 14 days.
    """
    from collections import Counter

    from sqlalchemy import select

    from openrole.agents.jd_enrich import _rescore, is_placeholder_jd
    from openrole.agents.shortlist import has_verified_employer_text
    from openrole.db.models import Job, JobStatus
    from openrole.db.repository import job_for_payload_update
    from openrole.db.session import session_scope
    from openrole.util.parallel import parallel_map

    def pick() -> list[list[str]]:
        """Due roles grouped by company, best company first; within one, best role first."""
        now = datetime.now(timezone.utc)
        by_company: dict[str, list[tuple[int, str]]] = {}
        with session_scope() as session:
            for job in session.scalars(select(Job).where(Job.status.in_((JobStatus.DISCOVERED, JobStatus.REVIEWING)))):
                raw = job.raw_payload or {}
                if has_verified_employer_text(raw) or not _due_for_search(job, raw, now):
                    continue
                if any(any(h in u for h in _FETCHABLE_HOSTS) for u in _candidate_urls(job)):
                    continue  # refresh_open_jobs reads these directly
                relevance = int(((raw.get("scout") or {}).get("relevance_score")) or 0)
                if relevance < min_relevance and not is_placeholder_jd(job.description):
                    continue
                by_company.setdefault(job.company_id or job.id, []).append((relevance, job.id))
        groups = [sorted(rows, reverse=True) for rows in by_company.values()]
        groups.sort(key=lambda rows: -rows[0][0])
        return [[job_id for _, job_id in rows] for rows in groups]

    def one(job_id: str) -> str:
        with session_scope() as session:
            job = session.get(Job, job_id)
            if job is None:
                return "gone"
            _ = job.company
            trace: dict[str, Any] = {}
            try:
                found = find_employer_posting(job, search=search, extract=extract, trace=trace)
            except Exception:  # noqa: BLE001 - search outage: retry next run
                session.rollback()
                return "error"
            now = datetime.now(timezone.utc).isoformat()
            job = job_for_payload_update(session, job_id) or job
            raw = dict(job.raw_payload or {})
            raw["employer_search"] = {"at": now, "url": (found or {}).get("url"), "sources": trace.get("sources")}
            if found:
                store_employer_posting(job, raw, found, now=now)
                _rescore(job, raw)
            job.raw_payload = raw
            session.commit()
            return "verified" if found else "not_found"

    budget = [limit]
    lock = threading.Lock()

    def run_company(job_ids: list[str]) -> list[str]:
        out: list[str] = []
        for job_id in job_ids:  # one at a time, so each sees what the last one learned
            with lock:
                if budget[0] <= 0:
                    break
                budget[0] -= 1
            out.append(one(job_id))
        return out

    statuses: list[str] = []
    for _pass in range(2):  # the second pass retries roles tried before their company's site was learned
        groups = pick()
        if not groups or budget[0] <= 0:
            break
        for result in parallel_map(run_company, groups, max_workers=max_workers,
                                   on_error=lambda _g, _e: ["error"], thread_name_prefix="employer-search"):
            statuses += result
    return dict(Counter(statuses))
