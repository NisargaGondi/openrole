"""Stage framework: readiness, pause/continue, dealbreaker override, notifications.

See docs/pipeline-stages.md.
"""

import pytest
from fastapi.testclient import TestClient

from openrole.agents.readiness import friendly_prep_error, readiness
from openrole.db.models import Company, Job, JobStatus
from openrole.db.session import init_db, session_scope


def _raw_ready(tmp_path, **extra):
    pdf = tmp_path / "rewrite.pdf"
    pdf.write_bytes(b"%PDF-1.4")
    raw = {
        "evaluation": {"score": 4.2, "hard_stops": []},
        "apply_resume": {"method": "path_a_deep_rewrite", "cursor_rewrite": {"status": "done"},
                         "updated": {"pdf_path": str(pdf)}},
        "application_draft": {"answers": [{"question": "Why us?", "answer": "Because."},
                                          {"question": "Start date?", "answer": ""}]},
    }
    raw.update(extra)
    return raw


def _job(raw, status=JobStatus.DISCOVERED):
    return Job(title="Engineer", status=status, raw_payload=raw)


def test_readiness_walks_the_stages(tmp_path):
    assert readiness(_job({}))["stage"] == "found"
    qualified = readiness(_job({"evaluation": {"score": 4.0}}))
    assert qualified["stage"] == "qualified"
    assert "Tailored resume not made yet" in qualified["blockers"]

    ready = readiness(_job(_raw_ready(tmp_path), status=JobStatus.REVIEWING))
    assert ready["stage"] == "ready" and ready["open_questions"] == 1 and not ready["blockers"]

    assert readiness(_job({"evaluation": {"score": 4.0}}), running=True)["stage"] == "preparing"
    paused = readiness(_job({"evaluation": {"score": 4.0}}), attempt_status="cancelled")
    assert paused["stage"] == "paused" and "only the rest runs" in paused["next"]
    assert readiness(_job({}, status=JobStatus.APPLIED))["stage"] == "applied"


def test_dealbreaker_blocks_until_overridden(tmp_path):
    stops = {"evaluation": {"score": 3.0, "hard_stops": ["Requires 5+ years"]}}
    r = readiness(_job(stops))
    assert r["stage"] == "dealbreaker" and r["dealbreakers"] == ["Requires 5+ years"]
    overridden = readiness(_job({**stops, "dealbreaker_override": {"at": "now"}}))
    assert overridden["stage"] == "qualified" and overridden["dealbreaker_override"]


def test_dealbreaker_override_lets_a_prepared_role_be_ready(tmp_path):
    from openrole.db.repository import application_ready

    raw = _raw_ready(tmp_path, evaluation={"score": 3.0, "hard_stops": ["Requires 5+ years"]})
    assert not application_ready(_job(raw))
    raw["dealbreaker_override"] = {"at": "now"}
    assert application_ready(_job(raw))


def test_unconfirmed_submit_outranks_ready(tmp_path):
    raw = _raw_ready(tmp_path, submit_unconfirmed={"at": "2026-12-13T20:06:54Z", "note": "No confirmation."})
    r = readiness(_job(raw, status=JobStatus.REVIEWING))
    assert r["stage"] == "submit_unconfirmed" and r["submission"]["state"] == "unconfirmed"


def test_failed_application_prep_is_explained():
    raw = {"evaluation": {"score": 4.0}, "application_package": {
        "error": "Form scrape failed: ATS returned HTTP 999.", "apply_url": "https://www.linkedin.com/jobs/view/1"}}
    r = readiness(_job(raw))
    assert r["application"] == "failed" and "LinkedIn blocks" in r["application_error"]
    assert r["stage"] == "needs_attention" and "LinkedIn" in r["next"]
    assert "Workday" in friendly_prep_error("Form scrape failed: Rate-limited", "https://x.wd1.myworkdayjobs.com/a")
    assert "slow down" in friendly_prep_error("Form scrape failed: Rate-limited — wait", "https://boards.greenhouse.io/x")


def test_resume_step_needs_the_tailored_resume_not_just_an_analysis(tmp_path):
    from openrole.api.serialize import pipeline_state_for_job

    analysed = _job({"resume_analyses": {"ML": {"match_score": 82}}})
    assert pipeline_state_for_job(analysed, [], draft_count=0)["apply"] == "pending"
    blocked = _job({"apply_resume": {"method": "path_a_deep_rewrite", "cursor_rewrite": {"status": "needs_review"}}})
    assert pipeline_state_for_job(blocked, [], draft_count=0)["apply"] == "review"
    assert pipeline_state_for_job(_job(_raw_ready(tmp_path)), [], draft_count=0)["apply"] == "done"


def test_stream_options_cover_qualify_application_and_override():
    from openrole.api.routes.pipeline import _opts_from_query, _step_from_opts

    opts = _opts_from_query(run_people=False, run_research=False, run_outreach=False, run_resume=False,
                            resume_label=None, resume_labels=None, run_qualify=True,
                            run_application_prep=True, override_hard_stops=True)
    assert opts.run_evaluate and opts.run_liveness and opts.run_application_prep and opts.override_hard_stops
    only_app = _opts_from_query(run_people=False, run_research=False, run_outreach=False, run_resume=False,
                                resume_label=None, resume_labels=None, run_application_prep=True)
    assert _step_from_opts(only_app) == "apply_assist"


def test_pause_during_tailored_resume_does_not_build_the_fallback_cv(monkeypatch):
    from openrole.agents import path_a_deep_rewrite
    from openrole.api.pipeline_cancel import PipelineCancelled
    from openrole.graph.nodes import apply as apply_node

    monkeypatch.setattr(apply_node, "_resolve_resume_targets", lambda _opts: ["ML"])
    monkeypatch.setattr(apply_node, "optimize_resumes_for_job",
                        lambda **_: {"reports": [{"resume_label": "ML", "match_score": 80}]})

    def cancelled(*_a, **_k):
        raise PipelineCancelled("paused")

    monkeypatch.setattr(path_a_deep_rewrite, "prepare_path_a_apply_resume", cancelled)
    from openrole.agents import document_factory

    def no_fallback(*_a, **_k):
        raise AssertionError("the basic CV must not be built for a pause")

    monkeypatch.setattr(document_factory, "tailor_documents_for_job", no_fallback)
    with pytest.raises(PipelineCancelled):
        apply_node.optimize_resume_node({"job_id": "j1", "pipeline_options": {}})


def test_routine_lines_are_not_issues():
    from openrole.api.pipeline_worker import real_warnings

    assert real_warnings([
        "CareerShift validation rejected 39 contacts.",
        "acme.ai does not receive mail and no other mail domain was confirmed",
        "Dropped 3 contact(s) not confirmed at Acme",
        "Application package: LinkedIn blocks automated reading",
    ]) == ["Application package: LinkedIn blocks automated reading"]


def test_notifications_persist_and_mark_read():
    from openrole.notifications import list_notifications, mark_read, notify

    init_db()
    first = notify("pipeline_done", "Pipeline finished: Acme · Engineer", level="ok", job_id="abc")
    notify("ready_to_apply", "Ready to apply: Acme · Engineer", level="ok", job_id="abc")
    notify("scout_failed", "Scout failed", "boom", level="bogus")
    out = list_notifications()
    assert out["unread"] == 3
    assert out["items"][0]["level"] == "info"  # unknown levels fall back
    assert out["items"][1]["link"] == "/jobs?job=abc&view=application"
    assert mark_read(first) == 1
    assert list_notifications()["unread"] == 2
    mark_read()
    assert list_notifications()["unread"] == 0


def _seed_job(raw, status=JobStatus.REVIEWING):
    init_db()
    with session_scope() as session:
        company = Company(name="Acme")
        session.add(company)
        session.flush()
        job = Job(company_id=company.id, title="Engineer", description="Python.", status=status, raw_payload=raw)
        session.add(job)
        session.flush()
        return job.id


def test_user_settles_an_unconfirmed_submit():
    from openrole.api.main import app

    client = TestClient(app)
    job_id = _seed_job({"submit_unconfirmed": {"at": "2026-12-13T20:06:54Z", "note": "No confirmation."}})
    again = client.post(f"/api/jobs/{job_id}/submission", json={"outcome": "not_submitted"})
    assert again.status_code == 200
    with session_scope() as session:
        raw = session.get(Job, job_id).raw_payload
        assert "submit_unconfirmed" not in raw and raw["submission_history"][0]["resolved"] == "not_submitted"
    assert client.post(f"/api/jobs/{job_id}/submission", json={"outcome": "applied"}).status_code == 409

    applied_id = _seed_job({"submit_unconfirmed": {"at": "2026-12-13T20:06:54Z"}})
    res = client.post(f"/api/jobs/{applied_id}/submission", json={"outcome": "applied"})
    assert res.status_code == 200 and res.json()["job"]["status"] == "applied"
    with session_scope() as session:
        assert session.get(Job, applied_id).raw_payload["auto_submitted_at"] == "2026-12-13T20:06:54Z"


def test_cannot_remove_a_role_while_its_pipeline_runs(monkeypatch):
    from openrole.api import pipeline_run_store
    from openrole.api.main import app

    client = TestClient(app)
    job_id = _seed_job({}, status=JobStatus.DISCOVERED)
    monkeypatch.setattr(pipeline_run_store, "is_running", lambda jid: jid == job_id)
    assert client.delete(f"/api/jobs/{job_id}").status_code == 409
    assert client.patch(f"/api/jobs/{job_id}/status", json={"status": "archived"}).status_code == 409
