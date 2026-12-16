import type { VisaSummary } from "@/lib/visa";

export type ResumeAnalysis = {
  resume_label?: string;
  match_score?: number;
  summary?: string;
  strengths?: string[];
  gaps?: string[];
  missing_keywords?: string[];
  ats_risks?: string[];
  recommended_resume?: string | null;
};

export type ApplyResumePack = {
  generated_at?: string;
  company?: string;
  role?: string;
  file_stem?: string;
  template?: string;
  strongest?: {
    resume_label?: string;
    match_score?: number;
    summary?: string;
    gaps?: string[];
    missing_keywords?: string[];
    source?: string;
    path?: string | null;
    text_preview?: string;
  };
  updated?: {
    match_score?: number;
    summary?: string;
    html_path?: string | null;
    pdf_path?: string | null;
    download_name?: string;
    keywords_applied?: string[];
    text_preview?: string;
  };
  delta?: {
    reformulations?: { find: string; replace: string; reason?: string; keyword?: string }[];
    cannot_add?: string[];
    already_covered?: string[];
    jd_keywords?: string[];
    section_hints?: string[];
    warnings?: string[];
  };
  warnings?: string[];
  evidence_sources?: string[];
  evaluation_rounds?: Array<{
    round?: number;
    coach_score?: number;
    critic_score?: number;
    yoe_penalty_detected?: boolean;
    reframe_suggestions?: string[];
  }>;
  green_target?: number;
  method?: string;
  early_career_mode?: boolean;
  deep_tailor?: {
    status?: "pending" | "ready" | string;
    requested_at?: string;
    completed_at?: string;
    brief_path?: string;
    notes?: string | null;
    instructions?: string;
  } | null;
  cursor_rewrite?: {
    status?: "pending" | "running" | "done" | "error" | string;
    method?: string;
    updated_at?: string;
    error?: string;
  };
};

/** Liveness from career-ops bridge (job.raw_payload.liveness). */
export type LivenessPayload = {
  status?: "active" | "expired" | "uncertain" | string;
  checked_at?: string | null;
  results?: {
    url?: string;
    result?: string;
    reason?: string;
    code?: string;
    via?: string;
  }[];
  source?: string;
  reason?: string;
  error?: string;
};

/** Machine Summary subset used by Qualify UI. */
export type MachineSummary = {
  company?: string;
  role?: string;
  score?: number | null;
  legitimacy_tier?: string;
  archetype?: string;
  final_decision?: string;
  hard_stops?: string[];
  soft_gaps?: string[];
  top_strengths?: string[];
  risk_level?: string;
  confidence?: string;
  next_action?: string;
  work_auth?: string;
  discard_reasons?: string[];
  advertised_comp?: string;
};

/** Evaluation from OpenRole qualify (job.raw_payload.evaluation). */
export type EvaluationPayload = {
  score?: number | null;
  triage?: string | null;
  legitimacy_tier?: string | null;
  work_auth?: string | null;
  hard_stops?: string[];
  machine_summary?: MachineSummary | null;
  report_markdown?: string | null;
  evaluated_at?: string | null;
  source?: string;
  error?: string | null;
};

/** Interview prep pack (job.raw_payload.interview_prep). */
export type InterviewPrepPayload = {
  company?: string;
  role?: string;
  process_overview?: string;
  audience_map?: string[];
  likely_questions?: {
    audience?: string;
    question?: string;
    tag?: string;
    answer_angle?: string;
  }[];
  star_mapping?: {
    audience?: string;
    topic?: string;
    story_title?: string;
    fit?: string;
    gap_note?: string;
    cv_anchor?: string;
  }[];
  gaps_to_address?: string[];
  markdown?: string;
  markdown_path?: string | null;
  generated_at?: string | null;
  source?: string;
};

export type FollowupItem = {
  id: string;
  kind?: string;
  channel?: string;
  due_at: string;
  subject?: string;
  body?: string;
  status?: string;
  sequence?: number;
  notes?: string;
  drafted_at?: string | null;
  /** Prefills Gmail compose — you press Send yourself. */
  gmail_compose_url?: string | null;
};

/** Follow-up cadence drafts (job.raw_payload.followups) — never auto-sent. */
export type FollowupsPayload = {
  items?: FollowupItem[];
  /** Present on slim GET /api/jobs list payloads (full `items` only on detail). */
  item_count?: number;
  cadence?: Record<string, number>;
  tracker_status?: string;
  applied_date?: string | null;
  seeded_at?: string | null;
  source?: string;
};

export type ShortlistAssessment = {
  status: "shortlist" | "stretch" | "needs_evidence" | "ineligible";
  evidence: {
    kind: string;
    reason: string;
    quote: string;
    status: ShortlistAssessment["status"];
  }[];
};

export type Job = {
  id: string;
  title: string;
  company: string | null;
  company_id: string | null;
  company_domain: string | null;
  locations: string[];
  description: string | null;
  source_url: string | null;
  apply_url?: string | null;
  status: string;
  status_label: string;
  scout_score: number | null;
  /** Why the fit model scored this role as it did (config/scout_fit.yml). */
  fit_reasons?: string[];
  shortlist?: ShortlistAssessment;
  shortlist_status?: ShortlistAssessment["status"];
  fit_reject_reason?: string | null;
  /** The source gave no real description (fit is title-only). */
  jd_missing?: boolean;
  jd_recovered_from?: string | null;
  scout_source: string | null;
  visa?: VisaSummary | null;
  resume_score: number | null;
  resume_label?: string | null;
  resume_analyses?: Record<string, ResumeAnalysis> | null;
  resume_skills: number | null;
  resume_experience: number | null;
  resume_culture: number | null;
  created_at: string | null;
  /** When the employer originally posted the role (if known). */
  posted_at?: string | null;
  resume_report?: Record<string, unknown> | null;
  liveness?: LivenessPayload | null;
  evaluation?: EvaluationPayload | null;
  interview_prep?: InterviewPrepPayload | null;
  followups?: FollowupsPayload | null;
  documents?: {
    tailored_pdf_path?: string | null;
    html_path?: string | null;
    html_via?: string | null;
    cover_letter_path?: string | null;
    cover_letter_text?: string | null;
    skill_gap?: Record<string, unknown>;
    keyword_coverage?: Record<string, unknown>;
    generated_at?: string | null;
    source?: string;
    apply_file_stem?: string | null;
    apply_resume_ready?: boolean;
  } | null;
  apply_resume?: ApplyResumePack | null;
  ats?: {
    vendor?: string | null;
    apply_url?: string | null;
    manual_apply_url?: string | null;
    board_url?: string | null;
    resolution_source?: string | null;
    confidence?: string | null;
  } | null;
  /** Live-scraped ATS form (Ashby/Greenhouse) — questions for drafting. */
  application_form?: {
    scraped_at?: string;
    url?: string;
    questions?: string[];
    question_count?: number;
    fields?: { id?: string; type?: string; label?: string; options?: string[] }[];
  } | null;
  application_package?: {
    error?: string;
    ready?: boolean;
    finished_at?: string;
  } | null;
  /** Full draft object on detail; list endpoint may send `true` when present. */
  application_draft?:
    | {
        answers?: {
          question?: string;
          answer?: string;
          notes?: string | null;
          star_story_id?: string | null;
          star_score?: number | null;
        }[];
        tone_notes?: string | null;
        knockout_warnings?: {
          category?: string;
          severity?: string;
          message?: string;
          text?: string;
          hard_block?: boolean;
        }[];
        created_at?: string | null;
        updated_at?: string | null;
        [key: string]: unknown;
      }
    | boolean
    | null;
  /** Present on list endpoint enrichment. */
  pipeline?: PipelineState;
  /** Role detail only. */
  readiness?: RoleReadiness;
  /** Jobs list only: something here needs the user. */
  attention?: "submit_unconfirmed" | "prep_failed" | "paused" | null;
  pipeline_attempt?: {
    id?: string;
    status: string;
    step: string;
    node?: string;
    started_at: string;
    finished_at?: string;
    can_retry?: boolean;
  } | null;
  contact_count?: number;
  draft_count?: number;
  /** Email outreach marked sent (People / Network). */
  sent_email_count?: number;
  application_review?: {
    state: "recent" | "follow_up" | "dormant" | "closed" | "rejected" | "unknown" | "check_posting" | "active";
    label: string;
    reason: string;
    days: number | null;
    applied_on: string | null;
    source: string | null;
    paused: boolean;
  };
  recommended_contact?: { contact_id: string; name: string; channel: "email" | "linkedin"; reason: string } | null;
  outreach_sent?: boolean;
  /** Analytics pipeline board column. */
  kanban_column?: string;
  /** Sort/filter signals derived at serialize time (no extra LLM). */
  rank?: {
    comp_min_usd?: number | null;
    comp_max_usd?: number | null;
    comp_label?: string | null;
    apply_deadline?: string | null;
    next_followup_due?: string | null;
    posted_at?: string | null;
    age_days?: number | null;
    date_confidence?: "confirmed" | "unknown" | string;
    date_unknown?: boolean;
    repost_count?: number | null;
    grad_years?: number[];
    new_grad_friendly?: boolean;
    relevance?: number | null;
    company_tier?: number;
    company_tier_label?: string;
    /** Scout target group: forbes_30u30, startup, fortune, extra. */
    company_group?: string | null;
    /** Forbes 30 Under 30 cut or the other-startups list. */
    startup_target?: boolean;
  } | null;
};

export type Contact = {
  id: string;
  full_name: string;
  title: string | null;
  email: string | null;
  email_ai_guess?: string | null;
  careershift_email?: string | null;
  careershift_email_fetched?: boolean;
  careershift_email_manual?: boolean;
  /** When true, Cursor may send the email draft for this contact. Default off. */
  send_email_enabled?: boolean;
  linkedin_url: string | null;
  location: string | null;
  has_research: boolean;
  research_hook: string | null;
  research_brief: Record<string, unknown> | null;
  tier: string | null;
  is_cmu_alumni?: boolean;
  employment_status?: string | null;
  employment_reason?: string | null;
  email_ai_generated?: boolean;
  job_id?: string | null;
  job_title?: string | null;
  shared_jobs?: { id: string; title: string; outreach_sent?: boolean }[];
  sibling_contact_ids?: string[];
  linked_job_count?: number;
};

export type OutreachDraft = {
  id: string;
  contact_id: string;
  contact_name: string | null;
  contact_title: string | null;
  channel: string;
  subject: string | null;
  body: string;
  status: string;
  ai_generated?: boolean;
  generator?: string;
  job_id?: string;
  job_title?: string;
  /** Voice check failed or research was low-confidence — read before sending. */
  needs_review?: boolean;
  voice_issues?: string[];
  low_confidence_research?: boolean;
  kind?: "cold" | "followup" | string;
};

export type DashboardNextAction = {
  kind: string;
  priority?: number;
  job_id: string;
  company?: string | null;
  title?: string | null;
  label: string;
  detail: string;
  cta: string;
  href: string;
  due_at?: string | null;
  step?: string | null;
};

export type DashboardStats = {
  total_jobs: number;
  jobs_by_status: Record<string, number>;
  scout_jobs: number;
  pending_outreach: number;
  total_contacts: number;
  companies_total: number;
  next_actions?: DashboardNextAction[];
};

export type NetworkCompany = {
  company_id: string;
  company_name: string;
  company_domain: string | null;
  jobs: { id: string; title: string; status: string }[];
  contacts: Contact[];
  drafts: OutreachDraft[];
};

export type NetworkResponse = {
  companies: NetworkCompany[];
  total_companies: number;
  total_roles: number;
  total_contacts: number;
  total_drafts: number;
  cmu_alumni_count: number;
};

export type SettingsResponse = {
  app_env: string;
  llm_provider: string;
  llm_models: {
    provider: string;
    ingestion: string;
    research: string;
    writing: string;
    fast: string;
    default: string;
  };
  integrations: { key: string; name: string; ok: boolean }[];
  careershift_daemon?: {
    mode: string;
    running: boolean;
    pid?: number | null;
    socket?: string;
    logged_in?: boolean;
    headless?: boolean;
    searches?: number;
    idle_s?: number;
  };
  handshake_daemon?: {
    mode: string;
    running: boolean;
    pid?: number | null;
    socket?: string;
    headless?: boolean;
    calls?: number;
    idle_s?: number;
  };
  browser_daemon_on_demand?: boolean;
  profile: Record<string, unknown>;
  career_ops_bridge?: {
    configured?: boolean;
    career_ops_root?: string | null;
    scout_include_career_ops?: boolean;
    scout_max_age_days?: number;
    scout_join_window?: string;
    version?: {
      local?: string | null;
      remote?: string | null;
      status?: string;
      changelog?: string | null;
    };
  };
  usage: {
    services: { key: string; calls: number; est_cost_usd: number; rate_usd: number }[];
    total_est_cost_usd: number;
    activity_lines_scanned?: number;
    event_count?: number;
    /** Spend in the last 30 days (all tracked calls). */
    last_30_days_usd?: number;
    /** First tracked call (ISO). */
    since?: string | null;
    by_job?: {
      job_id: string;
      job_title?: string;
      company?: string;
      total_cost_usd: number;
      total_calls: number;
      steps: Record<string, number>;
      services: Record<string, number>;
    }[];
    recent?: {
      service: string;
      calls: number;
      est_cost_usd: number;
      job_id?: string;
      company?: string;
      pipeline_step?: string;
      detail?: string;
      created_at?: string;
    }[];
  };
};

export type PipelineState = Record<string, "done" | "pending" | "review">;

/** Where a role is and what blocks it (server: agents/readiness.py). */
export type RoleReadiness = {
  stage:
    | "found"
    | "qualified"
    | "dealbreaker"
    | "closed"
    | "preparing"
    | "paused"
    | "needs_attention"
    | "ready"
    | "submit_unconfirmed"
    | "applied"
    | "archived";
  label: string;
  next: string;
  blockers: string[];
  dealbreakers: string[];
  dealbreaker_override: boolean;
  resume: "done" | "needs_review" | "missing";
  application: "done" | "failed" | "missing";
  application_error: string | null;
  open_questions: number;
  submission: { state: "unconfirmed" | "confirmed"; at?: string; note?: string; url?: string } | null;
};

export type AppNotification = {
  id: number;
  kind: string;
  level: "ok" | "info" | "warn" | "err";
  title: string;
  body: string | null;
  job_id: string | null;
  link: string | null;
  created_at: string | null;
  read: boolean;
};

export type ActivityLine = {
  id: number;
  time: string;
  ago: string;
  message: string;
  level: string;
  icon: string;
  /** Company name for multi-pipeline Live Activity tags */
  company?: string | null;
  /** Role / job title */
  role?: string | null;
  /** Pipeline step label when known */
  step?: string | null;
  job_id?: string | null;
};

export type JobDetail = {
  job: Job;
  contacts: Contact[];
  drafts: OutreachDraft[];
  draft_count: number;
  pipeline: PipelineState;
  company_jobs?: { id: string; title: string; status: string }[];
};
