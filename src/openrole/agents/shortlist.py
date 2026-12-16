"""Separate thematic fit from the requirements disclosed in a posting."""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from typing import Any, Literal

from openrole.agents.experience_fit import (
    experience_requirements,
    requirement_lines,
    required_lines,
    title_experience_floor,
)
from openrole.agents.start_window import _parse_graduation_month, start_mismatch_reason
from openrole.config import Settings, get_settings

Status = Literal["shortlist", "stretch", "needs_evidence", "ineligible"]
SHORTLIST_ORDER = {"shortlist": 0, "needs_evidence": 1, "stretch": 2, "ineligible": 3}
JOB_BOARD_PLATFORMS = frozenset({"indeed", "linkedin", "handshake", "glassdoor", "ziprecruiter"})
_PH_D = re.compile(r"\b(?:ph\.?\s*d\.?|doctorate|doctoral degree)(?!\w)", re.I)
_DEGREE_ALTERNATIVE = re.compile(
    r"\b(?:master(?:'s|’s|s)?|m\.?s\.?c?\.?|bachelor(?:'s|’s|s)?|b\.?s\.?)\b",
    re.I,
)
_EQUIVALENT = re.compile(r"\b(?:equivalent|comparable)\b", re.I)
_UNVERIFIED_EXPERIENCE = re.compile(
    r"(?:\bindustry experience in\b|\brelevant industry experience\s*:|"
    r"\bprior experience at a frontier AI lab\b|\bproven track record\b.{0,100}\b(?:production[- ]grade|"
    r"owning production)\b|\bexperience leading incidents\b|"
    r"\b(?:owning production (?:systems|software)|production (?:backend systems|ownership)|"
    r"track record of owning .{1,60} from idea to production|operating distributed training systems|"
    r"hands[- ]on experience with GPU performance profiling|deep understanding of GPU architecture|"
    r"strong background in embedded software development|demonstrated technical ownership.{0,65}external customers)\b|"
    r"^\s*(?:published research|publications|(?:a )?(?:strong )?publication record)"
    r"\b.{0,65}\b(?:major|top[- ]tier|peer[- ]reviewed)\b)",
    re.I,
)
_EXPLICIT_RESTRICTION = re.compile(
    r"\b(?:U\.?S\.?\s+citizenship\s+(?:is\s+)?required|must be (?:a )?U\.?S\.? citizen|"
    r"U\.?S\.? citizens only|(?:active|current)\s+(?:[\w/-]+\s+){0,2}clearance|required security clearance|"
    r"security clearance (?:is )?required|permanent residen(?:cy|ts?) (?:only|required)|"
    r"(?:top secret|secret|ts/sci|public trust)(?:\s+level)?\s+(?:security\s+)?clearance|"
    r"(?:ability|able|eligib\w*) to (?:obtain|get|hold)(?: and maintain)? (?:an? )?(?:[\w/-]+\s+){0,2}clearance|"
    r"must be (?:a )?U\.?S\.? persons?|U\.?S\.? persons? (?:only|status (?:is )?required))\b",
    re.I,
)
# Clearance wordings the list above misses: "Top Secret SCI security clearance", "a Secret-level
# clearance", "willingness to obtain a US security clearance", "any required government clearance".
# Only required lines reach this (preferred sections and "a plus" lines are dropped first).
_CLEARANCE = re.compile(
    r"\b(?:top[\s-]+secret|secret|ts|sci|poly\w*|government|u\.?s\.?|security)[\s/-]+"
    r"(?:[\w/-]+[\s-]+){0,2}clearances?\b|\b(?:obtain|maintain|hold|possess|eligib\w*)\b.{0,60}\bclearances?\b",
    re.I,
)
# "No security clearance required" is cut out before either clearance check reads the line.
_NO_CLEARANCE = re.compile(
    r"\b(?:no|not|without|don['’]?t|doesn['’]?t)\b.{0,30}?\bclearances?\b"
    r"(?:\s+(?:is\s+)?(?:required|needed|necessary))?",
    re.I,
)
_NO_SPONSOR = re.compile(
    r"\b(?:cannot|unable to|will not|do(?:es)? not) (?:provide (?:visa )?sponsorship|sponsor)|"
    r"\bno (?:new )?(?:visa )?sponsorship\b|\bauthorized to work.{0,85}\bwithout sponsorship\b|"
    r"\bnot eligible for (?:new )?(?:visa |immigration )?sponsorship\b|"
    r"\b(?:visa |immigration )?sponsorship (?:is )?not (?:available|offered|provided)\b|"
    r"\b(?:unable|not able) to offer (?:visa |immigration )?sponsorship\b|"
    r"\bdo(?:es)? not offer (?:visa |immigration )?sponsorship\b",
    re.I,
)
_SENIOR_IN_BODY = re.compile(
    r"\b(?:looking for|seeking|hiring|searching for) an? (?:experienced |seasoned )?(?:senior|staff|principal|lead)\b|"
    r"\bthis is an? (?:senior|staff|principal)\b|\bsenior individual contributor\b",
    re.I,
)
_LOCATION_EXTRA = re.compile(r"\b(?:doha|qatar|barcelona|z[uü]rich|chile|poland)\b", re.I)
_US_CITY = re.compile(r"\b(?:sunnyvale|ann arbor|washington,?\s*d\.?c\.?)\b", re.I)
_GRAD_MONTHS = (
    r"january|jan|february|feb|march|mar|april|apr|may|june|jun|july|jul|august|aug|"
    r"september|sep|october|oct|november|nov|december|dec"
)
_GRAD_PERIOD = re.compile(rf"\b({_GRAD_MONTHS}|spring|summer|fall|autumn|winter)\s+(20\d{{2}})\b", re.I)
_GRAD_MONTH_RANGE = {"spring": (3, 5), "summer": (6, 8), "fall": (9, 11), "autumn": (9, 11), "winter": (1, 2)}
_MONTHS = {m: i for i, m in enumerate("jan feb mar apr may jun jul aug sep oct nov dec".split(), 1)}
_TRUNCATED = re.compile(r"\[(?:truncated|description truncated)[^\]]*\]", re.I)


@dataclass
class ShortlistAssessment:
    status: Status = "shortlist"
    evidence: list[dict[str, str]] = field(default_factory=list)

    def add(self, kind: str, reason: str, quote: str, status: Status = "shortlist") -> None:
        if SHORTLIST_ORDER[status] > SHORTLIST_ORDER[self.status]:
            self.status = status
        item = {"kind": kind, "reason": reason, "quote": quote[:300], "status": status}
        if item not in self.evidence:
            self.evidence.append(item)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def source_description(description: str | None, raw: dict | None) -> tuple[str, bool]:
    """Prefer saved source facts over an enriched description."""
    raw = raw or {}
    for key in ("source_job_description", "descriptionHtml", "content", "descriptionPlain", "description"):
        value = raw.get(key)
        if isinstance(value, str) and value.strip():
            return value, not bool(_TRUNCATED.search(value))
    fallback = description or ""
    return fallback, not bool(raw.get("llm_enrich") or _TRUNCATED.search(fallback))


def has_verified_employer_text(raw: dict) -> bool:
    return bool(raw.get("source_job_description") and (
        (raw.get("source_refresh") or {}).get("status") in {"ok", "closed"}
        or (raw.get("jd_enriched") or {}).get("url")
        or raw.get("source_job_employer_verified")
    ))


def assess_shortlist(
    *,
    title: str,
    description: str | None,
    locations: list[str] | None = None,
    raw: dict | None = None,
    settings: Settings | None = None,
    candidate_years: float | None = None,
    source_platform: str | None = None,
) -> ShortlistAssessment:
    from openrole.agents.fit_model import _hits, fit_config
    from openrole.agents.jd_enrich import is_placeholder_jd

    settings = settings or get_settings()
    result = ShortlistAssessment()
    text, source_available = source_description(description, raw)
    if not text.strip() or is_placeholder_jd(text) or (
        (raw or {}).get("jd_missing") and not (raw or {}).get("source_job_description")
    ):
        result.add("description", "Employer description is missing", "", "needs_evidence")
        return result
    if not source_available:
        result.add("description", "Full source requirements need to be checked", "", "needs_evidence")
    raw = raw or {}
    refresh = raw.get("source_refresh") or {}
    if refresh.get("status") == "closed":
        result.add("liveness", "Employer reports the posting closed", str(refresh.get("url") or ""), "ineligible")
    elif source_platform in JOB_BOARD_PLATFORMS:
        if not has_verified_employer_text(raw):
            result.add("description", "Verify requirements on the employer's posting", "", "needs_evidence")
    if graduation := _parse_graduation_month(settings.candidate_graduation):
        if re.search(r"\b(?:start full[- ]time|start fte|start work)\s+(?:right away|immediately)\b", text, re.I):
            result.add("start", "Confirm whether the role can wait until after graduation", "", "needs_evidence")

    verified_locations = (raw or {}).get("source_job_locations")
    locations = verified_locations if isinstance(verified_locations, list) and verified_locations else (locations or [])
    loc = " | ".join(locations)
    loc_cfg = fit_config().get("location") or {}
    us = _hits(loc.lower(), [x for x in loc_cfg.get("us_markers", ()) if x != "remote"])
    if us or _US_CITY.search(loc):
        result.add("location", "Includes a US location", loc)
    elif loc and (_LOCATION_EXTRA.search(loc) or _hits(loc.lower(), loc_cfg.get("foreign_markers", ()))):
        result.add("location", "Posting lists locations outside the US", loc, "ineligible")
    elif loc and loc.strip().lower() not in {"remote", "hybrid", "on-site", "onsite"}:
        result.add("location", "Posting location needs confirmation", loc, "needs_evidence")

    years = candidate_years if candidate_years is not None else settings.candidate_years_experience
    if floor := title_experience_floor(title):
        if years is None or floor > years:
            result.add("experience", f"Title indicates an experienced role ({floor}+ years)", title, "stretch")
    elif senior := _SENIOR_IN_BODY.search(text[:4000]):
        start = max(0, senior.start() - 60)
        result.add("experience", "Posting describes a senior role", text[start: senior.end() + 80].strip(), "stretch")
    lines = required_lines(text)
    numeric_requirements = experience_requirements(text)
    for minimum, evidence in numeric_requirements:
        if years is None:
            result.add("experience", f"Posting asks for {minimum}+ years; candidate years are unset", evidence, "needs_evidence")
        elif minimum > years:
            result.add("experience", f"Minimum {minimum} years exceeds the configured {years:g}", evidence, "stretch")
        elif _UNVERIFIED_EXPERIENCE.search(evidence) or re.search(r"\bin trust\s*(?:&|and)\s*safety\b", evidence, re.I):
            result.add("experience", "Role-specific production or industry experience needs review", evidence, "needs_evidence")
        else:
            result.add("experience", f"Posting lists a {minimum}-year minimum", evidence)

    for line in lines:
        plain = " ".join(re.sub(r"[*_`#]+", " ", line).split())  # "new visa**sponsorship" (markdown) reads as words
        scan = _NO_CLEARANCE.sub(" ", plain)
        if _EXPLICIT_RESTRICTION.search(scan) or _CLEARANCE.search(scan):
            result.add("authorization", "Posting states a citizenship, residency or clearance requirement", plain, "ineligible")
        elif _NO_SPONSOR.search(plain):
            if getattr(settings, "candidate_needs_sponsorship", None):
                # He starts on OPT and needs H-1B after; an employer that will not
                # sponsor ends the job when OPT does.
                result.add("authorization", "Employer will not sponsor; you need H-1B sponsorship after OPT",
                           plain, "ineligible")
            else:
                result.add("authorization", "Confirm the work-authorization route with this employer", plain,
                           "needs_evidence")
        # "...or PhD in a relevant field" continues a degree list from the line before: an option.
        phd_option = re.match(r"\s*(?:or|and/or)\b", line, re.I)
        if _PH_D.search(line) and not _DEGREE_ALTERNATIVE.search(line) and not phd_option:
            if _EQUIVALENT.search(line):
                result.add("degree", "PhD or equivalent experience; the alternative needs review", line, "stretch")
            elif re.search(r"\b(?:hold|have|must|required|degree|qualification|ph\.?d\.? in)\b", line, re.I):
                result.add("degree", "Posting lists a PhD requirement", line, "ineligible")
        elif _PH_D.search(line) and _DEGREE_ALTERNATIVE.search(line):
            result.add("degree", "Posting has a degree path besides a PhD", line)
        if _UNVERIFIED_EXPERIENCE.search(line) and not any(quote == line[:300] for _, quote in numeric_requirements):
            result.add("experience", "Specialized experience or publication record needs review", line, "needs_evidence")
        if graduation and re.search(r"\bgraduat\w*\b", line, re.I):
            dates = list(_GRAD_PERIOD.finditer(line))
            periods = [(m[1].lower(), int(m[2])) for m in dates]
            if len(periods) > 1 and " or " in line.casefold() and "summer" in [p for p, _ in periods]:
                # Some new-grad boards name their intake cohorts rather than exact diploma dates.
                # With no exact deadline, review the timing instead of rejecting a spring diploma.
                cohort_only = not bool(re.search(r"\b(?:must|only|required|eligible)\b", line, re.I))
            else:
                cohort_only = False
            if periods:
                bounds = [_GRAD_MONTH_RANGE.get(p, (_MONTHS.get(p[:3], 0),) * 2) for p, _ in periods]
                allowed = any(
                    y == graduation.year and first <= graduation.month <= last
                    for (_, y), (first, last) in zip(periods, bounds)
                )
                # A dash or "to" joins a continuous window, unlike separate intake months.
                for idx, (left, right) in enumerate(zip(dates, dates[1:])):
                    if re.fullmatch(r"[-–—]|to", line[left.end():right.start()].strip(), re.I):
                        lower = (periods[idx][1], bounds[idx][0])
                        upper = (periods[idx + 1][1], bounds[idx + 1][1])
                        allowed |= lower <= (graduation.year, graduation.month) <= upper
                if len(periods) > 1 and re.search(r"\b(?:between|through|by)\b", line, re.I):
                    lower = (periods[0][1], bounds[0][0])
                    upper = (periods[-1][1], bounds[-1][1])
                    allowed |= lower <= (graduation.year, graduation.month) <= upper
                explicit = re.search(r"\b(?:must|only|required|eligible|by)\b", line, re.I)
                status = "shortlist" if allowed else "ineligible" if explicit and not cohort_only else "needs_evidence"
                result.add(
                    "graduation",
                    "Matches configured graduation" if allowed else "Graduation window does not clearly fit",
                    line, status,
                )

    for line in requirement_lines(text):
        if re.search(r"^minimum years of experience:.{0,120}correlate", line, re.I):
            result.add("experience", "Employer sets the experience minimum by level", line, "needs_evidence")
    if mismatch := start_mismatch_reason(title, text, settings=settings):
        result.add("start", f"Posting conflicts with the configured start window ({mismatch})", title, "ineligible")
    return result


_ASSESS_CACHE: dict[tuple[str, bytes], "ShortlistAssessment"] = {}
# Every payload field assess_shortlist reads (shortlist.source_description,
# has_verified_employer_text, the location check).
_SHORTLIST_RAW_KEYS = (
    "source_job_description", "descriptionHtml", "content", "descriptionPlain", "description", "llm_enrich",
    "jd_missing", "source_refresh", "jd_enriched", "source_job_employer_verified", "source_job_locations",
)


def assess_job_cached(job: Any, raw: dict[str, Any] | None = None) -> "ShortlistAssessment":
    """assess_shortlist for a saved role, cached by a hash of everything it depends on.

    The regex checks over each description cost ~6 ms a role; the Jobs list and
    Autopilot (polled on Signal) assess hundreds of roles per request. The key
    covers the role's text, locations and source, the payload fields above, the
    graduation and experience settings, and config/scout_fit.yml.
    """
    import hashlib
    import json

    from openrole.agents.fit_model import _CONFIG_PATH
    from openrole.config import get_settings

    raw = raw if raw is not None else (job.raw_payload or {})
    settings = get_settings()
    try:
        config_mtime = _CONFIG_PATH.stat().st_mtime
    except OSError:
        config_mtime = None
    inputs = json.dumps(
        [job.title, job.description, job.locations, str(job.source_platform), settings.candidate_graduation,
         settings.candidate_years_experience, config_mtime, {k: raw.get(k) for k in _SHORTLIST_RAW_KEYS}],
        sort_keys=True, default=str,
    )
    key = (job.id, hashlib.blake2b(inputs.encode(), digest_size=16).digest())
    found = _ASSESS_CACHE.get(key)
    if found is None:
        found = assess_shortlist(
            title=job.title, description=job.description, locations=job.locations, raw=raw,
            source_platform=job.source_platform, settings=settings,
        )
        if len(_ASSESS_CACHE) > 20_000:
            _ASSESS_CACHE.clear()
        _ASSESS_CACHE[key] = found
    return found
