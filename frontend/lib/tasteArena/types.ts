export type CloverMood = "curious" | "delighted" | "roasted" | "streak";

export type DuelVerdict = "a_better" | "b_better" | "both_great" | "both_dull";

export type IssueTag =
  | "confusing_wording"
  | "too_niche"
  | "too_obvious"
  | "forced_pairing"
  | "stale_odds";

export interface CloverState {
  xp: number;
  stage: 1 | 2 | 3 | 4 | 5;
  stage_name: string;
  min_xp: number;
  next_stage_xp: number | null;
  streak: number;
  duels_today: number;
  duels_total: number;
  mood: CloverMood;
  last_quip: string;
}

export interface PayoutRecord {
  at: string;
  amount_cents: number;
  note: string;
  recorded_by: number;
}

export interface WalletState {
  rate_cents: number;
  earned_today_cents: number;
  unpaid_balance_cents: number;
  lifetime_paid_cents: number;
  recent_payouts: PayoutRecord[];
}

export interface ArenaStateResponse {
  user_id?: number;
  clover: CloverState;
  wallet: WalletState;
  is_owner: boolean;
  has_previous_duel?: boolean;
}

export interface DuelCardOption {
  index?: number;
  id?: string;
  label: string;
}

export interface DuelCard {
  id: number;
  title: string;
  subtitle?: string | null;
  category: string;
  date_line: string;
  kind: "binary" | "multi";
  options: DuelCardOption[];
}

export interface RevealedOption {
  index?: number;
  id?: string;
  label: string;
  pct: number;
}

export interface DeckProgress {
  mode: "staged_wave" | "wave_complete" | "no_pairs_left" | "practice_exhausted" | "live_pool";
  wave_label: string | null;
  batch_id: string | null;
  batch_label: string;
  completed_cards: number | null;
  answered_cards?: number | null;
  offered_unanswered_cards?: number | null;
  unpaired_cards?: number | null;
  total_cards: number | null;
  remaining_cards: number | null;
  all_answered?: boolean;
  no_pairs_available?: boolean;
  wave_complete: boolean;
}

export interface NextDuelResponse {
  duel_id: string;
  card_a: DuelCard;
  card_b: DuelCard;
  deck?: DeckProgress;
}

export interface TurnResponse {
  actual_a: number;
  actual_b: number;
  options_a: RevealedOption[];
  options_b: RevealedOption[];
  reveal_line_a: string;
  reveal_line_b: string;
  accuracy_a_pts: number | null;
  accuracy_b_pts: number | null;
  earned_cents: number;
  xp_gained: number;
  stage_up: boolean;
  revised?: boolean;
  clover_state: CloverState;
  wallet: WalletState;
  quip: string;
  deck?: DeckProgress;
}

export interface UndoTurnResponse {
  duel_id: string;
  card_a: DuelCard;
  card_b: DuelCard;
  guess_a: number | string | null;
  guess_b: number | string | null;
  verdict: DuelVerdict;
  issue_tags: IssueTag[];
  play_ms?: number;
  result: Omit<TurnResponse, "clover_state" | "wallet">;
}

export interface OwnerHelperRow {
  user_id: number;
  display_name: string;
  email_masked: string;
  access_level: string;
  duels_today: number;
  duels_7d: number;
  duels_total: number;
  attentiveness_pct: number;
  rate_cents: number;
  unpaid_balance_cents: number;
  lifetime_paid_cents: number;
  last_active_at: string | null;
  payouts: PayoutRecord[];
}

export interface OwnerOverviewResponse {
  impact: {
    grades_by_surface: Record<string, number>;
    total_grades: number;
    duels_completed: number;
    mean_surprise_pts: number | null;
    issue_tags: Record<string, number>;
    pipeline_counts: {
      open_markets: number;
      tracked_events: number;
      taste_arena_duels: number;
    };
  };
  helpers: OwnerHelperRow[];
}

export const ISSUE_TAG_LABELS: Record<IssueTag, string> = {
  confusing_wording: "Confusing wording",
  too_niche: "Too niche",
  too_obvious: "Too obvious",
  forced_pairing: "Forced pairing",
  stale_odds: "Outdated odds",
};

export const CLOVER_STAGE_NAMES: Record<number, string> = {
  1: "Sprout Scout",
  2: "Clover Kit",
  3: "Line Hound",
  4: "Odds Whisperer",
  5: "Golden Oracle",
};

export const BINARY_GUESS_CHIPS = [10, 30, 50, 70, 90] as const;

const usdFormatter = new Intl.NumberFormat("en-US", {
  style: "currency",
  currency: "USD",
});

export function formatCents(cents: number): string {
  return usdFormatter.format((cents || 0) / 100);
}
