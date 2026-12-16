"""Drafts go to a role's warmest few reachable people; the Today list caps a day's sends."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

from openrole.agents import draft_budget
from openrole.config import get_settings
from openrole.db.models import (
    Company,
    Contact,
    Job,
    JobStatus,
    Outreach,
    OutreachChannel,
    OutreachStatus,
)
from openrole.db.session import init_db, session_scope

LI = "https://www.linkedin.com/in/"


def _role(status: JobStatus = JobStatus.APPLIED) -> tuple[str, str]:
    with session_scope() as s:
        company = Company(name="Acme", domain="acme.com")
        s.add(company)
        s.flush()
        job = Job(company_id=company.id, title="ML Engineer", description="x", status=status)
        s.add(job)
        s.flush()
        return company.id, job.id


def _person(company_id: str, name: str, tier: str = "", **meta) -> str:
    with session_scope() as s:
        email = meta.pop("email", None)
        linkedin = meta.pop("linkedin", f"{LI}{name.lower().replace(' ', '-')}")
        person = Contact(
            company_id=company_id,
            full_name=name,
            title=meta.pop("title", None),
            email=email,
            linkedin_url=linkedin,
            metadata_json={
                "tier": tier,
                "employment_status": "current",
                "search_evidence": f"{name} at Acme",
                **meta,
            },
        )
        s.add(person)
        s.flush()
        return person.id


def _draft(job_id: str, contact_id: str, status=OutreachStatus.DRAFT, channel=OutreachChannel.LINKEDIN, **notes) -> str:
    with session_scope() as s:
        row = Outreach(
            contact_id=contact_id,
            job_id=job_id,
            channel=channel,
            body="Hi, quick question about the role.",
            status=status,
            validation_notes={"voice_issues": [], **notes},
        )
        s.add(row)
        s.flush()
        return row.id


def _people(company_id: str) -> dict[str, str]:
    return {
        "engineer": _person(company_id, "Erin Eng", "TEAM_ENGINEER", title="Software Engineer"),
        "exec": _person(company_id, "Vic Exec", "EXECUTIVE", title="VP Engineering"),
        "recruiter": _person(company_id, "Rita Rec", "ROLE_RECRUITER", title="Technical Recruiter"),
        "alum": _person(company_id, "Al Alum", "TEAM_ENGINEER", is_cmu_alumni=True),
        "manager": _person(company_id, "Hal Manager", "HIRING_MANAGER"),
        "no_address": _person(company_id, "Nora None", "ROLE_RECRUITER", linkedin=None),
        "elsewhere": _person(
            company_id, "Dee Parted", "ROLE_RECRUITER", employment_status="departed"
        ),
    }


def _choose(job_id: str, **kw) -> tuple[list[str], dict]:
    with session_scope() as s:
        contacts = list(s.query(Contact).all())
        chosen, budget = draft_budget.choose_people(s, job_id, contacts, **kw)
        return [c.full_name for c in chosen], budget


def test_warmest_reachable_three_first_and_the_rest_wait():
    init_db()
    company_id, job_id = _role()
    _people(company_id)
    names, budget = _choose(job_id)
    # Recruiter and CMU alum tie as the warmest (rank 0), then the hiring manager.
    assert set(names[:2]) == {"Rita Rec", "Al Alum"} and names[2] == "Hal Manager"
    # Engineer and executive wait; no address and "works elsewhere" are never drafted.
    assert budget == {"per_role": 3, "pending": 0, "new": 3, "waiting": 2}


def test_pending_drafts_hold_places_until_sent(monkeypatch):
    init_db()
    company_id, job_id = _role()
    ids = _people(company_id)
    first = _draft(job_id, ids["engineer"])  # drafted under the old rules
    names, budget = _choose(job_id)
    assert names[0] == "Erin Eng" and set(names[1:]) == {"Rita Rec", "Al Alum"}
    assert budget["pending"] == 1
    assert set(_choose(job_id, redraft_pending=False)[0]) == {"Rita Rec", "Al Alum"}
    # A follow-up draft is not a first message: it holds no place.
    _draft(job_id, ids["exec"], kind="nudge")
    assert _choose(job_id)[1]["pending"] == 1

    with session_scope() as s:
        s.get(Outreach, first).status = OutreachStatus.SENT
    monkeypatch.setenv("OUTREACH_PEOPLE_PER_ROLE", "1")
    get_settings.cache_clear()
    assert draft_budget.room_for(job_id, [ids["manager"], ids["recruiter"]]) == [ids["recruiter"]]


def test_outreach_prep_drafts_only_the_warmest_and_says_who_waits():
    from openrole.graph.nodes.people import prepare_outreach_node
    from openrole.schemas.pipeline import PipelineOptions

    init_db()
    company_id, job_id = _role()
    ids = _people(company_id)
    with session_scope() as s:  # the people step links contacts to the role it found them for
        for contact in s.query(Contact).all():
            contact.metadata_json = {**contact.metadata_json, "source_job_ids": [job_id]}
    out = prepare_outreach_node(
        {"job_id": job_id, "pipeline_options": PipelineOptions().to_state_dict()}
    )
    assert set(out["contact_ids"]) == {ids["recruiter"], ids["alum"], ids["manager"]}
    assert any("2 more wait" in line for line in out["progress_log"])

    for key in ("recruiter", "alum", "manager"):
        _draft(job_id, ids[key])
    # A retry keeps saved drafts and may fill a missing channel for those three; nobody new.
    keep = PipelineOptions(preserve_saved_work=True).to_state_dict()
    out = prepare_outreach_node({"job_id": job_id, "pipeline_options": keep})
    assert set(out["contact_ids"]) == {ids["recruiter"], ids["alum"], ids["manager"]}

    with session_scope() as s:  # he sends the recruiter's: the next warmest gets the place
        for row in s.query(Outreach).filter(Outreach.contact_id == ids["recruiter"]):
            row.status = OutreachStatus.SENT
    out = prepare_outreach_node({"job_id": job_id, "pipeline_options": keep})
    assert set(out["contact_ids"]) == {ids["alum"], ids["manager"], ids["exec"]}


def test_sent_email_frees_the_slot_when_the_linkedin_note_remains():
    from openrole.graph.nodes.people import prepare_outreach_node
    from openrole.schemas.pipeline import PipelineOptions

    init_db()
    company_id, job_id = _role()
    ids = _people(company_id)
    with session_scope() as s:
        for contact in s.query(Contact).all():
            contact.metadata_json = {**contact.metadata_json, "source_job_ids": [job_id]}
    _draft(job_id, ids["recruiter"], channel=OutreachChannel.EMAIL, status=OutreachStatus.SENT)
    _draft(job_id, ids["recruiter"])
    _draft(job_id, ids["alum"])
    _draft(job_id, ids["manager"])
    out = prepare_outreach_node({"job_id": job_id, "pipeline_options": PipelineOptions().to_state_dict()})
    assert ids["recruiter"] not in out["contact_ids"]
    assert set(out["contact_ids"]) == {ids["alum"], ids["manager"], ids["exec"]}

    focused = prepare_outreach_node({
        "job_id": job_id,
        "pipeline_options": PipelineOptions(focus_contact_ids=[ids["engineer"]]).to_state_dict(),
    })
    assert focused["contact_ids"] == [ids["engineer"]]
    blocked = prepare_outreach_node({
        "job_id": job_id,
        "pipeline_options": PipelineOptions(focus_contact_ids=[ids["recruiter"]]).to_state_dict(),
    })
    assert blocked["contact_ids"] == []
    assert "already has a sent message" in blocked["warnings"][0]


def test_today_list_counts_down_with_sends(monkeypatch):
    from openrole.api.routes.outreach_queue import outreach_queue

    init_db()
    monkeypatch.setenv("OUTREACH_DAILY_TARGET", "2")
    get_settings.cache_clear()
    company_id, job_id = _role()
    ids = _people(company_id)
    drafts = {key: _draft(job_id, ids[key]) for key in ("recruiter", "alum", "manager")}
    queue = outreach_queue()
    assert queue["today"] == {"target": 2, "sent": 0}
    assert {p["contact_name"] for p in queue["top_picks"]} == {"Rita Rec"}

    with session_scope() as s:
        from openrole.db.repository import update_outreach_status

        update_outreach_status(s, drafts["recruiter"], OutreachStatus.SENT)
    queue = outreach_queue()
    assert queue["today"] == {"target": 2, "sent": 1} and not queue["top_picks"]


def test_sent_today_counts_first_messages_marked_today():
    init_db()
    company_id, job_id = _role()
    ids = _people(company_id)
    now = datetime.now(timezone.utc)
    _draft(job_id, ids["recruiter"], OutreachStatus.SENT, sent_at=now.isoformat())
    _draft(job_id, ids["alum"], OutreachStatus.REPLIED, sent_at=now.isoformat())
    _draft(
        job_id, ids["manager"], OutreachStatus.SENT, sent_at=(now - timedelta(days=2)).isoformat()
    )
    _draft(job_id, ids["exec"], OutreachStatus.SENT, sent_at=now.isoformat(), kind="nudge")
    _draft(job_id, ids["engineer"], OutreachStatus.SENT)  # no send date recorded
    with session_scope() as s:
        assert draft_budget.sent_today(s) == 2


def test_drafts_on_closed_roles_are_retired_to_a_file(monkeypatch, tmp_path):
    init_db()
    archive = tmp_path / "retired-drafts.jsonl"
    monkeypatch.setattr(draft_budget, "_archive_path", lambda: archive)
    company_id, rejected = _role(JobStatus.REJECTED)
    with session_scope() as s:
        live = Job(
            company_id=company_id, title="Other role", description="x", status=JobStatus.APPLIED
        )
        s.add(live)
        s.flush()
        live_id = live.id
    person = _person(company_id, "Rita Rec", "ROLE_RECRUITER")
    stale = _draft(rejected, person)
    sent = _draft(rejected, person, OutreachStatus.SENT)
    keep = _draft(live_id, person)

    assert draft_budget.retire_closed_role_drafts(dry_run=True) == 1 and not archive.exists()
    assert draft_budget.retire_closed_role_drafts() == 1
    with session_scope() as s:
        assert s.get(Outreach, stale) is None
        assert s.get(Outreach, sent) is not None and s.get(Outreach, keep) is not None
    saved = [json.loads(line) for line in archive.read_text().splitlines()]
    assert [(r["id"], r["reason"], r["body"]) for r in saved] == [
        (stale, "role rejected", "Hi, quick question about the role.")
    ]
    assert draft_budget.retire_closed_role_drafts() == 0
