"""career-ops bridge endpoints (liveness + evaluate + tailor PDF)."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

router = APIRouter(prefix="/career-ops", tags=["career-ops"])


class LivenessRequest(BaseModel):
    urls: list[str] = Field(default_factory=list)
    url: str | None = None
    use_browser: bool | None = None
    job_id: str | None = None


class EvaluateRequest(BaseModel):
    job_id: str
    override_hard_stops: bool = False
    run_liveness_first: bool = True
    use_browser: bool | None = None


class TailorPdfRequest(BaseModel):
    job_id: str
    include_cover: bool = False
    skip_pdf: bool = False


class CoverLetterRequest(BaseModel):
    job_id: str


class PrepareApplyResumeRequest(BaseModel):
    job_id: str
    resume_label: str | None = None
    prefer_resume_label: bool = False
    reanalyze: bool = False
    skip_pdf: bool = False


class ReanalyzeResumesRequest(BaseModel):
    job_id: str
    resume_label: str | None = None


@router.get("/status")
def career_ops_status():
    from openrole.config import get_settings
    from openrole.integrations.career_ops_bridge import bridge_status

    s = get_settings()
    status = bridge_status(include_version=True)
    status["scout_include_career_ops"] = s.scout_include_career_ops
    status["scout_career_ops_max_merge"] = s.scout_career_ops_max_merge
    status["scout_career_ops_invoke_scan"] = s.scout_career_ops_invoke_scan
    status["auto_pdf_score_threshold"] = s.auto_pdf_score_threshold
    status["liveness_browser_default"] = s.career_ops_liveness_browser
    return status


@router.post("/liveness")
def check_liveness_endpoint(body: LivenessRequest):
    """API-first liveness via career-ops CLI bridge. Optionally persist on a job."""
    from openrole.config import get_settings
    from openrole.db import repository as repo
    from openrole.db.session import session_scope
    from openrole.integrations.career_ops_bridge import CareerOpsBridgeError, check_liveness

    urls = list(body.urls)
    if body.url:
        urls.insert(0, body.url)
    urls = [u.strip() for u in urls if u and u.strip()]
    if not urls and body.job_id:
        from openrole.agents.job_evaluate import JobEvaluateError, run_liveness_for_job

        try:
            return run_liveness_for_job(body.job_id, use_browser=body.use_browser)
        except JobEvaluateError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
    if not urls:
        raise HTTPException(status_code=400, detail="Provide url, urls[], or job_id")

    use_browser = (
        body.use_browser
        if body.use_browser is not None
        else get_settings().career_ops_liveness_browser
    )
    try:
        payload = check_liveness(urls, use_browser=bool(use_browser))
    except CareerOpsBridgeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    data = payload.model_dump()
    if body.job_id:
        with session_scope() as session:
            try:
                repo.save_job_liveness(session, job_id=body.job_id, liveness=data)
            except ValueError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc
        data["persisted_job_id"] = body.job_id
    return data


@router.post("/evaluate")
def evaluate_job_endpoint(body: EvaluateRequest):
    """Liveness (optional) + A–G-style Machine Summary for a job."""
    from openrole.agents.job_evaluate import (
        JobEvaluateError,
        evaluate_job,
        run_liveness_for_job,
    )

    try:
        if body.run_liveness_first:
            # Prefer browser when caller asks, or when prior liveness was
            # inconclusive because browser was disabled (common for LinkedIn).
            use_browser = body.use_browser
            if use_browser is None:
                from openrole.db.models import Job
                from openrole.db.session import session_scope

                with session_scope() as session:
                    job = session.get(Job, body.job_id)
                    live = ((job.raw_payload or {}).get("liveness") if job else None) or {}
                    reason = ""
                    results = live.get("results") or []
                    if results and isinstance(results[0], dict):
                        reason = str(results[0].get("reason") or "")
                    url = (job.source_url or "") if job else ""
                    if "browser_disabled" in reason or "linkedin.com" in url.lower():
                        use_browser = True
            run_liveness_for_job(body.job_id, use_browser=use_browser)
        from openrole.db.repository import sync_ready_to_apply

        result = evaluate_job(body.job_id, override_hard_stops=body.override_hard_stops)
        sync_ready_to_apply(body.job_id)
        return result
    except JobEvaluateError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/tailor-pdf")
def tailor_pdf_endpoint(body: TailorPdfRequest):
    """Skill-gap + fact-gated tailored CV HTML/PDF under data/documents/{job_id}/."""
    from openrole.agents.document_factory import DocumentFactoryError, tailor_documents_for_job

    from openrole.db.repository import sync_ready_to_apply

    try:
        result = tailor_documents_for_job(
            body.job_id,
            include_cover=body.include_cover,
            skip_pdf=body.skip_pdf,
        )
        sync_ready_to_apply(body.job_id)
        return result
    except DocumentFactoryError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/cover-letter")
def cover_letter_endpoint(body: CoverLetterRequest):
    """Generate (or refresh) cover letter text for a job; persists under documents."""
    from openrole.agents.document_factory import DocumentFactoryError, tailor_documents_for_job

    try:
        return tailor_documents_for_job(body.job_id, include_cover=True, skip_pdf=True)
    except DocumentFactoryError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/prepare-apply-resume")
def prepare_apply_resume_endpoint(body: PrepareApplyResumeRequest):
    """Queue Path A deep rewrite on a background thread (survives tab close)."""
    from openrole.api.path_a_worker import start_path_a_rewrite

    out = start_path_a_rewrite(
        body.job_id,
        resume_label=body.resume_label,
        prefer_resume_label=body.prefer_resume_label,
        reanalyze=body.reanalyze,
        skip_pdf=body.skip_pdf,
    )
    if out.get("status") == "error":
        raise HTTPException(status_code=404 if out.get("error") == "Job not found" else 400, detail=out.get("error"))
    return out


@router.get("/prepare-apply-resume/{job_id}/status")
def prepare_apply_resume_status(job_id: str):
    """Poll Path A rewrite started via POST /prepare-apply-resume."""
    from openrole.api.path_a_worker import get_path_a_rewrite_status

    return get_path_a_rewrite_status(job_id)


@router.post("/resume-analyses")
def reanalyze_resumes_endpoint(body: ReanalyzeResumesRequest):
    """Re-run resume-vs-JD analysis for all variants (or one label)."""
    from openrole.agents.resume_optimizer import (
        ResumeOptimizerError,
        optimize_all_resumes_for_job,
        optimize_resume_for_job,
    )
    from openrole.api.activity_store import log as act_log
    from openrole.db.models import Job
    from openrole.db.session import session_scope

    act_log(f"Reanalyzing resumes for {body.job_id[:8]}…", icon="file")
    try:
        if body.resume_label:
            result = optimize_resume_for_job(job_id=body.job_id, resume_label=body.resume_label)
            reports = [result["report"]]
        else:
            result = optimize_all_resumes_for_job(body.job_id)
            reports = result.get("reports") or []
    except ResumeOptimizerError as exc:
        act_log(f"Resume reanalyze failed: {exc}", level="err", icon="alert")
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    with session_scope() as session:
        job = session.get(Job, body.job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="Job not found")
        analyses = (job.raw_payload or {}).get("resume_analyses") or {}

    best = max(reports, key=lambda r: int(r.get("match_score") or 0), default=None)
    act_log(
        f"Reanalyzed {len(reports)} variant(s) — strongest {best.get('resume_label') if best else '?'} "
        f"({best.get('match_score') if best else '?'})",
        level="ok",
        icon="check",
    )
    return {
        "status": "ok",
        "job_id": body.job_id,
        "reports": reports,
        "resume_analyses": analyses,
        "strongest": best,
    }


@router.get("/apply-resume/{job_id}")
def get_apply_resume_endpoint(job_id: str):
    from openrole.agents.apply_resume import ApplyResumeError, get_apply_resume_pack

    try:
        return {"job_id": job_id, "apply_resume": get_apply_resume_pack(job_id)}
    except ApplyResumeError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


class DeepTailorResultRequest(BaseModel):
    job_id: str
    html_path: str | None = None
    pdf_path: str | None = None
    match_score: int | None = None
    summary: str | None = None
    notes: str | None = None


class DeepTailorRequest(BaseModel):
    job_id: str


@router.post("/deep-tailor/request")
def request_deep_tailor_endpoint(body: DeepTailorRequest):
    """Internal/Cursor-only: write a brief. Does not spam Live Activity with handoff copy."""
    from openrole.agents.deep_tailor import DeepTailorError, request_deep_tailor

    try:
        return request_deep_tailor(body.job_id)
    except DeepTailorError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/deep-tailor/clear")
def clear_deep_tailor_endpoint(body: DeepTailorRequest):
    """Drop pending deep-tailor UI state from a job."""
    from openrole.db.session import session_scope

    with session_scope() as session:
        from openrole.db.repository import job_for_payload_update  # locks before reading the JSON
        job = job_for_payload_update(session, body.job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="Job not found")
        payload = dict(job.raw_payload or {})
        apply = dict(payload.get("apply_resume") or {})
        apply.pop("deep_tailor", None)
        apply.pop("cursor_rewrite", None)
        payload["apply_resume"] = apply
        job.raw_payload = payload
        session.add(job)
        session.commit()
    return {"job_id": body.job_id, "cleared": True}


@router.post("/cursor-rewrite/queue")
def queue_cursor_rewrite_endpoint(body: DeepTailorRequest):
    """Queue a Profile-revamp Cursor rewrite (does not run the broken auto HTML dump)."""
    from openrole.agents.cursor_rewrite import CursorRewriteError, queue_cursor_rewrite
    from openrole.agents.deep_tailor import DeepTailorError
    from openrole.api.activity_store import log as act_log

    try:
        entry = queue_cursor_rewrite(body.job_id)
    except DeepTailorError as exc:
        raise HTTPException(status_code=404 if "not found" in str(exc).lower() else 400, detail=str(exc)) from exc
    except CursorRewriteError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    act_log(
        "Queued Cursor rewrite — say “process openrole resume queue” in chat",
        level="ok",
        icon="file",
        job_id=body.job_id,
        company=entry.get("company"),
        role=entry.get("role"),
    )
    return entry


@router.get("/cursor-rewrite/queue")
def list_cursor_rewrite_queue(include_done: bool = False):
    from openrole.agents.cursor_rewrite import list_queued_rewrites

    return {"items": list_queued_rewrites(include_done=include_done)}


@router.post("/deep-tailor/result")
def attach_deep_tailor_result_endpoint(body: DeepTailorResultRequest):
    """Attach Cursor outputs (local HTML/PDF) to the job."""
    from openrole.agents.deep_tailor import DeepTailorError, attach_cursor_result
    from openrole.api.activity_store import log as act_log

    try:
        result = attach_cursor_result(
            body.job_id,
            html_path=body.html_path,
            pdf_path=body.pdf_path,
            match_score=body.match_score,
            summary=body.summary,
            notes=body.notes,
        )
    except DeepTailorError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    act_log("Cursor deep tailor attached to apply resume", level="ok", icon="check")
    return result


class DeepEvaluateRequest(BaseModel):
    job_id: str
    override_hard_stops: bool = False
    run_liveness_first: bool = True
    use_browser: bool | None = None


@router.post("/evaluate/deep")
def deep_evaluate_endpoint(body: DeepEvaluateRequest):
    """OpenRole evaluate first, then attach a career-ops-style deep report markdown.

    Does not shell the full oferta agent (interactive). Builds an A–G style report
    from the Machine Summary + JD for Stage 2 depth.
    """
    from openrole.agents.job_evaluate import (
        JobEvaluateError,
        evaluate_job,
        run_liveness_for_job,
    )
    from openrole.agents.deep_evaluate import attach_career_ops_style_report

    try:
        if body.run_liveness_first:
            run_liveness_for_job(body.job_id, use_browser=body.use_browser)
        evaluation = evaluate_job(body.job_id, override_hard_stops=body.override_hard_stops)
        return attach_career_ops_style_report(body.job_id, evaluation)
    except JobEvaluateError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception as exc:
        if type(exc).__module__.startswith("openai"):
            raise HTTPException(status_code=503, detail=f"LLM evaluate failed: {exc}") from exc
        raise


@router.get("/documents/{job_id}/pdf")
def download_tailored_pdf(job_id: str):
    from fastapi.responses import FileResponse

    from openrole.agents.document_paths import ensure_tailored_pdf_synced
    from openrole.db.models import Job
    from openrole.db.session import session_scope

    with session_scope() as session:
        job = session.get(Job, job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="Job not found")
        payload = job.raw_payload or {}
        docs = payload.get("documents") or {}
        apply_stem = ((payload.get("apply_resume") or {}) if isinstance(payload.get("apply_resume"), dict) else {}).get(
            "file_stem"
        )
        resolved = ensure_tailored_pdf_synced(payload)
    if resolved is None:
        raise HTTPException(status_code=404, detail="No tailored PDF for this job")
    return FileResponse(
        str(resolved),
        media_type="application/pdf",
        filename=_download_name(docs, job_id, ext="pdf", apply_stem=apply_stem),
        content_disposition_type="inline",
        headers={
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "no-store",
        },
    )


@router.get("/documents/{job_id}/html")
def download_tailored_html(job_id: str):
    from fastapi.responses import HTMLResponse

    from openrole.agents.document_paths import resolve_job_html_path
    from openrole.agents.html_serve import prepare_html_for_iframe
    from openrole.db.models import Job
    from openrole.db.session import session_scope

    with session_scope() as session:
        job = session.get(Job, job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="Job not found")
        payload = job.raw_payload or {}
        resolved = resolve_job_html_path(payload)
    if resolved is None:
        raise HTTPException(status_code=404, detail="No tailored HTML for this job")
    try:
        raw_html = resolved.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        raise HTTPException(status_code=404, detail="Could not read tailored HTML") from exc
    body = prepare_html_for_iframe(raw_html)
    return HTMLResponse(
        content=body,
        media_type="text/html; charset=utf-8",
        headers={
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "no-store",
        },
    )


def _download_name(
    docs: dict,
    job_id: str,
    *,
    ext: str,
    apply_stem: str | None = None,
) -> str:
    stem = apply_stem or (docs or {}).get("apply_file_stem")
    if isinstance(stem, str) and stem.strip():
        return f"{stem.strip()}.{ext}"
    return f"cv-{job_id[:8]}.{ext}"


@router.get("/should-auto-pdf/{job_id}")
def should_auto_pdf_endpoint(job_id: str):
    """Helper: whether evaluation score clears AUTO_PDF_SCORE_THRESHOLD."""
    from openrole.agents.document_factory import should_auto_pdf
    from openrole.db.models import Job
    from openrole.db.session import session_scope

    with session_scope() as session:
        job = session.get(Job, job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="Job not found")
        evaluation = (job.raw_payload or {}).get("evaluation")
    return {
        "job_id": job_id,
        "should_auto_pdf": should_auto_pdf(evaluation),
        "evaluation_score": (evaluation or {}).get("score")
        if isinstance(evaluation, dict)
        else None,
    }
