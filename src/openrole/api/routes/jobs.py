"""Jobs CRUD + ingest."""

from __future__ import annotations

import json

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel

from openrole.agents.job_ingestion import JobIngestionError, ingest_job
from openrole.api.activity_store import log as act_log
from openrole.api.serialize import (
    contact_to_dict,
    job_to_dict,
    job_to_list_dict,
    outreach_to_dict,
    pipeline_state_for_job,
)
from openrole.db.models import Contact, JobStatus, Outreach, OutreachStatus
from openrole.db.repository import (
    archive_stale_discovered_jobs,
    batch_pipeline_counts_for_jobs,
    delete_job,
    get_contact_shared_jobs,
    get_job_with_company,
    list_contacts_for_job,
    sibling_contact_ids,
    list_jobs_for_tracker,
    list_outreach_drafts,
    list_visible_jobs_for_company,
    update_job_kanban_column,
    update_job_status,
    sync_kanban_column_from_job,
    resolve_kanban_column,
)
from openrole.db.session import session_scope

router = APIRouter(tags=["jobs"])


class IngestBody(BaseModel):
    job_url: str | None = None
    job_text: str | None = None


class StatusBody(BaseModel):
    status: str


class KanbanBody(BaseModel):
    column: str


class StaleHygieneBody(BaseModel):
    max_age_days: int | None = None


@router.get("/jobs")
def list_jobs(limit: int = 500):
    """Slim job cards for the Jobs, Signal and Analytics lists (full job: GET /jobs/{id})."""
    with session_scope() as session:
        jobs = list_jobs_for_tracker(session, status="all", limit=limit)
        counts = batch_pipeline_counts_for_jobs(session, jobs)
        out = []
        for j in jobs:
            payload = job_to_list_dict(j)
            c = counts.get(j.id) or {}
            sent_email_count = int(c.get("sent_email_count") or 0)
            tracker = dict((j.raw_payload or {}).get("tracker") or {})
            payload["kanban_column"] = resolve_kanban_column(j, sent_email_count=sent_email_count)
            # Zero counts and False flags are left out, like the card's other empty fields.
            for key in ("contact_count", "draft_count"):
                if int(c.get(key) or 0):
                    payload[key] = int(c[key])
            if sent_email_count:
                payload["sent_email_count"] = sent_email_count
            if tracker.get("outreach_sent") or c.get("outreach_sent"):
                payload["outreach_sent"] = True
            out.append(payload)
    # Encoded here: FastAPI's generic encoder walked every value of every card
    # (~0.45 s of a 1.1 s request at 1,700 roles). The cards are plain JSON types.
    body = json.dumps({"jobs": out}, ensure_ascii=False, separators=(",", ":"), default=str)
    return Response(content=body, media_type="application/json")


@router.get("/jobs/{job_id}")
def get_job(job_id: str):
    with session_scope() as session:
        job = get_job_with_company(session, job_id)
        if not job:
            raise HTTPException(404, "Job not found")
        contacts = (
            list_contacts_for_job(session, company_id=job.company_id, source_job_id=job_id)
            if job.company_id
            else []
        )
        drafts = list_outreach_drafts(session, job_id=job_id, limit=50)
        company_jobs = (
            list_visible_jobs_for_company(session, job.company_id)
            if job.company_id
            else []
        )
        job_title_by_id = {j.id: j.title for j in company_jobs}
        contact_by_id = {c.id: c for c in contacts}
        from sqlalchemy import select

        job_payload = job_to_dict(job)
        tracker = (job.raw_payload or {}).get("tracker") or {}
        job_payload["outreach_sent"] = bool(tracker.get("outreach_sent")) or bool(session.scalar(
            select(Outreach.id).where(
                Outreach.job_id == job_id,
                Outreach.status.in_((OutreachStatus.SENT, OutreachStatus.REPLIED, OutreachStatus.NO_RESPONSE)),
            ).limit(1)
        ))
        review = job_payload.get("application_review") or {}
        if job.status.value == "applied" and not job_payload["outreach_sent"] and not review.get("paused"):
            from openrole.agents.networking import contacted_before, recommend

            job_payload["recommended_contact"] = recommend(job, contacts, contacted_before(session)[1])
        draft_payload = []
        for d in drafts:
            c = session.get(Contact, d.contact_id) if d.contact_id else None
            draft_payload.append(outreach_to_dict(d, c or contact_by_id.get(d.contact_id or "")))
        return {
            "job": job_payload,
            "contacts": [
                contact_to_dict(
                    c,
                    override_job_id=job_id,
                    override_job_title=job.title,
                    job_title_by_id=job_title_by_id,
                    shared_jobs=get_contact_shared_jobs(
                        session,
                        c,
                        current_job_id=job_id,
                        job_titles=job_title_by_id,
                    ),
                    sibling_contact_ids=sibling_contact_ids(session, c),
                )
                for c in contacts
            ],
            "drafts": draft_payload,
            "draft_count": len(drafts),
            "pipeline": pipeline_state_for_job(job, contacts, draft_count=len(drafts)),
            "company_jobs": [
                {"id": j.id, "title": j.title, "status": j.status.value if hasattr(j.status, "value") else str(j.status)}
                for j in company_jobs
            ],
        }


@router.post("/jobs/ingest")
def ingest(body: IngestBody):
    act_log("Ingest started…", icon="radar")
    try:
        result = ingest_job(job_url=body.job_url, job_text=body.job_text)
    except JobIngestionError as exc:
        act_log(str(exc), level="err")
        raise HTTPException(400, str(exc)) from exc
    except Exception as exc:
        act_log(f"Ingest failed: {exc}", level="err")
        raise HTTPException(500, f"Ingest failed: {exc}") from exc
    jid = result["job_id"]
    act_log(f"Saved role {jid[:8]}…", level="ok", icon="check")
    with session_scope() as session:
        job = get_job_with_company(session, jid)
        return {"job_id": jid, "job": job_to_dict(job) if job else None}


@router.post("/jobs/hygiene/stale")
def hygiene_stale(body: StaleHygieneBody = StaleHygieneBody()):
    """Archive discovered/researching jobs whose posted date is older than max age.

    Does not touch Applied / Interview / Offer. Unknown posted dates are kept.
    """
    from openrole.config import get_settings

    days = body.max_age_days if body.max_age_days is not None else None
    if days is None:
        days = int(get_settings().scout_max_age_days or 30)
    result = archive_stale_discovered_jobs(max_age_days=int(days))
    archived = int(result.get("archived") or 0)
    if archived:
        act_log(f"Archived {archived} stale discovered role(s)", icon="archive")
    return result


def _refuse_while_running(job_id: str, action: str) -> None:
    from openrole.api.pipeline_run_store import is_running

    if is_running(job_id):
        raise HTTPException(409, f"The pipeline is still running for this role. Pause it before you {action}.")


@router.delete("/jobs/{job_id}")
def remove_job(job_id: str):
    _refuse_while_running(job_id, "remove it")
    with session_scope() as session:
        if not delete_job(session, job_id):
            raise HTTPException(404, "Job not found")
    act_log(f"Removed role {job_id[:8]}…", level="warn")
    try:
        from openrole.vault.sync import trigger_vault_export
        from openrole.vault.export import export_scout_intelligence_note

        export_scout_intelligence_note()
        trigger_vault_export(global_refresh=True, debounce=True)
    except Exception:
        pass
    return {"deleted": True}


@router.patch("/jobs/{job_id}/status")
def patch_status(job_id: str, body: StatusBody):
    from openrole.db.repository import maybe_autoseed_followups

    if body.status in {"archived", "rejected"}:
        _refuse_while_running(job_id, "move it")
    with session_scope() as session:
        try:
            job = update_job_status(session, job_id, JobStatus(body.status))
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        counts = batch_pipeline_counts_for_jobs(session, [job])
        sent_email_count = int((counts.get(job.id) or {}).get("sent_email_count") or 0)
        sync_kanban_column_from_job(session, job, sent_email_count=sent_email_count)
        job = get_job_with_company(session, job_id) or job
        payload = {"job": job_to_dict(job)}
    # After commit — seed follow-ups when newly Applied
    if body.status == "applied":
        seeded = maybe_autoseed_followups(job_id)
        if seeded:
            payload["followups_seeded"] = True
            payload["followups"] = seeded.get("followups")
    return payload


class SubmissionBody(BaseModel):
    outcome: str  # "applied": it went through; "not_submitted": it didn't


@router.post("/jobs/{job_id}/submission")
def resolve_submission(job_id: str, body: SubmissionBody):
    """The user settles a Submit that OpenRole clicked but could not confirm."""
    from datetime import datetime, timezone

    from openrole.db.models import Job

    if body.outcome not in {"applied", "not_submitted"}:
        raise HTTPException(400, "outcome must be applied or not_submitted")
    with session_scope() as session:
        job = session.get(Job, job_id)
        if job is None:
            raise HTTPException(404, "Job not found")
        raw = dict(job.raw_payload or {})
        pending = raw.pop("submit_unconfirmed", None)
        if not pending:
            raise HTTPException(409, "This role has no unconfirmed submission.")
        now = datetime.now(timezone.utc).isoformat()
        history = list(raw.get("submission_history") or [])
        history.append({**pending, "resolved": body.outcome, "resolved_at": now})
        raw["submission_history"] = history[-10:]
        if body.outcome == "applied":
            raw["auto_submitted_at"] = pending.get("at") or now
        job.raw_payload = raw
    if body.outcome == "applied":
        return patch_status(job_id, StatusBody(status="applied"))
    act_log("Submission marked as not sent: a new attempt is allowed", level="info", job_id=job_id)
    with session_scope() as session:
        return {"job": job_to_dict(get_job_with_company(session, job_id))}


@router.patch("/jobs/{job_id}/kanban")
def patch_kanban(job_id: str, body: KanbanBody):
    from openrole.db.repository import maybe_autoseed_followups

    with session_scope() as session:
        try:
            job = update_job_kanban_column(session, job_id, body.column)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        job = get_job_with_company(session, job_id) or job
        counts = batch_pipeline_counts_for_jobs(session, [job])
        sent_email_count = int((counts.get(job.id) or {}).get("sent_email_count") or 0)
        d = job_to_dict(job)
        tracker = dict((job.raw_payload or {}).get("tracker") or {})
        d["kanban_column"] = tracker.get("kanban_column") or resolve_kanban_column(
            job, sent_email_count=sent_email_count
        )
        d["outreach_sent"] = bool(tracker.get("outreach_sent") or (counts.get(job.id) or {}).get("outreach_sent"))
        d["sent_email_count"] = sent_email_count
        payload = {"job": d}
    if body.column == "applied":
        seeded = maybe_autoseed_followups(job_id)
        if seeded:
            payload["followups_seeded"] = True
            payload["followups"] = seeded.get("followups")
    act_log(
        f"Pipeline board · {body.column.replace('_', ' ')} · {job.title[:40]}",
        level="ok",
        icon="columns",
        job_id=job_id,
        company=job.company.name if job.company else None,
        role=job.title,
    )
    return payload
