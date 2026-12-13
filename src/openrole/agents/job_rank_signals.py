"""Heuristic rank signals for Jobs list sort/filter (no LLM required)."""

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any

from openrole.db.models import Job
from openrole.db.repository import best_resume_report

# Higher = more "famous" / selective for sort-by-company-tier.
_COMPANY_TIER: dict[str, tuple[int, str]] = {
    # FAANG+ / frontier AI
    "google": (100, "FAANG+"),
    "alphabet": (100, "FAANG+"),
    "meta": (100, "FAANG+"),
    "facebook": (100, "FAANG+"),
    "amazon": (98, "FAANG+"),
    "apple": (98, "FAANG+"),
    "netflix": (96, "FAANG+"),
    "microsoft": (97, "FAANG+"),
    "openai": (99, "Frontier AI"),
    "anthropic": (99, "Frontier AI"),
    "deepmind": (98, "Frontier AI"),
    "xai": (95, "Frontier AI"),
    # Top tech / infra
    "nvidia": (94, "Top tech"),
    "databricks": (90, "Top tech"),
    "stripe": (90, "Top tech"),
    "snowflake": (88, "Top tech"),
    "cloudflare": (86, "Top tech"),
    "palantir": (86, "Top tech"),
    "scale ai": (88, "Top tech"),
    "scale": (85, "Top tech"),
    "anduril": (87, "Top tech"),
    "spacex": (92, "Top tech"),
    "tesla": (90, "Top tech"),
    "uber": (82, "Top tech"),
    "airbnb": (82, "Top tech"),
    "linkedin": (84, "Top tech"),
    "salesforce": (83, "Top tech"),
    "adobe": (82, "Top tech"),
    "oracle": (78, "Enterprise"),
    "ibm": (76, "Enterprise"),
    "intel": (80, "Top tech"),
    "amd": (80, "Top tech"),
    "cisco": (78, "Enterprise"),
    "spotify": (81, "Top tech"),
    "snap": (78, "Top tech"),
    "twitter": (80, "Top tech"),
    "x corp": (80, "Top tech"),
    "bytedance": (84, "Top tech"),
    "tiktok": (84, "Top tech"),
    "shopify": (80, "Top tech"),
    "block": (78, "Top tech"),
    "square": (78, "Top tech"),
    "coinbase": (80, "Top tech"),
    "robinhood": (76, "Top tech"),
    "figma": (82, "Top tech"),
    "notion": (78, "Top tech"),
    "vercel": (76, "Top tech"),
    "huggingface": (85, "Frontier AI"),
    "hugging face": (85, "Frontier AI"),
    "cohere": (84, "Frontier AI"),
    "mistral": (86, "Frontier AI"),
    "perplexity": (84, "Frontier AI"),
    "character.ai": (80, "Frontier AI"),
    "inflection": (78, "Frontier AI"),
    "adept": (78, "Frontier AI"),
    "runway": (80, "Frontier AI"),
    "elevenlabs": (80, "Frontier AI"),
    "hive": (72, "Growth"),
    "quora": (70, "Growth"),
}

_COMP_RE = re.compile(
    r"(?:\$|USD\s*)(\d{2,3}(?:,\d{3})*(?:\.\d+)?)\s*[kK]?"
    r"|\b(\d{2,3})\s*[kK]\b"
    r"|\b(\d{3}(?:,\d{3})+)\b"
)
_RANGE_RE = re.compile(
    r"(?:\$|USD\s*)?(\d{2,3}(?:,\d{3})*|\d{2,3}\s*[kK])\s*[-–—to]+\s*"
    r"(?:\$|USD\s*)?(\d{2,3}(?:,\d{3})*|\d{2,3}\s*[kK])",
    re.I,
)
_DEADLINE_RE = re.compile(
    r"(?:apply by|application deadline|applications? close|closes? on|deadline)\s*[:\-]?\s*"
    r"([A-Za-z]+\s+\d{1,2},?\s+\d{4}|\d{1,2}[/-]\d{1,2}[/-]\d{2,4}|\d{4}-\d{2}-\d{2})",
    re.I,
)
_GRAD_YEAR_RE = re.compile(
    r"(?:class of|graduat(?:e|ing|ion)|new\s+grad|recent\s+grad).*?(20[2-3]\d)",
    re.I,
)
_GRAD_YEARS_LOOSE = re.compile(r"\b(202[5-9]|203[0-2])\b")
_NEW_GRAD_RE = re.compile(
    r"\b(?:new\s+grad|university\s+grad|campus\s+hire|early\s+career|0-1\s*yoe|0–1\s*yoe)\b",
    re.I,
)


def _parse_money_token(raw: str) -> int | None:
    s = raw.strip().lower().replace(",", "").replace(" ", "")
    if not s:
        return None
    mult = 1000 if s.endswith("k") else 1
    if s.endswith("k"):
        s = s[:-1]
    try:
        val = float(s) * mult
    except ValueError:
        return None
    # Heuristic: bare 120–500 often means $120k–$500k in job posts
    if mult == 1 and 30 <= val <= 800:
        val *= 1000
    if val < 10_000 or val > 2_000_000:
        return None
    return int(val)


def parse_comp_usd(*texts: str | None) -> tuple[int | None, int | None, str | None]:
    """Return (min, max, label) from free-text compensation mentions."""
    blob = " ".join(t for t in texts if t)
    if not blob:
        return None, None, None
    m = _RANGE_RE.search(blob)
    if m:
        lo = _parse_money_token(m.group(1))
        hi = _parse_money_token(m.group(2))
        if lo and hi:
            return min(lo, hi), max(lo, hi), f"${min(lo, hi) // 1000}k–${max(lo, hi) // 1000}k"
    nums: list[int] = []
    for m in _COMP_RE.finditer(blob):
        token = next((g for g in m.groups() if g), None)
        if not token:
            continue
        n = _parse_money_token(token if "k" in m.group(0).lower() else token)
        if n:
            nums.append(n)
    if not nums:
        return None, None, None
    lo, hi = min(nums), max(nums)
    if lo == hi:
        return lo, hi, f"${lo // 1000}k"
    return lo, hi, f"${lo // 1000}k–${hi // 1000}k"


def company_prestige(name: str | None, domain: str | None = None) -> tuple[int, str]:
    """Return (score 0–100, label). Unknown companies get a mid/low default."""
    hay = f"{name or ''} {domain or ''}".lower()
    best = (40, "Other")
    for key, (score, label) in _COMPANY_TIER.items():
        if key in hay:
            if score > best[0]:
                best = (score, label)
    return best


def detect_grad_years(*texts: str | None) -> list[int]:
    blob = " ".join(t for t in texts if t)
    years: list[int] = []
    for m in _GRAD_YEAR_RE.finditer(blob):
        years.append(int(m.group(1)))
    if not years:
        # Only trust loose years near new-grad language
        if _NEW_GRAD_RE.search(blob):
            years = [int(y) for y in _GRAD_YEARS_LOOSE.findall(blob)]
    return sorted(set(years))


def parse_deadline_iso(*texts: str | None) -> str | None:
    blob = " ".join(t for t in texts if t)
    m = _DEADLINE_RE.search(blob or "")
    if not m:
        return None
    raw = m.group(1).strip()
    for fmt in ("%Y-%m-%d", "%m/%d/%Y", "%m/%d/%y", "%B %d, %Y", "%B %d %Y", "%b %d, %Y", "%b %d %Y"):
        try:
            dt = datetime.strptime(raw.replace("  ", " "), fmt).replace(tzinfo=timezone.utc)
            return dt.date().isoformat()
        except ValueError:
            continue
    return None


def job_rank_signals(job: Job) -> dict[str, Any]:
    """Compact sort/filter fields for GET /api/jobs (and detail)."""
    raw = job.raw_payload or {}
    scout = raw.get("scout") if isinstance(raw.get("scout"), dict) else {}
    evaluation = raw.get("evaluation") if isinstance(raw.get("evaluation"), dict) else {}
    ms = evaluation.get("machine_summary") if isinstance(evaluation.get("machine_summary"), dict) else {}
    llm = raw.get("llm_enrich") if isinstance(raw.get("llm_enrich"), dict) else {}
    company = job.company
    company_name = company.name if company else None
    domain = company.domain if company else None

    desc = (job.description or "")[:8000]
    advertised = str(ms.get("advertised_comp") or llm.get("advertised_comp") or scout.get("salary") or "")
    comp_lo, comp_hi, comp_label = parse_comp_usd(advertised, desc[:2000])

    deadline = (
        parse_deadline_iso(str(llm.get("apply_deadline") or ""), str(scout.get("deadline") or ""), desc[:3000])
        or None
    )
    # Follow-up due dates as soft "next action" deadline
    followups = raw.get("followups") if isinstance(raw.get("followups"), dict) else {}
    items = followups.get("items") if isinstance(followups.get("items"), list) else []
    due_dates = sorted(
        str(i.get("due_at"))[:10]
        for i in items
        if isinstance(i, dict) and i.get("due_at") and str(i.get("status") or "") != "done"
    )
    next_followup = due_dates[0] if due_dates else None

    grad_years = detect_grad_years(
        str(llm.get("grad_years") or ""),
        str(ms.get("work_auth") or ""),
        job.title or "",
        desc[:3000],
    )
    new_grad = bool(_NEW_GRAD_RE.search(f"{job.title or ''} {desc[:1500]}")) or bool(grad_years)

    resume = best_resume_report(raw)
    relevance = scout.get("relevance_score")
    if relevance is None:
        relevance = resume.get("match_score")
    try:
        relevance_n = int(relevance) if relevance is not None else None
    except (TypeError, ValueError):
        relevance_n = None

    tier_score, tier_label = company_prestige(company_name, domain)
    meta = company.metadata_json if company and isinstance(company.metadata_json, dict) else {}
    company_group = str(meta.get("group") or "").strip() or None
    # "radar" = startups the company radar discovered from job boards and funding news.
    startup_target = company_group in {"forbes_30u30", "startup", "radar"}

    from openrole.tools.posting_dates import freshness_meta

    fresh = freshness_meta(job.posted_at)
    repost_count = scout.get("repost_count")
    try:
        repost_n = int(repost_count) if repost_count is not None else None
    except (TypeError, ValueError):
        repost_n = None

    return {
        "comp_min_usd": comp_lo,
        "comp_max_usd": comp_hi,
        "comp_label": comp_label or (advertised.strip() or None),
        "apply_deadline": deadline,
        "next_followup_due": next_followup,
        "posted_at": job.posted_at.isoformat() if job.posted_at else None,
        "age_days": fresh.get("age_days"),
        "date_confidence": fresh.get("date_confidence"),
        "date_unknown": bool(fresh.get("date_unknown")),
        "repost_count": repost_n,
        "grad_years": grad_years,
        "new_grad_friendly": new_grad,
        "relevance": relevance_n,
        "company_tier": tier_score,
        "company_tier_label": tier_label,
        "company_group": company_group,
        "startup_target": startup_target,
    }
