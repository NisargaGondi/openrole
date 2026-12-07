"""Employer source text is stored so the shortlist gate can judge a role."""

from __future__ import annotations

import pytest

from openrole.agents import source_refresh as sr

_REAL_FETCH = sr.fetch_source_posting  # conftest stubs it out for every other test


@pytest.fixture(autouse=True)
def _real_fetch(monkeypatch):
    monkeypatch.setattr(sr, "fetch_source_posting", _REAL_FETCH)
from openrole.db.models import Company, Job, JobStatus
from openrole.db.session import init_db, session_scope

_HTML = "<h3>What We Require</h3><ul><li>BS or MS in Computer Science, graduating 2027</li></ul>" + (
    "<p>Build and evaluate ML systems for safety. </p>" * 20
)


def _job(**kw):
    init_db()
    with session_scope() as s:
        co = Company(name="Acme", domain="acme.com", metadata_json={"greenhouse_token": "acme"})
        s.add(co)
        s.flush()
        job = Job(company_id=co.id, status=JobStatus.DISCOVERED, raw_payload={"evaluation": {"score": 3.1}}, **kw)
        s.add(job)
        s.commit()
        return job.id


def test_lever_requirements_are_kept():
    from openrole.scrapers.ats_apis import _lever_full_html

    html = _lever_full_html({
        "description": "<p>About the team</p>",
        "lists": [{"text": "What We Require", "content": "<li>3+ years of Python</li>"}],
        "additional": "<p>Benefits</p>",
    })
    assert "What We Require" in html and "3+ years of Python" in html and "Benefits" in html


def test_company_page_greenhouse_link_is_resolved(monkeypatch):
    seen = []

    def fake_fetch(info):
        seen.append(info.url)
        from openrole.schemas.job import ParsedJob

        return ParsedJob(title="Software Engineer, New Grad", company_name="Acme", description="x",
                         locations=["Remote"], raw_payload={"content": _HTML})

    monkeypatch.setattr("openrole.scrapers.ats_apis.fetch_from_ats", fake_fetch)
    job_id = _job(title="Software Engineer, New Grad", description="short",
                  apply_url="https://www.acme.com/company/jobs?gh_jid=42")
    with session_scope() as s:
        out = sr.refresh_job_source(s, s.get(Job, job_id))
        s.commit()
    assert out["status"] == "ok"
    assert seen == ["https://boards.greenhouse.io/acme/jobs/42"]
    with session_scope() as s:
        raw = s.get(Job, job_id).raw_payload
        assert raw["source_job_description"] == _HTML
        assert raw["source_job_locations"] == ["Remote"]
        assert raw["evaluation"]["score"] == 3.1  # real description was already there


def test_placeholder_description_is_replaced_and_old_evaluation_retired(monkeypatch):
    from openrole.schemas.job import ParsedJob

    monkeypatch.setattr("openrole.scrapers.ats_apis.fetch_from_ats", lambda info: ParsedJob(
        title="Software Engineer, New Grad", company_name="Acme", description="x", raw_payload={"content": _HTML}))
    job_id = _job(title="Software Engineer (New Grad)",
                  description="Warning: The full job description was not available from the source.",
                  apply_url="https://boards.greenhouse.io/acme/jobs/7")
    with session_scope() as s:
        assert sr.refresh_job_source(s, s.get(Job, job_id))["status"] == "ok"
        s.commit()
    with session_scope() as s:
        job = s.get(Job, job_id)
        assert "Build and evaluate ML systems" in job.description
        assert "evaluation" not in job.raw_payload and job.raw_payload["evaluation_before_jd"]["score"] == 3.1


def test_different_requisition_behind_the_url_is_not_attached(monkeypatch):
    from openrole.schemas.job import ParsedJob

    monkeypatch.setattr("openrole.scrapers.ats_apis.fetch_from_ats", lambda info: ParsedJob(
        title="Staff Payments Engineer", company_name="Acme", description="x", raw_payload={"content": _HTML}))
    job_id = _job(title="ML Engineer, New Grad", description="short", apply_url="https://boards.greenhouse.io/acme/jobs/9")
    with session_scope() as s:
        assert sr.refresh_job_source(s, s.get(Job, job_id))["status"] == "title_mismatch"
        s.commit()
    with session_scope() as s:
        assert "source_job_description" not in s.get(Job, job_id).raw_payload


def test_live_employer_posting_counts_as_seen_and_closed_workday_does_not(monkeypatch):
    from openrole.schemas.job import ParsedJob

    posting = {"canApply": True}
    monkeypatch.setattr("openrole.scrapers.workday.fetch_from_workday", lambda info: ParsedJob(
        title="ML Engineer, New College Grad", company_name="Nvidia", description="x",
        raw_payload={"jobPostingInfo": {**posting, "jobDescription": _HTML}}))
    job_id = _job(title="ML Engineer, New College Grad", description="short",
                  apply_url="https://nvidia.wd5.myworkdayjobs.com/NVIDIAExternalCareerSite/job/US-CA/ML_JR1")
    with session_scope() as s:
        assert sr.refresh_job_source(s, s.get(Job, job_id))["status"] == "ok"
        s.commit()
    with session_scope() as s:
        assert s.get(Job, job_id).raw_payload["scout"]["last_seen_at"]

    posting["canApply"] = False
    job2 = _job(title="ML Engineer, New College Grad", description="short",
                apply_url="https://nvidia.wd5.myworkdayjobs.com/NVIDIAExternalCareerSite/job/US-CA/ML_JR2")
    with session_scope() as s:
        assert sr.refresh_job_source(s, s.get(Job, job2))["status"] == "closed"
        s.commit()
    with session_scope() as s:
        assert "last_seen_at" not in (s.get(Job, job2).raw_payload.get("scout") or {})
