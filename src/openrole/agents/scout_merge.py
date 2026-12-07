"""Dual-scout merge: OpenRole hits + career-ops portal scan → dedupe → top N."""

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any
from urllib.parse import parse_qs, urlparse

from openrole.agents.job_scorer import score_job_relevance
from openrole.schemas.career_ops import ScoutMergeHit, ScoutMergePayload
from openrole.schemas.job import ParsedJob


def normalize_job_url(url: str) -> str:
    """Normalize a posting URL, keeping IDs carried in board query strings."""
    raw = (url or "").strip()
    if not raw:
        return ""
    parsed = urlparse(raw)
    if not parsed.netloc:
        return raw.rstrip("/").lower()
    path = parsed.path.rstrip("/")
    key = f"{parsed.scheme}://{parsed.netloc}{path}".lower()
    host = parsed.hostname or ""
    params = parse_qs(parsed.query)
    if re.fullmatch(r"\d+", params.get("gh_jid", [""])[0]):
        return f'{key}?gh_jid={params["gh_jid"][0]}'
    for domain, param in (
        ("indeed.com", "jk"),
        ("linkedin.com", "currentJobId"),
    ):
        if (host == domain or host.endswith(f".{domain}")) and params.get(param):
            return f"{key}?{param}={params[param][0]}"
    return key


def title_company_key(title: str, company: str) -> str:
    return f"{(company or '').strip().lower()}::{(title or '').strip().lower()}"


def normalize_hit(
    *,
    url: str,
    company: str = "",
    title: str = "",
    source: str,
    score: float | None = None,
) -> dict[str, Any]:
    return {
        "url": (url or "").strip(),
        "company": (company or "").strip(),
        "title": (title or "").strip(),
        "source": source,
        "score": score,
        "norm_url": normalize_job_url(url),
    }


def hit_to_parsed_job(hit: dict[str, Any]) -> ParsedJob:
    """Convert a normalized scout hit into a ParsedJob for the scout pipeline."""
    url = str(hit.get("url") or "").strip()
    platform = "career_ops"
    try:
        from openrole.scrapers.url_detect import detect_job_url

        info = detect_job_url(url)
        if info.platform.value != "unknown":
            platform = info.platform.value
    except Exception:
        pass
    from openrole.tools.posting_dates import parse_posted_at

    return ParsedJob(
        title=str(hit.get("title") or "Unknown role").strip() or "Unknown role",
        company_name=str(hit.get("company") or "Unknown").strip() or "Unknown",
        description=None,
        source_url=url or None,
        apply_url=url or None,
        source_platform=platform,
        posted_at=parse_posted_at(
            hit.get("posted"),
            hit.get("posted_at"),
            hit.get("postedAt"),
        ),
        raw_payload={"scout_merge_source": hit.get("source") or "career_ops"},
    )


def score_normalized_hit(
    hit: dict[str, Any],
    *,
    profile: dict[str, Any],
    search_term: str | None = None,
) -> float:
    """Score via OpenRole scout relevance scorer (title/company only when no JD)."""
    if hit.get("score") is not None:
        try:
            return float(hit["score"])
        except (TypeError, ValueError):
            pass
    parsed = hit_to_parsed_job(hit)
    # Title-only posts still get title/role alignment points from the scorer.
    return float(
        score_job_relevance(parsed, profile=profile, search_term=search_term)
    )


def _merge_into(existing: dict[str, Any], hit: dict[str, Any]) -> None:
    existing["sources"] = list(
        dict.fromkeys([*(existing.get("sources") or []), *(hit.get("sources") or [])])
    )
    existing_score = existing.get("score")
    new_score = hit.get("score")
    if new_score is not None and (
        existing_score is None or float(new_score) > float(existing_score)
    ):
        existing["score"] = new_score
        for field in ("url", "title", "company", "source", "norm_url"):
            if hit.get(field):
                existing[field] = hit[field]
    elif not existing.get("url") and hit.get("url"):
        existing["url"] = hit["url"]
        existing["norm_url"] = hit.get("norm_url") or normalize_job_url(str(hit["url"]))


def dedupe_hits(hits: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Merge matching URLs or posting IDs and keep distinct requisitions."""
    from openrole.agents.scout_intelligence import canonical_job_key

    by_key: dict[str, dict[str, Any]] = {}
    order: list[str] = []

    for raw in hits:
        hit = dict(raw)
        sources = list(hit.get("sources") or [])
        src = hit.get("source")
        if src and src not in sources:
            sources.append(str(src))
        hit["sources"] = sources
        norm = hit.get("norm_url") or normalize_job_url(str(hit.get("url") or ""))
        hit["norm_url"] = norm
        canon = canonical_job_key(hit.get("url"))
        if norm and not canon:
            # Retain title matching for mirrors without a board posting ID, but
            # scope it to the hostname so two URLs on one board can stay separate.
            host = urlparse(norm).hostname
        else:
            host = None
        tc = title_company_key(str(hit.get("title") or ""), str(hit.get("company") or ""))

        key: str | None = None
        if norm and f"u:{norm}" in by_key:
            key = f"u:{norm}"
        elif canon and f"c:{canon}" in by_key:
            key = f"c:{canon}"
        elif not canon and tc != "::" and f"t:{tc}" in by_key:
            previous = by_key[f"t:{tc}"]
            previous_host = urlparse(previous["norm_url"]).hostname
            if not host or not previous_host or host != previous_host:
                key = f"t:{tc}"
        if key is None and norm:
            key = f"u:{norm}"
        elif key is None and tc != "::":
            key = f"t:{tc}"
        elif key is None:
            key = f"i:{len(order)}"

        if key in by_key:
            _merge_into(by_key[key], hit)
            # Cross-index so a later URL match finds the same record
            if norm:
                by_key[f"u:{norm}"] = by_key[key]
            if canon:
                by_key[f"c:{canon}"] = by_key[key]
            if not canon and tc != "::":
                by_key[f"t:{tc}"] = by_key[key]
            continue

        by_key[key] = hit
        if norm:
            by_key[f"u:{norm}"] = hit
        if canon:
            by_key[f"c:{canon}"] = hit
        if not canon and tc != "::":
            by_key[f"t:{tc}"] = hit
        order.append(key)

    seen: set[int] = set()
    out: list[dict[str, Any]] = []
    for key in order:
        item = by_key.get(key)
        if item is None or id(item) in seen:
            continue
        seen.add(id(item))
        out.append(item)
    return out


def merge_scout_hits(
    openrole_hits: list[dict[str, Any]],
    career_ops_hits: list[dict[str, Any]],
    *,
    keep_n: int = 50,
    profile: dict[str, Any] | None = None,
    search_term: str | None = None,
) -> ScoutMergePayload:
    """Normalize, score, dedupe, and keep the top ``keep_n`` hits."""
    profile = profile or {}
    scored: list[dict[str, Any]] = []

    for raw in openrole_hits:
        hit = normalize_hit(
            url=str(raw.get("url") or ""),
            company=str(raw.get("company") or ""),
            title=str(raw.get("title") or ""),
            source=str(raw.get("source") or "openrole"),
            score=raw.get("score"),
        )
        if raw.get("sources"):
            hit["sources"] = list(raw["sources"])
        else:
            hit["sources"] = [hit["source"]]
        if hit["score"] is None:
            hit["score"] = score_normalized_hit(hit, profile=profile, search_term=search_term)
        scored.append(hit)

    for raw in career_ops_hits:
        hit = normalize_hit(
            url=str(raw.get("url") or ""),
            company=str(raw.get("company") or ""),
            title=str(raw.get("title") or ""),
            source=str(raw.get("source") or "career_ops"),
            score=raw.get("score"),
        )
        hit["sources"] = list(raw.get("sources") or [hit["source"]])
        if hit["score"] is None:
            hit["score"] = score_normalized_hit(hit, profile=profile, search_term=search_term)
        scored.append(hit)

    merged = dedupe_hits(scored)
    merged.sort(key=lambda h: float(h.get("score") or 0), reverse=True)
    kept = merged[: max(0, keep_n)]

    sources_used: list[str] = []
    for h in kept:
        for s in h.get("sources") or [h.get("source")]:
            if s and s not in sources_used:
                sources_used.append(str(s))

    payload = ScoutMergePayload(
        sources=sources_used or ["openrole", "career_ops"],
        openrole_count=len(openrole_hits),
        career_ops_count=len(career_ops_hits),
        merged_count=len(merged),
        kept_n=len(kept),
        hits=[
            ScoutMergeHit(
                url=str(h.get("url") or ""),
                company=str(h.get("company") or ""),
                title=str(h.get("title") or ""),
                sources=list(h.get("sources") or []),
                score=float(h["score"]) if h.get("score") is not None else None,
            )
            for h in kept
        ],
        merged_at=datetime.now(timezone.utc).isoformat(),
    )
    return payload


def rank_career_ops_hits(
    hits: list[dict[str, Any]],
    *,
    profile: dict[str, Any],
    search_term: str | None,
    keep_n: int,
) -> list[dict[str, Any]]:
    """Score career-ops-only hits and return the top ``keep_n``."""
    if keep_n <= 0 or not hits:
        return []
    scored = []
    for raw in hits:
        hit = normalize_hit(
            url=str(raw.get("url") or ""),
            company=str(raw.get("company") or ""),
            title=str(raw.get("title") or ""),
            source=str(raw.get("source") or "career_ops"),
            score=raw.get("score"),
        )
        hit["sources"] = ["career_ops"]
        hit["score"] = score_normalized_hit(hit, profile=profile, search_term=search_term)
        if hit["norm_url"] or hit["url"]:
            scored.append(hit)
    scored = dedupe_hits(scored)
    scored.sort(key=lambda h: float(h.get("score") or 0), reverse=True)
    return scored[:keep_n]
