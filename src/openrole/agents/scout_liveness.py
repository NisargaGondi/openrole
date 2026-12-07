"""Zero-token ATS liveness before scout LLM enrich (Greenhouse / Ashby / Lever)."""

from __future__ import annotations

from collections.abc import Callable

from openrole.agents.scout_job_prepare import PendingScoutJob
from openrole.scrapers.url_detect import JobPlatform, detect_job_url

_ATS_PLATFORMS = frozenset(
    {JobPlatform.GREENHOUSE, JobPlatform.LEVER, JobPlatform.ASHBY}
)
_CHUNK = 20


def ats_liveness_url(url: str | None) -> str | None:
    raw = (url or "").strip()
    if not raw:
        return None
    try:
        info = detect_job_url(raw)
    except Exception:
        return None
    if info.platform in _ATS_PLATFORMS:
        return raw
    return None


def filter_expired_ats_pending(
    pending: list[PendingScoutJob],
    *,
    on_progress: Callable[[str], None] | None = None,
) -> tuple[list[PendingScoutJob], int, list[str]]:
    """Drop Greenhouse/Ashby/Lever URLs that career-ops liveness marks expired.

    LinkedIn / Handshake are not checked here (noisy). Uncertain/errors keep the job.
    Returns (kept, skipped_expired, warnings).
    """
    ats_urls: list[str] = []
    seen: set[str] = set()
    for item in pending:
        url = ats_liveness_url(item.parsed.source_url) or ats_liveness_url(
            item.parsed.apply_url
        )
        if url and url not in seen:
            seen.add(url)
            ats_urls.append(url)
    if not ats_urls:
        return pending, 0, []

    progress = on_progress or (lambda _msg: None)
    progress(f"Liveness: checking {len(ats_urls)} Greenhouse/Ashby/Lever URL(s)…")

    expired = _expired_url_set(ats_urls, on_progress=progress)
    if not expired:
        return pending, 0, []

    kept: list[PendingScoutJob] = []
    skipped = 0
    for item in pending:
        url = (item.parsed.source_url or item.parsed.apply_url or "").strip()
        apply_url = (item.parsed.apply_url or "").strip()
        if _url_expired(url, expired) or _url_expired(apply_url, expired):
            skipped += 1
            continue
        kept.append(item)
    progress(f"Liveness: skipped {skipped} expired ATS posting(s)")
    return kept, skipped, []


def _expired_url_set(
    urls: list[str],
    *,
    on_progress: Callable[[str], None],
) -> set[str]:
    from openrole.integrations.career_ops_bridge import (
        CareerOpsBridgeError,
        check_liveness,
    )

    expired: set[str] = set()
    for start in range(0, len(urls), _CHUNK):
        chunk = urls[start : start + _CHUNK]
        try:
            payload = check_liveness(chunk, use_browser=False, timeout_s=90.0)
        except CareerOpsBridgeError:
            continue
        except Exception:
            continue
        for result in payload.results or []:
            if getattr(result, "result", None) == "expired":
                url = (result.url or "").strip()
                if url:
                    expired.add(url)
                    expired.add(url.rstrip("/"))
        if start and start % 40 == 0:
            on_progress(f"Liveness: {min(start + _CHUNK, len(urls))}/{len(urls)}…")
    return expired


def _url_expired(url: str, expired: set[str]) -> bool:
    if not url:
        return False
    if url in expired or url.rstrip("/") in expired:
        return True
    return url.rstrip("/") + "/" in expired
