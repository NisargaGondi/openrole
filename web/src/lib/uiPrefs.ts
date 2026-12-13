/** Client UI prefs (filters, live polling) — localStorage only. */

import type { JobSortKey } from "@/lib/jobSort";

const FILTERS_KEY = "openrole_jobs_filters_v2";
const LIVE_KEY = "openrole_live_updates_v1";
const NOTIF_SEEN_KEY = "openrole_notif_seen_id";

export type JobsFilterPrefs = {
  query: string;
  /** Pipeline stages to show; empty = every stage. */
  statusFilters: string[];
  sort: JobSortKey;
  freshOnly: boolean;
  startupsOnly: boolean;
  grad2026: boolean;
  grad2027: boolean;
  newGradOnly: boolean;
  /** Qualify score 4.0 or higher. */
  strongOnly: boolean;
  noDealbreakers: boolean;
};

export type LiveUpdatePrefs = {
  /** Poll activity feed while Jobs/Signal tabs are open */
  pollActivity: boolean;
  /** Show fixed orange pipeline banner while stages run */
  showPipelineBanner: boolean;
};

export const DEFAULT_JOBS_FILTERS: JobsFilterPrefs = {
  query: "",
  statusFilters: [],
  sort: "newest",
  freshOnly: false,
  startupsOnly: false,
  grad2026: false,
  grad2027: false,
  newGradOnly: false,
  strongOnly: false,
  noDealbreakers: false,
};

export const DEFAULT_LIVE_UPDATES: LiveUpdatePrefs = {
  // Off by default — avoids the Jobs page "refreshing" every few seconds.
  pollActivity: false,
  showPipelineBanner: true,
};

const SORT_KEYS = new Set<string>(["newest", "shortlist", "company_tier", "eval_score"]);

function readJson(key: string): Record<string, unknown> | null {
  if (typeof window === "undefined") return null;
  try {
    const raw = window.localStorage.getItem(key);
    if (!raw) return null;
    const parsed = JSON.parse(raw);
    if (!parsed || typeof parsed !== "object") return null;
    return parsed as Record<string, unknown>;
  } catch {
    return null;
  }
}

function writeJson(key: string, value: unknown) {
  if (typeof window === "undefined") return;
  try {
    window.localStorage.setItem(key, JSON.stringify(value));
  } catch {
    /* quota / private mode */
  }
}

export function loadJobsFilterPrefs(): JobsFilterPrefs {
  const raw = readJson(FILTERS_KEY);
  if (!raw) return { ...DEFAULT_JOBS_FILTERS };
  const d = DEFAULT_JOBS_FILTERS;
  const bool = (k: keyof JobsFilterPrefs) => (typeof raw[k] === "boolean" ? (raw[k] as boolean) : (d[k] as boolean));
  // "Startups only" used to be a sort option; it is a filter now.
  const legacyStartupSort = raw.sort === "startups";
  const sort =
    typeof raw.sort === "string" && SORT_KEYS.has(raw.sort) ? (raw.sort as JobSortKey) : d.sort;
  // Older prefs stored one stage as a string ("all" = every stage).
  let statusFilters: string[] = [];
  if (Array.isArray(raw.statusFilters)) {
    statusFilters = raw.statusFilters.filter((v): v is string => typeof v === "string");
  } else if (typeof raw.statusFilter === "string" && raw.statusFilter !== "all") {
    statusFilters = [raw.statusFilter];
  }
  return {
    query: typeof raw.query === "string" ? raw.query : d.query,
    statusFilters,
    sort,
    freshOnly: bool("freshOnly"),
    startupsOnly: legacyStartupSort || bool("startupsOnly"),
    grad2026: bool("grad2026"),
    grad2027: bool("grad2027"),
    newGradOnly: bool("newGradOnly"),
    strongOnly: bool("strongOnly"),
    noDealbreakers: bool("noDealbreakers"),
  };
}

export function saveJobsFilterPrefs(prefs: JobsFilterPrefs) {
  writeJson(FILTERS_KEY, prefs);
}

export type PipelineChipPosition = {
  x: number;
  y: number;
};

const PIPELINE_CHIP_POS_KEY = "openrole_pipeline_chip_pos_v1";

export function loadPipelineChipPosition(): PipelineChipPosition | null {
  const raw = readJson(PIPELINE_CHIP_POS_KEY);
  if (!raw || typeof raw.x !== "number" || typeof raw.y !== "number") return null;
  return { x: raw.x, y: raw.y };
}

export function savePipelineChipPosition(pos: PipelineChipPosition) {
  writeJson(PIPELINE_CHIP_POS_KEY, pos);
}

export function defaultPipelineChipPosition(chipW: number, chipH: number): PipelineChipPosition {
  if (typeof window === "undefined") return { x: 16, y: 16 };
  const w = window.innerWidth;
  const h = window.innerHeight;
  const bottomInset = w >= 640 ? 80 : 96;
  return {
    x: Math.max(16, (w - chipW) / 2),
    y: Math.max(16, h - chipH - bottomInset),
  };
}

export function clampPipelineChipPosition(
  pos: PipelineChipPosition,
  chipW: number,
  chipH: number,
): PipelineChipPosition {
  if (typeof window === "undefined") return pos;
  const pad = 8;
  const maxX = Math.max(pad, window.innerWidth - chipW - pad);
  const maxY = Math.max(pad, window.innerHeight - chipH - pad);
  return {
    x: Math.min(Math.max(pad, pos.x), maxX),
    y: Math.min(Math.max(pad, pos.y), maxY),
  };
}

export function loadLiveUpdatePrefs(): LiveUpdatePrefs {
  const raw = readJson(LIVE_KEY);
  if (!raw) return { ...DEFAULT_LIVE_UPDATES };
  return {
    pollActivity:
      typeof raw.pollActivity === "boolean" ? raw.pollActivity : DEFAULT_LIVE_UPDATES.pollActivity,
    showPipelineBanner:
      typeof raw.showPipelineBanner === "boolean"
        ? raw.showPipelineBanner
        : DEFAULT_LIVE_UPDATES.showPipelineBanner,
  };
}

export function saveLiveUpdatePrefs(prefs: LiveUpdatePrefs) {
  writeJson(LIVE_KEY, prefs);
}

/** Highest activity line id the user has opened in the bell panel. */
export function loadNotifSeenId(): number {
  if (typeof window === "undefined") return 0;
  const raw = window.localStorage.getItem(NOTIF_SEEN_KEY);
  const n = raw ? Number(raw) : 0;
  return Number.isFinite(n) ? n : 0;
}

export function markNotifsSeen(maxLineId: number) {
  if (typeof window === "undefined") return;
  try {
    const prev = loadNotifSeenId();
    window.localStorage.setItem(NOTIF_SEEN_KEY, String(Math.max(prev, maxLineId)));
  } catch {
    /* ignore */
  }
}
