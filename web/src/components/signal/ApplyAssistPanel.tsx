"use client";

import { useMemo, useState } from "react";
import {
  ChevronDown,
  CircleCheck,
  ExternalLink,
  FileText,
  Info,
  Link2,
  ListChecks,
  Radar,
  ShieldAlert,
  Sparkles,
  TriangleAlert,
  Upload,
} from "lucide-react";
import type { Job } from "@/lib/types";
import { formatDateTime, humanizeKey } from "@/components/signal/FormattedText";
import { Badge, Button, Skeleton } from "@/components/signal/ui";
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

export function ApplyAssistPanel(props: Props) {
  return <ApplicationEditor key={props.jobId} {...props} />;
}

function ApplicationEditor({ jobId, job, onLog, onRefresh }: Props) {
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

  const revision = JSON.stringify([jobId, job?.application_form?.scraped_at, draftStamp]);
  const [lastRevision, setLastRevision] = useState<string | null>(null);
  if (revision !== lastRevision) {
    setLastRevision(revision);
    const fromJob = questionsFromJob(job);
    if (fromJob) {
      setQuestions(fromJob);
      setScrapeMeta(
        `${plural(job?.application_form?.questions?.length ?? 0, "question")} from the last time the form was read.`,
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
  }

  const savedUrl = job?.apply_url || job?.ats?.manual_apply_url || job?.ats?.apply_url || "";
  const [lastUrl, setLastUrl] = useState(savedUrl);
  if (savedUrl !== lastUrl) {
    setLastUrl(savedUrl);
    setDirectApplyUrl(savedUrl);
  }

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
      onLog("Paste the employer's direct apply link first, for example the Greenhouse page behind LinkedIn Apply.");
      return;
    }
    setBusy("save-url");
    try {
      const res = await api.setApplyUrl(jobId, trimmed);
      onLog(
        `Saved the apply link${res.platform ? ` (${humanizeKey(res.platform)})` : ""}: ${res.apply_url}`,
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
      onLog("Paste the employer's direct apply link first.");
      return;
    }
    setBusy("save-scrape");
    try {
      await api.setApplyUrl(jobId, trimmed);
      onLog("Saved the apply link. Reading the form questions…");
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
          ? "Reading the form in a visible browser…"
          : "Reading the form questions…",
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
          ? res.drive.reached
            ? " after clicking through to the form"
            : " (couldn't click through to the form)"
          : "";
      const preserved = Boolean((res as { preserved_prior_form?: boolean }).preserved_prior_form);
      const note = res.opened
        ? `Found ${plural(res.field_count ?? 0, "field")} and ${plural(qs.length, "question")}${res.vendor ? ` on ${humanizeKey(res.vendor)}` : ""}${driveBit}.`
        : preserved && qs.length
          ? `Couldn't reach the live form${driveBit}, so your earlier ${plural(qs.length, "question")} were kept. Try a visible browser.`
          : `No application form found yet${res.vendor ? ` on ${humanizeKey(res.vendor)}` : ""}${driveBit}. Try a visible browser, or paste the direct apply link.`;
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
      onLog("No form questions yet. Load the form questions first.");
      return;
    }
    setBusy("knockouts");
    try {
      const res = await api.applyAssistKnockouts(jobId, qs);
      setWarnings(res.warnings || []);
      onLog(`Knock-out check: ${plural((res.warnings || []).length, "requirement")} to review. Nothing is blocked.`);
    } catch (e) {
      onLog(String(e));
    } finally {
      setBusy(null);
    }
  };

  const runDraft = async () => {
    let qs = questionList;
    if (!qs.length) {
      onLog("No questions yet. Reading the form first…");
      qs = await scrapeForm();
    }
    if (!qs.length) {
      onLog("Still no questions. Open the apply link, then try Load form questions again.");
      return;
    }
    setBusy("draft");
    try {
      const res = await api.applyAssistDraft(jobId, qs);
      setAnswers(res.draft?.answers || []);
      setToneNotes(res.draft?.tone_notes || "");
      setWarnings(res.knockout_warnings || res.draft?.knockout_warnings || []);
      onLog(`Drafted ${plural((res.draft?.answers || []).length, "answer")}. Review them before filling.`);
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
      onLog(`STAR stories synced: ${res.story_count} total, ${res.added} added, ${res.updated} updated.`);
    } catch (e) {
      onLog(String(e));
    } finally {
      setBusy(null);
    }
  };

  const resolveAts = async () => {
    setBusy("resolve");
    try {
      onLog("Finding the employer's direct apply link…");
      const res = await api.resolveApplyUrl(jobId, { live: true, headless: true });
      onLog(
        `Found the apply link${res.platform ? ` (${humanizeKey(res.platform)})` : ""}: ${res.apply_url}`,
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

  const busyAny = busy !== null;
  const dedupedWarnings = dedupeWarnings(warnings);
  // One primary action at a time: load questions, then draft, then preview.
  const primary: "scrape" | "draft" | "preview" = !questionList.length
    ? "scrape"
    : !answers.length
      ? "draft"
      : "preview";
  const fillStatus = fillResult ? String(fillResult.status ?? "") : "";

  return (
    <div className="space-y-4">
      <section className="glass-nested rounded-2xl p-4" aria-label="Application form">
        <div className="flex flex-wrap items-center gap-2">
          <h3 className="text-sm font-semibold text-heading">Application form</h3>
          {atsVendor ? <Badge tone="info">{humanizeKey(atsVendor)}</Badge> : null}
          {applyUrl ? (
            <Badge tone={isUserManual ? "success" : "neutral"}>
              {isUserManual ? "Set by you" : "Found automatically"}
            </Badge>
          ) : null}
        </div>
        <p className="mt-1 max-w-[75ch] text-xs text-muted">
          Load the form questions, draft answers, then preview the form and fill the reviewed values in Chrome. You
          finish and submit it yourself.
        </p>

        {applyUrl || boardUrl ? (
          <dl className="mt-3 grid grid-cols-[auto_minmax(0,1fr)] gap-x-3 gap-y-1 text-xs">
            {applyUrl ? (
              <>
                <dt className="text-muted">Apply link</dt>
                <dd className="min-w-0">
                  <ExternalAnchor href={applyUrl} />
                </dd>
              </>
            ) : null}
            {boardUrl && boardUrl !== applyUrl ? (
              <>
                <dt className="text-muted">Job board</dt>
                <dd className="min-w-0">
                  <ExternalAnchor href={boardUrl} />
                </dd>
              </>
            ) : null}
          </dl>
        ) : null}

        <Disclosure label="Change apply link" className="mt-3">
          <label className="block text-[11px] font-medium text-heading" htmlFor={`direct-apply-${jobId}`}>
            Direct apply link
          </label>
          <input
            id={`direct-apply-${jobId}`}
            type="url"
            value={directApplyUrl}
            onChange={(e) => setDirectApplyUrl(e.target.value)}
            placeholder="https://job-boards.greenhouse.io/company/jobs/123"
            className={cn(
              "mt-1 h-8 w-full rounded-lg border px-2.5 text-sm text-body outline-none transition",
              "border-slate-200/80 bg-white/70 focus-visible:ring-2 focus-visible:ring-sky-500/40",
              "dark:border-white/10 dark:bg-white/[0.03]",
            )}
          />
          <div className="mt-2 flex flex-wrap gap-2">
            <Button
              size="sm"
              variant="secondary"
              icon={<Link2 className="h-3.5 w-3.5" />}
              loading={busy === "save-url"}
              disabled={busyAny}
              onClick={() => void saveApplyUrl()}
            >
              Save
            </Button>
            <Button
              size="sm"
              variant="secondary"
              icon={<Radar className="h-3.5 w-3.5" />}
              loading={busy === "save-scrape"}
              disabled={busyAny}
              onClick={() => void saveAndScrape()}
            >
              Save and load questions
            </Button>
          </div>
        </Disclosure>

        {job?.readiness?.application_error ? (
          <p className="mt-3 flex gap-1.5 rounded-lg bg-amber-500/[0.07] p-2 text-xs text-amber-800 dark:bg-amber-500/10 dark:text-amber-300">
            <TriangleAlert aria-hidden className="mt-0.5 h-3.5 w-3.5 shrink-0" />
            <span className="min-w-0">
              The application draft couldn&apos;t be finished. {job.readiness.application_error}
            </span>
          </p>
        ) : null}

        <div className="mt-4">
          <label htmlFor={`form-questions-${jobId}`} className="flex items-baseline gap-1.5 text-xs font-semibold text-heading">
            Form questions
            {questionList.length ? (
              <span className="font-normal tabular-nums text-muted">{questionList.length}</span>
            ) : null}
          </label>
          {scrapeMeta ? <p className="mt-0.5 text-[11px] text-muted">{scrapeMeta}</p> : null}
          <textarea
            id={`form-questions-${jobId}`}
            value={questions}
            onChange={(e) => setQuestions(e.target.value)}
            rows={6}
            className={cn(
              "mt-1.5 w-full rounded-lg border px-3 py-2 text-sm leading-relaxed text-body outline-none transition",
              "border-slate-200/80 bg-white/70 focus-visible:ring-2 focus-visible:ring-sky-500/40",
              "dark:border-white/10 dark:bg-white/[0.03]",
            )}
            placeholder="One question per line. Load form questions reads them from the employer's form."
          />
          {!questionList.length ? (
            <p className="mt-1 text-[11px] text-muted">
              No questions yet. Load them from the form, or Draft answers loads them first.
            </p>
          ) : null}
        </div>

        <div className="mt-3 flex flex-wrap gap-2">
          <Button
            size="sm"
            variant={primary === "scrape" ? "primary" : "secondary"}
            icon={<Radar className="h-3.5 w-3.5" />}
            loading={busy === "scrape"}
            disabled={busyAny}
            onClick={() => void scrapeForm({ headless: true })}
          >
            Load form questions
          </Button>
          <Button
            size="sm"
            variant={primary === "draft" ? "primary" : "secondary"}
            icon={<FileText className="h-3.5 w-3.5" />}
            loading={busy === "draft"}
            disabled={busyAny}
            onClick={() => void runDraft()}
          >
            {answers.length ? "Redraft answers" : "Draft answers"}
          </Button>
          <Button
            size="sm"
            variant={primary === "preview" ? "primary" : "secondary"}
            icon={<ListChecks className="h-3.5 w-3.5" />}
            loading={busy === "preview"}
            disabled={busyAny}
            onClick={() => void loadPreview()}
          >
            Preview application
          </Button>
        </div>

        <Disclosure label="More actions" className="mt-2">
          <div className="flex flex-wrap gap-2">
            <Button
              size="sm"
              variant="ghost"
              icon={<Link2 className="h-3.5 w-3.5" />}
              loading={busy === "resolve"}
              disabled={busyAny}
              onClick={() => void resolveAts()}
            >
              Find direct apply link
            </Button>
            <Button
              size="sm"
              variant="ghost"
              icon={<Radar className="h-3.5 w-3.5" />}
              disabled={busyAny}
              onClick={() => void scrapeForm({ headless: false })}
              title="Opens a browser window you can watch"
            >
              Load in a visible browser
            </Button>
            <Button
              size="sm"
              variant="ghost"
              icon={<ShieldAlert className="h-3.5 w-3.5" />}
              loading={busy === "knockouts"}
              disabled={busyAny}
              onClick={() => void runKnockouts()}
            >
              Check knock-outs
            </Button>
            <Button
              size="sm"
              variant="ghost"
              icon={<Sparkles className="h-3.5 w-3.5" />}
              loading={busy === "star"}
              disabled={busyAny}
              onClick={() => void syncStar()}
            >
              Sync STAR stories
            </Button>
          </div>
        </Disclosure>
      </section>

      {previewError ? (
        <div role="alert" className="flex gap-1.5 rounded-xl bg-rose-500/[0.07] p-3 text-xs text-rose-800 dark:bg-rose-500/10 dark:text-rose-200">
          <TriangleAlert aria-hidden className="mt-0.5 h-3.5 w-3.5 shrink-0" />
          <span className="min-w-0 flex-1">{previewError}</span>
        </div>
      ) : null}

      {busy === "preview" ? (
        <section className="glass-nested space-y-2 rounded-2xl p-4" aria-busy aria-label="Loading application preview">
          <Skeleton className="h-4 w-48" />
          <Skeleton className="h-3 w-32" />
          <Skeleton className="h-10 w-full" />
          <Skeleton className="h-10 w-full" />
          <Skeleton className="h-10 w-4/5" />
        </section>
      ) : null}

      {preview?.job_id === jobId ? (
        <section className="glass-nested rounded-2xl p-4" aria-label="Application preview">
          <div className="flex flex-wrap items-start justify-between gap-2">
            <div className="min-w-0">
              <h3 className="text-sm font-semibold text-heading">Application preview</h3>
              <p className="mt-0.5 text-xs text-muted">Checked {formatDateTime(preview.checked_at)}</p>
            </div>
            <a
              href={preview.url}
              target="_blank"
              rel="noreferrer"
              className="inline-flex h-7 items-center gap-1 rounded-lg px-2 text-xs font-medium text-sky-700 outline-none hover:underline focus-visible:ring-2 focus-visible:ring-sky-500/40 dark:text-sky-300"
            >
              Open employer form <ExternalLink aria-hidden className="h-3 w-3" />
            </a>
          </div>
          <div className="mt-2 flex flex-wrap items-center gap-2 text-xs">
            <Badge tone={preview.required_unanswered ? "warn" : "success"} className="tabular-nums">
              {preview.required_unanswered
                ? `${plural(preview.required_unanswered, "required field")} to fill yourself`
                : "Every required field has a value"}
            </Badge>
            {preview.resume ? (
              <span className="min-w-0 truncate text-muted" title={preview.resume.filename}>
                Resume: {preview.resume.filename} ({Math.ceil(preview.resume.size_bytes / 1024)} KB)
              </span>
            ) : null}
          </div>
          <ul className="mt-3 divide-y divide-slate-200/70 dark:divide-white/10">
            {preview.fields.map((field) => (
              <li key={field.id} className="py-2.5">
                <div className="flex flex-wrap items-center gap-1.5">
                  <p className="min-w-0 text-sm font-medium text-heading">{field.label}</p>
                  {field.required ? <Badge>Required</Badge> : null}
                  {field.status === "needs_input" ? <Badge tone="warn">Needs your input</Badge> : null}
                </div>
                <p className="mt-0.5 text-[11px] text-muted">
                  {[fieldSourceLabel(field.source, field.status), field.reason ? cleanReason(field.reason) : null]
                    .filter(Boolean)
                    .join(" · ")}
                </p>
                {field.value ? (
                  <p className="mt-1 max-w-[75ch] whitespace-pre-wrap break-words text-sm leading-relaxed text-body">
                    {field.value}
                  </p>
                ) : null}
                {!field.value && field.options.length > 0 && field.options.length <= 12 ? (
                  <p className="mt-1 text-xs text-body">Options: {field.options.join(", ")}</p>
                ) : null}
              </li>
            ))}
          </ul>
          {preview.preview_token ? (
            <div className="mt-3 flex flex-wrap items-center gap-2">
              <Button
                variant="primary"
                size="sm"
                icon={<Upload className="h-3.5 w-3.5" />}
                loading={busy === "fill-live"}
                disabled={busyAny}
                onClick={() => void runGreenhouseLive()}
              >
                Fill reviewed values in Chrome
              </Button>
              <span className="text-[11px] text-muted">Chrome stays open. You submit.</span>
            </div>
          ) : null}
        </section>
      ) : null}

      {dedupedWarnings.length > 0 ? (
        <section className="rounded-xl bg-amber-500/[0.07] p-3 dark:bg-amber-500/10" aria-label="Knock-out questions">
          <h3 className="flex items-baseline gap-1.5 text-xs font-semibold text-amber-800 dark:text-amber-300">
            Knock-out questions to review
            <span className="font-normal tabular-nums opacity-70">{dedupedWarnings.length}</span>
          </h3>
          <ul className="mt-2 space-y-1.5">
            {dedupedWarnings.map((w, i) => {
              const Icon = w.severity === "info" ? Info : TriangleAlert;
              return (
                <li key={`${w.category}-${i}`} className="flex gap-2 text-sm leading-relaxed text-body" title={w.text || undefined}>
                  <Icon
                    aria-hidden
                    className={cn(
                      "mt-[3px] h-3.5 w-3.5 shrink-0",
                      w.severity === "info" ? "text-slate-400" : "text-amber-500 dark:text-amber-400",
                    )}
                  />
                  <span className="min-w-0">
                    <span className="font-medium text-heading">{knockoutCategory(w.category)}: </span>
                    {cleanKnockoutMessage(w.message)}
                  </span>
                </li>
              );
            })}
          </ul>
          <p className="mt-2 text-xs text-muted">These are flags to check, not blocks. Nothing stops you from applying.</p>
        </section>
      ) : null}

      {answers.length > 0 ? <AnswerList answers={answers} toneNotes={toneNotes} /> : null}

      {fillResult ? (
        <section
          className="rounded-xl border border-slate-200/70 p-3 text-xs dark:border-white/10"
          aria-label="Form fill result"
        >
          <p className="flex items-center gap-1.5 text-sm font-semibold text-heading">
            {fillStatus === "submit_unconfirmed" ? (
              <TriangleAlert aria-hidden className="h-3.5 w-3.5 text-amber-600 dark:text-amber-400" />
            ) : (
              <CircleCheck aria-hidden className="h-3.5 w-3.5 text-emerald-600 dark:text-emerald-400" />
            )}
            {fillStatusLabel(fillStatus)}
          </p>
          <p className="mt-1 text-muted">
            {fillResult.submit_clicked
              ? (fillStatus === "submitted" ? "The employer confirmed receipt." : "Check the employer page or your email before trying again.")
              : "Nothing was submitted."}
          </p>
          {(fillResult.limitations as string[] | undefined)?.length ? (
            <ul className="mt-1.5 list-disc space-y-0.5 pl-4 text-muted">
              {(fillResult.limitations as string[]).map((l) => (
                <li key={l}>{l}</li>
              ))}
            </ul>
          ) : null}
          {fillStatus === "filled_pending_review" ? (
            <ul className="mt-2 divide-y divide-slate-200/70 dark:divide-white/10">
              {(fillResult.filled_fields as { label: string; filled: boolean; skipped_reason?: string | null }[]).map(
                (field, index) => (
                  <li key={index} className="flex items-center justify-between gap-2 py-1.5">
                    <span className="min-w-0 truncate text-body" title={field.label}>
                      {field.label}
                    </span>
                    {field.filled ? (
                      <Badge tone="success">Filled</Badge>
                    ) : (
                      <span className="shrink-0 text-muted">{field.skipped_reason ? cleanReason(field.skipped_reason) : "Skipped"}</span>
                    )}
                  </li>
                ),
              )}
            </ul>
          ) : null}
        </section>
      ) : null}
    </div>
  );
}

function plural(n: number, one: string, many = `${one}s`) {
  return `${n} ${n === 1 ? one : many}`;
}

function ExternalAnchor({ href }: { href: string }) {
  let display = href;
  try {
    const u = new URL(href);
    display = `${u.hostname.replace(/^www\./, "")}${u.pathname === "/" ? "" : u.pathname}`;
  } catch {
    /* keep raw */
  }
  return (
    <a
      href={href}
      target="_blank"
      rel="noreferrer"
      title={href}
      className="inline-flex max-w-full items-center gap-1 rounded font-medium text-sky-700 outline-none hover:underline focus-visible:ring-2 focus-visible:ring-sky-500/40 dark:text-sky-300"
    >
      <span className="truncate">{display}</span>
      <ExternalLink aria-hidden className="h-3 w-3 shrink-0" />
    </a>
  );
}

function Disclosure({
  label,
  className,
  children,
}: {
  label: string;
  className?: string;
  children: React.ReactNode;
}) {
  return (
    <details className={cn("group", className)}>
      <summary
        className={cn(
          "-ml-1 inline-flex h-7 cursor-pointer list-none items-center gap-1 rounded-lg px-1 text-xs font-medium text-slate-600 outline-none transition-colors",
          "hover:text-slate-900 focus-visible:ring-2 focus-visible:ring-sky-500/40 dark:text-slate-300 dark:hover:text-white [&::-webkit-details-marker]:hidden",
        )}
      >
        <ChevronDown aria-hidden className="h-3.5 w-3.5 transition group-open:rotate-180" />
        {label}
      </summary>
      <div className="mt-1.5">{children}</div>
    </details>
  );
}

const KNOCKOUT_LABELS: Record<string, string> = {
  sponsorship: "Sponsorship",
  work_authorization: "Work authorization",
  salary: "Salary",
  degree: "Degree",
  years_experience: "Years of experience",
  location: "Location",
  clearance: "Security clearance",
};

function knockoutCategory(category: string): string {
  return KNOCKOUT_LABELS[category] ?? humanizeKey(category);
}

function cleanKnockoutMessage(message: string): string {
  return message
    .replace(/\s*[(\[]?\s*warn[- ]only\s*[)\]]?\s*[.;:—–-]?/gi, " ")
    .replace(/\bJD\b/g, "job description")
    .replace(/\s{2,}/g, " ")
    .trim();
}

function dedupeWarnings(warnings: KnockoutWarning[]): KnockoutWarning[] {
  const seen = new Set<string>();
  return warnings.filter((w) => {
    const key = `${w.category}|${cleanKnockoutMessage(w.message)}`;
    if (seen.has(key)) return false;
    seen.add(key);
    return true;
  });
}

function fieldSourceLabel(source: string | null | undefined, status: string | null | undefined): string {
  if (source) return /^[a-z0-9]+(?:_[a-z0-9]+)+$/.test(source) ? humanizeKey(source) : source;
  switch (status) {
    case "needs_input":
      return "Your input";
    case "attachment":
      return "Attachment";
    case "proposed":
      return "Proposed";
    default:
      return "Optional, left blank";
  }
}

function cleanReason(reason: string): string {
  return /^[a-z0-9]+(?:_[a-z0-9]+)+$/.test(reason) ? humanizeKey(reason) : reason;
}

const FILL_STATUS_LABELS: Record<string, string> = {
  filled_pending_review: "Filled in Chrome, waiting for your review",
  submitted: "Application submitted",
  submit_unconfirmed: "Submission needs verification",
  dry_run: "Test run, nothing filled",
  scraped: "Form read",
  no_form: "No form found",
};

function fillStatusLabel(status: string): string {
  return FILL_STATUS_LABELS[status] ?? (status ? humanizeKey(status) : "Form fill finished");
}

/** "Your standing answer (CANDIDATE_WORK_AUTHORIZED_US)." → "Your standing answer." */
function cleanNote(note: string): string {
  return note
    .replace(/\s*\((?:CANDIDATE|OPENROLE)_[A-Z0-9_]+\)/g, "")
    .replace(/\s*\(score\s+[\d.]+\)/i, "")
    .trim();
}

const ANSWERS_SHOWN = 8;

function AnswerList({ answers, toneNotes }: { answers: DraftAnswer[]; toneNotes: string }) {
  const [open, setOpen] = useState(false);
  const shown = useMemo(
    () => (open || answers.length <= ANSWERS_SHOWN + 1 ? answers : answers.slice(0, ANSWERS_SHOWN)),
    [answers, open],
  );
  const needYou = answers.filter((a) => !a.answer?.trim()).length;

  return (
    <section aria-label="Drafted answers">
      <div className="mb-2 flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
        <h3 className="flex items-baseline gap-1.5 text-xs font-semibold text-heading">
          Drafted answers
          <span className="font-normal tabular-nums text-muted">{answers.length}</span>
        </h3>
        {needYou ? <span className="text-[11px] text-amber-700 dark:text-amber-300">{needYou} need your answer</span> : null}
      </div>
      {toneNotes ? <p className="mb-2 max-w-[75ch] text-xs text-muted">Tone: {toneNotes}</p> : null}
      <ul className="divide-y divide-slate-200/70 rounded-xl border border-slate-200/70 dark:divide-white/10 dark:border-white/10">
        {shown.map((a, i) => {
          const answer = a.answer?.trim();
          const note = a.notes ? cleanNote(a.notes) : "";
          // STAR matches only matter once there is an answer; the id stays in the tooltip.
          const showStar = Boolean(answer && a.star_story_id) && !/STAR match/i.test(a.notes ?? "");
          return (
            <li key={`${i}-${a.question}`} className="px-3 py-2.5">
              <p className="text-sm font-medium leading-snug text-heading">{a.question}</p>
              {answer ? (
                <p className="mt-1 max-w-[75ch] whitespace-pre-wrap text-sm leading-relaxed text-body">{answer}</p>
              ) : (
                <p className="mt-1 flex gap-1.5 text-sm text-amber-800 dark:text-amber-300">
                  <TriangleAlert aria-hidden className="mt-[3px] h-3.5 w-3.5 shrink-0" />
                  <span className="min-w-0">{note || "Answer this yourself."}</span>
                </p>
              )}
              {(answer && note) || showStar ? (
                <p className="mt-1 text-[11px] text-muted" title={a.star_story_id ?? undefined}>
                  {[showStar ? `STAR story${a.star_score != null ? `, score ${a.star_score}` : ""}` : null, answer ? note : null]
                    .filter(Boolean)
                    .join(" · ")}
                </p>
              ) : null}
            </li>
          );
        })}
      </ul>
      {shown.length < answers.length || open ? (
        <Button
          variant="ghost"
          size="sm"
          className="mt-1"
          aria-expanded={open}
          icon={<ChevronDown className={cn("h-3.5 w-3.5 transition", open && "rotate-180")} />}
          onClick={() => setOpen((v) => !v)}
        >
          {open ? "Show less" : `Show all ${answers.length} answers`}
        </Button>
      ) : null}
    </section>
  );
}
