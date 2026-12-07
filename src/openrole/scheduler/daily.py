"""The daily routine: Scout, inbox, networking, follow-ups -> one short digest.

Runs each morning from launchd (``scripts/install_daily_launchd.sh``) or from
the Home page. It finds and reads; it never sends outreach, submits an
application, or prepares drafts by itself (Autopilot after Scout stays behind
``AUTOPILOT_AFTER_SCOUT``, off by default). Inbox changes are only written when
``DAILY_INBOX_SYNC=true``; otherwise the digest shows what the sync *would* do.

Each step is isolated: a failed Scout still leaves the inbox and follow-up
sections, and the digest is saved after every step so the Home page shows
progress even if the run is killed.
"""

from __future__ import annotations

import fcntl
import json
import os
import subprocess
import sys
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from openrole.config import _REPO_ROOT

_KEEP = 14


def _digest_path() -> Path:
    return _REPO_ROOT / "data" / "daily_digest.json"


def _lock_path() -> Path:
    return _REPO_ROOT / "data" / "daily.lock"


def load_digests(limit: int = _KEEP) -> list[dict[str, Any]]:
    try:
        rows = json.loads(_digest_path().read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    return rows[:limit] if isinstance(rows, list) else []


def _save(digest: dict[str, Any]) -> None:
    rows = [digest] + [r for r in load_digests() if r.get("run_id") != digest["run_id"]]
    path = _digest_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(rows[:_KEEP], indent=1, default=str), encoding="utf-8")
    tmp.replace(path)


def _now() -> datetime:
    return datetime.now(timezone.utc)


# ---------------------------------------------------------------- steps


def _scout() -> dict[str, Any]:
    from openrole.scheduler.runner import run_scheduled_scout

    report = run_scheduled_scout(trigger="daily")
    errors = list(report.get("errors") or [])
    return {
        "discovered": report.get("discovered", 0),
        "new_roles": report.get("ingested_new", 0),
        "error_count": len(errors),
        "errors": errors[:5],
        "warnings": list(report.get("warnings") or [])[:5],
        "autopilot_ran": "autopilot" in report,
    }


def _inbox() -> dict[str, Any]:
    from openrole.agents.inbox_sync import sync_inbox
    from openrole.config import get_settings
    from openrole.integrations.gmail_reader import connected_accounts

    if not connected_accounts():
        return {"skipped": "No mailbox connected (scripts/connect_gmail.py)."}
    apply = bool(get_settings().daily_inbox_sync)
    result = sync_inbox(apply=apply)
    if result.get("error"):
        raise RuntimeError(result["error"])
    keep = ("contact", "company", "title", "change", "at", "kind", "email_role")
    trim = lambda items: [{k: i.get(k) for k in keep if i.get(k) is not None} for i in items[:10]]  # noqa: E731
    return {
        "applied": apply,
        "reply_count": len(result.get("replies", [])),
        "status_change_count": len(result.get("status_changes", [])),
        "untracked_count": len(result.get("untracked", [])),
        "accounts": result.get("accounts", []),
        "replies": trim(result.get("replies", [])),
        "status_changes": trim(result.get("status_changes", [])),
        "possible": trim(result.get("possible", [])),
        "bounces": len(result.get("bounces", [])),
        "linkedin_accepted": len(result.get("linkedin_accepted", [])),
        "sent_dates_backfilled": result.get("sent_dates_backfilled", 0),
        "account_errors": result.get("account_errors", []),
    }


def _ready(started: datetime) -> dict[str, Any]:
    """Shortlisted roles with no package yet: what to prepare today."""
    from openrole.agents.autopilot import select_candidates
    from openrole.db.models import Job
    from openrole.db.session import session_scope

    held: list[dict[str, Any]] = []
    picked = select_candidates(limit=50, held=held)
    with session_scope() as session:
        created = {
            job.id: job.created_at
            for job in session.query(Job).filter(Job.id.in_([r["job_id"] for r in picked])).all()
        }
    rows = []
    for row in picked[:10]:
        made = created.get(row["job_id"])
        if made is not None and made.tzinfo is None:
            made = made.replace(tzinfo=timezone.utc)
        rows.append({
            "job_id": row["job_id"], "company": row.get("company"), "title": row.get("title"),
            "eval_score": row.get("eval_score"), "scout_relevance": row.get("scout_relevance"),
            "new": bool(made and made >= started),
        })
    return {
        "count": len(picked), "new_count": sum(1 for r in rows if r["new"]), "roles": rows,
        "held_count": len(held),
    }


def unverified_draft_contacts(limit: int) -> list[str]:
    """Contacts with a waiting draft whose current employer was never confirmed."""
    from sqlalchemy import select

    from openrole.db.models import Contact, Job, JobStatus, Outreach, OutreachStatus
    from openrole.db.session import session_scope

    active = (JobStatus.DISCOVERED, JobStatus.REVIEWING, JobStatus.APPLIED, JobStatus.ASSESSMENT,
              JobStatus.INTERVIEWING)
    with session_scope() as session:
        rows = session.execute(
            select(Contact).join(Outreach, Outreach.contact_id == Contact.id).join(Job, Job.id == Outreach.job_id)
            .where(Outreach.status == OutreachStatus.DRAFT, Job.status.in_(active)).distinct()
        ).scalars().all()
        out = []
        for contact in rows:
            meta = contact.metadata_json or {}
            if meta.get("employment_checked_at") or meta.get("source") == "manual" or meta.get("manual_add"):
                continue
            if str(meta.get("employment_status") or "unknown") == "unknown":
                out.append(contact.id)
        return out[:limit]


def _network() -> dict[str, Any]:
    """Recruiters and CMU alumni for newly pursued companies, drafted; then
    re-check contacts with waiting drafts whose employer was never confirmed."""
    from openrole.agents.employment_verify import recheck_saved_contacts
    from openrole.agents.warm_contacts import run_warm_batch
    from openrole.config import get_settings

    settings = get_settings()
    out: dict[str, Any] = {}
    cap = int(settings.warm_contacts_daily_max or 0)
    if settings.warm_contacts_enabled and cap > 0:
        batch = run_warm_batch(max_companies=cap, unsearched_only=True, draft=True)
        out.update(
            companies=batch["companies"], warm_added=batch["added"], warm_drafted=batch["drafted"],
            warm_people=batch["people"][:12], errors=batch["errors"][:5],
        )
    ids = unverified_draft_contacts(40)
    if ids:
        check = recheck_saved_contacts(ids)
        out.update(rechecked=check.get("checked", 0), departed=len(check.get("departed") or []),
                   departed_people=(check.get("departed") or [])[:8])
    try:
        from openrole.agents.warm_contacts import fill_missing_warm_emails

        filled = fill_missing_warm_emails().get("filled", 0)
        if filled:
            out["emails_filled"] = filled
    except Exception as exc:  # noqa: BLE001 - addresses can wait for tomorrow
        out.setdefault("errors", []).append(f"email fill: {type(exc).__name__}: {str(exc)[:160]}")
    cleanup_cap = int(settings.draft_cleanup_daily_max or 0)
    if cleanup_cap > 0:
        from openrole.agents.draft_cleanup import clean_flagged_drafts, relint_sibling_repeats

        try:
            cleared = relint_sibling_repeats().get("cleared", 0)
            fixed = clean_flagged_drafts(max_pairs=cleanup_cap, workers=3)
            out.update(drafts_fixed=fixed.get("improved", 0) + cleared, drafts_still_flagged=fixed.get("unchanged", 0))
        except Exception as exc:  # noqa: BLE001 - flagged drafts can wait for tomorrow
            out.setdefault("errors", []).append(f"draft cleanup: {type(exc).__name__}: {str(exc)[:160]}")
    return out


def _interviews(limit: int = 2) -> dict[str, Any]:
    """Prep packs for roles at assessment/interview whose newest stage email has no pack yet."""
    from openrole.agents.interview_prep import interview_prep_for_job, jobs_needing_prep

    pending = jobs_needing_prep()
    prepared, errors = [], []
    for row in pending[:limit]:
        try:
            pack = interview_prep_for_job(row["job_id"])
            prepared.append({**row, "next_stage": (pack.get("extra") or {}).get("next_stage") or row["stage"]})
        except Exception as exc:  # noqa: BLE001 - one bad role must not block the rest
            errors.append(f"{row['company']}: {type(exc).__name__}: {str(exc)[:160]}")
    return {"prepared": prepared, "pending": max(0, len(pending) - len(prepared)), "errors": errors}


def _followups() -> dict[str, Any]:
    from openrole.agents.followup_queue import due_followups

    data = due_followups()
    due = data.get("due") or []
    keep = ("type", "company", "title", "contact_name", "kind", "due_at", "days_overdue", "legacy_template")
    return {
        "due_count": len(due),
        "reply_count": sum(1 for row in due if row.get("type") == "reply"),
        "upcoming_count": len(data.get("upcoming") or []),
        "lapsed": data.get("lapsed", 0),
        "due": [{k: row.get(k) for k in keep if row.get(k) is not None} for row in due[:8]],
    }


# ---------------------------------------------------------------- run


def headline(digest: dict[str, Any]) -> str:
    steps = digest.get("steps") or {}
    parts = []
    ready = steps.get("ready") or {}
    if ready.get("ok"):
        new = ready.get("new_count", 0)
        parts.append(f"{ready.get('count', 0)} roles ready" + (f" ({new} new)" if new else ""))
    inbox = steps.get("inbox") or {}
    if inbox.get("ok") and not inbox.get("skipped"):
        replies = inbox.get("reply_count", len(inbox.get("replies") or []))
        changes = inbox.get("status_change_count", len(inbox.get("status_changes") or []))
        verb = "" if inbox.get("applied") else " to confirm"
        parts.append(f"{replies} replies, {changes} status updates{verb}")
        if inbox.get("untracked_count"):
            parts.append(f"{inbox['untracked_count']} applications to add")
    interviews = steps.get("interviews") or {}
    if interviews.get("ok") and interviews.get("prepared"):
        names = ", ".join(str(r.get("company")) for r in interviews["prepared"])
        parts.insert(0, f"Interview prep ready: {names}")
    network = steps.get("network") or {}
    if network.get("ok") and network.get("warm_added"):
        n = network["warm_added"]
        parts.append(f"{n} new recruiter/alumni contact{'s' if n != 1 else ''} ({network.get('warm_drafted', 0)} drafts)")
    if network.get("ok") and network.get("drafts_fixed"):
        parts.append(f"{network['drafts_fixed']} flagged drafts fixed")
    follow = steps.get("followups") or {}
    if follow.get("ok"):
        answer = int(follow.get("reply_count") or 0)
        if answer:
            # Someone wrote back: that's the first thing to do today.
            parts.insert(0, f"Answer {answer} {'person' if answer == 1 else 'people'} who replied")
        rest = int(follow.get("due_count", 0)) - answer
        parts.append(f"{rest} follow-ups due")
    failed = [name for name, s in steps.items() if not s.get("ok")]
    if failed:
        parts.append("problem: " + ", ".join(failed))
    return " · ".join(parts) or "Nothing to report"


def _notify(title: str, body: str) -> None:
    if sys.platform != "darwin":
        return
    script = ["-e", "on run argv", "-e", "display notification (item 2 of argv) with title (item 1 of argv)",
              "-e", "end run"]
    try:  # text goes in as arguments, never into the AppleScript source
        subprocess.run(["osascript", *script, title, body], check=False, timeout=10, capture_output=True)
    except Exception:  # noqa: BLE001
        pass


def run_daily(*, skip_scout: bool = False, notify: bool = True, trigger: str = "schedule",
              max_minutes: float | None = None) -> dict[str, Any]:
    """Run the routine once. Returns the digest (also saved for the Home page).

    ``max_minutes`` is a hard stop for the launchd process only: it records a
    timeout and exits so a hung board scrape cannot block tomorrow's run. Never
    pass it inside the API process.
    """
    lock_file = _lock_path()
    lock_file.parent.mkdir(parents=True, exist_ok=True)
    handle = open(lock_file, "w")  # noqa: SIM115 - held for the whole run
    try:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        handle.close()
        return {"skipped": "A daily run is already in progress."}

    started = _now()
    digest: dict[str, Any] = {
        "run_id": uuid.uuid4().hex[:12], "trigger": trigger, "started_at": started.isoformat(),
        "status": "running", "steps": {},
    }
    _save(digest)

    if max_minutes:
        def _timeout() -> None:
            digest.update(status="timed_out", finished_at=_now().isoformat(),
                          headline=f"Stopped after {max_minutes:g} minutes; " + headline(digest))
            _save(digest)
            if notify:
                _notify("OpenRole daily run stopped", digest["headline"])
            os._exit(3)

        timer = threading.Timer(max_minutes * 60, _timeout)
        timer.daemon = True
        timer.start()

    def step(name: str, fn: Callable[[], dict[str, Any]]) -> None:
        t0 = time.monotonic()
        try:
            out = fn() or {}
            digest["steps"][name] = {"ok": True, **out}
        except Exception as exc:  # noqa: BLE001 - recorded in the digest, the next step still runs
            digest["steps"][name] = {"ok": False, "error": f"{type(exc).__name__}: {str(exc)[:300]}"}
        digest["steps"][name]["seconds"] = round(time.monotonic() - t0, 1)
        _save(digest)

    try:
        if not skip_scout:
            step("scout", _scout)
        step("inbox", _inbox)
        step("interviews", _interviews)
        if not skip_scout:
            step("network", _network)
        step("ready", lambda: _ready(started))
        step("followups", _followups)
        digest["status"] = "done" if all(s.get("ok") for s in digest["steps"].values()) else "partial"
        digest["finished_at"] = _now().isoformat()
        digest["headline"] = headline(digest)
        _save(digest)
        if notify:
            _notify("OpenRole today", digest["headline"])
        return digest
    finally:
        fcntl.flock(handle, fcntl.LOCK_UN)
        handle.close()


def schedule_status() -> dict[str, Any]:
    """Whether the launchd job is installed, and when it runs."""
    import plistlib

    plist = Path.home() / "Library" / "LaunchAgents" / "com.openrole.daily.plist"
    out: dict[str, Any] = {"installed": plist.is_file(), "time": None}
    if plist.is_file():
        try:
            data = plistlib.loads(plist.read_bytes())
            when = data.get("StartCalendarInterval") or {}
            if isinstance(when, dict) and "Hour" in when:
                out["time"] = f"{int(when['Hour']):02d}:{int(when.get('Minute', 0)):02d}"
        except Exception:  # noqa: BLE001
            pass
    return out
