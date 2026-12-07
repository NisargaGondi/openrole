"use client";

import { useEffect, useMemo, useState } from "react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  Legend,
  Pie,
  PieChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { PipelineKanban } from "@/components/signal/PipelineKanban";
import { api } from "@/lib/api";
import { PageHeader, SectionCard } from "@/components/signal/ui";
import type { DashboardStats, Job } from "@/lib/types";

const STATUS_COLORS: Record<string, string> = {
  discovered: "#0b7ea8",
  reviewing: "#2f9b78",
  applied: "#3b82f6",
  assessment: "#06b6d4",
  interviewing: "#f97316",
  waitlist: "#eab308",
  offer: "#22c55e",
  rejected: "#ef4444",
  archived: "#94a3b8",
};

const STATUS_LABELS: Record<string, string> = {
  discovered: "Discovered",
  reviewing: "Researching",
  applied: "Applied",
  assessment: "Assessment",
  interviewing: "Interview",
  waitlist: "Waitlist",
  offer: "Offer",
  rejected: "Rejected",
  archived: "Archived",
};

const KPI_TILES = [
  { key: "total", label: "Total roles" },
  { key: "scouted", label: "Scouted" },
  { key: "applied", label: "Applied" },
  { key: "interviews", label: "Interviews" },
  { key: "offers", label: "Offers" },
  { key: "rejected", label: "Rejected" },
] as const;

export default function AnalyticsPage() {
  const [stats, setStats] = useState<DashboardStats | null>(null);
  const [jobs, setJobs] = useState<Job[]>([]);
  const [scoutJobs, setScoutJobs] = useState(0);
  const [loadError, setLoadError] = useState<string | null>(null);

  useEffect(() => {
    Promise.all([api.dashboard(), api.jobs()])
      .then(([d, j]) => {
        setStats(d.stats);
        setScoutJobs(d.stats.scout_jobs);
        setJobs(j.jobs);
        setLoadError(null);
      })
      .catch((e) => setLoadError(String(e)));
  }, []);

  const funnelData = useMemo(() => {
    if (!stats) return [];
    const order = [
      "discovered",
      "reviewing",
      "applied",
      "assessment",
      "interviewing",
      "offer",
      "rejected",
    ];
    const keepZero = new Set(["discovered", "applied", "interviewing"]);
    return order
      .filter((k) => (stats.jobs_by_status[k] ?? 0) > 0 || keepZero.has(k))
      .map((k) => ({
        stage: STATUS_LABELS[k] ?? k,
        count: stats.jobs_by_status[k] ?? 0,
        fill: STATUS_COLORS[k] ?? "#0ea5e9",
      }));
  }, [stats]);

  const pieData = useMemo(() => {
    if (!stats) return [];
    return Object.entries(stats.jobs_by_status)
      .filter(([k, v]) => k !== "archived" && v > 0)
      .map(([k, v]) => ({
        name: STATUS_LABELS[k] ?? k,
        value: v,
        fill: STATUS_COLORS[k] ?? "#0ea5e9",
      }));
  }, [stats]);

  const boardJobs = useMemo(
    () => jobs.filter((j) => j.status !== "archived"),
    [jobs],
  );

  if (loadError) {
    return (
      <div className="py-16 text-center">
        <p className="text-sm font-semibold text-red-600">Could not load analytics</p>
        <p className="mt-1 text-xs text-slate-500">{loadError}</p>
        <p className="mt-2 text-xs text-slate-500">Is the API running?</p>
      </div>
    );
  }

  if (!stats) {
    return <p className="py-20 text-center text-slate-500">Loading analytics…</p>;
  }

  const kpiValues: Record<(typeof KPI_TILES)[number]["key"], number> = {
    total: stats.total_jobs,
    scouted: scoutJobs,
    applied: stats.jobs_by_status.applied ?? 0,
    interviews: stats.jobs_by_status.interviewing ?? 0,
    offers: stats.jobs_by_status.offer ?? 0,
    rejected: stats.jobs_by_status.rejected ?? 0,
  };

  return (
    <div className="page-fit mx-auto flex w-full max-w-[1400px] flex-col gap-2">
      {/* —— Top half: KPIs + charts —— */}
      <div className="flex min-h-0 flex-1 flex-col gap-2 overflow-hidden">
        <PageHeader
          title="Analytics"
          subtitle="Overview above · pipeline board below"
          className="shrink-0 py-2"
        />

        <div className="grid shrink-0 grid-cols-3 gap-1.5 sm:grid-cols-6">
          {KPI_TILES.map(({ key, label }) => (
            <div
              key={key}
              className="glass rounded-xl px-2 py-1.5 text-center ring-1 ring-black/[0.04] dark:ring-white/10"
            >
              <p className="text-lg font-semibold leading-tight text-sky-700 dark:text-sky-300">
                {kpiValues[key]}
              </p>
              <p className="text-[10px] font-medium text-slate-500">{label}</p>
            </div>
          ))}
        </div>

        <div className="grid min-h-0 flex-1 grid-cols-1 gap-2 lg:grid-cols-[1fr_1fr_9rem]">
          <SectionCard title="Application funnel" tight className="flex min-h-0 flex-col overflow-hidden">
            <div className="min-h-0 flex-1">
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={funnelData} layout="vertical" margin={{ left: 4, right: 8, top: 0, bottom: 0 }}>
                  <CartesianGrid strokeDasharray="3 3" opacity={0.25} />
                  <XAxis type="number" allowDecimals={false} tick={{ fontSize: 10 }} />
                  <YAxis type="category" dataKey="stage" width={72} tick={{ fontSize: 10 }} />
                  <Tooltip />
                  <Bar dataKey="count" radius={[0, 4, 4, 0]}>
                    {funnelData.map((e) => (
                      <Cell key={e.stage} fill={e.fill} />
                    ))}
                  </Bar>
                </BarChart>
              </ResponsiveContainer>
            </div>
          </SectionCard>

          <SectionCard title="Status distribution" tight className="flex min-h-0 flex-col overflow-hidden">
            <div className="min-h-0 flex-1">
              <ResponsiveContainer width="100%" height="100%">
                <PieChart>
                  <Pie
                    data={pieData}
                    dataKey="value"
                    nameKey="name"
                    cx="50%"
                    cy="46%"
                    innerRadius="42%"
                    outerRadius="68%"
                    paddingAngle={2}
                  >
                    {pieData.map((e) => (
                      <Cell key={e.name} fill={e.fill} />
                    ))}
                  </Pie>
                  <Tooltip />
                  <Legend wrapperStyle={{ fontSize: 10 }} iconSize={8} />
                </PieChart>
              </ResponsiveContainer>
            </div>
          </SectionCard>

          <SectionCard title="Outreach" tight className="flex min-h-0 flex-col justify-center">
            <div className="space-y-3 text-center">
              {[
                { label: "Drafts", value: stats.pending_outreach },
                { label: "Contacts", value: stats.total_contacts },
                { label: "Companies", value: stats.companies_total },
              ].map(({ label, value }) => (
                <div key={label}>
                  <p className="text-base font-bold text-sky-700 dark:text-sky-300">{value}</p>
                  <p className="text-[10px] text-slate-500">{label}</p>
                </div>
              ))}
            </div>
          </SectionCard>
        </div>
      </div>

      {/* —— Bottom half: pipeline board —— */}
      <SectionCard
        title="Pipeline board"
        description="Drag between stages — same labels as Jobs"
        tight
        className="flex min-h-0 flex-1 flex-col overflow-hidden !p-3 [&>div:first-child]:mb-2 [&>div:first-child]:shrink-0"
      >
        <PipelineKanban jobs={boardJobs} onJobsChange={setJobs} fillHeight />
      </SectionCard>
    </div>
  );
}
