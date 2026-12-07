# OpenRole Obsidian Brain — Master Roadmap

**Phase 4 mega-batch: SHIPPED** (2026-08-22). Items 1–77 implemented unless noted in [Deferred](#deferred).

One document. One implementation wave. Everything below is **shipped in Phase 4** unless marked **deferred**.

**Shipped baseline (Phases 1–3 + 4):** full job export (incl. archived), LLM injection across core agents + `apply_drive` + `email_guesser`, `07-Resumes` + `08-Evidence` + rewrite history, `09-People/` contacts/outreach, bidirectional hub notes / STAR / follow-ups / contacts, hybrid vector search (default ON), graph-aware retrieval, MOCs, plugin MVP, lint CLI, Health.md, career-ops mirror, import audit log.

---

## Section A: Vision

OpenRole Obsidian Brain is a **compiled knowledge wiki** sitting between SQLite (source of truth) and every LLM call — not a dumb RAG dump of raw chunks. Jobs, companies, resumes, evidence, people, outreach, and your own annotations become interlinked markdown that agents read *before* reasoning, following the Karpathy LLM-wiki pattern: synthesize once, query many times, maintain through agent loops rather than re-deriving context on every prompt.

The north star is a **self-evolving personal job-search CRM**: legendary context for resume rewrites and evaluations, browsable profile/job/people graph in Obsidian, learning loops that connect scout → apply → interview → outcome without fabricating claims. SQLite stays authoritative for scores, status, and structured pipeline state; the vault owns narrative, cross-links, user edits, and retrieval — with strict whitelists on anything flowing back.

---

## Section B: Complete feature backlog

Flat numbered list (~55 items). Each line is one implementable unit.

### Context & retrieval

1. ✅ Graph-aware retrieval — boost vault search scores for wikilink neighbors of the active job hub.
2. ✅ Master index note (`99-System/Master Index.md`) — one-line summary per vault page.
3. ✅ Add `Application Draft.md` and job follow-ups to `_PRIORITY_FILES` in `load_vault_context_for_job`.
4. ✅ Per-agent context budgets — separate char caps for evaluate / outreach / resume rewrite / ingestion.
5. ✅ Cross-job similarity retrieval — shared company tokens in hub paths.
6. ✅ Chunk-level retrieval for long `Documents.md` and evaluation reports.
7. ✅ Query expansion at injection time — auto-append company, title, department, JD keywords.
8. ✅ Freshness weighting — prefer notes with newer `synced_at`.
9. ✅ Include contact research briefs in job-scoped search when `job_id` matches.
10. ✅ Vault lint CLI — broken wikilinks, orphan pages, duplicate job folders, score contradictions, secret scan.

### Export coverage (missing data types)

11. ✅ New folder `09-People/` — one note per `Contact` row.
12. ✅ Export `research_brief` JSON on each contact note.
13. ✅ Export `Outreach` drafts under `05-Pipeline/{job-id}/Outreach/`.
14. ✅ Export `raw_payload.followups` as `Follow-ups.md`.
15. ✅ Export scout raw hits per run (`06-Scout/runs/{run_id}.md`).
16. ✅ Export career-ops dual-scout merge provenance when present in run log.
17. ✅ Export liveness + ATS vendor/confidence on job hub.
18. ✅ Export Path A / cursor rewrite metadata via rewrite history + Apply Resume notes.
19. ✅ Append-only resume rewrite history under `07-Resumes/{label}/history/`.
20. ✅ Export `usage_events` rollup to `99-System/Usage Summary.md`.
21. ✅ Export agent-inbox brief paths as links from job hub.
22. ✅ Mirror career-ops `reports/{###}-*.md` when `CAREER_OPS_ROOT` configured.
23. ⚠️ Export Notion `page_id` — wired when `raw_payload.notion_page_id` present (no Notion sync writer yet).
24. ✅ Export people-discovery raw candidate lists when present in scout log.
25. ✅ Trigger `trigger_vault_export` on contact/outreach/research/follow-up saves.

### Read-back & bidirectional sync

26. Contact notes import — editable `<!-- openrole:editable -->` blocks on `09-People/*.md` → `Contact.metadata_json.user_notes`.
27. STAR Bank import — user-edited stories in `02-Profile/STAR Bank.md` → `data/star_bank.json` (whitelisted fields, no auto-fabrication).
28. Follow-up draft edits import — user changes in `Follow-ups.md` editable sections → `raw_payload.followups`.
29. Pipeline Run notes import — editable run log on `Pipeline Runs.md` → append to latest `pipeline_runs[]` entry.
30. Optional Hub `My Notes` → SQLite `raw_payload.user_notes` (today: injection-only **gap**).
31. Outreach body user edits import — never import `sent` status automatically; draft text only.
32. Import audit log — append-only `99-System/import-log.jsonl` with timestamp, file, fields merged.
33. career-ops interview-prep full note sync beyond debrief section (opt-in, same guard patterns).
34. Conflict marker when vault `synced_at` < local edit mtime and export would overwrite user text.

### LLM integration

35. Wire `inject_vault_context` into `apply_drive.py` (**gap:** LLM form agent, no vault).
36. Wire `inject_vault_context` into `email_guesser.py` with company domain + existing contact context.
37. Pre-warm embedding cache on export — background embed all changed markdown files (Phase 4 doc gap).
38. Token budget allocator — drop lowest-scored search hits first when over `OBSIDIAN_VAULT_CONTEXT_CHARS`.
39. Ship vault-local `AGENTS.md` / maintainer schema instructing agents how to update wiki pages (Karpathy pattern).
40. Pass `query=` to all outreach agents consistently (audit `email_writer` vs `batch_outreach` parity).

### Obsidian UX (plugins, templates, graph)

41. Obsidian community plugin thin client — sync status badge, "Import now" button, last export time (**Phase 4 doc gap**).
42. People Network MOC — `01-MOCs/People Index.md` with Dataview table + static fallback.
43. Enable live Dataview blocks on Jobs Dashboard when plugin detected; keep static tables as fallback.
44. Resume Rewrite History MOC — links all `07-Resumes/*/history/` + `08-Evidence/` for audit trail.
45. Graph view grouping presets — color by folder (Jobs / Companies / People / Profile).
46. Promote `Templates/Contact.md` from template-only to populated notes via export (item 11).
47. Kanban Dataview for pipeline statuses on `05-Pipeline/Active Pipeline.md`.
48. Company note enrichment — employee count, industry, contact count, pending outreach count.

### Automation & ops

49. Expand watcher to `09-People/` and `07-Resumes/` editable sections.
50. Replace poll watcher with `watchdog` filesystem events where available.
51. `99-System/Health.md` auto-generated — last sync, import count, embedding cache size, error tally.
52. Scheduled nightly `--full` export + incremental embedding rebuild (document cron/launchd recipe).
53. `python -m openrole.vault.lint` in CI / pre-export hook.
54. Debounced export coalesce contact + job + company in single flush (reduce manifest churn).

### Privacy / security / git

55. Configurable email redaction in vault exports (`user@domain` → `u***@domain`) for screen-share safety.
56. Document encrypted vault-at-rest option (macOS FileVault / VeraCrypt) — vault stays gitignored.
57. Selective export flag — skip `archived` / `rejected` jobs unless `--include-archived`.
58. Pre-share secret scanner on vault markdown (API keys, phone patterns).

### career-ops integration

59. Export career-ops `cv.md` + `article-digest.md` into `02-Profile/` when bridge configured (read-only mirror).
60. Opt-in push: vault Profile editable sections → `career-ops/modes/_profile.md` (never auto without confirm).
61. Export JD skill-gap JSON (`jd-skill-gap.mjs` results) on job `Evaluation.md` appendix.
62. Export verify-cv-facts gate results on `08-Evidence/` snapshots and Apply Resume notes.
63. Tracker status mirror — read-only export of `career-ops/data/applications.md` row when report# linked.

### People / contacts / outreach

64. Link contact notes ↔ job hubs ↔ company notes with bidirectional wikilinks.
65. Outreach status frontmatter on draft notes (`draft` / `reviewed` / `sent` / `replied`) — export only initially.
66. Contact relevance score + `priority_reason` on exported contact notes.
67. Batch outreach quality scores from `draft_evaluator` on outreach notes (read-only).
68. Gmail compose URL export on follow-up items (mirror `followup_cadence` payload).

### Analytics & learning loops

69. Per-job LLM usage summary appended to `Pipeline Runs.md` from `usage_events`.
70. Scout funnel note — discovered → ingested → evaluated → applied counts by week.
71. Resume match score trend line in job hub frontmatter history (append on each analysis export).
72. Manual outcome tags on Hub notes (`#offer` `#rejected`) for Dataview rollups — user-authored only.
73. "What worked" digest — monthly auto-note summarizing high-score applies + user notes (no invented claims).

### Performance & scale

74. Parallel export pool for contacts + outreach tables (mirror job export workers).
75. Incremental embedding invalidation — only re-embed files whose manifest hash changed.
76. Search index file (`99-System/search-index.json`) for sub-100ms retrieval at 500+ jobs.
77. Cap exported JD/description length with "full text in SQLite" pointer to avoid vault bloat.

---

## Section C: Recommended single "Phase 4 mega-batch"

Ship **all of Section B in one wave**, in this dependency order. Later steps assume earlier ones exist.

| Order | Workstream | Items | Rationale |
|-------|------------|-------|-----------|
| **1** | Export plumbing | 25, 11–24, 59, 61–63 | Unblocks everything else; fixes sync blind spots |
| **2** | People & outreach surface | 12–13, 46, 64–68, 42 | Network tab data finally visible in vault |
| **3** | Read-back expansion | 26–34, 49 | Safe bidirectional sync for CRM + STAR + follow-ups |
| **4** | Context & retrieval | 1–10, 35–40, 37, 74–77 | Legendary LLM context once data exists in vault |
| **5** | UX & ops | 41, 43–48, 51–54, 53 | Observable, browsable, maintainable brain |
| **6** | Analytics & learning | 69–73, 20, 71 | Close the loop after pipeline data is exported |
| **7** | Privacy hardening | 55–58 | Last — applies to complete export surface |

**Critical path:** 25 → 11–14 → 26–28 → 1 + 37 → 35–36 → 41.

**Single PR slice suggestion (if splitting internally):** one mega-branch `feat/obsidian-phase4` with feature flags per sub-workstream (`OBSIDIAN_EXPORT_PEOPLE`, `OBSIDIAN_IMPORT_STAR`, etc.) defaulting off until integration tests pass.

---

## Section D: Explicitly OUT OF SCOPE / won't do

- **SQLite demotion** — vault never becomes source of truth for scores, status, or fabricated claims.
- **Auto-submit applications or auto-send outreach** — drafts and imports only; human sends.
- **Replacing Notion/Sheets** — optional cross-ref export at most; not a Notion clone.
- **Full binary duplication** — PDFs/HTML stay path-linked; no embedding multi-MB files in git.
- **Import evaluation scores or match scores from Obsidian** — blocked by design (existing guard).
- **Real-time multi-device vault sync** — Obsidian Sync / iCloud is user's problem; OpenRole debounces import/export only.
- **LLM-authored wiki pages without user confirmation** — self-evolving brain uses explicit maintainer runs, not silent writes.
- **Storing third-party contact PII in git** — vault remains gitignored; no `open-role/` commits.
- **Headless Obsidian automation** — no driving Obsidian UI programmatically beyond plugin + CLI.
- **career-ops tree mutation by default** — bridge stays read-mostly; writes opt-in and confirmed.

---

## Section E: Decisions user must make before mega-batch

1. **Hub `My Notes`:** Keep injection-only, or sync to SQLite `raw_payload.user_notes` on import (enables non-Obsidian agents to see them)?
2. **STAR Bank editing:** Export-only from OpenRole, or allow Obsidian → `star_bank.json` import for new/edited stories?
3. **Job status from Obsidian:** Block forever, or allow manual status frontmatter import with canonical enum + confirmation prompt?
4. **Vector search default:** Ship with `OBSIDIAN_VAULT_VECTOR_SEARCH=true` by default, or keep opt-in (hash embeds vs `fastembed` vs API)?
5. **Contact PII in vault:** Full emails/LinkedIn URLs in markdown, or redacted exports with full data staying SQLite-only?
6. **career-ops profile mirror:** One-way mirror into `02-Profile/`, or bidirectional sync with `modes/_profile.md` (conflict policy needed)?
7. **Obsidian plugin vs CLI-only:** Invest in community plugin (item 41) or document CLI + watcher as the only workflow?
8. **Archived jobs:** Export all history forever, or exclude `archived`/`rejected` by default to keep vault lean?

---

## Appendix: Known gaps in shipped Phases 1–3

| Area | Shipped | Gap |
|------|---------|-----|
| Contacts / outreach / research | SQLite + Network UI | No vault export; no import |
| Follow-ups | `save_job_followups` | Not exported; save doesn't trigger vault sync |
| Scout | Aggregate `Scout Runs.md` | No per-hit/per-run raw notes |
| STAR Bank | Export to `02-Profile/STAR Bank.md` | Read-only; no import |
| Hub notes | Preserved on re-export | Injection only; not in SQLite |
| LLM agents | 15 modules wired | `apply_drive`, `email_guesser` unwired |
| Embeddings | On-demand cache | No pre-warm on export |
| Phase 4 doc bullets | Listed in `OBSIDIAN_BRAIN.md` | Graph retrieval, contacts round-trip, plugin, pre-warm — all open |

## Deferred

| # | Item | Reason |
|---|------|--------|
| 45 | Graph view grouping presets | Obsidian UI config — documented in plugin README, not programmatic |
| 57 | Selective `--include-archived` flag | User locked **export all history**; flag exists as `OBSIDIAN_INCLUDE_ARCHIVED` (default true) |
| 59–63 partial | JD skill-gap / verify-cv-facts / tracker row | Exported when present in `raw_payload` / career-ops mirror; no live CLI invoke on every export |
| 73 | LLM "What worked" digest | User-authored rollup only (no invented claims) — see `What Worked Digest.md` |

---

*Generated from: `docs/OBSIDIAN_BRAIN.md`, vault export/import/search modules, agent inventory, DB models, career-ops bridge.*
