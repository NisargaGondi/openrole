"""Routing helpers for conditional edges.

Pipeline shape (Dec 2026 revamp)::

    START ─ ingest? ─ route_existing ─ liveness? ─ evaluate? ─┐
                                                                │ (qualify gate)
                    ┌──────────────── fanout ───────────────────┘
                    │                    │                       │
              people branch        resume branch          interview-prep branch
   extract → discover → validate   optimize_resume          interview_prep
   → persist → prepare_outreach         │                       │
   → research → drafts                  │                       │
                    │                    │                       │
               people_done          resume_done                  │
                    └──────────── join (waits for all) ──────────┘
                                         │
                       application answers? → finalize

The three branches are independent (resume tailoring never needed contacts),
so they run concurrently instead of back to back. Every branch always reaches
its ``*_done`` node — skipped work short-circuits — so the join never waits on
a branch that was not started.
"""

from __future__ import annotations

from typing import Literal

from openrole.graph.state import OpenRoleState
from openrole.schemas.pipeline import PipelineOptions


def pipeline_options(state: OpenRoleState) -> PipelineOptions:
    return PipelineOptions.from_state(state.get("pipeline_options"))


def route_entry(state: OpenRoleState) -> Literal["ingest", "route_existing"]:
    if state.get("job_id"):
        return "route_existing"
    return "ingest"


def route_after_ingest(state: OpenRoleState) -> Literal["route_existing", "finalize"]:
    if state.get("errors") and not state.get("job_id"):
        return "finalize"
    return "route_existing"


def _has_branch_work(opts: PipelineOptions) -> bool:
    return bool(
        opts.run_people
        or opts.run_research
        or opts.run_outreach
        or opts.run_resume
        or opts.run_interview_prep
        or opts.run_application_prep
        or (opts.run_application and opts.application_questions)
    )


def qualification_stop_reason(state: OpenRoleState) -> str | None:
    opts = pipeline_options(state)
    if not opts.override_hard_stops and (state.get("liveness") or {}).get("status") == "expired":
        return "The posting expired."
    evaluation = state.get("evaluation") or {}
    if state.get("qualify_block") and not opts.override_hard_stops:
        if evaluation.get("error"):
            return f"Evaluation failed: {evaluation['error']}"
        return "The evaluation found a hard stop."
    if opts.min_eval_score is None:
        return None
    try:
        score = float(evaluation.get("score"))
    except (TypeError, ValueError):
        return "Evaluation did not produce a usable score."
    if not score >= opts.min_eval_score:
        return f"Evaluation scored {score:g}/5. This run requires {opts.min_eval_score:g}/5."
    return None


def route_after_qualify(state: OpenRoleState) -> Literal["fanout", "finalize"]:
    if qualification_stop_reason(state):
        return "finalize"
    return "fanout" if _has_branch_work(pipeline_options(state)) else "finalize"


def route_existing_job(state: OpenRoleState) -> Literal["check_liveness", "evaluate", "fanout", "finalize"]:
    opts = pipeline_options(state)
    if opts.run_liveness:
        return "check_liveness"
    if opts.run_evaluate:
        return "evaluate"
    return route_after_qualify(state)


def route_after_liveness(state: OpenRoleState) -> Literal["evaluate", "fanout", "finalize"]:
    opts = pipeline_options(state)
    liveness = state.get("liveness") or {}
    if liveness.get("status") == "expired" and not opts.override_hard_stops:
        return "finalize"
    if opts.run_evaluate:
        return "evaluate"
    return route_after_qualify(state)


def route_after_evaluate(state: OpenRoleState) -> Literal["fanout", "finalize"]:
    return route_after_qualify(state)


def interview_prep_enabled(state: OpenRoleState) -> bool:
    opts = pipeline_options(state)
    if not opts.run_interview_prep:
        return False
    return not (state.get("qualify_block") and not opts.override_hard_stops)


# --- People / outreach branch --------------------------------------------------


def route_people_start(state: OpenRoleState) -> Literal["extract_context", "prepare_outreach", "people_done"]:
    opts = pipeline_options(state)
    if opts.run_people:
        return "extract_context"
    if opts.run_research or opts.run_outreach:
        return "prepare_outreach"
    return "people_done"


def route_after_extract(state: OpenRoleState) -> Literal["discover_candidates", "people_done"]:
    return "discover_candidates" if state.get("search_context") else "people_done"


def route_after_discover(state: OpenRoleState) -> Literal["validate_contacts", "people_done"]:
    return "validate_contacts" if state.get("contact_candidates") else "people_done"


def route_after_validate(state: OpenRoleState) -> Literal["persist_contacts", "people_done"]:
    return "persist_contacts" if state.get("contacts") else "people_done"


def route_after_persist(state: OpenRoleState) -> Literal["prepare_outreach", "people_done"]:
    opts = pipeline_options(state)
    if not state.get("contact_count"):
        return "people_done"
    if opts.run_research or opts.run_outreach:
        return "prepare_outreach"
    return "people_done"


def route_after_prepare_outreach(state: OpenRoleState) -> Literal["batch_research", "batch_drafts", "people_done"]:
    opts = pipeline_options(state)
    if not state.get("contact_ids"):
        return "people_done"
    if opts.run_research:
        return "batch_research"
    if opts.run_outreach:
        return "batch_drafts"
    return "people_done"


def route_after_research(state: OpenRoleState) -> Literal["batch_drafts", "people_done"]:
    opts = pipeline_options(state)
    return "batch_drafts" if opts.run_outreach and state.get("contact_ids") else "people_done"


# --- Resume branch ---------------------------------------------------------------


def route_resume_start(state: OpenRoleState) -> Literal["optimize_resume", "resume_done"]:
    return "optimize_resume" if pipeline_options(state).run_resume else "resume_done"


# --- After join -------------------------------------------------------------------


def route_after_join(state: OpenRoleState) -> Literal["prepare_application", "finalize"]:
    opts = pipeline_options(state)
    if opts.run_application and opts.application_questions:
        return "prepare_application"
    return "finalize"


def dispatch_app_answers(state: OpenRoleState):
    sends = should_dispatch_app_answers(state)
    if sends:
        return sends
    return "skip_app_answers"


def should_dispatch_app_answers(state: OpenRoleState) -> list:
    from langgraph.types import Send

    opts = pipeline_options(state)
    questions = state.get("application_questions") or opts.application_questions
    if not questions:
        return []
    return [
        Send(
            "app_answer_worker",
            {
                "job_id": state["job_id"],
                "question": q,
                "resume_label": opts.resume_label,
            },
        )
        for q in questions
    ]
