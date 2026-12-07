"""HITL follow-up wiring: salary config, gmail compose, interview routing."""

from __future__ import annotations

from openrole.agents.apply_knockouts import _parse_salary_number
from openrole.graph.routing import interview_prep_enabled, route_after_evaluate
from openrole.integrations.gmail_client import gmail_compose_url, gmail_send_status
from openrole.schemas.pipeline import PipelineOptions


def test_salary_parse():
    assert _parse_salary_number("$120k") == 120_000
    assert _parse_salary_number("150,000") == 150_000


def test_full_run_includes_interview_prep():
    opts = PipelineOptions.full_run()
    assert opts.run_interview_prep is True


def test_route_after_evaluate_to_interview_prep():
    state = {
        "job_id": "x",
        "qualify_block": False,
        "pipeline_options": PipelineOptions.full_run().to_state_dict(),
    }
    # Interview prep now runs as its own branch, concurrently with people/resume.
    assert route_after_evaluate(state) == "fanout"
    assert interview_prep_enabled(state) is True


def test_gmail_compose_url():
    url = gmail_compose_url(to="a@b.com", subject="Hi", body="Hello")
    assert url.startswith("https://mail.google.com/mail/?")
    assert "su=Hi" in url or "su=" in url
    status = gmail_send_status()
    assert status["compose_always_available"] is True
    assert status["send_enabled"] is False
    assert status["mode"] == "manual_compose_only"
