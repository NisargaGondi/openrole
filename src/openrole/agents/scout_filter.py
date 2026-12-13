"""Rigorous scout filters: software roles + resume match + F-1/OPT eligibility."""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum
from typing import Any

from openrole.agents.experience_fit import experience_fit, estimate_candidate_years_experience
from openrole.agents.resume_scout_profile import ScoutResumeProfile, job_matches_resume
from openrole.config import Settings, get_settings
from openrole.schemas.job import ParsedJob

_NON_SOFTWARE_TITLE = re.compile(
    r"\b("
    r"wealth|financial advisor|financial planner|portfolio|banker|teller|"
    r"nurse|registered nurse|\brn\b|\blpn\b|clinical|medical assistant|"
    r"pharmacist|physical therapist|dental|veterinary|"
    r"sales (?:rep|representative|associate|manager)|account executive|"
    r"marketing manager|brand manager|copywriter|"
    r"recruiter|talent acquisition|hr manager|human resources|"
    r"customer service|call center|warehouse|forklift|delivery driver|truck driver|cdl|"
    r"cashier|retail|store manager|"
    r"bookkeeper|accountant|auditor|tax preparer|paralegal|"
    r"underwriter|loan officer|mortgage|insurance agent|"
    r"property manager|real estate agent|leasing consultant|"
    r"chef|cook|food server|restaurant server|bartender|housekeeper|care coordinator"
    r")\b",
    re.I,
)

_SOFTWARE_TITLE = re.compile(
    r"\b("
    r"software|swe|sde|developer|programmer|"
    r"(?:machine learning|ml|ai|data|security|cyber|cloud|platform|"
    r"backend|front[\s-]?end|full[\s-]?stack|infra|devops|site reliability|sre|"
    r"research|applied) engineer|"
    r"research scientist|applied scientist|scientist|"
    r"security researcher|penetration tester|"
    r"engineering intern|software intern|"
    # Startup titles: "Member of Technical Staff - Security", "Founding Engineer"
    r"member of (?:the )?technical staff|technical staff|mts|founding engineer|forward[\s-]deployed"
    r")\b",
    re.I,
)

_OPT_POSITIVE = re.compile(
    r"(?:"
    r"\bstem opt\b|optional practical training|"
    r"\bcpt\b|curricular practical training|"
    r"\bwill sponsor\b|sponsorship (?:is )?available|"
    r"\bh-?1b sponsor(?:ship)?\b|"
    r"visa sponsorship (?:is )?available|"
    r"open to (?:international|f-?1) students|"
    r"eligible for (?:stem )?opt"
    r")",
    re.I,
)

_OPT_NEGATIVE = re.compile(
    r"(?:"
    r"\bno sponsorship\b|\bnot sponsor\b|cannot sponsor|unable to sponsor|will not sponsor|"
    r"\bwithout sponsorship\b|unsponsored|"
    r"without necessity for.{0,50}sponsor|"
    r"does not participate in.{0,60}(?:f-?1|stem opt)|"
    r"not participate in the f-?1 stem opt|"
    r"authorized to work.{0,80}without.{0,50}sponsor|"
    r"authorization to work.{0,80}without.{0,50}sponsor|"
    r"us citizen(?:ship)?(?: only| required)?|u\.s\. citizen(?:ship)?(?: only| required)?|"
    r"must be (?:a )?(?:u\.s\. |us )?citizen|"
    r"green card (?:required|only)|permanent resident(?: only| required)|"
    r"\bclearance required\b"
    r")",
    re.I,
)


class RejectReason(str, Enum):
    NOT_SOFTWARE = "not_software"
    RESUME_MISMATCH = "resume_mismatch"
    ROLE_MISMATCH = "role_mismatch"
    EXPERIENCE_MISMATCH = "experience_mismatch"
    FIT_MISMATCH = "fit_mismatch"
    OPT_INELIGIBLE = "opt_ineligible"
    OPT_UNKNOWN = "opt_unknown"
    STALE = "stale"
    START_MISMATCH = "start_mismatch"
    GHOST_REPOST = "ghost_repost"
    EXPIRED = "expired"
    LISTING_PAGE = "listing_page"
    NO_DESCRIPTION = "no_description"
    # Back-compat alias
    WRONG_FIELD = "resume_mismatch"


# Aggregate / multi-job SERP pages — not a single posting.
_LISTING_URL_RE = re.compile(
    r"(?:"
    r"/jobs/[^/]*-jobs(?:/|\?|$)|"
    r"jobs-in-[^/?#]+|"
    r"/jobs/search(?:/|\?|$)|"
    r"/jobs/collections?/|"
    r"/jobs/view-all|"
    r"/careers/?$|"
    r"/careers/search|"
    r"/employment/?$|"
    r"/job-openings/?$|"
    r"linkedin\.com/jobs/(?!view/)|"
    r"indeed\.com/(?:jobs|q-)|"
    r"glassdoor\.com/Job/jobs|"
    r"lever\.co/[^/]+/?$"
    r")",
    re.I,
)


@dataclass(frozen=True)
class ScoutJobVerdict:
    passed: bool
    relevance_score: int
    role_families: tuple[str, ...]  # matched resume skill highlights
    opt_status: str
    reject_reason: RejectReason | None = None
    match_hits: int = 0
    shortlist: dict[str, Any] | None = None
    detail: str | None = None  # fit-model explanation (reject reason or top reasons)

    @property
    def reject_label(self) -> str | None:
        if self.reject_reason is None:
            return None
        return {
            RejectReason.NOT_SOFTWARE: "Not a software/tech role",
            RejectReason.RESUME_MISMATCH: "Does not match selected resume",
            RejectReason.ROLE_MISMATCH: "Title does not match scout role set",
            RejectReason.EXPERIENCE_MISMATCH: "Requires more years of experience than you have",
            RejectReason.FIT_MISMATCH: "Doesn't fit your profile (level, PhD, location or clearance)",
            RejectReason.OPT_INELIGIBLE: "No visa sponsorship / OPT",
            RejectReason.OPT_UNKNOWN: "OPT/sponsorship not mentioned (required)",
            RejectReason.STALE: "Posted more than 30 days ago",
            RejectReason.START_MISMATCH: "Start date / intern / class year does not match Dec 2026 join",
            RejectReason.GHOST_REPOST: "Same role relisted multiple times (ghost posting)",
            RejectReason.EXPIRED: "ATS posting is no longer live",
            RejectReason.LISTING_PAGE: "URL is a job listing / search page, not a single posting",
            RejectReason.NO_DESCRIPTION: "No usable job description after fetch",
        }.get(self.reject_reason, self.reject_reason.value)


def is_listing_or_aggregate_url(url: str | None) -> bool:
    """True for multi-job SERP / careers hub URLs (not a single posting)."""
    if not url or not str(url).strip():
        return False
    from openrole.agents.scout_intelligence import canonical_job_key, is_job_aggregator_url

    if is_job_aggregator_url(str(url).strip()):
        return True
    if (canonical_job_key(str(url)) or "").startswith("gh-job:"):
        return False
    return bool(_LISTING_URL_RE.search(str(url).strip()))


def job_text_blob(parsed: ParsedJob) -> str:
    return " ".join(
        filter(
            None,
            [parsed.title, parsed.department, parsed.description, " ".join(parsed.locations or [])],
        )
    )


def assess_opt_status(text: str, parsed: ParsedJob | None = None) -> str:
    """OPT/sponsorship — JD text is authoritative; LLM only upgrades/clarifies.

    GLM often labels quiet JDs as ``ineligible``. Without explicit "no sponsorship"
    language we treat that as ``unknown`` (soft warning), not a hard reject.
    """
    from openrole.agents.scout_job_prepare import is_low_quality_job_description

    lower = (text or "").lower()
    text_status = "unknown"
    if not is_low_quality_job_description(text):
        if _OPT_NEGATIVE.search(lower):
            text_status = "ineligible"
        elif _OPT_POSITIVE.search(lower):
            text_status = "eligible"

    llm_status: str | None = None
    if parsed and parsed.raw_payload:
        enrich = parsed.raw_payload.get("llm_enrich") or {}
        if isinstance(enrich, dict):
            visa_status = enrich.get("visa_status")
            if visa_status in ("eligible", "ineligible", "unknown"):
                llm_status = str(visa_status)
            elif enrich.get("accepts_opt") or enrich.get("accepts_cpt") or enrich.get("will_sponsor"):
                llm_status = "eligible"
            elif enrich.get("work_auth_us_only") is True:
                llm_status = "ineligible"

        meta = parsed.raw_payload.get("metadata") or {}
        if isinstance(meta, dict) and llm_status is None:
            if (
                meta.get("accepts_opt")
                or meta.get("will_sponsor")
                or meta.get("accepts_cpt")
                or meta.get("accepts_opt_candidates")
                or meta.get("accepts_cpt_candidates")
                or meta.get("willing_to_sponsor_candidate")
            ):
                llm_status = "eligible"
            elif meta.get("work_auth_required") is True and meta.get("will_sponsor") is False:
                llm_status = "ineligible"

    if text_status == "ineligible":
        return "ineligible"
    if text_status == "eligible" or llm_status == "eligible":
        return "eligible"
    # LLM "ineligible" without JD negative language → unknown (ingest with warning)
    if llm_status == "ineligible" and text_status != "ineligible":
        return "unknown"
    if llm_status == "unknown":
        return "unknown"
    return text_status


def is_software_role(title: str, full_text: str) -> bool:
    title = title or ""
    if _NON_SOFTWARE_TITLE.search(title):
        return False
    if _SOFTWARE_TITLE.search(title):
        return True
    if re.search(r"\bengineer\b", title, re.I):
        tech_signals = (
            r"\b(python|java|javascript|typescript|c\+\+|kubernetes|aws|gcp|"
            r"distributed|api|microservice|git|ci/cd|software|machine learning|security)\b"
        )
        return bool(re.search(tech_signals, full_text, re.I))
    return False


def _scout_profile_from_context(profile: dict[str, Any]) -> ScoutResumeProfile | None:
    raw = profile.get("scout_resume_profile")
    if isinstance(raw, ScoutResumeProfile):
        return raw
    return None


def _candidate_years(
    profile: dict[str, Any],
    settings: Settings,
    scout_profile: ScoutResumeProfile | None,
) -> float:
    if settings.candidate_years_experience is not None:
        return float(settings.candidate_years_experience)
    for key in ("resume_text", "text"):
        raw = profile.get(key)
        if isinstance(raw, str) and raw.strip():
            return estimate_candidate_years_experience(raw)
    resumes = profile.get("resumes") or []
    if isinstance(resumes, list):
        for item in resumes:
            if isinstance(item, dict):
                text = item.get("text") or ""
                if text.strip():
                    return estimate_candidate_years_experience(text)
    if scout_profile:
        label = scout_profile.resume_label.lower()
        if "phd" in label:
            return 4.0
    return 2.0


def _undated_tavily_mirror(parsed: ParsedJob) -> bool:
    """Tavily snippet hits with no employer posted date are usually stale mirrors.

    Greenhouse, Lever, Ashby, and Workday URLs are kept: those boards expose a date
    when the API fetch succeeds, and a missing date there is not the aggregator case.
    """
    if parsed.posted_at is not None:
        return False
    raw = parsed.raw_payload or {}
    platform = (parsed.source_platform or "").lower()
    if platform not in {"tavily", "careers_page"} and not raw.get("_openrole_tavily"):
        return False
    from openrole.scrapers.url_detect import JobPlatform, detect_job_url

    url = parsed.source_url or parsed.apply_url or ""
    try:
        detected = detect_job_url(url).platform if url else JobPlatform.UNKNOWN
    except Exception:
        detected = JobPlatform.UNKNOWN
    return detected not in (
        JobPlatform.GREENHOUSE,
        JobPlatform.LEVER,
        JobPlatform.ASHBY,
        JobPlatform.WORKDAY,
    )


def freshness_reject_reason(
    parsed: ParsedJob,
    *,
    settings: Settings | None = None,
    ghost_index: Any = None,
) -> RejectReason | None:
    """Cheap pre-LLM gates: stale posted date, explicit start mismatch, ghost repost.

    Unknown posted dates and silent start language are kept.
    """
    settings = settings or get_settings()
    from openrole.tools.posting_dates import is_stale

    max_age = int(getattr(settings, "scout_max_age_days", 30) or 0)
    direct_board = (parsed.source_platform or "").lower() in ("greenhouse", "lever", "ashby")
    # A posting still listed on the company's own ATS board is open, whatever
    # its original date (59 live board postings were dropped as "stale" in one
    # run). The age rule still applies to aggregator mirrors.
    if not direct_board and is_stale(parsed.posted_at, max_age_days=max_age):
        return RejectReason.STALE
    if _undated_tavily_mirror(parsed):
        return RejectReason.STALE

    from openrole.agents.start_window import start_mismatch_reason

    if start_mismatch_reason(parsed.title or "", job_text_blob(parsed), settings=settings):
        return RejectReason.START_MISMATCH

    if ghost_index is not None and getattr(ghost_index, "is_ghost", None):
        url = (parsed.source_url or parsed.apply_url or "").strip()
        if ghost_index.is_ghost(
            company=parsed.company_name,
            title=parsed.title,
            url=url or None,
        ):
            return RejectReason.GHOST_REPOST
    return None


def evaluate_scout_job(
    parsed: ParsedJob,
    *,
    profile: dict[str, Any],
    search_term: str | None = None,
    settings: Settings | None = None,
    skip_opt: bool = False,
    ghost_index: Any = None,
) -> ScoutJobVerdict:
    """Gate jobs: listing URL + role set + freshness + software + OPT (mandatory)."""
    from openrole.agents.scout_job_prepare import is_low_quality_job_description
    from openrole.tools.scout_roles import load_scout_roles, matched_role_keywords, title_matches_role_set

    settings = settings or get_settings()
    title = parsed.title or ""
    url = (parsed.source_url or parsed.apply_url or "").strip()

    from openrole.agents.fit_model import score_fit
    from openrole.agents.shortlist import assess_shortlist, source_description

    original_description, _ = source_description(parsed.description, parsed.raw_payload)
    original = parsed.model_copy(update={"description": original_description})
    lower = job_text_blob(original).lower()
    fit = score_fit(original)
    relevance = fit.score

    if is_listing_or_aggregate_url(url):
        return ScoutJobVerdict(
            passed=False,
            relevance_score=relevance,
            role_families=(),
            opt_status=assess_opt_status(lower, parsed),
            reject_reason=RejectReason.LISTING_PAGE,
        )

    roles = load_scout_roles()
    role_ok, _role_kind = title_matches_role_set(title, roles)
    if not role_ok:
        return ScoutJobVerdict(
            passed=False,
            relevance_score=relevance,
            role_families=(),
            opt_status=assess_opt_status(lower, parsed),
            reject_reason=RejectReason.ROLE_MISMATCH,
        )

    cheap = freshness_reject_reason(original, settings=settings, ghost_index=ghost_index)
    if cheap is not None:
        return ScoutJobVerdict(
            passed=False,
            relevance_score=relevance,
            role_families=(),
            opt_status=assess_opt_status(lower, parsed),
            reject_reason=cheap,
        )

    if not is_software_role(title, lower):
        return ScoutJobVerdict(
            passed=False,
            relevance_score=relevance,
            role_families=(),
            opt_status=assess_opt_status(lower, parsed),
            reject_reason=RejectReason.NOT_SOFTWARE,
        )

    # Candidate-fit hard rejects (level, PhD, location, clearance, years).
    assessment = assess_shortlist(
        title=title, description=parsed.description, locations=parsed.locations, raw=parsed.raw_payload,
        settings=settings, source_platform=parsed.source_platform,
    )
    if assessment.status == "ineligible":
        blocker = next(item for item in assessment.evidence if item["status"] == "ineligible")
        return ScoutJobVerdict(
            passed=False, relevance_score=0, role_families=(),
            opt_status=assess_opt_status(lower, parsed), reject_reason=RejectReason.FIT_MISMATCH,
            detail=blocker["reason"],
        )
    if fit.rejected:
        reason = (
            RejectReason.EXPERIENCE_MISMATCH
            if (fit.reject_reason or "").startswith(("level", "needs "))
            else RejectReason.FIT_MISMATCH
        )
        return ScoutJobVerdict(
            passed=False,
            relevance_score=0,
            role_families=(),
            opt_status="unknown",
            reject_reason=reason,
            detail=fit.reject_reason,
        )

    # After JD prepare: require a usable description.
    if not skip_opt and is_low_quality_job_description(parsed.description):
        return ScoutJobVerdict(
            passed=False,
            relevance_score=relevance,
            role_families=tuple(matched_role_keywords(title, roles)[:5]),
            opt_status=assess_opt_status(lower, parsed),
            reject_reason=RejectReason.NO_DESCRIPTION,
        )

    scout_profile = _scout_profile_from_context(profile)
    matched_terms: list[str] = list(matched_role_keywords(title, roles)[:8])
    match_hits = len(matched_terms)

    # Optional resume alignment only when a resume profile was explicitly loaded.
    if scout_profile is not None:
        ok, match_hits, resume_terms = job_matches_resume(lower, title, scout_profile)
        if resume_terms:
            matched_terms = list(dict.fromkeys([*matched_terms, *resume_terms]))[:8]
        if not ok and relevance < settings.scout_min_relevance_score:
            return ScoutJobVerdict(
                passed=False,
                relevance_score=relevance,
                role_families=tuple(matched_terms[:5]),
                opt_status=assess_opt_status(lower, parsed),
                reject_reason=RejectReason.RESUME_MISMATCH,
                match_hits=match_hits,
            )


    # Experience/seniority gate runs for every scout, not only when a resume
    # profile was loaded (API runs never load one, so it had never fired:
    # 89% of evaluated senior roles then failed evaluation, a wasted spend).
    if settings.scout_filter_experience:
        candidate_years = _candidate_years(profile, settings, scout_profile)
        fits_exp, required_years, _ = experience_fit(
            job_text=original_description,
            title=title,
            candidate_years=candidate_years,
            slack_years=float(settings.scout_experience_slack_years),
        )
        if not fits_exp and required_years is not None:
            return ScoutJobVerdict(
                passed=False,
                relevance_score=relevance,
                role_families=tuple(matched_terms[:5]),
                opt_status=assess_opt_status(lower, parsed),
                reject_reason=RejectReason.EXPERIENCE_MISMATCH,
                match_hits=match_hits,
            )

    opt_status = assess_opt_status(job_text_blob(original), parsed)
    if not skip_opt:
        if opt_status == "ineligible":
            return ScoutJobVerdict(
                passed=False,
                relevance_score=relevance,
                role_families=tuple(matched_terms[:5]),
                opt_status=opt_status,
                reject_reason=RejectReason.OPT_INELIGIBLE,
                match_hits=match_hits,
            )
        if settings.scout_require_opt_mention and opt_status == "unknown":
            return ScoutJobVerdict(
                passed=False,
                relevance_score=relevance,
                role_families=tuple(matched_terms[:5]),
                opt_status=opt_status,
                reject_reason=RejectReason.OPT_UNKNOWN,
                match_hits=match_hits,
            )

    return ScoutJobVerdict(
        passed=True,
        relevance_score=relevance,
        role_families=tuple(matched_terms[:8]),
        opt_status=opt_status,
        match_hits=match_hits,
        shortlist=assessment.to_dict(),
    )


def default_scout_search_terms(profile: dict[str, Any], settings: Settings | None = None) -> list[str]:
    """Search terms from scout_roles.yml (preferred), then env overrides."""
    settings = settings or get_settings()
    from openrole.tools.scout_roles import load_scout_roles

    roles = load_scout_roles()
    if roles.search_terms:
        return list(roles.search_terms)

    custom = settings.scout_search_terms_list()
    if custom:
        return custom

    scout = _scout_profile_from_context(profile)
    if scout and scout.search_terms:
        return list(scout.search_terms)

    raw = (settings.candidate_role_search or "").strip()
    if raw:
        parts = [p.strip() for p in raw.replace(";", ",").split(",") if p.strip()]
        if parts:
            return parts[:6]

    return ["software engineer"]
