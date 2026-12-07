"""Phase 2: skill-gap + tailored CV PDF (+ optional cover letter) for a job.

Uses career-ops CLI bridge for deterministic skill-gap / fact-gate when available.
PDF output lands under openrole/data/documents/{job_id}/ — never writes into career-ops.
Never invents skills: gap skills are reported only, never injected into the CV.
"""

from __future__ import annotations

import html
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from openrole.config import _REPO_ROOT, get_settings
from openrole.db.models import Job
from openrole.db.repository import job_for_payload_update, save_job_documents
from openrole.db.session import session_scope
from openrole.integrations.career_ops_bridge import (
    CareerOpsBridgeError,
    bridge_status,
    build_cv_html_career_ops,
    career_ops_root,
    lightweight_fact_gate,
    render_html_to_pdf_career_ops,
    run_skill_gap,
    verify_document_facts,
)
from openrole.schemas.career_ops import DocumentsPayload, EvaluationPayload
from openrole.tools.candidate_profile import _extract_pdf_text, load_candidate_profile

_DOCUMENTS_ROOT = _REPO_ROOT / "data" / "documents"


class DocumentFactoryError(Exception):
    pass


def should_auto_pdf(evaluation: EvaluationPayload | dict[str, Any] | None) -> bool:
    """Gate for pipeline auto-PDF: score >= AUTO_PDF_SCORE_THRESHOLD and no hard stops."""
    if evaluation is None:
        return False
    if isinstance(evaluation, EvaluationPayload):
        data = evaluation.model_dump()
    else:
        data = dict(evaluation)
    score = data.get("score")
    if score is None:
        ms = data.get("machine_summary") or {}
        if isinstance(ms, dict):
            score = ms.get("score")
    try:
        score_f = float(score) if score is not None else None
    except (TypeError, ValueError):
        score_f = None
    if score_f is None:
        return False
    threshold = float(get_settings().auto_pdf_score_threshold)
    if score_f < threshold:
        return False
    hard_stops = data.get("hard_stops") or []
    if isinstance(hard_stops, list) and any(str(s).strip() for s in hard_stops):
        return False
    return True


def onpage_ml_template_path() -> Path | None:
    """Profile-revamp Google Drive one-pager template when present under CAREER_OPS_ROOT."""
    root = career_ops_root()
    if root is None:
        return None
    path = root / "templates" / "cv-template.onpage-ml.html"
    return path if path.is_file() else None


def _html_has_resume_body(html_doc: str) -> bool:
    """Check that the rendered resume has content under experience or projects."""
    raw = html_doc or ""
    raw = re.sub(r"<(style|script)\b[^>]*>.*?</\1>|<!--.*?-->", " ", raw, flags=re.I | re.S)
    heading = re.compile(
        r"""<h2\b[^>]*>(?P<h2>.*?)</h2>|<div\b[^>]*\bclass=["']section-title["'][^>]*>(?P<div>.*?)</div>""",
        re.I | re.S,
    )
    sections = list(heading.finditer(raw))
    for i, match in enumerate(sections):
        title = html.unescape(re.sub(r"<[^>]+>", "", match["h2"] or match["div"] or ""))
        if not re.search(r"\b(?:experience|employment|projects?)\b", title, re.I):
            continue
        end = sections[i + 1].start() if i + 1 < len(sections) else len(raw)
        section = re.split(r"</(?:section|main|body)>", raw[match.end() : end], maxsplit=1, flags=re.I)[0]
        text = html.unescape(re.sub(r"<[^>]+>|\{\{[^{}]*\}\}", " ", section))
        if re.search(r"\w", text):
            return True
    return False


def _document_resume_source(resume: dict[str, Any], *, fallback_label: str = "resume") -> dict[str, Any]:
    path_value = resume.get("path")
    text = resume.get("text") or ""
    if path_value:
        path = Path(path_value)
        try:
            if path.suffix.lower() == ".pdf":
                text = _extract_pdf_text(path, preserve_layout=True) or text
            elif path.suffix.lower() in {".md", ".txt"}:
                text = path.read_text(encoding="utf-8", errors="replace") or text
        except (OSError, ValueError):
            pass
    return {
        "text": text,
        "path": path_value,
        "label": resume.get("label") or fallback_label,
        "source": "openrole_candidate_resume",
    }


def load_resume_source(*, prefer_label: str | None = None) -> dict[str, Any]:
    """Prefer a labeled OpenRole resume, then career-ops/cv.md, then first configured resume."""
    profile = load_candidate_profile(fetch_links=False)
    resumes = profile.get("resumes") or []
    if prefer_label and resumes:
        for resume in resumes:
            label = str(resume.get("label") or "")
            path = str(resume.get("path") or "")
            if prefer_label == label or path.endswith(prefer_label) or prefer_label in label:
                return _document_resume_source(resume, fallback_label=prefer_label)

    root = career_ops_root()
    if root is not None:
        cv_path = root / "cv.md"
        if cv_path.is_file():
            text = cv_path.read_text(encoding="utf-8", errors="replace")
            if text.strip():
                return {
                    "text": text,
                    "path": str(cv_path),
                    "label": "cv.md",
                    "source": "career_ops_cv_md",
                }

    if resumes:
        return _document_resume_source(resumes[0])

    raise DocumentFactoryError(
        "No resume source found. Place cv.md under CAREER_OPS_ROOT or set "
        "CANDIDATE_RESUME_PATHS in OpenRole .env."
    )


def documents_dir_for_job(job_id: str) -> Path:
    path = _DOCUMENTS_ROOT / job_id
    path.mkdir(parents=True, exist_ok=True)
    return path


def keyword_coverage(skill_gap: dict[str, Any]) -> dict[str, Any]:
    existing = list(skill_gap.get("existing") or [])
    supported = list(skill_gap.get("supportedByResume") or [])
    gaps = list(skill_gap.get("gap") or [])
    jd_skills = list(skill_gap.get("jd_skills") or [])
    covered = existing + supported
    total = len(jd_skills) or (len(covered) + len(gaps))
    return {
        "covered": covered,
        "gaps": gaps,
        "jd_skills": jd_skills,
        "coverage_ratio": round(len(covered) / total, 3) if total else None,
        "diagnosis": skill_gap.get("diagnosis"),
    }


def build_career_ops_cv_payload(
    *,
    resume_text: str,
    company: str,
    role: str,
    skill_gap: dict[str, Any],
    candidate_name: str | None = None,
    inject_target_line: bool = False,
) -> dict[str, Any]:
    """Map OpenRole resume + skill-gap into career-ops ``build-cv-html.mjs`` JSON schema.

    Never invents claims — competencies are only existing/supportedByResume skills,
    with a fallback to Skills section items already present in cv.md.
    Experience/education/skills are parsed from career-ops cv.md markdown.

    Job/company tracking belongs in the OpenRole filename/UI — do not stamp a
    "Targeting …" line on the recruiter-facing PDF unless inject_target_line=True.
    """
    settings = get_settings()
    name = (candidate_name or _guess_name(resume_text) or settings.candidate_name or "Candidate").strip()
    covered = list(skill_gap.get("existing") or []) + list(
        skill_gap.get("supportedByResume") or []
    )
    seen: set[str] = set()
    competencies: list[str] = []
    for skill in covered:
        key = skill.lower().strip()
        if not key or key in seen:
            continue
        seen.add(key)
        competencies.append(skill.strip())

    summary = _extract_summary(resume_text)
    experience = _parse_experience_blocks(resume_text)
    education = _parse_education_blocks(resume_text)
    skills_rows = _parse_skills_rows(resume_text, competencies)
    projects = _parse_project_blocks(resume_text)

    # If skill-gap returned nothing, surface Skills from cv.md as competencies
    # (still only claims already written — never invent).
    if not competencies:
        for row in skills_rows:
            items = row.get("items") or ""
            if isinstance(items, list):
                parts = [str(x).strip() for x in items]
            else:
                parts = [p.strip() for p in re.split(r"[,;/|]", str(items)) if p.strip()]
            for part in parts:
                key = part.lower()
                if key in seen or len(part) < 2:
                    continue
                seen.add(key)
                competencies.append(part)
                if len(competencies) >= 24:
                    break
            if len(competencies) >= 24:
                break

    profile = load_candidate_profile(fetch_links=False)
    email = str(getattr(settings, "candidate_email", None) or profile.get("email") or "").strip()
    phone = str(getattr(settings, "candidate_phone", None) or profile.get("phone") or "").strip()
    location = str(getattr(settings, "candidate_location", None) or profile.get("location") or "").strip()
    linkedin = str(profile.get("linkedin_url") or "").strip()
    github = str(profile.get("github_url") or "").strip()
    website = str(profile.get("website_url") or "").strip()

    # Prefer contact lines from cv.md header when profile fields are empty.
    header = _parse_cv_header(resume_text)
    email = email or header.get("email") or ""
    phone = phone or header.get("phone") or ""
    location = location or header.get("location") or ""
    linkedin = linkedin or header.get("linkedin") or ""
    github = github or header.get("github") or ""
    website = website or header.get("portfolio") or ""

    candidate: dict[str, Any] = {"name": name}
    if phone:
        candidate["phone"] = phone
    if email:
        candidate["email"] = email
    if location:
        candidate["location"] = location
    if linkedin:
        url = linkedin if linkedin.startswith("http") else f"https://{linkedin}"
        candidate["linkedin"] = {"url": url, "display": linkedin.replace("https://", "").replace("www.", "")}
    if github:
        url = github if github.startswith("http") else f"https://{github}"
        candidate["github"] = {"url": url, "display": github.replace("https://", "").replace("www.", "")}
    if website:
        url = website if website.startswith("http") else f"https://{website}"
        candidate["portfolio"] = {"url": url, "display": website.replace("https://", "").replace("www.", "")}

    target_line = f"{role} · {company}".strip(" ·") if (role or company) else ""
    if inject_target_line and target_line and summary:
        summary = f"Targeting {target_line}. {summary}"

    default_summary = summary or (
        f"Software engineer targeting {target_line}."
        if inject_target_line and target_line
        else "Software engineer."
    )

    return {
        "lang": "en",
        "page_format": "letter",
        "candidate": candidate,
        "summary": default_summary,
        "competencies": competencies[:24],
        "experience": experience,
        "projects": projects,
        "education": education,
        "certifications": [],
        "awards": [],
        "skills": skills_rows,
    }


def _parse_cv_header(resume_text: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for line in (resume_text or "").splitlines()[:20]:
        m = re.match(r"\*\*([^*]+):\*\*\s*(.+)$", line.strip())
        if not m:
            continue
        key = m.group(1).strip().lower()
        val = m.group(2).strip()
        if key.startswith("email"):
            out["email"] = val
        elif key.startswith("phone"):
            out["phone"] = val
        elif key.startswith("location"):
            out["location"] = val
        elif key.startswith("linkedin"):
            out["linkedin"] = val
        elif key.startswith("github"):
            out["github"] = val
        elif key.startswith("portfolio") or key.startswith("website"):
            out["portfolio"] = val
    return out


def _extract_summary(resume_text: str) -> str:
    lines = (resume_text or "").splitlines()
    capture = False
    buf: list[str] = []
    for line in lines:
        heading = re.sub(r"^#+\s*", "", line).strip().lower()
        if heading in ("summary", "professional summary", "profile", "about"):
            capture = True
            continue
        if capture:
            if re.match(r"^#+\s+\w+", line) or re.match(
                r"^(experience|education|skills|projects|work)\b", heading, re.I
            ):
                break
            if line.strip():
                buf.append(line.strip())
    if buf:
        return " ".join(buf)[:900]
    for line in lines:
        cleaned = re.sub(r"^#+\s*", "", line).strip()
        if len(cleaned) > 80:
            return cleaned[:900]
    return ""


def _parse_experience_blocks(resume_text: str) -> list[dict[str, Any]]:
    """Parse career-ops cv.md Work Experience.

    Expected shape::

        ## Work Experience
        ### CyLab, Carnegie Mellon University -- Pittsburgh, PA
        **Summer Research Intern**
        May 2026 – August 2026
        - bullet
    """
    blocks: list[dict[str, Any]] = []
    lines = (resume_text or "").splitlines()
    in_exp = False
    company = ""
    location = ""
    current: dict[str, Any] | None = None

    def _flush() -> None:
        nonlocal current
        if current and (current.get("bullets") or current.get("role")):
            if not current.get("company"):
                current["company"] = company or "—"
            if not current.get("location"):
                current["location"] = location
            blocks.append(current)
        current = None

    date_re = re.compile(
        r"^(?P<dates>(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?\s+\d{4}"
        r".{0,40}(?:Present|\d{4})|"
        r"\d{4}\s*[–—-]\s*(?:Present|\d{4}))\s*$",
        re.I,
    )

    for raw in lines:
        heading = re.sub(r"^#+\s*", "", raw).strip()
        heading_l = heading.lower()
        hashes = len(raw) - len(raw.lstrip("#")) if raw.startswith("#") else 0

        if hashes == 2 and (
            heading_l in ("experience", "work experience", "employment")
            or heading_l.startswith("work experience")
        ):
            in_exp = True
            continue
        if hashes == 2 and in_exp:
            # Next top-level section ends experience
            _flush()
            break
        if not in_exp:
            continue

        # ### Company -- Location
        if hashes >= 3:
            _flush()
            company_line = heading
            loc = ""
            for sep in (" -- ", " — ", " – ", " - "):
                if sep in company_line:
                    company_line, loc = company_line.split(sep, 1)
                    break
            company = company_line.strip()
            location = loc.strip()
            continue

        bold_role = re.match(r"^\*\*(.+?)\*\*\s*$", raw.strip())
        if bold_role:
            _flush()
            current = {
                "company": company or "—",
                "role": bold_role.group(1).strip(),
                "location": location,
                "dates": "",
                "bullets": [],
            }
            continue

        if current is not None:
            bullet = re.match(r"^[-*•]\s+(.+)$", raw.strip())
            if bullet:
                current.setdefault("bullets", []).append(bullet.group(1).strip())
                continue
            if not current.get("dates") and date_re.match(raw.strip()):
                current["dates"] = raw.strip()
                continue
            # Also accept "Role | Company | Dates" legacy one-liners
            if "|" in raw and not raw.strip().startswith("-"):
                parts = [p.strip() for p in raw.split("|")]
                if len(parts) >= 2 and not current.get("bullets"):
                    current["role"] = parts[0] or current["role"]
                    current["company"] = parts[1] or current["company"]
                    if len(parts) > 2:
                        current["dates"] = parts[2]

    _flush()
    return blocks[:10]


def _parse_education_blocks(resume_text: str) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    lines = (resume_text or "").splitlines()
    capture = False
    for line in lines:
        heading = re.sub(r"^#+\s*", "", line).strip().lower()
        hashes = len(line) - len(line.lstrip("#")) if line.startswith("#") else 0
        if hashes == 2 and heading.startswith("education"):
            capture = True
            continue
        if capture and hashes == 2:
            break
        if not capture:
            continue
        cleaned = re.sub(r"^[-*•]\s+", "", line.strip())
        if not cleaned:
            continue
        # **Degree**, Org (dates). Coursework: ...
        m = re.match(r"^\*\*(.+?)\*\*,\s*(.+)$", cleaned)
        if m:
            title = m.group(1).strip()
            rest = m.group(2).strip()
            year = ""
            ym = re.search(r"\(([^)]+)\)\s*\.?", rest)
            if ym:
                year = ym.group(1).strip()
                rest = (rest[: ym.start()] + rest[ym.end() :]).strip()
            desc = ""
            if re.search(r"Coursework:", rest, re.I):
                rest, desc = re.split(r"Coursework:\s*", rest, maxsplit=1, flags=re.I)
                rest = rest.strip(" .")
                desc = desc.strip()
            else:
                rest = rest.strip(" .")
            out.append(
                {
                    "title": title,
                    "org": rest,
                    "year": year,
                    "description": desc,
                }
            )
            continue
        plain = cleaned.strip("* ").strip()
        if plain and len(plain) > 5:
            out.append({"title": plain, "org": "", "year": "", "description": ""})
    return out[:4]


def _parse_project_blocks(resume_text: str) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    lines = (resume_text or "").splitlines()
    capture = False
    for line in lines:
        heading = re.sub(r"^#+\s*", "", line).strip().lower()
        hashes = len(line) - len(line.lstrip("#")) if line.startswith("#") else 0
        if hashes == 2 and heading.startswith("project"):
            capture = True
            continue
        if capture and hashes == 2:
            break
        if not capture:
            continue
        # - **Name** (context) — description
        # Keep parenthetical in description (not badge) — career-ops badge HTML can
        # confuse the fact-gate into inventing tool names like "ml bmsce".
        m = re.match(
            r"^[-*•]\s+\*\*(.+?)\*\*(?:\s*\(([^)]*)\))?\s*[—–-]\s*(.+)$",
            line.strip(),
        )
        if m:
            name = m.group(1).strip()
            ctx = (m.group(2) or "").strip()
            desc = m.group(3).strip()
            if ctx:
                desc = f"({ctx}) {desc}"
            out.append({"name": name, "badge": "", "tech": "", "description": desc})
            continue
        m2 = re.match(r"^[-*•]\s+\*\*(.+?)\*\*\s*(.*)$", line.strip())
        if m2:
            out.append(
                {
                    "name": m2.group(1).strip(),
                    "badge": "",
                    "tech": "",
                    "description": m2.group(2).strip(" —–-"),
                }
            )
    return out[:6]


def _parse_skills_rows(resume_text: str, competencies: list[str]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    lines = (resume_text or "").splitlines()
    capture = False
    for line in lines:
        heading = re.sub(r"^#+\s*", "", line).strip().lower()
        hashes = len(line) - len(line.lstrip("#")) if line.startswith("#") else 0
        if hashes == 2 and heading.startswith("skill"):
            capture = True
            continue
        if capture and hashes == 2:
            break
        if not capture:
            continue
        cleaned = re.sub(r"^[-*•]\s+", "", line.strip())
        # **Category:** items
        m = re.match(r"^\*\*(.+?):\*\*\s*(.+)$", cleaned)
        if m:
            rows.append({"category": m.group(1).strip(), "items": m.group(2).strip()})
            continue
        m2 = re.match(r"^\*\*(.+?)\*\*:\s*(.+)$", cleaned)
        if m2:
            rows.append({"category": m2.group(1).strip(), "items": m2.group(2).strip()})
            continue
        if ":" in cleaned:
            cat, items = cleaned.split(":", 1)
            cat = cat.strip().strip("*")
            rows.append({"category": cat, "items": items.strip().strip("*").strip()})
        elif cleaned:
            rows.append({"category": "Skills", "items": cleaned.strip("*").strip()})
    if not rows and competencies:
        rows.append({"category": "JD-aligned", "items": ", ".join(competencies[:16])})
    return rows[:8]


def build_tailored_html(
    *,
    resume_text: str,
    company: str,
    role: str,
    skill_gap: dict[str, Any],
    candidate_name: str | None = None,
) -> str:
    """Build ATS-safe HTML from resume text. Emphasizes covered skills; never adds gaps."""
    name = (candidate_name or _guess_name(resume_text) or "Candidate").strip()
    covered = list(skill_gap.get("existing") or []) + list(
        skill_gap.get("supportedByResume") or []
    )
    # Dedupe preserving order
    seen: set[str] = set()
    competencies: list[str] = []
    for skill in covered:
        key = skill.lower()
        if key in seen:
            continue
        seen.add(key)
        competencies.append(skill)

    body = _markdownish_to_html(resume_text)
    # Never inject gap skills into competencies or body.
    comp_html = ""
    if competencies:
        tags = " · ".join(html.escape(s) for s in competencies[:24])
        comp_html = (
            f'<section class="competencies">'
            f"<h2>Core Competencies (JD-aligned)</h2>"
            f"<p>{tags}</p>"
            f"</section>"
        )

    title_line = html.escape(f"{role} — {company}".strip(" —")) if (role or company) else ""
    subtitle = f"<p class=\"target\">{html.escape(title_line)}</p>" if title_line else ""

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8"/>
<title>{html.escape(name)} — CV</title>
<style>
  @page {{ margin: 0.55in; }}
  * {{ box-sizing: border-box; font-variant-ligatures: none; }}
  body {{
    font-family: "Helvetica Neue", Helvetica, Arial, "DejaVu Sans", sans-serif;
    font-size: 11px;
    line-height: 1.45;
    color: #1a1a2e;
    margin: 0;
    padding: 0;
  }}
  h1 {{ font-size: 20px; margin: 0 0 4px; letter-spacing: 0.02em; }}
  h2 {{
    font-size: 12px;
    text-transform: uppercase;
    letter-spacing: 0.06em;
    border-bottom: 1px solid #333;
    margin: 14px 0 6px;
    padding-bottom: 2px;
  }}
  h3 {{ font-size: 11.5px; margin: 8px 0 2px; }}
  p, li {{ margin: 0 0 4px; }}
  ul {{ margin: 0 0 6px 16px; padding: 0; }}
  .target {{ color: #444; font-size: 10.5px; margin-bottom: 8px; }}
  .competencies p {{ margin: 0; }}
  .meta {{ color: #333; margin-bottom: 10px; font-size: 10.5px; }}
  strong {{ font-weight: 600; }}
</style>
</head>
<body>
  <header>
    <h1>{html.escape(name)}</h1>
    {subtitle}
  </header>
  {comp_html}
  <main>
  {body}
  </main>
</body>
</html>
"""


def _guess_name(resume_text: str) -> str | None:
    settings = get_settings()
    if settings.candidate_name:
        return settings.candidate_name
    first = (resume_text or "").strip().splitlines()[:5]
    for line in first:
        cleaned = re.sub(r"^#+\s*", "", line).strip()
        cleaned = re.sub(r"^CV\s*[-–—:]?\s*", "", cleaned, flags=re.I).strip()
        if 2 <= len(cleaned.split()) <= 5 and not cleaned.lower().startswith("location"):
            return cleaned
    return None


def _markdownish_to_html(text: str) -> str:
    """Conservative markdown → HTML. Escapes all text; never invents content."""
    lines = (text or "").splitlines()
    out: list[str] = []
    in_list = False

    def close_list() -> None:
        nonlocal in_list
        if in_list:
            out.append("</ul>")
            in_list = False

    for raw in lines:
        line = raw.strip()
        if not line:
            close_list()
            continue
        if line.startswith("### "):
            close_list()
            out.append(f"<h3>{html.escape(line[4:].strip())}</h3>")
            continue
        if line.startswith("## "):
            close_list()
            out.append(f"<h2>{html.escape(line[3:].strip())}</h2>")
            continue
        if line.startswith("# "):
            close_list()
            # Skip top-level title already rendered as h1
            continue
        if re.fullmatch(
            r"(?:education|(?:professional |work |research |industry )?experience|employment|"
            r"(?:selected |technical |personal )?projects|(?:technical )?skills|publications|awards)",
            line.rstrip(":"),
            flags=re.IGNORECASE,
        ):
            close_list()
            out.append(f"<h2>{html.escape(line.rstrip(':'))}</h2>")
            continue
        bullet = re.match(r"^[-*•]\s+(.+)$", line)
        if bullet:
            if not in_list:
                out.append("<ul>")
                in_list = True
            out.append(f"<li>{_inline_md(bullet.group(1))}</li>")
            continue
        close_list()
        # Bold-labeled meta lines like **Email:** ...
        out.append(f"<p>{_inline_md(line)}</p>")
    close_list()
    return "\n".join(out)


def _inline_md(text: str) -> str:
    """Escape then restore simple **bold** spans."""
    escaped = html.escape(text)
    return re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", escaped)


def fact_gate_document(target_text: str, source_text: str) -> dict[str, Any]:
    """Prefer career-ops verify-cv-facts; fall back to lightweight Python gate."""
    status = bridge_status()
    if status.get("configured") and status.get("verify_cv_facts_present"):
        try:
            return verify_document_facts(target_text=target_text, source_texts=[source_text])
        except CareerOpsBridgeError:
            pass
    return lightweight_fact_gate(target_text, source_text)


def render_pdf_from_html(html_path: Path, pdf_path: Path) -> dict[str, Any]:
    """Prefer OpenRole patchright; fall back to career-ops Playwright (no manifest writes)."""
    try:
        return _render_pdf_patchright(html_path, pdf_path)
    except DocumentFactoryError:
        status = bridge_status()
        if status.get("configured") and status.get("generate_pdf_present"):
            try:
                result = render_html_to_pdf_career_ops(html_path=html_path, pdf_path=pdf_path)
                if pdf_path.is_file() and pdf_path.stat().st_size > 0:
                    return result
            except CareerOpsBridgeError as exc:
                raise DocumentFactoryError(str(exc)) from exc
        raise


def _render_pdf_patchright(html_path: Path, pdf_path: Path) -> dict[str, Any]:
    try:
        from patchright.sync_api import Error as PlaywrightError, sync_playwright
    except ImportError as exc:
        raise DocumentFactoryError(
            "PDF render requires career-ops Playwright or OpenRole patchright. "
            "Install with: pip install 'openrole[careershift]' && python -m patchright install chromium"
        ) from exc

    from openrole.scrapers.handshake_client import (
        patchright_browser_ready,
        sanitize_playwright_browsers_path,
    )

    sanitize_playwright_browsers_path()
    if not patchright_browser_ready():
        raise DocumentFactoryError(
            "No Chromium browser for PDF. Install: python -m patchright install chromium"
        )

    pdf_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            try:
                page = browser.new_page()
                page.goto(html_path.resolve().as_uri(), wait_until="load")
                page.pdf(
                    path=str(pdf_path),
                    print_background=True,
                    margin={"top": "0", "right": "0", "bottom": "0", "left": "0"},
                    prefer_css_page_size=True,
                )
            finally:
                browser.close()
        size = pdf_path.stat().st_size
    except (PlaywrightError, OSError) as exc:
        detail = str(exc).partition("\n")[0] or type(exc).__name__
        raise DocumentFactoryError(f"Chromium could not render the PDF: {detail}") from exc
    if not size:
        raise DocumentFactoryError("Chromium created an empty PDF.")
    return {
        "ok": True,
        "outputPath": str(pdf_path),
        "pageCount": None,
        "size": size,
        "via": "openrole_patchright",
    }


def draft_cover_letter_text(
    *,
    company: str,
    role: str,
    resume_text: str,
    skill_gap: dict[str, Any],
    jd_excerpt: str = "",
) -> str:
    """Deterministic cover letter from resume facts only — no invented metrics or skills."""
    name = _guess_name(resume_text) or get_settings().candidate_name or "the candidate"
    strengths = list(skill_gap.get("existing") or [])[:6]
    if not strengths:
        strengths = list(skill_gap.get("supportedByResume") or [])[:6]
    strength_clause = (
        ", ".join(strengths[:-1]) + (f", and {strengths[-1]}" if len(strengths) > 1 else strengths[0])
        if strengths
        else "my background in applied ML and software engineering"
    )
    # Pull one real Experience/Projects line (first bullet) as evidence — must exist in resume.
    evidence = _first_evidence_bullet(resume_text)
    evidence_sentence = (
        f" Most relevant recent work: {evidence}."
        if evidence
        else ""
    )
    gaps = list(skill_gap.get("gap") or [])
    gap_note = ""
    if gaps[:3]:
        gap_note = (
            f" I am transparent that I have not claimed hands-on depth in "
            f"{', '.join(gaps[:3])} on my CV; I would be glad to discuss transferable experience."
        )

    body = (
        f"Dear {company or 'Hiring Manager'} Hiring Team,\n\n"
        f"I am applying for the {role or 'open'} role. My resume highlights "
        f"{strength_clause}.{evidence_sentence}{gap_note}\n\n"
        f"I would welcome the chance to discuss how I can contribute.\n\n"
        f"Sincerely,\n{name}\n"
    )
    # Fact-gate: strip any accidental content not grounded — body only uses known strings.
    gate = fact_gate_document(body, resume_text)
    if gate.get("verdict") == "block":
        # Drop evidence sentence if it introduced a blocked metric paraphrase.
        body = (
            f"Dear {company or 'Hiring Manager'} Hiring Team,\n\n"
            f"I am applying for the {role or 'open'} role. My resume highlights "
            f"{strength_clause}.\n\n"
            f"I would welcome the chance to discuss how I can contribute.\n\n"
            f"Sincerely,\n{name}\n"
        )
    return body


def _first_evidence_bullet(resume_text: str) -> str | None:
    for line in (resume_text or "").splitlines():
        m = re.match(r"^[-*•]\s+(.{40,220})$", line.strip())
        if m:
            return m.group(1).strip().rstrip(".")
    return None


def tailor_documents_for_job(
    job_id: str,
    *,
    include_cover: bool = False,
    skip_pdf: bool = False,
    resume_text_override: str | None = None,
    resume_label_override: str | None = None,
    resume_path_override: str | None = None,
    output_stem: str | None = None,
    template_path: Path | None = None,
    inject_target_line: bool = False,
) -> dict[str, Any]:
    """Skill-gap + tailored HTML/PDF (+ optional cover) for a job; persist on raw_payload.documents."""
    with session_scope() as session:
        job = session.get(Job, job_id)
        if job is None:
            raise DocumentFactoryError("Job not found")
        title = job.title or ""
        company = job.company.name if job.company else ""
        jd = job.description or ""
        if not jd.strip():
            raise DocumentFactoryError("Job has no description — re-ingest first.")

    if resume_text_override and resume_text_override.strip():
        resume = {
            "text": resume_text_override,
            "path": resume_path_override,
            "label": resume_label_override or "apply-ready",
            "source": "apply_resume_delta",
        }
    else:
        resume = load_resume_source(prefer_label=resume_label_override)
    resume_text = resume["text"]
    if not resume_text.strip():
        raise DocumentFactoryError("Resume source is empty.")

    # Skill gap (career-ops when available; else empty buckets with note)
    skill_gap = _compute_skill_gap(jd, resume_text)
    coverage = keyword_coverage(skill_gap)

    out_dir = documents_dir_for_job(job_id)
    stem = (output_stem or "tailored-cv").strip() or "tailored-cv"
    html_path = out_dir / f"{stem}.html"
    html_via = "openrole_html"
    html_doc = ""
    chosen_template = template_path or onpage_ml_template_path()

    # Prefer career-ops build-cv-html.mjs + onpage-ml template when available.
    status = bridge_status()
    career_ops_payload: dict[str, Any] | None = None
    if status.get("build_cv_html_present"):
        try:
            career_ops_payload = build_career_ops_cv_payload(
                resume_text=resume_text,
                company=company,
                role=title,
                skill_gap=skill_gap,
                candidate_name=get_settings().candidate_name,
                inject_target_line=inject_target_line,
            )
            json_path = out_dir / f"{stem}.json"
            json_path.write_text(
                json.dumps(career_ops_payload, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            build_cv_html_career_ops(
                payload=json_path,
                output_html=html_path,
                template=chosen_template,
            )
            html_doc = html_path.read_text(encoding="utf-8")
            html_via = (
                "career_ops_build_cv_html_onpage_ml"
                if chosen_template and "onpage-ml" in str(chosen_template)
                else "career_ops_build_cv_html"
            )
        except (CareerOpsBridgeError, OSError) as exc:
            html_via = f"openrole_html_fallback:{exc}"
            career_ops_payload = None

    if not html_doc:
        html_doc = build_tailored_html(
            resume_text=resume_text,
            company=company,
            role=title,
            skill_gap=skill_gap,
            candidate_name=get_settings().candidate_name,
        )

    gate = fact_gate_document(html_doc, resume_text)
    if gate.get("verdict") == "block" and career_ops_payload is not None:
        # Only drop projects when the payload still has real experience — never
        # ship an empty Work Experience shell (that is what blanked the UI).
        has_experience = bool(career_ops_payload.get("experience"))
        if has_experience:
            retry = dict(career_ops_payload)
            retry["projects"] = []
            try:
                json_path = out_dir / f"{stem}.json"
                json_path.write_text(json.dumps(retry, ensure_ascii=False, indent=2), encoding="utf-8")
                build_cv_html_career_ops(
                    payload=retry,
                    output_html=html_path,
                    template=chosen_template,
                )
                html_doc = html_path.read_text(encoding="utf-8")
                gate = fact_gate_document(html_doc, resume_text)
                if gate.get("verdict") != "block":
                    html_via = "career_ops_build_cv_html_no_projects"
                    career_ops_payload = retry
            except (CareerOpsBridgeError, OSError):
                pass

    if gate.get("verdict") == "block":
        # Strip competency band if it somehow introduced claims; rebuild without extras.
        html_doc = build_tailored_html(
            resume_text=resume_text,
            company=company,
            role=title,
            skill_gap={"existing": [], "supportedByResume": [], "gap": skill_gap.get("gap") or []},
            candidate_name=get_settings().candidate_name,
        )
        gate = fact_gate_document(html_doc, resume_text)
        if gate.get("verdict") == "block":
            # Soft-fail: still emit HTML/PDF with a warning rather than blocking the user.
            html_via = "openrole_html_fact_gate_soft"
        else:
            html_via = "openrole_html_fact_gate_rebuild"
        html_path.write_text(html_doc, encoding="utf-8")
    elif not html_path.is_file() or str(html_via).startswith("openrole_html"):
        html_path.write_text(html_doc, encoding="utf-8")

    # Hard guard: never persist a "pretty but empty" onpage shell.
    html_doc = html_path.read_text(encoding="utf-8") if html_path.is_file() else html_doc
    if not _html_has_resume_body(html_doc):
        html_doc = build_tailored_html(
            resume_text=resume_text,
            company=company,
            role=title,
            skill_gap={},
            candidate_name=get_settings().candidate_name,
        )
        html_path.write_text(html_doc, encoding="utf-8")
        html_via = f"{html_via}+openrole_html_empty_guard"
        if not _html_has_resume_body(html_doc):
            raise DocumentFactoryError(
                "Tailored HTML has no experience/projects body — resume text failed to parse into "
                "the onpage-ml template. Use career-ops cv.md markdown (## headings) as the source, "
                "or a structured JSON payload — not free-form plain text."
            )
        gate = fact_gate_document(html_doc, resume_text)

    pdf_path: Path | None = None
    pdf_meta: dict[str, Any] = {}
    if not skip_pdf:
        pdf_path = out_dir / f"{stem}.pdf"
        try:
            pdf_meta = render_pdf_from_html(html_path, pdf_path)
        except DocumentFactoryError as exc:
            pdf_meta = {"ok": False, "error": str(exc), "skipped": True}
            pdf_path = None

    cover_text: str | None = None
    cover_path: Path | None = None
    if include_cover:
        cover_text = draft_cover_letter_text(
            company=company,
            role=title,
            resume_text=resume_text,
            skill_gap=skill_gap,
            jd_excerpt=jd[:2000],
        )
        cover_path = out_dir / "cover-letter.txt"
        cover_path.write_text(cover_text, encoding="utf-8")

    now = datetime.now(timezone.utc).isoformat()
    payload = DocumentsPayload(
        skill_gap={
            "existing": skill_gap.get("existing") or [],
            "supportedByResume": skill_gap.get("supportedByResume") or [],
            "gap": skill_gap.get("gap") or [],
            "jd_skills": skill_gap.get("jd_skills") or [],
            "diagnosis": skill_gap.get("diagnosis"),
            "via": skill_gap.get("via") or "unknown",
        },
        tailored_pdf_path=str(pdf_path) if pdf_path and pdf_path.is_file() else None,
        cover_letter_path=str(cover_path) if cover_path else None,
        cover_letter_text=cover_text,
        keyword_coverage=coverage,
        generated_at=now,
        source=html_via if html_via.startswith("career_ops") else "openrole_document_factory",
    )
    data = payload.model_dump()
    data["html_path"] = str(html_path)
    data["html_via"] = html_via
    data["resume_source"] = {
        "label": resume.get("label"),
        "path": resume.get("path"),
        "source": resume.get("source"),
    }
    data["fact_gate"] = {
        "verdict": gate.get("verdict"),
        "invented": gate.get("invented") or [],
        "warnings": gate.get("warnings") or [],
        "source": gate.get("source") or "career_ops",
    }
    data["pdf_meta"] = pdf_meta

    with session_scope() as session:
        job = job_for_payload_update(session, job_id)
        existing_docs = (job.raw_payload or {}).get("documents") if job else {}
        merged = dict(existing_docs) if isinstance(existing_docs, dict) else {}
        merged.update(data)
        # Never clobber Path A onpage-ml artifacts with generic tailored-cv fallback.
        if (
            isinstance(existing_docs, dict)
            and existing_docs.get("source") == "path_a_deep_rewrite"
            and stem == "tailored-cv"
            and str(html_via).startswith("openrole_html")
        ):
            for key in ("html_path", "tailored_pdf_path", "apply_file_stem", "source", "generated_at"):
                if existing_docs.get(key):
                    merged[key] = existing_docs[key]
        save_job_documents(session, job_id=job_id, documents=merged)
        session.commit()

    return {"status": "ok", "job_id": job_id, "documents": merged}


def _compute_skill_gap(jd_text: str, cv_text: str) -> dict[str, Any]:
    status = bridge_status()
    if status.get("configured") and status.get("jd_skill_gap_present"):
        try:
            result = run_skill_gap(jd_text=jd_text, cv_text=cv_text)
            result["via"] = "career_ops_jd_skill_gap"
            return result
        except CareerOpsBridgeError as exc:
            return {
                "existing": [],
                "supportedByResume": [],
                "gap": [],
                "jd_skills": [],
                "diagnosis": {"reason": "bridge_error", "message": str(exc)},
                "via": "bridge_error",
            }
    # Minimal local extract: capitalized tokens from Requirements-like lines.
    skills = _local_extract_skills(jd_text)
    existing, supported, gaps = [], [], []
    cv_lower = cv_text.lower()
    for skill in skills:
        if skill.lower() in cv_lower:
            supported.append(skill)
        else:
            gaps.append(skill)
    return {
        "existing": existing,
        "supportedByResume": supported,
        "gap": gaps,
        "jd_skills": skills,
        "diagnosis": {"reason": "local_fallback", "message": "career-ops skill-gap unavailable"},
        "via": "openrole_local",
    }


def _local_extract_skills(jd_text: str) -> list[str]:
    tokens = re.findall(
        r"\b([A-Z][A-Za-z0-9+.#]{1,29}[A-Za-z0-9+#](?:\.[a-z]{2,4})?)\b",
        jd_text or "",
    )
    stop = {
        "The", "And", "For", "With", "You", "Our", "This", "That", "Must", "Able",
        "Requirements", "Qualifications", "Preferred", "Required", "Experience",
        "Bachelor", "Master", "Degree", "Years", "Year", "Senior", "Junior",
    }
    out: list[str] = []
    seen: set[str] = set()
    for t in tokens:
        if t in stop or t.lower() in seen:
            continue
        seen.add(t.lower())
        out.append(t)
        if len(out) >= 40:
            break
    return out
