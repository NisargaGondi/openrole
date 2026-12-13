"""Parse JD experience requirements and compare to candidate years."""

from __future__ import annotations

import re

_YEARS = r"(?:years?|yrs?)"
_YEARS_PATTERNS = (
    re.compile(
        rf"(?<![\w.])(?P<minimum>\d{{1,2}})(?:\s*\+?\s*(?:[-–—]|to)\s*\d{{1,2}})?"
        rf"\s*\+?\s*(?:or more\s+)?{_YEARS}\s+"
        r"(?:(?:of|working|full[- ]time|hands[- ]on|professional|relevant|related|industry|work|technical|"
        r"software|machine learning|security|data|engineering|development|research|progressive|proven|direct|"
        r"practical|combined|applicable|commercial|product|application|offensive|cloud|infrastructure)\s+){0,6}"
        r"(?:experience|exp)\b",
        re.I,
    ),
    re.compile(
        rf"(?<![\w.])(?P<minimum>\d{{1,2}})(?:\s*\+?\s*(?:[-–—]|to)\s*\d{{1,2}})?"
        rf"\s*\+?\s*(?:{_YEARS}\s+(?:of\s+)?(?:in|with|building|developing|shipping|"
        r"working|technical|full[- ]stack|backend|frontend|software|applied|professional)\b|y\.?o\.?e\b)",
        re.I,
    ),
    re.compile(
        rf"\b(?:minimum(?: of)?|min\.|at least|required)\s+(?P<minimum>\d{{1,2}})\s*\+?\s*{_YEARS}\b",
        re.I,
    ),
    # "5+ years of demonstrable experience as a Security Engineer": any short phrase
    # before "experience"
    re.compile(
        rf"(?<![\w.])(?P<minimum>\d{{1,2}})(?:\s*\+?\s*(?:[-–—]|to)\s*\d{{1,2}})?"
        rf"\s*\+?\s*{_YEARS}\s+of\s+(?:[\w/&'’-]+\s+){{0,4}}?(?:experience|exp)\b",
        re.I,
    ),
    # "a senior engineer (5+ years)", "5+ years, with a background in ...": a plus sign means
    # a minimum
    # (not the top of a range: "2-8+ years" is a 2-year minimum)
    re.compile(
        rf"(?<![\w.$\-–—])(?<!to )(?P<minimum>\d{{1,2}})\s*\+\s*{_YEARS}\b"
        r"(?!\s+(?:old|ago|track record|history|legacy|in business|"
        r"of (?:history|innovation|growth)))",
        re.I,
    ),
    # "typically 5+ years", "5+ years, or equivalent experience"
    re.compile(rf"\b(?:typically|usually|generally|normally)\s+(?P<minimum>\d{{1,2}})\s*\+?\s*{_YEARS}\b", re.I),
    re.compile(rf"(?<![\w.])(?P<minimum>\d{{1,2}})\s*\+\s*{_YEARS},?\s+or\s+(?:equivalent|comparable)\b", re.I),
)
# "Bachelor's with 12+ years, Master's with 8+, or PhD with 5+": one minimum per degree path.
_DEGREE_PATHS = re.compile(r"\b(?:bachelor|master|ph\.?\s*d|doctorate|b\.?s\.?|m\.?s\.?)\b", re.I)
_UPPER_BOUND = re.compile(r"\b(?:less than|fewer than|up to|at most|no more than)\s*$", re.I)
_PREFERRED = re.compile(
    r"^\s*(?:(?:[\w -]+\s+)?(?:preferred qualifications|nice to have|bonus points|"
    r"preferred skills|optional qualifications|strong candidates may have|nice to haves)|preferred)\s*[:.]?\s*$", re.I,
)
_REQUIRED = re.compile(
    r"^\s*(?:requirements|(?:minimum|basic|required) qualifications|qualifications|who you are|"
    r"what (?:you(?:['’]ll)? bring|we(?:['’]re| are) looking for)|you may be a good fit if you|"
    r"exceptional candidates have demonstrated|required skills and experience|what you(?:['’]ll)? need|"
    r"we['’]re looking for someone who has|what you(?:['’]ll)? (?:need|have) to succeed)\s*[:?]?\s*$", re.I,
)
_OTHER_SECTION = re.compile(
    r"^\s*(?:benefits|compensation|about us|about the company|responsibilities|what you(?:['’]ll| will) do|"
    r"our commitment|equal opportunity|pay transparency)\s*[:.]?\s*$", re.I,
)
# Sections that describe the job or company rather than the candidate. They end at the next
# heading: postings follow "What you'll do" with "What you have", "About you", "Experience:"...
# headings the list above doesn't know, and those requirements used to be skipped (years,
# clearance, PhD and sponsorship checks all read these lines).
_CONTEXT_SECTION = re.compile(
    r"^\s*(?:about us|about the company|responsibilities|what you(?:['’]ll| will) do)"
    r"\s*[:.]?\s*$",
    re.I,
)


def _looks_like_heading(line: str) -> bool:
    """A short label line such as "What you have" or "Experience:" (no digits, not a sentence)."""
    words = line.split()
    if not words or len(words) > 7 or len(line) > 60 or re.search(r"\d", line):
        return False
    if not line[:1].isupper():
        return False
    return line.rstrip().endswith((":", "?")) or not re.search(r"[.,;!]", line)
_OPTIONAL_LINE = re.compile(
    r"\b(?:preferred|nice to have|bonus|a plus|desirable|not required|ideally)\b", re.I,
)


def requirement_lines(text: str) -> list[str]:
    """Read original posting text with bullets and headings retained."""
    from html import unescape

    text = unescape(text or "")
    text = re.sub(r"</(?:li|p|h[1-6]|div|section)>|<br\s*/?>", "\n", text, flags=re.I)
    text = re.sub(r"<[^>]+>", "", text)
    return [
        " ".join(line.strip(" \t•").split())
        # Sentence breaks, but not after "U.S." / "e.g." style abbreviations.
        for line in re.split(r"\n|(?<=[.!?])(?<![A-Za-z]\.[A-Za-z]\.)\s+(?=[A-Z0-9])", text)
        if line.strip(" \t•")
    ]


def required_lines(text: str) -> list[str]:
    """Omit preferred sections and compensation from requirement checks."""
    optional = False
    context = False  # inside "What you'll do" / "About us": ends at the next heading
    lines = []
    for line in requirement_lines(text):
        if _REQUIRED.fullmatch(line):
            optional = context = False
        elif _PREFERRED.fullmatch(line) or _OTHER_SECTION.fullmatch(line):
            optional = True
            context = bool(_CONTEXT_SECTION.fullmatch(line))
        elif context and _looks_like_heading(line):
            optional = context = False
        elif not optional:
            # An optional clause must not hide a preceding required clause.
            lines.extend(
                part.strip() for part in re.split(r";(?!\s*or\s+(?:equivalent|comparable)\b)", line)
                if part.strip() and not _OPTIONAL_LINE.search(part)
            )
    return lines


def experience_requirements(text: str) -> list[tuple[int, str]]:
    evidence = []
    for line in required_lines(text):
        minima = [
            int(match["minimum"])
            for pattern in _YEARS_PATTERNS
            for match in pattern.finditer(line)
            if not _UPPER_BOUND.search(line[:match.start()])
        ]
        if valid := [n for n in minima if 1 <= n <= 25]:
            degree_paths = len({m.group(0).lower()[:2] for m in _DEGREE_PATHS.finditer(line)})
            # Several degree paths on one line: the most lenient one is the real minimum.
            evidence.append((min(valid) if degree_paths >= 2 and len(valid) >= 2 else max(valid), line[:300]))
    return evidence


_TITLE_FLOOR: tuple[tuple[re.Pattern[str], int], ...] = (
    (re.compile(r"\bdistinguished\b", re.I), 10),
    (re.compile(r"\b(?:sr\.?|senior)\s+principal\b", re.I), 8),
    (re.compile(r"\bprincipal\b", re.I), 6),
    (re.compile(r"(?<!technical )\bstaff\b", re.I), 5),  # not "Member of Technical Staff"
    (re.compile(r"\b(?:sr\.?|senior)\s+(?:software|ml|ai|data|security)\b", re.I), 4),
    (re.compile(r"\b(?:sr\.?|senior)\s+(?:engineer|developer|scientist)\b", re.I), 4),
    # Any other "Senior ..." / "Lead ..." title, and level III+ ladders.
    (re.compile(r"\b(?:sr\.?|senior)\b", re.I), 4),
    (re.compile(r"\blead\b(?!er)", re.I), 5),
    (re.compile(r"\b(?:iv|v)\b\s*$", re.I), 6),
    (re.compile(r"\biii\b", re.I), 4),
    # "Software Engineer 3", "Engineer IV" style ladders in Arabic numerals.
    (re.compile(r"\b(?:engineer|developer|scientist|analyst)\s*(?:,\s*)?(?:level\s*)?[3-9]\b", re.I), 4),
)


def title_experience_floor(title: str) -> int:
    """Conservative minimum years implied by job title alone."""
    for pattern, years in _TITLE_FLOOR:
        if pattern.search(title or ""):
            return years
    return 0


def parse_required_experience_years(text: str, title: str = "") -> int | None:
    """Best estimate of years of experience the role expects (max of JD signals + title floor)."""
    return max((title_experience_floor(title), *(n for n, _ in experience_requirements(text)))) or None


def estimate_candidate_years_experience(resume_text: str) -> float:
    """Rough YOE from resume text for students / early-career (not calendar-perfect)."""
    lower = (resume_text or "").lower()
    if not lower.strip():
        return 1.0

    internships = len(re.findall(r"\bintern(ship)?\b", lower))
    fulltime_signals = len(
        re.findall(
            r"\b(software|research|machine learning|security|data)\s+(engineer|developer|scientist)\b",
            lower,
        )
    )
    recent = 1 if re.search(r"\b(20(24|25|26)|present|current)\b", lower) else 0

    estimate = 0.5 * internships + 0.8 * min(fulltime_signals, 2) + 0.5 * recent
    return max(0.5, min(estimate, 4.0))


def experience_fit(
    *,
    job_text: str,
    title: str,
    candidate_years: float,
    slack_years: float = 1.0,
) -> tuple[bool, int | None, float]:
    """
    Return (fits, required_years, candidate_years).
    Passes when required is unknown or candidate_years + slack >= required.
    """
    required = parse_required_experience_years(job_text, title)
    if required is None:
        return True, None, candidate_years
    fits = candidate_years + slack_years >= required
    return fits, required, candidate_years
