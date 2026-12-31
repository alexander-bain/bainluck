// Client helpers for the daily /guess challenge and group boards (#12619, 443: A).
// Talks ONLY to `/api/guess/*`, sends ONLY `(day, nickname, answers, step_times)`,
// and merges stored group entries with local and `#g=` link entries without duplicates.

import { API_URL } from "../api";
import { describeLoadFailure } from "../loadFailure";
import { earlyTodayPackAnswer } from "./earlyTodayPack";
import type { GamePack, PlayerEntry } from "./types";

export const GROUP_CODE_RE = /^[a-z0-9]{8,24}$/;
export const TYPED_NAMES_SWITCH_DAY = "2026-12-15";

export type TypedNamesNoticeScope = "today" | "that_day" | "assigned";

export function typedNamesNoticeScope(day: string, isToday: boolean): TypedNamesNoticeScope {
  if (isToday) return "today";
  if (/^\d{4}-\d{2}-\d{2}$/.test(day) && day >= TYPED_NAMES_SWITCH_DAY) return "that_day";
  return "assigned";
}

export function typedNamesVisibilitySentence(scope: TypedNamesNoticeScope): string | null {
  if (scope === "today") return "Your name and score show on today's board.";
  if (scope === "that_day") return "Your name and score show on that day's board.";
  return null;
}

const CODE_CHARS = "0123456789abcdefghijklmnopqrstuvwxyz";

export interface DailyEditionResponse {
  day: string;
  today_day?: string;
  is_today?: boolean;
  edition_code: string;
  pack_version?: string | null;
  frozen_at: string;
  bet_check_yes_pct?: number | null;
  pack: GamePack;
}

export interface GroupBoardEntry {
  entry_id?: number;
  nickname: string;
  answers: number[];
  step_times: number[];
  points: number;
  step_points: number[];
  step_labels?: string[];
  total_time_seconds: number;
  is_signed_in?: boolean;
}

export interface PublicBoardEntry {
  entry_id: number;
  rank: number;
  nickname: string;
  points: number;
  step_points: number[];
  step_labels: string[];
  total_time_seconds: number;
  is_signed_in?: boolean;
}

export interface PublicBoardPureLuckRow {
  nickname: string;
  is_pure_luck: boolean;
  rank: number;
  points: number;
  step_points: number[];
  step_labels: string[];
  total_time_seconds: number;
}

export interface ScoreCurve {
  source: "random_games" | "players";
  sample_count: number;
  player_count: number;
  player_threshold: number;
  random_games_count: number;
  random_counts: Record<string, number>;
  player_counts: Record<string, number>;
}

export interface PublicBoardResponse {
  day: string;
  edition_code: string;
  steps: { name: string }[];
  total_count: number;
  page: number;
  page_size: number;
  total_pages: number;
  entries: PublicBoardEntry[];
  me: PublicBoardEntry | null;
  pure_luck?: PublicBoardPureLuckRow | null;
  score_curve?: ScoreCurve | null;
}

export interface GroupBoardResponse {
  day: string;
  edition_code: string;
  pack_version?: string | null;
  group_code: string;
  entry_id?: number;
  entry_key?: string;
  entries: GroupBoardEntry[];
}

export interface GroupEntrySubmissionPayload {
  day: string;
  nickname: string;
  answers: number[];
  step_times: number[];
  pack_version?: string | null;
}

export interface GroupEntryRenamePayload {
  entry_key: string;
  nickname: string;
}

export interface AdminHiddenEntry {
  entry_id: number;
  nickname: string;
  points: number;
  total_time_seconds: number;
  hidden_at: string | null;
  in_group: boolean;
}

export interface AdminHiddenResponse {
  authorized: boolean;
  day: string;
  entries: AdminHiddenEntry[];
}

export const DAILY_PACK_CHANGED_REASON = "daily_pack_changed";
export const DAILY_PACK_CHANGED_COPY =
  "Today's game was updated. Start a fresh run to post to the board.";

export class GuessApiError extends Error {
  status: number;
  reason: string | null;
  constructor(status: number, message: string, reason: string | null = null) {
    super(message);
    this.name = "GuessApiError";
    this.status = status;
    this.reason = reason;
  }
}

export function isDailyPackChangedError(err: unknown): boolean {
  return (
    err instanceof GuessApiError &&
    err.status === 409 &&
    err.reason === DAILY_PACK_CHANGED_REASON
  );
}

const EXTRA_LATIN_FOLDS: Record<string, string> = {
  ø: "o",
  ð: "d",
  đ: "d",
  þ: "th",
  ł: "l",
  ß: "ss",
  æ: "ae",
  œ: "oe",
  ı: "i",
};

function foldNicknameLetter(ch: string): string {
  let mapped = "";
  for (const c of ch.toLowerCase()) {
    mapped += EXTRA_LATIN_FOLDS[c] ?? c;
  }
  const plain = mapped.normalize("NFD").replace(/[\u0300-\u036f]/g, "");
  return plain.length > 0 && /^[a-z]+$/.test(plain) ? plain : "";
}

export function cleanDailyNickname(raw: string): string {
  const normalized = raw
    .replace(/[\x00-\x1f\x7f]+/g, " ")
    .normalize("NFC")
    .replace(/[’‘ʼ]/g, "'")
    .replace(/\s+/g, " ")
    .trim();
  return Array.from(normalized).slice(0, 12).join("").trim();
}

export function isAllowedNicknameChars(raw: string): boolean {
  const normalized = cleanDailyNickname(raw);
  if (!normalized) return false;
  let hasLetterOrDigit = false;
  for (const ch of normalized) {
    if (ch === " " || ch === "." || ch === "'" || ch === "-") {
      continue;
    }
    if (ch >= "0" && ch <= "9") {
      hasLetterOrDigit = true;
      continue;
    }
    if (foldNicknameLetter(ch)) {
      hasLetterOrDigit = true;
      continue;
    }
    return false;
  }
  return hasLetterOrDigit;
}

export function formatOrdinal(n: number): string {
  const num = Math.trunc(Math.abs(n));
  const mod100 = num % 100;
  if (mod100 >= 11 && mod100 <= 13) return `${num}th`;
  switch (num % 10) {
    case 1:
      return `${num}st`;
    case 2:
      return `${num}nd`;
    case 3:
      return `${num}rd`;
    default:
      return `${num}th`;
  }
}

function isSafeBoardErrorMessage(msg: string): boolean {
  const trimmed = msg.trim();
  if (!trimmed || trimmed.length > 140 || /[\r\n]|\S{24,}/.test(trimmed)) return false;
  if (/[:{}[\]<>]|\/api\/|https?:\/\/|[a-z0-9]+_[a-z0-9_]+/i.test(trimmed)) return false;
  if (
    /\b(?:http\s*\d{3}|[a-z]+error|conflict|revision|stale|version|lock|column|table|row|entity|index|null|undefined|detail|invalid input|traceback|exception|sqlalchemy|postgres|psycopg|stack|errno|constraint|duplicate|unique|violation|cannot read)\b/i.test(
      trimmed,
    )
  ) {
    return false;
  }
  return (
    /^[A-Z0-9"']/.test(trimmed) &&
    /\b(?:another|name|nickname|board|round|seat|player|games?|reports?|requests?|minutes?|moments?|try again)\b/i.test(
      trimmed,
    )
  );
}

export function readerSafeBoardError(err: unknown, fallback: string): string {
  if (isDailyPackChangedError(err)) {
    return DAILY_PACK_CHANGED_COPY;
  }
  if (err instanceof GuessApiError) {
    const trimmed = err.message.trim();
    if (err.status === 429) {
      return isSafeBoardErrorMessage(trimmed)
        ? trimmed
        : "Too many requests from here right now. Wait a moment and try again.";
    }
    if (err.status === 409) {
      return isSafeBoardErrorMessage(trimmed)
        ? trimmed
        : "That name is already on this board. Pick another name.";
    }
    if (err.status < 500 && err.reason === "nickname_refused") {
      return isSafeBoardErrorMessage(trimmed)
        ? trimmed
        : "Pick another name to put this score on the board.";
    }
  }
  return fallback;
}

export function readerSafeRoundActionError(err: unknown, fallback: string): string {
  if (err instanceof GuessApiError && (err.status === 404 || err.status === 410)) {
    return describeLoadFailure({ status: err.status }, "Showdown round").message;
  }
  return readerSafeBoardError(err, fallback);
}

export function isValidGroupCode(raw: string | null | undefined): raw is string {
  return typeof raw === "string" && GROUP_CODE_RE.test(raw);
}

/** Extract the 2-char legacy edition code from `#g=<code>...` when present in `knownCodes`. */
export function extractLegacyHashCode(fragment: string, knownCodes: Record<string, unknown>): string | null {
  const raw = fragment.replace(/^#/, "");
  if (!raw.startsWith("g=")) return null;
  const code = raw.slice(2).split(".")[0] ?? "";
  return code && Object.prototype.hasOwnProperty.call(knownCodes, code) ? code : null;
}

/** Generate a fresh 10-character lowercase alphanumeric group code. */
export function generateGroupCode(): string {
  const len = 10;
  const out: string[] = [];
  if (typeof globalThis.crypto !== "undefined" && typeof globalThis.crypto.getRandomValues === "function") {
    const bytes = new Uint8Array(len);
    globalThis.crypto.getRandomValues(bytes);
    for (let i = 0; i < len; i += 1) {
      out.push(CODE_CHARS[bytes[i] % CODE_CHARS.length]);
    }
    return out.join("");
  }
  for (let i = 0; i < len; i += 1) {
    out.push(CODE_CHARS[Math.floor(Math.random() * CODE_CHARS.length)]);
  }
  return out.join("");
}

export async function readErrorInfo(res: Response, fallback: string): Promise<{ detail: string; reason: string | null }> {
  try {
    const body = (await res.json()) as { detail?: unknown; reason?: unknown };
    const detailObj =
      body?.detail && typeof body.detail === "object" && !Array.isArray(body.detail)
        ? (body.detail as { reason?: unknown; message?: unknown })
        : null;
    const detail =
      typeof body?.detail === "string" && body.detail.trim()
        ? body.detail
        : typeof detailObj?.message === "string" && detailObj.message.trim()
          ? detailObj.message
          : fallback;
    const reason =
      typeof body?.reason === "string" && body.reason.trim()
        ? body.reason
        : typeof detailObj?.reason === "string" && detailObj.reason.trim()
          ? detailObj.reason
          : null;
    return { detail, reason };
  } catch {
    // Non-JSON body; keep the caller-friendly fallback message.
  }
  return { detail: fallback, reason: null };
}

export async function fetchTodayPack(day?: string | null, signal?: AbortSignal): Promise<DailyEditionResponse> {
  const qs = day ? `?day=${encodeURIComponent(day)}` : "";
  // A paid ad's link asks for today's cards before this code has loaded (#15273): use that answer
  // when it is whole. Anything less and the cards are asked for in the usual way.
  const early = day ? null : await earlyTodayPackAnswer(signal);
  if (isWholeEdition(early)) return early;
  const res = await fetch(`${API_URL}/api/guess/today${qs}`, { cache: "no-store", signal });
  if (!res.ok) {
    const info = await readErrorInfo(res, "Today's cards are not ready right now.");
    throw new GuessApiError(res.status, info.detail, info.reason);
  }
  const data = (await res.json()) as DailyEditionResponse;
  if (!isWholeEdition(data)) {
    throw new GuessApiError(502, "Today's cards came back incomplete.");
  }
  return data;
}

/** An answer with a set of at least one card in it. */
function isWholeEdition(data: unknown): data is DailyEditionResponse {
  const pack = (data as DailyEditionResponse | null | undefined)?.pack;
  return Boolean(pack && Array.isArray(pack.cards) && pack.cards.length > 0);
}

export async function fetchGroupBoard(groupCode: string, day?: string | null): Promise<GroupBoardResponse> {
  const qs = day ? `?day=${encodeURIComponent(day)}` : "";
  const res = await fetch(`${API_URL}/api/guess/groups/${encodeURIComponent(groupCode)}${qs}`, { cache: "no-store" });
  if (!res.ok) {
    const info = await readErrorInfo(res, "Could not load the group board right now.");
    throw new GuessApiError(res.status, info.detail, info.reason);
  }
  return (await res.json()) as GroupBoardResponse;
}

export async function fetchPublicBoard(
  day: string,
  page = 1,
  pageSize = 20,
  entryId?: number | null,
): Promise<PublicBoardResponse> {
  const params = new URLSearchParams({
    day,
    page: String(page),
    page_size: String(pageSize),
    typed_names: "true",
  });
  if (typeof entryId === "number" && Number.isInteger(entryId) && entryId > 0) {
    params.set("entry_id", String(entryId));
  }
  const res = await fetch(`${API_URL}/api/guess/board?${params.toString()}`, { cache: "no-store" });
  if (!res.ok) {
    const info = await readErrorInfo(res, "Could not load the public board right now.");
    throw new GuessApiError(res.status, info.detail, info.reason);
  }
  return (await res.json()) as PublicBoardResponse;
}

export async function fetchAdminHiddenEntries(
  day: string,
  token: string,
  groupCode?: string | null,
): Promise<AdminHiddenResponse> {
  const params = new URLSearchParams({ day });
  if (groupCode) params.set("group_code", groupCode);
  const res = await fetch(`${API_URL}/api/guess/admin/hidden?${params.toString()}`, {
    headers: { Authorization: `Bearer ${token}` },
    cache: "no-store",
  });
  if (!res.ok) {
    const info = await readErrorInfo(res, "Admin check failed.");
    throw new GuessApiError(res.status, info.detail, info.reason);
  }
  return (await res.json()) as AdminHiddenResponse;
}

export async function adminHideGuessEntry(entryId: number, token: string): Promise<void> {
  const res = await fetch(`${API_URL}/api/guess/admin/entries/${entryId}/hide`, {
    method: "POST",
    headers: { Authorization: `Bearer ${token}` },
  });
  if (!res.ok) {
    const info = await readErrorInfo(res, "Could not hide that entry right now.");
    throw new GuessApiError(res.status, info.detail, info.reason);
  }
}

export async function adminUnhideGuessEntry(entryId: number, token: string): Promise<void> {
  const res = await fetch(`${API_URL}/api/guess/admin/entries/${entryId}/unhide`, {
    method: "POST",
    headers: { Authorization: `Bearer ${token}` },
  });
  if (!res.ok) {
    const info = await readErrorInfo(res, "Could not put that entry back right now.");
    throw new GuessApiError(res.status, info.detail, info.reason);
  }
}

export interface SubmitGroupEntryOptions {
  getToken?: () => Promise<string | null>;
}

export async function submitGroupEntry(
  groupCode: string,
  payload: GroupEntrySubmissionPayload,
  options?: SubmitGroupEntryOptions,
): Promise<GroupBoardResponse> {
  // Send ONLY day, nickname, answers, step_times, and optional displayed pack_version — never a client-computed score or identifier.
  const body: Record<string, unknown> = {
    day: payload.day,
    nickname: payload.nickname,
    answers: payload.answers,
    step_times: payload.step_times,
  };
  if (typeof payload.pack_version === "string" && payload.pack_version.trim()) {
    body.pack_version = payload.pack_version.trim();
  }
  const headers: Record<string, string> = { "Content-Type": "application/json" };
  if (options?.getToken) {
    const rawToken = await options.getToken().catch(() => null);
    const token = typeof rawToken === "string" ? rawToken.trim() : "";
    if (token) {
      headers.Authorization = `Bearer ${token}`;
    }
  }
  const res = await fetch(`${API_URL}/api/guess/groups/${encodeURIComponent(groupCode)}/entries`, {
    method: "POST",
    headers,
    body: JSON.stringify(body),
  });
  if (!res.ok) {
    const info = await readErrorInfo(res, "Could not save your finished game right now.");
    throw new GuessApiError(res.status, info.detail, info.reason);
  }
  return (await res.json()) as GroupBoardResponse;
}

export async function renameGroupEntry(
  groupCode: string,
  entryId: number,
  payload: GroupEntryRenamePayload,
): Promise<GroupBoardResponse> {
  const res = await fetch(`${API_URL}/api/guess/groups/${encodeURIComponent(groupCode)}/entries/${entryId}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      entry_key: payload.entry_key,
      nickname: payload.nickname,
    }),
  });
  if (!res.ok) {
    const info = await readErrorInfo(res, "Could not update your name right now.");
    throw new GuessApiError(res.status, info.detail, info.reason);
  }
  return (await res.json()) as GroupBoardResponse;
}

export function groupEntryToPlayerEntry(pack: GamePack, row: GroupBoardEntry): PlayerEntry {
  const name = cleanDailyNickname(row.nickname) || row.nickname.slice(0, 12);
  return {
    entryId: typeof row.entry_id === "number" && row.entry_id > 0 ? row.entry_id : undefined,
    name,
    guesses: pack.cards.map((_, i) => (typeof row.answers[i] === "number" ? row.answers[i] : null)),
    ratings: pack.cards.map(() => 0),
    good: pack.cards.map(() => false),
    times: pack.steps.map((_, s) => (typeof row.step_times[s] === "number" ? row.step_times[s] : 0)),
    fun: 0,
    from: "server",
  };
}

/**
 * Merge local players (`here`), stored group board players (`stored`), and
 * `#g=` fragment players (`fromLink`) with strictly ONE row per entry id or nickname.
 */
export function mergeGroupPlayers(here: PlayerEntry[], stored: PlayerEntry[], fromLink: PlayerEntry[]): PlayerEntry[] {
  const out: PlayerEntry[] = [];
  const seen = new Set<string>();
  const seenEntryIds = new Set<number>();
  const add = (entry: PlayerEntry) => {
    const key = entry.name.trim().toLowerCase();
    const entryId = typeof entry.entryId === "number" && Number.isInteger(entry.entryId) && entry.entryId > 0 ? entry.entryId : null;
    if (!key || seen.has(key) || (entryId !== null && seenEntryIds.has(entryId))) return;
    seen.add(key);
    if (entryId !== null) seenEntryIds.add(entryId);
    out.push(entry);
  };
  for (const p of here) add(p);
  for (const p of stored) add(p);
  for (const p of fromLink) add(p);
  return out;
}

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

/** Format a YYYY-MM-DD day string as a short readable label without timezone shift. */
export function formatDayLabel(dayIso: string): string {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(dayIso.trim());
  if (!m) return dayIso;
  const monthIdx = Number(m[2]) - 1;
  const dayNum = Number(m[3]);
  const monthName = MONTHS[monthIdx];
  if (!monthName || !Number.isInteger(dayNum) || dayNum < 1 || dayNum > 31) return dayIso;
  return `${monthName} ${dayNum}`;
}

export type CardRatingTarget = "card" | "roast";
export type CardVote = "up" | "down";
export type CardDownReason =
  | "unknown_subject"
  | "too_hard"
  | "confusing"
  | "not_interesting";
export type RoastFaceVote = "no" | "okay" | "good" | "funny" | "too_good";
export type CardRatingVote = CardVote | RoastFaceVote;

export const CARD_DOWN_REASONS: ReadonlyArray<{
  code: CardDownReason;
  label: string;
}> = [
  { code: "unknown_subject", label: "Didn't know the subject" },
  { code: "too_hard", label: "Too hard to guess" },
  { code: "confusing", label: "Confusing" },
  { code: "not_interesting", label: "Not interesting" },
];

const VALID_CARD_DOWN_REASONS = new Set<string>(CARD_DOWN_REASONS.map((r) => r.code));
const RODEO_SERVED_CARD_ID_RE = /^srv-\d+$/;

export function isServedRodeoCardId(cardId: string): boolean {
  return RODEO_SERVED_CARD_ID_RE.test(cardId);
}

const VALID_ROAST_FACE_VOTES = new Set<string>(["no", "okay", "good", "funny", "too_good"]);

export function loadCardVote(day: string, cardId: string, target: CardRatingTarget): CardRatingVote | null {
  try {
    if (typeof window === "undefined" || !window.localStorage) return null;
    const raw = window.localStorage.getItem(`guess_vote:${day}:${cardId}:${target}`);
    if (!raw) return null;
    if (target === "card") {
      return raw === "up" || raw === "down" ? raw : null;
    }
    return VALID_ROAST_FACE_VOTES.has(raw) ? (raw as RoastFaceVote) : null;
  } catch {
    return null;
  }
}

export function saveCardVote(day: string, cardId: string, target: CardRatingTarget, vote: CardRatingVote): void {
  try {
    if (typeof window === "undefined" || !window.localStorage) return;
    window.localStorage.setItem(`guess_vote:${day}:${cardId}:${target}`, vote);
  } catch {
    // Ignore private-browsing storage errors cleanly.
  }
}

const CARD_VOTE_KEY_RE = /^guess_vote:([^:]+):(.+):card$/;

/**
 * The ids of the cards whose latest thumb on this device is down (#16312).
 * A vote is kept under the day it was given, so a card thumbed up on a later
 * day is not on the list. Empty when the browser blocks its storage.
 */
export function loadVotedDownCardIds(): string[] {
  try {
    if (typeof window === "undefined" || !window.localStorage) return [];
    const latest = new Map<string, { day: string; vote: string | null }>();
    for (let i = 0; i < window.localStorage.length; i += 1) {
      const key = window.localStorage.key(i);
      const match = key === null ? null : CARD_VOTE_KEY_RE.exec(key);
      if (key === null || match === null) continue;
      const [, day, cardId] = match;
      const known = latest.get(cardId);
      if (known === undefined || day > known.day) {
        latest.set(cardId, { day, vote: window.localStorage.getItem(key) });
      }
    }
    return [...latest].filter(([, entry]) => entry.vote === "down").map(([cardId]) => cardId);
  } catch {
    return [];
  }
}

export function loadCardDownReason(day: string, cardId: string): CardDownReason | null {
  try {
    if (typeof window === "undefined" || !window.localStorage) return null;
    const raw = window.localStorage.getItem(`guess_vote_reason:${day}:${cardId}`);
    if (!raw) return null;
    return VALID_CARD_DOWN_REASONS.has(raw) ? (raw as CardDownReason) : null;
  } catch {
    return null;
  }
}

export function saveCardDownReason(day: string, cardId: string, reason: CardDownReason): void {
  try {
    if (typeof window === "undefined" || !window.localStorage) return;
    window.localStorage.setItem(`guess_vote_reason:${day}:${cardId}`, reason);
  } catch {
    // Ignore private-browsing storage errors cleanly.
  }
}

async function resolveOptionalRatingAuthHeaders(): Promise<Record<string, string>> {
  const headers: Record<string, string> = { "Content-Type": "application/json" };
  if (typeof window === "undefined") return headers;
  try {
    const { hasStoredAccountSession } = await import("@/lib/adminAccountSession");
    const { BACKEND_AUTH_KEY, getIdTokenAfterAuthReady } = await import("@/lib/firebase");
    const { SIGNED_IN_MARKER } = await import("@/hooks/useAuth");
    if (!hasStoredAccountSession(SIGNED_IN_MARKER, BACKEND_AUTH_KEY)) return headers;
    const token = await getIdTokenAfterAuthReady();
    if (token) headers.Authorization = `Bearer ${token}`;
  } catch {
    // Signed-out or test environments omit Authorization and record an anonymous guest vote.
  }
  return headers;
}

export async function submitCardRating(payload: {
  day: string;
  cardId: string;
  target: CardRatingTarget;
  vote: CardRatingVote;
  reason?: CardDownReason;
}): Promise<void> {
  const headers = await resolveOptionalRatingAuthHeaders();
  const body: Record<string, string> = {
    day: payload.day,
    card_id: payload.cardId,
    target: payload.target,
    vote: payload.vote,
  };
  if (payload.reason && payload.target === "card" && payload.vote === "down") {
    body.reason = payload.reason;
  }
  const res = await fetch(`${API_URL}/api/guess/rate`, {
    method: "POST",
    headers,
    body: JSON.stringify(body),
  });
  if (!res.ok) {
    const info = await readErrorInfo(res, "Could not save rating right now.");
    throw new GuessApiError(res.status, info.detail, info.reason);
  }
}

/** Decide whether a finished local player opening a group link lands on Results and needs one-tap Add. */
export function evaluateGroupVisitOnResults(
  isLegacyPack: boolean,
  saved: { phase: string; groupCode?: string | null; joinedGroups?: string[]; groupEntries?: Record<string, unknown> } | null,
  initialGroupCode: string | null,
): { restoreResults: boolean; needsAddTap: boolean } {
  if (isLegacyPack || !saved || saved.phase !== "results") {
    return { restoreResults: false, needsAddTap: false };
  }
  if (!initialGroupCode) {
    return { restoreResults: true, needsAddTap: false };
  }
  const joined = new Set([
    ...(saved.joinedGroups ?? []),
    ...(saved.groupCode ? [saved.groupCode] : []),
    ...Object.keys(saved.groupEntries ?? {}),
  ]);
  return { restoreResults: true, needsAddTap: !joined.has(initialGroupCode) };
}

export interface GuessTopicStats {
  hits: number;
  cards: number;
  earned_points: number;
  max_points: number;
  accuracy: number;
  all_accuracy?: number | null;
  all_cards?: number | null;
  slider_bias?: number | null;
  slider_cards?: number;
}

export interface GuessPureLuckLead {
  topic: string;
  beat_days: number;
  total_days: number;
}

export interface GuessSliderBiasSummary {
  topic: string;
  mean_points: number;
  rounded_points: number;
  direction: "high" | "low";
  cards: number;
}

export interface GuessFriendRecord {
  nickname: string;
  wins: number;
  games: number;
}

/** Days this player scored higher than every AI bot that played, of the days any did (#15273). */
export interface GuessBotsRecord {
  beat_days: number;
  total_days: number;
}

export interface GuessUserStatsResponse {
  available: boolean;
  error: string | null;
  days_played: number;
  current_streak: number;
  best_streak: number;
  best_score: number | null;
  average_score: number | null;
  accuracy_by_topic: Record<string, GuessTopicStats>;
  recent_plays: {
    day: string;
    score: number;
    correct_count: number;
  }[];
  pure_luck_lead?: GuessPureLuckLead | null;
  slider_bias?: GuessSliderBiasSummary | null;
  friend_record?: GuessFriendRecord | null;
  bots_record?: GuessBotsRecord | null;
}

export async function fetchMyGuessStats(token: string): Promise<GuessUserStatsResponse> {
  const res = await fetch(`${API_URL}/api/guess/me/stats`, {
    cache: "no-store",
    headers: {
      Authorization: `Bearer ${token}`,
    },
  });
  if (!res.ok) {
    const info = await readErrorInfo(res, "Could not read your /guess stats right now.");
    throw new GuessApiError(res.status, info.detail, info.reason);
  }
  return (await res.json()) as GuessUserStatsResponse;
}

export interface BoardNameReportPayload {
  day: string;
  board: "public" | "group";
  entryId: number;
  groupCode?: string | null;
}

/**
 * Report a board entry name through `POST /api/guess/entries/{entry_id}/report` (#15642 Call 366, 807: A).
 * Immediately hides the entry server-side for everyone and creates an owner BugReport; sends only `day`
 * and (on a group board) optional `group_code`, never including reporter answers.
 */
export async function reportGuessBoardName(payload: BoardNameReportPayload): Promise<void> {
  const cleanGroup =
    payload.board === "group" && payload.groupCode && isValidGroupCode(payload.groupCode)
      ? payload.groupCode
      : null;
  const body: { day: string; group_code?: string } = { day: payload.day };
  if (cleanGroup) {
    body.group_code = cleanGroup;
  }
  const res = await fetch(
    `${API_URL}/api/guess/entries/${encodeURIComponent(String(payload.entryId))}/report`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    },
  );
  if (!res.ok) {
    const info = await readErrorInfo(res, "Could not send that report right now. Try again.");
    if (res.status === 429) {
      throw new GuessApiError(
        429,
        "Too many reports right now. Please try again later.",
        info.reason ?? "rate_limited",
      );
    }
    throw new GuessApiError(res.status, info.detail, info.reason);
  }
}
