"""Debounced auto-sync hooks: SQLite → Obsidian vault."""

from __future__ import annotations

import logging
import threading

from openrole.config import get_settings

logger = logging.getLogger(__name__)

_lock = threading.Lock()
_pending_jobs: set[str] = set()
_pending_companies: set[str] = set()
_pending_contacts: set[str] = set()
_pending_global: bool = False
_timer: threading.Timer | None = None
_DEBOUNCE_SECONDS = 3.0


def vault_sync_enabled() -> bool:
    settings = get_settings()
    return bool(getattr(settings, "obsidian_vault_sync", True))


def trigger_vault_export(
    *,
    job_id: str | None = None,
    company_id: str | None = None,
    contact_id: str | None = None,
    full: bool = False,
    global_refresh: bool = False,
    debounce: bool = True,
) -> None:
    """Schedule a vault export after key pipeline events (non-blocking)."""
    if not vault_sync_enabled():
        return

    if full:
        _run_export(full=True)
        return

    with _lock:
        if job_id:
            _pending_jobs.add(job_id)
        if company_id:
            _pending_companies.add(company_id)
        if contact_id:
            _pending_contacts.add(contact_id)
        if global_refresh:
            global _pending_global
            _pending_global = True
        if not debounce:
            _flush_locked()
            return
        global _timer
        if _timer is not None:
            _timer.cancel()
        _timer = threading.Timer(_DEBOUNCE_SECONDS, _flush_timer)
        _timer.daemon = True
        _timer.start()


def _flush_timer() -> None:
    with _lock:
        _flush_locked()


def _flush_locked() -> None:
    global _timer, _pending_global
    job_ids = list(_pending_jobs)
    company_ids = list(_pending_companies)
    contact_ids = list(_pending_contacts)
    global_refresh = _pending_global
    _pending_jobs.clear()
    _pending_companies.clear()
    _pending_contacts.clear()
    _pending_global = False
    _timer = None

    if not job_ids and not company_ids and not contact_ids and not global_refresh:
        return

    def _run() -> None:
        try:
            from openrole.vault.export import VaultExporter
            from openrole.vault.phase4_export import Phase4Exporter

            exporter = VaultExporter()
            p4 = Phase4Exporter(exporter)
            if global_refresh:
                exporter.export_profile()
                exporter.export_scout_runs()
                exporter.export_resumes()
            for jid in job_ids:
                try:
                    exporter.export_job(jid)
                except Exception as exc:  # noqa: BLE001
                    logger.warning("vault export failed for job %s: %s", jid, exc)
            for cid in company_ids:
                try:
                    exporter.export_company_by_id(cid)
                except Exception as exc:  # noqa: BLE001
                    logger.warning("vault export failed for company %s: %s", cid, exc)
            for cid in contact_ids:
                try:
                    p4.export_contact_by_id(cid)
                except Exception as exc:  # noqa: BLE001
                    logger.warning("vault export failed for contact %s: %s", cid, exc)
            for jid in job_ids:
                try:
                    p4.export_outreach_for_job(jid)
                except Exception as exc:  # noqa: BLE001
                    logger.warning("vault outreach export failed for job %s: %s", jid, exc)
            if job_ids or global_refresh:
                exporter.export_active_pipeline()
                exporter.export_jobs_dashboard()
            exporter.manifest.save()
        except Exception as exc:  # noqa: BLE001
            logger.warning("vault auto-sync failed: %s", exc)

    threading.Thread(target=_run, daemon=True).start()


def _run_export(*, full: bool) -> None:
    def _run() -> None:
        try:
            from openrole.vault.export import VaultExporter

            exporter = VaultExporter()
            if full:
                exporter.export_all()
            else:
                exporter.export_profile()
                exporter.export_scout_runs()
                exporter.export_active_pipeline()
                exporter.export_jobs_dashboard()
            exporter.manifest.save()
        except Exception as exc:  # noqa: BLE001
            logger.warning("vault full sync failed: %s", exc)

    threading.Thread(target=_run, daemon=True).start()


def after_repository_save(
    *,
    job_id: str | None = None,
    company_id: str | None = None,
    contact_id: str | None = None,
) -> None:
    """Hook for repository save_* functions."""
    trigger_vault_export(job_id=job_id, company_id=company_id, contact_id=contact_id)
