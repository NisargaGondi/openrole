"""Content-hash manifest for idempotent vault exports."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from openrole.vault.paths import manifest_path
from openrole.vault.util import content_hash, utc_now_iso


class SyncManifest:
    def __init__(self, root: Path | None = None) -> None:
        self.path = manifest_path(root)
        self.data: dict[str, Any] = self._load()

    def _load(self) -> dict[str, Any]:
        if not self.path.is_file():
            return {"version": 1, "updated_at": None, "files": {}}
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {"version": 1, "updated_at": None, "files": {}}
        if not isinstance(data, dict):
            return {"version": 1, "updated_at": None, "files": {}}
        data.setdefault("files", {})
        return data

    def get_hash(self, rel_path: str) -> str | None:
        entry = self.data.get("files", {}).get(rel_path)
        if isinstance(entry, dict):
            h = entry.get("hash")
            return str(h) if h else None
        return None

    def needs_write(self, rel_path: str, content: str) -> bool:
        new_hash = content_hash(content)
        return self.get_hash(rel_path) != new_hash

    def record(self, rel_path: str, content: str) -> None:
        files = self.data.setdefault("files", {})
        files[rel_path] = {
            "hash": content_hash(content),
            "updated_at": utc_now_iso(),
            "bytes": len(content.encode("utf-8")),
        }
        self.data["updated_at"] = utc_now_iso()

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self.data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
