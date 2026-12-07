"""Unit tests for apply diagnose / drive helpers."""

from __future__ import annotations

from openrole.agents.apply_diagnose import status_block
from openrole.agents.apply_drive import parse_action


def test_parse_action_json():
    assert parse_action('blah {"action":"scroll"} more') == {"action": "scroll"}
    assert parse_action("no json") is None


def test_status_block_bot():
    issue = status_block(403, {"cf-ray": "abc"})
    assert issue is not None
    assert issue["code"] == "bot-block"


def test_status_block_ok():
    assert status_block(200, {}) is None


def test_submit_guard_checks_more_than_visible_text():
    from openrole.agents.apply_drive import is_submit_control

    assert is_submit_control("", {"tag": "button", "aria": "Submit application"})
    assert is_submit_control("Apply", {"tag": "button", "type": "submit", "in_form": True, "form_filled": 3})
    assert is_submit_control("", {"tag": "input", "type": "submit", "in_form": True, "form_filled": 1})
    assert is_submit_control("Done", {"tag": "button", "type": "", "in_form": True, "form_filled": 2})
    # Opening the form from the job page is still allowed.
    assert not is_submit_control("Apply for this job", {"tag": "a", "in_form": False})
    assert not is_submit_control("Apply", {"tag": "button", "type": "button", "in_form": False, "form_filled": 0})
