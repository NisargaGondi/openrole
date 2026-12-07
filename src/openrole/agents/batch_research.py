"""Batch person research: parallel evidence gathering + parallel per-contact synthesis.

Previous design (Oct 2026): contacts were researched one after another (4-6
Tavily round trips each, plus a LinkedIn extract with a 60 s timeout), then a
single giant JSON call asked the research model to write every brief at once.
That call ran at maximum reasoning effort, took minutes, and when the JSON came
back truncated it fell back to *sequential* per-contact LLM calls. Research was
regularly the longest stage (8+ minutes for 10 contacts).

Now: evidence for all contacts is gathered concurrently, then each contact gets
its own small synthesis call, also concurrent. One bad response only affects
one contact, and wall time is roughly the slowest single contact.
"""

from __future__ import annotations

from typing import Any, Callable

from openrole.agents.person_research import (
    PersonResearchError,
    _clean_synthesis_output,
    _fallback_brief,
    _parse_public_signals,
    _synthesize_brief,
    gather_research_evidence,
)
from openrole.config import get_settings
from openrole.db.models import Contact, Job
from openrole.db.repository import save_research_brief
from openrole.db.session import session_scope
from openrole.llm.tracking import llm_usage_context, model_label_for_role
from openrole.schemas.research import PersonResearchBrief
from openrole.util.parallel import parallel_map

ProgressCallback = Callable[[str], None]


def research_contacts_batch(
    *,
    job_id: str,
    contact_ids: list[str],
    on_progress: ProgressCallback | None = None,
    preserve_existing: bool = False,
) -> dict[str, Any]:
    """Research every contact concurrently; persist one brief per contact."""
    if not contact_ids:
        return {"status": "ok", "researched": 0, "research_briefs": []}

    from openrole.api.pipeline_cancel import check_cancelled

    def _log(msg: str) -> None:
        check_cancelled()
        if on_progress:
            on_progress(msg)

    workers = max(1, int(get_settings().pipeline_parallel_workers))
    results: list[dict[str, Any]] = []

    with session_scope() as session:
        job = session.get(Job, job_id)
        if job is None:
            raise PersonResearchError("Job not found")

        contacts: list[Contact] = []
        for cid in contact_ids:
            contact = session.get(Contact, cid)
            if contact:
                if preserve_existing and contact.research_brief:
                    results.append({"contact_id": cid, "status": "ok", "brief": contact.research_brief})
                    continue
                contacts.append(contact)
        if not contacts:
            if results:
                _log(f"Kept {len(results)} saved research brief(s).")
                return {"status": "ok", "researched": 0, "research_briefs": results}
            raise PersonResearchError("No contacts found for batch research")

        # Resolve lazy relationships on this thread; workers only read loaded fields.
        targets = [
            (
                contact,
                contact.company.name if contact.company else "Unknown",
                contact.company.domain if contact.company else None,
            )
            for contact in contacts
        ]
        _ = (job.title, job.department, job.locations, job.description, job.id)

        _log(f"Gathering evidence for {len(targets)} contact(s) in parallel…")

        def _gather(target: tuple[Contact, str, str | None]) -> dict[str, Any]:
            contact, company_name, company_domain = target
            evidence, layers_meta = gather_research_evidence(
                contact=contact,
                job=job,
                company_name=company_name,
                company_domain=company_domain,
                on_progress=_log,
            )
            return {"evidence": evidence, "layers_meta": layers_meta}

        gathered = parallel_map(
            _gather,
            targets,
            max_workers=workers,
            on_error=lambda target, exc: {"error": str(exc)},
            thread_name_prefix="research-evidence",
        )

        model_label = model_label_for_role(research=True)
        _log(f"[{model_label}] writing {len(targets)} research brief(s) in parallel…")

        def _synthesize(row: dict[str, Any]) -> dict[str, Any] | None:
            if row.get("error") or not row.get("evidence"):
                return None
            return _synthesize_brief(row["evidence"], job_id=job_id)

        with llm_usage_context(job_id=job_id, detail="research brief", log_activity=False):
            synthesized = parallel_map(
                _synthesize,
                gathered,
                max_workers=workers,
                on_error=lambda _row, _exc: None,
                thread_name_prefix="research-synth",
            )

        for (contact, company_name, _domain), row, brief_data in zip(targets, gathered, synthesized):
            if row.get("error"):
                _log(f"Evidence failed for {contact.full_name}: {row['error']}")
            evidence = row.get("evidence") or {
                "contact": {"name": contact.full_name, "title": contact.title},
                "apollo_facts": {},
            }
            layers_meta = row.get("layers_meta") or {"layers": [], "gaps": []}
            brief = _brief_from_row(
                contact=contact,
                company_name=company_name,
                evidence=evidence,
                brief_data=brief_data,
                layers_meta=layers_meta,
            )
            saved = save_research_brief(session, contact.id, brief.to_db_dict())
            results.append(
                {
                    "contact_id": contact.id,
                    "status": "ok",
                    "brief": saved.research_brief,
                    **({"fallback": True} if not brief_data else {}),
                }
            )

        session.commit()

    _log(f"Research complete — {len(contacts)} new brief(s), {len(results)} available")
    return {"status": "ok", "researched": len(contacts), "research_briefs": results}


def _brief_from_row(
    *,
    contact: Contact,
    company_name: str,
    evidence: dict[str, Any],
    brief_data: dict[str, Any] | None,
    layers_meta: dict[str, Any],
) -> PersonResearchBrief:
    layers = list(layers_meta.get("layers") or [])
    gaps = list(layers_meta.get("gaps") or [])
    if brief_data:
        layers.append("llm")
        data = _clean_synthesis_output(brief_data)
    else:
        data = _fallback_brief(evidence)
        gaps.extend(data.get("gaps") or [])
    apollo_facts = evidence.get("apollo_facts") or {}
    return PersonResearchBrief(
        contact_id=contact.id,
        full_name=contact.full_name,
        title=contact.title or apollo_facts.get("title"),
        company_name=company_name,
        summary=str(data.get("summary") or ""),
        recent_work=str(data.get("recent_work") or ""),
        public_signals=_parse_public_signals(data.get("public_signals")),
        outreach_angles=list(data.get("outreach_angles") or [])[:6],
        talking_points=list(data.get("talking_points") or [])[:6],
        suggested_hook=str(data.get("suggested_hook") or ""),
        tone_notes=str(data.get("tone_notes") or ""),
        gaps=list(dict.fromkeys(gaps + list(data.get("gaps") or [])))[:8],
        confidence=float(data.get("confidence") or (0.5 if brief_data else 0.3)),
        layers_used=layers,
        sources=list(layers_meta.get("sources") or [])[:5],
        apollo_snapshot=layers_meta.get("apollo_snapshot") or {},
        tavily_queries=list(layers_meta.get("tavily_queries") or []),
    )
