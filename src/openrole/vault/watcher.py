"""Filesystem watcher — debounced Obsidian → OpenRole import."""

from __future__ import annotations

import importlib
import logging
import threading
import time
from pathlib import Path

from openrole.config import get_settings
from openrole.vault.paths import vault_root

_vault_import = importlib.import_module("openrole.vault.import")
import_from_vault = _vault_import.import_from_vault

logger = logging.getLogger(__name__)

_WATCH_DIRS = ("02-Profile", "04-Jobs", "05-Pipeline", "07-Resumes", "09-People")
_DEBOUNCE_SECONDS = 5.0
_POLL_INTERVAL = 1.0

_lock = threading.Lock()
_pending: bool = False
_timer: threading.Timer | None = None
_mtimes: dict[str, float] = {}


def vault_watch_enabled() -> bool:
    settings = get_settings()
    return bool(getattr(settings, "obsidian_vault_watch", False))


def _snapshot_mtimes(root: Path) -> dict[str, float]:
    out: dict[str, float] = {}
    for name in _WATCH_DIRS:
        base = root / name
        if not base.is_dir():
            continue
        for path in base.rglob("*.md"):
            try:
                out[str(path)] = path.stat().st_mtime
            except OSError:
                continue
    return out


def detect_vault_changes(root: Path | None = None) -> bool:
    """Return True if watched vault markdown files changed since last snapshot."""
    global _mtimes
    root = root or vault_root()
    current = _snapshot_mtimes(root)
    if not _mtimes:
        _mtimes = current
        return False
    changed = current != _mtimes
    _mtimes = current
    return changed


def trigger_vault_import(*, debounce: bool = True, dry_run: bool = False) -> None:
    """Schedule safe import from vault (non-blocking)."""
    if not vault_watch_enabled() and debounce:
        return

    global _pending, _timer

    with _lock:
        _pending = True
        if debounce:
            if _timer is not None:
                _timer.cancel()
            _timer = threading.Timer(_DEBOUNCE_SECONDS, lambda: _flush_import(dry_run=dry_run))
            _timer.daemon = True
            _timer.start()
            return
        if _timer is not None:
            _timer.cancel()
            _timer = None

    _flush_import(dry_run=dry_run)


def _flush_import(*, dry_run: bool = False) -> None:
    global _pending, _timer
    with _lock:
        if not _pending:
            return
        _pending = False
        _timer = None

    def _run() -> None:
        try:
            result = import_from_vault(dry_run=dry_run)
            if result.changes:
                logger.info(
                    "vault import: profile=%s drafts=%s debriefs=%s",
                    result.profile_written,
                    result.application_drafts_merged,
                    result.interview_debriefs_merged,
                )
        except Exception as exc:  # noqa: BLE001
            logger.warning("vault import failed: %s", exc)

    threading.Thread(target=_run, daemon=True).start()


class VaultWatcher:
    """Poll-based watcher for vault markdown changes (watchdog optional)."""

    def __init__(self, root: Path | None = None, *, poll_interval: float = _POLL_INTERVAL) -> None:
        self.root = root or vault_root()
        self.poll_interval = poll_interval
        self._running = False
        self._thread: threading.Thread | None = None
        self._observer = None

    def start(self, *, block: bool = False) -> None:
        _snapshot_mtimes(self.root)
        self._running = True
        if self._try_watchdog():
            if block and self._observer:
                try:
                    while self._running:
                        time.sleep(1.0)
                except KeyboardInterrupt:
                    self.stop()
            return
        self._thread = threading.Thread(target=self._loop, daemon=not block)
        self._thread.start()
        if block:
            self._thread.join()

    def _try_watchdog(self) -> bool:
        try:
            from watchdog.events import FileSystemEventHandler
            from watchdog.observers import Observer
        except ImportError:
            return False

        root = self.root
        handler_cls = type(
            "Handler",
            (FileSystemEventHandler,),
            {
                "on_modified": lambda self, event: trigger_vault_import(debounce=True) if not event.is_directory else None,
                "on_created": lambda self, event: trigger_vault_import(debounce=True) if not event.is_directory else None,
            },
        )
        observer = Observer()
        for name in _WATCH_DIRS:
            base = root / name
            if base.is_dir():
                observer.schedule(handler_cls(), str(base), recursive=True)
        observer.daemon = True
        observer.start()
        self._observer = observer
        logger.info("Using watchdog filesystem events for vault import")
        return True

    def stop(self) -> None:
        self._running = False
        if self._observer:
            self._observer.stop()
            self._observer.join(timeout=2.0)

    def _loop(self) -> None:
        while self._running:
            if detect_vault_changes(self.root):
                trigger_vault_import(debounce=True)
            time.sleep(self.poll_interval)


def run_watcher(*, block: bool = True) -> None:
    """CLI entry — poll vault and debounce-import on changes."""
    if not vault_watch_enabled():
        logger.warning("OBSIDIAN_VAULT_WATCH=false — enable in .env to run watcher")
    watcher = VaultWatcher()
    logger.info("Watching vault at %s (debounce %.0fs)", watcher.root, _DEBOUNCE_SECONDS)
    watcher.start(block=block)
