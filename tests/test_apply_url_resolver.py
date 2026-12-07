"""Tests for LinkedIn/Indeed → ATS apply URL resolution."""

from __future__ import annotations

from openrole.schemas.job import ParsedJob
from openrole.tools.apply_url_resolver import (
    enrich_parsed_job_apply_url,
    extract_manual_apply_url,
    fill_vendor_for_url,
    resolve_apply_url,
)


def test_manual_apply_url_takes_priority():
    gh = "https://job-boards.greenhouse.io/figma/jobs/5551532004"
    res = resolve_apply_url(
        source_url="https://www.linkedin.com/jobs/view/4449049579",
        apply_url="https://www.linkedin.com/jobs/view/4449049579",
        raw_payload={
            "manual_apply_url": gh,
            "job_url_direct": "https://boards.greenhouse.io/other/jobs/999",
        },
    )
    assert res.apply_url == gh
    assert res.source == "user_manual"
    assert res.confidence == "confirmed"
    assert res.platform == "greenhouse"
    assert "linkedin.com" in (res.board_url or "")


def test_extract_manual_apply_url_nested_in_ats():
    assert (
        extract_manual_apply_url({"ats": {"manual_apply_url": "https://jobs.lever.co/x/y"}})
        == "https://jobs.lever.co/x/y"
    )


def test_prefers_job_url_direct_greenhouse():
    res = resolve_apply_url(
        source_url="https://www.linkedin.com/jobs/view/4449049579",
        apply_url="https://www.linkedin.com/jobs/view/4449049579",
        raw_payload={
            "job_url_direct": "https://boards.greenhouse.io/twinprime/jobs/12345",
        },
    )
    assert res.platform == "greenhouse"
    assert "greenhouse.io" in res.apply_url
    assert res.confidence == "confirmed"
    assert res.source == "job_url_direct"


def test_keeps_existing_ats_apply_url():
    res = resolve_apply_url(
        source_url="https://www.linkedin.com/jobs/view/1",
        apply_url="https://jobs.ashbyhq.com/acme/abc-123",
        raw_payload={},
    )
    assert res.platform == "ashby"
    assert res.source == "existing_ats"


def test_fallback_to_linkedin_when_no_direct():
    res = resolve_apply_url(
        source_url="https://www.linkedin.com/jobs/view/99",
        apply_url="https://www.linkedin.com/jobs/view/99",
        raw_payload={},
    )
    assert res.confidence == "fallback"
    assert "linkedin.com" in res.apply_url


def test_enrich_parsed_job_sets_ats_meta():
    parsed = ParsedJob(
        title="SE",
        company_name="Twin Prime",
        source_url="https://www.linkedin.com/jobs/view/1",
        apply_url="https://www.linkedin.com/jobs/view/1",
        raw_payload={"job_url_direct": "https://jobs.lever.co/twinprime/uuid"},
    )
    enriched, warnings = enrich_parsed_job_apply_url(parsed)
    assert "lever.co" in (enriched.apply_url or "")
    assert (enriched.raw_payload or {}).get("ats", {}).get("vendor") == "lever"
    assert warnings


def test_fill_vendor_router():
    assert fill_vendor_for_url("https://boards.greenhouse.io/x/jobs/1") == "greenhouse"
    assert fill_vendor_for_url("https://jobs.ashbyhq.com/x/y") == "ashby"
    assert fill_vendor_for_url("https://jobs.lever.co/x/y") == "lever"
    assert fill_vendor_for_url("https://www.linkedin.com/jobs/view/1") == "unknown"
    assert (
        fill_vendor_for_url(
            "https://www.google.com/about/careers/applications/apply?jobId=abc"
        )
        == "google_careers"
    )
