"""Batch rewrite of old-template drafts picks only the right people."""

from __future__ import annotations

from openrole.db.models import Company, Contact, Job, JobStatus, Outreach, OutreachChannel, OutreachStatus
from openrole.db.session import init_db, session_scope


def _seed():
    init_db()
    with session_scope() as s:
        co = Company(name="Initech", domain="initech.com")
        s.add(co)
        s.flush()
        hi = Job(company_id=co.id, title="ML Eng", description="x", status=JobStatus.DISCOVERED,
                 raw_payload={"evaluation": {"score": 4.4}})
        lo = Job(company_id=co.id, title="SWE", description="x", status=JobStatus.DISCOVERED,
                 raw_payload={"evaluation": {"score": 3.8}})
        dead = Job(company_id=co.id, title="Old", description="x", status=JobStatus.ARCHIVED, raw_payload={})
        s.add_all([hi, lo, dead])
        s.flush()
        people = {n: Contact(company_id=co.id, full_name=n, metadata_json={}) for n in
                  ("legacy", "voiced", "edited", "contacted", "unverified", "nudge", "archived", "low")}
        people["unverified"].metadata_json = {"employment_status": "unverified"}
        s.add_all(people.values())
        s.flush()

        def draft(p, job, notes, status=OutreachStatus.DRAFT):
            s.add(Outreach(contact_id=people[p].id, job_id=job.id, channel=OutreachChannel.EMAIL,
                           body="b", status=status, validation_notes=notes))

        draft("legacy", hi, {})
        draft("low", lo, {})
        draft("voiced", hi, {"voice_issues": []})
        draft("edited", hi, {"edited_by_candidate": True})
        draft("contacted", hi, {})
        draft("contacted", lo, {"voice_issues": []}, status=OutreachStatus.SENT)
        draft("unverified", hi, {})
        draft("nudge", hi, {"kind": "nudge"})
        draft("archived", dead, {})
        s.commit()
        return {n: c.id for n, c in people.items()}, hi.id, lo.id


def test_legacy_pairs_skip_contacted_unverified_edited_and_sort_by_fit():
    from openrole.agents.outreach_refresh import legacy_pairs

    ids, hi, lo = _seed()
    with session_scope() as s:
        pairs = legacy_pairs(s)
    assert pairs == [(ids["legacy"], hi), (ids["low"], lo)]


def test_start_runs_in_background_and_counts(monkeypatch):
    import time

    from openrole.agents import outreach_refresh as orf

    _seed()
    monkeypatch.setattr(orf, "_rewrite_one", lambda c, j, p: 2)
    monkeypatch.setattr("openrole.tools.candidate_profile.load_candidate_profile", lambda **_: {})
    st = orf.start_legacy_rewrite()
    assert st["total"] == 2
    for _ in range(50):
        if not orf.legacy_rewrite_status()["running"]:
            break
        time.sleep(0.05)
    st = orf.legacy_rewrite_status()
    assert st["done"] == 2 and st["drafts"] == 4 and st["failed"] == 0
