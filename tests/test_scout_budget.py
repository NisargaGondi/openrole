"""Tests for scout run budgeting."""

from openrole.agents.scout_budget import ScoutRunBudget, select_jobs_matching_terms
from openrole.schemas.job import ParsedJob


def test_budget_scales_with_target_ingests_not_num_terms():
    """Slider value is total ingest target — multi-term must not multiply it."""
    b = ScoutRunBudget.from_settings(
        results_per_term=20,
        search_terms=["ml engineer", "security", "software engineer", "cyber"],
    )
    assert b.target_new_ingests == 20
    assert b.max_discovery == 120
    assert b.max_raw_discovery == 960
    assert b.max_candidate_hits == 50  # 2.5×
    assert b.max_llm_prepare == 50
    assert b.jobspy_results_per_term == 20
    assert b.handshake_results_per_term == 5
    assert b.max_tavily_companies <= 8
    assert b.max_jobs_per_ats_board <= 12


def test_budget_small_target():
    b = ScoutRunBudget.from_settings(results_per_term=5, search_terms=["ml engineer"])
    assert b.target_new_ingests == 5
    assert b.max_discovery == 30
    assert b.max_llm_prepare >= 7
    assert b.jobspy_results_per_term == 20


def test_twenty_three_terms_still_get_enough_results_per_jobspy_query():
    b = ScoutRunBudget.from_settings(
        results_per_term=40, search_terms=[f"term {i}" for i in range(23)]
    )
    assert b.target_new_ingests == 40
    assert b.jobspy_results_per_term == 10
    assert b.handshake_results_per_term == 3


def test_select_jobs_matching_terms_limits_board():
    jobs = [
        ParsedJob(title="Software Engineer", company_name="Co", description="backend"),
        ParsedJob(title="Machine Learning Engineer", company_name="Co", description="pytorch"),
        ParsedJob(title="Accountant", company_name="Co", description="finance"),
    ]
    picked = select_jobs_matching_terms(jobs, ["machine learning engineer"], limit=1)
    assert len(picked) == 1
    assert "Machine Learning" in picked[0].title
