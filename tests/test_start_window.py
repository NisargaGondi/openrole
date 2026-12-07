"""Start-window / intern / class-year gates."""

from datetime import date

from openrole.agents.start_window import join_window_dates, start_mismatch_reason
from openrole.config import Settings


def _settings(**kwargs) -> Settings:
    defaults = {
        "database_url": "sqlite:///:memory:",
        "candidate_graduation": "December 2026",
        "scout_join_window": "2026-12..2027-06",
    }
    defaults.update(kwargs)
    return Settings.model_construct(**defaults)


def test_join_window_from_setting():
    start, end = join_window_dates(_settings())
    assert start == date(2026, 12, 1)
    assert end == date(2027, 6, 30)


def test_silent_jd_kept():
    reason = start_mismatch_reason(
        "Software Engineer",
        "Build APIs in Python. Rolling applications.",
        settings=_settings(),
        today=date(2026, 8, 18),
    )
    assert reason is None


def test_new_grad_2026_kept():
    reason = start_mismatch_reason(
        "Software Engineer, University Grad 2026",
        "New grad 2026 and 2027. Immediate or later start.",
        settings=_settings(),
        today=date(2026, 8, 18),
    )
    assert reason is None


def test_intern_title_rejected():
    reason = start_mismatch_reason(
        "Software Engineer Intern",
        "Summer internship. STEM OPT available.",
        settings=_settings(),
        today=date(2026, 8, 18),
    )
    assert reason == "intern-only"


def test_class_of_2025_only_rejected():
    reason = start_mismatch_reason(
        "Software Engineer",
        "Open to class of 2025 graduates only.",
        settings=_settings(),
        today=date(2026, 8, 18),
    )
    assert reason == "class-of-2025-only"


def test_must_start_now_before_window():
    reason = start_mismatch_reason(
        "Software Engineer",
        "Must start immediately. Full-time role.",
        settings=_settings(),
        today=date(2026, 8, 18),
    )
    assert reason == "must-start-now"


def test_rolling_start_kept():
    reason = start_mismatch_reason(
        "Software Engineer",
        "Start dates are rolling. Immediate or later.",
        settings=_settings(),
        today=date(2026, 8, 18),
    )
    assert reason is None
