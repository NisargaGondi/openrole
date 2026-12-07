"""Unit tests for qualify routing and work-auth heuristics."""

from __future__ import annotations

from openrole.agents.job_evaluate import heuristic_work_auth
from openrole.graph.routing import (
    route_after_evaluate,
    route_after_liveness,
    route_existing_job,
    route_people_start,
)
from openrole.schemas.pipeline import PipelineOptions


def test_heuristic_no_sponsorship():
    assert (
        heuristic_work_auth(
            "We are not currently able to sponsor visas for fellows. "
            "You need full-time work authorization."
        )
        == "no_sponsorship"
    )


def test_heuristic_sponsors():
    assert heuristic_work_auth("Visa sponsorship available for qualified candidates.") == "sponsors"


def test_route_existing_prefers_liveness():
    state = {
        "job_id": "x",
        "pipeline_options": PipelineOptions.full_run().to_state_dict(),
    }
    assert route_existing_job(state) == "check_liveness"


def test_route_expired_finalizes():
    state = {
        "job_id": "x",
        "liveness": {"status": "expired"},
        "pipeline_options": PipelineOptions.qualify_only().to_state_dict(),
    }
    assert route_after_liveness(state) == "finalize"


def test_route_hard_stop_finalizes():
    state = {
        "job_id": "x",
        "qualify_block": True,
        "pipeline_options": PipelineOptions.full_run().to_state_dict(),
    }
    assert route_after_evaluate(state) == "finalize"


def test_people_only_skips_qualify_flags():
    opts = PipelineOptions.people_only()
    assert opts.run_liveness is False
    assert opts.run_evaluate is False


def test_sse_flags_skip_qualify_routing():
    opts = PipelineOptions.from_sse_flags(
        run_people=False,
        run_research=True,
        run_outreach=False,
        run_resume=False,
    )
    state = {"job_id": "x", "pipeline_options": opts.to_state_dict()}
    # Qualify skipped → straight to the parallel branches; the people branch
    # starts at outreach prep because discovery is off.
    assert route_existing_job(state) == "fanout"
    assert route_people_start(state) == "prepare_outreach"


def test_sse_flags_people_only_routes_to_extract():
    opts = PipelineOptions.from_sse_flags(
        run_people=True,
        run_research=False,
        run_outreach=False,
        run_resume=False,
    )
    state = {"job_id": "x", "pipeline_options": opts.to_state_dict()}
    assert route_existing_job(state) == "fanout"
    assert route_people_start(state) == "extract_context"


def test_sponsorship_is_soft_not_hard():
    """JD no-sponsorship must be soft_gap, not hard_stop (HITL 2026-08-05)."""
    from openrole.agents.job_evaluate import heuristic_work_auth

    assert heuristic_work_auth("We will not sponsor visas.") == "no_sponsorship"
    # Soft gaps alone must not set qualify_block — only hard_stops do.
    # Disable interview_prep so route continues to people discovery.
    opts = PipelineOptions.full_run()
    opts = opts.model_copy(update={"run_interview_prep": False})
    state = {
        "job_id": "x",
        "qualify_block": False,
        "evaluation": {
            "hard_stops": [],
            "soft_gaps": ["JD signals no employer sponsorship"],
            "score": 4.2,
        },
        "pipeline_options": opts.to_state_dict(),
    }
    assert route_after_evaluate(state) == "fanout"
    assert route_people_start(state) == "extract_context"


def test_evaluate_llm_uses_valid_get_chat_model_kwargs(monkeypatch):
    """Regression: get_chat_model(role=...) must never be used (TypeError)."""
    import inspect

    from openrole.agents import job_evaluate as je
    from openrole.llm.provider import get_chat_model

    sig = inspect.signature(get_chat_model)
    assert "role" not in sig.parameters

    captured: dict = {}

    class _FakeMsg:
        content = (
            '{"company":"Acme","role":"Eng","score":4.0,"legitimacy_tier":"High Confidence",'
            '"archetype":"","final_decision":"Apply","hard_stops":[],"soft_gaps":[],'
            '"top_strengths":["x"],"risk_level":"Low","confidence":"High",'
            '"next_action":"Apply","work_auth":"unstated","discard_reasons":[],'
            '"advertised_comp":"","risk_summary":{}}'
        )

    class _FakeModel:
        def invoke(self, _msgs):
            return _FakeMsg()

    def _fake_get_chat_model(**kwargs):
        captured["kwargs"] = kwargs
        # Reject legacy role= kwarg the same way the real provider does.
        if "role" in kwargs:
            raise TypeError("get_chat_model() got an unexpected keyword argument 'role'")
        return _FakeModel()

    monkeypatch.setattr(je, "get_chat_model", _fake_get_chat_model)
    summary = je._evaluate_with_llm(
        company="Acme",
        title="Eng",
        url="https://example.com",
        jd="Build things. Visa sponsorship available.",
        profile={"name": "Test", "resumes": []},
        visa="F-1",
        work_auth_heuristic="sponsors",
        liveness={"status": "active"},
        job_id="test-job",
    )
    assert "role" not in captured.get("kwargs", {"role": "sentinel"})
    assert summary.score == 4.0


def test_evaluate_node_failure_does_not_mark_evaluate_success():
    from openrole.graph.nodes.qualify import evaluate_node
    from openrole.schemas.pipeline import PipelineOptions

    state = {
        "job_id": "missing-job-id",
        "pipeline_options": PipelineOptions.qualify_only().to_state_dict(),
    }
    out = evaluate_node(state)
    assert out.get("pipeline_stage") == "evaluate_failed"
    assert "evaluate" not in (out.get("stages_completed") or [])
    assert "evaluate_failed" in (out.get("stages_completed") or [])
    assert out.get("qualify_block") is True
    assert (out.get("evaluation") or {}).get("error")


def test_citizenship_and_clearance_are_hard_requirements():
    for jd in (
        "U.S. citizenship is required for this position.",
        "Must be a US citizen.",
        "Active Secret clearance required.",
        "Ability to obtain and maintain a security clearance.",
        "This role involves ITAR export-controlled data.",
        "Applicants must be U.S. person status.",
    ):
        assert heuristic_work_auth(jd) == "citizenship_required", jd
    assert heuristic_work_auth("We will not sponsor visas.") == "no_sponsorship"
    assert heuristic_work_auth("Visa sponsorship available.") == "sponsors"
