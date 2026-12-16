"""Activity log (Live activity, the Activity page).

Lines are kept in memory and appended to data/activity.jsonl, so they survive an
API restart and the daily routine (its own process) shows up too. The file is the
source of truth when it can be read; the memory copy is the fallback.
"""

from __future__ import annotations

import json
import os
import re
import time
from datetime import datetime, timezone
from itertools import count
from pathlib import Path
from threading import Lock

_lock = Lock()
_lines: list[dict] = []
_ids = count(1)
_PATH = Path(__file__).resolve().parents[3] / "data" / "activity.jsonl"
_KEEP = 400  # lines kept in the file after a trim
_TAIL_BYTES = 256 * 1024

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

    now = datetime.now(timezone.utc)
    entry = {
        "time": now.astimezone().strftime("%H:%M:%S"),
        "at": now.isoformat(),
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
        # Unique across processes and restarts (the web keys rows by id).
        entry["id"] = int(time.time() * 1000) * 1000 + next(_ids) % 1000
        _lines.append(entry)
        if len(_lines) > 300:
            del _lines[:100]
        _append(entry)
    return entry


def _append(entry: dict) -> None:
    try:
        _PATH.parent.mkdir(parents=True, exist_ok=True)
        with _PATH.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
        if _PATH.stat().st_size > 4 * _TAIL_BYTES:
            _trim()
    except OSError:
        pass  # the in-memory copy still works


def _trim() -> None:
    lines = _read_tail(_KEEP)
    tmp = _PATH.with_suffix(".tmp")
    tmp.write_text("".join(json.dumps(x, ensure_ascii=False) + "\n" for x in lines), encoding="utf-8")
    os.replace(tmp, _PATH)


def _read_tail(limit: int) -> list[dict]:
    with _PATH.open("rb") as fh:
        fh.seek(0, os.SEEK_END)
        size = fh.tell()
        fh.seek(max(0, size - _TAIL_BYTES))
        chunk = fh.read().decode("utf-8", errors="ignore")
    out = []
    for raw in chunk.splitlines()[-limit:]:
        try:
            item = json.loads(raw)
        except ValueError:
            continue  # first line of the chunk may be cut
        if isinstance(item, dict) and item.get("message"):
            out.append(item)
    return out


def _ago(iso: str | None) -> str:
    if not iso:
        return "just now"
    try:
        then = datetime.fromisoformat(iso)
    except ValueError:
        return "just now"
    secs = (datetime.now(timezone.utc) - then).total_seconds()
    if secs < 90:
        return "just now"
    mins = round(secs / 60)
    if mins < 60:
        return f"{mins} min ago"
    hours = round(mins / 60)
    if hours < 24:
        return f"{hours} h ago"
    days = round(hours / 24)
    return f"{days} {'day' if days == 1 else 'days'} ago"


def get_lines(limit: int = 60) -> list[dict]:
    with _lock:
        try:
            lines = _read_tail(limit) if _PATH.is_file() else list(_lines[-limit:])
        except OSError:
            lines = list(_lines[-limit:])
    return [{**line, "ago": _ago(line.get("at"))} for line in lines]


def clear() -> None:
    with _lock:
        _lines.clear()
        try:
            _PATH.unlink(missing_ok=True)
        except OSError:
            pass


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
