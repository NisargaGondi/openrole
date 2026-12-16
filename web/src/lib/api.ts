const API = process.env.NEXT_PUBLIC_API_URL ?? "http://127.0.0.1:8000";

export type QueueDraft = {
  id: string;
  channel: "email" | "linkedin";
  contact_id: string;
  contact_name: string | null;
  contact_title: string | null;
  to: string;
  email_guessed: boolean;
  subject: string | null;
  body: string;
  needs_review: boolean;
  legacy_template?: boolean;
  low_confidence_research?: boolean;
  voice_issues: string[];
  compose_url: string | null;
  linkedin_url: string | null;
  /** Who this is, warmest first: CMU alum, recruiter, hiring manager, executive, engineer. */
  warmth?: string;
  warmth_rank?: number;
};

export type TopPick = {
  draft_id: string;
  job_id: string;
  company: string | null;
  title: string | null;
  contact_name: string | null;
  contact_title: string | null;
  channel: "email" | "linkedin";
  warmth: string;
  employment_evidence?: string;
  reason?: string;
};

export type QueueJob = {
  job_id: string;
  title: string | null;
  company: string | null;
  rank: number;
  status: string;
  drafts: QueueDraft[];
};

export type OutreachQueue = {
  jobs: QueueJob[];
  top_picks?: TopPick[];
  /** First messages to send today, and how many were marked sent today. */
  today?: { target: number; sent: number };
  draft_count: number;
  total_jobs?: number;
  hidden: { no_address: number; already_contacted: number; not_at_company?: number; undeliverable?: number };
};

export type OutreachOutcomes = {
  window_days: number;
  channels: Record<"email" | "linkedin", {
    sent: number;
    replies: number;
    bounces: number;
    confirmed_by_gmail: number;
    undated: number;
  }>;
  by_warmth?: { warmth: string; rank: number; people: number; replied: number }[];
};

export type ApiHealth = {
  ok: boolean;
  features?: string[];
  build?: {
    started_at: string;
    pid: number;
    git: string | null;
    stale: boolean;
    changed_files: string[];
    changed_count: number;
    changed_at: string | null;
  };
};

export type FollowupDue = {
  type: "application" | "nudge" | "reply";
  key: string;
  job_id: string;
  item_id?: string;
  outreach_id?: string;
  draft_id?: string | null;
  company: string | null;
  title: string | null;
  job_status: string;
  kind: string | null;
  channel: string;
  due_at: string;
  days_overdue: number;
  sent_on?: string;
  replied_on?: string;
  reply_snippet?: string;
  subject: string;
  body: string;
  legacy_template: boolean;
  contact_id: string | null;
  contact_name: string | null;
  contact_title: string | null;
  to: string;
  replying_to: string | null;
  compose_url: string | null;
};

export type LegacyRewrite = {
  running: boolean;
  total?: number;
  done?: number;
  failed?: number;
  drafts?: number;
  remaining?: number;
  errors?: string[];
  finished_at?: string | null;
};

export type InboxItem = {
  contact?: string;
  company?: string;
  title?: string;
  change?: string;
  kind?: string;
  email_role?: string | null;
  email?: string;
  from?: string;
  subject?: string;
  at?: string;
};

export type InboxSyncResult = {
  accounts: string[];
  replies: InboxItem[];
  bounces: InboxItem[];
  linkedin_accepted: InboxItem[];
  status_changes: InboxItem[];
  possible: InboxItem[];
  unmatched: InboxItem[];
  sent_dates_backfilled: number;
  drafts_found_sent: number;
  error?: string;
};

export type DailyStep = {
  ok: boolean;
  seconds?: number;
  error?: string;
  skipped?: string;
  [key: string]: unknown;
};
export type DailyRole = {
  job_id: string;
  company: string | null;
  title: string | null;
  eval_score: number | null;
  scout_relevance: number | null;
  new: boolean;
};
export type DailyDigest = {
  run_id: string;
  trigger: string;
  started_at: string;
  finished_at?: string;
  status: "running" | "done" | "partial" | "timed_out";
  headline?: string;
  steps: {
    scout?: DailyStep & { discovered?: number; new_roles?: number; error_count?: number; errors?: string[] };
    inbox?: DailyStep & {
      applied?: boolean;
      reply_count?: number;
      status_change_count?: number;
      untracked_count?: number;
      replies?: InboxItem[];
      status_changes?: InboxItem[];
      possible?: InboxItem[];
      bounces?: number;
    };
    ready?: DailyStep & {
      count?: number;
      new_count?: number;
      held_count?: number;
      roles?: DailyRole[];
      /** Roles in Ready to apply (tailored resume + drafted answers). */
      ready_to_apply?: number;
    };
    interviews?: DailyStep & {
      prepared?: { job_id: string; company: string | null; title: string | null; stage: string; next_stage?: string }[];
      pending?: number;
      errors?: string[];
    };
    network?: DailyStep & {
      companies?: number;
      warm_added?: number;
      warm_drafted?: number;
      warm_people?: { company: string; name: string; why: string }[];
      rechecked?: number;
      departed?: number;
      drafts_fixed?: number;
      drafts_still_flagged?: number;
    };
    followups?: DailyStep & {
      due_count?: number;
      upcoming_count?: number;
      lapsed?: number;
      due?: { type?: string; company?: string; title?: string; contact_name?: string; due_at?: string; days_overdue?: number }[];
    };
  };
};
export type DailyStatus = {
  latest: DailyDigest | null;
  history: Pick<DailyDigest, "run_id" | "started_at" | "finished_at" | "status" | "headline" | "trigger">[];
  schedule: { installed: boolean; time: string | null };
  inbox_apply: boolean;
  running: boolean;
  error: string | null;
};

export type InboxStatus = {
  client_configured: boolean;
  connected: { label: string; email: string }[];
  last_sync_at: string | null;
  last_result: Record<string, number | string | boolean | string[]> | null;
  running: boolean;
  started_at: string | null;
  result: InboxSyncResult | null;
  error: string | null;
  account_errors?: { account: string; error: string }[];
  untracked?: UntrackedApplication[];
  /** The last batch of applications the sync added by itself (emails that name the role). */
  auto_added?: {
    batch: string;
    at: string;
    jobs: { job_id: string; company: string; title: string; status: string }[];
    undone_at?: string;
  } | null;
};
export type UntrackedApplication = {
  key: string;
  company: string;
  company_id: string | null;
  role: string | null;
  status: "applied" | "assessment" | "interviewing" | "rejected";
  first_at: string;
  last_at: string;
  emails: { message_id: string; kind: string; at: string; subject: string }[];
};

export type FollowupsDue = {
  due: FollowupDue[];
  upcoming: FollowupDue[];
  lapsed: number;
  window_days: number;
  today: string;
};

export type AutopilotCandidate = {
  job_id: string;
  company: string | null;
  title: string | null;
  eval_score: number | null;
  scout_relevance: number | null;
  reason: string;
  shortlist?: import("./types").ShortlistAssessment;
};

export type AutopilotStatus = {
  candidates: AutopilotCandidate[];
  held?: AutopilotCandidate[];
  held_count?: number;
  active_runs: { job_id: string; company?: string; role?: string; phase?: string }[];
  settings: {
    min_score: number;
    min_scout_relevance: number;
    max_jobs: number;
    max_concurrent: number;
    after_scout: boolean;
  };
};

export type AutopilotRunResult = {
  queued: AutopilotCandidate[];
  already_running: string[];
  max_concurrent: number;
  min_score: number;
};

type ApplyKnockoutWarning = {
  category: string;
  severity?: string;
  message: string;
  text?: string;
  hard_block?: boolean;
};

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let res: Response;
  try {
    res = await fetch(`${API}${path}`, {
      ...init,
      headers: { "Content-Type": "application/json", ...init?.headers },
      cache: "no-store",
    });
  } catch (e) {
    const msg = e instanceof Error ? e.message : String(e);
    throw new Error(
      msg.includes("Failed to fetch")
        ? `Network error calling ${path} — is the API running on ${API}? (${msg})`
        : msg,
    );
  }
  if (!res.ok) {
    const err = await res.text();
    let detail = err || res.statusText;
    try {
      const j = JSON.parse(err) as { detail?: unknown };
      if (typeof j.detail === "string") detail = j.detail;
      else if (Array.isArray(j.detail)) detail = JSON.stringify(j.detail);
    } catch {
      /* plain text */
    }
    throw new Error(detail);
  }
  return res.json() as Promise<T>;
}

/** Playwright scrape/fill can take 1–3 min (live fill up to ~10 min). */
async function requestBrowser<T>(path: string, init?: RequestInit): Promise<T> {
  const timeoutMs = 12 * 60 * 1000;
  const signal =
    typeof AbortSignal !== "undefined" && "timeout" in AbortSignal
      ? AbortSignal.timeout(timeoutMs)
      : undefined;
  try {
    return await request<T>(path, { ...init, signal });
  } catch (e) {
    const msg = e instanceof Error ? e.message : String(e);
    if (msg.includes("TimeoutError") || msg.includes("aborted")) {
      throw new Error(
        `Request timed out calling ${path} — browser automation may still be running on the server. Check Live Activity and retry.`,
      );
    }
    throw e;
  }
}

export const JOB_STATUSES = [
  { value: "discovered", label: "Discovered" },
  { value: "reviewing", label: "Ready to apply" },
  { value: "applied", label: "Applied" },
  { value: "assessment", label: "Assessment" },
  { value: "interviewing", label: "Interviewing" },
  { value: "waitlist", label: "Waitlist" },
  { value: "offer", label: "Offer" },
  { value: "rejected", label: "Rejected" },
  { value: "archived", label: "Archived" },
] as const;

/** Jobs tab pipeline-stage filter — matches Analytics kanban columns. */
export { JOB_PIPELINE_FILTERS as JOB_LIST_STATUS_FILTERS } from "./kanban";

export const api = {
  health: () => request<ApiHealth>("/api/health"),
  restartApi: () => request<{ restarting: boolean; interrupted: string[] }>("/api/admin/restart", { method: "POST" }),
  jobs: () => request<{ jobs: import("./types").Job[] }>("/api/jobs?limit=2000"),
  job: (id: string) => request<import("./types").JobDetail>(`/api/jobs/${id}`),
  ingest: (body: { job_url?: string; job_text?: string }) =>
    request<{ job_id: string }>("/api/jobs/ingest", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  updateJobStatus: (id: string, status: string) =>
    request<{ job: import("./types").Job }>(`/api/jobs/${id}/status`, {
      method: "PATCH",
      body: JSON.stringify({ status }),
    }),
  resolveSubmission: (id: string, outcome: "applied" | "not_submitted") =>
    request<{ job: import("./types").Job }>(`/api/jobs/${id}/submission`, {
      method: "POST",
      body: JSON.stringify({ outcome }),
    }),
  notifications: (limit = 30) =>
    request<{ items: import("./types").AppNotification[]; unread: number }>(`/api/notifications?limit=${limit}`),
  markNotificationsRead: (uptoId?: number) =>
    request<{ marked: number }>("/api/notifications/read", {
      method: "POST",
      body: JSON.stringify({ upto_id: uptoId ?? null }),
    }),
  updateJobKanbanColumn: (id: string, column: string) =>
    request<{ job: import("./types").Job }>(`/api/jobs/${id}/kanban`, {
      method: "PATCH",
      body: JSON.stringify({ column }),
    }),
  deleteJob: (id: string) =>
    request<{ deleted: boolean }>(`/api/jobs/${id}`, { method: "DELETE" }),
  archiveStaleJobs: (maxAgeDays?: number) =>
    request<{ archived: number; skipped_unknown_date?: number; max_age_days?: number }>(
      "/api/jobs/hygiene/stale",
      {
        method: "POST",
        body: JSON.stringify(maxAgeDays != null ? { max_age_days: maxAgeDays } : {}),
      },
    ),
  runPipeline: (id: string, body: Record<string, unknown>) =>
    request<{ contact_count: number; drafts: number }>(`/api/jobs/${id}/pipeline`, {
      method: "POST",
      body: JSON.stringify(body),
    }),
  cancelPipeline: (id: string) =>
    request<{ cancelled: boolean }>(`/api/jobs/${id}/pipeline/cancel`, { method: "POST" }),
  scoutResumes: () => request<{ resumes: { label: string; is_default?: boolean; pipeline_default?: boolean }[] }>("/api/scout/resumes"),
  scoutContext: (resumeLabel?: string) =>
    request<{
      resume_label: string | null;
      search_terms: string[];
      focus_summary: string;
      profile_sources: string[];
      warnings: string[];
      location_default: string;
      roles_path?: string | null;
      title_positive?: string[];
      title_negative?: string[];
    }>(
      resumeLabel
        ? `/api/scout/context?resume_label=${encodeURIComponent(resumeLabel)}`
        : "/api/scout/context",
    ),
  scoutRun: (body: Record<string, unknown>) =>
    request<{ report: Record<string, unknown> }>("/api/scout/run", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  scoutCareerOpsPreview: () =>
    request<{
      configured: boolean;
      count: number;
      hits: { url: string; company: string; title: string; source?: string }[];
      notes: string[];
      include_by_default?: boolean;
      max_merge?: number;
    }>("/api/scout/career-ops/preview"),
  scoutCareerOpsImport: (body: {
    resume_label?: string;
    min_score?: number;
    max_hits?: number | null;
    invoke_scan?: boolean;
    dry_run?: boolean;
  }) =>
    request<{
      ok: boolean;
      considered: number;
      ingested_new: number;
      updated_existing: number;
      skipped_known: number;
      skipped_low_score?: number;
      skipped_listing?: number;
      skipped_no_description?: number;
      skipped_role_mismatch?: number;
      dry_run?: boolean;
      notes?: string[];
      samples?: Record<string, unknown>[];
      error?: string;
    }>("/api/scout/career-ops/import", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  scoutHistory: () => request<{ runs: Record<string, unknown>[] }>("/api/scout/history"),
  scoutTargets: () =>
    request<{
      targets: {
        id: string;
        name: string;
        domain: string | null;
        tier: string | null;
        has_ats: boolean;
        last_scouted_at?: string | null;
        last_tavily_scouted_at?: string | null;
      }[];
      count: number;
    }>("/api/scout/targets"),
  dashboard: () =>
    request<{ stats: import("./types").DashboardStats; last_scout: Record<string, unknown> | null }>(
      "/api/dashboard",
    ),
  network: () => request<import("./types").NetworkResponse>("/api/network"),
  settings: () => request<import("./types").SettingsResponse>("/api/settings"),
  activity: (limit = 60) => request<{ lines: import("./types").ActivityLine[] }>(`/api/activity?limit=${limit}`),
  clearActivity: () => request<{ cleared: boolean }>("/api/activity", { method: "DELETE" }),
  outreachQueue: (limit = 40) => request<OutreachQueue>(`/api/outreach/queue?limit_jobs=${limit}`),
  outreachOutcomes: () => request<OutreachOutcomes>("/api/outreach/outcomes"),
  editOutreach: (id: string, body: { subject?: string | null; body: string }) =>
    request<{ id: string; subject: string | null; body: string }>(`/api/outreach/${id}`, {
      method: "PATCH",
      body: JSON.stringify(body),
    }),
  rewriteOutreach: (id: string) =>
    request<{
      email?: { subject?: string | null; body?: string };
      linkedin?: { body?: string };
      lint: Record<string, string[]>;
      low_confidence_research?: boolean;
    }>(`/api/outreach/${id}/rewrite`, { method: "POST" }),
  inboxStatus: () => request<InboxStatus>("/api/inbox/status"),
  syncInbox: () => request<InboxStatus>("/api/inbox/sync", { method: "POST" }),
  undoInboxAutoAdd: (batch: string) =>
    request<{ removed: number; kept: number; status: InboxStatus }>("/api/inbox/auto-added/undo", {
      method: "POST",
      body: JSON.stringify({ batch }),
    }),
  importInbox: (keys: string[] | null) =>
    request<{ created: { job_id: string; company: string; title: string; status: string }[]; remaining: number; status: InboxStatus }>(
      "/api/inbox/import",
      { method: "POST", body: JSON.stringify(keys === null ? { all: true } : { keys }) },
    ),
  daily: () => request<DailyStatus>("/api/daily"),
  runDaily: (skipScout = false) =>
    request<DailyStatus>(`/api/daily/run${skipScout ? "?skip_scout=true" : ""}`, { method: "POST" }),
  legacyRewriteStatus: () => request<LegacyRewrite>("/api/outreach/rewrite-legacy"),
  startLegacyRewrite: () => request<LegacyRewrite>("/api/outreach/rewrite-legacy", { method: "POST" }),
  followupsDue: () => request<FollowupsDue>("/api/followups/due"),
  writeDueFollowup: (row: FollowupDue) =>
    row.type === "nudge" || row.type === "reply"
      ? request<{ draft_id: string; subject: string; body: string; voice_issues: string[] }>(
          `/api/followups/${row.type}/${row.outreach_id}/draft`,
          { method: "POST" },
        )
      : request<{ subject?: string; body?: string }>(
          `/api/followups/application/${row.job_id}/${row.item_id}/draft`,
          { method: "POST" },
        ),
  markDueFollowup: (row: FollowupDue, status: "sent" | "skipped", draftId?: string | null) =>
    request<unknown>(
      row.type === "nudge" || row.type === "reply"
        ? `/api/followups/${row.type}/${row.outreach_id}/mark`
        : `/api/followups/application/${row.job_id}/${row.item_id}/mark`,
      { method: "POST", body: JSON.stringify({ status, draft_id: draftId ?? null }) },
    ),
  autopilot: () => request<AutopilotStatus>("/api/autopilot"),
  runAutopilot: (body: { limit?: number; min_score?: number; job_ids?: string[] } = {}) =>
    request<AutopilotRunResult>("/api/autopilot/run", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  pipelineStatus: () =>
    request<{
      runs: {
        job_id: string;
        step: string;
        company?: string;
        role?: string;
        phase?: string;
        node?: string;
        started_at: string;
        status: string;
      }[];
    }>("/api/pipeline/status"),
  deleteContact: (id: string) =>
    request<{ deleted: boolean }>(`/api/contacts/${id}`, { method: "DELETE" }),
  deleteOutreach: (id: string) =>
    request<{ deleted: boolean }>(`/api/outreach/${id}`, { method: "DELETE" }),
  fetchCareerShiftEmail: (contactId: string, companyName?: string) =>
    request<{ email: string }>(`/api/contacts/${contactId}/careershift-email`, {
      method: "POST",
      body: JSON.stringify({ company_name: companyName ?? null }),
    }),
  patchContact: (
    contactId: string,
    body: { careershift_email?: string | null; send_email_enabled?: boolean },
  ) =>
    request<{
      contact_id: string;
      careershift_email?: string | null;
      send_email_enabled: boolean;
    }>(`/api/contacts/${contactId}`, {
      method: "PATCH",
      body: JSON.stringify(body),
    }),
  updateOutreachStatus: (id: string, status: string) =>
    request<{ outreach_id: string; status: string }>(`/api/outreach/${id}/status`, {
      method: "PATCH",
      body: JSON.stringify({ status }),
    }),
  testIntegration: (service: string) =>
    request<Record<string, unknown>>(`/api/integrations/test/${service}`, { method: "POST" }),
  integrationLogin: (provider: "careershift" | "handshake", clearProfile = false) =>
    request<{ ok: boolean; message: string }>(
      `/api/integrations/login/${provider}?clear_profile=${clearProfile}`,
      { method: "POST" },
    ),
  /** Qualify: liveness + A–G evaluation (persists on job.raw_payload). */
  evaluateJob: (
    jobId: string,
    opts?: {
      override_hard_stops?: boolean;
      run_liveness_first?: boolean;
      use_browser?: boolean;
    },
  ) =>
    request<import("./types").EvaluationPayload>("/api/career-ops/evaluate", {
      method: "POST",
      body: JSON.stringify({
        job_id: jobId,
        override_hard_stops: opts?.override_hard_stops ?? false,
        run_liveness_first: opts?.run_liveness_first ?? true,
        ...(opts?.use_browser != null ? { use_browser: opts.use_browser } : {}),
      }),
    }),
  checkJobLiveness: (jobId: string, useBrowser?: boolean) =>
    request<import("./types").LivenessPayload>("/api/career-ops/liveness", {
      method: "POST",
      body: JSON.stringify({
        job_id: jobId,
        ...(useBrowser != null ? { use_browser: useBrowser } : {}),
      }),
    }),
  /** Phase 4: interview prep pack (persists on job.raw_payload.interview_prep). */
  interviewPrep: (jobId: string, writeFile = true) =>
    request<import("./types").InterviewPrepPayload>("/api/interview-followup/prep", {
      method: "POST",
      body: JSON.stringify({ job_id: jobId, write_file: writeFile }),
    }),
  getInterviewPrep: (jobId: string) =>
    request<import("./types").InterviewPrepPayload>(`/api/interview-followup/prep/${jobId}`),
  /** Phase 4: seed follow-up cadence drafts (never sends). */
  seedFollowups: (jobId: string, opts?: { force?: boolean; draft_bodies?: boolean }) =>
    request<{
      job_id: string;
      seeded?: boolean;
      reason?: string;
      followups?: import("./types").FollowupsPayload;
    }>("/api/interview-followup/followups/seed", {
      method: "POST",
      body: JSON.stringify({
        job_id: jobId,
        force: opts?.force ?? false,
        draft_bodies: opts?.draft_bodies ?? true,
      }),
    }),
  getFollowups: (jobId: string) =>
    request<import("./types").FollowupsPayload>(`/api/interview-followup/followups/${jobId}`),
  draftFollowup: (jobId: string, followupId?: string) =>
    request<{
      job_id: string;
      followup: import("./types").FollowupItem;
      followups: import("./types").FollowupsPayload;
    }>(`/api/interview-followup/followups/${jobId}/draft`, {
      method: "POST",
      body: JSON.stringify({ followup_id: followupId ?? null }),
    }),
  /** Phase 3: application assist (knockouts / STAR / drafts / Greenhouse fill). */
  applyAssistKnockouts: (jobId: string, questions: string[] = []) =>
    request<{
      job_id: string;
      warnings: {
        category: string;
        severity?: string;
        message: string;
        text?: string;
        hard_block?: boolean;
      }[];
      scanned_at?: string;
    }>("/api/apply-assist/knockouts", {
      method: "POST",
      body: JSON.stringify({ job_id: jobId, questions }),
    }),
  applyAssistDraft: (jobId: string, questions: string[], resumeLabel?: string) =>
    requestBrowser<{
      status: string;
      application_id?: string;
      draft: {
        answers: {
          question: string;
          answer: string;
          notes?: string | null;
          star_story_id?: string | null;
          star_score?: number | null;
        }[];
        tone_notes?: string;
        knockout_warnings?: ApplyKnockoutWarning[];
      };
      knockout_warnings?: ApplyKnockoutWarning[];
      star_matches?: unknown[];
    }>("/api/apply-assist/draft", {
      method: "POST",
      body: JSON.stringify({
        job_id: jobId,
        questions,
        resume_label: resumeLabel ?? null,
      }),
    }),
  applyAssistStarSync: (jobId?: string) =>
    request<{
      status: string;
      story_count: number;
      added: number;
      updated: number;
      path?: string;
    }>("/api/apply-assist/star-bank/sync", {
      method: "POST",
      body: JSON.stringify({ job_id: jobId ?? null }),
    }),
  applyAssistPreview: (jobId: string) =>
    requestBrowser<{
      job_id: string;
      url: string;
      checked_at: string;
      preview_token: string;
      required_unanswered: number;
      resume: { filename: string; path: string; size_bytes: number } | null;
      fields: {
        id: string;
        label: string;
        type: string;
        required: boolean;
        options: string[];
        value: string | null;
        source: string | null;
        status: "proposed" | "attachment" | "needs_input" | "optional_blank";
        reason: string | null;
        manual: boolean;
      }[];
    }>(`/api/apply-assist/preview/${encodeURIComponent(jobId)}`, { method: "POST" }),
  applyAssistGreenhouseFill: (
    jobId: string,
    opts?: {
      dry_run?: boolean;
      headless?: boolean;
      take_screenshot?: boolean;
      keep_open_seconds?: number;
      apply_url?: string;
      preview_token?: string;
    },
  ) =>
    requestBrowser<{
      job_id: string;
      url: string;
      dry_run: boolean;
      submit_clicked: boolean;
      status: string;
      filled_fields: { label: string; value: string; filled: boolean; skipped_reason?: string | null }[];
      limitations: string[];
      uploaded_resume?: string | null;
      screenshot_path?: string | null;
    }>("/api/apply-assist/greenhouse-fill", {
      method: "POST",
      body: JSON.stringify({
        job_id: jobId,
        dry_run: opts?.dry_run ?? true,
        headless: opts?.headless ?? true,
        take_screenshot: opts?.take_screenshot ?? false,
        keep_open_seconds: opts?.keep_open_seconds,
        apply_url: opts?.apply_url ?? null,
        preview_token: opts?.preview_token ?? null,
      }),
    }),
  applyAssistScrapeForm: (
    jobId: string,
    opts?: {
      headless?: boolean;
      take_screenshot?: boolean;
      use_drive?: boolean;
      drive_budget?: number;
      apply_url?: string;
    },
  ) =>
    requestBrowser<{
      job_id: string;
      url: string;
      vendor?: string;
      opened: boolean;
      status: string;
      field_count: number;
      questions: string[];
      fields: {
        id: string;
        type: string;
        label: string;
        required?: boolean;
        options?: string[];
      }[];
      notes: string[];
      screenshot_path?: string | null;
      drive?: {
        used?: boolean;
        reached?: boolean;
        reason?: string;
        turns?: number;
      };
    }>("/api/apply-assist/scrape-form", {
      method: "POST",
      body: JSON.stringify({
        job_id: jobId,
        dry_run: false,
        headless: opts?.headless ?? true,
        take_screenshot: opts?.take_screenshot ?? true,
        use_drive: opts?.use_drive ?? true,
        drive_budget: opts?.drive_budget ?? 7,
        apply_url: opts?.apply_url ?? null,
      }),
    }),
  setApplyUrl: (jobId: string, applyUrl: string) =>
    request<{
      job_id: string;
      apply_url: string;
      platform: string | null;
      source: string;
      confidence: string;
      board_url?: string | null;
      ats?: Record<string, unknown>;
    }>(`/api/apply-assist/set-apply-url/${jobId}`, {
      method: "POST",
      body: JSON.stringify({ apply_url: applyUrl }),
    }),
  resolveApplyUrl: (jobId: string, opts?: { live?: boolean; headless?: boolean }) =>
    request<{
      job_id: string;
      apply_url: string;
      platform: string | null;
      source: string;
      confidence: string;
      live_attempted?: boolean;
      ats?: Record<string, unknown>;
    }>(`/api/apply-assist/resolve-apply-url/${jobId}`, {
      method: "POST",
      body: JSON.stringify({
        live: opts?.live ?? true,
        headless: opts?.headless ?? true,
      }),
    }),
  applyAssistGetDraft: (jobId: string) =>
    request<{ job_id: string; draft: Record<string, unknown> }>(
      `/api/apply-assist/draft/${jobId}`,
    ),
  tailorPdf: (jobId: string, opts?: { include_cover?: boolean; skip_pdf?: boolean }) =>
    request<Record<string, unknown>>("/api/career-ops/tailor-pdf", {
      method: "POST",
      body: JSON.stringify({
        job_id: jobId,
        include_cover: opts?.include_cover ?? false,
        skip_pdf: opts?.skip_pdf ?? false,
      }),
    }),
  prepareApplyResume: (
    jobId: string,
    opts?: {
      resume_label?: string;
      prefer_resume_label?: boolean;
      reanalyze?: boolean;
      skip_pdf?: boolean;
    },
  ) =>
    request<{ status: string; job_id: string; async?: boolean }>(
      "/api/career-ops/prepare-apply-resume",
      {
        method: "POST",
        body: JSON.stringify({
          job_id: jobId,
          resume_label: opts?.resume_label ?? null,
          prefer_resume_label: opts?.prefer_resume_label ?? false,
          reanalyze: opts?.reanalyze ?? false,
          skip_pdf: opts?.skip_pdf ?? false,
        }),
      },
    ),
  pathARewriteStatus: (jobId: string) =>
    request<{
      status: "running" | "done" | "error" | "idle";
      job_id: string;
      result?: { status: string; job_id: string; apply_resume: import("./types").ApplyResumePack };
      error?: string;
    }>(`/api/career-ops/prepare-apply-resume/${jobId}/status`),
  reanalyzeResumes: (jobId: string, resumeLabel?: string) =>
    request<{
      status: string;
      job_id: string;
      reports: import("./types").ResumeAnalysis[];
      resume_analyses: Record<string, import("./types").ResumeAnalysis>;
      strongest: import("./types").ResumeAnalysis | null;
    }>("/api/career-ops/resume-analyses", {
      method: "POST",
      body: JSON.stringify({
        job_id: jobId,
        resume_label: resumeLabel ?? null,
      }),
    }),
  getApplyResume: (jobId: string) =>
    request<{ job_id: string; apply_resume: import("./types").ApplyResumePack }>(
      `/api/career-ops/apply-resume/${jobId}`,
    ),
  requestDeepTailor: (jobId: string) =>
    request<{
      job_id: string;
      company: string;
      role: string;
      brief_path: string;
      deep_tailor: Record<string, unknown>;
    }>("/api/career-ops/deep-tailor/request", {
      method: "POST",
      body: JSON.stringify({ job_id: jobId }),
    }),
  attachDeepTailorResult: (body: {
    job_id: string;
    html_path?: string;
    pdf_path?: string;
    match_score?: number;
    summary?: string;
    notes?: string;
  }) =>
    request<{ job_id: string; apply_resume: import("./types").ApplyResumePack }>(
      "/api/career-ops/deep-tailor/result",
      {
        method: "POST",
        body: JSON.stringify(body),
      },
    ),
  queueCursorRewrite: (jobId: string) =>
    request<{
      queued_at: string;
      status: string;
      job_id: string;
      company?: string;
      role?: string;
      brief_path?: string;
      target_score?: number;
    }>("/api/career-ops/cursor-rewrite/queue", {
      method: "POST",
      body: JSON.stringify({ job_id: jobId }),
    }),
  listCursorRewriteQueue: () =>
    request<{ items: Record<string, unknown>[] }>("/api/career-ops/cursor-rewrite/queue"),
  deepEvaluateJob: (
    jobId: string,
    opts?: {
      override_hard_stops?: boolean;
      run_liveness_first?: boolean;
      use_browser?: boolean;
    },
  ) =>
    request<import("./types").EvaluationPayload>("/api/career-ops/evaluate/deep", {
      method: "POST",
      body: JSON.stringify({
        job_id: jobId,
        override_hard_stops: opts?.override_hard_stops ?? false,
        run_liveness_first: opts?.run_liveness_first ?? true,
        ...(opts?.use_browser != null ? { use_browser: opts.use_browser } : {}),
      }),
    }),
};
