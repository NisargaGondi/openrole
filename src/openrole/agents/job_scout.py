"""Job Scout agent (Phase B) — discover, score, ingest, sync."""

from __future__ import annotations

import re

import uuid
from datetime import datetime, timezone
from collections.abc import Callable
from typing import Any

from openrole.agents.job_scorer import should_run_resume_analysis
from openrole.agents.scout_filter import (
    RejectReason,
    default_scout_search_terms,
    evaluate_scout_job,
)
from openrole.agents.scout_intelligence import posting_keys, should_skip_scout_candidate
from openrole.agents.scout_job_prepare import PendingScoutJob, batch_prepare_scout_jobs
from openrole.agents.scout_budget import ScoutRunBudget, select_jobs_matching_terms
from openrole.agents.fit_model import score_fit
from openrole.agents.jd_enrich import jd_missing
from openrole.agents.shortlist import JOB_BOARD_PLATFORMS, SHORTLIST_ORDER, assess_shortlist, source_description
from openrole.agents.scout_rotation import (
    company_has_ats_metadata,
    mark_company_scouted,
    mark_company_tavily_scouted,
    select_companies_for_ats_scout,
)
from openrole.config import get_settings
from openrole.db.models import Company
from openrole.db.repository import (
    archive_stale_discovered_jobs,
    list_companies_with_scout_metadata,
    load_scout_skip_index,
    save_scout_discovered_job,
    set_job_notion_page_id,
)
from openrole.db.session import session_scope
from openrole.schemas.scout import ScoutHit, ScoutRunReport
from openrole.scrapers.career_sites import discover_from_company_metadata
from openrole.sync.mappers import job_to_tracker_row
from openrole.sync.notion import notion_configured, sync_tracker_rows_to_notion
from openrole.sync.sheets import sync_tracker_rows_to_sheets, upsert_tracker_rows_to_csv
from openrole.tools import jobspy_client
from openrole.tools.scout_context import load_scout_context
from openrole.tools.web_search import run_bounded


class JobScoutError(Exception):
    pass


def _normalize_url_key(url: str) -> str:
    from openrole.agents.scout_merge import normalize_job_url

    return normalize_job_url(url) or url.strip()


def _run_job_scout_impl(
    *,
    resume_label: str | None = None,
    search_terms: list[str] | None = None,
    location: str | None = None,
    sites: tuple[str, ...] = ("indeed", "linkedin"),
    results_per_term: int | None = None,
    min_score: int | None = None,
    include_ats_boards: bool = True,
    include_career_sites: bool | None = None,
    include_tavily: bool | None = None,
    include_handshake: bool = True,
    include_career_ops: bool | None = None,
    run_resume_analysis: bool = False,
    require_opt_mention: bool | None = None,
    max_age_days: int | None = None,
    sync_notion: bool | None = None,
    sync_sheets: bool | None = None,
    dry_run: bool = False,
    trigger: str = "manual",
    on_progress: Callable[[str], None] | None = None,
    company_groups: tuple[str, ...] | list[str] | None = None,
    tavily_search_terms: list[str] | None = None,
    tavily_company_only: bool = False,
) -> ScoutRunReport:
    """Discover jobs, filter by scout role set + OPT, score, ingest."""
    settings = get_settings()
    if include_career_sites is None:
        include_career_sites = include_ats_boards
    run_id = str(uuid.uuid4())
    started = datetime.now(timezone.utc)
    # Role set drives search terms; resume is optional soft signal only.
    profile = load_scout_context(resume_label=resume_label, fetch_links=False)
    profile["visa_status"] = settings.candidate_visa_status

    if require_opt_mention is not None:
        settings = settings.model_copy(update={"scout_require_opt_mention": require_opt_mention})
    if max_age_days is not None:
        settings = settings.model_copy(update={"scout_max_age_days": int(max_age_days)})

    terms = search_terms or default_scout_search_terms(profile, settings)
    loc = location or settings.scout_search_location
    min_relevance = min_score if min_score is not None else settings.scout_min_relevance_score
    wanted = results_per_term if results_per_term is not None else settings.scout_results_per_term
    # 0 / negative = unlimited (soft-capped in ScoutRunBudget)
    resume_threshold = settings.scout_resume_analysis_threshold
    use_tavily = include_tavily if include_tavily is not None else settings.scout_tavily_enabled
    use_career_ops = (
        include_career_ops
        if include_career_ops is not None
        else settings.scout_include_career_ops
    )
    budget = ScoutRunBudget.from_settings(results_per_term=wanted, search_terms=terms)

    group_set = {g.strip() for g in (company_groups or []) if g and str(g).strip()}
    company_cap_override = 0
    company_cooldown_hours = float(settings.scout_company_rescout_hours)
    if group_set:
        # A named group pass scans that whole list, including boards seen recently.
        company_cooldown_hours = 0.0

    # Company radar: add boards of startups hiring in your areas that no list named yet
    # (startup-title searches on the ATS sites, funding and launch news). New boards are
    # scanned first by the rotation below. See openrole.agents.company_radar.
    radar: dict[str, Any] = {}
    if (
        settings.scout_company_radar and include_ats_boards and include_tavily
        and not dry_run and not group_set
    ):
        try:
            from openrole.agents.company_radar import find_new_companies

            radar = find_new_companies(on_progress=on_progress)
        except Exception as exc:  # noqa: BLE001
            radar = {"warnings": [f"company radar: {exc}"]}

    with session_scope() as session:
        skip_index = load_scout_skip_index(session)
        applied_roles = load_applied_role_keys(session)
        all_companies = list_companies_with_scout_metadata(session)
        if group_set:
            from openrole.agents.scout_rotation import filter_companies_by_group

            all_companies = filter_companies_by_group(all_companies, group_set)
            company_cap_override = max(1, len(all_companies))

    report = ScoutRunReport(
        run_id=run_id,
        started_at=started,
        search_terms=terms,
        resume_label=profile.get("selected_resume_label"),
        trigger=trigger,
        target_new_ingests=budget.target_new_ingests,
    )
    if not dry_run:
        try:
            stale_hygiene = archive_stale_discovered_jobs(
                max_age_days=int(settings.scout_max_age_days or 0)
            )
            if stale_hygiene.get("archived"):
                report.warnings.append(
                    f"Archived {stale_hygiene['archived']} stale discovered/researching role(s)"
                )
        except Exception as exc:
            report.warnings.append(f"Stale-job hygiene skipped: {exc}")
    scout_prof = profile.get("scout_resume_profile")
    if scout_prof is not None and hasattr(scout_prof, "to_dict"):
        report.resume_scout_profile = scout_prof.to_dict()

    hits: list[ScoutHit] = []
    pending: list[PendingScoutJob] = []
    seen_posting_keys: set[str] = set()
    ingested_roles: dict[tuple[str, str], dict] = {}
    new_job_ids: list[str] = []  # every role saved this run (ingested_roles keeps one per title)
    resighted_urls: dict[str, dict[str, Any]] = {}
    pending_urls_by_key: dict[str, str] = {}
    # normalized URL → source tags (union when dual-scout finds the same posting)
    url_sources: dict[str, list[str]] = {}
    scout_merge_meta: dict[str, Any] | None = None
    errors: list[str] = list(profile.get("warnings") or [])

    def _progress(msg: str) -> None:
        if on_progress:
            on_progress(msg)

    report.radar_companies_added = list(radar.get("added") or [])
    report.warnings.extend(radar.get("warnings") or [])

    def _discovery_cap_reached() -> bool:
        return (
            report.discovery_budget_used >= budget.max_discovery
            or report.discovered >= budget.max_raw_discovery
        )

    def _pending_cap_reached(*, for_career_ops: bool = False) -> bool:
        if for_career_ops:
            configured = int(settings.scout_career_ops_max_merge)
            if configured <= 0:
                return False
            return sum(1 for item in pending if item.source == "career_ops") >= configured
        return len(pending) >= budget.max_candidate_hits

    def _source_cap_reached() -> bool:
        """Stop JobSpy / Tavily / ATS fetching once discovery or pending is full."""
        return _pending_cap_reached() or _discovery_cap_reached()

    def _ingest_cap_reached() -> bool:
        if budget.unlimited:
            return False
        return report.ingested_new >= budget.target_new_ingests

    def _track_sources(url: str, source: str) -> None:
        if not url:
            return
        key = _normalize_url_key(url)
        bucket = url_sources.setdefault(key, [])
        if source not in bucket:
            bucket.append(source)

    from openrole.agents.ghost_reposts import load_ghost_repost_index

    ghost_index = load_ghost_repost_index()

    def _consider(parsed, *, source: str, search_term: str | None) -> None:
        if _discovery_cap_reached() or _pending_cap_reached(for_career_ops=source == "career_ops"):
            return
        report.discovered += 1
        url = (parsed.source_url or parsed.apply_url or "").strip()
        keys = posting_keys(parsed.source_url, parsed.apply_url)
        if any(
            should_skip_scout_candidate(
                url=known_url,
                title=parsed.title,
                company=parsed.company_name,
                skip_index=skip_index,
            )
            for known_url in (parsed.source_url, parsed.apply_url)
            if known_url
        ):
            report.skipped_already_seen += 1
            if url and not dry_run:
                payload = parsed.raw_payload or {}
                evidence = resighted_urls.setdefault(url, {})
                if payload.get("source_job_description"):
                    evidence["source_job_description"] = payload["source_job_description"]
                    evidence["source_job_is_mirror"] = parsed.source_platform in JOB_BOARD_PLATFORMS
                    if parsed.source_platform in {"greenhouse", "lever", "ashby", "workday"}:
                        evidence["source_job_employer_verified"] = True
                    if payload.get("source_job_locations"):
                        evidence["source_job_locations"] = payload["source_job_locations"]
            return
        if role_key_for(parsed.company_name, parsed.title) in applied_roles:
            # Same title at the same company as a role she already applied to
            # (Scale AI listed "Software Engineer - New Grad" under a second ID).
            report.skipped_already_applied += 1
            return
        is_new_posting = not keys or keys.isdisjoint(seen_posting_keys)
        seen_posting_keys.update(keys)
        prior_url = next(
            (pending_urls_by_key[key] for key in sorted(keys) if key in pending_urls_by_key),
            None,
        )
        if prior_url is not None:
            _track_sources(prior_url, source)
            pending_urls_by_key.update(dict.fromkeys(keys, prior_url))
            report.skipped_already_seen += 1
            return

        pre = evaluate_scout_job(
            parsed,
            profile=profile,
            search_term=search_term,
            settings=settings,
            skip_opt=True,
            ghost_index=ghost_index,
        )
        if not pre.passed:
            _record_filter_skip(report, pre.reject_reason)
            return
        if is_new_posting:
            # Only postings that pass the free title/role/freshness checks use
            # the discovery budget: whole company boards (sales, HR, ...) used
            # to exhaust it before JobSpy even ran.
            report.discovery_budget_used += 1

        _track_sources(url, source)
        pending_urls_by_key.update(dict.fromkeys(keys, url))
        pending.append(
            PendingScoutJob(parsed=parsed, source=source, search_term=search_term)
        )

    def _run_career_ops_merge() -> None:
        nonlocal scout_merge_meta
        if not use_career_ops:
            return
        _progress("career-ops: dual-scout merge (portal scan / pipeline files)…")
        from openrole.agents.scout_merge import (
            hit_to_parsed_job,
            merge_scout_hits,
            rank_career_ops_hits,
        )
        from openrole.integrations.career_ops_bridge import (
            CareerOpsBridgeError,
            fetch_career_ops_scout_hits,
        )

        try:
            configured_cap = int(settings.scout_career_ops_max_merge)
            # 0 = unlimited (still bounded by fetch + pending prepare later).
            keep_n = None if configured_cap <= 0 else max(1, configured_cap)
            fetch_n = None if keep_n is None else max(keep_n * 2, keep_n)
            co_raw, co_notes = fetch_career_ops_scout_hits(
                invoke_scan=bool(settings.scout_career_ops_invoke_scan),
                scan_timeout_s=float(settings.scout_career_ops_scan_timeout_s),
                dry_run=True,
                max_hits=fetch_n,
            )
            for note in co_notes:
                report.warnings.append(f"career-ops: {note}")

            ranked_co = rank_career_ops_hits(
                co_raw,
                profile=profile,
                search_term=terms[0] if terms else None,
                keep_n=keep_n if keep_n is not None else len(co_raw),
            )
            openrole_norm = [
                {
                    "url": (item.parsed.source_url or item.parsed.apply_url or ""),
                    "company": item.parsed.company_name or "",
                    "title": item.parsed.title or "",
                    "source": item.source,
                    "sources": url_sources.get(
                        _normalize_url_key(
                            (item.parsed.source_url or item.parsed.apply_url or "").strip()
                        ),
                        [item.source],
                    ),
                }
                for item in pending
            ]
            merge_payload = merge_scout_hits(
                openrole_norm,
                ranked_co,
                keep_n=keep_n if keep_n is not None else max(len(openrole_norm) + len(ranked_co), 1),
                profile=profile,
                search_term=terms[0] if terms else None,
            )
            scout_merge_meta = merge_payload.model_dump(mode="json")
            report.scout_merge = scout_merge_meta
            _progress(
                f"career-ops: {merge_payload.career_ops_count} portal hit(s) → "
                f"kept {merge_payload.kept_n} after merge"
            )

            for hit in ranked_co:
                if _discovery_cap_reached() or _pending_cap_reached(for_career_ops=True):
                    break
                parsed = hit_to_parsed_job(hit)
                _consider(
                    parsed,
                    source="career_ops",
                    search_term=terms[0] if terms else None,
                )
        except CareerOpsBridgeError as exc:
            errors.append(f"career-ops scout merge: {exc}")
            _progress(f"career-ops scout merge skipped: {exc}")
        except Exception as exc:
            errors.append(f"career-ops scout merge: {exc}")
            _progress(f"career-ops scout merge failed: {exc}")

    _progress(
        f"Budget: {'unlimited (soft-capped)' if budget.unlimited else f'target {budget.target_new_ingests} new roles'} · "
        f"inspect ≤{budget.max_discovery} new postings · "
        f"consider ≤{budget.max_raw_discovery} raw hits · LLM prepare ≤{budget.max_llm_prepare}"
    )

    # career-ops first so portal hits aren't crowded out by ATS/JobSpy caps.
    _run_career_ops_merge()

    if (include_ats_boards or include_career_sites) and not _source_cap_reached():
        def _board_metadata(company: Company) -> dict[str, Any]:
            metadata = dict(company.metadata_json or {})
            if not include_ats_boards:
                return {"careers_url": metadata.get("careers_url")}
            if not include_career_sites:
                metadata.pop("careers_url", None)
            return metadata

        board_companies = [
            company for company in all_companies
            if company_has_ats_metadata(_board_metadata(company))
        ]
        to_scout, skipped_rot, ats_stale = select_companies_for_ats_scout(
            board_companies,
            max_per_run=company_cap_override or budget.max_ats_companies,
            min_hours_between=company_cooldown_hours,
            groups=group_set or None,
        )
        report.companies_skipped_rotation = skipped_rot
        report.companies_scouted_ats = len(to_scout)
        if ats_stale:
            _progress(
                f"ATS boards: all {skipped_rot} on cooldown — scanning {len(to_scout)} stalest…"
            )
        elif to_scout:
            _progress(
                f"ATS boards: {len(to_scout)} companies ({skipped_rot} on cooldown)…"
            )
        elif skipped_rot:
            _progress(f"ATS boards: all {skipped_rot} on cooldown — none to scan")
        else:
            _progress("ATS boards: no scout targets configured")

        from openrole.util.parallel import parallel_map

        snapshots = [
            (c.id, c.name, c.domain, _board_metadata(c)) for c in to_scout
        ]
        if snapshots:
            _progress(f"ATS boards: fetching {len(snapshots)} board(s) in parallel…")

        def _fetch_board(item):
            _company, name, domain, meta = item
            # Hard cap so one hung HTTPS call cannot freeze the scout.
            return run_bounded(
                lambda: discover_from_company_metadata(
                    company_name=name,
                    domain=domain,
                    metadata=meta,
                ),
                45.0,
            )

        # Fetch using snapshots before opening any write transaction.
        boards = parallel_map(
            _fetch_board,
            snapshots,
            max_workers=6,
            on_error=lambda item, exc: exc,
            thread_name_prefix="ats-board",
        )
        for (company_id, name, _domain, _meta), discovered in zip(snapshots, boards):
            if _source_cap_reached():
                break
            if isinstance(discovered, Exception):
                errors.append(f"ATS/careers {name}: {discovered}")
                _progress(f"ATS boards: {name} failed — {discovered}")
                continue
            if discovered is None:
                errors.append(f"ATS/careers {name}: timed out after 45s")
                _progress(f"ATS boards: {name} timed out — skipping")
                continue
            try:
                board_limit = (
                    max(budget.max_jobs_per_ats_board, 120)
                    if group_set
                    else budget.max_jobs_per_ats_board
                )
                matches = select_jobs_matching_terms(discovered, terms, limit=board_limit * 6)

                def _board_rank(job) -> tuple[int, int]:
                    assessment = assess_shortlist(
                        title=job.title, description=job.description, locations=job.locations,
                        raw=job.raw_payload, settings=settings, source_platform=job.source_platform,
                    )
                    original, _ = source_description(job.description, job.raw_payload)
                    fit = score_fit(job.model_copy(update={"description": original}))
                    return SHORTLIST_ORDER[assessment.status], -fit.score

                ranked = sorted(matches, key=_board_rank)
                _progress(f"ATS boards: {name} → {len(ranked)} postings to check")
                board_start = len(pending)
                for parsed in ranked:
                    if _source_cap_reached():
                        break
                    if len(pending) - board_start >= board_limit:
                        break
                    source = (
                        "careers_url" if parsed.source_platform == "careers_page" else "ats_board"
                    )
                    _consider(parsed, source=source, search_term=terms[0] if terms else None)
                if not dry_run:
                    with session_scope() as session:
                        company = session.get(Company, company_id)
                        if company is not None:
                            mark_company_scouted(company)
            except Exception as exc:
                errors.append(f"ATS/careers {name}: {exc}")
                _progress(f"ATS boards: {name} failed — {exc}")


    if use_tavily and not _source_cap_reached():
        from openrole.tools.web_search import is_configured as tavily_ready

        if tavily_ready():
            from openrole.agents.scout_rotation import select_companies_for_tavily_scout
            from openrole.agents.tavily_job_discovery import discover_jobs_via_tavily

            tavily_cap = company_cap_override or budget.max_tavily_companies
            tavily_pool = all_companies
            if tavily_company_only:
                # Boards with a Greenhouse/Lever/Ashby token are already fetched above.
                tavily_pool = [
                    company
                    for company in all_companies
                    if not company_has_ats_metadata(company.metadata_json)
                ]
                tavily_cap = max(1, len(tavily_pool)) if tavily_pool else 0
            tavily_cos, tavily_skipped, tavily_stale = select_companies_for_tavily_scout(
                tavily_pool,
                max_per_run=tavily_cap or budget.max_tavily_companies,
                min_hours_between=company_cooldown_hours,
                groups=group_set or None,
            )
            report.companies_scouted_tavily = len(tavily_cos)
            report.companies_skipped_tavily_rotation = tavily_skipped
            if tavily_stale:
                _progress(
                    f"Tavily: all {tavily_skipped} on cooldown — searching {len(tavily_cos)} stalest…"
                )
            else:
                _progress(
                    f"Tavily: {len(tavily_cos)} companies ({tavily_skipped} on rotation cooldown)…"
                )
            try:
                tavily_hits, tavily_warnings = discover_jobs_via_tavily(
                    search_terms=tavily_search_terms or terms,
                    companies=tavily_cos,
                    settings=settings,
                    max_companies=max(1, len(tavily_cos)) if group_set else budget.max_tavily_companies,
                    max_total_hits=budget.max_tavily_url_hits,
                    max_results_per_query=budget.max_tavily_results_per_query,
                    compact_queries=budget.use_compact_tavily_queries,
                    company_only=tavily_company_only,
                    on_progress=_progress,
                )
                _progress(f"Tavily: {len(tavily_hits)} candidate URL(s)")
                report.warnings.extend(tavily_warnings[:8])
                for th in tavily_hits:
                    if _source_cap_reached():
                        break
                    _consider(
                        th.parsed,
                        source=th.source,
                        search_term=th.search_term,
                    )
                tavily_ids = [c.id for c in tavily_cos if c.id]
                if tavily_ids and not dry_run:
                    with session_scope() as session:
                        for cid in tavily_ids:
                            db_co = session.get(Company, cid)
                            if db_co is not None:
                                mark_company_tavily_scouted(db_co)
            except Exception as exc:
                errors.append(f"Tavily job discovery: {exc}")
        else:
            errors.append("Tavily not configured — set TAVILY_API_KEY for ATS/careers job search.")


    if sites and not _source_cap_reached():
        from openrole.util.parallel import parallel_map

        import threading

        site_label = "+".join(sites)
        max_age_days = int(settings.scout_max_age_days or 0)
        hours_old = (max_age_days * 24) if max_age_days > 0 else None
        # One subprocess per (term, site). Indeed answers in ~1 s with full
        # descriptions; LinkedIn takes ~17 s for 15 listings and throttles
        # parallel scrapes. Sharing one 30 s call per term meant every
        # LinkedIn stall also threw away that term's Indeed results (scout #4:
        # all terms timed out). LinkedIn now runs 2 at a time on the top terms.
        linkedin_terms = list(terms)[:8]
        tasks = [(term, site) for site in sites if site != "linkedin" for term in terms]
        if "linkedin" in sites:
            tasks += [(term, "linkedin") for term in linkedin_terms]
        linkedin_slots = threading.BoundedSemaphore(2)
        _progress(f"JobSpy ({site_label}): {len(tasks)} searches…")

        def _search(task: tuple[str, str]):
            # Listing data only for LinkedIn; thin descriptions are re-fetched
            # later, only for postings that pass the title-level checks.
            term, site = task
            if site == "linkedin":
                with linkedin_slots:
                    return jobspy_client.search_jobs_bounded(
                        timeout_s=45.0,
                        search_term=term,
                        location=loc,
                        sites=(site,),
                        results_wanted=min(int(budget.jobspy_results_per_term), 15),
                        fetch_descriptions=False,
                        hours_old=hours_old,
                    )
            return jobspy_client.search_jobs_bounded(
                timeout_s=25.0,
                search_term=term,
                location=loc,
                sites=(site,),
                results_wanted=budget.jobspy_results_per_term,
                fetch_descriptions=False,
                hours_old=hours_old,
            )

        results = parallel_map(
            _search,
            tasks,
            max_workers=6,
            on_error=lambda task, exc: exc,
            thread_name_prefix="jobspy",
        )
        timeouts: dict[str, int] = {}
        for (term, site), parsed_jobs in zip(tasks, results):
            if isinstance(parsed_jobs, Exception):
                errors.append(f"JobSpy {site} '{term}': {parsed_jobs}")
                continue
            if parsed_jobs is None:
                timeouts[site] = timeouts.get(site, 0) + 1
                errors.append(f"JobSpy {site} '{term}' timed out")
                continue
            _progress(f"JobSpy ({site}): {len(parsed_jobs)} hit(s) for «{term}»")
            for parsed in parsed_jobs:
                if _source_cap_reached():
                    break
                _consider(parsed, source=f"jobspy_{site}", search_term=term)
        for site, n in timeouts.items():
            if n >= 3:
                _progress(f"JobSpy: {n} {site} searches timed out; the board may be rate-limiting.")


    if include_handshake and not _source_cap_reached():
        from openrole.scrapers.daemon_manager import managed_daemons
        from openrole.scrapers.handshake_client import (
            HandshakeNotConfiguredError,
            handshake_ready,
            search_handshake_jobs,
        )

        if not handshake_ready():
            msg = "Handshake skipped — log in via sidebar or run handshake_login.py"
            errors.append(msg)
            _progress(msg)
        else:
            per_term = budget.handshake_results_per_term
            try:
                with managed_daemons("handshake"):
                    for term in terms:
                        if _source_cap_reached():
                            break
                        _progress(f"Handshake: searching «{term}»…")
                        try:
                            hs_jobs, hs_diag = search_handshake_jobs(
                                keywords=term,
                                location=loc if loc != "United States" else None,
                                max_pages=1,
                                max_jobs=per_term,
                                fetch_details=False,
                            )
                            if hs_jobs:
                                _progress(f"Handshake: {len(hs_jobs)} hit(s) for «{term}»")
                            elif hs_diag:
                                _progress(f"Handshake: 0 hits for «{term}» — {hs_diag}")
                                errors.append(f"Handshake «{term}»: {hs_diag}")
                            else:
                                _progress(f"Handshake: 0 hits for «{term}»")
                            for parsed in hs_jobs:
                                if _source_cap_reached():
                                    break
                                _consider(parsed, source="handshake", search_term=term)
                        except HandshakeNotConfiguredError as exc:
                            errors.append(f"Handshake: {exc}")
                            break
                        except Exception as exc:
                            errors.append(f"Handshake '{term}': {exc}")
            except (OSError, RuntimeError) as exc:
                msg = f"Handshake unavailable: {exc}"
                errors.append(msg)
                _progress(msg)


    if pending:
        if settings.scout_liveness_before_llm:
            from openrole.agents.scout_liveness import filter_expired_ats_pending

            pending, expired_n, live_notes = filter_expired_ats_pending(
                pending, on_progress=_progress
            )
            report.skipped_expired += expired_n
            report.warnings.extend(live_notes[:4])

    if pending:
        if len(pending) > budget.max_llm_prepare:
            _progress(
                f"Prepare capped at {budget.max_llm_prepare} of {len(pending)} candidates for LLM…"
            )
            pending = pending[: budget.max_llm_prepare]
        _progress(
            f"Prepare: {len(pending)} candidate(s) — refetch thin JDs + parallel LLM enrich…"
        )
        try:
            batch_result = batch_prepare_scout_jobs(
                pending,
                batch_size=settings.scout_ingestion_batch_size,
                on_progress=_progress,
            )
            report.scout_llm_enriched = batch_result.llm_jobs
            report.scout_llm_batches = batch_result.llm_batches
            prepared_rows = batch_result.prepared
        except Exception as exc:
            errors.append(f"Scout batch prepare: {exc}")
            _progress(f"Prepare failed ({exc}) — scoring candidates without LLM enrich…")
            prepared_rows = [(item.parsed, [], item.source, item.search_term) for item in pending]

        for parsed, prep_warnings, source, search_term in prepared_rows:
            report.warnings.extend(prep_warnings[:2])
            verdict = evaluate_scout_job(
                parsed,
                profile=profile,
                search_term=search_term,
                settings=settings,
                ghost_index=ghost_index,
            )
            if not verdict.passed:
                _record_filter_skip(report, verdict.reject_reason)
                continue
            hits.append(
                ScoutHit(
                    parsed=parsed,
                    source=source,
                    relevance_score=verdict.relevance_score,
                    search_term=search_term,
                    role_families=list(verdict.role_families),
                    opt_status=verdict.opt_status,
                    shortlist=verdict.shortlist,
                )
            )
    report.errors = errors

    best_by_url: dict[str, ScoutHit] = {}
    for hit in hits:
        url = hit.parsed.source_url
        if not url:
            continue
        prev = best_by_url.get(url)
        if prev is None or hit.relevance_score > prev.relevance_score:
            best_by_url[url] = hit

    ingested_rows: list[dict[str, Any]] = []
    top_hits: list[dict[str, Any]] = []
    thin_jd_ids: list[str] = []

    ranked_hits = sorted(
        best_by_url.values(),
        key=lambda hit: (
            SHORTLIST_ORDER[(hit.shortlist or {}).get("status", "needs_evidence")], -hit.relevance_score,
        ),
    )
    for hit in ranked_hits:
        if _ingest_cap_reached():
            break
        if hit.relevance_score < min_relevance:
            report.skipped_low_score += 1
            continue

        scout_meta = {
            "run_id": run_id,
            "last_seen_at": started.isoformat(),
            "source": hit.source,
            "sources": url_sources.get(
                _normalize_url_key((hit.parsed.source_url or "").strip()),
                [hit.source],
            ),
            "search_term": hit.search_term,
            "relevance_score": hit.relevance_score,
            "role_families": hit.role_families,
            "opt_status": hit.opt_status,
            "shortlist": hit.shortlist,
            "opt_needs_verification": hit.opt_status == "unknown",
            "resume_label": profile.get("selected_resume_label"),
            "discovered_at": started.isoformat(),
        }
        from openrole.tools.posting_dates import freshness_meta

        scout_meta.update(freshness_meta(hit.parsed.posted_at))
        ghost_hit = ghost_index.match(
            company=hit.parsed.company_name,
            title=hit.parsed.title,
            url=hit.parsed.source_url or hit.parsed.apply_url,
        )
        if ghost_hit:
            scout_meta["repost_count"] = ghost_hit.get("repost_count")
        if scout_merge_meta and "career_ops" in scout_meta["sources"]:
            scout_meta["scout_merge"] = {
                "kept_n": scout_merge_meta.get("kept_n"),
                "merged_count": scout_merge_meta.get("merged_count"),
                "merged_at": scout_merge_meta.get("merged_at"),
            }

        try:
            original, _ = source_description(hit.parsed.description, hit.parsed.raw_payload)
            _fit = score_fit(hit.parsed.model_copy(update={"description": original}))
            scout_meta["fit"] = {
                "score": _fit.score,
                "family": _fit.family,
                "reasons": _fit.reasons,
                "reject_reason": _fit.reject_reason,
                "scored_at": started.isoformat(),
            }
        except Exception:  # noqa: BLE001
            pass

        if dry_run:
            report.ingested_new += 1
            top_hits.append(_hit_summary(hit, job_id=None))
            continue

        role_key = (
            (hit.parsed.company_name or "").strip().lower(),
            " ".join((hit.parsed.title or "").lower().split()),
        )
        first = ingested_roles.get(role_key)
        if first is not None and _same_role_other_location(first, hit.parsed):
            # One role posted once per location (Palantir listed a new-grad role
            # three times): keep one job, add the locations, remember the URL so
            # later runs skip it too. Distinct postings with a different JD or
            # the same location still become their own jobs.
            try:
                from openrole.agents.scout_intelligence import record_duplicate_cluster
                from openrole.db.repository import add_job_locations

                add_job_locations(first["job_id"], hit.parsed.locations or [])
                first["locations"].update(hit.parsed.locations or [])
                record_duplicate_cluster(
                    company=hit.parsed.company_name or "",
                    title=hit.parsed.title or "",
                    kept_url=first["url"],
                    dropped_urls=[hit.parsed.source_url or ""],
                    note="same role posted per location (scout merge)",
                    block_title=False,
                )
            except Exception:  # noqa: BLE001
                pass
            report.skipped_already_seen += 1
            continue

        try:
            job, company, is_new = save_scout_discovered_job(hit.parsed, scout_meta=scout_meta)
        except Exception as exc:  # noqa: BLE001
            # One bad posting used to abort an hours-long scout with no log entry.
            errors.append(f"save {hit.parsed.company_name} · {hit.parsed.title}: {exc}")
            continue
        if is_new:
            report.ingested_new += 1
            new_job_ids.append(job.id)
            if jd_missing(hit.parsed.description):
                thin_jd_ids.append(job.id)
            ingested_roles.setdefault(
                role_key,
                {
                    "job_id": job.id,
                    "url": hit.parsed.source_url or "",
                    "words": _jd_words(hit.parsed.description),
                    "locations": set(hit.parsed.locations or []),
                },
            )
        else:
            report.updated_existing += 1
        row = job_to_tracker_row(job, company_name=company.name)
        from openrole.db.repository import get_job_notion_page_id

        notion_pid = get_job_notion_page_id(job)
        if notion_pid:
            row["notion_page_id"] = notion_pid
        ingested_rows.append(row)
        top_hits.append(_hit_summary(hit, job_id=job.id))

        if run_resume_analysis and should_run_resume_analysis(
            hit.relevance_score, threshold=resume_threshold
        ):
            try:
                from openrole.agents.resume_optimizer import optimize_resume_for_job

                optimize_resume_for_job(
                    job_id=job.id,
                    resume_label=profile.get("selected_resume_label"),
                )
                report.resume_scored += 1
            except Exception as exc:
                report.warnings.append(f"Resume analysis {job.title}: {exc}")

    report.top_hits = top_hits[:25]

    if thin_jd_ids:
        # Handshake often returns a placeholder instead of the posting. Look the
        # role up on the company's own Greenhouse / Ashby / Lever board.
        _progress(f"Looking up {len(thin_jd_ids)} missing description(s) on company job boards…")
        from openrole.agents.jd_enrich import enrich_job_description
        from openrole.db.models import Job
        from openrole.util.parallel import parallel_map

        def _enrich(job_id: str) -> str:
            with session_scope() as session:
                job_row = session.get(Job, job_id)
                status = enrich_job_description(session, job_row).get("status") if job_row else "gone"
                session.commit()
                return str(status)

        statuses = parallel_map(
            _enrich, thin_jd_ids[:60], max_workers=6, on_error=lambda _j, _e: "error", thread_name_prefix="scout-jd"
        )
        report.jd_recovered = sum(1 for st in statuses if st == "enriched")
        report.jd_missing = len(thin_jd_ids) - report.jd_recovered
        _progress(f"Descriptions: {report.jd_recovered} recovered, {report.jd_missing} still missing")

    if resighted_urls:
        # Known roles the scout found again are still open: keep them fresh for
        # Autopilot (which ranks by last-seen, not first-saved).
        try:
            from openrole.db.repository import touch_jobs_last_seen

            touch_jobs_last_seen(resighted_urls, seen_at=started)
        except Exception as exc:  # noqa: BLE001
            report.warnings.append(f"last-seen update: {exc}")

    if not dry_run:
        # Re-read the best open roles from their employer boards: live ones stay
        # fresh for Autopilot and the shortlist gate gets the original requirements.
        try:
            from openrole.agents.source_refresh import refresh_open_jobs

            refreshed = refresh_open_jobs()
            if refreshed:
                _progress(f"Employer boards re-read: {refreshed}")
        except Exception as exc:  # noqa: BLE001
            report.warnings.append(f"employer re-read: {exc}")
        # Job-board copies with no employer link (Handshake, LinkedIn): find the
        # same role on the employer's own board or careers site.
        try:
            from openrole.agents.source_refresh import recover_board_copies

            per_run = get_settings().employer_search_per_run
            if per_run > 0:
                recovered = recover_board_copies(limit=per_run)
                if recovered:
                    _progress(f"Employer postings found for board copies: {recovered}")
        except Exception as exc:  # noqa: BLE001
            report.warnings.append(f"employer search: {exc}")
        # Keep the board to roles that fit (after the employer search, which can verify roles):
        # one undoable batch, see openrole.agents.role_cleanup.
        if get_settings().scout_auto_clean:
            try:
                from openrole.agents.role_cleanup import auto_clean

                cleaned = auto_clean()
                if cleaned["archived"]:
                    note = (
                        f"Archived {cleaned['archived']} role(s) that don't fit {cleaned['by_reason']} "
                        f"(undo: scripts/archive_irrelevant_roles.py --undo {cleaned['batch']})"
                    )
                    _progress(note)
                    report.warnings.append(note)
            except Exception as exc:  # noqa: BLE001
                report.warnings.append(f"auto-clean: {exc}")
        # Qualify-score the new roles (fit 1-5 + report) so the Jobs list can sort by it;
        # roles the archive rules just removed are skipped.
        if get_settings().scout_auto_evaluate and new_job_ids:
            try:
                from openrole.agents.job_evaluate import evaluate_many, roles_to_evaluate

                to_score = roles_to_evaluate(new_job_ids)
                if to_score:
                    _progress(f"Qualify: scoring {len(to_score)} new role(s)…")
                    scored = evaluate_many(to_score, on_progress=_progress, progress_every=25)
                    report.evaluated = scored["scored"]
                    note = (
                        f"Qualify: scored {scored['scored']} new role(s), "
                        f"{scored['strong']} at 4.0+, {scored['dealbreakers']} with a dealbreaker"
                    )
                    if scored["failed"]:
                        note += f"; {scored['failed']} failed (batch_evaluate_jobs.py retries)"
                        report.warnings.append(note)
                    _progress(note)
            except Exception as exc:  # noqa: BLE001
                report.warnings.append(f"qualify: {exc}")
        # Promote employers behind strong roles; pause boards whose roles keep failing.
        if settings.scout_company_radar and not group_set:
            try:
                from openrole.agents.company_radar import update_company_list

                changes = update_company_list(on_progress=_progress)
                report.companies_paused = changes["paused"]
            except Exception as exc:  # noqa: BLE001
                report.warnings.append(f"company list: {exc}")

    do_notion = sync_notion if sync_notion is not None else notion_configured()
    do_sheets = sync_sheets if sync_sheets is not None else True

    if ingested_rows and not dry_run:
        if do_notion and notion_configured():
            notion_result = sync_tracker_rows_to_notion(ingested_rows)
            report.notion_synced = notion_result.get("synced", 0)
            if notion_result.get("errors"):
                report.warnings.extend(notion_result["errors"][:5])
            for item in notion_result.get("page_ids") or []:
                jid, pid = item.get("job_id"), item.get("page_id")
                if jid and pid:
                    with session_scope() as session:
                        set_job_notion_page_id(session, jid, pid)
        if do_sheets:
            sheets_result = sync_tracker_rows_to_sheets(ingested_rows)
            report.sheets_synced = sheets_result.get("synced", 0)
            if sheets_result.get("sheets_error"):
                report.warnings.append(str(sheets_result["sheets_error"]))
        else:
            upsert_tracker_rows_to_csv(ingested_rows)

    report.finished_at = datetime.now(timezone.utc)
    report.stopped_at_budget = (
        _source_cap_reached() or _ingest_cap_reached()
    )
    from openrole.llm.tracking import format_llm_activity

    _progress(
        f"Done — {'would save' if dry_run else 'saved'} "
        f"{report.ingested_new}/{budget.target_new_ingests}, "
        f"inspected {report.discovery_budget_used}/{budget.max_discovery} new "
        f"from {report.discovered} raw hits, "
        f"{format_llm_activity(f'enriched {report.scout_llm_enriched} job(s)', ingestion=True)}"
    )

    from openrole.scheduler.scout_log import append_scout_run

    if not dry_run:
        append_scout_run(report.to_dict(), trigger=trigger)
        try:
            from openrole.vault.sync import trigger_vault_export

            trigger_vault_export(global_refresh=True, debounce=True)
        except Exception:
            pass
    return report


def _record_filter_skip(report: ScoutRunReport, reason: RejectReason | None) -> None:
    if reason == RejectReason.NOT_SOFTWARE:
        report.skipped_not_software += 1
    elif reason == RejectReason.RESUME_MISMATCH:
        report.skipped_resume_mismatch += 1
    elif reason == RejectReason.ROLE_MISMATCH:
        report.skipped_role_mismatch += 1
    elif reason == RejectReason.EXPERIENCE_MISMATCH:
        report.skipped_experience_mismatch += 1
    elif reason == RejectReason.FIT_MISMATCH:
        report.skipped_fit_mismatch += 1
    elif reason in (RejectReason.OPT_INELIGIBLE, RejectReason.OPT_UNKNOWN):
        report.skipped_opt += 1
    elif reason == RejectReason.STALE:
        report.skipped_stale += 1
    elif reason == RejectReason.START_MISMATCH:
        report.skipped_start += 1
    elif reason == RejectReason.GHOST_REPOST:
        report.skipped_ghost += 1
    elif reason == RejectReason.EXPIRED:
        report.skipped_expired += 1
    elif reason == RejectReason.LISTING_PAGE:
        report.skipped_listing += 1
    elif reason == RejectReason.NO_DESCRIPTION:
        report.skipped_no_description += 1


def _hit_summary(hit: ScoutHit, *, job_id: str | None) -> dict[str, Any]:
    return {
        "job_id": job_id,
        "title": hit.parsed.title,
        "company": hit.parsed.company_name,
        "url": hit.parsed.source_url,
        "score": hit.relevance_score,
        "matched": ",".join(hit.role_families or []),
        "opt": hit.opt_status,
        "shortlist": hit.shortlist,
        "source": hit.source,
        "search_term": hit.search_term,
    }


from openrole.db.repository import load_applied_role_keys, role_key_for  # noqa: E402


def _jd_words(text: str | None) -> set[str]:
    return set(re.findall(r"[a-z0-9]{3,}", (text or "")[:3000].lower()))


def _same_role_other_location(first: dict, parsed) -> bool:
    """Same JD (word overlap >= 85%) and at least one location not seen yet."""
    new_locs = set(parsed.locations or [])
    if not new_locs or new_locs <= first["locations"]:
        return False
    a, b = first["words"], _jd_words(parsed.description)
    if not a or not b:
        return False
    return len(a & b) / len(a | b) >= 0.85


def run_job_scout(**kwargs) -> ScoutRunReport:
    """Discover jobs, filter by fit, score, ingest.

    Crashed runs used to leave no scout-log entry, hiding failures; they now
    log a failed run before re-raising.
    """
    try:
        return _run_job_scout_impl(**kwargs)
    except Exception as exc:
        if kwargs.get("dry_run"):
            raise
        try:
            from datetime import datetime, timezone

            from openrole.scheduler.scout_log import append_scout_run

            append_scout_run(
                {
                    "status": "failed",
                    "errors": [f"{type(exc).__name__}: {exc}"],
                    "finished_at": datetime.now(timezone.utc).isoformat(),
                },
                trigger=str(kwargs.get("trigger") or "manual"),
            )
        except Exception:  # noqa: BLE001
            pass
        raise
