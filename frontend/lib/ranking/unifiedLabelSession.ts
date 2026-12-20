/**
 * Pure state/helper module for the #11996 (506: A) phone-first unified labeling page.
 */

import { isPlaceholderCardText } from "@/lib/text/noWordsRule";
import { normalizeGraderName } from "@/lib/ranking/gradeSession";

export type QuestionKind =
  | "assigned_card"
  | "claim_truth"
  | "compare_pair"
  | "keep_fix_drop"
  | "discover_single"
  | "grouping_judge";

export interface LabelChoiceSpec {
  value: string;
  label: string;
  hint: string;
}

export interface ReaderCardRow {
  label: string;
  percent?: number | null;
  display_value?: string | null;
}

export type ReaderCardLayout = "binary" | "rows" | "bars" | "bare";

export interface ClaimTruthCardData {
  market_id: number;
  title: string;
  source?: string;
  category: string;
  date_line: string;
  outcomes: string[];
  rules_note: string;
  claim_text: string;
  what_to_check: string[];
}

export interface ComparePairSide {
  prompt?: string;
  titles?: string[];
  label: string;
  source?: string;
  category?: string;
  eyebrow_date?: string;
  title: string;
  headline?: string | null;
  layout?: ReaderCardLayout;
  preview_rows?: ReaderCardRow[];
  footer_note?: string | null;
  subtitle?: string;
  bullets?: string[];
}

export interface ComparePairCardData {
  layout?: "fun_pair" | "fun_choice";
  comparison_kind?: "market" | "presentation";
  context_line?: string;
  card_a: ComparePairSide;
  card_b: ComparePairSide;
  what_to_check: string[];
}

export interface KeepFixDropCardData {
  title: string;
  headline: string | null;
  source?: string;
  category: string;
  date_line: string;
  layout?: ReaderCardLayout;
  preview_rows?: ReaderCardRow[];
  footer_note?: string | null;
  probability_text?: string | null;
  outcomes: string[];
  issue_context?: string;
  what_to_check: string[];
}

export interface UnifiedLabelItem {
  item_key: string;
  position: number;
  kind: QuestionKind;
  prompt: string;
  choices?: LabelChoiceSpec[];
  prior_answer?: string | null;
  saved_answer?: string | null;
  owner_answer?: string | null;
  card: ClaimTruthCardData | ComparePairCardData | KeepFixDropCardData;
}

/** Match the server's visible-text check even when a cached card predates it. */
export function hasLabelText(value: unknown): value is string {
  return typeof value === "string" && !isPlaceholderCardText(value);
}

export function hasCardWords(item: UnifiedLabelItem | UnifiedLabelExample): boolean {
  const { card } = item;
  if (!card) return false;
  if (item.kind === "compare_pair") {
    return "card_a" in card && [card.card_a, card.card_b].every(
      (side) => hasLabelText(side?.title) || hasLabelText(side?.headline),
    );
  }
  return "title" in card && (hasLabelText(card.title) ||
    ("headline" in card && hasLabelText(card.headline)));
}

export interface UnifiedLabelExample {
  item_key: string;
  kind: QuestionKind;
  prompt: string;
  choices?: LabelChoiceSpec[];
  card: ClaimTruthCardData | ComparePairCardData | KeepFixDropCardData;
  correct_answer: string;
  rule_tip: string;
  explanation: string;
}

export interface InboxSlot {
  title?: string;
  finished?: boolean;
  id: string;
  place: number;
  start_here: boolean;
  record_only: boolean;
}

export interface UnifiedBatchSummaryOption {
  unavailable_reason?: string;
  place?: number;
  start_here?: boolean;
  record_only?: boolean;
  answered_count?: number;
  skipped_count?: number;
  check_score?: CheckScoreSummary;
  batch_id: string;
  surface: string;
  question_kind: QuestionKind;
  title: string;
  short_label: string;
  intro: string;
  used_for?: string | null;
  example_count: number;
  total_items: number;
  completed_count: number;
  withdrawn_triples?: number;
}

export interface CheckScoreSummary {
  checks_correct: number;
  checks_total: number;
  accuracy_pct: number | null;
}

function validChecks(score: CheckScoreSummary, answers: number) {
  const { checks_correct: right, checks_total: checked } = score;
  return Number.isSafeInteger(right) && Number.isSafeInteger(checked) &&
    right >= 0 && right <= checked && checked <= answers;
}

// Ordinary sets have no skip breakdown. Show their own check score, without
// counting preference votes or mixing these checks into assigned reviews.
export function inboxBreakdown(row: UnifiedBatchSummaryOption): string | null {
  const { completed_count: completed, total_items: total, check_score: score } = row;
  if (!Number.isSafeInteger(completed) || !Number.isSafeInteger(total) || completed <= 0) return null;
  if (row.batch_id.startsWith("label-cu-")) return assignedBreakdown(row, completed, total);
  if (!score || completed !== total || !validChecks(score, completed) || !score.checks_total) return null;
  return `${score.checks_correct} of ${score.checks_total} checks right`;
}

// One completion can be an answer or a skip. Only answered facts have a score.
export function assignedBreakdown(
  row: Pick<UnifiedBatchSummaryOption, "answered_count" | "skipped_count" | "check_score">,
  completed: number,
  total: number,
): string | null {
  const { answered_count: answers, skipped_count: skips, check_score: score } = row;
  if (answers == null || skips == null || !Number.isSafeInteger(answers) || !Number.isSafeInteger(skips) ||
      answers < 0 || skips < 0 || answers + skips !== completed || completed > total) return null;
  const parts = [`${answers} answered`, `${skips} skipped`];
  if (score != null) {
    const { checks_correct: right, checks_total: checked } = score;
    if (!validChecks(score, answers) || completed !== total) return null;
    if (checked > 0) parts.push(`${right} of ${checked} checks right`);
  }
  return parts.join(" · ");
}

export interface AnswerCheckFeedback {
  is_check: boolean;
  check_kind?: "planted" | "known_clean" | null;
  caught?: boolean;
  expected_answer?: string | null;
  line?: string;
}

export interface UnifiedLabelAnswerResponse {
  comparison_omit?: number | null;
  earning_detail?: import("@/components/admin/LabelEarnings").EarningDetail | null;
  status: string;
  batch_id: string;
  surface: string;
  item_key: string;
  position: number;
  answer: string;
  grader: string;
  expert: boolean;
  check_feedback?: AnswerCheckFeedback;
  check_score?: CheckScoreSummary;
  daily_streak?: number;
  already_saved?: boolean;
  note_not_saved?: boolean;
}

export interface FlaggedChange {
  title: string;
  day: string;
  action: "fix" | "drop";
  change: "changed" | "removed";
}

export interface UnifiedBatchListResponse {
  inbox_order?: InboxSlot[];
  flagged_changes?: FlaggedChange[];
  grader: string | null;
  daily_status_message?: string | null;
  daily_streak?: number;
  flagged_resolved_count?: number;
  flagged_resolved_message?: string | null;
  batches: UnifiedBatchSummaryOption[];
}

export interface UnifiedBatchDetailResponse {
  flagged_changes?: FlaggedChange[];
  batch_id: string;
  surface: string;
  question_kind: QuestionKind;
  title: string;
  short_label: string;
  intro: string;
  used_for?: string | null;
  instructions: string[];
  choices: LabelChoiceSpec[];
  examples: UnifiedLabelExample[];
  total_items: number;
  already_completed: number;
  grader?: string | null;
  assignment_sha256?: string | null;
  check_score?: CheckScoreSummary;
  daily_streak?: number;
  flagged_resolved_count?: number;
  flagged_resolved_message?: string | null;
  withdrawn_triples?: number;
  items: UnifiedLabelItem[];
}

export interface CheckPerformance {
  planted_seen: number;
  planted_caught: number;
  catch_rate: number | null;
  known_clean_seen: number;
  false_alarms: number;
  false_alarm_rate: number | null;
  known_total: number;
  known_exact_matches: number;
  known_accuracy: number | null;
}

export interface LabelerSummaryRow extends CheckPerformance {
  grader: string;
  display_name?: string;
  expert: boolean;
  pool: "expert_gold" | "helper_separate";
  done_count: number;
  great_count?: number;
  keep_count?: number;
  answer_counts?: Record<string, number>;
  total_items?: number;
  last_answered_at: string | null;
  peer_overlap_items: number;
  peer_matched_items: number;
  peer_agreement_rate: number | null;
  owner_overlap_items?: number;
  owner_exact_matched_items?: number;
  owner_agreement_rate?: number | null;
  owner_binary_matched_items?: number;
  owner_binary_agreement_rate?: number | null;
}

export interface UnifiedLabelSummaryResponse {
  consistency?: { matched: number; compared: number };
  answered_count?: number;
  skipped_count?: number;
  flagged_changes?: FlaggedChange[];
  batch_id: string;
  surface: string;
  question_kind: QuestionKind;
  title: string;
  used_for?: string | null;
  total_items: number;
  grader: string | null;
  grader_expert: boolean;
  grader_pool: "expert_gold" | "helper_separate";
  done_count: number;
  great_count?: number;
  keep_count?: number;
  answer_counts?: Record<string, number>;
  peer_overlap_items: number;
  peer_matched_items: number;
  peer_agreement_rate: number | null;
  other_labeler_count: number;
  check_performance: CheckPerformance;
  check_score?: CheckScoreSummary;
  daily_streak?: number;
  flagged_resolved_message?: string | null;
  retro_summary?: {
    batch_id?: string;
    grader?: string | null;
    counts?: Record<string, number>;
    by_role?: {
      single?: Record<string, number>;
      pair?: Record<string, number>;
    };
    total_triples: number;
    active_triples: number;
    withdrawn_triples: number;
    complete_triples: number;
    incomplete_triples: number;
  };
  helper_rows_kept_apart: boolean;
  labelers?: LabelerSummaryRow[];
  expert_labeler_count: number;
  helper_labeler_count: number;
}

export interface OwnerLabelHelperSetRow extends LabelerSummaryRow {
  batch_id: string;
  title: string;
  short_label: string;
  total_items: number;
}

export interface OwnerLabelHelperRow {
  grader: string;
  display_name: string;
  expert: boolean;
  pool: "expert_gold" | "helper_separate";
  last_answered_at: string | null;
  sets: OwnerLabelHelperSetRow[];
}

export interface OwnerLabelCardAnswer {
  grader: string;
  display_name: string;
  expert: boolean;
  answer: string;
  note: string;
  graded_at: string | null;
}

export interface OwnerLabelCardRow {
  item_key: string;
  position: number;
  kind: QuestionKind;
  prompt: string;
  card: ClaimTruthCardData | ComparePairCardData | KeepFixDropCardData;
  is_check: boolean;
  check_kind?: "planted" | "known_clean" | null;
  expected_answer?: string | null;
  owner_answer?: string | null;
  answers: OwnerLabelCardAnswer[];
}

export interface OwnerLabelBatchResults {
  batch_id: string;
  surface: string;
  question_kind: QuestionKind;
  title: string;
  short_label: string;
  total_items: number;
  real_count: number;
  check_count: number;
  labelers: LabelerSummaryRow[];
  cards: OwnerLabelCardRow[];
}

export interface FlaggedCardNote {
  answer: string;
  display_name: string;
  note: string;
}

export interface FlaggedCardListItem {
  item_key: string;
  title: string;
  headline?: string | null;
  category: string;
  date_line: string;
  source: string;
  drop_count: number;
  fix_count: number;
  keep_count: number;
  flag_count: number;
  helpers_agreed: number;
  majority_answer: string;
  notes: FlaggedCardNote[];
  status: "left_discover" | "updated" | "still_live";
  status_label: string;
  last_flagged_at: string | null;
}

export interface DailyFlaggedList {
  day: string;
  flagged_count: number;
  items: FlaggedCardListItem[];
  issue_title: string;
  issue_markdown: string;
}

export interface OwnerLabelResultsResponse {
  helpers: OwnerLabelHelperRow[];
  batches: OwnerLabelBatchResults[];
  flagged_lists?: DailyFlaggedList[];
}

export const GRADER_NAME_STORAGE_KEY = "bainluck_unified_label_grader";
export const EXAMPLES_DONE_STORAGE_KEY = "bainluck_unified_label_examples_done";
export const GUIDE_SEEN_STORAGE_KEY = "bainluck_unified_label_guide_seen";

export function guideSeenStorageKey(batchId: string, graderName: string): string {
  const norm = normalizeLabelerName(graderName).toLowerCase() || "default";
  return `${batchId}::${norm}`;
}

export function normalizeLabelerName(raw: string): string {
  return normalizeGraderName(raw);
}

export function batchesPath(withInbox = false): string {
  return "/api/admin/ranking/label/batches" + (withInbox ? "?cu_inbox=1" : "");
}

export function batchDetailPath(batchId: string, includeCompleted = false): string {
  const base = `/api/admin/ranking/label/batch/${encodeURIComponent(batchId)}`;
  return includeCompleted ? `${base}?include_completed=true` : base;
}

export function batchSummaryPath(batchId: string): string {
  return `/api/admin/ranking/label/summary?batch_id=${encodeURIComponent(batchId)}`;
}

export function ownerLabelResultsPath(): string {
  return "/api/admin/ranking/label/results";
}

export function formatLabelResultTimestampPT(iso: string | null): string {
  if (!iso) return "—";
  const dt = new Date(iso);
  if (Number.isNaN(dt.getTime())) return iso;
  const formatted = new Intl.DateTimeFormat("en-US", {
    timeZone: "America/Los_Angeles",
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
  }).format(dt);
  return `${formatted} PT`;
}

export function labelRequestInit(grader: string | null): RequestInit | undefined {
  return grader ? { headers: { "X-Grader-Name": encodeURIComponent(grader) } } : undefined;
}

export function batchFromSearch(search: string): string | null {
  const raw = new URLSearchParams(search).get("batch");
  return raw && /^[A-Za-z0-9-]{1,64}$/.test(raw) ? raw : null;
}

export function formatPeerMatchLine(summary: UnifiedLabelSummaryResponse): string {
  if (summary.done_count === 0) {
    return "No saved answers yet on this batch.";
  }
  if (summary.peer_overlap_items === 0 || summary.peer_agreement_rate == null) {
    return "You are the first person to label these cards, so there are no shared peer answers to compare against.";
  }
  const pct = Math.round(summary.peer_agreement_rate * 100);
  return `Matched other labelers on ${summary.peer_matched_items} of ${summary.peer_overlap_items} shared cards (${pct}%).`;
}

export function formatCheckFeedbackLines(checks: CheckPerformance): string[] {
  const lines: string[] = [];
  if (checks.planted_seen > 0) {
    lines.push(`Caught ${checks.planted_caught} of ${checks.planted_seen} mistake checks`);
  }
  if (checks.known_clean_seen > 0) {
    lines.push(
      checks.false_alarms === 0
        ? `Kept all ${checks.known_clean_seen} known-good checks clean (0 false alarms)`
        : `${checks.false_alarms} of ${checks.known_clean_seen} known-good checks flagged`,
    );
  }
  return lines;
}

export function formatPlainCheckResultLines(checks: CheckPerformance): string[] {
  const lines: string[] = [];
  if (checks.planted_seen > 0) {
    lines.push(
      checks.planted_seen === 1 && checks.planted_caught === 1
        ? "You caught the 1 planted mistake."
        : `You caught ${checks.planted_caught} of the ${checks.planted_seen} planted ${
            checks.planted_seen === 1 ? "mistake" : "mistakes"
          }.`,
    );
  }
  if (checks.false_alarms > 0) {
    lines.push(
      `You flagged ${checks.false_alarms} ${
        checks.false_alarms === 1 ? "card" : "cards"
      } that ${checks.false_alarms === 1 ? "was" : "were"} fine.`,
    );
  }
  return lines;
}

export function readCompletedExamplesMap(): Record<string, boolean> {
  try {
    const raw = localStorage.getItem(EXAMPLES_DONE_STORAGE_KEY);
    if (!raw) return {};
    const parsed = JSON.parse(raw);
    return typeof parsed === "object" && parsed !== null ? parsed : {};
  } catch {
    return {};
  }
}

export function markExamplesCompleted(batchId: string): void {
  try {
    const current = readCompletedExamplesMap();
    current[batchId] = true;
    localStorage.setItem(EXAMPLES_DONE_STORAGE_KEY, JSON.stringify(current));
  } catch {
    // localStorage unavailable: helper can still complete worked examples cleanly
  }
}

export function readSeenGuideMap(): Record<string, boolean> {
  try {
    const raw = localStorage.getItem(GUIDE_SEEN_STORAGE_KEY);
    if (!raw) return {};
    const parsed = JSON.parse(raw);
    return typeof parsed === "object" && parsed !== null ? parsed : {};
  } catch {
    return {};
  }
}

export function markGuideSeen(batchId: string, graderName: string): void {
  try {
    const current = readSeenGuideMap();
    current[guideSeenStorageKey(batchId, graderName)] = true;
    localStorage.setItem(GUIDE_SEEN_STORAGE_KEY, JSON.stringify(current));
  } catch {
    // localStorage unavailable
  }
}

export function formatAnswerLabel(raw: string): string {
  switch (raw.toLowerCase()) {
    case "great":
      return "Great";
    case "keep":
      return "Keep";
    case "fix":
      return "Fix";
    case "dull":
      return "Dull";
    case "drop":
      return "Drop";
    case "shareable":
      return "Shareable";
    case "interesting":
      return "Interesting";
    case "neither":
      return "Neither";
    case "amazing":
      return "Amazing";
    case "fine":
      return "Fine";
    case "no":
      return "No";
    case "true":
      return "True";
    case "false":
      return "False";
    case "cant_tell":
      return "Can't tell";
    case "a":
      return "Card A";
    case "tie":
      return "Tie";
    case "b":
      return "Card B";
    default:
      return raw;
  }
}

export function answerBadgeClass(raw: string): string {
  const norm = raw.toLowerCase();
  if (norm === "drop" || norm === "false" || norm === "neither" || norm === "no") {
    return "border-accent-danger/40 bg-accent-danger/10 text-accent-danger";
  }
  if (norm === "fix" || norm === "cant_tell" || norm === "interesting" || norm === "fine") {
    return "border-accent-warning/40 bg-accent-warning/10 text-accent-warning";
  }
  if (norm === "great" || norm === "keep" || norm === "true" || norm === "shareable" || norm === "amazing") {
    return "border-accent-success/40 bg-accent-success/10 text-accent-success";
  }
  if (norm === "dull") {
    return "border-surface-border bg-surface-elevated text-text-secondary-strong";
  }
  return "border-surface-border bg-surface-elevated text-text-primary";
}

export function formatOwnerMatchSummary(setRow: OwnerLabelHelperSetRow | undefined): string {
  const overlap = setRow?.owner_overlap_items ?? 0;
  if (!setRow || overlap <= 0 || setRow.owner_agreement_rate == null) {
    return "—";
  }
  const exact = setRow.owner_exact_matched_items ?? 0;
  return `${Math.round(setRow.owner_agreement_rate * 100)}% (${exact}/${overlap})`;
}
