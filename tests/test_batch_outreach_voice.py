"""Batch drafting: per-contact writes, colleague-repeat rewrites, voice notes saved."""

from __future__ import annotations

from openrole.db.models import Company, Contact, Job, Outreach
from openrole.db.session import init_db, session_scope

SHARED = (
    "At CMU I co-developed a defense framework for LLM agents and built its "
    "evaluation pipeline across three public benchmarks"
)


def _seed(n: int = 3):
    init_db()
    with session_scope() as session:
        co = Company(name="Initech", domain="initech.com")
        session.add(co)
        session.flush()
        job = Job(company_id=co.id, title="ML Engineer", description="Python and PyTorch.")
        session.add(job)
        session.flush()
        ids = []
        for i in range(n):
            c = Contact(
                company_id=co.id,
                full_name=f"Person {i}",
                title="Software Engineer",
                research_brief={"summary": "engineer", "confidence": 0.8},
                metadata_json={"source_job_id": job.id},
            )
            session.add(c)
            session.flush()
            ids.append(c.id)
        session.commit()
        return job.id, ids


def test_colleague_repeats_are_rewritten_and_notes_saved(monkeypatch):
    from openrole.agents import batch_outreach

    job_id, contact_ids = _seed(3)
    calls = {"first": 0, "rewrite": 0}

    def fake_generate(*, contact, job, brief, profile, also_interested_roles=None,
                      sibling_bodies=None, revision_feedback=None):
        if revision_feedback:
            calls["rewrite"] += 1
            body = f"Hi {contact.full_name},\n\nUnique note number {calls['rewrite']} about a different project.\n\nWhat does the team value?"
        else:
            calls["first"] += 1
            body = f"Hi {contact.full_name},\n\n{SHARED}.\n\nWhat does the team value?"
        return {
            "email": {"subject": "ML Engineer role", "body": body},
            "linkedin": {"subject": None, "body": "Hi, quick note about the ML role. What does the team value?"},
            "lint": {"email": [], "linkedin": []},
            "low_confidence": False,
        }

    monkeypatch.setattr(batch_outreach, "_generate_drafts", fake_generate)
    monkeypatch.setattr(batch_outreach, "load_candidate_profile", lambda: {"name": "Test User"})
    out = batch_outreach.draft_contacts_batch(job_id=job_id, contact_ids=contact_ids)

    assert calls["first"] == 3
    assert calls["rewrite"] == 2  # first draft kept, the two repeats rewritten
    assert len(out["drafts"]) == 6
    with session_scope() as session:
        bodies = [o.body for o in session.query(Outreach).filter(Outreach.channel == "EMAIL").all()] or [
            o.body for o in session.query(Outreach).all() if o.channel.value == "email"
        ]
        assert sum(SHARED in b for b in bodies) == 1
        notes = [o.validation_notes for o in session.query(Outreach).all()]
        assert all("needs_review" in n for n in notes)


def test_linkedin_notes_are_fitted_under_200_chars():
    from openrole.agents.voice import fit_linkedin_note

    notes = [
        "Hi Sam, I'm a CMU grad student working on LLM agent defenses (co-first author on Self-Evolving "
        "Defense, evals on AgentDojo and RedCode). Saw Cognition's Research Engineer, Safety & Alignment role. "
        "Do you know who I should talk to about it?",
        "Hi Jake, I'm a CMU grad student building LLM agent defenses at CyLab (evals on AgentDojo, RedCode, "
        "HarmBench). Curious how your team splits time between eval infra and experiment design. Mind a question?",
    ]
    for note in notes:
        fitted = fit_linkedin_note(note)
        assert len(fitted) <= 200, fitted
        assert fitted.startswith("Hi ") and fitted.endswith("?")
    short = "Hi Ana, quick question about the role?"
    assert fit_linkedin_note(short) == short
