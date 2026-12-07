"""Daily routine: latest digest, schedule status, run now."""

from __future__ import annotations

import threading
from typing import Any

from fastapi import APIRouter

router = APIRouter(prefix="/daily", tags=["daily"])
_run: dict[str, Any] = {"running": False, "error": None}
_lock = threading.Lock()


def _status() -> dict[str, Any]:
    from openrole.config import get_settings
    from openrole.scheduler.daily import load_digests, schedule_status

    digests = load_digests(limit=7)
    return {
        "latest": digests[0] if digests else None,
        "history": [{k: d.get(k) for k in ("run_id", "started_at", "finished_at", "status", "headline", "trigger")}
                    for d in digests[1:]],
        "schedule": schedule_status(),
        "inbox_apply": bool(get_settings().daily_inbox_sync),
        **_run,
    }


@router.get("")
def daily_status() -> dict[str, Any]:
    return _status()


@router.post("/run")
def daily_run(skip_scout: bool = False) -> dict[str, Any]:
    """Start the routine in the background (no hard-stop timer inside the API process)."""
    from openrole.scheduler.daily import run_daily

    with _lock:
        if _run["running"]:
            return _status()
        _run.update(running=True, error=None)

    def worker() -> None:
        try:
            out = run_daily(skip_scout=skip_scout, notify=False, trigger="manual")
            _run["error"] = out.get("skipped")
        except Exception as exc:  # noqa: BLE001
            _run["error"] = f"{type(exc).__name__}: {str(exc)[:300]}"
        finally:
            _run["running"] = False

    threading.Thread(target=worker, name="daily-run", daemon=True).start()
    return _status()
