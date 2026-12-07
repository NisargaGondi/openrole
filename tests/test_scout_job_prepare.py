"""Tests for scout job prepare and OPT fixes."""

from openrole.agents.scout_filter import RejectReason, assess_opt_status, evaluate_scout_job
from openrole.agents.scout_job_prepare import is_low_quality_job_description
from openrole.config import Settings
from openrole.schemas.job import ParsedJob


def _settings(**kwargs) -> Settings:
    defaults = {
        "database_url": "sqlite:///:memory:",
        "scout_require_opt_mention": True,
    }
    defaults.update(kwargs)
    return Settings.model_construct(**defaults)


def test_spa_garbage_detected():
    text = (
        '=== STRUCTURED PAGE METADATA ===\nTitle: Eng\n'
        '{"themeOptions": {"customTheme": {"varTheme": {"primary-color": "#2C8CC9"}}}}'
        '"title": "Visa sponsorship", "description": "We have a corporate visa sponsorship programme"'
    )
    assert is_low_quality_job_description(text)


def test_assess_opt_unknown_on_spa_garbage_not_eligible():
    text = (
        '{"themeOptions": {}} "title": "Visa sponsorship", '
        '"description": "We have a corporate visa sponsorship programme"'
    )
    assert assess_opt_status(text, None) == "unknown"


def test_mayo_style_sponsorship_language_ineligible():
    text = (
        "Authorization to work and remain in the United States, without necessity for "
        "Mayo Clinic sponsorships now, or in the future. Mayo Clinic does not participate "
        "in the F-1 STEM OPT extension program"
    )
    assert assess_opt_status(text, None) == "ineligible"


def test_evaluate_rejects_after_llm_ineligible():
    """LLM ineligible alone is soft (unknown); require_opt_mention still gates unknowns."""
    job = ParsedJob(
        title="Security Engineer",
        company_name="Acme",
        description="<p>Security role building detection systems.</p>",
        raw_payload={
            "llm_enrich": {
                "visa_status": "ineligible",
                "visa_notes": "Model guessed — JD never said no sponsorship.",
            }
        },
    )
    profile = {"scout_resume_profile": None, "resumes": []}
    # Soft: without require_opt, quiet JD + LLM ineligible still passes
    soft = evaluate_scout_job(
        job,
        profile=profile,
        settings=_settings(scout_min_relevance_score=0, scout_require_opt_mention=False),
    )
    assert soft.passed
    assert soft.opt_status == "unknown"

    # Hard JD language still rejects
    hard = ParsedJob(
        title="Security Engineer",
        company_name="Mayo Clinic",
        description=(
            "Authorization to work and remain in the United States, without necessity for "
            "Mayo Clinic sponsorships now, or in the future. Mayo Clinic does not participate "
            "in the F-1 STEM OPT extension program."
        ),
        raw_payload={"llm_enrich": {"visa_status": "ineligible"}},
    )
    verdict = evaluate_scout_job(
        hard,
        profile=profile,
        settings=_settings(scout_min_relevance_score=0, scout_require_opt_mention=False),
    )
    assert not verdict.passed
    assert verdict.reject_reason == RejectReason.OPT_INELIGIBLE
    assert verdict.opt_status == "ineligible"


def test_clean_jd_still_accepts_stem_opt():
    text = "PyTorch ML role. STEM OPT and visa sponsorship available for qualified candidates."
    assert assess_opt_status(text, None) == "eligible"


def test_description_sufficient_for_scout_removed():
    """Placeholder — LLM skip for long descriptions removed in favor of batch enrich."""
    assert True
