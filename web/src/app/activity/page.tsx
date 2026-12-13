"use client";

import { useCallback, useState } from "react";
import Link from "next/link";
import { AlertCircle, ArrowLeft } from "lucide-react";
import { ActivityFeed } from "@/components/signal/ActivityFeed";
import { Button, PageHeader, Skeleton } from "@/components/signal/ui";
import { api } from "@/lib/api";
import type { ActivityLine } from "@/lib/types";
import { useVisibleInterval } from "@/lib/useVisibleInterval";

export default function ActivityPage() {
  const [lines, setLines] = useState<ActivityLine[]>([]);
  const [loaded, setLoaded] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const refresh = useCallback(() => {
    api
      .activity(300)
      .then((a) => {
        setLines(a.lines);
        setError(null);
      })
      .catch((e) => setError(e instanceof Error ? e.message : "Could not load activity"))
      .finally(() => setLoaded(true));
  }, []);

  useVisibleInterval(refresh, 8000);

  return (
    <div className="mx-auto w-full max-w-3xl space-y-3">
      <PageHeader
        title="Activity"
        subtitle="Recent updates from Scout, role preparation and outreach."
        actions={
          <Link
            href="/jobs"
            className="inline-flex h-8 items-center gap-1.5 rounded-lg px-3 text-xs font-semibold text-slate-600 outline-none transition hover:bg-slate-100/80 hover:text-slate-900 focus-visible:ring-2 focus-visible:ring-sky-500/40 dark:text-slate-300 dark:hover:bg-white/[0.06] dark:hover:text-white"
          >
            <ArrowLeft className="h-3.5 w-3.5" aria-hidden />
            Jobs
          </Link>
        }
      />
      {error ? (
        <div
          role="alert"
          className="flex items-center gap-2 rounded-xl bg-rose-500/10 px-3 py-2 text-xs text-rose-900 dark:text-rose-100"
        >
          <AlertCircle className="h-3.5 w-3.5 shrink-0 text-rose-600 dark:text-rose-400" aria-hidden />
          <span className="min-w-0 flex-1" title={error}>
            Couldn’t load activity. Check that the API is running.
          </span>
          <Button size="sm" variant="ghost" onClick={refresh}>
            Retry
          </Button>
        </div>
      ) : null}
      {!loaded ? (
        <div className="glass space-y-3 rounded-2xl p-4" aria-busy="true" aria-label="Loading activity">
          <Skeleton className="h-4 w-32" />
          {Array.from({ length: 5 }, (_, i) => (
            <Skeleton key={i} className="h-12 w-full rounded-xl" />
          ))}
        </div>
      ) : (
        <ActivityFeed
          lines={lines}
          onClear={() =>
            api
              .clearActivity()
              .then(() => setLines([]))
              .catch((e) => setError(e instanceof Error ? e.message : "Clear failed"))
          }
        />
      )}
    </div>
  );
}
