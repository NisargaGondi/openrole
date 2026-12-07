"""Signal recovery uses committed tracker state and preserves edits."""

from fastapi.testclient import TestClient

from openrole.api.main import app
from openrole.db.models import Application, Company, Contact, Job, JobStatus, Outreach, OutreachChannel, OutreachStatus
from openrole.db.repository import record_pipeline_attempt
from openrole.db.session import init_db, session_scope
from openrole.schemas.pipeline import PipelineOptions


def _job_for_retry(*, status=JobStatus.DISCOVERED):
    init_db()
    with session_scope() as session:
        company = Company(name="Example")
        session.add(company)
        session.flush()
        job = Job(company_id=company.id, title="New Grad Software Engineer", description="Python.", status=status)
        session.add(job)
        session.flush()
        partial = Contact(
            company_id=company.id, full_name="Pat Recruiter",
            metadata_json={"source_job_id": job.id}, research_brief={"summary": "Saved recruiter research."},
        )
        complete = Contact(
            company_id=company.id, full_name="Chris Recruiter",
            metadata_json={"source_job_id": job.id}, research_brief={"summary": "Saved recruiter research."},
        )
        session.add_all([partial, complete])
        session.flush()
        for contact, channel in [
            (partial, OutreachChannel.EMAIL),
            (complete, OutreachChannel.EMAIL),
            (complete, OutreachChannel.LINKEDIN),
        ]:
            session.add(Outreach(
                contact_id=contact.id, job_id=job.id, channel=channel,
                status=OutreachStatus.REVIEWED, body=f"Reviewed {channel.value} for {contact.full_name}.",
            ))
    options = PipelineOptions.from_sse_flags(
        run_people=True, run_research=True, run_outreach=True, run_resume=False,
    )
    record_pipeline_attempt(job.id, {
        "id": "original", "step": "pipeline", "status": "running",
        "options": options.model_dump(), "completed": ["persist_contacts"],
    }, new=True)
    return job.id, partial.id, complete.id


def test_retry_after_restart_reuses_research_and_reviewed_drafts(monkeypatch):
    from openrole.agents import batch_outreach
    from openrole.graph import branches

    job_id, partial_id, complete_id = _job_for_retry()
    generated_for = []

    def unexpected(*args, **kwargs):
        raise AssertionError("Saved work should not have been regenerated")

    def fake_drafts(*, contact, **_):
        generated_for.append(contact.id)
        return {
            "email": {"body": "Discard this generated replacement."},
            "linkedin": {"body": "Draft the missing LinkedIn note."},
        }

    monkeypatch.setitem(branches._PEOPLE_STEPS, "extract_context", (unexpected, unexpected))
    monkeypatch.setattr("openrole.agents.batch_research.gather_research_evidence", unexpected)
    monkeypatch.setattr(batch_outreach, "load_candidate_profile", lambda: {})
    monkeypatch.setattr(batch_outreach, "_generate_drafts", fake_drafts)

    with TestClient(app) as client:
        url = f"/api/jobs/{job_id}"
        interrupted = client.get(url).json()["job"]["pipeline_attempt"]
        assert interrupted["status"] == "interrupted"
        assert interrupted["can_retry"] is True
        assert "options" not in interrupted
        result = client.post(f"{url}/pipeline/retry", json={"attempt_id": interrupted["id"]})
        assert result.status_code == 200
        assert '"type": "done"' in result.text and '"errors": []' in result.text
        assert client.post(f"{url}/pipeline/retry", json={"attempt_id": "original"}).status_code == 409
        finished = client.get(url).json()["job"]["pipeline_attempt"]
        assert finished["status"] == "done"
        assert not finished["can_retry"]

    assert generated_for == [partial_id]
    with session_scope() as session:
        saved = {(o.contact_id, o.channel): o for o in session.query(Outreach)}
        assert len(saved) == 4
        edited = saved[partial_id, OutreachChannel.EMAIL]
        assert edited.body == "Reviewed email for Pat Recruiter."
        assert edited.status == OutreachStatus.REVIEWED
        assert saved[partial_id, OutreachChannel.LINKEDIN].body == "Draft the missing LinkedIn note."
        assert saved[complete_id, OutreachChannel.LINKEDIN].status == OutreachStatus.REVIEWED
        assert session.get(Contact, partial_id).research_brief["summary"] == "Saved recruiter research."


def test_retry_rejects_archived_and_legacy_attempts():
    job_id, *_ = _job_for_retry(status=JobStatus.ARCHIVED)
    with TestClient(app) as client:
        url = f"/api/jobs/{job_id}"
        assert not client.get(url).json()["job"]["pipeline_attempt"]["can_retry"]
        assert client.post(f"{url}/pipeline/retry", json={"attempt_id": "original"}).status_code == 409
        with session_scope() as session:
            session.get(Job, job_id).status = JobStatus.DISCOVERED
        record_pipeline_attempt(job_id, {"id": "legacy", "step": "pipeline", "status": "running"}, new=True)
        assert not client.get(url).json()["job"]["pipeline_attempt"]["can_retry"]
        assert client.post(f"{url}/pipeline/retry", json={"attempt_id": "legacy"}).status_code == 409


def test_retry_application_keeps_edited_answers_on_changed_form(monkeypatch):
    from openrole.agents.apply_package import prepare_application_package
    from openrole.db.repository import save_application_draft

    job_id, *_ = _job_for_retry()
    original = {"answers": [{"question": "Why apply?", "answer": "My edited answer."}]}
    with session_scope() as session:
        saved_id = save_application_draft(session, job_id=job_id, resume_id=None, answers_json=original).id

    monkeypatch.setattr(
        "openrole.tools.apply_url_resolver.resolve_and_persist_job_apply_url", lambda *a, **k: {},
    )
    monkeypatch.setattr(
        "openrole.agents.greenhouse_fill.scrape_application_form",
        lambda **_: {"opened": True, "questions": ["Why apply?", "Where would you work?"]},
    )
    result = prepare_application_package(job_id, preserve_existing=True)
    assert not result["ready"]
    assert "Saved answers were kept" in result["error"]
    with session_scope() as session:
        assert session.get(Application, saved_id).answers_json == original
