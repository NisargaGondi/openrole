"""Rewrite old-template drafts in the current voice, in the background.

303 of 371 drafts in the Send queue were written before the Dec 2026 voice
rewrite and carry "Old template: rewrite before sending". Rewriting them one
click at a time is the opposite of automation, so this regenerates them all
(email + LinkedIn note per contact, same writer as the Rewrite button). Drafts
only: nothing is sent. Skips people already contacted, people not confirmed at
the company, and anything she edited herself.
"""

from __future__ import annotations

import threading
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select

from openrole.db.models import Contact, Job, JobStatus, Outreach, OutreachStatus
from openrole.db.session import session_scope

_ACTIVE = (JobStatus.DISCOVERED, JobStatus.REVIEWING, JobStatus.APPLIED, JobStatus.ASSESSMENT, JobStatus.INTERVIEWING)
_lock = threading.Lock()
_state: dict[str, Any] = {"running": False}


def is_legacy_draft(notes: dict[str, Any] | None) -> bool:
    notes = notes or {}
    if notes.get("kind") in {"nudge", "followup", "reply"}:
        return False
    return "voice_issues" not in notes and not notes.get("edited_by_candidate")


def legacy_pairs(session) -> list[tuple[str, str]]:
    """(contact_id, job_id) pairs with an old-template draft, best-scored jobs first."""
    from openrole.agents.employment_verify import EXCLUDED_EMPLOYMENT

    contacted = set(
        session.scalars(
            select(Outreach.contact_id).where(Outreach.status.in_([OutreachStatus.SENT, OutreachStatus.REPLIED]))
        )
    )
    rows = session.execute(
        select(Outreach.validation_notes, Contact.id, Contact.metadata_json, Job.id, Job.raw_payload)
        .join(Contact, Contact.id == Outreach.contact_id)
        .join(Job, Job.id == Outreach.job_id)
        .where(Outreach.status == OutreachStatus.DRAFT, Job.status.in_(_ACTIVE))
    ).all()
    scored: dict[tuple[str, str], float] = {}
    for notes, contact_id, cmeta, job_id, raw in rows:
        if not is_legacy_draft(notes) or contact_id in contacted:
            continue
        if (cmeta or {}).get("employment_status") in EXCLUDED_EMPLOYMENT:
            continue
        evaluation = (raw or {}).get("evaluation") if isinstance(raw, dict) else None
        score = float((evaluation or {}).get("score") or 0) if isinstance(evaluation, dict) else 0.0
        scored[(contact_id, job_id)] = score
    return sorted(scored, key=lambda pair: -scored[pair])


def _rewrite_one(contact_id: str, job_id: str, profile: dict[str, Any]) -> int:
    from openrole.agents.email_writer import _generate_drafts, save_draft_payloads
    from openrole.db.repository import get_contact_shared_jobs

    with session_scope() as session:
        contact = session.get(Contact, contact_id)
        job = session.get(Job, job_id)
        if contact is None or job is None:
            return 0
        payloads = _generate_drafts(
            contact=contact,
            job=job,
            brief=contact.research_brief or {},
            profile=profile,
            also_interested_roles=get_contact_shared_jobs(session, contact, current_job_id=job.id),
        )
        saved = save_draft_payloads(session, contact=contact, job=job, payloads=payloads)
        session.commit()
        return len(saved)


def legacy_rewrite_status() -> dict[str, Any]:
    with _lock:
        state = dict(_state)
    if not state.get("running"):
        with session_scope() as session:
            state["remaining"] = len(legacy_pairs(session))
    return state


def start_legacy_rewrite(*, limit: int | None = None, max_workers: int = 3) -> dict[str, Any]:
    """Start the background rewrite (no-op if one is already running)."""
    from openrole.tools.candidate_profile import load_candidate_profile
    from openrole.util.parallel import parallel_map

    with _lock:
        if _state.get("running"):
            return dict(_state)
        with session_scope() as session:
            pairs = legacy_pairs(session)
        if limit:
            pairs = pairs[: max(0, int(limit))]
        _state.clear()
        _state.update(
            running=bool(pairs),
            total=len(pairs),
            done=0,
            failed=0,
            drafts=0,
            errors=[],
            started_at=datetime.now(timezone.utc).isoformat(),
            finished_at=None if pairs else datetime.now(timezone.utc).isoformat(),
        )
        if not pairs:
            return dict(_state)

    def run() -> None:
        try:
            profile = load_candidate_profile()

            def one(pair: tuple[str, str]) -> None:
                n = _rewrite_one(pair[0], pair[1], profile)
                with _lock:
                    _state["done"] += 1
                    _state["drafts"] += n

            def failed(_pair: tuple[str, str], exc: BaseException) -> None:
                with _lock:
                    _state["done"] += 1
                    _state["failed"] += 1
                    _state["errors"] = (_state.get("errors") or [])[-4:] + [str(exc)[:200]]

            parallel_map(one, pairs, max_workers=max_workers, on_error=failed, thread_name_prefix="rewrite")
        finally:
            with _lock:
                _state["running"] = False
                _state["finished_at"] = datetime.now(timezone.utc).isoformat()

    threading.Thread(target=run, name="legacy-rewrite", daemon=True).start()
    with _lock:
        return dict(_state)
