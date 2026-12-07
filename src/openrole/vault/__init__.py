"""Obsidian vault export and LLM context injection for OpenRole."""

import importlib

from openrole.vault.context import (
    inject_vault_context,
    load_user_notes_for_job,
    load_vault_context_for_job,
    load_vault_context_for_query,
    load_vault_context_global,
)
from openrole.vault.search import search_vault
from openrole.vault.sync import trigger_vault_export

_vault_import = importlib.import_module("openrole.vault.import")
import_from_vault = _vault_import.import_from_vault

__all__ = [
    "VaultExporter",
    "export_evidence_snapshot",
    "export_vault",
    "import_from_vault",
    "inject_vault_context",
    "load_user_notes_for_job",
    "load_vault_context_for_job",
    "load_vault_context_for_query",
    "load_vault_context_global",
    "search_vault",
    "trigger_vault_export",
    "trigger_vault_import",
]


def __getattr__(name: str):
    if name == "VaultExporter":
        from openrole.vault.export import VaultExporter

        return VaultExporter
    if name == "export_vault":
        from openrole.vault.export import export_vault

        return export_vault
    if name == "export_evidence_snapshot":
        from openrole.vault.export import export_evidence_snapshot

        return export_evidence_snapshot
    if name == "trigger_vault_import":
        from openrole.vault.watcher import trigger_vault_import

        return trigger_vault_import
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
