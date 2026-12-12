"""Warm contacts: recruiters and Carnegie Mellon alumni at a target company.

Why this exists (measured on Nisarga's outreach, Dec 2026): of 294 messages
sent, the two replies came from a recruiter for the role and an executive;
team-engineer outreach had no recorded reply. People discovery searched
for engineers, managers and executives, and picked a recruiter only when fewer
than three managers turned up, so 10 of 962 contacts were recruiters and 25
were flagged as CMU alumni.

This pass runs three web searches per company (university recruiter,
technical recruiter, CMU alumni). It keeps only people whose public LinkedIn
text names the company as their current employer, skips people already
saved, and adds the rest to the role with a top priority so research and
drafting reach them first. It never contacts anyone; drafts still wait on the
Send page for him to review and send.
"""

from __future__ import annotations

import re
import uuid
from collections import Counter
from datetime import datetime, timezone
from typing import Any, Callable

from openrole.agents.employment_verify import (
    _aliases,
    _matches_company,
    affiliation_from_evidence,
    current_employers,
)
from openrole.agents.outreach_prompts import infer_tier_from_title
from openrole.schemas.contact import ContactTier

SearchFn = Callable[..., list[dict[str, Any]]]

WARM_QUERIES: tuple[tuple[str, str], ...] = (
    ("university_recruiter", '"{company}" university recruiter site:linkedin.com/in'),
    ("technical_recruiter", '"{company}" technical recruiter site:linkedin.com/in'),
    ("alumni", '"{company}" "{school}" site:linkedin.com/in'),
)
MAX_RECRUITERS = 3
MAX_ALUMNI = 3
WARM_PRIORITY_RANK = 0  # existing contacts use 1..10; research/drafting take the lowest first

_RECRUITER_RE = re.compile(
    r"\b(recruit\w*|talent acquisition|talent partner|sourc(?:er|ing)|university relations|"
    r"campus (?:programs?|relations|hiring)|early (?:career|talent)|emerging talent|university programs?)\b",
    re.I,
)
_EARLY_RE = re.compile(
    r"\b(universit(?:y|ies)|campus|early[- ](?:career|talent|in[- ]career)|emerging talent|"
    r"new grads?|graduates?|college|students?|interns?(?:hips?)?)\b",
    re.I,
)
_TECH_RE = re.compile(
    r"\b(technical|tech|engineering|software|machine learning|ai|ml|research|r&d|product|security)\b", re.I
)
_COORDINATOR_RE = re.compile(r"\b(coordinator|scheduler|operations|ops|enablement|systems?)\b", re.I)
_NOT_PERSON_RE = re.compile(
    r"\b(former|formerly|ex-|previously|retired|intern|internship|student|phd candidate|"
    r"teaching assistant|graduate research assistant|undergraduate)\b",
    re.I,
)
# "IS + CS @ CMU | Figma, Amazon", "Figma Campus Leader": students listing
# internships or ambassador programs, not employees.
_STUDENT_HEADLINE_RE = re.compile(
    r"(?:@|\bat\b)\s*(?:CMU|Carnegie Mellon)\b|\bcampus (?:leader|ambassador|rep\w*)\b|"
    r"\bstudent\b|\b(?:class of|graduating) 20\d\d\b|'(?:2[5-9])\b",
    re.I,
)
_SCHOOL_RE = re.compile(r"\bcarnegie[\s-]+mellon\b", re.I)
_SCHOOL_ABBR_RE = re.compile(r"\bCMU\b")
_NON_US_RE = re.compile(
    r"\b(emea|apac|apj|latam|india|bangalore|bengaluru|hyderabad|pune|gurgaon|noida|chennai|europe|"
    r"uk|united kingdom|london|ireland|dublin|germany|berlin|munich|france|paris|netherlands|amsterdam|"
    r"spain|madrid|poland|warsaw|japan|tokyo|china|beijing|shanghai|hong kong|taiwan|singapore|"
    r"australia|sydney|melbourne|canada|toronto|vancouver|montreal|israel|tel aviv|brazil|mexico|"
    r"korea|seoul|philippines|manila|vietnam|indonesia|telangana|karnataka|maharashtra|tamil nadu|"
    r"andhra pradesh|uttar pradesh|delhi|gujarat|kerala|ontario|british columbia|quebec)\b",
    re.I,
)
# Staffing-agency recruiters ("Sr Bench Sales Recruiter at OBERON IT") place
# contractors; they are not the company's own recruiters, and a shared name
# (Oberon IT vs Oberon) made them look like it.
_AGENCY_RE = re.compile(
    r"\b(bench sales|staffing|us it recruiter|it recruiter|information technology recruiter|c2c|w2|placement|consultancy|bench recruiter)\b", re.I
)
_LOCATION_RE = re.compile(r"Location:\s*([^\n|#]{2,80})")


_CREDENTIAL_RE = re.compile(
    r"^(?:mba|phr|sphr|shrm-(?:cp|scp)|capm|pmp|ph\.?d\.?|m\.?s\.?c?|b\.?s\.?|cpa|cphr|jr\.?|sr\.?|ii|iii|iv)$",
    re.I,
)


def clean_person_name(name: str | None) -> str:
    """'Blake Moreno, CAPM' -> 'Blake Moreno'; 'Priya Raman MBA, PHR' -> 'Priya Raman'."""
    name = re.sub(r"\s+", " ", (name or "").split(",")[0]).strip()
    words = name.split(" ")
    while len(words) > 2 and _CREDENTIAL_RE.match(words[-1]):
        words.pop()
    return " ".join(words)


def build_warm_queries(company: str, *, school: str = "Carnegie Mellon") -> list[dict[str, str]]:
    return [
        {"query_type": kind, "query": template.format(company=company, school=school)}
        for kind, template in WARM_QUERIES
    ]


_SCHOOL_CONTEXT_RE = re.compile(
    r"(?:education|alum\w*|studied|graduat\w*|degree|master|bachelor|\bm\.?s\.?\b|\bb\.?s\.?\b|"
    r"ph\.?d|\bmba\b|class of|research\w*|[|·@:\-–—(]|\bat)\s*(?:the\s+)?$",
    re.I,
)


def has_school(text: str | None) -> bool:
    """A Carnegie Mellon tie in LinkedIn text: education, a headline segment, or "at CMU".

    A bare mention ("recruiting from schools such as Carnegie Mellon") does not
    count; the alumni draft opens with the CMU connection, so it has to be real.
    """
    text = text or ""
    for match in list(_SCHOOL_RE.finditer(text)) + list(_SCHOOL_ABBR_RE.finditer(text)):
        before = text[max(0, match.start() - 60):match.start()]
        if _SCHOOL_CONTEXT_RE.search(before) or re.search(
            r"(?:education|alum\w*|degree|graduat\w*|m\.?s\.?|ph\.?d|master|bachelor)", before, re.I
        ):
            return True
    return False


def works_at_in_headline(company: str, title: str | None) -> bool:
    """The headline says "<role> @ Company" / "at Company", or starts with the company."""
    from openrole.agents.employment_verify import _aliases

    low = (title or "").lower()
    first = re.split(r"\s[|·–—]\s|\s-\s", low, maxsplit=1)[0].strip()
    for alias in _aliases(company):
        if not alias:
            continue
        if re.search(r"(?:@|\bat\b)\s*" + re.escape(alias) + r"\b", low) or first == alias:
            return True
    return False


def recruiter_kind(title: str | None) -> str | None:
    """'early_career' | 'technical' | 'general' for recruiter titles, else None."""
    title = title or ""
    if not _RECRUITER_RE.search(title):
        return None
    if _EARLY_RE.search(title):
        return "early_career"
    if _TECH_RE.search(title):
        return "technical"
    return "general"


def _outside_target_region(text: str, job_locations: str) -> bool:
    """A recruiter for EMEA/India/... when the role is not there."""
    hit = _NON_US_RE.search(text or "")
    if not hit:
        return False
    return hit.group(1).lower() not in (job_locations or "").lower()


def select_warm_people(
    profiles: list[dict[str, Any]],
    *,
    company: str,
    job_locations: str = "",
    department_terms: list[str] | None = None,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Filter and rank parsed LinkedIn search results. Pure; no I/O.

    Each profile needs ``full_name``, ``title``, ``linkedin_url``, ``snippet``
    and ``query_type`` (from :func:`build_warm_queries`).
    """
    skipped: Counter[str] = Counter()
    recruiters: list[tuple[int, dict[str, Any]]] = []
    alumni: list[tuple[int, dict[str, Any]]] = []
    seen: set[str] = set()
    dept = [t.lower() for t in (department_terms or []) if t and len(t) > 2]

    for prof in profiles:
        url = str(prof.get("linkedin_url") or "").rstrip("/").lower()
        name = str(prof.get("full_name") or "").strip()
        if not url or not name or url in seen:
            continue
        seen.add(url)
        title = str(prof.get("title") or "").strip()
        snippet = str(prof.get("snippet") or "")
        text = f"{title} | {snippet}"

        if _NOT_PERSON_RE.search(title):
            skipped["former_or_student"] += 1
            continue
        verdict, why = affiliation_from_evidence(company, text)
        present = current_employers(snippet)
        if present and not any(_matches_company(org, _aliases(company)) for org in present):
            # A past job matched; LinkedIn lists the current one elsewhere.
            verdict = "no"
        if verdict != "yes":
            skipped["not_at_company"] += 1
            continue
        if _STUDENT_HEADLINE_RE.search(title) and not works_at_in_headline(company, title):
            skipped["former_or_student"] += 1
            continue

        kind = recruiter_kind(title)
        alum = has_school(text)
        person = {
            "full_name": clean_person_name(name) or name,
            "title": title or None,
            "linkedin_url": prof.get("linkedin_url"),
            "location": prof.get("location"),
            "snippet": snippet[:400],
            # _parse_linkedin_profiles names these tavily_query(_type).
            "query_type": prof.get("query_type") or prof.get("tavily_query_type"),
            "query": prof.get("query") or prof.get("tavily_query"),
            "affiliation_reason": why,
            "recruiter_kind": kind,
            "is_cmu_alumni": alum,
        }
        if kind and _AGENCY_RE.search(title):
            skipped["staffing_agency"] += 1
            continue
        if kind:
            listed = _LOCATION_RE.search(snippet)
            where = f"{title} {prof.get('location') or ''} {listed.group(1) if listed else ''}"
            if _outside_target_region(where, job_locations):
                skipped["other_region"] += 1
                continue
            score = {"early_career": 30, "technical": 20, "general": 10}[kind]
            if _COORDINATOR_RE.search(title):
                score -= 8
            if alum:
                score += 15
            recruiters.append((score, person))
        elif alum:
            title_l = title.lower()
            score = 0
            tier = infer_tier_from_title(title)
            if tier == ContactTier.HIRING_MANAGER:
                score += 30
            elif tier == ContactTier.EXECUTIVE:
                score += 20
            elif tier == ContactTier.TEAM_ENGINEER:
                score += 15
            if any(term in title_l for term in dept):
                score += 10
            alumni.append((score, person))
        else:
            skipped["not_recruiter_or_alum"] += 1

    recruiters.sort(key=lambda item: (-item[0], item[1]["full_name"].lower()))
    alumni.sort(key=lambda item: (-item[0], item[1]["full_name"].lower()))
    picked = [p for _, p in recruiters[:MAX_RECRUITERS]] + [p for _, p in alumni[:MAX_ALUMNI]]
    skipped["over_limit"] += max(0, len(recruiters) - MAX_RECRUITERS) + max(0, len(alumni) - MAX_ALUMNI)
    return picked, dict(skipped)


def warm_tier(person: dict[str, Any]) -> ContactTier:
    kind = person.get("recruiter_kind")
    if kind in ("early_career", "technical"):
        return ContactTier.ROLE_RECRUITER
    if kind == "general":
        return ContactTier.GENERAL_RECRUITER
    tier = infer_tier_from_title(person.get("title"))
    return tier if tier != ContactTier.OTHER else ContactTier.CMU_ALUMNI


# ------------------------------------------------------------------ email


def dominant_email_pattern(examples: list[dict[str, str]]) -> str | None:
    """The company's address pattern from verified examples, if one clearly wins."""
    patterns = [e.get("pattern") for e in examples if e.get("pattern") not in (None, "", "unknown", "other")]
    if not patterns:
        return None
    pattern, count = Counter(patterns).most_common(1)[0]
    return pattern if count / len(patterns) >= 0.6 else None


def verified_mail_pattern(examples: list[dict[str, str]]) -> tuple[str | None, str | None]:
    """(pattern, mail domain) read from the verified addresses themselves.

    The mail domain can differ from the website: Plymouth Rock's seven
    CareerShift addresses are all flast@plymouthrock.com while the company row
    says plymouthrockassurance.com, so the stored pattern was "unknown" and its
    recruiters got no email.
    """
    from openrole.db.repository import infer_email_local_pattern

    labelled: list[tuple[str, str]] = []
    for ex in examples:
        email = str(ex.get("email") or "").strip().lower()
        mail_domain = email.rsplit("@", 1)[-1] if "@" in email else ""
        pattern = ex.get("pattern")
        if pattern in (None, "", "unknown", "other") and mail_domain:
            pattern = infer_email_local_pattern(str(ex.get("full_name") or ""), email, mail_domain)
        if pattern and pattern not in ("unknown", "other") and mail_domain:
            labelled.append((pattern, mail_domain))
    pattern = dominant_email_pattern([{"pattern": p} for p, _d in labelled])
    if not pattern:
        return None, None
    domains = Counter(d for p, d in labelled if p == pattern)
    mail_domain, count = domains.most_common(1)[0]
    return pattern, (mail_domain if count / sum(domains.values()) >= 0.6 else None)


def email_from_pattern(pattern: str, full_name: str, domain: str) -> str | None:
    """None when the name cannot give a reliable address ("Kelsey M.", one word)."""
    name = re.sub(r"\([^)]*\)", " ", clean_person_name(full_name))
    parts = [re.sub(r"[^a-z]", "", p) for p in name.lower().split()]
    parts = [p for p in parts if p]
    if len(parts) < 2 or len(parts[-1]) < 2 or not domain:
        return None
    first, last = parts[0], parts[-1]
    local = {
        "first@domain": first,
        "first.last@domain": f"{first}.{last}",
        "flast@domain": f"{first[0]}{last}",
        "firstl@domain": f"{first}{last[0]}",
        "last@domain": last,
        "first_last@domain": f"{first}_{last}",
    }.get(pattern)
    return f"{local}@{domain.lower().lstrip('@')}" if local else None


def fill_missing_warm_emails(*, dry_run: bool = False) -> dict[str, Any]:
    """Give warm contacts an address once their company has a verified pattern.

    Runs on saved rows only (no search): new CareerShift examples, or the mail
    domain fix above, can make an address available after the contact was saved.
    Never overwrites an address and never reuses one another contact has.
    """
    from sqlalchemy import select

    from openrole.db.models import Contact
    from openrole.db.repository import list_careershift_email_examples
    from openrole.db.session import session_scope

    filled: list[dict[str, str]] = []
    with session_scope() as session:
        taken = {e.lower() for e in session.scalars(select(Contact.email).where(Contact.email.is_not(None))) if e}
        rows = [c for c in session.scalars(select(Contact).where(Contact.priority_reason.like("Warm path:%")))
                if not (c.email or "").strip() and (c.metadata_json or {}).get("employment_status") != "departed"]
        patterns: dict[str, tuple[str | None, str | None]] = {}
        for contact in rows:
            if contact.company_id not in patterns:
                patterns[contact.company_id] = verified_mail_pattern(
                    list_careershift_email_examples(session, company_id=contact.company_id, limit=40))
            pattern, mail_domain = patterns[contact.company_id]
            email = email_from_pattern(pattern, contact.full_name or "", mail_domain) if pattern and mail_domain else None
            if not email or email in taken:
                continue
            taken.add(email)
            filled.append({"name": contact.full_name or "", "company": contact.company.name if contact.company else "",
                           "pattern": pattern or ""})
            if dry_run:
                continue
            meta = dict(contact.metadata_json or {})
            meta.update(email_ai_generated=True, email_guess_pattern=pattern, email_guess_source="company_pattern",
                        email_mail_domain=mail_domain, email_actionable=True, needs_email=False,
                        email_filled_at=datetime.now(timezone.utc).isoformat())
            contact.email = email
            contact.metadata_json = meta
        if not dry_run:
            session.commit()
    return {"filled": len(filled), "people": filled[:20], "dry_run": dry_run}


# ------------------------------------------------------------------ run


def _slug(url: str | None) -> str:
    return (url or "").rstrip("/").split("/in/")[-1].split("?")[0].lower()


def _search_all(specs: list[dict[str, str]], search: SearchFn) -> list[dict[str, Any]]:
    from openrole.agents.tavily_people_discovery import _parse_linkedin_profiles
    from openrole.util.parallel import parallel_map

    def run(spec: dict[str, str]) -> list[dict[str, Any]]:
        rows = search(spec["query"], max_results=8, search_depth="basic") or []
        return _parse_linkedin_profiles(rows, query_type=spec["query_type"], query=spec["query"])

    batches = parallel_map(run, specs, max_workers=3, on_error=lambda _s, e: e, thread_name_prefix="warm")
    for batch in batches:
        if isinstance(batch, Exception):
            raise batch
    return [profile for batch in batches for profile in batch]


def add_warm_contacts(
    job_id: str,
    *,
    search: SearchFn | None = None,
    dry_run: bool = False,
    also_job_ids: list[str] | None = None,
    seen_slugs: set[str] | None = None,
) -> dict[str, Any]:
    """Find recruiters and CMU alumni for this role's company and save new ones.

    Returns ``{"added": [...], "linked": [...], "skipped": {...}}``. ``added``
    are new contacts (research and drafting still needed); ``linked`` are people
    already saved for this company that are now tied to this role or newly
    marked as alumni. ``dry_run`` searches and reports without writing.
    ``also_job_ids``: other roles at the same company to link new contacts to,
    so one message can mention them.
    """
    from openrole.agents.tavily_people_discovery import normalize_company_search_name
    from openrole.config import get_settings
    from openrole.db.models import Contact, Job
    from openrole.db.repository import _find_existing_contact, job_for_payload_update, list_careershift_email_examples
    from openrole.db.session import session_scope
    from openrole.schemas.contact import DiscoveredContact
    from openrole.util.contact_jobs import contact_linked_to_job, link_contact_to_job_metadata

    if search is None:
        from openrole.tools.web_search import is_configured, search_web

        if not is_configured():
            return {"job_id": job_id, "added": [], "linked": [], "skipped": {}, "error": "TAVILY_API_KEY not set"}

        def search(query: str, **kwargs: Any) -> list[dict[str, Any]]:
            return search_web(query, include_answer=False, raise_on_failure=True, **kwargs)

    settings = get_settings()
    with session_scope() as session:
        job = session.get(Job, job_id)
        if job is None or job.company is None:
            return {"job_id": job_id, "added": [], "linked": [], "skipped": {}, "error": "Job or company not found"}
        company_id = job.company_id
        company_name = job.company.name
        domain = (job.company.domain or "").lower().removeprefix("www.")
        locations = " ".join(str(x) for x in (job.locations or [])) if isinstance(job.locations, list) else str(job.locations or "")
        dept_terms = [w for w in re.split(r"[\s,/&()-]+", f"{job.department or ''} {job.title or ''}") if len(w) > 3]
        examples = list_careershift_email_examples(session, company_id=company_id) if domain else []
        # Warm contacts found by an earlier run stay with the role: a later full
        # people search marks everyone it did not return as stale.
        for contact in session.query(Contact).filter(Contact.company_id == company_id).all():
            if dry_run:
                break
            meta = dict(contact.metadata_json or {})
            if meta.get("warm_search") and contact_linked_to_job(meta, job_id) and meta.get("stale_for_job"):
                meta["stale_for_job"] = False
                contact.metadata_json = meta

    search_name = normalize_company_search_name(company_name)
    specs = build_warm_queries(search_name, school=settings.cmu_school_name or "Carnegie Mellon")
    try:
        profiles = _search_all(specs, search)
    except Exception as exc:
        return {"job_id": job_id, "added": [], "linked": [], "skipped": {},
                "error": f"Warm contact search failed ({type(exc).__name__})"}
    picked, skipped = select_warm_people(
        profiles, company=company_name, job_locations=locations, department_terms=dept_terms
    )
    pattern, mail_domain = verified_mail_pattern(examples)
    if pattern and not mail_domain:
        pattern = None  # addresses split across domains: don't guess which one
    with session_scope() as session:
        elsewhere = {
            _slug(url)
            for cid, url in session.query(Contact.company_id, Contact.linkedin_url).all()
            if url and cid != company_id
        }

    added: list[dict[str, Any]] = []
    linked: list[dict[str, Any]] = []
    run_id = f"warm-{uuid.uuid4().hex[:12]}"
    now = datetime.now(timezone.utc).isoformat()
    with session_scope() as session:
        for person in picked:
            if _slug(person["linkedin_url"]) in elsewhere | set(seen_slugs or ()):
                # Saved under another company row (Amazon vs Amazon Science) or
                # already added in this batch: one person, one message.
                skipped["saved_under_other_company"] = skipped.get("saved_under_other_company", 0) + 1
                continue
            if seen_slugs is not None:
                seen_slugs.add(_slug(person["linkedin_url"]))
            existing = _find_existing_contact(
                session, company_id=company_id, apollo_id=None, careershift_id=None,
                linkedin_url=person["linkedin_url"], email=None, full_name=person["full_name"],
            )
            if existing is not None and dry_run:
                skipped["already_saved"] = skipped.get("already_saved", 0) + 1
                continue
            if existing is not None:
                meta = dict(existing.metadata_json or {})
                primary_id = meta.get("source_job_id") or job_id
                changed = False
                if person["is_cmu_alumni"] and not meta.get("is_cmu_alumni"):
                    meta["is_cmu_alumni"] = True
                    meta["alumni_evidence"] = person["snippet"][:200]
                    changed = True
                for related_id in [job_id, *(also_job_ids or [])]:
                    if not contact_linked_to_job(meta, related_id):
                        meta = link_contact_to_job_metadata(meta, related_id)
                        changed = True
                if not meta.get("warm_search"):
                    meta["warm_search"] = person["query_type"]
                    meta.setdefault("tavily_query_type", person["query_type"])
                    changed = True
                if meta.get("source_job_id") != primary_id:
                    meta["source_job_id"] = primary_id
                    changed = True
                if changed:
                    existing.metadata_json = meta
                    linked.append({"id": existing.id, "full_name": existing.full_name, "title": existing.title})
                else:
                    skipped["already_saved"] = skipped.get("already_saved", 0) + 1
                continue

            email = email_from_pattern(pattern, person["full_name"], mail_domain or domain) if pattern else None
            tier = warm_tier(person)
            reason = (
                f"{'University' if person['recruiter_kind'] == 'early_career' else 'Technical' if person['recruiter_kind'] == 'technical' else ''} recruiter".strip()
                if person["recruiter_kind"]
                else "Carnegie Mellon alum"
            )
            if person["recruiter_kind"] and person["is_cmu_alumni"]:
                reason += ", Carnegie Mellon alum"
            item = DiscoveredContact(
                full_name=person["full_name"],
                title=person["title"],
                email=email,
                linkedin_url=person["linkedin_url"],
                location=person["location"],
                tier=tier,
                priority_rank=WARM_PRIORITY_RANK,
                priority_reason=f"Warm path: {reason}",
                relevance_score=80,
                is_cmu_alumni=bool(person["is_cmu_alumni"]),
                metadata_json={
                    "tavily_search": True,
                    "warm_search": person["query_type"],
                    "recruiter_kind": person["recruiter_kind"],
                    "tavily_query": person["query"],
                    "tavily_query_type": person["query_type"],
                    "search_evidence": person["snippet"],
                    "affiliation": "yes",
                    "employment_status": "current",
                    "employment_reason": person["affiliation_reason"],
                    "company_domain": domain or None,
                    "email_ai_generated": bool(email),
                    "email_guess_pattern": pattern if email else None,
                    "email_guess_source": "company_pattern" if email else None,
                    "email_actionable": bool(email),
                    "needs_email": not email,
                },
            )
            if dry_run:
                added.append({"id": None, "full_name": person["full_name"], "title": person["title"],
                              "tier": tier.name, "email": email, "why": reason})
                continue
            payload = item.to_db_dict(company_id=company_id, source_job_id=job_id)
            meta = payload["metadata_json"]
            for other in also_job_ids or []:
                meta = link_contact_to_job_metadata(meta, other)
            meta = link_contact_to_job_metadata(meta, job_id, discovery_run_id=run_id)
            meta.update(discovery_run_id=run_id, latest_discovery_run_id=run_id, discovered_at=now, stale_for_job=False)
            payload["metadata_json"] = meta
            contact = Contact(**payload)
            session.add(contact)
            session.flush()
            added.append({
                "id": contact.id, "full_name": contact.full_name, "title": contact.title,
                "tier": tier.name, "email": email, "why": reason,
            })
        if dry_run:
            session.rollback()
        else:
            # Remember the search on each role so the daily routine does not repeat it.
            for jid in sorted({job_id, *(also_job_ids or [])}):
                row = job_for_payload_update(session, jid)
                if row is not None:
                    raw = dict(row.raw_payload or {})
                    raw["warm_search"] = {"at": now, "added": len(added), "linked": len(linked)}
                    row.raw_payload = raw
            session.commit()

    return {
        "dry_run": dry_run,
        "job_id": job_id,
        "company": company_name,
        "queries": len(specs),
        "profiles": len(profiles),
        "added": added,
        "linked": linked,
        "skipped": skipped,
        "email_pattern": pattern,
    }


# ------------------------------------------------------------------ batch


_APPLIED_STATUSES = ("APPLIED", "ASSESSMENT", "INTERVIEWING")
_PREPARED_STATUSES = ("DISCOVERED", "REVIEWING")


def pursued_companies(limit: int = 40, *, unsearched_only: bool = False) -> list[tuple[str, str, list[str]]]:
    """[(company, best_job_id, other_job_ids)] for companies he is pursuing.

    Pursuing = an application in progress, or a prepared role with drafts.
    Applications come first, then best fit. ``unsearched_only`` skips
    companies where any role already had a warm search.
    """
    from openrole.api.routes.outreach_queue import _job_rank
    from openrole.db.models import Job, JobStatus, Outreach, OutreachStatus
    from openrole.db.session import session_scope

    applied = tuple(JobStatus[s] for s in _APPLIED_STATUSES)
    prepared = tuple(JobStatus[s] for s in _PREPARED_STATUSES)
    with session_scope() as session:
        drafted = {
            jid for (jid,) in session.query(Outreach.job_id).filter(Outreach.status == OutreachStatus.DRAFT).distinct()
        }
        jobs = [
            j for j in session.query(Job).filter(Job.status.in_(applied + prepared)).all()
            if j.company is not None and (j.status in applied or j.id in drafted)
        ]
        by_company: dict[str, list[Any]] = {}
        for job in jobs:
            by_company.setdefault(job.company_id, []).append(job)
        rows = []
        for group in by_company.values():
            if unsearched_only and any((j.raw_payload or {}).get("warm_search") for j in group):
                continue
            group.sort(key=lambda j: (j.status not in applied, -_job_rank(j)))
            best = group[0]
            rows.append((best.status in applied, _job_rank(best), best.company.name, best.id,
                         [j.id for j in group[1:]]))
    rows.sort(key=lambda r: (not r[0], -r[1]))
    return [(name, best, others) for _a, _r, name, best, others in rows[:limit]]


def research_and_draft(job_id: str, contact_ids: list[str]) -> int:
    """Research new contacts and write their drafts. Returns drafts saved."""
    if not contact_ids:
        return 0
    from openrole.agents.batch_outreach import draft_contacts_batch
    from openrole.agents.batch_research import research_contacts_batch

    research_contacts_batch(job_id=job_id, contact_ids=contact_ids)
    out = draft_contacts_batch(job_id=job_id, contact_ids=contact_ids)
    return len(out.get("drafts") or [])


def run_warm_batch(*, max_companies: int, unsearched_only: bool, draft: bool, dry_run: bool = False,
                   on_line: Callable[[str], None] | None = None) -> dict[str, Any]:
    """Warm search over pursued companies; optionally research and draft the new people."""
    summary: dict[str, Any] = {"companies": 0, "added": 0, "linked": 0, "drafted": 0, "errors": [], "people": []}
    seen: set[str] = set()
    for name, job_id, others in pursued_companies(max_companies, unsearched_only=unsearched_only):
        result = add_warm_contacts(job_id, dry_run=dry_run, also_job_ids=others, seen_slugs=seen)
        summary["companies"] += 1
        if result.get("error"):
            summary["errors"].append(f"{name}: {result['error']}")
            continue
        summary["added"] += len(result["added"])
        summary["linked"] += len(result["linked"])
        for a in result["added"]:
            summary["people"].append({"company": result["company"], "name": a["full_name"], "why": a["why"]})
        if on_line:
            people = "; ".join(f"{a['full_name']} ({a['why']}{', email' if a.get('email') else ''})"
                               for a in result["added"])
            on_line(f"{result['company']}: +{len(result['added'])} {people}"
                    + (f" | linked {len(result['linked'])}" if result["linked"] else ""))
        new_ids = [a["id"] for a in result["added"] if a.get("id")]
        if draft and new_ids and not dry_run:
            from openrole.agents.draft_budget import room_for

            new_ids = room_for(job_id, new_ids)
        if draft and new_ids and not dry_run:
            try:
                summary["drafted"] += research_and_draft(job_id, new_ids)
            except Exception as exc:  # noqa: BLE001 - keep going with the next company
                summary["errors"].append(f"{result['company']}: drafting failed: {type(exc).__name__}: {str(exc)[:160]}")
    return summary

