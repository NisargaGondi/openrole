"""Warm contacts: recruiters and CMU alumni, filtered to people who work there now."""

from __future__ import annotations

from openrole.agents.contact_quota import select_contacts_by_quota
from openrole.agents.email_writer import application_context
from openrole.agents.warm_contacts import (
    add_warm_contacts,
    clean_person_name,
    current_employers,
    dominant_email_pattern,
    email_from_pattern,
    has_school,
    recruiter_kind,
    select_warm_people,
    works_at_in_headline,
)
from openrole.api.routes.outreach_queue import outreach_queue, top_picks, warmth
from openrole.db.models import Company, Contact, Job, JobStatus, Outreach, OutreachChannel, OutreachStatus
from openrole.db.session import init_db, session_scope
from openrole.schemas.contact import ContactTier, DiscoveredContact


def _profile(name, title, snippet="", query_type="university_recruiter", slug=None):
    return {
        "full_name": name, "title": title, "snippet": snippet, "query_type": query_type, "query": "q",
        "linkedin_url": f"https://www.linkedin.com/in/{slug or name.lower().replace(' ', '-')}",
    }


def test_recruiter_kind():
    assert recruiter_kind("University Recruiter") == "early_career"
    assert recruiter_kind("Talent Acquisition Specialist - Campus Recruitment at Qualcomm") == "early_career"
    assert recruiter_kind("ML/AI Recruiting @ Figma") == "technical"
    assert recruiter_kind("Recruiting Coordinator") == "general"
    assert recruiter_kind("Software Engineer") is None


def test_has_school_needs_a_real_tie():
    assert has_school("SWE @ Stripe | ECE @ Carnegie Mellon University")
    assert has_school("## Education Carnegie Mellon University")
    assert has_school("Senior Software Engineer @ Qualcomm | CMU")
    assert not has_school("I recruit from top schools such as Carnegie Mellon and MIT")
    assert not has_school("cmu is lowercase noise")


def test_current_employer_and_names():
    text = "## Experience - University Recruiter at Stripe (Oct 2025 to present) - PM at Google (May 2015 to Jun 2019)"
    assert current_employers(text) == ["Stripe"]
    assert clean_person_name("Priya Raman MBA, PHR") == "Priya Raman"
    assert clean_person_name("Jonas Brandt, Ph.D.") == "Jonas Brandt"
    assert email_from_pattern("first.last@domain", "Blake Moreno, CAPM", "qualcomm.com") == "blake.moreno@qualcomm.com"
    assert email_from_pattern("first.last@domain", "Kelsey M.", "x.com") is None
    assert dominant_email_pattern([{"pattern": "flast@domain"}] * 3 + [{"pattern": "first@domain"}]) == "flast@domain"
    assert dominant_email_pattern([{"pattern": "flast@domain"}, {"pattern": "first@domain"}]) is None


def test_mail_domain_comes_from_the_verified_addresses():
    from openrole.agents.warm_contacts import verified_mail_pattern

    # Plymouth Rock: the website is plymouthrockassurance.com, mail is plymouthrock.com.
    examples = [{"full_name": n, "email": e, "pattern": "unknown"} for n, e in [
        ("Ann Lee", "alee@plymouthrock.com"), ("Bo Park", "bpark@plymouthrock.com"),
        ("Cy Diaz", "cdiaz@plymouthrock.com")]]
    assert verified_mail_pattern(examples) == ("flast@domain", "plymouthrock.com")
    assert email_from_pattern("flast@domain", "Dana FitzRoy", "plymouthrock.com") == "dfitzroy@plymouthrock.com"
    # Same pattern, addresses split across two domains: no domain to trust.
    split = [{"full_name": "Ann Lee", "email": "alee@a.com"}, {"full_name": "Bo Park", "email": "bpark@b.com"}]
    assert verified_mail_pattern(split) == ("flast@domain", None)
    assert verified_mail_pattern([]) == (None, None)


def test_select_warm_people_filters_and_ranks():
    profiles = [
        _profile("Bea Adams", "University Recruiting & Programs",
                 "## Experience - University Recruiter at Stripe (Oct 2025 to present) - PM at Google (2015 to 2019)"),
        _profile("Cal Diaz", "Technical Recruiter at Google"),
        _profile("Dee Fox", "Recruiting Coordinator at Google"),
        _profile("Eve Gray", "Software Engineer @ Google | Carnegie Mellon University", query_type="alumni"),
        _profile("Fay Hill", "IS + CS @ CMU | Google, Amazon", query_type="alumni"),
        _profile("Gus Ives", "Engineering Manager at Google", "Education: Carnegie Mellon University", query_type="alumni"),
        _profile("Hal Jones", "Former Recruiter at Google"),
        _profile("Ivy King", "University Recruiter, EMEA at Google"),
        _profile("Jo Lane", "Software Engineer at Google", query_type="alumni"),
        _profile("Kai Moss", "Sr Bench Sales Recruiter at Google IT"),
        _profile("Lu Ng", "IT Recruiter at Google", "Headline: IT Recruiter Location: Hyderabad, Telangana, India"),
        _profile("Mo Ox", "Technical Recruiter", "Headline: Technical Recruiter at Google Location: Telangana, India"),
    ]
    picked, skipped = select_warm_people(profiles, company="Google", job_locations="Mountain View, CA")
    names = [p["full_name"] for p in picked]
    # Bea works at Stripe now (Google was a past job); Fay is a student; Hal left;
    # Ivy recruits for EMEA; Jo has no CMU tie.
    assert names == ["Cal Diaz", "Dee Fox", "Gus Ives", "Eve Gray"]
    assert skipped["not_at_company"] == 1
    assert skipped["former_or_student"] == 2
    assert skipped["other_region"] == 2
    assert skipped["staffing_agency"] == 2
    assert works_at_in_headline("Stripe", "SWE @ Stripe | Information Systems @ CMU")


def _seed():
    init_db()
    with session_scope() as s:
        g = Company(name="Google", domain="google.com")
        other = Company(name="Google Research", domain="google.com")
        s.add_all([g, other])
        s.flush()
        job = Job(company_id=g.id, title="Software Engineer, Early Career", description="x",
                  status=JobStatus.APPLIED, locations=["Mountain View, CA"])
        job2 = Job(company_id=g.id, title="ML Engineer, New Grad", description="x", status=JobStatus.DISCOVERED)
        s.add_all([job, job2])
        s.flush()
        s.add_all([
            Contact(company_id=g.id, full_name="Ann Old", email="ann.old@google.com",
                    linkedin_url="https://www.linkedin.com/in/ann-old",
                    metadata_json={"careershift_email": "ann.old@google.com", "source_job_id": job.id,
                                   "tier": "TEAM_ENGINEER"}),
            Contact(company_id=g.id, full_name="Ben Verified", email="ben.verified@google.com",
                    metadata_json={"careershift_email": "ben.verified@google.com"}),
            # Same LinkedIn profile already saved under another company row.
            Contact(company_id=other.id, full_name="Zed Elsewhere", linkedin_url="https://www.linkedin.com/in/zed",
                    metadata_json={}),
        ])
        return job.id, job2.id


def _fake_search(query, **_kw):
    rows = {
        "university_recruiter": [
            ("Cal Diaz", "Technical Recruiter at Google", "cal-diaz"),
            ("Zed Elsewhere", "University Recruiter at Google", "zed"),
        ],
        "technical_recruiter": [("Cal Diaz", "Technical Recruiter at Google", "cal-diaz")],
        "alumni": [
            ("Ann Old", "Software Engineer at Google | Carnegie Mellon University", "ann-old"),
            ("Eve Gray", "Software Engineer @ Google | Carnegie Mellon University", "eve-gray"),
        ],
    }
    kind = "alumni" if "Carnegie" in query else "technical_recruiter" if "technical" in query else "university_recruiter"
    return [
        {"title": f"{name} - {title} | LinkedIn", "url": f"https://www.linkedin.com/in/{slug}", "content": title}
        for name, title, slug in rows[kind]
    ]


def test_warm_search_failure_does_not_mark_the_job_complete():
    job_id, _ = _seed()

    def unavailable(query, **kwargs):
        if "technical" in query:
            raise TimeoutError
        return _fake_search(query, **kwargs)

    result = add_warm_contacts(job_id, search=unavailable)
    assert result["error"] == "Warm contact search failed (TimeoutError)"
    with session_scope() as s:
        assert not (s.get(Job, job_id).raw_payload or {}).get("warm_search")
        assert s.query(Contact).count() == 3


def test_add_warm_contacts_saves_new_people_first_in_line():
    job_id, job2_id = _seed()
    dry = add_warm_contacts(job_id, search=_fake_search, dry_run=True)
    assert [a["full_name"] for a in dry["added"]] == ["Cal Diaz", "Eve Gray"]
    with session_scope() as s:
        assert s.query(Contact).count() == 3  # dry run wrote nothing

    out = add_warm_contacts(job_id, search=_fake_search, also_job_ids=[job2_id])
    assert [a["full_name"] for a in out["added"]] == ["Cal Diaz", "Eve Gray"]
    assert out["skipped"]["saved_under_other_company"] == 1
    assert out["email_pattern"] == "first.last@domain"
    with session_scope() as s:
        cal = s.query(Contact).filter_by(full_name="Cal Diaz").one()
        eve = s.query(Contact).filter_by(full_name="Eve Gray").one()
        ann = s.query(Contact).filter_by(full_name="Ann Old").one()
        assert cal.email == "cal.diaz@google.com"
        assert cal.priority_rank == 0
        assert cal.metadata_json["tier"] == "ROLE_RECRUITER"
        assert cal.metadata_json["employment_status"] == "current"
        assert cal.metadata_json["warm_search"] == "university_recruiter"
        assert eve.metadata_json["tavily_query_type"] == "alumni"
        assert set(cal.metadata_json["source_job_ids"]) == {job_id, job2_id}
        assert cal.metadata_json["source_job_id"] == job_id
        assert eve.metadata_json["is_cmu_alumni"] is True
        # An existing contact found by the alumni search is flagged, not duplicated.
        assert ann.metadata_json["is_cmu_alumni"] is True
        assert s.query(Contact).filter_by(full_name="Ann Old").count() == 1

    again = add_warm_contacts(job_id, search=_fake_search)
    assert again["added"] == []
    with session_scope() as s:
        assert s.get(Job, job_id).raw_payload["warm_search"]["added"] == 0
        assert s.get(Job, job2_id).raw_payload["warm_search"]["added"] == 2


def test_warmth_and_top_picks():
    assert warmth({"tier": "TEAM_ENGINEER", "is_cmu_alumni": True}, "SWE") == (0, "CMU alum")
    assert warmth({"tier": "ROLE_RECRUITER", "recruiter_kind": "early_career"}, "University Recruiter")[1] == "University recruiter"
    assert warmth({"tier": "TEAM_ENGINEER"}, "Software Engineer") == (4, "Engineer")
    assert warmth({}, "Talent Acquisition Partner")[0] == 1

    def d(i, contact, rank, channel="email", guessed=False, review=False):
        return {"id": i, "contact_id": contact, "contact_name": contact, "contact_title": "", "channel": channel,
                "email_guessed": guessed, "needs_review": review, "warmth_rank": rank, "warmth": str(rank),
                "employment_evidence": "Employer listed in public profile"}

    groups = [
        {"job_id": "a", "company": "A", "title": "t", "rank": 80,
         "drafts": [d("1", "eng", 4), d("2", "alum", 0, "linkedin"), d("3", "alum", 0, "email", guessed=True)]},
        {"job_id": "b", "company": "B", "title": "t", "rank": 60,
         "drafts": [d("4", "rec", 0), d("5", "bad", 0, review=True),
                    {**d("6", "unknown", 0), "employment_evidence": None}]},
    ]
    picks = top_picks(groups)
    assert [p["draft_id"] for p in picks] == ["2", "4"]  # one per job, LinkedIn beats a guessed email

    recruiters = [{"job_id": "c", "company": "C", "title": "t", "rank": 90, "drafts": [
        {**d(str(10 + i), f"r{i}", 0), "warmth": "University recruiter"} for i in range(3)
    ] + [d("20", "alum2", 0), d("21", "eng2", 4)]}]
    picks = top_picks(recruiters)
    assert {p["draft_id"] for p in picks} == {"10"}  # one person per company
    assert top_picks(groups, limit=0) == []


def test_queue_orders_warm_people_first():
    init_db()
    with session_scope() as s:
        c = Company(name="Acme", domain="acme.com")
        s.add(c)
        s.flush()
        job = Job(company_id=c.id, title="ML Engineer", description="x", status=JobStatus.APPLIED)
        s.add(job)
        s.flush()
        eng = Contact(company_id=c.id, full_name="Aaron Eng", title="Software Engineer",
                      linkedin_url="https://www.linkedin.com/in/a", metadata_json={"tier": "TEAM_ENGINEER"})
        rec = Contact(company_id=c.id, full_name="Zoe Rec", title="University Recruiter",
                      linkedin_url="https://www.linkedin.com/in/z", metadata_json={
                          "tier": "ROLE_RECRUITER", "employment_status": "current",
                          "search_evidence": "University Recruiter at Acme",
                      })
        s.add_all([eng, rec])
        s.flush()
        for person in (eng, rec):
            s.add(Outreach(contact_id=person.id, job_id=job.id, channel=OutreachChannel.LINKEDIN, body="hi",
                           status=OutreachStatus.DRAFT, validation_notes={"voice_issues": []}))
    q = outreach_queue()
    assert [d["contact_name"] for d in q["jobs"][0]["drafts"]] == ["Zoe Rec", "Aaron Eng"]
    assert q["top_picks"][0]["contact_name"] == "Zoe Rec"
    assert q["top_picks"][0]["warmth"] == "University recruiter"
    assert q["top_picks"][0]["employment_evidence"] == "University Recruiter at Acme"


def test_quota_keeps_a_recruiter_when_managers_fill_up():
    people = [
        DiscoveredContact(full_name=f"M{i}", title="Engineering Manager", tier=ContactTier.HIRING_MANAGER,
                          linkedin_url=f"https://linkedin.com/in/m{i}", relevance_score=90)
        for i in range(4)
    ] + [
        DiscoveredContact(full_name="R", title="Technical Recruiter", tier=ContactTier.ROLE_RECRUITER,
                          linkedin_url="https://linkedin.com/in/r", relevance_score=50),
    ]
    picked = select_contacts_by_quota(people)
    assert "R" in [p.full_name for p in picked]


def test_application_context_never_claims_an_application():
    applied = Job(title="x", description="x", status=JobStatus.APPLIED,
                  raw_payload={"tracker": {"applied_at": "2026-11-20T10:00:00"}})
    fresh = Job(title="x", description="x", status=JobStatus.DISCOVERED, raw_payload={})
    assert application_context(applied) == {
        "applied": True, "applied_on": "2026-11-20",
        "note": "He has applied to this role (on 2026-11-20). It is fine to say so.",
    }
    assert application_context(fresh)["applied"] is False
    assert "NOT applied" in application_context(fresh)["note"]


def test_recheck_saved_contacts_hides_people_who_left():
    from openrole.agents.employment_verify import employment_from_rows, recheck_saved_contacts

    rows = [
        {"title": "Someone Else - Engineer at Google | LinkedIn", "url": "https://www.linkedin.com/in/x",
         "content": "Engineer at Google (2020 to present)"},
        {"title": "Pat Quinn - Staff Engineer - Meta | LinkedIn", "url": "https://www.linkedin.com/in/pat-q",
         "content": "## Experience - Staff Engineer at Meta (Jan 2025 to present) - Engineer at Google (2019 to 2024)"},
    ]
    status, reason, _ = employment_from_rows("Google", rows, name="Pat Quinn")
    assert (status, reason) == ("departed", "LinkedIn lists the current job at Meta")
    assert employment_from_rows("Google", rows[:1], name="Pat Quinn")[0] == "unknown"

    init_db()
    with session_scope() as s:
        g = Company(name="Google LLC", domain="google.com")
        s.add(g)
        s.flush()
        pat = Contact(company_id=g.id, full_name="Pat Quinn", metadata_json={"employment_status": "unknown"})
        rae = Contact(company_id=g.id, full_name="Rae Stone", metadata_json={})
        s.add_all([pat, rae])
        s.flush()
        ids = [pat.id, rae.id]

    def search(query, **_kw):
        assert '"Google"' in query  # brand name, not the legal entity
        if "Pat Quinn" in query:
            return rows
        return [{"title": "Rae Stone - SWE at Google | LinkedIn", "url": "https://www.linkedin.com/in/rae",
                 "content": "Headline: SWE at Google"}]

    out = recheck_saved_contacts(ids, search=search)
    assert out["counts"] == {"departed": 1, "current": 1}
    with session_scope() as s:
        assert s.get(Contact, ids[0]).metadata_json["employment_status"] == "departed"
        assert s.get(Contact, ids[1]).metadata_json["employment_status"] == "current"


def test_outreach_outcomes_keeps_undated_messages_out_of_recent_counts():
    from datetime import datetime, timedelta, timezone

    from openrole.api.routes.outreach_queue import outreach_outcomes

    job_id, _ = _seed()
    now = datetime.now(timezone.utc)
    with session_scope() as s:
        contact = s.query(Contact).filter_by(full_name="Ann Old").one()
        for channel, status, notes in [
            (OutreachChannel.EMAIL, OutreachStatus.REPLIED, {"sent_at": now.isoformat(), "sent_at_source": "gmail"}),
            (OutreachChannel.EMAIL, OutreachStatus.NO_RESPONSE, {"sent_at": now.isoformat(), "bounced_at": now.isoformat()}),
            (OutreachChannel.EMAIL, OutreachStatus.SENT, {"sent_at": (now - timedelta(days=40)).isoformat()}),
            (OutreachChannel.LINKEDIN, OutreachStatus.SENT, {}),
            (OutreachChannel.LINKEDIN, OutreachStatus.DRAFT, {"sent_at": now.isoformat()}),
        ]:
            s.add(Outreach(job_id=job_id, contact_id=contact.id, channel=channel, status=status,
                           body="Example", validation_notes=notes))
    counts = outreach_outcomes()["channels"]
    assert counts["email"] == {"sent": 2, "replies": 1, "bounces": 1, "confirmed_by_gmail": 1, "undated": 0}
    assert counts["linkedin"] == {"sent": 0, "replies": 0, "bounces": 0, "confirmed_by_gmail": 0, "undated": 1}


def test_outcomes_by_warmth_counts_people_not_messages():
    from openrole.api.routes.outreach_queue import outreach_outcomes

    job_id, _ = _seed()
    with session_scope() as s:
        company_id = s.get(Job, job_id).company_id
        rec = Contact(company_id=company_id, full_name="Rita Rec", title="Technical Recruiter", metadata_json={})
        eng = Contact(company_id=company_id, full_name="Eli Eng", title="Engineer",
                      metadata_json={"tier": "TEAM_ENGINEER"})
        s.add_all([rec, eng])
        s.flush()
        for contact, channel, status in [
            (rec, OutreachChannel.EMAIL, OutreachStatus.SENT),
            (rec, OutreachChannel.LINKEDIN, OutreachStatus.REPLIED),  # same person: one reply, one person
            (eng, OutreachChannel.EMAIL, OutreachStatus.NO_RESPONSE),
            (eng, OutreachChannel.LINKEDIN, OutreachStatus.DRAFT),  # drafts don't count
        ]:
            s.add(Outreach(job_id=job_id, contact_id=contact.id, channel=channel, status=status, body="x",
                           validation_notes={}))
    rows = {r["warmth"]: (r["people"], r["replied"]) for r in outreach_outcomes()["by_warmth"]}
    assert rows == {"Technical recruiter": (1, 1), "Engineer": (1, 0)}


def test_fill_missing_warm_emails_uses_verified_mail_domain():
    from openrole.agents.warm_contacts import fill_missing_warm_emails

    init_db()
    with session_scope() as s:
        co = Company(name="Plymouth Rock Assurance", domain="plymouthrockassurance.com")
        s.add(co)
        s.flush()
        for name, email in [("Ann Lee", "alee@plymouthrock.com"), ("Bo Park", "bpark@plymouthrock.com")]:
            s.add(Contact(company_id=co.id, full_name=name, email=email,
                          metadata_json={"careershift_email": email}))
        s.add(Contact(company_id=co.id, full_name="Dana FitzRoy", priority_reason="Warm path: Technical recruiter",
                      metadata_json={"warm_search": "technical_recruiter"}))
        s.add(Contact(company_id=co.id, full_name="Kelsey M.", priority_reason="Warm path: Technical recruiter",
                      metadata_json={"warm_search": "technical_recruiter"}))
    assert fill_missing_warm_emails(dry_run=True)["filled"] == 1
    out = fill_missing_warm_emails()
    assert out["filled"] == 1 and out["people"][0]["name"] == "Dana FitzRoy"
    with session_scope() as s:
        d = s.query(Contact).filter_by(full_name="Dana FitzRoy").one()
        assert d.email == "dfitzroy@plymouthrock.com" and d.metadata_json["email_guess_source"] == "company_pattern"
    assert fill_missing_warm_emails()["filled"] == 0  # never twice
