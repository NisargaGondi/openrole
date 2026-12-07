"""Career-ops-style deep evaluation report attached after OpenRole Machine Summary.

Does not invoke the interactive oferta agent. Builds a structured A–G markdown
report from the already-persisted evaluation + JD for Stage 2 depth.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from openrole.db.models import Job
from openrole.db.repository import save_job_evaluation
from openrole.db.session import session_scope


class DeepEvaluateError(Exception):
    pass


def attach_career_ops_style_report(job_id: str, evaluation: dict[str, Any] | None = None) -> dict[str, Any]:
    """Enrich evaluation.report_markdown with a career-ops A–G style deep report."""
    with session_scope() as session:
        job = session.get(Job, job_id)
        if job is None:
            raise DeepEvaluateError("Job not found")
        title = job.title or ""
        company = job.company.name if job.company else ""
        jd = job.description or ""
        url = job.source_url or ""
        apply_url = job.apply_url or ""
        raw = dict(job.raw_payload or {})
        eval_data = dict(evaluation or raw.get("evaluation") or {})
        liveness = raw.get("liveness") if isinstance(raw.get("liveness"), dict) else {}
        ats = raw.get("ats") if isinstance(raw.get("ats"), dict) else {}

    if not eval_data or eval_data.get("error"):
        raise DeepEvaluateError("Run Evaluate successfully before deep evaluate")

    ms = eval_data.get("machine_summary") or {}
    score = eval_data.get("score")
    if score is None:
        score = ms.get("score")
    decision = ms.get("final_decision") or eval_data.get("triage") or "—"
    legitimacy = eval_data.get("legitimacy_tier") or ms.get("legitimacy_tier") or "—"
    work_auth = eval_data.get("work_auth") or ms.get("work_auth") or "—"
    hard_stops = eval_data.get("hard_stops") or ms.get("hard_stops") or []
    soft_gaps = ms.get("soft_gaps") or []
    strengths = ms.get("top_strengths") or []

    lines = [
        f"# Evaluation Report — {company} · {title}",
        "",
        f"**Score:** {score}/5",
        f"**Decision:** {decision}",
        f"**Legitimacy:** {legitimacy}",
        f"**Work auth:** {work_auth}",
        f"**URL:** {url}",
        f"**Apply URL:** {apply_url or '—'}",
        f"**ATS:** {ats.get('vendor') or 'unknown'} ({ats.get('confidence') or 'n/a'})",
        f"**Liveness:** {liveness.get('status') or 'not checked'}",
        f"**Generated:** {datetime.now(timezone.utc).isoformat()}",
        "**Source:** openrole_deep_evaluate (career-ops A–G style)",
        "",
        "## Block A — Role Snapshot",
        f"- Company: {company}",
        f"- Role: {title}",
        f"- Comp (advertised): {ms.get('advertised_comp') or 'unstated'}",
        f"- Archetype: {ms.get('archetype') or '—'}",
        "",
        "## Block B — Fit Strengths",
    ]
    for s in strengths[:8]:
        lines.append(f"- {s}")
    if not strengths:
        lines.append("- (none listed — review Machine Summary)")

    lines.extend(["", "## Block C — Soft Gaps"])
    for g in soft_gaps[:10]:
        lines.append(f"- {g}")
    if not soft_gaps:
        lines.append("- None flagged")

    lines.extend(["", "## Block D — Hard Stops"])
    for h in hard_stops[:10]:
        lines.append(f"- {h}")
    if not hard_stops:
        lines.append("- None")

    lines.extend(
        [
            "",
            "## Block E — Risk Summary",
            f"- Risk level: {ms.get('risk_level') or '—'}",
            f"- Confidence: {ms.get('confidence') or '—'}",
            f"- Next action: {ms.get('next_action') or '—'}",
            "",
            "## Block F — JD Excerpt",
            "",
            (jd or "")[:2500] or "(no JD text)",
            "",
            "## Block G — Posting Legitimacy",
            f"- Tier: {legitimacy}",
            f"- Liveness: {liveness.get('status') or 'uncertain'}",
            f"- Notes: {(liveness.get('results') or [{}])[0].get('reason') if liveness.get('results') else '—'}",
            "",
            "---",
            "",
            "_Deep report assembled by OpenRole from Machine Summary. Full career-ops_",
            "_`oferta` agent mode remains available in the career-ops CLI for interactive deep dives._",
            "",
        ]
    )
    report_md = "\n".join(lines)
    eval_data["report_markdown"] = report_md
    eval_data["source"] = "openrole_deep_evaluate"
    eval_data["deep_evaluated_at"] = datetime.now(timezone.utc).isoformat()

    with session_scope() as session:
        save_job_evaluation(session, job_id=job_id, evaluation=eval_data)
        session.commit()
    return eval_data
