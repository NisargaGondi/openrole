# OpenRole Sync (Obsidian plugin)

MVP community plugin for OpenRole Obsidian Brain Phase 4.

## Install (manual / dev)

1. Copy this folder into your vault's plugins directory:
   ```bash
   mkdir -p /path/to/vault/.obsidian/plugins/openrole-sync
   cp manifest.json main.js versions.json /path/to/vault/.obsidian/plugins/openrole-sync/
   ```
2. In Obsidian: **Settings → Community plugins → Turn on community plugins → Browse** (or enable manually).
3. Enable **OpenRole Sync**.

Alternatively symlink from repo (create the plugins folder first):
```bash
mkdir -p /path/to/openrole/open-role/.obsidian/plugins
ln -sf "/absolute/path/to/openrole/obsidian-plugin" /path/to/openrole/open-role/.obsidian/plugins/openrole-sync
```
Or from the repo root:
```bash
mkdir -p open-role/.obsidian/plugins
ln -sf "$(pwd)/obsidian-plugin" open-role/.obsidian/plugins/openrole-sync
```

## Features (MVP)

- Status bar badge with last export time from `99-System/sync-manifest.json`
- Command palette: **OpenRole: Import now** (shows CLI to run `python -m openrole.vault.import`)
- Command palette: **OpenRole: Refresh sync status**
- Auto-refresh every 60s

## Requirements

- Vault exported at least once (`python -m openrole.vault export --full`)
- Import still runs via CLI/watcher (plugin does not shell out by default for safety)

## Build (future)

For TypeScript + esbuild, add `package.json` and compile `main.ts` → `main.js`. MVP ships plain `main.js`.
