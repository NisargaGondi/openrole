"""Career-ops apply diagnose helpers — resilient nav, consent, Apply CTA, empty-form classify.

Port of career-ops web/src/lib/apply/diagnose.ts (Python / Patchright).
Never auto-solves captchas; never clicks Submit.
"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlparse

_SUBMIT_RE = re.compile(
    r"\b(submit|send application|finish( application)?|complete application|"
    r"apply (and|&) submit|enviar|finalizar)\b",
    re.I,
)
_APPLY_CTA_RE = re.compile(
    r"^(apply( now| here| online| externally)?|start application|begin application|"
    r"apply for this (job|role|position)|i'?m interested|"
    r"apply on (the )?company(\s+site|\s+website)?|"
    r"apply on company website|apply on employer site|"
    r"continue to application)$",
    re.I,
)
_EASY_APPLY_RE = re.compile(r"easy\s*apply", re.I)

_CONSENT_ROOTS = (
    "#onetrust-banner-sdk, #CybotCookiebotDialog, #truste-consent-track, "
    ".qc-cmp2-container, #usercentrics-root, "
    '[id*="cookie" i][class*="banner" i], [class*="cookie-consent" i], '
    '[aria-label*="cookie" i]'
)
_CONSENT_BUTTONS = [
    "#onetrust-accept-btn-handler",
    "#onetrust-button-accept-all",
    "#CybotCookiebotDialogBodyLevelButtonLevelOptinAllowAll",
    "#CybotCookiebotDialogBodyButtonAccept",
    '.qc-cmp2-button[mode="primary"]',
    "#truste-consent-button",
]

_ATS_HREF_SEL = (
    'a[href*="ashbyhq"], a[href*="greenhouse"], a[href*="lever.co"], '
    'a[href*="smartrecruiters"], a[href*="workable"], a[href*="recruitee"], '
    'a[href*="bamboohr"], a[href*="jobvite"], a[href*="teamtailor"], '
    'a[href*="myworkdayjobs"], a[href*="icims.com"], a[href*="jobvite.com"], '
    'a[href*="greenhouse.io"], a[href*="google.com/about/careers"], '
    'a[href*="careers.google.com"], '
    'a[href*="/apply"], a[href*="/application"]'
)


def goto_resilient(page: Any, url: str, *, attempts: int = 3, timeout_ms: int = 30_000) -> Any:
    """Navigate with backoff — transient socket errors shouldn't kill scrape."""
    last_err: Exception | None = None
    for attempt in range(attempts):
        try:
            resp = page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
            try:
                page.wait_for_load_state("load", timeout=8_000)
            except Exception:  # noqa: BLE001
                pass
            return resp
        except Exception as exc:  # noqa: BLE001
            last_err = exc if isinstance(exc, Exception) else Exception(str(exc))
            try:
                page.wait_for_timeout(800 * (attempt + 1))
            except Exception:  # noqa: BLE001
                pass
    raise last_err or RuntimeError(f"could not open {url}")


def status_block(status: int | None, headers: dict[str, str] | None = None) -> dict[str, str] | None:
    headers = {k.lower(): v for k, v in (headers or {}).items()}
    if not status:
        return None
    cf = headers.get("cf-ray") or headers.get("cf-mitigated") or headers.get("cf-request-id")
    if status in (401, 407):
        return {
            "level": "block",
            "code": "auth-required",
            "message": "This page needs you to sign in first. Open it in your browser, log in, then paste the application URL.",
        }
    if status == 451:
        return {"level": "block", "code": "geo-block", "message": "This page is geo/legal blocked."}
    if status == 403:
        return {
            "level": "block",
            "code": "bot-block" if cf else "forbidden",
            "message": (
                "Bot check / 403 — open the apply URL in your browser, then retry scrape."
                if cf
                else "403 access denied — open the URL in your browser to check."
            ),
        }
    if status == 429:
        return {"level": "block", "code": "rate-limited", "message": "Rate-limited — wait a minute and retry."}
    if status >= 500:
        return {"level": "block", "code": "server-error", "message": f"ATS returned HTTP {status}."}
    if status in (404, 410):
        return {"level": "block", "code": "not-found", "message": "Posting gone (404/410) — likely closed."}
    return None


def dismiss_consent(page: Any) -> list[dict[str, str]]:
    try:
        root = page.locator(_CONSENT_ROOTS).first
        if root.count() == 0 or not root.is_visible():
            return []
        for sel in _CONSENT_BUTTONS:
            b = page.locator(sel).first
            if b.count() and b.is_visible():
                b.click(timeout=2000)
                return [{"level": "info", "code": "consent-dismissed", "message": "Dismissed cookie banner."}]
        g = page.get_by_role("button", name=re.compile(r"^(accept|allow|agree|got it|i agree|accept all)", re.I)).first
        if g.count():
            g.click(timeout=2000)
            return [{"level": "info", "code": "consent-dismissed", "message": "Dismissed cookie banner."}]
    except Exception:  # noqa: BLE001
        pass
    return []


def drop_new_tabs(page: Any) -> None:
    """Force Apply links to stay in-tab (career-ops dropNewTabs)."""
    for fr in page.frames:
        try:
            fr.evaluate(
                """() => {
                  document.querySelectorAll('a[target="_blank"], a[target="_new"], form[target]')
                    .forEach((el) => el.removeAttribute('target'));
                  try {
                    window.open = (u) => { if (u) location.href = u; return null; };
                  } catch (e) {}
                }"""
            )
        except Exception:  # noqa: BLE001
            continue


def try_apply_trigger(page: Any) -> bool:
    """Click / navigate to ATS Apply CTA — never Submit."""
    try:
        links = page.query_selector_all(_ATS_HREF_SEL)
        for link in links:
            href = link.get_attribute("href") or ""
            if not href or re.search(r"submit", href, re.I):
                continue
            if href.startswith("/"):
                base = urlparse(page.url)
                href = f"{base.scheme}://{base.netloc}{href}"
            if href.startswith("http"):
                try:
                    goto_resilient(page, href, attempts=2, timeout_ms=30_000)
                    return True
                except Exception:  # noqa: BLE001
                    continue
    except Exception:  # noqa: BLE001
        pass

    try:
        for el in page.query_selector_all("a, button, [role=button]"):
            try:
                text = (el.inner_text() or "").strip()
            except Exception:  # noqa: BLE001
                continue
            if not text or len(text) > 90:
                continue
            if _EASY_APPLY_RE.search(text):
                continue
            if _SUBMIT_RE.search(text) and not re.search(
                r"apply\s+(for\s+this\s+job|externally)|company\s+website", text, re.I
            ):
                continue
            if (
                _APPLY_CTA_RE.match(text)
                or re.search(r"apply\s+for\s+this\s+job", text, re.I)
                or re.search(r"apply\s+externally|company\s+website|employer\s+site", text, re.I)
            ):
                try:
                    el.click(timeout=3000)
                    return True
                except Exception:  # noqa: BLE001
                    continue
    except Exception:  # noqa: BLE001
        pass
    return False


def classify_empty(page: Any, url: str) -> dict[str, str]:
    """Explain why extraction found no application fields."""
    try:
        host = urlparse(url).hostname or ""
    except Exception:  # noqa: BLE001
        host = ""
    try:
        sig = page.evaluate(
            """() => {
              const t = (document.title || '').toLowerCase();
              const body = (document.body?.innerText || '').toLowerCase().slice(0, 6000);
              const hasPassword = !!document.querySelector('input[type="password"]');
              const challengeDom = !!document.querySelector(
                '#challenge-running, #challenge-form, .cf-browser-verification, '
                + 'iframe[src*="challenges.cloudflare.com"], .g-recaptcha, .h-captcha, '
                + '#px-captcha, [class*="datadome" i], #cf-please-wait'
              );
              return { t, body, hasPassword, challengeDom };
            }"""
        )
    except Exception:  # noqa: BLE001
        sig = {"t": "", "body": "", "hasPassword": False, "challengeDom": False}

    u = (url or "").lower()
    t = str(sig.get("t") or "")
    body = str(sig.get("body") or "")
    chall_title = bool(re.search(r"just a moment|checking your browser|one moment please|verifying you|attention required", t))
    chall_url = bool(re.search(r"__cf_chl|challenges\.cloudflare\.com|/cdn-cgi/|datadome|px-captcha", u))
    chall_text = bool(
        re.search(
            r"verify (you|that you)|are you human|not a robot|human verification|checking your browser|enable javascript and cookies",
            body,
        )
    )
    signals = sum(bool(x) for x in (chall_title, chall_url, sig.get("challengeDom"), chall_text))
    if signals >= 2:
        return {
            "level": "block",
            "code": "bot-challenge",
            "message": "Bot / human verification blocks the form. Open the URL in your browser, complete the check, then retry scrape (headed).",
        }
    if sig.get("hasPassword") or re.search(r"/(login|sign-?in|register|sign-?up|auth|account|mfa|2fa)(/|$|\?)", u):
        return {
            "level": "block",
            "code": "login-wall",
            "message": "Login wall — sign in in a headed browser session, then paste the apply form URL.",
        }
    if re.search(r"no longer (accepting|available)|position (has been )?filled|job (is )?closed|this job is no longer", body):
        return {"level": "block", "code": "closed", "message": "Posting appears closed / no longer accepting applications."}
    known = any(
        m in host
        for m in (
            "greenhouse.io",
            "lever.co",
            "ashbyhq.com",
            "workable.com",
            "smartrecruiters.com",
            "myworkdayjobs.com",
            "icims.com",
            "bamboohr.com",
            "jobvite.com",
            "teamtailor.com",
            "recruitee.com",
        )
    )
    if known:
        return {
            "level": "warn",
            "code": "no-form-yet",
            "message": f"Reached {host} but no fillable application fields yet — try headed scrape or agentic drive.",
        }
    return {
        "level": "warn",
        "code": "unsupported-or-empty",
        "message": "No application form detected on this page. Prefer a Greenhouse/Lever/Ashby/Workday apply URL.",
    }


def response_headers(resp: Any) -> dict[str, str]:
    try:
        headers = resp.headers if resp is not None else {}
        return dict(headers or {})
    except Exception:  # noqa: BLE001
        return {}


def response_status(resp: Any) -> int | None:
    try:
        return int(resp.status) if resp is not None else None
    except Exception:  # noqa: BLE001
        return None
