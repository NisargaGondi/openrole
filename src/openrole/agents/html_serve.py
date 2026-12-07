"""Prepare tailored CV HTML for in-app iframe preview (onpage-ml fonts/CSS)."""

from __future__ import annotations

import re

from openrole.agents.document_factory import onpage_ml_template_path
from openrole.agents.document_paths import _is_onpage_ml_html

_STYLE_BLOCK_RE = re.compile(r"<style\b[^>]*>([\s\S]*?)</style>", re.I)
_HEAD_RE = re.compile(r"(<head\b[^>]*>)", re.I)

# Screen-only boost so 9.5px onpage-ml body stays readable inside the compare iframe.
_IFRAME_PREVIEW_STYLE = """
<style id="openrole-iframe-preview">
@media screen {
  html { background: #ffffff; }
  body {
    margin: 0;
    padding: 16px;
    background: #ffffff;
  }
  .page {
    max-width: 8.5in;
    margin: 0 auto;
    box-shadow: 0 0 0 1px rgba(15, 23, 42, 0.08);
    padding: 0.35in 0.45in;
    background: #ffffff;
  }
}
</style>
"""


def _extract_template_style_block() -> str:
    path = onpage_ml_template_path()
    if path is None or not path.is_file():
        return ""
    raw = path.read_text(encoding="utf-8", errors="replace")
    match = _STYLE_BLOCK_RE.search(raw)
    if not match:
        return ""
    return match.group(0)


def _inject_after_head_open(html: str, fragment: str) -> str:
    if not fragment.strip():
        return html
    if fragment.strip() in html:
        return html
    match = _HEAD_RE.search(html)
    if not match:
        return fragment + html
    insert_at = match.end()
    return html[:insert_at] + fragment + html[insert_at:]


def _inject_before_body_close(html: str, fragment: str) -> str:
    if not fragment.strip() or fragment.strip() in html:
        return html
    lower = html.lower()
    idx = lower.rfind("</body>")
    if idx == -1:
        return html + fragment
    return html[:idx] + fragment + html[idx:]


def prepare_html_for_iframe(html: str) -> str:
    """Return HTML safe for iframe preview with onpage-ml typography."""
    raw = (html or "").strip()
    if not raw:
        return raw

    out = raw
    if "viewport" not in out.lower():
        out = _inject_after_head_open(
            out,
            '<meta name="viewport" content="width=device-width, initial-scale=1.0">',
        )

    has_style = bool(_STYLE_BLOCK_RE.search(out))
    if _is_onpage_ml_html(out) and not has_style:
        template_style = _extract_template_style_block()
        if template_style:
            out = _inject_after_head_open(out, template_style)

    out = _inject_before_body_close(out, _IFRAME_PREVIEW_STYLE)
    return out
