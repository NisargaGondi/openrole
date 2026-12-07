"""Tests for background Path A rewrite worker."""

from unittest.mock import patch

from openrole.api.path_a_worker import get_path_a_rewrite_status, start_path_a_rewrite


def test_start_path_a_returns_running_without_blocking():
    with patch("openrole.api.path_a_worker._job_context", return_value=("Acme", "Engineer", True)), patch(
        "openrole.api.path_a_worker.is_running", return_value=False
    ), patch("openrole.api.path_a_worker.start_run"), patch(
        "openrole.api.path_a_worker.update_run_phase"
    ), patch("openrole.api.path_a_worker._mark_rewrite_status"), patch(
        "openrole.api.path_a_worker.act_log"
    ), patch("openrole.api.path_a_worker.threading.Thread") as mock_thread:
        mock_thread.return_value.start.side_effect = lambda: None
        out = start_path_a_rewrite("job-123")
    assert out["status"] == "running"
    assert out["job_id"] == "job-123"
    assert out.get("async") is True


def test_get_status_idle_when_unknown_job():
    with patch("openrole.api.path_a_worker.is_running", return_value=False), patch(
        "openrole.api.path_a_worker._threads", {}
    ), patch("openrole.api.path_a_worker._outcomes", {}), patch(
        "openrole.api.path_a_worker.session_scope"
    ) as mock_scope:
        session = mock_scope.return_value.__enter__.return_value
        session.get.return_value = None
        with patch("openrole.api.path_a_worker.get_job_with_company", return_value=None):
            out = get_path_a_rewrite_status("missing")
    assert out["status"] == "idle"
