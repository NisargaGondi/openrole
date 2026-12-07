"use client";

/** Shared resume-option cache so job cards don't N+1 hammer /api/scout/resumes. */

import { api } from "@/lib/api";

export type ResumeOption = { label: string; is_default?: boolean; pipeline_default?: boolean };

type Cache = {
  options: ResumeOption[];
  loadedAt: number;
};

let cache: Cache | null = null;
let inflight: Promise<ResumeOption[]> | null = null;

/** Bump when resume option shape changes so stale browser sessions refetch. */
const CACHE_VERSION = 2;
let cacheVersion = 0;

export function getCachedResumeOptions(): ResumeOption[] | null {
  if (cacheVersion !== CACHE_VERSION) return null;
  return cache?.options ?? null;
}

export function prefetchResumeOptions(): Promise<ResumeOption[]> {
  if (cache && cacheVersion === CACHE_VERSION) return Promise.resolve(cache.options);
  if (inflight) return inflight;
  inflight = api
    .scoutResumes()
    .then((r) => {
      const options = r.resumes ?? [];
      cache = { options, loadedAt: Date.now() };
      cacheVersion = CACHE_VERSION;
      return options;
    })
    .catch(() => {
      cache = { options: [], loadedAt: Date.now() };
      cacheVersion = CACHE_VERSION;
      return [] as ResumeOption[];
    })
    .finally(() => {
      inflight = null;
    });
  return inflight;
}

export function invalidateResumeOptionsCache() {
  cache = null;
  cacheVersion = 0;
}
