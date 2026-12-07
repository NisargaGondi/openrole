"""His standing answers: work authorization, sponsorship, relocation (verbatim from settings)."""

from __future__ import annotations

import pytest

import openrole.config as config_mod
from openrole.agents.standing_answers import standing_answer

DETAIL = "Yes. I'm on an F-1 student visa, so I'd start on OPT and would need H-1B sponsorship after that."


@pytest.fixture
def his_answers(monkeypatch):
    monkeypatch.setenv("CANDIDATE_WORK_AUTHORIZED_US", "true")
    monkeypatch.setenv("CANDIDATE_NEEDS_SPONSORSHIP", "true")
    monkeypatch.setenv("CANDIDATE_OPEN_TO_RELOCATION", "true")
    monkeypatch.setenv("CANDIDATE_SPONSORSHIP_DETAIL", DETAIL)
    config_mod.get_settings.cache_clear()
    yield
    config_mod.get_settings.cache_clear()


# Real questions from saved application drafts (Greenhouse / Ashby / Lever forms).
ANSWERED = [
    ("Are you legally authorized to work in the United States?", "Yes"),
    ("Are you legally authorized to work in the United States on a full-time basis?", "Yes"),
    ("Are you authorized to work lawfully in the US? [Other | No | Yes]", "Yes"),
    ("Are you authorized to work in the country you currently reside in? [Yes | No]", "Yes"),
    ("Are you legally authorized to work in the country where this role is located, for any employer?", "Yes"),
    ("Are you authorized to work in the country for which you applied? *", "Yes"),
    ("Do you require visa sponsorship? *", "Yes"),
    ("Will you require work visa sponsorship now or in the future? [-- | Yes | No]", "Yes"),
    ("Will you now or will you in the future require employment visa sponsorship? "
     "[Yes, I will require Harvey to sponsor my employment | No, I do not require sponsorship to work in this country]",
     "Yes, I will require Harvey to sponsor my employment"),
    ("If working in the US, will you now, or in the future, require sponsorship for employment visa status "
     "(e.g., H-1B visa) to legally work in the US?*", "Yes"),
    ("Will you now or in the future require Laminar to commence (sponsor) an immigration case in order to employ you?",
     "Yes"),
    ("Will you now or in the future require Plaid to provide immigration-related support or sponsorship in order to "
     "employ you?", "Yes"),
    ("If you answered 'Yes' to requiring sponsorship now or in the future, please feel free to provide additional "
     "details (Optional)", DETAIL),
    ("Are you open to relocation for this role? *", "Yes"),
    ("Do you currently live or are you willing to relocate to the job's location?*", "Yes"),
    ("If you do not currently live a commutable distance to our San Mateo, CA, office, will you please let us know "
     "if you plan to relocate?", "Yes, I'm open to relocating."),
]

# Conditions he did not answer, office attendance, addresses, other countries.
LEFT_FOR_HIM = [
    "Are you legally authorized to work in the United States without restriction?",
    "Do you have the legal right to work in the country where you would be employed, without visa sponsorship? "
    "[Yes | No | Not sure]",
    "Are you a U.S. citizen or permanent resident?",
    "Are you authorized to work in Canada?",
    "Are you authorized to work in the location(s) you selected in your previous response?",
    "What is your current work authorization status?",
    'What is the address from which you plan on working? If you would need to relocate, please type "relocating".',
    "Are you able to come in to the San Francisco office, at least, on a hybrid basis? "
    "[Yes, I live locally | Yes, but I will need to relocate | No. I do not live locally nor do I plan to relocate]",
    "Engineering primarily works in office (4 days/week) New York, NY for this role. Are you able to work in NYC? "
    "[Yes, I can work in New York | Yes, but I would require relocation | No, not interested]",
    "Which of Harvey's offices would you be able to work from? [I'm based in the city | I'm open to relocating]",
    "Are you open to relocation? Relocation assistance is not provided.",
    "Will you require sponsorship? [Yes, H-1B | Yes, TN | No]",  # two Yes options: ambiguous
    # Radio options that an older form read saved as questions.
    "Yes, but I would require relocation",
    "No, not interested working in person or relocation",
    "We're a fully in-person team. Would you relocate to San Francisco?",
]


@pytest.mark.parametrize(("question", "expected"), ANSWERED)
def test_standing_answers_fill_real_questions(his_answers, question, expected):
    found = standing_answer(question, us_job=True)
    assert found is not None, question
    assert found.answer == expected


@pytest.mark.parametrize("question", LEFT_FOR_HIM)
def test_conditions_and_office_questions_stay_for_him(his_answers, question):
    assert standing_answer(question, us_job=True) is None


def test_unset_settings_leave_everything_blank():
    for question, _ in ANSWERED:
        assert standing_answer(question, us_job=True) is None, question


def test_job_country_questions_need_a_us_job(his_answers):
    question = "Are you authorized to work in the country for which you applied? *"
    assert standing_answer(question, us_job=None) is None
    assert standing_answer(question, us_job=False) is None
    # Naming the US does not depend on the job.
    assert standing_answer("Are you legally authorized to work in the United States?", us_job=False).answer == "Yes"
    # He needs sponsorship for the US, not for every country.
    assert standing_answer("Do you require visa sponsorship?", us_job=False) is None


def test_review_draft_fills_standing_answers_and_hides_the_rest(his_answers):
    from openrole.agents.app_assistant import reviewable_application_draft

    saved = {"answers": [
        {"question": "Are you authorized to work in the country for which you applied? *", "answer": ""},
        {"question": "Will you require work visa sponsorship now or in the future? [-- | Yes | No]", "answer": "No"},
        {"question": "Did you attend a fall career fair?", "answer": "Yes, I attended CMU's fall career fair."},
        {"question": "Why this role?", "answer": "I like the product."},
    ]}
    answers = reviewable_application_draft(saved, locations=["San Mateo, CA"])["answers"]
    assert [a["answer"] for a in answers] == ["Yes", "Yes", "", "I like the product."]
    assert [a.get("standing") for a in answers] == ["work_authorization", "sponsorship", None, None]
    # No job location: the job-country question stays for him.
    assert reviewable_application_draft(saved)["answers"][0]["answer"] == ""


def test_form_filler_uses_live_options_and_never_free_text_in_a_select(his_answers):
    from openrole.agents.greenhouse_fill import _option_answer_for_field, plan_application_fields

    saved = [{"question": "Are you authorized to work in the country for which you applied?", "answer": "Yes",
              "standing": "work_authorization"}]
    field = {"label": "Are you authorized to work in the country for which you applied?",
             "options": ["Yes, I am authorized", "No, I am not authorized"], "type": "select"}
    assert _option_answer_for_field(field, {}, saved) == "Yes, I am authorized"
    # Not in the saved draft and no country named: left for him.
    assert _option_answer_for_field(field, {}, []) is None

    relocation = {"label": "Are you willing to relocate?", "options": ["Open to it", "Not at this time"],
                  "type": "select"}
    assert _option_answer_for_field(relocation, {}, []) is None  # no clear Yes option

    plan = plan_application_fields([
        {"id": "q1", "label": "Do you require visa sponsorship?", "type": "select", "options": ["Yes", "No"]},
        {"id": "q2", "label": "Are you a U.S. citizen?", "type": "select", "options": ["Yes", "No"]},
    ], {}, [], None)
    assert (plan[0]["value"], plan[0]["source"], plan[0]["status"]) == ("Yes", "Your standing answer", "proposed")
    assert plan[1]["value"] is None and plan[1]["reason"] == "Use your answer for this application."


def test_shortlist_marks_no_sponsorship_ineligible_only_when_he_needs_it(monkeypatch):
    from openrole.agents.shortlist import assess_shortlist

    jd = ("<h3>Requirements</h3><ul><li>Bachelor's or Master's in Computer Science</li>"
          "<li>Please note: we are unable to sponsor or take over sponsorship of an employment visa at this time.</li>"
          "</ul>" + " Build ranking models for care navigation." * 20)
    kwargs = dict(title="Associate Applied Scientist", description=jd, locations=["New York, NY"],
                  raw={"source_job_description": jd})
    unset = assess_shortlist(**kwargs)
    assert any(e["reason"] == "Confirm the work-authorization route with this employer" for e in unset.evidence)

    monkeypatch.setenv("CANDIDATE_NEEDS_SPONSORSHIP", "true")
    config_mod.get_settings.cache_clear()
    needs = assess_shortlist(**kwargs)
    assert needs.status == "ineligible"
    assert any(e["reason"].startswith("Employer will not sponsor") for e in needs.evidence)


@pytest.mark.parametrize(("line", "status"), [
    ("*This position is generally not eligible for new visa**sponsorship.", "ineligible"),
    ("We are unable to offer visa sponsorship for this role.", "ineligible"),
    ("Visa sponsorship is not available for this position.", "ineligible"),
    ("Candidates must be able to obtain and maintain a Secret security clearance.", "ineligible"),
    ("Must be a U.S. Person due to export control regulations.", "ineligible"),
])
def test_real_posting_authorization_lines_block_the_shortlist(his_answers, line, status):
    from openrole.agents.shortlist import assess_shortlist

    text = f"Requirements:\n{line}\nBS in Computer Science."
    result = assess_shortlist(title="Security Engineer", description=text, locations=["Boston, MA"],
                              raw={"source_job_description": text})
    assert result.status == status, result.to_dict()


@pytest.mark.parametrize(("text", "reason"), [
    ("About the role: We’re looking for a Senior Product Security Engineer to help ship secure products.",
     "Posting describes a senior role"),
    ("This is a senior individual contributor role on the safety team.", "Posting describes a senior role"),
    ("Requirements:\n* Bachelor’s degree with 12+ years of related experience, Master’s degree with 8+ years of related "
     "experience, or PhD with 5+ years of related experience", "Minimum 5 years exceeds the configured 2"),
    ("Requirements:\n* Experience in application security, typically 5+ years, or equivalent experience.",
     "Minimum 5 years exceeds the configured 2"),
])
def test_senior_roles_described_in_the_body_are_stretch(monkeypatch, text, reason):
    from openrole.agents.shortlist import assess_shortlist
    from openrole.config import get_settings

    monkeypatch.setenv("CANDIDATE_YEARS_EXPERIENCE", "2")
    get_settings.cache_clear()
    result = assess_shortlist(title="Product Security Engineer", description=text, locations=["Remote, US"],
                              raw={"source_job_description": text})
    assert result.status == "stretch" and reason in {e["reason"] for e in result.to_dict()["evidence"]}


def test_junior_role_mentioning_senior_teammates_is_not_stretch(monkeypatch):
    from openrole.agents.shortlist import assess_shortlist
    from openrole.config import get_settings

    monkeypatch.setenv("CANDIDATE_YEARS_EXPERIENCE", "2")
    get_settings.cache_clear()
    text = "You will assist senior offensive security engineers. This role is a development path to Senior Engineer."
    result = assess_shortlist(title="Security Engineer, New Grad", description=text, locations=["Remote, US"],
                              raw={"source_job_description": text})
    assert "Posting describes a senior role" not in {e["reason"] for e in result.to_dict()["evidence"]}
