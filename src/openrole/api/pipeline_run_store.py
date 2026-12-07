"""Track in-flight pipeline runs and cancel requests."""

from __future__ import annotations

from datetime import datetime, timezone
from threading import Lock

_lock = Lock()
_runs: dict[str, dict] = {}
_cancel: set[str] = set()

# Graph node → human-readable phase shown while a full pipeline is running.
_NODE_PHASE: dict[str, str] = {
    "ingest": "Ingesting job",
    "route_existing": "Routing",
    "check_liveness": "Checking job liveness",
    "evaluate": "Qualifying role",
    "interview_prep": "Interview prep",
    "extract_context": "Extracting context",
    "discover_candidates": "Finding people",
    "validate_contacts": "Validating contacts",
    "persist_contacts": "Saving contacts",
    "prepare_outreach": "Preparing outreach",
    "batch_research": "Researching contacts",
    "skip_research": "Skipping research",
    "aggregate_research": "Research complete",
    "batch_drafts": "Drafting outreach",
    "skip_drafts": "Skipping drafts",
    "aggregate_outreach": "Outreach drafted",
    "outreach_review": "Outreach review",
    "optimize_resume": "Resume analysis",
    "prepare_application": "Application prep",
    "app_answer_worker": "Drafting answers",
    "skip_app_answers": "Skipping answers",
    "finalize_application": "Finalizing application",
    "application_review": "Application review",
    "finalize": "Finishing",
    "review": "Review gate",
    "fanout": "Starting people + resume in parallel",
    "people_branch": "People & outreach done",
    "resume_branch": "Resume tailoring done",
    "join": "Wrapping up",
}


def phase_for_node(node_name: str | None) -> str | None:
    if not node_name or node_name.startswith("__"):
        return None
    if node_name in _NODE_PHASE:
        return _NODE_PHASE[node_name]
    if node_name.startswith("research"):
        return "Researching contacts"
    if node_name.startswith("draft") or "outreach" in node_name:
        return "Drafting outreach"
    return node_name.replace("_", " ").strip().title() or None


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def start_run(
    job_id: str,
    *,
    step: str,
    company: str | None = None,
    role: str | None = None,
) -> dict:
    entry = {
        "job_id": job_id,
        "step": step,
        "company": company,
        "role": role,
        "phase": None,
        "node": None,
        "started_at": _now_iso(),
        "status": "running",
    }
    with _lock:
        _cancel.discard(job_id)
        _runs[job_id] = entry
    return entry


def update_run_phase(job_id: str, *, node: str | None = None, phase: str | None = None) -> None:
    """Update live sub-step while a full pipeline (or any run) is in flight."""
    resolved = phase or phase_for_node(node)
    if not resolved and not node:
        return
    with _lock:
        entry = _runs.get(job_id)
        if not entry:
            return
        if node:
            entry["node"] = node
        if resolved:
            entry["phase"] = resolved
        entry["phase_updated_at"] = _now_iso()


def finish_run(job_id: str, *, status: str = "done") -> None:
    with _lock:
        _cancel.discard(job_id)
        if job_id in _runs:
            _runs[job_id]["status"] = status
            _runs[job_id]["finished_at"] = _now_iso()
            del _runs[job_id]


def request_cancel(job_id: str) -> bool:
    with _lock:
        if job_id not in _runs:
            return False
        _cancel.add(job_id)
        _runs[job_id]["status"] = "cancelling"
        if not _runs[job_id].get("phase"):
            _runs[job_id]["phase"] = "Cancelling…"
        return True


def is_cancelling(job_id: str) -> bool:
    with _lock:
        return job_id in _cancel


def is_cancel_requested(job_id: str) -> bool:
    with _lock:
        return job_id in _cancel


def get_active_runs() -> list[dict]:
    with _lock:
        return [
            dict(v)
            for v in _runs.values()
            if v.get("status") in ("running", "cancelling")
        ]


def is_running(job_id: str | None = None) -> bool:
    with _lock:
        if job_id:
            entry = _runs.get(job_id)
            return bool(entry and entry.get("status") in ("running", "cancelling"))
        return any(v.get("status") in ("running", "cancelling") for v in _runs.values())
