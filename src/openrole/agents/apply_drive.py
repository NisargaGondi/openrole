"""Agentic drive loop — career-ops drive.ts parity using OpenRole LLM (not Claude CLI).

Observe (ref-tagged snapshot) → LLM picks ONE action → we execute on OUR page.
NEVER-SUBMIT is by construction (action vocab + SUBMIT_RX refuse).
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from typing import Any

from openrole.agents.apply_diagnose import drop_new_tabs, try_apply_trigger

# Element facts the submit guard needs (visible text alone missed icon-only and
# aria-label-only submit buttons, and type=submit buttons labelled "Apply").
_CONTROL_PROPS_JS = """(el) => {
  const form = el.form || el.closest('form');
  const tag = (el.tagName || '').toLowerCase();
  const type = (el.getAttribute('type') || '').toLowerCase();
  let filled = 0;
  if (form) {
    for (const f of form.querySelectorAll('input, textarea, select')) {
      const t = (f.getAttribute('type') || '').toLowerCase();
      if (['hidden', 'submit', 'button', 'image', 'reset'].includes(t)) continue;
      if ((t === 'checkbox' || t === 'radio') ? f.checked : (f.value || '').trim()) filled++;
    }
  }
  return {
    tag, type,
    aria: el.getAttribute('aria-label') || '',
    title: el.getAttribute('title') || '',
    in_form: !!form,
    form_filled: filled,
  };
}"""


def is_submit_control(text: str, props: dict) -> bool:
    """True if clicking this element could submit an application.

    Blocks: submit-like text in the label, aria-label or title; and any real
    submit control (input type=submit/image, button type=submit, or a button
    with no type inside a form) when its form already holds entered data.
    """
    label = " ".join(str(v or "") for v in (text, props.get("aria"), props.get("title")))
    if _SUBMIT_RX.search(label):
        return True
    tag = str(props.get("tag") or "")
    typ = str(props.get("type") or "")
    is_submit_type = (tag == "input" and typ in ("submit", "image")) or (
        tag == "button" and (typ == "submit" or (typ == "" and props.get("in_form")))
    )
    return bool(is_submit_type and int(props.get("form_filled") or 0) > 0)


_SUBMIT_RX = re.compile(
    r"\b(submit|send application|finish( application)?|complete application|"
    r"apply (and|&) submit|enviar|finalizar)\b",
    re.I,
)

_SNAPSHOT_JS = """
() => {
  const clean = (s) => (s || '').replace(/\\s+/g, ' ').trim().slice(0, 80);
  const vis = (el) => {
    const r = el.getBoundingClientRect();
    return el.offsetParent !== null && r.width > 2 && r.height > 2;
  };
  const sel = 'a, button, input, textarea, select, [role="button"], [role="link"], [role="combobox"], [role="checkbox"], [role="radio"], [contenteditable="true"]';
  const els = Array.from(document.querySelectorAll(sel)).filter(vis);
  const lines = [];
  let n = 0;
  for (const el of els.slice(0, 70)) {
    const tag = el.tagName.toLowerCase();
    const itype = (el.type || '').toLowerCase();
    if (tag === 'input' && ['hidden', 'submit', 'button', 'image', 'reset'].includes(itype)) {
      /* surface context only */
    }
    const ref = 'e' + n;
    el.setAttribute('data-co-ref', ref);
    const role = el.getAttribute('role') || (tag === 'a' ? 'link' : tag);
    const label = clean(el.getAttribute('aria-label') || el.placeholder || el.textContent || el.value || el.name);
    const kind = tag === 'input' ? (itype || 'text') : tag === 'a' ? 'link' : tag === 'select' ? 'select' : tag === 'textarea' ? 'textarea' : role;
    lines.push('[' + ref + '] ' + kind + ' "' + label + '"');
    n++;
  }
  return { text: lines.join('\\n'), n };
}
"""


def snapshot_interactive(page: Any) -> dict[str, Any]:
    try:
        data = page.evaluate(_SNAPSHOT_JS)
        if isinstance(data, dict):
            return {"text": data.get("text") or "", "n": int(data.get("n") or 0)}
    except Exception:  # noqa: BLE001
        pass
    return {"text": "", "n": 0}


def parse_action(raw: str) -> dict[str, Any] | None:
    if not raw:
        return None
    m = re.search(r"\{[\s\S]*?\}", raw)
    if not m:
        return None
    try:
        obj = json.loads(m.group(0))
        return obj if isinstance(obj, dict) else None
    except json.JSONDecodeError:
        return None


def _planner_llm(prompt: str, *, job_id: str | None = None) -> str:
    from langchain_core.messages import HumanMessage
    from openrole.llm.provider import get_chat_model
    from openrole.vault.context import inject_vault_context

    model = get_chat_model(fast=True, temperature=0.1)
    messages = inject_vault_context(
        [HumanMessage(content=prompt)],
        job_id=job_id,
        query="application form navigation apply",
        agent="ingestion",
    )
    msg = model.invoke(messages)
    content = getattr(msg, "content", None)
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for block in content:
            if isinstance(block, dict) and block.get("type") == "text":
                parts.append(str(block.get("text") or ""))
            else:
                parts.append(str(block))
        return "\n".join(parts)
    return str(content or "")


def drive_to_application_form(
    page: Any,
    *,
    is_form_ready: Callable[[], bool],
    budget: int = 7,
    on_step: Callable[[dict[str, Any]], None] | None = None,
    use_llm: bool = True,
    job_id: str | None = None,
) -> dict[str, Any]:
    """Drive until fillable application form is visible (hybrid reach goal)."""
    steps: list[dict[str, Any]] = []
    emit = on_step or (lambda _s: None)
    llm_enabled = use_llm
    planner_failures = 0

    if is_form_ready():
        return {"reached": True, "turns": 0, "reason": "already-ready", "steps": steps}

    # Deterministic first poke before spending LLM turns
    drop_new_tabs(page)
    if try_apply_trigger(page):
        page.wait_for_timeout(800)
        drop_new_tabs(page)
        if is_form_ready():
            return {"reached": True, "turns": 0, "reason": "heuristic-apply", "steps": steps}
        try:
            page.wait_for_timeout(900)
        except Exception:  # noqa: BLE001
            pass
        if is_form_ready():
            step = {"turn": 0, "action": "apply-trigger", "detail": "deterministic Apply CTA"}
            steps.append(step)
            emit(step)
            return {"reached": True, "turns": 0, "reason": "apply-trigger", "steps": steps}

    stop_verb = (
        '{"action":"reached_form"}            STOP — the fillable application form is now visible'
    )
    goal_text = (
        "Your goal: navigate to the actual fillable JOB APPLICATION form "
        "(click Apply, pass interstitial/pre-screen, reach Name/Email/Resume fields). "
        "Do NOT fill anything yet. Reply {\"action\":\"reached_form\"} once those fields are visible."
    )

    for turn in range(1, budget + 1):
        if is_form_ready():
            return {"reached": True, "turns": turn - 1, "reason": "form-reached", "steps": steps}

        drop_new_tabs(page)
        snap = snapshot_interactive(page)
        try:
            title = page.title()
        except Exception:  # noqa: BLE001
            title = ""
        url = getattr(page, "url", "") or ""

        act: dict[str, Any] | None = None
        if llm_enabled:
            prompt = (
                f"You are an agent driving a real web browser for a job seeker "
                f"(we execute your actions; the human submits at the end). {goal_text}\n"
                "You NEVER submit a form — there is no submit action; the human does that.\n"
                "Reply with EXACTLY ONE action as a JSON object, nothing else:\n"
                '  {"action":"click","ref":"e3"}            click an element\n'
                '  {"action":"type","ref":"e4","text":"…"}  type into a field\n'
                '  {"action":"select","ref":"e9","value":"…"} pick an option\n'
                '  {"action":"scroll"}                        scroll down to reveal more\n'
                f"  {stop_verb}\n"
                '  {"action":"stuck","reason":"…"}            you can\'t proceed (login/captcha/dead-end)\n\n'
                f'Page: "{title}" ({url})\nElements:\n{snap["text"]}'
            )
            try:
                out = _planner_llm(prompt, job_id=job_id)
                act = parse_action(out)
                if act is None:
                    step = {"turn": turn, "action": "parse-error", "detail": (out or "")[:120]}
                    steps.append(step)
                    emit(step)
                    # fall through to heuristic
            except Exception as exc:  # noqa: BLE001
                detail = str(exc)[:120]
                step = {"turn": turn, "action": "planner-error", "detail": detail}
                steps.append(step)
                emit(step)
                planner_failures += 1
                low = detail.lower()
                # Don't burn the full budget on a missing/undeployed model.
                if planner_failures >= 1 and (
                    "model not found" in low
                    or "not deployed" in low
                    or "404" in low
                    or "inaccessible" in low
                ):
                    llm_enabled = False
                    step2 = {
                        "turn": turn,
                        "action": "planner-disabled",
                        "detail": "LLM planner unavailable — using heuristics only",
                    }
                    steps.append(step2)
                    emit(step2)

        if act is None:
            # Heuristic fallback when LLM unavailable / unparseable
            if try_apply_trigger(page):
                act = {"action": "click", "ref": None, "detail": "heuristic-apply"}
            else:
                act = {"action": "scroll"}

        if act.get("action") == "reached_form":
            return {"reached": True, "turns": turn, "reason": "agent-reached", "steps": steps}
        if act.get("action") == "stuck":
            step = {"turn": turn, "action": "stuck", "detail": act.get("reason") or ""}
            steps.append(step)
            emit(step)
            return {"reached": False, "turns": turn, "reason": act.get("reason") or "stuck", "steps": steps}

        detail = ""
        note = ""
        try:
            ref = act.get("ref")
            loc = page.locator(f'[data-co-ref="{ref}"]').first if ref else None
            action = str(act.get("action") or "")
            if action == "click" and loc is not None:
                txt = ""
                try:
                    txt = loc.inner_text(timeout=1500) or loc.get_attribute("value") or ""
                except Exception:  # noqa: BLE001
                    txt = ""
                try:
                    props = loc.evaluate(_CONTROL_PROPS_JS) or {}
                except Exception:  # noqa: BLE001
                    props = {}
                if is_submit_control(txt, props):
                    note = "refused submit (human submits)"
                    detail = f'blocked submit "{(txt or props.get("aria") or props.get("title") or "")[:40]}"'
                else:
                    detail = f'click "{txt[:40]}"'
                    try:
                        loc.scroll_into_view_if_needed(timeout=2000)
                    except Exception:  # noqa: BLE001
                        pass
                    loc.click(timeout=6000)
            elif action == "click" and act.get("detail") == "heuristic-apply":
                detail = "heuristic Apply CTA"
            elif action == "type" and loc is not None:
                detail = f"type into {ref}"
                text = str(act.get("text") or "")
                try:
                    loc.fill(text)
                except Exception:  # noqa: BLE001
                    loc.click()
                    page.keyboard.type(text)
            elif action == "select" and loc is not None:
                detail = f'select "{act.get("value")}"'
                val = str(act.get("value") or "")
                try:
                    loc.select_option(label=val)
                except Exception:  # noqa: BLE001
                    loc.select_option(val)
            elif action == "scroll":
                detail = "scroll"
                page.evaluate("() => window.scrollBy(0, 700)")
            else:
                detail = f"unknown/skip {action}"
        except Exception as exc:  # noqa: BLE001
            detail = f"{act.get('action')} failed: {str(exc)[:50]}"

        try:
            page.wait_for_timeout(700)
        except Exception:  # noqa: BLE001
            pass

        step = {"turn": turn, "action": str(act.get("action")), "detail": detail, "note": note or None}
        steps.append(step)
        emit(step)

    ready = False
    try:
        ready = bool(is_form_ready())
    except Exception:  # noqa: BLE001
        ready = False
    return {"reached": ready, "turns": budget, "reason": "budget-exhausted", "steps": steps}
