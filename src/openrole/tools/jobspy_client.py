"""JobSpy wrapper for LinkedIn / Indeed search-based ingestion."""

from __future__ import annotations

import importlib.util
import json
import re
import subprocess
import sys
from typing import Any

from openrole.schemas.job import ParsedJob
from openrole.scrapers.url_detect import JobPlatform
from openrole.util.json_safe import json_safe_dict


def search_jobs_bounded(*, timeout_s: float = 30.0, **kwargs: Any) -> list[ParsedJob] | None:
    """Run a board query in a worker that can be stopped on timeout."""
    worker = (
        "import json, sys\n"
        "from openrole.tools.jobspy_client import search_jobs\n"
        "rows = search_jobs(**json.load(sys.stdin))\n"
        "print(json.dumps([row.model_dump(mode='json') for row in rows]))\n"
    )
    try:
        result = subprocess.run(
            [sys.executable, "-c", worker],
            input=json.dumps(kwargs),
            capture_output=True,
            text=True,
            timeout=timeout_s,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return None
    if result.returncode:
        reason = result.stderr.strip().splitlines()
        raise ValueError(reason[-1][:500] if reason else "JobSpy worker failed.")
    return [ParsedJob.model_validate(row) for row in json.loads(result.stdout)]


def is_available() -> bool:
    if importlib.util.find_spec("jobspy") is None:
        return False
    try:
        from jobspy import scrape_jobs  # noqa: F401
    except ImportError:
        return False
    return callable(scrape_jobs)


def jobspy_install_hint() -> str:
    return (
        "JobSpy (python-jobspy) is not installed correctly. From the repo root run:\n"
        "  bash scripts/install_jobspy.sh\n"
        "Do NOT run `pip install jobspy` — that installs a different unrelated package.\n"
        "If pip fails (path with apostrophe), use a clone path without `'` in the folder name."
    )


def fetch_linkedin_by_search(
    *,
    company: str | None = None,
    title: str | None = None,
    location: str | None = None,
    linkedin_job_id: str | None = None,
    source_url: str | None = None,
) -> ParsedJob:
    """Find a LinkedIn posting via JobSpy search (no direct URL API)."""
    if not is_available():
        raise ImportError(jobspy_install_hint())

    from jobspy import scrape_jobs

    search_term = " ".join(p for p in [title, company] if p) or "software engineer"
    try:
        df = scrape_jobs(
            site_name=["linkedin"],
            search_term=search_term,
            location=location or "United States",
            results_wanted=15,
            linkedin_fetch_description=True,
        )
    except Exception as exc:
        raise ValueError(_format_jobspy_error(exc, site="LinkedIn")) from exc
    if df is None or df.empty:
        raise ValueError(
            f"No LinkedIn jobs returned for search '{search_term}'. "
            + _rate_limit_hint("LinkedIn")
        )

    row = _match_row(
        df,
        job_id=linkedin_job_id,
        source_url=source_url,
        url_columns=("job_url", "job_url_direct", "link"),
    )
    if row is None:
        raise ValueError(
            f"Could not match LinkedIn job id={linkedin_job_id or '?'} in search results. "
            "Paste the full job description below."
        )

    resolved_url = source_url or _first_str(row, "job_url", "job_url_direct", "link")
    return _row_to_parsed_job(row, source_url=resolved_url)


def fetch_indeed_by_search(
    *,
    company: str | None = None,
    title: str | None = None,
    location: str | None = None,
    indeed_job_id: str | None = None,
    source_url: str | None = None,
) -> ParsedJob:
    if not is_available():
        raise ImportError(jobspy_install_hint())

    if indeed_job_id:
        from openrole.scrapers.indeed_client import IndeedFetchError, fetch_indeed_by_job_key

        try:
            return fetch_indeed_by_job_key(indeed_job_id, source_url=source_url)
        except IndeedFetchError:
            pass

    from jobspy import scrape_jobs

    search_terms: list[str] = []
    if title or company:
        search_terms.append(" ".join(p for p in [title, company] if p))
    if not search_terms:
        search_terms.append("software engineer")

    if source_url and not (title and company):
        from openrole.db.repository import job_hints_for_url

        hint_title, hint_company = job_hints_for_url(source_url)
        if hint_title or hint_company:
            hinted = " ".join(p for p in [hint_title, hint_company] if p)
            if hinted not in search_terms:
                search_terms.insert(0, hinted)

    last_error: Exception | None = None
    for search_term in search_terms:
        try:
            df = scrape_jobs(
                site_name=["indeed"],
                search_term=search_term,
                location=location or "United States",
                results_wanted=25,
                country_indeed="USA",
            )
        except Exception as exc:
            last_error = exc
            continue
        if df is None or df.empty:
            continue

        row = _match_row(
            df,
            job_id=indeed_job_id,
            source_url=source_url,
            url_columns=("job_url", "job_url_direct"),
        )
        if row is None:
            continue

        resolved_url = source_url or _first_str(row, "job_url", "job_url_direct")
        return _row_to_parsed_job(
            row,
            source_url=resolved_url,
            platform=JobPlatform.INDEED.value,
        )

    if last_error:
        raise ValueError(_format_jobspy_error(last_error, site="Indeed")) from last_error
    raise ValueError(
        f"Could not match Indeed job id={indeed_job_id or '?'}. "
        "JobSpy search did not return this listing — try universal fetch or paste the description."
    )


def search_jobs(
    *,
    search_term: str,
    location: str = "United States",
    sites: tuple[str, ...] = ("indeed",),
    results_wanted: int = 25,
    fetch_descriptions: bool = True,
    hours_old: int | None = None,
) -> list[ParsedJob]:
    """Bulk JobSpy search for the job scout (Indeed default; LinkedIn optional)."""
    if not is_available():
        raise ImportError(jobspy_install_hint())

    from jobspy import scrape_jobs

    site_list = [s for s in sites if s in ("indeed", "linkedin", "glassdoor")]
    if not site_list:
        site_list = ["indeed"]

    kwargs: dict[str, Any] = {
        "site_name": site_list,
        "search_term": search_term,
        "location": location,
        "results_wanted": results_wanted,
        "linkedin_fetch_description": fetch_descriptions,
    }
    if "indeed" in site_list:
        kwargs["country_indeed"] = "USA"
    if hours_old is not None and int(hours_old) > 0:
        kwargs["hours_old"] = int(hours_old)

    try:
        df = scrape_jobs(**kwargs)
    except Exception as exc:
        raise ValueError(_format_jobspy_error(exc, site=",".join(site_list))) from exc

    if df is None or df.empty:
        return []

    out: list[ParsedJob] = []
    seen_urls: set[str] = set()
    for _, row in df.iterrows():
        url = _first_str(row, "job_url", "job_url_direct", "link") or ""
        if not url or url in seen_urls:
            continue
        seen_urls.add(url)
        platform = JobPlatform.INDEED.value
        if "linkedin.com" in url:
            platform = JobPlatform.LINKEDIN.value
        out.append(_row_to_parsed_job(row, source_url=url, platform=platform))
    return out


def probe_jobspy(*, site: str = "indeed") -> dict[str, Any]:
    """Quick connectivity test for Streamlit / diagnostics."""
    if not is_available():
        return {"ok": False, "error": jobspy_install_hint()}

    from jobspy import scrape_jobs

    site_name = site if site in ("linkedin", "indeed") else "indeed"
    try:
        kwargs: dict[str, Any] = {
            "site_name": [site_name],
            "search_term": "software engineer",
            "results_wanted": 2,
            "linkedin_fetch_description": False,
        }
        if site_name == "indeed":
            kwargs["location"] = "United States"
            kwargs["country_indeed"] = "USA"
        else:
            kwargs["location"] = "United States"

        df = scrape_jobs(**kwargs)
        count = 0 if df is None else len(df)
        sample = None
        if count:
            row = df.iloc[0]
            sample = {
                "title": _first_str(row, "title"),
                "company": _first_str(row, "company", "company_name"),
                "url": _first_str(row, "job_url", "job_url_direct", "link"),
            }
        return {"ok": count > 0, "site": site_name, "count": count, "sample": sample}
    except Exception as exc:
        return {"ok": False, "site": site_name, "error": str(exc)}


def _match_row(df, *, job_id: str | None, source_url: str | None, url_columns: tuple[str, ...]):
    if job_id:
        for _, candidate in df.iterrows():
            for col in url_columns:
                link = str(candidate.get(col, "") or "")
                if job_id in link:
                    return candidate
            if str(candidate.get("id", "")) == job_id:
                return candidate
    if source_url:
        for _, candidate in df.iterrows():
            for col in url_columns:
                link = str(candidate.get(col, "") or "")
                if link and (link in source_url or source_url in link):
                    return candidate
    return None


def _row_to_parsed_job(row: Any, *, source_url: str, platform: str = "linkedin") -> ParsedJob:
    title = _first_str(row, "title") or "Unknown role"
    company = _first_str(row, "company", "company_name") or "Unknown company"
    description = row.get("description")
    if description is not None and str(description) == "nan":
        description = None
    location = row.get("location")
    locations = [str(location)] if location and str(location) != "nan" else []
    direct = _first_str(row, "job_url_direct", "jobUrlDirect")
    # Prefer ATS direct apply URL when JobSpy provides it; keep board URL as source_url.
    apply_candidate = direct or source_url or None
    from openrole.tools.posting_dates import posted_at_from_mapping

    row_map = {k: (None if str(v) == "nan" else v) for k, v in dict(row).items()}
    parsed = ParsedJob(
        title=title,
        company_name=company,
        description=str(description) if description else None,
        department=None,
        locations=locations,
        company_domain=_domain_from_company(company),
        source_url=source_url or None,
        source_platform=platform,
        apply_url=apply_candidate,
        external_id=_extract_id_from_url(source_url or ""),
        posted_at=posted_at_from_mapping(row_map),
        raw_payload=json_safe_dict(row_map),
    )
    from openrole.tools.apply_url_resolver import enrich_parsed_job_apply_url

    enriched, _warnings = enrich_parsed_job_apply_url(parsed)
    return enriched


def _first_str(row: Any, *keys: str) -> str | None:
    for key in keys:
        val = row.get(key)
        if val is not None and str(val) not in ("", "nan"):
            return str(val)
    return None


def _domain_from_company(company: str) -> str | None:
    slug = re.sub(r"[^a-z0-9]+", "", company.lower())
    if len(slug) < 3:
        return None
    return f"{slug}.com"


def _extract_id_from_url(url: str) -> str | None:
    match = re.search(r"/jobs/view/(\d+)", url)
    return match.group(1) if match else None


def _format_jobspy_error(exc: Exception, *, site: str) -> str:
    msg = str(exc).lower()
    if "rate" in msg or "limit" in msg or "429" in msg or "blocked" in msg:
        return (
            f"{site} rate-limited JobSpy (python-jobspy). "
            "Paste the job description, use Greenhouse/Lever/Ashby/Workday, or retry later. "
            "JobSpy is not deprecated — ensure you installed via bash scripts/install_jobspy.sh."
        )
    return f"{site} JobSpy error: {exc}"


def _rate_limit_hint(site: str) -> str:
    return (
        f"{site} may be rate-limiting JobSpy. Paste the full job description as fallback, "
        "or use an ATS/Workday URL. Install via bash scripts/install_jobspy.sh (not pip jobspy)."
    )
