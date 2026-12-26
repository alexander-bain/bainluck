import type { LabelingCardData } from "@/components/admin/LabelingCard";
import { adminFetch } from "@/lib/adminFetch";
import { isPlaceholderCardText } from "@/lib/text/noWordsRule";

const endpoint = "/api/admin/ranking-judgments/discover-round";
export const selection = {
  top: "In today’s top 10",
  edge: "The ranker is unsure",
  random: "Picked at random",
} as const;
const verdicts = ["great", "keep", "fix", "dull", "drop"] as const;
export type Verdict = typeof verdicts[number];
interface Choice { value: Verdict; label: string; hint: string }
const readable = (s: unknown): s is string => typeof s === "string" && !isPlaceholderCardText(s);
function validChoices(rows: Choice[]) {
  return Array.isArray(rows) && rows.length === verdicts.length &&
    rows.every(row => row && verdicts.includes(row.value) && readable(row.label) &&
      row.value === row.label.toLowerCase() && readable(row.hint)) &&
    new Set(rows.map(row => row.value)).size === rows.length;
}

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
}
export interface Round extends Counts {
  items: DiscoverCard[];
  choices: Choice[];
}
export interface Receipt extends Counts {
  status: "ok";
  id: number;
  label: Verdict;
}

const count = (n: number) => Number.isSafeInteger(n) && n >= 0;
const validCounts = (value: Counts) => value && count(value.total) &&
  count(value.held_back) && value.held_back <= value.total;
const textOrNull = (s: unknown) => s == null || typeof s === "string";
const probability = (n: number | null) => n === null || (Number.isFinite(n) && n >= 0 && n <= 1);

function validCard(card: DiscoverCard) {
  return card && count(card.market_id) && card.market_id > 0 && card.id === card.market_id &&
    card.type === "futures" && card.item_type === "futures" && count(card.rank) && card.rank > 0 &&
    typeof card.card_fingerprint === "string" && card.card_fingerprint.trim().length > 0 &&
    readable(card.name) && typeof card.category === "string" &&
    textOrNull(card.hook_description) && textOrNull(card.image_url) &&
    textOrNull(card.commence_time) && textOrNull(card.resolution_date) &&
    probability(card.rendered_probability) && Array.isArray(card.top_outcomes) &&
    card.top_outcomes.length > 0 && card.top_outcomes.every((row) => row && readable(row.name) && probability(row.probability) &&
      (row.rendered_percent == null || (count(row.rendered_percent) && row.rendered_percent <= 100)));
}

// The server draws the round. Do not silently drop unreadable cards, replace
// unavailable picks or derive a different rank from the order of this sample.
export async function drawRound(secret: string, signal: AbortSignal): Promise<Round> {
  const response = await adminFetch(endpoint, secret, { cache: "no-store", signal });
  if (!response.ok) throw new Error();
  const round: Round = await response.json();
  const left = { top: 10, edge: 6, random: 4 };
  if (!validCounts(round) || !validChoices(round.choices) || !Array.isArray(round.items) ||
      !round.items.every((item) => validCard(item) && typeof item.selection_reason === "string" &&
        Object.prototype.hasOwnProperty.call(left, item.selection_reason) && --left[item.selection_reason] >= 0) ||
      new Set(round.items.map((item) => item.market_id)).size !== round.items.length) {
    throw new Error();
  }
  return round;
}

export async function judge(
  secret: string, signal: AbortSignal, card: DiscoverCard, label: Verdict,
): Promise<Receipt | "stale"> {
  const response = await adminFetch(endpoint, secret, {
    method: "POST", cache: "no-store", signal,
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      market_id: card.market_id,
      card_fingerprint: card.card_fingerprint,
      rank_seen: card.rank,
      label,
    }),
  });
  if (response.status === 409) return "stale";
  if (!response.ok) throw new Error();
  const receipt: Receipt = await response.json();
  if (!validCounts(receipt) || receipt.status !== "ok" || receipt.label !== label ||
      !count(receipt.id) || receipt.id === 0) throw new Error();
  return receipt;
}

/**
 * Remove a grade given earlier in this round, so another can take its place and the
 * count stays the same. False when the server finds no such grade of ours: it says 403
 * for one that is already gone, which is what a second try meets when only the reply to
 * the first was lost. Saving the new grade settles that, because the server refuses a
 * card that still has one.
 */
export async function takeBack(secret: string, signal: AbortSignal, id: number): Promise<boolean> {
  const response = await adminFetch(`/api/admin/ranking-judgments/${id}`, secret, {
    method: "DELETE", cache: "no-store", signal,
  });
  if (response.status === 403 || response.status === 404) return false;
  if (!response.ok) throw new Error();
  return true;
}
