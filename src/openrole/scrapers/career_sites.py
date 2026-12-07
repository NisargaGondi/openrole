"""Discover jobs from company career pages and ATS boards."""

from __future__ import annotations

from typing import Any

import httpx

from openrole.schemas.job import ParsedJob
from openrole.scrapers.ats_apis import list_ashby_jobs, list_greenhouse_jobs, list_lever_jobs
from openrole.scrapers.url_detect import JobPlatform

_HTTP_TIMEOUT = 20.0
_HEADERS = {"User-Agent": "OpenRole/0.1 (job scout)"}


def discover_from_company_metadata(
    *,
    company_name: str,
    domain: str | None,
    metadata: dict[str, Any] | None,
) -> list[ParsedJob]:
    """Pull open roles from Greenhouse/Lever/Ashby tokens or a light careers-page probe.

    Does **not** call Tavily — the scout already has a dedicated Tavily phase. Nested
    Tavily here made ATS look stuck (long silent HTTPS waits per company).
    """
    meta = metadata or {}
    jobs: list[ParsedJob] = []

    gh = meta.get("greenhouse_token") or meta.get("greenhouse_board")
    if gh:
        try:
            for item in list_greenhouse_jobs(str(gh)):
                jobs.append(
                    ParsedJob(
                        title=item["title"],
                        company_name=company_name,
                        description=item.get("content"),
                        locations=item.get("locations") or [],
                        company_domain=domain,
                        source_url=item["url"],
                        source_platform=JobPlatform.GREENHOUSE.value,
                        apply_url=item["url"],
                        external_id=str(item.get("id", "")),
                        posted_at=item.get("posted_at"),
                        raw_payload={
                            "source_job_description": item["source_description"],
                            "source_job_locations": item.get("locations") or [],
                        }
                        if item.get("source_description") else None,
                    )
                )
        except Exception:
            pass

    lever = meta.get("lever_slug") or meta.get("lever_client")
    if lever:
        try:
            for item in list_lever_jobs(str(lever)):
                jobs.append(
                    ParsedJob(
                        title=item["title"],
                        company_name=company_name,
                        description=item.get("description"),
                        locations=item.get("locations") or [],
                        company_domain=domain,
                        source_url=item["url"],
                        source_platform=JobPlatform.LEVER.value,
                        apply_url=item["url"],
                        external_id=str(item.get("id", "")),
                        posted_at=item.get("posted_at"),
                        raw_payload={
                            "source_job_description": item["source_description"],
                            "source_job_locations": item.get("locations") or [],
                        }
                        if item.get("source_description") else None,
                    )
                )
        except Exception:
            pass

    ashby = meta.get("ashby_org") or meta.get("ashby_board")
    if ashby:
        try:
            for item in list_ashby_jobs(str(ashby)):
                jobs.append(
                    ParsedJob(
                        title=item["title"],
                        company_name=company_name,
                        description=item.get("description"),
                        locations=item.get("locations") or [],
                        company_domain=domain,
                        source_url=item["url"],
                        source_platform=JobPlatform.ASHBY.value,
                        apply_url=item["url"],
                        external_id=str(item.get("id", "")),
                        posted_at=item.get("posted_at"),
                        raw_payload={
                            "source_job_description": item["source_description"],
                            "source_job_locations": item.get("locations") or [],
                        }
                        if item.get("source_description") else None,
                    )
                )
        except Exception:
            pass

    careers_url = meta.get("careers_url")
    if careers_url and not jobs:
        jobs.extend(_probe_careers_page(company_name, domain, str(careers_url)))

    return jobs


def _probe_careers_page(company_name: str, domain: str | None, url: str) -> list[ParsedJob]:
    """Lightweight fetch for custom career pages — full parse deferred to ingest_job."""
    try:
        resp = httpx.get(url, headers=_HEADERS, timeout=_HTTP_TIMEOUT, follow_redirects=True)
        resp.raise_for_status()
    except Exception:
        return []
    # Store as a single discoverable entry; user/scout can re-ingest URL for full JD
    return [
        ParsedJob(
            title=f"Careers page — {company_name}",
            company_name=company_name,
            description=resp.text[:5000] if resp.text else None,
            company_domain=domain,
            source_url=url,
            source_platform="careers_page",
            apply_url=url,
            raw_payload={"scout_note": "custom careers page — re-ingest individual job URLs"},
        )
    ]
