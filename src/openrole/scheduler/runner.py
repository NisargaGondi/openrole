"""Scheduled job scout runs (optionally followed by Autopilot)."""

from __future__ import annotations

from typing import Any

from openrole.agents.job_scout import run_job_scout


def run_scheduled_scout(**kwargs: Any) -> dict[str, Any]:
    """Entry point for cron / launchd — returns JSON-serializable report.

    With ``AUTOPILOT_AFTER_SCOUT=true`` the best new roles are prepared right
    after the scout (drafts only; nothing is sent or submitted).
    """
    from openrole.config import get_settings

    kwargs.setdefault("trigger", "scheduled")
    report = run_job_scout(**kwargs).to_dict()
    if not kwargs.get("dry_run") and get_settings().autopilot_after_scout:
        report["autopilot"] = run_autopilot_blocking()
    return report


def run_autopilot_blocking(*, limit: int | None = None, min_score: float | None = None) -> dict[str, Any]:
    """Run Autopilot to completion in this process (for scripts and schedulers).

    The API version queues background threads; a cron script would exit before
    they finished, so here the pipelines run in the foreground, a few at a time.
    """
    from openrole.agents.autopilot import autopilot_options, select_candidates
    from openrole.api.pipeline_cancel import pipeline_cancel_context
    from openrole.config import get_settings
    from openrole.graph.pipeline_runner import get_pipeline_state, release_thread, stream_pipeline_until_done
    from openrole.llm.tracking import llm_usage_context
    from openrole.util.parallel import parallel_map

    candidates = select_candidates(limit=limit, min_score=min_score)
    opts = autopilot_options(min_score=min_score)

    def _run(row: dict[str, Any]) -> dict[str, Any]:
        job_id = row["job_id"]
        thread_id = ""
        with pipeline_cancel_context(job_id), llm_usage_context(
            job_id=job_id, company=row.get("company"), pipeline_step="autopilot"
        ):
            for node, update in stream_pipeline_until_done(job_id=job_id, options=opts, auto_approve=True):
                if node == "__meta__":
                    thread_id = update.get("thread_id") or thread_id
        values = ((get_pipeline_state(thread_id) or {}).get("values") or {}) if thread_id else {}
        release_thread(thread_id)
        return {
            "job_id": job_id,
            "company": row.get("company"),
            "title": row.get("title"),
            "contacts": values.get("contact_count"),
            "drafts": len(values.get("outreach_drafts") or []),
            "resume_score": (values.get("resume_report") or {}).get("match_score"),
            "evaluation_score": (values.get("evaluation") or {}).get("score"),
            "errors": (values.get("errors") or [])[:3],
        }

    results = parallel_map(
        _run,
        candidates,
        max_workers=max(1, int(get_settings().pipeline_max_concurrent)),
        on_error=lambda row, exc: {"job_id": row["job_id"], "error": str(exc)},
        thread_name_prefix="autopilot",
    )
    return {"prepared": results, "count": len(results)}
