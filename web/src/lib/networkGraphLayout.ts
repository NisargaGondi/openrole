import type { Edge, Node } from "@xyflow/react";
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

export type MoreNodeData = { count: number };

export type PlaceholderNodeData = { company: string };

/** Node footprints (px) used for layout; the node components use the same widths. */
export const NODE_SIZE = {
  you: { w: 64, h: 72 },
  company: { w: 128, h: 66 },
  role: { w: 188, h: 64 },
  contact: { w: 160, h: 46 },
  more: { w: 120, h: 46 },
  placeholder: { w: 240, h: 132 },
} as const;

const SPINE = { you: 0, company: 180, role: 410 };
const FIRST_COLUMN = SPINE.role + NODE_SIZE.role.w / 2 + 96 + NODE_SIZE.contact.w / 2;
const COLUMN_GAP = 196;
const ROW_GAP = 58;

function centered(cx: number, cy: number, size: { w: number; h: number }) {
  return { x: cx - size.w / 2, y: cy - size.h / 2 };
}

/** Rows per contact column that make the graph fit a viewport of the given aspect (w/h) largest. */
export function pickRows(slots: number, aspect: number): number {
  if (slots <= 1) return 1;
  let best = 1;
  let bestZoom = 0;
  for (let rows = 1; rows <= Math.min(slots, 8); rows += 1) {
    const cols = Math.ceil(slots / rows);
    const width = FIRST_COLUMN + (cols - 1) * COLUMN_GAP + NODE_SIZE.contact.w / 2 + NODE_SIZE.you.w / 2;
    const height = Math.max(NODE_SIZE.you.h, (rows - 1) * ROW_GAP + (cols > 1 ? ROW_GAP / 2 : 0) + NODE_SIZE.contact.h);
    const zoom = Math.min(aspect / width, 1 / height);
    if (zoom > bestZoom + 1e-9) {
      bestZoom = zoom;
      best = rows;
    }
  }
  return best;
}

/** Warmest contacts first: drafts, then researched, then the rest (stable). */
function byWarmth(contacts: Contact[], draftByContact: Record<string, string[]>) {
  return contacts
    .map((c, i) => ({ c, i, w: draftByContact[c.id]?.length ? 0 : c.has_research ? 1 : 2 }))
    .sort((a, b) => a.w - b.w || a.i - b.i)
    .map((x) => x.c);
}

/**
 * Left-to-right network: You -> company -> target role -> people.
 * People fill columns to the right of the role; the row count adapts to the viewport
 * aspect so the graph stays readable in a wide, short panel.
 */
export function buildNetworkGraph({
  company,
  companyDomain,
  companyJobs,
  activeJob,
  contacts,
  drafts,
  aspect = 3,
  maxContacts,
}: {
  company: string;
  companyDomain?: string | null;
  companyJobs: CompanyJobRef[];
  activeJob?: { id: string; title: string; status?: string } | null;
  contacts: Contact[];
  drafts: OutreachDraft[];
  /** Viewport width / height. */
  aspect?: number;
  /** Show at most this many people; the rest collapse into a "+N more" node. */
  maxContacts?: number;
}): { nodes: Node[]; edges: Edge[] } {
  const draftByContact = drafts.reduce<Record<string, string[]>>((acc, d) => {
    if (!d.contact_id) return acc;
    (acc[d.contact_id] ??= []).push(d.channel);
    return acc;
  }, {});

  const sorted = byWarmth(contacts, draftByContact);
  const limit = maxContacts != null && sorted.length > maxContacts ? maxContacts - 1 : sorted.length;
  const shown = sorted.slice(0, limit);
  const hidden = sorted.length - shown.length;

  const ns: Node[] = [
    { id: "you", type: "you", position: centered(SPINE.you, 0, NODE_SIZE.you), data: {} },
    {
      id: "company",
      type: "company",
      position: centered(SPINE.company, 0, NODE_SIZE.company),
      data: { label: company, domain: companyDomain, jobs: companyJobs } satisfies CompanyNodeData,
    },
  ];
  const es: Edge[] = [
    {
      id: "you-company",
      source: "you",
      target: "company",
      type: "pulse",
      style: { stroke: "var(--brand)", strokeWidth: 2 },
    },
  ];

  const hub = activeJob ? "active-job" : "company";
  const hubX = activeJob ? SPINE.role : SPINE.company;

  if (activeJob) {
    ns.push({
      id: "active-job",
      type: "role",
      position: centered(SPINE.role, 0, NODE_SIZE.role),
      data: { title: activeJob.title, status: activeJob.status, isActive: true } satisfies JobNodeData,
    });
    es.push({
      id: "company-active-job",
      source: "company",
      target: "active-job",
      type: "pulse",
      style: { stroke: "var(--brand)", strokeWidth: 2 },
    });
  }

  const firstColumn = activeJob ? FIRST_COLUMN : hubX + NODE_SIZE.company.w / 2 + 96 + NODE_SIZE.contact.w / 2;

  if (!contacts.length) {
    const x = firstColumn - NODE_SIZE.contact.w / 2 + NODE_SIZE.placeholder.w / 2;
    ns.push({
      id: "placeholder",
      type: "placeholder",
      position: centered(x, 0, NODE_SIZE.placeholder),
      data: { company } satisfies PlaceholderNodeData,
      draggable: false,
    });
    es.push({
      id: "hub-placeholder",
      source: hub,
      target: "placeholder",
      type: "pulse",
      style: { stroke: "#94a3b8", strokeWidth: 1.5, strokeDasharray: "5 5" },
    });
    return { nodes: ns, edges: es };
  }

  const slots = shown.length + (hidden ? 1 : 0);
  const rows = pickRows(slots, aspect);
  const cols = Math.ceil(slots / rows);
  // Spread evenly across columns so the last column is not a lone straggler.
  const perCol = Math.ceil(slots / cols);
  const slotPosition = (i: number) => {
    const col = Math.floor(i / perCol);
    const inCol = Math.min(perCol, slots - col * perCol);
    const row = i % perCol;
    const stagger = cols > 1 && col % 2 === 1 ? ROW_GAP / 2 : 0;
    const cy = (row - (inCol - 1) / 2) * ROW_GAP + stagger - (cols > 1 ? ROW_GAP / 4 : 0);
    return { cx: firstColumn + col * COLUMN_GAP, cy };
  };

  shown.forEach((c, i) => {
    const id = `c-${c.id}`;
    const channels = draftByContact[c.id] ?? [];
    const hasDraft = channels.length > 0;
    const { cx, cy } = slotPosition(i);
    ns.push({
      id,
      type: "contact",
      position: centered(cx, cy, NODE_SIZE.contact),
      data: { contact: c, hasDraft, draftChannels: channels } satisfies ContactNodeData,
    });
    es.push({
      id: `e-role-${id}`,
      source: hub,
      target: id,
      type: "pulse",
      data: { active: hasDraft },
      style: {
        stroke: hasDraft ? "#f97316" : c.has_research ? "#2f9b78" : "#94a3b8",
        strokeWidth: hasDraft ? 2 : 1.5,
        strokeDasharray: hasDraft || c.has_research ? undefined : "5 5",
        opacity: hasDraft || c.has_research ? 0.9 : 0.7,
      },
    });
  });

  if (hidden) {
    const { cx, cy } = slotPosition(shown.length);
    ns.push({
      id: "more",
      type: "more",
      position: centered(cx, cy, NODE_SIZE.more),
      data: { count: hidden } satisfies MoreNodeData,
      draggable: false,
    });
    es.push({
      id: "e-role-more",
      source: hub,
      target: "more",
      type: "pulse",
      style: { stroke: "#94a3b8", strokeWidth: 1.5, strokeDasharray: "5 5", opacity: 0.6 },
    });
  }

  return { nodes: ns, edges: es };
}
