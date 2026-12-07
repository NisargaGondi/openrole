"""Explicit start-date / grad-year contradictions vs the candidate join window.

Silent JDs stay in. Immediate / rolling start is allowed. Hard-reject only
intern-only, exclusive old/future class years, or a must-start-now that falls
before the join window.
"""

from __future__ import annotations

import calendar
import re
from datetime import date, datetime, timezone
from typing import Any

from openrole.config import Settings

_MONTH_NAME = {
    "january": 1,
    "jan": 1,
    "february": 2,
    "feb": 2,
    "march": 3,
    "mar": 3,
    "april": 4,
    "apr": 4,
    "may": 5,
    "june": 6,
    "jun": 6,
    "july": 7,
    "jul": 7,
    "august": 8,
    "aug": 8,
    "september": 9,
    "sep": 9,
    "sept": 9,
    "october": 10,
    "oct": 10,
    "november": 11,
    "nov": 11,
    "december": 12,
    "dec": 12,
}

_INTERN_TITLE = re.compile(r"\bintern(?:s|ship)?\b", re.I)
_FULL_TIME_TITLE = re.compile(
    r"\b(full[\s-]?time|new[\s-]?grad(?:uate)?|university\s+grad(?:uate)?|grad(?:uate)?\s+program)\b",
    re.I,
)
_INTERN_EXCLUSIVE = re.compile(
    r"(?:"
    r"\bthis is (?:a |an )?(?:summer |fall |spring )?(?:internship|intern role)\b|"
    r"\binternship[\s-]+only\b|"
    r"\b(?:role|position) is (?:a |an )?(?:summer |fall |spring )?intern(?:ship)?\b"
    r")",
    re.I,
)
_ROLLING_OK = re.compile(
    r"(?:"
    r"\brolling (?:start|basis|admissions?)\b|"
    r"\bstart date.{0,24}flexible\b|"
    r"\bimmediate(?:ly)? (?:or|and) later\b|"
    r"\bavailable immediately\b"
    r")",
    re.I,
)
_MUST_START_NOW = re.compile(
    r"(?:"
    r"\bmust start\b.{0,24}(?:immediately|asap|this month|right away)|"
    r"\bstart (?:date\s+)?(?:is\s+)?(?:required\s+)?(?:immediately|asap|this month)\b|"
    r"\bavailable to start (?:immediately|asap|this month).{0,40}\brequired\b|"
    r"\bmust be able to start\b.{0,24}(?:immediately|asap|this month|within \d+\s+(?:day|week)s?)"
    r")",
    re.I,
)
_CLASS_YEAR = re.compile(
    r"(?:"
    r"\bclass of\s*(20\d{2})\b|"
    r"\bgraduating(?:\s+in|\s+class)?\s*(20\d{2})\b|"
    r"\b(?:new\s+)?grad(?:uate)?s?\s*(20\d{2})\b|"
    r"\b(20\d{2})\s+(?:grads?|graduates|cohort|class)\b|"
    r"\bgraduation(?:\s+date)?\s*:?\s*(20\d{2})\b"
    r")",
    re.I,
)
_PHD_FAR = re.compile(r"\bph\.?d\.?\b.{0,48}(20(?:2[89]|[3-9]\d))\b", re.I)
_START_BY_ISO = re.compile(
    r"\b(?:must start|start (?:date|by)|available to start)\b.{0,32}(20\d{2}-\d{2}-\d{2})",
    re.I,
)
_START_BY_MONTH = re.compile(
    r"\b(?:must start|start (?:date|by)|available to start)\b.{0,32}"
    r"(january|february|march|april|may|june|july|august|september|october|november|december)"
    r"\s+(20\d{2})",
    re.I,
)


def join_window_dates(settings: Settings) -> tuple[date, date]:
    """Inclusive join window (default Dec 2026 – Jun 2027)."""
    raw = (getattr(settings, "scout_join_window", None) or "").strip()
    if ".." in raw:
        left, right = raw.split("..", 1)
        start = _parse_year_month(left.strip(), end=False)
        end = _parse_year_month(right.strip(), end=True)
        if start and end and start <= end:
            return start, end
    grad = _parse_graduation_month(getattr(settings, "candidate_graduation", None))
    if grad is not None:
        start = date(grad.year, grad.month, 1)
        end_month = grad.month + 6
        end_year = grad.year + (end_month - 1) // 12
        end_month = ((end_month - 1) % 12) + 1
        end = date(end_year, end_month, calendar.monthrange(end_year, end_month)[1])
        return start, end
    return date(2026, 12, 1), date(2027, 6, 30)


def start_mismatch_reason(
    title: str,
    text: str,
    *,
    settings: Settings,
    today: date | None = None,
) -> str | None:
    """Return a short reason if the JD *explicitly* contradicts the join window."""
    window_start, window_end = join_window_dates(settings)
    allowed_years = {window_start.year, window_end.year}
    # Include adjacent year inside the window (2026 and 2027 for Dec 2026–Jun 2027).
    blob = f"{title or ''}\n{text or ''}"
    title = title or ""

    if _intern_only(title, blob):
        return "intern-only"

    years = _mentioned_class_years(blob)
    if years:
        if years.isdisjoint(allowed_years):
            return f"class-of-{sorted(years)[0]}-only"
        # Mixed years including 2026/2027 → keep

    phd = _PHD_FAR.search(blob)
    if phd and years.isdisjoint(allowed_years):
        far = int(phd.group(1))
        if far not in allowed_years:
            return f"phd-{far}-only"

    if _ROLLING_OK.search(blob):
        return None

    day = today or datetime.now(timezone.utc).date()
    if day < window_start and _MUST_START_NOW.search(blob):
        return "must-start-now"

    start_on = _explicit_start_date(blob)
    if start_on is not None and (start_on < window_start or start_on > window_end):
        # Exclusive start date outside the window
        if not years.intersection(allowed_years) and not _ROLLING_OK.search(blob):
            return f"start-{start_on.isoformat()}"

    return None


def _intern_only(title: str, blob: str) -> bool:
    if _INTERN_TITLE.search(title) and not _FULL_TIME_TITLE.search(title):
        return True
    if _INTERN_EXCLUSIVE.search(blob) and not _FULL_TIME_TITLE.search(title):
        return True
    return False


def _mentioned_class_years(blob: str) -> set[int]:
    years: set[int] = set()
    for match in _CLASS_YEAR.finditer(blob):
        for group in match.groups():
            if group:
                years.add(int(group))
    return years


def _explicit_start_date(blob: str) -> date | None:
    iso = _START_BY_ISO.search(blob)
    if iso:
        try:
            return date.fromisoformat(iso.group(1))
        except ValueError:
            pass
    month = _START_BY_MONTH.search(blob)
    if month:
        m = _MONTH_NAME.get(month.group(1).lower())
        year = int(month.group(2))
        if m:
            return date(year, m, 1)
    return None


def _parse_year_month(raw: str, *, end: bool) -> date | None:
    text = (raw or "").strip()
    match = re.fullmatch(r"(20\d{2})-(\d{1,2})", text)
    if not match:
        return _parse_graduation_month(text) if not end else _month_end_from_grad(text)
    year, month = int(match.group(1)), int(match.group(2))
    if not 1 <= month <= 12:
        return None
    if end:
        return date(year, month, calendar.monthrange(year, month)[1])
    return date(year, month, 1)


def _parse_graduation_month(raw: str | None) -> date | None:
    text = (raw or "").strip()
    if not text:
        return None
    ym = re.fullmatch(r"(20\d{2})-(\d{1,2})", text)
    if ym:
        year, month = int(ym.group(1)), int(ym.group(2))
        if 1 <= month <= 12:
            return date(year, month, 1)
        return None
    match = re.search(
        r"(january|february|march|april|may|june|july|august|september|october|november|december|"
        r"jan|feb|mar|apr|jun|jul|aug|sep|sept|oct|nov|dec)\.?\s+(20\d{2})",
        text,
        re.I,
    )
    if not match:
        year_only = re.fullmatch(r"(20\d{2})", text)
        if year_only:
            return date(int(year_only.group(1)), 12, 1)
        return None
    month = _MONTH_NAME.get(match.group(1).lower())
    if not month:
        return None
    return date(int(match.group(2)), month, 1)


def _month_end_from_grad(raw: str) -> date | None:
    start = _parse_graduation_month(raw)
    if start is None:
        return None
    return date(start.year, start.month, calendar.monthrange(start.year, start.month)[1])


def join_window_as_dict(settings: Settings) -> dict[str, Any]:
    start, end = join_window_dates(settings)
    return {"start": start.isoformat(), "end": end.isoformat()}
