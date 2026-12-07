"""Vault lint — broken wikilinks, orphans, duplicate folders, score contradictions."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from openrole.vault.paths import vault_root
from openrole.vault.util import read_text_file

_WIKILINK_RE = re.compile(r"\[\[([^\]|#]+)(?:\|[^\]]+)?\]\]")
_SCORE_IN_PROSE_RE = re.compile(r"\b(\d\.\d)/5\b")


@dataclass
class LintReport:
    broken_links: list[str] = field(default_factory=list)
    orphan_pages: list[str] = field(default_factory=list)
    duplicate_job_folders: list[str] = field(default_factory=list)
    score_contradictions: list[str] = field(default_factory=list)
    secrets_found: list[str] = field(default_factory=list)
    error_count: int = 0

    def to_dict(self) -> dict:
        return {
            "broken_links": self.broken_links[:50],
            "orphan_pages": self.orphan_pages[:50],
            "duplicate_job_folders": self.duplicate_job_folders[:20],
            "score_contradictions": self.score_contradictions[:20],
            "secrets_found": self.secrets_found[:20],
            "error_count": self.error_count,
        }


_SECRET_PATTERNS = (
    re.compile(r"sk-[a-zA-Z0-9]{20,}"),
    re.compile(r"AIza[0-9A-Za-z\-_]{20,}"),
    re.compile(r"\b\d{3}[-.]?\d{3}[-.]?\d{4}\b"),
)


def lint_vault(root: Path | None = None) -> LintReport:
    root = root or vault_root()
    report = LintReport()
    if not root.is_dir():
        report.error_count = 1
        return report

    all_md: dict[str, Path] = {}
    for path in root.rglob("*.md"):
        if ".obsidian" in path.parts:
            continue
        rel = str(path.relative_to(root)).replace("\\", "/").removesuffix(".md")
        all_md[rel.lower()] = path
        all_md[rel.replace("\\", "/").lower()] = path

    inbound: set[str] = set()
    for rel, path in list(all_md.items()):
        if not str(path).endswith(".md"):
            continue
        text = read_text_file(path, limit=100_000)
        for match in _WIKILINK_RE.finditer(text):
            target = match.group(1).strip().replace("\\", "/")
            target_key = target.lower()
            if target_key not in all_md and f"{target_key}.md" not in {p.name.lower() for p in all_md.values()}:
                full_rel = str(path.relative_to(root))
                report.broken_links.append(f"{full_rel} → [[{target}]]")
            else:
                inbound.add(target_key)
        fm_scores = re.findall(r"^score:\s*([\d.]+)", text, re.MULTILINE)
        prose_scores = _SCORE_IN_PROSE_RE.findall(text)
        if fm_scores and prose_scores:
            if abs(float(fm_scores[0]) - float(prose_scores[0])) > 0.3:
                report.score_contradictions.append(str(path.relative_to(root)))
        for pat in _SECRET_PATTERNS:
            if pat.search(text):
                report.secrets_found.append(str(path.relative_to(root)))

    for rel, path in all_md.items():
        if path.name in ("Welcome.md", "AGENTS.md"):
            continue
        if rel.lower() not in inbound and "01-MOCs" not in rel and "Templates" not in rel:
            if "Hub.md" not in path.name and path.parent.name not in {"02-Profile", "99-System", "06-Scout"}:
                report.orphan_pages.append(rel)

    jobs_dir = root / "04-Jobs"
    if jobs_dir.is_dir():
        seen_prefix: dict[str, list[str]] = {}
        for folder in jobs_dir.iterdir():
            if not folder.is_dir():
                continue
            prefix = folder.name[:8]
            seen_prefix.setdefault(prefix, []).append(folder.name)
        for prefix, names in seen_prefix.items():
            if len(names) > 1:
                report.duplicate_job_folders.append(f"{prefix}: {', '.join(names)}")

    report.error_count = (
        len(report.broken_links)
        + len(report.duplicate_job_folders)
        + len(report.secrets_found)
    )
    return report


def main() -> None:
    import argparse

    parser = argparse.ArgumentParser(description="Lint Obsidian vault for OpenRole")
    parser.add_argument("--json", action="store_true", help="JSON output")
    args = parser.parse_args()
    report = lint_vault()
    if args.json:
        print(json.dumps(report.to_dict(), indent=2))
    else:
        print(json.dumps(report.to_dict(), indent=2))
    if report.error_count:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
