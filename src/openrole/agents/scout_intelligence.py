"""Scout memory: deleted-job tombstones, canonical posting keys, duplicate clusters.

Persisted to ``data/scout_intelligence.json`` and exported to Obsidian
``06-Scout/Scout Intelligence.md`` so future scout runs skip roles you removed
or already have under another URL (aggregators vs canonical ATS).
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from openrole.agents.scout_merge import normalize_job_url, title_company_key
from openrole.scrapers.url_detect import JobPlatform, detect_job_url

_REPO_ROOT = Path(__file__).resolve().parents[3]
_INTEL_PATH = _REPO_ROOT / "data" / "scout_intelligence.json"

# Third-party job boards that mirror the same employer posting (Tavily noise).
_AGGREGATOR_HOST_FRAGMENTS = (
    "bebee.com",
    "purpose.jobs",
    "talent.com",
    "jobgether.com",
    "jooble.org",
    "ziprecruiter.com",
    "glassdoor.com/job-listing",
    "simplyhired.com",
    "monster.com",
    "careerbuilder.com",
    "dice.com/job-detail",
    "builtin.com/job/",
    "levels.fyi/jobs",
    "wellfound.com/jobs",
    "startup.jobs",
    "remotive.com",
    "remoteok.com",
    "weworkremotely.com",
    "jobs.gem.com",
    "vaia.com",
    "bluewing.vc",
    "themuse.com",
    "lensa.com",
    "tealhq.com",
)

_TITLE_NOISE_RE = re.compile(
    r"\s*[|\-–—]\s*(?:"
    r"remote|hybrid|onsite|on-site|full[\s-]?time|part[\s-]?time|"
    r"contract|intern|internship|new|urgent|"
    r"(?:united states|usa|us|new york|san francisco|seattle|austin|boston|"
    r"pittsburgh|nyc|sf|bay area|california|texas|washington)"
    r").*$",
    re.I,
)


@dataclass
class ScoutSkipIndex:
    urls: set[str]
    canonical_keys: set[str]
    title_company_keys: set[str]
    deleted_count: int


def intelligence_path() -> Path:
    return _INTEL_PATH


def normalize_title_for_dedup(title: str) -> str:
    """Collapse minor title variants for same-role dedupe."""
    raw = (title or "").strip().lower()
    if not raw:
        return ""
    raw = _TITLE_NOISE_RE.sub("", raw)
    raw = re.sub(r"\s+", " ", raw)
    raw = re.sub(r"[^\w\s/+]", "", raw)
    return raw.strip()


def title_company_dedupe_key(title: str, company: str) -> str:
    nt = normalize_title_for_dedup(title)
    nc = (company or "").strip().lower()
    if not nt or not nc:
        return title_company_key(title, company)
    return f"{nc}::{nt}"


def canonical_job_key(
    url: str | None,
    *,
    title: str | None = None,
    company: str | None = None,
) -> str | None:
    """Stable key for the same employer posting across mirror URLs."""
    raw = (url or "").strip()
    if raw:
        greenhouse_id = parse_qs(urlparse(raw).query).get("gh_jid", [""])[0]
        if greenhouse_id.isdecimal():
            return f"gh-job:{greenhouse_id}"
        try:
            info = detect_job_url(raw)
        except Exception:
            info = None
        if info is not None:
            if info.platform == JobPlatform.GREENHOUSE and info.board_token and info.job_id:
                return f"gh:{info.board_token.lower()}:{info.job_id}"
            if info.platform == JobPlatform.LEVER and info.company_slug and info.job_id:
                return f"lever:{info.company_slug.lower()}:{info.job_id.lower()}"
            if info.platform == JobPlatform.ASHBY and info.company_slug and info.job_id:
                return f"ashby:{info.company_slug.lower()}:{info.job_id.lower()}"
            if info.platform == JobPlatform.WORKDAY and "/job/" in raw.lower():
                parsed = urlparse(raw)
                path = parsed.path.rstrip("/").lower()
                return f"workday:{parsed.netloc.lower()}{path}"
            if info.platform == JobPlatform.LINKEDIN and info.job_id:
                return f"linkedin:{info.job_id}"
            if info.platform == JobPlatform.INDEED and info.job_id:
                return f"indeed:{info.job_id.lower()}"
            if info.platform == JobPlatform.HANDSHAKE and info.job_id:
                return f"handshake:{info.job_id}"

    nt = normalize_title_for_dedup(title or "")
    nc = (company or "").strip().lower()
    if nt and nc:
        return f"role:{nc}::{nt}"
    return None


def posting_keys(*urls: str | None) -> set[str]:
    """Return URL and board IDs that identify a posting across sources."""
    keys: set[str] = set()
    for url in urls:
        if not url or not url.strip():
            continue
        keys.add(f"url:{normalize_job_url(url)}")
        canonical = canonical_job_key(url)
        if canonical:
            keys.add(f"canon:{canonical}")
            if canonical.startswith("gh:"):
                keys.add(f"canon:gh-job:{canonical.rsplit(':', 1)[1]}")
    return keys


def is_job_aggregator_url(url: str | None) -> bool:
    if not url:
        return False
    host = urlparse(url.strip()).netloc.lower()
    if host.startswith("www."):
        host = host[4:]
    return any(frag in host or frag in url.lower() for frag in _AGGREGATOR_HOST_FRAGMENTS)


def prefer_canonical_job_url(urls: list[str]) -> str | None:
    """Pick the best URL from a list — ATS beats aggregator."""
    cleaned = [u.strip() for u in urls if u and u.strip()]
    if not cleaned:
        return None

    def rank(u: str) -> tuple[int, str]:
        if is_job_aggregator_url(u):
            return (2, u)
        try:
            plat = detect_job_url(u).platform
        except Exception:
            plat = JobPlatform.UNKNOWN
        if plat in (
            JobPlatform.GREENHOUSE,
            JobPlatform.LEVER,
            JobPlatform.ASHBY,
            JobPlatform.WORKDAY,
        ):
            return (0, u)
        return (1, u)

    return min(cleaned, key=rank)


def _empty_store() -> dict[str, Any]:
    return {
        "version": 1,
        "updated_at": None,
        "deleted_jobs": [],
        "duplicate_clusters": [],
    }


def load_scout_intelligence(*, create: bool = True) -> dict[str, Any]:
    path = intelligence_path()
    if not path.is_file():
        if create:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(_empty_store(), indent=2), encoding="utf-8")
        return _empty_store()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return _empty_store()
    if not isinstance(data, dict):
        return _empty_store()
    data.setdefault("deleted_jobs", [])
    data.setdefault("duplicate_clusters", [])
    return data


def save_scout_intelligence(data: dict[str, Any]) -> None:
    path = intelligence_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    data = dict(data)
    data["updated_at"] = datetime.now(timezone.utc).isoformat()
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")


def record_deleted_job(
    *,
    job_id: str,
    title: str | None,
    company: str | None,
    source_url: str | None,
    apply_url: str | None = None,
    reason: str = "user_deleted",
) -> dict[str, Any]:
    """Tombstone a removed job so scout will not re-ingest it."""
    store = load_scout_intelligence()
    deleted: list[dict[str, Any]] = list(store.get("deleted_jobs") or [])
    now = datetime.now(timezone.utc).isoformat()

    urls: set[str] = set()
    for url in (source_url, apply_url):
        if not url:
            continue
        raw = url.strip()
        if raw:
            urls.add(raw)
            norm = normalize_job_url(raw)
            if norm:
                urls.add(norm)

    canon = canonical_job_key(source_url or apply_url, title=title, company=company)
    tc = title_company_dedupe_key(title or "", company or "")

    entry = {
        "job_id": job_id,
        "title": (title or "").strip(),
        "company": (company or "").strip(),
        "source_url": (source_url or "").strip() or None,
        "apply_url": (apply_url or "").strip() or None,
        "urls": sorted(urls),
        "canonical_key": canon,
        "title_company_key": tc if tc != "::" else None,
        "reason": reason,
        "deleted_at": now,
    }

    deleted = [d for d in deleted if str(d.get("job_id")) != job_id]
    deleted.insert(0, entry)
    store["deleted_jobs"] = deleted[:500]
    save_scout_intelligence(store)
    return entry


def record_duplicate_cluster(
    *,
    company: str,
    title: str,
    kept_url: str,
    dropped_urls: list[str],
    note: str | None = None,
    block_title: bool = True,
) -> None:
    """Remember a duplicate merge for Obsidian + future scout hints.

    ``block_title=False`` records only the URLs, so a later, different posting
    with the same title at the same company is still considered.
    """
    if not kept_url or not dropped_urls:
        return
    store = load_scout_intelligence()
    clusters: list[dict[str, Any]] = list(store.get("duplicate_clusters") or [])
    canon = canonical_job_key(kept_url, title=title, company=company)
    tc = title_company_dedupe_key(title, company)
    entry = {
        "company": company.strip(),
        "title": title.strip(),
        "canonical_key": canon,
        "title_company_key": tc if tc != "::" and block_title else None,
        "kept_url": kept_url.strip(),
        "dropped_urls": [u.strip() for u in dropped_urls if u and u.strip()],
        "note": note,
        "recorded_at": datetime.now(timezone.utc).isoformat(),
    }
    clusters.insert(0, entry)
    store["duplicate_clusters"] = clusters[:300]
    save_scout_intelligence(store)


def build_skip_index_from_intelligence(store: dict[str, Any] | None = None) -> ScoutSkipIndex:
    if store is None:
        store = load_scout_intelligence()
    urls: set[str] = set()
    canonical_keys: set[str] = set()
    title_company_keys: set[str] = set()

    for row in store.get("deleted_jobs") or []:
        if not isinstance(row, dict):
            continue
        for url in row.get("urls") or []:
            if url:
                urls.add(str(url))
        for field in ("source_url", "apply_url"):
            val = row.get(field)
            if val:
                urls.add(str(val).strip())
                norm = normalize_job_url(str(val))
                if norm:
                    urls.add(norm)
        ck = row.get("canonical_key")
        if ck:
            canonical_keys.add(str(ck))
        tck = row.get("title_company_key")
        if tck:
            title_company_keys.add(str(tck))

    for row in store.get("duplicate_clusters") or []:
        if not isinstance(row, dict):
            continue
        ck = row.get("canonical_key")
        if ck:
            canonical_keys.add(str(ck))
        tck = row.get("title_company_key")
        if tck:
            title_company_keys.add(str(tck))
        for url in [row.get("kept_url"), *(row.get("dropped_urls") or [])]:
            if url:
                urls.add(str(url).strip())
                norm = normalize_job_url(str(url))
                if norm:
                    urls.add(norm)

    return ScoutSkipIndex(
        urls=urls,
        canonical_keys=canonical_keys,
        title_company_keys=title_company_keys,
        deleted_count=len(store.get("deleted_jobs") or []),
    )


def should_skip_scout_candidate(
    *,
    url: str | None,
    title: str | None,
    company: str | None,
    skip_index: ScoutSkipIndex,
) -> str | None:
    """Return skip reason if this candidate should not be ingested."""
    raw = (url or "").strip()
    if raw:
        if raw in skip_index.urls:
            return "deleted_or_known_url"
        norm = normalize_job_url(raw)
        if norm and norm in skip_index.urls:
            return "deleted_or_known_url"

    keys = {key.removeprefix("canon:") for key in posting_keys(raw) if key.startswith("canon:")}
    if not keys:
        fallback = canonical_job_key(raw or None, title=title, company=company)
        if fallback:
            keys.add(fallback)
    if not keys.isdisjoint(skip_index.canonical_keys):
        return "duplicate_canonical_posting"

    tck = title_company_dedupe_key(title or "", company or "")
    if tck != "::" and tck in skip_index.title_company_keys:
        return "duplicate_title_company"

    return None


def tavily_aggregator_exclusions() -> str:
    """Search operators to deprioritize third-party job mirrors."""
    hosts = (
        "bebee.com",
        "purpose.jobs",
        "talent.com",
        "jooble.org",
        "ziprecruiter.com",
        "simplyhired.com",
        "glassdoor.com",
        "monster.com",
        "careerbuilder.com",
        "linkedin.com/jobs",
        "indeed.com",
        "vaia.com",
        "bluewing.vc",
        "themuse.com",
        "lensa.com",
        "tealhq.com",
    )
    return " ".join(f"-site:{h}" for h in hosts)
