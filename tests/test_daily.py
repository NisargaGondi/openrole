"""Daily routine: steps are isolated, inbox is preview-only by default, nothing is sent."""

from __future__ import annotations

import pytest

import openrole.scheduler.daily as daily
from openrole.config import get_settings


@pytest.fixture
def stub_steps(monkeypatch):
    calls = []
    monkeypatch.setattr(daily, "_scout", lambda: calls.append("scout") or {"discovered": 40, "new_roles": 3})
    monkeypatch.setattr(daily, "_ready", lambda started: calls.append("ready") or {
        "count": 4, "new_count": 2, "held_count": 1, "roles": []})
    monkeypatch.setattr(daily, "_followups", lambda: calls.append("followups") or {"due_count": 5, "upcoming_count": 1})
    monkeypatch.setattr(daily, "_network", lambda: calls.append("network") or {"warm_added": 0})
    monkeypatch.setattr(daily, "_interviews", lambda: {"prepared": [], "pending": 0, "errors": []})
    return calls


def test_failed_step_does_not_stop_the_rest(monkeypatch, stub_steps):
    def broken():
        raise RuntimeError("Gmail access expired")

    monkeypatch.setattr(daily, "_inbox", broken)
    digest = daily.run_daily(notify=False)
    assert stub_steps == ["scout", "network", "ready", "followups"]
    assert digest["status"] == "partial"
    assert digest["steps"]["inbox"] == {"ok": False, "error": "RuntimeError: Gmail access expired",
                                        "seconds": digest["steps"]["inbox"]["seconds"]}
    assert digest["headline"] == "4 roles ready (2 new) · 5 follow-ups due · problem: inbox"
    assert daily.load_digests()[0]["run_id"] == digest["run_id"]


def test_inbox_is_preview_only_until_enabled(monkeypatch, stub_steps):
    seen = {}

    def fake_sync(*, apply, **_kw):
        seen["apply"] = apply
        return {"accounts": ["me@school.edu"], "replies": [{"contact": "Ana", "company": "Acme"}],
                "status_changes": [], "possible": [], "bounces": [], "linkedin_accepted": []}

    monkeypatch.setattr("openrole.agents.inbox_sync.sync_inbox", fake_sync)
    monkeypatch.setattr("openrole.integrations.gmail_reader.connected_accounts",
                        lambda: [{"label": "cmu", "email": "me@school.edu"}])
    digest = daily.run_daily(skip_scout=True, notify=False)
    assert seen["apply"] is False and digest["steps"]["inbox"]["applied"] is False
    assert "1 replies, 0 status updates to confirm" in digest["headline"]
    assert "scout" not in digest["steps"]

    monkeypatch.setenv("DAILY_INBOX_SYNC", "true")
    get_settings.cache_clear()
    daily.run_daily(skip_scout=True, notify=False)
    assert seen["apply"] is True


def test_no_mailbox_is_reported_not_failed(monkeypatch, stub_steps):
    monkeypatch.setattr("openrole.integrations.gmail_reader.connected_accounts", lambda: [])
    digest = daily.run_daily(skip_scout=True, notify=False)
    assert digest["steps"]["inbox"]["ok"] is True and "No mailbox" in digest["steps"]["inbox"]["skipped"]
    assert digest["status"] == "done"


def test_second_run_while_one_is_running_is_skipped(stub_steps):
    import fcntl

    path = daily._lock_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w") as held:
        fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
        assert daily.run_daily(notify=False) == {"skipped": "A daily run is already in progress."}
    assert stub_steps == []


def test_scheduled_scout_never_prepares_drafts_by_default(monkeypatch):
    """AUTOPILOT_AFTER_SCOUT stays off: the morning run finds and reads only."""
    import openrole.scheduler.runner as runner

    class Report:
        def to_dict(self):
            return {"discovered": 1, "ingested_new": 0, "errors": []}

    monkeypatch.setattr(runner, "run_job_scout", lambda **_kw: Report())
    monkeypatch.setattr(runner, "run_autopilot_blocking", lambda **_kw: pytest.fail("Autopilot must not run"))
    assert daily._scout()["autopilot_ran"] is False


def test_real_ready_and_followup_steps_run_on_a_fresh_database(monkeypatch):
    from openrole.db.session import init_db

    init_db()
    monkeypatch.setattr("openrole.integrations.gmail_reader.connected_accounts", lambda: [])
    digest = daily.run_daily(skip_scout=True, notify=False)
    assert digest["status"] == "done", digest["steps"]
    assert digest["steps"]["ready"]["count"] == 0 and digest["steps"]["followups"]["due_count"] == 0


def test_network_step_finds_warm_contacts_for_new_applications(monkeypatch):
    """Applied roles get recruiters and alumni found and drafted once; unverified contacts are rechecked."""
    from openrole.db.models import Company, Contact, Job, JobStatus, Outreach, OutreachChannel, OutreachStatus
    from openrole.db.session import init_db, session_scope

    init_db()
    with session_scope() as s:
        c = Company(name="Acme", domain="acme.com")
        s.add(c)
        s.flush()
        job = Job(company_id=c.id, title="ML Engineer", description="x", status=JobStatus.APPLIED)
        s.add(job)
        s.flush()
        old = Contact(company_id=c.id, full_name="Old Timer", metadata_json={"employment_status": "unknown"})
        s.add(old)
        s.flush()
        s.add(Outreach(contact_id=old.id, job_id=job.id, channel=OutreachChannel.EMAIL, body="hi",
                       status=OutreachStatus.DRAFT, validation_notes={}))
        job_id = job.id

    def search(query, **_kw):
        if "Old Timer" in query:
            return [{"title": "Old Timer - Engineer at Initech | LinkedIn", "url": "https://www.linkedin.com/in/ot",
                     "content": "Engineer at Initech (Mar 2024 to present)"}]
        if "university recruiter" in query:
            return [{"title": "Uma Vale - University Recruiter at Acme | LinkedIn",
                     "url": "https://www.linkedin.com/in/uma", "content": "University Recruiter at Acme"}]
        return []

    monkeypatch.setattr("openrole.tools.web_search.search_web", search)
    monkeypatch.setattr("openrole.tools.web_search.is_configured", lambda: True)
    drafted = []
    monkeypatch.setattr("openrole.agents.warm_contacts.research_and_draft",
                        lambda jid, ids: drafted.append((jid, len(ids))) or len(ids) * 2)
    cleanups = []
    monkeypatch.setattr("openrole.agents.draft_cleanup.relint_sibling_repeats", lambda: {"cleared": 1, "kept": 0})
    monkeypatch.setattr("openrole.agents.draft_cleanup.clean_flagged_drafts",
                        lambda **kw: cleanups.append(kw["max_pairs"]) or {"improved": 2, "unchanged": 1})

    out = daily._network()
    assert cleanups == [20] and out["drafts_fixed"] == 3 and out["drafts_still_flagged"] == 1
    assert out["warm_added"] == 1 and out["warm_drafted"] == 2 and drafted == [(job_id, 1)]
    assert out["warm_people"] == [{"company": "Acme", "name": "Uma Vale", "why": "University recruiter"}]
    assert out["rechecked"] == 1 and out["departed"] == 1
    # Second morning: the company was searched and the contact checked, so nothing repeats.
    again = daily._network()
    assert again["companies"] == 0 and "rechecked" not in again
    digest = {"steps": {"network": {"ok": True, **out}}}
    assert daily.headline(digest) == "1 new recruiter/alumni contact (2 drafts) · 3 flagged drafts fixed"



def test_interviews_step_prepares_new_stages(monkeypatch):
    calls = []
    monkeypatch.setattr("openrole.agents.interview_prep.jobs_needing_prep", lambda: [
        {"job_id": "j1", "company": "NOSO", "title": "AI Engineer", "stage": "Founder interviews", "latest_at": "x"},
        {"job_id": "j2", "company": "Acme", "title": "ML", "stage": "Take-home", "latest_at": "w"},
        {"job_id": "j3", "company": "Late", "title": "ML", "stage": "Onsite", "latest_at": "v"},
    ])

    def prep(job_id):
        calls.append(job_id)
        if job_id == "j2":
            raise RuntimeError("no description")
        return {"extra": {"next_stage": "Founder interviews"}}

    monkeypatch.setattr("openrole.agents.interview_prep.interview_prep_for_job", prep)
    out = daily._interviews()
    assert calls == ["j1", "j2"] and out["pending"] == 2
    assert [r["company"] for r in out["prepared"]] == ["NOSO"]
    assert out["errors"] == ["Acme: RuntimeError: no description"]
    digest = {"steps": {"interviews": {"ok": True, **out}, "followups": {"ok": True, "due_count": 1}}}
    assert daily.headline(digest) == "Interview prep ready: NOSO · 1 follow-ups due"


def test_headline_leads_with_people_who_replied():
    digest = {"steps": {"followups": {"ok": True, "due_count": 4, "reply_count": 1},
                        "ready": {"ok": True, "count": 3}}}
    assert daily.headline(digest) == "Answer 1 person who replied · 3 roles ready · 3 follow-ups due"
