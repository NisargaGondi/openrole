"""Parse employer posting dates from JobSpy, ATS APIs, Handshake, and career-ops."""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone
from typing import Any

_NA = frozenset({"", "nan", "nat", "none", "null", "undefined", "n/a", "na", "—", "-"})

# Prefer the employer's original post date over last-updated timestamps.
_PREFERRED_KEYS: tuple[str, ...] = (
    "date_posted",
    "datePosted",
    "first_published",
    "firstPublished",
    "publishedDate",
    "publishedAt",
    "published_at",
    "posted_at",
    "postedAt",
    "posted",
    "posted_on",
    "postedOn",
    "postedDate",
    "posting_date",
    "listedAt",
    "jobPostingStartDate",
    "createdAt",
    "created_at",
    "updated_at",
    "updatedAt",
)

_ISO_DATE = re.compile(r"\b(20\d{2}-\d{2}-\d{2})\b")
_POSTED_LABEL = re.compile(r"(?i)^posted:\s*(.+)$")
_RELATIVE = re.compile(
    r"^\s*(\d+)\s+(second|minute|hour|day|week|month|year)s?\s+ago\s*$",
    re.I,
)
_RELATIVE_UNIT = {
    "second": timedelta(seconds=1),
    "minute": timedelta(minutes=1),
    "hour": timedelta(hours=1),
    "day": timedelta(days=1),
    "week": timedelta(days=7),
    "month": timedelta(days=30),
    "year": timedelta(days=365),
}


def ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def parse_posted_at(*values: Any, now: datetime | None = None) -> datetime | None:
    """Best-effort parse of mixed date representations. Unknown → None (do not drop)."""
    clock = now or datetime.now(timezone.utc)
    for value in values:
        parsed = _coerce_one(value, now=clock)
        if parsed is not None:
            return parsed
    return None


def posted_at_from_mapping(data: dict[str, Any] | None, *extra: Any) -> datetime | None:
    if not data:
        return parse_posted_at(*extra)
    values: list[Any] = list(extra)
    for key in _PREFERRED_KEYS:
        if key in data and data[key] not in (None, ""):
            values.append(data[key])
    return parse_posted_at(*values)


def extract_posted_label(text: str | None) -> datetime | None:
    """Parse career-ops `posted: YYYY-MM-DD` segments."""
    raw = (text or "").strip()
    if not raw:
        return None
    labeled = _POSTED_LABEL.match(raw)
    return parse_posted_at(labeled.group(1) if labeled else raw)


def age_days(posted_at: datetime | None, *, now: datetime | None = None) -> int | None:
    if posted_at is None:
        return None
    clock = now or datetime.now(timezone.utc)
    delta = ensure_utc(clock) - ensure_utc(posted_at)
    return max(0, int(delta.total_seconds() // 86400))


def date_confidence(posted_at: datetime | None) -> str:
    return "confirmed" if posted_at is not None else "unknown"


def freshness_meta(posted_at: datetime | None, *, now: datetime | None = None) -> dict[str, Any]:
    days = age_days(posted_at, now=now)
    confidence = date_confidence(posted_at)
    return {
        "age_days": days,
        "date_confidence": confidence,
        "date_unknown": confidence == "unknown",
    }


def is_stale(
    posted_at: datetime | None,
    *,
    max_age_days: int,
    now: datetime | None = None,
) -> bool:
    """True only when a posted date is known and older than max_age_days.

    Unknown dates are never stale (silent JDs stay in).
    ``max_age_days <= 0`` disables the gate.
    """
    if max_age_days <= 0 or posted_at is None:
        return False
    days = age_days(posted_at, now=now)
    return days is not None and days > max_age_days


def _coerce_one(value: Any, *, now: datetime) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        if _is_nat(value):
            return None
        return ensure_utc(value)
    if isinstance(value, date) and not isinstance(value, datetime):
        return datetime(value.year, value.month, value.day, tzinfo=timezone.utc)
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return _from_epoch(value)
    # pandas Timestamp
    to_pydt = getattr(value, "to_pydatetime", None)
    if callable(to_pydt):
        try:
            converted = to_pydt()
        except Exception:
            converted = None
        if isinstance(converted, datetime) and not _is_nat(converted):
            return ensure_utc(converted)

    text = str(value).strip()
    if not text or text.lower() in _NA:
        return None

    labeled = _POSTED_LABEL.match(text)
    if labeled:
        text = labeled.group(1).strip()

    relative = _from_relative(text, now=now)
    if relative is not None:
        return relative

    epoch = _from_numeric_string(text)
    if epoch is not None:
        return epoch

    iso = _from_iso(text)
    if iso is not None:
        return iso

    matched = _ISO_DATE.search(text)
    if matched:
        return _from_iso(matched.group(1))
    return None


def _is_nat(value: Any) -> bool:
    try:
        import math

        # pandas NaT / NaN compare unequal to themselves or stringify as NaT
        if isinstance(value, float) and math.isnan(value):
            return True
    except Exception:
        pass
    return str(value).strip().lower() in {"nat", "nan"}


def _from_epoch(value: float) -> datetime | None:
    if value <= 0 or value != value:  # NaN
        return None
    # ms vs seconds: 1e12 ms ≈ 2001-09; 1e11 seconds is far future
    seconds = value / 1000.0 if value >= 1_000_000_000_000 else value
    try:
        return datetime.fromtimestamp(seconds, tz=timezone.utc)
    except (OverflowError, OSError, ValueError):
        return None


def _from_numeric_string(text: str) -> datetime | None:
    if not re.fullmatch(r"\d{9,13}(?:\.\d+)?", text):
        return None
    try:
        return _from_epoch(float(text))
    except ValueError:
        return None


def _from_iso(text: str) -> datetime | None:
    raw = text.replace("Z", "+00:00")
    # date-only
    if re.fullmatch(r"20\d{2}-\d{2}-\d{2}", raw):
        try:
            d = date.fromisoformat(raw)
        except ValueError:
            return None
        return datetime(d.year, d.month, d.day, tzinfo=timezone.utc)
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError:
        return None
    return ensure_utc(parsed)


def _from_relative(text: str, *, now: datetime) -> datetime | None:
    match = _RELATIVE.match(text)
    if not match:
        lower = text.lower()
        if lower in {"today", "just posted", "just now"}:
            return ensure_utc(now)
        if lower == "yesterday":
            return ensure_utc(now) - timedelta(days=1)
        return None
    count = int(match.group(1))
    unit = match.group(2).lower()
    delta = _RELATIVE_UNIT.get(unit)
    if delta is None:
        return None
    return ensure_utc(now) - (delta * count)
