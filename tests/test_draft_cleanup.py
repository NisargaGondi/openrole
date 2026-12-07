"""Flagged drafts are rewritten one company at a time and kept only when better."""

from __future__ import annotations

from openrole.agents import draft_cleanup as dc
from openrole.db.models import Company, Contact, Job, JobStatus, Outreach, OutreachChannel, OutreachStatus
from openrole.db.session import init_db, session_scope


def _seed():
    init_db()
    with session_scope() as s:
        c = Company(name="Acme", domain="acme.com")
        s.add(c)
        s.flush()
        job = Job(company_id=c.id, title="ML Engineer", description="x", status=JobStatus.APPLIED)
        s.add(job)
        s.flush()
        people = [Contact(company_id=c.id, full_name=n, research_brief={"x": 1}, metadata_json={})
                  for n in ("Ann", "Ben", "Cat", "Dan")]
        s.add_all(people)
        s.flush()
        repeat = ["Repeats a sentence used for a colleague at the same company (\"i'm finishing…\"). Rephrase."]
        rows = {
            "ann": Outreach(contact_id=people[0].id, job_id=job.id, channel=OutreachChannel.EMAIL, subject="s",
                            body="ann old", status=OutreachStatus.DRAFT, validation_notes={"voice_issues": repeat}),
            "ann_li": Outreach(contact_id=people[0].id, job_id=job.id, channel=OutreachChannel.LINKEDIN,
                               body="ann li", status=OutreachStatus.DRAFT, validation_notes={"voice_issues": []}),
            "ben": Outreach(contact_id=people[1].id, job_id=job.id, channel=OutreachChannel.EMAIL, subject="s",
                            body="ben old", status=OutreachStatus.DRAFT,
                            validation_notes={"voice_issues": ["Too long: 104 words, keep it under 100."]}),
            # He edited this one: never touched.
            "cat": Outreach(contact_id=people[2].id, job_id=job.id, channel=OutreachChannel.EMAIL, subject="s",
                            body="cat mine", status=OutreachStatus.DRAFT,
                            validation_notes={"voice_issues": ["x"], "edited_by_candidate": True}),
            "dan": Outreach(contact_id=people[3].id, job_id=job.id, channel=OutreachChannel.EMAIL, subject="s",
                            body="dan sent", status=OutreachStatus.SENT, validation_notes={"voice_issues": []}),
        }
        s.add_all(rows.values())
        s.flush()
        return {k: v.id for k, v in rows.items()}, {p.full_name: p.id for p in people}


def test_cleanup_keeps_only_improvements(monkeypatch):
    ids, people = _seed()
    monkeypatch.setattr(dc, "load_candidate_profile", lambda: {}, raising=False)
    monkeypatch.setattr("openrole.tools.candidate_profile.load_candidate_profile", lambda: {})
    calls = []

    def writer(*, contact, sibling_bodies, revision_feedback, **_kw):
        calls.append((contact.full_name, sorted(sibling_bodies), revision_feedback))
        if contact.full_name == "Ann":
            return {"email": {"subject": "new", "body": "ann new"}, "linkedin": {"body": "li new"},
                    "lint": {"email": [], "linkedin": []}}
        # Ben's rewrite is no better: the old draft stays.
        return {"email": {"subject": "b", "body": "ben new"}, "lint": {"email": ["Too long: 120 words"]}}

    assert [len(p) for _c, p in dc.flagged_pairs()] == [2]
    out = dc.clean_flagged_drafts(writer=writer, workers=1)
    assert out == {"companies": 1, "pairs": 2, "improved": 1, "unchanged": 1, "failed": 0}
    assert {c[0] for c in calls} == {"Ann", "Ben"}
    ann_call = next(c for c in calls if c[0] == "Ann")
    assert "dan sent" in ann_call[1] and "Repeats a sentence" in ann_call[2]
    with session_scope() as s:
        ann = s.get(Outreach, ids["ann"])
        assert (ann.subject, ann.body) == ("new", "ann new")
        assert ann.validation_notes["voice_issues"] == [] and ann.validation_notes["needs_review"] is False
        assert ann.validation_notes["rewritten_by"] == "draft_cleanup"
        assert s.get(Outreach, ids["ann_li"]).body == "ann li"  # the clean LinkedIn note is not touched
        assert s.get(Outreach, ids["ben"]).body == "ben old"
        assert s.get(Outreach, ids["cat"]).body == "cat mine"
    assert [len(p) for _c, p in dc.flagged_pairs()] == [1]  # only Ben is still flagged


def test_relint_clears_repeat_flags_that_were_only_the_role_title():
    init_db()
    title = "Research Engineer, Cybersecurity RL"
    flag = ["Repeats a sentence used for a colleague at the same company (\"i applied to the research…\"). Rephrase."]
    with session_scope() as s:
        c = Company(name="Anthropic", domain="anthropic.com")
        s.add(c)
        s.flush()
        job = Job(company_id=c.id, title=title, description="x", status=JobStatus.APPLIED)
        s.add(job)
        s.flush()
        people = [Contact(company_id=c.id, full_name=n, metadata_json={}) for n in ("Ann", "Ben", "Cat", "Dan")]
        s.add_all(people)
        s.flush()
        copied = "I built an eval harness for agent tool use and cut regressions in half across releases"
        bodies = {
            "Ann": f"Hi Ann,\n\nMy CMU capstone is why I applied to the {title} role.\n\nWho should I talk to?",
            "Ben": f"Hi Ben,\n\nYour red-teaming papers made me apply to the {title} role last week.\n\nAny advice?",
            "Cat": f"Hi Cat,\n\n{copied}.\n\nWhat matters most here?",
            "Dan": f"Hi Dan,\n\n{copied}.\n\nWho owns hiring?",
        }
        rows = {}
        for p in people:
            rows[p.full_name] = Outreach(contact_id=p.id, job_id=job.id, channel=OutreachChannel.EMAIL, subject="s",
                                         body=bodies[p.full_name], status=OutreachStatus.DRAFT,
                                         validation_notes={"voice_issues": list(flag), "needs_review": True})
        s.add_all(rows.values())
        s.flush()
        ids = {k: v.id for k, v in rows.items()}

    assert dc.relint_sibling_repeats() == {"cleared": 2, "kept": 2}
    with session_scope() as s:
        notes = {k: s.get(Outreach, v).validation_notes for k, v in ids.items()}
    assert notes["Ann"]["voice_issues"] == [] and notes["Ann"]["needs_review"] is False
    assert notes["Ben"]["voice_issues"] == []
    assert notes["Cat"]["voice_issues"] == flag and notes["Dan"]["voice_issues"] == flag
