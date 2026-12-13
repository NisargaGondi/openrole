"use client";

import { NetworkFlowGraph } from "@/components/signal/NetworkFlowGraph";
import { ResizableCard } from "@/components/signal/ResizableCard";
import { StageRunButton } from "@/components/signal/StageRunButton";
import { StageSummaryStrip } from "@/components/signal/StageSummaryStrip";
import type { JobDetail } from "@/lib/types";

type Props = {
  detail: JobDetail;
  activeStep: string;
  onRefresh: () => void;
  onLog: (msg: string) => void;
  onStepDone: (nextStep: string) => void;
};

export function SignalCenterPanel({ detail, activeStep, onRefresh, onLog, onStepDone }: Props) {
  const cmuAlumniCount = detail.contacts.filter((c) => c.is_cmu_alumni).length;
  const researchedCount = detail.contacts.filter((c) => c.has_research).length;
  const job = detail.job;

  return (
    <ResizableCard storageKey="signal-center" fill minWidth={280} minHeight={280} className="h-full min-h-0">
      {/* Scrolls as a whole when the panel is too short for the graph plus the stage list. */}
      <div className="glass flex h-full min-h-0 flex-col overflow-y-auto overscroll-contain rounded-2xl">
        <div className="flex min-h-[220px] flex-1 flex-col p-4 pb-3">
          <NetworkFlowGraph
            job={job}
            contacts={detail.contacts}
            drafts={detail.drafts}
            companyJobs={detail.company_jobs}
            pipeline={detail.pipeline}
            activeStep={activeStep}
            cmuAlumniCount={cmuAlumniCount}
            researchedCount={researchedCount}
            embedded
            fillHeight
            emptyAction={
              <StageRunButton
                jobId={job.id}
                step="people"
                done={detail.pipeline?.people === "done"}
                company={job.company}
                role={job.title}
                sourceUrl={job.source_url}
                onLog={onLog}
                onRefresh={onRefresh}
              />
            }
          />
        </div>
        <StageSummaryStrip
          detail={detail}
          activeStep={activeStep}
          onStepClick={onStepDone}
          onRefresh={onRefresh}
          onLog={onLog}
        />
      </div>
    </ResizableCard>
  );
}
