/**
 * Signed-in own-history "Your calls moved & settled" recap client.
 *
 * Strictly zero cookies, zero localStorage/sessionStorage writes, and zero
 * client-side probability rounding: prints server-allocated `then_display` and
 * `now_display` verbatim (so open near-certain rows read `>99%`, never `100%`).
 */

import { API_URL } from "../api";

export type CallRecapStatus = "moved" | "settled";
export type CallRecapVerdict = "nailed" | "plot_twist" | null;
export type CallRecapSide = "above_50" | "below_50" | null;

export interface CallRecapItem {
  market_id: number;
  outcome_id: number;
  outcome_name: string | null;
  title: string;
  topic: string;
  game_kind: "daily" | "rodeo" | "showdown" | string;
  card_kind: "chance" | "side" | "four" | string;
  day_pt: string;
  answered_at: string | null;
  status: CallRecapStatus;
  then_pct: number;
  then_display: string;
  now_pct: number;
  now_display: string;
  delta_pp: number;
  you_picked_pct: number | null;
  you_picked_side: CallRecapSide;
  verdict: CallRecapVerdict;
  settled_winner: boolean | null;
  href: string;
}

export interface CallsRecapResponse {
  available: boolean;
  generated_at: string;
  lookback_days: number;
  min_swing_pp: number;
  checked_count: number;
  withheld_count: number;
  settled_count: number;
  moved_count: number;
  items: CallRecapItem[];
}

export function formatRecapSummaryPill(
  settledCount: number,
  movedCount: number,
): string {
  const parts: string[] = [];
  if (settledCount > 0) parts.push(`${settledCount} settled`);
  if (movedCount > 0) parts.push(`${movedCount} ${movedCount === 1 ? "swing" : "swings"}`);
  return parts.join(" · ");
}

export function formatRecapDeltaBadge(item: CallRecapItem): string {
  if (item.status === "settled") {
    if (item.verdict === "nailed") return "You nailed it";
    if (item.verdict === "plot_twist") return "Plot twist";
    return item.settled_winner === true ? "Settled Yes" : "Settled No";
  }
  const sign = item.delta_pp > 0 ? "+" : "";
  return `${sign}${item.delta_pp} pts`;
}

export function formatRecapPlayerCall(item: CallRecapItem): string | null {
  if (typeof item.you_picked_pct === "number" && Number.isFinite(item.you_picked_pct)) {
    return `Your call ${item.you_picked_pct}%`;
  }
  if (item.you_picked_side === "above_50") return "Your call above 50%";
  if (item.you_picked_side === "below_50") return "Your call below 50%";
  return null;
}

export async function fetchMyCallsRecap(
  options: {
    getToken: () => Promise<string | null>;
    limit?: number;
    days?: number;
    signal?: AbortSignal;
  },
): Promise<CallsRecapResponse | null> {
  const token = await options.getToken();
  if (!token) return null;
  const params = new URLSearchParams();
  if (typeof options.limit === "number") params.set("limit", String(options.limit));
  if (typeof options.days === "number") params.set("days", String(options.days));
  const query = params.toString();
  const url = `${API_URL}/api/guess/me/calls-recap${query ? `?${query}` : ""}`;
  const resp = await fetch(url, {
    method: "GET",
    headers: { Authorization: `Bearer ${token}` },
    cache: "no-store",
    signal: options.signal,
  });
  if (!resp.ok) return null;
  const data = (await resp.json()) as CallsRecapResponse;
  if (!data || !data.available || !Array.isArray(data.items)) return null;
  return data;
}
