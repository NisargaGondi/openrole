"""Interview prep packs per job (career-ops interview-prep mode, OpenRole SoR).

Persists structured pack + markdown on job.raw_payload['interview_prep'] and
optionally writes openrole/data/interview_prep/{job_id}.md.
Never fabricates authorship or metrics — keywords reformulated from resume/eval only.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable
from uuid import uuid4

from langchain_core.messages import HumanMessage, SystemMessage

from openrole.config import _REPO_ROOT, get_settings
from openrole.db.models import Job
from openrole.db.repository import save_job_interview_prep
from openrole.db.session import session_scope
from openrole.llm import get_chat_model
from openrole.llm.parse import LLMJSONError, extract_llm_text, parse_json_object
from openrole.schemas.interview import InterviewPrepPayload, LikelyQuestion, StarMapping
from openrole.tools.candidate_profile import load_candidate_profile
from openrole.vault.context import inject_vault_context

_INTERVIEW_PREP_ROOT = _REPO_ROOT / "data" / "interview_prep"


class InterviewPrepError(Exception):
    pass


def interview_prep_dir_for_job(job_id: str) -> Path:
    path = _INTERVIEW_PREP_ROOT / job_id
    path.mkdir(parents=True, exist_ok=True)
    return path


_STAGE_KINDS = ("assessment", "interview", "offer")
_URL_RE = re.compile(r"https?://\S+|<[^>]*@[^>]*>|\b[\w.+-]+@[\w-]+\.[\w.]+\b")
# "Sisi: https://calendly..." / "Alex (CTO): https://..." in scheduling emails.
_NAMED_LINK_RE = re.compile(r"\b([A-Z][a-z]{1,20}(?: [A-Z][a-z]{1,20})?)\s*(?:\([^)]{1,30}\))?:\s*https?://")
_ROLE_WORDS = {
    "cto": "CTO", "ceo": "CEO", "founder": "founder", "co-founder": "co-founder",
    "hiring manager": "hiring manager", "head of engineering": "head of engineering",
}

SearchFn = Callable[..., list[dict[str, Any]]]


def interview_timeline(raw: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Assessment/interview/offer emails the inbox sync matched to this role, oldest first."""
    rows = []
    for sig in (raw or {}).get("email_signals") or []:
        if not isinstance(sig, dict) or sig.get("kind") not in _STAGE_KINDS:
            continue
        rows.append({
            "at": str(sig.get("at") or ""), "kind": sig.get("kind"), "subject": str(sig.get("subject") or ""),
            "snippet": str(sig.get("snippet") or ""), "message_id": sig.get("message_id"),
            "account": sig.get("account"),
        })
    return sorted(rows, key=lambda r: r["at"])


def _scrub(text: str) -> str:
    """Drop links and addresses: scheduling URLs and emails add nothing to prep."""
    return re.sub(r"\s+", " ", _URL_RE.sub("[link]", text or "")).strip()


def stage_email_text(timeline: list[dict[str, Any]], *, limit: int = 3) -> dict[str, str]:
    """Full text of the latest stage emails, read-only from the connected Gmail.

    Read on demand for this prompt and never stored. Falls back to the stored
    snippet when the mailbox is not connected or the read fails.
    """
    out: dict[str, str] = {}
    latest = [row for row in reversed(timeline) if row.get("message_id")][:limit]
    if not latest:
        return out
    try:
        from openrole.integrations.gmail_reader import GmailMailbox, connected_accounts

        labels = {a["email"].lower(): a["label"] for a in connected_accounts() if a.get("email")}
    except Exception:  # noqa: BLE001
        return out
    boxes: dict[str, Any] = {}
    for row in latest:
        label = labels.get(str(row.get("account") or "").lower())
        if not label:
            continue
        try:
            box = boxes.get(label) or boxes.setdefault(label, GmailMailbox(label))
            msg = box.message(str(row["message_id"]), body=True)
        except Exception:  # noqa: BLE001 - prep still works from snippets
            continue
        if msg is not None and msg.text:
            out[str(row["message_id"])] = msg.text[:2500]
    return out


def interviewer_hints(texts: list[str]) -> tuple[list[str], list[str]]:
    """(names, roles) mentioned in scheduling emails, e.g. (["Sisi", "Alex"], ["CTO", "founder"])."""
    names: list[str] = []
    roles: list[str] = []
    for text in texts:
        for m in _NAMED_LINK_RE.finditer(text or ""):
            name = m.group(1)
            if name not in names and name.lower() not in {"hi", "hello", "here", "link", "zoom", "calendly"}:
                names.append(name)
        low = (text or "").lower()
        for word, label in _ROLE_WORDS.items():
            if re.search(rf"\b{re.escape(word)}\b", low) and label not in roles:
                roles.append(label)
    return names[:4], roles[:3]


def company_research(company: str, domain: str | None, *, names: list[str], roles: list[str],
                     search: SearchFn | None = None, max_queries: int = 5) -> list[dict[str, str]]:
    """A few public web results about the company and the people he will meet."""
    if search is None:
        from openrole.tools.web_search import is_configured, search_web

        if not is_configured():
            return []
        search = search_web
    queries = [f'"{company}" {domain or ""} product customers'.strip(), f'"{company}" founders funding news']
    queries += [f'"{company}" {role}' for role in roles if role not in ("founder", "co-founder")][:1]
    queries += [f'"{name}" "{company}"' for name in names]
    seen: set[str] = set()
    out: list[dict[str, str]] = []
    for query in queries[:max_queries]:
        try:
            rows = search(query, max_results=4, search_depth="basic", include_answer=False) or []
        except Exception:  # noqa: BLE001 - research is optional
            continue
        for row in rows:
            url = str((row or {}).get("url") or "")
            if not url or url in seen or (row or {}).get("title") == "summary":
                continue
            seen.add(url)
            out.append({"title": str(row.get("title") or "")[:160], "url": url,
                        "content": str(row.get("content") or "")[:500]})
    return out[:12]


def prep_is_stale(raw: dict[str, Any] | None) -> bool:
    """No pack yet, or a stage email arrived after the pack was written."""
    raw = raw or {}
    prep = raw.get("interview_prep") if isinstance(raw.get("interview_prep"), dict) else None
    timeline = interview_timeline(raw)
    if prep is None:
        return True
    if not timeline:
        return False
    return timeline[-1]["at"] > str(prep.get("generated_at") or "")


def jobs_needing_prep() -> list[dict[str, Any]]:
    """Roles at assessment/interview/offer whose prep is missing or older than the latest stage email."""
    from openrole.db.models import JobStatus

    statuses = [JobStatus.ASSESSMENT, JobStatus.INTERVIEWING]
    if hasattr(JobStatus, "OFFER"):
        statuses.append(JobStatus.OFFER)
    with session_scope() as session:
        rows = []
        for job in session.query(Job).filter(Job.status.in_(statuses)).all():
            raw = job.raw_payload or {}
            if not prep_is_stale(raw):
                continue
            timeline = interview_timeline(raw)
            rows.append({
                "job_id": job.id, "company": job.company.name if job.company else None, "title": job.title,
                "stage": timeline[-1]["subject"] if timeline else job.status.value,
                "latest_at": timeline[-1]["at"] if timeline else "",
            })
    return sorted(rows, key=lambda r: r["latest_at"], reverse=True)


def interview_prep_for_job(job_id: str, *, write_file: bool = True) -> dict[str, Any]:
    """Build LLM interview pack; persist on raw_payload.interview_prep."""
    with session_scope() as session:
        job = session.get(Job, job_id)
        if job is None:
            raise InterviewPrepError("Job not found")
        title = job.title or ""
        company = job.company.name if job.company else ""
        jd = job.description or ""
        url = job.source_url or ""
        raw = dict(job.raw_payload or {})
        domain = job.company.domain if job.company else None
        evaluation = raw.get("evaluation") if isinstance(raw.get("evaluation"), dict) else {}
        if not jd.strip() and not (evaluation.get("report_markdown") or "").strip():
            raise InterviewPrepError("Job has no description or evaluation — re-ingest or qualify first.")

    timeline = interview_timeline(raw)
    bodies = stage_email_text(timeline)
    for row in timeline:
        row["text"] = _scrub(bodies.get(str(row.get("message_id")), "") or row["snippet"])
    # Newest email first: its people are the ones he meets next.
    names, roles = interviewer_hints(
        [bodies.get(str(r.get("message_id")), "") or r["snippet"] for r in reversed(timeline[-2:])]
    )
    research = company_research(company, domain, names=names, roles=roles) if company else []

    profile = load_candidate_profile(fetch_links=False)
    pack = _generate_prep_with_llm(
        job_id=job_id,
        company=company,
        title=title,
        url=url,
        jd=jd,
        evaluation=evaluation or {},
        profile=profile,
        timeline=timeline,
        research=research,
        interviewers={"names": names, "roles": roles},
    )

    markdown = pack.get("markdown") or _render_markdown_fallback(pack, company=company, role=title)
    if research and "## Sources" not in markdown:
        markdown = markdown.rstrip() + "\n\n## Sources\n" + "\n".join(
            f"- [{r['title'] or r['url']}]({r['url']})" for r in research
        ) + "\n"
    now = datetime.now(timezone.utc).isoformat()
    md_path: str | None = None
    if write_file:
        _INTERVIEW_PREP_ROOT.mkdir(parents=True, exist_ok=True)
        flat = _INTERVIEW_PREP_ROOT / f"{job_id}.md"
        flat.write_text(markdown, encoding="utf-8")
        md_path = str(flat)
        # Mirror under per-job folder for tooling that expects directories
        out_dir = interview_prep_dir_for_job(job_id)
        (out_dir / "prep.md").write_text(markdown, encoding="utf-8")
        # career-ops style slug: {company}-{role}.md
        slug = _slugify(f"{company}-{title}") or job_id
        slug_path = _INTERVIEW_PREP_ROOT / f"{slug}.md"
        slug_path.write_text(markdown, encoding="utf-8")

    questions = [
        LikelyQuestion.model_validate(q) if isinstance(q, dict) else q
        for q in (pack.get("likely_questions") or [])
    ]
    stars = [
        StarMapping.model_validate(s) if isinstance(s, dict) else s
        for s in (pack.get("star_mapping") or [])
    ]

    payload = InterviewPrepPayload(
        company=company,
        role=title,
        process_overview=str(pack.get("process_overview") or "unknown — not enough data"),
        audience_map=[str(a) for a in (pack.get("audience_map") or [])],
        likely_questions=questions,
        star_mapping=stars,
        gaps_to_address=[str(g) for g in (pack.get("gaps_to_address") or [])],
        markdown=markdown,
        markdown_path=md_path,
        generated_at=now,
        source="openrole_interview_prep",
        extra={
            "prep_id": str(uuid4()), "url": url,
            "next_stage": (timeline[-1]["subject"] if timeline else None),
            "stage_emails": [{"at": r["at"][:10], "kind": r["kind"], "subject": r["subject"]} for r in timeline],
            "interviewers": {"names": names, "roles": roles},
            "sources": [{"title": r["title"], "url": r["url"]} for r in research],
        },
    )
    data = payload.model_dump()
    with session_scope() as session:
        save_job_interview_prep(session, job_id=job_id, interview_prep=data)
        session.commit()
    return data


def get_interview_prep(job_id: str) -> dict[str, Any] | None:
    with session_scope() as session:
        job = session.get(Job, job_id)
        if job is None:
            raise InterviewPrepError("Job not found")
        raw = job.raw_payload or {}
        prep = raw.get("interview_prep")
        return dict(prep) if isinstance(prep, dict) else None


def _generate_prep_with_llm(
    *,
    job_id: str,
    company: str,
    title: str,
    url: str,
    jd: str,
    evaluation: dict[str, Any],
    profile: dict[str, Any],
    timeline: list[dict[str, Any]] | None = None,
    research: list[dict[str, str]] | None = None,
    interviewers: dict[str, list[str]] | None = None,
) -> dict[str, Any]:
    timeline = timeline or []
    research = research or []
    process_lines = "\n".join(
        f"- {r['at'][:10]} [{r['kind']}] {r['subject']}: {(r.get('text') or r['snippet'])[:1200]}" for r in timeline
    ) or "- none recorded"
    research_lines = "\n".join(
        f"- {r['title']} ({r['url']}): {r['content']}" for r in research
    ) or "- none"
    who = interviewers or {}
    system = SystemMessage(
        content=(
            "You are OpenRole's interview prep engine (ported from career-ops interview-prep).\n"
            "Produce a practical prep pack grounded ONLY in the JD, evaluation, and resume provided.\n"
            "Rules:\n"
            "- Do NOT fabricate company interview questions from Glassdoor/Blind — you have no live research.\n"
            "- Label every question derived from the JD as [inferred from JD].\n"
            "- If process intel is unknown, write 'unknown — not enough data' rather than guessing rounds.\n"
            "- Map STAR stories only to experiences present in the resume text. Never invent projects.\n"
            "- Soft gaps / hard stops from the evaluation become 'gaps_to_address'.\n"
            "- PROCESS SO FAR comes from his own inbox: it is fact. The newest entry is the NEXT stage; "
            "build the pack around it (who he meets, what that round tests). Do not re-prepare rounds he passed.\n"
            "- COMPANY RESEARCH is public web results. Use a fact only with its URL and tag it [sourced]. "
            "Never invent anything about the interviewers beyond what the results say.\n"
            "- Return ONLY valid JSON matching the schema. No markdown fences outside the markdown field."
        )
    )
    resume_bits: list[str] = []
    for r in (profile.get("resumes") or [])[:2]:
        resume_bits.append(f"Resume ({r.get('label')}):\n{(r.get('text') or '')[:8000]}")
    ms = evaluation.get("machine_summary") or {}
    report_md = (evaluation.get("report_markdown") or "")[:4000]
    human = HumanMessage(
        content=(
            f"Candidate: {profile.get('name') or get_settings().candidate_name or 'unknown'}\n"
            f"Seeking: {profile.get('role_search') or get_settings().candidate_role_search}\n"
            f"Visa: {profile.get('visa_status') or get_settings().candidate_visa_status}\n\n"
            f"Company: {company}\nRole: {title}\nURL: {url}\n\n"
            f"PROCESS SO FAR (his inbox, oldest first):\n{process_lines}\n\n"
            f"INTERVIEWERS named in the emails: {', '.join(who.get('names') or []) or 'none named'}; "
            f"roles mentioned: {', '.join(who.get('roles') or []) or 'none'}\n\n"
            f"COMPANY RESEARCH (public web results):\n{research_lines}\n\n"
            f"Evaluation score: {evaluation.get('score')}\n"
            f"Triage: {evaluation.get('triage')}\n"
            f"Hard stops: {json.dumps(evaluation.get('hard_stops') or [])}\n"
            f"Machine summary: {json.dumps(ms, default=str)[:3000]}\n"
            f"Report excerpt:\n{report_md}\n\n"
            f"JD:\n{(jd or '')[:10000]}\n\n"
            + "\n\n".join(resume_bits)
            + "\n\nJSON schema:\n"
            "{\n"
            '  "process_overview": str,\n'
            '  "audience_map": [str],\n'
            '  "likely_questions": [{"audience": str, "question": str, "tag": str, "answer_angle": str}],\n'
            '  "star_mapping": [{"audience": str, "topic": str, "story_title": str, '
            '"fit": "strong"|"partial"|"none", "gap_note": str, "cv_anchor": str}],\n'
            '  "gaps_to_address": [str],\n'
            '  "markdown": str\n'
            "}\n"
            "markdown should be a complete prep doc with these career-ops headings:\n"
            "## Next Stage (who, what it tests, how to prepare this week), "
            "## Process Overview, ## Audience Map, ## Round-by-Round Breakdown, "
            "## Likely Questions (tag each [inferred from JD] or [sourced]), "
            "## STAR Mapping, ## Technical Prep Checklist, ## Company Signals, "
            "## Gaps to Address. Do not invent Glassdoor questions or metrics."
        )
    )
    model = get_chat_model(writing=True)
    raw = model.invoke(inject_vault_context([system, human], job_id=job_id))
    text = extract_llm_text(raw)
    try:
        data = parse_json_object(text, error_label="Interview prep")
    except LLMJSONError as exc:
        # Degraded pack — still useful
        return {
            "process_overview": "unknown — not enough data (LLM parse failed)",
            "audience_map": [
                "Round 1 (recruiter screen) → recruiter-screen [inferred]",
                "Round 2 (technical / HM) → panel-mixed [inferred]",
            ],
            "likely_questions": [
                {
                    "audience": "recruiter-screen",
                    "question": "Walk me through your background and why this role.",
                    "tag": "[inferred from JD]",
                    "answer_angle": "Lead with resume headline; connect to JD requirements.",
                }
            ],
            "star_mapping": [],
            "gaps_to_address": list(evaluation.get("hard_stops") or [])
            + list((ms or {}).get("soft_gaps") or [])
            + [f"LLM pack partial: {exc}"],
            "markdown": "",
        }
    return data


def _render_markdown_fallback(pack: dict[str, Any], *, company: str, role: str) -> str:
    lines = [
        f"# Interview Prep — {company} · {role}",
        "",
        "## Process Overview",
        pack.get("process_overview") or "unknown — not enough data",
        "",
        "## Audience Map",
    ]
    for item in pack.get("audience_map") or []:
        lines.append(f"- {item}")
    lines.extend(
        [
            "",
            "## Round-by-Round Breakdown",
            "_Inferred from JD/eval only — confirm with recruiter._",
            "- Round 1: Recruiter screen",
            "- Round 2: Hiring manager / technical",
            "- Round 3+: Panel or onsite (unknown — not enough data)",
            "",
            "## Likely Questions",
        ]
    )
    for q in pack.get("likely_questions") or []:
        if isinstance(q, dict):
            lines.append(
                f"- **[{q.get('audience') or '?'}]** {q.get('question')} "
                f"{q.get('tag') or '[inferred from JD]'}\n  - Angle: {q.get('answer_angle') or ''}"
            )
    lines.extend(["", "## STAR Mapping"])
    for s in pack.get("star_mapping") or []:
        if isinstance(s, dict):
            lines.append(
                f"- [{s.get('fit')}] {s.get('topic')} → {s.get('story_title') or '(none)'} "
                f"— {s.get('gap_note') or s.get('cv_anchor') or ''}"
            )
    lines.extend(
        [
            "",
            "## Technical Prep Checklist",
            "- Re-read JD required skills; rehearse 2–3 resume projects that map cleanly",
            "- Prepare system/design talking points only for stacks listed on your resume",
            "- Do not claim tools/frameworks absent from resume or article-digest",
            "",
            "## Company Signals",
            "_No live web research in this pack — use Deep Research mode or career-ops interview-prep for Glassdoor/Blind._",
            "",
            "## Gaps to Address",
        ]
    )
    for g in pack.get("gaps_to_address") or []:
        lines.append(f"- {g}")
    return "\n".join(lines) + "\n"


def _slugify(text: str) -> str:
    import re

    s = (text or "").lower().strip()
    s = re.sub(r"[^a-z0-9]+", "-", s)
    return s.strip("-")[:80]
