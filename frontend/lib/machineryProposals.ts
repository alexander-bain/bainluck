import type { FeedItem, FeedRoundupContract } from "@/lib/types";

export const MACHINERY_PROPOSAL_PREFIX = "roundup:machinery-";

export type ProposalLabel = "keep" | "kill";

export interface MachineryProposalVerdict {
  grouping_id: string;
  label: ProposalLabel;
  why?: string | null;
  review_day?: string;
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

export interface ExtractedProposedGrouping {
  grouping_id: string;
  slug: string;
  title: string;
  member_ids: number[];
  member_names: string[];
  contract: FeedRoundupContract;
  items: FeedItem[];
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
    });
  }
  return out;
}
