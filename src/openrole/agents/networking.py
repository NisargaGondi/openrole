"""Select one current, reachable person for a first introduction."""
from __future__ import annotations

import re
from urllib.parse import urlsplit

from sqlalchemy import select

from openrole.agents.draft_budget import warmth
from openrole.db.models import Contact, Outreach, OutreachStatus
from openrole.db.repository import email_matches_company_domain
from openrole.scrapers.email_utils import clean_email
from openrole.tools.mail_domain import has_mx


def linkedin_key(url):
    try:
        profile = urlsplit((url or "").strip())
        if (profile.scheme in {"http", "https"} and
                re.fullmatch(r"(?:[a-z]+\.)?linkedin\.com", profile.hostname or "") and
                re.fullmatch(r"/in/[^/]+/?", profile.path, re.I)):
            return profile.path.lower().rstrip("/")
    except ValueError:
        pass
    return None


def identities(contact):
    keys = {("id", contact.id)}
    if profile := linkedin_key(contact.linkedin_url):
        keys.add(("profile", profile))
    if email := clean_email(contact.email):
        keys.add(("email", email))
    if contact.company_id and contact.full_name:
        keys.add((contact.company_id, " ".join(contact.full_name.casefold().split())))
    return keys


def contacted_before(session):
    jobs, people = set(), set()
    for job_id, person in session.execute(
        select(Outreach.job_id, Contact).outerjoin(Contact, Contact.id == Outreach.contact_id)
        .where(Outreach.status.in_([OutreachStatus.SENT, OutreachStatus.REPLIED, OutreachStatus.NO_RESPONSE]))
    ):
        jobs.add(job_id)
        if person:
            people.update(identities(person))
    return jobs, people


def email_usable(contact, company):
    from openrole.scrapers.careershift_client import _work_address

    meta = contact.metadata_json or {}
    email = _work_address(contact.email)
    if (not email or meta.get("email_bounced") or meta.get("email_actionable") is False
            or ((meta.get("email_ai_generated") or meta.get("email_ai_guess") == email)
                and clean_email(meta.get("careershift_email")) != email)):
        return False
    if company and company.domain and not email_matches_company_domain(email, company.domain, company.name):
        return False
    return has_mx(email.split("@")[1]) is not False


def evidence(contact):
    meta = contact.metadata_json or {}
    if meta.get("employment_status") != "current":
        return None
    return next((str(meta[key]).strip()[:240] for key in ("search_evidence", "employment_reason")
                 if meta.get(key) and str(meta[key]).strip()), None)


def priority(role, title, label, rank):
    role, title, label = (str(v or "").lower() for v in (role, title, label))
    if "university recruiter" in label and re.search(r"grad|entry.level|intern|campus|college", role):
        return 0, "Recruits for early-career roles"
    if "recruiter" in label and rank == 0:
        return 1, "Recruits for this type of role"
    if ("forward deployed" in role and re.search(r"\bfde\b|forward deployed", title)
            and re.search(r"head|manager|lead|director", title)):
        return 1, "Leads the forward deployed engineering team"
    if "cmu" in label:
        return 2, "You both attended CMU"
    if "recruiter" in label:
        return 3, "Works in recruiting at this company"
    return 4 + rank, {
        2: "Hiring manager at this company", 3: "Company leadership",
        4: "Engineer at this company",
    }.get(rank, "Current employee")


def recommend(job, contacts, contacted):
    options = []
    for c in contacts:
        if identities(c) & contacted or not evidence(c):
            continue
        rank, label = warmth(c.metadata_json, c.title)
        if rank >= 5:
            continue
        channel = "email" if email_usable(c, job.company) else "linkedin" if linkedin_key(c.linkedin_url) else None
        if not channel:
            continue
        score, reason = priority(job.title, c.title, label, rank)
        options.append(((score, channel != "email", c.full_name or "", c.id),
                        dict(contact_id=c.id, name=c.full_name, channel=channel, reason=reason)))
    return min(options, key=lambda option: option[0])[1] if options else None
