"""Pipeline execution with SSE streaming."""

from __future__ import annotations

import json
from collections.abc import Iterator

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from openrole.api.pipeline_retry import PipelineRetryConflict
from openrole.api.pipeline_run_store import get_active_runs, is_running, request_cancel
from openrole.api.pipeline_worker import ensure_pipeline_thread, wait_sse_event
from openrole.db.repository import get_job_with_company
from openrole.db.session import session_scope
from openrole.schemas.pipeline import PipelineOptions

router = APIRouter(tags=["pipeline"])


class PipelineBody(BaseModel):
    run_people: bool = True
    run_research: bool = True
    run_outreach: bool = True
    run_resume: bool = False
    run_application: bool = False
    application_questions: list[str] = Field(default_factory=list)
    resume_label: str | None = None
    resume_labels: list[str] | None = None
    auto_approve: bool = False


class PipelineRetryBody(BaseModel):
    attempt_id: str = Field(min_length=1, max_length=64)


def _opts_from_query(
    *,
    run_people: bool,
    run_research: bool,
    run_outreach: bool,
    run_resume: bool,
    resume_label: str | None,
    resume_labels: list[str] | None,
    auto_approve: bool = False,
    run_qualify: bool = False,
    run_application_prep: bool = False,
    override_hard_stops: bool = False,
) -> PipelineOptions:
    opts = PipelineOptions.from_sse_flags(
        run_people=run_people,
        run_research=run_research,
        run_outreach=run_outreach,
        run_resume=run_resume,
        resume_label=resume_label,
        resume_labels=resume_labels,
        auto_approve=auto_approve,
        include_qualify=run_qualify,
    )
    # One button prepares the whole application: the form and drafted answers
    # run after the tailored resume. Never submits.
    return opts.model_copy(update={
        "run_application_prep": run_application_prep,
        "override_hard_stops": override_hard_stops,
    })


def _step_from_opts(opts: PipelineOptions) -> str:
    if opts.run_liveness or opts.run_evaluate:
        return "pipeline"
    if opts.run_application_prep and not any(
        (opts.run_people, opts.run_research, opts.run_outreach, opts.run_resume)
    ):
        return "apply_assist"
    stages: list[tuple[str, bool]] = [
        ("people", opts.run_people),
        ("research", opts.run_research),
        ("outreach", opts.run_outreach),
        ("apply", opts.run_resume),
    ]
    enabled = [name for name, on in stages if on]
    if len(enabled) == 1:
        return enabled[0]
    if len(enabled) > 1:
        return "pipeline"
    return "pipeline"


def _sse_stream(job_id: str, opts: PipelineOptions) -> Iterator[str]:
    step = _step_from_opts(opts)
    company: str | None = None
    role: str | None = None
    with session_scope() as session:
        job = get_job_with_company(session, job_id)
        if job:
            role = job.title or None
            if job.company:
                company = job.company.name

    try:
        q = ensure_pipeline_thread(job_id, opts, step=step, company=company, role=role)
    except PipelineRetryConflict as exc:
        yield f"data: {json.dumps({'type': 'error', 'message': str(exc)})}\n\n"
        return
    yield from _queue_stream(job_id, q)


def _queue_stream(job_id: str, q) -> Iterator[str]:
    while True:
        ev = wait_sse_event(q, timeout=1.0)
        if ev is None:
            if not is_running(job_id):
                break
            continue
        yield f"data: {json.dumps(ev)}\n\n"
        if ev.get("type") in ("done", "error", "cancelled"):
            break


@router.get("/pipeline/status")
def pipeline_status():
    return {"runs": get_active_runs()}


@router.post("/jobs/{job_id}/pipeline/cancel")
def cancel_pipeline(job_id: str):
    from openrole.api.pipeline_worker import emit_cancel_ack

    if not request_cancel(job_id):
        raise HTTPException(404, "No active pipeline run for this job")
    emit_cancel_ack(job_id)
    return {"cancelled": True, "job_id": job_id, "acknowledged": True}


@router.post("/jobs/{job_id}/pipeline/retry")
def retry_pipeline(job_id: str, body: PipelineRetryBody):
    with session_scope() as session:
        job = get_job_with_company(session, job_id)
        if job is None:
            raise HTTPException(404, "Job not found")
        company = job.company.name if job.company else None
        role = job.title
    try:
        q = ensure_pipeline_thread(
            job_id, None, step="pipeline", company=company, role=role,
            retry_attempt_id=body.attempt_id,
        )
    except PipelineRetryConflict as exc:
        raise HTTPException(409, str(exc)) from exc
    return StreamingResponse(
        _queue_stream(job_id, q), media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.get("/jobs/{job_id}/pipeline/stream")
def stream_pipeline(
    job_id: str,
    run_people: bool = Query(False),
    run_research: bool = Query(False),
    run_outreach: bool = Query(False),
    run_resume: bool = Query(False),
    resume_label: str | None = Query(None),
    resume_labels: str | None = Query(None, description="Comma-separated resume labels, or __all__"),
    auto_approve: bool = Query(False),
    run_qualify: bool = Query(False, description="Check the posting is live and score it first"),
    run_application_prep: bool = Query(False, description="Read the application form and draft answers"),
    override_hard_stops: bool = Query(False, description="Continue past dealbreakers (saved on the role)"),
    contact_id: str | None = Query(None, description="Research and draft this one person, ignoring the cap"),
):
    """SSE stream — avoids HTTP timeout for long LangGraph runs."""
    if not any([run_people, run_research, run_outreach, run_resume, run_qualify, run_application_prep]):
        raise HTTPException(400, "Enable at least one pipeline stage")
    from openrole.db.repository import dealbreaker_overridden, set_dealbreaker_override

    if override_hard_stops:
        set_dealbreaker_override(job_id, True)
    else:
        with session_scope() as session:
            job = get_job_with_company(session, job_id)
            override_hard_stops = bool(job and dealbreaker_overridden(job.raw_payload))
    labels = [s.strip() for s in resume_labels.split(",") if s.strip()] if resume_labels else None
    opts = _opts_from_query(
        run_people=run_people,
        run_research=run_research,
        run_outreach=run_outreach,
        run_resume=run_resume,
        resume_label=resume_label,
        resume_labels=labels,
        auto_approve=auto_approve,
        run_qualify=run_qualify,
        run_application_prep=run_application_prep,
        override_hard_stops=override_hard_stops,
    )
    if contact_id:
        opts = opts.model_copy(update={"focus_contact_ids": [contact_id]})
    return StreamingResponse(
        _sse_stream(job_id, opts),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post("/jobs/{job_id}/pipeline")
def run_pipeline(job_id: str, body: PipelineBody):
    """Redirect clients to SSE stream — sync POST kept for compatibility."""
    from openrole.api.activity_store import log as act_log
    from openrole.graph.pipeline_runner import run_pipeline_until_pause

    with session_scope() as session:
        if get_job_with_company(session, job_id) is None:
            raise HTTPException(404, "Job not found")

    act_log("Pipeline started", icon="dot")
    opts = PipelineOptions.from_sse_flags(
        run_people=body.run_people,
        run_research=body.run_research,
        run_outreach=body.run_outreach,
        run_resume=body.run_resume,
        resume_label=body.resume_label,
        resume_labels=body.resume_labels,
        auto_approve=body.auto_approve,
        include_qualify=False,
    )
    if body.run_application and body.application_questions:
        opts = opts.model_copy(
            update={
                "run_application": True,
                "application_questions": body.application_questions,
            }
        )
    try:
        result = run_pipeline_until_pause(job_id=job_id, options=opts)
    except Exception as exc:
        act_log(f"Pipeline error: {exc}", level="err", icon="alert")
        raise HTTPException(500, str(exc)) from exc

    state = result.state
    if result.interrupted:
        act_log("Pipeline paused for review", level="warn", icon="dot")
    else:
        act_log(
            f"Pipeline finished · {state.get('contact_count', 0)} contacts",
            level="ok",
            icon="check",
        )
    return {
        "interrupted": result.interrupted,
        "thread_id": result.thread_id,
        "contact_count": state.get("contact_count"),
        "drafts": len(state.get("outreach_drafts") or []),
        "errors": state.get("errors"),
    }
