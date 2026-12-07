"""Interview prep LangGraph node."""

from __future__ import annotations

from openrole.agents.interview_prep import InterviewPrepError, interview_prep_for_job
from openrole.graph.state import OpenRoleState
from openrole.schemas.pipeline import PipelineOptions


def interview_prep_node(state: OpenRoleState) -> dict:
    opts = PipelineOptions.from_state(state.get("pipeline_options"))
    job_id = state.get("job_id")
    if not opts.run_interview_prep or not job_id:
        return {
            "pipeline_stage": "interview_prep_skipped",
            "stages_completed": ["interview_prep_skipped"],
        }
    if state.get("qualify_block") and not opts.override_hard_stops:
        return {
            "pipeline_stage": "interview_prep_skipped",
            "stages_completed": ["interview_prep_skipped"],
            "warnings": ["Skipped interview prep — qualify hard stop"],
        }
    try:
        pack = interview_prep_for_job(job_id, write_file=True)
        return {
            "interview_prep": pack.get("interview_prep") or pack,
            "pipeline_stage": "interview_prep_done",
            "stages_completed": ["interview_prep"],
            "progress_log": ["Interview prep pack generated"],
        }
    except InterviewPrepError as exc:
        return {
            "warnings": [f"Interview prep skipped: {exc}"],
            "pipeline_stage": "interview_prep_failed",
            "stages_completed": ["interview_prep"],
        }
    except Exception as exc:
        return {
            "warnings": [f"Interview prep failed: {exc}"],
            "pipeline_stage": "interview_prep_failed",
            "stages_completed": ["interview_prep"],
        }
