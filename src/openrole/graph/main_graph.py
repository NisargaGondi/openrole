"""Unified LangGraph pipeline: qualify gate, then three concurrent branches.

See ``openrole.graph.routing`` for the shape. Human review happens where it
always actually happened — on drafts and applications in the UI before
anything is sent or submitted — not at graph interrupts. The old
``outreach_review`` / ``application_review`` interrupts were only resumable
from the retired Streamlit UI; the web UI auto-approved them, and single-stage
runs stopped there forever without saving run metadata.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Any

from langgraph.graph import END, START, StateGraph

from openrole.graph.branches import application_branch_node, people_branch_node, resume_branch_node
from openrole.graph.checkpoint import get_checkpointer
from openrole.graph.nodes.apply import (
    app_answer_worker_node,
    finalize_application_node,
    prepare_application_node,
)
from openrole.graph.nodes.finalize import finalize_node
from openrole.graph.nodes.ingest import ingest_node
from openrole.graph.nodes.interview import interview_prep_node
from openrole.graph.nodes.people import (
    discover_candidates_node,
    extract_context_node,
    persist_contacts_node,
    validate_contacts_node,
)
from openrole.graph.nodes.qualify import check_liveness_node, evaluate_node
from openrole.graph.routing import (
    dispatch_app_answers,
    route_after_evaluate,
    route_after_ingest,
    route_after_join,
    route_after_liveness,
    route_entry,
    route_existing_job,
)
from openrole.graph.state import OpenRoleState
from openrole.schemas.pipeline import PipelineOptions


def _route_existing_wrapper(state: OpenRoleState) -> dict:
    """Load the saved evaluation when this run will not re-evaluate.

    Runs started from the web UI skip qualification, so a job whose saved
    evaluation has hard stops (expired, citizenship required, ...) still got
    people discovery and outreach. Respect those stops unless overridden.
    """
    out: dict = {"pipeline_stage": "routing"}
    opts = PipelineOptions.from_state(state.get("pipeline_options"))
    job_id = state.get("job_id")
    if not job_id or opts.run_evaluate or state.get("evaluation"):
        return out
    try:
        from openrole.db.models import Job
        from openrole.db.session import session_scope

        with session_scope() as session:
            job = session.get(Job, job_id)
            stored = dict(((job.raw_payload or {}).get("evaluation") or {})) if job else {}
    except Exception:  # noqa: BLE001
        return out
    if not stored or stored.get("error"):
        return out
    out["evaluation"] = stored
    stops = [str(s) for s in (stored.get("hard_stops") or []) if s]
    if stops and not opts.override_hard_stops:
        out["qualify_block"] = True
        out["warnings"] = [
            "Stopped: the saved evaluation has hard stops ("
            + "; ".join(stops[:2])
            + "). Re-run Qualify, or override hard stops to continue."
        ]
        out["progress_log"] = [out["warnings"][0]]
    return out


def _fanout_node(state: OpenRoleState) -> dict:
    return {"pipeline_stage": "branches_started"}


def _join_node(state: OpenRoleState) -> dict:
    return {"pipeline_stage": "branches_joined", "stages_completed": ["join"]}


def _skip_app_node(state: OpenRoleState) -> dict:
    return {"pipeline_stage": "app_skipped", "stages_completed": ["skip_app_answers"]}


@lru_cache(maxsize=1)
def get_pipeline_graph():
    """Compile once with a checkpointer (state snapshots for the SSE worker)."""
    graph = StateGraph(OpenRoleState)

    graph.add_node("ingest", ingest_node)
    graph.add_node("route_existing", _route_existing_wrapper)
    graph.add_node("check_liveness", check_liveness_node)
    graph.add_node("evaluate", evaluate_node)
    graph.add_node("fanout", _fanout_node)

    # Three independent branches — each a single node so they overlap fully.
    graph.add_node("people_branch", people_branch_node)
    graph.add_node("resume_branch", resume_branch_node)
    graph.add_node("interview_prep", interview_prep_node)
    graph.add_node("application_branch", application_branch_node)
    graph.add_node("join", _join_node)

    graph.add_node("prepare_application", prepare_application_node)
    graph.add_node("app_answer_worker", app_answer_worker_node)
    graph.add_node("skip_app_answers", _skip_app_node)
    graph.add_node("finalize_application", finalize_application_node)
    graph.add_node("finalize", finalize_node)

    graph.add_conditional_edges(START, route_entry, {"ingest": "ingest", "route_existing": "route_existing"})
    graph.add_conditional_edges(
        "ingest",
        route_after_ingest,
        {"route_existing": "route_existing", "finalize": "finalize"},
    )
    graph.add_conditional_edges(
        "route_existing",
        route_existing_job,
        {
            "check_liveness": "check_liveness",
            "evaluate": "evaluate",
            "fanout": "fanout",
            "finalize": "finalize",
        },
    )
    graph.add_conditional_edges(
        "check_liveness",
        route_after_liveness,
        {"evaluate": "evaluate", "fanout": "fanout", "finalize": "finalize"},
    )
    graph.add_conditional_edges(
        "evaluate",
        route_after_evaluate,
        {"fanout": "fanout", "finalize": "finalize"},
    )

    graph.add_edge("fanout", "people_branch")
    graph.add_edge("fanout", "resume_branch")
    graph.add_edge("fanout", "interview_prep")
    graph.add_edge("fanout", "application_branch")
    # Waiting edge: join runs once, after every branch has finished.
    graph.add_edge(["people_branch", "resume_branch", "interview_prep", "application_branch"], "join")

    graph.add_conditional_edges(
        "join",
        route_after_join,
        {"prepare_application": "prepare_application", "finalize": "finalize"},
    )
    graph.add_conditional_edges(
        "prepare_application",
        dispatch_app_answers,
        ["app_answer_worker", "skip_app_answers"],
    )
    graph.add_edge("app_answer_worker", "finalize_application")
    graph.add_edge("skip_app_answers", "finalize_application")
    graph.add_edge("finalize_application", "finalize")
    graph.add_edge("finalize", END)

    return graph.compile(checkpointer=get_checkpointer())


# --- Backward-compatible entrypoints ---


def build_graph(*, include_people_discovery: bool = False):
    """Legacy: ingest-only or ingest+people (no checkpointer)."""
    graph = StateGraph(OpenRoleState)
    graph.add_node("ingest", ingest_node)
    graph.add_edge(START, "ingest")
    if include_people_discovery:
        for name, fn in [
            ("extract_context", extract_context_node),
            ("discover_candidates", discover_candidates_node),
            ("validate_contacts", validate_contacts_node),
            ("persist_contacts", persist_contacts_node),
        ]:
            graph.add_node(name, fn)
        graph.add_conditional_edges(
            "ingest",
            lambda s: "extract_context"
            if s.get("job_id") and not s.get("errors")
            else "end",
            {"extract_context": "extract_context", "end": END},
        )
        graph.add_edge("extract_context", "discover_candidates")
        graph.add_edge("discover_candidates", "validate_contacts")
        graph.add_conditional_edges(
            "validate_contacts",
            lambda s: "persist" if s.get("contacts") else "end",
            {"persist": "persist_contacts", "end": END},
        )
        graph.add_edge("persist_contacts", END)
    else:
        graph.add_edge("ingest", END)
    return graph.compile()


def run_pipeline(
    *,
    job_url: str | None = None,
    job_text: str | None = None,
    run_people_discovery: bool = False,
) -> dict:
    from openrole.graph.pipeline_runner import run_pipeline_sync

    opts = PipelineOptions.people_only() if run_people_discovery else PipelineOptions(
        run_people=False,
        run_research=False,
        run_outreach=False,
        run_resume=False,
    )
    return run_pipeline_sync(
        job_url=job_url,
        job_text=job_text,
        options=opts,
        use_legacy_ingest_only=not run_people_discovery,
    )


def discover_people_via_graph(job_id: str) -> dict[str, Any]:
    from openrole.graph.pipeline_runner import run_job_pipeline_sync

    return run_job_pipeline_sync(job_id, options=PipelineOptions.people_only())


def discover_and_prepare_outreach_via_graph(job_id: str) -> dict[str, Any]:
    from openrole.graph.pipeline_runner import run_job_pipeline_sync

    return run_job_pipeline_sync(job_id, options=PipelineOptions.outreach_prep())
