"""In-memory activity log for API (shared across requests in dev)."""

from __future__ import annotations

import re
from itertools import count
from datetime import datetime
from threading import Lock

_lock = Lock()
_lines: list[dict] = []
_ids = count(1)

# Matches an existing leading job tag like: [Hive · ML Engineer]
_JOB_TAG_RE = re.compile(r"^\[(?P<body>[^\]]{1,80})\]\s*")


def job_context_tag(company: str | None = None, role: str | None = None) -> str:
    """Short display tag: Company · Role."""
    c = (company or "").strip()
    r = (role or "").strip()
    if c and r:
        # Keep tags readable in the feed
        if len(r) > 42:
            r = r[:39].rstrip() + "…"
        return f"{c} · {r}"
    return c or r or ""


def log(
    message: str,
    *,
    level: str = "info",
    icon: str | None = None,
    job_id: str | None = None,
    company: str | None = None,
    role: str | None = None,
    step: str | None = None,
) -> dict:
    """Append an activity line. Prefer company/role/step for multi-pipeline tracking."""
    tag = job_context_tag(company, role)
    msg = (message or "").strip()
    # Avoid double-prefixing if callers already stamped a job tag
    if tag and not _JOB_TAG_RE.match(msg):
        msg = f"[{tag}] {msg}"

    entry = {
        "time": datetime.now().strftime("%H:%M:%S"),
        "ago": "just now",
        "message": msg,
        "level": level,
        "icon": icon or _icon_for(level, msg),
        "job_id": job_id,
        "company": (company or "").strip() or None,
        "role": (role or "").strip() or None,
        "step": (step or "").strip() or None,
    }
    with _lock:
        entry["id"] = next(_ids)
        _lines.append(entry)
        if len(_lines) > 300:
            del _lines[:100]
    return entry


def get_lines(limit: int = 60) -> list[dict]:
    with _lock:
        return list(_lines[-limit:])


def clear() -> None:
    with _lock:
        _lines.clear()


def _icon_for(level: str, message: str) -> str:
    m = message.lower()
    if "view" in m or "profile" in m:
        return "zap"
    if "deliver" in m or "message" in m or "draft" in m:
        return "send"
    if "connect" in m:
        return "users"
    if "research" in m or "insight" in m:
        return "star"
    if "scout" in m:
        return "radar"
    if level == "err":
        return "alert"
    if level == "ok":
        return "check"
    return "dot"
