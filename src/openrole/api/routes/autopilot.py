"""Autopilot + performance endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field

from openrole.agents.autopilot import run_autopilot, select_candidates
from openrole.api.pipeline_run_store import get_active_runs
from openrole.config import get_settings
from openrole.llm.tracking import llm_timing_summary, recent_llm_timings

router = APIRouter(tags=["autopilot"])


class AutopilotBody(BaseModel):
    limit: int | None = Field(default=None, ge=1, le=25)
    min_score: float | None = Field(default=None, ge=0, le=5)
    job_ids: list[str] | None = Field(default=None, max_length=25)


@router.get("/autopilot")
def autopilot_status(
    limit: int | None = Query(default=None, ge=1, le=25),
    min_score: float | None = Query(default=None, ge=0, le=5),
):
    """Preview what Autopilot would prepare next, plus runs in flight."""
    settings = get_settings()
    active_runs = get_active_runs()
    held: list[dict] = []
    candidates = select_candidates(
        limit=limit, min_score=min_score, exclude_job_ids={run["job_id"] for run in active_runs}, held=held
    )
    return {
        "candidates": candidates,
        "held": held[:25],
        "held_count": len(held),
        "active_runs": active_runs,
        "settings": {
            "min_score": settings.autopilot_min_score,
            "min_scout_relevance": settings.autopilot_min_scout_relevance,
            "max_jobs": settings.autopilot_max_jobs,
            "max_concurrent": settings.pipeline_max_concurrent,
            "after_scout": settings.autopilot_after_scout,
        },
    }


@router.post("/autopilot/run")
def autopilot_run(body: AutopilotBody):
    """Queue full pipelines (drafts only — nothing is sent or submitted)."""
    return run_autopilot(limit=body.limit, min_score=body.min_score, job_ids=body.job_ids)


@router.get("/perf")
def perf_summary():
    """Per-model LLM latency from this API process (for spotting slow stages)."""
    return {"summary": llm_timing_summary(), "recent": recent_llm_timings(50)}
