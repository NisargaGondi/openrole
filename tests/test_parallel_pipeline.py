"""Dec 2026 revamp: branches run concurrently, stream sub-steps, and always finalize."""

from __future__ import annotations

import time

import pytest

import openrole.db.session as db_session
from openrole.db.models import Company, Contact, Job
from openrole.db.session import init_db, session_scope
from openrole.schemas.pipeline import PipelineOptions


@pytest.fixture()
def seeded(tmp_path, monkeypatch):
    db_session._engine = None
    db_session._SessionLocal = None
    from openrole.config import get_settings

    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'p.db'}")
    monkeypatch.setenv("OBSIDIAN_VAULT_SYNC", "false")
    get_settings.cache_clear()
    init_db()
    with session_scope() as session:
        co = Company(name="Acme", domain="acme.com")
        session.add(co)
        session.flush()
        job = Job(company_id=co.id, title="ML Engineer", description="Python, PyTorch.")
        session.add(job)
        session.flush()
        contact = Contact(
            company_id=co.id,
            full_name="Pat Lee",
            title="Engineering Manager",
            email="pat@acme.com",
            priority_rank=1,
            research_brief={"suggested_hook": "ML platform work"},
            metadata_json={"source_job_id": job.id, "tier": "hiring_manager"},
        )
        session.add(contact)
        session.commit()
        return job.id, contact.id


def _slow(seconds: float, payload: dict):
    def _fn(_state):
        time.sleep(seconds)
        return dict(payload)

    return _fn


def test_people_and_resume_branches_overlap(seeded, monkeypatch):
    job_id, _contact_id = seeded
    from openrole.graph import branches
    from openrole.graph.pipeline_runner import stream_pipeline_updates

    monkeypatch.setitem(
        branches._PEOPLE_STEPS,
        "batch_research",
        (_slow(0.6, {"pipeline_stage": "research_complete", "stages_completed": ["batch_research"]}),
         branches._PEOPLE_STEPS["batch_research"][1]),
    )
    monkeypatch.setitem(
        branches._PEOPLE_STEPS,
        "batch_drafts",
        (_slow(0.6, {"outreach_drafts": [{"id": "d1"}], "stages_completed": ["batch_drafts"]}),
         branches._PEOPLE_STEPS["batch_drafts"][1]),
    )
    monkeypatch.setattr(
        branches,
        "optimize_resume_node",
        _slow(1.2, {"resume_report": {"match_score": 82}, "stages_completed": ["optimize_resume"]}),
    )

    opts = PipelineOptions(
        run_liveness=False,
        run_evaluate=False,
        run_people=False,
        run_research=True,
        run_outreach=True,
        run_resume=True,
        research_limit=1,
    )
    started = time.perf_counter()
    nodes = [name for name, _update in stream_pipeline_updates(job_id=job_id, options=opts)]
    elapsed = time.perf_counter() - started

    # Sequential would be 0.6 + 0.6 + 1.2 = 2.4 s; overlapped ≈ 1.2 s.
    assert elapsed < 2.0, f"branches did not overlap ({elapsed:.2f}s)"
    for step in ("prepare_outreach", "batch_research", "batch_drafts", "optimize_resume"):
        assert step in nodes, f"sub-step {step} was not streamed: {nodes}"
    assert nodes.count("join") == 1
    assert "finalize" in nodes


def test_single_stage_run_reaches_finalize_without_interrupt(seeded, monkeypatch):
    job_id, _contact_id = seeded
    from openrole.graph import branches
    from openrole.graph.pipeline_runner import run_pipeline_until_pause

    monkeypatch.setitem(
        branches._PEOPLE_STEPS,
        "batch_drafts",
        (_slow(0.0, {"outreach_drafts": [{"id": "d1"}], "stages_completed": ["batch_drafts"]}),
         branches._PEOPLE_STEPS["batch_drafts"][1]),
    )
    opts = PipelineOptions.from_sse_flags(
        run_people=False,
        run_research=False,
        run_outreach=True,
        run_resume=False,
    )
    result = run_pipeline_until_pause(job_id=job_id, options=opts)
    assert not result.interrupted
    assert result.state.get("pipeline_stage") == "complete"
    assert "people_branch" in (result.state.get("stages_completed") or [])

    from openrole.db.models import Job as JobModel

    with session_scope() as session:
        job = session.get(JobModel, job_id)
        runs = (job.raw_payload or {}).get("pipeline_runs") or (job.raw_payload or {}).get("pipeline_run")
        assert runs, "finalize did not persist run metadata"


def test_qualify_block_skips_branches(seeded):
    from openrole.graph.routing import route_after_evaluate

    state = {
        "job_id": "x",
        "qualify_block": True,
        "pipeline_options": PipelineOptions.full_run().to_state_dict(),
    }
    assert route_after_evaluate(state) == "finalize"


def test_saved_hard_stops_block_ui_runs(seeded):
    """Runs that skip qualification still honor a saved evaluation's hard stops."""
    job_id, _ = seeded
    from openrole.db.models import Job as JobModel
    from openrole.graph.pipeline_runner import run_pipeline_until_pause

    with session_scope() as session:
        job = session.get(JobModel, job_id)
        job.raw_payload = {"evaluation": {"score": 2.1, "hard_stops": ["Requires U.S. citizenship"]}}
        session.commit()
    opts = PipelineOptions.from_sse_flags(run_people=True, run_research=True, run_outreach=True, run_resume=True)
    result = run_pipeline_until_pause(job_id=job_id, options=opts)
    stages = result.state.get("stages_completed") or []
    assert "people_branch" not in stages and "resume_branch" not in stages
    assert any("hard stops" in w for w in result.state.get("warnings") or [])
    override = opts.model_copy(update={"override_hard_stops": True, "run_people": False,
                                       "run_research": False, "run_outreach": False})
    result = run_pipeline_until_pause(job_id=job_id, options=override)
    assert "resume_branch" in (result.state.get("stages_completed") or [])


def test_already_contacted_people_are_not_redrafted(seeded):
    job_id, contact_id = seeded
    from openrole.db.models import Outreach, OutreachChannel, OutreachStatus
    from openrole.graph.nodes.people import prepare_outreach_node

    with session_scope() as session:
        session.add(Outreach(contact_id=contact_id, job_id=job_id, channel=OutreachChannel.EMAIL,
                             subject="s", body="b", status=OutreachStatus.SENT))
        session.commit()
    out = prepare_outreach_node({"job_id": job_id, "pipeline_options": PipelineOptions().to_state_dict()})
    assert out["contact_ids"] == []
    assert any("already contacted" in w for w in out.get("warnings") or [])


def test_application_package_ignores_cached_questions_if_scrape_misses(seeded, monkeypatch):
    from openrole.agents import greenhouse_fill
    from openrole.agents.apply_package import prepare_application_package
    from openrole.tools import apply_url_resolver

    job_id, _ = seeded
    url = "https://jobs.example.com/apply/1"
    monkeypatch.setattr(apply_url_resolver, "resolve_and_persist_job_apply_url", lambda *a, **kw: {"apply_url": url})
    monkeypatch.setattr(greenhouse_fill, "scrape_application_form", lambda **kw: {
        "opened": False, "status": "no_form", "questions": ["Old question"],
    })
    result = prepare_application_package(job_id)
    assert result["ready"] is False
    assert result["steps"] == ["apply_url"]
    with session_scope() as session:
        job = session.get(Job, job_id)
        assert job.raw_payload["application_package"] == result
        assert "application_draft" not in job.raw_payload


def test_payload_writer_preserves_a_branch_saved_after_its_initial_read(seeded):
    from openrole.db.repository import save_job_interview_prep, save_job_liveness

    job_id, _ = seeded
    with session_scope() as stale_session:
        stale_job = stale_session.get(Job, job_id)
        with session_scope() as fresh_session:
            save_job_liveness(fresh_session, job_id=job_id, liveness={"status": "active"})
        assert not (stale_job.raw_payload or {}).get("liveness")
        save_job_interview_prep(stale_session, job_id=job_id, interview_prep={"notes": "prepare"})
    with session_scope() as session:
        raw = session.get(Job, job_id).raw_payload
        assert raw["liveness"] == {"status": "active"}
        assert raw["interview_prep"] == {"notes": "prepare"}


def test_worker_totals_come_from_the_stream_not_only_the_checkpoint():
    from openrole.api.pipeline_worker import _accumulate, real_warnings

    acc = {"contact_count": 0, "drafts": 0, "warnings": [], "errors": [], "stop_reason": None, "stage_timings": {}}
    # A live sub-step event and the branch summary that repeats it.
    _accumulate(acc, "batch_drafts", {"outreach_drafts": [1, 2], "contact_count": 2})
    _accumulate(acc, "people_branch", {"_streamed": True, "outreach_drafts": [1, 2], "contact_count": 2,
                                       "stage_timings": {"batch_drafts": 20.0},
                                       "warnings": ["AI-guessed email for X (62%)"]})
    _accumulate(acc, "evaluate_job", {"warnings": ["JD fetch failed"]})
    assert acc["drafts"] == 2 and acc["contact_count"] == 2
    assert acc["stage_timings"] == {"batch_drafts": 20.0}
    assert real_warnings(acc["warnings"]) == ["JD fetch failed"]
