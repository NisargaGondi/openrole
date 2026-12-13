"""Application settings loaded from environment / .env."""

import os
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_REPO_ROOT = Path(__file__).resolve().parents[2]
_ENV_PATH = _REPO_ROOT / ".env"
OPENROUTER_API_BASE = "https://openrouter.ai/api/v1"
FIREWORKS_API_BASE = "https://api.fireworks.ai/inference/v1"
_OPENAI_BUILTIN_MODELS = frozenset({"gpt-4o-mini", "gpt-4o", "gpt-4", "gpt-4-turbo"})
_VALID_LLM_PROVIDERS = frozenset({"auto", "vertex", "fireworks", "openrouter", "openai"})


def short_model_name(full: str) -> str:
    if not full:
        return "unknown"
    return full.rsplit("/", 1)[-1]

# Load all .env keys into os.environ (needed for GOOGLE_APPLICATION_CREDENTIALS).
load_dotenv(_ENV_PATH, override=False)


class _SettingsCache:
    """Reload settings when .env changes (Streamlit keeps process alive)."""

    def __init__(self) -> None:
        self._mtime: float = -1.0
        self._settings: Settings | None = None

    def get(self) -> "Settings":
        mtime = _ENV_PATH.stat().st_mtime if _ENV_PATH.is_file() else 0.0
        if self._settings is not None and mtime == self._mtime:
            return self._settings
        if mtime != self._mtime:
            load_dotenv(_ENV_PATH, override=True)
            self._mtime = mtime
        self._settings = Settings()
        self._settings.apply_gcp_credentials()
        return self._settings

    def clear(self) -> None:
        self._settings = None


_settings_cache = _SettingsCache()


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=_REPO_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_env: str = Field(default="development", alias="APP_ENV")
    database_url: str = Field(
        default=f"sqlite:///{_REPO_ROOT / 'data' / 'openrole.db'}",
        alias="DATABASE_URL",
    )

    google_application_credentials: str | None = Field(
        default=None, alias="GOOGLE_APPLICATION_CREDENTIALS"
    )
    gcp_project_id: str | None = Field(default=None, alias="GCP_PROJECT_ID")
    gcp_location: str = Field(default="us-central1", alias="GCP_LOCATION")
    vertex_model_default: str = Field(default="gemini-2.5-flash", alias="VERTEX_MODEL_DEFAULT")
    vertex_model_ingestion: str = Field(default="gemini-2.5-flash", alias="VERTEX_MODEL_INGESTION")
    vertex_model_writing: str = Field(default="gemini-2.5-pro", alias="VERTEX_MODEL_WRITING")

    @field_validator("google_application_credentials", mode="before")
    @classmethod
    def _strip_credential_path(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = str(value).strip().strip('"').strip("'")
        return cleaned or None

    @field_validator("openai_api_key", "openai_api_base", mode="before")
    @classmethod
    def _strip_optional_str(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = str(value).strip().strip('"').strip("'")
        return cleaned or None

    @field_validator(
        "candidate_work_authorized_us", "candidate_needs_sponsorship", "candidate_open_to_relocation",
        "candidate_sponsorship_detail", "candidate_years_experience", mode="before",
    )
    @classmethod
    def _blank_is_unset(cls, value: Any) -> Any:
        """`KEY=` in .env (as .env.example ships) means unset, not a parse error."""
        return None if isinstance(value, str) and not value.strip() else value

    @field_validator("fireworks_api_key", "fireworks_api_base", mode="before")
    @classmethod
    def _strip_fireworks_str(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = str(value).strip().strip('"').strip("'")
        return cleaned or None

    @field_validator("llm_provider_choice", mode="before")
    @classmethod
    def _normalize_llm_provider(cls, value: str | None) -> str:
        if not value:
            return "auto"
        return str(value).strip().lower()

    llm_provider_choice: str = Field(default="auto", alias="LLM_PROVIDER")

    openai_api_key: str | None = Field(default=None, alias="OPENAI_API_KEY")
    openai_api_base: str | None = Field(default=None, alias="OPENAI_API_BASE")
    openai_model_default: str = Field(default="gpt-4o-mini", alias="OPENAI_MODEL_DEFAULT")
    openai_model_ingestion: str = Field(default="gpt-4o-mini", alias="OPENAI_MODEL_INGESTION")
    openai_model_writing: str = Field(default="gpt-4o", alias="OPENAI_MODEL_WRITING")

    fireworks_api_key: str | None = Field(default=None, alias="FIREWORKS_API_KEY")
    fireworks_api_base: str = Field(default=FIREWORKS_API_BASE, alias="FIREWORKS_BASE_URL")
    fireworks_model_default: str = Field(
        default="accounts/fireworks/models/deepseek-v4p1-flash",
        alias="FIREWORKS_MODEL_DEFAULT",
    )
    fireworks_model_ingestion: str = Field(
        # glm-5p2 listed but often undeployed → 404; glm-5p3 is the current serverless GLM.
        default="accounts/fireworks/models/glm-5p3",
        alias="FIREWORKS_MODEL_INGESTION",
    )
    fireworks_model_research: str = Field(
        default="accounts/fireworks/models/kimi-k3",
        alias="FIREWORKS_MODEL_RESEARCH",
    )
    fireworks_model_writing: str = Field(
        default="accounts/fireworks/models/kimi-k3",
        alias="FIREWORKS_MODEL_WRITING",
    )
    fireworks_model_fast: str = Field(
        default="accounts/fireworks/models/deepseek-v4p1-flash",
        alias="FIREWORKS_MODEL_FAST",
    )

    apollo_api_key: str | None = Field(default=None, alias="APOLLO_API_KEY")
    apollo_enabled: bool = Field(default=False, alias="APOLLO_ENABLED")
    careershift_people_pipeline: bool = Field(default=True, alias="CAREERSHIFT_PEOPLE_PIPELINE")
    cmu_email_domain: str = Field(default="andrew.cmu.edu", alias="CMU_EMAIL_DOMAIN")
    cmu_school_name: str = Field(default="Carnegie Mellon", alias="CMU_SCHOOL_NAME")
    tavily_api_key: str | None = Field(default=None, alias="TAVILY_API_KEY")
    newsapi_key: str | None = Field(default=None, alias="NEWSAPI_KEY")

    # Candidate profile for outreach drafts (paths may be absolute or relative to repo root)
    candidate_name: str | None = Field(default=None, alias="CANDIDATE_NAME")
    candidate_linkedin_url: str | None = Field(default=None, alias="CANDIDATE_LINKEDIN_URL")
    candidate_github_url: str | None = Field(default=None, alias="CANDIDATE_GITHUB_URL")
    candidate_website_url: str | None = Field(default=None, alias="CANDIDATE_WEBSITE_URL")
    candidate_resume_paths: str | None = Field(default=None, alias="CANDIDATE_RESUME_PATHS")
    # Comma-separated resume labels scored by default in the pipeline Apply stage.
    # Intersected with CANDIDATE_RESUME_PATHS; empty = analyze every configured resume.
    pipeline_resume_labels: str = Field(
        default=(
            "NisargaGondi_Resume_ML.pdf,"
            "NisargaGondi_Resume_SDE.pdf,"
            "NisargaGondi_Resume_AISec.pdf"
        ),
        alias="PIPELINE_RESUME_LABELS",
    )
    # Extra evidence dirs/files for Path A deep rewrite (Canvas exports, research notes, SED/FCV folders).
    candidate_evidence_paths: str | None = Field(default=None, alias="CANDIDATE_EVIDENCE_PATHS")
    # Comma-separated GitHub repo URLs or owner/name for README research.
    candidate_project_repos: str | None = Field(
        default=(
            "https://github.com/NisargaGondi/JailVax,"
            "https://github.com/NisargaGondi/SED-Self-Evolving-Defense,"
            "https://github.com/NisargaGondi/openrole,"
            "https://github.com/NisargaGondi/quik-sms-scam-ng"
        ),
        alias="CANDIDATE_PROJECT_REPOS",
    )
    early_career_mode: bool = Field(default=True, alias="EARLY_CAREER_MODE")
    resume_green_score: int = Field(default=80, alias="RESUME_GREEN_SCORE")
    path_a_max_iterations: int = Field(default=3, alias="PATH_A_MAX_ITERATIONS")
    candidate_graduation: str | None = Field(default=None, alias="CANDIDATE_GRADUATION")
    candidate_years_experience: float | None = Field(default=None, alias="CANDIDATE_YEARS_EXPERIENCE")
    scout_experience_slack_years: float = Field(default=1.0, alias="SCOUT_EXPERIENCE_SLACK_YEARS")
    scout_filter_experience: bool = Field(default=True, alias="SCOUT_FILTER_EXPERIENCE")
    candidate_role_search: str = Field(
        default="machine learning engineer, AI security engineer, cybersecurity engineer, software engineer",
        alias="CANDIDATE_ROLE_SEARCH",
    )
    # Copied verbatim into recruiter emails. The old default "F-1 OPT" claimed OPT
    # status the candidate does not hold yet (17 saved messages, 4 sent).
    candidate_visa_status: str = Field(
        default="F-1 student visa (OPT eligible after graduation)",
        alias="CANDIDATE_VISA_STATUS",
    )
    candidate_email: str | None = Field(default=None, alias="CANDIDATE_EMAIL")
    candidate_phone: str | None = Field(default=None, alias="CANDIDATE_PHONE")
    # Answers "Location" / "Where are you based?" on application forms verbatim.
    # Unset: those questions are left for the candidate.
    candidate_location: str | None = Field(default=None, alias="CANDIDATE_LOCATION")
    # His own fixed answers to questions every form asks (agents/standing_answers.py),
    # copied verbatim. Unset: those questions are left for him.
    candidate_work_authorized_us: bool | None = Field(default=None, alias="CANDIDATE_WORK_AUTHORIZED_US")
    candidate_needs_sponsorship: bool | None = Field(default=None, alias="CANDIDATE_NEEDS_SPONSORSHIP")
    candidate_open_to_relocation: bool | None = Field(default=None, alias="CANDIDATE_OPEN_TO_RELOCATION")
    # Free text for "If yes, give details about the sponsorship you need".
    candidate_sponsorship_detail: str | None = Field(default=None, alias="CANDIDATE_SPONSORSHIP_DETAIL")
    # Inbox sync (agents/inbox_sync.py): senders that are never job mail, comma-separated
    # (e.g. a university's own Workday payroll alerts).
    inbox_ignore_senders: str | None = Field(default=None, alias="INBOX_IGNORE_SENDERS")
    # Daily routine (scheduler/daily.py). Inbox changes are previewed until this is true.
    daily_inbox_sync: bool = Field(default=False, alias="DAILY_INBOX_SYNC")
    # Hard stop for the launchd daily process, so a hung scrape cannot block tomorrow's run.
    daily_max_minutes: float = Field(default=60.0, alias="DAILY_MAX_MINUTES")
    # Salary band for knock-out warnings / form answers (USD, whole dollars).
    candidate_salary_min: int | None = Field(default=None, alias="CANDIDATE_SALARY_MIN")
    candidate_salary_max: int | None = Field(default=None, alias="CANDIDATE_SALARY_MAX")
    candidate_salary_target: str | None = Field(
        default=None, alias="CANDIDATE_SALARY_TARGET"
    )

    notion_api_key: str | None = Field(default=None, alias="NOTION_API_KEY")
    notion_jobs_database_id: str | None = Field(default=None, alias="NOTION_JOBS_DATABASE_ID")
    notion_prop_title: str = Field(default="Name", alias="NOTION_PROP_TITLE")
    notion_prop_company: str = Field(default="Company", alias="NOTION_PROP_COMPANY")
    notion_prop_url: str = Field(default="URL", alias="NOTION_PROP_URL")
    notion_prop_score: str = Field(default="Score", alias="NOTION_PROP_SCORE")
    notion_prop_status: str = Field(default="Status", alias="NOTION_PROP_STATUS")
    notion_prop_source: str | None = Field(default=None, alias="NOTION_PROP_SOURCE")
    notion_prop_opt: str | None = Field(default=None, alias="NOTION_PROP_OPT")

    google_sheets_credentials_json: str | None = Field(
        default=None, alias="GOOGLE_SHEETS_CREDENTIALS_JSON"
    )
    google_sheets_spreadsheet_id: str | None = Field(
        default=None, alias="GOOGLE_SHEETS_SPREADSHEET_ID"
    )

    scout_min_relevance_score: int = Field(default=50, alias="SCOUT_MIN_RELEVANCE_SCORE")
    scout_resume_analysis_threshold: int = Field(
        default=70, alias="SCOUT_RESUME_ANALYSIS_THRESHOLD"
    )
    scout_results_per_term: int = Field(
        default=20,
        alias="SCOUT_RESULTS_PER_TERM",
        description="Target new roles to ingest per scout run (discovery auto-scales ~3×).",
    )
    scout_search_location: str = Field(default="United States", alias="SCOUT_SEARCH_LOCATION")
    scout_target_families: str = Field(
        default="ml,ai_security,cybersecurity,swe",
        alias="SCOUT_TARGET_FAMILIES",
    )
    scout_search_terms: str | None = Field(default=None, alias="SCOUT_SEARCH_TERMS")
    scout_roles_path: str | None = Field(
        default=None,
        alias="SCOUT_ROLES_PATH",
        description="Path to scout_roles.yml (default: config/scout_roles.yml).",
    )
    scout_require_opt_mention: bool = Field(default=False, alias="SCOUT_REQUIRE_OPT_MENTION")
    scout_max_age_days: int = Field(
        default=30,
        alias="SCOUT_MAX_AGE_DAYS",
        description="Drop postings with a known posted date older than N days. Unknown dates are kept. 0 disables.",
    )
    scout_join_window: str = Field(
        default="2026-12..2027-06",
        alias="SCOUT_JOIN_WINDOW",
        description="Inclusive YYYY-MM..YYYY-MM window the candidate can start. Silent JDs are kept.",
    )
    scout_liveness_before_llm: bool = Field(
        default=True,
        alias="SCOUT_LIVENESS_BEFORE_LLM",
        description="Run career-ops ATS liveness on Greenhouse/Ashby/Lever URLs before LLM enrich.",
    )
    scout_default_resume_label: str | None = Field(
        default=None, alias="SCOUT_DEFAULT_RESUME_LABEL"
    )
    # career-ops sibling repo (Approach B CLI bridge). Never merge that tree into OpenRole.
    career_ops_root: str | None = Field(default=None, alias="CAREER_OPS_ROOT")
    scout_include_career_ops: bool = Field(default=False, alias="SCOUT_INCLUDE_CAREER_OPS")
    scout_career_ops_max_merge: int = Field(
        default=500,
        alias="SCOUT_CAREER_OPS_MAX_MERGE",
        description="Max career-ops portal hits to pull into a scout run (0 = no cap).",
    )
    scout_career_ops_invoke_scan: bool = Field(
        default=False, alias="SCOUT_CAREER_OPS_INVOKE_SCAN"
    )
    scout_career_ops_scan_timeout_s: float = Field(
        default=60.0, alias="SCOUT_CAREER_OPS_SCAN_TIMEOUT_S"
    )
    auto_pdf_score_threshold: float = Field(default=3.5, alias="AUTO_PDF_SCORE_THRESHOLD")
    career_ops_liveness_browser: bool = Field(
        default=False, alias="CAREER_OPS_LIVENESS_BROWSER"
    )
    scout_companies_per_run: int = Field(default=15, alias="SCOUT_COMPANIES_PER_RUN")
    scout_company_rescout_hours: int = Field(default=48, alias="SCOUT_COMPANY_RESCOUT_HOURS")
    scout_tavily_enabled: bool = Field(default=True, alias="SCOUT_TAVILY_ENABLED")
    scout_ingestion_batch_size: int = Field(default=3, alias="SCOUT_INGESTION_BATCH_SIZE")
    scout_llm_parallel_workers: int = Field(default=4, alias="SCOUT_LLM_PARALLEL_WORKERS")
    scout_refetch_parallel_workers: int = Field(default=8, alias="SCOUT_REFETCH_PARALLEL_WORKERS")
    scout_tavily_companies_per_run: int = Field(
        default=12, alias="SCOUT_TAVILY_COMPANIES_PER_RUN"
    )

    # Obsidian vault (one-way SQLite → markdown brain for LLM context)
    obsidian_vault_path: str | None = Field(default=None, alias="OBSIDIAN_VAULT_PATH")
    obsidian_vault_sync: bool = Field(default=True, alias="OBSIDIAN_VAULT_SYNC")
    obsidian_vault_context: bool = Field(default=True, alias="OBSIDIAN_VAULT_CONTEXT")
    obsidian_vault_context_chars: int = Field(default=12000, alias="OBSIDIAN_VAULT_CONTEXT_CHARS")
    obsidian_vault_vector_search: bool = Field(default=True, alias="OBSIDIAN_VAULT_VECTOR_SEARCH")
    obsidian_vault_watch: bool = Field(default=False, alias="OBSIDIAN_VAULT_WATCH")
    obsidian_redact_emails: bool = Field(default=False, alias="OBSIDIAN_REDACT_EMAILS")
    obsidian_export_people: bool = Field(default=True, alias="OBSIDIAN_EXPORT_PEOPLE")
    obsidian_import_star: bool = Field(default=True, alias="OBSIDIAN_IMPORT_STAR")
    obsidian_import_hub_notes: bool = Field(default=True, alias="OBSIDIAN_IMPORT_HUB_NOTES")
    obsidian_import_status: bool = Field(default=True, alias="OBSIDIAN_IMPORT_STATUS")
    obsidian_include_archived: bool = Field(default=True, alias="OBSIDIAN_INCLUDE_ARCHIVED")
    # Keyword/vector vault search inside prompts costs ~15 s per call and injects
    # unrelated jobs into writing prompts. Off by default; notes-only context stays on.
    obsidian_vault_prompt_search: bool = Field(default=False, alias="OBSIDIAN_VAULT_PROMPT_SEARCH")
    obsidian_vault_prompt_chars: int = Field(default=2500, alias="OBSIDIAN_VAULT_PROMPT_CHARS")

    # --- LLM latency controls -------------------------------------------------
    # Fireworks reasoning models (Kimi K3, GLM 5.x, DeepSeek V4) think at maximum
    # effort unless told otherwise: 4-9x slower per call. Values: none|low|medium|high.
    # Thinking-only models (GLM 5.x) are clamped to "low" automatically.
    llm_reasoning_ingestion: str = Field(default="low", alias="LLM_REASONING_INGESTION")
    llm_reasoning_research: str = Field(default="low", alias="LLM_REASONING_RESEARCH")
    llm_reasoning_writing: str = Field(default="low", alias="LLM_REASONING_WRITING")
    llm_reasoning_fast: str = Field(default="none", alias="LLM_REASONING_FAST")
    llm_reasoning_default: str = Field(default="low", alias="LLM_REASONING_DEFAULT")
    llm_request_timeout_s: float = Field(default=150.0, alias="LLM_REQUEST_TIMEOUT_S")
    llm_max_retries: int = Field(default=2, alias="LLM_MAX_RETRIES")
    # Concurrency for per-contact research/drafting and other fan-out steps.
    pipeline_parallel_workers: int = Field(default=6, alias="PIPELINE_PARALLEL_WORKERS")
    tavily_parallel_requests: int = Field(default=8, alias="TAVILY_PARALLEL_REQUESTS")
    # Whole pipelines allowed at once (each one already fans out internally).
    pipeline_max_concurrent: int = Field(default=2, alias="PIPELINE_MAX_CONCURRENT")

    # --- Autopilot: prepare the best new roles end to end (drafts only) ---------
    # Picks qualified roles that have not been prepared yet and runs the full
    # pipeline on each. Nothing is ever sent or submitted; everything lands as
    # drafts for review.
    autopilot_min_score: float = Field(default=3.7, alias="AUTOPILOT_MIN_SCORE")
    # Unevaluated jobs qualify on scout relevance (0-100); evaluation then gates them.
    autopilot_min_scout_relevance: int = Field(default=70, alias="AUTOPILOT_MIN_SCOUT_RELEVANCE")
    # Explicit new-grad / early-career titles that pass the shortlist gate may sit this many
    # points below the bar: Scout's topical score undervalues them, and evaluation still runs first.
    autopilot_new_grad_relevance_slack: int = Field(default=15, alias="AUTOPILOT_NEW_GRAD_RELEVANCE_SLACK")
    autopilot_max_jobs: int = Field(default=5, alias="AUTOPILOT_MAX_JOBS")
    # After people discovery, search for university/technical recruiters and
    # Carnegie Mellon alumni at the company (3 web searches) and put them first
    # for research and drafting. Replies came from recruiters, not engineers.
    warm_contacts_enabled: bool = Field(default=True, alias="WARM_CONTACTS_ENABLED")
    # The daily routine runs that search (plus research and drafts) for up to
    # this many pursued companies not searched yet; 0 turns the step off.
    warm_contacts_daily_max: int = Field(default=5, alias="WARM_CONTACTS_DAILY_MAX")
    # After drafting, the daily routine rewrites up to this many flagged drafts
    # (too long, copied from a colleague's note), keeping a rewrite only if it
    # has fewer problems. 0 turns it off. Nothing is sent.
    draft_cleanup_daily_max: int = Field(default=20, alias="DRAFT_CLEANUP_DAILY_MAX")
    # Drafts go to this many people per role at a time, warmest first (recruiters, CMU alumni,
    # hiring managers); the next people are drafted once those drafts are sent or deleted.
    outreach_people_per_role: int = Field(default=3, alias="OUTREACH_PEOPLE_PER_ROLE")
    # The Send queue's Today list: first messages to send a day.
    outreach_daily_target: int = Field(default=10, alias="OUTREACH_DAILY_TARGET")
    # Inbox sync adds applications whose emails name the role (and match nothing already
    # tracked) by itself, as one undoable batch; role-less or look-alike ones wait for him.
    inbox_auto_add_applications: bool = Field(default=True, alias="INBOX_AUTO_ADD_APPLICATIONS")
    # When the API starts, resume (once) preparations a restart cut off in the
    # last 12 hours, from the first unfinished stage. Off: they wait for Retry.
    pipeline_auto_resume: bool = Field(default=True, alias="PIPELINE_AUTO_RESUME")
    # Each Scout run looks up this many job-board copies (Handshake placeholders,
    # LinkedIn copies) on the employer's own board or careers site, so the
    # shortlist judges the real posting. About 2-3 web searches per role; 0 = off.
    employer_search_per_run: int = Field(default=25, alias="EMPLOYER_SEARCH_PER_RUN")
    # After each Scout run, archive Discovered roles that don't fit (ruled out, 2+ years too senior,
    # off target, old weak matches) as one undoable batch. Roles with work started always stay.
    scout_auto_clean: bool = Field(default=True, alias="SCOUT_AUTO_CLEAN")
    # Give each role Scout saves a Qualify score (fit 1-5 + report; one model call, about
    # 10 s) so the Jobs list can sort by it. EVALUATE_WORKERS calls run at a time.
    scout_auto_evaluate: bool = Field(default=True, alias="SCOUT_AUTO_EVALUATE")
    # Company radar (agents/company_radar.py): each run searches the ATS sites with startup
    # titles and recent funding news for companies not yet scouted, adds their boards, and
    # promotes or pauses boards by Qualify results. About 9 Tavily searches a run.
    scout_company_radar: bool = Field(default=True, alias="SCOUT_COMPANY_RADAR")
    radar_board_queries_per_run: int = Field(default=6, alias="RADAR_BOARD_QUERIES_PER_RUN")
    radar_news_queries_per_run: int = Field(default=3, alias="RADAR_NEWS_QUERIES_PER_RUN")
    radar_max_probes: int = Field(default=25, alias="RADAR_MAX_PROBES")
    evaluate_workers: int = Field(default=6, alias="EVALUATE_WORKERS")
    autopilot_max_age_days: int = Field(default=21, alias="AUTOPILOT_MAX_AGE_DAYS")
    autopilot_after_scout: bool = Field(default=False, alias="AUTOPILOT_AFTER_SCOUT")

    def reasoning_effort_for(self, role: str) -> str | None:
        """Configured reasoning effort for an LLM role (None = provider default)."""
        raw = {
            "ingestion": self.llm_reasoning_ingestion,
            "research": self.llm_reasoning_research,
            "writing": self.llm_reasoning_writing,
            "fast": self.llm_reasoning_fast,
            "default": self.llm_reasoning_default,
        }.get(role, self.llm_reasoning_default)
        value = (raw or "").strip().lower()
        if value in ("", "default", "provider"):
            return None
        if value not in ("none", "low", "medium", "high"):
            return "low"
        return value

    @property
    def is_sqlite(self) -> bool:
        return self.database_url.startswith("sqlite")

    @property
    def vertex_configured(self) -> bool:
        return bool(self.gcp_project_id)

    @property
    def openai_configured(self) -> bool:
        return bool(self.openai_api_key)

    @property
    def fireworks_configured(self) -> bool:
        return bool(self.fireworks_api_key)

    @property
    def vertex_ready(self) -> bool:
        return self.vertex_configured and self.gcp_credentials_ready

    @property
    def llm_configured(self) -> bool:
        return self.vertex_ready or self.fireworks_configured or self.openai_configured

    def _auto_llm_provider(self) -> str:
        """Pick provider when LLM_PROVIDER=auto (Fireworks-first; Vertex deprecated)."""
        if self.fireworks_configured:
            return "fireworks"
        if self.openai_configured:
            return "openrouter" if self.using_openrouter else "openai"
        if self.vertex_ready:
            return "vertex"
        return "none"

    @property
    def resolved_llm_provider(self) -> str:
        choice = self.llm_provider_choice
        if choice == "auto":
            return self._auto_llm_provider()
        if choice not in _VALID_LLM_PROVIDERS:
            return self._auto_llm_provider()
        if choice == "vertex" and self.vertex_ready:
            return "vertex"
        if choice == "fireworks" and self.fireworks_configured:
            return "fireworks"
        if choice == "openrouter" and self.openai_configured and self.using_openrouter:
            return "openrouter"
        if choice == "openai" and self.openai_configured and not self.using_openrouter:
            return "openai"
        # Requested provider not configured — fall back
        return self._auto_llm_provider()

    def llm_configuration_hint(self) -> str:
        return (
            "No LLM configured. Set one of:\n"
            "  • Vertex: GCP_PROJECT_ID + GOOGLE_APPLICATION_CREDENTIALS\n"
            "  • Fireworks: FIREWORKS_API_KEY (see SummerRA/SED/.env)\n"
            "  • OpenRouter: OPENAI_API_KEY=sk-or-... + OPENAI_API_BASE\n"
            "  • OpenAI: OPENAI_API_KEY\n"
            "Optional: LLM_PROVIDER=auto|vertex|fireworks|openrouter|openai"
        )

    def ingestion_model_name(self) -> str:
        p = self.resolved_llm_provider
        if p == "vertex":
            return self.vertex_model_ingestion
        if p == "fireworks":
            return self.fireworks_model_ingestion
        return self.openai_model_ingestion

    def research_model_name(self) -> str:
        p = self.resolved_llm_provider
        if p == "vertex":
            return self.vertex_model_writing
        if p == "fireworks":
            return self.fireworks_model_research
        return self.openai_model_writing

    def fast_model_name(self) -> str:
        p = self.resolved_llm_provider
        if p == "fireworks":
            return self.fireworks_model_fast
        if p == "vertex":
            return self.vertex_model_ingestion
        return self.openai_model_ingestion

    def writing_model_name(self) -> str:
        p = self.resolved_llm_provider
        if p == "vertex":
            return self.vertex_model_writing
        if p == "fireworks":
            return self.fireworks_model_writing
        return self.openai_model_writing

    def default_model_name(self) -> str:
        p = self.resolved_llm_provider
        if p == "vertex":
            return self.vertex_model_default
        if p == "fireworks":
            return self.fireworks_model_default
        return self.openai_model_default

    def llm_models_summary(self) -> dict[str, str]:
        """Short model ids per pipeline role for UI and logging."""
        return {
            "provider": self.resolved_llm_provider,
            "ingestion": short_model_name(self.ingestion_model_name()),
            "research": short_model_name(self.research_model_name()),
            "writing": short_model_name(self.writing_model_name()),
            "fast": short_model_name(self.fast_model_name()),
            "default": short_model_name(self.default_model_name()),
        }

    @property
    def is_openrouter_key(self) -> bool:
        return bool(self.openai_api_key and self.openai_api_key.startswith("sk-or-"))

    @property
    def using_openrouter(self) -> bool:
        if self.openai_api_base and "openrouter.ai" in self.openai_api_base:
            return True
        return self.is_openrouter_key

    @property
    def resolved_openai_api_base(self) -> str | None:
        if self.openai_api_base:
            return self.openai_api_base.rstrip("/")
        if self.is_openrouter_key:
            return OPENROUTER_API_BASE
        return None

    def resolve_openai_model(self, model_name: str) -> str:
        """Map plain OpenAI model IDs to OpenRouter slugs when needed."""
        if not self.using_openrouter:
            return model_name
        if "/" in model_name or model_name.startswith("openrouter"):
            return model_name
        if model_name in _OPENAI_BUILTIN_MODELS:
            return "openrouter/free"
        return model_name

    def resolve_fireworks_model(self, model_name: str) -> str:
        """Expand short ids and remap models that are not serverless-ready."""
        name = (model_name or "").strip()
        if not name:
            return self.fireworks_model_fast
        # Retired / undeployed ids → current serverless replacements.
        remaps = {
            "glm-5p2": "accounts/fireworks/models/glm-5p3",
            "accounts/fireworks/models/glm-5p2": "accounts/fireworks/models/glm-5p3",
            "deepseek-v4-flash": "accounts/fireworks/models/deepseek-v4p1-flash",
            "accounts/fireworks/models/deepseek-v4-flash": "accounts/fireworks/models/deepseek-v4p1-flash",
            "deepseek-v4-flash-0731": "accounts/fireworks/models/deepseek-v4p1-flash",
            "accounts/fireworks/models/deepseek-v4-flash-0731": "accounts/fireworks/models/deepseek-v4p1-flash",
            "deepseek-v4-pro": "accounts/fireworks/models/deepseek-v4p1-flash",
            "accounts/fireworks/models/deepseek-v4-pro": "accounts/fireworks/models/deepseek-v4p1-flash",
        }
        if name in remaps:
            return remaps[name]
        if name.startswith("accounts/"):
            return name
        if "/" not in name:
            return f"accounts/fireworks/models/{name}"
        return name

    @property
    def llm_provider(self) -> str:
        return self.resolved_llm_provider

    @property
    def gcp_credentials_ready(self) -> bool:
        if self.google_application_credentials:
            return Path(self.google_application_credentials).is_file()
        return bool(os.environ.get("GOOGLE_APPLICATION_CREDENTIALS"))

    def apply_gcp_credentials(self) -> None:
        """Ensure Google client libraries see credentials from .env."""
        if self.google_application_credentials:
            os.environ["GOOGLE_APPLICATION_CREDENTIALS"] = self.google_application_credentials
        if self.gcp_project_id:
            os.environ.setdefault("GOOGLE_CLOUD_PROJECT", self.gcp_project_id)
        os.environ.setdefault("GOOGLE_CLOUD_LOCATION", self.gcp_location)
        os.environ.setdefault("GOOGLE_GENAI_USE_VERTEXAI", "true")

    def masked_database_url(self) -> str:
        if "@" in self.database_url:
            return self.database_url.split("@", 1)[-1]
        return self.database_url

    def candidate_resume_paths_list(self) -> list[Path]:
        """Parse comma/semicolon-separated paths; directories expand to *.pdf files."""
        raw = (self.candidate_resume_paths or "").strip()
        if not raw:
            return []
        separator = ";" if ";" in raw and raw.count(",") == 0 else ","
        resolved: list[Path] = []
        for part in raw.split(separator):
            p = part.strip().strip('"').strip("'")
            if not p:
                continue
            path = Path(p).expanduser()
            if not path.is_absolute():
                path = (_REPO_ROOT / path).resolve()
            if path.is_dir():
                resolved.extend(sorted(path.glob("*.pdf")))
            elif path.is_file():
                resolved.append(path)
            else:
                resolved.append(path)  # keep for warning downstream
        return resolved

    def pipeline_resume_labels_list(self) -> list[str]:
        """Labels to analyze by default in the pipeline Apply stage."""
        raw = (self.pipeline_resume_labels or "").strip()
        if not raw:
            return []
        separator = ";" if ";" in raw and raw.count(",") == 0 else ","
        return [part.strip().strip('"').strip("'") for part in raw.split(separator) if part.strip()]

    def resolve_pipeline_resume_labels(self, available: list[str]) -> list[str]:
        """Intersect PIPELINE_RESUME_LABELS with configured resumes.

        Empty config → all available. No matches → all available (safe fallback).
        """
        avail = [a for a in available if a]
        if not avail:
            return []
        wanted = self.pipeline_resume_labels_list()
        if not wanted:
            return list(avail)
        by_lower = {a.lower(): a for a in avail}
        out: list[str] = []
        seen: set[str] = set()
        for want in wanted:
            key = want.lower()
            match = by_lower.get(key)
            if match is None:
                for a in avail:
                    al = a.lower()
                    if al.endswith(key) or key in al:
                        match = a
                        break
            if match and match not in seen:
                seen.add(match)
                out.append(match)
        return out or list(avail)

    def candidate_evidence_paths_list(self) -> list[Path]:
        """Allowlisted folders/files for Path A (Canvas exports, research notes, etc.)."""
        raw = (self.candidate_evidence_paths or "").strip()
        if not raw:
            return []
        separator = ";" if ";" in raw and raw.count(",") == 0 else ","
        out: list[Path] = []
        for part in raw.split(separator):
            p = part.strip().strip('"').strip("'")
            if not p:
                continue
            path = Path(p).expanduser()
            if not path.is_absolute():
                path = (_REPO_ROOT / path).resolve()
            out.append(path)
        return out

    def candidate_project_repos_list(self) -> list[str]:
        raw = (self.candidate_project_repos or "").strip()
        if not raw:
            return []
        return [p.strip() for p in raw.split(",") if p.strip()]

    def scout_target_families_set(self) -> frozenset[str]:
        raw = (self.scout_target_families or "").strip()
        if not raw:
            return frozenset({"ml", "ai_security", "cybersecurity", "swe"})
        return frozenset(p.strip().lower() for p in raw.split(",") if p.strip())

    def scout_search_terms_list(self) -> list[str]:
        raw = (self.scout_search_terms or "").strip()
        if not raw:
            return []
        return [p.strip() for p in raw.replace(";", ",").split(",") if p.strip()]

    def salary_target_display(self) -> str:
        if (self.candidate_salary_target or "").strip():
            return self.candidate_salary_target.strip()
        lo, hi = self.candidate_salary_min, self.candidate_salary_max
        if lo and hi:
            return f"${lo // 1000}K-{hi // 1000}K"
        if lo:
            return f"${lo // 1000}K+"
        if hi:
            return f"up to ${hi // 1000}K"
        return ""


def get_settings() -> Settings:
    return _settings_cache.get()


def clear_settings_cache() -> None:
    """Force reload of .env on next get_settings() call."""
    _settings_cache.clear()


get_settings.cache_clear = clear_settings_cache  # type: ignore[attr-defined]
