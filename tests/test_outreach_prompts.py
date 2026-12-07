"""Tests for tier-based outreach prompts."""

from openrole.agents.outreach_prompts import (
    build_draft_system_prompt,
    build_evaluator_system_prompt,
    evaluation_criteria_for_tier,
    infer_tier_from_title,
    resolve_contact_tier,
    tier_label,
)
from openrole.db.models import Contact
from openrole.schemas.contact import ContactTier


def test_resolve_tier_from_metadata():
    contact = Contact(
        company_id="c1",
        full_name="Alex",
        title="Engineering Manager",
        metadata_json={"tier": "HIRING_MANAGER"},
    )
    assert resolve_contact_tier(contact) == ContactTier.HIRING_MANAGER


def test_executive_title_overrides_stale_hiring_manager_metadata():
    contact = Contact(
        company_id="c1",
        full_name="Dave Orr",
        title="Head of Safeguards at Anthropic",
        metadata_json={"tier": "HIRING_MANAGER"},
    )
    assert resolve_contact_tier(contact) == ContactTier.EXECUTIVE


def test_cmu_alumni_override_for_engineer():
    contact = Contact(
        company_id="c1",
        full_name="Angeli J",
        title="Head of Product",
        metadata_json={"tier": "HIRING_MANAGER", "is_cmu_alumni": True},
    )
    assert resolve_contact_tier(contact) == ContactTier.CMU_ALUMNI


def test_cmu_alumni_does_not_override_recruiter():
    contact = Contact(
        company_id="c1",
        full_name="Pat",
        title="Technical Recruiter",
        metadata_json={"tier": "ROLE_RECRUITER", "is_cmu_alumni": True},
    )
    assert resolve_contact_tier(contact) == ContactTier.ROLE_RECRUITER


def test_infer_executive_vs_hiring_manager():
    assert infer_tier_from_title("Head of Safeguards at Anthropic") == ContactTier.EXECUTIVE
    assert infer_tier_from_title("VP of Engineering") == ContactTier.EXECUTIVE
    assert infer_tier_from_title("Engineering Manager, AI Research") == ContactTier.HIRING_MANAGER
    assert infer_tier_from_title("Director of Engineering") == ContactTier.HIRING_MANAGER


def test_infer_recruiter_tiers():
    assert infer_tier_from_title("Technical Recruiter") == ContactTier.ROLE_RECRUITER
    assert infer_tier_from_title("Talent Acquisition Partner") == ContactTier.GENERAL_RECRUITER


def test_infer_engineer():
    assert infer_tier_from_title("Senior Software Engineer") == ContactTier.TEAM_ENGINEER


def test_executive_prompt_is_short_and_routing():
    prompt = build_draft_system_prompt(tier=ContactTier.EXECUTIVE)
    assert "70" in prompt or "100" in prompt
    assert "routing" in prompt.lower() or "who owns hiring" in prompt.lower()


def test_hiring_manager_prompt_is_technical():
    prompt = build_draft_system_prompt(tier=ContactTier.HIRING_MANAGER)
    assert "technical" in prompt.lower() or "builder" in prompt.lower()
    assert "60-100" in prompt


def test_cmu_alumni_prompt_requires_cmu_early():
    prompt = build_draft_system_prompt(tier=ContactTier.CMU_ALUMNI)
    assert "CMU" in prompt or "Carnegie Mellon" in prompt


def test_prompt_includes_human_voice_rules():
    prompt = build_draft_system_prompt(tier=ContactTier.HIRING_MANAGER)
    assert "em dashes" in prompt.lower()
    assert "do not open with a résumé sentence" in prompt.lower()
    assert "HONESTY" in prompt
    # The prompt text itself must not model the punctuation it bans.
    assert "—" not in prompt and "–" not in prompt


def test_prompt_signature_uses_real_program_name():
    prompt = build_draft_system_prompt(
        tier=ContactTier.HIRING_MANAGER,
        graduation="December 2026",
        role_search="ML engineer roles",
    )
    assert "Hi {first name}" in prompt
    assert "Thanks," in prompt
    assert "December 2026" in prompt
    assert "MS Artificial Intelligence Engineering (Information Security)" in prompt
    assert "AI + Information Security" not in prompt
    assert "footer block" not in prompt.lower()


def test_prompt_never_forces_a_copied_closer():
    prompt = build_draft_system_prompt(tier=ContactTier.TEAM_ENGINEER, role_title="ML Engineer")
    assert "MUST be the last sentence" not in prompt
    assert "do not" in prompt.lower() and "word for word" in prompt.lower()
    assert "two or three lines on what the team actually screens for" not in prompt


def test_general_recruiter_prompt_avoids_jargon():
    prompt = build_draft_system_prompt(tier=ContactTier.GENERAL_RECRUITER)
    assert "plain language" in prompt.lower() or "jargon" in prompt.lower()


def test_evaluator_criteria_vary_by_tier():
    exec_c = evaluation_criteria_for_tier(ContactTier.EXECUTIVE)
    eng_c = evaluation_criteria_for_tier(ContactTier.TEAM_ENGINEER)
    assert exec_c != eng_c
    assert any("70" in c for c in exec_c)


def test_evaluator_cmu_requires_cmu_mention():
    criteria = evaluation_criteria_for_tier(ContactTier.CMU_ALUMNI)
    assert any("CMU" in c for c in criteria)


def test_evaluator_system_prompt_includes_tier():
    prompt = build_evaluator_system_prompt(tier=ContactTier.EXECUTIVE)
    assert "EXECUTIVE" in prompt


def test_tier_label():
    assert "executive" in tier_label(ContactTier.EXECUTIVE).lower()
    assert "recruiter" in tier_label(ContactTier.GENERAL_RECRUITER).lower()


def test_tier_ctas_are_distinct_intents():
    from openrole.agents.outreach_prompts import format_tier_cta

    alumni = format_tier_cta(ContactTier.CMU_ALUMNI, company="Google", role_title="Infosec Engineer")
    exec_cta = format_tier_cta(ContactTier.EXECUTIVE, company="Google", role_title="Infosec Engineer")
    eng = format_tier_cta(ContactTier.TEAM_ENGINEER, company="Google", role_title="Infosec Engineer")
    hm = format_tier_cta(ContactTier.HIRING_MANAGER, company="Google", role_title="Infosec Engineer")
    recruiter = format_tier_cta(ContactTier.ROLE_RECRUITER, role_title="Infosec Engineer")
    assert "minutes" in alumni.lower()
    assert "who" in exec_cta.lower() and "hiring" in exec_cta.lower()
    assert "question" in eng.lower()
    assert "15 minutes" in hm.lower() or "short call" in hm.lower()
    assert "resume" in recruiter.lower()
    assert len({alumni, exec_cta, eng, hm, recruiter}) == 5
    prompt = build_draft_system_prompt(
        tier=ContactTier.CMU_ALUMNI,
        company="Google",
        role_title="Infosec Engineer",
    )
    assert "Google" in prompt


def test_short_role_title_strips_noise_keeps_meaning():
    from openrole.agents.outreach_prompts import short_role_title

    assert short_role_title("Software Engineer, New Grad") == "Software Engineer, New Grad"
    assert (
        short_role_title("Software Engineer Graduate (TikTok Vertical Recommendation) - 2027 Start")
        == "Software Engineer Graduate"
    )


def test_voice_lint_catches_template_tells():
    from openrole.agents.voice import lint_message, scrub_subject, scrub_text

    body = (
        "Hi Sam,\n\nI'm a Carnegie Mellon master's student in AI, graduating May 2027. "
        "Your recent posts caught my eye — it maps to my work!\n\nThanks,\nNisarga"
    )
    problems = " ".join(lint_message(body=body, subject="Agents @ ACME LABS", max_words=100))
    assert "stock" in problems.lower()
    assert "dashes" in problems
    assert "exclamation" in problems
    assert "posts/talks" in problems
    assert "résumé sentence" in problems
    assert '"@"' in problems
    clean = scrub_text("Built X — fast.\n\n\n\nI hope this email finds you well. Next.")
    assert "—" not in clean and "hope this email" not in clean.lower()
    assert scrub_subject("Agents @ Acme") == "Agents at Acme"


def test_voice_lint_flags_sentences_shared_with_colleague_drafts():
    from openrole.agents.voice import lint_message

    shared = "I co-built an evaluation pipeline for LLM agents and tested it on three public benchmarks"
    problems = lint_message(body=f"Hi A, {shared}. Thoughts?", sibling_bodies=[f"Hi B, {shared}. Ok?"])
    assert any("colleague" in p for p in problems)
    assert lint_message(body="Hi A, short and specific note. What do you look for?") == []


def test_voice_lint_does_not_count_the_role_title_as_a_copied_opening():
    from openrole.agents.voice import lint_message

    title = "Research Engineer, Cybersecurity RL"
    a = f"Hi Ana,\n\nI applied to the {title} role at Anthropic last week.\n\nCould you point me to the right person?"
    b = f"Hi Ben,\n\nI applied to the {title} role at Anthropic last week.\n\nWho owns hiring for this team?"
    # Same opening sentence apart from the title: still a template.
    assert any("colleague" in p for p in lint_message(body=a, sibling_bodies=[b]))
    # Different openings that both name the role: not a template once the title is ignored.
    c = f"Hi Ana,\n\nI'm a CMU MS student and I applied to the {title} role.\n\nCould you point me to the right person?"
    d = f"Hi Ben,\n\nMy eval work is why I applied to the {title} role.\n\nWho owns hiring for this team?"
    assert any("colleague" in p for p in lint_message(body=c, sibling_bodies=[d]))
    assert not any("colleague" in p for p in lint_message(
        body=c, sibling_bodies=[d], ignore_phrases=(title, "Anthropic")))


def test_voice_lint_allows_one_shared_project_sentence_but_not_a_pasted_paragraph():
    from openrole.agents.voice import lint_message

    fact = "I built the Python evaluation pipeline and benchmarked it on AgentDojo, RedCode, and HarmBench."
    a = f"Hi Ann,\n\nYour post on agent red-teaming stuck with me.\n\nAt CyLab {fact}\n\nWhat does your team need most?"
    b = f"Hi Ben,\n\nI applied to the ML role last week.\n\nFor Self-Evolving Defense {fact}\n\nWho should I talk to?"
    assert not any("colleague" in p for p in lint_message(body=a, sibling_bodies=[b]))
    pasted = ("I built the Python evaluation pipeline and benchmarked it on AgentDojo, RedCode, and HarmBench, "
              "then turned failed attacks into reusable policies.")
    c = f"Hi Ann,\n\nYour post on agent red-teaming stuck with me.\n\n{pasted}\n\nWhat does your team need most?"
    d = f"Hi Ben,\n\nI applied to the ML role last week.\n\n{pasted}\n\nWho should I talk to?"
    assert any("colleague" in p for p in lint_message(body=c, sibling_bodies=[d]))
