"""Resume preparations that an API restart cut off.

Each preparation attempt records the process that runs it (``pid``) and the
stages it finished (see ``pipeline_worker.ensure_pipeline_thread``). When the
API starts, an attempt still marked "running" whose process is gone was cut
off by the restart. Recent ones resume from the first unfinished stage through
the same retry path as the Job page's Retry button (saved contacts, drafts and
PDFs are kept). Each attempt is resumed at most once automatically, so a run
that kills the process cannot loop; older or repeated ones stay "interrupted"
with a Retry button.
"""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from typing import Any

RESUME_MAX_AGE = timedelta(hours=12)
RESUME_LIMIT = 3


def owner_alive(attempt: dict[str, Any]) -> bool | None:
    """True/False when the attempt names its process; None for attempts recorded before pids were."""
    pid = attempt.get("pid")
    if not isinstance(pid, int) or pid <= 0:
        return None
    if pid == os.getpid():
        return True
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def _started(attempt: dict[str, Any]) -> datetime | None:
    try:
        value = datetime.fromisoformat(str(attempt.get("started_at") or ""))
    except ValueError:
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def stranded_attempts() -> list[dict[str, Any]]:
    """Attempts marked running whose process is gone (or unknown and not running here)."""
    from sqlalchemy import select

    from openrole.api.pipeline_run_store import is_running
    from openrole.db.models import Job
    from openrole.db.session import session_scope

    out: list[dict[str, Any]] = []
    with session_scope() as session:
        for job in session.scalars(select(Job)):
            attempt = (job.raw_payload or {}).get("pipeline_attempt") or {}
            if attempt.get("status") != "running" or is_running(job.id):
                continue
            if owner_alive(attempt):
                continue
            out.append({
                "job_id": job.id, "company": job.company.name if job.company else None, "title": job.title,
                "attempt": dict(attempt),
            })
    return out


def recover_on_startup(*, resume: bool = True, limit: int = RESUME_LIMIT,
                       now: datetime | None = None) -> dict[str, Any]:
    """Resume up to ``limit`` recent stranded preparations; report the rest."""
    from openrole.api.activity_store import log as act_log
    from openrole.api.pipeline_retry import PipelineRetryConflict
    from openrole.api.pipeline_worker import ensure_pipeline_thread
    from openrole.db.models import Job
    from openrole.db.repository import record_pipeline_attempt
    from openrole.db.session import session_scope

    now = now or datetime.now(timezone.utc)
    resumed: list[dict[str, Any]] = []
    left: list[dict[str, Any]] = []
    for row in stranded_attempts():
        attempt = row["attempt"]
        started = _started(attempt)
        why = None
        if not resume:
            why = "auto-resume is off"
        elif attempt.get("resumed_after_restart"):
            why = "already resumed once after a restart"
        elif owner_alive(attempt) is None:
            why = "recorded before restart tracking"
        elif started is None or now - started > RESUME_MAX_AGE:
            why = "older than 12 hours"
        elif len(resumed) >= limit:
            why = f"more than {limit} to resume"
        if why is None:
            try:
                ensure_pipeline_thread(row["job_id"], None, step=attempt.get("step") or "pipeline",
                                       company=row["company"], role=row["title"], retry_attempt_id=attempt["id"])
            except (PipelineRetryConflict, ValueError) as exc:
                why = f"cannot resume: {exc}"
        if why is not None:
            left.append({"job_id": row["job_id"], "company": row["company"], "why": why})
            continue
        with session_scope() as session:
            job = session.get(Job, row["job_id"])
            new_id = ((job.raw_payload or {}).get("pipeline_attempt") or {}).get("id") if job else None
        if new_id:
            record_pipeline_attempt(row["job_id"], {"id": new_id, "resumed_after_restart": True})
        resumed.append({"job_id": row["job_id"], "company": row["company"], "title": row["title"],
                        "stage": attempt.get("node")})
        act_log(f"Resumed preparation after a restart (stopped at {attempt.get('node') or 'start'})",
                icon="sparkles", job_id=row["job_id"], company=row["company"], role=row["title"],
                step=attempt.get("step"))
    return {"resumed": resumed, "left": left}
