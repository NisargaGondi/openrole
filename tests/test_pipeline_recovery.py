"""After a restart, recent cut-off preparations resume once; others wait for Retry."""

from __future__ import annotations

import os
import subprocess
from datetime import datetime, timedelta, timezone

from openrole.db.models import Company, Job, JobStatus
from openrole.db.repository import record_pipeline_attempt
from openrole.db.session import init_db, session_scope
from openrole.schemas.pipeline import PipelineOptions


def _dead_pid() -> int:
    proc = subprocess.Popen(["true"])
    proc.wait()
    return proc.pid


def _job(name: str, **attempt) -> str:
    with session_scope() as session:
        company = Company(name=name)
        session.add(company)
        session.flush()
        job = Job(company_id=company.id, title=f"{name} Engineer", description="x", status=JobStatus.DISCOVERED)
        session.add(job)
        session.flush()
        job_id = job.id
    opts = PipelineOptions.from_sse_flags(run_people=True, run_research=True, run_outreach=True, run_resume=False)
    record_pipeline_attempt(job_id, {
        "id": f"a-{name}", "step": "pipeline", "status": "running", "options": opts.model_dump(),
        "completed": ["persist_contacts"], "node": "batch_drafts",
        "started_at": datetime.now(timezone.utc).isoformat(), **attempt,
    }, new=True)
    return job_id


def test_recent_cut_off_preparation_resumes_once(monkeypatch):
    from openrole.api import pipeline_recovery as rec

    init_db()
    dead = _dead_pid()
    cut_off = _job("Cutoff", pid=dead)
    live = _job("Live", pid=os.getpid())
    legacy = _job("Legacy")
    old = _job("Old", pid=dead, started_at=(datetime.now(timezone.utc) - timedelta(hours=20)).isoformat())
    looped = _job("Looped", pid=dead, resumed_after_restart=True)

    calls = []

    def fake_ensure(job_id, opts, *, step, company, role, retry_attempt_id=None):
        calls.append((job_id, retry_attempt_id))
        record_pipeline_attempt(job_id, {"id": f"new-{job_id}", "step": step, "status": "running",
                                         "pid": os.getpid()}, new=True, replaces=retry_attempt_id)

    monkeypatch.setattr("openrole.api.pipeline_worker.ensure_pipeline_thread", fake_ensure)
    out = rec.recover_on_startup()
    assert calls == [(cut_off, "a-Cutoff")]
    assert [r["job_id"] for r in out["resumed"]] == [cut_off] and out["resumed"][0]["stage"] == "batch_drafts"
    why = {r["job_id"]: r["why"] for r in out["left"]}
    assert live not in why  # its process is alive: not stranded
    assert why[legacy] == "recorded before restart tracking"
    assert why[old] == "older than 12 hours"
    assert why[looped] == "already resumed once after a restart"
    with session_scope() as session:
        attempt = session.get(Job, cut_off).raw_payload["pipeline_attempt"]
    assert attempt["id"] == f"new-{cut_off}" and attempt["resumed_after_restart"] is True


def test_auto_resume_off_leaves_everything_for_retry(monkeypatch):
    from openrole.api import pipeline_recovery as rec

    init_db()
    job_id = _job("Cutoff", pid=_dead_pid())
    monkeypatch.setattr("openrole.api.pipeline_worker.ensure_pipeline_thread",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("must not resume")))
    out = rec.recover_on_startup(resume=False)
    assert out["resumed"] == [] and out["left"] == [{"job_id": job_id, "company": "Cutoff", "why": "auto-resume is off"}]


def test_job_page_shows_interrupted_only_when_the_owner_is_gone():
    from openrole.api.serialize import job_to_dict

    init_db()
    gone = _job("Gone", pid=_dead_pid())
    here = _job("Here", pid=os.getpid())
    with session_scope() as session:
        assert job_to_dict(session.get(Job, gone))["pipeline_attempt"]["status"] == "interrupted"
        assert job_to_dict(session.get(Job, here))["pipeline_attempt"]["status"] == "running"
