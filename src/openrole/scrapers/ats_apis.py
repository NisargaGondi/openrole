"""Public ATS job board APIs (Greenhouse, Lever, Ashby)."""

from __future__ import annotations

import re
from html import unescape
from typing import Any

import httpx

from openrole.schemas.job import ParsedJob
from openrole.scrapers.url_detect import JobPlatform, JobUrlInfo
from openrole.tools.posting_dates import posted_at_from_mapping

_HTTP_TIMEOUT = 30.0
_HEADERS = {"User-Agent": "OpenRole/0.1 (job research; +https://github.com/NisargaGondi/openrole)"}


def fetch_from_ats(info: JobUrlInfo) -> ParsedJob:
    if info.platform == JobPlatform.GREENHOUSE:
        return _fetch_greenhouse(info)
    if info.platform == JobPlatform.LEVER:
        return _fetch_lever(info)
    if info.platform == JobPlatform.ASHBY:
        return _fetch_ashby(info)
    raise ValueError(f"Unsupported ATS platform: {info.platform}")


def _fetch_greenhouse(info: JobUrlInfo) -> ParsedJob:
    if not info.board_token or not info.job_id:
        raise ValueError(
            "Greenhouse URL must look like boards.greenhouse.io/{company}/jobs/{id}"
        )
    url = (
        f"https://boards-api.greenhouse.io/v1/boards/{info.board_token}"
        f"/jobs/{info.job_id}?questions=true"
    )
    data = _get_json(url)
    departments = data.get("departments") or []
    department = departments[0]["name"] if departments else None
    location = data.get("location") or {}
    loc_name = location.get("name") if isinstance(location, dict) else str(location)
    locations = [loc_name] if loc_name else []
    company_name = _title_case_board(info.board_token)
    content = data.get("content") or ""
    return ParsedJob(
        title=data.get("title") or "Unknown role",
        company_name=company_name,
        description=_strip_html(content),
        department=department,
        locations=locations,
        company_domain=_guess_domain_from_board(info.board_token),
        source_url=data.get("absolute_url") or info.url,
        source_platform=JobPlatform.GREENHOUSE.value,
        apply_url=data.get("absolute_url") or info.url,
        external_id=str(data.get("id") or info.job_id),
        posted_at=posted_at_from_mapping(data),
        raw_payload=data,
    )


def _fetch_lever(info: JobUrlInfo) -> ParsedJob:
    if not info.company_slug or not info.job_id:
        raise ValueError("Lever URL must look like jobs.lever.co/{company}/{posting_id}")
    url = f"https://api.lever.co/v0/postings/{info.company_slug}/{info.job_id}"
    data = _get_json(url)
    categories = data.get("categories") or {}
    locations: list[str] = []
    if categories.get("location"):
        locations.append(categories["location"])
    if categories.get("allLocations"):
        locations.extend(categories["allLocations"])
    locations = list(dict.fromkeys(locations))
    description = _lever_full_html(data)
    return ParsedJob(
        title=data.get("title") or data.get("text") or "Unknown role",
        company_name=_title_case_board(info.company_slug),
        description=_strip_html(str(description)),
        department=categories.get("team") or categories.get("department"),
        locations=locations,
        company_domain=None,
        source_url=data.get("hostedUrl") or info.url,
        source_platform=JobPlatform.LEVER.value,
        apply_url=data.get("applyUrl") or data.get("hostedUrl") or info.url,
        external_id=str(data.get("id") or info.job_id),
        posted_at=posted_at_from_mapping(data),
        raw_payload=data,
    )


def _location_label(value: Any) -> str | None:
    """Ashby often returns location objects, not plain strings."""
    if isinstance(value, str):
        text = value.strip()
        return text or None
    if isinstance(value, dict):
        for key in ("locationName", "name", "location", "label"):
            nested = value.get(key)
            if isinstance(nested, str) and nested.strip():
                return nested.strip()
            if isinstance(nested, dict):
                inner = _location_label(nested)
                if inner:
                    return inner
        address = value.get("address")
        postal = address.get("postalAddress") if isinstance(address, dict) else None
        if isinstance(postal, dict):
            parts = [
                postal.get("addressLocality"),
                postal.get("addressRegion"),
                postal.get("addressCountry"),
            ]
            text = ", ".join(str(part).strip() for part in parts if isinstance(part, str) and part.strip())
            if text:
                return text
    return None


def _ashby_locations(item: dict[str, Any]) -> list[str]:
    raw: list[Any] = []
    primary = item.get("locationName") or item.get("location")
    if primary:
        raw.append(primary)
    secondary = item.get("secondaryLocations") or []
    if isinstance(secondary, list):
        raw.extend(secondary)
    labels = [label for value in raw if (label := _location_label(value))]
    return list(dict.fromkeys(labels))


def _text_field(value: Any) -> str | None:
    if isinstance(value, str):
        text = value.strip()
        return text or None
    if isinstance(value, dict):
        for key in ("name", "title", "label"):
            nested = value.get(key)
            if isinstance(nested, str) and nested.strip():
                return nested.strip()
    return None


def _lever_full_html(item: dict[str, Any]) -> str:
    """Lever keeps requirements outside `description`: "What We Require",
    "Qualifications" etc. are in `lists`, and closing notes in `additional`.
    Reading only `description` dropped every requirement (Palantir, Artera)."""
    parts = [str(item.get("description") or item.get("descriptionPlain") or "")]
    for block in item.get("lists") or []:
        if not isinstance(block, dict):
            continue
        heading = str(block.get("text") or "").strip()
        content = str(block.get("content") or "").strip()
        if heading or content:
            parts.append(f"<h3>{heading}</h3><ul>{content}</ul>")
    if item.get("additional"):
        parts.append(str(item["additional"]))
    return "\n".join(p for p in parts if p.strip())


def _fetch_ashby(info: JobUrlInfo) -> ParsedJob:
    if not info.company_slug:
        raise ValueError("Ashby URL must look like jobs.ashbyhq.com/{org}/{job_id}")
    list_url = f"https://api.ashbyhq.com/posting-api/job-board/{info.company_slug}"
    payload = _get_json(list_url)
    jobs = payload.get("jobs") or []
    target = None
    for job in jobs:
        if str(job.get("id")) == info.job_id or job.get("jobUrl") == info.url.rstrip("/"):
            target = job
            break
    if target is None and info.job_id:
        # Ashby public ids in URL are often UUIDs matching `id` field
        for job in jobs:
            if info.job_id in (job.get("jobUrl") or ""):
                target = job
                break
    if target is None:
        raise ValueError(f"Ashby job not found in board '{info.company_slug}'")
    description = target.get("descriptionHtml") or target.get("descriptionPlain") or ""
    return ParsedJob(
        title=target.get("title") or "Unknown role",
        company_name=target.get("companyName") or _title_case_board(info.company_slug),
        description=_strip_html(str(description)),
        department=_text_field(target.get("department") or target.get("team")),
        locations=_ashby_locations(target),
        company_domain=None,
        source_url=target.get("jobUrl") or info.url,
        source_platform=JobPlatform.ASHBY.value,
        apply_url=target.get("applyUrl") or target.get("jobUrl") or info.url,
        external_id=str(target.get("id") or info.job_id),
        posted_at=posted_at_from_mapping(target),
        raw_payload=target,
    )


def list_greenhouse_jobs(board_token: str) -> list[dict[str, Any]]:
    """List all public postings on a Greenhouse board."""
    url = f"https://boards-api.greenhouse.io/v1/boards/{board_token}/jobs?content=true"
    data = _get_json(url)
    jobs = data.get("jobs") or []
    out: list[dict[str, Any]] = []
    for item in jobs:
        locs: list[str] = []
        primary_location = item.get("location")
        if isinstance(primary_location, dict) and primary_location.get("name"):
            locs.append(primary_location["name"])
        for loc in item.get("locations") or []:
            if isinstance(loc, dict) and loc.get("name"):
                locs.append(loc["name"])
        content = item.get("content") or ""
        out.append(
            {
                "id": item.get("id"),
                "title": item.get("title") or "Unknown role",
                "url": item.get("absolute_url"),
                "content": _strip_html(str(content)),
                "source_description": str(content),
                "locations": list(dict.fromkeys(locs)),
                "posted_at": posted_at_from_mapping(item),
            }
        )
    return out


def list_lever_jobs(company_slug: str) -> list[dict[str, Any]]:
    """List all public Lever postings for a company."""
    url = f"https://api.lever.co/v0/postings/{company_slug}?mode=json"
    data = _get_json_or_list(url)
    if not isinstance(data, list):
        return []
    out: list[dict[str, Any]] = []
    for item in data:
        categories = item.get("categories") or {}
        locations: list[str] = []
        if categories.get("location"):
            locations.append(categories["location"])
        if categories.get("allLocations"):
            locations.extend(categories["allLocations"])
        description = _lever_full_html(item)
        out.append(
            {
                "id": item.get("id"),
                "title": item.get("text") or item.get("title") or "Unknown role",
                "url": item.get("hostedUrl"),
                "description": _strip_html(str(description)),
                "source_description": str(description),
                "locations": list(dict.fromkeys(locations)),
                "posted_at": posted_at_from_mapping(item),
            }
        )
    return out


def list_ashby_jobs(org_slug: str) -> list[dict[str, Any]]:
    """List all public Ashby postings for an organization."""
    url = f"https://api.ashbyhq.com/posting-api/job-board/{org_slug}"
    data = _get_json(url)
    jobs = data.get("jobs") or []
    out: list[dict[str, Any]] = []
    for item in jobs:
        description = item.get("descriptionHtml") or item.get("descriptionPlain") or ""
        out.append(
            {
                "id": item.get("id"),
                "title": item.get("title") or "Unknown role",
                "url": item.get("jobUrl"),
                "description": _strip_html(str(description)),
                "source_description": str(description),
                "locations": _ashby_locations(item),
                "posted_at": posted_at_from_mapping(item),
            }
        )
    return out


def _get_json(url: str) -> dict[str, Any]:
    with httpx.Client(timeout=_HTTP_TIMEOUT, headers=_HEADERS, follow_redirects=True) as client:
        response = client.get(url)
        response.raise_for_status()
        data = response.json()
    if not isinstance(data, dict):
        raise ValueError(f"Unexpected JSON from {url}")
    return data


def _get_json_or_list(url: str) -> dict[str, Any] | list[Any]:
    with httpx.Client(timeout=_HTTP_TIMEOUT, headers=_HEADERS, follow_redirects=True) as client:
        response = client.get(url)
        response.raise_for_status()
        return response.json()


def _strip_html(html: str) -> str:
    text = re.sub(r"<[^>]+>", " ", html)
    text = unescape(text)
    return re.sub(r"\s+", " ", text).strip()


def _title_case_board(slug: str) -> str:
    return slug.replace("-", " ").replace("_", " ").title()


def _guess_domain_from_board(token: str) -> str | None:
    if "." in token:
        return token.lower()
    return None
