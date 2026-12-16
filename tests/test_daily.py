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
    assert digest["headline"] == "4 strong matches to prepare (2 new) · 5 follow-ups due · problem: inbox"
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
    assert daily.headline(digest) == "Answer 1 person who replied · 3 strong matches to prepare · 3 follow-ups due"


# ---------------------------------------------------------------- sleep, network, catch-up

import os  # noqa: E402
import sys  # noqa: E402
from datetime import datetime, timezone  # noqa: E402

REAL_STAY_AWAKE = daily._stay_awake  # captured before conftest swaps in a no-op
NOON_UTC = datetime(2026, 12, 12, 12, 0).astimezone().astimezone(timezone.utc)  # local noon


def _scheduled_at_1111(monkeypatch):
    monkeypatch.setattr(daily, "schedule_status", lambda: {"installed": True, "time": "11:11"})
    monkeypatch.setattr(daily, "_now", lambda: NOON_UTC)


def test_dropped_connection_is_retried_in_the_run(monkeypatch, stub_steps):
    calls = []

    def flaky():
        calls.append(1)
        if len(calls) == 1:
            raise ConnectionError("('Connection aborted.', ConnectionResetError(54, 'reset by peer'))")
        return {"reply_count": 2}

    monkeypatch.setattr(daily, "_inbox", flaky)
    digest = daily.run_daily(notify=False)
    assert len(calls) == 2 and digest["status"] == "done"
    assert digest["steps"]["inbox"]["ok"] is True and digest["steps"]["inbox"]["retries"] == 1


def test_other_errors_are_not_retried(monkeypatch, stub_steps):
    calls = []
    def expired():
        calls.append(1)
        raise RuntimeError("invalid_grant")

    monkeypatch.setattr(daily, "_inbox", expired)
    assert daily.run_daily(notify=False)["status"] == "partial"
    assert len(calls) == 1


def test_no_internet_leaves_online_steps_for_catch_up(monkeypatch, stub_steps):
    monkeypatch.setattr(daily, "wait_for_network", lambda *_a, **_k: False)
    monkeypatch.setattr(daily, "_inbox", lambda: pytest.fail("needs the internet"))
    digest = daily.run_daily(notify=False)
    assert stub_steps == ["ready", "followups"] and digest["status"] == "partial"
    for name in ("scout", "inbox", "interviews", "network"):
        step = digest["steps"][name]
        assert step["ok"] is False and "No internet" in step["error"]


def test_catch_up_reruns_only_what_failed_into_the_same_digest(monkeypatch, stub_steps):
    _scheduled_at_1111(monkeypatch)
    calls = []

    def asleep_then_awake():
        calls.append(1)
        if len(calls) <= 3:  # the run's first try and both retries
            raise ConnectionError("('Connection aborted.', ConnectionResetError(54))")
        return {"reply_count": 1}

    monkeypatch.setattr(daily, "_inbox", asleep_then_awake)
    first = daily.run_daily(notify=False)
    assert first["status"] == "partial" and len(calls) == 3
    stub_steps.clear()

    again = daily.catch_up(notify=False)
    assert again["run_id"] == first["run_id"] and again["status"] == "done"
    assert stub_steps == ["ready", "followups"]  # Scout and networking worked: not run again
    assert again["catch_up_tries"] == 1 and again["catch_ups"][0]["steps"] == ["inbox"]
    assert len(daily.load_digests()) == 1
    assert daily.catch_up(notify=False) == {"skipped": "Today's routine already finished."}


def test_catch_up_runs_a_missed_day_only_after_its_time(monkeypatch, stub_steps):
    _scheduled_at_1111(monkeypatch)
    monkeypatch.setattr(daily, "_inbox", lambda: {"reply_count": 0})
    early = datetime(2026, 12, 12, 9, 0).astimezone()
    assert daily.catch_up(notify=False, now=early) == {"skipped": "Before today's 11:11 run."}
    assert stub_steps == []

    missed = daily.catch_up(notify=False)
    assert missed["trigger"] == "catch-up" and missed["status"] == "done"
    assert stub_steps == ["scout", "network", "ready", "followups"]


def test_catch_up_stops_after_three_tries(monkeypatch, stub_steps):
    _scheduled_at_1111(monkeypatch)
    def expired():
        raise RuntimeError("invalid_grant")

    monkeypatch.setattr(daily, "_inbox", expired)
    daily.run_daily(notify=False)
    for _ in range(daily.CATCH_UP_TRIES):
        assert daily.catch_up(notify=False)["status"] == "partial"
    assert daily.catch_up(notify=False)["skipped"].startswith("Tried 3 times today")


def test_run_holds_the_mac_awake_until_it_ends(monkeypatch, stub_steps):
    events = []

    class Hold:
        def terminate(self):
            events.append("released")

    monkeypatch.setattr(daily, "_stay_awake", lambda: events.append("held") or Hold())
    monkeypatch.setattr(daily, "_inbox", lambda: events.append("inbox") or {})
    daily.run_daily(notify=False)
    assert events[0] == "held" and "inbox" in events and events[-1] == "released"


def test_stay_awake_is_caffeinate_tied_to_this_process(monkeypatch):
    seen = []
    monkeypatch.setattr(daily.sys, "platform", "darwin")
    monkeypatch.setattr(daily, "_CAFFEINATE", sys.executable)
    monkeypatch.setattr(daily.subprocess, "Popen", lambda args, **_kw: seen.append(args) or "hold")
    assert REAL_STAY_AWAKE() == "hold"
    assert seen == [[sys.executable, "-i", "-s", "-w", str(os.getpid())]]
