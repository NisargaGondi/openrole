"use client";

import { useEffect, useState } from "react";
import { Building2 } from "lucide-react";
import { api } from "@/lib/api";

type Target = {
  id: string;
  name: string;
  domain: string | null;
  tier: string | null;
  group?: string | null;
  priority?: number | null;
  has_ats: boolean;
  last_scouted_at?: string | null;
};

const TARGET_SECTIONS: { id: string; label: string }[] = [
  { id: "forbes_30u30", label: "Startups · Forbes 30 Under 30" },
  { id: "startup", label: "Startups · other" },
  { id: "fortune", label: "Fortune · engineer-hiring" },
  { id: "extra", label: "Extra" },
];

export function ScoutTargetsPanel() {
  const [targets, setTargets] = useState<Target[]>([]);
  const [count, setCount] = useState(0);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    queueMicrotask(() => {
      void api
        .scoutTargets()
        .then((r) => {
          setTargets(r.targets);
          setCount(r.count);
        })
        .catch((e) => setError(e instanceof Error ? e.message : "Failed to load targets"));
    });
  }, []);

  const sectionRows = (id: string) =>
    targets.filter((t) => (t.group || t.tier || "").toLowerCase() === id);

  return (
    <div className="glass flex h-full min-h-0 flex-col overflow-hidden rounded-2xl">
      <div className="flex shrink-0 items-center gap-2 border-b glass-divider px-4 py-3">
        <Building2 className="h-4 w-4 text-indigo-500" />
        <h3 className="text-sm font-bold text-slate-800 dark:text-white">
          Target companies <span className="font-normal text-slate-500">({count})</span>
        </h3>
      </div>
      <div className="min-h-0 flex-1 overflow-y-auto p-3 text-xs">
        {error ? <p className="text-red-600">{error}</p> : null}
        {!error && !targets.length ? (
          <p className="text-slate-500">
            No scout targets in the DB. Seed with{" "}
            <code className="rounded bg-slate-100 px-1 dark:bg-slate-800">
              python scripts/seed_companies.py data/scout_targets.yaml
            </code>
          </p>
        ) : null}
        {TARGET_SECTIONS.map((section) => {
          const rows = sectionRows(section.id);
          if (!rows.length) return null;
          return (
            <div key={section.id} className="mb-3">
              <p className="mb-1 text-[10px] font-bold uppercase tracking-wide text-slate-400">
                {section.label} ({rows.length})
              </p>
              <ul className="space-y-0.5">
                {rows.map((t) => (
                  <li
                    key={t.id}
                    className="flex items-center justify-between gap-2 rounded-lg px-2 py-1 hover:bg-white/40 dark:hover:bg-white/5"
                  >
                    <span className="truncate font-semibold text-slate-700 dark:text-slate-200">
                      {t.name}
                    </span>
                    <span className="shrink-0 text-[10px] text-slate-400">
                      {t.has_ats ? "ATS" : "web"}
                    </span>
                  </li>
                ))}
              </ul>
            </div>
          );
        })}
        {targets.filter((t) => !t.tier && !t.group).length > 0 ? (
          <div className="mb-2">
            <p className="mb-1 text-[10px] font-bold uppercase tracking-wide text-slate-400">
              other
            </p>
            <ul className="space-y-0.5">
              {targets
                .filter((t) => !t.tier && !t.group)
                .map((t) => (
                  <li key={t.id} className="truncate px-2 py-1 font-semibold text-slate-700 dark:text-slate-200">
                    {t.name}
                  </li>
                ))}
            </ul>
          </div>
        ) : null}
        <p className="mt-2 border-t border-slate-100 pt-2 text-[10px] leading-relaxed text-slate-500 dark:border-slate-800">
          Each scout run takes a few companies, startups first (Forbes 30 Under 30, then other
          startups), then Fortune employers that hire engineers, then extras. Indeed and LinkedIn
          still fill the rest of the run from the search terms.
        </p>
      </div>
    </div>
  );
}
