"""M5 LangGraph pipeline: checkpointer, interrupts, Send workers, evaluator loop."""

from unittest.mock import patch

import openrole.db.session as db_session

from openrole.db.models import Company, Contact, Job
from openrole.db.session import init_db, session_scope
from openrole.graph.main_graph import get_pipeline_graph
from openrole.graph.pipeline_runner import (
    run_pipeline_sync,
    run_pipeline_until_pause,
)
from openrole.schemas.pipeline import PipelineOptions


def _seed_job_with_contact(tmp_path, monkeypatch):
    db_session._engine = None
    db_session._SessionLocal = None
    from openrole.config import get_settings

    get_settings.cache_clear()
    # File DB: parallel branches run on worker threads, and every thread gets
    # its own empty database with sqlite:///:memory:.
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'm5.db'}")
    resume = tmp_path / "r.md"
    resume.write_text("Jane Doe\nCMU MS ML\nPython PyTorch\n", encoding="utf-8")
    monkeypatch.setenv("CANDIDATE_RESUME_PATHS", str(resume))
    monkeypatch.setenv("CANDIDATE_NAME", "Jane Doe")
    get_settings.cache_clear()
    init_db()

    with session_scope() as session:
        co = Company(name="Acme", domain="acme.com")
        session.add(co)
        session.flush()
        job = Job(
            company_id=co.id,
            title="ML Engineer",
            description="Python, PyTorch, Kubernetes required.",
        )
        session.add(job)
        session.flush()
        contact = Contact(
            company_id=co.id,
            full_name="Pat Lee",
            title="Engineering Manager",
            email="pat@acme.com",
            priority_rank=1,
            research_brief={"suggested_hook": "ML platform work", "talking_points": ["k8s"]},
            metadata_json={"source_job_id": job.id, "tier": "hiring_manager"},
        )
        session.add(contact)
        session.commit()
        return job.id, contact.id


@patch("openrole.graph.nodes.ingest.ingest_job")
def test_ingest_only_legacy(mock_ingest, tmp_path, monkeypatch):
    mock_ingest.return_value = {
        "job_id": "j1",
        "company_id": "c1",
        "parsed_job": {"title": "Eng", "company_name": "X"},
        "warnings": [],
    }
    out = run_pipeline_sync(job_text="hello", use_legacy_ingest_only=True)
    assert out["job_id"] == "j1"


@patch("openrole.graph.nodes.batch_outreach.draft_contacts_batch")
@patch("openrole.graph.nodes.batch_outreach.research_contacts_batch")
def test_pipeline_runs_to_completion_without_review_interrupt(mock_research, mock_drafts, tmp_path, monkeypatch):
    """Review happens on drafts in the UI; the graph itself no longer pauses."""
    job_id, contact_id = _seed_job_with_contact(tmp_path, monkeypatch)
    mock_research.return_value = {"status": "ok", "researched": 1, "research_briefs": []}
    mock_drafts.return_value = {
        "status": "ok",
        "drafts": [{"id": "d1", "channel": "email", "contact_id": contact_id}],
        "draft_evaluations": [{"contact_id": contact_id, "grade": "good", "attempts": 1}],
        "profile_warnings": [],
    }

    opts = PipelineOptions(
        run_liveness=False,
        run_evaluate=False,
        run_people=False,
        run_research=True,
        run_outreach=True,
        run_resume=False,
        research_limit=1,
    )
    result = run_pipeline_until_pause(job_id=job_id, options=opts)
    assert not result.interrupted
    assert result.state.get("pipeline_stage") == "complete"
    assert mock_research.called and mock_drafts.called
    assert result.state.get("outreach_drafts")


def test_graph_compiles():
    app = get_pipeline_graph()
    assert app is not None


@patch("openrole.graph.nodes.outreach.draft_outreach_optimized")
@patch("openrole.graph.nodes.outreach.research_contact_for_job")
def test_evaluator_optimizer_called_in_worker(mock_res, mock_draft, tmp_path, monkeypatch):
    job_id, contact_id = _seed_job_with_contact(tmp_path, monkeypatch)
    mock_draft.return_value = {
        "drafts": [{"id": "d1", "channel": "email"}],
        "evaluation": {"acceptable": True, "grade": "good", "attempts": 2},
    }

    from openrole.graph.nodes.outreach import draft_worker_node

    out = draft_worker_node(
        {"job_id": job_id, "contact_id": contact_id, "max_draft_iterations": 3}
    )
    mock_draft.assert_called_once()
    assert mock_draft.call_args.kwargs["max_iterations"] == 3
    assert out.get("draft_evaluations")
