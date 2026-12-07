# OpenRole

Job search mission control: discover roles, qualify fit, find people, draft outreach and applications — with **human review at every send step**. Nothing auto-submits.

**Repo:** https://github.com/NisargaGondi/openrole

---

## Product map (Signal UI)

| Page | Purpose |
|------|---------|
| **Signal** | Mission control — pick a role, see pipeline + network graph, one clear **Next** |
| **Scout** | Discover roles (Indeed, LinkedIn, Handshake, ATS, Tavily) or paste one posting |
| **Jobs** | Workbench — list, status, qualify / people / resume / apply assist |
| **Analytics** | Funnel counts + where to focus |
| **Settings** | Models, daemons, live-update prefs |

**How to think about it:** Signal = decide. Jobs = do. Scout = fill the pipeline.

Legacy `/network` and `/library` routes redirect into Jobs.

---

## How a pipeline runs (Dec 2026)

```
qualify (liveness → evaluate) ──► fan out, all three at once ──► join ──► (application answers)
                                  ├─ people → validate → research → outreach drafts
                                  ├─ resume scoring (all variants in parallel) → tailored CV
                                  └─ interview prep
```

- **Speed:** a full run (10 contacts, 20 drafts, resume, interview prep) takes about 2.5 minutes, down from 15–40. Every model call sets a reasoning effort (`LLM_REASONING_*`), timeout and retries. Research, people search, employment checks and drafting fan out per contact. The vault no longer runs a 15 s search inside every prompt. Repeated web searches and the candidate profile are cached. `GET /api/perf` shows per-model latency.
- **Voice:** every human-facing text (emails, LinkedIn notes, follow-ups, application answers) shares one spec in `src/openrole/agents/voice.py`. Each draft is checked for template and AI tells, unsourced claims about the recipient, length, and sentences repeated across colleagues at the same company, then rewritten once if it fails. Drafts that still fail show **Check before sending**.
- **Autopilot:** the **Autopilot** bar on Signal (or `POST /api/autopilot/run`, or `AUTOPILOT_AFTER_SCOUT=true` for the scheduled scout) prepares the best unprepared roles end to end. Roles below `AUTOPILOT_MIN_SCORE` stop right after evaluation. At most `PIPELINE_MAX_CONCURRENT` run at once. **Nothing is ever sent or submitted**; everything lands as drafts for you.

---

## Quick start (single machine)

**Requirements:** Python 3.11+, Node 20+, git.

```bash
git clone https://github.com/NisargaGondi/openrole.git
cd openrole

python3 -m venv .venv
source .venv/bin/activate
# api = FastAPI/uvicorn · dev = pytest · careershift = headed browser fill (optional)
pip install -e ".[api,dev]"

cp .env.example .env
# Friend clone: set OPENAI_API_KEY (OpenRouter) — LLM_PROVIDER already defaults to openrouter
openrole-migrate
pytest

# Terminal 1 — API
bash scripts/run_api.sh

# Terminal 2 — web UI
cd web && npm install && cp .env.local.example .env.local
bash ../scripts/run_web.sh
```

Open **http://localhost:3000**. API: **http://127.0.0.1:8000**.

### First 10 minutes

1. **Scout → Manual** — paste one Greenhouse/Lever URL or JD text (most reliable day one)
2. Land in **Jobs** → hit **Next** (Qualify)
3. Continue People → Resume → Apply assist
4. Apply assist fills fields only — **you** click Submit in the browser

**Scout Automate** uses `config/scout_roles.yml` (search terms + title allow/deny) — not resume buzzwords. Edit that file, then run Automate. Listing/aggregate URLs and empty JDs are hard-rejected after fetch.

**career-ops pull** (sibling repo next to OpenRole):

```bash
cd "../career-ops"   # or your CAREER_OPS_ROOT
# Align portals.yml title_filter with config/scout_roles.yml
npm run scan         # writes data/pipeline.md + scan-history.tsv
# optional: npm run scan:full
```

Then in OpenRole **Scout → Import all career-ops** (fetches job descriptions + applies the same quality gates).

**Scout Automate** (Indeed/LinkedIn/etc.) needs JobSpy:

```bash
pip install -e ".[jobspy]"
# or: bash scripts/install_jobspy.sh
```

**Live Greenhouse fill** (optional):

```bash
pip install -e ".[careershift]"
python -m patchright install chromium
```

Handshake / CareerShift daemons enrich people discovery (Settings). Not required for qualify + resume + form scrape.

Optional legacy UI: `bash scripts/run_streamlit.sh` (port 8501).

---

## Scores (read once)

| Score | Scale | Meaning |
|-------|-------|---------|
| Scout | ~0–100 | Relevance when discovering |
| Resume match | ~0–100 | Tailored CV vs JD |
| Qualify | **/5** | Fit / evaluation (career-ops style) |

Different scales on purpose — labels always say which.

---

## LLM providers

Set `LLM_PROVIDER=auto|openrouter|fireworks|openai|vertex` in `.env`.

| Provider | Keys | Notes |
|----------|------|-------|
| **OpenRouter** (default for friend clone) | `OPENAI_API_KEY` + `OPENAI_API_BASE=https://openrouter.ai/api/v1` | Free/cheap models |
| **Fireworks** | `FIREWORKS_API_KEY` | Set `LLM_PROVIDER=fireworks` |
| **Vertex** | `GCP_PROJECT_ID` + ADC or service account | Gemini via Google Cloud |
| **OpenAI** | `OPENAI_API_KEY` | Direct OpenAI API |

With `auto`, OpenRole picks the first configured provider.

---

## Security — do not commit secrets

These are **gitignored** and must stay local:

| Path | Contains |
|------|----------|
| `.env` | API keys, tokens |
| `data/` | SQLite + documents |
| `web/.env.local` | Frontend API URL |

This build is **single-tenant / local-first**. One machine, one job-search brain. Do not expose the API to the public internet without auth.

---

## Launch checklist (personal / friend clone)

- [ ] `pip install -e ".[api,dev]"` + API and web both running
- [ ] OpenRouter (or other) key in `.env`
- [ ] Manual ingest one role → appears in Jobs
- [ ] Qualify → Next advances
- [ ] Apply assist: scrape → draft → fill fields → you submit

If those five pass, you're **good to go for launch**.
