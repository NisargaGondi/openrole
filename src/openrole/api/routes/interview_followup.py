"""Interview prep packs + follow-up cadence drafts (draft-only, never send)."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

router = APIRouter(prefix="/interview-followup", tags=["interview-followup"])


class PrepRequest(BaseModel):
    job_id: str
    write_file: bool = True


class FollowupSeedRequest(BaseModel):
    job_id: str
    force: bool = False
    draft_bodies: bool = True
    cadence: dict[str, int] | None = None


class FollowupDraftRequest(BaseModel):
    followup_id: str | None = Field(
        default=None,
        description="Regenerate this follow-up id; omit to regenerate the first draft item.",
    )


@router.post("/prep")
def create_interview_prep(body: PrepRequest):
    """Generate interview prep pack; persist on job.raw_payload.interview_prep."""
    from openrole.agents.interview_prep import InterviewPrepError, interview_prep_for_job

    try:
        return interview_prep_for_job(body.job_id, write_file=body.write_file)
    except InterviewPrepError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/prep/{job_id}")
def read_interview_prep(job_id: str):
    from openrole.agents.interview_prep import InterviewPrepError, get_interview_prep

    try:
        prep = get_interview_prep(job_id)
    except InterviewPrepError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    if prep is None:
        raise HTTPException(status_code=404, detail="No interview prep for this job")
    return prep


@router.post("/followups/seed")
def seed_followups(body: FollowupSeedRequest):
    """Seed cadence + draft-only follow-up bodies on job.raw_payload.followups."""
    from openrole.agents.followup_cadence import FollowupCadenceError, seed_followups_for_job

    try:
        return seed_followups_for_job(
            body.job_id,
            force=body.force,
            draft_bodies=body.draft_bodies,
            cadence_overrides=body.cadence,
        )
    except FollowupCadenceError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/followups/{job_id}")
def read_followups(job_id: str):
    from openrole.agents.followup_cadence import FollowupCadenceError, get_followups

    try:
        followups = get_followups(job_id)
    except FollowupCadenceError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    if followups is None:
        raise HTTPException(status_code=404, detail="No follow-ups for this job")
    return followups


@router.post("/followups/{job_id}/draft")
def draft_followup(job_id: str, body: FollowupDraftRequest | None = None):
    """Regenerate one follow-up draft body (never sends)."""
    from openrole.agents.followup_cadence import FollowupCadenceError, regenerate_followup_draft

    followup_id = body.followup_id if body else None
    try:
        return regenerate_followup_draft(job_id, followup_id=followup_id)
    except FollowupCadenceError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/gmail/status")
def gmail_status():
    from openrole.integrations.gmail_client import gmail_send_status

    return gmail_send_status()


class GmailComposeRequest(BaseModel):
    followup_id: str | None = None
    to: str | None = None


@router.post("/followups/{job_id}/gmail")
def gmail_followup(job_id: str, body: GmailComposeRequest):
    """Return a Gmail compose URL — you send manually. OpenRole never sends."""
    from openrole.agents.followup_cadence import FollowupCadenceError, get_followups
    from openrole.integrations.gmail_client import gmail_compose_url, gmail_send_status

    try:
        followups = get_followups(job_id)
    except FollowupCadenceError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    if not followups:
        raise HTTPException(status_code=404, detail="No follow-ups for this job")
    items = list(followups.get("items") or [])
    item = None
    if body.followup_id:
        item = next((i for i in items if i.get("id") == body.followup_id), None)
    else:
        item = next((i for i in items if i.get("body")), None) or (items[0] if items else None)
    if not item:
        raise HTTPException(status_code=404, detail="Follow-up item not found")
    to = (body.to or "").strip()
    subject = item.get("subject") or ""
    body_text = item.get("body") or ""
    compose = item.get("gmail_compose_url") or gmail_compose_url(
        to=to, subject=subject, body=body_text
    )
    return {
        "sent": False,
        "compose_url": compose,
        "followup_id": item.get("id"),
        "gmail_status": gmail_send_status(),
        "hint": "Open compose_url → review → Send in Gmail yourself",
    }