"""Cursor deep-tailor handoff for apply resumes.

OpenRole's automated keyword delta is intentionally conservative. For roles that
need project selection + evidence-backed rewrite (Profile-revamp style), this
module writes a brief into ``data/agent-inbox/`` for Cursor to pick up, then
accepts local HTML/PDF back into the job.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from openrole.config import _REPO_ROOT
from openrole.db.session import session_scope

_INBOX = _REPO_ROOT / "data" / "agent-inbox"


class DeepTailorError(Exception):
    pass


def request_deep_tailor(job_id: str) -> dict[str, Any]:
    """Write a Cursor brief + mark apply_resume.deep_tailor as pending."""
    with session_scope() as session:
        from openrole.db.repository import job_for_payload_update  # locks before reading the JSON
        job = job_for_payload_update(session, job_id)
        if job is None:
            raise DeepTailorError("Job not found")
        company = job.company.name if job.company else "Company"
        role = job.title or "Role"
        payload = dict(job.raw_payload or {})
        apply = dict(payload.get("apply_resume") or {})
        analyses = payload.get("resume_analyses") or {}
        evaluation = payload.get("evaluation") or {}
        description = (job.description or "")[:12_000]

        brief_path = _write_brief(
            job_id=job.id,
            company=company,
            role=role,
            source_url=job.source_url or job.apply_url,
            description=description,
            apply=apply,
            analyses=analyses if isinstance(analyses, dict) else {},
            evaluation=evaluation if isinstance(evaluation, dict) else {},
        )

        # Do not leave a "pending brief" sticky state — Cursor runs in-chat.
        # Brief file is still written for debugging; UI no longer surfaces it.
        apply.pop("deep_tailor", None)
        payload["apply_resume"] = apply
        job.raw_payload = payload
        session.add(job)
        session.commit()

        return {
            "job_id": job.id,
            "company": company,
            "role": role,
            "brief_path": str(brief_path),
            "deep_tailor": None,
        }


def _safe_document_path(raw: str, suffixes: set[str]) -> Path:
    """Only HTML/PDF files inside the JobSearch folder may be attached.

    These paths are later served by the API and uploaded to application forms,
    so an arbitrary local path (e.g. ~/.ssh/...) must never be accepted.
    """
    from openrole.config import _REPO_ROOT

    path = Path(raw).expanduser().resolve()
    allowed_root = _REPO_ROOT.resolve().parent
    if path.suffix.lower() not in suffixes:
        raise DeepTailorError(f"Only {', '.join(sorted(suffixes))} files can be attached")
    if allowed_root not in path.parents:
        raise DeepTailorError(f"File must be inside {allowed_root}")
    return path


def attach_cursor_result(
    job_id: str,
    *,
    html_path: str | None = None,
    pdf_path: str | None = None,
    match_score: int | None = None,
    summary: str | None = None,
    notes: str | None = None,
) -> dict[str, Any]:
    """Attach Cursor deep-tailor outputs to the job apply_resume pack."""
    html = _safe_document_path(html_path, {".html", ".htm"}) if html_path else None
    pdf = _safe_document_path(pdf_path, {".pdf"}) if pdf_path else None
    if html is not None and not html.is_file():
        raise DeepTailorError(f"html_path not found: {html}")
    if pdf is not None and not pdf.is_file():
        raise DeepTailorError(f"pdf_path not found: {pdf}")
    if html is None and pdf is None:
        raise DeepTailorError("Provide html_path and/or pdf_path")

    with session_scope() as session:
        from openrole.db.repository import job_for_payload_update  # locks before reading the JSON
        job = job_for_payload_update(session, job_id)
        if job is None:
            raise DeepTailorError("Job not found")
        payload = dict(job.raw_payload or {})
        apply = dict(payload.get("apply_resume") or {})
        updated = dict(apply.get("updated") or {})
        documents = dict(payload.get("documents") or {})

        if html is not None:
            updated["html_path"] = str(html)
            documents["html_path"] = str(html)
        if pdf is not None:
            updated["pdf_path"] = str(pdf)
            documents["tailored_pdf_path"] = str(pdf)
        if match_score is not None:
            updated["match_score"] = int(match_score)
        if summary:
            updated["summary"] = summary

        deep = dict(apply.get("deep_tailor") or {})
        deep.update(
            {
                "status": "ready",
                "completed_at": datetime.now(timezone.utc).isoformat(),
                "notes": notes,
            }
        )
        apply["deep_tailor"] = deep
        apply["cursor_rewrite"] = {
            "status": "done",
            "completed_at": datetime.now(timezone.utc).isoformat(),
            "match_score": match_score,
        }
        apply["updated"] = updated
        apply["warnings"] = list(apply.get("warnings") or [])
        if "cursor_deep_tailor" not in apply["warnings"]:
            apply["warnings"].append("Updated via Cursor deep tailor (evidence-backed rewrite)")

        payload["apply_resume"] = apply
        payload["documents"] = documents
        job.raw_payload = payload
        session.add(job)
        session.commit()

        try:
            from openrole.agents.cursor_rewrite import mark_queue_status

            mark_queue_status(
                job_id,
                "done",
                match_score=match_score,
                html_path=str(html) if html else None,
                pdf_path=str(pdf) if pdf else None,
            )
        except Exception:
            pass

        return {"job_id": job.id, "apply_resume": apply}


def _write_brief(
    *,
    job_id: str,
    company: str,
    role: str,
    source_url: str | None,
    description: str,
    apply: dict[str, Any],
    analyses: dict[str, Any],
    evaluation: dict[str, Any],
) -> Path:
    _INBOX.mkdir(parents=True, exist_ok=True)
    slug = _slug(f"{company}-{role}")[:60]
    path = _INBOX / f"resume-deep-tailor-{job_id[:8]}-{slug}.md"

    strongest = apply.get("strongest") or {}
    delta = apply.get("delta") or {}
    skill_gap = apply.get("skill_gap") or {}

    lines = [
        f"# Deep resume tailor — {company} / {role}",
        "",
        f"- **job_id:** `{job_id}`",
        f"- **requested_at:** {datetime.now(timezone.utc).isoformat()}",
        f"- **posting:** {source_url or 'n/a'}",
        f"- **OpenRole UI:** http://127.0.0.1:3000/jobs?job={job_id}&view=resume",
        "",
        "## Goal",
        "",
        "Follow the **Profile revamp** approach (not the shallow keyword delta):",
        "1. Read career-ops `cv.md`, `article-digest.md`, `config/profile.yml`, and local resume PDFs.",
        "2. Research the JD requirements; pick the **best evidenced projects/bullets** for THIS role.",
        "3. Rewrite content **without fabricating**; keep **onpage-ml** template (`templates/cv-template.onpage-ml.html`).",
        "4. Put company+role in the **filename only** (not a fake header on the recruiter PDF).",
        "5. Save HTML/PDF under `openrole/data/documents/{job_id}/` and attach:",
        "",
        "```bash",
        'curl -s -X POST http://127.0.0.1:8000/api/career-ops/deep-tailor/result \\',
        '  -H "Content-Type: application/json" \\',
        f"  -d '{{\"job_id\":\"{job_id}\",\"html_path\":\"…/file.html\",\"pdf_path\":\"…/file.pdf\",\"match_score\":72,\"notes\":\"…\"}}'",
        "```",
        "",
        "## Current automated scores (baseline — too low; improve with evidence)",
        "",
        f"- Strongest: **{strongest.get('match_score')}** (`{strongest.get('resume_label')}`)",
        f"- Auto-updated: **{(apply.get('updated') or {}).get('match_score')}**",
        f"- Gaps: {json.dumps(strongest.get('gaps') or [], ensure_ascii=False)}",
        f"- Missing keywords: {json.dumps(strongest.get('missing_keywords') or [], ensure_ascii=False)}",
        f"- Delta cannot_add: {json.dumps(delta.get('cannot_add') or [], ensure_ascii=False)}",
        f"- Skill gap: {json.dumps(skill_gap.get('gap') or [], ensure_ascii=False)}",
        "",
        "## Analyses snapshot",
        "",
        "```json",
        json.dumps(analyses, ensure_ascii=False, indent=2)[:8_000],
        "```",
        "",
        "## Evaluation snapshot",
        "",
        "```json",
        json.dumps(evaluation, ensure_ascii=False, indent=2)[:6_000],
        "```",
        "",
        "## JD (truncated)",
        "",
        description[:10_000],
        "",
    ]
    path.write_text("\n".join(lines), encoding="utf-8")
    return path


def _slug(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (value or "").lower()).strip("-")
