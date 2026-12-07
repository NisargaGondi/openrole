"""Resolve company/ATS apply URLs when the posting started on LinkedIn/Handshake/Indeed.

JobSpy often stores ``job_url_direct`` in the row payload while OpenRole kept
``apply_url`` as the board URL — Greenhouse fill then fails. This module prefers
ATS apply links (Greenhouse / Lever / Ashby / Google Careers) when available,
and can follow "Apply externally" live when JobSpy left ``job_url_direct`` null.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any
from urllib.parse import urlparse

from openrole.scrapers.url_detect import JobPlatform, detect_job_url
from openrole.schemas.job import ParsedJob

_ATS_HOST_MARKERS = (
    "greenhouse.io",
    "boards.greenhouse.io",
    "boards.eu.greenhouse.io",
    "lever.co",
    "jobs.lever.co",
    "ashbyhq.com",
    "jobs.ashbyhq.com",
    "myworkdayjobs.com",
    "workday.com",
    "workable.com",
    "smartrecruiters.com",
    "icims.com",
    "bamboohr.com",
    "jobvite.com",
    "teamtailor.com",
    "recruitee.com",
    "careers.google.com",
)

_BOARD_HOST_MARKERS = (
    "linkedin.com",
    "indeed.com",
    "joinhandshake.com",
)

# Path markers on otherwise-generic hosts (Google Careers apply).
_ATS_PATH_MARKERS = (
    "/about/careers/applications",
    "/careers/applications/apply",
)


@dataclass(frozen=True)
class ApplyUrlResolution:
    apply_url: str
    source: str  # user_manual | job_url_direct | existing_ats | live_board_follow | source_url | unknown
    platform: str | None  # greenhouse | lever | ashby | workday | google_careers | linkedin | ...
    confidence: str  # confirmed | inferred | fallback
    board_url: str | None = None

    def to_ats_meta(self) -> dict[str, Any]:
        return {
            "vendor": self.platform,
            "apply_url": self.apply_url,
            "board_url": self.board_url,
            "resolution_source": self.source,
            "confidence": self.confidence,
        }


def is_ats_url(url: str | None) -> bool:
    if not url:
        return False
    parsed = urlparse(url.strip())
    host = (parsed.netloc or "").lower()
    path = (parsed.path or "").lower()
    if any(m in host for m in _ATS_HOST_MARKERS):
        return True
    if "google.com" in host and any(m in path or m in url.lower() for m in _ATS_PATH_MARKERS):
        return True
    return False


def is_job_board_url(url: str | None) -> bool:
    if not url:
        return False
    host = (urlparse(url.strip()).netloc or "").lower()
    return any(m in host for m in _BOARD_HOST_MARKERS)


def extract_manual_apply_url(raw: dict[str, Any] | None) -> str | None:
    """User-pasted direct ATS apply URL (Apply Assist manual override)."""
    if not isinstance(raw, dict):
        return None
    for key in ("manual_apply_url",):
        val = raw.get(key)
        if isinstance(val, str) and val.strip().startswith("http"):
            return val.strip()
    ats = raw.get("ats")
    if isinstance(ats, dict):
        val = ats.get("manual_apply_url")
        if isinstance(val, str) and val.strip().startswith("http"):
            return val.strip()
    return None


def extract_direct_from_jobspy_payload(raw: dict[str, Any] | None) -> str | None:
    """Pull JobSpy ``job_url_direct`` (or similar) from a stored raw payload."""
    if not isinstance(raw, dict):
        return None
    for key in ("job_url_direct", "jobUrlDirect", "external_apply_url", "apply_url"):
        val = raw.get(key)
        if isinstance(val, str) and val.strip().startswith("http"):
            # Ignore board URLs mistakenly stored as apply_url in raw
            if is_job_board_url(val):
                continue
            return val.strip()
    # Nested JobSpy row sometimes stored under raw_payload.raw or similar
    for nest_key in ("jobspy", "row", "raw"):
        nested = raw.get(nest_key)
        if isinstance(nested, dict):
            found = extract_direct_from_jobspy_payload(nested)
            if found:
                return found
    return None


def prefer_ats_url(*candidates: str | None) -> str | None:
    """Return the first ATS-looking URL among candidates, else None."""
    for url in candidates:
        if url and is_ats_url(url):
            return url.strip()
    return None


def resolve_apply_url(
    *,
    source_url: str | None,
    apply_url: str | None = None,
    raw_payload: dict[str, Any] | None = None,
    prefer_direct: bool = True,
) -> ApplyUrlResolution:
    """Choose the best apply URL for fill / user navigation (static only).

    Preference order:
    0. User ``manual_apply_url`` in raw_payload (highest — never overridden)
    1. Existing ``apply_url`` if already ATS
    2. JobSpy ``job_url_direct`` (when prefer_direct)
    3. Existing non-board ``apply_url``
    4. ``source_url`` fallback
    """
    source = (source_url or "").strip() or None
    existing = (apply_url or "").strip() or None
    manual = extract_manual_apply_url(raw_payload)
    if manual:
        info = detect_job_url(manual)
        platform = (
            info.platform.value
            if info.platform != JobPlatform.UNKNOWN
            else _guess_platform(manual)
        )
        board: str | None = None
        if source and is_job_board_url(source):
            board = source
        elif isinstance(raw_payload, dict):
            bu = raw_payload.get("board_url")
            if isinstance(bu, str) and bu.strip():
                board = bu.strip()
        return ApplyUrlResolution(
            apply_url=manual,
            source="user_manual",
            platform=platform,
            confidence="confirmed",
            board_url=board,
        )

    direct = extract_direct_from_jobspy_payload(raw_payload) if prefer_direct else None

    ats = prefer_ats_url(existing, direct)
    if ats:
        info = detect_job_url(ats)
        platform = info.platform.value if info.platform != JobPlatform.UNKNOWN else _guess_platform(ats)
        src = "existing_ats" if existing and is_ats_url(existing) else "job_url_direct"
        return ApplyUrlResolution(
            apply_url=ats,
            source=src,
            platform=platform,
            confidence="confirmed",
            board_url=source if source and is_job_board_url(source) else None,
        )

    if existing and not is_job_board_url(existing):
        info = detect_job_url(existing)
        return ApplyUrlResolution(
            apply_url=existing,
            source="existing_apply",
            platform=info.platform.value if info.platform != JobPlatform.UNKNOWN else _guess_platform(existing),
            confidence="inferred",
            board_url=source if source and is_job_board_url(source) else None,
        )

    fallback = existing or source or ""
    info = detect_job_url(fallback) if fallback else None
    return ApplyUrlResolution(
        apply_url=fallback,
        source="source_url" if fallback == source else ("existing_apply" if fallback else "unknown"),
        platform=info.platform.value if info else None,
        confidence="fallback",
        board_url=source if source and is_job_board_url(source) else None,
    )


def enrich_parsed_job_apply_url(parsed: ParsedJob) -> tuple[ParsedJob, list[str]]:
    """Set ``apply_url`` + ``raw_payload.ats`` from JobSpy direct / ATS detection."""
    warnings: list[str] = []
    raw = dict(parsed.raw_payload or {})
    resolution = resolve_apply_url(
        source_url=parsed.source_url,
        apply_url=parsed.apply_url,
        raw_payload=raw,
    )
    if not resolution.apply_url:
        return parsed, warnings

    updated = parsed.model_copy(
        update={
            "apply_url": resolution.apply_url,
            "raw_payload": {
                **raw,
                "ats": resolution.to_ats_meta(),
            },
        }
    )
    if resolution.source == "job_url_direct" and resolution.confidence == "confirmed":
        warnings.append(
            f"Resolved ATS apply URL ({resolution.platform}) from JobSpy job_url_direct"
        )
    return updated, warnings


def resolve_and_persist_job_apply_url(
    job_id: str,
    *,
    live: bool = True,
    headless: bool = True,
) -> dict[str, Any]:
    """Resolve apply URL for an existing DB job; persist apply_url + raw_payload.ats.

    When the posting is still on LinkedIn/Handshake and static resolution failed,
    optionally open the board page and follow "Apply externally" (live=True).
    """
    from openrole.db.models import Job
    from openrole.db.repository import job_for_payload_update
    from openrole.db.session import session_scope

    with session_scope() as session:
        job = session.get(Job, job_id)
        if job is None:
            raise ValueError("Job not found")
        original_urls = (job.source_url, job.apply_url)
        raw = dict(job.raw_payload or {})

    source_url, apply_url = original_urls
    resolution = resolve_apply_url(source_url=source_url, apply_url=apply_url, raw_payload=raw)
    live_attempted = False
    if live and not extract_manual_apply_url(raw) and (
        resolution.confidence == "fallback" or is_job_board_url(resolution.apply_url)
    ):
        board = next(
            (url for url in (source_url, apply_url, resolution.apply_url) if is_job_board_url(url)),
            None,
        )
        if board:
            from openrole.tools.board_apply_resolver import resolve_board_apply_url_live

            live_attempted = True
            live_res = resolve_board_apply_url_live(board, headless=headless)
            if live_res and live_res.apply_url:
                resolution = live_res

    with session_scope() as session:
        job = job_for_payload_update(session, job_id)
        if job is None:
            raise ValueError("Job not found")
        raw = dict(job.raw_payload or {})
        if (job.source_url, job.apply_url) != original_urls or extract_manual_apply_url(raw):
            resolution = resolve_apply_url(source_url=job.source_url, apply_url=job.apply_url, raw_payload=raw)
        if resolution.apply_url:
            job.apply_url = resolution.apply_url
        ats_meta = resolution.to_ats_meta()
        manual_url = extract_manual_apply_url(raw)
        if manual_url:
            ats_meta["manual_apply_url"] = manual_url
        raw["ats"] = ats_meta
        if resolution.board_url:
            raw.setdefault("board_url", resolution.board_url)
        job.raw_payload = raw
    return {
        "job_id": job_id,
        **asdict(resolution),
        "ats": ats_meta,
        "live_attempted": live_attempted,
    }


def persist_manual_apply_url(
    job: Any,
    apply_url: str,
) -> ApplyUrlResolution:
    """Persist user-provided direct apply URL on job.apply_url + raw_payload."""
    url = (apply_url or "").strip()
    if not url.startswith(("http://", "https://")):
        raise ValueError("apply_url must be http(s)")

    raw = dict(job.raw_payload or {})
    raw["manual_apply_url"] = url
    if is_job_board_url(job.source_url):
        raw.setdefault("board_url", job.source_url)

    resolution = resolve_apply_url(
        source_url=job.source_url,
        apply_url=url,
        raw_payload=raw,
    )
    job.apply_url = resolution.apply_url
    ats_meta = resolution.to_ats_meta()
    ats_meta["manual_apply_url"] = url
    raw["ats"] = ats_meta
    job.raw_payload = raw
    return resolution


def fill_vendor_for_url(url: str | None) -> str:
    """Router key for form-fill: greenhouse | ashby | lever | workday | google_careers | unknown."""
    if not url:
        return "unknown"
    info = detect_job_url(url)
    if info.platform == JobPlatform.GREENHOUSE:
        return "greenhouse"
    if info.platform == JobPlatform.ASHBY:
        return "ashby"
    if info.platform == JobPlatform.LEVER:
        return "lever"
    if info.platform == JobPlatform.WORKDAY:
        return "workday"
    guessed = _guess_platform(url)
    if guessed:
        return guessed
    if is_ats_url(url):
        return "unknown"
    return "unknown"


def _guess_platform(url: str) -> str | None:
    host = (urlparse(url).netloc or "").lower()
    path = (urlparse(url).path or "").lower()
    if "greenhouse" in host:
        return "greenhouse"
    if "lever" in host:
        return "lever"
    if "ashby" in host:
        return "ashby"
    if "workday" in host:
        return "workday"
    if "google.com" in host and (
        "/about/careers/applications" in path or "careers.google.com" in host
    ):
        return "google_careers"
    return None
