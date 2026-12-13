"""Qualify scores for many roles: which roles, in what order, and how results are counted."""

from openrole.agents import job_evaluate
from openrole.db.models import Company, Job, JobStatus
from openrole.db.session import init_db, session_scope


def _role(session, company, title, *, relevance=None, status=JobStatus.DISCOVERED, **raw):
    payload = dict(raw)
    if relevance is not None:
        payload["scout"] = {"relevance_score": relevance}
    description = payload.pop("description", "Python, PyTorch.")
    job = Job(
        company_id=company.id,
        title=title,
        description=description,
        status=status,
        raw_payload=payload,
    )
    session.add(job)
    session.flush()
    return job.id


def test_unscored_roles_come_best_first_and_scored_archived_empty_or_hidden_ones_are_skipped():
    init_db()
    with session_scope() as s:
        co = Company(name="Acme")
        s.add(co)
        s.flush()
        low = _role(s, co, "Engineer A", relevance=55)
        high = _role(s, co, "Engineer B", relevance=90)
        retry = _role(s, co, "Failed before", relevance=60, evaluation={"error": "timeout"})
        applied = _role(s, co, "Applied", relevance=70, status=JobStatus.APPLIED)
        _role(s, co, "Scored", relevance=99, evaluation={"score": 4.2})
        _role(s, co, "Archived", relevance=95, status=JobStatus.ARCHIVED)
        _role(s, co, "No description", relevance=97, description="")
        _role(s, co, "Hidden", relevance=96, ui_hidden=True)

    assert job_evaluate.roles_to_evaluate() == [high, applied, retry, low]
    assert job_evaluate.roles_to_evaluate(statuses=["discovered"]) == [high, retry, low]
    assert job_evaluate.roles_to_evaluate([low, applied]) == [applied, low]
    assert job_evaluate.roles_to_evaluate([]) == []


def test_batch_counts_strong_roles_dealbreakers_and_failures(monkeypatch):
    results = {
        "a": {"score": 4.3, "hard_stops": [], "machine_summary": {"company": "A", "role": "ML"}},
        "b": {"score": 3.9, "hard_stops": ["Requires a PhD"], "machine_summary": {}},
        "c": {"score": 3.2, "hard_stops": []},
    }

    def fake(job_id):
        if job_id == "d":
            raise job_evaluate.JobEvaluateError("no usable score")
        return results[job_id]

    monkeypatch.setattr(job_evaluate, "evaluate_job", fake)
    lines = []
    out = job_evaluate.evaluate_many(["a", "b", "c", "d"], workers=2, on_progress=lines.append)

    assert (out["scored"], out["strong"], out["dealbreakers"], out["failed"]) == (3, 1, 1, 1)
    assert len(lines) == 4
    assert any("dealbreaker: Requires a PhD" in line for line in lines)
    assert out["errors"] == ["d: JobEvaluateError: no usable score"]

    counts = []
    job_evaluate.evaluate_many(["a", "c", "a"], on_progress=counts.append, progress_every=2)
    assert counts == ["Qualify: 2/3 scored", "Qualify: 3/3 scored"]
    assert job_evaluate.evaluate_many([], on_progress=counts.append)["scored"] == 0


def test_job_list_keeps_dealbreakers_and_the_decision_for_sorting():
    from openrole.api.serialize import _slim_evaluation

    slim = _slim_evaluation(
        {
            "score": 3.4,
            "triage": "FAIL",
            "hard_stops": ["Requires a PhD", "b", "c", "d"],
            "machine_summary": {"final_decision": "Skip", "soft_gaps": ["x"]},
            "report_markdown": "long report",
        }
    )
    assert slim["hard_stops"] == ["Requires a PhD", "b", "c"]
    assert slim["machine_summary"] == {"final_decision": "Skip"}
    assert "report_markdown" not in slim
    assert _slim_evaluation({"score": 4.0})["machine_summary"] is None
