"""Load scout role content set from config/scout_roles.yml."""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

from openrole.config import get_settings

_REPO_ROOT = Path(__file__).resolve().parents[3]
_DEFAULT_PATH = _REPO_ROOT / "config" / "scout_roles.yml"


@dataclass(frozen=True)
class ScoutRolesConfig:
    search_terms: tuple[str, ...] = ()
    title_positive: tuple[str, ...] = ()
    title_negative: tuple[str, ...] = ()
    source_path: str | None = None

    def focus_summary(self) -> str:
        if not self.search_terms:
            return "No scout roles configured — edit config/scout_roles.yml"
        preview = ", ".join(self.search_terms[:4])
        more = f" (+{len(self.search_terms) - 4} more)" if len(self.search_terms) > 4 else ""
        return f"Role set: {preview}{more}"


def scout_roles_path() -> Path:
    settings = get_settings()
    raw = getattr(settings, "scout_roles_path", None)
    if raw:
        path = Path(str(raw)).expanduser()
        if not path.is_absolute():
            path = (_REPO_ROOT / path).resolve()
        return path
    return _DEFAULT_PATH


def load_scout_roles(*, force_reload: bool = False) -> ScoutRolesConfig:
    if force_reload:
        _load_scout_roles_cached.cache_clear()
    return _load_scout_roles_cached(str(scout_roles_path()))


@lru_cache(maxsize=4)
def _load_scout_roles_cached(path_str: str) -> ScoutRolesConfig:
    path = Path(path_str)
    if not path.is_file():
        return ScoutRolesConfig(source_path=str(path))
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except Exception:
        return ScoutRolesConfig(source_path=str(path))
    if not isinstance(data, dict):
        return ScoutRolesConfig(source_path=str(path))
    return ScoutRolesConfig(
        search_terms=_string_tuple(data.get("search_terms")),
        title_positive=_string_tuple(data.get("title_positive")),
        title_negative=_string_tuple(data.get("title_negative")),
        source_path=str(path),
    )


def _string_tuple(value: Any) -> tuple[str, ...]:
    if not isinstance(value, list):
        return ()
    out: list[str] = []
    for item in value:
        text = str(item or "").strip()
        if text and text not in out:
            out.append(text)
    return tuple(out)


def _term_in_title(title_l: str, term: str) -> bool:
    """Match a gate phrase on word boundaries so 'intern' does not hit 'internal'."""
    needle = term.strip().lower()
    if not needle:
        return False
    return re.search(rf"(?<![a-z0-9]){re.escape(needle)}(?![a-z0-9])", title_l) is not None


def title_matches_role_set(
    title: str,
    roles: ScoutRolesConfig | None = None,
) -> tuple[bool, str | None]:
    """Return (ok, reject_kind) where reject_kind is 'negative' | 'positive' | None."""
    roles = roles or load_scout_roles()
    title_l = (title or "").lower()
    if not title_l.strip():
        return False, "positive"
    for neg in roles.title_negative:
        if _term_in_title(title_l, neg):
            return False, "negative"
    if not roles.title_positive:
        return True, None
    for pos in roles.title_positive:
        if _term_in_title(title_l, pos):
            return True, None
    return False, "positive"


def matched_role_keywords(title: str, roles: ScoutRolesConfig | None = None) -> list[str]:
    roles = roles or load_scout_roles()
    title_l = (title or "").lower()
    return [pos for pos in roles.title_positive if _term_in_title(title_l, pos)]
