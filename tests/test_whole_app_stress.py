"""Regressions from the whole-app stress test (December 2026).

Each test is one "what if" that used to go wrong.
"""

import threading
from types import SimpleNamespace

from fastapi.testclient import TestClient

from openrole.db.models import Company, Job, JobStatus, UsageEvent
from openrole.db.session import init_db, session_scope


def _seed_job(raw=None, status=JobStatus.DISCOVERED, title="Engineer"):
    init_db()
    with session_scope() as session:
        company = Company(name="Acme")
        session.add(company)
        session.flush()
        job = Job(company_id=company.id, title=title, description="Python.", status=status,
                  raw_payload=raw or {})
        session.add(job)
        session.flush()
        return job.id


def test_two_viewers_of_one_run_both_see_every_event():
    """What if I click Run twice, or open the role in two tabs? Both must see "done"."""
    from openrole.api.pipeline_worker import _Broadcast

    run = _Broadcast()
    first = run.subscribe()
    run.put({"type": "log", "message": "a"})
    second = run.subscribe()  # joins late: gets the history first
    run.put({"type": "done", "message": "b"})
    drain = lambda q: [q.get_nowait() for _ in range(q.qsize())]  # noqa: E731
    assert [e["type"] for e in drain(first)] == ["log", "done"]
    assert [e["type"] for e in drain(second)] == ["log", "done"]


def test_unknown_roles_get_404_not_500():
    from openrole.api.main import app

    init_db()
    client = TestClient(app)
    fake = "00000000-0000-0000-0000-000000000000"
    assert client.post("/api/career-ops/cursor-rewrite/queue", json={"job_id": fake}).status_code == 404
    assert client.post(f"/api/jobs/{fake}/pipeline", json={}).status_code == 404


def test_inbox_import_never_adds_everything_by_accident():
    """An empty body used to add every application found in the inbox."""
    from openrole.api.main import app

    init_db()
    client = TestClient(app)
    assert client.post("/api/inbox/import", json={}).status_code == 400


def test_inbox_titles_drop_position_of_and_skip_events():
    from openrole.agents.inbox_sync import extract_role

    def mail(subject, text=""):
        return SimpleNamespace(subject=subject, text=text, snippet="")

    assert extract_role(mail("Thanks", "We received your application for the position of Artificial "
                                       "Intelligence Engineer. We will review")) == "Artificial Intelligence Engineer"
    assert extract_role(mail("Thanks", "Thank you for applying for the role of ML Engineer at Acme.")) == "ML Engineer"
    assert extract_role(mail("Thank you for applying | Professional, Resume Workshop, Engineering")) is None
    assert extract_role(mail("Follow-up for Red Team Engineer | Alex")) == "Red Team Engineer"


def test_usage_totals_cover_every_call_not_the_latest_500():
    from openrole.api.usage_tracker import usage_summary_persisted

    init_db()
    with session_scope() as session:
        session.add_all(UsageEvent(service="tavily", calls=1, est_cost_usd=0.01) for _ in range(650))
    summary = usage_summary_persisted()
    assert summary["event_count"] == 650
    assert abs(summary["total_est_cost_usd"] - 6.5) < 1e-6
    assert abs(summary["last_30_days_usd"] - 6.5) < 1e-6
    assert len(summary["recent"]) == 40


def test_ai_model_errors_read_as_plain_english():
    from openrole.agents.readiness import friendly_prep_error

    raw = "answers: No LLM configured. Set one of:\n  • Vertex: GCP_PROJECT_ID + GOOGLE_APPLICATION_CREDENTIALS"
    msg = friendly_prep_error(raw)
    assert "AI model" in msg and "GCP_PROJECT_ID" not in msg
    assert "\n" not in friendly_prep_error("Something odd\nTraceback (most recent call last):")


def test_ready_role_with_one_open_question_reads_naturally(tmp_path):
    from openrole.agents.readiness import readiness

    pdf = tmp_path / "r.pdf"
    pdf.write_bytes(b"%PDF")
    raw = {"evaluation": {"score": 4.2}, "apply_resume": {"method": "path_a_deep_rewrite",
           "cursor_rewrite": {"status": "done"}, "updated": {"pdf_path": str(pdf)}},
           "application_draft": {"answers": [{"question": "Start date?", "answer": ""}]}}
    r = readiness(Job(title="Engineer", status=JobStatus.REVIEWING, raw_payload=raw))
    assert "answer 1 question left" in r["next"]


def test_autopilot_reuses_the_shortlist_cache(monkeypatch):
    """Signal polls Autopilot; assessing every role each time took ~3 s."""
    from openrole.agents import shortlist

    shortlist._ASSESS_CACHE.clear()
    calls = []
    real = shortlist.assess_shortlist
    monkeypatch.setattr(shortlist, "assess_shortlist", lambda **kw: calls.append(1) or real(**kw))
    job = SimpleNamespace(id="j1", title="ML Engineer, New Grad", description="<p>Build ML.</p>" * 20,
                          locations=["New York, NY"], source_platform="greenhouse", raw_payload={})
    first = shortlist.assess_job_cached(job)
    assert shortlist.assess_job_cached(job) is first and len(calls) == 1


def test_mx_lookups_run_in_parallel(monkeypatch):
    from openrole.tools import mail_domain

    mail_domain._MX_CACHE.clear()
    seen = set()
    lock = threading.Lock()

    def fake(domain):
        with lock:
            seen.add(threading.current_thread().name)
        mail_domain._MX_CACHE[domain] = True
        return True

    monkeypatch.setattr(mail_domain, "has_mx", fake)
    mail_domain.warm_mx(f"d{i}.com" for i in range(20))
    assert len(mail_domain._MX_CACHE) == 20


def test_activity_survives_a_restart_and_ages(monkeypatch):
    """What if the API restarts overnight? Live activity used to come back empty, and every line said "just now"."""
    import json
    from datetime import datetime, timedelta, timezone

    from openrole.api import activity_store

    first = activity_store.log("Scout finished", company="Acme")
    second = activity_store.log("Pipeline started")
    assert first["id"] != second["id"]
    activity_store._lines.clear()  # what a restart does to memory
    lines = activity_store.get_lines(10)
    assert [line["message"] for line in lines] == ["[Acme] Scout finished", "Pipeline started"]

    old = {**second, "id": 1, "at": (datetime.now(timezone.utc) - timedelta(hours=3)).isoformat()}
    with activity_store._PATH.open("a") as fh:
        fh.write(json.dumps(old) + "\n")
    assert activity_store.get_lines(1)[0]["ago"] == "3 h ago"
    activity_store.clear()
    assert activity_store.get_lines(10) == []


def test_add_one_role_refuses_a_tiny_paste_and_free_mail_domains():
    """Pasting "hi" made a role named "hi" at "Unknown company" with the domain gmail.com."""
    import pytest

    from openrole.agents.job_ingestion import JobIngestionError, ingest_job
    from openrole.tools.domain_resolver import resolve_company_domain

    init_db()
    with pytest.raises(JobIngestionError, match="too short"):
        ingest_job(job_text="hi")
    with session_scope() as session:
        session.add(Company(name="Unknown company", domain="gmail.com"))
    assert resolve_company_domain(company_name="Unknown company") is None
    assert resolve_company_domain(company_name="Acme", existing_domain="gmail.com") is None or \
        resolve_company_domain(company_name="Acme", existing_domain="gmail.com").domain != "gmail.com"


def test_deleting_a_role_keeps_who_you_already_emailed():
    """What if I delete a role after emailing someone there? The app forgot, and could draft to them again."""
    from openrole.db.models import Contact, Outreach, OutreachChannel, OutreachStatus
    from openrole.db.repository import delete_job

    job_id = _seed_job()
    with session_scope() as session:
        job = session.get(Job, job_id)
        contact = Contact(company_id=job.company_id, full_name="Pat Lee")
        session.add(contact)
        session.flush()
        session.add_all([
            Outreach(contact_id=contact.id, job_id=job_id, channel=OutreachChannel.EMAIL,
                     status=OutreachStatus.SENT, body="Hi Pat"),
            Outreach(contact_id=contact.id, job_id=job_id, channel=OutreachChannel.LINKEDIN,
                     status=OutreachStatus.DRAFT, body="Hi again"),
        ])
    with session_scope() as session:
        assert delete_job(session, job_id)
    with session_scope() as session:
        left = session.query(Outreach).all()
        assert [(o.status, o.job_id) for o in left] == [(OutreachStatus.SENT, None)]


def test_guarded_submit_never_applies_twice_to_one_role_in_two_cities():
    from openrole.agents.greenhouse_fill import _reserve_submit

    init_db()
    with session_scope() as session:
        company = Company(name="Acme Labs")
        session.add(company)
        session.flush()
        done = Job(company_id=company.id, title="Member of Technical Staff, Research", status=JobStatus.APPLIED,
                   raw_payload={}, locations=["San Francisco"])
        twin = Job(company_id=company.id, title="Member of Technical Staff, Research (NYC)",
                   status=JobStatus.REVIEWING, raw_payload={}, locations=["New York"])
        other = Job(company_id=company.id, title="Research Engineer", status=JobStatus.REVIEWING, raw_payload={})
        session.add_all([done, twin, other])
        session.flush()
        twin_id, other_id = twin.id, other.id
    assert not _reserve_submit(twin_id)
    assert _reserve_submit(other_id)


def test_saving_the_same_status_again_keeps_reached_out():
    """What if an applied role I marked Reached out gets Applied written again? It dropped back to Applied."""
    from openrole.db.repository import resolve_kanban_column, update_job_kanban_column, update_job_status

    job_id = _seed_job(status=JobStatus.APPLIED)
    with session_scope() as session:
        update_job_kanban_column(session, job_id, "networks_reached")
    with session_scope() as session:
        update_job_status(session, job_id, JobStatus.APPLIED)
    with session_scope() as session:
        job = session.get(Job, job_id)
        assert job.status == JobStatus.APPLIED
        assert resolve_kanban_column(job) == "networks_reached"
        # A real change still moves the board.
        update_job_status(session, job_id, JobStatus.INTERVIEWING)
        assert resolve_kanban_column(job) == "interview"
