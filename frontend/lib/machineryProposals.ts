import type { FeedItem, FeedRoundupContract } from "@/lib/types";

export const MACHINERY_PROPOSAL_PREFIX = "roundup:machinery-";

export type ProposalLabel = "keep" | "kill";

export interface MachineryProposalVerdict {
  grouping_id: string;
  label: ProposalLabel;
  why?: string | null;
  review_day?: string;
  title?: string | null;
  member_ids?: number[];
  member_names?: string[];
  created_at?: string | null;
}

export interface ProposalChangeSummary {
  changed: boolean;
  titleChanged: boolean;
  previousTitle: string | null;
  addedMembers: string[];
  removedMembers: string[];
  summaryText: string | null;
}

export interface MachineryProposalSubmitPayload {
  grouping_id: string;
  label: ProposalLabel;
  why?: string;
  title?: string;
  member_ids: number[];
  member_names: string[];
}

export type MachineryProposalSubmitHandler = (
  payload: MachineryProposalSubmitPayload
) => Promise<void> | void;

export interface KitPreviewSection {
  id?: string;
  variant?: string;
  common_headline?: string;
  stat_caption?: string;
}

export interface KitPreviewPage {
  slug: string;
  title?: string;
  kicker?: string;
  caption?: string;
  covered_market_ids?: number[];
  market_count?: number;
  section_count?: number;
  sections?: KitPreviewSection[];
}

export interface ExtractedProposedGrouping {
  grouping_id: string;
  slug: string;
  title: string;
  member_ids: number[];
  member_names: string[];
  contract: FeedRoundupContract | null;
  items: FeedItem[];
  kit_preview?: KitPreviewPage | null;
}

export function isProposedMachineryGrouping(
  bundleId: string | null | undefined,
  contract: FeedRoundupContract | null | undefined
): boolean {
  return (
    typeof bundleId === "string" &&
    bundleId.startsWith(MACHINERY_PROPOSAL_PREFIX) &&
    Boolean(contract?.machinery_card)
  );
}

export function extractMemberMeta(items: FeedItem[] | null | undefined): {
  memberIds: number[];
  memberNames: string[];
} {
  const memberIds: number[] = [];
  const memberNames: string[] = [];
  if (!Array.isArray(items)) return { memberIds, memberNames };
  for (const member of items) {
    const data = member?.data as
      | { id?: number; name?: string; title?: string }
      | undefined;
    if (!data) continue;
    if (typeof data.id === "number" && !memberIds.includes(data.id)) {
      memberIds.push(data.id);
    }
    const label = String(data.name ?? data.title ?? "").trim();
    if (label) {
      memberNames.push(label);
    }
  }
  return { memberIds, memberNames };
}

export function extractProposedGroupingsFromFeed(
  items: FeedItem[] | null | undefined
): ExtractedProposedGrouping[] {
  if (!Array.isArray(items)) return [];
  const out: ExtractedProposedGrouping[] = [];
  const seen = new Set<string>();
  for (const item of items) {
    if (item?.type !== "bundle" || !item.data) continue;
    const bundle = item.data as {
      id?: string;
      title?: string;
      items?: FeedItem[];
      roundup?: FeedRoundupContract | null;
    };
    const groupingId = typeof bundle.id === "string" ? bundle.id : "";
    const contract = bundle.roundup ?? null;
    if (!isProposedMachineryGrouping(groupingId, contract) || !contract) continue;
    if (seen.has(groupingId)) continue;
    seen.add(groupingId);
    const card = contract.machinery_card;
    const slug =
      (card?.slug || groupingId.replace(/^roundup:/, "")).trim() || groupingId;
    const title = (card?.title || bundle.title || slug).trim();
    const { memberIds, memberNames } = extractMemberMeta(bundle.items);
    out.push({
      grouping_id: groupingId,
      slug,
      title,
      member_ids: memberIds,
      member_names: memberNames,
      contract,
      items: Array.isArray(bundle.items) ? bundle.items : [],
      kit_preview: null,
    });
  }
  return out;
}

export function extractKitPreviewProposals(
  pages: KitPreviewPage[] | null | undefined
): ExtractedProposedGrouping[] {
  if (!Array.isArray(pages)) return [];
  const out: ExtractedProposedGrouping[] = [];
  const seen = new Set<string>();
  for (const page of pages) {
    if (!page || typeof page.slug !== "string") continue;
    const slug = page.slug.trim();
    if (!slug) continue;
    const groupingId = `${MACHINERY_PROPOSAL_PREFIX}${slug}`;
    if (seen.has(groupingId)) continue;
    seen.add(groupingId);
    const title = (page.title || slug).trim();
    const memberIds = Array.isArray(page.covered_market_ids)
      ? page.covered_market_ids.filter((id): id is number => typeof id === "number")
      : [];
    const memberNames = Array.isArray(page.sections)
      ? page.sections
          .map((s) => (s?.common_headline || "").trim())
          .filter(Boolean)
      : [];
    out.push({
      grouping_id: groupingId,
      slug,
      title,
      member_ids: memberIds,
      member_names: memberNames,
      contract: null,
      items: [],
      kit_preview: page,
    });
  }
  return out;
}

function buildMemberDisplayMap(
  ids: readonly number[] | undefined,
  names: readonly string[] | undefined
): Map<number, string> {
  const map = new Map<number, string>();
  if (!Array.isArray(ids)) return map;
  ids.forEach((id, idx) => {
    const label = Array.isArray(names) ? (names[idx] ?? "").trim() : "";
    map.set(id, label || `#${id}`);
  });
  return map;
}

export function describeProposalChangesSinceVerdict(
  proposal: Pick<ExtractedProposedGrouping, "title" | "member_ids" | "member_names">,
  verdict: MachineryProposalVerdict | null | undefined
): ProposalChangeSummary {
  if (!verdict) {
    return {
      changed: false,
      titleChanged: false,
      previousTitle: null,
      addedMembers: [],
      removedMembers: [],
      summaryText: null,
    };
  }

  const prevTitle = typeof verdict.title === "string" ? verdict.title.trim() : "";
  const curTitle = proposal.title.trim();
  const titleChanged = Boolean(prevTitle && curTitle && prevTitle !== curTitle);

  const prevIds = Array.isArray(verdict.member_ids) ? verdict.member_ids : [];
  const curIds = Array.isArray(proposal.member_ids) ? proposal.member_ids : [];
  const addedMembers: string[] = [];
  const removedMembers: string[] = [];

  if (prevIds.length > 0 && curIds.length > 0) {
    const prevSet = new Set(prevIds);
    const curSet = new Set(curIds);
    const curNameById = buildMemberDisplayMap(curIds, proposal.member_names);
    const prevNameById = buildMemberDisplayMap(prevIds, verdict.member_names);
    for (const id of curIds) {
      if (!prevSet.has(id)) {
        addedMembers.push(curNameById.get(id) ?? `#${id}`);
      }
    }
    for (const id of prevIds) {
      if (!curSet.has(id)) {
        removedMembers.push(prevNameById.get(id) ?? `#${id}`);
      }
    }
  } else if (Array.isArray(verdict.member_names) && verdict.member_names.length > 0) {
    const prevNames = verdict.member_names.map((n) => n.trim()).filter(Boolean);
    const curNames = proposal.member_names.map((n) => n.trim()).filter(Boolean);
    const prevSet = new Set(prevNames.map((n) => n.toLowerCase()));
    const curSet = new Set(curNames.map((n) => n.toLowerCase()));
    for (const n of curNames) {
      if (!prevSet.has(n.toLowerCase())) addedMembers.push(n);
    }
    for (const n of prevNames) {
      if (!curSet.has(n.toLowerCase())) removedMembers.push(n);
    }
  }

  const changed = titleChanged || addedMembers.length > 0 || removedMembers.length > 0;
  const parts: string[] = [];
  if (titleChanged) {
    parts.push(`Title changed from "${prevTitle}" to "${curTitle}"`);
  }
  if (addedMembers.length > 0) {
    parts.push(`Added: ${addedMembers.join(", ")}`);
  }
  if (removedMembers.length > 0) {
    parts.push(`Removed: ${removedMembers.join(", ")}`);
  }

  return {
    changed,
    titleChanged,
    previousTitle: prevTitle || null,
    addedMembers,
    removedMembers,
    summaryText: parts.length > 0 ? parts.join(" · ") : null,
  };
}

/**
 * Call 239 / #15196: A grading page asks only what has no answer yet, and asks
 * a Kept grouping again only when strictly more than half its current members
 * are new since the Keep verdict.
 */
export function shouldReaskKeptProposal(
  proposal: Pick<ExtractedProposedGrouping, "title" | "member_ids" | "member_names">,
  verdict: MachineryProposalVerdict | null | undefined
): boolean {
  if (!verdict) return true;
  if (verdict.label === "kill") return false;
  const change = describeProposalChangesSinceVerdict(proposal, verdict);
  const totalMembers =
    proposal.member_ids.length > 0
      ? proposal.member_ids.length
      : proposal.member_names.length;
  if (totalMembers <= 0) return false;
  return change.addedMembers.length * 2 > totalMembers;
}

/**
 * Order proposals newest first so ungraded / newly public groupings appear before
 * older previously answered items (matching created_at descending when present).
 */
export function sortProposalsNewestFirst<
  T extends Pick<ExtractedProposedGrouping, "grouping_id">,
>(
  proposals: readonly T[],
  verdicts: Readonly<Record<string, MachineryProposalVerdict | undefined>>
): T[] {
  return proposals
    .map((p, idx) => ({ p, idx }))
    .sort((a, b) => {
      const va = verdicts[a.p.grouping_id];
      const vb = verdicts[b.p.grouping_id];
      if (!va && vb) return -1;
      if (va && !vb) return 1;
      const ta = va?.created_at || va?.review_day || "";
      const tb = vb?.created_at || vb?.review_day || "";
      if (ta && tb && ta !== tb) {
        return tb.localeCompare(ta);
      }
      return a.idx - b.idx;
    })
    .map((entry) => entry.p);
}
