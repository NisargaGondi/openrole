"""Tests for scout intelligence (tombstones, canonical keys, Tavily dedupe)."""

from __future__ import annotations



from openrole.agents.scout_intelligence import (
    build_skip_index_from_intelligence,
    canonical_job_key,
    is_job_aggregator_url,
    prefer_canonical_job_url,
    record_deleted_job,
    save_scout_intelligence,
    should_skip_scout_candidate,
    title_company_dedupe_key,
)
from openrole.agents.tavily_job_discovery import build_tavily_job_query_specs


def test_canonical_job_key_greenhouse():
    url = "https://boards.greenhouse.io/figma/jobs/1234567"
    assert canonical_job_key(url) == "gh:figma:1234567"


def test_employer_greenhouse_search_url_can_identify_a_posting():
    from openrole.agents.scout_filter import is_listing_or_aggregate_url
    from openrole.agents.scout_intelligence import posting_keys

    search = "https://stripe.com/jobs/search"
    first = f"{search}?gh_jid=123456"
    second = f"{search}?gh_jid=123457"
    board = "https://boards.greenhouse.io/stripe/jobs/123456"

    assert is_listing_or_aggregate_url(search)
    assert not is_listing_or_aggregate_url(first)
    assert posting_keys(first).isdisjoint(posting_keys(second))
    assert posting_keys(first) & posting_keys(board)


def test_title_company_dedupe_normalizes_suffix():
    a = title_company_dedupe_key("Security Engineer - Remote", "Figma")
    b = title_company_dedupe_key("Security Engineer", "Figma")
    assert a == b


def test_prefer_canonical_job_url_picks_ats():
    urls = [
        "https://www.bebee.com/job/figma-security-engineer",
        "https://boards.greenhouse.io/figma/jobs/1234567",
    ]
    assert "greenhouse.io" in (prefer_canonical_job_url(urls) or "")


def test_is_job_aggregator_url():
    assert is_job_aggregator_url("https://www.bebee.com/foo")
    assert is_job_aggregator_url("https://purpose.jobs/job/123")
    assert not is_job_aggregator_url("https://boards.greenhouse.io/figma/jobs/1")


def test_deleted_job_tombstone_blocks_rescout(tmp_path, monkeypatch):
    intel_path = tmp_path / "scout_intelligence.json"
    monkeypatch.setattr(
        "openrole.agents.scout_intelligence._INTEL_PATH",
        intel_path,
    )
    save_scout_intelligence({"version": 1, "deleted_jobs": [], "duplicate_clusters": []})
    record_deleted_job(
        job_id="abc",
        title="Security Engineer",
        company="Figma",
        source_url="https://purpose.jobs/figma/security",
    )
    idx = build_skip_index_from_intelligence()
    reason = should_skip_scout_candidate(
        url="https://purpose.jobs/figma/security",
        title="Security Engineer",
        company="Figma",
        skip_index=idx,
    )
    assert reason == "deleted_or_known_url"

    reason2 = should_skip_scout_candidate(
        url="https://boards.greenhouse.io/figma/jobs/999",
        title="Security Engineer",
        company="Figma",
        skip_index=idx,
    )
    assert reason2 == "duplicate_title_company"


def test_tavily_query_specs_include_exclusions():
    specs = build_tavily_job_query_specs(
        search_terms=["security engineer"],
        companies=[],
        max_companies=0,
    )
    assert specs
    assert "-site:bebee.com" in specs[0]["query"]


def test_build_tavily_company_query_uses_domain():
    from openrole.db.models import Company

    specs = build_tavily_job_query_specs(
        search_terms=["security engineer"],
        companies=[Company(name="Figma", domain="figma.com", metadata_json={"greenhouse_token": "figma"})],
        max_companies=1,
    )
    joined = " ".join(s["query"] for s in specs)
    assert "figma.com" in joined or "boards.greenhouse.io/figma" in joined
