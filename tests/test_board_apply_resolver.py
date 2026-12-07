"""Tests for board → ATS apply URL helpers (LinkedIn / Handshake edge cases)."""

from __future__ import annotations

from openrole.tools.apply_url_resolver import fill_vendor_for_url, is_ats_url, resolve_apply_url
from openrole.tools.board_apply_resolver import extract_ats_urls_from_html


def test_google_careers_counts_as_ats():
    url = (
        "https://www.google.com/about/careers/applications/apply?"
        "jobId=CiUAL2FckUqBTxeugs9TcPtio3T4GcznvQiMTHfXreqzLIai5TYnEjsA1Ny"
    )
    assert is_ats_url(url)
    assert fill_vendor_for_url(url) == "google_careers"


def test_ashby_from_linkedin_html_extract():
    html = (
        '<html><body><script>window.open('
        '"https://jobs.ashbyhq.com/GPTZero/9e23e2df-d15d-4bf5-a841-ced573fb8511/application'
        '?utm_source=XoW9k5bL7O&src=LinkedIn")</script></body></html>'
    )
    found = extract_ats_urls_from_html(html)
    assert found
    assert "ashbyhq.com" in found[0]
    assert "GPTZero" in found[0]


def test_handshake_fallback_without_direct():
    res = resolve_apply_url(
        source_url="https://app.joinhandshake.com/jobs/11210071",
        apply_url="https://app.joinhandshake.com/jobs/11210071",
        raw_payload={},
    )
    assert res.confidence == "fallback"
    assert "handshake" in res.apply_url


def test_linkedin_null_job_url_direct_still_fallback():
    res = resolve_apply_url(
        source_url="https://www.linkedin.com/jobs/view/4348272559",
        apply_url="https://www.linkedin.com/jobs/view/4348272559",
        raw_payload={"job_url_direct": None, "site": "linkedin"},
    )
    assert res.confidence == "fallback"
    assert res.platform in (None, "linkedin")
