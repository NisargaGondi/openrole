"""Shared resume-variant selection for apply / Path A flows."""

from __future__ import annotations

from typing import Any


def _normalize_label(label: str | None) -> str:
    return (label or "").strip()


def _matches_label(key: str, report: dict[str, Any], resume_label: str) -> bool:
    label = _normalize_label(str(report.get("resume_label") or key))
    wanted = _normalize_label(resume_label)
    if not wanted:
        return False
    return label == wanted or key == wanted or label.endswith(wanted) or wanted.endswith(label)


def select_strongest_analysis(
    analyses: dict[str, Any],
    resume_label: str | None = None,
    *,
    prefer_label: bool = False,
) -> dict[str, Any] | None:
    """Pick the base resume analysis for tailoring.

    Default (prefer_label=False): highest match_score wins after reanalyze.
    When prefer_label=True and resume_label is set: honor explicit user choice.
    """
    if not analyses:
        return None

    if prefer_label and resume_label:
        for key, report in analyses.items():
            if not isinstance(report, dict):
                continue
            if _matches_label(str(key), report, resume_label):
                label = report.get("resume_label") or key
                return {**report, "resume_label": label}

    best: dict[str, Any] | None = None
    best_score = -1
    for key, report in analyses.items():
        if not isinstance(report, dict):
            continue
        score = int(report.get("match_score") or 0)
        label = report.get("resume_label") or key
        if score > best_score:
            best_score = score
            best = {**report, "resume_label": label}
    return best
