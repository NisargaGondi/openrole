"""Follow-ups due: application cadence items + reply nudges (drafts only)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from openrole.db.models import Company, Contact, Job, JobStatus, Outreach, OutreachChannel, OutreachStatus
from openrole.db.session import init_db, session_scope


def _iso(days_from_today: int) -> str:
    return (datetime.now().astimezone().date() + timedelta(days=days_from_today)).isoformat()


def _seed():
    init_db()
    with session_scope() as session:
        co = Company(name="Initech", domain="initech.com")
        session.add(co)
        session.flush()
        job = Job(
            company_id=co.id,
            title="ML Engineer",
            description="x",
            status=JobStatus.APPLIED,
            raw_payload={
                "followups": {
                    "items": [
                        {"id": "due", "kind": "applied_first", "channel": "email", "due_at": _iso(-3),
                         "status": "draft", "subject": "s", "body": "Hi team,\n\nI submitted my application"},
                        {"id": "lapsed", "kind": "applied_first", "channel": "email", "due_at": _iso(-40),
                         "status": "draft", "body": "old"},
                        {"id": "soon", "kind": "applied_subsequent", "channel": "email", "due_at": _iso(3),
                         "status": "planned"},
                        {"id": "second", "kind": "applied_subsequent", "channel": "email", "due_at": _iso(-1),
                         "status": "draft", "body": "waits for the first"},
                        {"id": "done", "kind": "applied_first", "channel": "email", "due_at": _iso(-2),
                         "status": "sent"},
                    ]
                }
            },
        )
        session.add(job)
        session.flush()
        pat = Contact(company_id=co.id, full_name="Pat Quinn", email="pat@initech.com", metadata_json={})
        sam = Contact(company_id=co.id, full_name="Sam Rao", email="sam@initech.com", metadata_json={})
        rae = Contact(company_id=co.id, full_name="Rae Lin", email="rae@initech.com", metadata_json={})
        session.add_all([pat, sam, rae])
        session.flush()

        def sent(contact, days_ago, status=OutreachStatus.SENT):
            when = datetime.now(timezone.utc) - timedelta(days=days_ago)
            row = Outreach(
                contact_id=contact.id, job_id=job.id, channel=OutreachChannel.EMAIL,
                subject=f"Question for {contact.full_name}", body="Hi, first note", status=status,
                validation_notes={"sent_at": when.isoformat()},
            )
            session.add(row)
            session.flush()
            return row.id

        pat_sent = sent(pat, 8)   # nudge due
        sent(sam, 2)              # too soon
        sent(rae, 9)              # replied below
        sent(rae, 1, status=OutreachStatus.REPLIED)
        # Pat also has an unrelated draft that a nudge must not overwrite.
        other = Outreach(contact_id=pat.id, job_id=job.id, channel=OutreachChannel.EMAIL,
                         subject="other", body="keep me", status=OutreachStatus.DRAFT, validation_notes={})
        session.add(other)
        session.commit()
        return job.id, pat_sent, other.id


def test_due_lists_recent_application_followups_and_nudges():
    from openrole.agents.followup_queue import due_followups

    job_id, pat_sent, _ = _seed()
    out = due_followups()
    keys = {row["key"] for row in out["due"]}
    assert f"app:{job_id}:due" in keys
    assert f"nudge:{pat_sent}" in keys
    assert len(out["due"]) == 2  # lapsed, sent, too-soon and replied are not shown
    assert out["lapsed"] == 1
    assert out["upcoming"] == []  # the next items wait until "due" is sent or skipped
    app = next(r for r in out["due"] if r["type"] == "application")
    assert app["legacy_template"] is True
    # The application follow-up goes to the person already emailed about this job.
    assert app["to"] in {"pat@initech.com", "sam@initech.com", "rae@initech.com"}


def test_nudge_draft_is_its_own_row_and_mark_sent_clears_it(monkeypatch):
    from openrole.agents import followup_queue as fq

    job_id, pat_sent, other_id = _seed()

    def boom(**_):
        raise RuntimeError("no llm in tests")

    monkeypatch.setattr("openrole.llm.get_chat_model", boom)
    monkeypatch.setattr(
        "openrole.tools.candidate_profile.load_candidate_profile",
        lambda **_: {"name": "Nisarga Gondi", "resumes": []},
    )
    draft = fq.draft_nudge(pat_sent)
    assert draft["subject"].startswith("Re: ")
    assert draft["body"].startswith("Hi Pat,")
    with session_scope() as session:
        assert session.get(Outreach, other_id).body == "keep me"

    nudge = next(r for r in fq.due_followups()["due"] if r["type"] == "nudge")
    assert nudge["draft_id"] == draft["draft_id"]

    fq.mark_nudge(pat_sent, "sent", draft_id=draft["draft_id"])
    assert all(r["type"] != "nudge" for r in fq.due_followups()["due"])
    with session_scope() as session:
        assert session.get(Outreach, draft["draft_id"]).status == OutreachStatus.SENT


def test_mark_application_followup_sent_removes_it():
    from openrole.agents.followup_queue import due_followups, mark_application_followup

    job_id, _, _ = _seed()
    mark_application_followup(job_id, "due", "sent")
    items = [r.get("item_id") for r in due_followups()["due"] if r["type"] == "application"]
    assert items == ["second"]


def test_send_queue_hides_nudge_drafts():
    from openrole.api.routes.outreach_queue import outreach_queue

    job_id, pat_sent, other_id = _seed()
    with session_scope() as session:
        row = session.get(Outreach, other_id)
        row.validation_notes = {"kind": "nudge", "nudge_of": pat_sent}
        session.commit()
    ids = {d["id"] for g in outreach_queue()["jobs"] for d in g["drafts"]}
    assert other_id not in ids


def test_application_followups_stop_once_the_role_moves_past_applied():
    """NOSO offered "following up on my application" while he was in founder interviews."""
    from openrole.agents.followup_queue import due_followups

    job_id, _pat_sent, _ = _seed()
    with session_scope() as session:
        job = session.get(Job, job_id)
        job.status = JobStatus.INTERVIEWING
        raw = dict(job.raw_payload)
        items = list(raw["followups"]["items"])
        items.append({"id": "thanks", "kind": "interview_thankyou", "channel": "email", "due_at": _iso(-1),
                      "status": "draft", "body": "Thank you for the time today."})
        raw["followups"] = {"items": items}
        job.raw_payload = raw
        session.commit()
    out = due_followups()
    apps = [r for r in out["due"] if r["type"] == "application"]
    assert [r["item_id"] for r in apps] == ["thanks"]
    assert out["superseded"] == 4 and out["lapsed"] == 0


def _seed_reply(days_ago: int = 1, **extra_notes):
    _seed()
    with session_scope() as session:
        job = session.query(Job).one()
        kim = Contact(company_id=job.company_id, full_name="Kim Ortiz", email="kim@initech.com", metadata_json={})
        session.add(kim)
        session.flush()
        when = datetime.now(timezone.utc) - timedelta(days=days_ago)
        row = Outreach(contact_id=kim.id, job_id=job.id, channel=OutreachChannel.EMAIL, subject="ML at Initech",
                       body="Hi Kim, ...", status=OutreachStatus.REPLIED,
                       validation_notes={"sent_at": (when - timedelta(days=3)).isoformat(), "reply": {
                           "at": when.isoformat(), "subject": "Re: ML at Initech",
                           "snippet": "Happy to chat, can you send your resume?", "message_id": "m1",
                           "account": "me@school.edu"}, **extra_notes})
        session.add(row)
        session.commit()
        return row.id


def test_recent_reply_is_listed_first():
    from openrole.agents.followup_queue import due_followups

    rid = _seed_reply(days_ago=1)
    due = due_followups()["due"]
    assert due[0]["type"] == "reply" and due[0]["outreach_id"] == rid
    assert due[0]["reply_snippet"].startswith("Happy to chat") and due[0]["to"] == "kim@initech.com"


def test_old_answered_or_skipped_replies_are_not_listed():
    from openrole.agents.followup_queue import due_followups

    for kwargs in ({"days_ago": 30}, {"days_ago": 1, "reply_answered_at": "2026-12-01T00:00:00+00:00"},
                   {"days_ago": 1, "reply_skipped": True}):
        rid = _seed_reply(**kwargs)
        assert all(r.get("outreach_id") != rid for r in due_followups()["due"]), kwargs
        with session_scope() as session:  # reset for the next case
            for model in (Outreach, Contact, Job, Company):
                session.query(model).delete()
            session.commit()


def test_reply_draft_reads_their_email_and_flags_what_he_must_do(monkeypatch):
    from openrole.agents import followup_queue as fq

    rid = _seed_reply(days_ago=1)
    seen = {}

    class FakeModel:
        def invoke(self, messages):
            seen["prompt"] = messages[1].content
            return type("R", (), {"content": '{"body": "Hi Kim,\\n\\nThank you. My resume is attached, and I would '
                                             'be glad to talk. What times work for you? I can start [start date].'
                                             '\\n\\nThanks,\\nNisarga", "attach_resume": true}'})()

    monkeypatch.setattr("openrole.llm.get_chat_model", lambda **_kw: FakeModel())
    monkeypatch.setattr("openrole.agents.interview_prep.stage_email_text",
                        lambda rows, limit=1: {"m1": "Happy to chat, can you send your resume? https://cal.com/kim"})
    monkeypatch.setattr("openrole.tools.candidate_profile.load_candidate_profile",
                        lambda **_kw: {"name": "Nisarga Gondi", "graduation": "May 2027"})
    out = fq.draft_reply(rid)
    assert "can you send your resume" in seen["prompt"] and "cal.com" not in seen["prompt"]
    assert out["subject"] == "Re: ML at Initech"
    assert "Attach your resume in Gmail before sending." in out["voice_issues"]
    assert "Fill in the [bracketed] parts before sending." in out["voice_issues"]
    item = next(r for r in fq.due_followups()["due"] if r["type"] == "reply")
    assert item["draft_id"] == out["draft_id"] and item["body"].startswith("Hi Kim")

    fq.mark_reply(rid, "sent", draft_id=out["draft_id"])
    with session_scope() as session:
        assert session.get(Outreach, out["draft_id"]).status == OutreachStatus.SENT
    assert all(r["type"] != "reply" for r in fq.due_followups()["due"])
