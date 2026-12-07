"""The API says when it is serving older code, and restarts only when nothing would be cut off."""

from __future__ import annotations

from fastapi.testclient import TestClient


def test_health_reports_files_changed_since_startup(monkeypatch):
    from openrole.api import build_info

    fresh = build_info.build_status()
    assert fresh["stale"] is False and fresh["changed_count"] == 0
    snap = dict(build_info._START_SNAPSHOT)
    name = "agents/voice.py"
    mtime, size = snap[name]
    snap[name] = (mtime - 10**9, size)  # pretend the file was edited after startup
    monkeypatch.setattr(build_info, "_START_SNAPSHOT", snap)
    status = build_info.build_status()
    assert status["stale"] is True and status["changed_files"] == [name] and status["changed_at"]
    assert status["code_at_start"] == build_info.CODE_AT_START


def test_restart_refuses_while_work_is_running(monkeypatch):
    from openrole.api import build_info
    from openrole.api.main import app
    from openrole.api.pipeline_run_store import finish_run, start_run

    started = []
    monkeypatch.setattr(build_info, "restart_detached", lambda: started.append(True))
    client = TestClient(app)
    assert "build" in client.get("/api/health").json()

    start_run("job-1", step="prepare", company="Acme")
    try:
        res = client.post("/api/admin/restart")
        assert res.status_code == 409 and "Acme" in res.json()["detail"] and not started
    finally:
        finish_run("job-1")
    res = client.post("/api/admin/restart")
    assert res.status_code == 200 and res.json() == {"restarting": True, "interrupted": []} and started == [True]
