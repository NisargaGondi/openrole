"""Send queue: ready drafts only, grouped by job; edits mark a draft reviewed."""

from __future__ import annotations

from fastapi.testclient import TestClient

from openrole.db.models import Company, Contact, Job, Outreach, OutreachChannel, OutreachStatus
from openrole.db.session import init_db, session_scope


def test_queue_lists_sendable_drafts_and_saves_edits():
    init_db()
    with session_scope() as s:
        co = Company(name="Initech", domain="initech.com")
        s.add(co)
        s.flush()
        job = Job(company_id=co.id, title="ML Engineer", description="x", raw_payload={"evaluation": {"score": 4.4}})
        s.add(job)
        s.flush()
        ok = Contact(company_id=co.id, full_name="Ana B", email="ana@initech.com", metadata_json={})
        nomail = Contact(company_id=co.id, full_name="Bo C", metadata_json={})
        done = Contact(company_id=co.id, full_name="Cy D", email="cy@initech.com", metadata_json={})
        s.add_all([ok, nomail, done])
        s.flush()
        d1 = Outreach(contact_id=ok.id, job_id=job.id, channel=OutreachChannel.EMAIL, subject="Hi", body="Body", status=OutreachStatus.DRAFT)
        s.add_all([
            d1,
            Outreach(contact_id=nomail.id, job_id=job.id, channel=OutreachChannel.EMAIL, subject="Hi", body="B", status=OutreachStatus.DRAFT),
            Outreach(contact_id=done.id, job_id=job.id, channel=OutreachChannel.EMAIL, subject="Hi", body="B", status=OutreachStatus.SENT),
            Outreach(contact_id=done.id, job_id=job.id, channel=OutreachChannel.LINKEDIN, body="B", status=OutreachStatus.DRAFT),
        ])
        s.commit()
        draft_id = d1.id

    from openrole.api.main import app

    client = TestClient(app)
    data = client.get("/api/outreach/queue").json()
    assert data["draft_count"] == 1
    assert data["hidden"] == {"no_address": 1, "already_contacted": 1, "not_at_company": 0, "undeliverable": 0}
    draft = data["jobs"][0]["drafts"][0]
    assert draft["compose_url"].startswith("https://mail.google.com/")
    r = client.patch(f"/api/outreach/{draft_id}", json={"subject": "New", "body": "Edited body"})
    assert r.status_code == 200 and r.json()["body"] == "Edited body"


def test_rewrite_only_updates_selected_draft_and_keeps_a_newer_edit(monkeypatch):
    from openrole.agents import email_writer
    from openrole.api.main import app
    from openrole.tools import candidate_profile

    init_db()
    with session_scope() as s:
        company = Company(name="Example")
        s.add(company)
        s.flush()
        job = Job(company_id=company.id, title="ML Engineer")
        person = Contact(company_id=company.id, full_name="Pat", email="pat@example.com")
        s.add_all([job, person])
        s.flush()
        email = Outreach(contact_id=person.id, job_id=job.id, channel=OutreachChannel.EMAIL, body="Email")
        linkedin = Outreach(contact_id=person.id, job_id=job.id, channel=OutreachChannel.LINKEDIN, body="My edited note")
        s.add_all([email, linkedin])
        s.flush()
        email_id, linkedin_id = email.id, linkedin.id

    monkeypatch.setattr(candidate_profile, "load_candidate_profile", lambda: {})

    def generated(**_kw):
        return {"email": {"subject": "New subject", "body": "New draft"}, "linkedin": {"body": "Do not save"},
                "lint": {"email": []}, "low_confidence": True}

    monkeypatch.setattr(email_writer, "_generate_drafts", generated)
    client = TestClient(app)
    response = client.post(f"/api/outreach/{email_id}/rewrite")
    assert response.status_code == 200, response.text
    assert response.json()["low_confidence_research"] is True
    with session_scope() as s:
        assert s.get(Outreach, email_id).body == "New draft"
        assert s.get(Outreach, linkedin_id).body == "My edited note"

    def generated_after_edit(**kw):
        with session_scope() as s:
            s.get(Outreach, email_id).body = "A newer edit"
        return generated(**kw)

    monkeypatch.setattr(email_writer, "_generate_drafts", generated_after_edit)
    assert client.post(f"/api/outreach/{email_id}/rewrite").status_code == 409
    assert client.patch(f"/api/outreach/{linkedin_id}", json={"body": "x" * 201}).status_code == 422
    with session_scope() as s:
        assert s.get(Outreach, email_id).body == "A newer edit"
        assert s.get(Outreach, linkedin_id).status == OutreachStatus.DRAFT


def test_applied_role_counts_only_its_own_recorded_outreach():
    from openrole.api.main import app
    from openrole.db.models import JobStatus

    init_db()
    with session_scope() as s:
        co = Company(name="Acme")
        s.add(co)
        s.flush()
        role, sibling = [Job(company_id=co.id, title=t, status=JobStatus.APPLIED) for t in ("A", "B")]
        person = Contact(company_id=co.id, full_name="Jo Reed")
        s.add_all([role, sibling, person])
        s.flush()
        msg = Outreach(contact_id=person.id, job_id=role.id, body="Hi",
                       channel=OutreachChannel.LINKEDIN, status=OutreachStatus.DRAFT)
        s.add(msg)
        s.flush()
        jid, other, mid = role.id, sibling.id, msg.id
    client = TestClient(app)
    for status in ("draft", "reviewed", "sent", "replied", "no_response"):
        response = client.patch(f"/api/outreach/{mid}/status", json={"status": status})
        assert response.status_code == 200
        expected = status not in ("draft", "reviewed")
        job = client.get(f"/api/jobs/{jid}").json()["job"]
        assert job["status"] == "applied" and job["outreach_sent"] is expected
        cards = {r["id"]: r for r in client.get("/api/jobs").json()["jobs"]}
        assert bool(cards[jid].get("outreach_sent")) is expected
        assert not cards[other].get("outreach_sent")
        assert not cards[jid].get("sent_email_count")
