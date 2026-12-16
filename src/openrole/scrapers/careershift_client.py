"""CareerShift contact search via local Playwright session (CMU member login).

Security model mirrors Handshake:
- Browser profile at ~/.openrole/careershift/profile (local cookies only).
- No credentials stored in OpenRole code or .env.
- Run `python scripts/careershift_login.py` once to save your session.
"""

from __future__ import annotations

import asyncio
import unicodedata
import threading
import os
import re
from pathlib import Path
from typing import Any

from openrole.scrapers.email_utils import clean_email

from openrole.scrapers.browser_headless import scrape_headless_enabled
from openrole.scrapers.careershift_auth import (
    APP_LOGIN_URL,
    CMU_SIGNUP_URL,
    CONTACTS_SEARCH_URL,
)
from openrole.scrapers.handshake_client import patchright_browser_ready

PROFILE_DIR = Path.home() / ".openrole" / "careershift" / "profile"

# app.careershift.com contacts search UI (verified via scripts/careershift_inspect.py)
_CONTACTS_API_PATH = "/api/v2/contacts/search"
_COMPANY_COMBO_INPUT = 'input[role="combobox"][data-active-item="true"]'
_RESULT_CARD = '[class*="jobCard"][role="button"]'
_EMAIL_ON_PAGE_RE = re.compile(r"[a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,}", re.I)
_DEFAULT_BATCH_TIMEOUT_S = 120.0
_MAX_DETAIL_PER_QUERY = 8
_MAX_EMAIL_WAIT_S = 3.0

_PATCHRIGHT_HINT = (
    "Patchright Chromium is missing. Run once:\n"
    "  bash scripts/install_careershift.sh\n"
    "or: python -m patchright install chromium"
)

_LOGIN_HINT = (
    "No CareerShift login profile found. Run once:\n"
    "  python scripts/careershift_login.py --clear-profile --force\n"
    "Session stays in ~/.openrole/careershift/profile on your machine only."
)


class CareerShiftNotConfiguredError(RuntimeError):
    pass


class CareerShiftSessionError(RuntimeError):
    pass


class CareerShiftSearchError(RuntimeError):
    pass


def patchright_installed() -> bool:
    try:
        import patchright  # noqa: F401

        return True
    except ImportError:
        return False


def profile_ready() -> bool:
    return PROFILE_DIR.exists() and any(PROFILE_DIR.iterdir())


def is_ready() -> bool:
    return patchright_installed() and patchright_browser_ready() and profile_ready()


def _headless() -> bool:
    return scrape_headless_enabled("OPENROLE_CAREERSHIFT_HEADLESS", default=True)


def search_contacts(
    *,
    company_name: str,
    location: str | None = None,
    position_keywords: list[str] | None = None,
    school_name: str | None = None,
    max_results: int = 25,
) -> list[dict[str, Any]]:
    """Search CareerShift contacts; returns Apollo-shaped person dicts."""
    results = search_contacts_batch(
        [
            {
                "company_name": company_name,
                "location": location,
                "position_keywords": position_keywords,
                "school_name": school_name,
                "max_results": max_results,
            }
        ]
    )
    return results


def search_contacts_batch(queries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Run multiple CareerShift searches in one browser session."""
    if not queries:
        return []
    if not patchright_installed():
        raise CareerShiftNotConfiguredError(
            "Install CareerShift support: pip install 'openrole[careershift]'"
        )
    if not patchright_browser_ready():
        raise CareerShiftNotConfiguredError(_PATCHRIGHT_HINT)
    if not profile_ready():
        raise CareerShiftNotConfiguredError(_LOGIN_HINT)

    try:
        timeout = _batch_timeout_s()
        return _route_search_batch(queries)
    except asyncio.TimeoutError as exc:
        raise CareerShiftSearchError(
            f"CareerShift search timed out after {int(timeout)}s. "
            "Run fewer jobs at once, or raise OPENROLE_CAREERSHIFT_BATCH_TIMEOUT_S."
        ) from exc
    except (CareerShiftSessionError, CareerShiftSearchError):
        raise
    except Exception as exc:
        raise CareerShiftSearchError(
            f"CareerShift browser automation failed: {type(exc).__name__}: {exc}"
        ) from exc


_manual_lookup = threading.Lock()


def fetch_contact_email(*, company_name: str, full_name: str, title: str | None = None) -> dict[str, Any]:
    if not _manual_lookup.acquire(timeout=5):
        return {"ok": False, "error": "Another CareerShift lookup is running. Retry when it finishes."}
    try:
        return _fetch_contact_email(company_name=company_name, full_name=full_name, title=title)
    finally:
        _manual_lookup.release()


def _fetch_contact_email(
    *,
    company_name: str,
    full_name: str,
    title: str | None = None,
) -> dict[str, Any]:
    """Search CareerShift for one person and open the detail panel to reveal email.

    Fallback order (stop at the first usable email):
      1. Full name + company
      2. Surname or first name + company
      3. Full name without company
    """
    if not is_ready():
        return {
            "ok": False,
            "error": "Connect CareerShift in Settings, then retry.",
        }

    company = (company_name or "").strip()
    tokens = _normalize_person_name(full_name).split()
    if len(tokens) < 2 or not company:
        return {"ok": False, "error": "A full name and employer are needed to verify this contact."}
    first_name = _first_name_for_search(full_name)
    rounds: list[tuple[str, str, bool]] = []
    # (search_name, company_filter, fill_company_combobox)
    for search_name in _careershift_search_names(full_name):
        rounds.append((search_name, company, True))
    for alias in _search_aliases(company):
        rounds.append((_careershift_search_names(full_name)[0], alias, True))
    if first_name and first_name.lower() != _normalize_person_name(full_name):
        rounds.append((first_name, company, True))
    rounds.append((tokens[-1], company, True))
    for search_name in _careershift_search_names(full_name):
        rounds.append((search_name, "", False))

    rows: list[dict[str, Any]] = []
    last_match: dict[str, Any] | None = None
    tried: list[str] = []
    trace: list[dict] = []
    try:
        for search_name, company_filter, fill_company in rounds:
            label = f"{search_name!r}" + (f" @ {company_filter}" if company_filter else " (name only)")
            if label in tried:
                continue
            tried.append(label)
            query = {
                "company_name": company_filter or company,
                "contact_name": search_name,
                "target_name": full_name,
                "contact_title": title,
                "skip_company_combobox": not fill_company,
                "max_results": 30,
                "force_detail": True,
                "max_detail": 1,
                "diagnostic": {"search": "name only" if not fill_company else
                               "alias" if company_filter != company else
                               "full name" if " " in search_name else "partial name"},
            }
            trace.append(query["diagnostic"])
            batch = search_contacts_batch_email_fetch([query])
            rows = batch or rows
            match = _verified_candidate(batch, full_name, company, title)
            if match is None:
                continue
            last_match = match
            accepted = _accepted_email_from_match(
                match,
                full_name=full_name,
                company_name=company or None,
            )
            if accepted:
                email, fields = accepted
                return {
                    "ok": True,
                    "email": email,
                    "fields": fields,
                    "raw": match,
                    "search_round": label,
                    "trace": trace,
                }
            if query["diagnostic"].get("limit"):
                return {"ok": False, "error": "CareerShift’s contact limit was reached. Use LinkedIn for now.", "trace": trace}
            if query["diagnostic"].get("revealed"):
                # The search index can show the address only after the profile
                # opens. Search once more and do not click reveal again.
                check = {**query, "force_detail": False, "skip_detail": True,
                         "diagnostic": {"search": "refresh"}}
                trace.append(check["diagnostic"])
                refreshed = _verified_candidate(search_contacts_batch_email_fetch([check]),
                                                full_name, company, title)
                if refreshed and _same_revealed_profile(match, refreshed):
                    verified = _accepted_email_from_match(refreshed, full_name=full_name, company_name=company)
                    if verified:
                        return {"ok": True, "email": verified[0], "fields": verified[1], "raw": refreshed,
                                "search_round": label, "trace": trace}
                break
            if query["diagnostic"].get("panel_name"):
                break
    except CareerShiftSessionError:
        return {"ok": False, "error": "Sign in to CareerShift again in Settings, then retry."}
    except (CareerShiftNotConfiguredError, CareerShiftSearchError) as exc:
        return {"ok": False, "error": str(exc)}
    except Exception as exc:
        if "Singleton" in str(exc):
            return {"ok": False, "error": "CareerShift is busy. Close its login window and retry."}
        return {"ok": False, "error": "CareerShift could not load the search. Check the connection in Settings and retry."}

    if last_match is not None:
        fields = person_to_fields(last_match)
        return {
            "ok": False,
            "error": (
                "The profile matched, but CareerShift did not show a usable work email."
            ),
            "match": fields,
            "tried": tried, "trace": trace,
        }
    if not rows:
        reason = "CareerShift did not return this full name."
        if any(t.get("name_matches") for t in trace):
            reason = "The name matched, but the employer could not be confirmed."
        if any(t.get("ambiguous") for t in trace):
            reason = "Multiple profiles matched. Check the title on LinkedIn."
        return {
            "ok": False,
            "error": reason,
            "tried": tried, "trace": trace,
        }
    return {
        "ok": False,
        "error": f"No CareerShift match for {full_name!r} at {company or 'any company'}.",
        "tried": tried,
    }


def _profile_token(row: dict[str, Any]) -> str:
    raw = str(row.get("careershift_id") or row.get("id") or "")
    return raw[3:] if raw.startswith("cs:") else raw


def _same_revealed_profile(before: dict[str, Any], after: dict[str, Any]) -> bool:
    """The refreshed row is the profile that was just opened.

    A real CareerShift id must match. The fallback id includes the email, so
    it changes when the address appears on an otherwise identical card.
    """
    left, right = _profile_token(before), _profile_token(after)
    if left and left == right:
        return True
    same_card = all((before.get(key) or "") == (after.get(key) or "")
                    for key in ("full_name", "name", "title", "company"))
    if not same_card or not left or not right:
        return False
    earlier = {key: after.get(key) for key in ("full_name", "name", "title", "company")}
    earlier["email"] = before.get("email") or ""
    return left == _stable_id(earlier) and right == _stable_id(after)


def _first_name_for_search(full_name: str) -> str | None:
    """First token with parenthetical nicknames stripped."""
    cleaned = re.sub(r"\s*\([^)]*\)", " ", full_name or "")
    tokens = re.sub(r"\s+", " ", cleaned).strip().split()
    return tokens[0] if tokens else None


def _accepted_email_from_match(
    match: dict[str, Any],
    *,
    full_name: str,
    company_name: str | None,
) -> tuple[str, dict[str, Any]] | None:
    """Return (email, fields) only when the row is a credible match for this search."""
    fields = person_to_fields(match)
    email = _work_address(fields.get("email"))
    if not email:
        return None

    if not _same_person_name(full_name, fields.get("full_name") or ""):
        return None

    org = fields.get("organization_name")
    if company_name and str(company_name).strip():
        if org and _employer_key(str(org)) != _employer_key(company_name):
            # Wrong employer (e.g. RLB email while searching Stripe).
            return None
        if not org and not _email_domain_looks_like_company(email, company_name):
            # Detail panel omitted company and domain does not look like the employer.
            return None

    return email, fields


_ALIASES = {
    "adobe": ("Adobe", "Adobe Systems"),
    "wisdomai": ("WisdomAI", "Wisdom AI"),
    "doordash": ("DoorDash", "Door Dash"),
    "cogentsecurity": ("Cogent Security", "Cogent.Security"),
}


def _legal_name(value):
    return re.sub(r"(?i)(?:[ ,.]+(?:incorporated|inc|corp|corporation|ltd|llc|plc)\.?)+$", "", (value or "").strip())


def _employer_key(value):
    key = _normalize_company_key(_legal_name(value))
    return "adobe" if key == "adobesystems" else key


def _search_aliases(company):
    names = (_legal_name(company), *_ALIASES.get(_employer_key(company), ()))
    return [n for n in dict.fromkeys(names) if n and n.casefold() != company.casefold()][:2]


def _work_address(raw):
    email = clean_email(raw)
    if not email:
        return None
    local, domain = email.split("@")
    if domain in {"gmail.com", "yahoo.com", "hotmail.com", "outlook.com", "icloud.com",
                  "proton.me", "aol.com", "live.com", "careershift.com"}:
        return None
    return None if local in {"info", "support", "contact", "sales", "help", "admin"} else email


def _email_domain_looks_like_company(email: str, company_name: str) -> bool:
    if not _work_address(email):
        return False
    labels = email.split("@")[-1].lower().split(".")
    key = _employer_key(company_name)
    return key in {_employer_key(labels[-2]), _employer_key("".join(labels[-2:]))}


def _fold_accents(value: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", value) if unicodedata.category(c) != "Mn")


def _same_person_name(target: str, candidate: str) -> bool:
    a, b = (_normalize_person_name(n).split() for n in (target, candidate))
    if min(len(a), len(b)) < 2 or a[0] != b[0] or a[-1] != b[-1]:
        return False
    if min(len(a), len(b)) == 2:
        return True
    return len(a) == len(b) and all(
        x == y or (min(len(x), len(y)) == 1 and x[:1] == y[:1])
        for x, y in ((x.rstrip("."), y.rstrip(".")) for x, y in zip(a[1:-1], b[1:-1]))
    )


def _verified_candidate(rows, name, company, title):
    """Require full identity even when the search itself was broad."""
    matches = [row for row in rows if _same_person_name(name, _display_name(row))]

    exact = [r for r in matches if _employer_key(person_to_fields(r).get("organization_name")) == _employer_key(company)]
    matches = exact or [r for r in matches if not person_to_fields(r).get("organization_name")]
    if len(matches) > 1:
        scores = [_title_match_score(r.get("title"), title) for r in matches]
        if max(scores) <= 0 or scores.count(max(scores)) != 1:
            return None
        return matches[scores.index(max(scores))]
    return matches[0] if matches else None


def _normalize_person_name(name: str) -> str:
    """Strip parenthetical nicknames: 'Theodoros (Theo) Pappas' -> 'theodoros pappas'."""
    cleaned = re.sub(r"\s*\([^)]*\)", " ", name or "")
    cleaned = re.sub(r"(?i),?\s+(?:ph\.?d|mba|shrm-cp|phr|cpa)\.?$", "", cleaned.strip())
    return " ".join(_fold_accents(cleaned).casefold().replace("’", "").replace("'", "").split())


def _name_tokens(name: str) -> set[str]:
    return {tok for tok in _normalize_person_name(name).split() if tok}


def _careershift_search_names(full_name: str) -> list[str]:
    """Search-name variants — CareerShift chokes on parenthetical nicknames in the Name field."""
    raw = full_name.strip()
    variants: list[str] = []
    seen: set[str] = set()

    def add(value: str) -> None:
        cleaned = re.sub(r"\s+", " ", value).strip()
        key = cleaned.lower()
        if cleaned and key not in seen:
            seen.add(key)
            variants.append(cleaned)

    add(_fold_accents(raw))
    add(raw)
    no_paren = re.sub(r"\s*\([^)]*\)", " ", raw)
    add(no_paren)
    tokens = no_paren.split()
    if len(tokens) >= 2:
        add(f"{tokens[0]} {tokens[-1]}")
    for variant in variants.copy():
        add(_fold_accents(variant))
    add(_normalize_person_name(no_paren))
    return variants


def _best_name_match(
    rows: list[dict[str, Any]],
    full_name: str,
    *,
    require_name_overlap: bool = False,
) -> dict[str, Any] | None:
    target = _normalize_person_name(full_name)
    if not target or not rows:
        return None
    target_parts = _name_tokens(full_name)

    best: dict[str, Any] | None = None
    best_score = -1
    for row in rows:
        fields = person_to_fields(row)
        name = _normalize_person_name(fields.get("full_name") or "")
        if not name:
            continue
        if name == target:
            return row
        parts = _name_tokens(fields.get("full_name") or "")
        overlap = len(target_parts & parts)
        score = overlap * 10
        if target in name or name in target:
            score += 5
        if fields.get("email"):
            score += 3
        if score > best_score:
            best_score = score
            best = row

    if require_name_overlap and len(rows) == 1 and best is not None:
        name_parts = _name_tokens(person_to_fields(best).get("full_name") or "")
        if target_parts & name_parts:
            return best

    if best_score >= 10:
        return best
    if require_name_overlap and best is not None and best_score >= 5:
        return best
    return rows[0] if rows and not require_name_overlap else None


def search_contacts_batch_email_fetch(queries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Use the active profile owner, otherwise launch a headless session."""
    from openrole.scrapers.careershift_ipc import daemon_running, prefer_daemon

    if prefer_daemon() and daemon_running():
        return _route_search_batch(queries)
    headless = scrape_headless_enabled("OPENROLE_CAREERSHIFT_EMAIL_FETCH_HEADLESS", default=True)
    timeout = _batch_timeout_s() + 15
    try:
        return asyncio.run(
            asyncio.wait_for(_search_contacts_batch_headless_async(queries, headless=headless), timeout=timeout)
        )
    except asyncio.TimeoutError as exc:
        raise CareerShiftSearchError(
            f"CareerShift email fetch timed out after {int(timeout)}s."
        ) from exc


async def _search_contacts_batch_headless_async(
    queries: list[dict[str, Any]],
    *,
    headless: bool,
) -> list[dict[str, Any]]:
    from openrole.scrapers.careershift_session import CareerShiftBrowserSession

    session = CareerShiftBrowserSession()
    try:
        await session.start(headless=headless)
        return await session.search_batch(queries)
    finally:
        await session.close()


def _title_for_cs_search(title: str | None, company_name: str | None = None) -> str | None:
    """Strip company suffix from titles like 'Manager - Netflix' before advanced title search."""
    if not title:
        return None
    short = title.split(",")[0].strip()
    if company_name:
        for sep in (f" - {company_name}", f" @ {company_name}", f" at {company_name}"):
            if short.endswith(sep):
                short = short[: -len(sep)].strip()
                break
    return short[:48] if short else None


def probe_careershift(*, company_name: str = "Google") -> dict[str, Any]:
    """Connectivity test for Settings diagnostics."""
    if not is_ready():
        missing = []
        if not patchright_installed():
            missing.append("patchright not installed")
        if not patchright_browser_ready():
            missing.append("Chromium missing")
        if not profile_ready():
            missing.append("not logged in")
        return {"ok": False, "error": "; ".join(missing) or "CareerShift not ready"}
    try:
        rows = search_contacts(
            company_name=company_name,
            max_results=3,
        )
        sample = None
        if rows:
            fields = person_to_fields(rows[0])
            sample = {
                "name": fields.get("full_name"),
                "title": fields.get("title"),
                "email": fields.get("email"),
                "location": fields.get("location"),
            }
        return {"ok": True, "count": len(rows), "company": company_name, "sample": sample}
    except (CareerShiftSessionError, CareerShiftSearchError) as exc:
        return {"ok": False, "error": str(exc)}
    except Exception as exc:
        return {"ok": False, "error": f"CareerShift probe failed: {type(exc).__name__}: {exc}"}


def person_to_fields(person: dict[str, Any]) -> dict[str, Any]:
    """Normalize CareerShift / merged person dict to common OpenRole fields."""
    loc_parts = [
        person.get("city"),
        person.get("state"),
        person.get("country"),
    ]
    location = person.get("location") or ", ".join(p for p in loc_parts if p) or None
    cs_id = person.get("careershift_id") or person.get("id")
    if isinstance(cs_id, str) and cs_id.startswith("cs:"):
        cs_id = cs_id[3:]
    return {
        "full_name": _display_name(person),
        "title": person.get("title"),
        "email": person.get("email"),
        "linkedin_url": person.get("linkedin_url") or person.get("linkedInUrl"),
        "location": location,
        "apollo_person_id": person.get("apollo_person_id"),
        "careershift_id": cs_id,
        "has_email": bool(person.get("email") or person.get("has_email")),
        "organization_name": person.get("company") or person.get("organization_name"),
        "raw": person,
    }


def to_ranking_person(contact: dict[str, Any]) -> dict[str, Any]:
    """Convert parsed CareerShift contact to dict compatible with people ranking."""
    cs_id = contact.get("careershift_id") or contact.get("id") or _stable_id(contact)
    first, last = _split_name(contact.get("full_name") or contact.get("name") or "")
    return {
        "id": f"cs:{cs_id}",
        "careershift_id": cs_id,
        "first_name": first,
        "last_name": last,
        "name": contact.get("full_name") or contact.get("name"),
        "title": contact.get("title"),
        "email": contact.get("email"),
        "linkedin_url": contact.get("linkedin_url"),
        "city": _city_from_location(contact.get("location")),
        "state": _state_from_location(contact.get("location")),
        "location": contact.get("location"),
        "has_email": bool(contact.get("email") or contact.get("has_email")),
        "company": contact.get("company"),
        "school": contact.get("school"),
        "_openrole_careershift": True,
    }


def _skip_detail_enrichment() -> bool:
    raw = os.environ.get("OPENROLE_CAREERSHIFT_SKIP_DETAIL", "true").strip().lower()
    return raw not in ("0", "false", "no")


def _batch_timeout_s() -> float:
    raw = os.environ.get("OPENROLE_CAREERSHIFT_BATCH_TIMEOUT_S", str(int(_DEFAULT_BATCH_TIMEOUT_S)))
    try:
        return max(30.0, float(raw))
    except ValueError:
        return _DEFAULT_BATCH_TIMEOUT_S


class _BatchBudget:
    """Hard cap so a single people-discovery run cannot hang for many minutes."""

    def __init__(self, timeout_s: float) -> None:
        self._deadline = asyncio.get_running_loop().time() + timeout_s

    @property
    def expired(self) -> bool:
        return asyncio.get_running_loop().time() >= self._deadline


async def _search_contacts_batch_async(queries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    from openrole.scrapers.careershift_session import CareerShiftBrowserSession

    session = CareerShiftBrowserSession()
    await session.start(headless=_headless())
    try:
        return await session.search_batch(queries)
    finally:
        await session.close()


def _route_search_batch(queries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    from openrole.scrapers.careershift_ipc import (
        CareerShiftDaemonError,
        CareerShiftDaemonUnavailable,
        daemon_search_batch,
        prefer_daemon,
        require_daemon,
    )

    if prefer_daemon():
        try:
            return daemon_search_batch(queries)
        except CareerShiftDaemonUnavailable:
            if require_daemon():
                raise CareerShiftSearchError(
                    "CareerShift daemon required but not running. "
                    "Start: bash scripts/run_careershift_daemon.sh"
                ) from None
        except CareerShiftDaemonError as exc:
            raise CareerShiftSearchError(str(exc)) from exc
    return asyncio.run(
        asyncio.wait_for(_search_contacts_batch_async(queries), timeout=_batch_timeout_s() + 15)
    )


async def _search_contacts_async(
    *,
    company_name: str,
    location: str | None,
    position_keywords: list[str] | None,
    school_name: str | None,
    max_results: int,
) -> list[dict[str, Any]]:
    return await _search_contacts_batch_async(
        [
            {
                "company_name": company_name,
                "location": location,
                "position_keywords": position_keywords,
                "school_name": school_name,
                "max_results": max_results,
            }
        ]
    )


async def _capture_json_response(
    response,
    sink: list[dict[str, Any]],
    *,
    company_name: str = "",
) -> None:
    try:
        if response.status >= 400:
            return
        data = await response.json()
    except Exception:
        return

    url = response.url.lower()
    if _CONTACTS_API_PATH in url and isinstance(data, dict):
        results = data.get("results")
        if not isinstance(results, list):
            return
        # Ignore CMU default Pennsylvania feed; keep company-filtered searches.
        if "companyid" not in url and company_name:
            if "state=pa" in url or "locationstate=pennsylvania" in url:
                return
        for row in results:
            if isinstance(row, dict):
                sink.append(_normalize_api_contact(row))
        return

    if "/contacts/" in url and isinstance(data, dict):
        detail = data.get("data") if isinstance(data.get("data"), dict) else data
        if isinstance(detail.get("contact"), dict):
            detail = detail["contact"]
        row = _normalize_api_contact(detail)
        if row.get("email") or row.get("has_email"):
            sink.append(row)
        return

    for row in _extract_contacts_from_json(data):
        sink.append(row)


async def _fill_contact_search(
    page,
    *,
    company_name: str,
    contact_name: str | None = None,
    school_name: str | None = None,
    location: str | None = None,
    position_keywords: list[str] | None = None,
    skip_company_combobox: bool = False,
) -> None:
    """Fill contacts search — name, company, optional school, optional title keyword."""
    await _ensure_contacts_search_ready(page)
    await _clear_search_fields(page)

    if not skip_company_combobox and company_name.strip():
        await _fill_company_combobox(page, company_name)

    if contact_name and contact_name.strip():
        name_field = page.get_by_placeholder("Name", exact=True).first
        if not await name_field.count():
            raise CareerShiftSearchError("CareerShift did not show its name field. Reconnect in Settings.")
        await _type_into_field(name_field, contact_name.strip())

    if school_name:
        school = page.get_by_placeholder("School Attended").first
        if await school.count() > 0:
            await _type_into_field(school, school_name)

    if position_keywords:
        await _enable_advanced_search(page)
        title_value = position_keywords[0]
        for pattern in (
            re.compile(r"job title", re.I),
            re.compile(r"position", re.I),
            re.compile(r"title", re.I),
        ):
            if await _fill_by_placeholder(page, pattern, title_value):
                break

    if location:
        await _enable_advanced_search(page)
        for pattern in (
            re.compile(r"location", re.I),
            re.compile(r"city", re.I),
        ):
            if await _fill_by_placeholder(page, pattern, location):
                break

    await _click_search(page)


async def _fill_company_combobox(page, company_name: str) -> None:
    """Company picker: combobox wrapper in search bar + hidden role=combobox input."""
    for attempt in range(2):
        try:
            await _fill_company_combobox_once(page, company_name)
            return
        except Exception:
            if attempt == 0:
                await _reset_search_page(page)
                continue
            raise


async def _fill_company_combobox_once(page, company_name: str) -> None:
    """Company picker: combobox wrapper in search bar + hidden role=combobox input."""
    search_btn = page.get_by_role("button", name="Search", exact=True)
    bar = search_btn.locator('xpath=ancestor::*[.//input][1]')

    wrapper = bar.locator('[class*="ComboboxInputWrapper"]').last
    if await wrapper.count() > 0:
        await wrapper.click(timeout=8_000)
    else:
        trigger = page.locator('[class*="Combobox"]').filter(
            has_text=re.compile(r"search by company", re.I)
        ).first
        await trigger.click(timeout=8_000)

    combo_input = page.locator(_COMPANY_COMBO_INPUT).first
    if await combo_input.count() == 0:
        combo_input = bar.locator('input[role="combobox"]').last
    await combo_input.wait_for(state="attached", timeout=8_000)
    await combo_input.fill(company_name)
    await _wait_for_company_options(page)

    await _select_company_option(page, company_name)


async def _locate_company_trigger(page):
    """Legacy helper — prefer _fill_company_combobox."""
    search_btn = page.get_by_role("button", name="Search", exact=True)
    bar = search_btn.locator('xpath=ancestor::*[.//input][1]')
    wrapper = bar.locator('[class*="ComboboxInputWrapper"]').last
    if await wrapper.count() > 0:
        return wrapper
    return page.get_by_text("Search by company name", exact=False).first


async def _reset_search_page(page) -> None:
    await page.goto(CONTACTS_SEARCH_URL, wait_until="domcontentloaded", timeout=30_000)
    try:
        await page.wait_for_load_state("load", timeout=8_000)
    except Exception:
        pass
    await _ensure_contacts_search_ready(page)


async def _soft_reset_between_queries(page) -> None:
    """Clear filters without a full navigation — much faster between batch queries."""
    if CONTACTS_SEARCH_URL.split("/")[-1] not in page.url:
        await _reset_search_page(page)
        return
    await _ensure_contacts_search_ready(page)
    await _clear_search_fields(page)
    try:
        await page.keyboard.press("Escape")
    except Exception:
        pass
    await asyncio.sleep(0.2)


async def _wait_for_company_options(page, *, max_wait_s: float = 2.0) -> int:
    """CareerShift loads company suggestions asynchronously — wait until stable."""
    deadline = asyncio.get_running_loop().time() + max_wait_s
    last_count = -1
    stable_reads = 0
    while asyncio.get_running_loop().time() < deadline:
        count = await page.get_by_role("option").count()
        if count == last_count and count > 0:
            stable_reads += 1
            if stable_reads >= 2:
                return count
        else:
            stable_reads = 0
        last_count = count
        await asyncio.sleep(0.25)
    return await page.get_by_role("option").count()


def _pick_company_option_index(option_texts: list[str], company_name: str) -> int:
    """Never accept a similarly named subsidiary just because it appears first."""
    fallback = alias = -1
    for idx, raw in enumerate(option_texts):
        text = raw.partition("\n")[0].partition("·")[0].strip()
        if text.lower().startswith("contains"):
            if company_name.lower() in text.lower():
                fallback = idx
            continue
        name = re.sub(r"\s+(?:https?://)?[\w.-]+\.[a-zA-Z]{2,}/?$", "", text)
        if name.casefold() == company_name.strip().casefold():
            return idx
        if _employer_key(name) == _employer_key(company_name):
            alias = idx
    return alias if alias >= 0 else fallback


async def _select_company_option(page, company_name: str) -> None:
    options = page.get_by_role("option")
    count = await options.count()
    if count == 0:
        await page.keyboard.press("Enter")
        return

    option_texts: list[str] = []
    for idx in range(count):
        option_texts.append((await options.nth(idx).inner_text()).strip())

    pick = _pick_company_option_index(option_texts, company_name)
    if pick < 0:
        await page.keyboard.press("Escape")
        return

    for label in (company_name, f"{company_name} Inc"):
        opt = page.get_by_role("option", name=label, exact=True)
        if await opt.count() > 0:
            await opt.first.click()
            return

    await options.nth(pick).click()


def _normalize_company_key(name: str | None) -> str:
    if not name:
        return ""
    return re.sub(r"[^a-z0-9]+", "", name.lower())


def _company_name_matches(row_company: str | None, target_company: str) -> bool:
    if not target_company.strip():
        return True
    if not row_company:
        return False
    row_key = _normalize_company_key(row_company)
    target_key = _normalize_company_key(target_company)
    if not row_key or not target_key:
        return False
    return row_key == target_key or target_key in row_key or row_key in target_key


def _filter_rows_by_company(rows: list[dict[str, Any]], company_name: str) -> list[dict[str, Any]]:
    if not company_name.strip():
        return rows
    matched: list[dict[str, Any]] = []
    for row in rows:
        fields = person_to_fields(row)
        org = fields.get("organization_name") or row.get("company")
        if _company_name_matches(str(org) if org else None, company_name):
            matched.append(row)
    return matched


_TITLE_STOP = frozenset(
    {
        "and",
        "the",
        "for",
        "with",
        "senior",
        "staff",
        "lead",
        "head",
        "vice",
        "president",
    }
)


def _name_overlap_score(full_name: str, row_name: str) -> int:
    target = _normalize_person_name(full_name)
    name = _normalize_person_name(row_name)
    if not name:
        return 0
    if name == target:
        return 100
    target_parts = _name_tokens(full_name)
    parts = _name_tokens(row_name)
    overlap = len(target_parts & parts)
    if len(target_parts) >= 2 and overlap < 2:
        return 0
    score = overlap * 10
    if target in name or name in target:
        score += 5
    return score


def _rows_with_name_overlap(rows: list[dict[str, Any]], full_name: str) -> list[dict[str, Any]]:
    matched: list[dict[str, Any]] = []
    for row in rows:
        if _name_overlap_score(full_name, _row_display_name(row)) >= 10:
            matched.append(row)
    return matched


def _title_tokens(title: str | None) -> set[str]:
    if not title:
        return set()
    cleaned = _title_for_cs_search(title) or title
    raw = re.sub(r"[^a-z0-9]+", " ", cleaned.lower())
    return {tok for tok in raw.split() if len(tok) > 2 and tok not in _TITLE_STOP}


def _title_match_score(row_title: str | None, target_title: str | None) -> int:
    if not target_title or not row_title:
        return 0
    row_tokens = _title_tokens(row_title)
    target_tokens = _title_tokens(target_title)
    if not row_tokens or not target_tokens:
        return 0
    overlap = len(row_tokens & target_tokens)
    if overlap == 0:
        return 0
    return overlap * 10 + min(overlap, 3) * 5


def _filter_rows_by_title(rows: list[dict[str, Any]], title: str) -> list[dict[str, Any]]:
    if not title.strip():
        return rows
    scored = [
        (row, _title_match_score(person_to_fields(row).get("title"), title)) for row in rows
    ]
    best_score = max((score for _, score in scored), default=0)
    if best_score <= 0:
        return []
    threshold = max(10, best_score - 5)
    return [row for row, score in scored if score >= threshold]


def _score_disambiguated_row(
    row: dict[str, Any],
    *,
    full_name: str,
    company_name: str | None,
    title: str | None,
) -> int:
    fields = person_to_fields(row)
    score = _name_overlap_score(full_name, fields.get("full_name") or "")
    org = fields.get("organization_name")
    if company_name and _company_name_matches(str(org) if org else None, company_name):
        score += 50
    elif company_name and org:
        score -= 40
    score += _title_match_score(fields.get("title"), title)
    if fields.get("email"):
        score += 1
    return score


def _disambiguate_contact_rows(
    rows: list[dict[str, Any]],
    *,
    full_name: str,
    company_name: str | None = None,
    title: str | None = None,
) -> dict[str, Any] | None:
    """Pick one homonym: name overlap, then company, then title, then scored tiebreak."""
    if not rows or not full_name.strip():
        return None

    candidates = _rows_with_name_overlap(rows, full_name)
    if not candidates:
        return None
    if len(candidates) == 1:
        return candidates[0]

    if company_name and str(company_name).strip():
        company_rows = _filter_rows_by_company(candidates, str(company_name))
        if company_rows:
            candidates = company_rows

    if len(candidates) == 1:
        return candidates[0]

    if title and str(title).strip():
        title_rows = _filter_rows_by_title(candidates, str(title))
        if title_rows:
            candidates = title_rows

    if len(candidates) == 1:
        return candidates[0]

    best: dict[str, Any] | None = None
    best_score = -10_000
    for row in candidates:
        score = _score_disambiguated_row(
            row,
            full_name=full_name,
            company_name=company_name,
            title=title,
        )
        if score > best_score:
            best_score = score
            best = row
    return best


def _row_display_name(row: dict[str, Any]) -> str:
    return str(row.get("full_name") or row.get("name") or "").strip()


def _prioritize_parsed_contacts(
    parsed: list[dict[str, Any]],
    *,
    contact_name: str | None,
    company_name: str | None,
    contact_title: str | None = None,
) -> list[dict[str, Any]]:
    """Put the intended person first so detail-panel fetch opens the right card."""
    if not parsed:
        return parsed

    ordered = list(parsed)
    if contact_name and str(contact_name).strip():
        best = _disambiguate_contact_rows(
            ordered,
            full_name=str(contact_name),
            company_name=company_name,
            title=contact_title,
        )
        if best is not None:
            ordered = [best] + [row for row in ordered if row is not best]
    elif company_name and str(company_name).strip():
        company_rows = _filter_rows_by_company(ordered, str(company_name))
        if company_rows:
            ordered = company_rows + [row for row in ordered if row not in company_rows]
    return ordered


def _detail_card_order(
    cards: list[dict[str, Any]],
    *,
    prefer_name: str | None,
    prefer_company: str | None = None,
    prefer_title: str | None = None,
    max_detail: int,
) -> list[int]:
    """Choose which result-card indices to open — prefer name, then company, then title."""
    if not cards or max_detail <= 0:
        return []
    scan_count = min(len(cards), _MAX_DETAIL_PER_QUERY)
    open_count = min(scan_count, max_detail)
    scan_cards = cards[:scan_count]
    if not prefer_name:
        return list(range(open_count))

    rows = [to_ranking_person(card) for card in scan_cards]
    best = _disambiguate_contact_rows(
        rows,
        full_name=prefer_name,
        company_name=prefer_company,
        title=prefer_title,
    )
    if best is None:
        return list(range(open_count))

    best_name = _normalize_person_name(_row_display_name(best))
    pick: int | None = None
    for idx, card in enumerate(scan_cards):
        card_name = _normalize_person_name(str(card.get("full_name") or ""))
        if card_name != best_name:
            continue
        if prefer_company:
            org = card.get("company")
            if _company_name_matches(str(org) if org else None, prefer_company):
                pick = idx
                break
        elif pick is None:
            pick = idx
    if pick is None:
        return list(range(open_count))
    ordered = [pick] + [idx for idx in range(scan_count) if idx != pick]
    return ordered[:max_detail]


async def _result_cards_parsed(page) -> list[dict[str, Any]]:
    cards = page.locator(_RESULT_CARD)
    count = await cards.count()
    parsed_cards: list[dict[str, Any]] = []
    for idx in range(count):
        try:
            text = (await cards.nth(idx).inner_text()).strip()
        except Exception:
            text = ""
        parsed = _parse_result_card_text(text)
        if parsed and parsed.get("full_name"):
            parsed_cards.append(parsed)
            continue
        first_line = text.splitlines()[0].strip() if text else ""
        parsed_cards.append({"full_name": first_line})
    return parsed_cards


async def _enrich_contacts_from_detail_panels(
    page,
    contacts: list[dict[str, Any]],
    *,
    max_detail: int = _MAX_DETAIL_PER_QUERY,
    budget: _BatchBudget | None = None,
    prefer_name: str | None = None,
    prefer_company: str | None = None,
    prefer_title: str | None = None,
    targeted: bool = False,
    diagnostic: dict | None = None,
) -> list[dict[str, Any]]:
    """Open top result cards and click View Contact Details to reveal email."""
    if not contacts:
        return contacts

    enriched = list(contacts)
    cards = page.locator(_RESULT_CARD)
    card_count = await cards.count()
    parsed_cards = await _result_cards_parsed(page)
    card_indices = _detail_card_order(
        parsed_cards,
        prefer_name=prefer_name or (_row_display_name(enriched[0]) if enriched else None),
        prefer_company=prefer_company,
        prefer_title=prefer_title,
        max_detail=min(card_count, max_detail, _MAX_DETAIL_PER_QUERY),
    )

    if targeted:
        card = _verified_candidate(parsed_cards, prefer_name, prefer_company, prefer_title)
        candidate = _verified_candidate(enriched, prefer_name, prefer_company, prefer_title)
        if diagnostic is not None:
            diagnostic.update(cards=len(parsed_cards), matched_card=bool(card))
        if not card or not candidate or clean_email(candidate.get("email")):
            return enriched
        card_indices = [parsed_cards.index(card)]

    for card_idx in card_indices:
        if budget and budget.expired:
            break
        try:
            await cards.nth(card_idx).click(timeout=4_000)
            await asyncio.sleep(0.35)
            revealed = await _reveal_contact_details(page)
            if diagnostic is not None:
                diagnostic["revealed"] = bool(revealed)
            detail = await _read_contact_detail_panel(
                page, already_revealed=True, expected_name=prefer_name if targeted else None
            )
            if diagnostic is not None:
                diagnostic.update(panel_name=bool(detail and _same_person_name(prefer_name, detail.get("full_name") or "")),
                                  panel_email=bool(detail and detail.get("email")))
            if targeted and diagnostic is not None and not (detail and detail.get("email")):
                diagnostic.update(await page.evaluate(r"""() => {
                    const text = document.body.innerText;
                    return {page_addresses: (text.match(/[\w.+%-]+@[\w.-]+\.[a-z]{2,}/gi) || []).length,
                            mailto: document.querySelectorAll('a[href^="mailto:"]').length,
                            limit: /(?:limit|quota) (?:has been )?(?:reached|exceeded)|out of credits/i.test(text),
                            unavailable: /no email|email (?:not |un)available/i.test(text)};
                }"""))
            if not detail:
                continue
            if targeted:
                if not _same_person_name(prefer_name, detail.get("full_name") or ""):
                    continue
                target = candidate
            else:
                target = _match_contact_row(enriched, detail, card_idx)
            if target is None:
                continue
            _merge_detail_into_contact(target, detail)
        except Exception:
            continue

    return enriched


def _match_contact_row(
    enriched: list[dict[str, Any]],
    detail: dict[str, Any],
    card_index: int,
) -> dict[str, Any] | None:
    name_key = _normalize_person_name(detail.get("full_name") or "")
    for row in enriched:
        if _normalize_person_name(_row_display_name(row)) == name_key:
            return row
    if card_index < len(enriched):
        return enriched[card_index]
    return None


def _merge_detail_into_contact(target: dict[str, Any], detail: dict[str, Any]) -> None:
    for key in ("email", "location", "title", "phone", "mobile"):
        val = detail.get(key)
        if key == "email":
            val = clean_email(val)
        field = "phone" if key == "mobile" else key
        if val and not target.get(field):
            target[field] = val
    target["has_email"] = bool(clean_email(target.get("email")))
    target["detail_panel_fetched"] = True


async def _reveal_contact_details(page) -> bool:
    """Reveal one profile, whether the control is a link or a button."""
    for locator in (
        page.get_by_role("link", name=re.compile(r"view contact details", re.I)),
        page.get_by_role("button", name=re.compile(r"view contact details", re.I)),
    ):
        try:
            count = min(await locator.count(), 2)
        except Exception:
            count = 0
        for idx in range(count):
            try:
                item = locator.nth(idx)
                if not await item.is_visible():
                    continue
                await item.click(timeout=3_000)
                await asyncio.sleep(0.4)
                return True
            except Exception:
                continue
    return False


_PROFILE_HEADINGS = 'main h1, main h2, main h3, [class*="contact"] :is(h1,h2,h3), [role="dialog"] [role="heading"]'


async def _wait_for_real_email(page, *, expected_name=None, timeout_s: float = _MAX_EMAIL_WAIT_S) -> str | None:
    deadline = asyncio.get_running_loop().time() + timeout_s
    while asyncio.get_running_loop().time() < deadline:
        email = await _extract_email_from_page(page, expected_name=expected_name)
        if email:
            return email
        await asyncio.sleep(0.35)
    return None


async def _extract_email_from_page(page, *, expected_name=None) -> str | None:
    if expected_name:
        # Inspect the nearest email-bearing container of the selected profile.
        # Never take a page-wide mailto from a neighbour or the support footer.
        panels = await page.locator(_PROFILE_HEADINGS).evaluate_all(r"""headings => headings.map(h => {
            for (let p = h.parentElement; p && !p.matches("main,body,html"); p = p.parentElement) {
                if (p.querySelectorAll(h.tagName).length > 1 || p.querySelector('[role="listbox"]')) break;
                const text = [p.innerText, ...Array.from(p.querySelectorAll('a[href^="mailto:"]'),
                    a => a.href.split("?")[0])].join(" ");
                if (text.includes("@")) return [h.innerText, text];
            }
            return [h.innerText, ""];
        })""")
        found = {email for name, text in panels if _same_person_name(expected_name, name)
                 for raw in re.findall(r"[\w.+%-]+@[\w.-]+\.[A-Za-z]{2,}", text)
                 if (email := _work_address(raw))}
        return next(iter(found)) if len(found) == 1 else None
    try:
        mailto = page.locator('a[href^="mailto:"]').first
        if await mailto.count() > 0:
            href = await mailto.get_attribute("href") or ""
            raw = href.replace("mailto:", "").split("?")[0].strip()
            email = clean_email(raw)
            if email:
                return email
    except Exception:
        pass

    for selector in (
        'tr:has-text("Email") td >> nth=1',
        '[data-testid*="email" i]',
        '[class*="email" i]',
    ):
        try:
            loc = page.locator(selector).first
            if await loc.count() == 0:
                continue
            text = (await loc.inner_text()).strip()
            email = clean_email(text)
            if email:
                return email
        except Exception:
            continue

    try:
        body = await page.locator("main").inner_text()
    except Exception:
        return None
    return _scan_text_for_email(body)


def _scan_text_for_email(text: str) -> str | None:
    for match in _EMAIL_ON_PAGE_RE.finditer(text or ""):
        email = clean_email(match.group())
        if email and not email.endswith("@careershift.com"):
            return email
    return None


async def _ensure_contacts_search_ready(page) -> None:
    """Wait for search UI; click sidebar link if the form is not mounted yet."""
    if await _search_form_visible(page):
        return

    for link_text in ("Search Contacts", "Search contacts"):
        link = page.get_by_role("link", name=link_text).first
        try:
            if await link.count() > 0:
                await link.click(timeout=5_000)
                await asyncio.sleep(0.8)
                break
        except Exception:
            continue

    if not await _search_form_visible(page):
        await page.goto(CONTACTS_SEARCH_URL, wait_until="domcontentloaded", timeout=60_000)

    await _wait_for_search_ui(page)


async def _search_form_visible(page) -> bool:
    try:
        if await page.get_by_role("button", name=re.compile(r"^Search$", re.I)).count() == 0:
            return False
        _, count = await _main_search_fields(page)
        return count >= 2
    except Exception:
        return False


async def _wait_for_search_ui(page, *, timeout_ms: int = 25_000) -> None:
    search_btn = page.get_by_role("button", name=re.compile(r"^Search$", re.I)).first
    try:
        await search_btn.wait_for(state="visible", timeout=timeout_ms)
    except Exception as exc:
        raise CareerShiftSearchError(
            "CareerShift search form did not load (Search button missing). "
            "Re-login: python scripts/careershift_login.py --force"
        ) from exc

    deadline = asyncio.get_running_loop().time() + (timeout_ms / 1000)
    while asyncio.get_running_loop().time() < deadline:
        if await _search_form_visible(page):
            return
        await asyncio.sleep(0.25)

    raise CareerShiftSearchError(
        "CareerShift search fields not found. The contacts page UI may have changed."
    )


async def _main_search_fields(page):
    """Visible Name / School / Company fields in the search bar."""
    search_btn = page.get_by_role("button", name=re.compile(r"^Search$", re.I)).first
    if await search_btn.count() > 0:
        bar_inputs = search_btn.locator(
            'xpath=ancestor::*[.//input or .//*[@role="textbox"] or .//*[@role="combobox"]][1]'
        ).locator('input:visible, [role="combobox"]:visible, [role="textbox"]:visible')
        bar_count = await bar_inputs.count()
        if bar_count >= 2:
            return bar_inputs, bar_count

    for root_sel in ("main", '[class*="content" i]', "body"):
        root = page.locator(root_sel).first
        fields = root.locator('input:visible, [role="combobox"]:visible, [role="textbox"]:visible')
        count = await fields.count()
        if count >= 2:
            return fields, count

    fields = page.locator('input:visible, [role="combobox"]:visible, [role="textbox"]:visible')
    return fields, await fields.count()


async def _type_into_field(field, value: str) -> None:
    await field.scroll_into_view_if_needed()
    await field.click()
    try:
        await field.fill("")
        await field.fill(value)
    except Exception:
        await field.press("Control+A")
        await field.press("Backspace")
        await field.press_sequentially(value, delay=35)


async def _clear_search_fields(page) -> None:
    for placeholder in ("Name", "School Attended"):
        try:
            field = page.get_by_placeholder(placeholder).first
            if await field.count() > 0:
                await field.fill("")
        except Exception:
            pass


async def _enable_advanced_search(page) -> None:
    switch = page.get_by_role("switch").first
    try:
        if await switch.count() > 0:
            if not await switch.is_checked():
                await switch.check()
            return
    except Exception:
        pass

    for locator in (
        page.locator('label:has-text("Advanced")'),
        page.get_by_text("Advanced", exact=True),
    ):
        try:
            if await locator.count() > 0:
                await locator.first.click()
                await asyncio.sleep(0.4)
                return
        except Exception:
            continue


async def _fill_by_placeholder(page, pattern: re.Pattern[str], value: str) -> bool:
    field = page.get_by_placeholder(pattern).first
    try:
        if await field.count() == 0:
            return False
        await field.wait_for(state="visible", timeout=5_000)
        await _type_into_field(field, value)
        return True
    except Exception:
        return False


async def _click_search(page) -> None:
    btn = page.get_by_role("button", name="Search", exact=True)
    try:
        async with page.expect_response(
            lambda r: _CONTACTS_API_PATH in r.url.lower() and r.status < 400,
            timeout=12_000,
        ):
            await btn.click(timeout=6_000)
    except Exception:
        await btn.click(timeout=6_000)
        await asyncio.sleep(0.8)


async def _page_has_no_results(page) -> bool:
    try:
        return await page.get_by_text("No Contacts Found", exact=False).count() > 0
    except Exception:
        return False


async def _wait_for_results(page, *, company_name: str, timeout_ms: int = 12_000) -> None:
    """Wait until CareerShift shows results OR an explicit empty state."""
    _ = company_name
    terminal = page.get_by_text(re.compile(r"Contacts Found|No Contacts Found", re.I))
    try:
        await terminal.first.wait_for(state="visible", timeout=timeout_ms)
    except Exception:
        await asyncio.sleep(1.0)


async def _assert_company_results(page, *, company_name: str) -> None:
    _ = page, company_name


async def _parse_results_from_dom(page, *, max_results: int = 25) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    cards = page.locator(_RESULT_CARD)
    count = await cards.count()

    for idx in range(min(count, max_results * 2)):
        try:
            text = (await cards.nth(idx).inner_text()).strip()
        except Exception:
            continue
        parsed = _parse_result_card_text(text)
        if parsed:
            rows.append(parsed)
        if len(rows) >= max_results:
            break

    return rows


def _parse_result_card_text(text: str) -> dict[str, Any] | None:
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    if len(lines) < 2:
        return None
    name = lines[0]
    if not _looks_like_person_name(name):
        return None
    meta = lines[1]
    if "|" not in meta:
        return None
    company, _, title = meta.partition("|")
    company = company.strip()
    title = title.strip()
    return {
        "careershift_id": _stable_id({"full_name": name, "title": title, "company": company}),
        "full_name": name,
        "company": company or None,
        "title": title or None,
    }


def _api_email(row):
    work, untyped = set(), set()

    def add(item, preferred=False):
        if isinstance(item, list):
            for value in item:
                add(value, preferred)
        elif isinstance(item, dict):
            kind = str(item.get("type") or item.get("label") or "").lower()
            if kind not in {"personal", "home", "private"}:
                add(item.get("address") or item.get("email") or item.get("emailAddress") or item.get("value"),
                    preferred or kind in {"work", "business", "professional"})
                add(item.get("work"), True)
        elif isinstance(item, str) and (email := _work_address(item)):
            (work if preferred else untyped).add(email)

    for field in ("workEmail", "businessEmail", "emailAddress", "email", "emails", "emailAddresses"):
        add(row.get(field), field in {"workEmail", "businessEmail"})
    choices = work or untyped
    return next(iter(choices)) if len(choices) == 1 else None


def _normalize_api_contact(row: dict[str, Any]) -> dict[str, Any]:
    loc_parts = [row.get("city"), row.get("state"), row.get("country")]
    location = row.get("location") or ", ".join(str(p) for p in loc_parts if p) or None
    cs_id = row.get("externalId") or row.get("lookupKey") or row.get("id")
    full = (row.get("name") or f"{row.get('firstName', '')} {row.get('lastName', '')}").strip()
    email = _api_email(row)
    company = row.get("companyName") or row.get("company")
    if isinstance(company, dict):
        company = company.get("companyName") or company.get("name")
    return {
        "careershift_id": str(cs_id) if cs_id else _stable_id({"full_name": full, "company": company, "title": row.get("jobTitle") or row.get("title")}),
        "full_name": full or "Unknown",
        "title": row.get("jobTitle") or row.get("title"),
        "email": email,
        "location": location,
        "linkedin_url": row.get("linkedinUrl"),
        "company": company,
        "school": row.get("schoolAttended"),
        "has_email": bool(row.get("hasEmail") or email),
    }


async def _read_contact_detail_panel(
    page,
    *,
    already_revealed: bool = False,
    expected_name: str | None = None,
) -> dict[str, Any] | None:
    if not already_revealed:
        await _reveal_contact_details(page)
    email = await _wait_for_real_email(page, expected_name=expected_name, timeout_s=_MAX_EMAIL_WAIT_S)
    if not email and not expected_name:
        await _reveal_contact_details(page)
        email = await _wait_for_real_email(page, timeout_s=_MAX_EMAIL_WAIT_S)
    if not email and not expected_name:
        email = clean_email(await _read_label_value(page, "Email"))

    location = await _read_label_value(page, "Location")
    title = await _read_label_value(page, "Title") or await _read_label_value(page, "Job Title")
    phone = await _read_label_value(page, "Mobile") or await _read_label_value(page, "Phone")

    name = None
    headings = page.locator(_PROFILE_HEADINGS)
    for heading in await headings.all_inner_texts():
        candidate_name = heading.strip()
        if expected_name:
            if not _same_person_name(expected_name, candidate_name):
                continue
        elif not _looks_like_person_name(candidate_name):
            continue
        name = candidate_name
        break

    if not email and not name:
        return None

    return {
        "full_name": name or "Unknown",
        "title": title,
        "email": email,
        "location": location,
        "phone": phone,
        "mobile": phone,
    }


async def _read_label_value(page, label: str) -> str | None:
    for selector in (
        f'tr:has-text("{label}") td >> nth=1',
        f'text="{label}" >> xpath=following-sibling::*[1]',
        f'[aria-label="{label}"]',
    ):
        loc = page.locator(selector).first
        try:
            if await loc.count() == 0:
                continue
            value = (await loc.inner_text()).strip()
            if value and value.lower() != label.lower():
                return value
        except Exception:
            continue

    try:
        body = await page.locator("main").inner_text()
    except Exception:
        return None
    lines = [ln.strip() for ln in body.splitlines() if ln.strip()]
    for idx, line in enumerate(lines):
        if line.lower() == label.lower() and idx + 1 < len(lines):
            nxt = lines[idx + 1].strip()
            if nxt and nxt.lower() != label.lower():
                return nxt
    return None


def _looks_like_person_name(text: str) -> bool:
    t = text.strip()
    if not t or len(t) > 80:
        return False
    lower = t.lower()
    skip = {
        "search",
        "advanced",
        "email",
        "location",
        "recommended contacts",
        "save search",
        "generate outreach",
        "search linkedin",
        "company details",
        "current workplace",
        "save contact",
        "copy link",
    }
    if lower in skip or any(s in lower for s in ("recommended contacts", "try advanced")):
        return False
    if "@" in t:
        return False
    parts = t.split()
    return len(parts) >= 2 and parts[0][0].isalpha() and parts[1][0].isalpha()


def _extract_contacts_from_json(data: Any) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    _walk_json(data, found)
    return [_normalize_contact_row(row) for row in found if _looks_like_contact(row)]


def _walk_json(node: Any, found: list[dict[str, Any]], *, depth: int = 0) -> None:
    if depth > 8:
        return
    if isinstance(node, list):
        if node and all(isinstance(x, dict) for x in node[:5]):
            if any(_looks_like_contact(x) for x in node[:5]):
                found.extend(x for x in node if isinstance(x, dict))
                return
        for item in node:
            _walk_json(item, found, depth=depth + 1)
        return
    if not isinstance(node, dict):
        return

    for key in ("contacts", "results", "items", "data", "rows", "Records", "records"):
        child = node.get(key)
        if child is not None:
            _walk_json(child, found, depth=depth + 1)

    if _looks_like_contact(node):
        found.append(node)


def _looks_like_contact(row: dict[str, Any]) -> bool:
    keys = {k.lower() for k in row.keys()}
    name_keys = {"name", "fullname", "full_name", "firstname", "first_name", "contactname"}
    email_keys = {"email", "emailaddress", "email_address", "workemail"}
    title_keys = {"title", "jobtitle", "job_title", "position"}
    if keys & name_keys and (keys & email_keys or keys & title_keys):
        return True
    if "contactid" in keys or "personid" in keys:
        return True
    return False


def _normalize_contact_row(row: dict[str, Any]) -> dict[str, Any]:
    def pick(*names: str) -> str | None:
        for name in names:
            for key, value in row.items():
                if key.lower() == name.lower() and value:
                    return str(value).strip()
        return None

    first = pick("firstName", "first_name", "FirstName")
    last = pick("lastName", "last_name", "LastName")
    full = pick("name", "fullName", "full_name", "contactName", "ContactName")
    if not full and (first or last):
        full = f"{first or ''} {last or ''}".strip()

    location = pick("location", "cityState", "city_state", "metro")
    city = pick("city", "City")
    state = pick("state", "State")
    if not location and (city or state):
        location = ", ".join(p for p in (city, state) if p)

    cs_id = pick("careershift_id", "contactId", "contact_id", "personId", "person_id", "id", "Id")

    return {
        "careershift_id": cs_id or _stable_id({"full_name": full, "title": pick("title")}),
        "full_name": full or "Unknown",
        "has_email": bool(row.get("has_email") or row.get("hasEmail")),
        "title": pick("title", "jobTitle", "job_title", "position", "Position"),
        "email": pick("email", "emailAddress", "email_address", "workEmail", "WorkEmail"),
        "company": pick("company", "companyName", "company_name", "organization", "Organization"),
        "location": location,
        "linkedin_url": pick("linkedInUrl", "linkedin_url", "linkedin", "LinkedIn"),
        "school": pick("school", "schoolName", "school_name", "School"),
    }


def _row_texts_to_contact(cells: list[str]) -> dict[str, Any] | None:
    if len(cells) < 2:
        return None
    name = cells[0]
    title = cells[1] if len(cells) > 1 else None
    company = cells[2] if len(cells) > 2 else None
    location = cells[3] if len(cells) > 3 else None
    email = None
    for cell in cells:
        if "@" in cell:
            email = cell.strip()
            break
    if not name or name.lower() in ("name", "contact"):
        return None
    return {
        "careershift_id": _stable_id({"full_name": name, "title": title, "email": email}),
        "full_name": name,
        "title": title,
        "company": company,
        "location": location,
        "email": email,
    }


def _block_text_to_contact(text: str) -> dict[str, Any] | None:
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    if len(lines) < 2:
        return None
    email = next((ln for ln in lines if "@" in ln), None)
    return {
        "careershift_id": _stable_id({"full_name": lines[0], "title": lines[1], "email": email}),
        "full_name": lines[0],
        "title": lines[1],
        "email": email,
        "location": lines[2] if len(lines) > 2 else None,
    }


def _dedupe_contacts(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: set[str] = set()
    out: list[dict[str, Any]] = []
    for row in rows:
        normalized = _normalize_contact_row(row) if _looks_like_contact(row) else row
        key = (
            normalized.get("careershift_id")
            or normalized.get("email")
            or _stable_id(normalized)
        )
        key = str(key).lower()
        if key in seen:
            continue
        seen.add(key)
        out.append(normalized)
    return out


def _display_name(person: dict[str, Any]) -> str:
    name = (person.get("name") or person.get("full_name") or "").strip()
    if name:
        return name
    first = (person.get("first_name") or person.get("firstName") or "").strip()
    last = (person.get("last_name") or person.get("lastName") or "").strip()
    return f"{first} {last}".strip() or "Unknown"


def _split_name(full: str) -> tuple[str, str]:
    parts = full.split()
    if not parts:
        return "", ""
    if len(parts) == 1:
        return parts[0], ""
    return parts[0], " ".join(parts[1:])


def _city_from_location(location: str | None) -> str | None:
    if not location:
        return None
    return location.split(",")[0].strip() or None


def _state_from_location(location: str | None) -> str | None:
    if not location or "," not in location:
        return None
    return location.split(",", 1)[1].strip().split()[0] or None


def _stable_id(row: dict[str, Any]) -> str:
    base = "|".join(
        str(row.get(k) or "")
        for k in ("full_name", "name", "title", "email", "company")
    ).lower()
    base = re.sub(r"\s+", " ", base).strip()
    return str(abs(hash(base)))


def login_url() -> str:
    return APP_LOGIN_URL


def signup_url_cmu() -> str:
    return CMU_SIGNUP_URL


def profile_dir() -> Path:
    return PROFILE_DIR
