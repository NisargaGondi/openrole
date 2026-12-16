"""People discovery nodes."""

from __future__ import annotations

from sqlalchemy import select

from openrole.agents.pipeline_progress import progress_entry, stamp
from openrole.api.activity_store import log as act_log
from openrole.agents.people_discovery import (
    PeopleDiscoveryError,
    extract_context_for_job,
    location_target_from_dict,
    location_target_to_dict,
    rank_people_candidates,
    validate_and_finalize_contacts,
)
from openrole.agents.person_research import dedupe_contacts_for_research
from openrole.config import get_settings
from openrole.db.models import Job
from openrole.db.repository import list_contacts_for_job, save_discovered_contacts
from openrole.db.session import session_scope
from openrole.graph.state import OpenRoleState
from openrole.schemas.contact import DiscoveredContact
from openrole.schemas.job_context import JobSearchContext
from openrole.schemas.pipeline import PipelineOptions


def extract_context_node(state: OpenRoleState) -> dict:
    job_id = state.get("job_id")
    if not job_id:
        return {"errors": ["job_id required for people discovery"]}
    try:
        ctx, loc, warnings = extract_context_for_job(job_id)
        return {
            "search_context": ctx.model_dump(),
            "location_target": location_target_to_dict(loc),
            "pipeline_stage": "context_extracted",
            "stages_completed": ["extract_context"],
            "warnings": warnings,
            **progress_entry("Extracted job department + location context"),
        }
    except PeopleDiscoveryError as exc:
        return {"errors": [str(exc)]}


def discover_candidates_node(state: OpenRoleState) -> dict:
    job_id = state.get("job_id")
    raw_ctx = state.get("search_context")
    raw_loc = state.get("location_target")
    if not job_id or not raw_ctx or not raw_loc:
        return {"errors": ["Missing job_id or search context"]}
    try:
        ctx = JobSearchContext.model_validate(raw_ctx)
        loc = location_target_from_dict(raw_loc)
        opts = PipelineOptions.from_state(state.get("pipeline_options"))
        settings = get_settings()
        include_cs = opts.include_careershift or settings.careershift_people_pipeline
        sources = ["Tavily"]
        if include_cs:
            sources.append("CareerShift")
        if settings.apollo_enabled:
            sources.append("Apollo")
        source_label = " + ".join(sources)
        progress_lines: list[str] = []

        def on_progress(message: str) -> None:
            progress_lines.append(message)
            act_log(message, job_id=job_id, step="people", icon="dot")

        on_progress(stamp(f"Discovering people ({source_label})"))
        candidates, domain, company_name, source_warnings = rank_people_candidates(
            job_id,
            search_context=ctx,
            location_target=loc,
            include_careershift=include_cs,
            on_progress=on_progress,
        )
        on_progress(stamp(f"Discovery complete — {len(candidates)} ranked candidate(s)"))
        if not candidates:
            source_warnings.append("No verified matches from the configured people sources.")
        return {
            "_live_progress": True,
            "contact_candidates": [c.model_dump(mode="json") for c in candidates],
            "company_domain": domain,
            "company": {"name": company_name},
            "pipeline_stage": "candidates_ranked",
            "stages_completed": ["discover_candidates"],
            "warnings": source_warnings,
            "progress_log": progress_lines,
        }
    except PeopleDiscoveryError as exc:
        return {"errors": [str(exc)]}


def validate_contacts_node(state: OpenRoleState) -> dict:
    raw_candidates = state.get("contact_candidates") or []
    raw_ctx = state.get("search_context")
    raw_loc = state.get("location_target")
    domain = state.get("company_domain") or ""
    if not raw_ctx or not raw_loc:
        return {"errors": ["Missing context for validation"]}
    if not raw_candidates:
        return {
            "contacts": [],
            "errors": ["Tavily and/or CareerShift returned no candidates for this job"],
            "pipeline_stage": "validate_empty",
            **progress_entry("Validation skipped — no candidates"),
        }

    ctx = JobSearchContext.model_validate(raw_ctx)
    loc = location_target_from_dict(raw_loc)
    candidates = [DiscoveredContact.model_validate(c) for c in raw_candidates]
    job = None
    company_name = (state.get("company") or {}).get("name")
    job_id = state.get("job_id")
    if job_id:
        with session_scope() as session:
            job = session.scalar(select(Job).where(Job.id == job_id).limit(1))
    progress = [stamp(f"Validating {len(candidates)} candidate(s) (location + department)")]
    act_log(progress[0], icon="dot")

    def _on_progress(msg: str) -> None:
        progress.append(msg)
        act_log(msg, icon="dot")

    final, validation, val_warnings = validate_and_finalize_contacts(
        candidates,
        search_context=ctx,
        location_target=loc,
        company_domain=domain,
        job=job,
        company_name=company_name,
        apollo_enrich_limit=0,
        guess_emails=True,
        on_progress=_on_progress,
    )
    progress.append(stamp(f"Validation complete — {len(final)} contact(s) passed filters"))
    errors: list[str] = []
    if not final:
        errors.append(
            "No contacts passed location + department validation. "
            "Check job cities and department in the posting."
        )
    return {
        "contacts": [c.model_dump(mode="json") for c in final],
        "validation_result": validation,
        "pipeline_stage": "contacts_validated",
        "stages_completed": ["validate_contacts"],
        "warnings": val_warnings,
        "errors": errors,
        "progress_log": progress,
        "_live_progress": True,
    }


def _warm_contacts_step(job_id: str) -> tuple[list[dict], list[str]]:
    """Recruiters and CMU alumni for this company (best effort, never fails the run)."""
    if not get_settings().warm_contacts_enabled:
        return [], []
    from openrole.agents.warm_contacts import add_warm_contacts

    try:
        result = add_warm_contacts(job_id)
    except Exception as exc:  # noqa: BLE001 - discovery already saved; this is extra
        return [], [f"Recruiter/alumni search failed: {type(exc).__name__}: {str(exc)[:160]}"]
    if result.get("error"):
        return [], [f"Recruiter/alumni search skipped: {result['error']}"]
    lines = []
    if result.get("added") or result.get("linked"):
        names = ", ".join(f"{a['full_name']} ({a['why']})" for a in result["added"][:6])
        lines.append(
            stamp(
                f"Warm paths: {len(result['added'])} new recruiter/alumni contact(s)"
                + (f": {names}" if names else "")
                + (f"; {len(result['linked'])} existing contact(s) linked" if result.get("linked") else "")
            )
        )
        act_log(lines[-1], job_id=job_id, step="people", icon="dot")
    return result.get("added") or [], lines


def persist_contacts_node(state: OpenRoleState) -> dict:
    job_id = state.get("job_id")
    raw = state.get("contacts") or []
    if not job_id or not raw:
        warm, warm_lines = _warm_contacts_step(job_id) if job_id else ([], [])
        if warm:
            return {
                "contact_count": len(warm),
                "contacts": warm,
                "pipeline_stage": "contacts_persisted",
                "stages_completed": ["persist_contacts"],
                "progress_log": warm_lines,
            }
        return {
            "contact_count": 0,
            "pipeline_stage": "persist_skipped",
            **progress_entry("Persist skipped — no contacts to save"),
        }

    contacts = [DiscoveredContact.model_validate(c) for c in raw]
    with session_scope() as session:
        job = session.scalar(select(Job).where(Job.id == job_id).limit(1))
        if job is None or not job.company_id:
            return {"errors": ["Job not found for persist"]}
        saved = save_discovered_contacts(
            session,
            company_id=job.company_id,
            contacts=contacts,
            source_job_id=job_id,
        )
        session.commit()
    warm, warm_lines = _warm_contacts_step(job_id)

    return {
        "progress_log": [stamp(f"Saved {len(saved)} contact(s) to database"), *warm_lines],
        "contact_count": len(saved) + len(warm),
        "contacts": [
            {
                "id": c.id,
                "full_name": c.full_name,
                "title": c.title,
                "email": c.email,
                "linkedin_url": c.linkedin_url,
                "priority_rank": c.priority_rank,
                "priority_reason": c.priority_reason,
            }
            for c in saved
        ]
        + warm,
        "pipeline_stage": "contacts_persisted",
        "stages_completed": ["persist_contacts"],
    }


def prepare_outreach_node(state: OpenRoleState) -> dict:
    """Load top contact IDs for parallel research/draft workers."""
    job_id = state.get("job_id")
    if not job_id:
        return {"errors": ["job_id required for outreach prep"]}

    opts = PipelineOptions.from_state(state.get("pipeline_options"))
    with session_scope() as session:
        job = session.scalar(select(Job).where(Job.id == job_id).limit(1))
        if job is None or not job.company_id:
            return {"errors": ["Job not found for outreach prep"]}
        from openrole.db.models import Outreach, OutreachStatus

        candidates = list_contacts_for_job(
            session,
            company_id=job.company_id,
            source_job_id=job_id,
        )
        # Skip anyone already contacted (sent/replied) — re-drafting them produced
        # second cold emails to the same person.
        handled_statuses = [OutreachStatus.SENT, OutreachStatus.REPLIED]
        if opts.preserve_saved_work:
            handled_statuses.append(OutreachStatus.NO_RESPONSE)
        lookup_ids = [c.id for c in candidates]
        if opts.focus_contact_ids:
            lookup_ids = list({*lookup_ids, *opts.focus_contact_ids})
        contacted = set(
            session.scalars(
                select(Outreach.contact_id).where(
                    Outreach.contact_id.in_(lookup_ids or [""]),
                    Outreach.status.in_(handled_statuses),
                )
            )
        )
        if opts.focus_contact_ids:
            from openrole.db.models import Contact

            rows = list(session.scalars(
                select(Contact).where(
                    Contact.id.in_(opts.focus_contact_ids),
                    Contact.company_id == job.company_id,
                )
            ))
            names = {c.id: c.full_name for c in rows}
            open_ids = [cid for cid in opts.focus_contact_ids if cid in names and cid not in contacted]
            if not open_ids:
                who = next((names[cid] for cid in opts.focus_contact_ids if cid in names), None)
                return {
                    "contact_ids": [],
                    "warnings": [
                        f"{who} already has a sent message for this role." if who
                        else "That person is not a contact at this company."
                    ],
                    "pipeline_stage": "outreach_prep_empty",
                }
            return {
                "contact_ids": open_ids,
                "pipeline_stage": "outreach_prepared",
                "stages_completed": ["prepare_outreach"],
                "progress_log": [stamp(
                    "Research and draft for " + ", ".join(names[cid] for cid in open_ids)
                )],
            }

        skipped_contacted = sum(1 for c in candidates if c.id in contacted)
        fresh = dedupe_contacts_for_research([c for c in candidates if c.id not in contacted])
        # The warmest few reachable people (recruiters, CMU alumni, hiring managers) per role;
        # the rest wait until those drafts are sent or deleted. See agents/draft_budget.py.
        # People already drafted stay in: a retry fills their missing channel and the drafting
        # step keeps their saved drafts (preserve_saved_work).
        from openrole.agents.draft_budget import choose_people

        contacts, budget = choose_people(session, job_id, fresh, limit=opts.research_limit)

    if not contacts and budget["pending"]:
        return {
            "contact_ids": [],
            "warnings": [
                f"Drafts already wait for {budget['pending']} people at this role. "
                f"Send or delete them to draft the next {budget['waiting']}."
            ],
            "pipeline_stage": "outreach_prep_waiting",
        }
    if not contacts:
        if fresh:
            reason = (f"None of the {len(fresh)} people found has a working email or LinkedIn URL, "
                      "or LinkedIn shows them at another company.")
        elif skipped_contacted:
            reason = f"Everyone found for this job was already contacted ({skipped_contacted})."
        else:
            reason = "No contacts for this job. Run people discovery first."
        return {
            "contact_ids": [],
            "warnings" if fresh or skipped_contacted else "errors": [reason],
            "pipeline_stage": "outreach_prep_empty",
        }

    out = {
        "contact_ids": [c.id for c in contacts],
        "pipeline_stage": "outreach_prepared",
        "stages_completed": ["prepare_outreach"],
    }
    log = []
    if skipped_contacted:
        log.append(stamp(f"Skipped {skipped_contacted} contact(s) already emailed or messaged"))
    if budget["waiting"]:
        log.append(stamp(
            f"Drafting for the warmest {len(contacts)}; {budget['waiting']} more wait until "
            f"these are sent (up to {budget['per_role']} people per role)"
        ))
    if log:
        out["progress_log"] = log
    return out
