"""Outreach draft prompts keyed by contact tier (executive, HM, engineer, alumni, recruiter)."""

from __future__ import annotations

import re
from typing import Any

from openrole.db.models import Contact
from openrole.schemas.contact import ContactTier

from openrole.agents.voice import HONESTY_RULES, STUDENT_VOICE

# Exact program name (career-ops cv.md and every resume). The old prompts
# printed "M.S. AI + Information Security" in 81% of saved emails.
PROGRAM_LINE = "MS Artificial Intelligence Engineering (Information Security), Carnegie Mellon"

_JSON_FORMAT = (
    'Return ONLY JSON: {"email": {"subject": "...", "body": "..."}, '
    '"linkedin": {"subject": null, "body": "..."}}. '
    "Write the email body as normal prose with \\n line breaks. No placeholders such as [Name]."
)

# Kept under this name because other modules import it.
_HUMAN_VOICE_RULES = STUDENT_VOICE + "\n" + HONESTY_RULES

_COMMON_RULES = (
    "CANDIDATE FACTS come only from candidate_profile.full_context. Choose the ONE project or "
    "experience that best fits this person's team and the role's requirements. For software, data "
    "or product roles that is often a software project rather than the security research. Describe "
    "it in plain words with the candidate's real role in it (as worded in the context), and spell "
    "out acronyms or leave them out.\n\n" + _HUMAN_VOICE_RULES
)

_EMAIL_FORMAT = (
    "EMAIL FORMAT:\n"
    "- First line: 'Hi {first name},'\n"
    "- Two or three short paragraphs. The first sentence says why you are writing to this person.\n"
    "- The ask comes last and is a real question ending with '?'. Only one ask.\n"
    "- Sign off with these lines exactly (blank line before the signature line):\n"
    "  Thanks,\n"
    "  {candidate first name}\n"
    "\n"
    "  {candidate full name} | " + PROGRAM_LINE + " | {candidate linkedin url}\n"
    "- No other footer, no phone number, no 'Best regards'."
)

_VISA_RULE = (
    "WORK AUTHORIZATION: say nothing about visas, OPT, CPT or sponsorship unless the contact is a "
    "recruiter. For recruiters use candidate_profile.visa_status exactly as written, in one short "
    "clause. Use candidate_profile.graduation exactly; never invent a date."
)

_STYLE_EXAMPLES = """\
STYLE EXAMPLES. These are about a different, fictional candidate. Match the register and length only. Never copy their facts, projects or sentences.

Subject: Perception new grad role
Hi Dana,
I'm applying to the perception new grad role on your team. I'm a master's student at CMU, and last semester I rewrote our lab's camera calibration code, which cut setup on the test rig from about an hour to ten minutes.
What do you look for in new grads on the team beyond the interviews?
Thanks,
Alex

Subject: Data platform engineer role
Hi Priya,
I just applied to the data platform engineer role. I'm finishing a master's at CMU and spent the summer writing Spark ingestion jobs for a research lab.
Do you know who is hiring for this role? I'd like to send them a short note.
Thanks,
Alex
"""

# Per contact type: who they are, what we want from them, how to ask, limits.
# "ask" is an intent plus sample phrasings. The model must word it itself;
# copying one closer verbatim is what made 80% of emails end identically.
_TIER_TEMPLATES: dict[ContactTier, dict[str, Any]] = {
    ContactTier.EXECUTIVE: {
        "label": "Executive / senior leader (VP, Head of, C-level)",
        "email_words": "40-70",
        "max_words": 80,
        "linkedin_chars": "under 200",
        "subject_examples": ["Hiring manager for the {role} role", "{Role} role on your team"],
        "goal": "Find out who owns hiring for this role. Do not ask a senior leader for a call.",
        "ask": "Ask who the hiring manager or recruiter for the role is.",
        "ask_examples": [
            "Do you know who is hiring for this role?",
            "Who would be the right person to send a short note about the role?",
        ],
        "tone": "Brief and respectful of their time. No technical deep dive.",
    },
    ContactTier.HIRING_MANAGER: {
        "label": "Hiring manager / engineering manager (team owner)",
        "email_words": "60-100",
        "max_words": 110,
        "linkedin_chars": "under 200",
        "subject_examples": ["{Role} role on your team", "Question about the {team} team"],
        "goal": "Get a short conversation about the role and the team's work.",
        "ask": "Ask whether they would be open to a short call (about 15 minutes) about the role.",
        "ask_examples": [
            "Would you be open to a 15 minute call about the role in the next couple of weeks?",
            "Could I ask you a few questions about the team on a short call?",
        ],
        "tone": "Builder to builder. One concrete technical detail, no résumé summary.",
    },
    ContactTier.TEAM_ENGINEER: {
        "label": "Engineer on the team (peer)",
        "email_words": "60-90",
        "max_words": 100,
        "linkedin_chars": "under 200",
        "subject_examples": ["Question about the {team} team", "{Role} role question"],
        "goal": "Learn what the team values, as a peer. Do not ask for a referral.",
        "ask": "Ask one specific question about the team's work or what they look for in new engineers.",
        "ask_examples": [
            "What does your team look for in new grads beyond the coding rounds?",
            "How much of the team's week goes to X versus Y?",
        ],
        "tone": "Engineer to engineer, relaxed and direct.",
    },
    ContactTier.CMU_ALUMNI: {
        "label": "CMU alumni",
        "email_words": "60-90",
        "max_words": 100,
        "linkedin_chars": "under 200",
        "subject_examples": ["CMU student, {Role} role", "Question from a CMU student"],
        "goal": "A short chat with someone who shares the CMU connection. No job or referral ask.",
        "ask": "Ask for 10 to 15 minutes to hear what their team works on.",
        "ask_examples": [
            "Would you have 15 minutes in the next couple of weeks to tell me what your team works on?",
            "Could I ask you a couple of questions about your team over a short call?",
        ],
        "tone": "Warm and plain. Mention CMU early, once. No 'fellow Tartan'.",
    },
    ContactTier.ROLE_RECRUITER: {
        "label": "Recruiter for this role",
        "email_words": "50-90",
        "max_words": 100,
        "linkedin_chars": "under 200",
        "subject_examples": ["{Role} application", "Applied to the {Role} role"],
        "goal": "Get the application in front of the hiring manager.",
        "ask": "Ask whether they can pass your resume to the hiring manager, or who to send it to.",
        "ask_examples": [
            "Could you pass my resume to the hiring manager for this role?",
            "Is there someone I should send my resume to for this one?",
        ],
        "tone": "Clear and easy to forward. Up to three short fit lines are fine.",
    },
    ContactTier.GENERAL_RECRUITER: {
        "label": "General recruiter / HR",
        "email_words": "40-80",
        "max_words": 90,
        "linkedin_chars": "under 200",
        "subject_examples": ["{Role} role", "Question about the {Role} opening"],
        "goal": "Find the right recruiter or the application link.",
        "ask": "Ask who recruits for this role, or for the application link.",
        "ask_examples": [
            "Do you know which recruiter covers this role?",
            "Could you point me to the application for this role?",
        ],
        "tone": "Plain language, no jargon.",
    },
    ContactTier.OTHER: {
        "label": "Related contact (role unclear)",
        "email_words": "40-80",
        "max_words": 90,
        "linkedin_chars": "under 200",
        "subject_examples": ["{Role} role", "Question about the {team} team"],
        "goal": "Find the right person for this role.",
        "ask": "Ask who the right person is for the role.",
        "ask_examples": ["Do you know who I should talk to about this role?"],
        "tone": "Plain and brief.",
    },
}

_TIER_LABELS: dict[ContactTier, str] = {
    ContactTier.EXECUTIVE: "Executive / senior leader",
    ContactTier.HIRING_MANAGER: "Hiring manager / team lead",
    ContactTier.TEAM_ENGINEER: "Team engineer (referral)",
    ContactTier.ROLE_RECRUITER: "Role / technical recruiter",
    ContactTier.GENERAL_RECRUITER: "General recruiter / HR",
    ContactTier.CMU_ALUMNI: "CMU alumni",
    ContactTier.OTHER: "Related contact",
}

_EVAL_CRITERIA_EXTRA: dict[ContactTier, list[str]] = {
    ContactTier.EXECUTIVE: [
        "Under ~70 words; asks only who owns hiring, never for a call",
    ],
    ContactTier.HIRING_MANAGER: [
        "One concrete technical detail that fits the team; asks for a short call about the role",
    ],
    ContactTier.TEAM_ENGINEER: [
        "Peer tone; one specific question about the team; no referral ask",
    ],
    ContactTier.ROLE_RECRUITER: [
        "Easy to forward; asks to pass the resume to the hiring manager; visa wording copied exactly",
    ],
    ContactTier.GENERAL_RECRUITER: [
        "Plain language; asks for the right recruiter or the application link",
    ],
    ContactTier.CMU_ALUMNI: [
        "Mentions CMU early, once; asks for a short chat; no job or referral language",
    ],
}

_EXECUTIVE_TITLE_RE = re.compile(
    r"\b("
    r"head of|"
    r"vp|vice president|svp|evp|"
    r"chief\s+\w+\s+officer|ciso|cto|ceo|cfo|cpo|"
    r"president(?!\s+of\s+sales\s+application)"
    r")\b",
    re.I,
)
_MANAGER_TITLE_RE = re.compile(
    r"\b(director|manager|lead|principal|staff|distinguished)\b",
    re.I,
)
_RECRUITER_TITLE_RE = re.compile(
    r"\b(recruiter|recruiting|talent acquisition|talent partner|sourcer|hr\b|human resources)\b",
    re.I,
)
_ENGINEER_TITLE_RE = re.compile(
    r"\b(engineer|developer|scientist|architect|swe\b|sde\b|ml\b|researcher)\b",
    re.I,
)

_RECRUITER_TIERS = frozenset({ContactTier.ROLE_RECRUITER, ContactTier.GENERAL_RECRUITER})


def is_leadership_tier(tier: ContactTier) -> bool:
    return tier in (ContactTier.EXECUTIVE, ContactTier.HIRING_MANAGER)


def resolve_contact_tier(contact: Contact) -> ContactTier:
    """Tier for outreach drafts; CMU alumni override unless contact is a recruiter."""
    meta = contact.metadata_json or {}
    stored: ContactTier | None = None
    tier_name = meta.get("tier")
    if tier_name:
        try:
            stored = ContactTier[tier_name]
        except KeyError:
            pass

    inferred = infer_tier_from_title(contact.title)

    if meta.get("is_cmu_alumni") and stored not in _RECRUITER_TIERS:
        return ContactTier.CMU_ALUMNI

    # Title-based executive overrides stale HIRING_MANAGER metadata from older discovery runs.
    if inferred == ContactTier.EXECUTIVE:
        return ContactTier.EXECUTIVE

    if stored is not None:
        return stored
    return inferred


def infer_tier_from_title(title: str | None) -> ContactTier:
    if not title:
        return ContactTier.OTHER
    title_l = title.lower()
    if _RECRUITER_TITLE_RE.search(title_l):
        if "technical" in title_l or "engineering" in title_l:
            return ContactTier.ROLE_RECRUITER
        return ContactTier.GENERAL_RECRUITER
    if _is_executive_title(title_l):
        return ContactTier.EXECUTIVE
    if _MANAGER_TITLE_RE.search(title_l) and not (
        _ENGINEER_TITLE_RE.search(title_l)
        and not re.search(r"\b(manager|director|head of|vp)\b", title_l, re.I)
    ):
        return ContactTier.HIRING_MANAGER
    if _ENGINEER_TITLE_RE.search(title_l):
        return ContactTier.TEAM_ENGINEER
    return ContactTier.OTHER


def _is_executive_title(title_l: str) -> bool:
    if _EXECUTIVE_TITLE_RE.search(title_l):
        return True
    if re.search(r"\bdistinguished\b", title_l, re.I) and not (
        _ENGINEER_TITLE_RE.search(title_l)
        and not re.search(r"\b(head of|director|vp)\b", title_l, re.I)
    ):
        return True
    return False


def tier_label(tier: ContactTier) -> str:
    return _TIER_LABELS.get(tier, _TIER_LABELS[ContactTier.OTHER])


def get_tier_template(tier: ContactTier) -> dict[str, Any]:
    return _TIER_TEMPLATES.get(tier, _TIER_TEMPLATES[ContactTier.OTHER])


_ROLE_NOISE_RE = re.compile(
    r"\s*(\([^)]*\)|\[[^\]]*\]|\s[-–—|]\s*.*\b(20\d\d|start|remote|hybrid|onsite|usa?)\b.*)$",
    re.I,
)


def short_role_title(title: str | None) -> str:
    """'Software Engineer Graduate (TikTok Recommendation) - 2027 Start' → 'Software Engineer Graduate'."""
    text = " ".join((title or "").split())
    # Some boards turn "AI/ML" into "AI_ML".
    text = re.sub(r"\b([A-Z]{2,})_([A-Z]{2,})\b", r"\1/\2", text)
    for _ in range(3):
        trimmed = _ROLE_NOISE_RE.sub("", text).strip()
        if not trimmed or trimmed == text:
            break
        text = trimmed
    return text or (title or "").strip()


def max_words_for_tier(tier: ContactTier) -> int:
    return int(get_tier_template(tier).get("max_words") or 100)


def format_tier_cta(
    tier: ContactTier,
    *,
    company: str | None = None,
    role_title: str | None = None,
) -> str:
    """The ask *intent* for this tier (not a sentence to paste)."""
    template = get_tier_template(tier)
    text = str(template.get("ask") or "")
    role = short_role_title(role_title) if role_title else "the"
    if company:
        text = text.replace("{Company}", company)
    return text.replace("{role}", role)


def build_draft_system_prompt(
    *,
    tier: ContactTier,
    revision_feedback: str | None = None,
    graduation: str | None = None,
    role_search: str | None = None,
    company: str | None = None,
    role_title: str | None = None,
) -> str:
    template = get_tier_template(tier)
    role = short_role_title(role_title) or "the open"
    subjects = ", ".join(
        f'"{s.replace("{Role}", role).replace("{role}", role).replace("{team}", "team")}"'
        for s in template["subject_examples"]
    )
    ask_examples = "\n".join(f"  - {e}" for e in template.get("ask_examples") or [])
    parts = [
        "You write one cold email and one LinkedIn connection note from a graduate student at "
        f"Carnegie Mellon to a person at {company or 'a company'} about the {role} role.",
        _COMMON_RULES,
        _EMAIL_FORMAT,
        _VISA_RULE,
        f"WHO THEY ARE: {template['label']}.",
        f"GOAL: {template['goal']}",
        f"TONE: {template['tone']}",
        "THE ASK: " + template["ask"] + " Phrase it in your own words. Example phrasings, do not "
        "copy them word for word:\n" + ask_examples,
        f"LENGTH: email body {template['email_words']} words before the sign-off. "
        "LinkedIn note under 200 characters, one or two sentences, same goal as the email, no sign-off.",
        f"SUBJECT LINE ideas (vary them): {subjects}.",
        "Refer to the role by its short name. If research.recipient_facts is empty, do not mention "
        "anything about the person beyond their role and team.",
        "APPLICATION: follow application.note in the input. Say he applied only when "
        "application.applied is true; otherwise never say or imply it, in the subject or the body.",
    ]
    if graduation and tier in (ContactTier.ROLE_RECRUITER, ContactTier.GENERAL_RECRUITER):
        parts.append(
            f"Mention graduating in {graduation} (exactly) in one short clause and that you are looking "
            "for full-time roles like this one. Do not list other role types; it costs words and "
            "dilutes the ask."
        )
    elif graduation:
        parts.append(f"Graduation ({graduation}) is optional, at most one short clause.")
    parts.append(_STYLE_EXAMPLES)
    parts.append(_JSON_FORMAT)
    system = "\n\n".join(parts)
    if revision_feedback:
        system += (
            "\n\nREVISION: rewrite the draft and fix every point below. Keep what was good.\n"
            + revision_feedback
        )
    return system


def evaluation_criteria_for_tier(
    tier: ContactTier,
    *,
    graduation: str | None = None,
    role_search: str | None = None,
) -> list[str]:
    template = get_tier_template(tier)
    base = [
        "Opens with 'Hi {first name},' and the first sentence says why they are writing to this person",
        "Does not open with a résumé sentence ('I'm a master's student in ...')",
        "One relevant project with one concrete detail, described in plain words",
        "Mentions something about the recipient only if research cites it",
        "No em or en dashes, no exclamation marks, no stock phrases",
        f"Email length within {template['email_words']} words before the sign-off",
        "Ends with one specific question; simple 'Thanks, {first name}' sign-off",
        "LinkedIn note under 200 characters and not a copy of the email",
        "Sounds like a real graduate student wrote it quickly; nothing invented",
    ]
    if graduation and tier in (ContactTier.ROLE_RECRUITER, ContactTier.GENERAL_RECRUITER):
        base.append(f"Mentions graduating in {graduation}; does not list other role types")
    elif graduation:
        base.append(f"Does not lead with graduation ({graduation}) or visa")
    return base + _EVAL_CRITERIA_EXTRA.get(tier, [])


def build_evaluator_system_prompt(*, tier: ContactTier) -> str:
    template = get_tier_template(tier)
    return (
        "You review cold outreach written by a graduate student. "
        f"The contact tier is {tier.name} ({template['label']}). "
        f"The email should be {template['email_words']} words before the sign-off. "
        "Reject drafts that read as templated or AI-written: résumé-sentence openers, flattery, "
        "claims about the recipient without a source, dashes, stock phrases, more than one ask. "
        "acceptable=true only if both the email and the LinkedIn note would plausibly get a reply. "
        "Return ONLY JSON: "
        '{"acceptable": bool, "grade": "good"|"needs_work", "feedback": "specific fixes", '
        '"email_score": 0-100, "linkedin_score": 0-100}.'
    )
