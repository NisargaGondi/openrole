"""Tests for job ingestion (no live network except where mocked)."""

from unittest.mock import patch

import pytest

from openrole.agents.job_ingestion import JobIngestionError, ingest_job
from openrole.db.models import Company, Job
from openrole.db.session import init_db, session_scope
from openrole.schemas.job import ParsedJob
from openrole.scrapers.url_detect import JobPlatform, detect_job_url


def test_detect_greenhouse_url():
    info = detect_job_url("https://boards.greenhouse.io/acme/jobs/123456")
    assert info.platform == JobPlatform.GREENHOUSE
    assert info.board_token == "acme"
    assert info.job_id == "123456"


def test_detect_lever_url():
    info = detect_job_url("https://jobs.lever.co/acme/abc-123-def")
    assert info.platform == JobPlatform.LEVER
    assert info.company_slug == "acme"
    assert info.job_id == "abc-123-def"


def test_heuristic_text_ingest(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "sqlite:///:memory:")
    import openrole.db.session as db_session
    from openrole.config import get_settings

    db_session._engine = None
    db_session._SessionLocal = None
    get_settings.cache_clear()

    monkeypatch.setattr(
        "openrole.agents.job_ingestion.get_settings",
        lambda: type(
            "S",
            (),
            {
                "llm_configured": False,
                "scout_filter_experience": False,
                "candidate_years_experience": 2.0,
                "scout_experience_slack_years": 1.0,
            },
        )(),
    )

    init_db()
    result = ingest_job(
        job_text="ML Engineer\nCompany: Acme AI\nBuild models for security products."
    )
    assert result["job_id"]
    assert result["parsed_job"]["title"] == "ML Engineer"
    assert result["parsed_job"]["company_name"] == "Acme AI"


@patch("openrole.agents.job_ingestion.enrich_parsed_job_with_llm")
@patch("openrole.scrapers.ats_apis._get_json")
def test_greenhouse_ingest(mock_get_json, _mock_enrich, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "sqlite:///:memory:")
    import openrole.db.session as db_session
    from openrole.config import get_settings

    db_session._engine = None
    db_session._SessionLocal = None
    get_settings.cache_clear()
    init_db()

    def _passthrough(parsed, **kwargs):
        return parsed, []

    _mock_enrich.side_effect = _passthrough

    mock_get_json.return_value = {
        "id": 123456,
        "title": "Security Engineer",
        "content": "<p>Build secure systems</p>",
        "location": {"name": "Pittsburgh, PA"},
        "departments": [{"name": "Security"}],
        "absolute_url": "https://boards.greenhouse.io/acme/jobs/123456",
    }

    result = ingest_job(job_url="https://boards.greenhouse.io/acme/jobs/123456")
    assert result["parsed_job"]["title"] == "Security Engineer"
    assert result["parsed_job"]["source_platform"] == "greenhouse"

    with session_scope() as session:
        job = session.get(Job, result["job_id"])
        assert job is not None
        assert job.department == "Security"
        company = session.get(Company, result["company_id"])
        assert company is not None


def test_workday_requires_text():
    with pytest.raises(JobIngestionError):
        ingest_job(job_url="https://acme.wd5.myworkdayjobs.com/en-US/careers/jobs")


def test_reingest_preserves_pipeline_state():
    """Re-ingesting a saved job must not wipe evaluation, resume analyses or dates."""
    from openrole.db.models import Job
    from openrole.db.repository import _apply_parsed_to_job

    job = Job(
        company_id="c1",
        title="ML Engineer",
        description="old",
        locations=["Pittsburgh, PA"],
        raw_payload={
            "evaluation": {"score": 4.2},
            "resume_analyses": {"ml": {"match_score": 81}},
            "followups": {"items": [1]},
            "scout": {"relevance_score": 60},
        },
    )
    parsed = ParsedJob(
        title="ML Engineer",
        company_name="Initech",
        description="new description",
        locations=[],
        raw_payload={"scout": {"relevance_score": 90}, "spa_hints": {"x": 1}},
    )
    _apply_parsed_to_job(job, parsed, "c1")
    assert job.raw_payload["evaluation"] == {"score": 4.2}
    assert job.raw_payload["resume_analyses"]["ml"]["match_score"] == 81
    assert job.raw_payload["followups"] == {"items": [1]}
    assert job.raw_payload["scout"]["relevance_score"] == 90  # refreshable
    assert job.raw_payload["spa_hints"] == {"x": 1}
    assert job.description == "new description"
    assert job.locations == ["Pittsburgh, PA"]  # not nulled by an empty scrape


def test_existing_posting_preserves_real_description_and_manual_apply_url():
    from openrole.db.models import Job
    from openrole.db.repository import _apply_parsed_to_job

    real_description = "Build and evaluate production software with the team. " * 12
    manual_url = "https://company.example/apply/123"
    job = Job(
        title="Software Engineer",
        description=real_description,
        apply_url=manual_url,
        raw_payload={"manual_apply_url": manual_url, "ats": {"apply_url": manual_url}},
    )
    parsed = ParsedJob(
        title="Software Engineer",
        company_name="Company",
        description="The full job description was not available from the source.",
        apply_url="https://company.example/apply/456",
        raw_payload={"ats": {"apply_url": "https://company.example/apply/456"}},
    )
    _apply_parsed_to_job(job, parsed, "company-id")
    assert job.description == real_description
    assert job.apply_url == manual_url
    assert job.raw_payload["ats"]["apply_url"] == manual_url
