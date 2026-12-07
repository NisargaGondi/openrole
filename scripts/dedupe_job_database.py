#!/usr/bin/env python3
"""Find and remove duplicate job rows (aggregator mirrors, same ATS posting, etc.)."""

from __future__ import annotations

import argparse
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select

from openrole.agents.scout_filter import is_listing_or_aggregate_url
from openrole.agents.scout_intelligence import (
    canonical_job_key,
    is_job_aggregator_url,
    record_duplicate_cluster,
    title_company_dedupe_key,
)
from openrole.agents.scout_merge import normalize_job_url
from openrole.db.models import Application, Job, JobStatus, Outreach
from openrole.db.repository import delete_job
from openrole.db.session import session_scope
from openrole.scrapers.url_detect import JobPlatform, detect_job_url

_STATUS_RANK = {
    JobStatus.OFFER: 100,
    JobStatus.INTERVIEWING: 95,
    JobStatus.ASSESSMENT: 90,
    JobStatus.APPLIED: 85,
    JobStatus.WAITLIST: 80,
    JobStatus.REVIEWING: 60,
    JobStatus.DISCOVERED: 40,
    JobStatus.REJECTED: 20,
    JobStatus.ARCHIVED: 10,
}

_PIPELINE = frozenset(
    {
        JobStatus.APPLIED,
        JobStatus.ASSESSMENT,
        JobStatus.INTERVIEWING,
        JobStatus.WAITLIST,
        JobStatus.OFFER,
    }
)


@dataclass
class JobRow:
    job: Job
    company: str
    url: str
    norm_url: str
    canon: str | None
    tc_key: str
    is_agg: bool
    is_listing: bool
    platform: JobPlatform
    outreach_count: int = 0
    app_count: int = 0
    scout_score: int = 0


@dataclass
class DedupePlan:
    keeper: JobRow
    drop: list[JobRow] = field(default_factory=list)
    reason: str = ""


def _linkedin_job_id(url: str) -> str | None:
    try:
        info = detect_job_url(url)
        if info.platform == JobPlatform.LINKEDIN and info.job_id:
            return info.job_id
    except Exception:
        pass
    return None


def _ats_canonical_strict(url: str) -> str | None:
    """ATS key only when platform exposes a stable posting id (not title fallback)."""
    ck = canonical_job_key(url)
    if not ck:
        return None
    if ck.startswith("role:"):
        return None
    return ck


def _distinct_employer_postings(a: JobRow, b: JobRow) -> bool:
    """True when both URLs look like distinct employer-owned posting pages."""
    def employer_posting(row: JobRow) -> bool:
        if row.is_agg or row.is_listing:
            return False
        if row.platform in (
            JobPlatform.GREENHOUSE,
            JobPlatform.LEVER,
            JobPlatform.ASHBY,
            JobPlatform.WORKDAY,
        ):
            return True
        url = row.url.lower()
        return any(
            frag in url
            for frag in (
                "careers.",
                "/careers/",
                "jobs.intuit.com",
                "metacareers.com",
                "stripe.com/jobs",
            )
        )

    if employer_posting(a) and employer_posting(b):
        return a.norm_url != b.norm_url
    return False


def _duplicate_reason(a: JobRow, b: JobRow) -> str | None:
    if a.norm_url and a.norm_url == b.norm_url:
        return "same_url"
    if a.canon and a.canon == b.canon:
        return "same_ats_posting"

    la, lb = _linkedin_job_id(a.url), _linkedin_job_id(b.url)
    if la and lb and la == lb:
        return "same_linkedin_id"

    if a.tc_key != "::" and a.tc_key == b.tc_key:
        if a.is_listing or b.is_listing:
            # Do not treat two distinct employer career/ATS postings as dupes.
            if _distinct_employer_postings(a, b):
                return None
            return "listing_mirror"
        if a.is_agg or b.is_agg:
            if _distinct_employer_postings(a, b):
                return None
            return "aggregator_mirror"
        if (
            a.platform == JobPlatform.LINKEDIN
            and b.platform == JobPlatform.LINKEDIN
            and "/jobs/view/" in a.url.lower()
            and "/jobs/view/" in b.url.lower()
        ):
            return "linkedin_same_role"
        if "handshake.com" in a.url.lower() and "handshake.com" in b.url.lower():
            # Different Handshake IDs at same title — often reposts; merge discovered only
            if a.job.status not in _PIPELINE and b.job.status not in _PIPELINE:
                return "handshake_same_title"
    return None


def _keeper_score(row: JobRow) -> tuple[int, int, int, int]:
    status = row.job.status or JobStatus.DISCOVERED
    rank = _STATUS_RANK.get(status, 0)
    url_bonus = 0
    if not row.is_agg and not row.is_listing:
        url_bonus += 50
    if row.platform in (
        JobPlatform.GREENHOUSE,
        JobPlatform.LEVER,
        JobPlatform.ASHBY,
        JobPlatform.WORKDAY,
    ):
        url_bonus += 30
    return (rank, url_bonus, row.scout_score, row.outreach_count + row.app_count * 5)


def _build_rows(session) -> list[JobRow]:
    from sqlalchemy.orm import joinedload

    jobs = list(session.scalars(select(Job).options(joinedload(Job.company))))
    outreach_counts: dict[str, int] = defaultdict(int)
    app_counts: dict[str, int] = defaultdict(int)
    for jid, cnt in session.execute(
        select(Outreach.job_id, Outreach.id).where(Outreach.job_id.isnot(None))
    ):
        if jid:
            outreach_counts[jid] += 1
    for jid, cnt in session.execute(
        select(Application.job_id, Application.id).where(Application.job_id.isnot(None))
    ):
        if jid:
            app_counts[jid] += 1

    rows: list[JobRow] = []
    for job in jobs:
        company = job.company.name if job.company else ""
        url = (job.source_url or job.apply_url or "").strip()
        scout = (job.raw_payload or {}).get("scout") or {}
        try:
            platform = detect_job_url(url).platform if url else JobPlatform.UNKNOWN
        except Exception:
            platform = JobPlatform.UNKNOWN
        rows.append(
            JobRow(
                job=job,
                company=company,
                url=url,
                norm_url=normalize_job_url(url),
                canon=_ats_canonical_strict(url),
                tc_key=title_company_dedupe_key(job.title or "", company),
                is_agg=is_job_aggregator_url(url),
                is_listing=is_listing_or_aggregate_url(url),
                platform=platform,
                outreach_count=outreach_counts.get(job.id, 0),
                app_count=app_counts.get(job.id, 0),
                scout_score=int(scout.get("relevance_score") or 0),
            )
        )
    return rows


def _cluster_rows(rows: list[JobRow]) -> list[list[JobRow]]:
    """Star clusters: each keeper only collects direct duplicates (no transitivity)."""
    assigned: set[str] = set()
    clusters: list[list[JobRow]] = []
    ordered = sorted(rows, key=_keeper_score, reverse=True)

    for keeper in ordered:
        if keeper.job.id in assigned:
            continue
        group = [keeper]
        assigned.add(keeper.job.id)
        for other in rows:
            if other.job.id in assigned:
                continue
            if _duplicate_reason(keeper, other):
                group.append(other)
                assigned.add(other.job.id)
        if len(group) > 1:
            clusters.append(group)
    return clusters


def _plan_for_cluster(group: list[JobRow]) -> DedupePlan | None:
    if len(group) < 2:
        return None
    ordered = sorted(group, key=_keeper_score, reverse=True)
    keeper = ordered[0]
    drop = ordered[1:]
    reasons = set()
    for d in drop:
        r = _duplicate_reason(keeper, d)
        if r:
            reasons.add(r)
    if not reasons:
        return None
    return DedupePlan(keeper=keeper, drop=drop, reason=",".join(sorted(reasons)))


def _merge_scout_meta(keeper: Job, dropped: Job) -> None:
    payload = dict(keeper.raw_payload or {})
    scout = dict(payload.get("scout") or {})
    other = dict((dropped.raw_payload or {}).get("scout") or {})
    sources = list(scout.get("sources") or [])
    if scout.get("source"):
        sources.append(str(scout["source"]))
    if other.get("source"):
        sources.append(str(other["source"]))
    sources.extend(other.get("sources") or [])
    sources = list(dict.fromkeys(s for s in sources if s))
    if sources:
        scout["sources"] = sources
    alt_urls = list(scout.get("duplicate_urls") or [])
    for url in (dropped.source_url, dropped.apply_url):
        if url and url not in alt_urls:
            alt_urls.append(url)
    if alt_urls:
        scout["duplicate_urls"] = alt_urls
    payload["scout"] = scout
    keeper.raw_payload = payload


def run_dedupe(*, apply: bool = False, dry_run: bool = True) -> dict[str, Any]:
    with session_scope() as session:
        rows = _build_rows(session)
        clusters = _cluster_rows(rows)
        plans: list[DedupePlan] = []
        for group in clusters:
            plan = _plan_for_cluster(group)
            if plan:
                plans.append(plan)

        summary: dict[str, Any] = {
            "total_jobs": len(rows),
            "clusters": len(plans),
            "to_delete": sum(len(p.drop) for p in plans),
            "keepers": len(plans),
            "applied": apply and not dry_run,
            "samples": [],
        }

        deleted = 0
        for plan in plans:
            k = plan.keeper
            sample = {
                "keeper": f"{k.job.id[:8]} | {k.company} | {k.job.title} | {k.url[:80]}",
                "reason": plan.reason,
                "drop_count": len(plan.drop),
                "drops": [
                    f"{d.job.id[:8]} | {d.job.status.value} | agg={d.is_agg} | {d.url[:70]}"
                    for d in plan.drop[:5]
                ],
            }
            if len(summary["samples"]) < 20:
                summary["samples"].append(sample)

            if dry_run or not apply:
                continue

            for dropped in plan.drop:
                _merge_scout_meta(plan.keeper.job, dropped.job)
                record_duplicate_cluster(
                    company=dropped.company,
                    title=dropped.job.title or "",
                    kept_url=plan.keeper.url,
                    dropped_urls=[dropped.url],
                    note=f"db_dedupe:{plan.reason}",
                )
                # Re-point outreach/apps before delete
                for outreach in session.scalars(
                    select(Outreach).where(Outreach.job_id == dropped.job.id)
                ):
                    outreach.job_id = plan.keeper.job.id
                for app in session.scalars(
                    select(Application).where(Application.job_id == dropped.job.id)
                ):
                    app.job_id = plan.keeper.job.id
                session.flush()

                delete_job(session, dropped.job.id)
                deleted += 1

        session.flush()
        summary["deleted"] = deleted

    if apply and not dry_run:
        try:
            from openrole.vault.export import export_scout_intelligence_note
            from openrole.vault.sync import trigger_vault_export

            export_scout_intelligence_note()
            trigger_vault_export(global_refresh=True, debounce=False)
        except Exception:
            pass

    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description="Dedupe OpenRole job database")
    parser.add_argument("--apply", action="store_true", help="Delete duplicate rows")
    args = parser.parse_args()
    summary = run_dedupe(apply=args.apply, dry_run=not args.apply)
    print(f"Total jobs: {summary['total_jobs']}")
    print(f"Duplicate clusters: {summary['clusters']}")
    print(f"Rows to delete: {summary['to_delete']}")
    if summary.get("deleted"):
        print(f"Deleted: {summary['deleted']}")
    for sample in summary.get("samples") or []:
        print(f"\nKEEP ({sample['reason']}): {sample['keeper']}")
        for line in sample["drops"]:
            print(f"  DROP: {line}")


if __name__ == "__main__":
    main()
