"""Live LinkedIn / Handshake → external ATS apply URL resolution.

Job boards often keep ``apply_url`` on-platform while the real form lives on
Ashby / Greenhouse / Lever / Workday / Google Careers. Static JobSpy
``job_url_direct`` is frequently null — this module opens the board page and
follows "Apply externally" / company-site Apply to capture the destination.
"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import urljoin, urlparse

from openrole.scrapers.url_detect import JobPlatform, detect_job_url
from openrole.tools.apply_url_resolver import (
    ApplyUrlResolution,
    _guess_platform,
    is_ats_url,
    is_job_board_url,
)

# Visible CTAs that leave the job board for a company/ATS form.
_EXTERNAL_APPLY_CTA_RE = re.compile(
    r"^(apply\s+externally|apply\s+on\s+(the\s+)?company(\s+site|\s+website)?|"
    r"apply\s+on\s+company\s+website|apply\s+on\s+employer\s+site|"
    r"continue\s+to\s+application|apply\s+with\s+employer|"
    r"apply\s+on\s+.+\s+website)$",
    re.I,
)

# Still useful in-board Apply that often opens an external tab/redirect.
_GENERIC_APPLY_CTA_RE = re.compile(
    r"^(apply( now| here| online)?|start application|begin application|"
    r"apply for this (job|role|position)|i'?m interested)$",
    re.I,
)

_EASY_APPLY_RE = re.compile(r"easy\s*apply", re.I)

_ATS_HREF_RE = re.compile(
    r"https?://[^\s\"'<>]+(?:"
    r"greenhouse\.io|lever\.co|ashbyhq\.com|myworkdayjobs\.com|workday\.com|"
    r"smartrecruiters\.com|icims\.com|bamboohr\.com|jobvite\.com|"
    r"workable\.com|teamtailor\.com|recruitee\.com|"
    r"google\.com/about/careers/applications|"
    r"careers\.google\.com"
    r")[^\s\"'<>]*",
    re.I,
)

_ATS_HREF_SEL = (
    'a[href*="ashbyhq"], a[href*="greenhouse"], a[href*="lever.co"], '
    'a[href*="smartrecruiters"], a[href*="workable"], a[href*="recruitee"], '
    'a[href*="bamboohr"], a[href*="jobvite"], a[href*="teamtailor"], '
    'a[href*="myworkdayjobs"], a[href*="icims.com"], '
    'a[href*="google.com/about/careers"], a[href*="careers.google.com"], '
    'a[href*="/apply"], a[href*="/application"]'
)


def extract_ats_urls_from_html(html: str | None) -> list[str]:
    """Pull ATS / Google Careers apply URLs out of raw HTML (no browser)."""
    if not html:
        return []
    found: list[str] = []
    seen: set[str] = set()
    for m in _ATS_HREF_RE.finditer(html):
        url = m.group(0).rstrip(").,;]")
        # Strip common trailing junk from JSON/HTML escapes
        url = url.replace("\\u0026", "&").replace("&amp;", "&")
        if url in seen:
            continue
        if is_ats_url(url) or _is_company_careers_apply(url):
            seen.add(url)
            found.append(url)
    return found


def _is_company_careers_apply(url: str | None) -> bool:
    if not url:
        return False
    lower = url.lower()
    host = (urlparse(url).netloc or "").lower()
    if "google.com" in host and (
        "/about/careers/applications" in lower or "careers.google.com" in host
    ):
        return True
    # Employer career sites often use /jobs/.../apply or ?jobId=
    if any(
        m in host
        for m in (
            "careers.",
            "jobs.",
            "myworkdayjobs.com",
            "greenhouse.io",
            "lever.co",
            "ashbyhq.com",
        )
    ) and ("apply" in lower or "application" in lower or "jobid=" in lower):
        return True
    return False


def _resolution_from_url(url: str, *, source: str, board_url: str | None) -> ApplyUrlResolution:
    info = detect_job_url(url)
    platform = (
        info.platform.value
        if info.platform != JobPlatform.UNKNOWN
        else (_guess_platform(url) or ("google_careers" if _is_company_careers_apply(url) else None))
    )
    return ApplyUrlResolution(
        apply_url=url,
        source=source,
        platform=platform,
        confidence="confirmed" if is_ats_url(url) or _is_company_careers_apply(url) else "inferred",
        board_url=board_url,
    )


def _absolute_href(page_url: str, href: str) -> str | None:
    href = (href or "").strip()
    if not href or href.startswith(("javascript:", "mailto:", "#")):
        return None
    if href.startswith("http"):
        return href
    try:
        return urljoin(page_url, href)
    except Exception:  # noqa: BLE001
        return None


def collect_ats_hrefs_on_page(page: Any) -> list[str]:
    """Return ATS / careers apply hrefs currently in the DOM."""
    out: list[str] = []
    seen: set[str] = set()
    page_url = getattr(page, "url", "") or ""
    try:
        links = page.query_selector_all(_ATS_HREF_SEL)
    except Exception:  # noqa: BLE001
        links = []
    for link in links:
        try:
            href = _absolute_href(page_url, link.get_attribute("href") or "")
        except Exception:  # noqa: BLE001
            continue
        if not href or href in seen:
            continue
        if is_job_board_url(href):
            continue
        if is_ats_url(href) or _is_company_careers_apply(href):
            seen.add(href)
            out.append(href)
    # Also scan HTML for encoded URLs LinkedIn sometimes hides in JSON
    try:
        html = page.content()
    except Exception:  # noqa: BLE001
        html = ""
    for url in extract_ats_urls_from_html(html):
        if url not in seen and not is_job_board_url(url):
            seen.add(url)
            out.append(url)
    return out


def click_external_apply_cta(page: Any) -> bool:
    """Click Handshake/LinkedIn external-apply CTAs. Never Easy Apply / Submit."""
    try:
        candidates = page.query_selector_all("a, button, [role=button]")
    except Exception:  # noqa: BLE001
        return False

    # Prefer explicit external CTAs first
    ranked: list[tuple[int, Any]] = []
    for el in candidates:
        try:
            text = (el.inner_text() or "").strip()
        except Exception:  # noqa: BLE001
            continue
        if not text or len(text) > 90:
            continue
        if _EASY_APPLY_RE.search(text):
            continue
        if re.search(r"\bsubmit\b", text, re.I) and not _EXTERNAL_APPLY_CTA_RE.match(text):
            continue
        if _EXTERNAL_APPLY_CTA_RE.match(text):
            ranked.append((0, el))
        elif re.search(r"apply\s+externally|company\s+website|employer\s+site", text, re.I):
            ranked.append((1, el))
        elif _GENERIC_APPLY_CTA_RE.match(text):
            ranked.append((2, el))

    ranked.sort(key=lambda x: x[0])
    for _prio, el in ranked:
        try:
            # Prefer following href directly when present (more reliable than click+popup)
            href = None
            try:
                href = el.get_attribute("href")
            except Exception:  # noqa: BLE001
                href = None
            abs_href = _absolute_href(getattr(page, "url", "") or "", href or "")
            if abs_href and (is_ats_url(abs_href) or _is_company_careers_apply(abs_href)):
                page.goto(abs_href, wait_until="domcontentloaded", timeout=45_000)
                return True
            el.click(timeout=4000)
            return True
        except Exception:  # noqa: BLE001
            continue
    return False


def resolve_board_apply_url_live(
    board_url: str,
    *,
    headless: bool = True,
    timeout_ms: int = 45_000,
    use_handshake_profile: bool | None = None,
) -> ApplyUrlResolution | None:
    """Open a LinkedIn/Handshake posting and capture the external apply destination.

    Returns None when the page stays on-board or resolution fails.
    Never submits an application.
    """
    board_url = (board_url or "").strip()
    if not board_url:
        return None
    if is_ats_url(board_url) or _is_company_careers_apply(board_url):
        return _resolution_from_url(board_url, source="existing_ats", board_url=None)
    if not is_job_board_url(board_url):
        # Still try HTML extract for employer sites that wrap ATS iframes
        return None

    try:
        from patchright.sync_api import sync_playwright
    except ImportError:
        return None

    from openrole.agents.apply_diagnose import dismiss_consent, drop_new_tabs, goto_resilient
    from openrole.scrapers.handshake_client import (
        PROFILE_DIR,
        handshake_profile_ready,
        patchright_browser_ready,
    )

    if not patchright_browser_ready():
        return None

    host = (urlparse(board_url).netloc or "").lower()
    is_handshake = "joinhandshake.com" in host
    use_profile = (
        bool(use_handshake_profile)
        if use_handshake_profile is not None
        else (is_handshake and handshake_profile_ready())
    )

    final_url = board_url
    found: str | None = None

    with sync_playwright() as p:
        context = None
        browser = None
        try:
            if use_profile:
                context = p.chromium.launch_persistent_context(
                    user_data_dir=str(PROFILE_DIR),
                    headless=headless,
                    viewport={"width": 1280, "height": 900},
                    accept_downloads=False,
                )
                page = context.pages[0] if context.pages else context.new_page()
            else:
                browser = p.chromium.launch(headless=headless)
                context = browser.new_context(
                    accept_downloads=False,
                    viewport={"width": 1280, "height": 900},
                )
                page = context.new_page()

            goto_resilient(page, board_url, attempts=3, timeout_ms=timeout_ms)
            try:
                page.wait_for_timeout(700)
            except Exception:  # noqa: BLE001
                pass
            dismiss_consent(page)
            drop_new_tabs(page)

            # 1) Direct ATS href already on the page / in HTML
            hrefs = collect_ats_hrefs_on_page(page)
            if hrefs:
                found = hrefs[0]
            else:
                # 2) Click Apply externally / company-site Apply and follow navigation
                before = page.url
                clicked = click_external_apply_cta(page)
                if clicked:
                    try:
                        page.wait_for_load_state("domcontentloaded", timeout=12_000)
                    except Exception:  # noqa: BLE001
                        pass
                    try:
                        page.wait_for_timeout(1200)
                    except Exception:  # noqa: BLE001
                        pass
                    # New tab opened? Prefer the non-board page.
                    try:
                        pages = list(context.pages)
                        for pg in reversed(pages):
                            u = getattr(pg, "url", "") or ""
                            if u and not is_job_board_url(u) and (
                                is_ats_url(u) or _is_company_careers_apply(u)
                            ):
                                found = u
                                page = pg
                                break
                            if u and u != before and not is_job_board_url(u):
                                found = u
                                page = pg
                                break
                    except Exception:  # noqa: BLE001
                        pass
                    if not found:
                        hrefs = collect_ats_hrefs_on_page(page)
                        if hrefs:
                            found = hrefs[0]
                        elif page.url and page.url != before and not is_job_board_url(page.url):
                            found = page.url

            final_url = found or page.url
        finally:
            try:
                if context:
                    context.close()
            except Exception:  # noqa: BLE001
                pass
            try:
                if browser:
                    browser.close()
            except Exception:  # noqa: BLE001
                pass

    if not final_url or is_job_board_url(final_url):
        return None
    if not (is_ats_url(final_url) or _is_company_careers_apply(final_url)):
        # Landed on an employer careers page — still better than Handshake/LinkedIn
        if final_url.rstrip("/") == board_url.rstrip("/"):
            return None
        return _resolution_from_url(
            final_url,
            source="live_board_follow",
            board_url=board_url,
        )
    return _resolution_from_url(
        final_url,
        source="live_board_follow",
        board_url=board_url,
    )
