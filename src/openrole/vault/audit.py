"""Append-only import audit log for vault read-back."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from openrole.vault.paths import import_log_path


def append_import_audit(
    *,
    file_rel: str,
    fields: list[str],
    root: Path | None = None,
    extra: dict[str, Any] | None = None,
) -> None:
    """Append one line to 99-System/import-log.jsonl."""
    path = import_log_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    entry = {
        "timestamp": datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        "file": file_rel.replace("\\", "/"),
        "fields": fields,
    }
    if extra:
        entry.update(extra)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
