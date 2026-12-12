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
        try:
            result = sync_inbox(apply=True)
            _run["result"] = result
            _run["error"] = result.get("error")
        except Exception as exc:  # noqa: BLE001
            _run["error"] = f"{type(exc).__name__}: {str(exc)[:300]}"
        finally:
            _run["running"] = False

    threading.Thread(target=worker, name="inbox-sync", daemon=True).start()
    return _status()


class ImportBody(BaseModel):
    keys: list[str] | None = None  # None adds every application found


@router.post("/import")
def inbox_import(body: ImportBody) -> dict[str, Any]:
    """Add applications found in the inbox (made outside OpenRole) to the tracker."""
    from openrole.agents.inbox_sync import import_untracked

    return {**import_untracked(body.keys), "status": _status()}


class UndoBody(BaseModel):
    batch: str


@router.post("/auto-added/undo")
def inbox_undo_auto_added(body: UndoBody) -> dict[str, Any]:
    """Take back the applications one inbox sync added by itself; their emails are listed again."""
    from openrole.agents.inbox_sync import undo_auto_added

    return {**undo_auto_added(body.batch), "status": _status()}
