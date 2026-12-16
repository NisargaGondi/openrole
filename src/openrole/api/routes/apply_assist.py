"""Application assist APIs — knock-outs, STAR bank, drafts, Greenhouse fill (no auto-submit)."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

router = APIRouter(prefix="/apply-assist", tags=["apply-assist"])


class KnockoutsRequest(BaseModel):
    job_id: str
    questions: list[str] = Field(default_factory=list)


class DraftRequest(BaseModel):
    job_id: str
    questions: list[str] = Field(default_factory=list)
    resume_label: str | None = None
    sync_star: bool = True


class StarBankSyncRequest(BaseModel):
    job_id: str | None = None


class GreenhouseFillRequest(BaseModel):
    job_id: str
    dry_run: bool = False
    headless: bool | None = None
    take_screenshot: bool = True
    keep_open_seconds: int | None = None
    use_drive: bool = True
    drive_budget: int = 7
    apply_url: str | None = None  # one-time override (set-apply-url persists; this does not)
    preview_token: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    # Guarded submit: clicks Submit only when every required field is filled and
    # confirmed, the resume is attached, no CAPTCHA shows and the form validates.
    submit: bool = False


class SetApplyUrlBody(BaseModel):
    apply_url: str


@router.post("/knockouts")
def knockouts_endpoint(body: KnockoutsRequest):
    """Warn-only knock-out pre-scan (degree / YOE / auth / sponsorship / salary)."""
    from openrole.agents.apply_knockouts import ApplyKnockoutError, scan_knockouts

    try:
        result = scan_knockouts(job_id=body.job_id, questions=body.questions)
    except ApplyKnockoutError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return result.to_dict()


@router.post("/draft")
def draft_endpoint(body: DraftRequest):
    """Draft application answers using STAR bank + knock-out warnings."""
    from openrole.agents.app_assistant import ApplicationAssistantError, draft_application_answers

    if not body.questions:
        raise HTTPException(status_code=400, detail="Provide at least one question")
    try:
        result = draft_application_answers(
            job_id=body.job_id,
            questions=body.questions,
            resume_label=body.resume_label,
            sync_star=body.sync_star,
        )
        from openrole.db.repository import sync_ready_to_apply

        sync_ready_to_apply(body.job_id)
        return result
    except ApplicationAssistantError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/star-bank/sync")
def star_bank_sync_endpoint(body: StarBankSyncRequest | None = None):
    """Seed/refresh data/star_bank.json from resume bullets (+ optional job evaluation strengths)."""
    from openrole.agents.star_bank import StarBankError, sync_star_bank

    payload = body or StarBankSyncRequest()
    try:
        return sync_star_bank(job_id=payload.job_id)
    except StarBankError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.get("/star-bank")
def star_bank_list_endpoint():
    """List current STAR stories."""
    from openrole.agents.star_bank import StarBankError, load_star_bank

    try:
        bank = load_star_bank()
    except StarBankError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    return bank.to_dict()


@router.post("/scrape-form")
def scrape_form_endpoint(body: GreenhouseFillRequest):
    """Open ATS apply page, agentic-drive to form if needed, extract questions — never submits."""
    from openrole.agents.greenhouse_fill import GreenhouseFillError, scrape_application_form

    try:
        return scrape_application_form(
            job_id=body.job_id,
            headless=body.headless if body.headless is not None else True,
            take_screenshot=body.take_screenshot,
            use_drive=body.use_drive,
            drive_budget=body.drive_budget,
            apply_url_override=body.apply_url,
        )
    except GreenhouseFillError as exc:
        detail = str(exc)
        low = detail.lower()
        if "patchright" in low or "chromium" in low:
            code = 503
        elif "could not open" in low or "socket" in low or "net::" in low:
            code = 502
        else:
            code = 400
        raise HTTPException(status_code=code, detail=detail) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=f"ATS scrape failed: {exc}") from exc


@router.post("/greenhouse-fill")
def greenhouse_fill_endpoint(body: GreenhouseFillRequest):
    """Fill an approved preview in the review browser."""
    from openrole.agents.greenhouse_fill import ApplicationPreviewChanged, GreenhouseFillError, fill_greenhouse_application

    if not body.dry_run and not body.preview_token:
        raise HTTPException(status_code=409, detail="Open and review a live application preview first.")
    try:
        return fill_greenhouse_application(
            job_id=body.job_id,
            dry_run=body.dry_run,
            headless=body.headless,
            take_screenshot=body.take_screenshot,
            keep_open_seconds=body.keep_open_seconds,
            apply_url_override=body.apply_url,
            preview_token=body.preview_token,
            submit=body.submit,
        )
    except ApplicationPreviewChanged as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except GreenhouseFillError as exc:
        detail = str(exc)
        code = 503 if "patchright" in detail.lower() or "chromium" in detail.lower() else 400
        raise HTTPException(status_code=code, detail=detail) from exc


@router.post("/preview/{job_id}")
def preview_endpoint(job_id: str):
    from openrole.agents.greenhouse_fill import GreenhouseFillError, preview_application

    try:
        return preview_application(job_id)
    except GreenhouseFillError as exc:
        detail = str(exc)
        if "patchright" in detail.lower() or "chromium" in detail.lower():
            raise HTTPException(status_code=503, detail="The OpenRole API could not launch its browser.") from exc
        raise HTTPException(status_code=404 if detail == "Job not found" else 422, detail=detail) from exc


@router.post("/set-apply-url/{job_id}")
def set_apply_url_endpoint(job_id: str, body: SetApplyUrlBody):
    """Persist a user-pasted direct ATS apply URL (e.g. Greenhouse after LinkedIn Apply)."""
    from dataclasses import asdict

    from openrole.db.models import Job
    from openrole.db.session import session_scope
    from openrole.tools.apply_url_resolver import persist_manual_apply_url

    url = (body.apply_url or "").strip()
    if not url.startswith(("http://", "https://")):
        raise HTTPException(status_code=400, detail="apply_url must be http(s)")

    with session_scope() as session:
        job = session.get(Job, job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="Job not found")
        try:
            resolution = persist_manual_apply_url(job, url)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        session.commit()
        ats = (job.raw_payload or {}).get("ats")
        return {
            "job_id": job_id,
            **asdict(resolution),
            "ats": ats,
        }


class ResolveApplyUrlBody(BaseModel):
    live: bool = True
    headless: bool = True


@router.post("/resolve-apply-url/{job_id}")
def resolve_apply_url_endpoint(job_id: str, body: ResolveApplyUrlBody | None = None):
    """Resolve LinkedIn/Handshake/Indeed → ATS apply URL.

    Uses JobSpy ``job_url_direct`` when present; otherwise opens the board page and
    follows "Apply externally" / company-site Apply (live=True by default).
    """
    from openrole.tools.apply_url_resolver import resolve_and_persist_job_apply_url

    opts = body or ResolveApplyUrlBody()
    try:
        return resolve_and_persist_job_apply_url(
            job_id, live=opts.live, headless=opts.headless
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/draft/{job_id}")
def get_draft_endpoint(job_id: str):
    from openrole.agents.app_assistant import get_application_draft

    draft = get_application_draft(job_id)
    if draft is None:
        raise HTTPException(status_code=404, detail="No application draft for this job")
    return {"job_id": job_id, "draft": draft}
