"""Tests for Jobs rank/sort signals and unlimited scout budget."""

from __future__ import annotations

from openrole.agents.job_rank_signals import (
    company_prestige,
    parse_comp_usd,
    detect_grad_years,
)
from openrole.agents.scout_budget import ScoutRunBudget


def test_parse_comp_range():
    lo, hi, label = parse_comp_usd("Base salary $140,000 – $180,000 USD")
    assert lo == 140000
    assert hi == 180000
    assert label and "140k" in label


def test_company_prestige_faang():
    score, label = company_prestige("Anthropic", "anthropic.com")
    assert score >= 90
    assert "AI" in label or "FAANG" in label


def test_detect_grad_years():
    years = detect_grad_years("New Grad 2026 / Class of 2027 welcome")
    assert 2026 in years or 2027 in years


def test_unlimited_scout_budget():
    b = ScoutRunBudget.from_settings(results_per_term=0, search_terms=["ml"])
    assert b.unlimited is True
    assert b.max_discovery >= 1000
    capped = ScoutRunBudget.from_settings(results_per_term=20, search_terms=["ml"])
    assert capped.unlimited is False
    assert capped.target_new_ingests == 20
