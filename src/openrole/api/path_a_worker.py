"""Background Path A apply-resume rewrite — survives browser tab close."""

from __future__ import annotations

import threading
from typing import Any

from openrole.api.activity_store import log as act_log
from openrole.api.pipeline_run_store import finish_run, is_running, start_run, update_run_phase
from openrole.db.repository import get_job_with_company
from openrole.db.session import session_scope

_lock = threading.Lock()
_threads: dict[str, threading.Thread] = {}
_outcomes: dict[str, dict[str, Any]] = {}


def _job_context(job_id: str) -> tuple[str | None, str | None, bool]:
    with session_scope() as session:
        job = get_job_with_company(session, job_id)
        if job is None:
            return None, None, False
        company = job.company.name if job.company else None
        role = job.title or None
        return company, role, True


def _mark_rewrite_status(job_id: str, *, status: str, error: str | None = None) -> None:
    from datetime import datetime, timezone

    with session_scope() as session:
        from openrole.db.repository import job_for_payload_update  # locks before reading the JSON
        job = job_for_payload_update(session, job_id)
        if job is None:
            return
        payload = dict(job.raw_payload or {})
        apply = dict(payload.get("apply_resume") or {})
        entry = dict(apply.get("cursor_rewrite") or {})
        entry.update(
            {
                "status": status,
                "method": "path_a",
                "updated_at": datetime.now(timezone.utc).isoformat(),
            }
        )
        if error:
            entry["error"] = error
        apply["cursor_rewrite"] = entry
        payload["apply_resume"] = apply
        job.raw_payload = payload
        session.add(job)
        session.commit()


def start_path_a_rewrite(
    job_id: str,
    *,
    resume_label: str | None = None,
    prefer_resume_label: bool = False,
    reanalyze: bool = False,
    skip_pdf: bool = False,
) -> dict[str, Any]:
    """Start rewrite in a daemon thread if not already running for this job."""
    company, role, found = _job_context(job_id)
    if not found:
        return {"status": "error", "job_id": job_id, "error": "Job not found"}

    with _lock:
        existing = _threads.get(job_id)
        if existing and existing.is_alive():
            return {"status": "running", "job_id": job_id, "async": True}
        if is_running(job_id):
            return {"status": "running", "job_id": job_id, "async": True}

        start_run(job_id, step="rewrite", company=company, role=role)
        update_run_phase(job_id, phase="Path A rewrite")
        _outcomes.pop(job_id, None)
        _mark_rewrite_status(job_id, status="running")

        act_log(
            f"Path A deep rewrite for {job_id[:8]}…",
            icon="file",
            job_id=job_id,
            company=company,
            role=role,
            step="rewrite",
        )

        def worker() -> None:
            try:
                from openrole.agents.apply_resume import prepare_apply_resume

                update_run_phase(job_id, phase="Building evidence & rewriting")
                result = prepare_apply_resume(
                    job_id,
                    resume_label=resume_label,
                    prefer_resume_label=prefer_resume_label,
                    reanalyze=reanalyze,
                    skip_pdf=skip_pdf,
                )
                pack = result.get("apply_resume") or {}
                strong = (pack.get("strongest") or {}).get("match_score")
                updated = (pack.get("updated") or {}).get("match_score")
                act_log(
                    f"Path A ready — strongest {strong} → updated {updated} (green ≥80, early-career scoring)",
                    level="ok",
                    icon="check",
                    job_id=job_id,
                    company=company,
                    role=role,
                    step="rewrite",
                )
                with _lock:
                    _outcomes[job_id] = {
                        "status": "done",
                        "job_id": job_id,
                        "result": result,
                    }
            except Exception as exc:
                msg = str(exc)
                act_log(
                    f"Path A rewrite failed: {msg}",
                    level="err",
                    icon="alert",
                    job_id=job_id,
                    company=company,
                    role=role,
                    step="rewrite",
                )
                _mark_rewrite_status(job_id, status="error", error=msg)
                with _lock:
                    _outcomes[job_id] = {
                        "status": "error",
                        "job_id": job_id,
                        "error": msg,
                    }
            finally:
                finish_run(job_id)
                with _lock:
                    _threads.pop(job_id, None)

        t = threading.Thread(target=worker, name=f"path-a-{job_id[:8]}", daemon=True)
        _threads[job_id] = t
        t.start()

    return {"status": "running", "job_id": job_id, "async": True}


def get_path_a_rewrite_status(job_id: str) -> dict[str, Any]:
    """Poll rewrite progress; result kept briefly after completion."""
    with _lock:
        if job_id in _threads and _threads[job_id].is_alive():
            return {"status": "running", "job_id": job_id}
        if job_id in _outcomes:
            return dict(_outcomes[job_id])
    if is_running(job_id):
        return {"status": "running", "job_id": job_id}

    with session_scope() as session:
        job = get_job_with_company(session, job_id)
        if job is None:
            return {"status": "idle", "job_id": job_id}
        apply = (job.raw_payload or {}).get("apply_resume") or {}
        cursor = apply.get("cursor_rewrite") or {}
        if cursor.get("status") == "running":
            return {"status": "running", "job_id": job_id}
        if apply.get("method") == "path_a_deep_rewrite":
            return {
                "status": "done",
                "job_id": job_id,
                "result": {"status": "ok", "job_id": job_id, "apply_resume": apply},
            }
    return {"status": "idle", "job_id": job_id}
