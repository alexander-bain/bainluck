import type { LabelingCardData } from "@/components/admin/LabelingCard";
import { adminFetch } from "@/lib/adminFetch";
import { hasLabelText } from "@/lib/ranking/unifiedLabelSession";

const endpoint = "/api/admin/ranking-judgments/discover-round";
export const selection = {
  top: "In today’s top 10",
  edge: "The ranker is unsure",
  random: "Picked at random",
} as const;
export const badReasons = {
  stale: "Stale",
  wrong_probability: "Wrong probability",
  unclear: "Confusing",
  duplicate: "Duplicate",
  bad_image: "Bad image",
  low_stakes: "Boring",
} as const;

export type Verdict = "love" | "fine" | "bad" | "kill";
export type Reason = keyof typeof badReasons;
export interface Counts {
  total: number;
  held_back: number;
}
interface DiscoverCard extends LabelingCardData {
  market_id: number;
  id: number;
  type: "futures";
  item_type: "futures";
  rank: number;
  selection_reason: keyof typeof selection;
  card_fingerprint: string;
  in_roundup: boolean;
}
export interface Round extends Counts {
  items: DiscoverCard[];
}
export interface Receipt extends Counts {
  status: "ok" | "deleted";
  id: number;
  label: Verdict;
  hidden?: boolean;
  in_roundup?: boolean;
}

const count = (n: number) => Number.isSafeInteger(n) && n >= 0;
const validCounts = (value: Counts) => value && count(value.total) &&
  count(value.held_back) && value.held_back <= value.total;
const textOrNull = (s: unknown) => s == null || typeof s === "string";
const probability = (n: number | null) => n === null || (Number.isFinite(n) && n >= 0 && n <= 1);

function validCard(card: DiscoverCard) {
  return card && count(card.market_id) && card.market_id > 0 && card.id === card.market_id &&
    card.type === "futures" && card.item_type === "futures" && count(card.rank) && card.rank > 0 &&
    typeof card.in_roundup === "boolean" &&
    typeof card.card_fingerprint === "string" && card.card_fingerprint.trim().length > 0 &&
    hasLabelText(card.name) && typeof card.category === "string" &&
    textOrNull(card.hook_description) && textOrNull(card.image_url) &&
    textOrNull(card.commence_time) && textOrNull(card.resolution_date) &&
    probability(card.rendered_probability) && Array.isArray(card.top_outcomes) &&
    card.top_outcomes.every((row) => row && textOrNull(row.name) && probability(row.probability) &&
      (row.rendered_percent == null || (count(row.rendered_percent) && row.rendered_percent <= 100)));
}

// The server draws the round. Do not silently drop unreadable cards, replace
// unavailable picks or derive a different rank from the order of this sample.
export async function drawRound(secret: string, signal: AbortSignal): Promise<Round> {
  const response = await adminFetch(endpoint, secret, { cache: "no-store", signal });
  if (!response.ok) throw new Error();
  const round: Round = await response.json();
  const left = { top: 10, edge: 6, random: 4 };
  if (!validCounts(round) || !Array.isArray(round.items) ||
      !round.items.every((item) => validCard(item) && typeof item.selection_reason === "string" &&
        Object.prototype.hasOwnProperty.call(left, item.selection_reason) && --left[item.selection_reason] >= 0) ||
      new Set(round.items.map((item) => item.market_id)).size !== round.items.length) {
    throw new Error();
  }
  return round;
}

export async function judge(
  secret: string, signal: AbortSignal, card: DiscoverCard, label: Verdict, reason?: Reason,
): Promise<Receipt | "stale"> {
  const response = await adminFetch(endpoint, secret, {
    method: "POST", cache: "no-store", signal,
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      market_id: card.market_id,
      card_fingerprint: card.card_fingerprint,
      rank_seen: card.rank,
      label,
      reason_tags: reason ? [reason] : [],
    }),
  });
  if (response.status === 409) return "stale";
  if (!response.ok) throw new Error();
  const receipt: Receipt = await response.json();
  if (!validCounts(receipt) || receipt.status !== "ok" || receipt.label !== label ||
      receipt.in_roundup !== card.in_roundup || !count(receipt.id) || receipt.id === 0 || receipt.hidden !== (label === "kill")) throw new Error();
  return receipt;
}

export async function undo(secret: string, signal: AbortSignal, vote: Receipt): Promise<Counts> {
  const response = await adminFetch(endpoint + "/" + vote.id, secret, {
    method: "DELETE", cache: "no-store", signal,
  });
  if (!response.ok) throw new Error();
  const receipt: Receipt = await response.json();
  if (!validCounts(receipt) || receipt.status !== "deleted" ||
      receipt.id !== vote.id || receipt.label !== vote.label) throw new Error();
  return receipt;
}
