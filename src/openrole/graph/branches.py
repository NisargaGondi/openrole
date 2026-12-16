"""Branch runners: each pipeline branch is ONE LangGraph node.

LangGraph executes parallel branches in lock-step supersteps: a superstep ends
only when every node in it has finished. If the people branch were a chain of
seven graph nodes next to a single long ``optimize_resume`` node, every people
step after the first would wait for the resume step to finish — no real
overlap. Running each branch as a single node keeps the three branches truly
concurrent; the sub-steps inside a branch still stream live progress through
LangGraph's custom stream channel, exactly like separate nodes did.
"""

from __future__ import annotations

import time
from typing import Any, Callable

from openrole.agents.pipeline_progress import stamp
from openrole.graph.nodes.apply import optimize_resume_node
from openrole.graph.nodes.batch_outreach import batch_drafts_node, batch_research_node
from openrole.graph.nodes.people import (
    discover_candidates_node,
    extract_context_node,
    persist_contacts_node,
    prepare_outreach_node,
    validate_contacts_node,
)
from openrole.graph.routing import (
    route_after_discover,
    route_after_extract,
    route_after_persist,
    route_after_prepare_outreach,
    route_after_research,
    route_after_validate,
    route_people_start,
    route_resume_start,
)
from openrole.graph.state import OpenRoleState

# Keys whose LangGraph channels use an ``operator.add`` reducer.
LIST_KEYS = frozenset(
    {
        "research_briefs",
        "outreach_drafts",
        "draft_evaluations",
        "application_answers",
        "stages_completed",
        "progress_log",
        "warnings",
        "errors",
    }
)

STEP_LABELS = {
    "extract_context": "Job context",
    "discover_candidates": "People discovery",
    "validate_contacts": "Contact validation",
    "persist_contacts": "Save contacts",
    "prepare_outreach": "Outreach prep",
    "batch_research": "Contact research",
    "batch_drafts": "Outreach drafts",
    "optimize_resume": "Resume tailoring",
    "application_package": "Application package",
}

_PEOPLE_STEPS: dict[str, tuple[Callable[[OpenRoleState], dict], Callable[[OpenRoleState], str]]] = {
    "extract_context": (extract_context_node, route_after_extract),
    "discover_candidates": (discover_candidates_node, route_after_discover),
    "validate_contacts": (validate_contacts_node, route_after_validate),
    "persist_contacts": (persist_contacts_node, route_after_persist),
    "prepare_outreach": (prepare_outreach_node, route_after_prepare_outreach),
    "batch_research": (batch_research_node, route_after_research),
    "batch_drafts": (batch_drafts_node, lambda _s: "people_done"),
}


def _emit(step: str, update: dict[str, Any]) -> None:
    """Send a sub-step update on LangGraph's custom stream (no-op if not streaming)."""
    try:
        from langgraph.config import get_stream_writer

        writer = get_stream_writer()
    except Exception:  # noqa: BLE001 — outside a graph run (tests, direct calls)
        return
    try:
        writer({"node": step, "update": update})
    except Exception:  # noqa: BLE001
        pass


def _merge(local: dict[str, Any], delta: dict[str, Any], update: dict[str, Any]) -> None:
    for key, value in update.items():
        if key.startswith("_"):
            continue
        if key in LIST_KEYS:
            items = list(value or [])
            local[key] = list(local.get(key) or []) + items
            delta[key] = list(delta.get(key) or []) + items
        else:
            local[key] = value
            delta[key] = value


def _run_step(
    step: str,
    fn: Callable[[OpenRoleState], dict],
    local: dict[str, Any],
    delta: dict[str, Any],
    timings: dict[str, float],
) -> None:
    from openrole.api.pipeline_cancel import check_cancelled

    check_cancelled()
    started = time.perf_counter()
    update = dict(fn(local) or {})
    # A step that caught the cancel internally must not have its partial
    # result saved as if it finished.
    check_cancelled()
    elapsed = time.perf_counter() - started
    timings[step] = round(elapsed, 1)
    label = STEP_LABELS.get(step, step)
    update["progress_log"] = list(update.get("progress_log") or []) + [
        stamp(f"{label} finished in {elapsed:.0f}s")
    ]
    _emit(step, update)
    _merge(local, delta, update)


def _finish(delta: dict[str, Any], *, branch: str, timings: dict[str, float]) -> dict[str, Any]:
    # Sub-step progress was already streamed live; do not replay it.
    delta.pop("progress_log", None)
    out = dict(delta)
    out["stages_completed"] = list(delta.get("stages_completed") or []) + [branch]
    out["stage_timings"] = timings
    out["_streamed"] = True
    return out


def people_branch_node(state: OpenRoleState) -> dict[str, Any]:
    """People discovery → validation → persist → research → outreach drafts."""
    local: dict[str, Any] = dict(state)
    delta: dict[str, Any] = {}
    timings: dict[str, float] = {}
    step = route_people_start(local)
    guard = 0
    while step != "people_done" and guard < 16:
        guard += 1
        fn, route = _PEOPLE_STEPS[step]
        _run_step(step, fn, local, delta, timings)
        step = route(local)
    return _finish(delta, branch="people_branch", timings=timings)


def resume_branch_node(state: OpenRoleState) -> dict[str, Any]:
    """Resume scoring + tailored CV (independent of contacts, so it runs alongside)."""
    local: dict[str, Any] = dict(state)
    delta: dict[str, Any] = {}
    timings: dict[str, float] = {}
    if route_resume_start(local) == "optimize_resume":
        _run_step("optimize_resume", optimize_resume_node, local, delta, timings)
    return _finish(delta, branch="resume_branch", timings=timings)


def application_branch_node(state: OpenRoleState) -> dict[str, Any]:
    """Application package (apply URL → form questions → drafted answers). Never submits."""
    from openrole.schemas.pipeline import PipelineOptions

    opts = PipelineOptions.from_state(state.get("pipeline_options"))
    job_id = state.get("job_id")
    delta: dict[str, Any] = {}
    timings: dict[str, float] = {}
    if opts.run_application_prep and job_id:

        def _prep(local_state: OpenRoleState) -> dict:
            from openrole.agents.apply_package import prepare_application_package

            lines: list[str] = []
            result = prepare_application_package(
                job_id, on_progress=lambda m: lines.append(stamp(m)),
                **({"preserve_existing": True} if opts.preserve_saved_work else {}),
            )
            out: dict[str, Any] = {"progress_log": lines}
            if result.get("ready"):
                out["stages_completed"] = ["application_package"]
            if result.get("error"):
                from openrole.agents.readiness import friendly_prep_error

                out["warnings"] = [
                    f"Application package: {friendly_prep_error(result['error'], result.get('apply_url'))}"
                ]
            return out

        _run_step("application_package", _prep, dict(state), delta, timings)
    return _finish(delta, branch="application_branch", timings=timings)
