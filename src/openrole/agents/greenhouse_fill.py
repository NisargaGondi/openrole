"""Reviewed employer form filling and explicitly requested, guarded submission."""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
from collections import Counter
from concurrent.futures import Future
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock, Thread
from typing import Any, Callable
from urllib.parse import urlparse

from openrole.agents.ats_form import (
    ashby_application_url,
    ensure_application_form,
    extract_form_fields,
    is_ashby_url,
    looks_like_application_form,
    questions_for_draft,
)
from openrole.config import _REPO_ROOT, get_settings
from openrole.db.models import Application, Job
from openrole.db.repository import job_for_payload_update
from openrole.db.session import session_scope
from openrole.schemas.application import GreenhouseFilledField, GreenhouseFillResult
from openrole.scrapers.apply_browser import apply_browser_limitation_line
from openrole.scrapers.browser_headless import scrape_headless_enabled
from openrole.tools.candidate_profile import load_candidate_profile
from sqlalchemy import select

_SCREENSHOT_ROOT = _REPO_ROOT / "data" / "documents"

# Labels we will attempt to fill (conservative text/textarea only).
_FIELD_ALIASES: dict[str, tuple[str, ...]] = {
    "first_name": ("first name", "firstname", "given name", "legal first name"),
    "last_name": ("last name", "lastname", "family name", "surname", "legal last name"),
    "full_name": ("full name", "name", "legal name", "legal first and last name", "first and last name"),
    "email": ("email", "e-mail", "email address"),
    "phone": ("phone", "mobile", "telephone", "phone number"),
    "linkedin": ("linkedin", "linkedin url", "linkedin profile", "linkedin profile url"),
    "github": ("github", "github url", "portfolio github", "github profile", "github or personal website"),
    "website": ("website", "portfolio", "personal website", "portfolio url"),
    "location": ("location", "city", "current location", "where are you based"),
    "graduation": ("graduation", "grad date", "expected graduation"),
    "visa": ("visa", "work authorization", "authorization status"),
    "salary": (
        "salary",
        "compensation",
        "expected salary",
        "desired salary",
        "pay expectation",
        "salary expectation",
    ),
}

_STOPWORDS = frozenset(
    "are you your the and for with have has this that what which who how why when where will would "
    "can could does did any our please describe tell about from into".split()
)

_SUBMIT_NAME_RE = re.compile(
    r"submit|apply\s*now|send\s*application|complete\s*application",
    re.I,
)

_RESUME_INPUT_RE = re.compile(r"resume|cv|attach|upload", re.I)


class GreenhouseFillError(Exception):
    pass


class ApplicationPreviewChanged(GreenhouseFillError):
    pass


_PREVIEW_KEY = secrets.token_bytes(32)
_REVIEW_BROWSER = Lock()


def _resolution_from_override(
    url: str,
    *,
    source_url: str | None,
) -> Any:
    """Build ApplyUrlResolution for a one-time request override (no DB persist)."""
    from openrole.scrapers.url_detect import JobPlatform, detect_job_url
    from openrole.tools.apply_url_resolver import (
        ApplyUrlResolution,
        _guess_platform,
        is_job_board_url,
    )

    info = detect_job_url(url)
    platform = (
        info.platform.value
        if info.platform != JobPlatform.UNKNOWN
        else _guess_platform(url)
    )
    board = source_url if source_url and is_job_board_url(source_url) else None
    return ApplyUrlResolution(
        apply_url=url,
        source="user_manual",
        platform=platform,
        confidence="confirmed",
        board_url=board,
    )


def scrape_application_form(
    *,
    job_id: str,
    headless: bool | None = None,
    take_screenshot: bool = True,
    use_drive: bool = True,
    drive_budget: int = 7,
    apply_url_override: str | None = None,
    persist: bool = True,
) -> dict[str, Any]:
    """Open ATS apply page, agentic-drive to form if needed, extract questions.

    Career-ops parity: resilient goto → consent → ensure form → LLM drive → extract.
    Never submits.
    """
    from openrole.api.activity_store import log as act_log
    from openrole.agents.apply_diagnose import (
        classify_empty,
        dismiss_consent,
        drop_new_tabs,
        goto_resilient,
        response_headers,
        response_status,
        status_block,
    )
    from openrole.agents.apply_drive import drive_to_application_form
    from openrole.tools.apply_url_resolver import (
        extract_manual_apply_url,
        fill_vendor_for_url,
        resolve_and_persist_job_apply_url,
    )

    override = (apply_url_override or "").strip()
    with session_scope() as session:
        job = session.get(Job, job_id)
        if job is None:
            raise GreenhouseFillError("Job not found")
        source_url = job.source_url
        raw = job.raw_payload or {}
        stored_ats = raw.get("ats") or {}
        fallback_url = extract_manual_apply_url(raw) or stored_ats.get("apply_url") or job.apply_url or source_url
        company = job.company.name if job.company else ""
        title = job.title or ""

    if override and not override.startswith(("http://", "https://")):
        raise GreenhouseFillError("Invalid apply_url override — must be http(s)")
    if override:
        url = override
        platform = _resolution_from_override(override, source_url=source_url).platform
    elif persist:
        resolved = resolve_and_persist_job_apply_url(job_id, live=True, headless=True)
        url = (resolved.get("apply_url") or fallback_url or "").strip()
        platform = resolved.get("platform")
    else:
        url = (fallback_url or "").strip()
        platform = None
    if not url:
        raise GreenhouseFillError("Job has no apply_url or source_url")

    preferred = ashby_application_url(url) or url
    vendor = fill_vendor_for_url(preferred) or platform or "ats"
    use_headless = (
        scrape_headless_enabled("OPENROLE_GREENHOUSE_HEADLESS", default=True)
        if headless is None
        else bool(headless)
    )

    try:
        from patchright.sync_api import sync_playwright
    except ImportError as exc:
        raise GreenhouseFillError(
            "patchright not installed. Install with: pip install 'openrole[careershift]' "
            "&& python -m patchright install chromium"
        ) from exc

    from openrole.scrapers.handshake_client import patchright_browser_ready

    if not patchright_browser_ready():
        raise GreenhouseFillError(
            "No Chromium for Patchright. Run: python -m patchright install chromium"
        )

    act_log(
        f"[apply] Scraping {vendor} form · {preferred}",
        icon="dot",
        job_id=job_id,
        company=company,
        role=title,
        step="apply",
    )
    screenshot_path: str | None = None
    drive_meta: dict[str, Any] = {}
    notes: list[str] = []
    fields: list[dict[str, Any]] = []
    final_url = preferred
    opened_ok = False

    try:
        with sync_playwright() as p:
            from openrole.scrapers.apply_browser import open_apply_browser

            session = open_apply_browser(p, headless=use_headless, persistent=None if persist else False)
            page = session.page
            try:
                resp = goto_resilient(page, preferred, attempts=3, timeout_ms=45_000)
            except Exception as exc:  # noqa: BLE001
                session.close()
                raise GreenhouseFillError(
                    f"Could not open apply URL ({vendor}): {exc}. "
                    "Retry headed scrape or open the URL in your browser."
                ) from exc

            block = status_block(response_status(resp), response_headers(resp))
            if block:
                session.close()
                raise GreenhouseFillError(block["message"])

            page.wait_for_timeout(500)
            for issue in dismiss_consent(page):
                notes.append(issue.get("message") or "consent")
            drop_new_tabs(page)

            opened = ensure_application_form(page, start_url=preferred)
            notes.append(f"browser:{session.mode}")
            notes.extend(list(opened.get("notes") or []))
            fields = list(opened.get("fields") or [])
            opened_ok = bool(opened.get("opened"))

            def _ready() -> bool:
                form = extract_form_fields(page)
                return looks_like_application_form(form.get("fields") or [])

            if not opened_ok and use_drive:
                act_log(
                    "[apply] Form not visible yet — starting agentic drive…",
                    icon="dot",
                    job_id=job_id,
                    company=company,
                    role=title,
                    step="apply",
                )

                def _on_step(step: dict[str, Any]) -> None:
                    detail = step.get("detail") or step.get("action") or ""
                    act_log(
                        f"[apply] drive t{step.get('turn')}: {step.get('action')} — {detail}"[:220],
                        icon="dot",
                        job_id=job_id,
                        company=company,
                        role=title,
                        step="apply",
                    )

                drive_meta = drive_to_application_form(
                    page,
                    is_form_ready=_ready,
                    budget=max(1, int(drive_budget)),
                    on_step=_on_step,
                    use_llm=True,
                )
                notes.append(
                    f"agentic drive: reached={drive_meta.get('reached')} "
                    f"reason={drive_meta.get('reason')} turns={drive_meta.get('turns')}"
                )
                form = extract_form_fields(page)
                fields = list(form.get("fields") or [])
                opened_ok = looks_like_application_form(fields)

            if not opened_ok:
                why = classify_empty(page, page.url)
                notes.append(why.get("message") or why.get("code") or "no-form")
                act_log(
                    f"[apply] {why.get('message')}",
                    level="warn",
                    icon="alert",
                    job_id=job_id,
                    company=company,
                    role=title,
                    step="apply",
                )

            if take_screenshot:
                out_dir = _SCREENSHOT_ROOT / job_id
                out_dir.mkdir(parents=True, exist_ok=True)
                stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
                shot = out_dir / f"ats-form-scrape-{stamp}.png"
                page.screenshot(path=str(shot), full_page=True)
                screenshot_path = str(shot)
            final_url = page.url
            session.close()
    except GreenhouseFillError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise GreenhouseFillError(f"ATS scrape failed ({vendor}): {exc}") from exc

    questions = questions_for_draft(fields)
    status = "scraped" if opened_ok else "no_form"
    if opened_ok:
        act_log(
            f"[apply] Scraped {len(fields)} field(s) · {len(questions)} question(s) · {vendor}",
            level="ok",
            icon="check",
            job_id=job_id,
            company=company,
            role=title,
            step="apply",
        )
    payload = {
        "job_id": job_id,
        "company": company,
        "title": title,
        "url": final_url,
        "start_url": preferred,
        "vendor": vendor,
        "opened": opened_ok,
        "notes": notes,
        "fields": fields,
        "questions": questions,
        "field_count": len(fields),
        "screenshot_path": screenshot_path,
        "submit_clicked": False,
        "status": status,
        "drive": {
            "used": bool(drive_meta),
            "reached": drive_meta.get("reached"),
            "reason": drive_meta.get("reason"),
            "turns": drive_meta.get("turns"),
            "steps": drive_meta.get("steps") or [],
        },
        "browser_mode": next(
            (n.split(":", 1)[1] for n in notes if str(n).startswith("browser:")),
            None,
        ),
    }

    if not persist:
        return payload
    with session_scope() as session:
        job = job_for_payload_update(session, job_id)
        if job is not None:
            raw = dict(job.raw_payload or {})
            prev = raw.get("application_form") if isinstance(raw.get("application_form"), dict) else {}
            # Never wipe a good prior scrape with an empty failure (UI would look broken).
            if opened_ok or not (prev.get("questions") or prev.get("fields")):
                raw["application_form"] = {
                    "scraped_at": datetime.now(timezone.utc).isoformat(),
                    "url": final_url,
                    "vendor": vendor,
                    "fields": fields,
                    "questions": questions,
                    "drive": payload["drive"],
                    "status": status,
                    "notes": notes[-5:],
                }
            else:
                raw["application_form"] = {
                    **prev,
                    "last_attempt_at": datetime.now(timezone.utc).isoformat(),
                    "last_attempt_status": status,
                    "last_attempt_notes": notes[-5:],
                    "drive": payload["drive"],
                }
                payload["preserved_prior_form"] = True
                payload["questions"] = list(prev.get("questions") or [])
                payload["fields"] = list(prev.get("fields") or [])
                payload["field_count"] = len(payload["fields"])
            job.raw_payload = raw
            session.commit()

    return payload


def fill_greenhouse_application(
    *,
    job_id: str,
    dry_run: bool = False,
    headless: bool | None = None,
    take_screenshot: bool = True,
    keep_open_seconds: int | None = None,
    apply_url_override: str | None = None,
    preview_token: str | None = None,
    submit: bool = False,
) -> dict[str, Any]:
    """
    Open the job/apply URL, detect text inputs/textareas by label heuristics,
    fill from Application answers + candidate profile, optionally attach PDF.

    NEVER clicks Submit / Apply final. Workday and complex Greenhouse widgets
    are out of scope (documented in limitations).

    When headed (headless=False), the browser stays open after fill so you can
    review and submit — default keep_open_seconds=2700 (45 min).
    """
    from openrole.tools.apply_url_resolver import fill_vendor_for_url, resolve_apply_url

    if preview_token is not None:
        if dry_run or headless is not False or apply_url_override:
            raise GreenhouseFillError("Open the reviewed application in a visible browser using its saved URL.")
        return _fill_reviewed_application(job_id, preview_token, keep_open_seconds, submit=submit)

    with session_scope() as session:
        job = session.get(Job, job_id)
        if job is None:
            raise GreenhouseFillError("Job not found")

        override = (apply_url_override or "").strip()
        if override:
            if not override.startswith(("http://", "https://")):
                raise GreenhouseFillError("Invalid apply_url override — must be http(s)")
            url = override
            vendor = fill_vendor_for_url(url)
        else:
            raw = dict(job.raw_payload or {})
            resolution = resolve_apply_url(
                source_url=job.source_url,
                apply_url=job.apply_url,
                raw_payload=raw,
            )
            if resolution.apply_url and resolution.apply_url != (job.apply_url or ""):
                job.apply_url = resolution.apply_url
                raw["ats"] = resolution.to_ats_meta()
                job.raw_payload = raw
                session.commit()
            url = (resolution.apply_url or job.apply_url or job.source_url or "").strip()
            vendor = fill_vendor_for_url(url)
        if not url:
            raise GreenhouseFillError("Job has no apply_url or source_url")
        title = job.title or ""
        company = job.company.name if job.company else ""
        raw = dict(job.raw_payload or {})
        app_row = session.scalar(
            select(Application)
            .where(Application.job_id == job_id)
            .order_by(Application.created_at.desc())
        )
        answers_json = dict(app_row.answers_json or {}) if app_row else {}
        from openrole.agents.app_assistant import job_locations

        locations = job_locations(job)

    from openrole.agents.app_assistant import reviewable_application_draft

    answers_json = reviewable_application_draft(answers_json, locations=locations)
    profile = load_candidate_profile(fetch_links=False)
    values = _build_fill_values(profile, answers_json)
    pdf_path = _resolve_resume_pdf(raw)

    limitations = [
        "Opens the real ATS application form (Ashby /application or Apply CTA) before filling.",
        "Does not click Submit or final Apply — review and submit yourself.",
        "Headed fills keep the browser open ~10 minutes (or until you close the window).",
        "Complex multi-step wizards and CAPTCHA are not handled.",
        apply_browser_limitation_line(),
        "Workday form fill is deferred (HITL).",
        f"Detected ATS vendor: {vendor}.",
    ]
    if vendor == "ashby" or is_ashby_url(url):
        limitations.append(
            "Ashby: opens /application (or clicks Apply for this Job) before scraping/filling — "
            "Overview tab has no form. Radios/selects filled when answers match options."
        )
    elif vendor == "lever":
        limitations.append(
            "Lever fill uses career-ops-style extract + text/radio heuristics — review carefully."
        )
    if vendor == "workday" or "workday" in url.lower() or "myworkdayjobs" in url.lower():
        limitations.append(
            "URL looks like Workday — fill may be incomplete or a no-op; Workday assist deferred."
        )
    if vendor == "unknown" and ("linkedin.com" in url.lower() or "indeed.com" in url.lower()):
        limitations.append(
            "Apply URL still points at a job board (LinkedIn/Indeed) — no ATS form to fill. "
            "Resolve a Greenhouse/Ashby/Lever apply link first."
        )

    use_headless = (
        scrape_headless_enabled("OPENROLE_GREENHOUSE_HEADLESS", default=True)
        if headless is None
        else bool(headless)
    )
    # Headed fills must stay open for human review — closing instantly is useless.
    if keep_open_seconds is None:
        keep_open = 0 if use_headless else 2700  # 45 min: long forms + CAPTCHA (10 min lost work); closing the window ends it early
    else:
        keep_open = max(0, int(keep_open_seconds))

    if dry_run:
        planned = [
            GreenhouseFilledField(
                label=key,
                selector_hint="dry_run",
                value=_redact(val) if key == "email" else val,
                field_type="text",
                filled=False,
                skipped_reason="dry_run",
            )
            for key, val in values.items()
            if val
        ]
        result = GreenhouseFillResult(
            job_id=job_id,
            url=url,
            dry_run=True,
            headless=use_headless,
            filled_fields=planned,
            uploaded_resume=str(pdf_path) if pdf_path else None,
            limitations=limitations,
            submit_clicked=False,
            status="dry_run",
        )
        return result.to_dict()

    try:
        filled, screenshot, uploaded = _run_browser_fill(
            url=url,
            values=values,
            answers=list(answers_json.get("answers") or []),
            pdf_path=pdf_path,
            headless=use_headless,
            take_screenshot=take_screenshot,
            job_id=job_id,
            company=company,
            title=title,
            keep_open_seconds=keep_open,
        )
    except GreenhouseFillError:
        raise
    except Exception as exc:  # noqa: BLE001 — surface browser failures cleanly
        raise GreenhouseFillError(str(exc)) from exc

    result = GreenhouseFillResult(
        job_id=job_id,
        url=url,
        dry_run=False,
        headless=use_headless,
        filled_fields=filled,
        uploaded_resume=uploaded,
        screenshot_path=screenshot,
        limitations=limitations,
        submit_clicked=False,
        status="filled_pending_review",
    )
    return result.to_dict()


def _build_fill_values(profile: dict[str, Any], answers_json: dict[str, Any]) -> dict[str, str]:
    settings = get_settings()
    name = (profile.get("name") or settings.candidate_name or "").strip()
    first, last = "", ""
    if name:
        parts = name.split()
        first = parts[0]
        last = " ".join(parts[1:]) if len(parts) > 1 else ""

    values: dict[str, str] = {
        "full_name": name,
        "first_name": first,
        "last_name": last,
        "email": str(
            getattr(settings, "candidate_email", None)
            or profile.get("email")
            or ""
        ).strip(),
        "phone": str(
            getattr(settings, "candidate_phone", None)
            or profile.get("phone")
            or ""
        ).strip(),
        "linkedin": str(profile.get("linkedin_url") or ""),
        "github": str(profile.get("github_url") or ""),
        "website": str(profile.get("website_url") or ""),
        "location": str(getattr(settings, "candidate_location", None) or ""),  # never guessed
        "graduation": str(profile.get("graduation") or settings.candidate_graduation or ""),
        "visa": str(profile.get("visa_status") or settings.candidate_visa_status or ""),
        "salary": settings.salary_target_display(),
    }

    # Map free-text answers onto fields when question looks like a known label
    for item in answers_json.get("answers") or []:
        q = str(item.get("question") or "").lower()
        a = str(item.get("answer") or "").strip()
        if not a:
            continue
        key = _match_alias(q)
        if key and not values.get(key):
            values[key] = a[:2000]
        # Long-form answers keyed by question hash for textarea matching
        values[f"answer::{q[:80]}"] = a[:4000]

    return {k: v for k, v in values.items() if v}


def _resolve_resume_pdf(raw: dict[str, Any]) -> Path | None:
    from openrole.agents.document_paths import resolve_job_pdf_path

    docs = raw.get("documents") or {}
    if selected := docs.get("application_pdf_path"):
        path = Path(str(selected)).expanduser()
        if path.is_file() and path.suffix.casefold() == ".pdf":
            return path
    if pdf := resolve_job_pdf_path(raw):
        if pdf.suffix.casefold() == ".pdf":
            return pdf
    path_str = docs.get("pdf_path")
    if not path_str:
        return None
    path = Path(str(path_str)).expanduser()
    if path.is_file() and path.suffix.lower() == ".pdf":
        return path
    return None


def _preview_key(label: str) -> str:
    label = re.sub(r"\s+\[[^\]]*\]\s*$", "", label)
    return " ".join(re.findall(r"[a-z0-9]+", label.casefold()))


_PROFILE_FIELDS = {
    alias: key
    for key in ("first_name", "last_name", "full_name", "email", "phone", "linkedin", "github", "website")
    for alias in _FIELD_ALIASES[key]
}
_PROFILE_FIELDS["linkedin profile write n a if you don t have one"] = "linkedin"


_SEASONS = {1: "winter", 2: "winter", 3: "spring", 4: "spring", 5: "spring", 6: "summer", 7: "summer",
            8: "summer", 9: "fall", 10: "fall", 11: "fall", 12: "winter"}
_MONTHS = {m.casefold(): i for i, m in enumerate(
    "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split(), start=1)}


def _graduation_choice(graduation: str | None, choices: list[str]) -> str | None:
    """'May 2027' picks 'Spring 2027' (or a choice naming May 2027) from the form's options."""
    m = re.search(r"([A-Za-z]{3})[a-z]*\.?\s+(\d{4})", graduation or "")
    if not m or m.group(1).casefold() not in _MONTHS:
        return None
    month, year = _MONTHS[m.group(1).casefold()], m.group(2)
    season = _SEASONS[month]
    hits = [c for c in choices if year in c and (season in c.casefold() or m.group(1).casefold() in c.casefold())]
    return hits[0] if len(hits) == 1 else None


def _control_kind(field: dict[str, Any]) -> str:
    """Text-like inputs share one kind; choices (radio, yes/no, select) are another."""
    kind = str(field.get("type") or "text")
    return "text" if kind in {"text", "tel", "email", "url", "textarea", "number"} else kind


def plan_application_fields(
    fields: list[dict[str, Any]],
    values: dict[str, str],
    answers: list[dict[str, Any]],
    pdf_path: Path | None,
    *,
    confirmed: dict[str, str] | None = None,
) -> list[dict[str, Any]]:
    """Map each actual field to a value, or show why it needs review."""
    from openrole.agents.app_assistant import is_candidate_only_question, is_location_question

    drafts: dict[str, set[str]] = {}
    for answer in answers:
        question = _preview_key(str(answer.get("question") or ""))
        value = str(answer.get("answer") or "").strip()
        if question and value:
            drafts.setdefault(question, set()).add(value)
    plan: list[dict[str, Any]] = []
    groups: dict[str, dict[str, Any]] = {}
    label_counts = Counter(
        (_preview_key(str(f.get("label") or "")), _control_kind(f)) for f in fields if not f.get("group")
    )
    for field in fields:
        label = str(field.get("group") or field.get("label") or "Unlabeled field").strip()
        kind = "checkbox_group" if field.get("group") else str(field.get("type") or "text")
        required = bool(field.get("required"))
        if kind == "checkbox_group" and label in groups:
            groups[label]["required"] |= required
            continue
        choices = list(field.get("groupOptions") or field.get("options") or [])
        key = _preview_key(label)
        value = None
        source = None
        reason = None
        status = "needs_input" if required else "optional_blank"
        repeated = label_counts[(key, _control_kind(field))] > 1
        confirmed_value = (confirmed or {}).get(key) if not repeated else None
        if confirmed_value and (not choices or confirmed_value in choices) and kind != "file":
            value, source, status = confirmed_value, "Your answer for this role", "proposed"
        elif is_sensitive_legal_question(label) or is_candidate_only_question(label) or is_location_question(label):
            standing = None if is_location_question(label) else _standing_value(label, choices, answers)
            if standing and (not choices or standing in choices):
                value, source, status = standing, "Your standing answer", "proposed"
            else:
                reason = "Use your answer for this application."
        elif kind == "file":
            accepted = set(str(field.get("accept") or "").casefold().replace(" ", "").split(",")) - {""}
            accepts_pdf = not accepted or bool(accepted & {".pdf", "application/pdf", "application/*", "*/*"})
            if key in {"resume", "cv", "resume cv", "upload resume", "attach resume"} and pdf_path and accepts_pdf:
                value, source, status = pdf_path.name, "Tailored resume", "attachment"
            else:
                reason = "Choose the file to attach."
        elif field.get("combobox") or kind in {"checkbox_group", "yes_no", "checkbox"}:
            reason = "Choose the answer in the employer form."
        elif "graduation" in key and choices and (season := _graduation_choice(values.get("graduation"), choices)):
            value, source, status = season, "Candidate profile", "proposed"
        elif key.startswith("start date") or key.startswith("end date"):
            reason = "Enter the date for this education or employment entry."
        elif key.startswith("preferred name"):
            reason = "Enter a preferred name if you use one."
        elif label == "Unlabeled field":
            reason = "Review this control in the employer form."
        else:
            profile_key = _PROFILE_FIELDS.get(key)
            draft_values = drafts.get(key) or set()
            if profile_key and values.get(profile_key) and (
                _control_kind(field) == "text" or values[profile_key] in choices
            ):
                value, source = values[profile_key], "Candidate profile"
            elif kind == "textarea" and len(draft_values) == 1:
                value, source = next(iter(draft_values)), "Saved draft"
            if value:
                status = "proposed"
        if value and field.get("maxLength") and len(value) > field["maxLength"]:
            reason = "The proposed answer exceeds the form's character limit."
            value = source = None
            status = "needs_input" if required else "optional_blank"
        manual = bool(field.get("combobox")) or repeated or kind == "checkbox"
        if manual and value:
            reason = "Enter this reviewed value in the employer form."
        row = {
            "id": field.get("id"),
            "label": label,
            "type": kind,
            "required": required,
            "options": choices,
            "value": value,
            "source": source,
            "status": status,
            "reason": reason,
            "manual": manual,
        }
        if kind == "checkbox_group":
            groups[label] = row
        plan.append(row)
    return plan


def _application_review_inputs(job_id: str) -> tuple[str, dict[str, Any], list[dict[str, Any]]]:
    from openrole.agents.app_assistant import job_locations, reviewable_application_draft
    from openrole.tools.apply_url_resolver import extract_manual_apply_url

    with session_scope() as session:
        job = session.get(Job, job_id)
        if job is None:
            raise GreenhouseFillError("Job not found")
        raw = job.raw_payload or {}
        url = extract_manual_apply_url(raw) or (raw.get("ats") or {}).get("apply_url") or job.apply_url or job.source_url
        saved = session.scalar(
            select(Application).where(Application.job_id == job_id).order_by(Application.created_at.desc())
        )
        draft = reviewable_application_draft(
            (saved.answers_json if saved else None) or raw.get("application_draft") or {},
            locations=job_locations(job),
        )
    return url or "", raw, draft.get("answers") or []


def _posting_identity(url: str) -> tuple:
    from openrole.scrapers.url_detect import detect_job_url
    from openrole.tools.apply_url_resolver import fill_vendor_for_url

    vendor = fill_vendor_for_url(url)
    domain = {"ashby": "ashbyhq.com", "greenhouse": "greenhouse.io", "lever": "lever.co"}.get(vendor)
    host = urlparse(url).hostname or ""
    posting = detect_job_url(url)
    tenant = posting.board_token or posting.company_slug
    if not domain or urlparse(url).scheme != "https" or not (
        host == domain or host.endswith("." + domain)
    ) or not tenant or not posting.job_id:
        raise GreenhouseFillError("Use the employer's direct HTTPS posting link to preview this application.")
    return vendor, tenant.casefold(), posting.job_id


def _application_plan(
    job_id: str, url: str, raw: dict[str, Any], answers: list[dict[str, Any]], fields: list[dict[str, Any]],
) -> tuple[dict[str, Any], bytes | None]:
    profile = load_candidate_profile(fetch_links=False)
    values = _build_fill_values(profile, {})
    pdf = _resolve_resume_pdf(raw)
    rows = plan_application_fields(
        fields, values, answers, pdf,
        confirmed=raw.get("application_confirmed_answers")
        if isinstance(raw.get("application_confirmed_answers"), dict) else None,
    )
    attachments = [row for row in rows if row["status"] == "attachment"]
    if len(attachments) > 1:
        for row in attachments:
            row.update(value=None, source=None, manual=True, reason="Choose the correct resume field.",
                       status="needs_input" if row["required"] else "optional_blank")
    pdf_bytes = pdf.read_bytes() if pdf and len(attachments) == 1 else None
    digest = hashlib.sha256(pdf_bytes).hexdigest() if pdf_bytes is not None else None
    snapshot = {
        "job_id": job_id,
        "posting": _posting_identity(url),
        "host": urlparse(url).hostname,
        "controls": [
            [f.get(key) for key in ("type", "label", "group", "options", "groupOptions", "required", "combobox", "maxLength", "accept")]
            for f in fields
        ],
        "rows": [{k: v for k, v in row.items() if k != "id"} for row in rows],
        "resume": [str(pdf), digest] if pdf_bytes is not None else None,
    }
    token = hmac.new(_PREVIEW_KEY, json.dumps(snapshot, sort_keys=True).encode(), "sha256").hexdigest()
    return {
        "job_id": job_id,
        "url": url,
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "preview_token": token,
        "fields": rows,
        "required_unanswered": sum(row["required"] and (row["value"] is None or row["manual"]) for row in rows),
        "resume": {"filename": pdf.name, "path": str(pdf), "size_bytes": len(pdf_bytes)}
        if pdf and pdf_bytes is not None else None,
    }, pdf_bytes


def preview_application(job_id: str) -> dict[str, Any]:
    """Read the current employer form and prepare a local review plan."""
    url, raw, answers = _application_review_inputs(job_id)
    posting = _posting_identity(url)
    form = scrape_application_form(
        job_id=job_id, apply_url_override=url, use_drive=False, take_screenshot=False, persist=False,
    )
    if not form["opened"]:
        # Ashby sometimes renders no fields in a throwaway profile; the saved Chrome
        # profile loads it. With apply_url_override, persist only picks the profile.
        form = scrape_application_form(
            job_id=job_id, apply_url_override=url, use_drive=False, take_screenshot=False, persist=True,
        )
    if not form["opened"] or _posting_identity(form["url"]) != posting:
        import logging

        logging.getLogger(__name__).warning(
            "preview not verified job=%s opened=%s url=%s expected=%s notes=%s",
            job_id, form.get("opened"), form.get("url"), posting, form.get("notes"),
        )
        raise GreenhouseFillError("The current employer form could not be verified. Open the apply link to review it.")
    plan, _ = _application_plan(job_id, form["url"], raw, answers, form["fields"])
    return plan


def _fill_reviewed_application(
    job_id: str, token: str, keep_open_seconds: int | None, *, submit: bool = False,
) -> dict[str, Any]:
    if not _REVIEW_BROWSER.acquire(blocking=False):
        raise ApplicationPreviewChanged("Close the previous reviewed application window and try again.")
    result: Future[dict[str, Any]] = Future()

    def run() -> None:
        try:
            _run_reviewed_browser(job_id, token, result, keep_open_seconds=keep_open_seconds, submit=submit)
        except ImportError:
            if not result.done():
                result.set_exception(GreenhouseFillError("Patchright is unavailable in the OpenRole API."))
        except Exception as exc:
            if not isinstance(exc, GreenhouseFillError):
                import logging

                logging.getLogger(__name__).exception("reviewed fill failed job=%s", job_id)
            if not result.done():
                result.set_exception(
                    exc if isinstance(exc, GreenhouseFillError)
                    else GreenhouseFillError("Could not prepare the reviewed application in Chrome.")
                )
        finally:
            _REVIEW_BROWSER.release()

    try:
        Thread(target=run, name="reviewed-application-fill", daemon=True).start()
    except RuntimeError:
        _REVIEW_BROWSER.release()
        raise
    return result.result()


def _run_reviewed_browser(
    job_id: str, token: str, result: Future[dict[str, Any]], *, keep_open_seconds: int | None,
    submit: bool = False,
) -> None:
    from patchright.sync_api import sync_playwright

    from openrole.agents.apply_diagnose import goto_resilient, response_headers, response_status, status_block
    from openrole.scrapers.apply_browser import open_apply_browser

    url, raw, answers = _application_review_inputs(job_id)
    expected = _posting_identity(url)
    preferred = ashby_application_url(url) or url
    with sync_playwright() as p:
        # A throwaway profile first; Ashby sometimes renders no fields there, so
        # fall back to the saved Chrome profile before giving up.
        for persistent in (False, None):
            try:
                browser = open_apply_browser(p, headless=False, persistent=persistent)
            except RuntimeError as exc:
                raise GreenhouseFillError("Chromium could not launch from the OpenRole API.") from exc
            page = browser.page
            try:
                response = goto_resilient(page, preferred, attempts=2, timeout_ms=30_000)
                if status_block(response_status(response), response_headers(response)):
                    raise GreenhouseFillError("The employer blocked the browser. Open the application directly.")
                if _posting_identity(page.url) != expected:
                    raise ApplicationPreviewChanged("The employer posting changed. Open a new application preview.")
                form = ensure_application_form(page, start_url=preferred)
                if form["opened"] and _posting_identity(page.url) == expected:
                    break
                if persistent is None:
                    raise ApplicationPreviewChanged("The employer form changed. Open a new application preview.")
            except BaseException:
                browser.close()
                raise
            browser.close()
        try:
            latest_url, raw, answers = _application_review_inputs(job_id)
            if _posting_identity(latest_url) != expected:
                raise ApplicationPreviewChanged("The job's application link changed. Open a new preview.")
            plan, pdf = _application_plan(job_id, page.url, raw, answers, form["fields"])
            fields, uploaded = _apply_reviewed_plan(page, form["fields"], plan, token, pdf)
            blockers = submit_blockers(page, plan, fields, uploaded)
            if raw.get("submit_unconfirmed") or raw.get("auto_submitted_at"):
                blockers.append("Submit was already clicked for this role; check your email before trying again")
            if submit and not blockers:
                outcome = _guarded_submit(page, lambda: _reserve_submit(job_id))
                if outcome["confirmed"]:
                    _mark_applied(job_id)
                else:
                    _note_unconfirmed(job_id, outcome)
                result.set_result(GreenhouseFillResult(
                    job_id=job_id, url=plan["url"], headless=False, filled_fields=fields, uploaded_resume=uploaded,
                    limitations=[outcome["note"]],
                    status=("submitted" if outcome["confirmed"] else
                            "submit_unconfirmed" if outcome["clicked"] else "filled_pending_review"),
                    submit_clicked=outcome["clicked"],
                ).to_dict())
                keep_open_seconds = min(keep_open_seconds or 15, 15)
            else:
                notes = ["Review the fields and resume in Chrome before you submit."]
                if submit:
                    notes = ["Not submitted: " + "; ".join(blockers), *notes]
                result.set_result(GreenhouseFillResult(
                    job_id=job_id, url=plan["url"], headless=False, filled_fields=fields, uploaded_resume=uploaded,
                    limitations=notes, status="filled_pending_review", submit_clicked=False,
                ).to_dict())
            # The response is already visible in OpenRole. Keep the browser
            # available on this same thread until the user finishes reviewing.
            review_seconds = 2700 if keep_open_seconds is None else max(1, min(2700, keep_open_seconds))
            for _ in range(review_seconds):
                if page.is_closed() or page.url.startswith("chrome-error://"):
                    break
                page.wait_for_timeout(1000)
        finally:
            browser.close()


_CHALLENGE_JS = r"""() => {
  const vis = (el) => { const r = el.getBoundingClientRect(); return r.width > 30 && r.height > 30
    && getComputedStyle(el).visibility !== 'hidden'; };
  return Array.from(document.querySelectorAll('iframe')).some((f) => vis(f) &&
    /recaptcha\/api2\/bframe|hcaptcha|challenges\.cloudflare|turnstile|arkoselabs|funcaptcha/i.test(f.src || ''));
}"""

_INVALID_JS = """() => Array.from(document.querySelectorAll('input, textarea, select'))
  .filter((el) => el.offsetParent !== null && el.type !== 'hidden' && el.willValidate && !el.checkValidity())
  .map((el) => (el.getAttribute('aria-label') || el.name || el.id || el.type || '').slice(0, 60))"""

_CONFIRM_RE = re.compile(
    r"thank you for (?:applying|your application)|application (?:was |has been )?"
    r"(?:submitted|received)|we(?:'|’)ve received your application|you(?:'|’)ve successfully submitted your application|"
    r"your application is in[.!](?=\s|$)",
    re.I,
)
_SUBMIT_ERROR_RE = re.compile(
    r"(?:is|are) required|please (?:fill|complete|enter|select)|flagged as (?:possible )?spam|"
    r"couldn(?:'|’)t submit|could not submit|something went wrong|try again",
    re.I,
)


def submit_blockers(
    page: Any, plan: dict[str, Any], filled: list[GreenhouseFilledField], uploaded: str | None,
) -> list[str]:
    """Reasons the guarded submit must not run. Empty list = safe to submit."""
    blockers: list[str] = []
    if plan.get("required_unanswered"):
        blockers.append(f"{plan['required_unanswered']} required question(s) need your answer")
    ok = {f.selector_hint for f in filled if f.filled}
    missed = [r["label"] for r in plan["fields"]
              if r.get("required") and r.get("status") != "attachment" and r["id"] not in ok]
    if missed and not plan.get("required_unanswered"):
        blockers.append("required fields not confirmed: " + ", ".join(m[:40] for m in missed[:4]))
    if any(r.get("status") == "attachment" and r.get("required") for r in plan["fields"]) and not uploaded:
        blockers.append("resume upload not confirmed")
    if not any(r.get("status") == "attachment" for r in plan["fields"]) and plan.get("resume") is None:
        if any("resume" in (r.get("label") or "").lower() or "cv" == (r.get("label") or "").lower()
               for r in plan["fields"] if r.get("required")):
            blockers.append("resume field could not be matched")
    try:
        if page.evaluate(_CHALLENGE_JS):
            blockers.append("a CAPTCHA/bot check is showing (complete it yourself)")
        invalid = page.evaluate(_INVALID_JS)
        if invalid:
            blockers.append("the form reports invalid fields: " + ", ".join(invalid[:4]))
    except Exception:
        blockers.append("could not verify the form state")
    return blockers


def _sibling_already_submitted(session: Any, job: Any) -> bool:
    """Another saved copy of this role (same company and title, often another city) was
    already applied to or has a submission attempt: never send a second application."""
    from sqlalchemy import select

    from openrole.agents.autopilot import _PAST_STATUSES, _role_key
    from openrole.db.models import Job

    key = _role_key(job.company_id, job.title)
    if not key:
        return False
    for other in session.scalars(select(Job).where(Job.company_id == job.company_id, Job.id != job.id)):
        if _role_key(other.company_id, other.title) != key:
            continue
        raw = other.raw_payload or {}
        if (other.status in _PAST_STATUSES or raw.get("submit_unconfirmed") or raw.get("auto_submitted_at")
                or (raw.get("tracker") or {}).get("application_submitted")):
            return True
    return False


def _reserve_submit(job_id: str) -> bool:
    """Persist the attempt before the click, including across restarts and workers."""
    with session_scope() as session:
        job = job_for_payload_update(session, job_id)
        if job is None or job.status not in {"discovered", "reviewing"}:
            return False
        raw = dict(job.raw_payload or {})
        if (raw.get("submit_unconfirmed") or raw.get("auto_submitted_at")
                or (raw.get("tracker") or {}).get("application_submitted")):
            return False
        if _sibling_already_submitted(session, job):
            return False
        raw["submit_unconfirmed"] = {
            "at": datetime.now(timezone.utc).isoformat(),
            "note": "Submission attempt started. Verify with the employer before retrying.",
        }
        job.raw_payload = raw
        return True


def _guarded_submit(page: Any, reserve: Callable[[], bool]) -> dict[str, Any]:
    """Click the form's single submit button, then wait for the employer's confirmation.

    Watches the employer's POST responses and any error text while it waits, so an
    unconfirmed click says whether the application ever reached the employer.
    """
    buttons = page.get_by_role("button", name=re.compile(r"^\s*submit(?: application)?\s*$", re.I))
    visible = [b for b in buttons.all() if b.is_visible()]
    if len(visible) != 1:
        return {"clicked": False, "confirmed": False,
                "note": f"Not submitted: expected one Submit button, found {len(visible)}."}
    host = urlparse(page.url).hostname or ""
    posts: list[dict[str, Any]] = []

    def _on_response(response: Any) -> None:
        try:
            req = response.request
            if req.method == "POST" and urlparse(response.url).hostname == host:
                posts.append({"url": response.url[:160], "status": response.status})
        except Exception:  # noqa: BLE001
            pass

    page.on("response", _on_response)
    start_url = page.url
    before = {m.group(0).casefold() for m in _CONFIRM_RE.finditer(page.inner_text("body", timeout=5000))}
    if not reserve():
        return {"clicked": False, "confirmed": False, "note": "This role is already tracked or has a submission attempt."}
    visible[0].click(timeout=5000)
    error = None
    for _ in range(30):
        page.wait_for_timeout(1000)
        try:
            text = page.inner_text("body", timeout=2000)
        except Exception:  # noqa: BLE001
            continue
        fresh_receipt = any(m.group(0).casefold() not in before for m in _CONFIRM_RE.finditer(text))
        if fresh_receipt and not _SUBMIT_ERROR_RE.search(text) and not page.evaluate(_CHALLENGE_JS):
            return {"clicked": True, "confirmed": True, "note": "Submitted; the employer confirmed it.",
                    "evidence": {"posts": posts}}
        if page.evaluate(_CHALLENGE_JS):
            return {"clicked": True, "confirmed": False, "evidence": {"posts": posts, **_submit_evidence(page)},
                    "note": "Submit was clicked but a CAPTCHA appeared. Finish it in Chrome."}
        if error is None and (m := _SUBMIT_ERROR_RE.search(text)):
            error = m.group(0)
    tail = f" The page said: “{error}”." if error else ""
    sent = (" The page received a POST response (HTTP " + ", ".join(str(p["status"]) for p in posts[-3:]) + ")."
            if posts else " No POST response was observed from the posting host.")
    moved = " (the page changed)" if page.url != start_url else ""
    return {"clicked": True, "confirmed": False, "evidence": {"posts": posts, **_submit_evidence(page)},
            "note": f"Submit was clicked{moved} but no confirmation appeared in 30 s.{sent}{tail} Check Chrome/your email."}


def _submit_evidence(page: Any) -> dict[str, Any]:
    """What the page showed after an unconfirmed submit, so the user can check it."""
    evidence: dict[str, Any] = {"url": page.url}
    try:
        evidence["text"] = " ".join(page.inner_text("body", timeout=2000).split())[-600:]
    except Exception:  # noqa: BLE001
        pass
    return evidence


def _note_unconfirmed(job_id: str, outcome: dict[str, Any]) -> None:
    """Remember a clicked-but-unconfirmed submit so nothing clicks Submit on this role again."""
    if not outcome.get("clicked"):
        return
    name = ""
    with session_scope() as session:
        job = job_for_payload_update(session, job_id)
        if job is not None:
            raw = dict(job.raw_payload or {})
            raw["submit_unconfirmed"] = {
                "at": datetime.now(timezone.utc).isoformat(),
                "note": outcome.get("note"),
                **(outcome.get("evidence") or {}),
            }
            job.raw_payload = raw
            name = " · ".join(x for x in ((job.company.name if job.company else None), job.title) if x)
    from openrole.notifications import notify

    notify("submit_unconfirmed", f"Check your application: {name or job_id[:8]}",
           f"{outcome.get('note') or 'Submit was clicked but no confirmation appeared.'} "
           "Check your email, then mark it Applied or allow a new attempt.",
           level="warn", job_id=job_id)


def _mark_applied(job_id: str) -> None:
    from openrole.db.repository import update_job_status

    name = ""
    with session_scope() as session:
        job = job_for_payload_update(session, job_id)
        if job is not None:
            if job.status in {"discovered", "reviewing"}:
                update_job_status(session, job_id, "applied")
            raw = dict(job.raw_payload or {})
            raw.pop("submit_unconfirmed", None)
            raw["auto_submitted_at"] = datetime.now(timezone.utc).isoformat()
            job.raw_payload = raw
            name = " · ".join(x for x in ((job.company.name if job.company else None), job.title) if x)
            session.commit()
    from openrole.notifications import notify

    notify("submitted", f"Applied: {name or job_id[:8]}", "The employer confirmed your application.",
           level="ok", job_id=job_id)


def _apply_reviewed_plan(
    page: Any, fields: list[dict[str, Any]], plan: dict[str, Any], token: str, pdf: bytes | None,
) -> tuple[list[GreenhouseFilledField], str | None]:
    if not hmac.compare_digest(token, plan["preview_token"]):
        raise ApplicationPreviewChanged("The form, answers, or resume changed. Open a new preview to review the differences.")
    fields_by_id = {f.get("id"): f for f in fields}
    group_fields = {}
    for field in fields:
        if field.get("group"):
            group_fields.setdefault(field["group"], []).append(field)
    filled = []
    uploaded = None
    for row in plan["fields"]:
        field = fields_by_id[row["id"]]
        label = row["label"]
        value = row["value"] or ""
        ok = False
        reason = row["reason"] or "No reviewed answer."
        if _posting_identity(page.url) != _posting_identity(plan["url"]) or (
            urlparse(page.url).hostname != urlparse(plan["url"]).hostname
        ):
            raise ApplicationPreviewChanged("Chrome left the reviewed posting. Review the form before continuing.")
        if value and not row["manual"] and not _SUBMIT_NAME_RE.search(label):
            try:
                if row["status"] == "attachment" and pdf is not None:
                    el = page.locator(f'input[type=file][data-or-field="{field["id"]}"]')
                    el.set_input_files({"name": value, "mimeType": "application/pdf", "buffer": pdf})
                    # ATS widgets may clear the native file input. In that
                    # case the candidate should verify the visible filename.
                    ok = el.evaluate("(input, name) => input.files?.[0]?.name === name", value)
                    if ok:
                        uploaded = plan["resume"]["path"]
                    reason = "Verify the resume attachment in Chrome."
                else:
                    ok = _fill_reviewed_field(page, field, value, group_fields.get(label, []))
                    reason = "Chrome did not confirm this value. Review this field."
            except Exception:
                reason = "This field could not be filled. Review it in Chrome."
        filled.append(GreenhouseFilledField(
            label=label, selector_hint=row["id"], value=value, field_type=row["type"],
            filled=ok, skipped_reason=None if ok else reason,
        ))
    return filled, uploaded


def _fill_reviewed_field(page: Any, field: dict[str, Any], value: str, group: list[dict[str, Any]]) -> bool:
    fid = field["id"]
    control = page.locator(f'[data-or-field="{fid}"]')
    field_type = field["type"]
    if group:
        matching = [f for f in group if f["label"] == value]
        if len(matching) != 1:
            return False
        target_id = matching[0]["id"]
        for option in group:
            el = page.locator(f'[data-or-field="{option["id"]}"]')
            if el.is_checked() and option["id"] != target_id:
                return False
        target = page.locator(f'[data-or-field="{target_id}"]')
        target.check(timeout=3000, force=True)
        return target.is_checked()
    if field_type == "yes_no":
        button = control.get_by_role("button", name=value, exact=True)
        if button.get_attribute("aria-pressed") != "true":
            # Ashby does not set type="button". Do not risk clicking a
            # button if another employer renders it inside a native form.
            if button.evaluate("(el) => el.form !== null && el.type !== 'button'"):
                return False
            button.click(timeout=3000)
        return button.get_attribute("aria-pressed") == "true"
    if field_type == "radio":
        if (field.get("options") or []).count(value) != 1:
            return False
        # Match the stamped option label without interpolating employer text
        # into a CSS selector.
        for radio in control.all():
            if radio.get_attribute("data-or-option") == value:
                radio.check(timeout=3000, force=True)
                return radio.is_checked()
        return False
    if field_type == "select":
        if (field.get("options") or []).count(value) != 1:
            return False
        control.select_option(label=value, timeout=3000)
        return control.evaluate("(el) => el.selectedOptions[0]?.textContent?.trim()") == value
    if field_type not in {"text", "textarea", "email", "tel", "number", "url", "date"}:
        return False
    control.fill(value, timeout=3000)
    return control.input_value() == value


def _run_browser_fill(
    *,
    url: str,
    values: dict[str, str],
    answers: list[dict[str, Any]],
    pdf_path: Path | None,
    headless: bool,
    take_screenshot: bool,
    job_id: str,
    company: str,
    title: str,
    keep_open_seconds: int = 0,
) -> tuple[list[GreenhouseFilledField], str | None, str | None]:
    try:
        from patchright.sync_api import sync_playwright
    except ImportError as exc:
        raise GreenhouseFillError(
            "patchright not installed. Install with: pip install 'openrole[careershift]' "
            "&& python -m patchright install chromium"
        ) from exc

    from openrole.scrapers.handshake_client import patchright_browser_ready

    if not patchright_browser_ready():
        raise GreenhouseFillError(
            "No Chromium for Patchright. Run: python -m patchright install chromium"
        )

    filled: list[GreenhouseFilledField] = []
    screenshot_path: str | None = None
    uploaded: str | None = None
    preferred = ashby_application_url(url) or url

    with sync_playwright() as p:
        from openrole.scrapers.apply_browser import open_apply_browser

        session = open_apply_browser(p, headless=headless)
        page = session.page
        from openrole.agents.apply_diagnose import (
            dismiss_consent,
            drop_new_tabs,
            goto_resilient,
        )
        from openrole.agents.apply_drive import drive_to_application_form

        try:
            goto_resilient(page, preferred, attempts=3, timeout_ms=45_000)
        except Exception as exc:  # noqa: BLE001
            session.close()
            raise GreenhouseFillError(
                f"Could not open apply URL for fill: {exc}"
            ) from exc
        page.wait_for_timeout(500)
        dismiss_consent(page)
        drop_new_tabs(page)

        opened = ensure_application_form(page, start_url=preferred)
        if not opened.get("opened"):
            drive_to_application_form(
                page,
                is_form_ready=lambda: looks_like_application_form(
                    extract_form_fields(page).get("fields") or []
                ),
                budget=5,
                use_llm=True,
            )
            opened = ensure_application_form(page, start_url=page.url)
        fields = list(opened.get("fields") or [])
        if not looks_like_application_form(fields):
            # Fall back once more with extract after legacy apply click
            _maybe_click_apply_entry(page)
            page.wait_for_timeout(800)
            fields = list(extract_form_fields(page).get("fields") or [])

        for field in fields:
            label = str(field.get("label") or "").strip() or "(untitled)"
            ftype = str(field.get("type") or "text")
            fid = str(field.get("id") or "")
            if _SUBMIT_NAME_RE.search(label):
                filled.append(
                    GreenhouseFilledField(
                        label=label,
                        value="",
                        field_type=ftype,
                        filled=False,
                        skipped_reason="submit_control_skipped",
                    )
                )
                continue
            if ftype == "file":
                continue

            from openrole.agents.app_assistant import is_candidate_only_question

            choice = ftype in {"radio", "select", "checkbox"}
            if choice and (is_sensitive_legal_question(label) or is_candidate_only_question(label)):
                # Standing answers must be one of the live options, never free text.
                value = _option_answer_for_field(field, values, answers)
            else:
                value = _value_for_label(label, values, answers)
                if not value and choice:
                    value = _option_answer_for_field(field, values, answers)

            if not value:
                filled.append(
                    GreenhouseFilledField(
                        label=label,
                        value="",
                        field_type=ftype,
                        filled=False,
                        skipped_reason="no_matching_value",
                    )
                )
                continue

            try:
                ok = _fill_extracted_field(page, field, value)
                filled.append(
                    GreenhouseFilledField(
                        label=label,
                        selector_hint=fid or ftype,
                        value=value if len(value) < 200 else value[:197] + "...",
                        field_type=ftype,
                        filled=ok,
                        skipped_reason=None if ok else "fill_failed",
                    )
                )
            except Exception as exc:  # noqa: BLE001
                filled.append(
                    GreenhouseFilledField(
                        label=label,
                        value=value[:80],
                        field_type=ftype,
                        filled=False,
                        skipped_reason=f"error:{exc}",
                    )
                )

        if pdf_path and pdf_path.is_file():
            uploaded = _try_upload_resume(page, pdf_path, filled)

        if take_screenshot:
            out_dir = _SCREENSHOT_ROOT / job_id
            out_dir.mkdir(parents=True, exist_ok=True)
            stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
            shot = out_dir / f"ats-fill-{stamp}.png"
            page.screenshot(path=str(shot), full_page=True)
            screenshot_path = str(shot)

        # Headed: leave the window open so the candidate can review + submit.
        # Never click Submit ourselves. Close after keep_open_seconds (or never if huge).
        if not headless and keep_open_seconds > 0:
            from openrole.api.activity_store import log as act_log

            mins = max(1, keep_open_seconds // 60)
            act_log(
                f"ATS fill done ({session.mode}) — browser stays open ~{mins}m for review/submit "
                f"(never auto-submits). Complete any CAPTCHA yourself, then submit.",
                level="ok",
                icon="check",
            )
            # Chunked wait so the page stays responsive; user can close the window early.
            remaining = keep_open_seconds
            while remaining > 0:
                step = min(15, remaining)
                try:
                    page.wait_for_timeout(step * 1000)
                except Exception:  # noqa: BLE001 — window closed by user
                    break
                remaining -= step
                try:
                    # Detect closed page/browser
                    _ = page.url
                except Exception:  # noqa: BLE001
                    break

        # Explicit: do NOT click submit. Close browser.
        session.close()

    _ = (company, title, opened)
    return filled, screenshot_path, uploaded


def _fill_extracted_field(page: Any, field: dict[str, Any], value: str) -> bool:
    fid = str(field.get("id") or "")
    ftype = str(field.get("type") or "text")
    if not fid:
        return False

    if ftype == "radio":
        # Prefer data-or-option match from extract
        opts = page.query_selector_all(f'[data-or-field="{fid}"]')
        want = value.strip().lower()
        for el in opts:
            opt = (el.get_attribute("data-or-option") or el.get_attribute("value") or "").strip()
            label = _label_for_element(page, el) or opt
            if want == opt.lower() or want == label.lower() or want in label.lower() or label.lower() in want:
                el.click(timeout=3000)
                return True
            # Yes/No heuristics
            if want in {"yes", "y", "true"} and re.search(r"^yes\b", label, re.I):
                el.click(timeout=3000)
                return True
            if want in {"no", "n", "false"} and re.search(r"^no\b", label, re.I):
                el.click(timeout=3000)
                return True
        return False

    if ftype == "select":
        el = page.query_selector(f'[data-or-field="{fid}"]')
        if not el:
            return False
        try:
            el.select_option(label=value, timeout=4000)
            return True
        except Exception:  # noqa: BLE001
            try:
                el.select_option(value=value, timeout=4000)
                return True
            except Exception:  # noqa: BLE001
                return False

    if ftype == "checkbox":
        el = page.query_selector(f'[data-or-field="{fid}"]')
        if not el:
            return False
        if value.strip().lower() in {"yes", "true", "1", "y", "on"}:
            el.check(timeout=3000)
            return True
        return False

    el = page.query_selector(f'[data-or-field="{fid}"]')
    if not el:
        return False
    el.click(timeout=2000)
    el.fill(value, timeout=5000)
    return True


def _standing_value(label: str, options: list[str], answers: list[dict[str, Any]]) -> str | None:
    """His standing answer (work authorization, sponsorship, relocation) for a live field.

    Re-matched against the live form's options. A saved standing answer for the
    same question means the job's country check already passed; otherwise only
    questions that name the US (or sponsorship) qualify.
    """
    from openrole.agents.standing_answers import standing_answer

    key = _preview_key(label)
    saved = any(
        item.get("standing") and _preview_key(str(item.get("question") or "")) == key for item in answers or []
    )
    question = label + (f" [{' | '.join(options)}]" if options else "")
    found = standing_answer(question, us_job=True if saved else None)
    return found.answer if found else None


def _option_answer_for_field(
    field: dict[str, Any],
    values: dict[str, str],
    answers: list[dict[str, Any]],
) -> str | None:
    """Match drafted answers / profile to radio/select options."""
    label = str(field.get("label") or "")
    options = [str(o) for o in (field.get("options") or []) if o]
    from openrole.agents.app_assistant import is_candidate_only_question

    if is_sensitive_legal_question(label) or is_candidate_only_question(label):
        if standing := _standing_value(label, options, answers):
            return standing if standing in options or not options else None
        # Otherwise legal attestations are the candidate's call (career-ops apply.md
        # field contract). This used to answer "Yes" to any "authorized"/"legally"
        # question whenever the visa string mentioned F-1 or OPT, including
        # "without restriction", "on a permanent basis" and "...and will not
        # require sponsorship", which are false for an F-1 student.
        return None
    drafted = _value_for_label(label, values, answers)
    if drafted:
        # If drafted text equals an option or contains it
        for opt in options:
            o = opt.lower().strip()
            if drafted.strip().lower() == o or re.search(rf"(?<![a-z0-9]){re.escape(o)}(?![a-z0-9])", drafted.lower()):
                return opt  # whole-word: "No" must not match inside "now"/"not"/"know"
        return drafted

    label_l = label.lower()
    # Programming language preference
    if "programming" in label_l or "language" in label_l:
        for prefer in ("Python", "Java", "C++"):
            if prefer in options:
                return prefer
    # Country / location eligibility
    if "country" in label_l or "united states" in " ".join(options).lower():
        for prefer in ("United States", "United States of America", "US", "USA"):
            for opt in options:
                if prefer.lower() == opt.lower() or prefer.lower() in opt.lower():
                    return opt
    return None


_SENSITIVE_LEGAL_RE = re.compile(
    r"(authori[sz]ed|authori[sz]ation|legally|eligible to work|right to work|"
    r"sponsor|visa|immigration|work permit|citizen|permanent resident|green card|"
    r"clearance|export control|itar|\bear\b|u\.?s\.? person|without restriction|"
    r"permanent basis)",
    re.I,
)


def is_sensitive_legal_question(label: str) -> bool:
    """Work-authorization / sponsorship / citizenship / clearance attestations."""
    return bool(_SENSITIVE_LEGAL_RE.search(label or ""))


def _maybe_click_apply_entry(page: Any) -> None:
    """Click a primary Apply entry button if present — never final submit.

    Ashby uses \"Apply for this Job\" (not just \"Apply\").
    """
    from openrole.agents.ats_form import _try_apply_trigger

    _try_apply_trigger(page)


def _try_upload_resume(
    page: Any,
    pdf_path: Path,
    filled: list[GreenhouseFilledField],
) -> str | None:
    file_inputs = page.query_selector_all("input[type=file]")
    for el in file_inputs:
        try:
            label = _label_for_element(page, el) or (el.get_attribute("name") or "file")
            if label and not _RESUME_INPUT_RE.search(label):
                # Still try first file input if only one exists
                if len(file_inputs) > 1:
                    continue
            el.set_input_files(str(pdf_path))
            filled.append(
                GreenhouseFilledField(
                    label=label,
                    selector_hint="file",
                    value=str(pdf_path),
                    field_type="file",
                    filled=True,
                )
            )
            return str(pdf_path)
        except Exception as exc:  # noqa: BLE001
            filled.append(
                GreenhouseFilledField(
                    label="resume_upload",
                    value=str(pdf_path),
                    field_type="file",
                    filled=False,
                    skipped_reason=f"upload_error:{exc}",
                )
            )
    return None


def _label_for_element(page: Any, el: Any) -> str:
    for attr in ("aria-label", "placeholder", "name", "id"):
        val = el.get_attribute(attr)
        if val and val.strip():
            if attr == "id":
                # try label[for=id]
                try:
                    lab = page.query_selector(f'label[for="{val}"]')
                    if lab:
                        t = (lab.inner_text() or "").strip()
                        if t:
                            return t
                except Exception:  # noqa: BLE001
                    pass
            return val.strip()
    # Parent label
    try:
        handle = el.evaluate_handle(
            """(node) => {
              const lab = node.closest('label');
              if (lab) return lab;
              const id = node.id;
              if (id) return document.querySelector('label[for=\"' + id + '\"]');
              return null;
            }"""
        )
        if handle:
            text = handle.evaluate("n => n ? (n.innerText || '') : ''")
            if text and str(text).strip():
                return str(text).strip().split("\n")[0][:120]
    except Exception:  # noqa: BLE001
        pass
    return ""


def _value_for_label(
    label: str,
    values: dict[str, str],
    answers: list[dict[str, Any]],
) -> str | None:
    from openrole.agents.app_assistant import is_candidate_only_question

    if is_sensitive_legal_question(label) or is_candidate_only_question(label):
        # His standing answer, or nothing: legal / demographic answers are his own.
        return _standing_value(label, [], answers)
    key = _match_alias(label)
    if key and values.get(key):
        return values[key]

    # Match against drafted Q&A on meaningful words only (stopwords like "are",
    # "you", "the" made unrelated questions match each other).
    label_l = label.lower()
    best: str | None = None
    best_score = 0.0
    label_tokens = {t for t in re.findall(r"[a-z0-9]+", label_l) if t not in _STOPWORDS and len(t) > 2}
    for item in answers:
        q = str(item.get("question") or "")
        a = str(item.get("answer") or "").strip()
        if not a or not label_tokens:
            continue
        if q.strip().lower() == label_l.strip():
            return a
        q_tokens = {t for t in re.findall(r"[a-z0-9]+", q.lower()) if t not in _STOPWORDS and len(t) > 2}
        overlap = len(label_tokens & q_tokens)
        ratio = overlap / max(1, min(len(label_tokens), len(q_tokens)))
        if overlap >= 2 and ratio >= 0.6 and ratio > best_score:
            best_score = ratio
            best = a
    if best:
        return best

    # Direct answer key
    for k, v in values.items():
        if k.startswith("answer::") and any(tok in k for tok in label_tokens if len(tok) > 3):
            return v
    return None


# A bare "name" alias must not fill these (company/school/reference names).
_NAME_EXCLUDE_RE = re.compile(
    r"\b(company|employer|school|university|college|reference|referr\w*|emergency|manager|"
    r"recruiter|hiring|preferred|pronoun|middle)\b",
    re.I,
)


def _match_alias(label: str) -> str | None:
    """Whole-word alias match. Substring matching filled "Ethnicity" with the
    candidate's city, "Company name" with her name and "relocation" questions
    with her location."""
    low = (label or "").lower().strip()
    for key, aliases in _FIELD_ALIASES.items():
        for alias in aliases:
            if not re.search(rf"(?<![a-z]){re.escape(alias)}(?![a-z])", low):
                continue
            if key == "full_name" and alias == "name" and _NAME_EXCLUDE_RE.search(low):
                continue
            if key == "location" and re.search(r"\b(relocat\w*|willing)\b", low):
                continue
            return key
    return None


def _redact(value: str) -> str:
    if "@" in value:
        local, _, domain = value.partition("@")
        return f"{local[:2]}***@{domain}"
    return value[:2] + "***" if len(value) > 2 else "***"
