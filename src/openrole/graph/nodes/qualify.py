"""Qualify stage: liveness + evaluate before people/outreach spend."""

from __future__ import annotations

from openrole.agents.job_evaluate import JobEvaluateError, evaluate_job, run_liveness_for_job
from openrole.graph.state import OpenRoleState
from openrole.schemas.pipeline import PipelineOptions


def _opts(state: OpenRoleState) -> PipelineOptions:
    return PipelineOptions.from_state(state.get("pipeline_options"))


def check_liveness_node(state: OpenRoleState) -> dict:
    opts = _opts(state)
    job_id = state.get("job_id")
    if not opts.run_liveness or not job_id:
        return {
            "pipeline_stage": "liveness_skipped",
            "stages_completed": ["liveness_skipped"],
        }
    try:
        payload = run_liveness_for_job(job_id)
        status = payload.get("status") or "uncertain"
        warnings = []
        if status == "expired":
            warnings.append("Liveness: posting appears expired — skipping further pipeline stages")
        elif status == "uncertain":
            warnings.append("Liveness: uncertain — continuing with caution")
        return {
            "liveness": payload,
            "pipeline_stage": f"liveness_{status}",
            "stages_completed": ["check_liveness"],
            "warnings": warnings,
            "progress_log": [f"Liveness: {status}"],
        }
    except Exception as exc:
        return {
            "liveness": {"status": "uncertain", "error": str(exc)},
            "pipeline_stage": "liveness_uncertain",
            "stages_completed": ["check_liveness"],
            "warnings": [f"Liveness check failed: {exc}"],
        }


def evaluate_node(state: OpenRoleState) -> dict:
    opts = _opts(state)
    job_id = state.get("job_id")
    if not opts.run_evaluate or not job_id:
        return {
            "pipeline_stage": "evaluate_skipped",
            "stages_completed": ["evaluate_skipped"],
        }

    liveness = state.get("liveness") or {}
    if liveness.get("status") == "expired" and not opts.override_hard_stops:
        return {
            "pipeline_stage": "evaluate_skipped_expired",
            "stages_completed": ["evaluate_skipped"],
            "warnings": ["Skipped evaluation — posting expired"],
            "qualify_block": True,
        }

    if opts.require_shortlist:
        from openrole.agents.shortlist import assess_shortlist
        from openrole.db.models import Job
        from openrole.db.session import session_scope

        with session_scope() as session:
            job = session.get(Job, job_id)
            assessment = assess_shortlist(
                title=job.title, description=job.description, locations=job.locations, raw=job.raw_payload,
                source_platform=job.source_platform,
            ) if job else None
        if assessment is None or assessment.status != "shortlist":
            blockers = [x["reason"] for x in assessment.evidence if x["status"] != "shortlist"] if assessment else []
            detail = blockers[0] if blockers else "Posting needs review."
            return {
                "qualify_block": True,
                "evaluation": {"error": detail},
                "pipeline_stage": "shortlist_blocked",
                "warnings": [detail],
            }

    try:
        evaluation = evaluate_job(
            job_id,
            override_hard_stops=opts.override_hard_stops,
        )
        hard_stops = evaluation.get("hard_stops") or []
        block = bool(hard_stops) and not opts.override_hard_stops
        score = evaluation.get("score")
        return {
            "evaluation": evaluation,
            "qualify_block": block,
            "pipeline_stage": "evaluated",
            "stages_completed": ["evaluate"],
            "progress_log": [
                f"Evaluated score={score} decision={((evaluation.get('machine_summary') or {}).get('final_decision'))}"
            ],
            "warnings": [f"Hard stop: {s}" for s in hard_stops] if block else [],
        }
    except JobEvaluateError as exc:
        err_payload = {
            "error": str(exc),
            "source": "openrole_evaluate",
            "evaluated_at": None,
        }
        try:
            from openrole.db.repository import save_job_evaluation
            from openrole.db.session import session_scope

            with session_scope() as session:
                save_job_evaluation(session, job_id=job_id, evaluation=err_payload)
                session.commit()
        except Exception:
            pass
        return {
            "errors": [str(exc)],
            "evaluation": err_payload,
            "pipeline_stage": "evaluate_failed",
            "stages_completed": ["evaluate_failed"],
            "qualify_block": True,
            "warnings": [f"Evaluation failed: {exc}"],
        }
    except Exception as exc:
        msg = f"Evaluation failed: {exc}"
        err_payload = {
            "error": msg,
            "source": "openrole_evaluate",
            "evaluated_at": None,
        }
        try:
            from openrole.db.repository import save_job_evaluation
            from openrole.db.session import session_scope

            with session_scope() as session:
                save_job_evaluation(session, job_id=job_id, evaluation=err_payload)
                session.commit()
        except Exception:
            pass
        return {
            "errors": [msg],
            "evaluation": err_payload,
            "pipeline_stage": "evaluate_failed",
            "stages_completed": ["evaluate_failed"],
            "qualify_block": True,
            "warnings": [msg],
        }
