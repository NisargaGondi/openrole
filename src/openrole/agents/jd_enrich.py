"""Recover job descriptions the source never gave us.

134 of 137 Handshake jobs (and ~35 from other sources) were saved with a
placeholder: "The full job description was not available from the source...".
Their fit scores and evaluations were made on nothing, and Autopilot could
draft outreach for a role nobody had read. This finds the same role on the
company's own Greenhouse / Ashby / Lever board and copies the real description
(and the direct apply link), then re-scores fit. If the role cannot be found,
the job is marked ``raw_payload.jd_missing`` and Autopilot leaves it alone.
"""

from __future__ import annotations

import html
import re
from datetime import datetime, timezone
from typing import Any

_PLACEHOLDER_RE = re.compile(
    r"(full job description was not available|description (?:is|was) not available|"
    r"could not be retrieved|was not available from the source|no job description (?:was )?(?:provided|available))",
    re.I,
)
_BOARD_KEYS = ("greenhouse_token", "ashby_org", "lever_slug")
_TITLE_NOISE_RE = re.compile(r"\(#?[a-z]*-?\d[\w-]*\)|#\s*[a-z]*-?\d[\w-]*|\b(full[- ]time|remote|hybrid|onsite)\b", re.I)


def _text(description: str | None) -> str:
    text = re.sub(r"<[^>]+>", " ", description or "")
    return re.sub(r"\s+", " ", html.unescape(text)).strip()


def is_placeholder_jd(description: str | None) -> bool:
    """The source said outright that it had no description."""
    return bool(_PLACEHOLDER_RE.search(_text(description)))


def jd_missing(description: str | None) -> bool:
    """Placeholder or too short to judge fit: worth looking up on the ATS board."""
    return is_placeholder_jd(description) or len(_text(description)) < 400


def _title_tokens(title: str) -> set[str]:
    t = _TITLE_NOISE_RE.sub(" ", (title or "").lower())
    t = t.replace("new college graduate", "new grad").replace("new graduate", "new grad")
    return {w for w in re.findall(r"[a-z0-9+#]+", t) if w not in {"and", "the", "of", "a", "-", "i"}}


def title_match(a: str, b: str) -> float:
    ta, tb = _title_tokens(a), _title_tokens(b)
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / len(ta | tb)


def _list_board(key: str, slug: str) -> list[dict[str, Any]]:
    from openrole.scrapers.ats_apis import list_ashby_jobs, list_greenhouse_jobs, list_lever_jobs

    lister = {"greenhouse_token": list_greenhouse_jobs, "ashby_org": list_ashby_jobs, "lever_slug": list_lever_jobs}[key]
    return lister(slug)


def find_on_board(
    board: dict[str, str],
    title: str,
    *,
    locations: list[str] | None = None,
    min_match: float = 0.75,
) -> dict[str, Any] | None:
    """Recover a posting only when title and location identify a single match."""
    try:
        postings = _list_board(board["key"], board["slug"])
    except Exception:  # noqa: BLE001
        return None
    scored = [(title_match(title, p.get("title") or ""), p) for p in postings]
    scored = [(score, p) for score, p in scored if score >= min_match]
    if not scored:
        return None

    best_score = max(score for score, _ in scored)
    matches = [p for score, p in scored if score == best_score]
    expected = _city_keys(locations or [])
    if expected:
        by_city = [(p, _city_keys(p.get("locations") or [])) for p in matches]
        confirmed = [p for p, cities in by_city if expected & cities]
        matches = confirmed or [p for p, cities in by_city if not cities]
    if len(matches) != 1:
        return None
    best = matches[0]
    description = str(best.get("source_description") or best.get("content") or best.get("description") or "")
    if jd_missing(description):
        return None
    return {
        "title": best.get("title"),
        "url": best.get("url"),
        "description": description,
        "locations": best.get("locations") or [],
        "match": round(best_score, 2),
        "ties": 1,
    }


def _city_keys(locations: list[str]) -> set[str]:
    generic = {"remote", "hybrid", "on-site", "onsite", "united states", "us", "usa", "u.s."}
    keys = {location.split(",", 1)[0].strip().casefold() for location in locations if location}
    return keys - generic - {""}


def _company_board(company) -> dict[str, str] | None:
    from openrole.tools.ats_token_probe import probe_company_board

    meta = dict(company.metadata_json or {})
    for key in _BOARD_KEYS:
        if meta.get(key):
            return {"key": key, "slug": str(meta[key])}
    if meta.get("ats_board_probed_at"):
        return None
    try:
        found = probe_company_board(company.name, company.domain)
    except Exception:  # noqa: BLE001
        found = None
    meta["ats_board_probed_at"] = datetime.now(timezone.utc).isoformat()
    if found:
        meta[found["key"]] = found["slug"]
    company.metadata_json = meta
    return {"key": found["key"], "slug": found["slug"]} if found else None


def _rescore(job, raw: dict[str, Any]) -> None:
    from openrole.agents.fit_model import score_fit
    from openrole.schemas.job import ParsedJob

    fit = score_fit(
        ParsedJob(
            title=job.title or "",
            company_name=job.company.name if job.company else "",
            description=job.description or "",
            locations=list(job.locations or []),
            department=job.department,
        )
    )
    scout = dict(raw.get("scout") or {})
    scout["fit"] = {
        "score": fit.score, "family": fit.family, "reasons": fit.reasons,
        "reject_reason": fit.reject_reason, "scored_at": datetime.now(timezone.utc).isoformat(),
    }
    scout["relevance_score"] = fit.score
    raw["scout"] = scout


def enrich_job_description(session, job) -> dict[str, Any]:
    """Fill a placeholder description from the company's ATS board (in place)."""
    if not jd_missing(job.description):
        return {"status": "has_description"}
    from openrole.db.repository import job_for_payload_update
    from openrole.tools.apply_url_resolver import extract_manual_apply_url

    title = job.title or ""
    locations = list(job.locations or [])
    company_id = job.company_id
    now = datetime.now(timezone.utc).isoformat()
    board = _company_board(job.company) if job.company else None
    found = find_on_board(board, title, locations=locations) if board else None
    # The lookups above take seconds; re-read the job under the write lock so
    # an evaluation or status saved meanwhile is not overwritten.
    job = job_for_payload_update(session, job.id)
    if job is None:
        return {"status": "gone"}
    if not jd_missing(job.description):
        return {"status": "has_description"}
    if (job.title or "", list(job.locations or []), job.company_id) != (title, locations, company_id):
        return {"status": "posting_changed"}
    raw = dict(job.raw_payload or {})
    if not found:
        raw["jd_missing"] = {
            "checked_at": now,
            "reason": "no unique matching posting on the company's board" if board else "no public ATS board found",
        }
        job.raw_payload = raw
        return {"status": "missing", "reason": raw["jd_missing"]["reason"]}

    job.description = found["description"]
    raw["source_job_description"] = found["description"]
    if found["locations"]:
        raw["source_job_locations"] = found["locations"]
    if found["locations"] and not job.locations:
        job.locations = found["locations"]
    if found["url"] and not extract_manual_apply_url(raw):
        job.apply_url = found["url"]
    raw.pop("jd_missing", None)
    raw["jd_enriched"] = {
        "from": board["key"], "slug": board["slug"], "url": found["url"], "title": found["title"],
        "match": found["match"], "ties": found["ties"], "at": now,
    }
    # The old score and evaluation were made on the placeholder text.
    if raw.get("evaluation"):
        raw["evaluation_before_jd"] = raw.pop("evaluation")
    _rescore(job, raw)
    job.raw_payload = raw
    return {"status": "enriched", "url": found["url"], "match": found["match"]}
