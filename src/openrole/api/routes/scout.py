"""Scout runs."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from openrole.agents.job_scout import run_job_scout
from openrole.api.activity_store import log as act_log
from openrole.config import get_settings
from openrole.scheduler.scout_log import load_scout_runs
from openrole.tools.scout_context import list_scout_resume_options, scout_context_preview

router = APIRouter(tags=["scout"])


class ScoutRunBody(BaseModel):
    resume_label: str | None = None
    search_terms: list[str] = Field(default_factory=list)
    location: str | None = None
    results_per_term: int | None = None
    min_score: int | None = None
    sites: list[str] = Field(default_factory=lambda: ["indeed", "linkedin"])
    include_handshake: bool = True
    include_tavily: bool | None = None
    include_ats_boards: bool = True
    include_career_ops: bool | None = None
    require_opt_mention: bool | None = None
    max_age_days: int | None = None
    run_resume_analysis: bool = False
    dry_run: bool = False
    sync_notion: bool = False
    sync_sheets: bool = False


class CareerOpsImportBody(BaseModel):
    resume_label: str | None = None
    min_score: int | None = None
    max_hits: int | None = None
    invoke_scan: bool | None = None
    dry_run: bool = False


@router.get("/scout/resumes")
def scout_resumes():
    return {"resumes": list_scout_resume_options()}


@router.get("/scout/resumes/{resume_label}/file")
def scout_resume_file(resume_label: str):
    """Serve a configured local resume (PDF/HTML) for in-app preview."""
    from pathlib import Path
    from urllib.parse import unquote

    from fastapi.responses import FileResponse

    from openrole.config import get_settings

    label = unquote(resume_label).strip()
    if not label:
        raise HTTPException(status_code=400, detail="resume_label required")

    settings = get_settings()
    paths = settings.candidate_resume_paths_list()
    match: Path | None = None
    for path in paths:
        if path.name == label or path.stem == label or path.name.lower() == label.lower():
            match = path
            break
    if match is None:
        for path in paths:
            if label.lower() in path.name.lower() or path.stem.lower() in label.lower():
                match = path
                break
    if match is None or not match.is_file():
        raise HTTPException(status_code=404, detail=f"Resume not found: {label}")

    media = "application/pdf" if match.suffix.lower() == ".pdf" else "application/octet-stream"
    return FileResponse(
        path=str(match),
        media_type=media,
        filename=match.name,
        content_disposition_type="inline",
        headers={
            "Content-Disposition": f'inline; filename="{match.name}"',
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "private, max-age=120",
        },
    )


@router.get("/scout/context")
def scout_context(resume_label: str | None = None):
    """Search terms + focus from config/scout_roles.yml (resume optional)."""
    return scout_context_preview(resume_label=resume_label, fetch_links=False)


@router.get("/scout/history")
def scout_history(limit: int = 10):
    return {"runs": load_scout_runs(limit=limit)}


@router.get("/scout/targets")
def scout_targets():
    """Company list used for ATS / Tavily rotation (seeded from scout_targets.yaml)."""
    from openrole.agents.scout_rotation import (
        company_has_ats_metadata,
        dedupe_companies,
        is_scout_target_company,
    )
    from openrole.db.repository import list_companies_with_scout_metadata
    from openrole.db.session import session_scope

    with session_scope() as session:
        companies = dedupe_companies(list_companies_with_scout_metadata(session, limit=500))
        targets = [c for c in companies if is_scout_target_company(c)]
        rows = []
        for c in targets:
            meta = c.metadata_json or {}
            rows.append(
                {
                    "id": c.id,
                    "name": c.name,
                    "domain": c.domain,
                    "tier": meta.get("tier"),
                    "group": meta.get("group"),
                    "priority": meta.get("priority"),
                    "has_ats": company_has_ats_metadata(meta),
                    "last_scouted_at": meta.get("last_scouted_at"),
                    "last_tavily_scouted_at": meta.get("last_tavily_scouted_at"),
                    "board": next(
                        (v for k, v in (("greenhouse_token", "greenhouse"), ("ashby_org", "ashby"),
                                        ("lever_slug", "lever"), ("careers_url", "careers page"))
                         if meta.get(k)),
                        None,
                    ),
                    "scout_paused_until": meta.get("scout_paused_until"),
                    "scout_paused_reason": meta.get("scout_paused_reason"),
                }
            )
    return {"targets": rows, "count": len(rows)}


@router.get("/scout/career-ops/preview")
def scout_career_ops_preview(max_hits: int = 20):
    """Peek at career-ops pipeline / scan-history hits available to import."""
    from openrole.integrations.career_ops_bridge import (
        CareerOpsBridgeError,
        bridge_status,
        fetch_career_ops_scout_hits,
    )

    status = bridge_status()
    if not status.get("configured"):
        return {"configured": False, "count": 0, "hits": [], "notes": ["CAREER_OPS_ROOT not configured"]}
    try:
        hits, notes = fetch_career_ops_scout_hits(
            invoke_scan=False,
            max_hits=max(1, min(int(max_hits), 100)),
        )
    except CareerOpsBridgeError as exc:
        return {"configured": True, "count": 0, "hits": [], "notes": [str(exc)]}
    # Full count without truncating sample
    try:
        all_hits, _ = fetch_career_ops_scout_hits(invoke_scan=False, max_hits=None)
        total = len(all_hits)
    except CareerOpsBridgeError:
        total = len(hits)
    return {
        "configured": True,
        "count": total,
        "hits": hits,
        "notes": notes,
        "include_by_default": get_settings().scout_include_career_ops,
        "max_merge": get_settings().scout_career_ops_max_merge,
    }


@router.post("/scout/career-ops/import")
def scout_career_ops_import(body: CareerOpsImportBody):
    """Bulk-push career-ops pending/scan hits into OpenRole (fetches JDs + quality gates)."""
    from openrole.agents.career_ops_scout_import import import_career_ops_scout_hits

    act_log("career-ops import started…", icon="radar")

    def on_progress(msg: str) -> None:
        act_log(f"[scout] {msg}", icon="radar")

    try:
        result = import_career_ops_scout_hits(
            resume_label=body.resume_label,
            min_score=body.min_score,
            max_hits=body.max_hits,
            invoke_scan=body.invoke_scan,
            dry_run=body.dry_run,
            on_progress=on_progress,
        )
    except Exception as exc:
        act_log(str(exc), level="err", icon="alert")
        raise HTTPException(500, str(exc)) from exc

    if not result.get("ok"):
        act_log(result.get("error") or "career-ops import failed", level="err", icon="alert")
        raise HTTPException(400, result.get("error") or "career-ops import failed")

    act_log(
        f"career-ops import · +{result.get('ingested_new', 0)} new · "
        f"{result.get('skipped_known', 0)} known · "
        f"{result.get('skipped_no_description', 0)} no JD · "
        f"{result.get('skipped_listing', 0)} listing",
        level="ok",
        icon="check",
    )
    return result


@router.post("/scout/run")
def scout_run(body: ScoutRunBody):
    settings = get_settings()
    use_career_ops = (
        settings.scout_include_career_ops
        if body.include_career_ops is None
        else bool(body.include_career_ops)
    )
    sites = tuple(s for s in body.sites if s in ("indeed", "linkedin"))
    if (
        not sites
        and not use_career_ops
        and not body.include_ats_boards
        and not body.include_handshake
        and not (body.include_tavily if body.include_tavily is not None else settings.scout_tavily_enabled)
    ):
        raise HTTPException(
            400,
            "Enable at least one source: Indeed, LinkedIn, Handshake, Tavily, ATS boards, or career-ops",
        )
    site_label = "+".join(sites) if sites else "boards-off"
    act_log(
        f"Scout signal · {len(body.search_terms)} terms · {site_label}"
        + (" · career-ops" if use_career_ops else ""),
        icon="radar",
    )
    progress: list[str] = []

    def on_progress(msg: str) -> None:
        progress.append(msg)
        if msg.startswith("[") and "]" in msg and not msg.lower().startswith("[scout]"):
            act_log(msg, icon="sparkles")
        else:
            act_log(f"[scout] {msg}", icon="radar")

    try:
        report = run_job_scout(
            resume_label=body.resume_label,
            search_terms=body.search_terms or None,
            location=body.location,
            sites=sites,
            results_per_term=body.results_per_term,
            min_score=body.min_score,
            include_handshake=body.include_handshake,
            include_tavily=body.include_tavily if body.include_tavily is not None else settings.scout_tavily_enabled,
            include_ats_boards=body.include_ats_boards,
            include_career_ops=use_career_ops,
            run_resume_analysis=body.run_resume_analysis,
            require_opt_mention=body.require_opt_mention,
            max_age_days=body.max_age_days,
            sync_notion=body.sync_notion,
            sync_sheets=body.sync_sheets,
            dry_run=body.dry_run,
            trigger="api",
            on_progress=on_progress,
        )
    except Exception as exc:
        act_log(str(exc), level="err", icon="alert")
        from openrole.notifications import notify

        notify("scout_failed", "Scout failed", str(exc)[:400], level="err", link="/scout")
        raise HTTPException(500, str(exc)) from exc

    model = settings.ingestion_model_name().rsplit("/", 1)[-1]
    outcome = "would save" if body.dry_run else "saved"
    act_log(
        f"Scout complete · {outcome} {report.ingested_new} roles · "
        f"{report.scout_llm_batches} [{model}] ingestion batch(es)",
        level="warn" if report.errors else "ok",
        icon="alert" if report.errors else "check",
    )
    if not body.dry_run:
        from openrole.notifications import notify

        notify(
            "scout_done",
            f"Scout finished: {report.ingested_new} new {'role' if report.ingested_new == 1 else 'roles'}",
            (f"{len(report.errors)} {'source' if len(report.errors) == 1 else 'sources'} had problems; the rest finished."
             if report.errors else None),
            level="ok", link="/jobs",
        )
    return {"report": report.to_dict(), "progress": progress}
