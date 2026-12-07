"""Tests for scout role + OPT filters."""

from openrole.agents.resume_scout_profile import build_scout_resume_profile
from openrole.agents.scout_filter import (
    RejectReason,
    evaluate_scout_job,
    freshness_reject_reason,
    is_listing_or_aggregate_url,
)
from openrole.config import Settings
from openrole.schemas.job import ParsedJob


def _settings(**kwargs) -> Settings:
    defaults = {
        "database_url": "sqlite:///:memory:",
        "scout_require_opt_mention": True,
    }
    defaults.update(kwargs)
    return Settings.model_construct(**defaults)


def _profile_with_resume(text: str, label: str = "ml.pdf") -> dict:
    scout = build_scout_resume_profile(text=text, label=label)
    return {"resumes": [{"label": label, "text": text}], "scout_resume_profile": scout}


def _profile_roles_only() -> dict:
    return {"scout_resume_profile": None, "resumes": []}


def test_rejects_non_software_or_role_mismatch_title():
    job = ParsedJob(
        title="Manager, Wealth Operations",
        company_name="Bank",
        description="Full-time role. STEM OPT available. Long enough description for quality checks.",
        source_url="https://boards.greenhouse.io/bank/jobs/123",
    )
    profile = _profile_roles_only()
    verdict = evaluate_scout_job(job, profile=profile, settings=_settings(scout_require_opt_mention=False))
    assert not verdict.passed
    assert verdict.reject_reason in (RejectReason.NOT_SOFTWARE, RejectReason.ROLE_MISMATCH)


def test_rejects_role_set_mismatch():
    job = ParsedJob(
        title="Enterprise Sales Manager",
        company_name="Acme",
        description="Close deals. STEM OPT sponsorship available. Long enough description for quality.",
        source_url="https://boards.greenhouse.io/acme/jobs/1",
    )
    verdict = evaluate_scout_job(
        job,
        profile=_profile_roles_only(),
        settings=_settings(scout_require_opt_mention=False),
    )
    assert not verdict.passed
    assert verdict.reject_reason == RejectReason.ROLE_MISMATCH


def test_accepts_ml_role_with_opt_without_resume():
    job = ParsedJob(
        title="Machine Learning Engineer",
        company_name="Acme",
        description=(
            "PyTorch, LLM inference, distributed training. "
            "STEM OPT and visa sponsorship available."
        ),
        source_url="https://boards.greenhouse.io/acme/jobs/99",
    )
    verdict = evaluate_scout_job(
        job,
        profile=_profile_roles_only(),
        settings=_settings(scout_require_opt_mention=False),
    )
    assert verdict.passed
    assert verdict.opt_status == "eligible"


def test_rejects_listing_url():
    assert is_listing_or_aggregate_url(
        "https://www.linkedin.com/jobs/intuit-software-engineer-jobs"
    )
    assert is_listing_or_aggregate_url("https://www.linkedin.com/jobs/search/?keywords=swe")
    assert not is_listing_or_aggregate_url(
        "https://www.linkedin.com/jobs/view/1234567890"
    )
    job = ParsedJob(
        title="Software Engineer",
        company_name="Intuit",
        description="Build products. STEM OPT available. Long enough description for quality checks.",
        source_url="https://www.linkedin.com/jobs/intuit-software-engineer-jobs",
    )
    verdict = evaluate_scout_job(
        job,
        profile=_profile_roles_only(),
        settings=_settings(scout_require_opt_mention=False),
        skip_opt=True,
    )
    assert not verdict.passed
    assert verdict.reject_reason == RejectReason.LISTING_PAGE


def test_rejects_empty_description_after_prepare():
    job = ParsedJob(
        title="Software Engineer",
        company_name="Acme",
        description="",
        source_url="https://boards.greenhouse.io/acme/jobs/42",
    )
    verdict = evaluate_scout_job(
        job,
        profile=_profile_roles_only(),
        settings=_settings(scout_require_opt_mention=False),
        skip_opt=False,
    )
    assert not verdict.passed
    assert verdict.reject_reason == RejectReason.NO_DESCRIPTION


def test_accepts_ml_resume_ml_job_with_opt():
    job = ParsedJob(
        title="Machine Learning Engineer",
        company_name="Acme",
        description="PyTorch, LLM inference. STEM OPT and visa sponsorship available.",
        source_url="https://boards.greenhouse.io/acme/jobs/7",
    )
    profile = _profile_with_resume(
        "Machine Learning Engineer. PyTorch, deep learning, NLP, LLM.",
        label="ml.pdf",
    )
    verdict = evaluate_scout_job(job, profile=profile, settings=_settings())
    assert verdict.passed
    assert verdict.opt_status == "eligible"


def test_rejects_no_sponsorship():
    job = ParsedJob(
        title="Security Engineer",
        company_name="Acme",
        description="AppSec and Python. Must be authorized to work without sponsorship.",
        source_url="https://boards.greenhouse.io/acme/jobs/8",
    )
    profile = _profile_with_resume("Security engineer. Python, AppSec.")
    verdict = evaluate_scout_job(job, profile=profile, settings=_settings())
    assert not verdict.passed
    assert verdict.reject_reason == RejectReason.OPT_INELIGIBLE


def test_rejects_unknown_opt_when_required():
    job = ParsedJob(
        title="Software Engineer",
        company_name="Acme",
        description="Distributed systems in Python and Kubernetes. Backend APIs at scale.",
        source_url="https://boards.greenhouse.io/acme/jobs/9",
    )
    profile = _profile_with_resume("Software engineer. Python, Kubernetes, backend.")
    verdict = evaluate_scout_job(job, profile=profile, settings=_settings())
    assert not verdict.passed
    assert verdict.reject_reason == RejectReason.OPT_UNKNOWN


def test_handshake_metadata_opt_eligible():
    from openrole.agents.scout_filter import assess_opt_status

    job = ParsedJob(
        title="Software Engineer",
        company_name="Acme",
        description="Build APIs and services for customers across the platform.",
        raw_payload={"metadata": {"accepts_opt": True, "will_sponsor": True}},
    )
    assert assess_opt_status(job.description or "", job) == "eligible"


def test_allows_unknown_opt_when_disabled():
    job = ParsedJob(
        title="Software Engineer",
        company_name="Acme",
        description="Distributed systems in Python and Kubernetes. Backend services.",
        source_url="https://boards.greenhouse.io/acme/jobs/10",
    )
    profile = _profile_with_resume("Software engineer. Python, Kubernetes, distributed systems.")
    verdict = evaluate_scout_job(
        job,
        profile=profile,
        settings=_settings(scout_require_opt_mention=False),
    )
    assert verdict.passed


def test_rejects_principal_when_under_experienced():
    job = ParsedJob(
        title="Principal Software Engineer",
        company_name="Microsoft",
        description=(
            "Python, PyTorch, distributed systems, ML inference. "
            "6+ years professional experience required. "
            "8+ years building distributed systems. STEM OPT sponsorship available."
        ),
        source_url="https://boards.greenhouse.io/msft/jobs/11",
    )
    profile = _profile_with_resume(
        "Machine Learning Engineer. PyTorch, Python, distributed systems, LLM inference.",
        label="ml.pdf",
    )
    verdict = evaluate_scout_job(
        job,
        profile=profile,
        settings=_settings(candidate_years_experience=2.0),
    )
    assert not verdict.passed
    assert verdict.reject_reason == RejectReason.EXPERIENCE_MISMATCH


def test_rejects_stale_posted_date():
    from datetime import datetime, timedelta, timezone

    job = ParsedJob(
        title="Software Engineer",
        company_name="Acme",
        description="Python, Kubernetes, distributed systems. STEM OPT available.",
        posted_at=datetime.now(timezone.utc) - timedelta(days=45),
        source_url="https://boards.greenhouse.io/acme/jobs/12",
    )
    profile = _profile_with_resume("Software engineer. Python, Kubernetes.")
    verdict = evaluate_scout_job(
        job,
        profile=profile,
        settings=_settings(scout_require_opt_mention=False, scout_max_age_days=30),
    )
    assert not verdict.passed
    assert verdict.reject_reason == RejectReason.STALE


def test_keeps_unknown_posted_date():
    job = ParsedJob(
        title="Software Engineer",
        company_name="Acme",
        description="Python, Kubernetes, distributed systems. STEM OPT available.",
        posted_at=None,
        source_url="https://boards.greenhouse.io/acme/jobs/13",
    )
    profile = _profile_with_resume("Software engineer. Python, Kubernetes, distributed systems.")
    verdict = evaluate_scout_job(
        job,
        profile=profile,
        settings=_settings(scout_require_opt_mention=False, scout_max_age_days=30),
    )
    assert verdict.passed


def test_rejects_intern_as_start_mismatch():
    job = ParsedJob(
        title="Software Engineer Intern",
        company_name="Acme",
        description="Summer internship 2025. Python. STEM OPT available for full-time converts.",
        source_url="https://boards.greenhouse.io/acme/jobs/14",
    )
    profile = _profile_with_resume("Software engineer. Python.")
    verdict = evaluate_scout_job(
        job,
        profile=profile,
        settings=_settings(scout_require_opt_mention=False),
        skip_opt=True,
    )
    assert not verdict.passed
    assert verdict.reject_reason == RejectReason.ROLE_MISMATCH


def test_undated_tavily_mirror_is_stale_ats_url_is_kept():
    mirror = ParsedJob(
        title="Machine Learning Engineer",
        company_name="CrowdStrike",
        description="Security ML role.",
        source_url="https://talents.vaia.com/companies/crowdstrike/ml-engineer",
        source_platform="tavily",
        raw_payload={"_openrole_tavily": True},
    )
    assert freshness_reject_reason(mirror, settings=_settings()) == RejectReason.STALE

    board = ParsedJob(
        title="Machine Learning Engineer",
        company_name="Anthropic",
        description="Research engineer role.",
        source_url="https://boards.greenhouse.io/anthropic/jobs/99",
        source_platform="greenhouse",
        raw_payload={"_openrole_tavily": True},
    )
    assert freshness_reject_reason(board, settings=_settings()) is None


def test_experience_gate_runs_without_resume_profile():
    """API scouts load no resume profile; senior roles must still be filtered."""
    base = dict(
        company_name="Acme",
        description=("PyTorch, LLM inference, distributed training. STEM OPT and visa sponsorship available."),
        source_url="https://boards.greenhouse.io/acme/jobs/100",
    )
    settings = _settings(
        scout_require_opt_mention=False,
        scout_filter_experience=True,
        candidate_years_experience=2.0,
        scout_experience_slack_years=1.0,
    )
    senior = evaluate_scout_job(
        ParsedJob(title="Senior Machine Learning Engineer", **base),
        profile=_profile_roles_only(),
        settings=settings,
    )
    assert not senior.passed
    assert senior.reject_reason == RejectReason.EXPERIENCE_MISMATCH
    junior = evaluate_scout_job(
        ParsedJob(title="Machine Learning Engineer", **base),
        profile=_profile_roles_only(),
        settings=settings,
    )
    assert junior.passed


def test_arabic_level_numbers_count_as_senior_ladder():
    from openrole.agents.experience_fit import parse_required_experience_years as req

    assert req("", "Software Engineer 3, Atlas") == 4
    assert req("", "Machine Learning Engineer 2") is None
    assert req("", "Software Engineer, New Grad 2027") is None
    assert req("", "ML Engineer (L3)") is None
