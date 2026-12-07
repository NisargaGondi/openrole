"""Unit tests for Phase 3 apply-assist: knockouts, STAR bank, draft, greenhouse fill."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import openrole.db.session as db_session
import pytest
from openrole.agents.app_assistant import draft_application_answers
from openrole.agents.apply_knockouts import scan_knockouts
from openrole.agents.greenhouse_fill import fill_greenhouse_application
from openrole.agents.star_bank import (
    match_stories_to_questions,
    score_story,
    sync_star_bank,
    tokenize,
)
from openrole.config import get_settings
from openrole.db.models import Company, Job
from openrole.db.session import init_db, session_scope
from openrole.schemas.application import StarStory


def _reset_db(monkeypatch, db_url: str = "sqlite:///:memory:"):
    db_session._engine = None
    db_session._SessionLocal = None
    get_settings.cache_clear()
    monkeypatch.setenv("DATABASE_URL", db_url)
    get_settings.cache_clear()
    init_db()


def _seed_job(
    *,
    description: str,
    title: str = "ML Engineer",
    apply_url: str | None = "https://boards.greenhouse.io/acme/jobs/123",
    raw_payload: dict | None = None,
) -> str:
    with session_scope() as session:
        co = Company(name="Acme", domain="acme.com")
        session.add(co)
        session.flush()
        job = Job(
            company_id=co.id,
            title=title,
            description=description,
            apply_url=apply_url,
            source_url=apply_url,
            raw_payload=raw_payload,
        )
        session.add(job)
        session.commit()
        return job.id


def test_live_preview_checks_required_groups_and_exact_draft_matches(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient
    from openrole.api.main import app

    _reset_db(monkeypatch, f"sqlite:///{tmp_path / 'preview.db'}")
    job_url = "https://jobs.ashbyhq.com/cogent-security/test-id"
    pdf = tmp_path / "tailored-cv.pdf"
    pdf.write_bytes(b"test")
    job_id = _seed_job(description="Engineer", apply_url=job_url, raw_payload={
        "documents": {"tailored_pdf_path": str(pdf)},
        "application_draft": {"answers": [
            {"question": "Why Cogent?", "answer": "I want to ship customer-facing AI."},
            {"question": "Other project story", "answer": "Do not match to this field."},
            {"question": "When is the earliest you can start full time?", "answer": "Spring 2027"},
        ]},
    })
    nyc = "Are you able to work in office in NYC?"
    options = ["Yes", "Yes, but I would require relocation", "No"]
    form = {"opened": True, "url": job_url + "/application", "fields": [
        {"id": "name", "label": "Legal Name", "type": "text", "required": True},
        {"id": "resume", "label": "Resume", "type": "file", "required": True},
        {"id": "why", "label": "Why Cogent?", "type": "textarea", "required": True},
        {"id": "story", "label": "Other project", "type": "textarea"},
        {"id": "start", "label": "When is the earliest you can start full time?", "type": "radio",
         "required": True, "options": ["Spring 2027", "Summer 2027"]},
        *[{"id": f"office-{i}", "label": opt, "type": "checkbox", "required": True,
           "group": nyc, "groupOptions": options} for i, opt in enumerate(options)],
    ]}

    def scrape(**kwargs):
        assert kwargs["persist"] is False and kwargs["use_drive"] is False
        return form

    monkeypatch.setattr("openrole.agents.greenhouse_fill.scrape_application_form", scrape)
    monkeypatch.setattr("openrole.agents.greenhouse_fill.load_candidate_profile", lambda **kwargs: {"name": "Jane Doe"})
    with TestClient(app) as client:
        response = client.post(f"/api/apply-assist/preview/{job_id}")
        assert response.status_code == 200, response.text
        body = response.json()
        assert len(body["preview_token"]) == 64
        rows = {field["id"]: field for field in body["fields"]}
        assert list(rows) == ["name", "resume", "why", "story", "start", "office-0"]
        assert rows["name"]["value"] == "Jane Doe"
        assert rows["why"]["value"] == "I want to ship customer-facing AI."
        assert rows["story"]["value"] is None
        assert rows["start"]["value"] is None
        assert rows["office-0"]["options"] == options
        assert body["required_unanswered"] == 2
        assert body["resume"]["filename"] == "tailored-cv.pdf"
        assert client.post("/api/apply-assist/greenhouse-fill", json={"job_id": job_id}).status_code == 409
        form["url"] = job_url.replace("test-id", "unrelated") + "/application"
        assert client.post(f"/api/apply-assist/preview/{job_id}").status_code == 422


def test_reviewed_fill_rejects_changed_fields_answers_and_attachment_before_writing(monkeypatch, tmp_path):
    from openrole.agents.greenhouse_fill import (
        ApplicationPreviewChanged, _application_plan, _apply_reviewed_plan,
    )

    monkeypatch.setattr("openrole.agents.greenhouse_fill.load_candidate_profile", lambda **_: {"name": "Jane Doe"})
    url = "https://jobs.ashbyhq.com/example/posting/application"
    resume = tmp_path / "reviewed.pdf"
    resume.write_bytes(b"approved resume")
    raw = {"documents": {"application_pdf_path": str(resume)}}
    fields = [
        {"id": "or0", "type": "text", "label": "Legal Name", "required": True},
        {"id": "or1", "type": "file", "label": "Resume", "required": True, "accept": ".pdf"},
        {"id": "or2", "type": "textarea", "label": "Why this role?"},
        {"id": "or3", "type": "select", "label": "Current location", "combobox": True, "required": True},
    ]
    answers = [{"question": "Why this role?", "answer": "This is the reviewed answer."}]
    plan, approved = _application_plan("job", url, raw, answers, fields)
    assert plan["required_unanswered"] == 1
    page = MagicMock(url=url)
    page.locator.return_value.evaluate.return_value = True
    applied = MagicMock(return_value=True)
    monkeypatch.setattr("openrole.agents.greenhouse_fill._fill_reviewed_field", applied)
    for modified, draft in [
        ([*fields, {"id": "or4", "type": "text", "label": "New requirement", "required": True}], answers),
        (fields, [dict(answers[0], answer="Unreviewed answer")]),
    ]:
        changed, file = _application_plan("job", url, raw, draft, modified)
        with pytest.raises(ApplicationPreviewChanged):
            _apply_reviewed_plan(page, modified, changed, plan["preview_token"], file)
    resume.write_bytes(b"different bytes!")
    changed, file = _application_plan("job", url, raw, answers, fields)
    with pytest.raises(ApplicationPreviewChanged):
        _apply_reviewed_plan(page, fields, changed, plan["preview_token"], file)
    assert not page.locator.called and not applied.called

    report, attachment = _apply_reviewed_plan(page, fields, plan, plan["preview_token"], approved)
    assert attachment == str(resume)
    page.locator.assert_called_once_with('input[type=file][data-or-field="or1"]')
    page.locator.return_value.set_input_files.assert_called_once_with({
        "name": "reviewed.pdf", "mimeType": "application/pdf", "buffer": b"approved resume",
    })
    assert [call.args[2] for call in applied.call_args_list] == ["Jane Doe", "This is the reviewed answer."]
    assert [item.filled for item in report] == [True, True, True, False]


def test_reviewed_radio_uses_only_the_exact_option():
    from openrole.agents.greenhouse_fill import _fill_reviewed_field

    page = MagicMock()
    options = [MagicMock(), MagicMock()]
    options[0].get_attribute.return_value = "No, I cannot"
    options[1].get_attribute.return_value = "No"
    options[1].is_checked.return_value = True
    page.locator.return_value.all.return_value = options
    assert _fill_reviewed_field(page, {"type": "radio", "id": "or0", "options": ["No, I cannot", "No"]}, "No", [])
    options[0].check.assert_not_called()
    options[1].check.assert_called_once()


# ── Knock-outs ────────────────────────────────────────────────────────


def test_knockout_yoe_and_sponsorship_warn_only(tmp_path, monkeypatch):
    _reset_db(monkeypatch)
    resume = tmp_path / "resume.md"
    resume.write_text(
        "Jane Doe\nCMU MS ML\n- Built PyTorch training pipelines for NLP models\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("CANDIDATE_RESUME_PATHS", str(resume))
    monkeypatch.setenv("CANDIDATE_NAME", "Jane Doe")
    monkeypatch.setenv("CANDIDATE_YEARS_EXPERIENCE", "1")
    monkeypatch.setenv("CANDIDATE_VISA_STATUS", "F-1 OPT")
    get_settings.cache_clear()

    job_id = _seed_job(
        description=(
            "We require 5+ years of professional software engineering experience. "
            "Must have a Bachelor's degree in Computer Science. "
            "No visa sponsorship available. Salary expectations: $180,000."
        ),
        title="Senior ML Engineer",
        raw_payload={
            "evaluation": {
                "work_auth": "no_sponsorship",
                "machine_summary": {"work_auth": "no_sponsorship", "soft_gaps": []},
            }
        },
    )

    result = scan_knockouts(
        job_id=job_id,
        questions=[
            "Will you now or in the future require visa sponsorship?",
            "What is your expected salary?",
        ],
    )
    cats = {w.category for w in result.warnings}
    assert "years_experience" in cats
    assert "sponsorship" in cats or "work_authorization" in cats
    assert "degree" in cats
    assert "salary" in cats
    assert all(w.hard_block is False for w in result.warnings)
    sponsorship = [w for w in result.warnings if w.category == "sponsorship"]
    assert sponsorship
    assert "soft" in sponsorship[0].message.lower() or "warn" in sponsorship[0].message.lower()


def test_knockout_job_not_found(monkeypatch):
    _reset_db(monkeypatch)
    from openrole.agents.apply_knockouts import ApplyKnockoutError

    with pytest.raises(ApplyKnockoutError, match="not found"):
        scan_knockouts(job_id="missing-id", questions=["Why us?"])


# ── STAR bank ─────────────────────────────────────────────────────────


def test_star_bank_sync_and_match(tmp_path, monkeypatch):
    _reset_db(monkeypatch)
    resume = tmp_path / "resume.md"
    resume.write_text(
        "# Jane Doe\n\n"
        "- Led cross-functional ML team to ship a ranking model under latency constraints\n"
        "- Resolved a production security incident by hardening auth and adding monitoring\n"
        "- Collaborated with product to clarify ambiguous requirements for an LLM feature\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("CANDIDATE_RESUME_PATHS", str(resume))
    monkeypatch.setenv("CANDIDATE_NAME", "Jane Doe")
    get_settings.cache_clear()

    bank_path = tmp_path / "star_bank.json"
    monkeypatch.setattr("openrole.agents.star_bank._STAR_BANK_PATH", bank_path)

    job_id = _seed_job(
        description="Looking for ML engineers who can lead projects and handle ambiguity.",
        raw_payload={
            "evaluation": {
                "machine_summary": {
                    "top_strengths": ["Strong ML systems experience with PyTorch"],
                }
            }
        },
    )

    out = sync_star_bank(job_id=job_id)
    assert out["status"] == "ok"
    assert out["story_count"] >= 3
    assert bank_path.is_file()

    matches = match_stories_to_questions(
        ["Tell me about a time you led a project under pressure"],
        jd_text="ML leadership latency",
        top_n=1,
    )
    assert matches
    assert matches[0].score >= 0
    assert matches[0].story_id


def test_star_score_prefers_tag_overlap():
    story = StarStory(
        id="s1",
        title="Led incident response",
        theme="security",
        action="I led the security incident response and fixed auth.",
        result="Reduced risk.",
        tags=["security", "leadership", "incident"],
    )
    q = tokenize("Tell me about a security leadership incident")
    high = score_story(story, q, [])
    low = score_story(story, tokenize("favorite color and hobbies"), [])
    assert high > low


# ── Draft (mocked LLM) ────────────────────────────────────────────────


@patch("openrole.agents.app_assistant.get_chat_model")
def test_draft_includes_knockouts_and_star(mock_model, tmp_path, monkeypatch):
    _reset_db(monkeypatch)
    resume = tmp_path / "resume.md"
    resume.write_text(
        "Jane Doe\nCMU MS\n- Built distributed training pipelines with PyTorch\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("CANDIDATE_RESUME_PATHS", str(resume))
    monkeypatch.setenv("CANDIDATE_NAME", "Jane Doe")
    monkeypatch.setenv("CANDIDATE_VISA_STATUS", "F-1 OPT")
    get_settings.cache_clear()

    bank_path = tmp_path / "star_bank.json"
    monkeypatch.setattr("openrole.agents.star_bank._STAR_BANK_PATH", bank_path)

    job_id = _seed_job(
        description="5+ years experience. No visa sponsorship. Python and PyTorch required.",
    )

    mock_llm = MagicMock()
    mock_llm.invoke.return_value = MagicMock(
        content="""
        {
          "answers": [
            {"question": "Why Acme?", "answer": "I built ML pipelines at CMU.", "notes": null}
          ],
          "tone_notes": "Keep concise"
        }
        """
    )
    mock_model.return_value = mock_llm

    out = draft_application_answers(job_id=job_id, questions=["Why Acme?"])
    assert out["status"] == "ok"
    assert out["draft"]["answers"][0]["answer"]
    assert "knockout_warnings" in out
    assert isinstance(out["knockout_warnings"], list)
    assert any(w["category"] in ("sponsorship", "years_experience") for w in out["knockout_warnings"])
    assert "star_matches" in out


# ── Greenhouse fill ───────────────────────────────────────────────────


def test_greenhouse_fill_dry_run(tmp_path, monkeypatch):
    _reset_db(monkeypatch)
    monkeypatch.setenv("CANDIDATE_NAME", "Jane Doe")
    monkeypatch.setenv("CANDIDATE_LINKEDIN_URL", "https://linkedin.com/in/jane")
    get_settings.cache_clear()

    job_id = _seed_job(
        description="Great role",
        apply_url="https://boards.greenhouse.io/acme/jobs/999",
        raw_payload={
            "documents": {"tailored_pdf_path": str(tmp_path / "missing.pdf")},
        },
    )

    out = fill_greenhouse_application(job_id=job_id, dry_run=True, headless=True)
    assert out["dry_run"] is True
    assert out["submit_clicked"] is False
    assert out["status"] == "dry_run"
    assert any("Workday" in lim or "Submit" in lim or "Conservative" in lim for lim in out["limitations"])
    labels = {f["label"] for f in out["filled_fields"]}
    assert "full_name" in labels or "first_name" in labels


def test_greenhouse_fill_skips_browser_when_unavailable(tmp_path, monkeypatch):
    _reset_db(monkeypatch)
    monkeypatch.setenv("CANDIDATE_NAME", "Jane Doe")
    get_settings.cache_clear()
    job_id = _seed_job(description="Role", apply_url="https://boards.greenhouse.io/acme/jobs/1")

    from openrole.agents.greenhouse_fill import GreenhouseFillError

    with patch(
        "openrole.agents.greenhouse_fill._run_browser_fill",
        side_effect=GreenhouseFillError("No Chromium for Patchright"),
    ):
        with pytest.raises(GreenhouseFillError, match="Chromium|patchright"):
            fill_greenhouse_application(job_id=job_id, dry_run=False)


def test_greenhouse_fill_never_marks_submit(tmp_path, monkeypatch):
    """Even a mocked successful fill must report submit_clicked=False."""
    _reset_db(monkeypatch)
    monkeypatch.setenv("CANDIDATE_NAME", "Jane Doe")
    get_settings.cache_clear()
    job_id = _seed_job(description="Role", apply_url="https://boards.greenhouse.io/acme/jobs/1")

    fake_fields = [
        {"label": "First Name", "value": "Jane", "filled": True, "field_type": "text"},
    ]

    def _fake_fill(**kwargs):
        from openrole.schemas.application import GreenhouseFilledField

        return (
            [GreenhouseFilledField(**fake_fields[0])],
            str(tmp_path / "shot.png"),
            None,
        )

    with patch("openrole.agents.greenhouse_fill._run_browser_fill", side_effect=_fake_fill):
        out = fill_greenhouse_application(job_id=job_id, dry_run=False, take_screenshot=False)
    assert out["submit_clicked"] is False
    assert out["status"] == "filled_pending_review"
    assert out["filled_fields"][0]["filled"] is True


# ── API routes (TestClient) ───────────────────────────────────────────


def test_apply_assist_api_knockouts_and_star_sync(tmp_path, monkeypatch):
    pytest.importorskip("fastapi")
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    db_file = tmp_path / "apply_assist_api.db"
    _reset_db(monkeypatch, db_url=f"sqlite:///{db_file}")
    resume = tmp_path / "r.md"
    resume.write_text("- Built ML systems with strong collaboration across teams\n", encoding="utf-8")
    monkeypatch.setenv("CANDIDATE_RESUME_PATHS", str(resume))
    monkeypatch.setenv("CANDIDATE_NAME", "Jane")
    monkeypatch.setenv("CANDIDATE_YEARS_EXPERIENCE", "2")
    get_settings.cache_clear()
    db_session._engine = None
    db_session._SessionLocal = None
    init_db()

    bank_path = tmp_path / "star_bank.json"
    monkeypatch.setattr("openrole.agents.star_bank._STAR_BANK_PATH", bank_path)

    job_id = _seed_job(description="Bachelor's degree required. 3+ years experience.")

    from openrole.api.routes import apply_assist as apply_routes

    mini = FastAPI()
    mini.include_router(apply_routes.router, prefix="/api")
    client = TestClient(mini)

    r = client.post("/api/apply-assist/knockouts", json={"job_id": job_id, "questions": []})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["job_id"] == job_id
    assert isinstance(body["warnings"], list)

    r2 = client.post("/api/apply-assist/star-bank/sync", json={"job_id": job_id})
    assert r2.status_code == 200, r2.text
    assert r2.json()["story_count"] >= 1

    r3 = client.post(
        "/api/apply-assist/greenhouse-fill",
        json={"job_id": job_id, "dry_run": True},
    )
    assert r3.status_code == 200, r3.text
    assert r3.json()["submit_clicked"] is False


def test_prepare_application_node_surfaces_knockouts(tmp_path, monkeypatch):
    _reset_db(monkeypatch)
    monkeypatch.setenv("CANDIDATE_YEARS_EXPERIENCE", "1")
    get_settings.cache_clear()
    job_id = _seed_job(description="Requires 8+ years of experience. No sponsorship.")

    from openrole.graph.nodes.apply import prepare_application_node

    out = prepare_application_node(
        {
            "job_id": job_id,
            "pipeline_options": {
                "application_questions": ["Will you require sponsorship?"],
            },
        }
    )
    assert out["pipeline_stage"] == "application_prepared"
    assert out.get("application_knockouts")
    assert any("knockout" in w for w in out.get("warnings") or [])


def test_candidate_only_questions_are_never_drafted():
    from openrole.agents.app_assistant import is_candidate_only_question

    for q in (
        "Will you now or in the future require sponsorship?",
        "Are you legally authorized to work in the US?",
        "What is your gender?",
        "Please select your race/ethnicity",
        "Are you a protected veteran?",
        "Do you have a disability?",
    ):
        assert is_candidate_only_question(q), q
    for q in (
        "Describe a time you had to trace a hard bug.",
        "Why do you want to work at Stripe?",
        "Link to your GitHub",
    ):
        assert not is_candidate_only_question(q), q


def test_personal_fact_questions_are_left_for_candidate():
    from openrole.agents.app_assistant import is_candidate_only_question

    for q in (
        "Have you ever interviewed at Anthropic before?*",
        "Please read the arbitration agreement below*",
        "Are you open to relocation for this role? *",
        "What is the address from which you plan on working?",
        "What are your salary expectations?",
        "How did you hear about us?",
        "Were you referred by an employee?",
        "What is your earliest start date?",
        "When is the earliest you can start full time? [Spring 2027 | Summer 2027]",
        "We don't have set working hours, and nights and weekend hours are not uncommon. Are you ready for this?",
    ):
        assert is_candidate_only_question(q), q
    for q in ("Why Anthropic?", "Additional Information", "Describe a project you are proud of."):
        assert not is_candidate_only_question(q), q


def test_live_form_personal_facts_and_word_fragment_false_positives():
    from openrole.agents.app_assistant import is_candidate_only_question

    # Answered by the model on live Perpay / IXL forms before this guard.
    for q in (
        "Did you attend a fall career fair?",
        "Which one of the following IXL office locations would you prefer? [-- | San Mateo, CA | Raleigh, NC]",
        "This position requires you to be in our San Mateo, CA, headquarters office. Will you please confirm "
        "your ability to commit to this requirement? [-- | Yes | No]",
        "Have you attended one of our info sessions?",
        "Did you attend any of our campus events?",
        "Have you spoken with anyone at IXL?",
        "What is your age?",
    ):
        assert is_candidate_only_question(q), q
    # "preferred" contains "referr", "language"/"manage" end in "age", "address this".
    for q in (
        "What is your preferred programming language?",
        "Which school did you attend or are you attending for your undergraduate degree?",
        "How do you manage competing priorities?",
        "How would you address this challenge?",
        "In terms of impact, what project are you proudest of?",
        "Imagine you're building a computer vision system to track objects in videos. What challenges do you expect?",
    ):
        assert not is_candidate_only_question(q), q


def test_legacy_application_draft_hides_guesses_and_leaves_other_answers():
    from openrole.agents.app_assistant import reviewable_application_draft
    from openrole.agents.greenhouse_fill import _option_answer_for_field

    relocation = "Are you open to relocation?"
    saved = {"answers": [
        {"question": relocation, "answer": "Yes"},
        {"question": "Please read the arbitration agreement below*", "answer": "I agree"},
        {"question": "Why this role?", "answer": "I enjoy working with data."},
    ]}
    answers = reviewable_application_draft(saved)["answers"]
    assert [item["answer"] for item in answers] == ["", "", "I enjoy working with data."]
    assert saved["answers"][0]["answer"] == "Yes"
    assert _option_answer_for_field(
        {"label": "Are you available to work weekends?", "options": ["Yes", "No"]},
        {},
        saved["answers"],
    ) is None


def test_location_and_office_day_questions_are_not_guessed(monkeypatch):
    """Live Notion form: "Location" got an invented "San Francisco, CA (open to
    New York, NY as well)" and Anchor Days got "...No accommodation needed"."""
    from openrole.agents import app_assistant as aa

    anchor = (
        "We work from our offices on Mondays, Tuesdays, and Thursdays (Anchor Days). "
        "If you need an accommodation, let us know. Can you meet this expectation?"
    )
    for q in (anchor, "Do you need any accommodations during the interview process?"):
        assert aa.is_candidate_only_question(q), q

    monkeypatch.setattr(aa, "known_location", lambda: None)
    for q in ("Location", "Location (City) *", "Where are you currently located?", "Current city"):
        assert aa.is_location_question(q), q
        assert aa.is_candidate_only_question(q), q
    for q in ("Why Notion?", "Describe your experience with distributed systems.", "Citizenship"):
        assert not aa.is_location_question(q), q

    # With her location set, it is filled verbatim (never by the model).
    monkeypatch.setattr(aa, "known_location", lambda: "Pittsburgh, PA")
    assert not aa.is_candidate_only_question("Location")
    assert aa.is_candidate_only_question(anchor)


@patch("openrole.agents.app_assistant.get_chat_model")
def test_location_answer_comes_from_setting_not_the_model(mock_model, tmp_path, monkeypatch):
    _reset_db(monkeypatch)
    resume = tmp_path / "resume.md"
    resume.write_text("Jane Doe\nCMU MS\n- Built pipelines\n", encoding="utf-8")
    monkeypatch.setenv("CANDIDATE_RESUME_PATHS", str(resume))
    monkeypatch.setenv("CANDIDATE_LOCATION", "Pittsburgh, PA")
    get_settings.cache_clear()
    monkeypatch.setattr("openrole.agents.star_bank._STAR_BANK_PATH", tmp_path / "star_bank.json")
    job_id = _seed_job(description="San Francisco office. Python.")

    mock_llm = MagicMock()
    mock_llm.invoke.return_value = MagicMock(
        content='{"answers": [{"question": "Location", "answer": "San Francisco, CA"},'
        ' {"question": "Why Acme?", "answer": "I like the product."}]}'
    )
    mock_model.return_value = mock_llm

    out = draft_application_answers(job_id=job_id, questions=["Location", "Why Acme?"])
    answers = {a["question"]: a["answer"] for a in out["draft"]["answers"]}
    assert answers["Location"] == "Pittsburgh, PA"
    sent = mock_llm.invoke.call_args[0][0][-1].content
    assert '"Location"' not in sent  # the model never sees it
    monkeypatch.delenv("CANDIDATE_LOCATION")
    get_settings.cache_clear()
