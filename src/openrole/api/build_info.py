"""Which code the running API started with, and whether the code on disk changed since.

On Dec 6, 2026 the API on :8000 served older code for hours after new routes
landed (Start here, reviewed fill), and nobody could tell from the app. The
health endpoint now reports a fingerprint of the Python sources taken at
startup and the current one, so the UI can say "restart to load the new code"
and offer a one-click restart when nothing is running.
"""

from __future__ import annotations

import itertools
import threading

import hashlib
import os
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

PACKAGE = Path(__file__).resolve().parents[1]  # src/openrole
ROOT = PACKAGE.parents[1]  # repository root


def _snapshot() -> dict[str, tuple[int, int]]:
    out: dict[str, tuple[int, int]] = {}
    for path in PACKAGE.rglob("*.py"):
        try:
            st = path.stat()
        except OSError:
            continue
        out[str(path.relative_to(PACKAGE))] = (st.st_mtime_ns, st.st_size)
    return out


def _fingerprint(snap: dict[str, tuple[int, int]]) -> str:
    digest = hashlib.sha1()
    for name in sorted(snap):
        mtime, size = snap[name]
        digest.update(f"{name}:{mtime}:{size}\n".encode())
    return digest.hexdigest()[:12]


def _git_head() -> str | None:
    try:
        out = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True,
                             text=True, timeout=2, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout.strip() or None


STARTED_AT = datetime.now(timezone.utc)
_START_SNAPSHOT = _snapshot()
CODE_AT_START = _fingerprint(_START_SNAPSHOT)
GIT_HEAD = _git_head()


def build_status() -> dict[str, Any]:
    """Startup time, PID, code fingerprints and the files changed since startup."""
    now = _snapshot()
    changed = sorted(
        {name for name in now if _START_SNAPSHOT.get(name) != now[name]}
        | {name for name in _START_SNAPSHOT if name not in now}
    )
    newest = max((now[name][0] for name in changed if name in now), default=None)
    return {
        "started_at": STARTED_AT.isoformat(),
        "pid": os.getpid(),
        "git": GIT_HEAD,
        "code_at_start": CODE_AT_START,
        "code_on_disk": _fingerprint(now),
        "stale": bool(changed),
        "changed_files": changed[:8],
        "changed_count": len(changed),
        "changed_at": datetime.fromtimestamp(newest / 1e9, tz=timezone.utc).isoformat() if newest else None,
    }


_IN_FLIGHT: dict[int, str] = {}
_IN_FLIGHT_LOCK = threading.Lock()
_IN_FLIGHT_IDS = itertools.count(1)

# Long requests a restart would cut off; labels for the "Still running" message.
_REQUEST_LABELS = (
    ("/api/apply-assist/", "application prep"),
    ("/api/career-ops/", "Qualify or resume tailoring"),
    ("/api/interview-followup/", "interview prep"),
    ("/api/scout", "a Scout run"),
)


def request_label(method: str, path: str) -> str | None:
    if method != "POST" or path.startswith("/api/admin/"):
        return None
    for prefix, label in _REQUEST_LABELS:
        if path.startswith(prefix):
            return label
    return None


def track_request(label: str) -> int:
    with _IN_FLIGHT_LOCK:
        token = next(_IN_FLIGHT_IDS)
        _IN_FLIGHT[token] = label
        return token


def untrack_request(token: int) -> None:
    with _IN_FLIGHT_LOCK:
        _IN_FLIGHT.pop(token, None)


def busy_reasons() -> list[str]:
    """Work a restart would cut off: pipeline runs, long requests, the daily routine, inbox sync, rewrites."""
    reasons: list[str] = []
    with _IN_FLIGHT_LOCK:
        reasons.extend(sorted(set(_IN_FLIGHT.values())))
    try:
        from openrole.api.pipeline_run_store import get_active_runs

        for run in get_active_runs():
            reasons.append(f"{run.get('step') or 'pipeline'} for {run.get('company') or run.get('job_id')}")
    except Exception:  # noqa: BLE001
        pass
    for module, attr, label in (
        ("openrole.api.routes.daily", "_run", "the daily routine"),
        ("openrole.api.routes.inbox", "_run", "inbox sync"),
        ("openrole.agents.outreach_refresh", "_state", "the draft rewrite"),
    ):
        try:
            state = getattr(__import__(module, fromlist=[attr]), attr)
        except Exception:  # noqa: BLE001
            continue
        if isinstance(state, dict) and state.get("running"):
            reasons.append(label)
    return reasons


def restart_detached() -> None:
    """Run scripts/start_api_daemon.sh in its own session; it stops this process and starts a new one."""
    script = ROOT / "scripts" / "start_api_daemon.sh"
    log = open("/tmp/openrole-api-restart.log", "a")  # noqa: SIM115 - handed to the child
    subprocess.Popen(  # noqa: S603 - fixed local script
        ["/bin/bash", str(script)], cwd=ROOT, stdin=subprocess.DEVNULL, stdout=log, stderr=log,
        start_new_session=True, close_fds=True,
    )
