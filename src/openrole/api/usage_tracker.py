"""Persist API usage and cost estimates per pipeline run / job."""

from __future__ import annotations

import logging
import queue
import threading
import time

from sqlalchemy import select
from sqlalchemy.exc import OperationalError

from openrole.api.usage_store import cost_for_service, detect_services_in_message
from openrole.db.models import Job, UsageEvent
from openrole.db.session import session_scope

logger = logging.getLogger(__name__)


_USAGE_QUEUE: "queue.Queue[dict]" = queue.Queue()
_WRITER_LOCK = threading.Lock()
_WRITER_STARTED = False

# Services whose real API calls are recorded at the HTTP call site
# (tools/web_search.py, tools/apollo_client.py). Log-line heuristics for these
# used to bill phrases such as "Apollo not configured — Tavily only" as paid
# calls to both services, inflating the cost dashboard.
_RECORDED_AT_CALL_SITE = frozenset({"tavily", "apollo"})


def _ensure_writer() -> None:
    global _WRITER_STARTED
    if _WRITER_STARTED:
        return
    with _WRITER_LOCK:
        if _WRITER_STARTED:
            return
        thread = threading.Thread(target=_writer_loop, name="usage-writer", daemon=True)
        thread.start()
        _WRITER_STARTED = True


def _writer_loop() -> None:
    while True:
        first = _USAGE_QUEUE.get()
        batch = [first]
        deadline = time.monotonic() + 0.5
        while len(batch) < 200:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            try:
                batch.append(_USAGE_QUEUE.get(timeout=remaining))
            except queue.Empty:
                break
        _write_batch(batch)


def _write_batch(batch: list[dict]) -> None:
    try:
        with session_scope() as session:
            for row in batch:
                session.add(UsageEvent(**row))
    except OperationalError as exc:
        # Never block pipelines when SQLite is locked or read-only.
        logger.warning("usage tracking skipped (db write failed): %s", exc)
    except Exception as exc:  # noqa: BLE001
        logger.warning("usage tracking skipped: %s", exc)


def flush_usage(timeout_s: float = 2.0) -> None:
    """Best-effort wait for queued usage rows (tests / shutdown)."""
    deadline = time.monotonic() + timeout_s
    while not _USAGE_QUEUE.empty() and time.monotonic() < deadline:
        time.sleep(0.05)


def record_usage(
    *,
    service: str,
    calls: int = 1,
    job_id: str | None = None,
    company: str | None = None,
    pipeline_step: str | None = None,
    detail: str | None = None,
) -> None:
    """Queue one usage row; a background thread batches the SQLite writes.

    Previously every LLM call and log line did its own synchronous SQLite
    transaction, which serialized parallel workers on the database lock.
    """
    rate = cost_for_service(service)
    _USAGE_QUEUE.put(
        {
            "job_id": job_id,
            "company": company,
            "pipeline_step": pipeline_step,
            "service": service,
            "calls": calls,
            "est_cost_usd": round(calls * rate, 6),
            "detail": (detail or "")[:2000] or None,
        }
    )
    _ensure_writer()


def record_api_call(service: str, *, detail: str | None = None, calls: int = 1) -> None:
    """Record a real external API request, attributed to the active job context."""
    try:
        from openrole.llm.tracking import current_usage_context

        ctx = current_usage_context()
    except Exception:  # noqa: BLE001
        ctx = {}
    record_usage(
        service=service,
        calls=calls,
        job_id=ctx.get("job_id"),
        company=ctx.get("company"),
        pipeline_step=ctx.get("pipeline_step"),
        detail=detail or ctx.get("detail"),
    )


def record_from_log_line(
    message: str,
    *,
    job_id: str | None = None,
    company: str | None = None,
    pipeline_step: str | None = None,
) -> None:
    for service, calls in detect_services_in_message(message).items():
        if service in _RECORDED_AT_CALL_SITE:
            continue
        record_usage(
            service=service,
            calls=calls,
            job_id=job_id,
            company=company,
            pipeline_step=pipeline_step,
            detail=message[:500],
        )


def usage_summary_persisted() -> dict:
    """Spend across every tracked call (not just the latest ones), plus the last 30 days."""
    from datetime import datetime, timedelta, timezone

    from sqlalchemy import func

    with session_scope() as session:
        rows = list(session.scalars(select(UsageEvent).order_by(UsageEvent.created_at.desc()).limit(40)))
        if not rows:
            return _empty_summary()

        services = [
            {"key": svc, "calls": int(calls or 0), "est_cost_usd": round(float(cost or 0.0), 6),
             "rate_usd": cost_for_service(svc)}
            for svc, calls, cost in session.execute(
                select(UsageEvent.service, func.sum(UsageEvent.calls), func.sum(UsageEvent.est_cost_usd))
                .group_by(UsageEvent.service)
            )
        ]
        services.sort(key=lambda x: x["key"])
        event_count, first_at = session.execute(
            select(func.count(UsageEvent.id), func.min(UsageEvent.created_at))
        ).one()
        since = datetime.now(timezone.utc) - timedelta(days=30)
        last_30 = session.scalar(
            select(func.sum(UsageEvent.est_cost_usd)).where(UsageEvent.created_at >= since.replace(tzinfo=None))
        ) or 0.0

        top_jobs = session.execute(
            select(UsageEvent.job_id, func.sum(UsageEvent.est_cost_usd).label("cost"), func.sum(UsageEvent.calls))
            .where(UsageEvent.job_id.is_not(None))
            .group_by(UsageEvent.job_id)
            .order_by(func.sum(UsageEvent.est_cost_usd).desc())
            .limit(30)
        ).all()
        by_job: dict[str, dict] = {
            jid: {"job_id": jid, "company": None, "total_cost_usd": round(float(cost or 0.0), 6),
                  "total_calls": int(calls or 0), "steps": {}, "services": {}}
            for jid, cost, calls in top_jobs
        }
        if by_job:
            for jid, step, svc, company, cost, calls in session.execute(
                select(UsageEvent.job_id, UsageEvent.pipeline_step, UsageEvent.service, func.max(UsageEvent.company),
                       func.sum(UsageEvent.est_cost_usd), func.sum(UsageEvent.calls))
                .where(UsageEvent.job_id.in_(list(by_job)))
                .group_by(UsageEvent.job_id, UsageEvent.pipeline_step, UsageEvent.service)
            ):
                jb = by_job[jid]
                key = step or "other"
                jb["steps"][key] = round(jb["steps"].get(key, 0.0) + float(cost or 0.0), 6)
                jb["services"][svc] = jb["services"].get(svc, 0) + int(calls or 0)
                if company and not jb["company"]:
                    jb["company"] = company
            for job in session.scalars(select(Job).where(Job.id.in_(list(by_job)))).all():
                by_job[job.id]["job_title"] = job.title

        return {
            "services": services,
            "total_est_cost_usd": round(sum(s["est_cost_usd"] for s in services), 4),
            "last_30_days_usd": round(float(last_30), 4),
            "event_count": int(event_count or 0),
            "since": first_at.isoformat() if first_at else None,
            "by_job": sorted(by_job.values(), key=lambda x: x["total_cost_usd"], reverse=True),
            "recent": [
                {
                    "service": r.service,
                    "calls": r.calls,
                    "est_cost_usd": r.est_cost_usd,
                    "job_id": r.job_id,
                    "company": r.company,
                    "pipeline_step": r.pipeline_step,
                    "detail": r.detail,
                    "created_at": r.created_at.isoformat() if r.created_at else None,
                }
                for r in rows
            ],
        }


def _empty_summary() -> dict:
    from openrole.config import get_settings

    services = [
        {"key": k, "calls": 0, "est_cost_usd": 0.0, "rate_usd": cost_for_service(k)}
        for k in (
            "tavily",
            "apollo",
            "jobspy",
            "handshake",
            "careershift",
            "notion",
        )
    ]
    for _role, model_id in get_settings().llm_models_summary().items():
        if _role == "provider":
            continue
        key = f"llm/{model_id}"
        services.append(
            {"key": key, "calls": 0, "est_cost_usd": 0.0, "rate_usd": cost_for_service(key)}
        )
    return {
        "services": services,
        "total_est_cost_usd": 0.0,
        "event_count": 0,
        "by_job": [],
        "recent": [],
    }
