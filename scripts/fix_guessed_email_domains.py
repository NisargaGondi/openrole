"""Re-address guessed emails that point at a domain with no mail server.

Guessed addresses were built on the company's website domain, which is not
always where its mail goes: notion.so, googledeepmind.com, fal.com and
wisdomai.com have no mail server, and some Cogent Security guesses used
cogent.com (another company). This finds each company's real mail domain
(tools/mail_domain.py) and moves AI-guessed addresses onto it. If no
deliverable domain is confirmed, the guessed address is removed (the LinkedIn
draft stays). Real addresses (CareerShift, Apollo, found on the web) are never
touched. The old address is kept in contact metadata.

    python scripts/fix_guessed_email_domains.py           # dry run
    python scripts/fix_guessed_email_domains.py --apply
"""

from __future__ import annotations

import argparse
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from sqlalchemy import select  # noqa: E402

from openrole.db.models import Company, Contact, Job, JobStatus, Outreach, OutreachChannel, OutreachStatus  # noqa: E402
from openrole.db.session import session_scope  # noqa: E402
from openrole.tools.mail_domain import company_mail_domain  # noqa: E402

_ACTIVE = (JobStatus.DISCOVERED, JobStatus.REVIEWING, JobStatus.APPLIED, JobStatus.ASSESSMENT, JobStatus.INTERVIEWING)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    args = ap.parse_args()

    with session_scope() as session:
        rows = session.execute(
            select(Contact, Company)
            .join(Company, Company.id == Contact.company_id)
            .join(Outreach, Outreach.contact_id == Contact.id)
            .join(Job, Job.id == Outreach.job_id)
            .where(
                Outreach.status == OutreachStatus.DRAFT,
                Outreach.channel == OutreachChannel.EMAIL,
                Job.status.in_(_ACTIVE),
                Contact.email.is_not(None),
            )
            .distinct()
        ).all()
        by_company: dict[str, list[Contact]] = defaultdict(list)
        companies: dict[str, Company] = {}
        for contact, company in rows:
            meta = contact.metadata_json or {}
            if not meta.get("email_ai_generated") or meta.get("careershift_email"):
                continue
            by_company[company.id].append(contact)
            companies[company.id] = company

        moved = removed = 0
        for cid, contacts in sorted(by_company.items(), key=lambda kv: companies[kv[0]].name):
            company = companies[cid]
            mail = company_mail_domain(session, company, refresh=True)
            wrong = [c for c in contacts if c.email.rsplit("@", 1)[-1].lower() != (mail or "")]
            if not wrong:
                continue
            src = (company.metadata_json or {}).get("mail_domain", {}).get("source")
            print(f"{company.name}: website {company.domain} -> mail {mail or 'NONE'} ({src}); {len(wrong)} guessed address(es)")
            for contact in wrong:
                old = contact.email
                new = f"{old.rsplit('@', 1)[0]}@{mail}" if mail else None
                print(f"    {old} -> {new or '(removed; LinkedIn only)'}")
                if not args.apply:
                    continue
                meta = dict(contact.metadata_json or {})
                meta["email_readdressed_from"] = old
                meta["email_readdress_reason"] = (
                    f"{old.rsplit('@', 1)[-1]} is not where {company.name} receives mail"
                )
                contact.metadata_json = meta
                contact.email = new
                if new:
                    moved += 1
                else:
                    removed += 1
        if args.apply:
            session.commit()
            print(f"re-addressed {moved}, removed {removed}")
        else:
            session.rollback()
            print("dry run: nothing written (use --apply)")


if __name__ == "__main__":
    main()
