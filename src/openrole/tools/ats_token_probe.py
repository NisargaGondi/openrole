"""Find a company's public ATS job board (Greenhouse, Ashby, Lever) by probing slugs.

The scout reads company boards straight from these free public APIs, which
is the highest-quality source (the best-rated roles came from them), but 90 of
120 target companies had no board token, so they were reachable only through
paid, lossy web search. This probes a few likely slugs per company and
returns the first board that actually lists jobs.
"""

from __future__ import annotations

import re
from typing import Any

import httpx

_TIMEOUT = httpx.Timeout(6.0, read=8.0)
_HEADERS = {"User-Agent": "OpenRole/0.1 (ats board probe)"}


def candidate_slugs(name: str, domain: str | None = None) -> list[str]:
    base = (name or "").lower()
    base = re.sub(r"\b(inc|llc|ltd|corp|corporation|co|technologies|labs?)\b\.?", " ", base)
    words = re.findall(r"[a-z0-9]+", base)
    slugs: list[str] = []
    if words:
        slugs += ["".join(words), "-".join(words)]
        if len(words) == 1:
            slugs.append(words[0])
        # A lone first word of a multi-word name ("capital", "eli", "general")
        # matched other companies' boards, so it is never guessed.
    if domain:
        label = domain.lower().removeprefix("www.").split(".")[0]
        slugs.append(label)
    full_words = re.findall(r"[a-z0-9]+", (name or "").lower())
    if full_words:
        slugs.append("".join(full_words))
        slugs.append("".join(full_words) + "ai" if not full_words[-1].endswith("ai") else "".join(full_words))
    out: list[str] = []
    for slug in slugs:
        if slug and len(slug) >= 2 and slug not in out:
            out.append(slug)
    return out[:6]


def _greenhouse(client: httpx.Client, slug: str) -> int:
    r = client.get(f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs")
    if r.status_code != 200:
        return 0
    return len((r.json() or {}).get("jobs") or [])


def _ashby(client: httpx.Client, slug: str) -> int:
    r = client.get(f"https://api.ashbyhq.com/posting-api/job-board/{slug}")
    if r.status_code != 200:
        return 0
    return len((r.json() or {}).get("jobs") or [])


def _lever(client: httpx.Client, slug: str) -> int:
    r = client.get(f"https://api.lever.co/v0/postings/{slug}?mode=json&limit=200")
    if r.status_code != 200:
        return 0
    data = r.json()
    return len(data) if isinstance(data, list) else 0


_PROBES = (("greenhouse_token", _greenhouse), ("ashby_org", _ashby), ("lever_slug", _lever))


def probe_company_board(name: str, domain: str | None = None) -> dict[str, Any] | None:
    """Return {"key": metadata key, "slug": ..., "jobs": n} for the first live board."""
    with httpx.Client(timeout=_TIMEOUT, headers=_HEADERS, follow_redirects=True) as client:
        for slug in candidate_slugs(name, domain):
            for key, probe in _PROBES:
                try:
                    count = probe(client, slug)
                except Exception:  # noqa: BLE001
                    continue
                if count > 0:
                    return {"key": key, "slug": slug, "jobs": count}
    return None
