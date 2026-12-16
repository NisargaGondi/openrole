"""Unit tests for Ashby / ATS form helpers (career-ops apply parity)."""

from __future__ import annotations

from openrole.agents.ats_form import (
    ashby_application_url,
    is_ashby_url,
    looks_like_application_form,
    questions_for_draft,
)


def test_ashby_application_url_appends_path():
    url = "https://jobs.ashbyhq.com/quora/abc-123-def"
    assert ashby_application_url(url) == "https://jobs.ashbyhq.com/quora/abc-123-def/application"


def test_ashby_application_url_idempotent():
    url = "https://jobs.ashbyhq.com/quora/abc-123/application"
    assert ashby_application_url(url) == url


def test_ashby_detect():
    assert is_ashby_url("https://jobs.ashbyhq.com/x/y")
    assert not is_ashby_url("https://boards.greenhouse.io/x/jobs/1")


def test_looks_like_application_form():
    assert not looks_like_application_form([])
    assert not looks_like_application_form([{"type": "text", "label": "Search"}])
    assert looks_like_application_form(
        [
            {"type": "text", "label": "Full Name"},
            {"type": "email", "label": "Email"},
            {"type": "tel", "label": "Phone"},
        ]
    )


def test_questions_for_draft_skips_identity_keeps_custom():
    fields = [
        {"type": "text", "label": "Full Name"},
        {"type": "email", "label": "Email"},
        {"type": "radio", "label": "Preferred programming language", "options": ["C++", "Java", "Python"]},
        {
            "type": "textarea",
            "label": "Tell us about an AI-powered product feature you built",
        },
        {"type": "file", "label": "Resume"},
    ]
    qs = questions_for_draft(fields)
    assert any("programming language" in q.lower() for q in qs)
    assert any("AI-powered" in q for q in qs)
    assert not any(q.lower().startswith("full name") for q in qs)
    assert not any("resume" in q.lower() for q in qs)


def test_checkbox_group_is_one_question():
    from openrole.agents.ats_form import questions_for_draft

    opts = ["Glassdoor", "Notion Blog", "Notion Employee"]
    fields = [
        {"type": "checkbox", "label": o, "group": "How did you hear about Notion?", "groupOptions": opts}
        for o in opts
    ] + [{"type": "checkbox", "label": "I agree to the privacy notice"}]
    assert questions_for_draft(fields) == [
        "How did you hear about Notion? [Glassdoor | Notion Blog | Notion Employee]",
        "I agree to the privacy notice",
    ]


def test_extract_js_groups_checkboxes_in_a_live_page():
    pytest = __import__("pytest")
    sync_api = pytest.importorskip("patchright.sync_api")
    from openrole.agents.ats_form import extract_form_fields, questions_for_draft

    html = """
    <form>
      <div class="_fieldEntry_x"><label for="n">Location</label><input id="n" type="text"></div>
      <fieldset><legend>How did you hear about Notion?</legend>
        <label><input type="checkbox" name="h1">Glassdoor</label>
        <label><input type="checkbox" name="h2">Notion Blog</label>
        <label><input type="checkbox" name="h3">Conference or Meetup</label>
      </fieldset>
    </form>"""
    import os
    endpoint = os.environ.get("OPENROLE_TEST_BROWSER_CDP")
    with sync_api.sync_playwright() as p:
        try:
            browser = p.chromium.connect_over_cdp(endpoint) if endpoint else p.chromium.launch(headless=True)
        except sync_api.Error as exc:
            if endpoint:
                raise
            pytest.skip(f"no browser: {exc}")
        try:
            page = browser.new_page()
            page.set_content(html)
            fields = extract_form_fields(page)["fields"]
        finally:
            browser.close()
    assert questions_for_draft(fields) == [
        "Location",
        "How did you hear about Notion? [Glassdoor | Notion Blog | Conference or Meetup]",
    ]
