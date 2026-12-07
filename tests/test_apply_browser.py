"""Tests for apply browser launch preferences."""

from __future__ import annotations

from unittest.mock import MagicMock


from openrole.scrapers import apply_browser as ab


def test_apply_browser_env_defaults(monkeypatch):
    monkeypatch.delenv("OPENROLE_APPLY_USE_CHROME", raising=False)
    monkeypatch.delenv("OPENROLE_APPLY_PERSISTENT_PROFILE", raising=False)
    assert ab.apply_use_chrome_enabled() is True
    assert ab.apply_persistent_profile_enabled() is True


def test_apply_browser_env_can_disable(monkeypatch):
    monkeypatch.setenv("OPENROLE_APPLY_USE_CHROME", "false")
    monkeypatch.setenv("OPENROLE_APPLY_PERSISTENT_PROFILE", "0")
    assert ab.apply_use_chrome_enabled() is False
    assert ab.apply_persistent_profile_enabled() is False


def test_open_apply_browser_prefers_chrome_persistent(monkeypatch, tmp_path):
    monkeypatch.setenv("OPENROLE_APPLY_USE_CHROME", "true")
    monkeypatch.setenv("OPENROLE_APPLY_PERSISTENT_PROFILE", "true")
    monkeypatch.setattr(ab, "APPLY_PROFILE_DIR", tmp_path / "profile")

    context = MagicMock()
    context.pages = []
    context.new_page.return_value = MagicMock()

    p = MagicMock()
    p.chromium.launch_persistent_context.return_value = context

    handle = ab.open_apply_browser(p, headless=False)
    assert handle.mode == "chrome+persistent"
    p.chromium.launch_persistent_context.assert_called_once()
    kwargs = p.chromium.launch_persistent_context.call_args.kwargs
    assert kwargs["channel"] == "chrome"
    assert kwargs["headless"] is False
    assert kwargs["chromium_sandbox"] is True
    assert "--disable-blink-features=AutomationControlled" in kwargs["ignore_default_args"]
    assert str(tmp_path / "profile") in kwargs["user_data_dir"]


def test_open_apply_browser_falls_back_to_chromium_ephemeral(monkeypatch, tmp_path):
    monkeypatch.setenv("OPENROLE_APPLY_USE_CHROME", "false")
    monkeypatch.setenv("OPENROLE_APPLY_PERSISTENT_PROFILE", "false")
    monkeypatch.setattr(ab, "APPLY_PROFILE_DIR", tmp_path / "profile")

    page = MagicMock()
    browser = MagicMock()
    context = MagicMock()
    context.new_page.return_value = page
    browser.new_context.return_value = context

    p = MagicMock()
    p.chromium.launch.return_value = browser

    handle = ab.open_apply_browser(p, headless=True)
    assert handle.mode == "chromium+ephemeral"
    assert handle.page is page
    p.chromium.launch.assert_called_once_with(
        headless=True,
        chromium_sandbox=True,
        ignore_default_args=["--disable-blink-features=AutomationControlled"],
    )
    p.chromium.launch_persistent_context.assert_not_called()


def test_work_authorization_questions_are_never_autofilled():
    from openrole.agents.greenhouse_fill import _option_answer_for_field, is_sensitive_legal_question

    values = {"visa": "F-1 student visa (OPT eligible after graduation)"}
    yes_no = ["Yes", "No"]
    for label in (
        "Are you legally authorized to work in the United States?",
        "Are you authorized to work in the U.S. without restriction?",
        "Will you now or in the future require visa sponsorship?",
        "Are you authorized to work on a permanent basis and will not require sponsorship?",
        "Do you hold an active security clearance?",
        "Are you a U.S. citizen?",
    ):
        assert is_sensitive_legal_question(label), label
        field = {"label": label, "options": yes_no}
        drafted = [{"question": label, "answer": "Yes"}]
        assert _option_answer_for_field(field, values, drafted) is None, label
    assert not is_sensitive_legal_question("How many years of Python experience do you have?")
    assert _option_answer_for_field({"label": "Are you available for coordination calls?", "options": yes_no}, values, []) is None


def test_label_aliases_use_whole_words():
    from openrole.agents.greenhouse_fill import _match_alias, _value_for_label

    assert _match_alias("First Name") == "first_name"
    assert _match_alias("Ethnicity") is None
    assert _match_alias("Company name") is None
    assert _match_alias("Name") == "full_name"
    assert _match_alias("Are you willing to relocation?") is None
    assert _match_alias("Current location") == "location"
    values = {"location": "Pittsburgh, PA", "visa": "F-1"}
    assert _value_for_label("Visa status", values, []) is None
    answers = [{"question": "Why do you want to work at Stripe?", "answer": "Because payments."}]
    assert _value_for_label("Are you willing to work onsite?", values, answers) is None
    assert _value_for_label("Why do you want to work at Stripe?", values, answers) == "Because payments."
