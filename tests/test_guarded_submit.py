"""Guarded submit: only when every required field is answered, filled and the form validates."""

from openrole.agents.greenhouse_fill import submit_blockers
from openrole.schemas.application import GreenhouseFilledField


class FakePage:
    def __init__(self, challenge=False, invalid=()):
        self.challenge, self.invalid = challenge, list(invalid)

    def evaluate(self, js):
        return self.challenge if "iframe" in js else self.invalid


def _plan(required_unanswered=0):
    return {
        "required_unanswered": required_unanswered,
        "resume": {"path": "/tmp/r.pdf"},
        "fields": [
            {"id": "f1", "label": "Name", "required": True, "status": "ready"},
            {"id": "f2", "label": "Resume", "required": True, "status": "attachment"},
            {"id": "f3", "label": "Twitter", "required": False, "status": "optional_blank"},
        ],
    }


def _filled(*ids):
    return [GreenhouseFilledField(label=i, selector_hint=i, value="x", filled=True) for i in ids]


def test_clean_form_has_no_blockers():
    assert submit_blockers(FakePage(), _plan(), _filled("f1", "f2"), "/tmp/r.pdf") == []


def test_unanswered_unconfirmed_resume_captcha_and_invalid_all_block():
    assert submit_blockers(FakePage(), _plan(2), _filled("f1", "f2"), "/tmp/r.pdf")
    assert submit_blockers(FakePage(), _plan(), _filled("f2"), "/tmp/r.pdf")  # Name not confirmed
    assert submit_blockers(FakePage(), _plan(), _filled("f1"), None)  # resume not uploaded
    assert submit_blockers(FakePage(challenge=True), _plan(), _filled("f1", "f2"), "/tmp/r.pdf")
    assert submit_blockers(FakePage(invalid=["email"]), _plan(), _filled("f1", "f2"), "/tmp/r.pdf")


def test_profile_fields_cover_legal_names_github_and_graduation_season():
    from openrole.agents.greenhouse_fill import plan_application_fields

    fields = [
        {"label": "Legal First Name", "type": "text", "required": True},
        {"label": "Legal Last Name", "type": "text", "required": True},
        {"label": "GitHub or personal website", "type": "text", "required": True},
        {"label": "What is your ancitipated graduation season?", "type": "radio", "required": True,
         "options": ["Winter 2027", "Spring 2027", "Fall 2027"]},
    ]
    values = {"first_name": "Ada", "last_name": "Lovelace", "github": "https://github.com/ada", "graduation": "May 2027"}
    plan = plan_application_fields(fields, values, [], None)
    assert [row["value"] for row in plan] == ["Ada", "Lovelace", "https://github.com/ada", "Spring 2027"]


def test_us_or_uk_work_questions_use_us_answers(monkeypatch):
    from openrole.agents import standing_answers

    s = standing_answers.get_settings()
    monkeypatch.setattr(s, "candidate_work_authorized_us", True, raising=False)
    monkeypatch.setattr(s, "candidate_needs_sponsorship", True, raising=False)
    auth = standing_answers.standing_answer(
        "Are you legally authorized to work in the United States or the United Kingdom? (Yes / No)", us_job=True)
    spons = standing_answers.standing_answer(
        "Will you now, or in the future, require sponsorship in the United States or the United Kingdom? (Yes / No)",
        us_job=True)
    assert auth and auth.answer == "Yes" and spons and spons.answer == "Yes"
    assert standing_answers.standing_answer("Are you authorized to work in Canada? (Yes / No)", us_job=True) is None


def test_role_key_matches_copies_with_bracketed_notes():
    from openrole.agents.autopilot import _role_key

    a = _role_key("c1", "Research Engineer, Cybersecurity RL (Reinforcement Learning)")
    assert a == _role_key("c1", "Research Engineer, Cybersecurity RL")
    assert a != _role_key("c2", "Research Engineer, Cybersecurity RL")
    assert _role_key(None, "x") is None


def test_phone_box_is_filled_when_a_consent_radio_shares_its_label():
    from openrole.agents.greenhouse_fill import plan_application_fields

    fields = [
        {"id": "a", "label": "Phone", "type": "tel", "required": True},
        {"id": "b", "label": "Phone", "type": "radio", "required": True, "options": ["Yes - I consent", "No - I do not consent"]},
        {"id": "c", "label": "Legal First and Last Name", "type": "text", "required": True},
        {"id": "d", "label": "LinkedIn profile URL", "type": "text", "required": True},
    ]
    values = {"phone": "+1 555 0100", "full_name": "Ada Lovelace", "linkedin": "https://linkedin.com/in/ada"}
    plan = {row["id"]: row for row in plan_application_fields(fields, values, [], None)}
    assert plan["a"]["value"] == "+1 555 0100" and not plan["a"]["manual"]
    assert plan["b"]["value"] is None  # SMS consent stays the candidate's choice
    assert plan["c"]["value"] == "Ada Lovelace" and plan["d"]["value"] == "https://linkedin.com/in/ada"


def test_blocked_tailored_resume_is_never_uploaded(tmp_path):
    from openrole.agents.document_paths import resolve_job_pdf_path

    blocked = tmp_path / "Rewrite.pdf"
    blocked.write_bytes(b"%PDF")
    basic = tmp_path / "tailored-cv.pdf"
    basic.write_bytes(b"%PDF")
    raw = {
        "documents": {"tailored_pdf_path": str(basic), "apply_file_stem": "Rewrite"},
        "apply_resume": {"file_stem": "Rewrite", "updated": {"pdf_path": str(blocked)},
                         "cursor_rewrite": {"status": "needs_review"}},
    }
    assert resolve_job_pdf_path(raw) == basic
    raw["apply_resume"]["cursor_rewrite"]["status"] = "done"
    assert resolve_job_pdf_path(raw) == blocked


def test_ready_to_apply_needs_the_tailored_resume(tmp_path):
    from types import SimpleNamespace

    from openrole.db.repository import application_ready

    pdf = tmp_path / "Rewrite.pdf"
    pdf.write_bytes(b"%PDF")
    raw = {
        "application_draft": {"answers": [{"question": "Why?", "answer": "Because."}]},
        "evaluation": {"score": 4.2, "hard_stops": []},
        "documents": {"tailored_pdf_path": str(pdf)},
    }
    assert not application_ready(SimpleNamespace(raw_payload=raw))  # basic CV only
    raw["apply_resume"] = {"method": "path_a_deep_rewrite", "updated": {"pdf_path": str(pdf)},
                           "cursor_rewrite": {"status": "done"}}
    assert application_ready(SimpleNamespace(raw_payload=raw))
    raw["apply_resume"]["updated"]["pdf_path"] = str(tmp_path / "missing.pdf")
    assert not application_ready(SimpleNamespace(raw_payload=raw))  # only the fallback exists
    raw["apply_resume"]["updated"]["pdf_path"] = str(pdf)
    raw["evaluation"]["hard_stops"] = ["Requires a PhD"]
    assert not application_ready(SimpleNamespace(raw_payload=raw))


def test_fact_gate_ignores_hyphen_fragments_but_keeps_real_claims():
    from openrole.agents.path_a_deep_rewrite import _clean_gate, _gate_issues

    gate = _clean_gate({"verdict": "block", "invented": [], "unsupportedFacts": [{"kind": "tool", "value": "human-"}]})
    assert gate["verdict"] == "pass"
    gate = _clean_gate({"verdict": "block", "invented": [],
                        "unsupportedFacts": [{"kind": "tool", "value": "human-"},
                                             {"kind": "tool", "value": "asynchronous processing"}]})
    assert gate["verdict"] == "block" and _gate_issues(gate) == ["asynchronous processing"]


def test_submit_reservation_survives_retry_and_respects_tracker():
    from openrole.agents.greenhouse_fill import _reserve_submit
    from openrole.db.models import Job, JobStatus
    from openrole.db.session import init_db, session_scope

    init_db()
    with session_scope() as session:
        session.add_all([
            Job(id="new", title="New role"),
            Job(id="tracked", title="Tracked role", raw_payload={"tracker": {"application_submitted": True}}),
            Job(id="interview", title="Interview", status=JobStatus.INTERVIEWING),
        ])
    assert _reserve_submit("new")
    assert not _reserve_submit("new")
    assert not _reserve_submit("tracked")
    assert not _reserve_submit("interview")


def test_submit_confirmation_must_be_new_and_unambiguous():
    from unittest.mock import Mock
    from openrole.agents.greenhouse_fill import _guarded_submit

    page = Mock(url="https://example.test/job")
    button = Mock()
    page.get_by_role.return_value.all.return_value = [button]
    page.evaluate.return_value = False
    page.inner_text.return_value = "Thank you for applying. Your application is incomplete."
    assert not _guarded_submit(page, lambda: True)["confirmed"]
    page.inner_text.side_effect = ["Application form"] + ["Thank you for applying! Email is required."] * 32
    assert not _guarded_submit(page, lambda: True)["confirmed"]
    page.inner_text.side_effect = ["Application form", "Thank you for applying!"]
    assert _guarded_submit(page, lambda: True)["confirmed"]
    page.inner_text.side_effect = None
    button.reset_mock()
    assert not _guarded_submit(page, lambda: False)["clicked"]
    button.click.assert_not_called()
