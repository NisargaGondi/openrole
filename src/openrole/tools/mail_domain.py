"""Which domain do a company's employees actually receive mail at?

The company domain is the website (good for Apollo and people search), but it
is not always where mail goes: notion.so has no mail server (staff are on
makenotion.com), nor do googledeepmind.com, fal.com and wisdomai.com. Guessed
addresses on those domains bounce, in the candidate's name. This checks the MX
record and, if there is none, finds the real mail domain: first from addresses
we already hold for real people at the company, then from a short list of
alternates (makenotion.com, fal.ai, wisdom.ai, deepmind.com) that have a mail
server AND show up as "@domain" next to the company name in a web search.
"""

from __future__ import annotations

import re
from collections import Counter
from datetime import datetime, timezone
from functools import lru_cache
from typing import Any, Iterable

_GENERIC_WORDS = frozenset(
    {"the", "inc", "llc", "ltd", "labs", "lab", "joint", "venture", "group", "company", "corp", "technologies",
     "technology", "systems", "security", "health", "global", "usa", "and"}
)
_FREE_MAIL = frozenset({"gmail.com", "outlook.com", "hotmail.com", "yahoo.com", "icloud.com", "proton.me"})


_MX_CACHE: dict[str, bool] = {}


@lru_cache(maxsize=64)
def _dns_works(_bucket: int) -> bool:
    """Can we resolve anything at all? (cached per 5-minute bucket)"""
    try:
        import dns.resolver

        return bool(dns.resolver.resolve("gmail.com", "MX", lifetime=4))
    except Exception:  # noqa: BLE001
        return False


def has_mx(domain: str) -> bool | None:
    """True if the domain publishes a mail server, False if it clearly does not
    (no MX, null MX, or DNS for it is broken while other lookups work), None when
    DNS could not be checked at all (offline). Definite answers are cached."""
    domain = (domain or "").strip().lower().lstrip("@")
    if not domain or "." not in domain:
        return False
    if domain in _MX_CACHE:
        return _MX_CACHE[domain]
    try:
        import dns.exception
        import dns.resolver
    except ImportError:
        return None
    try:
        answers = dns.resolver.resolve(domain, "MX", lifetime=4)
        # A "null MX" (0 .) means the domain explicitly takes no mail.
        result = any(str(r.exchange).strip(".") for r in answers)
    except (dns.resolver.NXDOMAIN, dns.resolver.NoAnswer, dns.resolver.NoNameservers):
        result = False
    except dns.exception.DNSException:
        # Timeout/SERVFAIL for this domain only (spacexai.com): mail cannot reach it either.
        import time

        if not _dns_works(int(time.time() // 300)):
            return None
        result = False
    _MX_CACHE[domain] = result
    return result


def warm_mx(domains: Iterable[str], *, workers: int = 16) -> None:
    """Look up many domains at once so later has_mx calls hit the cache."""
    todo = {d.strip().lower() for d in domains if d and "." in d} - set(_MX_CACHE)
    if len(todo) < 2:
        return
    from concurrent.futures import ThreadPoolExecutor

    with ThreadPoolExecutor(max_workers=min(workers, len(todo))) as pool:
        list(pool.map(has_mx, todo))


def _unique(items: Iterable[str]) -> list[str]:
    seen: set[str] = set()
    out = []
    for item in items:
        if item and item not in seen:
            seen.add(item)
            out.append(item)
    return out


def alternate_mail_domains(company_name: str, website_domain: str) -> list[str]:
    website = (website_domain or "").lower().strip()
    base = website.split(".")[0] if website else ""
    slug = re.sub(r"[^a-z0-9]+", "", (company_name or "").lower())
    words = [w for w in re.findall(r"[a-z0-9]+", (company_name or "").lower()) if len(w) >= 3 and w not in _GENERIC_WORDS]
    stems = [base, slug]
    stems += [s[:-2] for s in (base, slug) if s.endswith("ai") and len(s) > 5]  # wisdomai -> wisdom
    if len(words) > 1:
        stems.append("".join(words[:2]))  # "TikTok USDS Joint Venture" -> tiktokusds
        stems += sorted(words, key=len, reverse=True)  # "Google DeepMind" -> deepmind, google
    out = []
    for s in _unique(stems):
        if len(s) < 2:
            continue
        out += [f"make{s}.com", f"{s}.ai", f"{s}.com", f"{s}hq.com", f"get{s}.com", f"{s}.io", f"{s}.co"]
    return [d for d in _unique(out) if d != website]


def _web_confirms(domain: str, company_name: str) -> bool:
    """An "@domain" address appears in a search result about the company."""
    try:
        from openrole.tools.web_search import is_configured, search_web
    except ImportError:
        return False
    if not is_configured():
        return False
    try:
        rows = search_web(f'"@{domain}" {company_name} email', max_results=5, search_depth="basic") or []
    except Exception:  # noqa: BLE001
        return False
    # Every distinctive word of the name must appear ("tiktok" alone matched a
    # tiktok.ai address for "TikTok USDS Joint Venture").
    words = [w for w in re.findall(r"[a-z0-9]+", company_name.lower()) if len(w) >= 3 and w not in _GENERIC_WORDS]
    words = words or [re.sub(r"[^a-z0-9]+", "", company_name.lower())]
    # A real address (name@domain) on an actual page. The search engine's own
    # summary row (no URL) once "confirmed" spacex.ai by saying it found none.
    address = re.compile(rf"[a-z0-9][a-z0-9._%+-]*@{re.escape(domain.lower())}\b")
    for row in rows:
        if not str(row.get("url") or "").startswith("http"):
            continue
        text = " ".join(str(row.get(k) or "") for k in ("title", "content", "url")).lower()
        squashed = re.sub(r"[^a-z0-9@.]+", "", text)
        if address.search(text) and all(w in text or w in squashed for w in words):
            return True
    return False


def resolve_mail_domain(
    company_name: str,
    website_domain: str | None,
    *,
    known_emails: Iterable[str] = (),
    max_web_checks: int = 4,
) -> dict[str, Any] | None:
    """{"domain", "source"} for guessing employee addresses, or None if no
    deliverable domain could be confirmed (then: LinkedIn only, no guessed email)."""
    website = (website_domain or "").strip().lower().lstrip("@")

    domains = Counter(
        e.rsplit("@", 1)[1].lower()
        for e in known_emails
        if e and "@" in e and e.rsplit("@", 1)[1].lower() not in _FREE_MAIL
    )
    known = [(d, n) for d, n in domains.most_common(3) if has_mx(d) is not False]
    website_mx = has_mx(website) if website else False
    if website and website_mx is not False:
        # A working website domain stays unless 2+ real addresses agree on another
        # (one stray address at nosolab.com should not move everyone off noso.so).
        if known and known[0][0] != website and known[0][1] >= 2 and website not in domains:
            return {"domain": known[0][0], "source": "known_contacts"}
        return {"domain": website, "source": "website" if website_mx else "website_unchecked"}
    if known:
        return {"domain": known[0][0], "source": "known_contacts"}

    checks = 0
    for alt in alternate_mail_domains(company_name, website):
        if checks >= max_web_checks:
            break
        if not has_mx(alt):
            continue
        checks += 1
        if _web_confirms(alt, company_name):
            return {"domain": alt, "source": "web_confirmed_alternate"}
    return None


def company_mail_domain(session, company, *, refresh: bool = False) -> str | None:
    """Cached on company.metadata_json["mail_domain"]. Uses real (not AI-guessed)
    addresses already stored for this company as the strongest signal."""
    from sqlalchemy import select

    from openrole.db.models import Contact

    meta = dict(company.metadata_json or {})
    cached = meta.get("mail_domain")
    if isinstance(cached, dict) and not refresh and cached.get("website") == (company.domain or ""):
        return cached.get("domain") or None

    known = []
    for email, cmeta in session.execute(
        select(Contact.email, Contact.metadata_json).where(Contact.company_id == company.id, Contact.email.is_not(None))
    ).all():
        cmeta = cmeta or {}
        if cmeta.get("email_ai_generated") and not cmeta.get("careershift_email"):
            continue
        known.append(str(email))
    found = resolve_mail_domain(company.name, company.domain, known_emails=known)
    meta["mail_domain"] = {
        "domain": (found or {}).get("domain"),
        "source": (found or {}).get("source") or "none_deliverable",
        "website": company.domain or "",
        "checked_at": datetime.now(timezone.utc).isoformat(),
    }
    company.metadata_json = meta
    return (found or {}).get("domain")
