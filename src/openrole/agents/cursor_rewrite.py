"""Queue Cursor-agent resume rewrites for OpenRole (Profile-revamp methodology).

OpenRole cannot spawn the Cursor agent process. The working loop is:

1. UI / API queues a job into ``data/agent-inbox/resume-queue.jsonl``
2. Cursor (this chat or any agent with the openrole-resume-rewrite skill/rule)
   drains the queue, rewrites with onpage-ml + evidence, then POSTs local
   HTML/PDF via ``/api/career-ops/deep-tailor/result``
3. OpenRole displays original vs updated (local HTML/PDF)

Never run the broken plain-text HTML fallback as the "updated" resume.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from openrole.agents.deep_tailor import request_deep_tailor
from openrole.config import _REPO_ROOT
from openrole.db.session import session_scope

_QUEUE = _REPO_ROOT / "data" / "agent-inbox" / "resume-queue.jsonl"


class CursorRewriteError(Exception):
    pass


def queue_cursor_rewrite(job_id: str) -> dict[str, Any]:
    """Enqueue a Cursor rewrite and write a brief — does not invent a pending UI banner."""
    brief = request_deep_tailor(job_id)
    entry = {
        "queued_at": datetime.now(timezone.utc).isoformat(),
        "status": "queued",
        "job_id": job_id,
        "company": brief.get("company"),
        "role": brief.get("role"),
        "brief_path": brief.get("brief_path"),
        "methodology": "profile-revamp-onpage-ml",
        "target_score": 80,
        "attach_endpoint": "POST /api/career-ops/deep-tailor/result",
    }
    _QUEUE.parent.mkdir(parents=True, exist_ok=True)
    with _QUEUE.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry, ensure_ascii=False) + "\n")

    with session_scope() as session:
        from openrole.db.repository import job_for_payload_update  # locks before reading the JSON
        job = job_for_payload_update(session, job_id)
        if job is None:
            raise CursorRewriteError("Job not found")
        payload = dict(job.raw_payload or {})
        apply = dict(payload.get("apply_resume") or {})
        apply["cursor_rewrite"] = {
            "status": "queued",
            "queued_at": entry["queued_at"],
            "brief_path": entry["brief_path"],
            "target_score": 80,
        }
        payload["apply_resume"] = apply
        job.raw_payload = payload
        session.add(job)
        session.commit()

    return entry


def list_queued_rewrites(*, include_done: bool = False) -> list[dict[str, Any]]:
    if not _QUEUE.is_file():
        return []
    rows: list[dict[str, Any]] = []
    for line in _QUEUE.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not include_done and row.get("status") not in {"queued", "in_progress"}:
            continue
        rows.append(row)
    return rows


def mark_queue_status(job_id: str, status: str, **extra: Any) -> None:
    if not _QUEUE.is_file():
        return
    lines = _QUEUE.read_text(encoding="utf-8").splitlines()
    out: list[str] = []
    for line in lines:
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            out.append(line)
            continue
        if row.get("job_id") == job_id and row.get("status") in {"queued", "in_progress"}:
            row["status"] = status
            row.update(extra)
            row["updated_at"] = datetime.now(timezone.utc).isoformat()
        out.append(json.dumps(row, ensure_ascii=False))
    _QUEUE.write_text("\n".join(out) + ("\n" if out else ""), encoding="utf-8")
