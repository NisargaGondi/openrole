"""Posted-date parsing and freshness helpers."""

from datetime import date, datetime, timedelta, timezone

from openrole.tools.posting_dates import (
    age_days,
    extract_posted_label,
    freshness_meta,
    is_stale,
    parse_posted_at,
    posted_at_from_mapping,
)


def test_parse_iso_date():
    dt = parse_posted_at("2026-07-01")
    assert dt is not None
    assert dt.date() == date(2026, 7, 1)
    assert dt.tzinfo is not None


def test_parse_posted_label():
    dt = extract_posted_label("posted: 2026-06-18")
    assert dt is not None
    assert dt.date() == date(2026, 6, 18)


def test_parse_epoch_ms():
    expected = datetime(2026, 1, 15, tzinfo=timezone.utc)
    dt = parse_posted_at(int(expected.timestamp() * 1000))
    assert dt is not None
    assert dt.date() == date(2026, 1, 15)


def test_parse_relative_days():
    now = datetime(2026, 8, 18, tzinfo=timezone.utc)
    dt = parse_posted_at("3 days ago", now=now)
    assert dt is not None
    assert (now - dt).days == 3


def test_unknown_is_none():
    assert parse_posted_at(None, "", "nan", "NaT") is None


def test_mapping_prefers_first_published():
    dt = posted_at_from_mapping(
        {
            "updated_at": "2026-08-01",
            "first_published": "2026-06-01",
        }
    )
    assert dt is not None
    assert dt.date() == date(2026, 6, 1)


def test_stale_only_when_known_and_old():
    now = datetime(2026, 8, 18, tzinfo=timezone.utc)
    old = now - timedelta(days=45)
    fresh = now - timedelta(days=5)
    assert is_stale(old, max_age_days=30, now=now) is True
    assert is_stale(fresh, max_age_days=30, now=now) is False
    assert is_stale(None, max_age_days=30, now=now) is False
    assert is_stale(old, max_age_days=0, now=now) is False


def test_freshness_meta_unknown():
    meta = freshness_meta(None)
    assert meta["date_confidence"] == "unknown"
    assert meta["date_unknown"] is True
    assert meta["age_days"] is None
    assert age_days(None) is None
