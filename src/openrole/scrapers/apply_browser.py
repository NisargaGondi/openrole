"""Real Chrome + persistent profile for ATS apply scrape/fill.

Uses the user's installed Google Chrome (when available) and a saved profile at
``~/.openrole/apply/profile`` so cookies and trust signals carry across sessions —
similar to how Simplify runs inside your browser, without solving CAPTCHAs.
"""

from __future__ import annotations

import os
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any

APPLY_PROFILE_DIR = Path.home() / ".openrole" / "apply" / "profile"


def apply_use_chrome_enabled() -> bool:
    raw = os.environ.get("OPENROLE_APPLY_USE_CHROME")
    if raw is None:
        return True
    return raw.strip().lower() not in ("0", "false", "no", "off")


def apply_persistent_profile_enabled() -> bool:
    raw = os.environ.get("OPENROLE_APPLY_PERSISTENT_PROFILE")
    if raw is None:
        return True
    return raw.strip().lower() not in ("0", "false", "no", "off")


def unlock_apply_profile() -> None:
    APPLY_PROFILE_DIR.mkdir(parents=True, exist_ok=True)
    for lock in ("SingletonLock", "SingletonCookie", "SingletonSocket"):
        (APPLY_PROFILE_DIR / lock).unlink(missing_ok=True)


def clear_apply_profile() -> None:
    """Remove saved apply cookies/session (e.g. after bot-check loops)."""
    if APPLY_PROFILE_DIR.exists():
        shutil.rmtree(APPLY_PROFILE_DIR)
    APPLY_PROFILE_DIR.mkdir(parents=True, exist_ok=True)


def apply_browser_limitation_line() -> str:
    if apply_use_chrome_enabled() and apply_persistent_profile_enabled():
        return (
            "Browser: Google Chrome with saved profile (~/.openrole/apply/profile) — "
            "complete any human check once; CAPTCHA is still manual."
        )
    if apply_use_chrome_enabled():
        return "Browser: Google Chrome (no saved profile)."
    if apply_persistent_profile_enabled():
        return "Browser: Chromium with saved profile (~/.openrole/apply/profile)."
    return "Browser: automation Chromium (ephemeral session)."


@dataclass
class ApplyBrowserHandle:
    context: Any
    browser: Any | None
    page: Any
    mode: str

    def close(self) -> None:
        try:
            self.context.close()
        except Exception:  # noqa: BLE001
            pass
        if self.browser is not None:
            try:
                self.browser.close()
            except Exception:  # noqa: BLE001
                pass


def _viewport() -> dict[str, int]:
    return {"width": 1280, "height": 900}


# Flags Patchright/Playwright inject that Chrome surfaces as yellow "unsupported
# command-line flag" banners — loud automation tells on ATS pages.
_IGNORE_DEFAULT_ARGS = [
    "--disable-blink-features=AutomationControlled",
]


def _launch_persistent(playwright: Any, *, headless: bool, channel: str | None) -> Any:
    # chromium_sandbox=True avoids --no-sandbox; ignore_default_args drops the
    # AutomationControlled blink flag — both cause Chrome's yellow warning bar.
    kwargs: dict[str, Any] = {
        "user_data_dir": str(APPLY_PROFILE_DIR),
        "headless": headless,
        "viewport": _viewport(),
        "accept_downloads": False,
        "chromium_sandbox": True,
        "ignore_default_args": list(_IGNORE_DEFAULT_ARGS),
    }
    if channel:
        kwargs["channel"] = channel
    return playwright.chromium.launch_persistent_context(**kwargs)


def _launch_ephemeral(playwright: Any, *, headless: bool, channel: str | None) -> tuple[Any, Any]:
    launch_kwargs: dict[str, Any] = {
        "headless": headless,
        "chromium_sandbox": True,
        "ignore_default_args": list(_IGNORE_DEFAULT_ARGS),
    }
    if channel:
        launch_kwargs["channel"] = channel
    browser = playwright.chromium.launch(**launch_kwargs)
    context = browser.new_context(accept_downloads=False, viewport=_viewport())
    return browser, context


def open_apply_browser(playwright: Any, *, headless: bool, persistent: bool | None = None) -> ApplyBrowserHandle:
    """Launch the best available apply browser (Chrome+persistent preferred)."""
    from openrole.scrapers.handshake_client import sanitize_playwright_browsers_path

    sanitize_playwright_browsers_path()
    use_chrome = apply_use_chrome_enabled()
    use_profile = apply_persistent_profile_enabled() if persistent is None else persistent
    if use_profile:
        unlock_apply_profile()

    attempts: list[tuple[str, bool, str | None]] = []
    if use_chrome and use_profile:
        attempts.append(("chrome+persistent", True, "chrome"))
    if use_chrome:
        attempts.append(("chrome+ephemeral", False, "chrome"))
    if use_profile:
        attempts.append(("chromium+persistent", True, None))
    attempts.append(("chromium+ephemeral", False, None))

    last_err: Exception | None = None
    seen: set[tuple[bool, str | None]] = set()
    for mode, persistent, channel in attempts:
        key = (persistent, channel)
        if key in seen:
            continue
        seen.add(key)
        try:
            if persistent:
                context = _launch_persistent(playwright, headless=headless, channel=channel)
                page = context.pages[0] if context.pages else context.new_page()
                return ApplyBrowserHandle(context=context, browser=None, page=page, mode=mode)
            browser, context = _launch_ephemeral(playwright, headless=headless, channel=channel)
            return ApplyBrowserHandle(
                context=context,
                browser=browser,
                page=context.new_page(),
                mode=mode,
            )
        except Exception as exc:  # noqa: BLE001
            last_err = exc if isinstance(exc, Exception) else Exception(str(exc))

    raise RuntimeError(
        "Could not launch apply browser. Install Google Chrome or run: "
        f"python -m patchright install chromium. Last error: {last_err}"
    )
