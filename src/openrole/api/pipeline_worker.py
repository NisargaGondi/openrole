"""Background pipeline execution — survives SSE client disconnect."""

from __future__ import annotations

import os
import threading
import time
from datetime import datetime, timezone
from queue import Empty, Queue
from typing import Any
from uuid import uuid4

from openrole.agents.pipeline_progress import merge_stream_logs, stamp
from openrole.api.activity_store import log as act_log
from openrole.api.pipeline_run_store import finish_run, is_cancel_requested, is_running, start_run, update_run_phase
from openrole.graph.pipeline_runner import get_pipeline_state, stream_pipeline_until_done
from openrole.schemas.pipeline import PipelineOptions

_DONE = object()

# Sub-steps streamed live from inside a branch node. Their updates are repeated
# in the branch's own summary update (marked ``_streamed``), so counting both
# would double the totals.
_BRANCH_SUBSTEPS = frozenset(
    {
        "extract_context",
        "discover_candidates",
        "validate_contacts",
        "persist_contacts",
        "prepare_outreach",
        "batch_research",
        "batch_drafts",
        "optimize_resume",
        "application_package",
    }
)

# Notes that describe normal work, not problems ("finished with issues" used to
# fire on every run because of these).
_INFO_WARNING_PREFIXES = (
    "LLM low score for",
    "AI-guessed email",
    "Batch email guess",
    "GitHub profile fetch failed",
    "Dropped ",
    "Personal website fetch failed",
    "Department filter:",
    "City-strict mode:",
    "Tavily [",
    "Tavily total:",
    "Apollo not configured",
    "CareerShift added",
    "CareerShift returned no valid contacts",
    "CareerShift validation rejected",
    "Location backfill:",
)
# Informational lines that name the company first ("acme.ai does not receive mail ...").
_INFO_WARNING_PARTS = ("does not receive mail",)


def _accumulate(acc: dict, node_name: str, update: dict) -> None:
    """Keep run totals from the stream itself (the end-of-run checkpoint read
    came back empty once while two pipelines ran: "0 contacts · 0 drafts" for a
    run that saved 10 contacts and 20 drafts)."""
    if node_name in _BRANCH_SUBSTEPS and not update.get("_streamed"):
        return
    if update.get("contact_count") is not None:
        acc["contact_count"] = update["contact_count"]
    acc["drafts"] += len(update.get("outreach_drafts") or [])
    acc["warnings"] += list(update.get("warnings") or [])
    acc["errors"] += list(update.get("errors") or [])
    if update.get("stop_reason"):
        acc["stop_reason"] = update["stop_reason"]
    timings = update.get("stage_timings")
    if isinstance(timings, dict):
        acc["stage_timings"].update(timings)


def real_warnings(warnings: list) -> list:
    return [
        w for w in warnings or []
        if not str(w).startswith(_INFO_WARNING_PREFIXES) and not any(p in str(w) for p in _INFO_WARNING_PARTS)
    ]

_lock = threading.Lock()
class _Broadcast:
    """One run's events, copied to every viewer.

    A double-click or a second tab used to read from the same queue, so the
    events were split between them and one viewer never saw "done". Each
    viewer now gets its own queue, starting with everything sent so far.
    """

    _HISTORY = 400

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._subs: list[Queue] = []
        self._history: list[Any] = []

    def put(self, item: Any) -> None:
        with self._lock:
            self._history.append(item)
            if len(self._history) > self._HISTORY:
                # Keep the first events (start) and the latest ones.
                del self._history[1:-(self._HISTORY - 1)]
            subs = list(self._subs)
        for sub in subs:
            sub.put(item)

    def subscribe(self) -> Queue:
        sub: Queue = Queue()
        with self._lock:
            for item in self._history:
                sub.put(item)
            self._subs.append(sub)
        return sub


_queues: dict[str, _Broadcast] = {}
_threads: dict[str, threading.Thread] = {}


def _slot_count() -> int:
    from openrole.config import get_settings

    return max(1, int(get_settings().pipeline_max_concurrent))


# Concurrent full pipelines (each already fans out internally). Autopilot may
# queue many jobs; extra runs wait for a slot instead of tripping rate limits.
_PIPELINE_SLOTS = threading.BoundedSemaphore(_slot_count())


def queued_or_running_job_ids() -> list[str]:
    with _lock:
        return [job_id for job_id, t in _threads.items() if t.is_alive()]


def emit_cancel_ack(job_id: str) -> bool:
    """Push immediate SSE event so the UI acknowledges cancel without waiting for a node."""
    from openrole.agents.pipeline_progress import stamp
    from openrole.api.activity_store import log as act_log
    from openrole.api.pipeline_run_store import get_active_runs

    with _lock:
        q = _queues.get(job_id)
    if not q:
        return False
    meta = next((r for r in get_active_runs() if r.get("job_id") == job_id), {}) or {}
    msg = stamp("Cancel requested — stopping after current step…")
    act_log(
        msg,
        level="warn",
        icon="alert",
        job_id=job_id,
        company=meta.get("company"),
        role=meta.get("role"),
        step=meta.get("step"),
    )
    q.put({"type": "cancelling", "message": msg, "company": meta.get("company"), "role": meta.get("role")})
    return True


def ensure_pipeline_thread(
    job_id: str,
    opts: PipelineOptions | None,
    *,
    step: str,
    company: str | None,
    role: str | None = None,
    retry_attempt_id: str | None = None,
) -> Queue:
    """Start pipeline in a background thread if not already running; return event queue."""
    from openrole.api.pipeline_retry import STAGE_OPTIONS, PipelineRetryConflict, completed_stage, retry_plan
    from openrole.db.repository import get_job_with_company, record_pipeline_attempt
    from openrole.db.session import session_scope

    with _lock:
        if job_id in _queues and _threads.get(job_id, threading.Thread()).is_alive():
            if retry_attempt_id:
                raise PipelineRetryConflict("Preparation is already running for this role.")
            return _queues[job_id].subscribe()
        if is_running(job_id):
            if retry_attempt_id:
                raise PipelineRetryConflict("This role already has work in progress.")
            # Another run (a Path A resume rewrite) owns this job. Both write the
            # tailored PDF and share one run-status entry, so refuse instead of
            # silently clobbering it.
            busy: Queue = Queue()
            busy.put(
                {
                    "type": "error",
                    "message": stamp("A resume rewrite is running for this role. Try again when it finishes."),
                    "company": company,
                    "role": role,
                }
            )
            busy.put(_DONE)
            return busy

        original_opts = opts
        completed: set[str] = set()
        if retry_attempt_id:
            with session_scope() as session:
                job = get_job_with_company(session, job_id)
                previous = ((job.raw_payload or {}).get("pipeline_attempt") or {}) if job else {}
                if previous.get("id") != retry_attempt_id:
                    raise PipelineRetryConflict("This attempt has changed. Refresh and try again.")
                from openrole.api.pipeline_recovery import owner_alive

                if previous.get("status") == "running" and previous.get("pid") != os.getpid() and owner_alive(previous):
                    raise PipelineRetryConflict("This preparation is still running in another OpenRole process.")
                opts = retry_plan(session, job, previous)
                original_opts = PipelineOptions.model_validate(previous["options"])
                completed = {
                    stage for stage in (previous.get("completed") or ())
                    if stage in STAGE_OPTIONS and not getattr(opts, STAGE_OPTIONS[stage])
                }
                step = previous["step"]
        if opts is None or original_opts is None:
            raise ValueError("Pipeline options are required for a new run.")
        attempt_id = uuid4().hex
        attempt = {
            "id": attempt_id, "step": step, "status": "running",
            "started_at": datetime.now(timezone.utc).isoformat(),
            "pid": os.getpid(),  # a restart leaves this process gone: pipeline_recovery resumes it
            "options": original_opts.model_dump(mode="json"),
            "completed": sorted(completed),
        }
        if retry_attempt_id:
            attempt["retry_of"] = retry_attempt_id
        if not record_pipeline_attempt(job_id, attempt, new=True, replaces=retry_attempt_id):
            raise PipelineRetryConflict("This attempt has changed or the job is gone.")
        q = _Broadcast()
        _queues[job_id] = q
        start_run(job_id, step=step, company=company, role=role)
        update_run_phase(job_id, phase="Starting…")
        act_log(
            f"Pipeline started ({job_id[:8]}…)",
            icon="dot",
            job_id=job_id,
            company=company,
            role=role,
            step=step,
        )
        q.put(
            {
                "type": "start",
                "message": stamp("Pipeline started"),
                "company": company,
                "role": role,
                "step": step,
            }
        )

        def worker() -> None:
            from openrole.api.pipeline_cancel import PipelineCancelled, pipeline_cancel_context
            from openrole.api.usage_tracker import record_from_log_line
            from openrole.llm.tracking import llm_usage_context

            def _log(message: str, *, level: str = "info", icon: str | None = "dot") -> None:
                act_log(
                    message,
                    level=level,
                    icon=icon,
                    job_id=job_id,
                    company=company,
                    role=role,
                    step=step,
                )

            thread_id = ""
            started_at = time.monotonic()
            slot_held = False
            attempt_status = "failed"
            terminal_event: dict | None = None
            last_node = None
            acc: dict = {
                "contact_count": 0,
                "drafts": 0,
                "warnings": [],
                "errors": [],
                "stop_reason": None,
                "stage_timings": {},
            }
            try:
                # Cap concurrent pipelines (Autopilot can queue many jobs at once);
                # waiting runs show as "Queued" and still honor Cancel.
                if not _PIPELINE_SLOTS.acquire(blocking=False):
                    update_run_phase(job_id, phase="Queued: waiting for a free pipeline slot")
                    q.put({"type": "log", "message": stamp("Queued: waiting for a free pipeline slot"),
                           "node": "queue", "company": company, "role": role})
                    while not _PIPELINE_SLOTS.acquire(timeout=1.0):
                        if is_cancel_requested(job_id):
                            attempt_status = "cancelled"
                            raise PipelineCancelled(f"Pipeline cancelled ({job_id[:8]}…)")
                    started_at = time.monotonic()
                slot_held = True
                with (
                    pipeline_cancel_context(job_id),
                    llm_usage_context(job_id=job_id, company=company, pipeline_step=step),
                ):
                    for node_name, update in stream_pipeline_until_done(
                        job_id=job_id,
                        options=opts,
                        auto_approve=opts.auto_approve,
                    ):
                        if is_cancel_requested(job_id):
                            raise PipelineCancelled(f"Pipeline cancelled ({job_id[:8]}…)")
                        if node_name == "__meta__":
                            thread_id = update.get("thread_id") or thread_id
                            q.put({"type": "meta", "thread_id": thread_id})
                            continue
                        if node_name == "__log__":
                            line = str(update.get("message") or "")
                            if line:
                                _log(line)
                                q.put({"type": "log", "message": line, "node": "review", "company": company, "role": role})
                            continue
                        update_run_phase(job_id, node=node_name)
                        stage = completed_stage(node_name, update)
                        if stage and stage not in completed:
                            completed.add(stage)
                            record_pipeline_attempt(job_id, {
                                "id": attempt_id, "node": node_name, "completed": sorted(completed),
                            })
                            last_node = node_name
                        elif node_name != last_node:
                            record_pipeline_attempt(job_id, {"id": attempt_id, "node": node_name})
                            last_node = node_name
                        _accumulate(acc, node_name, update)
                        if update.get("_streamed"):
                            # Branch runner summary: its sub-steps already streamed.
                            continue
                        lines = merge_stream_logs(node_name, update)
                        live = bool(update.get("_live_progress"))
                        progress_set = set(update.get("progress_log") or [])
                        for line in lines:
                            if not (live and line in progress_set):
                                _log(line)
                                record_from_log_line(
                                    line, job_id=job_id, company=company, pipeline_step=step
                                )
                            q.put({"type": "log", "message": line, "node": node_name, "company": company, "role": role})

                    snap = get_pipeline_state(thread_id) if thread_id else {"values": {}, "interrupts": []}
                    values = snap.get("values") or {}
                    interrupted = bool(snap.get("interrupts"))
                    elapsed = time.monotonic() - started_at
                    timings = values.get("stage_timings") or acc["stage_timings"]
                    slowest = sorted(timings.items(), key=lambda kv: kv[1], reverse=True)[:3]
                    slow_note = (
                        " · slowest: " + ", ".join(f"{k} {v:.0f}s" for k, v in slowest)
                        if slowest
                        else ""
                    )
                    errors = values.get("errors") or acc["errors"]
                    warnings = values.get("warnings") or acc["warnings"]
                    stop_reason = values.get("stop_reason") or acc["stop_reason"]
                    contact_count = values.get("contact_count") or acc["contact_count"]
                    draft_count = len(values.get("outreach_drafts") or []) or acc["drafts"]
                    if stop_reason:
                        summary = f"Pipeline stopped: {stop_reason}"
                    elif interrupted:
                        summary = "Pipeline paused for review"
                    else:
                        label = (
                            "Pipeline finished with issues"
                            if errors or real_warnings(warnings)
                            else "Pipeline finished"
                        )
                        summary = (
                            f"{label} in {elapsed / 60:.1f} min · "
                            f"{contact_count} contacts · {draft_count} drafts{slow_note}"
                        )
                    msg = stamp(summary)
                    has_issues = bool(stop_reason or errors or real_warnings(warnings) or interrupted)
                    failed = errors or any(str(w).startswith("Application package:") for w in warnings)
                    attempt_status = "paused" if interrupted else "failed" if failed else "done"
                    _log(msg, level="warn" if has_issues else "ok", icon="alert" if has_issues else "check")
                    terminal_event = {
                        "type": "done",
                        "message": msg,
                        "contact_count": contact_count,
                        "drafts": draft_count,
                        "interrupted": interrupted,
                        "errors": errors,
                        "warnings": warnings,
                        "stop_reason": stop_reason,
                        "thread_id": thread_id,
                        "company": company,
                        "role": role,
                    }
            except PipelineCancelled:
                attempt_status = "cancelled"
                msg = stamp("Pipeline cancelled by user")
                _log(msg, level="warn", icon="alert")
                terminal_event = {"type": "cancelled", "message": msg, "company": company, "role": role}
            except Exception as exc:
                _log(f"Pipeline error: {exc}", level="err", icon="alert")
                terminal_event = {"type": "error", "message": str(exc), "company": company, "role": role}
            finally:
                if slot_held:
                    _PIPELINE_SLOTS.release()
                try:
                    record_pipeline_attempt(job_id, {
                        "id": attempt_id, "status": attempt_status,
                        "finished_at": datetime.now(timezone.utc).isoformat(),
                    })
                except Exception as exc:
                    _log(f"Could not save pipeline status: {exc}", level="warn", icon="alert")
                promoted = False
                try:
                    from openrole.db.repository import sync_ready_to_apply

                    if sync_ready_to_apply(job_id) == "reviewing":
                        promoted = True
                        _log("Ready to apply: resume and answers are prepared", level="ok", icon="check")
                except Exception as exc:
                    _log(f"Could not update the role's stage: {exc}", level="warn", icon="alert")
                _notify_finished(job_id, company, role, attempt_status, terminal_event, promoted)
                from openrole.graph.pipeline_runner import release_thread

                release_thread(thread_id)
                with _lock:
                    _threads.pop(job_id, None)
                    _queues.pop(job_id, None)
                    finish_run(job_id)
                    if terminal_event:
                        q.put(terminal_event)
                    q.put(_DONE)

        viewer = q.subscribe()
        t = threading.Thread(target=worker, name=f"pipeline-{job_id[:8]}", daemon=True)
        _threads[job_id] = t
        t.start()
        return viewer


def _notify_finished(job_id: str, company: str | None, role: str | None, status: str,
                     event: dict | None, promoted: bool) -> None:
    """One bell notice per run: done, ready, stopped by a dealbreaker, or failed."""
    from openrole.notifications import notify

    name = " · ".join(x for x in (company, role) if x) or job_id[:8]
    event = event or {}
    if status == "cancelled":
        notify("pipeline_paused", f"Paused: {name}",
               "Finished steps are kept. Run the pipeline again to continue.", job_id=job_id)
    elif promoted:
        notify("ready_to_apply", f"Ready to apply: {name}",
               "Tailored resume and drafted answers are ready. Review them in Apply.", level="ok", job_id=job_id)
    elif event.get("type") == "error" or status == "failed":
        problems = [str(x) for x in (event.get("errors") or [])]
        problems += [str(w) for w in (event.get("warnings") or []) if str(w).startswith("Application package:")]
        detail = "; ".join(problems)[:400] or str(event.get("message") or "")[:400]
        notify("pipeline_failed", f"Pipeline needs attention: {name}", detail, level="err", job_id=job_id)
    elif event.get("stop_reason"):
        notify("pipeline_stopped", f"Pipeline stopped: {name}", str(event["stop_reason"])[:400],
               level="warn", job_id=job_id)
    elif event.get("type") == "done":
        notify("pipeline_done", f"Pipeline finished: {name}", str(event.get("message") or "")[:400],
               level="ok", job_id=job_id)


def iter_sse_events(q: Queue, *, job_id: str) -> list[dict]:
    """Drain available events from queue (non-blocking batch)."""
    events: list[dict] = []
    while True:
        try:
            item = q.get_nowait()
        except Empty:
            break
        if item is _DONE:
            break
        events.append(item)
    return events


def wait_sse_event(q: Queue, *, timeout: float = 1.0) -> dict | None:
    try:
        item = q.get(timeout=timeout)
    except Empty:
        return None
    if item is _DONE:
        return None
    return item
