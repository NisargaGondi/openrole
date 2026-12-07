"""Autopilot selection + evaluation gate."""

from __future__ import annotations

from openrole.db.models import Company, Contact, Job, JobStatus, Outreach, OutreachChannel, OutreachStatus
from openrole.db.session import init_db, session_scope
from openrole.graph.routing import route_after_qualify
from openrole.schemas.pipeline import PipelineOptions


def _job(session, co, title, *, status=JobStatus.DISCOVERED, payload=None):
    job = Job(company_id=co.id, title=title, description="x", status=status, raw_payload=payload or {})
    session.add(job)
    session.flush()
    return job


def test_select_candidates_ranks_and_excludes():
    from openrole.agents.autopilot import select_candidates

    init_db()
    with session_scope() as session:
        co = Company(name="Initech", domain="initech.com")
        session.add(co)
        session.flush()
        strong = _job(session, co, "Strong", payload={"evaluation": {"score": 4.3}})
        _job(session, co, "Weak", payload={"evaluation": {"score": 3.0}})
        scouted = _job(session, co, "Scouted", payload={"scout": {"relevance_score": 90}})
        _job(session, co, "Expired", payload={"evaluation": {"score": 4.8}, "liveness": {"status": "expired"}})
        _job(session, co, "Archived", status=JobStatus.ARCHIVED, payload={"evaluation": {"score": 4.9}})
        _job(session, co, "Hard stop", payload={"evaluation": {"score": 4.5, "hard_stops": ["citizenship"]}})
        drafted = _job(session, co, "Drafted", payload={"evaluation": {"score": 4.6}})
        contact = Contact(company_id=co.id, full_name="Pat Q", metadata_json={})
        session.add(contact)
        session.flush()
        contact.metadata_json = {"source_job_id": strong.id}
        session.add(
            Outreach(
                contact_id=contact.id,
                job_id=drafted.id,
                channel=OutreachChannel.EMAIL,
                subject="s",
                body="b",
                status=OutreachStatus.DRAFT,
            )
        )
        session.commit()
        strong_id, scouted_id = strong.id, scouted.id

    rows = select_candidates(limit=10, min_score=3.7)
    ids = [r["job_id"] for r in rows]
    assert ids[0] == strong_id
    assert scouted_id in ids
    titles = {r["title"] for r in rows}
    assert titles == {"Strong", "Scouted"}


def test_min_eval_score_gate_stops_after_evaluation():
    opts = PipelineOptions.full_run().model_copy(update={"min_eval_score": 3.7})
    low = {"job_id": "x", "evaluation": {"score": 3.2}, "pipeline_options": opts.to_state_dict()}
    high = {"job_id": "x", "evaluation": {"score": 4.1}, "pipeline_options": opts.to_state_dict()}
    assert route_after_qualify(low) == "finalize"
    assert route_after_qualify(high) == "fanout"


def test_start_revalidates_only_the_previewed_roles(monkeypatch):
    from openrole.agents.autopilot import run_autopilot
    from openrole.api import pipeline_worker

    init_db()
    with session_scope() as session:
        co = Company(name="Initech")
        session.add(co)
        session.flush()
        _job(session, co, "Other", payload={"evaluation": {"score": 4.8}})
        reviewed = _job(session, co, "Reviewed", payload={"evaluation": {"score": 4.0}})
        reviewed_id = reviewed.id

    enqueued = []
    monkeypatch.setattr(pipeline_worker, "ensure_pipeline_thread", lambda job_id, *a, **kw: enqueued.append(job_id))
    assert run_autopilot(job_ids=[])["queued"] == []
    assert [row["job_id"] for row in run_autopilot(job_ids=[reviewed_id])["queued"]] == [reviewed_id]
    assert enqueued == [reviewed_id]


def test_missing_score_stops_autopilot():
    opts = PipelineOptions.full_run().model_copy(update={"min_eval_score": 3.7})
    for score in (None, "invalid", float("nan")):
        assert route_after_qualify({
            "job_id": "x", "evaluation": {"score": score}, "pipeline_options": opts.to_state_dict(),
        }) == "finalize"


def test_old_job_seen_again_by_scout_is_still_a_candidate():
    from datetime import datetime, timedelta, timezone

    from openrole.agents.autopilot import select_candidates

    init_db()
    long_ago = datetime.now(timezone.utc) - timedelta(days=60)
    today = datetime.now(timezone.utc).isoformat()
    with session_scope() as session:
        co = Company(name="Applied Example", domain="applied.example")
        session.add(co)
        session.flush()
        stale = _job(session, co, "Stale", payload={"evaluation": {"score": 4.4}})
        resighted = _job(
            session, co, "Resighted",
            payload={"evaluation": {"score": 4.2}, "scout": {"last_seen_at": today}},
        )
        stale.created_at = long_ago
        resighted.created_at = long_ago
        session.commit()

    titles = {r["title"] for r in select_candidates(limit=10, min_score=3.7)}
    assert "Resighted" in titles
    assert "Stale" not in titles


def test_placeholder_description_is_not_a_candidate():
    from openrole.agents.autopilot import select_candidates

    placeholder = (
        "<h2>Software Engineer (New Grad)</h2><p>Warning: The full job description was not available "
        "from the source at the time of ingestion.</p>"
    )
    init_db()
    with session_scope() as session:
        co = Company(name="Initech", domain="initech.com")
        session.add(co)
        session.flush()
        job = _job(session, co, "Software Engineer (New Grad)", payload={"evaluation": {"score": 4.2}})
        job.description = placeholder
        session.commit()
        job_id = job.id
    assert job_id not in {c["job_id"] for c in select_candidates(limit=50)}
    assert job_id not in {c["job_id"] for c in select_candidates(limit=50, job_ids=[job_id])}


def test_autopilot_uses_employer_requirements_even_for_selected_and_evaluated_roles(monkeypatch):
    from fastapi.testclient import TestClient

    from openrole.api import pipeline_worker
    from openrole.api.main import app

    monkeypatch.setenv("CANDIDATE_YEARS_EXPERIENCE", "2")
    init_db()
    with session_scope() as session:
        company = Company(name="Example")
        session.add(company)
        session.flush()
        stretch = _job(session, company, "Platform Engineer", payload={
            "evaluation": {"score": 4.8},
            "source_job_description": "<h2>What You'll Bring</h2><li>3–11 years of full-stack experience</li>",
        })
        unclear = _job(session, company, "ML Engineer", payload={"evaluation": {"score": 4.7}, "llm_enrich": {"ok": True}})
        suitable = _job(session, company, "Applied AI Engineer", payload={
            "scout": {"relevance_score": 95},
            "source_job_description": "<h2>Requirements</h2><p>1+ year of experience building ML prototypes.</p>",
        })
        ids = [stretch.id, unclear.id, suitable.id]

    enqueued = []
    monkeypatch.setattr(pipeline_worker, "ensure_pipeline_thread", lambda j, *a, **kw: enqueued.append(j))
    client = TestClient(app)
    preview = client.get("/api/autopilot").json()
    assert [r["job_id"] for r in preview["candidates"]] == [ids[-1]]
    assert {r["job_id"]: r["shortlist"]["status"] for r in preview["held"]} == {
        ids[0]: "stretch", ids[1]: "needs_evidence",
    }
    assert preview["held"][0]["shortlist"]["evidence"][0]["quote"].startswith("3–11 years")
    response = client.post("/api/autopilot/run", json={"job_ids": ids})
    assert [r["job_id"] for r in response.json()["queued"]] == [ids[-1]]
    assert enqueued == [ids[-1]]


def test_aggregator_copy_cannot_clear_the_employer_check():
    from openrole.agents.autopilot import select_candidates

    init_db()
    with session_scope() as session:
        company = Company(name="Example")
        session.add(company)
        session.flush()
        raw = {"scout": {"relevance_score": 93}, "source_job_description": "Build production APIs in Python."}
        mirror = _job(session, company, "Software Engineer", payload=raw)
        source = _job(session, company, "ML Engineer", payload={**raw, "source_refresh": {"status": "ok"}})
        closed = _job(session, company, "Applied Engineer", payload={**raw, "source_refresh": {"status": "closed"}})
        mirror.source_platform = source.source_platform = closed.source_platform = "indeed"
        ids = [mirror.id, source.id, closed.id]
    held = []
    assert [row["job_id"] for row in select_candidates(job_ids=ids, held=held)] == [ids[1]]
    assert {row["job_id"]: row["shortlist"]["status"] for row in held} == {ids[0]: "needs_evidence", ids[2]: "ineligible"}


def test_new_grad_titles_get_relevance_slack_but_other_titles_do_not():
    from openrole.agents.autopilot import EARLY_CAREER_TITLE, select_candidates

    for title in ("Associate Software Engineer (College Grad 2027)", "[2027] Software Engineer, Early Career",
                  "Software Engineer, New Grad", "Research Engineer - New Grad (2027)", "University Graduate ML Engineer"):
        assert EARLY_CAREER_TITLE.search(title), title
    for title in ("Senior Software Engineer", "Applied AI Engineer", "Staff Security Engineer"):
        assert not EARLY_CAREER_TITLE.search(title), title

    init_db()
    with session_scope() as session:
        co = Company(name="Initech", domain="initech.com")
        session.add(co)
        session.flush()
        _job(session, co, "[2027] Software Engineer, Early Career", payload={"scout": {"relevance_score": 59}})
        _job(session, co, "Applied AI Engineer", payload={"scout": {"relevance_score": 68}})
        _job(session, co, "Software Engineer, New Grad", payload={"scout": {"relevance_score": 50}})
        session.commit()
    titles = [r["title"] for r in select_candidates(limit=10, min_score=3.7)]
    assert titles == ["[2027] Software Engineer, Early Career"]  # 59 >= 70 - 15; 68 is not new-grad; 50 is too low


def test_interrupted_attempt_survives_without_overwriting_saved_work():
    from openrole.api.serialize import job_to_dict
    from openrole.db.repository import record_pipeline_attempt

    init_db()
    with session_scope() as session:
        company = Company(name="Example")
        session.add(company)
        session.flush()
        job = _job(session, company, "Software Engineer", payload={"application_draft": {"answers": []}})
        job_id = job.id
    record_pipeline_attempt(job_id, {"id": "a", "step": "pipeline", "status": "running"}, new=True)
    record_pipeline_attempt(job_id, {"id": "a", "node": "batch_drafts"})
    with session_scope() as session:
        job = session.get(Job, job_id)
        attempt = job_to_dict(job)["pipeline_attempt"]
        assert attempt["status"] == "interrupted"
        assert attempt["node"] == "batch_drafts"
        assert job.raw_payload["application_draft"] == {"answers": []}

    record_pipeline_attempt(job_id, {"id": "b", "step": "apply", "status": "running"}, new=True)
    record_pipeline_attempt(job_id, {"id": "a", "status": "failed"})
    record_pipeline_attempt(job_id, {"id": "b", "status": "done"})
    with session_scope() as session:
        assert job_to_dict(session.get(Job, job_id))["pipeline_attempt"]["status"] == "done"
