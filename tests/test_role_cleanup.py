"""Scout keeps the Discovered board to roles that fit him, as one undoable batch per run."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from openrole.agents import role_cleanup
from openrole.db.models import Company, Job, JobStatus
from openrole.db.session import init_db, session_scope

NOW = datetime(2026, 12, 12, 12, 0, tzinfo=timezone.utc)


def _row(**kw) -> dict:
    row = {
        "id": "j",
        "status": "discovered",
        "shortlist_status": "needs_evidence",
        "scout_score": 70,
        "created_at": NOW.isoformat(),
        "posted_at": None,
        "pipeline": {},
    }
    return {**row, **kw}


def _days_ago(days: int) -> str:
    return (NOW - timedelta(days=days)).isoformat()


def test_archive_reasons():
    reason = role_cleanup.archive_reason
    assert (
        reason(_row(shortlist_status="ineligible", fit_reject_reason="PhD required"), NOW)
        == "ruled out: PhD required"
    )
    assert reason(_row(shortlist_status="stretch"), NOW) == "too senior"
    assert reason(_row(scout_score=35), NOW) == "off target: relevance 35"
    assert reason(_row(created_at=_days_ago(60), scout_score=45), NOW).startswith(
        "old + weak match"
    )
    # Kept: shortlisted (even with low relevance), recent, still posted recently, or a strong match.
    assert reason(_row(shortlist_status="shortlist", scout_score=10), NOW) is None
    assert reason(_row(created_at=_days_ago(20), scout_score=45), NOW) is None
    assert (
        reason(_row(created_at=_days_ago(60), posted_at=_days_ago(10), scout_score=45), NOW) is None
    )
    assert reason(_row(created_at=_days_ago(60), scout_score=55), NOW) is None
    # Never touched: work started, or not on the Discovered board.
    assert reason(_row(shortlist_status="ineligible", draft_count=2), NOW) is None
    assert reason(_row(shortlist_status="ineligible", pipeline={"apply": "done"}), NOW) is None
    assert reason(_row(shortlist_status="ineligible", status="applied"), NOW) is None


def test_one_year_short_stays_as_a_reach_role(monkeypatch):
    monkeypatch.setattr(role_cleanup, "is_reach", lambda job_id: job_id == "reach")
    rows = [
        _row(id="reach", shortlist_status="stretch"),
        _row(id="senior", shortlist_status="stretch"),
        _row(id="hard-rule", shortlist_status="stretch", fit_reject_reason="Senior title"),
    ]
    monkeypatch.setattr(role_cleanup, "list_rows", lambda: rows)
    picked = role_cleanup.plan_archive(now=NOW)
    # Scout's own hard rule already found it too senior: no reach exception for that one.
    assert [row["id"] for row, _ in picked] == ["senior", "hard-rule"]


def _job(name: str, status: JobStatus = JobStatus.DISCOVERED) -> str:
    with session_scope() as session:
        company = Company(name=name)
        session.add(company)
        session.flush()
        job = Job(company_id=company.id, title=f"{name} Engineer", description="x", status=status)
        session.add(job)
        session.flush()
        return job.id


def test_auto_clean_archives_one_batch_that_undo_restores(monkeypatch):
    init_db()
    off, keep, applied = _job("Off"), _job("Keep"), _job("Applied", JobStatus.APPLIED)
    rows = [
        _row(id=off, scout_score=20),
        _row(id=keep, shortlist_status="shortlist"),
        _row(id=applied, scout_score=20),
    ]
    monkeypatch.setattr(role_cleanup, "list_rows", lambda: rows)

    result = role_cleanup.auto_clean(now=NOW)

    assert result == {
        "archived": 1,
        "batch": "auto-20261212-120000",
        "by_reason": {"off target": 1},
    }
    with session_scope() as session:
        archived = session.get(Job, off)
        assert archived.status == JobStatus.ARCHIVED
        assert archived.raw_payload["archived"]["reason"] == "off target: relevance 20"
        assert session.get(Job, keep).status == JobStatus.DISCOVERED
        assert session.get(Job, applied).status == JobStatus.APPLIED

    assert role_cleanup.undo_batch("auto-20261212-120000") == 1
    with session_scope() as session:
        restored = session.get(Job, off)
        assert restored.status == JobStatus.DISCOVERED and "archived" not in restored.raw_payload


def test_nothing_to_clean_reports_no_batch(monkeypatch):
    init_db()
    monkeypatch.setattr(
        role_cleanup, "list_rows", lambda: [_row(id=_job("Fine"), shortlist_status="shortlist")]
    )
    assert role_cleanup.auto_clean(now=NOW) == {"archived": 0, "batch": None, "by_reason": {}}


def test_scout_run_cleans_up_after_itself(monkeypatch):
    from openrole.agents import job_scout
    from openrole.config import clear_settings_cache

    init_db()
    calls = []

    def fake_clean():
        calls.append(1)
        return {"archived": 3, "batch": "auto-x", "by_reason": {"too senior": 3}}

    monkeypatch.setattr(role_cleanup, "auto_clean", fake_clean)
    monkeypatch.setattr(job_scout, "load_scout_context", lambda **_: {})
    monkeypatch.setattr(job_scout.jobspy_client, "search_jobs_bounded", lambda **_: [])
    kwargs = dict(
        search_terms=["software engineer"],
        min_score=0,
        include_ats_boards=False,
        include_career_sites=False,
        include_handshake=False,
        include_tavily=False,
        sync_notion=False,
        sync_sheets=False,
        require_opt_mention=False,
    )

    job_scout.run_job_scout(**kwargs)
    assert calls == []  # off in this run's settings

    monkeypatch.setenv("SCOUT_AUTO_CLEAN", "true")
    clear_settings_cache()
    report = job_scout.run_job_scout(**kwargs)
    assert calls == [1]
    assert any("Archived 3 role(s)" in w and "--undo auto-x" in w for w in report.warnings)

    job_scout.run_job_scout(**kwargs, dry_run=True)
    assert calls == [1]  # dry runs change nothing
