"""Path A: in-process Profile-revamp deep rewrite for OpenRole.

One-click flow (no return-to-Cursor):
  evidence pack → JD-aware structured onpage-ml JSON → HTML/PDF → score
  → optional second pass if below green → attach local artifacts to job.

Early-career policy (default on): do NOT tank scores for missing 3+/5 YOE.
Reframe evidenced work with JD keywords; never invent tools/employers/years.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from langchain_core.messages import HumanMessage, SystemMessage

from openrole.agents.document_factory import (
    _html_has_resume_body,
    documents_dir_for_job,
    fact_gate_document,
    onpage_ml_template_path,
)
from openrole.agents.evidence_pack import build_evidence_pack
from openrole.agents.resume_optimizer import ResumeOptimizerError, _analyze_with_llm, _parse_json
from openrole.agents.resume_selection import select_strongest_analysis
from openrole.config import get_settings
from openrole.db.models import Job
from openrole.db.session import session_scope
from openrole.integrations.career_ops_bridge import (
    CareerOpsBridgeError,
    build_cv_html_career_ops,
    career_ops_root,
    fit_resume_layout_career_ops,
    load_resume_tagline,
)
from openrole.llm import get_chat_model
from openrole.tools.candidate_profile import load_candidate_profile
from openrole.vault.context import inject_vault_context
from openrole.vault.export import export_evidence_snapshot
from openrole.vault.sync import trigger_vault_export


class PathARewriteError(Exception):
    pass


def prepare_path_a_apply_resume(
    job_id: str,
    *,
    resume_label: str | None = None,
    prefer_resume_label: bool = False,
    max_iterations: int | None = None,
) -> dict[str, Any]:
    """Deep rewrite + score loop; persist apply_resume pack on the job."""
    settings = get_settings()
    green = int(settings.resume_green_score)
    iters = max(1, int(max_iterations if max_iterations is not None else settings.path_a_max_iterations))

    with session_scope() as session:
        job = session.get(Job, job_id)
        if job is None:
            raise PathARewriteError("Job not found")
        if not (job.description or "").strip():
            raise PathARewriteError("Job has no description — re-ingest first.")
        company = job.company.name if job.company else "Company"
        role = job.title or "Role"
        jd = job.description or ""
        analyses = dict((job.raw_payload or {}).get("resume_analyses") or {})

    strongest = select_strongest_analysis(
        analyses,
        resume_label,
        prefer_label=prefer_resume_label,
    )
    base_label = (strongest or {}).get("resume_label") or resume_label or "cv.md"
    base_score = int((strongest or {}).get("match_score") or 0)

    evidence = build_evidence_pack(prefer_resume_label=base_label)
    if not (evidence.get("text") or "").strip():
        raise PathARewriteError("Evidence pack empty — set CANDIDATE_RESUME_PATHS / CAREER_OPS_ROOT")

    try:
        export_evidence_snapshot(
            job_id,
            sources=list(evidence.get("sources") or []),
            text=str(evidence.get("text") or ""),
            method="path_a",
            company=company,
            title=role,
        )
    except Exception:  # noqa: BLE001 — non-fatal audit trail
        pass

    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    file_stem = _apply_filename_stem(company=company, role=role, date=stamp)
    out_dir = documents_dir_for_job(job_id)
    out_dir.mkdir(parents=True, exist_ok=True)

    profile = load_candidate_profile(fetch_links=False)
    payload: dict[str, Any] | None = None
    html_path = out_dir / f"{file_stem}.html"
    pdf_path = out_dir / f"{file_stem}.pdf"
    layout_meta: dict[str, Any] = {}
    last_gate: dict[str, Any] = {}
    keywords_applied: list[str] = []
    updated_score = 0
    updated_summary = ""
    gaps_feedback: list[str] = []
    evaluation_rounds: list[dict[str, Any]] = []
    previous_score: int | None = None

    for round_i in range(iters):
        payload = _llm_build_cv_payload(
            job_id=job_id,
            company=company,
            role=role,
            jd_html=jd,
            evidence_text=evidence["text"],
            evidence_sources=evidence.get("sources") or [],
            early_career=bool(evidence.get("early_career_mode")),
            prior_gaps=gaps_feedback,
            profile=evidence.get("profile") or {},
        )
        keywords_applied = list(payload.get("_keywords_applied") or [])
        payload.pop("_keywords_applied", None)

        (out_dir / f"{file_stem}.json").write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        try:
            build_cv_html_career_ops(
                payload=payload,
                output_html=html_path,
                template=onpage_ml_template_path(),
            )
        except CareerOpsBridgeError as exc:
            raise PathARewriteError(f"onpage-ml build failed: {exc}") from exc

        html = html_path.read_text(encoding="utf-8")
        if not _html_has_resume_body(html):
            raise PathARewriteError("Rendered HTML failed onpage-ml body guard")

        try:
            layout_meta = fit_resume_layout_career_ops(html_path=html_path, out_path=html_path)
            if layout_meta.get("ok"):
                (out_dir / f"{file_stem}.layout.json").write_text(
                    json.dumps(layout_meta, ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )
        except CareerOpsBridgeError as exc:
            layout_meta = {"ok": False, "error": str(exc)}

        cv_md = ""
        root = career_ops_root()
        if root and (root / "cv.md").is_file():
            cv_md = (root / "cv.md").read_text(encoding="utf-8", errors="replace")
        last_gate = _clean_gate(fact_gate_document(
            html_path.read_text(encoding="utf-8"),
            cv_md or evidence["text"][:20_000],
        ))
        blocked_feedback: list[str] = []
        if last_gate.get("verdict") == "block":
            blocked_feedback.append(
                "fact_gate: remove or reword these unsupported claims: "
                f"{_gate_issues(last_gate)}"
            )

        _render_pdf(html_path, pdf_path)

        # Score the rewritten resume alone. Prepending the evidence pack graded
        # evidence + resume and inflated the "green" score (base 71 → 80 average).
        score_text = _payload_to_score_text(payload, "")
        with session_scope() as session:
            job = session.get(Job, job_id)
            if job is None:
                raise PathARewriteError("Job not found")
            report = _analyze_with_llm(
                job=job,
                resume_label=f"{base_label} (path-a)",
                resume_text=score_text,
                profile=profile,
                early_career=bool(settings.early_career_mode),
            )
        updated_score = int(report.match_score)
        updated_summary = report.summary
        # Fact-gate feedback first: it used to be appended above and then wiped
        # here, so later rounds never learned which claims were invented.
        gaps_feedback = blocked_feedback + list(report.gaps or [])[:12]

        critic = _critic_evaluate(
            job_id=job_id,
            company=company,
            role=role,
            jd_plain=re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "\n", jd))[:12_000],
            resume_text=score_text,
            coach_score=updated_score,
            early_career=bool(settings.early_career_mode),
            missing_keywords=list(report.missing_keywords or [])[:15],
        )
        evaluation_rounds.append(
            {
                "round": round_i + 1,
                "coach_score": updated_score,
                "critic_score": critic.get("fair_match_score"),
                "yoe_penalty_detected": critic.get("yoe_penalty_detected"),
                "reframe_suggestions": critic.get("reframe_suggestions") or [],
            }
        )
        # The critic is advisory (its prompt asks for 75-90); taking max(coach,
        # critic) let it lift every round over the green bar.
        for item in critic.get("reframe_suggestions") or []:
            if isinstance(item, str) and item.strip():
                gaps_feedback.append(f"reframe: {item.strip()}")
        for item in critic.get("keyword_reframes") or []:
            if isinstance(item, str) and item.strip():
                gaps_feedback.append(f"keyword: {item.strip()}")

        if updated_score >= green and last_gate.get("verdict") != "block":
            break
        # Another round only helps if the last one moved the score; a flat score
        # (72 → 72 → 72) cost two extra minutes and changed nothing.
        # Stop when a round gains under 3 points: each round is ~50 s and two LLM calls.
        if previous_score is not None and updated_score < previous_score + 3 and last_gate.get("verdict") != "block":
            break
        previous_score = updated_score

    # Persist HTML/PDF to the job, then vault-export. Local artifacts are the source of truth.
    pack = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "company": company,
        "role": role,
        "file_stem": file_stem,
        "template": "onpage-ml",
        "method": "path_a_deep_rewrite",
        "early_career_mode": bool(settings.early_career_mode),
        "evidence_sources": evidence.get("sources") or [],
        "strongest": {
            "resume_label": base_label,
            "match_score": base_score,
            "summary": (strongest or {}).get("summary"),
            "gaps": (strongest or {}).get("gaps") or [],
            "missing_keywords": (strongest or {}).get("missing_keywords") or [],
            "source": "analysis",
            "text_preview": (evidence.get("text") or "")[:4000],
        },
        "updated": {
            "match_score": updated_score,
            "summary": updated_summary,
            "html_path": str(html_path),
            "pdf_path": str(pdf_path) if pdf_path.is_file() else None,
            "download_name": f"{file_stem}.pdf",
            "keywords_applied": keywords_applied,
            "text_preview": _payload_to_score_text(payload or {}, "")[:4000],
        },
        "delta": {
            "reformulations": [],
            "cannot_add": [],
            "already_covered": keywords_applied,
            "jd_keywords": keywords_applied,
            "section_hints": [
                "Path A: JD keywords reframed onto evidenced work; YOE not used as a score club."
            ],
            "warnings": [],
        },
        "warnings": list(evidence.get("warnings") or []),
        "green_target": green,
        "iterations": len(evaluation_rounds) or iters,
        "evaluation_rounds": evaluation_rounds,
        "fact_gate": {
            "verdict": last_gate.get("verdict"),
            "invented": _gate_issues(last_gate),
        },
        "layout": {
            "ok": bool(layout_meta.get("ok")),
            "font_family": layout_meta.get("fontFamily") or "Times New Roman",
            "font_size_pt": layout_meta.get("fontSizePt") or 10,
            "line_height": layout_meta.get("lineHeight"),
            "section_gap_px": layout_meta.get("sectionGapPx"),
            "item_gap_px": layout_meta.get("itemGapPx"),
            "page_margin_in": layout_meta.get("pageMarginIn") or 0.25,
            "fill_ratio": layout_meta.get("fillRatio"),
            "pages_estimate": layout_meta.get("pagesEstimate"),
            "iterations": layout_meta.get("iterations"),
            "layout_json": str(out_dir / f"{file_stem}.layout.json")
            if (out_dir / f"{file_stem}.layout.json").is_file()
            else None,
            "error": layout_meta.get("error"),
        },
        "cursor_rewrite": {
            "status": "needs_review" if last_gate.get("verdict") == "block" else "done",
            "method": "path_a",
        },
    }
    blocked = last_gate.get("verdict") == "block"
    if blocked:
        pack["warnings"].append(
            "Fact check blocked this rewrite (unsupported claims). It was NOT set as the "
            "tailored resume; review it or keep your base resume."
        )

    with session_scope() as session:
        from openrole.db.repository import job_for_payload_update  # locks before reading the JSON
        job = job_for_payload_update(session, job_id)
        if job is None:
            raise PathARewriteError("Job not found")
        payload_job = dict(job.raw_payload or {})
        payload_job["apply_resume"] = pack
        docs = dict(payload_job.get("documents") or {})
        docs["html_path"] = str(html_path)
        if pdf_path.is_file() and not blocked:
            # A blocked rewrite must never become the PDF the form filler uploads.
            docs["tailored_pdf_path"] = str(pdf_path)
        elif blocked:
            docs["blocked_pdf_path"] = str(pdf_path) if pdf_path.is_file() else None
        docs["apply_file_stem"] = file_stem
        docs["generated_at"] = pack["generated_at"]
        docs["source"] = "path_a_deep_rewrite"
        payload_job["documents"] = docs
        job.raw_payload = payload_job
        session.add(job)
        session.commit()

    trigger_vault_export(job_id=job_id)

    return {"status": "ok", "job_id": job_id, "apply_resume": pack}


def _gate_issues(gate: dict[str, Any]) -> list[str]:
    """Every claim the fact check could not find in your resume, as readable strings."""
    issues = [str(x) for x in gate.get("invented") or []]
    for item in (gate.get("unsupportedFacts") or []) + (gate.get("forbidden") or []):
        issues.append(str(item.get("value") if isinstance(item, dict) else item))
    return issues


def _clean_gate(gate: dict[str, Any]) -> dict[str, Any]:
    """Drop word fragments the checker splits off hyphenated phrases ("human-" from
    "human-in-the-loop"); block only on what remains."""
    gate = dict(gate or {})
    kept = [f for f in gate.get("unsupportedFacts") or []
            if not (isinstance(f, dict) and (len(str(f.get("value") or "").strip()) < 3
                                             or str(f.get("value") or "").strip().endswith("-")))]
    gate["unsupportedFacts"] = kept
    if gate.get("verdict") == "block" and not _gate_issues(gate):
        gate["verdict"] = "pass"
    return gate


def _llm_build_cv_payload(
    *,
    job_id: str,
    company: str,
    role: str,
    jd_html: str,
    evidence_text: str,
    evidence_sources: list[str],
    early_career: bool,
    prior_gaps: list[str],
    profile: dict[str, Any],
) -> dict[str, Any]:
    try:
        model = get_chat_model(writing=True, temperature=0.2)
    except RuntimeError as exc:
        raise PathARewriteError(str(exc)) from exc

    jd_plain = re.sub(r"<[^>]+>", "\n", jd_html or "")
    jd_plain = re.sub(r"\s+", " ", jd_plain).strip()

    system = (
        "You are a senior resume writer for early-career MS/CMU candidates.\n"
        "Return ONLY valid JSON for career-ops onpage-ml build-cv-html.mjs with keys:\n"
        "lang, page_format, candidate, summary, competencies, education, skills, "
        "experience, projects, awards, certifications, sections, _keywords_applied.\n"
        "RULES:\n"
        "1. Use ONLY facts from EVIDENCE. Never invent employers, titles, tools, metrics, dates, or YOE.\n"
        "2. Reframe evidenced bullets using JD vocabulary when the underlying work supports it.\n"
        "3. Prefer projects/experience most relevant to THIS JD; drop weaker ones to keep one page.\n"
        "4. Do NOT set candidate.tagline — the pipeline applies it from profile (identity • affiliation • targeting).\n"
        "   Optional _tagline_targeting: JD-aligned 'Targeting …' clause only; must not invent employers.\n"
        "5. candidate: {name, phone, email, linkedin:{url,display}, github:{url,display}}.\n"
        "6. experience items: {company, role, location, dates, bullets: string[]}.\n"
        "7. projects items: {name, period, bullets: string[]} — one or two bullets per project; "
        "do NOT emit tech/skills lines (Skills section covers tools). period is course/semester or date range.\n"
        "8. education items: {title (degree), org (institution only), location, year (period), description}.\n"
        "9. skills: [{category, items}] ; awards holds publications as {title} (full citation line).\n"
        "10. sections: {education:'Education', skills:'Skills', experience:'Experience', "
        "projects:'Academic Projects', awards:'Publications'}.\n"
        "11. summary may be empty string (onpage-ml has no summary band).\n"
        "12. _keywords_applied: list of JD terms you successfully reframed onto evidenced work.\n"
        "13. Do NOT claim years of experience. Do NOT apologize for being early-career.\n"
        f"14. early_career_mode={early_career}: treat MS+research+internships as the career stage.\n"
        "15. Do not stamp company/role as a fake targeting header on the resume body.\n"
        "16. Omit certifications/competencies/awards arrays when empty — never emit placeholder bullets.\n"
    )
    human = {
        "company": company,
        "role": role,
        "jd": jd_plain[:12_000],
        "prior_gaps_to_address_without_fabrication": prior_gaps[:12],
        "evidence_sources": evidence_sources[:40],
        "evidence": evidence_text[:40_000],
        "profile_defaults": profile,
        "page_format": "letter",
        "lang": "en",
    }
    response = model.invoke(
        inject_vault_context(
            [SystemMessage(content=system), HumanMessage(content=json.dumps(human)[:100_000])],
            job_id=job_id,
        )
    )
    try:
        data = _parse_json(str(response.content))
    except (ValueError, ResumeOptimizerError):
        data = None
    if not isinstance(data, dict):
        # Malformed JSON now and then; one more try before failing the rewrite.
        response = model.invoke(
            inject_vault_context(
                [SystemMessage(content=system), HumanMessage(content=json.dumps(human)[:100_000])],
                job_id=job_id,
            )
        )
        try:
            data = _parse_json(str(response.content))
        except (ValueError, ResumeOptimizerError) as exc:
            raise PathARewriteError(f"The model returned malformed resume JSON twice: {exc}") from exc
    if not isinstance(data, dict):
        raise PathARewriteError("LLM did not return a CV JSON object")

    # Ensure required scaffolding
    data.setdefault("lang", "en")
    data.setdefault("page_format", "letter")
    data.setdefault("summary", "")
    data.setdefault("competencies", [])
    data.setdefault("certifications", [])
    if not data.get("candidate"):
        settings = get_settings()
        data["candidate"] = {
            "name": settings.candidate_name or "Nisarga Gondi",
            "email": settings.candidate_email or profile.get("email"),
            "phone": settings.candidate_phone or profile.get("phone"),
        }
    targeting_override = data.pop("_tagline_targeting", None)
    if isinstance(targeting_override, str):
        targeting_override = targeting_override.strip() or None
    else:
        targeting_override = None
    tagline = load_resume_tagline(targeting_override=targeting_override)
    if tagline:
        data.setdefault("candidate", {})["tagline"] = tagline
    if not data.get("experience") and not data.get("projects"):
        raise PathARewriteError("LLM payload missing experience and projects")
    return data


def _critic_evaluate(
    *,
    job_id: str | None = None,
    company: str,
    role: str,
    jd_plain: str,
    resume_text: str,
    coach_score: int,
    early_career: bool,
    missing_keywords: list[str],
) -> dict[str, Any]:
    """Second agent (hiring-manager lens): fair early-career score + reframe hints."""
    try:
        model = get_chat_model(research=True, temperature=0.1)
    except RuntimeError:
        return {}

    system = (
        "You are a senior hiring manager evaluating an EARLY-CAREER MS candidate (23yo, CMU). "
        "Return ONLY JSON: fair_match_score (0-100 int), yoe_penalty_detected (bool), "
        "reframe_suggestions (array — how to reword evidenced bullets with JD keywords), "
        "keyword_reframes (array — JD terms mappable to existing work without fabrication). "
        "RULES: Never suggest inventing employers/tools/metrics. "
        "If the JD asks for 3+/5+ YOE, set yoe_penalty_detected=true if the coach_score was "
        "reduced mainly for tenure — then raise fair_match_score to reflect skill fit. "
        "Prefer 75-90 when research/internships clearly match security/ML/agent work."
    )
    payload = {
        "company": company,
        "role": role,
        "jd_excerpt": jd_plain[:8000],
        "resume_excerpt": resume_text[:12000],
        "coach_score": coach_score,
        "early_career_mode": early_career,
        "missing_keywords": missing_keywords,
    }
    try:
        response = model.invoke(
            inject_vault_context(
                [SystemMessage(content=system), HumanMessage(content=json.dumps(payload)[:100_000])],
                job_id=job_id,
            )
        )
        data = _parse_json(str(response.content))
        if isinstance(data, dict):
            return data
    except Exception:
        pass
    return {}


def _payload_to_score_text(payload: dict[str, Any], evidence_prefix: str) -> str:
    """Flatten onpage-ml CV JSON for scoring / text_preview.

    Payload keys follow career-ops onpage-ml shape:
    education: title/org/year; experience: company/role/dates/bullets;
    projects: name/period/bullets (not institution/degree/title/description).
    """
    lines: list[str] = []
    if evidence_prefix:
        lines.append(evidence_prefix[:8_000])
        lines.append("\n## Path A tailored payload\n")
    cand = payload.get("candidate") or {}
    if cand.get("name"):
        lines.append(f"# {cand['name']}")
    if cand.get("tagline"):
        lines.append(str(cand["tagline"]))
    for e in payload.get("education") or []:
        if not isinstance(e, dict):
            continue
        school = e.get("org") or e.get("institution") or ""
        degree = e.get("title") or e.get("degree") or ""
        when = e.get("year") or e.get("period") or ""
        lines.append(f"### {school} — {degree} ({when})")
        detail = e.get("description") or e.get("details")
        if detail:
            lines.append(str(detail))
    for e in payload.get("experience") or []:
        if not isinstance(e, dict):
            continue
        company = e.get("company") or ""
        role = e.get("role") or e.get("title") or ""
        when = e.get("dates") or e.get("period") or ""
        lines.append(f"### {company} — {role} ({when})")
        for b in e.get("bullets") or []:
            if b:
                lines.append(f"- {b}")
    for p in payload.get("projects") or []:
        if not isinstance(p, dict):
            continue
        name = p.get("name") or ""
        when = p.get("period") or ""
        lines.append(f"### {name} — {when}")
        bullets = p.get("bullets") or []
        if bullets:
            for b in bullets:
                if b:
                    lines.append(f"- {b}")
        elif p.get("description"):
            lines.append(f"- {p['description']}")
    return "\n".join(lines)


def _apply_filename_stem(*, company: str, role: str, date: str) -> str:
    company_slug = re.sub(r"[^A-Za-z0-9]+", "", company) or "Company"
    role_slug = re.sub(r"[^A-Za-z0-9]+", "", role) or "Role"
    return f"NisargaGondi_{company_slug}_{role_slug}_{date}"


def _render_pdf(html_path: Path, pdf_path: Path) -> None:
    """Render the rewritten CV with OpenRole's renderer (non-fatal on failure).

    This used to copy the HTML to a FIXED temp name inside the career-ops tree
    (``output/_openrole_path_a_tmp.*``) and run ``generate-pdf.mjs`` there, which
    (a) let two concurrent rewrites swap PDFs between jobs and (b) appended
    rows to career-ops' ``data/pdf-index.tsv``, breaking the rule that OpenRole
    never writes into the career-ops repo. ``render_pdf_from_html`` renders
    straight to this job's own path and only falls back to career-ops' read-only
    wrapper.
    """
    from openrole.agents.document_factory import DocumentFactoryError, render_pdf_from_html

    try:
        render_pdf_from_html(html_path, pdf_path)
    except DocumentFactoryError:
        # Non-fatal: the HTML is still usable for preview.
        return
