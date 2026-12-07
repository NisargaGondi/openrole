"""Unit tests for Phase 4 interview prep + follow-up cadence."""

from __future__ import annotations

import json
from datetime import date, timedelta
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from openrole.agents import followup_cadence as fc
from openrole.agents import interview_prep as ip
from openrole.db.models import Company, Job, JobStatus
from openrole.db.session import init_db, session_scope
from openrole.schemas.interview import FollowupsPayload, InterviewPrepPayload


_SAMPLE_CV = """# CV -- Test Candidate

## Skills
- Python, FastAPI, Kubernetes

## Experience
### Acme Corp — Software Engineer
- Built FastAPI services serving 10,000 requests
"""

_SAMPLE_JD = """# Backend Engineer

Requirements:
- Python and FastAPI
- Kubernetes
- System design experience
"""

_PREP_JSON = {
    "process_overview": "unknown — not enough data",
    "audience_map": ["Round 1 → recruiter-screen [inferred]"],
    "likely_questions": [
        {
            "audience": "recruiter-screen",
            "question": "Why this role?",
            "tag": "[inferred from JD]",
            "answer_angle": "Connect FastAPI work to JD.",
        }
    ],
    "star_mapping": [
        {
            "audience": "peer-tech",
            "topic": "API scale",
            "story_title": "FastAPI 10k requests",
            "fit": "strong",
            "gap_note": "",
            "cv_anchor": "Built FastAPI services serving 10,000 requests",
        }
    ],
    "gaps_to_address": ["System design depth"],
    "markdown": "# Interview Prep\n\n## Process Overview\nunknown — not enough data\n",
}


def _init_tmp_db(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'phase4.db'}")
    from openrole.config import get_settings
    import openrole.db.session as db_session

    get_settings.cache_clear()
    db_session._engine = None
    db_session._SessionLocal = None
    init_db()


def _make_job(*, status: JobStatus = JobStatus.APPLIED, tracker: dict | None = None) -> str:
    with session_scope() as session:
        co = Company(name="Acme", domain="acme.com")
        session.add(co)
        session.flush()
        payload = {"evaluation": {"score": 4.1, "report_markdown": "Strong FastAPI match."}}
        if tracker is not None:
            payload["tracker"] = tracker
        job = Job(
            title="Backend Engineer",
            company_id=co.id,
            description=_SAMPLE_JD,
            source_url="https://example.com/jobs/1",
            status=status,
            raw_payload=payload,
        )
        session.add(job)
        session.commit()
        return job.id


def test_interview_prep_payload_shape():
    payload = InterviewPrepPayload(
        company="Acme",
        role="Backend",
        process_overview="unknown — not enough data",
        likely_questions=[],
        gaps_to_address=["Rust"],
    )
    raw = payload.model_dump()
    assert raw["gaps_to_address"] == ["Rust"]
    assert InterviewPrepPayload.model_validate(raw).company == "Acme"


def test_cadence_defaults_match_career_ops():
    cadence = fc.resolve_cadence()
    assert cadence["applied_first"] == 7
    assert cadence["applied_subsequent"] == 7
    assert cadence["applied_max_followups"] == 2
    assert cadence["interview_thankyou"] == 1


def test_parse_applied_date_from_notes():
    assert fc.parse_applied_date_from_notes("Applied 2026-07-01 via Greenhouse") == "2026-07-01"
    assert fc.parse_applied_date_from_notes("Applied ~2026-06-09") == "2026-06-09"
    assert fc.parse_applied_date_from_notes("reapplied 2026-07-01") is None
    assert fc.parse_applied_date_from_notes("Applied 2026-02-31") is None


def test_add_days_iso():
    assert fc.add_days_iso("2026-08-01", 7) == "2026-08-08"


def test_plan_items_applied_max_two():
    items = fc._plan_items(
        status="applied",
        applied_date="2026-08-01",
        cadence=fc.DEFAULT_CADENCE,
    )
    assert len(items) == 2
    assert items[0].kind == "applied_first"
    assert items[0].due_at == "2026-08-08"
    assert items[1].kind == "applied_subsequent"
    assert items[1].due_at == "2026-08-15"
    assert all(i.status == "draft" for i in items)


def test_plan_items_interview_thankyou():
    today = date.today().isoformat()
    items = fc._plan_items(
        status="interview",
        applied_date=today,
        cadence=fc.DEFAULT_CADENCE,
    )
    assert len(items) == 1
    assert items[0].kind == "interview_thankyou"
    assert items[0].due_at == (date.today() + timedelta(days=1)).isoformat()


def test_interview_prep_for_job_mocked_llm(tmp_path, monkeypatch):
    _init_tmp_db(tmp_path, monkeypatch)
    job_id = _make_job()
    prep_root = tmp_path / "interview_prep"

    mock_response = MagicMock()
    mock_response.content = json.dumps(_PREP_JSON)
    mock_model = MagicMock()
    mock_model.invoke.return_value = mock_response

    profile = {
        "name": "Test Candidate",
        "role_search": "Backend",
        "visa_status": "F-1",
        "resumes": [{"label": "cv", "text": _SAMPLE_CV}],
    }

    with (
        patch.object(ip, "_INTERVIEW_PREP_ROOT", prep_root),
        patch.object(ip, "get_chat_model", return_value=mock_model),
        patch.object(ip, "load_candidate_profile", return_value=profile),
    ):
        result = ip.interview_prep_for_job(job_id)

    assert result["company"] == "Acme"
    assert result["role"] == "Backend Engineer"
    assert len(result["likely_questions"]) == 1
    assert result["likely_questions"][0]["tag"] == "[inferred from JD]"
    assert "System design depth" in result["gaps_to_address"]
    assert result["markdown"]
    assert (prep_root / f"{job_id}.md").is_file()

    with session_scope() as session:
        job = session.get(Job, job_id)
        stored = (job.raw_payload or {}).get("interview_prep")
    assert stored["generated_at"]
    assert stored["markdown_path"]


def test_seed_followups_applied_with_mocked_draft(tmp_path, monkeypatch):
    _init_tmp_db(tmp_path, monkeypatch)
    job_id = _make_job(
        status=JobStatus.APPLIED,
        tracker={"notes": "Applied 2026-08-01", "application_submitted": True},
    )

    mock_response = MagicMock()
    mock_response.content = json.dumps(
        {
            "subject": "Re: Backend Engineer — Acme",
            "body": "Hi team,\n\nI submitted my application for the Backend Engineer role on 2026-08-01.\n\nBest,\nTest\n",
        }
    )
    mock_model = MagicMock()
    mock_model.invoke.return_value = mock_response

    with (
        patch.object(fc, "get_chat_model", return_value=mock_model),
        patch.object(
            fc,
            "load_candidate_profile",
            return_value={"name": "Test", "resumes": [{"label": "cv", "text": _SAMPLE_CV}]},
        ),
    ):
        result = fc.seed_followups_for_job(job_id)

    assert result["seeded"] is True
    followups = result["followups"]
    assert followups["applied_date"] == "2026-08-01"
    assert followups["tracker_status"] == "applied"
    assert len(followups["items"]) == 2
    assert followups["items"][0]["due_at"] == "2026-08-08"
    assert followups["items"][0]["status"] == "draft"
    assert "just checking in" not in (followups["items"][0]["body"] or "").lower()
    assert followups["items"][0]["subject"]

    # Idempotent
    again = fc.seed_followups_for_job(job_id)
    assert again["seeded"] is False


def test_seed_rejects_non_actionable_without_force(tmp_path, monkeypatch):
    _init_tmp_db(tmp_path, monkeypatch)
    job_id = _make_job(status=JobStatus.DISCOVERED)
    with pytest.raises(fc.FollowupCadenceError, match="not actionable"):
        fc.seed_followups_for_job(job_id, draft_bodies=False)


def test_regenerate_followup_draft(tmp_path, monkeypatch):
    _init_tmp_db(tmp_path, monkeypatch)
    job_id = _make_job(status=JobStatus.APPLIED, tracker={"applied_at": "2026-08-01"})

    mock_model = MagicMock()
    mock_model.invoke.side_effect = [
        MagicMock(content=json.dumps({"subject": "First", "body": "Body one"})),
        MagicMock(content=json.dumps({"subject": "First", "body": "Body one"})),
        MagicMock(content=json.dumps({"subject": "Updated", "body": "Body two"})),
    ]

    with (
        patch.object(fc, "get_chat_model", return_value=mock_model),
        patch.object(fc, "load_candidate_profile", return_value={"name": "Test", "resumes": []}),
    ):
        seeded = fc.seed_followups_for_job(job_id)
        fid = seeded["followups"]["items"][0]["id"]
        redrafted = fc.regenerate_followup_draft(job_id, followup_id=fid)

    assert redrafted["followup"]["subject"] == "Updated"
    assert redrafted["followup"]["body"] == "Body two"
    assert redrafted["followup"]["status"] == "draft"


def test_api_interview_followup_routes(tmp_path, monkeypatch):
    _init_tmp_db(tmp_path, monkeypatch)
    job_id = _make_job(status=JobStatus.INTERVIEWING, tracker={"status": "Interview"})
    prep_root = tmp_path / "interview_prep"

    mock_prep = MagicMock()
    mock_prep.content = json.dumps(_PREP_JSON)
    mock_fu = MagicMock()
    mock_fu.content = json.dumps({"subject": "Thanks", "body": "Thank you for the chat."})

    prep_model = MagicMock()
    prep_model.invoke.return_value = mock_prep
    fu_model = MagicMock()
    fu_model.invoke.return_value = mock_fu

    # Mount only this router — avoid importing api.main (pulls optional scrapers).
    from fastapi import FastAPI
    from openrole.api.routes import interview_followup as if_routes

    mini = FastAPI()
    mini.include_router(if_routes.router, prefix="/api")
    client = TestClient(mini)
    profile = {"name": "Test", "resumes": [{"label": "cv", "text": _SAMPLE_CV}]}

    with (
        patch.object(ip, "_INTERVIEW_PREP_ROOT", prep_root),
        patch.object(ip, "get_chat_model", return_value=prep_model),
        patch.object(ip, "load_candidate_profile", return_value=profile),
        patch.object(fc, "get_chat_model", return_value=fu_model),
        patch.object(fc, "load_candidate_profile", return_value=profile),
    ):
        r = client.post("/api/interview-followup/prep", json={"job_id": job_id, "write_file": True})
        assert r.status_code == 200, r.text
        assert r.json()["company"] == "Acme"

        g = client.get(f"/api/interview-followup/prep/{job_id}")
        assert g.status_code == 200
        assert g.json()["markdown"]

        s = client.post(
            "/api/interview-followup/followups/seed",
            json={"job_id": job_id, "force": True, "draft_bodies": True},
        )
        assert s.status_code == 200, s.text
        body = s.json()
        assert body["followups"]["tracker_status"] == "interview"
        assert body["followups"]["items"][0]["kind"] == "interview_thankyou"

        listed = client.get(f"/api/interview-followup/followups/{job_id}")
        assert listed.status_code == 200
        fid = listed.json()["items"][0]["id"]

        d = client.post(
            f"/api/interview-followup/followups/{job_id}/draft",
            json={"followup_id": fid},
        )
        assert d.status_code == 200
        assert d.json()["followup"]["status"] == "draft"


def test_followups_payload_roundtrip():
    payload = FollowupsPayload(
        items=[],
        cadence=fc.DEFAULT_CADENCE,
        tracker_status="applied",
        applied_date="2026-08-01",
    )
    assert FollowupsPayload.model_validate(payload.model_dump()).applied_date == "2026-08-01"


# ---------------------------------------------------------------- inbox-grounded prep


_SIGNALS = [
    {"kind": "confirmation", "at": "2026-11-05T20:15:00+00:00", "subject": "We've received your application",
     "snippet": "Thanks for applying", "message_id": "m0", "account": "me@school.edu"},
    {"kind": "interview", "at": "2026-11-08T21:01:16+00:00", "subject": "Technical interviews",
     "snippet": "two conversations, one with each engineer. Casey: https://calendly.com/s Taylor: https://cal.com/z",
     "message_id": "m1", "account": "me@school.edu"},
    {"kind": "interview", "at": "2026-11-22T23:13:30+00:00", "subject": "Founder interviews",
     "snippet": "meet separately with our CTO and our founder. Riley: https://calendly.com/a Jordan: https://cal.com/w",
     "message_id": "m2", "account": "me@school.edu"},
]


def test_timeline_hints_and_staleness():
    timeline = ip.interview_timeline({"email_signals": _SIGNALS})
    assert [r["subject"] for r in timeline] == ["Technical interviews", "Founder interviews"]  # stages only
    names, roles = ip.interviewer_hints([timeline[-1]["snippet"], timeline[-2]["snippet"]])
    assert names == ["Riley", "Jordan", "Casey", "Taylor"] and roles == ["CTO", "founder"]
    assert ip._scrub("Riley: https://calendly.com/a <a@b.co> mail x@y.com") == "Riley: [link] [link] mail [link]"
    assert ip.prep_is_stale({"email_signals": _SIGNALS}) is True
    fresh = {"email_signals": _SIGNALS, "interview_prep": {"generated_at": "2026-11-23T00:00:00+00:00"}}
    assert ip.prep_is_stale(fresh) is False
    old = {"email_signals": _SIGNALS, "interview_prep": {"generated_at": "2026-11-10T00:00:00+00:00"}}
    assert ip.prep_is_stale(old) is True  # founder-round email came after the pack


def test_company_research_targets_next_interviewers():
    queries = []

    def search(query, **_kw):
        queries.append(query)
        return [{"title": f"r {len(queries)}", "url": f"https://x/{len(queries)}", "content": "c"},
                {"title": "summary", "url": "", "content": "ignored"}]

    out = ip.company_research("NOSO", "noso.so", names=["Riley", "Jordan", "Casey"], roles=["CTO", "founder"],
                              search=search)
    assert queries == ['"NOSO" noso.so product customers', '"NOSO" founders funding news', '"NOSO" CTO',
                       '"Riley" "NOSO"', '"Jordan" "NOSO"']
    assert len(out) == 5 and all(r["url"] for r in out)


def test_prep_uses_inbox_stage_and_sources(tmp_path, monkeypatch):
    _init_tmp_db(tmp_path, monkeypatch)
    with session_scope() as s:
        c = Company(name="NOSO", domain="noso.so")
        s.add(c)
        s.flush()
        job = Job(company_id=c.id, title="AI Engineer", description=_SAMPLE_JD, status=JobStatus.INTERVIEWING,
                  raw_payload={"email_signals": _SIGNALS})
        s.add(job)
        s.flush()
        job_id = job.id
    assert [r["job_id"] for r in ip.jobs_needing_prep()] == [job_id]

    seen = {}
    mock_model = MagicMock()

    def invoke(messages):
        seen["prompt"] = messages[-1].content
        return MagicMock(content=json.dumps({**_PREP_JSON, "markdown": "# Prep\n## Next Stage\nFounders"}))

    mock_model.invoke.side_effect = invoke
    research = [{"title": "NOSO at YC", "url": "https://www.ycombinator.com/companies/noso-labs", "content": "AGI"}]
    with (
        patch.object(ip, "_INTERVIEW_PREP_ROOT", tmp_path / "prep"),
        patch.object(ip, "get_chat_model", return_value=mock_model),
        patch.object(ip, "load_candidate_profile", return_value={"name": "T", "resumes": []}),
        patch.object(ip, "stage_email_text", return_value={}),
        patch.object(ip, "company_research", return_value=research),
    ):
        pack = ip.interview_prep_for_job(job_id)
    assert "Founder interviews" in seen["prompt"] and "Riley, Jordan" in seen["prompt"]
    assert "calendly" not in seen["prompt"]
    assert pack["extra"]["next_stage"] == "Founder interviews"
    assert "## Sources\n- [NOSO at YC](https://www.ycombinator.com/companies/noso-labs)" in pack["markdown"]
    assert ip.jobs_needing_prep() == []  # the pack is newer than the last stage email
