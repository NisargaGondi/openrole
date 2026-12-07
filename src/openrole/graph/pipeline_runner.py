"""Run, stream, and resume the OpenRole LangGraph pipeline."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterator
from uuid import uuid4

from langgraph.types import Command

from openrole.graph.checkpoint import make_thread_id, run_config
from openrole.graph.main_graph import build_graph, get_pipeline_graph
from openrole.graph.state import OpenRoleState
from openrole.schemas.pipeline import PipelineOptions


@dataclass
class PipelineRunResult:
    state: dict[str, Any]
    interrupted: bool = False
    interrupts: list[Any] = field(default_factory=list)
    thread_id: str = ""
    run_id: str = ""


def _initial_state(
    *,
    job_id: str | None = None,
    job_url: str | None = None,
    job_text: str | None = None,
    options: PipelineOptions | None = None,
    thread_id: str | None = None,
    run_id: str | None = None,
) -> OpenRoleState:
    rid = run_id or str(uuid4())[:8]
    tid = thread_id or (make_thread_id(job_id=job_id, run_id=rid) if job_id else f"new:{rid}")
    state: OpenRoleState = {
        "errors": [],
        "warnings": [],
        "research_briefs": [],
        "outreach_drafts": [],
        "draft_evaluations": [],
        "application_answers": [],
        "stages_completed": [],
        "progress_log": [],
        "pipeline_options": (options or PipelineOptions()).to_state_dict(),
        "thread_id": tid,
        "run_id": rid,
    }
    if job_id:
        state["job_id"] = job_id
    if job_url:
        state["job_url"] = job_url
    if job_text:
        state["job_description_text"] = job_text
    return state


def run_job_pipeline_sync(
    job_id: str,
    *,
    options: PipelineOptions | None = None,
    thread_id: str | None = None,
) -> dict[str, Any]:
    """Run full pipeline for an existing job; returns final state (may include __interrupt__)."""
    result = run_pipeline_until_pause(
        job_id=job_id,
        options=options,
        thread_id=thread_id,
    )
    return _merge_interrupt_result(result)


def run_pipeline_sync(
    *,
    job_url: str | None = None,
    job_text: str | None = None,
    options: PipelineOptions | None = None,
    use_legacy_ingest_only: bool = False,
) -> dict[str, Any]:
    if use_legacy_ingest_only:
        app = build_graph(include_people_discovery=False)
        initial: OpenRoleState = {"errors": [], "warnings": []}
        if job_url:
            initial["job_url"] = job_url
        if job_text:
            initial["job_description_text"] = job_text
        return app.invoke(initial)

    result = run_pipeline_until_pause(
        job_url=job_url,
        job_text=job_text,
        options=options,
    )
    return _merge_interrupt_result(result)


def run_pipeline_until_pause(
    *,
    job_id: str | None = None,
    job_url: str | None = None,
    job_text: str | None = None,
    options: PipelineOptions | None = None,
    thread_id: str | None = None,
) -> PipelineRunResult:
    app = get_pipeline_graph()
    initial = _initial_state(
        job_id=job_id,
        job_url=job_url,
        job_text=job_text,
        options=options,
        thread_id=thread_id,
    )
    config = run_config(thread_id=initial["thread_id"])
    raw = app.invoke(initial, config=config)
    interrupted = bool(raw.get("__interrupt__"))
    interrupts = list(raw.get("__interrupt__") or [])
    if not interrupts:
        snap = app.get_state(config)
        interrupts = list(snap.interrupts or ())
    return PipelineRunResult(
        state=dict(raw),
        interrupted=interrupted,
        interrupts=interrupts,
        thread_id=initial["thread_id"],
        run_id=initial["run_id"],
    )


def resume_pipeline(
    thread_id: str,
    *,
    approved: bool = True,
    resume_value: dict[str, Any] | None = None,
) -> PipelineRunResult:
    """Resume after interrupt; pass approved=False to stop at gate."""
    app = get_pipeline_graph()
    config = run_config(thread_id=thread_id)
    payload = resume_value if resume_value is not None else {"approved": approved}
    raw = app.invoke(Command(resume=payload), config=config)
    interrupted = bool(raw.get("__interrupt__"))
    interrupts = list(raw.get("__interrupt__") or [])
    if not interrupts:
        snap = app.get_state(config)
        interrupts = list(snap.interrupts or ())
    return PipelineRunResult(
        state=dict(raw),
        interrupted=interrupted,
        interrupts=interrupts,
        thread_id=thread_id,
        run_id=(raw.get("run_id") or ""),
    )


def run_pipeline_to_completion(
    *,
    job_id: str | None = None,
    job_url: str | None = None,
    job_text: str | None = None,
    options: PipelineOptions | None = None,
    auto_approve: bool = False,
) -> dict[str, Any]:
    """Run until complete, optionally auto-approving review gates (for tests)."""
    result = run_pipeline_until_pause(
        job_id=job_id,
        job_url=job_url,
        job_text=job_text,
        options=options,
    )
    while result.interrupted and auto_approve:
        result = resume_pipeline(result.thread_id, approved=True)
    return _merge_interrupt_result(result)


def stream_and_run(
    *,
    job_id: str | None = None,
    job_url: str | None = None,
    job_text: str | None = None,
    options: PipelineOptions | None = None,
    thread_id: str | None = None,
) -> PipelineRunResult:
    """Stream updates while running; return final or interrupted state."""
    app = get_pipeline_graph()
    initial = _initial_state(
        job_id=job_id,
        job_url=job_url,
        job_text=job_text,
        options=options,
        thread_id=thread_id,
    )
    config = run_config(thread_id=initial["thread_id"])
    list(app.stream(initial, config=config, stream_mode=_STREAM_MODES, subgraphs=True))
    snap = app.get_state(config)
    values = dict(snap.values or {})
    interrupts = list(snap.interrupts or ())
    return PipelineRunResult(
        state=values,
        interrupted=bool(interrupts),
        interrupts=interrupts,
        thread_id=initial["thread_id"],
        run_id=initial.get("run_id") or "",
    )


_STREAM_MODES = ["updates", "custom"]


def _yield_stream_chunks(chunk) -> Iterator[tuple[str, dict[str, Any]]]:
    """Normalize LangGraph stream chunks to (node_name, update) pairs.

    With ``subgraphs=True`` and several stream modes a chunk is
    ``(namespace, mode, data)``. ``custom`` events come from branch runners
    (``openrole.graph.branches``) as ``{"node": step, "update": {...}}`` so each
    sub-step reports progress exactly like a standalone graph node.
    """
    mode = "updates"
    data = chunk
    if isinstance(chunk, tuple):
        if len(chunk) == 3:
            _namespace, mode, data = chunk
        elif len(chunk) == 2:
            first, second = chunk
            if isinstance(first, str) and first in ("updates", "custom", "values"):
                mode, data = first, second
            else:
                data = second
    if mode == "custom":
        if isinstance(data, dict) and data.get("node"):
            update = data.get("update")
            yield str(data["node"]), update if isinstance(update, dict) else {"_raw": update}
        return
    if mode != "updates" or not isinstance(data, dict):
        return
    for node_name, update in data.items():
        yield node_name, update if isinstance(update, dict) else {"_raw": update}


def release_thread(thread_id: str) -> None:
    """Drop a finished run's checkpoints (MemorySaver otherwise grows forever)."""
    if not thread_id:
        return
    try:
        from openrole.graph.checkpoint import get_checkpointer

        get_checkpointer().delete_thread(thread_id)
    except Exception:  # noqa: BLE001
        pass


def stream_pipeline_updates(
    *,
    job_id: str | None = None,
    job_url: str | None = None,
    job_text: str | None = None,
    options: PipelineOptions | None = None,
    thread_id: str | None = None,
) -> Iterator[tuple[str, dict[str, Any]]]:
    """Stream per-node updates (stream_mode=updates) for Pipeline UI progress."""
    app = get_pipeline_graph()
    initial = _initial_state(
        job_id=job_id,
        job_url=job_url,
        job_text=job_text,
        options=options,
        thread_id=thread_id,
    )
    config = run_config(thread_id=initial["thread_id"])
    yield "__meta__", {"thread_id": initial["thread_id"], "run_id": initial["run_id"]}
    for chunk in app.stream(initial, config=config, stream_mode=_STREAM_MODES, subgraphs=True):
        yield from _yield_stream_chunks(chunk)


def stream_pipeline_resume_updates(*, thread_id: str) -> Iterator[tuple[str, dict[str, Any]]]:
    """Stream updates after resuming from an interrupt gate."""
    app = get_pipeline_graph()
    config = run_config(thread_id=thread_id)
    for chunk in app.stream(
        Command(resume={"approved": True}),
        config=config,
        stream_mode=_STREAM_MODES,
        subgraphs=True,
    ):
        yield from _yield_stream_chunks(chunk)


def stream_pipeline_until_done(
    *,
    job_id: str | None = None,
    job_url: str | None = None,
    job_text: str | None = None,
    options: PipelineOptions | None = None,
    thread_id: str | None = None,
    auto_approve: bool = False,
) -> Iterator[tuple[str, dict[str, Any]]]:
    """Stream pipeline updates; optionally auto-resume past HITL review gates."""
    tid = thread_id
    for node_name, update in stream_pipeline_updates(
        job_id=job_id,
        job_url=job_url,
        job_text=job_text,
        options=options,
        thread_id=thread_id,
    ):
        if node_name == "__meta__":
            tid = update.get("thread_id") or tid
        yield node_name, update

    if not auto_approve or not tid:
        return

    while True:
        snap = get_pipeline_state(tid)
        if not snap.get("interrupts"):
            break
        act_log_msg = "Auto-continuing past review gate…"
        yield "__log__", {"message": act_log_msg}
        for node_name, update in stream_pipeline_resume_updates(thread_id=tid):
            yield node_name, update
        snap = get_pipeline_state(tid)
        if not snap.get("interrupts"):
            break


def get_pipeline_state(thread_id: str) -> dict[str, Any]:
    app = get_pipeline_graph()
    snap = app.get_state(run_config(thread_id=thread_id))
    return {
        "values": dict(snap.values or {}),
        "next": list(snap.next or ()),
        "interrupts": [
            {"id": i.id, "value": i.value} for i in (snap.interrupts or ())
        ],
    }


def _merge_interrupt_result(result: PipelineRunResult) -> dict[str, Any]:
    state = dict(result.state)
    if result.interrupted:
        state["__interrupt__"] = result.interrupts
        state["interrupted"] = True
        state["thread_id"] = result.thread_id
    return state
