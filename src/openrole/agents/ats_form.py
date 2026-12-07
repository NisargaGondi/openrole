"""ATS application form helpers — Ashby/Greenhouse/Lever (career-ops apply parity).

Key Ashby quirk: the Overview tab has no form. You must open `/application`
or click "Apply for this Job" before fields exist. Never clicks Submit.
"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlparse, urlunparse

# Port of career-ops web/src/lib/apply/extract.ts (deterministic DOM extract).
_EXTRACT_FORM_JS = """
() => {
  const clean = (s) => (s || "").replace(/\\s+/g, " ").trim();
  const isUuid = (s) => /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test((s || "").trim());
  const isGenericPh = (s) => /^(start typing|select\\b|choose|search\\b|type\\b|--|please select|e\\.?g\\.?)/i.test((s || "").trim());
  const ok = (s) => {
    const t = (s || "").trim();
    return t && !isUuid(t) && !isGenericPh(t) ? t : "";
  };
  const pure = (node) => {
    if (!node) return "";
    const c = node.cloneNode(true);
    c.querySelectorAll?.("input, select, textarea, option, button, [role=option], [class*='menu' i]").forEach((n) => n.remove());
    return clean(c.textContent);
  };
  function fieldGroup(el) {
    return el.closest(
      '[class*="field-entry" i], [class*="fieldEntry" i], [class*="form-group" i], [class*="question" i], [class*="field__" i], [class*="__field" i], fieldset, [class*="field" i]'
    );
  }
  function ashbyTitle(entry) {
    return entry?.querySelector(".ashby-application-form-question-title");
  }
  function labelFor(el) {
    const aria = el.getAttribute("aria-label");
    if (ok(aria)) return aria;
    const labelledby = el.getAttribute("aria-labelledby");
    if (labelledby) {
      const t = labelledby.split(/\\s+/).map((id) => document.getElementById(id)?.textContent || "").join(" ");
      if (ok(t)) return t;
    }
    const id = el.id;
    if (id) {
      const l = document.querySelector('label[for="' + CSS.escape(id) + '"]');
      if (l && ok(pure(l))) return pure(l);
    }
    const parentLabel = el.closest("label");
    if (parentLabel && ok(pure(parentLabel))) return pure(parentLabel);
    const grp = fieldGroup(el);
    if (grp) {
      const lab = grp.querySelector(
        'label, legend, [class*="question-title" i], [class*="heading" i], [class*="label" i], [class*="title" i]'
      );
      if (lab && ok(pure(lab))) return pure(lab);
    }
    let c = el.parentElement;
    for (let i = 0; i < 4 && c; i++, c = c.parentElement) {
      const lab = c.querySelector('label, legend, [class*="label" i], [class*="title" i], h3, h4, h5');
      if (lab && ok(pure(lab))) return pure(lab);
    }
    const ph = el.placeholder;
    if (ok(ph)) return ph;
    return ok(el.name);
  }
  function groupLabel(firstRadio, options) {
    const rg = firstRadio.closest("[role=radiogroup], fieldset");
    if (rg) {
      const al = rg.getAttribute("aria-label");
      if (al) return al;
      const lb = rg.getAttribute("aria-labelledby");
      if (lb) {
        const t = lb.split(/\\s+/).map((id) => document.getElementById(id)?.textContent || "").join(" ");
        if (t.trim()) return t;
      }
      const legend = rg.querySelector("legend");
      if (legend?.textContent?.trim()) return legend.textContent;
    }
    const optSet = new Set(options.map((o) => o.toLowerCase()));
    const container = fieldGroup(firstRadio) || firstRadio.parentElement?.parentElement || firstRadio.parentElement;
    if (container) {
      const cands = container.querySelectorAll(
        'label, legend, h1, h2, h3, h4, h5, h6, [class*="question-title" i], [class*="heading" i], [class*="label" i], [class*="title" i], [class*="question" i]'
      );
      for (const c of Array.from(cands)) {
        const t = pure(c);
        if (t && t.length > 2 && t.length < 160 && !optSet.has(t.toLowerCase()) && !isUuid(t) && !isGenericPh(t)) return t;
      }
    }
    return "";
  }

  const fields = [];
  const seenRadio = new Set();
  const ashbyForm = document.querySelector(".ashby-application-form-container");
  const els = Array.from((ashbyForm || document).querySelectorAll("input, textarea, select"));
  const seenAshbyGroups = new Set();
  let n = 0;
  for (const el of els) {
    const tag = el.tagName.toLowerCase();
    const itype = (el.type || "").toLowerCase();
    if (tag === "input" && ["hidden", "submit", "button", "image", "reset"].includes(itype)) continue;
    if (el.offsetParent === null && !["radio", "checkbox", "file"].includes(itype)) continue;
    if (el.closest('[class*="autofill" i]')) continue;
    const inReactSelect = el.closest('[class*="select__"], .select-shell');
    const isCombobox = el.getAttribute("role") === "combobox";
    if (inReactSelect && tag === "input" && !isCombobox) continue;
    const entry = el.closest(
      ".ashby-application-form-field-entry, .ashby-application-form-input-radio-group, .ashby-application-form-input-checkbox-group"
    );
    const title = ashbyTitle(entry);
    const visibleRequired = (node) => !!node && (
      /\\*\\s*$/.test(node.textContent || "")
      || /(?:^|\\s)_required(?:_|\\s|$)/.test(node.className || "")
    );
    const education = !!title && /^education history\\s*\\*?$/i.test(clean(title.textContent));
    const required = !!el.required || el.getAttribute("aria-required") === "true"
      || (!education && visibleRequired(title)) || (education && isCombobox && visibleRequired(title));
    const nativeId = el.id || undefined;
    const nativeName = el.name || undefined;
    const fid = "or" + n++;
    const yesNo = el.closest(".ashby-application-form-input-yesno");
    if (yesNo && title) {
      if (!seenAshbyGroups.has(yesNo)) {
        seenAshbyGroups.add(yesNo);
        yesNo.setAttribute("data-or-field", fid);
        const options = Array.from(yesNo.querySelectorAll("button[data-option]"))
          .map((button) => clean(button.textContent));
        fields.push({ id: fid, type: "yes_no", label: pure(title).replace(/\\s*\\*$/, ""), required, options });
      }
      continue;
    }
    if (isCombobox) {
      el.setAttribute("data-or-field", fid);
      const label = education ? "Education History: School" : pure(title) || labelFor(el);
      fields.push({ id: fid, type: "select", combobox: true, label: clean(label).replace(/\\s*\\*$/, ""), required, options: [], nativeId, nativeName });
      continue;
    }
    if (itype === "radio") {
      const name = el.name;
      if (name && seenRadio.has(name)) { n--; continue; }
      if (name) seenRadio.add(name);
      const group = Array.from(document.querySelectorAll('input[type=radio][name="' + CSS.escape(name) + '"]'));
      const options = group.map((r) => clean(labelFor(r) || r.value));
      group.forEach((r, i) => {
        r.setAttribute("data-or-field", fid);
        r.setAttribute("data-or-option", options[i]);
      });
      fields.push({ id: fid, type: "radio", label: clean(pure(title) || groupLabel(el, options)).replace(/\\s*\\*$/, "") || name, required, options });
      continue;
    }
    el.setAttribute("data-or-field", fid);
    if (tag === "select") {
      const options = Array.from(el.options).filter((o) => !o.disabled && o.value).map((o) => clean(o.textContent));
      const part = education && /^(month|year)/i.exec(el.options[0]?.textContent || "");
      const label = part ? labelFor(el) + " (" + part[0].toLowerCase() + ")" : labelFor(el);
      fields.push({ id: fid, type: "select", label: clean(label), required, options, nativeId, nativeName });
      continue;
    }
    const type = tag === "textarea" ? "textarea" : ["email", "tel", "url", "number", "date", "checkbox", "file"].includes(itype) ? itype : "text";
    const ml = el.maxLength;
    // Multi-select checkboxes ("How did you hear about us?" -> Glassdoor, Blog, ...)
    // were each read as their own question. Record the group question + options.
    let group, groupOptions;
    if (itype === "checkbox") {
      const box = el.closest("fieldset, [role=group]") || fieldGroup(el);
      const boxes = box ? Array.from(box.querySelectorAll("input[type=checkbox]")) : [];
      if (boxes.length > 1 && boxes.length <= 40) {
        groupOptions = boxes.map((b) => clean(labelFor(b) || b.value)).filter(Boolean);
        group = clean(pure(title) || groupLabel(el, groupOptions)).replace(/\\s*\\*$/, "") || undefined;
      }
    }
    fields.push({
      id: fid,
      type,
      label: clean(labelFor(el)),
      required,
      maxLength: ml && ml > 0 ? ml : undefined,
      value: el.value || undefined,
      accept: type === "file" ? el.accept : undefined,
      nativeId,
      nativeName,
      group,
      groupOptions,
    });
  }
  return { title: document.title, url: location.href, fields };
}
"""

_SUBMIT_RE = re.compile(
    r"submit|apply\s*now|send\s*application|complete\s*application|finish\s*application",
    re.I,
)
_APPLY_CTA_RE = re.compile(
    r"^(apply(\s+for\s+this\s+job)?(\s+now)?(\s+externally)?|"
    r"start\s+application|begin\s+application|"
    r"apply\s+on\s+(the\s+)?company(\s+site|\s+website)?)$",
    re.I,
)


def is_ashby_url(url: str) -> bool:
    try:
        host = urlparse(url).hostname or ""
    except Exception:
        return False
    return "ashbyhq.com" in host.lower()


def ashby_application_url(url: str) -> str | None:
    """Normalize Ashby posting URL → .../{jobId}/application when needed."""
    if not url or not is_ashby_url(url):
        return None
    try:
        parsed = urlparse(url.strip())
    except Exception:
        return None
    parts = [p for p in parsed.path.split("/") if p]
    if not parts:
        return None
    # jobs.ashbyhq.com/{org}/{jobId}[/application]
    if parts[-1].lower() == "application":
        return urlunparse(parsed)
    if len(parts) >= 2:
        new_path = "/" + "/".join(parts[:2]) + "/application"
        return urlunparse(parsed._replace(path=new_path, query="", fragment=""))
    return None


def looks_like_application_form(fields: list[dict[str, Any]]) -> bool:
    """career-ops heuristic: need real app fields, not a lone search box."""
    if not fields:
        return False
    types = {str(f.get("type") or "") for f in fields}
    substantive = [
        f
        for f in fields
        if str(f.get("type") or "") in {"text", "email", "tel", "textarea", "radio", "select", "file", "checkbox"}
        and (f.get("label") or "").strip()
    ]
    if len(substantive) >= 2:
        return True
    if "file" in types and any(str(f.get("type")) in {"text", "email", "tel"} for f in fields):
        return True
    labels = " ".join(str(f.get("label") or "").lower() for f in fields)
    return bool(re.search(r"email|phone|resume|full name|first name", labels))


def extract_form_fields(page: Any) -> dict[str, Any]:
    """Run career-ops-style extract on the current page."""
    data = page.evaluate(_EXTRACT_FORM_JS)
    if not isinstance(data, dict):
        return {"title": "", "url": getattr(page, "url", ""), "fields": []}
    fields = data.get("fields") or []
    return {
        "title": data.get("title") or "",
        "url": data.get("url") or getattr(page, "url", ""),
        "fields": fields if isinstance(fields, list) else [],
    }


def ensure_application_form(page: Any, *, start_url: str | None = None) -> dict[str, Any]:
    """
    Make sure the live application form is visible (Ashby Overview → Application).

    Strategy (career-ops session.ts / diagnose.tryApplyTrigger):
      1. If Ashby posting URL, navigate directly to /application
      2. Wait for form controls
      3. If still Overview-like, click Apply CTA / Application tab
    """
    notes: list[str] = []
    url = (start_url or getattr(page, "url", "") or "").strip()

    app_url = ashby_application_url(url)
    if app_url and "/application" not in (urlparse(page.url).path or "").lower():
        try:
            page.goto(app_url, wait_until="domcontentloaded", timeout=45_000)
            page.wait_for_timeout(900)
            notes.append(f"Navigated to Ashby application URL: {app_url}")
        except Exception as exc:  # noqa: BLE001
            notes.append(f"Ashby /application navigation failed: {exc}")

    _wait_for_any_control(page, timeout_ms=12_000)
    form = extract_form_fields(page)
    if looks_like_application_form(form["fields"]):
        return {**form, "notes": notes, "opened": True}

    # Application tab (Ashby Overview | Application)
    if _click_application_tab(page):
        notes.append("Clicked Application tab")
        page.wait_for_timeout(800)
        _wait_for_any_control(page, timeout_ms=6_000)
        form = extract_form_fields(page)
        if looks_like_application_form(form["fields"]):
            return {**form, "notes": notes, "opened": True}

    if _try_apply_trigger(page):
        notes.append("Clicked Apply CTA to reveal form")
        page.wait_for_timeout(1000)
        _wait_for_any_control(page, timeout_ms=8_000)
        # Ashby often lands on /application after CTA
        form = extract_form_fields(page)
        if not looks_like_application_form(form["fields"]):
            app_url2 = ashby_application_url(page.url)
            if app_url2 and app_url2 != page.url:
                try:
                    page.goto(app_url2, wait_until="domcontentloaded", timeout=30_000)
                    page.wait_for_timeout(800)
                    notes.append(f"Follow-up navigate to {app_url2}")
                except Exception:  # noqa: BLE001
                    pass
            form = extract_form_fields(page)

    return {
        **form,
        "notes": notes,
        "opened": looks_like_application_form(form.get("fields") or []),
    }


def questions_for_draft(fields: list[dict[str, Any]]) -> list[str]:
    """Free-text / choice questions worth drafting (skip name/email/phone/file)."""
    skip = re.compile(
        r"^(full\s*name|first\s*name|last\s*name|email|e-?mail|phone|mobile|"
        r"linkedin|github|website|portfolio|resume|cv|cover\s*letter|"
        r"sms\s*consent|autofill)",
        re.I,
    )
    out: list[str] = []
    seen: set[str] = set()
    for f in fields:
        label = (f.get("label") or "").strip()
        ftype = str(f.get("type") or "")
        group = str(f.get("group") or "").strip()
        if ftype == "checkbox" and group:
            # One question per checkbox group, not one per option.
            f = {**f, "options": f.get("groupOptions") or [], "label": group}
            label = group
        if not label or skip.search(label):
            continue
        if ftype in {"file", "hidden"}:
            continue
        key = label.lower()
        if key in seen:
            continue
        seen.add(key)
        opts = f.get("options") or []
        if opts and ftype in {"radio", "select", "checkbox", "yes_no"}:
            out.append(f"{label} [{' | '.join(str(o) for o in opts[:12])}]")
        else:
            out.append(label)
    return out


def _wait_for_any_control(page: Any, *, timeout_ms: int) -> None:
    sel = (
        'form input, form textarea, input[type=file], [role=combobox], '
        '[class*="application-form" i], [class*="ashby-application" i]'
    )
    try:
        page.wait_for_selector(sel, timeout=timeout_ms)
    except Exception:  # noqa: BLE001
        page.wait_for_timeout(min(1200, timeout_ms // 4))


def _click_application_tab(page: Any) -> bool:
    try:
        tabs = page.query_selector_all("a, button, [role=tab]")
    except Exception:  # noqa: BLE001
        return False
    for el in tabs:
        try:
            text = (el.inner_text() or "").strip()
        except Exception:  # noqa: BLE001
            continue
        if re.fullmatch(r"application", text, re.I):
            try:
                el.click(timeout=3000)
                return True
            except Exception:  # noqa: BLE001
                return False
    return False


def _try_apply_trigger(page: Any) -> bool:
    """career-ops diagnose.tryApplyTrigger — never clicks Submit."""
    # Prefer in-page ATS application links
    try:
        links = page.query_selector_all(
            'a[href*="ashbyhq"], a[href*="/application"], a[href*="/apply"]'
        )
        for link in links:
            href = link.get_attribute("href") or ""
            if not href or re.search(r"submit", href, re.I):
                continue
            if href.startswith("/"):
                try:
                    base = urlparse(page.url)
                    href = f"{base.scheme}://{base.netloc}{href}"
                except Exception:  # noqa: BLE001
                    continue
            if href.startswith("http"):
                try:
                    page.goto(href, wait_until="domcontentloaded", timeout=30_000)
                    return True
                except Exception:  # noqa: BLE001
                    pass
    except Exception:  # noqa: BLE001
        pass

    try:
        candidates = page.query_selector_all("a, button, [role=button]")
    except Exception:  # noqa: BLE001
        return False
    for el in candidates:
        try:
            text = (el.inner_text() or "").strip()
        except Exception:  # noqa: BLE001
            continue
        if not text or len(text) > 90:
            continue
        if _SUBMIT_RE.search(text) and not re.search(
            r"apply\s+(for\s+this\s+job|externally)|company\s+website", text, re.I
        ):
            continue
        # Match "Apply", "Apply now", "Apply externally", "Apply on company website"
        if (
            _APPLY_CTA_RE.match(text)
            or re.search(r"apply\s+for\s+this\s+job", text, re.I)
            or re.search(r"apply\s+externally|company\s+website|employer\s+site", text, re.I)
        ):
            if re.search(r"easy\s*apply", text, re.I):
                continue
            try:
                el.click(timeout=3000)
                return True
            except Exception:  # noqa: BLE001
                continue
    return False
