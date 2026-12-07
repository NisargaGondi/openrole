"use client";

import { NetworkFlowGraph } from "@/components/signal/NetworkFlowGraph";
import { ResizableCard } from "@/components/signal/ResizableCard";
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

  return (
    <ResizableCard storageKey="signal-center" fill minWidth={280} minHeight={280} className="h-full min-h-0">
      <div className="glass flex h-full min-h-0 flex-col overflow-hidden rounded-2xl">
        <div className="flex min-h-0 flex-1 flex-col p-4 pb-3">
          <NetworkFlowGraph
            job={detail.job}
            contacts={detail.contacts}
            drafts={detail.drafts}
            companyJobs={detail.company_jobs}
            pipeline={detail.pipeline}
            activeStep={activeStep}
            cmuAlumniCount={cmuAlumniCount}
            researchedCount={researchedCount}
            embedded
            fillHeight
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
