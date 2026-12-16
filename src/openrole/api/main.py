"""OpenRole FastAPI application."""

from __future__ import annotations

import os
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from openrole.api.routes import (
    activity,
    apply_assist,
    autopilot,
    outreach_queue,
    career_ops,
    contacts,
    dashboard,
    integrations,
    interview_followup,
    jobs,
    network,
    pipeline,
    scout,
    settings,
    inbox,
    daily,
    notifications,
)
from openrole.api import build_info as _build_info  # noqa: F401 - fingerprints the code this process started with
from openrole.db.session import init_db


@asynccontextmanager
async def lifespan(_app: FastAPI):
    from openrole.scrapers.handshake_client import sanitize_playwright_browsers_path

    sanitize_playwright_browsers_path()
    init_db()
    _start_recovery()
    _start_warmup()
    yield


def _start_warmup() -> None:
    """Fill the shortlist cache in the background so the first Jobs and Signal
    loads after a restart are not 5-8 s (each role's checks run once, then cached)."""
    import threading

    def run() -> None:
        import logging
        import time

        from sqlalchemy import select

        from openrole.agents.shortlist import assess_job_cached
        from openrole.db.models import Job
        from openrole.db.session import session_scope

        time.sleep(1)
        try:
            with session_scope() as session:
                for job in session.scalars(select(Job)):
                    assess_job_cached(job)
        except Exception:  # noqa: BLE001 - a warm-up must never stop the API
            logging.getLogger(__name__).exception("cache warm-up failed")

    if os.environ.get("OPENROLE_SKIP_RECOVERY") != "1":  # tests set this: no background threads
        threading.Thread(target=run, name="cache-warmup", daemon=True).start()


def _start_recovery() -> None:
    """Resume preparations the last restart cut off, off the startup path."""
    import threading

    from openrole.config import get_settings

    def run() -> None:
        import logging
        import time

        from openrole.api.pipeline_recovery import recover_on_startup

        time.sleep(3)
        try:
            out = recover_on_startup(resume=bool(get_settings().pipeline_auto_resume))
            if out["resumed"] or out["left"]:
                logging.getLogger(__name__).info("restart recovery: %s", out)
        except Exception:  # noqa: BLE001 - recovery must never stop the API
            logging.getLogger(__name__).exception("restart recovery failed")

    if os.environ.get("OPENROLE_SKIP_RECOVERY") != "1":
        threading.Thread(target=run, name="restart-recovery", daemon=True).start()


app = FastAPI(title="OpenRole API", version="0.2.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000", "http://127.0.0.1:3000"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(dashboard.router, prefix="/api")
app.include_router(jobs.router, prefix="/api")
app.include_router(contacts.router, prefix="/api")
app.include_router(integrations.router, prefix="/api")
app.include_router(network.router, prefix="/api")
app.include_router(scout.router, prefix="/api")
app.include_router(pipeline.router, prefix="/api")
app.include_router(settings.router, prefix="/api")
app.include_router(career_ops.router, prefix="/api")
app.include_router(apply_assist.router, prefix="/api")
app.include_router(interview_followup.router, prefix="/api")
app.include_router(activity.router, prefix="/api")
app.include_router(autopilot.router, prefix="/api")
app.include_router(outreach_queue.router, prefix="/api")
app.include_router(inbox.router, prefix="/api")
app.include_router(daily.router, prefix="/api")
app.include_router(notifications.router, prefix="/api")


@app.get("/api/health")
def health() -> dict:
    from openrole.api.build_info import build_status

    return {
        "ok": True,
        "service": "openrole-api",
        "features": ["reviewed_application_fill", "employer_verified_shortlist", "preparation_retry",
                     "build_status", "reply_drafts"],
        "build": build_status(),
    }


@app.middleware("http")
async def _track_long_requests(request, call_next):
    """Count long POSTs so a restart waits for them (see busy_reasons)."""
    from openrole.api.build_info import request_label, track_request, untrack_request

    label = request_label(request.method, request.url.path)
    if label is None:
        return await call_next(request)
    token = track_request(label)
    try:
        return await call_next(request)
    finally:
        untrack_request(token)


@app.post("/api/admin/restart")
def restart_api(force: bool = False) -> dict:
    """Restart the API to load new code; refuses while background work would be cut off."""
    from fastapi import HTTPException

    from openrole.api.build_info import busy_reasons, restart_detached

    busy = busy_reasons()
    if busy and not force:
        raise HTTPException(409, "Still running: " + ", ".join(busy) + ". Try again when it finishes.")
    restart_detached()
    return {"restarting": True, "interrupted": busy}
