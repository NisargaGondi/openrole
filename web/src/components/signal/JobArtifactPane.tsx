"use client";

import { useEffect, useMemo, useState } from "react";
import {
  CheckCircle2,
  Copy,
  ExternalLink,
  Link2,
  Mail,
  Pencil,
  RefreshCw,
  Sparkles,
  Trash2,
  User,
} from "lucide-react";
import { ApplyAssistPanel } from "@/components/signal/ApplyAssistPanel";
import { CompanyLogo } from "@/components/signal/CompanyLogo";
import { FollowupPanel } from "@/components/signal/FollowupPanel";
import { FormattedText } from "@/components/signal/FormattedText";
import { InterviewPrepPanel } from "@/components/signal/InterviewPrepPanel";
import { QualifyPanel } from "@/components/signal/QualifyPanel";
import { ResumeAnalyzeButton } from "@/components/signal/ResumeAnalyzeButton";
import { ResumeComparePanel } from "@/components/signal/ResumeComparePanel";
import { ResumeAnalysisList } from "@/components/signal/ResumeScoreBadge";
import { StageRunButton } from "@/components/signal/StageRunButton";
import { api } from "@/lib/api";
import {
  JOB_ARTIFACTS,
  artifactAvailable,
  normalizeArtifactKey,
  tailoredDocumentCacheKey,
  tailoredDocumentHref,
  type JobArtifactKey,
} from "@/lib/jobArtifacts";
import { ResizableCard } from "@/components/signal/ResizableCard";
import { formatJobDate } from "@/lib/formatDate";
import type { Contact, JobDetail, OutreachDraft } from "@/lib/types";
import { cn } from "@/lib/utils";

type Props = {
  detail: JobDetail;
  artifact: JobArtifactKey;
  onArtifactChange: (key: JobArtifactKey) => void;
  onRefresh: () => void;
  onLog: (msg: string) => void;
};

export function JobArtifactPane({
  detail,
  artifact,
  onArtifactChange,
  onRefresh,
  onLog,
}: Props) {
  const job = detail.job;

  return (
    <ResizableCard storageKey="jobs-artifact-pane" fill minWidth={280} minHeight={240} className="h-full min-h-0">
    <div className="glass flex h-full min-h-0 flex-col overflow-hidden rounded-2xl">
      <div className="shrink-0 border-b glass-divider px-4 py-3">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="min-w-0">
            <p className="text-[10px] font-bold uppercase tracking-wide text-indigo-600">
              {job.company ?? "Company"}
            </p>
            <h2 className="truncate text-base font-bold text-slate-900 dark:text-white">{job.title}</h2>
            <p className="mt-0.5 text-[10px] text-slate-500">
              Scouted {formatJobDate(job.created_at)}
              <span className="mx-1 text-slate-300">·</span>
              Posted {formatJobDate(job.posted_at)}
            </p>
          </div>
          <div className="flex flex-wrap items-end gap-2">
            <label className="flex min-w-[12rem] flex-col gap-1">
              <span className="text-[10px] font-semibold uppercase tracking-wide text-slate-500">
                Artifact
              </span>
              <select
                value={normalizeArtifactKey(artifact)}
                onChange={(e) => onArtifactChange(normalizeArtifactKey(e.target.value))}
                className="rounded-xl border border-indigo-100 bg-white px-3 py-2 text-sm font-semibold text-slate-800 dark:border-indigo-500/30 dark:bg-slate-900 dark:text-white"
              >
                {JOB_ARTIFACTS.map((a) => {
                  const ready = artifactAvailable(a.key, job, detail);
                  return (
                    <option key={a.key} value={a.key}>
                      {a.label}
                      {ready ? " ✓" : ""}
                    </option>
                  );
                })}
              </select>
            </label>
          </div>
        </div>
        <p className="mt-1 text-[11px] text-slate-500">
          {JOB_ARTIFACTS.find((a) => a.key === normalizeArtifactKey(artifact))?.description}
        </p>
      </div>

      <div className="min-h-0 flex-1 overflow-y-auto p-4">
        {normalizeArtifactKey(artifact) === "people" && (
          <PeopleArtifact
            jobId={job.id}
            company={job.company}
            role={job.title}
            contacts={detail.contacts}
            drafts={detail.drafts}
            companyName={job.company ?? "Company"}
            companyDomain={job.company_domain}
            onRefresh={onRefresh}
            onLog={onLog}
          />
        )}
        {normalizeArtifactKey(artifact) === "qualify" && (
          <QualifyPanel job={job} onRefresh={onRefresh} onLog={onLog} />
        )}
        {normalizeArtifactKey(artifact) === "resume" && (
          <ResumeArtifact job={job} onRefresh={onRefresh} onLog={onLog} />
        )}
        {normalizeArtifactKey(artifact) === "application" && (
          <ApplyAssistPanel jobId={job.id} job={job} onLog={onLog} onRefresh={onRefresh} />
        )}
        {normalizeArtifactKey(artifact) === "interview" && (
          <InterviewPrepPanel job={job} onRefresh={onRefresh} onLog={onLog} />
        )}
        {normalizeArtifactKey(artifact) === "followups" && (
          <FollowupPanel job={job} onRefresh={onRefresh} onLog={onLog} />
        )}
        {normalizeArtifactKey(artifact) === "role" && (
          <RoleArtifact description={job.description} sourceUrl={job.source_url} />
        )}
      </div>
    </div>
    </ResizableCard>
  );
}

function PeopleArtifact({
  jobId,
  company,
  role,
  contacts,
  drafts,
  companyName,
  companyDomain,
  onRefresh,
  onLog,
}: {
  jobId: string;
  company: string | null;
  role: string | null;
  contacts: Contact[];
  drafts: OutreachDraft[];
  companyName: string;
  companyDomain: string | null;
  onRefresh: () => void;
  onLog: (m: string) => void;
}) {
  const [selectedId, setSelectedId] = useState<string | null>(null);

  useEffect(() => {
    if (!contacts.length) {
      setSelectedId(null);
      return;
    }
    setSelectedId((cur) => (cur && contacts.some((c) => c.id === cur) ? cur : contacts[0].id));
  }, [contacts]);

  const selected = contacts.find((c) => c.id === selectedId) ?? null;
  const contactDrafts = useMemo(() => {
    if (!selected) return [];
    const ids = new Set([selected.id, ...(selected.sibling_contact_ids ?? [])]);
    return drafts.filter((d) => ids.has(d.contact_id));
  }, [drafts, selected]);
  const researched = contacts.filter((c) => c.has_research).length;

  const stageActions = (
    <div className="flex flex-wrap gap-2 border-t border-slate-200/60 pt-3 dark:border-slate-700/60">
      <StageRunButton
        jobId={jobId}
        step="people"
        done={contacts.length > 0}
        company={company}
        role={role}
        onLog={onLog}
        onRefresh={onRefresh}
      />
      <StageRunButton
        jobId={jobId}
        step="research"
        done={researched > 0 && researched >= contacts.length}
        company={company}
        role={role}
        onLog={onLog}
        onRefresh={onRefresh}
      />
      <StageRunButton
        jobId={jobId}
        step="outreach"
        done={drafts.length > 0}
        company={company}
        role={role}
        onLog={onLog}
        onRefresh={onRefresh}
      />
    </div>
  );

  if (!contacts.length) {
    return (
      <div className="space-y-4">
        <p className="text-sm text-slate-600">
          No contacts yet. Run <strong>Find people</strong> below (only that stage — not the full pipeline).
        </p>
        {drafts.length > 0 ? (
          <div className="space-y-2">
            <h4 className="text-sm font-bold text-slate-800 dark:text-white">Outreach drafts</h4>
            {drafts.map((d) => (
              <DraftCard key={d.id} draft={d} onRefresh={onRefresh} onLog={onLog} showContact />
            ))}
          </div>
        ) : null}
        {stageActions}
      </div>
    );
  }

  return (
    <div className="flex min-h-[20rem] flex-col gap-3">
      <div className="flex min-h-0 flex-1 flex-col gap-3 lg:flex-row">
      <div className="w-full shrink-0 space-y-1 lg:w-56">
        {contacts.map((c) => {
          const email = c.careershift_email || c.email_ai_guess || c.email;
          return (
            <button
              key={c.id}
              type="button"
              onClick={() => setSelectedId(c.id)}
              className={cn(
                "mb-0.5 flex w-full items-start gap-2 rounded-lg px-2 py-2 text-left transition",
                selectedId === c.id
                  ? "glass-nested bg-white/55 ring-1 ring-white/60 dark:bg-white/10 dark:ring-white/15"
                  : "hover:bg-white/25 dark:hover:bg-white/5",
              )}
            >
              <User className="mt-0.5 h-3.5 w-3.5 shrink-0 text-indigo-500" />
              <div className="min-w-0 flex-1">
                <p className="text-xs font-semibold text-slate-900 dark:text-white">{c.full_name}</p>
                <p className="truncate text-[10px] text-slate-500">{c.title ?? "—"}</p>
                {email ? <p className="truncate text-[10px] text-indigo-600">{email}</p> : null}
              </div>
              {c.is_cmu_alumni ? (
                <span className="shrink-0 rounded-full bg-red-100 px-1.5 py-0.5 text-[8px] font-bold text-red-600">
                  Alumni
                </span>
              ) : null}
              {(c.shared_jobs?.length ?? 0) > 0 ? (
                <span
                  className="shrink-0 rounded-full bg-sky-100 px-1.5 py-0.5 text-[8px] font-bold text-sky-800 dark:bg-sky-950/50 dark:text-sky-200"
                  title={`Also network for: ${c.shared_jobs!.map((j) => j.title).join("; ")}`}
                >
                  +{c.shared_jobs!.length} role{c.shared_jobs!.length > 1 ? "s" : ""}
                </span>
              ) : null}
              {c.shared_jobs?.some((j) => j.outreach_sent) ? (
                <span
                  className="shrink-0 rounded-full bg-amber-100 px-1.5 py-0.5 text-[8px] font-bold text-amber-900"
                  title={`Already emailed for: ${c.shared_jobs!.filter((j) => j.outreach_sent).map((j) => j.title).join("; ")}`}
                >
                  reached
                </span>
              ) : null}
              {c.send_email_enabled ? (
                <span
                  className="shrink-0 rounded-full bg-emerald-100 px-1.5 py-0.5 text-[8px] font-bold text-emerald-800"
                  title="Send email ON for Cursor-assisted sending"
                >
                  send
                </span>
              ) : null}
              {c.employment_status === "departed" ? (
                <span
                  className="shrink-0 rounded-full bg-amber-100 px-1.5 py-0.5 text-[8px] font-bold text-amber-800"
                  title={c.employment_reason ?? "No longer at this company"}
                >
                  left
                </span>
              ) : null}
            </button>
          );
        })}
      </div>

      {selected ? (
        <ContactDetail
          contact={selected}
          companyName={companyName}
          companyDomain={companyDomain}
          drafts={contactDrafts}
          onRefresh={onRefresh}
          onLog={onLog}
        />
      ) : null}
      </div>
      {drafts.length > 0 ? (
        <div className="space-y-2 border-t border-slate-200/60 pt-3 dark:border-slate-700/60">
          <h4 className="text-sm font-bold text-slate-800 dark:text-white">
            All outreach drafts ({drafts.length})
          </h4>
          {drafts.map((d) => (
            <DraftCard key={d.id} draft={d} onRefresh={onRefresh} onLog={onLog} showContact />
          ))}
        </div>
      ) : null}
      {stageActions}
    </div>
  );
}

function ContactDetail({
  contact,
  companyName,
  companyDomain,
  drafts,
  onRefresh,
  onLog,
}: {
  contact: Contact;
  companyName: string;
  companyDomain: string | null;
  drafts: OutreachDraft[];
  onRefresh: () => void;
  onLog: (m: string) => void;
}) {
  const [csLoading, setCsLoading] = useState(false);
  const [copied, setCopied] = useState<string | null>(null);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [editingCs, setEditingCs] = useState(false);
  const [csDraft, setCsDraft] = useState("");
  const [sendBusy, setSendBusy] = useState(false);

  useEffect(() => {
    if (!confirmDelete) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setConfirmDelete(false);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [confirmDelete]);

  useEffect(() => {
    setEditingCs(false);
    setCsDraft(contact.careershift_email || "");
  }, [contact.id, contact.careershift_email]);

  const aiEmail =
    contact.email_ai_guess ||
    (contact.email_ai_generated !== false && contact.email && !contact.careershift_email
      ? contact.email
      : null) ||
    (contact.email && contact.email !== contact.careershift_email ? contact.email : null);
  const csEmail = contact.careershift_email || null;
  const sendEnabled = Boolean(contact.send_email_enabled);
  const emailDrafts = drafts.filter((d) => d.channel !== "linkedin");
  const linkedinDrafts = drafts.filter((d) => d.channel === "linkedin");

  const onCopy = (key: string, text: string) => {
    void navigator.clipboard.writeText(text);
    setCopied(key);
    setTimeout(() => setCopied(null), 2000);
  };

  const fetchCs = async () => {
    setCsLoading(true);
    try {
      await api.fetchCareerShiftEmail(contact.id, companyName);
      onLog(`CareerShift email fetched for ${contact.full_name}`);
      onRefresh();
    } catch (e) {
      onLog(String(e));
    } finally {
      setCsLoading(false);
    }
  };

  const saveCsManual = async () => {
    const next = csDraft.trim();
    try {
      await api.patchContact(contact.id, { careershift_email: next });
      onLog(
        next
          ? `Saved CareerShift email for ${contact.full_name}`
          : `Cleared CareerShift email for ${contact.full_name}`,
      );
      setEditingCs(false);
      onRefresh();
    } catch (e) {
      onLog(String(e));
    }
  };

  const toggleSendEmail = async () => {
    setSendBusy(true);
    try {
      const next = !sendEnabled;
      await api.patchContact(contact.id, { send_email_enabled: next });
      onLog(
        next
          ? `Send email ON for ${contact.full_name}`
          : `Send email OFF for ${contact.full_name}`,
      );
      onRefresh();
    } catch (e) {
      onLog(String(e));
    } finally {
      setSendBusy(false);
    }
  };

  return (
    <div className="min-w-0 flex-1 space-y-4">
      <div className="flex items-start gap-3">
        <CompanyLogo domain={companyDomain} company={companyName} size={44} circular />
        <div className="min-w-0 flex-1">
          <p className="text-xs font-bold uppercase text-indigo-600">{companyName}</p>
          <h3 className="text-lg font-bold text-slate-900 dark:text-white">{contact.full_name}</h3>
          <p className="text-sm text-slate-500">{contact.title ?? "—"}</p>
          <div className="mt-2 flex flex-wrap items-center gap-1.5">
            {contact.is_cmu_alumni ? (
              <span className="rounded-full bg-red-100 px-2 py-0.5 text-[10px] font-bold text-red-600">Alumni</span>
            ) : null}
            {contact.has_research ? (
              <span className="rounded-full bg-violet-100 px-2 py-0.5 text-[10px] font-bold text-violet-700">
                Researched
              </span>
            ) : null}
            {(contact.shared_jobs?.length ?? 0) > 0 ? (
              <span
                className="rounded-full bg-sky-100 px-2 py-0.5 text-[10px] font-bold text-sky-800 dark:bg-sky-950/50 dark:text-sky-200"
                title="Use one email mentioning all roles — this person is in your network for multiple jobs at this company."
              >
                Also for {contact.shared_jobs!.map((j) => j.title).join(" · ")}
              </span>
            ) : null}
            {contact.shared_jobs?.some((j) => j.outreach_sent) ? (
              <span
                className="rounded-full bg-amber-100 px-2 py-0.5 text-[10px] font-bold text-amber-900"
                title="Outreach already sent for another role at this company — mention both roles in one follow-up instead of a second cold email."
              >
                Already reached for{" "}
                {contact.shared_jobs!.filter((j) => j.outreach_sent).map((j) => j.title).join(" · ")}
              </span>
            ) : null}
            {contact.linkedin_url ? (
              <a
                href={contact.linkedin_url}
                target="_blank"
                rel="noreferrer"
                className="inline-flex items-center gap-1 rounded-full bg-[#0A66C2] px-2.5 py-1 text-[10px] font-bold text-white"
              >
                <Link2 className="h-3 w-3" /> LinkedIn
              </a>
            ) : null}
            {confirmDelete ? (
              <span className="inline-flex items-center gap-1 rounded-full border border-red-200 bg-red-50 px-2 py-1 text-[10px] dark:border-red-800 dark:bg-red-950/40">
                <button
                  type="button"
                  className="font-bold text-red-700"
                  onClick={async () => {
                    setConfirmDelete(false);
                    await api.deleteContact(contact.id);
                    onLog(`Deleted ${contact.full_name}`);
                    onRefresh();
                  }}
                >
                  Delete
                </button>
                <button
                  type="button"
                  className="font-semibold text-slate-600"
                  onClick={() => setConfirmDelete(false)}
                >
                  Cancel
                </button>
              </span>
            ) : (
              <button
                type="button"
                onClick={() => setConfirmDelete(true)}
                className="rounded-full border border-red-200 p-1 text-red-500"
                aria-label="Delete contact"
              >
                <Trash2 className="h-3.5 w-3.5" />
              </button>
            )}
          </div>
        </div>
      </div>

      {/* AI email — address visible next to copy */}
      <div className="rounded-xl border border-violet-200/80 bg-violet-50/70 p-3 dark:border-violet-500/30 dark:bg-violet-950/30">
        <div className="mb-2 flex flex-wrap items-center gap-2">
          <Mail className="h-3.5 w-3.5 text-violet-600" />
          <span className="text-[10px] font-bold uppercase tracking-wide text-violet-700 dark:text-violet-300">
            Email
          </span>
          <span className="inline-flex items-center gap-0.5 rounded-full bg-violet-100 px-2 py-0.5 text-[9px] font-bold text-violet-700 dark:bg-violet-900/60 dark:text-violet-200">
            <Sparkles className="h-2.5 w-2.5" /> AI gen
          </span>
        </div>
        {aiEmail ? (
          <div className="flex flex-wrap items-center gap-2">
            <code className="min-w-0 flex-1 truncate rounded-lg bg-white/80 px-2.5 py-1.5 text-sm font-semibold text-slate-800 dark:bg-slate-900/50 dark:text-slate-100">
              {aiEmail}
            </code>
            <button
              type="button"
              onClick={() => onCopy("ai", aiEmail)}
              className="inline-flex shrink-0 items-center gap-1 rounded-full border border-violet-300 bg-white px-3 py-1.5 text-xs font-semibold text-violet-700 hover:bg-violet-50 dark:border-violet-500/40 dark:bg-slate-900 dark:text-violet-200"
            >
              <Copy className="h-3.5 w-3.5" />
              {copied === "ai" ? "Copied!" : "Copy email"}
            </button>
          </div>
        ) : (
          <p className="text-xs text-violet-800/80 dark:text-violet-200/80">
            No AI email guess yet — run People discovery / research to generate one.
          </p>
        )}
      </div>

      {/* CareerShift email — separate space */}
      <div className="rounded-xl border border-emerald-200/80 bg-emerald-50/70 p-3 dark:border-emerald-500/30 dark:bg-emerald-950/25">
        <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-2">
            <Mail className="h-3.5 w-3.5 text-emerald-700" />
            <span className="text-[10px] font-bold uppercase tracking-wide text-emerald-800 dark:text-emerald-300">
              CareerShift email
            </span>
            {contact.careershift_email_manual ? (
              <span className="rounded-full bg-amber-100 px-2 py-0.5 text-[9px] font-bold text-amber-900 dark:bg-amber-900/50 dark:text-amber-100">
                Manual
              </span>
            ) : contact.careershift_email_fetched ? (
              <span className="rounded-full bg-emerald-100 px-2 py-0.5 text-[9px] font-bold text-emerald-800 dark:bg-emerald-900/50 dark:text-emerald-200">
                Fetched
              </span>
            ) : null}
          </div>
          <div className="flex flex-wrap items-center gap-1.5">
            <button
              type="button"
              onClick={() => {
                setCsDraft(csEmail || "");
                setEditingCs((v) => !v);
              }}
              className="inline-flex items-center gap-1 rounded-full border border-emerald-300 bg-white px-2.5 py-1 text-[10px] font-bold text-emerald-800 dark:border-emerald-500/40 dark:bg-slate-900 dark:text-emerald-200"
            >
              <Pencil className="h-3 w-3" />
              {editingCs ? "Cancel" : "Edit"}
            </button>
            <button
              type="button"
              onClick={fetchCs}
              disabled={csLoading}
              className="inline-flex items-center gap-1 rounded-full border border-emerald-300 bg-white px-2.5 py-1 text-[10px] font-bold text-emerald-800 disabled:opacity-60 dark:border-emerald-500/40 dark:bg-slate-900 dark:text-emerald-200"
            >
              <RefreshCw className={cn("h-3 w-3", csLoading && "animate-spin")} />
              {csLoading ? "Fetching…" : csEmail ? "Refresh" : "Fetch"}
            </button>
          </div>
        </div>
        {editingCs ? (
          <div className="flex flex-wrap items-center gap-2">
            <input
              type="email"
              value={csDraft}
              onChange={(e) => setCsDraft(e.target.value)}
              placeholder="name@company.com"
              className="min-w-0 flex-1 rounded-lg border border-emerald-300 bg-white px-2.5 py-1.5 text-sm font-semibold text-slate-800 outline-none focus:ring-2 focus:ring-emerald-400/50 dark:border-emerald-500/40 dark:bg-slate-900 dark:text-slate-100"
            />
            <button
              type="button"
              onClick={saveCsManual}
              className="inline-flex shrink-0 items-center gap-1 rounded-full border border-emerald-600 bg-emerald-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-emerald-700"
            >
              Save
            </button>
          </div>
        ) : csEmail ? (
          <div className="flex flex-wrap items-center gap-2">
            <code className="min-w-0 flex-1 truncate rounded-lg bg-white/80 px-2.5 py-1.5 text-sm font-semibold text-slate-800 dark:bg-slate-900/50 dark:text-slate-100">
              {csEmail}
            </code>
            <button
              type="button"
              onClick={() => onCopy("cs", csEmail)}
              className="inline-flex shrink-0 items-center gap-1 rounded-full border border-emerald-300 bg-white px-3 py-1.5 text-xs font-semibold text-emerald-800 hover:bg-emerald-50 dark:border-emerald-500/40 dark:bg-slate-900 dark:text-emerald-200"
            >
              <Copy className="h-3.5 w-3.5" />
              {copied === "cs" ? "Copied!" : "Copy"}
            </button>
          </div>
        ) : (
          <p className="text-xs text-emerald-900/75 dark:text-emerald-100/75">
            Not fetched yet — click Fetch, or Edit to paste the address from CareerShift.
          </p>
        )}
      </div>

      {/* Send-email opt-in for Cursor-assisted sending */}
      <div className="rounded-xl border border-slate-200/80 bg-slate-50/80 p-3 dark:border-slate-600/50 dark:bg-slate-900/40">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <p className="text-[10px] font-bold uppercase tracking-wide text-slate-600 dark:text-slate-300">
              Send email
            </p>
            <p className="mt-0.5 text-xs text-slate-500 dark:text-slate-400">
              {sendEnabled
                ? "On — included when you ask Cursor to send for this role."
                : "Off — Cursor will skip this person."}
            </p>
          </div>
          <button
            type="button"
            role="switch"
            aria-checked={sendEnabled}
            disabled={sendBusy}
            onClick={toggleSendEmail}
            className={cn(
              "relative inline-flex h-7 w-[3.25rem] shrink-0 items-center rounded-full transition",
              sendEnabled ? "bg-emerald-600" : "bg-slate-300 dark:bg-slate-600",
              sendBusy && "opacity-60",
            )}
          >
            <span
              className={cn(
                "inline-block h-5 w-5 rounded-full bg-white shadow transition",
                sendEnabled ? "translate-x-7" : "translate-x-1",
              )}
            />
          </button>
        </div>
      </div>

      {contact.research_hook ? (
        <p className="rounded-lg bg-violet-50 px-3 py-2 text-xs italic text-violet-900 dark:bg-violet-950/40 dark:text-violet-200">
          {contact.research_hook}
        </p>
      ) : null}

      <div>
        <h4 className="mb-2 text-sm font-bold text-slate-800 dark:text-white">
          Outreach message drafts
        </h4>
        {!drafts.length ? (
          <p className="text-sm text-slate-500">No drafts yet — run outreach from Signal or Jobs.</p>
        ) : (
          <div className="space-y-3">
            {emailDrafts.map((d) => (
              <DraftCard key={d.id} draft={d} onRefresh={onRefresh} onLog={onLog} />
            ))}
            {linkedinDrafts.map((d) => (
              <DraftCard key={d.id} draft={d} onRefresh={onRefresh} onLog={onLog} />
            ))}
          </div>
        )}
      </div>
    </div>
  );
}

function DraftCard({
  draft,
  onRefresh,
  onLog,
  showContact,
}: {
  draft: OutreachDraft;
  onRefresh: () => void;
  onLog: (m: string) => void;
  showContact?: boolean;
}) {
  const [copied, setCopied] = useState<string | null>(null);
  const [confirmDelete, setConfirmDelete] = useState(false);

  useEffect(() => {
    if (!confirmDelete) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setConfirmDelete(false);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [confirmDelete]);

  const onCopy = (key: string, text: string) => {
    void navigator.clipboard.writeText(text);
    setCopied(key);
    setTimeout(() => setCopied(null), 2000);
  };

  const hasSubject = Boolean(draft.subject?.trim());
  const copyBtnClass =
    "inline-flex items-center gap-1 rounded-full border border-indigo-200 px-2 py-1 text-[10px] font-semibold text-indigo-700 hover:bg-indigo-50 dark:border-indigo-500/40 dark:text-indigo-200 dark:hover:bg-indigo-950/40";

  return (
    <div className="glass-nested rounded-xl p-3">
      <div className="mb-2 flex flex-wrap items-center gap-2">
        {draft.channel === "linkedin" ? (
          <Link2 className="h-3.5 w-3.5 text-indigo-600" />
        ) : (
          <Mail className="h-3.5 w-3.5 text-indigo-600" />
        )}
        <span className="text-[10px] font-bold uppercase text-indigo-600">{draft.channel}</span>
        {showContact && draft.contact_name ? (
          <span className="text-xs font-semibold text-slate-700 dark:text-slate-200">
            {draft.contact_name}
          </span>
        ) : null}
        {draft.ai_generated !== false && (
          <span className="flex items-center gap-0.5 rounded-full bg-violet-100 px-2 py-0.5 text-[9px] font-bold text-violet-700">
            <Sparkles className="h-3 w-3" /> AI
          </span>
        )}
        {draft.needs_review ? (
          <span
            className="rounded-full bg-amber-100 px-2 py-0.5 text-[9px] font-bold text-amber-800 dark:bg-amber-500/20 dark:text-amber-200"
            title={[
              ...(draft.voice_issues ?? []),
              ...(draft.low_confidence_research
                ? ["Research on this person was low-confidence: double-check who they are."]
                : []),
            ].join("\n")}
          >
            Check before sending
          </span>
        ) : null}
        <div className="ml-auto flex flex-wrap items-center gap-1">
          {hasSubject ? (
            <>
              <button
                type="button"
                onClick={() => onCopy("subject", draft.subject!.trim())}
                className={copyBtnClass}
              >
                <Copy className="h-3 w-3" /> {copied === "subject" ? "Copied!" : "Copy subject"}
              </button>
              <button
                type="button"
                onClick={() => onCopy("body", draft.body)}
                className={copyBtnClass}
              >
                <Copy className="h-3 w-3" /> {copied === "body" ? "Copied!" : "Copy body"}
              </button>
            </>
          ) : (
            <button type="button" onClick={() => onCopy("body", draft.body)} className={copyBtnClass}>
              <Copy className="h-3 w-3" /> {copied === "body" ? "Copied!" : "Copy message"}
            </button>
          )}
        </div>
        {confirmDelete ? (
          <span className="inline-flex items-center gap-1 text-[10px]">
            <button
              type="button"
              className="font-bold text-red-600"
              onClick={async () => {
                setConfirmDelete(false);
                await api.deleteOutreach(draft.id);
                onLog("Draft deleted");
                onRefresh();
              }}
            >
              Delete
            </button>
            <button type="button" className="font-semibold text-slate-500" onClick={() => setConfirmDelete(false)}>
              Cancel
            </button>
          </span>
        ) : (
          <button
            type="button"
            onClick={() => setConfirmDelete(true)}
            className="rounded p-1 text-red-400 hover:bg-red-50 hover:text-red-600"
            aria-label="Delete draft"
          >
            <Trash2 className="h-3.5 w-3.5" />
          </button>
        )}
      </div>
      {draft.subject ? <p className="text-sm font-semibold text-slate-800 dark:text-white">{draft.subject}</p> : null}
      <pre className="mt-2 whitespace-pre-wrap font-sans text-xs leading-relaxed text-slate-700 dark:text-slate-300">
        {draft.body}
      </pre>
    </div>
  );
}

function ResumeArtifact({
  job,
  onRefresh,
  onLog,
}: {
  job: JobDetail["job"];
  onRefresh: () => void;
  onLog: (m: string) => void;
}) {
  const hasReports =
    Boolean(job.resume_analyses && Object.keys(job.resume_analyses).length) ||
    Boolean(job.resume_report);

  return (
    <div className="space-y-6">
      <div className="space-y-3">
        <h3 className="text-sm font-bold text-slate-800 dark:text-white">Resume match analysis</h3>
        {hasReports ? (
          <>
            <p className="flex items-center gap-1 text-xs text-emerald-600">
              <CheckCircle2 className="h-3.5 w-3.5" /> Resume analysis available
            </p>
            <ResumeAnalysisList job={job} />
          </>
        ) : (
          <p className="text-sm text-slate-600">
            No resume analysis yet. Run <strong>Analyze resume</strong> below — only that stage.
          </p>
        )}
        <div className="border-t border-slate-200/60 pt-3 dark:border-slate-700/60">
          <ResumeAnalyzeButton
            jobId={job.id}
            done={hasReports}
            company={job.company}
            role={job.title}
            sourceUrl={job.source_url}
            onLog={onLog}
            onRefresh={onRefresh}
          />
        </div>
      </div>
      <div className="border-t border-slate-200/60 pt-5 dark:border-slate-700/60">
        <ResumeComparePanel job={job} onRefresh={onRefresh} onLog={onLog} />
      </div>
      <DocumentsArtifact job={job} onRefresh={onRefresh} onLog={onLog} />
    </div>
  );
}

function DocumentsArtifact({
  job,
  onRefresh,
  onLog,
}: {
  job: JobDetail["job"];
  onRefresh: () => void;
  onLog: (m: string) => void;
}) {
  const [busy, setBusy] = useState(false);
  const docs = job.documents;
  const pdf = docs?.tailored_pdf_path;
  const html = docs?.html_path;
  const docCache = tailoredDocumentCacheKey(job);

  const tailor = async () => {
    setBusy(true);
    onLog("Generating career-ops tailored CV…");
    try {
      await api.tailorPdf(job.id);
      onLog("Tailored CV ready");
      onRefresh();
    } catch (e) {
      onLog(String(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="space-y-4">
      <div className="glass-nested rounded-2xl p-4">
        <p className="text-sm font-semibold text-heading">Tailored CV (career-ops)</p>
        <p className="mt-1 text-xs text-muted">
          Fact-gated CV via career-ops <code className="text-[10px]">build-cv-html</code>. Never invents
          claims.
        </p>
        {docs?.html_via ? (
          <p className="mt-2 text-[10px] text-muted">Render via: {docs.html_via}</p>
        ) : null}
        <div className="mt-3 flex flex-wrap gap-2">
          <button
            type="button"
            onClick={tailor}
            disabled={busy}
            className="btn-primary text-sm disabled:opacity-60"
          >
            {busy ? "Generating…" : pdf || html ? "Regenerate CV PDF" : "Generate CV PDF"}
          </button>
          {pdf ? (
            <a
              href={tailoredDocumentHref(job.id, "pdf", docCache)}
              target="_blank"
              rel="noreferrer"
              className="flex items-center gap-1 rounded-full border border-indigo-200 px-3 py-2 text-sm font-semibold text-indigo-700"
            >
              Download PDF <ExternalLink className="h-3.5 w-3.5" />
            </a>
          ) : null}
          {html ? (
            <a
              href={tailoredDocumentHref(job.id, "html", docCache)}
              target="_blank"
              rel="noreferrer"
              className="flex items-center gap-1 rounded-full border border-slate-200 px-3 py-2 text-sm font-semibold text-slate-600"
            >
              View HTML <ExternalLink className="h-3.5 w-3.5" />
            </a>
          ) : null}
        </div>
      </div>
      {docs?.cover_letter_text ? (
        <div className="glass-nested rounded-2xl p-4">
          <p className="mb-2 text-sm font-semibold">Cover letter</p>
          <pre className="whitespace-pre-wrap font-sans text-xs leading-relaxed text-slate-700 dark:text-slate-300">
            {docs.cover_letter_text}
          </pre>
        </div>
      ) : null}
    </div>
  );
}

function RoleArtifact({
  description,
  sourceUrl,
}: {
  description: string | null;
  sourceUrl: string | null;
}) {
  if (!description) {
    return <p className="text-sm text-slate-500">No job description stored for this role.</p>;
  }
  return (
    <div>
      {sourceUrl ? (
        <a
          href={sourceUrl}
          target="_blank"
          rel="noreferrer"
          className="mb-3 inline-flex items-center gap-1 text-xs font-semibold text-indigo-600 hover:underline"
        >
          Open original posting <ExternalLink className="h-3 w-3" />
        </a>
      ) : null}
      <FormattedText text={description} />
    </div>
  );
}
