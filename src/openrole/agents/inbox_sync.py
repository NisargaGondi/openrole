"""Read his mailbox (read-only) and update OpenRole from what actually happened.

301 outreach messages were marked sent and none were ever marked replied, and
78 applications had only 18 later status changes, so follow-ups, contact
ranking and the tracker were all running blind. This reads the connected
mailboxes (integrations/gmail_reader.py, gmail.readonly) and:

* backfills each sent outreach email's real send date from the Sent folder,
  and marks drafts he sent by hand (same address and subject) as sent;
* marks outreach REPLIED when the contact wrote back, and records bounces
  (the contact's address is then treated as undeliverable);
* reads employer and applicant-tracking emails and moves jobs forward:
  confirmation -> Applied, assessment -> Assessment, interview -> Interview,
  rejection -> Rejected. Only forward moves, only when the company and role
  are identified; otherwise the signal is recorded on the job as "possible";
* LinkedIn "accepted your invitation" / message notification emails, when the
  mailbox receives them.

Rules only: message text is read on this machine and never sent to a model.
Stored per signal: date, kind, subject, a 200-character snippet, message id.
"""

from __future__ import annotations

import json
import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable

from openrole.integrations.gmail_reader import MailMessage, MailSource

ATS_SENDERS = (
    "amazon.jobs",
    "ashbyhq.com", "greenhouse-mail.io", "greenhouse.io", "lever.co", "myworkday.com", "myworkdayjobs.com",
    "smartrecruiters.com", "icims.com", "workablemail.com", "workable.com", "jobvite.com", "successfactors.com",
    "taleo.net", "rippling.com", "dover.com", "gem.com", "bamboohr.com", "breezy.hr", "recruitee.com",
    "teamtailor.com", "pinpointhq.com", "hackerrank.com", "codesignal.com", "codility.com", "karat.io",
    "karat.com", "coderpad.io", "hirevue.com", "goodtime.io", "calendly.com", "paradox.ai",
)
LINKEDIN_SENDERS = ("invitations@linkedin.com", "messages-noreply@linkedin.com", "notifications-noreply@linkedin.com")

_IGNORE = re.compile(
    r"security code|verification code|verify your email|confirm your email|payroll|time entered|"
    r"submit(?:ted)? hours|timesheet|deadline for entering time|password reset|job alert|jobs? (?:for|you might)|"
    r"recommended jobs|new jobs? at|meeting (?:summary|notes|recap)|calendar (?:invitation|event)|"
    r"invitation: |accepted: |declined: ",
    re.I,
)
_CLOSED = re.compile(
    r"\b(?:role|position|opening|requisition|job) (?:is (?:now )?|was |has (?:now )?been )"
    r"(?:closed|filled|cancelled|canceled|no longer (?:available|open))\b|"
    r"\b(?:we|our team) (?:have |has )?(?:already )?(?:filled|closed|cancelled|canceled) (?:this|the) (?:position|role|opening)\b|"
    r"\bno longer hiring for (?:the|this) (?:position|role)\b", re.I,
)
_REJECT = re.compile(
    r"decided not to (?:move|proceed|pursue|advance)|not (?:to )?(?:be )?(?:move|moving) forward|"
    r"(?:will|won'?t|would) not be (?:moving|proceeding|advancing)|won'?t be (?:moving|proceeding)|"
    r"decided to (?:move forward|proceed|go|continue) with (?:other|another|candidates|applicants)|"
    r"pursue other candidates|other candidates (?:whose|who)|(?:has|have) not been selected|were not selected|"
    r"no longer (?:under consideration|being considered)|your application (?:was|has been) (?:declined|unsuccessful)|"
    r"unable to (?:offer you|move forward)|not (?:a|the right) (?:fit|match) (?:for|at) this time|"
    r"not (?:be )?(?:pursuing|advancing|proceeding with) your (?:application|candidacy)|"
    r"decided (?:to )?not to continue with your application|will not be considered further",
    re.I,
)
_ASSESS = re.compile(
    r"hackerrank|codesignal|codility|karat|coderpad|hirevue|online assessment|coding (?:challenge|assessment|test)|"
    r"take[- ]home|technical assessment|assessment invitation|complete (?:the|an|this|your) assessment",
    re.I,
)
_INTERVIEW = re.compile(
    r"schedule (?:a |an |your )?(?:time|call|chat|interview|conversation|phone screen|meeting)|"
    r"interview (?:invitation|invite|request)|invite you to (?:an? )?(?:interview|call|chat|conversation|phone)|"
    r"(?:phone|recruiter|technical|intro) (?:screen|call|interview) with|calendly\.com|goodtime\.io|"
    r"select a time|share your availability|your availability (?:for|to)|like to (?:set up|schedule|chat|speak)",
    re.I,
)
_CONFIRM = re.compile(
    r"thank(?:s| you) for (?:applying|your application|submitting)|(?:we(?:'ve| have)|has been) received (?:your|an) "
    r"application|received your application|application (?:received|confirmation|submitted)|"
    r"your application (?:to|for) .{2,80} (?:has been|was) (?:received|submitted)",
    re.I,
)
_AUTO_REPLY = re.compile(r"^(?:automatic reply|auto(?:matic)?[- ]?reply|out of (?:the )?office|ooo\b|auto:)|"
                         r"\bout of (?:the )?office\b|away from (?:the office|email)|limited access to email", re.I)
_INCOMPLETE = re.compile(r"application is incomplete|finish your application|complete your application", re.I)
# "If you are selected, we'll reach out to schedule an interview" is not an invitation.
_HEDGE = re.compile(
    r"\b(?:if|should|once|whether|may|might|will reach out|we'll reach out|we will reach out|will be in touch|"
    r"we'll be in touch|will contact|we'll contact|hear from us|next steps? (?:would|will) (?:be|include))\b",
    re.I,
)
_LI_ACCEPT = re.compile(r"^(?P<name>.+?) (?:has )?accepted your invitation|^you(?:'re| are) now connected with (?P<n2>.+)$",
                        re.I)
_LI_MESSAGE = re.compile(r"^(?:new message from (?P<n2>.+)|(?P<name>.+?) (?:sent you a (?:new )?message|"
                         r"just messaged you|messaged you|replied to your message))", re.I)
_ROLE_PATTERNS = (
    re.compile(r"(?:position of|position for|role of)\s+(?P<role>[^.\n]{4,140}?)\s*\((?:job\s*)?ID:\s*\d+\)", re.I),
    re.compile(r"follow-?up for (?P<role>[^|]{4,120})\|", re.I),
    re.compile(r"(?:application|applying|applied|apply|interest) (?:to|for|in) (?:the |our )?(?:position of )?"
               r"(?P<role>(?:(?!\b(?:apply|applying|applied|application)\b)[^.\n|]){4,110}?) "
               r"(?:role|position|job|opening|opportunity)\b", re.I),
    re.compile(r"(?:application to|applying to|applied to) [^-–|:\n]{2,60}?(?:\s*[:|]\s+|\s+[-–]\s+)(?P<role>[^|\n]{4,100})",
               re.I),
    re.compile(r"(?:for|to) the (?P<role>[^.\n]{4,90}?) (?:role|position) (?:at|with)\b", re.I),
    re.compile(r"(?:applying|applied|application) (?:for|to) (?:the )?(?P<role>[^.\n]{4,90}?)\s+at\s+[A-Z]", re.I),
    re.compile(r"(?:interest in|applying to|applied to|apply(?:ing)? for) the (?P<role>[^.\n(]{4,90}?)\s*\((?:req|jr|r)\b",
               re.I),
    re.compile(r"(?:applying|applied) to (?P<role>[^.\n(]{4,90}?)\s*\(\d{5,}\)", re.I),
    re.compile(r"received your application for (?:the )?(?P<role>[^.\n]{4,90}?)(?:,\s+and\b|\.|$)", re.I),
    re.compile(r"requisition:\s*(?P<role>[^.\n]{4,90})", re.I),
    re.compile(r"\|\s*(?P<role>[^|\n]{4,100})$", re.I),
)
# Sign-ups for events are not job applications ("Professional, Resume Workshop, Engineering").
_EVENT_WORDS = re.compile(
    r"\b(?:workshop|webinar|info(?:rmation(?:al)?)? session|career fair|hackathon|meetup|event|conference|summit|"
    r"office hours|open house|bootcamp)s?\b",
    re.I,
)
# A role names a job: "this", "Your Application" or "Summer 2026 and choosing Qualcomm" do not.
_ROLE_NOUN = re.compile(
    r"\b(?:engineer\w*|developer|scientist|science|intern\w*|research\w*|analyst|manager|designer|specialist|associate|"
    r"architect|programmer|lead|consultant|fellow\w*|graduate|grad|swe|sde|mle|technician|administrator|"
    r"technical staff|operator|strategist|deployed|staff)\b",
    re.I,
)
_REQ_ID = re.compile(r"\b(?:req(?:uisition)?\.?\s*#?\s*\d+\s*[-–:]?\s*|jr\d{4,}|r\d{5,}|\d{6,})\b|\b20\d\d \d\d \d\d\b", re.I)


def _clean_role(raw: str) -> str:
    role = re.sub(r"\s+", " ", raw or "")
    role = _REQ_ID.sub(" ", role)
    role = re.sub(r"\([^)]*\)|\[[^\]]*\]", " ", role)
    role = re.sub(r"^(?:the|our|a|an)\s+", "", role.strip(), flags=re.I)
    # "received your application for the position of AI Engineer" -> "AI Engineer"
    role = re.sub(r"^(?:(?:position|role|job|opening|post)\s+(?:of|as)|(?:position|role)\s*:)\s+(?:an?\s+|the\s+)?", "",
                  role.strip(), flags=re.I)
    role = re.sub(r"^[A-Z][\w&.\-]*(?:\s[A-Z][\w&.\-]*)?['’]s\s+", "", role)  # "DoorDash's Software Engineer I"
    role = re.sub(r"\s+(?:role|position|job)(?:\s+(?:here\s+)?at\s+.*)?$", "", role.strip(), flags=re.I)
    role = re.sub(r"\s+here$", "", role.strip(), flags=re.I)
    return re.sub(r"\s+", " ", role).strip(" -–:|,.!")


_COMPANY_SUFFIX = re.compile(
    r"\b(?:inc|llc|ltd|limited|corp|corporation|co|company|gmbh|plc|technologies|technology|labs?|hq)\b\.?", re.I
)
_GENERIC_ALIASES = {"careers", "jobs", "talent", "recruiting", "hire", "apply", "work", "team", "the", "app", "ai",
                    "labs", "group", "global", "health", "security", "data", "cloud", "systems"}
_STATUS_RANK = {"discovered": 0, "reviewing": 0, "archived": 0, "applied": 1, "assessment": 2, "interviewing": 3,
                "waitlist": 3, "offer": 9, "rejected": 9}
_TARGET = {"confirmation": "applied", "assessment": "assessment", "interview": "interviewing", "rejection": "rejected"}


# ------------------------------------------------------------------ classification


def _strong(regex: re.Pattern[str], text: str) -> bool:
    """A match not preceded (same sentence, 80 chars) by a hedge like "if" / "we'll reach out"."""
    for match in regex.finditer(text):
        window = text[max(0, match.start() - 80): match.start()]
        window = re.split(r"[.!?\n]", window)[-1]
        if not _HEDGE.search(window):
            return True
    return False


def _body(msg):
    body = (msg.text or msg.snippet or "")[:4000]
    return re.split(r"(?im)^(?:>|\s*On .{1,240} wrote:|[- ]*Original Message[- ]*$)", body)[0].replace("’", "'")


def classify(msg: MailMessage) -> str:
    """closure | rejection | assessment | interview | incomplete | confirmation | ignore | other"""
    head = f"{msg.subject}\n{msg.snippet}"
    text = f"{msg.subject}\n{_body(msg)}"
    if _IGNORE.search(msg.subject or ""):
        return "ignore"
    if _strong(_CLOSED, text):
        return "closure"
    if _strong(_REJECT, text):
        return "rejection"
    if _INCOMPLETE.search(head):
        return "incomplete"
    if _strong(_ASSESS, text):
        return "assessment"
    if _strong(_INTERVIEW, text) and not _CONFIRM.search(msg.subject or ""):
        return "interview"
    if _CONFIRM.search(text):
        return "confirmation"
    return "other"


def extract_role(msg: MailMessage, *, own_names: set[str] | None = None) -> str | None:
    """The role named in the email ("Follow-Up for Red Team Engineer | Nisarga" -> "Red Team Engineer")."""
    own = {n.casefold() for n in (own_names or set())}
    for source in (msg.subject or "", _body(msg)):  # Workday headers run long
        source = re.sub(r"\b(req|no|nr)\.\s*", r"\1 ", source, flags=re.I)  # "Req. 2007121" must not end a sentence
        for pattern in _ROLE_PATTERNS:
            for match in pattern.finditer(source):
                role = _clean_role(match.group("role"))
                if (3 < len(role) <= 90 and role.casefold() not in own and _ROLE_NOUN.search(role)
                        and not _EVENT_WORDS.search(role)):
                    return role
    return None


# ------------------------------------------------------------------ company matching


def _norm(text: str) -> str:
    return " " + re.sub(r"[^a-z0-9+]+", " ", (text or "").lower()).strip() + " "


@dataclass
class _CompanyIndex:
    aliases: dict[str, set[str]]  # alias -> company ids
    domains: dict[str, str]  # mail/web domain -> company id

    @classmethod
    def build(cls, companies: Iterable[Any]) -> "_CompanyIndex":
        aliases: dict[str, set[str]] = defaultdict(set)
        domains: dict[str, str] = {}
        for company in companies:
            name = _norm(_COMPANY_SUFFIX.sub(" ", company.name or "")).strip()
            if len(name) >= 3 and name not in _GENERIC_ALIASES:
                aliases[name].add(company.id)
            meta = company.metadata_json or {}
            mail = meta.get("mail_domain")  # tools/mail_domain.py stores {"domain", "website", ...}
            mail = mail if isinstance(mail, dict) else {"domain": mail}
            for dom in {company.domain, mail.get("domain"), mail.get("website"), meta.get("company_domain")}:
                dom = str(dom or "").lower().strip().removeprefix("https://").removeprefix("http://")
                dom = dom.removeprefix("www.").split("/")[0]
                if "." in dom:
                    domains.setdefault(dom, company.id)
                    root = dom.split(".")[0]
                    if len(root) >= 4 and root not in _GENERIC_ALIASES:
                        aliases[root].add(company.id)
        return cls(dict(aliases), domains)

    def match(self, msg: MailMessage, *, home: frozenset[str] = frozenset()) -> str | None:
        sender_domain = msg.sender.rsplit("@", 1)[-1]
        for dom, company_id in self.domains.items():
            if dom in home or dom in ATS_SENDERS or any(dom.endswith("." + ats) for ats in ATS_SENDERS):  # your own school/mailbox domain is not an employer's mail
                continue
            if sender_domain == dom or sender_domain.endswith("." + dom):
                return company_id
        tenant = ats_tenant(msg.sender)
        if tenant:  # copart@myworkday.com: the address names the employer; never guess from the text
            ids = self.aliases.get(_norm(tenant).strip())
            return next(iter(ids)) if ids and len(ids) == 1 else None
        body = (msg.text or msg.snippet or "")[:700]
        for text in (msg.sender_name, msg.subject, body):
            hay = _norm(text)
            found = [(alias, ids) for alias, ids in self.aliases.items() if f" {alias} " in hay]
            if text is body:  # "check the box" is not Box: in running text, names are capitalised
                found = [(a, ids) for a, ids in found if _capitalised(a, text)]
            if not found:
                continue
            longest = max(len(a) for a, _ in found)
            ids = set().union(*(ids for a, ids in found if len(a) == longest))
            if len(ids) == 1:
                return next(iter(ids))
            return None  # two companies share the name: do not guess
        return None


# ------------------------------------------------------------------ helpers


_TENANT_ATS = ("myworkday.com", "icims.com")


def ats_tenant(sender: str) -> str | None:
    """Employer named in an ATS address: copart@myworkday.com, docusign+autoreply@talent.icims.com."""
    local, _, domain = (sender or "").lower().partition("@")
    if not any(domain == d or domain.endswith("." + d) for d in _TENANT_ATS):
        return None
    tenant = local.split("+")[0].strip()
    return None if tenant in {"", "no-reply", "noreply", "do-not-reply", "donotreply", "jobs", "careers"} else tenant


def _capitalised(alias: str, text: str) -> bool:
    words = alias.split()
    pattern = r"\b" + r"\W+".join(re.escape(w) for w in words) + r"\b"
    return any(m.group(0)[:1].isupper() or m.group(0)[:1].isdigit() for m in re.finditer(pattern, text, re.I))




# Gmail search words for job mail from a company's own domain (not ATS senders).
_JOB_WORDS_QUERY = (
    "(application OR applying OR applied OR candidacy OR candidate OR interview OR assessment OR "
    "recruiter OR recruiting OR \"next steps\" OR offer OR position OR role)"
)


def _home_domains(account: str) -> frozenset[str]:
    """The mailbox's own domain and its parents (andrew.cmu.edu -> cmu.edu), plus the school domain.

    A university can also be an employer in the database (CMU research roles); without this,
    every school email would be read as employer mail.
    """
    from openrole.config import get_settings

    out: set[str] = set()
    for domain in (account.rsplit("@", 1)[-1], getattr(get_settings(), "cmu_email_domain", "") or ""):
        labels = domain.lower().strip().split(".")
        out.update(".".join(labels[i:]) for i in range(len(labels) - 1) if labels[i:])
    out.discard("")
    return frozenset(d for d in out if "." in d)


def _chunks(items: list[str], size: int) -> Iterable[list[str]]:
    for i in range(0, len(items), size):
        yield items[i: i + size]


def _date_q(when: datetime) -> str:
    return when.astimezone(timezone.utc).strftime("%Y/%m/%d")


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _parse_iso(value: Any) -> datetime | None:
    try:
        return _aware(datetime.fromisoformat(str(value))) if value else None
    except ValueError:
        return None


def _norm_subject(subject: str) -> str:
    return re.sub(r"^(?:(?:re|fwd?|fw)\s*:\s*)+", "", (subject or "").strip(), flags=re.I).casefold()


def _signal(msg: MailMessage, kind: str, account: str, **extra: Any) -> dict[str, Any]:
    return {"kind": kind, "at": msg.date.isoformat(), "subject": msg.subject[:200], "from": msg.sender,
            "snippet": (msg.snippet or "")[:200], "message_id": msg.id, "account": account, **extra}


def _state_path():
    from openrole.config import _REPO_ROOT

    return _REPO_ROOT / "data" / "inbox_sync_state.json"


def load_state() -> dict[str, Any]:
    try:
        return json.loads(_state_path().read_text())
    except Exception:  # noqa: BLE001
        return {}


def _save_state(state: dict[str, Any]) -> None:
    path = _state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state, indent=2, default=str))


# ------------------------------------------------------------------ outreach


def _sync_outreach(session, source: MailSource, result: dict[str, Any], *, since_days: int) -> None:
    from sqlalchemy import select

    from openrole.db.models import Outreach, OutreachChannel, OutreachStatus

    now = datetime.now(timezone.utc)
    floor = now - timedelta(days=since_days)
    rows = [
        o for o in session.scalars(select(Outreach).where(Outreach.channel == OutreachChannel.EMAIL))
        if o.contact is not None and o.contact.email and (_aware(o.created_at) or now) >= floor
    ]
    by_addr: dict[str, list[Any]] = defaultdict(list)
    for row in rows:
        by_addr[row.contact.email.strip().lower()].append(row)
    if not by_addr:
        return
    since = min(_aware(o.created_at) or now for o in rows) - timedelta(days=2)
    addrs = sorted(by_addr)

    sent: dict[str, list[MailMessage]] = defaultdict(list)
    replies: dict[str, list[MailMessage]] = defaultdict(list)
    for chunk in _chunks(addrs, 15):
        group = " OR ".join(chunk)
        for mid in source.search(f"in:sent to:({group}) after:{_date_q(since)}", max_results=500):
            if (msg := source.message(mid)) is not None:
                for addr in set(msg.to) & set(chunk):
                    sent[addr].append(msg)
        for mid in source.search(f"from:({group}) after:{_date_q(since)}", max_results=500):
            if (msg := source.message(mid)) is not None and msg.sender in chunk:
                replies[msg.sender].append(msg)
    bounced: dict[str, MailMessage] = {}
    for mid in source.search(f"from:(mailer-daemon OR postmaster) after:{_date_q(since)}", max_results=300):
        msg = source.message(mid, body=True)
        if msg is None:
            continue
        text = f"{msg.subject} {msg.text}".lower()
        for addr in addrs:
            if addr in text:
                bounced.setdefault(addr, msg)

    for addr, outs in by_addr.items():
        sends = sorted(sent.get(addr, []), key=lambda m: m.date)
        outs = sorted(outs, key=lambda o: _aware(o.created_at) or now)
        for row in outs:
            notes = dict(row.validation_notes or {})
            created = (_aware(row.created_at) or now) - timedelta(days=1)
            later = [m for m in sends if m.date >= created]
            if row.status == OutreachStatus.DRAFT:
                same = [m for m in later if row.subject and _norm_subject(m.subject) == _norm_subject(row.subject)]
                if same:
                    row.status = OutreachStatus.SENT
                    notes.update(sent_at=same[0].date.isoformat(), sent_at_source="gmail",
                                 gmail_thread_id=same[0].thread_id, marked_sent_by="inbox_sync")
                    result["drafts_found_sent"] += 1
            elif row.status in (OutreachStatus.SENT, OutreachStatus.REPLIED, OutreachStatus.NO_RESPONSE):
                if later and notes.get("sent_at_source") != "gmail":
                    notes.update(sent_at=later[0].date.isoformat(), sent_at_source="gmail",
                                 gmail_thread_id=later[0].thread_id)
                    result["sent_dates_backfilled"] += 1
                elif not later and row.status == OutreachStatus.SENT:
                    notes["not_in_sent_folder"] = source.account
            row.validation_notes = notes

        sent_rows = [o for o in outs if o.status in (OutreachStatus.SENT, OutreachStatus.REPLIED,
                                                      OutreachStatus.NO_RESPONSE)]
        for reply in sorted(replies.get(addr, []), key=lambda m: m.date):
            if _AUTO_REPLY.search(f"{reply.subject} {reply.snippet}"):
                continue  # out-of-office, not an answer
            before = [o for o in sent_rows
                      if (_parse_iso((o.validation_notes or {}).get("sent_at")) or _aware(o.created_at) or now)
                      <= reply.date]
            if not before:
                continue
            row = before[-1]
            notes = dict(row.validation_notes or {})
            if notes.get("reply", {}).get("message_id") == reply.id:
                continue
            if row.status != OutreachStatus.REPLIED:
                result["replies"].append({"contact": row.contact.full_name, "company": row.contact.company.name
                                          if row.contact.company else "", "at": reply.date.isoformat(),
                                          "subject": reply.subject[:120]})
            row.status = OutreachStatus.REPLIED
            notes.update(replied_at=reply.date.isoformat(), reply={
                "at": reply.date.isoformat(), "subject": reply.subject[:200], "snippet": reply.snippet[:200],
                "message_id": reply.id, "thread_id": reply.thread_id, "account": source.account})
            row.validation_notes = notes
        # He wrote back from Gmail after their latest reply: the Send page stops offering one.
        for row in sent_rows:
            notes = dict(row.validation_notes or {})
            got = _parse_iso((notes.get("reply") or {}).get("at"))
            if row.status != OutreachStatus.REPLIED or got is None or notes.get("reply_answered_at"):
                continue
            answered = [m for m in sends if m.date > got]
            if answered:
                notes["reply_answered_at"] = answered[0].date.isoformat()
                row.validation_notes = notes
        if addr in bounced and sent_rows:
            msg = bounced[addr]
            contact = sent_rows[0].contact
            meta = dict(contact.metadata_json or {})
            if not meta.get("email_bounced"):
                meta.update(email_bounced=True, email_bounced_at=msg.date.isoformat())
                contact.metadata_json = meta
                result["bounces"].append({"contact": contact.full_name, "email": addr, "at": msg.date.isoformat()})
            for row in sent_rows:
                if row.status == OutreachStatus.SENT:
                    notes = dict(row.validation_notes or {})
                    notes["bounced_at"] = msg.date.isoformat()
                    row.validation_notes = notes
                    row.status = OutreachStatus.NO_RESPONSE


# ------------------------------------------------------------------ LinkedIn notifications


def _sync_linkedin(session, source: MailSource, result: dict[str, Any], *, since: datetime) -> None:
    from sqlalchemy import select

    from openrole.db.models import Outreach, OutreachChannel, OutreachStatus

    ids = source.search(f"from:({' OR '.join(LINKEDIN_SENDERS)}) after:{_date_q(since)}", max_results=500)
    if not ids:
        return
    rows = [o for o in session.scalars(select(Outreach).where(Outreach.channel == OutreachChannel.LINKEDIN))
            if o.status in (OutreachStatus.SENT, OutreachStatus.REPLIED) and o.contact is not None]
    by_name: dict[str, list[Any]] = defaultdict(list)
    for row in rows:
        by_name[_norm(row.contact.full_name).strip()].append(row)
    for mid in ids:
        msg = source.message(mid)
        if msg is None:
            continue
        kind, match = "accepted", _LI_ACCEPT.search(msg.subject or "")
        if not match:
            kind, match = "message", _LI_MESSAGE.search(msg.subject or "")
        if not match:
            continue
        name = _norm(match.group("name") or match.group("n2") or "").strip()
        targets = by_name.get(name) or []
        if len({o.contact_id for o in targets}) != 1:
            continue  # unknown or ambiguous name
        row = sorted(targets, key=lambda o: _aware(o.created_at) or msg.date)[-1]
        notes = dict(row.validation_notes or {})
        if kind == "accepted" and not notes.get("linkedin_accepted_at"):
            notes["linkedin_accepted_at"] = msg.date.isoformat()
            result["linkedin_accepted"].append({"contact": row.contact.full_name, "at": msg.date.isoformat()})
        elif kind == "message" and row.status != OutreachStatus.REPLIED:
            row.status = OutreachStatus.REPLIED
            notes.update(replied_at=msg.date.isoformat(), reply={"at": msg.date.isoformat(), "subject": msg.subject[:200],
                                                                 "message_id": msg.id, "account": source.account})
            result["replies"].append({"contact": row.contact.full_name, "company": row.contact.company.name
                                      if row.contact.company else "", "at": msg.date.isoformat(),
                                      "subject": "LinkedIn message"})
        row.validation_notes = notes


# ------------------------------------------------------------------ applications


_ROLE_NOISE = re.compile(r"\[[^\]]*\]|\([^)]*\)|\s[-–|]\s*(?:remote|hybrid|us|usa|canada)\b.*$", re.I)


def _bare_role(title: str) -> str:
    """'[Pipeline] FDE, Agentic Platform (ET - Canada/US)' -> 'FDE, Agentic Platform'."""
    return re.sub(r"\s+", " ", _ROLE_NOISE.sub(" ", title or "")).strip(" ,-–|")


_REQ_TOKEN = re.compile(r"\b(?:R\d{5,7}|JR\d{5,8})\b|\breq(?:uisition)?\.?\s*#?\s*(\d{5,8})\b|\((\d{6,8})\)", re.I)


def req_ids(msg: MailMessage) -> set[str]:
    """Requisition numbers in the email (R160087, JR0281130, Req. 2024998, (3078849))."""
    text = f"{msg.subject}\n{_body(msg)}"
    out = set(re.findall(r"\b(?:job\s+|requisition\s+)?ID:\s*(\d{5,10})\b", text, re.I))
    for m in _REQ_TOKEN.finditer(text):
        out.add((m.group(1) or m.group(2) or m.group(0)).lower())
    return out


def _job_for(jobs: list[Any], kind: str, role: str | None, reqs: set[str] | None = None) -> tuple[Any | None, float]:
    from openrole.agents.jd_enrich import title_match

    negative = kind in {"closure", "rejection"}
    if reqs:
        def by_id(job):
            urls = f"{job.source_url or ''} {job.apply_url or ''}".lower()
            return any(re.search(rf"(?<![a-z0-9]){re.escape(r)}(?![a-z0-9])", urls) for r in reqs) or any(
                s.get("kind") == "confirmation" and s.get("confidence") == "strong"
                and reqs.intersection(s.get("req_ids") or []) for s in (getattr(job, "raw_payload", None) or {}).get("email_signals") or [])
        hits = [j for j in jobs if by_id(j)]
        if len(hits) == 1:
            return hits[0], 1.0
        if len(hits) > 1:
            return None, 0.0
    if negative and role and not reqs:
        exact = [j for j in jobs if _norm(j.title) == _norm(role)]
        if len(exact) == 1:
            return exact[0], 1.0
        if exact:
            return None, 0.0
    if role:
        bare = _bare_role(role)
        scored = sorted(((max(title_match(role, j.title or ""), title_match(bare, _bare_role(j.title or ""))), j)
                         for j in jobs), key=lambda x: -x[0])
        if scored and scored[0][0] >= 0.5:
            best = [j for s, j in scored if s == scored[0][0]]
            if len(best) > 1:  # same title posted twice: the one he is already moving on
                best = [j for j in best if j.status.value in ("applied", "assessment", "interviewing")] or best
            return (best[0], min(0.7, scored[0][0]) if negative or reqs else scored[0][0]) if len(best) == 1 else (None, 0.0)
        return None, 0.0
    active = [j for j in jobs if j.status.value in ("applied", "assessment", "interviewing")]
    if len(active) == 1 and (negative or kind in ("assessment", "interview", "confirmation")):
        return active[0], 0.6 if negative or reqs else 1.0
    # Already closed (rejected/offer): file the email there; closed statuses never move.
    closed = [j for j in jobs if j.status.value in ("rejected", "offer")]
    if not active and len(closed) == 1:
        return closed[0], 0.6 if negative else 0.75
    return None, 0.0


def _sync_applications(session, source: MailSource, result: dict[str, Any], *, since: datetime,
                       ignore_senders: set[str]) -> None:
    from sqlalchemy import select

    from openrole.config import get_settings
    from openrole.db.models import Company, Job, JobStatus
    from openrole.db.repository import _set_job_tracker_meta, job_for_payload_update, update_job_status

    companies = list(session.scalars(select(Company)))
    index = _CompanyIndex.build(companies)
    jobs_by_company: dict[str, list[Any]] = defaultdict(list)
    for job in session.scalars(select(Job)):
        jobs_by_company[job.company_id].append(job)
    active = {"discovered", "reviewing", "applied", "assessment", "interviewing", "waitlist"}
    active_companies = {cid for cid, jobs in jobs_by_company.items() if any(j.status.value in active for j in jobs)}
    home = _home_domains(source.account)
    own_domains = sorted({d for d, cid in index.domains.items()
                          if cid in active_companies and d not in ATS_SENDERS and d not in home})
    name = (getattr(get_settings(), "candidate_name", None) or "").split()
    own_names = {name[0], " ".join(name)} if name else set()
    after = _date_q(since)
    skip = f" -from:({' OR '.join(sorted(ignore_senders))})" if ignore_senders else ""
    queries = [f"from:({' OR '.join(chunk)}){skip} after:{after}" for chunk in _chunks(list(ATS_SENDERS), 12)]
    # A company's own domain also sends account alerts, calendar invites and newsletters
    # (google.com, microsoft.com...): only read its mail that talks about a job.
    queries += [f"from:({' OR '.join(chunk)}) -in:sent{skip} after:{after} {_JOB_WORDS_QUERY}"
                for chunk in _chunks(own_domains, 25)]
    seen: set[str] = set()
    messages: list[MailMessage] = []
    for query in queries:
        for mid in source.search(query, max_results=500):
            if mid in seen:
                continue
            seen.add(mid)
            msg = source.message(mid, body=True)
            if msg is None or msg.sender in ignore_senders or msg.sender == source.account:
                continue
            messages.append(msg)

    names = {c.id: c.name for c in companies}
    untracked: dict[str, dict[str, Any]] = {}
    for msg in sorted(messages, key=lambda m: m.date):
        kind = classify(msg)
        if kind in ("ignore", "other"):
            continue
        company_id = index.match(msg, home=home)
        role = extract_role(msg, own_names=own_names)
        pool = jobs_by_company.get(company_id, [])
        domain = msg.sender.rsplit("@", 1)[-1].lower()
        if domain == "amazon.jobs" or domain.endswith(".amazon.jobs"):
            pool = [job for cid, name in names.items()
                    if name.casefold() in {"amazon", "amazon science", "prime video & amazon mgm studios", "amazon web services"}
                    for job in jobs_by_company.get(cid, [])]
            company_id = next((cid for cid, name in names.items() if name.casefold() == "amazon"), None)
            if pool and not company_id:
                company_id = pool[0].company_id
        if company_id is None:
            if kind == "closure":
                result["unmatched"].append({"kind": kind, "subject": msg.subject[:120],
                                            "from": msg.sender_name or msg.sender, "at": msg.date.isoformat()})
            if kind in ("confirmation", "rejection", "assessment", "interview"):
                result["unmatched"].append({"kind": kind, "from": msg.sender_name or msg.sender,
                                            "subject": msg.subject[:120], "at": msg.date.isoformat()})
                _note_untracked(untracked, msg, kind, role, company_name=extract_company(msg), company_id=None)
            continue
        job, score = _job_for(pool, kind, role, req_ids(msg))
        if job is None:
            result["unmatched"].append({"kind": kind, "from": msg.sender_name or msg.sender, "subject": msg.subject[:120],
                                        "at": msg.date.isoformat(), "company_known": True})
            if kind in ("confirmation", "rejection", "assessment", "interview"):
                _note_untracked(untracked, msg, kind, role, company_name=names.get(company_id), company_id=company_id)
            continue
        job = job_for_payload_update(session, job.id) or job
        raw = dict(job.raw_payload or {})
        signals = list(raw.get("email_signals") or [])
        previous = next((s for s in signals if s.get("message_id") == msg.id), None)
        if previous:
            if previous.get("kind") == kind and (previous.get("confidence") == "strong" or score < 0.75):
                continue
            if previous.get("kind") != kind and (kind not in {"closure", "rejection"} or score < 0.75):
                continue
            signals.remove(previous)
        current = job.status.value
        target = _TARGET.get(kind)
        strong = score >= 0.75
        if kind in {"rejection", "closure"}:
            from openrole.agents.application_review import local_day, strong_signals

            applied = local_day((raw.get("tracker") or {}).get("applied_at"))
            if (applied and msg.date.astimezone().date() < applied) or any(
                s.get("kind") in {"confirmation", "interview", "assessment"}
                and datetime.fromisoformat(s["at"]).timestamp() > msg.date.timestamp()
                for s in strong_signals(raw) if s.get("message_id") != msg.id
            ):
                strong = False
        change = None
        if target and strong and current not in ("offer", "rejected", "archived") and (
            _STATUS_RANK[target] > _STATUS_RANK.get(current, 0)
        ):
            change = f"{current}->{target}"
        signal = _signal(msg, kind, source.account, role=role, req_ids=sorted(req_ids(msg)), match=round(score, 2),
                         status_change=change, confidence="strong" if strong else "possible")
        signals.append(signal)
        raw["email_signals"] = signals[-30:]
        job.raw_payload = raw
        if change:
            update_job_status(session, job.id, JobStatus(target))
            if target == "applied":
                _set_job_tracker_meta(session, job, applied_at=msg.date.astimezone().date().isoformat(),
                                      applied_detected_from="email")
            result["status_changes"].append({"company": job.company.name if job.company else "", "title": job.title,
                                             "change": change, "kind": kind, "at": msg.date.isoformat()})
        elif not strong:
            result["possible"].append({"company": job.company.name if job.company else "", "title": job.title,
                                       "email_role": role, "kind": kind, "at": msg.date.isoformat()})
        result["signals"] += 1
    result.setdefault("untracked", []).extend(_finalize_untracked(untracked))


# ------------------------------------------------------------------ applications made outside OpenRole

_COMPANY_IN_SUBJECT = re.compile(
    r"(?:applying|applied|application|interest)\s+(?:to|at|with|in|for)\s+(?:the\s+)?"
    r"([A-Z0-9][\w&.'’\- ]{1,40}?)\s*(?=[!.,|:–—]|\s-\s|\s(?:for|is|has)\s|$)"
)
_COMPANY_IN_BODY = re.compile(r"\b(?:role|position|opportunity) (?:at|with) ([A-Z][\w&.'’\- ]{1,40}?)\s*[.!,;(]")
_SENDER_NOISE = re.compile(
    r"\b(?:hiring team|recruiting(?: team)?|talent(?: acquisition| team)?|careers?|jobs|university recruiting|"
    r"no-?reply|do-not-reply|notifications?)\b|via .*$|@.*$|[|·].*$",
    re.I,
)
_NOT_A_COMPANY = {"workday", "workable", "greenhouse", "lever", "ashby", "icims", "smartrecruiters", "the", "our",
                  "us", "your", "this", "a", "an", "nisarga", "team"}


def extract_company(msg: MailMessage) -> str | None:
    """Employer named in an ATS email ("Thanks for applying to Pensar" -> "Pensar")."""
    tenant = ats_tenant(msg.sender)
    if tenant:
        return tenant.replace("-", " ").title() if tenant.islower() else tenant
    for regex, text in ((_COMPANY_IN_SUBJECT, msg.subject or ""), (_COMPANY_IN_BODY, (msg.text or msg.snippet or "")[:1500])):
        for match in regex.finditer(text):
            name = match.group(1).strip(" .-–")
            if name.casefold() not in _NOT_A_COMPANY and len(name) >= 2:
                return name
    name = _SENDER_NOISE.sub(" ", msg.sender_name or "").strip(" -,")
    name = re.sub(r"\s+", " ", name)
    return name if name and name.casefold() not in _NOT_A_COMPANY and len(name) >= 2 else None


def _note_untracked(groups: dict[str, dict[str, Any]], msg: MailMessage, kind: str, role: str | None, *,
                    company_name: str | None, company_id: str | None) -> None:
    if not company_name:
        return
    bare = _bare_role(role or "")
    key = f"{_norm(company_name).strip()}::{_norm(bare).strip()}"
    entry = groups.setdefault(key, {
        "key": key, "company": company_name, "company_id": company_id, "role": bare or None,
        "first_at": msg.date.isoformat(), "kinds": [], "emails": [],
        "sender_domain": msg.sender.rsplit("@", 1)[-1],
    })
    entry["last_at"] = msg.date.isoformat()
    entry["kinds"].append(kind)
    entry["emails"].append({"message_id": msg.id, "kind": kind, "at": msg.date.isoformat(),
                            "subject": msg.subject[:160]})


def _finalize_untracked(groups: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """One row per application. Role-less emails join the company's only named role, if there is one."""
    by_company: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for entry in groups.values():
        by_company[entry["key"].split("::")[0]].append(entry)
    out = []
    for entries in by_company.values():
        named = [e for e in entries if e["role"]]
        for e in (e for e in entries if not e["role"]):
            if len(named) == 1:
                named[0]["kinds"] += e["kinds"]
                named[0]["emails"] = sorted(named[0]["emails"] + e["emails"], key=lambda x: x["at"])
                named[0]["first_at"] = min(named[0]["first_at"], e["first_at"])
                named[0]["last_at"] = max(named[0]["last_at"], e["last_at"])
            else:
                out.append(e)
        out.extend(named)
    for e in out:
        ranks = [_TARGET[k] for k in e["kinds"] if k in _TARGET]
        e["status"] = "rejected" if "rejected" in ranks else max(ranks, key=lambda t: _STATUS_RANK[t], default="applied")
        e["emails"] = e["emails"][-6:]
        e.pop("kinds", None)
    return sorted(out, key=lambda e: e["last_at"], reverse=True)


def _add_to_tracker(session, entries: list[dict[str, Any]], *, mark: dict[str, Any] | None = None,
                    ) -> list[dict[str, Any]]:
    from openrole.db.models import Company, Job, JobStatus
    from openrole.db.repository import upsert_company

    created = []
    for e in entries:
        company = session.get(Company, e["company_id"]) if e.get("company_id") else None
        if company is None:
            domain = e.get("sender_domain") or ""
            domain = None if any(domain == a or domain.endswith("." + a) for a in ATS_SENDERS) else domain
            company = upsert_company(session, name=e["company"], domain=domain)
        first = (e.get("emails") or [{}])[0]
        raw: dict[str, Any] = {
            "imported_from_inbox": True,
            "tracker": {"applied_at": e["first_at"][:10], "applied_detected_from": "email"},
            "email_signals": [{**m, "confidence": "strong", "imported": True} for m in e.get("emails") or []],
        }
        if mark:
            raw["auto_added"] = {**mark, "status": e["status"]}
            raw["inbox_entry"] = e  # listed again for him if the batch is undone
        job = Job(
            company_id=company.id,
            title=e.get("role") or "Application (role not named in the email)",
            description=f"Added from your inbox. First email: “{first.get('subject', '')}” ({e['first_at'][:10]}).",
            source_platform="email",
            status=JobStatus(e["status"]),
            raw_payload=raw,
        )
        session.add(job)
        session.flush()
        created.append({"job_id": job.id, "company": company.name, "title": job.title, "status": e["status"]})
    return created


def import_untracked(keys: list[str] | None = None) -> dict[str, Any]:
    """Add applications found in the inbox (last sync) to the tracker. ``keys=None`` adds all."""
    from openrole.db.session import session_scope

    state = load_state()
    pending = list(state.get("untracked") or [])
    chosen = [e for e in pending if keys is None or e["key"] in set(keys)]
    with session_scope() as session:
        created = _add_to_tracker(session, chosen)
        session.commit()
    state["untracked"] = [e for e in pending if e not in chosen]
    _save_state(state)
    return {"created": created, "remaining": len(state["untracked"])}


_WORD = re.compile(r"[a-z0-9]+")


def _title_words(title: str | None) -> frozenset[str]:
    return frozenset(_WORD.findall(_norm(_bare_role(title or ""))))


def _same_title(a: frozenset[str], b: frozenset[str]) -> bool:
    """One title's words contain the other's ("ML Engineer" / "ML Engineer, Researcher")."""
    return bool(a) and bool(b) and (a <= b or b <= a)


def split_obvious(session, entries: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Inbox applications safe to add without asking, and the ones he should look at.

    Obvious: the email names the role, and no other inbox application or tracked role at that
    company has the same or a containing title (a confirmation and a rejection that name the role
    a little differently are probably one application). Role-less emails always wait.
    """
    from sqlalchemy import select

    from openrole.db.models import Company, Job

    company_ids: dict[str, set[str]] = defaultdict(set)
    for company in session.scalars(select(Company)):
        company_ids[_norm(company.name).strip()].add(company.id)
    titles: dict[str, list[frozenset[str]]] = defaultdict(list)
    for company_id, title in session.execute(select(Job.company_id, Job.title)):
        titles[company_id].append(_title_words(title))
    obvious, waiting = [], []
    for e in entries:
        words = _title_words(e.get("role"))
        name = _norm(e.get("company") or "").strip()
        ids = company_ids.get(name, set()) | ({e["company_id"]} if e.get("company_id") else set())
        siblings = [_title_words(o.get("role")) for o in entries
                    if o is not e and _norm(o.get("company") or "").strip() == name]
        tracked = [t for cid in ids for t in titles.get(cid, [])]
        if not words or not name or any(_same_title(words, other) for other in siblings + tracked):
            waiting.append(e)
        else:
            obvious.append(e)
    return obvious, waiting


def auto_add_obvious(entries: list[dict[str, Any]], *, skip: set[str] | frozenset[str] = frozenset(),
                     ) -> tuple[list[dict[str, Any]], list[dict[str, Any]], str]:
    """Add the obvious inbox applications as one batch. Returns (added, still waiting, batch).

    ``skip``: keys of applications he took back with Undo; they wait for him from then on.
    """
    from openrole.db.session import session_scope

    now = datetime.now(timezone.utc)
    batch = "inbox-" + now.strftime("%Y%m%d-%H%M%S")
    with session_scope() as session:
        obvious, waiting = split_obvious(session, [e for e in entries if e.get("key") not in skip])
        waiting += [e for e in entries if e.get("key") in skip]
        added = _add_to_tracker(session, obvious, mark={"batch": batch, "at": now.isoformat()})
        session.commit()
    return added, waiting, batch


def undo_auto_added(batch: str) -> dict[str, Any]:
    """Remove the roles one auto-add batch created, and list their emails for him again.

    A role he already worked on (status changed, messages or an application record) stays.
    """
    from sqlalchemy import func, select

    from openrole.db.models import Application, Job, Outreach
    from openrole.db.session import session_scope

    restored: list[dict[str, Any]] = []
    kept = 0
    with session_scope() as session:
        for job in session.scalars(select(Job).where(Job.source_platform == "email")):
            mark = (job.raw_payload or {}).get("auto_added") or {}
            if mark.get("batch") != batch:
                continue
            worked = (
                job.status.value != mark.get("status")
                or session.scalar(select(func.count()).select_from(Outreach).where(Outreach.job_id == job.id))
                or session.scalar(select(func.count()).select_from(Application).where(Application.job_id == job.id))
            )
            if worked:
                kept += 1
                continue
            if job.raw_payload.get("inbox_entry"):
                restored.append(job.raw_payload["inbox_entry"])
            session.delete(job)
        session.commit()
    state = load_state()
    listed = {e.get("key") for e in state.get("untracked") or []}
    state["untracked"] = [e for e in restored if e.get("key") not in listed] + list(state.get("untracked") or [])
    # Never added by itself again: from now on these wait for him in the list.
    state["no_auto_add"] = sorted(set(state.get("no_auto_add") or []) | {e.get("key") for e in restored})
    if (state.get("auto_added") or {}).get("batch") == batch:
        state["auto_added"] = {**state["auto_added"], "undone_at": datetime.now(timezone.utc).isoformat()}
    _save_state(state)
    return {"removed": len(restored), "kept": kept}


# ------------------------------------------------------------------ entry point


def sync_inbox(*, apply: bool = True, sources: list[MailSource] | None = None, since_days: int = 200) -> dict[str, Any]:
    """Read every connected mailbox and update outreach and job statuses."""
    from openrole.config import get_settings
    from openrole.db.session import session_scope

    if sources is None:
        from openrole.integrations.gmail_reader import open_mailboxes

        sources = open_mailboxes()
    result: dict[str, Any] = {
        "accounts": [s.account for s in sources], "applied": apply, "replies": [], "bounces": [],
        "linkedin_accepted": [], "status_changes": [], "possible": [], "unmatched": [], "signals": 0,
        "sent_dates_backfilled": 0, "drafts_found_sent": 0, "untracked": [],
        "started_at": datetime.now(timezone.utc).isoformat(),
    }
    if not sources:
        result["error"] = "No mailbox connected. Run scripts/connect_gmail.py."
        return result
    ignore = {s.strip().lower() for s in (getattr(get_settings(), "inbox_ignore_senders", None) or "").split(",")
              if s.strip()}
    since = datetime.now(timezone.utc) - timedelta(days=since_days)
    result["account_errors"] = []
    with session_scope() as session:
        for source in sources:
            # One expired mailbox must not block the others; each change below stands on its own.
            try:
                _sync_outreach(session, source, result, since_days=since_days)
                _sync_linkedin(session, source, result, since=since)
                _sync_applications(session, source, result, since=since, ignore_senders=ignore)
            except Exception as exc:  # noqa: BLE001 - reported per account, never silently dropped
                message = str(exc) if isinstance(exc, RuntimeError) else f"{type(exc).__name__}: {exc}"
                result["account_errors"].append({"account": source.account, "error": message[:300]})
        if len(result["account_errors"]) == len(sources):
            result["error"] = result["account_errors"][0]["error"]
        if apply:
            session.commit()
        else:
            session.rollback()
    result["finished_at"] = datetime.now(timezone.utc).isoformat()
    if apply:
        state = load_state()
        state["account_errors"] = result["account_errors"]
        if not result.get("error"):
            if get_settings().inbox_auto_add_applications and result["untracked"]:
                added, result["untracked"], batch = auto_add_obvious(
                    result["untracked"], skip=set(state.get("no_auto_add") or []))
                result["auto_added"] = added
                if added:
                    state["auto_added"] = {"batch": batch, "at": result["finished_at"], "jobs": added}
            state["untracked"] = result["untracked"]  # for "Add to tracker" (import_untracked)
            state["last_sync_at"] = result["finished_at"]
            state["last_result"] = {k: (len(v) if isinstance(v, list) else v) for k, v in result.items()}
        _save_state(state)
    return result
