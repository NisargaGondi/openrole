"""His own fixed answers to the questions nearly every application asks.

He gave these himself (2026-12-06): legally authorized to work in the US,
needs sponsorship (OPT first, then H-1B), open to relocation. They live in
settings (CANDIDATE_WORK_AUTHORIZED_US, CANDIDATE_NEEDS_SPONSORSHIP,
CANDIDATE_OPEN_TO_RELOCATION, CANDIDATE_SPONSORSHIP_DETAIL) and are copied
verbatim; the model never writes them. Unset settings leave the question for him.

Matching is strict on purpose. The old Greenhouse filler answered "Yes" to any
"authorized" question, including "...without sponsorship" and "on a permanent
basis", which are false for an F-1 student. So a question that mixes
authorization with sponsorship, adds a condition (without, permanent,
restriction, citizenship, clearance), asks about office attendance or an
address, or names a country other than the US is not a standing question and
stays blank.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from openrole.config import get_settings

_OPTIONS_RE = re.compile(r"\s*\[([^\[\]]*\|[^\[\]]*)\]\s*$")
_AUX = r"(?:are|do|does|will|would|can|could|is|have|has)"
# "Are you ...?", "If working in the US, will you ...?", "... hubs. Are you ...?"
# but not "..., will you please let us know ..." (asks for text).
_YES_NO_FORM = re.compile(
    rf"^\W*{_AUX}\b|(?:[,.;:?!]\s+){_AUX}\s+you\b(?!\s+please)|\(yes/no\)", re.I
)
_US = re.compile(r"\b(?:united states|u\.\s?s\.?(?:\s?a\.?)?|usa|us|america)\b", re.I)
_JOB_COUNTRY = re.compile(
    r"\b(?:country|location)\s+(?:in\s+)?(?:where|which|for which|that|this)\b.{0,60}"
    r"\b(?:job|role|position|you applied|listed|located|based|employed|work)\b|\bthis country\b",
    re.I,
)
_RESIDENCE_COUNTRY = re.compile(r"\bcountry (?:you|in which you) (?:currently )?(?:reside|live)\b", re.I)
_OTHER_COUNTRY = re.compile(
    r"\b(?:canada|mexico|united kingdom|\buk\b|england|ireland|india|germany|france|netherlands|spain|"
    r"poland|israel|singapore|japan|china|australia|brazil|european union|\beu\b|switzerland)\b",
    re.I,
)

_AUTH = re.compile(r"\b(?:authori[sz]ed|eligible|legal(?:ly)? (?:right|able)|right)\s+to\s+(?:lawfully\s+)?work\b|"
                   r"\bwork\s+lawfully\b", re.I)
_SPONSOR = re.compile(r"\bsponsor\w*|\bimmigration (?:case|support|related support)|immigration-related support", re.I)
_NEED = re.compile(r"\b(?:require|requires|requiring|need|needs|needing)\b", re.I)
_SPONSOR_DETAIL = re.compile(r"\b(?:details?|explain|elaborate|specify|describe|what (?:type|kind)|which (?:type|kind))\b", re.I)
_RELOCATE = re.compile(r"\brelocat\w*", re.I)

# Conditions that change the answer, or facts he did not give.
_AUTH_EXCLUDE = re.compile(
    r"\bwithout\b|\bsponsor|\bvisa\b|permanent|restriction|citizen|green card|clearance|"
    r"\bstatus\b|^\W*(?:what|which)\b|\btype of\b|previous|selected|\bnot\b",
    re.I,
)
_SPONSOR_EXCLUDE = re.compile(r"\bwithout\b|\bnot\b|citizen|clearance|green card|permanent resident", re.I)
_OFFICE_ATTENDANCE = re.compile(
    r"in[- ]office|on[- ]?site|hybrid|in[- ]person|days?\s*(?:/|per|a)\s*week|come in to|work from (?:the|our|an) office|"
    r"which of .{0,40}offices",
    re.I,
)


@dataclass(frozen=True)
class StandingAnswer:
    kind: str  # work_authorization | sponsorship | sponsorship_detail | relocation
    answer: str
    note: str


def split_options(question: str) -> tuple[str, list[str]]:
    """'Q? [-- | Yes | No]' -> ('Q?', ['Yes', 'No'])."""
    match = _OPTIONS_RE.search(question or "")
    if not match:
        return (question or "").strip(), []
    options = [o.strip() for o in match.group(1).split("|")]
    return question[: match.start()].strip(), [o for o in options if o and o.strip("- ")]


def job_is_us(locations: list[str] | None) -> bool | None:
    """True for a US posting, False for a non-US one, None when unknown."""
    from openrole.agents.fit_model import _hits, fit_config

    loc = " | ".join(str(x) for x in (locations or []) if x).lower()
    if not loc.strip():
        return None
    cfg = fit_config().get("location") or {}
    if _hits(loc, [m for m in cfg.get("us_markers", ()) if m != "remote"]):
        return True
    if _hits(loc, cfg.get("foreign_markers", ())):
        return False
    return None


def _choose(options: list[str], yes: bool) -> str | None:
    """The one option that says Yes (or No); None if absent or ambiguous."""
    word = "yes" if yes else "no"
    picks = [o for o in options if re.match(rf"^\W*{word}\b", o, re.I)]
    return picks[0] if len(picks) == 1 else None


def _yes_no(question: str, options: list[str], value: bool) -> str | None:
    if options:
        return _choose(options, value)
    if _YES_NO_FORM.search(question):
        return "Yes" if value else "No"
    return None


def _us_or_other(question: str) -> bool:
    """'... in the United States or the United Kingdom?' — a yes for the US settles it."""
    us = _US.search(question)
    other = _OTHER_COUNTRY.search(question)
    if not us or not other:
        return False
    lo, hi = sorted((us.start(), other.start()))
    return bool(re.search(r"\bor\b|/", question[lo:hi + 1], re.I))


def _country_ok(question: str, us_job: bool | None) -> bool:
    """The question is about working in the US (named, or the job's US country)."""
    if _OTHER_COUNTRY.search(question):
        return False
    if _US.search(question) or _RESIDENCE_COUNTRY.search(question):
        return True  # he lives and studies in the US
    # "the country where the job is located", or no country at all
    return us_job is True


def standing_answer(question: str, *, us_job: bool | None = None) -> StandingAnswer | None:
    """His fixed answer to this question, or None when it is not clearly one."""
    settings = get_settings()
    text, options = split_options(question)
    q = " ".join(text.split())
    if not q or re.match(r"^\W*(?:yes|no)\b", q, re.I):
        return None  # an answer option read as a question ("Yes, but I would require relocation")

    has_sponsor = bool(_SPONSOR.search(q))
    has_auth = bool(_AUTH.search(q))

    needs = getattr(settings, "candidate_needs_sponsorship", None)
    if has_sponsor and needs is not None and not _SPONSOR_EXCLUDE.search(q):
        if has_auth and not _NEED.search(q):
            return None  # "authorized ... (sponsorship)" without asking whether he needs it
        if (_OTHER_COUNTRY.search(q) and not (needs and _us_or_other(q))) or (us_job is False and not _US.search(q)):
            return None  # he needs sponsorship for the US; other countries are his call
        detail = (getattr(settings, "candidate_sponsorship_detail", None) or "").strip()
        if _SPONSOR_DETAIL.search(q) and not options:
            if needs and detail:
                return StandingAnswer("sponsorship_detail", detail, "Your standing answer (CANDIDATE_SPONSORSHIP_DETAIL).")
            return None
        if _NEED.search(q) or re.search(r"\bwill you require\b|\bsponsor you\b", q, re.I):
            pick = _yes_no(q, options, bool(needs))
            if pick:
                return StandingAnswer("sponsorship", pick, "Your standing answer (CANDIDATE_NEEDS_SPONSORSHIP).")
        return None

    authorized = getattr(settings, "candidate_work_authorized_us", None)
    if has_auth and authorized is not None and not _AUTH_EXCLUDE.search(q) and (
        _country_ok(q, us_job) or (authorized and _us_or_other(q))
    ):
        pick = _yes_no(q, options, bool(authorized))
        if pick:
            return StandingAnswer("work_authorization", pick, "Your standing answer (CANDIDATE_WORK_AUTHORIZED_US).")
        return None

    relocate = getattr(settings, "candidate_open_to_relocation", None)
    if _RELOCATE.search(q) and relocate is not None and not _OFFICE_ATTENDANCE.search(q):
        if re.search(r"assistance|package|stipend|bonus|reimburs|\baddress\b|\bwhere\b|which (?:city|cities|location)",
                     q, re.I):
            return None
        pick = _yes_no(q, options, bool(relocate))
        if not pick and not options:
            pick = "Yes, I'm open to relocating." if relocate else "No, I'm not able to relocate."
        if pick:
            return StandingAnswer("relocation", pick, "Your standing answer (CANDIDATE_OPEN_TO_RELOCATION).")
    return None
