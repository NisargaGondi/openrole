"use client";

import { useEffect, useState } from "react";
import {
  AlertTriangle,
  FileText,
  Link2,
  Loader2,
  Radar,
  ShieldAlert,
  Sparkles,
  Upload,
} from "lucide-react";
import type { Job } from "@/lib/types";
import { api } from "@/lib/api";
import { cn } from "@/lib/utils";

type KnockoutWarning = {
  category: string;
  severity?: string;
  message: string;
  text?: string;
  hard_block?: boolean;
};

type DraftAnswer = {
  question: string;
  answer: string;
  notes?: string | null;
  star_story_id?: string | null;
  star_score?: number | null;
};

type Props = {
  jobId: string;
  job?: Job;
  onLog: (msg: string) => void;
  onRefresh?: () => void;
};

function questionsFromJob(job?: Job): string {
  const scraped = job?.application_form?.questions;
  if (Array.isArray(scraped) && scraped.length) {
    return scraped.join("\n");
  }
  return "";
}

function answersFromJob(job?: Job): DraftAnswer[] {
  const draft = job?.application_draft;
  if (!draft || typeof draft !== "object") return [];
  const raw = (draft as { answers?: DraftAnswer[] }).answers;
  if (!Array.isArray(raw)) return [];
  return raw.filter((a) => a && typeof a.question === "string");
}

function isBoardUrl(url: string | null | undefined): boolean {
  if (!url) return false;
  return /linkedin\.com|indeed\.com|joinhandshake\.com/i.test(url);
}

export function ApplyAssistPanel({ jobId, job, onLog, onRefresh }: Props) {
  const [questions, setQuestions] = useState(() => questionsFromJob(job));
  const [warnings, setWarnings] = useState<KnockoutWarning[]>([]);
  const [answers, setAnswers] = useState<DraftAnswer[]>(() => answersFromJob(job));
  const [toneNotes, setToneNotes] = useState(() => {
    const draft = job?.application_draft;
    if (draft && typeof draft === "object" && typeof (draft as { tone_notes?: string }).tone_notes === "string") {
      return (draft as { tone_notes: string }).tone_notes;
    }
    return "";
  });
  const [busy, setBusy] = useState<string | null>(null);
  const [fillResult, setFillResult] = useState<Record<string, unknown> | null>(null);
  const [preview, setPreview] = useState<Awaited<ReturnType<typeof api.applyAssistPreview>> | null>(null);
  const [previewError, setPreviewError] = useState<string | null>(null);
  const [scrapeMeta, setScrapeMeta] = useState<string | null>(null);
  const [directApplyUrl, setDirectApplyUrl] = useState(
    () => job?.apply_url || job?.ats?.manual_apply_url || job?.ats?.apply_url || "",
  );

  const draftStamp =
    job?.application_draft && typeof job.application_draft === "object"
      ? String(job.application_draft.updated_at || job.application_draft.created_at || "")
      : "";

  useEffect(() => {
    const fromJob = questionsFromJob(job);
    if (fromJob) {
      setQuestions(fromJob);
      setScrapeMeta(
        `Loaded ${job?.application_form?.questions?.length ?? 0} scraped question(s) from last form scrape`,
      );
    }
    const draftAnswers = answersFromJob(job);
    if (draftAnswers.length) {
      setAnswers(draftAnswers);
      const draft = job?.application_draft;
      if (draft && typeof draft === "object") {
        const tone = draft.tone_notes;
        if (typeof tone === "string") setToneNotes(tone);
        const warns = draft.knockout_warnings;
        if (Array.isArray(warns)) setWarnings(warns as KnockoutWarning[]);
      }
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [jobId, job?.application_form?.scraped_at, draftStamp]);

  useEffect(() => {
    setDirectApplyUrl(
      job?.apply_url || job?.ats?.manual_apply_url || job?.ats?.apply_url || "",
    );
  }, [jobId, job?.apply_url, job?.ats?.manual_apply_url, job?.ats?.apply_url]);

  const loadPreview = async () => {
    setBusy("preview");
    setPreview(null);
    setPreviewError(null);
    try {
      setPreview(await api.applyAssistPreview(jobId));
    } catch (error) {
      setPreviewError(error instanceof Error ? error.message : String(error));
    } finally {
      setBusy(null);
    }
  };

  const questionList = questions
    .split("\n")
    .map((q) => q.trim())
    .filter(Boolean);

  const applyUrl =
    [job?.ats?.apply_url, job?.apply_url, job?.ats?.manual_apply_url, job?.source_url].find(
      (u) => u && !isBoardUrl(u),
    ) ||
    job?.apply_url ||
    job?.ats?.apply_url ||
    job?.source_url;
  const atsVendor = job?.ats?.vendor;
  const isUserManual =
    job?.ats?.resolution_source === "user_manual" || !!job?.ats?.manual_apply_url;
  const boardUrl =
    job?.ats?.board_url ||
    (isBoardUrl(job?.source_url) ? job?.source_url : null) ||
    (isBoardUrl(job?.apply_url) && !isUserManual ? job?.apply_url : null);

  const saveApplyUrl = async () => {
    const trimmed = directApplyUrl.trim();
    if (!trimmed) {
      onLog("Paste a direct ATS apply URL first (e.g. Greenhouse after LinkedIn Apply).");
      return;
    }
    setBusy("save-url");
    try {
      const res = await api.setApplyUrl(jobId, trimmed);
      onLog(
        `Saved direct apply URL: ${res.platform || "unknown"} · ${res.apply_url} (${res.confidence})`,
      );
      onRefresh?.();
    } catch (e) {
      onLog(String(e));
    } finally {
      setBusy(null);
    }
  };

  const saveAndScrape = async () => {
    const trimmed = directApplyUrl.trim();
    if (!trimmed) {
      onLog("Paste a direct ATS apply URL first.");
      return;
    }
    setBusy("save-scrape");
    try {
      await api.setApplyUrl(jobId, trimmed);
      onLog("Saved direct apply URL — scraping form…");
      onRefresh?.();
      await scrapeForm({ headless: true });
    } catch (e) {
      onLog(String(e));
    } finally {
      setBusy(null);
    }
  };

  const scrapeForm = async (opts?: { headless?: boolean }): Promise<string[]> => {
    setBusy("scrape");
    setScrapeMeta(null);
    const headed = opts?.headless === false;
    try {
      onLog(
        headed
          ? "Scraping ATS form (headed + agentic drive)…"
          : "Scraping ATS form (headless + agentic drive when needed)…",
      );
      const res = await api.applyAssistScrapeForm(jobId, {
        headless: opts?.headless ?? true,
        use_drive: true,
        drive_budget: 7,
      });
      const qs = res.questions || [];
      if (qs.length) {
        setQuestions(qs.join("\n"));
      }
      const driveBit =
        res.drive?.used
          ? ` · drive ${res.drive.reached ? "reached" : "missed"} (${res.drive.turns ?? 0} turns)`
          : "";
      const preserved = Boolean((res as { preserved_prior_form?: boolean }).preserved_prior_form);
      const note = res.opened
        ? `Scraped ${res.field_count} field(s) · ${qs.length} question(s) · ${res.vendor || "ats"}${driveBit} · ${res.url}`
        : preserved && qs.length
          ? `Scrape missed the live form${driveBit}, but kept your prior ${qs.length} question(s). Try headed scrape if needed.`
          : `No application form yet (${res.status}${res.vendor ? ` · ${res.vendor}` : ""})${driveBit}. ${(res.notes || []).slice(-2).join("; ") || "—"}`;
      setScrapeMeta(note);
      onLog(note);
      onRefresh?.();
      return res.opened ? qs : [];
    } catch (e) {
      onLog(String(e));
      return [];
    } finally {
      setBusy(null);
    }
  };

  const runKnockouts = async () => {
    let qs = questionList;
    if (!qs.length) {
      qs = await scrapeForm();
    }
    if (!qs.length) {
      onLog("No form questions yet — scrape the ATS form first.");
      return;
    }
    setBusy("knockouts");
    try {
      const res = await api.applyAssistKnockouts(jobId, qs);
      setWarnings(res.warnings || []);
      onLog(`Knock-out scan: ${(res.warnings || []).length} warning(s) (warn-only)`);
    } catch (e) {
      onLog(String(e));
    } finally {
      setBusy(null);
    }
  };

  const runDraft = async () => {
    let qs = questionList;
    if (!qs.length) {
      onLog("No questions yet — scraping the live ATS form first…");
      qs = await scrapeForm();
    }
    if (!qs.length) {
      onLog("Still no questions after scrape. Open the apply URL and try Scrape ATS form again.");
      return;
    }
    setBusy("draft");
    try {
      const res = await api.applyAssistDraft(jobId, qs);
      setAnswers(res.draft?.answers || []);
      setToneNotes(res.draft?.tone_notes || "");
      setWarnings(res.knockout_warnings || res.draft?.knockout_warnings || []);
      onLog(`Drafted ${(res.draft?.answers || []).length} answer(s) from live form — review before fill`);
      onRefresh?.();
    } catch (e) {
      onLog(String(e));
    } finally {
      setBusy(null);
    }
  };

  const syncStar = async () => {
    setBusy("star");
    try {
      const res = await api.applyAssistStarSync(jobId);
      onLog(`STAR bank synced: ${res.story_count} stories (+${res.added} / ~${res.updated} updated)`);
    } catch (e) {
      onLog(String(e));
    } finally {
      setBusy(null);
    }
  };

  const resolveAts = async () => {
    setBusy("resolve");
    try {
      onLog("Resolving external apply URL (follows Handshake/LinkedIn Apply externally)…");
      const res = await api.resolveApplyUrl(jobId, { live: true, headless: true });
      onLog(
        `Apply URL resolved: ${res.platform || "unknown"} · ${res.apply_url} (${res.confidence}${
          res.live_attempted ? ", live follow" : ""
        })`,
      );
      onRefresh?.();
    } catch (e) {
      onLog(String(e));
    } finally {
      setBusy(null);
    }
  };

  const runGreenhouseLive = async () => {
    if (preview?.job_id !== jobId || !preview.preview_token) {
      setPreviewError("Open and review a live application preview first.");
      return;
    }
    const ok = window.confirm(
      "Fill the reviewed values and attach the selected resume on this employer form? " +
        "Chrome will stay open so you can check the result and complete any remaining fields.",
    );
    if (!ok) return;
    setBusy("fill-live");
    setFillResult(null);
    setPreviewError(null);
    try {
      onLog("Checking the current employer form against your preview…");
      const res = await api.applyAssistGreenhouseFill(jobId, {
        dry_run: false,
        headless: false,
        keep_open_seconds: 2700,
        preview_token: preview.preview_token,
      });
      setFillResult(res);
      onLog(`Confirmed ${res.filled_fields.filter((field) => field.filled).length} fields in Chrome.`);
    } catch (e) {
      setPreviewError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(null);
    }
  };

  return (
    <div className="space-y-4">
      <div className="glass-nested rounded-2xl p-4 dark:ring-indigo-500/20">
        <p className="text-sm font-semibold text-heading">Application assist</p>
        <p className="mt-1 text-xs text-muted">
          Preview the employer form, then open the reviewed values in Chrome. Complete any remaining fields and submit there.
        </p>
        {(applyUrl || atsVendor || boardUrl) && (
          <div className="mt-2 space-y-1 text-[11px] text-muted">
            <p>
              Apply URL:{" "}
              <span className="font-medium text-heading">{applyUrl || "—"}</span>
              {isUserManual ? (
                <span className="ml-2 rounded-full bg-emerald-100 px-2 py-0.5 text-[10px] font-bold uppercase tracking-wide text-emerald-800 dark:bg-emerald-900/40 dark:text-emerald-200">
                  User-set
                </span>
              ) : applyUrl ? (
                <span className="ml-2 rounded-full bg-slate-100 px-2 py-0.5 text-[10px] font-bold uppercase tracking-wide text-slate-600 dark:bg-slate-800 dark:text-slate-300">
                  Board / auto
                </span>
              ) : null}
              {atsVendor ? ` · ATS: ${atsVendor}` : ""}
            </p>
            {boardUrl && boardUrl !== applyUrl ? (
              <p>
                Board URL:{" "}
                <a
                  href={boardUrl}
                  target="_blank"
                  rel="noreferrer"
                  className="font-medium text-indigo-600 underline dark:text-indigo-300"
                >
                  {boardUrl}
                </a>
              </p>
            ) : null}
          </div>
        )}
        <div className="mt-3 space-y-2">
          <label className="block text-[11px] font-semibold text-heading" htmlFor={`direct-apply-${jobId}`}>
            Direct apply URL
          </label>
          <input
            id={`direct-apply-${jobId}`}
            type="url"
            value={directApplyUrl}
            onChange={(e) => setDirectApplyUrl(e.target.value)}
            placeholder="https://job-boards.greenhouse.io/company/jobs/123…"
            className="w-full rounded-xl border border-indigo-100 bg-white/80 px-3 py-2 text-sm text-body dark:border-indigo-500/20 dark:bg-slate-900/40"
          />
          <div className="flex flex-wrap gap-2">
            <AssistBtn
              busy={busy === "save-url"}
              onClick={() => void saveApplyUrl()}
              icon={<Link2 className="h-3.5 w-3.5" />}
            >
              Save URL
            </AssistBtn>
            <AssistBtn
              busy={busy === "save-scrape"}
              onClick={() => void saveAndScrape()}
              icon={<Radar className="h-3.5 w-3.5" />}
            >
              Save &amp; scrape
            </AssistBtn>
          </div>
        </div>
        {job?.application_package?.error ? (
          <p className="mt-2 text-xs text-amber-700 dark:text-amber-300">
            Autopilot could not finish the application draft. {job.application_package.error}
          </p>
        ) : null}
        {scrapeMeta ? (
          <p className="mt-2 text-[11px] text-indigo-600 dark:text-indigo-300">{scrapeMeta}</p>
        ) : null}
        <textarea
          value={questions}
          onChange={(e) => setQuestions(e.target.value)}
          rows={8}
          className="mt-3 w-full rounded-xl border border-indigo-100 bg-white/80 px-3 py-2 text-sm text-body dark:border-indigo-500/20 dark:bg-slate-900/40"
          placeholder="Empty until you scrape — Scrape ATS form pulls live Greenhouse/Lever/Ashby/Workday (+ other ATS) questions"
        />
        {!questionList.length ? (
          <p className="mt-2 text-[11px] font-medium text-amber-700 dark:text-amber-300">
            No live form questions yet. Use Scrape ATS form (or Draft answers — it scrapes first).
          </p>
        ) : null}
        <div className="mt-3 flex flex-wrap gap-2">
          <AssistBtn busy={busy === "preview"} onClick={() => void loadPreview()} icon={<FileText className="h-3.5 w-3.5" />}>
            Preview live application
          </AssistBtn>
          <AssistBtn
            busy={busy === "scrape"}
            onClick={() => void scrapeForm({ headless: true })}
            icon={<Radar className="h-3.5 w-3.5" />}
          >
            Scrape ATS
          </AssistBtn>
          <AssistBtn busy={busy === "draft"} onClick={runDraft} icon={<FileText className="h-3.5 w-3.5" />}>
            Draft answers
          </AssistBtn>
        </div>
        <details className="group mt-2">
          <summary className="cursor-pointer list-none text-[11px] font-semibold text-muted transition hover:text-heading">
            More <span className="text-slate-400 group-open:hidden">▾</span>
            <span className="hidden text-slate-400 group-open:inline">▴</span>
          </summary>
          <div className="mt-2 flex flex-wrap gap-2">
            <AssistBtn busy={busy === "resolve"} onClick={resolveAts} icon={<Link2 className="h-3.5 w-3.5" />}>
              Resolve ATS URL
            </AssistBtn>
            <AssistBtn
              busy={busy === "scrape"}
              onClick={() => void scrapeForm({ headless: false })}
              icon={<Radar className="h-3.5 w-3.5" />}
            >
              Scrape headed + drive
            </AssistBtn>
            <AssistBtn busy={busy === "knockouts"} onClick={runKnockouts} icon={<ShieldAlert className="h-3.5 w-3.5" />}>
              Scan knock-outs
            </AssistBtn>
            <AssistBtn busy={busy === "star"} onClick={syncStar} icon={<Sparkles className="h-3.5 w-3.5" />}>
              Sync STAR bank
            </AssistBtn>
          </div>
        </details>
      </div>

      {previewError && <p role="alert" className="text-sm text-amber-800 dark:text-amber-200">{previewError}</p>}
      {preview?.job_id === jobId && (
        <section className="glass-nested rounded-2xl p-4" aria-label="Live application preview">
          <div className="flex flex-wrap items-baseline justify-between gap-2">
            <h3 className="text-sm font-semibold text-heading">Live application preview</h3>
            <a href={preview.url} target="_blank" rel="noreferrer" className="text-xs text-indigo-700 underline dark:text-indigo-300">
              Open employer form
            </a>
          </div>
          <p className="mt-1 text-xs text-muted">Checked {new Date(preview.checked_at).toLocaleString()}</p>
          <p className="mt-2 text-xs font-medium text-heading">
            {preview.required_unanswered} required {preview.required_unanswered === 1 ? "field needs" : "fields need"} manual review
          </p>
          {preview.resume && (
            <p className="mt-1 break-all text-xs text-muted">
              Resume selected · {preview.resume.filename} ({Math.ceil(preview.resume.size_bytes / 1024)} KB)
            </p>
          )}
          <ul className="mt-3 divide-y divide-slate-200 dark:divide-slate-700">
            {preview.fields.map((field) => (
              <li key={field.id} className="py-2.5">
                <p className="text-xs font-medium text-heading">{field.label}{field.required ? " · Required" : ""}</p>
                <p className="mt-1 text-[11px] text-muted">
                  {field.source || (field.status === "needs_input" ? "Your input" : "Optional")}
                  {field.reason ? ` · ${field.reason}` : ""}
                </p>
                {field.value && <p className="mt-1 whitespace-pre-wrap break-words text-sm text-body">{field.value}</p>}
                {!field.value && field.options.length > 0 && field.options.length <= 12 && (
                  <p className="mt-1 text-xs text-body">{field.options.join(" · ")}</p>
                )}
              </li>
            ))}
          </ul>
          {preview.preview_token && (
            <div className="mt-3">
              <AssistBtn busy={busy === "fill-live"} onClick={runGreenhouseLive} icon={<Upload className="h-3.5 w-3.5" />}>
                Fill reviewed values in Chrome
              </AssistBtn>
            </div>
          )}
        </section>
      )}

      {warnings.length > 0 && (
        <div className="space-y-2 rounded-2xl border border-amber-200 bg-amber-50/80 p-4 dark:border-amber-500/30 dark:bg-amber-950/30">
          <p className="flex items-center gap-1.5 text-sm font-semibold text-amber-800 dark:text-amber-200">
            <AlertTriangle className="h-4 w-4" /> Knock-out warnings (not blocks)
          </p>
          {warnings.map((w, i) => (
            <div key={`${w.category}-${i}`} className="text-xs text-amber-900 dark:text-amber-100">
              <span className="font-bold uppercase tracking-wide">{w.category}</span>
              <span className="mx-1 text-amber-500">·</span>
              {w.message}
            </div>
          ))}
        </div>
      )}

      {toneNotes && <p className="text-xs italic text-muted">Tone: {toneNotes}</p>}

      {answers.length > 0 && (
        <div className="space-y-3">
          {answers.map((a, i) => (
            <div key={`${i}-${a.question}`} className="glass-nested rounded-xl p-3">
              <p className="text-xs font-bold text-indigo-700 dark:text-indigo-300">{a.question}</p>
              <p className="mt-1 whitespace-pre-wrap text-sm text-body">{a.answer}</p>
              {(a.star_story_id || a.notes) && (
                <p className="mt-1 text-[10px] text-muted">
                  {a.star_story_id ? `STAR ${a.star_story_id} (score ${a.star_score ?? "—"})` : ""}
                  {a.notes ? ` · ${a.notes}` : ""}
                </p>
              )}
            </div>
          ))}
        </div>
      )}

      {fillResult && (
        <div className="rounded-2xl border border-indigo-100 bg-indigo-50/50 p-3 text-xs text-indigo-900 dark:border-indigo-500/20 dark:bg-indigo-950/30 dark:text-indigo-100">
          <p className="font-semibold">
            ATS assist · {String(fillResult.status)}
            {fillResult.submit_clicked ? " · submit was clicked (review carefully)" : " · no submit"}
          </p>
          <p className="mt-1 text-muted">
            {(fillResult.limitations as string[] | undefined)?.join(" · ")}
          </p>
          {fillResult.status === "filled_pending_review" && (
            <ul className="mt-2 space-y-1">
              {(fillResult.filled_fields as { label: string; filled: boolean; skipped_reason?: string | null }[]).map((field, index) => (
                <li key={index}>{field.label} · {field.filled ? "Verified in Chrome" : field.skipped_reason}</li>
              ))}
            </ul>
          )}
        </div>
      )}
    </div>
  );
}

function AssistBtn({
  children,
  onClick,
  busy,
  icon,
}: {
  children: React.ReactNode;
  onClick: () => void;
  busy?: boolean;
  icon: React.ReactNode;
}) {
  return (
    <button
      type="button"
      disabled={!!busy}
      onClick={onClick}
      className={cn(
        "inline-flex items-center gap-1.5 rounded-full bg-indigo-600 px-3 py-1.5 text-[11px] font-bold text-white shadow-sm hover:bg-indigo-500 disabled:opacity-60",
      )}
    >
      {busy ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : icon}
      {children}
    </button>
  );
}
