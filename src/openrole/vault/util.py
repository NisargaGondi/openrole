"""Shared helpers for vault export and context loading."""

from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def content_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def truncate(text: str, limit: int) -> str:
    text = (text or "").strip()
    if len(text) <= limit:
        return text
    return text[: max(0, limit - 3)].rstrip() + "..."


def yaml_frontmatter(data: dict[str, Any], body: str) -> str:
    lines = ["---"]
    for key, value in data.items():
        if value is None:
            continue
        if isinstance(value, bool):
            lines.append(f"{key}: {'true' if value else 'false'}")
        elif isinstance(value, (int, float)):
            lines.append(f"{key}: {value}")
        elif isinstance(value, list):
            if not value:
                lines.append(f"{key}: []")
            else:
                lines.append(f"{key}:")
                for item in value:
                    safe = str(item).replace('"', '\\"')
                    lines.append(f'  - "{safe}"')
        else:
            safe = str(value).replace('"', '\\"')
            lines.append(f'{key}: "{safe}"')
    lines.append("---")
    lines.append("")
    lines.append(body.strip())
    lines.append("")
    return "\n".join(lines)


def strip_html(html: str) -> str:
    text = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", html or "", flags=re.I | re.S)
    text = re.sub(r"<[^>]+>", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return re.sub(r"[ \t]+", " ", text).strip()


def read_text_file(path: Path, *, limit: int = 50_000) -> str:
    if not path.is_file():
        return ""
    try:
        return truncate(path.read_text(encoding="utf-8", errors="replace"), limit)
    except OSError:
        return ""


def read_json_file(path: Path) -> Any:
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def wikilink(target: str, label: str | None = None) -> str:
    label = label or target
    safe_target = target.replace("]", "\\]")
    return f"[[{safe_target}|{label}]]"


def obsidian_link(path: Path, vault_root: Path, label: str | None = None) -> str:
    rel = path.relative_to(vault_root).with_suffix("")
    target = str(rel).replace("\\", "/")
    return wikilink(target, label or path.stem)


def safe_dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def bullet_list(items: list[str], *, limit: int = 30) -> str:
    if not items:
        return "_None._"
    lines = [f"- {item}" for item in items[:limit]]
    if len(items) > limit:
        lines.append(f"- _…and {len(items) - limit} more_")
    return "\n".join(lines)


def md_section(title: str, body: str) -> str:
    body = (body or "").strip()
    if not body:
        return f"## {title}\n\n_None._\n"
    return f"## {title}\n\n{body}\n"


USER_NOTES_START = "<!-- user-notes-start -->"
USER_NOTES_END = "<!-- user-notes-end -->"
OPENROLE_EDITABLE_START = "<!-- openrole:editable -->"
OPENROLE_EDITABLE_END = "<!-- /openrole:editable -->"


def extract_user_notes(text: str) -> str:
    """Return content between user-notes markers, or empty string."""
    if not text:
        return ""
    start = text.find(USER_NOTES_START)
    end = text.find(USER_NOTES_END)
    if start == -1 or end == -1 or end <= start:
        return ""
    inner = text[start + len(USER_NOTES_START) : end]
    return inner.strip("\n")


def wrap_user_notes_section(notes: str = "") -> str:
    body = (notes or "").strip()
    if not body:
        body = "_Add your thoughts here — preserved across re-exports._"
    return f"\n## My Notes\n\n{USER_NOTES_START}\n{body}\n{USER_NOTES_END}\n"


def merge_user_notes(existing_path: Path, new_body: str) -> str:
    """Preserve user notes from an existing hub note when re-exporting."""
    if existing_path.is_file():
        preserved = extract_user_notes(existing_path.read_text(encoding="utf-8", errors="replace"))
        if preserved and preserved != "_Add your thoughts here — preserved across re-exports._":
            if USER_NOTES_START in new_body:
                before = new_body.split(USER_NOTES_START)[0].rstrip()
                return before + wrap_user_notes_section(preserved)
    if USER_NOTES_START not in new_body:
        return new_body.rstrip() + wrap_user_notes_section()
    return new_body


def extract_editable_sections(text: str) -> list[str]:
    """Pull markdown between openrole:editable markers."""
    if not text:
        return []
    parts: list[str] = []
    cursor = 0
    while True:
        start = text.find(OPENROLE_EDITABLE_START, cursor)
        if start == -1:
            break
        end = text.find(OPENROLE_EDITABLE_END, start + len(OPENROLE_EDITABLE_START))
        if end == -1:
            break
        parts.append(text[start + len(OPENROLE_EDITABLE_START) : end].strip())
        cursor = end + len(OPENROLE_EDITABLE_END)
    return parts


def extract_editable_by_heading(text: str, heading: str) -> str:
    """Return editable content under a ## heading, or empty string."""
    if not text or not heading:
        return ""
    pattern = re.compile(
        rf"^##\s+{re.escape(heading)}\s*$",
        re.MULTILINE | re.IGNORECASE,
    )
    match = pattern.search(text)
    if not match:
        return ""
    rest = text[match.end() :]
    next_heading = re.search(r"^##\s+", rest, re.MULTILINE)
    section = rest[: next_heading.start()] if next_heading else rest
    editable = extract_editable_sections(section)
    return editable[0].strip() if editable else ""


def wrap_editable_block(body: str = "") -> str:
    content = (body or "").strip()
    if not content:
        content = "_Edit here — preserved across re-exports._"
    return f"{OPENROLE_EDITABLE_START}\n{content}\n{OPENROLE_EDITABLE_END}\n"


def merge_editable_section(existing_path: Path, new_body: str, heading: str) -> str:
    """Preserve editable content under a heading when re-exporting."""
    if not existing_path.is_file():
        return new_body
    existing = existing_path.read_text(encoding="utf-8", errors="replace")
    preserved = extract_editable_by_heading(existing, heading)
    placeholder = "_Edit here — preserved across re-exports._"
    if not preserved or preserved == placeholder:
        return new_body
    pattern = re.compile(
        rf"(##\s+{re.escape(heading)}\s*\n\n){re.escape(OPENROLE_EDITABLE_START)}[\s\S]*?{re.escape(OPENROLE_EDITABLE_END)}",
        re.IGNORECASE,
    )
    replacement = rf"\1{wrap_editable_block(preserved).rstrip()}"
    merged, count = pattern.subn(replacement, new_body, count=1)
    return merged if count else new_body


def extract_document_texts(doc_dir: Path) -> list[dict[str, str]]:
    """Collect text extracts from job document folder (json/html, skip large binaries)."""
    if not doc_dir.is_dir():
        return []
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    for path in sorted(doc_dir.iterdir()):
        if path.name.startswith("."):
            continue
        suffix = path.suffix.lower()
        if suffix == ".json":
            data = read_json_file(path)
            if isinstance(data, dict):
                preview = json.dumps(data, ensure_ascii=False, indent=2)
                out.append({"name": path.name, "kind": "json", "text": truncate(preview, 8000)})
                seen.add(path.stem)
        elif suffix in {".html", ".htm"}:
            if path.stem in seen:
                continue
            text = truncate(strip_html(read_text_file(path, limit=100_000)), 6000)
            out.append({"name": path.name, "kind": "html", "text": text})
        elif suffix in {".md", ".txt"}:
            out.append({"name": path.name, "kind": suffix.lstrip("."), "text": read_text_file(path, limit=8000)})
    return out
