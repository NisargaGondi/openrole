import { MarkerType, type Edge, type Node } from "@xyflow/react";
import type { Contact, OutreachDraft } from "@/lib/types";

export type CompanyJobRef = { id: string; title: string; status: string };

export type ContactNodeData = {
  contact: Contact;
  hasDraft: boolean;
  draftChannels: string[];
};

export type CompanyNodeData = {
  label: string;
  domain?: string | null;
  jobs: CompanyJobRef[];
};

export type JobNodeData = {
  title: string;
  status?: string;
  isActive: boolean;
};

function arcPositions(count: number, cx: number, cy: number, radius: number, span = 0.78) {
  if (count === 0) return [];
  const start = Math.PI * ((1 - span) / 2);
  const end = Math.PI * (1 - (1 - span) / 2);
  return Array.from({ length: count }, (_, i) => {
    const t = count === 1 ? 0.5 : i / (count - 1);
    const angle = start + t * (end - start);
    return {
      x: cx + radius * Math.cos(angle) - 44,
      y: cy - radius * Math.sin(angle) - 12,
    };
  });
}

/** Spread contacts across 1–3 arcs so dense graphs stay readable. */
function layeredContactPositions(count: number, cx: number, cy: number, baseRadius: number, wide: boolean) {
  if (count === 0) return [];
  const layerSize = wide ? 7 : 5;
  const layerGap = wide ? 95 : 72;
  const layers = Math.ceil(count / layerSize);
  const positions: { x: number; y: number }[] = [];
  let idx = 0;
  for (let layer = 0; layer < layers; layer += 1) {
    const remaining = count - idx;
    const inLayer = Math.min(layerSize, remaining);
    const radius = baseRadius + layer * layerGap;
    const span = inLayer <= 3 ? 0.55 : inLayer <= 5 ? 0.72 : 0.88;
    const layerPos = arcPositions(inLayer, cx, cy, radius, span);
    positions.push(...layerPos);
    idx += inLayer;
  }
  return positions;
}

export function buildNetworkGraph({
  company,
  companyDomain,
  companyJobs,
  activeJob,
  contacts,
  drafts,
  researched,
  alumni,
  spread = "compact",
}: {
  company: string;
  companyDomain?: string | null;
  companyJobs: CompanyJobRef[];
  activeJob?: { id: string; title: string; status?: string } | null;
  contacts: Contact[];
  drafts: OutreachDraft[];
  researched: number;
  alumni: number;
  spread?: "compact" | "wide";
}): { nodes: Node[]; edges: Edge[] } {
  const draftByContact = drafts.reduce<Record<string, string[]>>((acc, d) => {
    if (!d.contact_id) return acc;
    (acc[d.contact_id] ??= []).push(d.channel);
    return acc;
  }, {});

  const wide = spread === "wide";
  const cx = wide ? 520 : 300;
  const youY = wide ? 440 : 300;
  const companyY = wide ? 320 : 225;
  const jobY = wide ? 250 : 168;
  const arcCy = wide ? jobY - 72 : jobY - 58;
  const radius = wide
    ? Math.min(200 + contacts.length * 22, 520)
    : Math.min(130 + contacts.length * 10, 260);

  const ns: Node[] = [
    { id: "you", type: "you", position: { x: cx - 36, y: youY }, data: {} },
    {
      id: "company",
      type: "company",
      position: { x: cx - 50, y: companyY },
      data: { label: company, domain: companyDomain, jobs: companyJobs } satisfies CompanyNodeData,
    },
  ];

  const es: Edge[] = [
    {
      id: "you-company",
      source: "you",
      target: "company",
      type: "pulse",
      animated: true,
      data: { active: true },
      style: { stroke: "#0b7ea8", strokeWidth: 2.5 },
      markerEnd: { type: MarkerType.ArrowClosed, color: "#0b7ea8" },
    },
  ];

  const contactSource = activeJob ? "active-job" : "company";

  if (activeJob) {
    ns.push({
      id: "active-job",
      type: "role",
      position: { x: cx - 72, y: jobY },
      data: {
        title: activeJob.title,
        status: activeJob.status,
        isActive: true,
      } satisfies JobNodeData,
    });
    es.push({
      id: "company-active-job",
      source: "company",
      target: "active-job",
      type: "pulse",
      animated: true,
      data: { active: true },
      style: { stroke: "#4f46e5", strokeWidth: 2.5 },
      markerEnd: { type: MarkerType.ArrowClosed, color: "#4f46e5" },
    });
  }

  const positions = layeredContactPositions(contacts.length, cx, arcCy, radius, wide);
  contacts.forEach((c, i) => {
    const id = `c-${c.id}`;
    const hasDraft = Boolean(draftByContact[c.id]?.length);
    const pos = positions[i] ?? { x: cx + i * 110, y: 20 };
    ns.push({
      id,
      type: "contact",
      position: pos,
      data: {
        contact: c,
        hasDraft,
        draftChannels: draftByContact[c.id] ?? [],
      } satisfies ContactNodeData,
    });

    const stroke = hasDraft ? "#f97316" : c.has_research ? "#2f9b78" : "#7bbfd9";
    es.push({
      id: `e-role-${id}`,
      source: contactSource,
      target: id,
      type: "pulse",
      animated: hasDraft,
      data: { active: hasDraft },
      style: {
        stroke,
        strokeWidth: hasDraft ? 2.5 : 1.5,
        strokeDasharray: hasDraft || c.has_research ? undefined : "6 4",
      },
    });
  });

  const insightY = youY + (wide ? 88 : 62);
  ns.push(
    {
      id: "insight-1",
      type: "insight",
      position: { x: cx - (wide ? 320 : 200), y: insightY },
      data: { label: "Research", icon: "bulb", count: researched ? `${researched} briefs` : "Run research" },
    },
    {
      id: "insight-2",
      type: "insight",
      position: { x: cx + (wide ? 220 : 120), y: insightY },
      data: { label: "Contacts", icon: "chart", count: `${contacts.length} mapped` },
    },
    {
      id: "insight-3",
      type: "insight",
      position: { x: cx - 55, y: insightY + (wide ? 55 : 40) },
      data: { label: "Alumni", icon: "users", count: alumni ? `${alumni} found` : "None yet" },
    },
  );
  es.push(
    { id: "you-insight", source: "you", target: "insight-3", type: "pulse", style: { stroke: "#c7d2fe", strokeWidth: 1, strokeDasharray: "4 4" } },
    { id: "co-insight", source: "company", target: "insight-2", type: "pulse", style: { stroke: "#a5b4fc", strokeWidth: 1, strokeDasharray: "4 4" } },
  );
  if (activeJob) {
    es.push({
      id: "job-insight",
      source: "active-job",
      target: "insight-1",
      type: "pulse",
      style: { stroke: "#c4b5fd", strokeWidth: 1, strokeDasharray: "4 4" },
    });
  }

  return { nodes: ns, edges: es };
}
