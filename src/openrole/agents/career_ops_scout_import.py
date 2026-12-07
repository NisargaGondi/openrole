"""Import career-ops pipeline / scan-history hits into OpenRole as scout jobs."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from openrole.agents.job_scorer import score_job_relevance
from openrole.agents.scout_filter import RejectReason, evaluate_scout_job, freshness_reject_reason
from openrole.agents.scout_job_prepare import PendingScoutJob, batch_prepare_scout_jobs
from openrole.agents.scout_merge import hit_to_parsed_job, normalize_job_url
from openrole.config import get_settings
from openrole.db.repository import load_scout_skip_index, save_scout_discovered_job
from openrole.db.session import session_scope
from openrole.integrations.career_ops_bridge import (
    CareerOpsBridgeError,
    fetch_career_ops_scout_hits,
)
from openrole.tools.scout_context import load_scout_context


def import_career_ops_scout_hits(
    *,
    resume_label: str | None = None,
    min_score: int | None = None,
    max_hits: int | None = None,
    invoke_scan: bool | None = None,
    dry_run: bool = False,
    on_progress: Any | None = None,
) -> dict[str, Any]:
    """Push career-ops scout hits into OpenRole with JD fetch + quality gates.

    Flow: load hits → cheap filters → prepare (refetch JD + LLM) → full evaluate → save.
    Skips URLs already in the tracker. Safe to re-run (idempotent).
    """
    settings = get_settings()
    progress = on_progress or (lambda _msg: None)
    # Discovery uses role set — do not load a resume unless explicitly passed.
    profile = load_scout_context(resume_label=resume_label, fetch_links=False)
    profile["visa_status"] = settings.candidate_visa_status
    threshold = min_score if min_score is not None else settings.scout_min_relevance_score

    cap = max_hits

    do_scan = (
        bool(settings.scout_career_ops_invoke_scan)
        if invoke_scan is None
        else bool(invoke_scan)
    )

    progress("career-ops import: loading pipeline / scan-history…")
    empty = {
        "ok": False,
        "error": "",
        "notes": [],
        "considered": 0,
        "ingested_new": 0,
        "updated_existing": 0,
        "skipped_known": 0,
        "skipped_low_score": 0,
        "skipped_stale": 0,
        "skipped_start": 0,
        "skipped_ghost": 0,
        "skipped_listing": 0,
        "skipped_no_description": 0,
        "skipped_role_mismatch": 0,
        "skipped_filter": 0,
        "dry_run": dry_run,
    }
    try:
        hits, notes = fetch_career_ops_scout_hits(
            invoke_scan=do_scan,
            scan_timeout_s=float(settings.scout_career_ops_scan_timeout_s),
            dry_run=True,
            max_hits=cap,
        )
    except CareerOpsBridgeError as exc:
        empty["error"] = str(exc)
        return empty

    with session_scope() as session:
        skip_index = load_scout_skip_index(session)

    considered = 0
    ingested_new = 0
    updated_existing = 0
    skipped_known = 0
    skipped_low_score = 0
    skipped_stale = 0
    skipped_start = 0
    skipped_ghost = 0
    skipped_listing = 0
    skipped_no_description = 0
    skipped_role_mismatch = 0
    skipped_filter = 0
    samples: list[dict[str, Any]] = []
    started = datetime.now(timezone.utc).isoformat()

    from openrole.agents.ghost_reposts import load_ghost_repost_index

    ghost_index = load_ghost_repost_index()
    pending: list[PendingScoutJob] = []
    # URLs ingested during this import (pipeline.md can list a posting twice).
    # Was referenced but never defined: every real import crashed with NameError
    # right after saving its first new job.
    known: set[str] = set()

    for hit in hits:
        considered += 1
        url = str(hit.get("url") or "").strip()
        from openrole.agents.scout_intelligence import should_skip_scout_candidate

        if should_skip_scout_candidate(
            url=url,
            title=str(hit.get("title") or ""),
            company=str(hit.get("company") or ""),
            skip_index=skip_index,
        ):
            skipped_known += 1
            continue

        parsed = hit_to_parsed_job(hit)
        cheap = freshness_reject_reason(parsed, settings=settings, ghost_index=ghost_index)
        if cheap is not None:
            if cheap == RejectReason.STALE:
                skipped_stale += 1
            elif cheap == RejectReason.START_MISMATCH:
                skipped_start += 1
            elif cheap == RejectReason.GHOST_REPOST:
                skipped_ghost += 1
            else:
                skipped_filter += 1
            continue

        pre = evaluate_scout_job(
            parsed,
            profile=profile,
            search_term=None,
            settings=settings,
            skip_opt=True,
            ghost_index=ghost_index,
        )
        if not pre.passed:
            if pre.reject_reason == RejectReason.LISTING_PAGE:
                skipped_listing += 1
            elif pre.reject_reason == RejectReason.ROLE_MISMATCH:
                skipped_role_mismatch += 1
            else:
                skipped_filter += 1
            continue

        score = float(score_job_relevance(parsed, profile=profile, search_term=None))
        if score < threshold:
            skipped_low_score += 1
            continue

        pending.append(PendingScoutJob(parsed=parsed, source="career_ops", search_term=None))

    progress(f"career-ops import: {len(pending)} candidates after cheap filters — fetching JDs…")

    prepared_rows: list[tuple[Any, list[str], str, str | None]] = []
    if pending and not dry_run:
        try:
            batch = batch_prepare_scout_jobs(pending, on_progress=progress)
            prepared_rows = batch.prepared
        except Exception as exc:
            progress(f"Prepare failed ({exc}) — scoring without JD enrich…")
            prepared_rows = [(item.parsed, [], item.source, item.search_term) for item in pending]
    elif pending and dry_run:
        # Dry run: skip network JD fetch; still apply listing/role gates already done.
        prepared_rows = [(item.parsed, [], item.source, item.search_term) for item in pending]

    for parsed, _prep_warnings, _source, _search_term in prepared_rows:
        url = (parsed.source_url or parsed.apply_url or "").strip()
        key = _normalize(url)
        if key and key in known:
            skipped_known += 1
            continue

        if dry_run:
            # Dry run cannot enforce NO_DESCRIPTION without network; accept pre-gated set.
            score = float(score_job_relevance(parsed, profile=profile, search_term=None))
            ingested_new += 1
            if len(samples) < 12:
                samples.append(
                    {
                        "title": parsed.title,
                        "company": parsed.company_name,
                        "url": url,
                        "score": score,
                    }
                )
            continue

        verdict = evaluate_scout_job(
            parsed,
            profile=profile,
            search_term=None,
            settings=settings,
            ghost_index=ghost_index,
        )
        if not verdict.passed:
            if verdict.reject_reason == RejectReason.NO_DESCRIPTION:
                skipped_no_description += 1
            elif verdict.reject_reason == RejectReason.LISTING_PAGE:
                skipped_listing += 1
            elif verdict.reject_reason == RejectReason.ROLE_MISMATCH:
                skipped_role_mismatch += 1
            elif verdict.reject_reason == RejectReason.STALE:
                skipped_stale += 1
            else:
                skipped_filter += 1
            continue

        if verdict.relevance_score < threshold:
            skipped_low_score += 1
            continue

        scout_meta = {
            "source": "career_ops",
            "sources": ["career_ops"],
            "relevance_score": verdict.relevance_score,
            "role_families": list(verdict.role_families),
            "opt_status": verdict.opt_status,
            "resume_label": None,
            "discovered_at": started,
            "import": "career_ops_pipeline",
        }
        from openrole.tools.posting_dates import freshness_meta

        scout_meta.update(freshness_meta(parsed.posted_at))

        job, _company, is_new = save_scout_discovered_job(parsed, scout_meta=scout_meta)
        if is_new:
            ingested_new += 1
            if key:
                known.add(key)
        else:
            updated_existing += 1
        if len(samples) < 12:
            samples.append(
                {
                    "job_id": job.id,
                    "title": job.title,
                    "company": parsed.company_name,
                    "url": url,
                    "score": verdict.relevance_score,
                    "is_new": is_new,
                }
            )

    progress(
        f"career-ops import done · +{ingested_new} new · "
        f"{updated_existing} updated · {skipped_known} already known · "
        f"{skipped_no_description} no JD · {skipped_listing} listing"
    )
    return {
        "ok": True,
        "notes": notes,
        "considered": considered,
        "ingested_new": ingested_new,
        "updated_existing": updated_existing,
        "skipped_known": skipped_known,
        "skipped_low_score": skipped_low_score,
        "skipped_stale": skipped_stale,
        "skipped_start": skipped_start,
        "skipped_ghost": skipped_ghost,
        "skipped_listing": skipped_listing,
        "skipped_no_description": skipped_no_description,
        "skipped_role_mismatch": skipped_role_mismatch,
        "skipped_filter": skipped_filter,
        "dry_run": dry_run,
        "max_hits": cap,
        "samples": samples,
    }


def _normalize(url: str) -> str:
    return normalize_job_url(url) or (url or "").strip().lower()
