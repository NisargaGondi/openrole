# OpenRole Obsidian Brain

One-way sync: **OpenRole SQLite + files → Obsidian vault** (`open-role/`). The vault is a markdown knowledge graph injected into LLM prompts on every API call. SQLite remains the source of truth.

## Vault layout

| Folder | Contents |
|--------|----------|
| `01-MOCs/` | Jobs Dashboard, Companies Index, Profile Hub |
| `02-Profile/` | `Profile.md`, `STAR Bank.md`, `Changelog.md` |
| `03-Companies/` | One note per company + job links |
| `04-Jobs/{id-slug}/` | Hub, Evaluation, Resume Analysis, Apply Resume, Pipeline Runs, Interview Prep, Documents |
| `05-Pipeline/{job-id}/` | Application Draft, Follow-ups, Outreach drafts |
| `06-Scout/` | Scout run log + `runs/{run_id}.md` raw hits |
| `07-Resumes/{label}/` | `base.md`, `analyses/`, `history/` rewrite audit |
| `08-Evidence/` | Evidence pack snapshots on Path A / apply resume save |
| `09-People/` | One note per contact (email, LinkedIn, research brief) |
| `99-System/` | sync-manifest, Health, Master Index, Usage Summary, search-index |
| `Templates/` | Optional Obsidian templates |

## Manual sync

```bash
# Full backfill (all jobs, parallel)
python -m openrole.vault.export --full

# Single job
python -m openrole.vault.export --job-id 62b09516-80ee-4dac-82f3-91f0390aa86c

# Dry run (hash only, no writes)
python -m openrole.vault.export --full --dry-run

# Import whitelisted profile edits from Obsidian → data/profile.md
python -m openrole.vault.import --dry-run
python -m openrole.vault.import
```

## Auto-sync hooks

When `OBSIDIAN_VAULT_SYNC=true` (default), exports run in the background (3s debounce) after:

- Scout ingest (`save_scout_discovered_job`)
- Evaluation, resume analysis, documents, interview prep saves
- Pipeline run append
- Path A / apply resume completion (includes `08-Evidence/` snapshot)

Scout runs also refresh profile + scout MOCs at end of batch.

## LLM context injection

When `OBSIDIAN_VAULT_CONTEXT=true` (default), `inject_vault_context()` prepends vault markdown to the first `HumanMessage` before the existing payload.

**Priority (job-scoped, ~12k chars default):**

1. User notes (`## My Notes` on Hub)
2. Job Hub  
3. Evaluation  
4. Apply Resume  
5. Resume Analysis  
6. Interview Prep / Pipeline / Documents  
7. Profile (if budget remains)

Optional `query=` runs hybrid search (vector → TF-IDF → path hints when `OBSIDIAN_VAULT_VECTOR_SEARCH=true`) over vault markdown and merges top hits via `load_vault_context_for_query()`.

**Wired modules (Phase 1 + 2):**

- `agents/resume_optimizer.py` — resume gap analysis  
- `agents/path_a_deep_rewrite.py` — deep CV rewrite + critic pass  
- `agents/job_evaluate.py` — A–G evaluation  
- `agents/interview_prep.py` — interview prep pack  
- `agents/email_writer.py` / `batch_outreach.py` — outreach drafts  
- `agents/resume_delta.py` / `apply_resume.py` — keyword delta + apply pack  
- `agents/job_ingestion.py` — scout/manual enrich (global context)  
- `agents/contact_relevance.py` / `person_research.py` / `batch_research.py` — people research  
- `agents/app_assistant.py` — application form answers  
- `agents/followup_cadence.py` — follow-up drafts  
- `agents/draft_evaluator.py` — outreach quality gate  
- `agents/apply_drive.py` — form navigation (vault context)  
- `agents/email_guesser.py` — email pattern LLM (vault + contacts)  
- `agents/job_context.py` — department/location extraction  
- `tools/domain_resolver.py` — company domain LLM fallback  

Global context (`load_vault_context_global`) loads Profile + STAR Bank + Active Pipeline + Scout Runs + top 10 reviewing jobs + latest scout stats for non-job calls.

## User annotations on job hubs

Each Hub note ends with:

```markdown
## My Notes
<!-- user-notes-start -->
Your text here — preserved across re-exports.
<!-- user-notes-end -->
```

Edit in Obsidian; re-export keeps content between the markers. User notes are injected into LLM context for that job.

## Obsidian → OpenRole read-back (safe fields)

`python -m openrole.vault.import` reads:

| Source | Destination | Safe? |
|--------|-------------|-------|
| `02-Profile/Profile.md` sections marked `<!-- openrole:editable -->` | `data/profile.md` | Yes — outreach narrative, drafting rules |
| `02-Profile/Changelog.md` | `data/profile_changelog.md` | Yes — edit history |
| Job Hub `My Notes` | `job.raw_payload.user_notes` | Yes — bidirectional (Phase 4) |
| `09-People/*.md` outreach notes | `Contact.metadata_json.user_notes` | Yes |
| `02-Profile/STAR Bank.md` | `data/star_bank.json` | Yes — whitelisted STAR fields |
| `05-Pipeline/{job-id}/Follow-ups.md` | `raw_payload.followups` | Yes — editable draft bodies |
| `05-Pipeline/.../Outreach/*.md` | `outreach.body` (draft only) | Yes — never auto-imports `sent` |
| Hub frontmatter `status` | `jobs.status` | Yes — canonical enum only; invalid skipped |
| Profile editable → career-ops | `modes/_profile.md` | Opt-in on import (vault wins) |
| `05-Pipeline/{job-id}/Application Draft.md` editable sections | `job.raw_payload.application_draft` | Yes — form answers, tone notes |
| `04-Jobs/.../Interview Prep.md` debrief section | `data/interview_prep/{job_id}.md` + raw_payload | Yes — user debrief only |
| Evaluation scores, match scores, legitimacy | **Never imported** | Blocked by pattern guard |

**Never imported:** evaluation scores, fabricated claims, tracker state, SQLite authority.

## Enhanced MOCs

Static markdown (no Dataview required):

- `01-MOCs/Jobs Dashboard.md` — Reviewing / Evaluated / Apply-ready / Discovered (+ optional Dataview)
- `01-MOCs/Companies Index.md` — table of companies + job counts
- `01-MOCs/People Index.md` — contacts table + Dataview fallback
- `01-MOCs/Profile Hub.md` — profile/resume links + import instructions
- `01-MOCs/Resume Rewrite History.md` — Path A / evidence audit links

## Evidence pack snapshots

On Path A or apply-delta resume save:

`08-Evidence/{job-id-prefix}-{timestamp}.md` — sources list + truncated evidence text used for rewrite.

## Semantic-ish search

`openrole.vault.search.search_vault(query, top_k=5, job_id=?)` — TF-IDF by default; hybrid vector search when `OBSIDIAN_VAULT_VECTOR_SEARCH=true`. Used when `inject_vault_context(..., query=...)` is set.

## Phase 3 (shipped)

### Hybrid / vector search

Set `OBSIDIAN_VAULT_VECTOR_SEARCH=true` (default since Phase 4) to rank vault notes with cached hash embeddings (default), optional API embeddings, or optional `fastembed` (`pip install openrole[embeddings]`). Fallback chain: **vector → TF-IDF → path hints**. Graph-aware boost for wikilink neighbors of the active job hub.

Cache: `99-System/embedding-cache.json` (content-hash keyed).

### Bidirectional sync — application drafts

Export: `05-Pipeline/{job-id}/Application Draft.md` from `job.raw_payload.application_draft`.

Import: editable blocks under `## Form Answers` and `## Tone Notes` merge into SQLite (never overwrites auto-generated fields outside `<!-- openrole:editable -->` markers).

```bash
python -m openrole.vault.import --job-id <uuid>
```

### Interview debrief read-back

`04-Jobs/{slug}/Interview Prep.md` includes `## Interview Debrief` with editable markers. Import writes user notes to:

- `data/interview_prep/{job_id}.md`
- `job.raw_payload.interview_prep.debrief_notes`
- Optional: `CAREER_OPS_ROOT/interview-prep/{company-role}.md` when configured

Never fabricates — only imports user-written debrief text.

### Dataview templates

`Templates/Job Hub.md`, `Pipeline Run.md`, `Company.md`, `Contact.md` — frontmatter + commented Dataview query examples. MOCs include commented Dataview blocks with static fallback tables.

### Vault watcher (opt-in)

```bash
# .env: OBSIDIAN_VAULT_WATCH=true
python -m openrole.vault.watch
```

Polls `02-Profile/`, `04-Jobs/`, `05-Pipeline/`, `07-Resumes/`, `09-People/`; debounces 5s; uses `watchdog` when installed else poll loop.

## Phase 4 (shipped — mega-batch)

See `docs/OBSIDIAN_BRAIN_MASTER_ROADMAP.md` for full checklist. Highlights:

- **Export:** `09-People/`, outreach, follow-ups, scout raw runs, liveness on hub, usage summary, career-ops mirror, rewrite history, agent-inbox links
- **Import:** contacts, STAR bank, follow-ups, hub notes → SQLite, outreach drafts, job status frontmatter, import audit log (`99-System/import-log.jsonl`)
- **Retrieval:** graph wikilink boost, chunk-level Documents/Evaluation, query expansion, per-agent char budgets, token allocator, pre-warm embeddings
- **Agents:** `apply_drive`, `email_guesser` wired with vault context
- **Ops:** `python -m openrole.vault.lint`, `99-System/Health.md`, Obsidian plugin scaffold (`obsidian-plugin/`)
- **CLI:** `openrole-vault-lint`, nightly cron recipe in Health.md

### Obsidian plugin (MVP)

```bash
# See obsidian-plugin/README.md
ln -sf "$(pwd)/obsidian-plugin" open-role/.obsidian/plugins/openrole-sync
```

## Configuration (.env)

```env
OBSIDIAN_VAULT_PATH=open-role          # default: {repo}/open-role
OBSIDIAN_VAULT_SYNC=true               # auto-export on saves
OBSIDIAN_VAULT_CONTEXT=true            # inject into LLM calls
OBSIDIAN_VAULT_CONTEXT_CHARS=12000     # char budget per call
OBSIDIAN_VAULT_VECTOR_SEARCH=true     # hybrid vector + TF-IDF (default ON)
OBSIDIAN_VAULT_WATCH=false             # debounced import watcher
OBSIDIAN_EXPORT_PEOPLE=true
OBSIDIAN_IMPORT_STAR=true
OBSIDIAN_IMPORT_HUB_NOTES=true
OBSIDIAN_IMPORT_STATUS=true
OBSIDIAN_INCLUDE_ARCHIVED=true         # export all job history
# OBSIDIAN_REDACT_EMAILS=true          # opt-in screen-share redaction
```

## Phase 4 doc archive

Earlier “future” bullets (graph retrieval, contacts round-trip, plugin, pre-warm) are **shipped** — see Phase 4 section above.

## Binaries

PDFs/HTML are **linked by path** in vault notes. Text extracts (JSON payloads, stripped HTML, `.md`) are embedded for RAG. Large binaries are not duplicated into git or vault.

## Privacy / git

Vault content lives under `open-role/` and is **gitignored** (see `open-role/.gitignore`). Do not commit PII. Obsidian config (`.obsidian/`) is local-only.
