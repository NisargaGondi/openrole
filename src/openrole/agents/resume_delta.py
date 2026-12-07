"""JD-keyword resume delta — reformulate, never fabricate.

Takes the strongest base resume + JD / analysis gaps and proposes *exact substring*
replacements so ATS keywords from the JD appear in language already supported by
the resume. Never invents tools, employers, metrics, or projects.
"""

from __future__ import annotations

import json
import re
from typing import Any

from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel, Field

from openrole.llm import get_chat_model
from openrole.vault.context import inject_vault_context


class KeywordReformulation(BaseModel):
    find: str
    replace: str
    reason: str = ""
    keyword: str = ""


class ResumeDelta(BaseModel):
    """Structured edit plan for one base resume vs one JD."""

    base_resume_label: str
    jd_keywords: list[str] = Field(default_factory=list)
    reformulations: list[KeywordReformulation] = Field(default_factory=list)
    already_covered: list[str] = Field(default_factory=list)
    cannot_add: list[str] = Field(default_factory=list)
    section_hints: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)

    def apply_to_text(self, resume_text: str) -> tuple[str, list[str]]:
        """Apply find→replace in order. Skips finds that are missing or ambiguous."""
        text = resume_text
        applied: list[str] = []
        for item in self.reformulations:
            find = (item.find or "").strip()
            replace = (item.replace or "").strip()
            if not find or not replace or find == replace:
                continue
            if find not in text:
                continue
            # Only replace when the find string is unique enough (avoid thrashing).
            if text.count(find) > 3:
                continue
            text = text.replace(find, replace, 1)
            applied.append(item.keyword or find)
        return text, applied


def build_resume_delta(
    *,
    resume_text: str,
    resume_label: str,
    jd_text: str,
    missing_keywords: list[str] | None = None,
    skill_gap: dict[str, Any] | None = None,
    company: str = "",
    role: str = "",
    job_id: str | None = None,
) -> ResumeDelta:
    """Propose keyword reformulations grounded in the resume text."""
    skill_gap = skill_gap or {}
    missing = [str(x).strip() for x in (missing_keywords or []) if str(x).strip()]
    gap_skills = [str(x).strip() for x in (skill_gap.get("gap") or []) if str(x).strip()]
    existing = [str(x).strip() for x in (skill_gap.get("existing") or []) if str(x).strip()]
    supported = [
        str(x).strip() for x in (skill_gap.get("supportedByResume") or []) if str(x).strip()
    ]
    jd_skills = [str(x).strip() for x in (skill_gap.get("jd_skills") or []) if str(x).strip()]

    already = _dedupe(existing + supported)
    targets = _dedupe(missing + gap_skills + jd_skills)
    # Prefer JD terms not already clearly present.
    targets = [t for t in targets if not _keyword_in_text(t, resume_text)]

    delta = ResumeDelta(
        base_resume_label=resume_label,
        jd_keywords=targets[:40],
        already_covered=already[:40],
    )
    if not targets:
        delta.section_hints.append("JD keywords already largely present — emphasize matching bullets.")
        return delta

    try:
        model = get_chat_model(writing=True, temperature=0.0)
    except RuntimeError as exc:
        delta.warnings.append(str(exc))
        delta.cannot_add = targets[:20]
        return delta

    system = (
        "You optimize ATS keyword alignment for a technical resume.\n"
        "RULES (non-negotiable):\n"
        "1. Return ONLY valid JSON with keys: reformulations, cannot_add, section_hints.\n"
        "2. reformulations is an array of {find, replace, reason, keyword}.\n"
        "3. `find` MUST be an EXACT contiguous substring copied from resume_text "
        "(skills line or bullet). Never invent a find string.\n"
        "4. `replace` may rephrase that same claim using JD wording / synonyms, "
        "but MUST NOT add tools, employers, titles, metrics, dates, or projects "
        "absent from the original find/resume.\n"
        "5. Prefer Skills-section synonym swaps and light bullet rewrites "
        "(e.g. 'Random Forest' → 'supervised classification (Random Forest)' "
        "when JD says supervised classification).\n"
        "6. If a JD keyword has no supporting evidence in the resume, put it in cannot_add "
        "— do NOT fabricate coverage.\n"
        "7. Max 12 reformulations. Keep each replace roughly the same length as find.\n"
        "8. Never rewrite the whole resume. Never invent a summary paragraph."
    )
    payload = {
        "company": company,
        "role": role,
        "jd_excerpt": (jd_text or "")[:10_000],
        "resume_label": resume_label,
        "resume_text": (resume_text or "")[:12_000],
        "target_keywords": targets[:30],
        "already_covered": already[:30],
    }
    response = model.invoke(
        inject_vault_context(
            [SystemMessage(content=system), HumanMessage(content=json.dumps(payload)[:90_000])],
            job_id=job_id,
            query=f"{role} resume keywords {company}",
        )
    )
    data = _parse_json(str(response.content))

    reformulations: list[KeywordReformulation] = []
    for raw in data.get("reformulations") or []:
        if not isinstance(raw, dict):
            continue
        find = str(raw.get("find") or "").strip()
        replace = str(raw.get("replace") or "").strip()
        if not find or not replace:
            continue
        if find not in resume_text:
            continue
        if _introduces_forbidden_claims(find=find, replace=replace, resume_text=resume_text):
            continue
        reformulations.append(
            KeywordReformulation(
                find=find,
                replace=replace,
                reason=str(raw.get("reason") or "").strip()[:240],
                keyword=str(raw.get("keyword") or "").strip()[:80],
            )
        )

    cannot = _coerce_str_list(data.get("cannot_add"))
    # Anything still missing after reformulations stays cannot_add.
    covered_by_replace = " ".join(r.replace for r in reformulations).lower()
    for kw in targets:
        if _keyword_in_text(kw, covered_by_replace) or _keyword_in_text(kw, resume_text):
            continue
        if kw not in cannot:
            cannot.append(kw)

    delta.reformulations = reformulations[:12]
    delta.cannot_add = cannot[:25]
    delta.section_hints = _coerce_str_list(data.get("section_hints"))[:8]
    return delta


_METRIC_RE = re.compile(r"\b\d+(?:\.\d+)?%?\b")
_URL_RE = re.compile(r"https?://|www\.", re.I)


def _introduces_forbidden_claims(*, find: str, replace: str, resume_text: str) -> bool:
    """Reject replaces that add numbers/URLs/tokens not present in find or resume."""
    find_l = find.lower()
    resume_l = (resume_text or "").lower()
    for num in _METRIC_RE.findall(replace):
        if num not in find and num not in resume_text:
            return True
    if _URL_RE.search(replace) and not _URL_RE.search(find):
        return True
    # New capitalized multi-word toolish tokens (heuristic)
    for token in re.findall(r"\b[A-Z][A-Za-z0-9+.#-]{2,}\b", replace):
        tl = token.lower()
        if tl in find_l or tl in resume_l:
            continue
        # Allow JD-style lowercase already handled; block brand-new ProperNouns
        if token not in find:
            # Single common words are fine
            if token.lower() in {
                "python",
                "java",
                "kotlin",
                "docker",
                "kubernetes",
                "linux",
                "aws",
                "sql",
            }:
                continue
            return True
    return False


def _keyword_in_text(keyword: str, text: str) -> bool:
    kw = (keyword or "").strip().lower()
    if len(kw) < 2:
        return False
    blob = (text or "").lower()
    if kw in blob:
        return True
    # Loose token match for multi-word keywords
    parts = [p for p in re.split(r"[\s,/|+]+", kw) if len(p) > 2]
    if len(parts) >= 2 and all(p in blob for p in parts[:3]):
        return True
    return False


def _dedupe(items: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        key = item.lower().strip()
        if not key or key in seen:
            continue
        seen.add(key)
        out.append(item.strip())
    return out


def _coerce_str_list(items: Any) -> list[str]:
    if not items:
        return []
    if isinstance(items, str):
        return [items.strip()] if items.strip() else []
    out: list[str] = []
    for item in items if isinstance(items, list) else [items]:
        if isinstance(item, str) and item.strip():
            out.append(item.strip())
        elif isinstance(item, dict):
            for key in ("keyword", "text", "gap", "item", "name"):
                val = item.get(key)
                if isinstance(val, str) and val.strip():
                    out.append(val.strip())
                    break
    return out


def _parse_json(raw: str) -> dict[str, Any]:
    text = (raw or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    try:
        data = json.loads(text)
        return data if isinstance(data, dict) else {}
    except json.JSONDecodeError:
        match = re.search(r"\{[\s\S]*\}", text)
        if not match:
            return {}
        try:
            data = json.loads(match.group(0))
            return data if isinstance(data, dict) else {}
        except json.JSONDecodeError:
            return {}
