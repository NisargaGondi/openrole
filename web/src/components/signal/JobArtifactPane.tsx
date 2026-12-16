"use client";

import { useEffect, useMemo, useState } from "react";
import {
  CheckCircle2,
  BriefcaseBusiness, ClipboardCheck, Users, FileText, ListChecks, MessagesSquare, CalendarDays,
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
import { Select } from "@/components/signal/FilterControls";
import { Badge, Button, IconButton } from "@/components/signal/ui";
import { VisaTags } from "@/components/signal/VisaTags";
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
  type JobArtifactKey,
} from "@/lib/jobArtifacts";
import { ResizableCard } from "@/components/signal/ResizableCard";
import { formatJobDate } from "@/lib/formatDate";
import type { Contact, JobDetail, OutreachDraft } from "@/lib/types";
import { cn } from "@/lib/utils";

/** Link styled like <Button variant="secondary" size="sm"> (Button renders a <button>). */
const LINK_BUTTON_SM =
  "inline-flex h-7 shrink-0 items-center justify-center gap-1 whitespace-nowrap rounded-lg border border-slate-200/80 bg-white/60 px-2.5 text-[11px] font-semibold text-slate-700 outline-none transition hover:border-slate-300 hover:bg-white/90 hover:text-slate-900 dark:hover:text-white focus-visible:ring-2 focus-visible:ring-sky-500/40 dark:border-white/10 dark:bg-white/[0.04] dark:text-slate-200 dark:hover:border-white/20 dark:hover:bg-white/[0.08]";

const reportIcons = {
  role: BriefcaseBusiness, qualify: ClipboardCheck, people: Users, resume: FileText,
  application: ListChecks, interview: MessagesSquare, followups: CalendarDays,
};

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
          <div className="flex min-w-0 flex-[1_1_15rem] items-start gap-3">
            <CompanyLogo domain={job.company_domain} company={job.company} size={36} className="mt-0.5" />
            <div className="min-w-0 flex-1">
              <p className="truncate text-xs font-medium text-muted" title={job.company ?? undefined}>
                {job.company ?? "Company"}
              </p>
              <h2 title={job.title} className="text-base font-semibold leading-snug text-heading [overflow-wrap:anywhere]">
                {job.title}
              </h2>
              {job.locations?.length ? (
                <p className="mt-1 text-xs leading-relaxed text-body [overflow-wrap:anywhere]">{job.locations.join(" · ")}</p>
              ) : null}
              <p className="mt-1 text-xs leading-relaxed text-muted">
                {job.posted_at ? `Posted ${formatJobDate(job.posted_at)}` : "Post date unknown"}
                {" · "}Scouted {formatJobDate(job.created_at)}
              </p>
              <VisaTags visa={job.visa} size="sm" className="mt-1.5" />
            </div>
          </div>
          <div className="flex shrink-0 flex-wrap items-end gap-2">
            <Select
              label="Role report"
              value={normalizeArtifactKey(artifact)}
              onChange={(key) => onArtifactChange(normalizeArtifactKey(key))}
              align="right"
              menuWidth={255}
              options={JOB_ARTIFACTS.map((report) => {
                const Icon = reportIcons[report.key];
                return {
                  value: report.key,
                  label: report.label,
                  hint: report.description,
                  icon: <Icon className="h-3.5 w-3.5" />,
                  status: report.key === "people" && job.outreach_sent ? "Sent"
                    : report.key === "application" && job.status === "applied" ? "Applied"
                    : artifactAvailable(report.key, job, detail) ? "Ready" : undefined,
                  statusTone: "ok",
                };
              })}
            />
          </div>
        </div>
      </div>

      <div key={job.id} className="min-h-0 flex-1 overflow-y-auto p-4">
        {normalizeArtifactKey(artifact) === "people" && (
          <PeopleArtifact
            key={job.id}
            recommendation={job.recommended_contact}
            paused={job.application_review?.paused ? job.application_review.reason : undefined}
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
  recommendation,
  paused,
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
  recommendation?: JobDetail["job"]["recommended_contact"];
  paused?: string;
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

  const pick = contacts.find((c) => c.id === recommendation?.contact_id);
  const ordered = pick ? [pick, ...contacts.filter((c) => c.id !== pick.id)] : contacts;
  const selected = contacts.find((c) => c.id === selectedId) ?? ordered[0] ?? null;
  const contactDrafts = useMemo(() => {
    if (!selected) return [];
    const ids = new Set([selected.id, ...(selected.sibling_contact_ids ?? [])]);
    return drafts.filter((d) => ids.has(d.contact_id));
  }, [drafts, selected]);
  const researched = contacts.filter((c) => c.has_research).length;
  // People already messaged for this role (sent, replied or no response).
  const reachedHere = useMemo(
    () => new Set(drafts.filter((d) => personDraftAction([d]) === null).map((d) => d.contact_id)),
    [drafts],
  );

  const stageActions = (
    <div className="flex flex-wrap gap-2">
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
        {stageActions}
        <p className="text-sm text-body">
          No contacts yet. <strong>Find people</strong> searches for them. It does not research or draft.
        </p>
        {drafts.length > 0 ? (
          <div className="space-y-2">
            <h4 className="text-sm font-semibold text-heading">Messages</h4>
            {drafts.map((d) => (
              <DraftCard key={d.id} draft={d} onRefresh={onRefresh} onLog={onLog} showContact />
            ))}
          </div>
        ) : null}
      </div>
    );
  }

  return (
    <div className="flex min-h-[20rem] flex-col gap-3">
      {paused ? <p className="text-sm text-body">{paused}</p> : pick && recommendation ? (
        <button
          type="button"
          className="rounded-lg border border-sky-200 bg-sky-50 px-3 py-2 text-left text-sm text-sky-900 hover:border-sky-400 dark:border-sky-900 dark:bg-sky-950/40 dark:text-sky-100"
          onClick={() => setSelectedId(pick.id)}
        >
          <strong>Start with {pick.full_name}</strong>
          {" · "}{recommendation.channel === "email" ? "Email" : "LinkedIn"}
          <span className="block text-xs text-body">{recommendation.reason}</span>
        </button>
      ) : recommendation === null ? (
        <p className="text-sm text-muted">No verified contact to recommend yet. Check current roles and contact details first.</p>
      ) : null}
      <div className="flex min-h-0 flex-1 flex-col gap-3 lg:flex-row">
      <div className="w-full shrink-0 space-y-1 lg:w-56">
        {ordered.map((c) => {
          const email = c.careershift_email || c.email_ai_guess || c.email;
          return (
            <button
              key={c.id}
              type="button"
              onClick={() => setSelectedId(c.id)}
              className={cn(
                "mb-0.5 flex w-full items-start gap-2 rounded-xl px-2 py-2 text-left outline-none transition focus-visible:ring-2 focus-visible:ring-sky-500/40",
                selected?.id === c.id
                  ? "bg-sky-500/[0.08] ring-1 ring-inset ring-sky-500/25 dark:bg-sky-400/[0.08] dark:ring-sky-400/25"
                  : "hover:bg-slate-500/[0.06] dark:hover:bg-white/[0.04]",
              )}
            >
              <User className="mt-0.5 h-3.5 w-3.5 shrink-0 text-slate-400" aria-hidden />
              <div className="min-w-0 flex-1">
                <p className="truncate text-xs font-semibold text-heading" title={c.full_name}>{c.full_name}</p>
                <p className="truncate text-[11px] text-muted" title={c.title ?? undefined}>{c.title ?? "No title"}</p>
                {email ? <p className="truncate text-[11px] text-sky-700 dark:text-sky-300" title={email}>{email}</p> : null}
                <div className="mt-1 flex flex-wrap gap-1 empty:hidden">
              {c.is_cmu_alumni ? (
                <Badge tone="danger">Alumni</Badge>
              ) : null}
              {(c.shared_jobs?.length ?? 0) > 0 ? (
                <Badge tone="info" title={`Also a contact for: ${c.shared_jobs!.map((j) => j.title).join("; ")}`}>
                  +{c.shared_jobs!.length} role{c.shared_jobs!.length > 1 ? "s" : ""}
                </Badge>
              ) : null}
              {c.shared_jobs?.some((j) => j.outreach_sent) ? (
                <Badge
                  tone="warn"
                  title={`Already emailed for: ${c.shared_jobs!.filter((j) => j.outreach_sent).map((j) => j.title).join("; ")}`}
                >
                  Emailed
                </Badge>
              ) : null}
              {[c.id, ...(c.sibling_contact_ids ?? [])].some((id) => reachedHere.has(id)) ? (
                <Badge title="Already messaged for this role">Messaged</Badge>
              ) : c.send_email_enabled ? (
                <Badge tone="success" title="Included when emails are sent for this role">
                  Will email
                </Badge>
              ) : null}
              {c.employment_status === "departed" ? (
                <Badge tone="warn" title={c.employment_reason ?? "No longer at this company"}>
                  Left company
                </Badge>
              ) : null}
                </div>
              </div>
            </button>
          );
        })}
      </div>

      {selected ? (
        <ContactDetail
          key={selected.id}
          contact={selected}
          jobId={jobId}
          company={company}
          role={role}
          companyName={companyName}
          companyDomain={companyDomain}
          drafts={contactDrafts}
          onRefresh={onRefresh}
          onLog={onLog}
        />
      ) : null}
      </div>
      {stageActions}
      {drafts.length > 0 ? (
        <div className="space-y-2 border-t border-slate-200/60 pt-3 dark:border-slate-700/60">
          <h4 className="text-sm font-semibold text-heading">
            All messages <span className="font-normal tabular-nums text-muted">{drafts.length}</span>
          </h4>
          {drafts.map((d) => (
            <DraftCard key={d.id} draft={d} onRefresh={onRefresh} onLog={onLog} showContact />
          ))}
        </div>
      ) : null}
    </div>
  );
}

function personDraftAction(drafts: OutreachDraft[]): "research" | "redraft" | null {
  const reached = drafts.some((d) =>
    d.status === "sent" || d.status === "replied" || d.status === "no_response",
  );
  if (reached) return null;
  return drafts.length ? "redraft" : "research";
}

function ContactDetail({
  contact,
  jobId,
  company,
  role,
  companyName,
  companyDomain,
  drafts,
  onRefresh,
  onLog,
}: {
  contact: Contact;
  jobId: string;
  company: string | null;
  role: string | null;
  companyName: string;
  companyDomain: string | null;
  drafts: OutreachDraft[];
  onRefresh: () => void;
  onLog: (m: string) => void;
}) {
  const [csError, setCsError] = useState<string | null>(null);
  const [csLoading, setCsLoading] = useState(false);
  const [copied, setCopied] = useState<string | null>(null);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [editingCs, setEditingCs] = useState(false);
  const [csDraft, setCsDraft] = useState(contact.careershift_email || "");
  const [sendBusy, setSendBusy] = useState(false);

  useEffect(() => {
    if (!confirmDelete) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setConfirmDelete(false);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [confirmDelete]);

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
    setCsError(null);
    setCsLoading(true);
    try {
      await api.fetchCareerShiftEmail(contact.id, companyName);
      onLog(`CareerShift email fetched for ${contact.full_name}`);
      onRefresh();
    } catch (e) {
      const message = e instanceof Error ? e.message : String(e);
      setCsError(message);
      onLog(message);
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
      setCsError(null);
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
          <p className="truncate text-xs font-medium text-muted">{companyName}</p>
          <h3 className="text-base font-semibold leading-snug text-heading [overflow-wrap:anywhere]" title={contact.full_name}>
            {contact.full_name}
          </h3>
          <p className="truncate text-sm text-muted" title={contact.title ?? undefined}>
            {contact.title ?? "No title"}
          </p>
          <div className="mt-2 flex flex-wrap items-center gap-1.5">
            {contact.is_cmu_alumni ? (
              <Badge tone="danger">Alumni</Badge>
            ) : null}
            {contact.has_research ? (
              <Badge tone="violet">Researched</Badge>
            ) : null}
            {(contact.shared_jobs?.length ?? 0) > 0 ? (
              <Badge
                tone="info"
                className="max-w-full"
                title={`This person is a contact for several roles here. Mention them all in one email: ${contact.shared_jobs!.map((j) => j.title).join("; ")}`}
              >
                <span className="truncate">Also for {contact.shared_jobs!.map((j) => j.title).join(", ")}</span>
              </Badge>
            ) : null}
            {contact.shared_jobs?.some((j) => j.outreach_sent) ? (
              <Badge
                tone="warn"
                className="max-w-full"
                title="You already emailed them about another role here. Mention both roles in one follow-up instead of a second cold email."
              >
                <span className="truncate">
                  Emailed for {contact.shared_jobs!.filter((j) => j.outreach_sent).map((j) => j.title).join(", ")}
                </span>
              </Badge>
            ) : null}
            {contact.linkedin_url ? (
              <a
                href={contact.linkedin_url}
                target="_blank"
                rel="noreferrer"
                className={LINK_BUTTON_SM}
              >
                <Link2 className="h-3.5 w-3.5" aria-hidden /> LinkedIn
              </a>
            ) : null}
    {confirmDelete ? (
              <span className="inline-flex items-center gap-1.5 rounded-lg bg-rose-500/[0.07] py-0.5 pl-2.5 pr-0.5 text-xs text-body ring-1 ring-inset ring-rose-500/20">
                Delete contact?
                <Button size="sm" variant="ghost" onClick={() => setConfirmDelete(false)}>
                  Cancel
                </Button>
                <Button
                  size="sm"
                  variant="danger"
                  onClick={async () => {
                    setConfirmDelete(false);
                    try {
                      await api.deleteContact(contact.id);
                      onLog(`Deleted ${contact.full_name}`);
                      onRefresh();
                    } catch (e) {
                      onLog(`Couldn't delete ${contact.full_name}: ${e instanceof Error ? e.message : String(e)}`);
                    }
                  }}
                >
                  Delete
                </Button>
              </span>
            ) : (
              <IconButton
                label="Delete contact"
                tone="danger"
                icon={<Trash2 className="h-3.5 w-3.5" />}
                onClick={() => setConfirmDelete(true)}
              />
            )}
          </div>
        </div>
      </div>

      {personDraftAction(drafts) ? (
        <StageRunButton
          jobId={jobId}
          step="research"
          done={personDraftAction(drafts) === "redraft"}
          company={company}
          role={role}
          contactId={contact.id}
          contactName={contact.full_name}
          label={personDraftAction(drafts) === "redraft" ? "Redraft" : "Research and draft"}
          onLog={onLog}
          onRefresh={onRefresh}
        />
      ) : null}

      {/* AI email — address visible next to copy */}
      <div className="glass-nested rounded-xl p-3">
        <div className="mb-2 flex flex-wrap items-center gap-2">
          <Mail className="h-3.5 w-3.5 text-slate-400" aria-hidden />
          <span className="text-xs font-semibold text-heading">Email</span>
          <Badge tone="violet" icon={<Sparkles className="h-3 w-3" aria-hidden />} title="Guessed by AI from the company's email pattern">
            AI guess
          </Badge>
        </div>
        {aiEmail ? (
          <div className="flex flex-wrap items-center gap-2">
            <code
              className="min-w-0 flex-1 truncate rounded-lg bg-white/70 px-2.5 py-1.5 text-sm font-medium text-heading dark:bg-white/[0.04]"
              title={aiEmail}
            >
              {aiEmail}
            </code>
            <Button size="sm" icon={<Copy className="h-3.5 w-3.5" aria-hidden />} onClick={() => onCopy("ai", aiEmail)}>
              {copied === "ai" ? "Copied" : "Copy email"}
            </Button>
          </div>
        ) : (
          <p className="text-xs text-muted">No email guess yet. Find people or Research suggests one.</p>
        )}
      </div>

      {/* CareerShift email — separate space */}
      <div className="glass-nested rounded-xl p-3">
        <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-2">
            <Mail className="h-3.5 w-3.5 text-slate-400" aria-hidden />
            <span className="text-xs font-semibold text-heading">CareerShift email</span>
            {contact.careershift_email_manual ? (
              <Badge tone="warn" title="Entered by hand">Added by you</Badge>
            ) : contact.careershift_email_fetched ? (
              <Badge tone="success">Found on CareerShift</Badge>
            ) : null}
          </div>
          <div className="flex flex-wrap items-center gap-1.5">
            <Button
              size="sm"
              variant="ghost"
              disabled={csLoading}
              icon={<Pencil className="h-3.5 w-3.5" aria-hidden />}
              onClick={() => {
                setCsDraft(csEmail || "");
                setEditingCs((v) => !v);
              }}
            >
              {editingCs ? "Cancel" : "Edit"}
            </Button>
            <Button
              size="sm"
              variant="ghost"
              disabled={editingCs}
              loading={csLoading}
              icon={<RefreshCw className="h-3.5 w-3.5" aria-hidden />}
              onClick={fetchCs}
            >
              {csLoading ? "Fetching…" : csEmail ? "Refresh" : "Fetch"}
            </Button>
          </div>
        </div>
        {csError && (
          <p role="alert" className="mb-2 text-xs leading-relaxed text-amber-800 dark:text-amber-300">
            {csError} Use Edit to enter a verified address manually.
          </p>
        )}
        {editingCs ? (
          <div className="flex flex-wrap items-center gap-2">
            <input
              type="email"
              value={csDraft}
              onChange={(e) => setCsDraft(e.target.value)}
              placeholder="name@company.com"
              aria-label="CareerShift email"
              className="glass-input h-8 min-w-0 flex-1 rounded-lg px-2.5 text-sm"
            />
            <Button size="sm" onClick={saveCsManual}>
              Save
            </Button>
          </div>
        ) : csEmail ? (
          <div className="flex flex-wrap items-center gap-2">
            <code
              className="min-w-0 flex-1 truncate rounded-lg bg-white/70 px-2.5 py-1.5 text-sm font-medium text-heading dark:bg-white/[0.04]"
              title={csEmail}
            >
              {csEmail}
            </code>
            <Button size="sm" icon={<Copy className="h-3.5 w-3.5" aria-hidden />} onClick={() => onCopy("cs", csEmail)}>
              {copied === "cs" ? "Copied" : "Copy email"}
            </Button>
          </div>
        ) : (
          <p className="text-xs text-muted">Not looked up yet. Fetch it, or use Edit to paste it from CareerShift.</p>
        )}
      </div>

      {/* Whether this contact is included when sending */}
      <div className="glass-nested rounded-xl p-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <p className="text-xs font-semibold text-heading">Include in sending</p>
            <p className="mt-0.5 text-xs text-muted">
              {sendEnabled
                ? "On. This person gets an email when you send for this role."
                : "Off. This person is skipped when you send."}
            </p>
          </div>
          <button
            type="button"
            role="switch"
            aria-checked={sendEnabled}
            aria-label={`Include ${contact.full_name} when sending`}
            disabled={sendBusy}
            onClick={toggleSendEmail}
            className={cn(
              "relative inline-flex h-7 w-[3.25rem] shrink-0 items-center rounded-full outline-none transition focus-visible:ring-2 focus-visible:ring-sky-500/40",
              sendEnabled ? "bg-emerald-600 dark:bg-emerald-500" : "bg-slate-300 dark:bg-slate-600",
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
        <p className="rounded-xl bg-violet-500/[0.07] px-3 py-2 text-xs text-violet-900 dark:text-violet-200">
          {contact.research_hook}
        </p>
      ) : null}

      <div>
        <h4 className="mb-2 text-sm font-semibold text-heading">Messages</h4>
        {!drafts.length ? (
          <p className="text-sm text-muted">No drafts yet. Research and draft writes the email and the LinkedIn note.</p>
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

function sentence(text: string): string {
  return text ? text.charAt(0).toUpperCase() + text.slice(1).toLowerCase() : text;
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
  const recorded = ["sent", "replied", "no_response"].includes(draft.status);
  const [recording, setRecording] = useState(false);
  const [recordError, setRecordError] = useState<string | null>(null);

  return (
    <div className="glass-nested rounded-xl p-3">
      <div className="mb-2 flex flex-wrap items-center gap-2">
        {draft.channel === "linkedin" ? (
          <Link2 className="h-3.5 w-3.5 text-slate-400" aria-hidden />
        ) : (
          <Mail className="h-3.5 w-3.5 text-slate-400" aria-hidden />
        )}
        <span className="text-xs font-semibold text-heading">
          {draft.channel === "linkedin" ? "LinkedIn" : draft.channel === "email" ? "Email" : sentence(draft.channel)}
        </span>
        {showContact && draft.contact_name ? (
          <span className="text-xs text-muted">to {draft.contact_name}</span>
        ) : null}
        {!recorded && draft.ai_generated !== false && (
          <Badge tone="violet" icon={<Sparkles className="h-3 w-3" aria-hidden />}>
            AI draft
          </Badge>
        )}
        {!recorded && draft.needs_review ? (
          <Badge
            tone="warn"
            title={[
              ...(draft.voice_issues ?? []),
              ...(draft.low_confidence_research
                ? ["Research on this person was low-confidence: double-check who they are."]
                : []),
            ].join("\n")}
          >
            Check before sending
          </Badge>
        ) : null}
        <div className="ml-auto flex flex-wrap items-center gap-1">
          {hasSubject ? (
            <>
              <Button
                size="sm"
                variant="ghost"
                icon={<Copy className="h-3.5 w-3.5" aria-hidden />}
                onClick={() => onCopy("subject", draft.subject!.trim())}
              >
                {copied === "subject" ? "Copied" : "Copy subject"}
              </Button>
              <Button
                size="sm"
                variant="ghost"
                icon={<Copy className="h-3.5 w-3.5" aria-hidden />}
                onClick={() => onCopy("body", draft.body)}
              >
                {copied === "body" ? "Copied" : "Copy body"}
              </Button>
            </>
          ) : (
            <Button
              size="sm"
              variant="ghost"
              icon={<Copy className="h-3.5 w-3.5" aria-hidden />}
              onClick={() => onCopy("body", draft.body)}
            >
              {copied === "body" ? "Copied" : "Copy message"}
            </Button>
          )}
        </div>
        {recorded ? <Badge tone="success">{draft.status === "replied" ? "Replied" : draft.status === "no_response" ? "No response" : "Sent"}</Badge> : (
          <Button size="sm" variant="secondary" loading={recording}
            title="Record a message you already sent. This does not send anything."
            onClick={async () => {
              setRecording(true);
              setRecordError(null);
              try {
                await api.updateOutreachStatus(draft.id, "sent");
                onLog("Outreach recorded");
                onRefresh();
              } catch (e) {
                setRecordError(e instanceof Error ? e.message : "Could not record outreach.");
              } finally {
                setRecording(false);
              }
            }}>
            Mark as sent
          </Button>
        )}
        {recordError && <span role="alert" className="text-xs text-rose-600 dark:text-rose-300">{recordError}</span>}
        {recorded ? null : confirmDelete ? (
          <span className="inline-flex items-center gap-1.5 rounded-lg bg-rose-500/[0.07] py-0.5 pl-2.5 pr-0.5 text-xs text-body ring-1 ring-inset ring-rose-500/20">
            Delete draft?
            <Button size="sm" variant="ghost" onClick={() => setConfirmDelete(false)}>
              Cancel
            </Button>
            <Button
              size="sm"
              variant="danger"
              onClick={async () => {
                setConfirmDelete(false);
                try {
                  await api.deleteOutreach(draft.id);
                  onLog("Draft deleted");
                  onRefresh();
                } catch (e) {
                  onLog(`Couldn't delete the draft: ${e instanceof Error ? e.message : String(e)}`);
                }
              }}
            >
              Delete
            </Button>
          </span>
        ) : (
          <IconButton
            label="Delete draft"
            tone="danger"
            icon={<Trash2 className="h-3.5 w-3.5" />}
            onClick={() => setConfirmDelete(true)}
          />
        )}
      </div>
      {draft.subject ? <p className="text-sm font-semibold text-heading">{draft.subject}</p> : null}
      <pre className="mt-2 whitespace-pre-wrap font-sans text-xs leading-relaxed text-body">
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
        <h3 className="flex items-center gap-2 text-sm font-semibold text-heading">
          Resume match
          {hasReports ? (
            <Badge tone="success" icon={<CheckCircle2 className="h-3 w-3" aria-hidden />}>
              Ready
            </Badge>
          ) : null}
        </h3>
        {hasReports ? (
          <>
            <ResumeAnalysisList job={job} />
          </>
        ) : (
          <p className="text-sm text-body">
            No resume analysis yet. Use <strong>Analyze resume</strong> below to see how your resumes match this role.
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
        <ResumeComparePanel key={job.id} job={job} onRefresh={onRefresh} onLog={onLog} />
      </div>
      <DocumentsArtifact job={job} />
    </div>
  );
}

/** Cover letter, when one was generated. The tailored resume lives in ResumeComparePanel. */
function DocumentsArtifact({ job }: { job: JobDetail["job"] }) {
  const letter = job.documents?.cover_letter_text;
  if (!letter) return null;
  return (
    <div className="glass-nested rounded-2xl p-4">
      <p className="mb-2 text-sm font-semibold text-heading">Cover letter</p>
      <pre className="whitespace-pre-wrap font-sans text-xs leading-relaxed text-body">{letter}</pre>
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
    return (
      <div className="space-y-3">
        <p className="text-sm text-muted">No job description was saved for this role.</p>
        {sourceUrl ? (
          <a href={sourceUrl} target="_blank" rel="noreferrer" className={LINK_BUTTON_SM}>
            <ExternalLink className="h-3.5 w-3.5" aria-hidden /> Read it on the posting
          </a>
        ) : null}
      </div>
    );
  }
  return (
    <div>
      {sourceUrl ? (
        <a
          href={sourceUrl}
          target="_blank"
          rel="noreferrer"
          className="mb-3 inline-flex items-center gap-1 rounded text-xs font-semibold text-sky-700 outline-none hover:underline focus-visible:ring-2 focus-visible:ring-sky-500/40 dark:text-sky-300"
        >
          <ExternalLink className="h-3.5 w-3.5" aria-hidden /> Open the original posting
        </a>
      ) : null}
      <FormattedText text={description} />
    </div>
  );
}
