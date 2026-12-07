"""Knock-out pre-scan for JD + application questions (warn-only)."""

from __future__ import annotations

import re
from typing import Any

from openrole.agents.experience_fit import (
    estimate_candidate_years_experience,
    parse_required_experience_years,
)
from openrole.config import get_settings
from openrole.db.models import Job
from openrole.db.session import session_scope
from openrole.schemas.application import KnockoutScanResult, KnockoutWarning
from openrole.tools.candidate_profile import load_candidate_profile


class ApplyKnockoutError(Exception):
    pass


_DEGREE_PATTERNS = (
    re.compile(
        r"\b(?:bachelor'?s|ba\b|bs\b|b\.s\.|b\.a\.|undergraduate degree|"
        r"master'?s|ms\b|m\.s\.|mba|ph\.?d|doctorate|"
        r"degree\s+(?:in|required|preferred))\b",
        re.I,
    ),
    re.compile(
        r"\b(?:must|required|require[sd]?)\s+.{0,40}(?:degree|diploma)\b",
        re.I,
    ),
)

_SPONSORSHIP_PATTERNS = (
    re.compile(
        r"\b(?:visa\s+)?sponsorship\b|"
        r"\bwill you now or in the future require\b|"
        r"\brequire(?:s|d)?\s+(?:visa\s+)?sponsorship\b|"
        r"\bh[- ]?1b\b|"
        r"\bwork\s+authorization\b|"
        r"\blegally\s+authorized\s+to\s+work\b",
        re.I,
    ),
)

_AUTH_ONLY_PATTERNS = (
    re.compile(r"\b(?:authorized|authorised)\s+to\s+work\b", re.I),
    re.compile(r"\bwork\s+authorization\b", re.I),
    re.compile(r"\blegal(?:ly)?\s+(?:right|permission)\s+to\s+work\b", re.I),
)

_SPONSOR_ASK_PATTERNS = (
    re.compile(r"\bsponsorship\b", re.I),
    re.compile(r"\bwill you now or in the future require\b", re.I),
    re.compile(r"\bh[- ]?1b\b", re.I),
    re.compile(r"\brequire.{0,30}visa\b", re.I),
)

_SALARY_PATTERNS = (
    re.compile(
        r"\b(?:salary|compensation|comp|pay)\s+(?:expectation|expectations|range|floor|requirement)s?\b|"
        r"\b(?:expected|desired|target|minimum)\s+salary\b|"
        r"\bwhat\s+is\s+your\s+(?:desired\s+)?(?:salary|compensation|pay)\b|"
        r"\$\s*\d{2,3}[,.]?\d{3}",
        re.I,
    ),
)

_SALARY_FLOOR_RE = re.compile(
    r"(?:\$|usd\s*)?\s*(\d{2,3}(?:,\d{3})?(?:k)?|\d{4,6})\s*(?:-|–|to|\/)?",
    re.I,
)


def scan_knockouts(
    *,
    job_id: str,
    questions: list[str] | None = None,
) -> KnockoutScanResult:
    """Scan JD + optional questions; return warn-only knock-out warnings."""
    cleaned_qs = [q.strip() for q in (questions or []) if q and str(q).strip()]

    with session_scope() as session:
        job = session.get(Job, job_id)
        if job is None:
            raise ApplyKnockoutError("Job not found")
        description = job.description or ""
        title = job.title or ""
        raw = dict(job.raw_payload or {})

    profile = load_candidate_profile(fetch_links=False)
    settings = get_settings()
    warnings: list[KnockoutWarning] = []

    warnings.extend(_scan_degree(description, cleaned_qs, profile))
    warnings.extend(_scan_yoe(description, title, cleaned_qs, profile, settings))
    warnings.extend(_scan_auth_sponsorship(description, cleaned_qs, profile, settings, raw))
    warnings.extend(_scan_salary(description, cleaned_qs, settings))

    return KnockoutScanResult(job_id=job_id, warnings=warnings)


def _scan_degree(
    description: str,
    questions: list[str],
    profile: dict[str, Any],
) -> list[KnockoutWarning]:
    out: list[KnockoutWarning] = []
    candidate_deg = _profile_degree_signal(profile)

    for source, text in _iter_sources(description, questions):
        if not any(p.search(text) for p in _DEGREE_PATTERNS):
            continue
        snippet = _snippet(text, _DEGREE_PATTERNS[0]) or text[:160]
        msg = (
            f"Degree/education requirement detected. Profile signal: {candidate_deg or 'unknown'}. "
            "Confirm how you want to answer before submitting."
        )
        out.append(
            KnockoutWarning(
                category="degree",
                source=source,
                text=snippet,
                profile_signal=candidate_deg,
                message=msg,
            )
        )
    return _dedupe(out)


def _scan_yoe(
    description: str,
    title: str,
    questions: list[str],
    profile: dict[str, Any],
    settings: Any,
) -> list[KnockoutWarning]:
    out: list[KnockoutWarning] = []
    resume_text = ""
    if profile.get("resumes"):
        resume_text = profile["resumes"][0].get("text") or ""
    candidate_years = settings.candidate_years_experience
    if candidate_years is None:
        candidate_years = estimate_candidate_years_experience(resume_text)

    required = parse_required_experience_years(description, title)
    for q in questions:
        q_req = parse_required_experience_years(q, "")
        if q_req is not None and (required is None or q_req > required):
            required = q_req

    if required is None:
        return out

    slack = float(getattr(settings, "scout_experience_slack_years", 1.0) or 1.0)
    fits = float(candidate_years) + slack >= required
    profile_signal = f"{candidate_years}y (slack {slack})"
    if fits:
        # Still surface as info when a hard YOE line exists — candidate may want to prep.
        severity: str = "info"
        message = (
            f"JD/form asks for ~{required}+ years; your profile estimates {candidate_years}y "
            f"(+{slack}y slack). Within range — still confirm before answering."
        )
    else:
        severity = "warn"
        message = (
            f"⚠️ YOE mismatch: role signals ~{required}+ years; profile estimates "
            f"{candidate_years}y (+{slack}y slack). Warn-only — decide how to answer or skip."
        )

    snippet = f"{required}+ years experience (title/JD)"
    for source, text in _iter_sources(description, questions):
        if parse_required_experience_years(text if source == "question" else description, title if source == "jd" else ""):
            snippet = _snippet(text, re.compile(r"\d+\+?\s*(?:years?|yrs?)", re.I)) or snippet
            break

    out.append(
        KnockoutWarning(
            category="years_experience",
            severity=severity,  # type: ignore[arg-type]
            source="jd" if description else "question",
            text=snippet,
            profile_signal=profile_signal,
            message=message,
        )
    )
    return out


def _scan_auth_sponsorship(
    description: str,
    questions: list[str],
    profile: dict[str, Any],
    settings: Any,
    raw: dict[str, Any],
) -> list[KnockoutWarning]:
    """Sponsorship/visa = soft warnings only (HITL 2026-08-05). Never hard_block."""
    out: list[KnockoutWarning] = []
    visa = settings.candidate_visa_status or profile.get("visa_status") or "unknown"
    needs_sponsor = _visa_likely_needs_sponsorship(visa)

    eval_block = raw.get("evaluation") or {}
    work_auth = eval_block.get("work_auth") or (eval_block.get("machine_summary") or {}).get(
        "work_auth"
    )

    for source, text in _iter_sources(description, questions):
        is_sponsor = any(p.search(text) for p in _SPONSOR_ASK_PATTERNS)
        is_auth = any(p.search(text) for p in _AUTH_ONLY_PATTERNS)
        if not is_sponsor and not is_auth:
            # Broader catch for JD "no sponsorship" language
            if re.search(r"\bno\s+(?:visa\s+)?sponsorship\b", text, re.I):
                is_sponsor = True
            else:
                continue

        snippet = _snippet(text, _SPONSOR_ASK_PATTERNS[0] if is_sponsor else _AUTH_ONLY_PATTERNS[0])
        snippet = snippet or text[:180]

        if is_sponsor:
            msg = (
                f"Sponsorship/visa question or JD signal detected. Your profile: {visa}. "
                "This is a soft warning only — F-1 CPT/OPT may still apply independently. "
                "Decide how to answer; OpenRole will not block the application."
            )
            if work_auth == "no_sponsorship":
                msg += " Evaluation already flagged work_auth=no_sponsorship as a soft gap."
            elif needs_sponsor:
                msg += " Profile suggests you may need employer sponsorship for long-term status."
            out.append(
                KnockoutWarning(
                    category="sponsorship",
                    severity="warn",
                    source=source,
                    text=snippet,
                    profile_signal=visa,
                    message=msg,
                    hard_block=False,
                )
            )
        else:
            out.append(
                KnockoutWarning(
                    category="work_authorization",
                    severity="info",
                    source=source,
                    text=snippet,
                    profile_signal=visa,
                    message=(
                        f"Work-authorization question detected. Profile: {visa}. "
                        "Answer based on your current authorization (CPT/OPT/etc.); warn-only."
                    ),
                    hard_block=False,
                )
            )
    return _dedupe(out)


def _scan_salary(
    description: str,
    questions: list[str],
    settings: Any,
) -> list[KnockoutWarning]:
    out: list[KnockoutWarning] = []
    target = settings.salary_target_display() if hasattr(settings, "salary_target_display") else ""
    if not target:
        target = getattr(settings, "candidate_salary_target", None) or ""
    lo = getattr(settings, "candidate_salary_min", None)
    hi = getattr(settings, "candidate_salary_max", None)
    for source, text in _iter_sources(description, questions):
        if not any(p.search(text) for p in _SALARY_PATTERNS):
            continue
        snippet = _snippet(text, _SALARY_PATTERNS[0]) or text[:160]
        floor_raw = _extract_salary_floor(text)
        floor = _parse_salary_number(floor_raw)
        if target:
            msg = (
                f"Salary expectation/floor detected ({floor_raw or 'see text'}). "
                f"Your configured band: {target}. Confirm before answering."
            )
            if floor and hi and floor > hi:
                msg += f" JD floor ${floor:,} is above your max ${hi:,} — soft warning only."
            elif floor and lo and floor < lo:
                msg += f" JD floor ${floor:,} is below your min ${lo:,} — room to negotiate up."
        else:
            msg = (
                f"Salary expectation/floor detected ({floor_raw or 'see text'}). "
                "No CANDIDATE_SALARY_TARGET / MIN / MAX configured — prepare an answer manually "
                "(warn-only; not a block)."
            )
        out.append(
            KnockoutWarning(
                category="salary",
                source=source,
                text=snippet,
                profile_signal=str(target) if target else None,
                message=msg,
            )
        )
    return _dedupe(out)


def _iter_sources(description: str, questions: list[str]):
    if description.strip():
        yield "jd", description
    for q in questions:
        yield "question", q


def _profile_degree_signal(profile: dict[str, Any]) -> str | None:
    chunks: list[str] = []
    if profile.get("school"):
        chunks.append(str(profile["school"]))
    if profile.get("graduation"):
        chunks.append(str(profile["graduation"]))
    for r in profile.get("resumes") or []:
        chunks.append((r.get("text") or "")[:3000])
    if profile.get("profile_notes"):
        chunks.append(str(profile["profile_notes"]))
    blob = " ".join(chunks)
    if re.search(r"\b(ph\.?d|doctorate)\b", blob, re.I):
        return "PhD/doctorate signal"
    if re.search(r"\b(master'?s|m\.s\.|ms\b|mba|m\.eng)\b", blob, re.I):
        return "Master's signal"
    if re.search(r"\b(bachelor'|b\.s\.|b\.a\.|bs\b|ba\b|undergraduate)\b", blob, re.I):
        return "Bachelor's signal"
    if re.search(r"\b(carnegie mellon|cmu|university|college)\b", blob, re.I):
        return "University/program signal (degree level unclear)"
    return None


def _visa_likely_needs_sponsorship(visa: str) -> bool:
    v = (visa or "").lower()
    if not v or v in ("unknown", "citizen", "usc", "green card", "permanent resident", "pr"):
        return False
    if any(x in v for x in ("citizen", "green card", "permanent", "gc")):
        return False
    # F-1 OPT/CPT: employer sponsorship often asked for future H-1B
    return True


_SALARY_AMOUNT_RE = re.compile(
    r"(?:\$|usd\s*)\s*\d{2,3}(?:,\d{3})+(?:\.\d+)?|(?:\$|usd\s*)\s*\d{2,3}(?:\.\d+)?\s*k\b|"
    r"\b\d{2,3}(?:\.\d+)?\s*k\b",
    re.I,
)


def _extract_salary_floor(text: str) -> str | None:
    """First plausible salary amount ($/USD-marked or "120k", $30k-$1M).

    The old pattern took the first 2-6 digit number anywhere, so "2027",
    "401k" or a zip code became the "salary floor".
    """
    for m in _SALARY_AMOUNT_RE.finditer(text or ""):
        raw = m.group(0).strip()
        if re.search(r"401\s*k", text[max(0, m.start() - 1): m.end() + 1], re.I):
            continue
        value = _parse_salary_number(raw)
        if value and 30_000 <= value <= 1_000_000:
            return raw
    return None


def _parse_salary_number(raw: str | None) -> int | None:
    if not raw:
        return None
    cleaned = raw.lower().replace(",", "").replace("$", "").replace("usd", "").strip()
    m = re.search(r"(\d+(?:\.\d+)?)\s*k\b", cleaned)
    if m:
        return int(float(m.group(1)) * 1000)
    m = re.search(r"(\d{4,7})", cleaned)
    if m:
        return int(m.group(1))
    return None


def _snippet(text: str, pattern: re.Pattern[str], radius: int = 80) -> str | None:
    m = pattern.search(text)
    if not m:
        return None
    start = max(0, m.start() - radius)
    end = min(len(text), m.end() + radius)
    return re.sub(r"\s+", " ", text[start:end]).strip()


def _dedupe(warnings: list[KnockoutWarning]) -> list[KnockoutWarning]:
    seen: set[tuple[str, str]] = set()
    out: list[KnockoutWarning] = []
    for w in warnings:
        key = (w.category, w.text[:120].lower())
        if key in seen:
            continue
        seen.add(key)
        out.append(w)
    return out
