"""Scout fit model: does this posting fit the candidate? (0-100, explainable).

Replaces the token-overlap relevance score, which was a coin flip against the
LLM evaluations stored in the DB (AUC 0.50: any long JD saturated at 80-95).
This model encodes what actually decides fit for the candidate: level
(new grad / early career vs senior), role family, domain strengths and weak
domains, and requirements that cannot be met (PhD, clearance/citizenship,
non-US location, years of experience). Weights live in config/scout_fit.yml.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

from openrole.config import _REPO_ROOT, get_settings
from openrole.schemas.job import ParsedJob

_CONFIG_PATH = _REPO_ROOT / "config" / "scout_fit.yml"


@dataclass
class FitResult:
    score: int
    family: str | None = None
    reasons: list[str] = field(default_factory=list)
    reject_reason: str | None = None

    @property
    def rejected(self) -> bool:
        return self.reject_reason is not None


@lru_cache(maxsize=4)
def _load_config(path_str: str, mtime: float) -> dict[str, Any]:
    return yaml.safe_load(Path(path_str).read_text(encoding="utf-8")) or {}


def fit_config() -> dict[str, Any]:
    path = _CONFIG_PATH
    try:
        return _load_config(str(path), path.stat().st_mtime)
    except FileNotFoundError:
        return {}


_WORD_RE = re.compile(r"^[a-z0-9]+$")


@lru_cache(maxsize=4096)
def _term_re(term: str) -> re.Pattern[str]:
    t = term.lower()
    if _WORD_RE.match(t.strip()):
        return re.compile(rf"\b{re.escape(t.strip())}\b")
    return re.compile(re.escape(t))


def _has(text: str, term: str) -> bool:
    return bool(_term_re(term).search(text))


def _hits(text: str, terms: list[str]) -> list[str]:
    return [t for t in terms if t and _has(text, t)]


def score_fit(parsed: ParsedJob, *, candidate_years: float | None = None) -> FitResult:
    cfg = fit_config()
    settings = get_settings()
    title = f" {(parsed.title or '').lower()} "
    desc = (parsed.description or "").lower()
    locs = " | ".join(parsed.locations or []).lower()
    level = cfg.get("level") or {}

    # --- Hard rejects -----------------------------------------------------------
    # "Member of Technical Staff" is the startup word for engineer, not a Staff level.
    level_title = title.replace("technical staff", "technical team")
    senior = _hits(level_title, level.get("reject_title") or [])
    if senior:
        return FitResult(0, reject_reason=f"level: title says '{senior[0].strip()}'")

    hard = cfg.get("hard_reject") or {}
    phd = _hits(desc, hard.get("phd_required") or [])
    if phd:
        return FitResult(0, reject_reason="requires a PhD")
    non_us = _hits(desc + " " + locs, hard.get("non_us_only") or [])
    if non_us:
        return FitResult(0, reject_reason=f"location: {non_us[0]}")

    loc_cfg = cfg.get("location") or {}
    title_foreign = _hits(title, loc_cfg.get("foreign_markers") or [])
    if title_foreign and not _hits(title + " " + locs, loc_cfg.get("us_markers") or []):
        return FitResult(0, reject_reason=f"location outside the US ({title_foreign[0]})")
    if locs.strip():
        foreign = _hits(locs, loc_cfg.get("foreign_markers") or [])
        us = _hits(locs, loc_cfg.get("us_markers") or [])
        if foreign and not us:
            return FitResult(0, reject_reason=f"location outside the US ({foreign[0]})")

    from openrole.agents.job_evaluate import _CITIZENSHIP_REQUIRED

    if _CITIZENSHIP_REQUIRED.search(desc):
        return FitResult(0, reject_reason="requires US citizenship / clearance")

    from openrole.agents.experience_fit import experience_fit

    years = candidate_years
    if years is None:
        years = float(settings.candidate_years_experience or 2.0)
    fits, required, _ = experience_fit(
        job_text=desc,
        title=parsed.title or "",
        candidate_years=years,
        slack_years=float(settings.scout_experience_slack_years),
    )
    if not fits and required is not None:
        return FitResult(0, reject_reason=f"needs {required}+ years of experience")

    # --- Positive / negative signals --------------------------------------------
    reasons: list[str] = []
    score = 15
    family_name = None
    for name, spec in (cfg.get("families") or {}).items():
        if _hits(title, spec.get("match") or []):
            family_name = name
            score += int(spec.get("weight") or 0)
            reasons.append(f"role: {name.replace('_', ' ')}")
            break
    if family_name is None:
        # Family only from the description: weak signal.
        for name, spec in (cfg.get("families") or {}).items():
            if len(_hits(desc[:1500], spec.get("match") or [])) >= 2:
                family_name = name
                score += int(int(spec.get("weight") or 0) * 0.35)
                reasons.append(f"role (from description): {name.replace('_', ' ')}")
                break

    boosts = level.get("boost") or []
    if _hits(title, boosts):
        score += 20
        reasons.append("level: new grad / early career")
    elif _hits(desc[:4000], boosts):
        score += 8
        reasons.append("level: mentions early career")
    elif _hits(title, level.get("startup_title") or []):
        # Startups rarely write "new grad"; the hard checks above already ruled out
        # stated seniority, years, PhD and clearance, and Qualify scores the role next.
        score += int(level.get("startup_points") or 12)
        reasons.append("level: startup title")

    strengths = cfg.get("strengths") or {}
    s_hits = _hits(desc, strengths.get("terms") or [])
    if s_hits:
        score += min(int(strengths.get("cap") or 24), len(s_hits) * int(strengths.get("points_each") or 3))
        reasons.append("matches: " + ", ".join(s_hits[:5]))

    weak = cfg.get("weak_domains") or {}
    w_hits = _hits(desc + title, weak.get("terms") or [])
    if w_hits:
        score -= min(int(weak.get("cap") or 30), len(w_hits) * int(weak.get("points_each") or 6))
        reasons.append("off-target: " + ", ".join(w_hits[:4]))

    if len(desc) < 200:
        score -= 10
        reasons.append("thin description")

    employer_cfg = cfg.get("low_quality_employers") or {}
    company = f" {(parsed.company_name or '').lower()} "
    bad_employer = _hits(company, employer_cfg.get("match") or [])
    if bad_employer:
        score -= int(employer_cfg.get("penalty") or 25)
        reasons.append(f"staffing/aggregator employer ({bad_employer[0]})")

    return FitResult(max(0, min(100, score)), family=family_name, reasons=reasons)


def min_fit_score() -> int:
    return int((fit_config().get("min_fit") or 55))
