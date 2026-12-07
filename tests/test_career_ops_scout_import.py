"""Tests for lightweight career-ops → OpenRole scout import."""

from __future__ import annotations

from unittest.mock import patch

import pytest

from openrole.agents.career_ops_scout_import import import_career_ops_scout_hits
from openrole.config import clear_settings_cache


@pytest.fixture
def isolated_db(tmp_path, monkeypatch):
    import openrole.db.session as db_session

    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'career_ops_import.db'}")
    clear_settings_cache()
    db_session._engine = None
    db_session._SessionLocal = None
    from openrole.db.migrate import main as migrate

    migrate()
    yield tmp_path


def test_import_career_ops_dry_run_counts(isolated_db, monkeypatch):
    monkeypatch.setenv("SCOUT_INCLUDE_CAREER_OPS", "true")
    monkeypatch.setenv("SCOUT_CAREER_OPS_MAX_MERGE", "0")
    monkeypatch.setenv("SCOUT_MIN_RELEVANCE_SCORE", "0")
    clear_settings_cache()

    hits = [
        {
            "url": "https://jobs.ashbyhq.com/co/role-1",
            "company": "CoOne",
            "title": "Machine Learning Engineer",
            "source": "career_ops",
        },
        {
            "url": "https://jobs.ashbyhq.com/co/role-2",
            "company": "CoTwo",
            "title": "Software Engineer",
            "source": "career_ops",
        },
    ]

    with (
        patch(
            "openrole.agents.career_ops_scout_import.fetch_career_ops_scout_hits",
            return_value=(hits, ["Loaded 2"]),
        ),
        patch(
            "openrole.agents.career_ops_scout_import.load_scout_context",
            return_value={
                "selected_resume_label": None,
                "role_search": "machine learning engineer",
                "scout_resume_profile": None,
            },
        ),
    ):
        result = import_career_ops_scout_hits(min_score=0, dry_run=True)

    assert result["ok"] is True
    assert result["considered"] == 2
    assert result["ingested_new"] == 2
    assert result["dry_run"] is True


def test_import_skips_listing_urls(isolated_db, monkeypatch):
    monkeypatch.setenv("SCOUT_MIN_RELEVANCE_SCORE", "0")
    clear_settings_cache()
    hits = [
        {
            "url": "https://www.linkedin.com/jobs/acme-software-engineer-jobs",
            "company": "Acme",
            "title": "Software Engineer",
            "source": "career_ops",
        },
    ]
    with (
        patch(
            "openrole.agents.career_ops_scout_import.fetch_career_ops_scout_hits",
            return_value=(hits, []),
        ),
        patch(
            "openrole.agents.career_ops_scout_import.load_scout_context",
            return_value={"scout_resume_profile": None},
        ),
    ):
        result = import_career_ops_scout_hits(min_score=0, dry_run=True)
    assert result["ok"] is True
    assert result["skipped_listing"] == 1
    assert result["ingested_new"] == 0
