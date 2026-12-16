"""Inbox sync: read-only Gmail -> outreach replies, bounces, job statuses."""

from __future__ import annotations

import threading
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel

router = APIRouter(prefix="/inbox", tags=["inbox"])

_lock = threading.Lock()
_run: dict[str, Any] = {"running": False, "started_at": None, "result": None, "error": None}


def _status() -> dict[str, Any]:
    from openrole.agents.inbox_sync import load_state
    from openrole.integrations.gmail_reader import client_file, connected_accounts

    state = load_state()
    return {
        "client_configured": client_file().is_file(),
        "connected": connected_accounts(),
        "last_sync_at": state.get("last_sync_at"),
        "last_result": state.get("last_result"),
        "account_errors": state.get("account_errors", []),
        "untracked": state.get("untracked", []),
        "auto_added": state.get("auto_added"),
        **_run,
    }


def _inbox_notice(result: dict[str, Any]) -> tuple[str, str, str, str]:
    """(kind, title, body, level) for the bell."""
    if "No mailbox connected" in str(result.get("error") or ""):
        return ("inbox_failed", "Gmail isn't connected",
                "Replies and status updates can't be checked yet. See how to connect it on the Send page.", "warn")
    if result.get("error") or result.get("account_errors"):
        errors = result.get("error") or "; ".join(str(e) for e in result.get("account_errors") or [])
        return "inbox_failed", "Gmail check had problems", str(errors)[:400], "warn"
    parts = [
        f"{int(result.get('reply_count') or 0)} replies",
        f"{int(result.get('status_change_count') or 0)} status updates",
    ]
    if result.get("auto_added_count"):
        parts.append(f"{result['auto_added_count']} applications added")
    if result.get("untracked_count"):
        parts.append(f"{result['untracked_count']} applications to add")
    return "inbox_done", "Gmail checked", " · ".join(parts), "ok"


@router.get("/status")
def inbox_status() -> dict[str, Any]:
    return _status()


@router.post("/sync")
def inbox_sync_start() -> dict[str, Any]:
    from openrole.agents.inbox_sync import sync_inbox

    with _lock:
        if _run["running"]:
            return _status()
        _run.update(running=True, started_at=datetime.now(timezone.utc).isoformat(), result=None, error=None)

    def worker() -> None:
        from openrole.notifications import notify

        try:
            result = sync_inbox(apply=True)
            _run["result"] = result
            _run["error"] = result.get("error")
            kind, title, body, level = _inbox_notice(result)
            link = "/outreach#connect-inbox" if "isn't connected" in title else "/outreach"
            notify(kind, title, body, level=level, link=link)
        except Exception as exc:  # noqa: BLE001
            _run["error"] = f"{type(exc).__name__}: {str(exc)[:300]}"
            notify("inbox_failed", "Gmail check failed", str(exc)[:300] or type(exc).__name__, level="err",
                   link="/outreach")
        finally:
            _run["running"] = False

    threading.Thread(target=worker, name="inbox-sync", daemon=True).start()
    return _status()


class ImportBody(BaseModel):
    keys: list[str] | None = None
    all: bool = False  # add every application found; must be explicit


@router.post("/import")
def inbox_import(body: ImportBody) -> dict[str, Any]:
    """Add applications found in the inbox (made outside OpenRole) to the tracker."""
    from fastapi import HTTPException

    from openrole.agents.inbox_sync import import_untracked

    if body.keys is None and not body.all:
        raise HTTPException(400, "Pick applications to add, or send all=true to add every one found.")
    return {**import_untracked(None if body.all else body.keys), "status": _status()}


class UndoBody(BaseModel):
    batch: str


@router.post("/auto-added/undo")
def inbox_undo_auto_added(body: UndoBody) -> dict[str, Any]:
    """Take back the applications one inbox sync added by itself; their emails are listed again."""
    from openrole.agents.inbox_sync import undo_auto_added

    return {**undo_auto_added(body.batch), "status": _status()}
