"""Check whether a discovered contact still works at the target company.

Alumni directories go stale. We never email someone as if they
are at Google (etc.) without a current-employer check.

Order: cheap title heuristics first, then a small Tavily lookup for alumni.
Unknown stays in the list; departed is dropped from outreach.
"""

from __future__ import annotations

import re
from typing import Any, Callable, Iterable

from openrole.schemas.contact import DiscoveredContact

STATUS_CURRENT = "current"
STATUS_DEPARTED = "departed"
STATUS_UNKNOWN = "unknown"
# Found by web search only, and the LinkedIn result never ties them to the
# company (Cognition: an Amazon MTS, a UPenn researcher and an "AI Cognition
# Researcher" were drafted to at guessed @cognition.ai addresses).
STATUS_UNVERIFIED = "unverified"
EXCLUDED_EMPLOYMENT = frozenset({STATUS_DEPARTED, STATUS_UNVERIFIED})

_AFFIL_POSITIVE = r"(?:@|\bat\b|\bfor\b|\s[-–—|·]|^[-–—|·]|experience:|company:|headline:)\s*"
_AFFIL_OTHER_RE = re.compile(r"(?:@|\bat\s)\s*([A-Z][\w.&'’-]*(?:\s+[A-Z][\w.&'’-]*){0,3})")


def affiliation_from_evidence(company: str, evidence: str | None) -> tuple[str, str]:
    """('yes'|'no'|'unclear', reason) from a LinkedIn search result's text."""
    text = re.sub(r"\s+", " ", evidence or "").strip()
    if not text:
        return "unclear", "no public profile text"
    low = text.lower()
    aliases = sorted(_aliases(company), key=len, reverse=True)
    for alias in aliases:
        if re.search(_AFFIL_POSITIVE + re.escape(alias) + r"\b", low):
            return "yes", f"LinkedIn lists {alias}"
    head = text[:320]
    for match in _AFFIL_OTHER_RE.finditer(head):
        org = match.group(1).strip(" .,;:|/")
        # LinkedIn result text runs field labels together ("Airbnb Current role: ...").
        org = re.sub(r"\s+(?:Current|Location|Seniority|Headline|Experience|Description|Education)\b.*$", "", org)
        if org.lower() in {"linkedin", "the", "a"} or len(org) < 3:
            continue
        if not _matches_company(org, aliases):
            return "no", f"LinkedIn shows them at {org}"
    return "unclear", f"LinkedIn result never mentions {company}"

_LEGAL_SUFFIX_RE = re.compile(
    r",?\s+\b(?:inc\.?|llc\.?|ltd\.?|corp\.?|corporation|incorporated|company|co\.?)\s*$",
    re.I,
)
_FORMER_TITLE_RE = re.compile(
    r"\b(former|formerly|previously|ex[- ]|past)\b|\bno longer\b|\bleft\b",
    re.I,
)
_NOW_AT_RE = re.compile(
    r"(?:now|currently|presently)\s+(?:a[n]? )?(?:\w+\s+){0,4}(?:at|with|@)\s+"
    r"([A-Za-z0-9][\w.&'’ -]{1,50})",
    re.I,
)
_TITLE_AT_RE = re.compile(
    r"\b(?:engineer|engineering|manager|director|scientist|researcher|analyst|"
    r"intern|lead|head|officer|president|staff|principal|vp)\b"
    r"[^.\n]{0,48}\b(?:at|@)\s+([A-Za-z0-9][\w.&'’ -]{1,50})",
    re.I,
)

SearchFn = Callable[..., list[dict[str, Any]]]


def _brand_name(name: str) -> str:
    cleaned = _LEGAL_SUFFIX_RE.sub("", (name or "").strip())
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" ,.")
    lower = cleaned.lower()
    if "google" in lower or lower == "alphabet":
        return "Google"
    if lower.startswith("amazon"):
        return "Amazon"
    if lower in {"meta", "facebook"} or "facebook" in lower:
        return "Meta"
    return cleaned or (name or "").strip()


def _aliases(company: str) -> list[str]:
    brand = _brand_name(company)
    aliases = {brand.lower(), (company or "").strip().lower()}
    extra = {
        "google": ["alphabet", "youtube", "google llc"],
        "alphabet": ["google"],
        "meta": ["facebook", "instagram"],
        "facebook": ["meta"],
        "amazon": ["aws", "amazon.com", "amazon web services"],
        # SpaceX and xAI merged; profiles use any of these names.
        "spacexai": ["xai", "x.ai", "spacex", "spacex super intelligence", "spacex ai"],
        "xai": ["x.ai", "spacexai", "spacex super intelligence"],
        "google deepmind": ["deepmind", "google"],
        "deepmind": ["google deepmind", "google"],
        "character": ["character.ai", "character ai"],
        "character.ai": ["character", "character ai"],
    }
    aliases.update(extra.get(brand.lower(), []))
    # People write "@ Micron", "@ Noso", "@BFL", not the registered name.
    base = brand.lower()
    stripped = base
    while True:
        shorter = _GENERIC_SUFFIX_RE.sub("", stripped).strip()
        if shorter == stripped:
            break
        stripped = shorter
    if stripped and stripped != base and len(stripped) >= 4 and stripped not in _COMMON_WORDS:
        aliases.add(stripped)
    words = re.findall(r"[a-z0-9]+", base)
    if len(words) >= 3:
        acronym = "".join(word[0] for word in words)
        if len(acronym) >= 3:
            aliases.add(acronym)
    return [a for a in aliases if a]


_GENERIC_SUFFIX_RE = re.compile(
    r"\s+(?:technology|technologies|networks|labs?|systems|group|holdings|corporation|corp|inc|llc|"
    r"ltd|software|solutions)\.?$",
    re.I,
)
_COMMON_WORDS = frozenset(
    {"scale", "black", "general", "applied", "open", "common", "first", "capital", "united",
     "national", "global", "digital", "data", "cloud", "health", "american"}
)


def _norm_employer(name: str) -> str:
    return _brand_name(name).lower()


def _matches_company(candidate: str, aliases: Iterable[str]) -> bool:
    cand = _norm_employer(candidate)
    if not cand:
        return False
    for alias in aliases:
        if alias in cand or cand in alias:
            return True
    return False


def classify_employment_text(
    *,
    company: str,
    title: str | None,
    snippets: list[str],
) -> tuple[str, str]:
    """Heuristic classifier. Returns (status, reason)."""
    aliases = _aliases(company)
    title_l = (title or "").lower()
    blob = " ".join([title or "", *snippets])
    blob_l = blob.lower()

    if _FORMER_TITLE_RE.search(title_l) and any(a in title_l for a in aliases):
        return STATUS_DEPARTED, "title marks them as former at this company"

    for alias in aliases:
        if re.search(rf"\b(former|formerly|ex[- ]|previously)\s+(?:\w+\s+){{0,4}}{re.escape(alias)}\b", blob_l):
            return STATUS_DEPARTED, f"public text lists them as former {alias}"
        if re.search(rf"\bleft\s+{re.escape(alias)}\b", blob_l):
            return STATUS_DEPARTED, f"public text says they left {alias}"

    now = _NOW_AT_RE.search(blob)
    if now:
        other = now.group(1).strip(" .,;:|/")
        if _matches_company(other, aliases):
            return STATUS_CURRENT, f"public text says currently at {other}"
        if len(other) >= 3:
            return STATUS_DEPARTED, f"public text says they now work at {other}"

    at_hit = _TITLE_AT_RE.search(blob)
    if at_hit:
        other = at_hit.group(1).strip(" .,;:|/")
        if other.lower() not in {"linkedin", "the", "a", "carnegie", "cmu"}:
            if _matches_company(other, aliases):
                return STATUS_CURRENT, f"current title still at {other}"
            if len(other) >= 3:
                return STATUS_DEPARTED, f"current title is at {other}"

    if any(a in blob_l for a in aliases):
        return STATUS_UNKNOWN, "company mentioned; current role not confirmed"
    return STATUS_UNKNOWN, "no corroborating current-employer signal"


def _needs_web_check(contact: DiscoveredContact) -> bool:
    meta = contact.metadata_json or {}
    if contact.is_cmu_alumni or meta.get("is_cmu_alumni") or contact.tier.name == "CMU_ALUMNI":
        return True
    title = contact.title or ""
    return bool(_FORMER_TITLE_RE.search(title))


def verify_contacts_still_employed(
    contacts: list[DiscoveredContact],
    *,
    company_name: str,
    max_web_checks: int = 8,
    on_progress: Callable[[str], None] | None = None,
    search_fn: SearchFn | None = None,
) -> tuple[list[DiscoveredContact], list[str]]:
    """Annotate employment_status. Departed contacts stay in the list but are flagged."""
    warnings: list[str] = []
    if not contacts or not (company_name or "").strip():
        return contacts, warnings

    search = search_fn
    if search is None:
        from openrole.tools.web_search import is_configured, search_web

        search = search_web if is_configured() else None

    web_left = max_web_checks if search else 0
    dropped_names: list[str] = []

    # Pass 1: offline classification; pick (in order) who needs a web check.
    results: list[tuple[str, str]] = []
    to_check: list[int] = []
    for idx, contact in enumerate(contacts):
        meta = contact.metadata_json or {}
        evidence = str(meta.get("search_evidence") or "")
        status, reason = classify_employment_text(
            company=company_name,
            title=contact.title,
            snippets=[evidence] if evidence else [],
        )
        web_only = bool(meta.get("tavily_search")) and not (
            meta.get("careershift_search") or meta.get("apollo_search")
        )
        if web_only and status != STATUS_DEPARTED:
            verdict, why = affiliation_from_evidence(
                company_name, " | ".join(p for p in (contact.title, evidence) if p)
            )
            meta["affiliation"] = verdict
            if verdict == "yes":
                status, reason = STATUS_CURRENT, why
            elif verdict == "no":
                status, reason = STATUS_DEPARTED, why
            elif status != STATUS_CURRENT:
                status, reason = STATUS_UNKNOWN, why  # unverified unless the web check confirms
        results.append((status, reason))
        if status == STATUS_UNKNOWN and web_left > 0 and _needs_web_check(contact):
            web_left -= 1
            to_check.append(idx)

    # Pass 2: the web checks are independent; run them concurrently
    # (previously up to 16 sequential searches on the validation critical path).
    if to_check and search is not None:
        from openrole.util.parallel import parallel_map

        if on_progress:
            on_progress(
                f"Checking whether {len(to_check)} contact(s) still work at {company_name}…"
            )
        snippet_lists = parallel_map(
            lambda idx: _search_snippets(contacts[idx], company_name, search),
            to_check,
            max_workers=8,
            on_error=lambda _idx, _exc: [],
            thread_name_prefix="employment-check",
        )
        for idx, snippets in zip(to_check, snippet_lists):
            results[idx] = classify_employment_text(
                company=company_name,
                title=contacts[idx].title,
                snippets=snippets,
            )

    for contact, (status, reason) in zip(contacts, results):
        meta = contact.metadata_json or {}
        if status == STATUS_UNKNOWN and meta.get("affiliation") == "unclear":
            status = STATUS_UNVERIFIED
        contact.metadata_json["employment_status"] = status
        contact.metadata_json["employment_reason"] = reason
        if status in EXCLUDED_EMPLOYMENT:
            dropped_names.append(contact.full_name)

    if dropped_names:
        sample = ", ".join(dropped_names[:4])
        extra = f" (+{len(dropped_names) - 4} more)" if len(dropped_names) > 4 else ""
        warnings.append(
            f"Dropped {len(dropped_names)} contact(s) not confirmed at {company_name}: {sample}{extra}"
        )
    return contacts, warnings


def _search_snippets(
    contact: DiscoveredContact,
    company_name: str,
    search: SearchFn,
) -> list[str]:
    queries = [f'"{contact.full_name}" "{company_name}" LinkedIn']
    if contact.linkedin_url:
        queries.append(contact.linkedin_url)
    out: list[str] = []
    for query in queries:
        try:
            rows = search(query, max_results=5, search_depth="basic") or []
        except TypeError:
            rows = search(query) or []
        except Exception:
            rows = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            for key in ("title", "content"):
                val = row.get(key)
                if val:
                    out.append(str(val))
    return out[:12]


# "- Software Engineer at Stripe (Oct 2025 to present)": the jobs LinkedIn lists as current.
_PRESENT_RE = re.compile(
    r"\bat\s+([^()\n|]{2,60}?)\s*\((?:[A-Za-z]{3,9}\.?\s+)?\d{4}\s+to\s+present\)", re.I
)


def current_employers(text: str | None) -> list[str]:
    return [m.group(1).strip(" .,;:") for m in _PRESENT_RE.finditer(text or "")]


def _row_is_person(row: dict[str, Any], name: str, linkedin_url: str | None) -> bool:
    url = str(row.get("url") or "").rstrip("/").lower()
    if linkedin_url and url:
        mine = linkedin_url.rstrip("/").split("/in/")[-1].lower()
        if url.split("/in/")[-1] == mine:
            return True
    parts = [p for p in re.split(r"\s+", (name or "").lower()) if len(p) > 1]
    head = str(row.get("title") or "").lower()
    return len(parts) >= 2 and parts[0] in head and parts[-1] in head


def employment_from_rows(company: str, rows: list[dict[str, Any]], *, name: str,
                         linkedin_url: str | None = None) -> tuple[str, str, str]:
    """(status, reason, evidence) from web results about this person."""
    for row in rows:
        if not isinstance(row, dict) or not _row_is_person(row, name, linkedin_url):
            continue
        text = f"{row.get('title') or ''} | {row.get('content') or ''}"
        present = current_employers(text)
        aliases = _aliases(company)
        if present:
            if any(_matches_company(org, aliases) for org in present):
                return STATUS_CURRENT, f"LinkedIn lists a current job at {company}", text[:400]
            return STATUS_DEPARTED, f"LinkedIn lists the current job at {present[0]}", text[:400]
        verdict, why = affiliation_from_evidence(company, text)
        if verdict == "yes":
            return STATUS_CURRENT, why, text[:400]
        if verdict == "no":
            return STATUS_DEPARTED, why, text[:400]
    return STATUS_UNKNOWN, "no LinkedIn result for this person", ""


def recheck_saved_contacts(contact_ids: list[str], *, search: SearchFn | None = None) -> dict[str, Any]:
    """Look up saved contacts on the web and record whether they still work there.

    Departed contacts drop off the Send page (``EXCLUDED_EMPLOYMENT``); nothing
    is deleted.
    """
    from datetime import datetime, timezone

    from openrole.db.models import Contact
    from openrole.db.session import session_scope
    from openrole.util.parallel import parallel_map

    if search is None:
        from openrole.tools.web_search import is_configured, search_web

        if not is_configured():
            return {"error": "TAVILY_API_KEY not set", "checked": 0}

        def search(query: str, **kwargs: Any) -> list[dict[str, Any]]:
            return search_web(query, include_answer=False, raise_on_failure=True, **kwargs)

    with session_scope() as session:
        people = [
            (c.id, c.full_name, c.linkedin_url, c.company.name if c.company else "")
            for c in session.query(Contact).filter(Contact.id.in_(contact_ids)).all()
        ]

    def check(person: tuple[str, str, str | None, str]) -> tuple[str, str, str]:
        _cid, name, url, company = person
        if not company or not name:
            return STATUS_UNKNOWN, "missing name or company", ""
        rows = search(f'"{name}" "{_brand_name(company)}" site:linkedin.com/in', max_results=5,
                      search_depth="basic") or []
        return employment_from_rows(company, rows, name=name, linkedin_url=url)

    results = parallel_map(check, people, max_workers=6,
                           on_error=lambda _p, exc: (STATUS_UNKNOWN, f"lookup failed: {type(exc).__name__}", ""),
                           thread_name_prefix="employment-recheck")
    counts: dict[str, int] = {}
    departed: list[dict[str, str]] = []
    now = datetime.now(timezone.utc).isoformat()
    with session_scope() as session:
        for (cid, name, _url, company), (status, reason, evidence) in zip(people, results):
            contact = session.get(Contact, cid)
            if contact is None:
                continue
            meta = dict(contact.metadata_json or {})
            if not reason.startswith("lookup failed:"):
                meta["employment_checked_at"] = now
            if status != STATUS_UNKNOWN:
                meta["employment_status"] = status
                meta["employment_reason"] = reason
                if evidence and not meta.get("search_evidence"):
                    meta["search_evidence"] = evidence
            contact.metadata_json = meta
            counts[status] = counts.get(status, 0) + 1
            if status == STATUS_DEPARTED:
                departed.append({"name": name, "company": company, "reason": reason})
        session.commit()
    return {"checked": len(people), "counts": counts, "departed": departed}
