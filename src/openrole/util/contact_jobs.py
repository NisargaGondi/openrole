"""Track which job roles a company contact is linked to."""

from __future__ import annotations

from typing import Any


def contact_job_ids(meta: dict[str, Any] | None) -> list[str]:
    """All job IDs this contact was discovered for (primary + linked roles)."""
    meta = meta or {}
    ids: list[str] = []
    primary = meta.get("source_job_id")
    if primary:
        ids.append(str(primary))
    for jid in meta.get("source_job_ids") or []:
        s = str(jid)
        if s and s not in ids:
            ids.append(s)
    return ids


def contact_linked_to_job(meta: dict[str, Any] | None, job_id: str) -> bool:
    return str(job_id) in contact_job_ids(meta)


def link_contact_to_job_metadata(meta: dict[str, Any], job_id: str, *, discovery_run_id: str | None = None) -> dict[str, Any]:
    """Append a job role to contact metadata without dropping prior roles."""
    meta = dict(meta or {})
    job_id = str(job_id)
    ids = contact_job_ids(meta)
    if job_id not in ids:
        ids.append(job_id)
    meta["source_job_ids"] = ids
    meta["source_job_id"] = job_id
    if discovery_run_id:
        runs = dict(meta.get("job_discovery_runs") or {})
        runs[job_id] = discovery_run_id
        meta["job_discovery_runs"] = runs
    return meta
