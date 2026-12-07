"""Re-check where web-search contacts actually work, before any draft goes out.

Contacts found by LinkedIn web search were kept on a keyword match, so drafts
went to people at other companies (an Amazon MTS and a UPenn researcher for
Cognition, at guessed @cognition.ai addresses). New runs keep the search
result text and check it; this script does the same for contacts that already
have drafts waiting in the Send queue.

    python scripts/reverify_contact_employers.py            # dry run: counts + samples
    python scripts/reverify_contact_employers.py --apply    # store verdicts on contacts

One basic Tavily search per contact. Directory contacts (CareerShift, Apollo)
are skipped. Nothing is sent or deleted: excluded contacts just stop showing in
the Send queue (their drafts stay in the DB).
"""

from __future__ import annotations

import argparse
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from sqlalchemy import select  # noqa: E402

from openrole.agents.employment_verify import (  # noqa: E402
    STATUS_CURRENT,
    STATUS_DEPARTED,
    STATUS_UNVERIFIED,
    affiliation_from_evidence,
)
from openrole.db.models import Company, Contact, Job, JobStatus, Outreach, OutreachStatus  # noqa: E402
from openrole.db.session import session_scope  # noqa: E402
from openrole.tools.web_search import search_web  # noqa: E402
from openrole.util.parallel import parallel_map  # noqa: E402

_ACTIVE = (JobStatus.DISCOVERED, JobStatus.REVIEWING, JobStatus.APPLIED, JobStatus.ASSESSMENT, JobStatus.INTERVIEWING)


def _slug(url: str | None) -> str:
    return (url or "").rstrip("/").split("/in/")[-1].split("?")[0].lower()


def _evidence(name: str, company: str, linkedin_url: str | None) -> str | None:
    slug = _slug(linkedin_url)
    for query in ([linkedin_url] if linkedin_url else []) + [f'"{name}" "{company}" site:linkedin.com/in']:
        try:
            rows = search_web(query, max_results=5, search_depth="basic") or []
        except Exception:  # noqa: BLE001
            continue
        for row in rows:
            url = str(row.get("url") or "")
            if slug and _slug(url) != slug:
                continue
            if not slug and "linkedin.com/in/" not in url:
                continue
            text = " | ".join(str(p) for p in (row.get("title"), row.get("content")) if p)
            if text:
                return text[:600]
    return None


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--include-checked", action="store_true", help="re-check contacts that already have a verdict")
    args = ap.parse_args()

    with session_scope() as session:
        rows = session.execute(
            select(Contact.id, Contact.full_name, Contact.linkedin_url, Contact.metadata_json, Company.name, Contact.title)
            .join(Company, Company.id == Contact.company_id)
            .join(Outreach, Outreach.contact_id == Contact.id)
            .join(Job, Job.id == Outreach.job_id)
            .where(Outreach.status == OutreachStatus.DRAFT, Job.status.in_(_ACTIVE))
            .distinct()
        ).all()
    todo = []
    titles = {}
    for cid, name, url, meta, company, title in rows:
        titles[cid] = title or ""
        meta = meta or {}
        if not meta.get("tavily_search") or meta.get("careershift_search") or meta.get("apollo_search"):
            continue
        if meta.get("affiliation") and not args.include_checked:
            continue
        todo.append((cid, name, url, company))
    if args.limit:
        todo = todo[: args.limit]
    print(f"{len(todo)} web-search contact(s) with queued drafts to check")

    evidence = parallel_map(
        lambda t: _evidence(t[1], t[3], t[2]), todo, max_workers=8, on_error=lambda _t, _e: None,
        thread_name_prefix="reverify",
    )
    verdicts: Counter[str] = Counter()
    samples: dict[str, list[str]] = {"no": [], "unclear": [], "yes": [], "no_result": []}
    updates = []
    for (cid, name, url, company), ev in zip(todo, evidence):
        if not ev:
            # No search hit: the stored LinkedIn title can still name the employer
            # ("Evals, Human-AI Alignment | MTS @ Amazon").
            verdict, reason = affiliation_from_evidence(company, titles.get(cid, ""))
            if verdict == "unclear":
                verdicts["no_result"] += 1
                samples["no_result"].append(f"{company} · {name}")
                continue
            ev = titles.get(cid, "")
        verdict, reason = affiliation_from_evidence(company, " | ".join(p for p in (titles.get(cid), ev) if p))
        verdicts[verdict] += 1
        samples[verdict].append(f"{company} · {name}: {reason}")
        status = {"yes": STATUS_CURRENT, "no": STATUS_DEPARTED, "unclear": STATUS_UNVERIFIED}[verdict]
        updates.append((cid, ev, verdict, status, reason))

    print(dict(verdicts))
    for key in ("no", "unclear", "yes", "no_result"):
        for line in samples[key][:8]:
            print(f"  [{key}] {line}")

    if not args.apply:
        print("dry run: nothing written (use --apply)")
        return
    with session_scope() as session:
        for cid, ev, verdict, status, reason in updates:
            contact = session.get(Contact, cid)
            if contact is None:
                continue
            meta = dict(contact.metadata_json or {})
            meta.update(
                {
                    "search_evidence": ev,
                    "affiliation": verdict,
                    "employment_status": status,
                    "employment_reason": reason,
                }
            )
            contact.metadata_json = meta
    print(f"stored verdicts on {len(updates)} contact(s)")


if __name__ == "__main__":
    main()
