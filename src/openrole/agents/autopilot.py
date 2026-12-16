"""Autopilot: prepare the best open roles end to end, for human review.

For each selected role it runs the full pipeline (liveness, evaluation, people,
research, outreach drafts, resume tailoring, interview prep). Everything lands
as drafts. Nothing is sent, connected or submitted; the human approves each
send in the UI, exactly as before.

Selection: roles still in Discovered/Researching, posted recently, not
expired, not already prepared (no outreach drafts yet) and not running,
with an evaluation score >= AUTOPILOT_MIN_SCORE, or, if not evaluated yet, a
scout relevance >= AUTOPILOT_MIN_SCOUT_RELEVANCE. Unevaluated roles are
evaluated first and dropped right after evaluation if they score below the bar.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import exists, select

from openrole.agents.shortlist import assess_job_cached
from openrole.config import get_settings
from openrole.db.models import Job, JobStatus, Outreach
from openrole.db.session import session_scope
from openrole.schemas.pipeline import PipelineOptions

_ELIGIBLE_STATUSES = (JobStatus.DISCOVERED, JobStatus.REVIEWING)
# Titles written for graduating students ("Software Engineer, New Grad", "[2027] Software Engineer, Early Career").
EARLY_CAREER_TITLE = re.compile(
    r"\b(?:new[- ]?grad(?:uate)?s?|early[- ]career|university (?:grad(?:uate)?|hire)|college (?:grad(?:uate)?|hire)|"
    r"recent grad(?:uate)?s?|entry[- ]level|class of 20\d\d|20(?:26|27) (?:grad(?:uate)?s?|start))\b|"
    r"\[20(?:26|27)\]|\(20(?:26|27)\)|\b(?:associate|junior) (?:software|ml|machine learning|ai|security)\b",
    re.I,
)


def _score_of(job: Job) -> tuple[float | None, int | None]:
    raw = job.raw_payload or {}
    evaluation = raw.get("evaluation") if isinstance(raw.get("evaluation"), dict) else {}
    scout = raw.get("scout") if isinstance(raw.get("scout"), dict) else {}
    eval_score = evaluation.get("score")
    relevance = scout.get("relevance_score")
    try:
        eval_score = float(eval_score) if eval_score is not None else None
    except (TypeError, ValueError):
        eval_score = None
    try:
        relevance = int(relevance) if relevance is not None else None
    except (TypeError, ValueError):
        relevance = None
    return eval_score, relevance


def _as_utc(value: Any) -> datetime | None:
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    if not isinstance(value, datetime):
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _last_seen(job: Job) -> datetime:
    """Latest of saved, posted, last scout sighting and last liveness check (open)."""
    raw = job.raw_payload or {}
    scout = raw.get("scout") if isinstance(raw.get("scout"), dict) else {}
    liveness = raw.get("liveness") if isinstance(raw.get("liveness"), dict) else {}
    stamps = [job.created_at, job.posted_at, scout.get("last_seen_at")]
    if (liveness.get("status") or "") in {"active", "live", "open"}:
        stamps.append(liveness.get("checked_at"))
    seen = [s for s in (_as_utc(v) for v in stamps) if s is not None]
    return max(seen) if seen else datetime.min.replace(tzinfo=timezone.utc)


_PAST_STATUSES = (
    JobStatus.APPLIED, JobStatus.ASSESSMENT, JobStatus.INTERVIEWING, JobStatus.WAITLIST,
    JobStatus.OFFER, JobStatus.REJECTED,
)


def _role_key(company_id: str | None, title: str | None) -> str | None:
    """Company plus title without bracketed notes: "Research Engineer, Cybersecurity RL
    (Reinforcement Learning)" and "Research Engineer, Cybersecurity RL" are one role."""
    import re

    words = re.findall(r"[a-z0-9]+", re.sub(r"\([^)]*\)|\[[^\]]*\]", " ", (title or "").casefold()))
    return f"{company_id}::{' '.join(words)}" if company_id and words else None


def applied_role_keys(session) -> set[str]:
    """Roles already applied to (or decided), so a second saved copy is not prepared again."""
    rows = session.execute(select(Job.company_id, Job.title).where(Job.status.in_(_PAST_STATUSES))).all()
    return {key for company_id, title in rows if (key := _role_key(company_id, title))}


def select_candidates(
    *,
    limit: int | None = None,
    min_score: float | None = None,
    exclude_job_ids: set[str] | None = None,
    job_ids: list[str] | None = None,
    held: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Rank roles worth preparing next (does not start anything)."""
    from openrole.api.pipeline_retry import retry_options

    settings = get_settings()
    limit = int(limit or settings.autopilot_max_jobs)
    min_score = float(min_score if min_score is not None else settings.autopilot_min_score)
    min_relevance = int(settings.autopilot_min_scout_relevance)
    new_grad_slack = max(0, int(getattr(settings, "autopilot_new_grad_relevance_slack", 0) or 0))
    cutoff = datetime.now(timezone.utc) - timedelta(days=int(settings.autopilot_max_age_days))
    exclude = set(exclude_job_ids or ())

    has_drafts = exists().where(Outreach.job_id == Job.id)

    # Recency is "last seen open", not first-saved: a role saved from LinkedIn in
    # October that the scout still finds on the company's board today is fresh.
    query = (
        select(Job)
        .where(Job.status.in_(_ELIGIBLE_STATUSES), ~has_drafts)
        .order_by(Job.created_at.desc())
        .limit(2000)
    )
    if exclude:
        query = query.where(Job.id.not_in(exclude))
    if job_ids is not None:
        query = query.where(Job.id.in_(job_ids))
    picked: list[dict[str, Any]] = []
    with session_scope() as session:
        rows = session.scalars(query).all()
        applied_keys = applied_role_keys(session)
        for job in rows:
            raw = job.raw_payload or {}
            if _role_key(job.company_id, job.title) in applied_keys:
                continue
            if _last_seen(job) < cutoff:
                continue
            liveness = raw.get("liveness") if isinstance(raw.get("liveness"), dict) else {}
            if (liveness.get("status") or "") == "expired":
                continue
            evaluation = raw.get("evaluation") if isinstance(raw.get("evaluation"), dict) else {}
            if evaluation.get("hard_stops"):
                continue
            eval_score, relevance = _score_of(job)
            if eval_score is not None:
                if eval_score < min_score:
                    continue
                rank = eval_score
                reason = f"evaluated {eval_score:.1f}/5"
            elif relevance is not None and relevance >= min_relevance:
                rank = min_score + (relevance - min_relevance) / 100.0 - 0.05
                reason = f"scout relevance {relevance}/100 (will be evaluated first)"
            elif (relevance is not None and relevance >= min_relevance - new_grad_slack
                  and EARLY_CAREER_TITLE.search(job.title or "")):
                rank = min_score + (relevance - min_relevance) / 100.0 - 0.05
                reason = f"new-grad role, scout relevance {relevance}/100 (will be evaluated first)"
            else:
                continue
            assessment = assess_job_cached(job, raw)
            record = {
                "job_id": job.id,
                "company": job.company.name if job.company else None,
                "title": job.title,
                "eval_score": eval_score,
                "scout_relevance": relevance,
                "reason": reason,
                "shortlist": assessment.to_dict(),
                "_rank": rank,
                "_created": job.created_at.isoformat() if job.created_at else "",
            }
            if retry_options(job, raw.get("pipeline_attempt") or {}) is not None:
                if held is not None:
                    record["reason"] = "Preparation needs a retry."
                    held.append(record)
                continue
            if assessment.status == "shortlist":
                picked.append(record)
            elif held is not None:
                held.append(record)
    picked.sort(key=lambda r: (r["_rank"], r["_created"]), reverse=True)
    if held is not None:
        held.sort(key=lambda r: (r["_rank"], r["_created"]), reverse=True)
    for row in picked + (held or []):
        row.pop("_rank", None)
        row.pop("_created", None)
    return picked[:limit]


def autopilot_options(*, min_score: float | None = None) -> PipelineOptions:
    settings = get_settings()
    return PipelineOptions.full_run().model_copy(
        update={
            "min_eval_score": float(
                min_score if min_score is not None else settings.autopilot_min_score
            ),
            "run_application_prep": True,
            "require_shortlist": True,
        }
    )


def run_autopilot(
    *, limit: int | None = None, min_score: float | None = None, job_ids: list[str] | None = None
) -> dict[str, Any]:
    """Queue full pipelines for the top candidates (bounded by PIPELINE_MAX_CONCURRENT)."""
    from openrole.api.activity_store import log as act_log
    from openrole.api.pipeline_worker import ensure_pipeline_thread, queued_or_running_job_ids

    running = set(queued_or_running_job_ids())
    candidates = select_candidates(
        limit=limit, min_score=min_score, exclude_job_ids=running, job_ids=job_ids
    )
    opts = autopilot_options(min_score=min_score)
    for row in candidates:
        ensure_pipeline_thread(
            row["job_id"],
            opts,
            step="pipeline",
            company=row.get("company"),
            role=row.get("title"),
        )
    if candidates:
        act_log(
            f"Autopilot queued {len(candidates)} role(s): "
            + ", ".join(f"{r.get('company')} · {r.get('title')}" for r in candidates[:4])
            + (" …" if len(candidates) > 4 else ""),
            icon="sparkles",
        )
        from openrole.notifications import notify

        notify("autopilot_started", f"Autopilot is preparing {len(candidates)} role(s)",
               ", ".join(f"{r.get('company')} · {r.get('title')}" for r in candidates[:6]),
               link="/jobs")
    else:
        act_log("Autopilot: no new roles meet the bar right now", icon="dot")
    return {
        "queued": candidates,
        "already_running": sorted(running),
        "max_concurrent": int(get_settings().pipeline_max_concurrent),
        "min_score": float(min_score if min_score is not None else get_settings().autopilot_min_score),
    }
