// Where finished and unfinished games wait on this phone, keyed per set
// (`bainluck_guess_v1:<set id>`) so multiple editions (`c1`, `d1`, daily PT
// packs) never overwrite each other. Browser storage only: it never leaves the
// device on its own, and the game works without it by simply not remembering.

import { isValidGroupCode } from "./api";
import { isValidGuess, MAX_CARD_SECONDS } from "./engine";
import type { GamePack, PlayerEntry } from "./types";

export type Phase = "home" | "play" | "reveal" | "round" | "results";

export interface SavedGroupBoardEntry {
  entryId: number | null;
  entryKey: string | null;
  nickname: string | null;
  answers?: number[];
  playerEntryIds?: Record<string, number>;
  ownerUid?: string | null;
}

const UNSAFE_GROUP_RECORD_KEYS = new Set(["__proto__", "constructor", "prototype"]);

export function withSavedGroupBoardEntry(
  entries: Record<string, SavedGroupBoardEntry>,
  groupCode: string,
  entry: SavedGroupBoardEntry,
): Record<string, SavedGroupBoardEntry> {
  if (!groupCode || UNSAFE_GROUP_RECORD_KEYS.has(groupCode)) return entries;
  const next = new Map<string, SavedGroupBoardEntry>();
  for (const [k, v] of Object.entries(entries)) {
    if (!UNSAFE_GROUP_RECORD_KEYS.has(k)) next.set(k, v);
  }
  next.set(groupCode, entry);
  return Object.fromEntries(next);
}

export interface RefusedBoardName {
  groupCode: string;
  name: string;
  error?: string;
  ownerUid?: string | null;
}

export interface SavedGame {
  packId: string;
  packVersion?: string | null;
  packChanged?: boolean;
  /** Started from an ad, so it has no bet check (#15273). Named for when the check stood before card 2. */
  betCheckBeforeCardTwo?: boolean;
  /** Started from one question a friend sent (#15273), so card 2 still owes the no-betting note. */
  fromFriendQuestion?: boolean;
  /** Card 1 was answered by tapping a side of an ad (#15273), so card 2 is the first answer given here. */
  cardOnePickedInAd?: boolean;
  groupCode?: string | null;
  joinedGroups?: string[];
  groupEntries?: Record<string, SavedGroupBoardEntry>;
  groupEntriesByOwner?: Record<string, Record<string, SavedGroupBoardEntry>>;
  resultOwnerUid?: string | null;
  refusedBoardName?: RefusedBoardName | null;
  boardNickname?: string | null;
  boardEntryId?: number | null;
  boardEntryKey?: string | null;
  linkSenderName?: string | null;
  /** Server group-board entry ID from `?e=` so late-loading boards never confuse another player with the same nickname. */
  linkSenderEntryId?: number | null;
  phase: Phase;
  index: number;
  turn: number;
  here: PlayerEntry[];
  link: PlayerEntry[];
}

// One storage slot per set (`<name>:<set id>`), matching master (445: A).
// `SLOT` alone was used by earlier single-slot or `byPack`-mapped builds; it
// is still read as a fallback and cleared alongside its set.
const SLOT = "bainluck_guess_v1";
const SLOT_PREFIX = `${SLOT}:`;
const PLAYER_NAME_SLOT = "bainluck_guess_player_name_v1";
const SEND_NAME_ASKED_SLOT = "bainluck_guess_send_name_asked_v1";
const DEVICE_DEFAULT_PLAYER_SLOT = "bainluck_guess_device_player_v1";
const BET_CHECK_SLOT = "bainluck_guess_bet_check_v1";
const FINISHED_ANY_SLOT = "bainluck_guess_finished_any_v1";
const PENDING_GROUP_PREFIX = "bainluck_guess_group_v1:";
const LEFT_FAILED_GROUP_PREFIX = "bainluck_guess_left_group_v1:";
const REPORTED_ENTRIES_PREFIX = "bainluck_guess_reported_v1:";
const OWN_ENTRIES_PREFIX = "bainluck_guess_own_entries_v1:";
const SAVED_SUBMISSIONS_PREFIX = "bainluck_guess_saved_sub_v1:";
const BLOCKED_BOARD_NAMES_SLOT = "bainluck_guess_blocked_names_v1";
const LAST_AUTH_STATE_SLOT = "bainluck_guess_last_auth_v1";
const PREVIOUSLY_SIGNED_IN_MARKER = "bainluck_previouslySignedIn";
const BACKEND_SESSION_MARKER = "bainluck_backendAuth";
const slotFor = (packId: string) => `${SLOT}:${packId}`;
const pendingGroupSlotFor = (day: string) => `${PENDING_GROUP_PREFIX}${day.trim()}`;
const leftFailedGroupSlotFor = (day: string) => `${LEFT_FAILED_GROUP_PREFIX}${day.trim()}`;
const reportedEntriesSlotFor = (day: string) => `${REPORTED_ENTRIES_PREFIX}${day.trim()}`;
const ownEntriesSlotFor = (day: string) => `${OWN_ENTRIES_PREFIX}${day.trim()}`;

export const GUESS_STORAGE_CHANGED_EVENT = "bainluck:guess:storage-changed";

export function pacificTodayPackId(now: Date = new Date()): string {
  try {
    const parts = new Intl.DateTimeFormat("en-CA", {
      timeZone: "America/Los_Angeles",
      year: "numeric",
      month: "2-digit",
      day: "2-digit",
    }).formatToParts(now);
    const y = parts.find((p) => p.type === "year")?.value ?? "";
    const m = parts.find((p) => p.type === "month")?.value ?? "";
    const d = parts.find((p) => p.type === "day")?.value ?? "";
    if (/^\d{4}$/.test(y) && /^\d{2}$/.test(m) && /^\d{2}$/.test(d)) {
      return `${y}-${m}-${d}`;
    }
  } catch {
    // Fallback to UTC ISO day in stripped environments.
  }
  return now.toISOString().slice(0, 10);
}

export function hasPlayedTodayGame(now: Date = new Date()): boolean {
  if (typeof window === "undefined") return false;
  try {
    const todayPackId = pacificTodayPackId(now);
    const perSetText = readSavedSlot(todayPackId);
    const raw = perSetText
      ? (JSON.parse(perSetText) as Record<string, unknown>)
      : readLegacyRaw(todayPackId);
    return Boolean(raw && raw.packId === todayPackId && raw.phase === "results");
  } catch {
    return false;
  }
}

export function hasSavedTodayGame(now: Date = new Date()): boolean {
  if (typeof window === "undefined") return false;
  try {
    const todayPackId = pacificTodayPackId(now);
    const perSetText = readSavedSlot(todayPackId);
    const raw = perSetText
      ? (JSON.parse(perSetText) as Record<string, unknown>)
      : readLegacyRaw(todayPackId);
    return Boolean(
      raw &&
        raw.packId === todayPackId &&
        typeof raw.phase === "string" &&
        raw.phase !== "home",
    );
  } catch {
    return false;
  }
}

function rawHasFinishedPhase(rawText: string | null): boolean {
  if (!rawText) return false;
  try {
    const parsed = JSON.parse(rawText) as Record<string, unknown>;
    if (!parsed || typeof parsed !== "object") return false;
    if (parsed.phase === "results") return true;
    if (parsed.byPack && typeof parsed.byPack === "object" && !Array.isArray(parsed.byPack)) {
      return Object.values(parsed.byPack as Record<string, unknown>).some(
        (entry) => Boolean(entry && typeof entry === "object" && (entry as Record<string, unknown>).phase === "results"),
      );
    }
    return false;
  } catch {
    return false;
  }
}

export function hasEverFinishedAnyDaily(): boolean {
  if (typeof window === "undefined") return false;
  try {
    if (window.localStorage.getItem(FINISHED_ANY_SLOT) === "1") return true;
    if (hasPlayedTodayGame()) return true;
    if (rawHasFinishedPhase(window.localStorage.getItem(SLOT))) return true;
    for (let i = 0; i < window.localStorage.length; i += 1) {
      const key = window.localStorage.key(i);
      if (key && key.startsWith(SLOT_PREFIX)) {
        if (rawHasFinishedPhase(window.localStorage.getItem(key))) return true;
      }
    }
    return false;
  } catch {
    return false;
  }
}

function notifyGuessStorageChanged(): void {
  if (typeof window === "undefined") return;
  try {
    window.dispatchEvent(new CustomEvent(GUESS_STORAGE_CHANGED_EVENT));
  } catch {
    // Ignore event dispatch failures in restricted environments.
  }
}

export function loadLastPlayerName(): string {
  try {
    const raw = window.localStorage.getItem(PLAYER_NAME_SLOT);
    if (typeof raw !== "string") return "";
    const trimmed = raw.trim().slice(0, 12);
    return trimmed && trimmed.toLowerCase() !== "you" ? trimmed : "";
  } catch {
    return "";
  }
}

export function hasAnsweredBetCheck(): boolean {
  try {
    const raw = window.localStorage.getItem(BET_CHECK_SLOT);
    return raw === "yes" || raw === "no";
  } catch {
    return false;
  }
}

export function saveBetCheckAnswer(answer: "yes" | "no"): void {
  try {
    window.localStorage.setItem(BET_CHECK_SLOT, answer);
  } catch {
    // Storage is a convenience. A phone that refuses it still plays.
  }
}

export function saveLastPlayerName(name: string): void {
  try {
    const trimmed = name.trim().slice(0, 12);
    if (!trimmed || trimmed.toLowerCase() === "you") return;
    window.localStorage.setItem(PLAYER_NAME_SLOT, trimmed);
  } catch {
    // Storage is a convenience. A phone that refuses it still plays.
  }
}

export function clearLastPlayerNameIfMatches(name: string): void {
  const target = name.trim().toLowerCase();
  if (!target) return;
  try {
    const current = window.localStorage.getItem(PLAYER_NAME_SLOT);
    if (current && current.trim().toLowerCase() === target) {
      window.localStorage.removeItem(PLAYER_NAME_SLOT);
    }
  } catch {
    // Storage is a convenience.
  }
}

export function hasAnsweredSendNameAsk(): boolean {
  try {
    return window.localStorage.getItem(SEND_NAME_ASKED_SLOT) === "1";
  } catch {
    return false;
  }
}

export function markSendNameAskAnswered(): void {
  try {
    window.localStorage.setItem(SEND_NAME_ASKED_SLOT, "1");
  } catch {
    // Storage is a convenience. A phone that refuses it still plays.
  }
}

const DEFAULT_BOARD_NAME_RE = /^Player (\d{4})$/;

function randomFourDigits(): number {
  if (typeof globalThis.crypto !== "undefined" && typeof globalThis.crypto.getRandomValues === "function") {
    const buf = new Uint32Array(1);
    globalThis.crypto.getRandomValues(buf);
    return 1000 + (buf[0] % 9000);
  }
  return 1000 + Math.floor(Math.random() * 9000);
}

/** Return this device's stable "Player NNNN" default board name (#15024, Call 184). */
export function loadOrCreateDeviceDefaultPlayerName(): string {
  try {
    if (typeof window !== "undefined" && window.localStorage) {
      const existing = window.localStorage.getItem(DEVICE_DEFAULT_PLAYER_SLOT);
      if (typeof existing === "string" && DEFAULT_BOARD_NAME_RE.test(existing.trim())) {
        return existing.trim();
      }
      const created = `Player ${randomFourDigits()}`;
      window.localStorage.setItem(DEVICE_DEFAULT_PLAYER_SLOT, created);
      return created;
    }
  } catch {
    // Restricted browser storage still plays with an in-memory default name.
  }
  return `Player ${randomFourDigits()}`;
}

/** Pick `preferred` ("Player NNNN") unless already present on the board, then step cleanly. */
export function pickAvailableDefaultBoardName(preferred: string, takenNames: Iterable<string>): string {
  const taken = new Set<string>();
  for (const raw of takenNames) {
    const key = raw.trim().toLowerCase();
    if (key) taken.add(key);
  }
  const cleanPreferred = preferred.trim();
  const match = DEFAULT_BOARD_NAME_RE.exec(cleanPreferred);
  if (match && !taken.has(cleanPreferred.toLowerCase())) {
    return cleanPreferred;
  }
  const seedNum = match ? Number(match[1]) : 4821;
  const startOffset = Number.isInteger(seedNum) && seedNum >= 1000 && seedNum <= 9999 ? seedNum - 1000 : 0;
  for (let i = 1; i <= 9000; i += 1) {
    const candidateNum = 1000 + ((startOffset + i) % 9000);
    const candidate = `Player ${candidateNum}`;
    if (!taken.has(candidate.toLowerCase())) {
      return candidate;
    }
  }
  return cleanPreferred || `Player ${randomFourDigits()}`;
}

export function savePendingGroup(day: string, groupCode: string): void {
  const cleanDay = day.trim();
  if (!cleanDay || !isValidGroupCode(groupCode)) return;
  try {
    window.localStorage.setItem(pendingGroupSlotFor(cleanDay), groupCode.trim());
    notifyGuessStorageChanged();
  } catch {
    // Storage is a convenience. A browser that refuses it still plays.
  }
}

export function loadPendingGroup(day: string): string | null {
  const cleanDay = day.trim();
  if (!cleanDay) return null;
  try {
    const raw = window.localStorage.getItem(pendingGroupSlotFor(cleanDay));
    return isValidGroupCode(raw) ? raw : null;
  } catch {
    return null;
  }
}

export function clearPendingGroup(day: string): void {
  const cleanDay = day.trim();
  if (!cleanDay) return;
  try {
    window.localStorage.removeItem(pendingGroupSlotFor(cleanDay));
    notifyGuessStorageChanged();
  } catch {
    // Ignore storage removal errors.
  }
}

export interface LeftFailedGroupRecord {
  code: string;
  suppressAutoSubmit: boolean;
}

export function saveLeftFailedGroup(day: string, code: string, suppressAutoSubmit: boolean): void {
  const cleanDay = day.trim();
  const cleanCode = code.trim();
  if (!cleanDay || !cleanCode) return;
  try {
    const payload: LeftFailedGroupRecord = { code: cleanCode, suppressAutoSubmit };
    window.localStorage.setItem(leftFailedGroupSlotFor(cleanDay), JSON.stringify(payload));
  } catch {
    // Storage is a convenience. A browser that refuses it still plays.
  }
}

export function loadLeftFailedGroup(day: string): LeftFailedGroupRecord | null {
  const cleanDay = day.trim();
  if (!cleanDay) return null;
  try {
    const raw = window.localStorage.getItem(leftFailedGroupSlotFor(cleanDay));
    if (!raw) return null;
    const parsed = JSON.parse(raw) as Partial<LeftFailedGroupRecord>;
    if (typeof parsed?.code !== "string" || !parsed.code.trim()) return null;
    return { code: parsed.code.trim(), suppressAutoSubmit: Boolean(parsed.suppressAutoSubmit) };
  } catch {
    return null;
  }
}

export function clearLeftFailedGroup(day: string): void {
  const cleanDay = day.trim();
  if (!cleanDay) return;
  try {
    window.localStorage.removeItem(leftFailedGroupSlotFor(cleanDay));
  } catch {
    // Ignore storage removal errors.
  }
}

export function loadTodayPendingPlayHref(now: Date = new Date()): string {
  if (typeof window === "undefined") return "/guess/start";
  const todayDay = pacificTodayPackId(now);
  const group = loadPendingGroup(todayDay);
  if (group) return `/guess?group=${encodeURIComponent(group)}`;
  return hasPlayedTodayGame(now) ? "/guess" : "/guess/start";
}

/** Finished daily `/guess` games and boards are kept with no 30-day deletion (470: A). */
export function pruneExpiredSavedGames(): void {
  // No-op: finished daily sets stay available on this phone without expiration.
}

function cleanEntry(pack: GamePack, raw: unknown, from: PlayerEntry["from"]): PlayerEntry | null {
  if (!raw || typeof raw !== "object") return null;
  const r = raw as Record<string, unknown>;
  if (typeof r.name !== "string" || !r.name) return null;
  const guesses = Array.isArray(r.guesses) ? r.guesses : [];
  const ratings = Array.isArray(r.ratings) ? r.ratings : [];
  const good = Array.isArray(r.good) ? r.good : [];
  const times = Array.isArray(r.times) ? r.times : [];
  const fun = typeof r.fun === "number" && Number.isInteger(r.fun) && r.fun >= 1 && r.fun <= pack.steps.length ? r.fun : 0;
  const entryId =
    typeof r.entryId === "number" && Number.isInteger(r.entryId) && r.entryId > 0 ? r.entryId : undefined;
  const answers = pack.cards.map((card, i) => {
    const g = typeof guesses[i] === "number" ? (guesses[i] as number) : null;
    return isValidGuess(card, g) ? g : null;
  });
  // A day's cards can be replaced. Until one is answered, the set being played is the one on screen.
  const asOf = answers.every((g) => g === null) ? pack.asOf : r.asOf;
  return {
    name: r.name.slice(0, 16),
    guesses: answers,
    ratings: pack.cards.map((_, i) => (typeof ratings[i] === "number" ? Math.max(0, Math.min(5, ratings[i] as number)) : 0)),
    good: pack.cards.map((_, i) => good[i] === true),
    times: pack.steps.map((_, s) => {
      const t = times[s];
      return typeof t === "number" && Number.isFinite(t) && t > 0 ? Math.min(pack.perRound * MAX_CARD_SECONDS, t) : 0;
    }),
    fun,
    from,
    ...(entryId !== undefined ? { entryId } : {}),
    ...(typeof asOf === "string" && asOf ? { asOf } : {}),
  };
}

function readSavedSlot(packId: string): string | null {
  const key = slotFor(packId);
  let durable: string | null = null;
  try {
    durable = window.localStorage.getItem(key);
  } catch {
    /* Read the tab backup below. */
  }
  try {
    const backup = window.sessionStorage.getItem(key);
    if (backup) {
      const { previous, game } = JSON.parse(backup) as { previous?: unknown; game?: unknown };
      if (previous === durable && typeof game === "string") return game;
    }
  } catch {
    /* A blocked tab store still leaves the durable save available. */
  }
  return durable;
}

function readLegacyRaw(packId: string): Record<string, unknown> | null {
  const text = window.localStorage.getItem(SLOT);
  if (!text) return null;
  const parsed = JSON.parse(text) as Record<string, unknown>;
  if (parsed && typeof parsed.byPack === "object" && parsed.byPack !== null && !Array.isArray(parsed.byPack)) {
    const entry = (parsed.byPack as Record<string, unknown>)[packId];
    return entry && typeof entry === "object" ? (entry as Record<string, unknown>) : null;
  }
  if (parsed && typeof parsed === "object" && parsed.packId === packId) {
    return parsed;
  }
  return null;
}

/** Whether one person alone answered at least the first `count` cards of a day on this browser. */
export function savedAloneWithFirst(packId: string, count: number): boolean {
  if (typeof window === "undefined") return false;
  try {
    const text = readSavedSlot(packId);
    const raw = text ? (JSON.parse(text) as Record<string, unknown>) : readLegacyRaw(packId);
    if (!raw || raw.packId !== packId || !Array.isArray(raw.here) || raw.here.length !== 1) return false;
    const guesses = (raw.here[0] as { guesses?: unknown } | null)?.guesses;
    return (
      Array.isArray(guesses) &&
      guesses.length >= count &&
      guesses.slice(0, count).every((guess) => typeof guess === "number")
    );
  } catch {
    return false;
  }
}

/**
 * The places, from 1, of the cards answered on a day in this browser, and the set they were in (null
 * in a game saved before sets were noted). Null when there are none, or when that day's cards are
 * known to have changed after the answers, because a place would then name another card.
 */
export function savedAnswers(packId: string): { cardNumbers: number[]; asOf: string | null } | null {
  if (typeof window === "undefined") return null;
  try {
    const raw = JSON.parse(readSavedSlot(packId) ?? "null") as Record<string, unknown> | null;
    if (!raw || raw.packId !== packId || raw.packChanged === true || !Array.isArray(raw.here)) return null;
    const { guesses, asOf } = (raw.here[0] ?? {}) as { guesses?: unknown; asOf?: unknown };
    if (!Array.isArray(guesses)) return null;
    const cardNumbers = guesses.flatMap((guess, i) => (typeof guess === "number" ? [i + 1] : []));
    return cardNumbers.length > 0 ? { cardNumbers, asOf: typeof asOf === "string" && asOf ? asOf : null } : null;
  } catch {
    return null;
  }
}

export function loadGame(pack: GamePack): SavedGame | null {
  try {
    pruneExpiredSavedGames();
    const perSetText = readSavedSlot(pack.id);
    const raw = perSetText
      ? (JSON.parse(perSetText) as Record<string, unknown>)
      : readLegacyRaw(pack.id);
    if (!raw || typeof raw !== "object" || raw.packId !== pack.id) return null;
    const here = (Array.isArray(raw.here) ? raw.here : [])
      .map((e) => cleanEntry(pack, e, "here"))
      .filter((e): e is PlayerEntry => e !== null);
    if (here.length === 0) return null;
    const link = (Array.isArray(raw.link) ? raw.link : [])
      .map((e) => cleanEntry(pack, e, "link"))
      .filter((e): e is PlayerEntry => e !== null);
    const phases: Phase[] = ["home", "play", "reveal", "round", "results"];
    const phase = phases.includes(raw.phase as Phase) ? (raw.phase as Phase) : "home";
    const index = typeof raw.index === "number" ? Math.max(0, Math.min(pack.cards.length - 1, Math.trunc(raw.index))) : 0;
    const turn = typeof raw.turn === "number" ? Math.max(0, Math.min(here.length - 1, Math.trunc(raw.turn))) : 0;
    const groupCode = typeof raw.groupCode === "string" && raw.groupCode ? raw.groupCode : null;
    const joinedGroups = Array.isArray(raw.joinedGroups)
      ? raw.joinedGroups.filter((g): g is string => typeof g === "string" && g.length > 0)
      : phase === "results" && groupCode
        ? [groupCode]
        : [];
    const boardNickname =
      typeof raw.boardNickname === "string" && raw.boardNickname.trim()
        ? raw.boardNickname.trim().slice(0, 12)
        : null;
    const boardEntryId =
      typeof raw.boardEntryId === "number" && Number.isInteger(raw.boardEntryId) && raw.boardEntryId > 0
        ? raw.boardEntryId
        : null;
    const boardEntryKey =
      typeof raw.boardEntryKey === "string" && raw.boardEntryKey.trim()
        ? raw.boardEntryKey.trim()
        : null;
    const parseSavedGroupEntry = (entry: Record<string, unknown>): SavedGroupBoardEntry => {
      const entryId =
        typeof entry.entryId === "number" && Number.isInteger(entry.entryId) && entry.entryId > 0
          ? entry.entryId
          : null;
      const entryKey =
        typeof entry.entryKey === "string" && entry.entryKey.trim()
          ? entry.entryKey.trim()
          : null;
      const nickname =
        typeof entry.nickname === "string" && entry.nickname.trim()
          ? entry.nickname.trim().slice(0, 12)
          : null;
      const answers = Array.isArray(entry.answers)
        ? entry.answers.filter((v): v is number => typeof v === "number" && Number.isFinite(v))
        : undefined;
      let playerEntryIds: Record<string, number> | undefined;
      if (entry.playerEntryIds && typeof entry.playerEntryIds === "object" && !Array.isArray(entry.playerEntryIds)) {
        const map = new Map<string, number>();
        for (const [pk, pv] of Object.entries(entry.playerEntryIds as Record<string, unknown>)) {
          if (!pk || UNSAFE_GROUP_RECORD_KEYS.has(pk)) continue;
          if (typeof pv === "number" && Number.isInteger(pv) && pv > 0) {
            map.set(pk, pv);
          }
        }
        if (map.size > 0) playerEntryIds = Object.fromEntries(map);
      }
      const ownerUid =
        typeof entry.ownerUid === "string" && entry.ownerUid.trim()
          ? entry.ownerUid.trim()
          : undefined;
      return {
        entryId,
        entryKey,
        nickname,
        ...(answers && answers.length > 0 ? { answers } : {}),
        ...(playerEntryIds ? { playerEntryIds } : {}),
        ...(ownerUid ? { ownerUid } : {}),
      };
    };
    const rawGroupEntries =
      raw.groupEntries && typeof raw.groupEntries === "object"
        ? (raw.groupEntries as Record<string, Record<string, unknown>>)
        : null;
    const groupEntryMap = new Map<string, SavedGroupBoardEntry>();
    if (rawGroupEntries) {
      for (const [gCode, entry] of Object.entries(rawGroupEntries)) {
        if (!gCode || UNSAFE_GROUP_RECORD_KEYS.has(gCode) || !entry || typeof entry !== "object") continue;
        groupEntryMap.set(gCode, parseSavedGroupEntry(entry));
      }
    }
    const rawByOwner =
      raw.groupEntriesByOwner && typeof raw.groupEntriesByOwner === "object" && !Array.isArray(raw.groupEntriesByOwner)
        ? (raw.groupEntriesByOwner as Record<string, unknown>)
        : null;
    const byOwnerEntries: Array<[string, Record<string, SavedGroupBoardEntry>]> = [];
    if (rawByOwner) {
      for (const [ownerKey, bucket] of Object.entries(rawByOwner)) {
        if (!ownerKey || UNSAFE_GROUP_RECORD_KEYS.has(ownerKey) || !bucket || typeof bucket !== "object" || Array.isArray(bucket)) continue;
        const inner = new Map<string, SavedGroupBoardEntry>();
        for (const [gCode, entry] of Object.entries(bucket as Record<string, unknown>)) {
          if (!gCode || UNSAFE_GROUP_RECORD_KEYS.has(gCode) || !entry || typeof entry !== "object" || Array.isArray(entry)) continue;
          inner.set(gCode, parseSavedGroupEntry(entry as Record<string, unknown>));
        }
        if (inner.size > 0) byOwnerEntries.push([ownerKey, Object.fromEntries(inner)]);
      }
    }
    const groupEntriesByOwner = byOwnerEntries.length > 0 ? Object.fromEntries(byOwnerEntries) : undefined;
    const resultOwnerUid =
      typeof raw.resultOwnerUid === "string" && raw.resultOwnerUid.trim()
        ? raw.resultOwnerUid.trim()
        : null;
    if (
      groupCode &&
      !UNSAFE_GROUP_RECORD_KEYS.has(groupCode) &&
      !groupEntryMap.has(groupCode) &&
      (boardEntryId || boardNickname || boardEntryKey)
    ) {
      groupEntryMap.set(groupCode, {
        entryId: boardEntryId,
        entryKey: boardEntryKey,
        nickname: boardNickname,
      });
    }
    const groupEntries = Object.fromEntries(groupEntryMap);
    const linkSenderName =
      typeof raw.linkSenderName === "string" && raw.linkSenderName.trim()
        ? raw.linkSenderName.trim().slice(0, 12)
        : null;
    const linkSenderEntryId =
      typeof raw.linkSenderEntryId === "number" &&
      Number.isInteger(raw.linkSenderEntryId) &&
      raw.linkSenderEntryId > 0
        ? raw.linkSenderEntryId
        : null;
    const rawRefused =
      raw.refusedBoardName && typeof raw.refusedBoardName === "object"
        ? (raw.refusedBoardName as Record<string, unknown>)
        : null;
    const refusedOwnerUid =
      typeof rawRefused?.ownerUid === "string" && rawRefused.ownerUid.trim()
        ? rawRefused.ownerUid.trim()
        : rawRefused?.ownerUid === null
          ? null
          : undefined;
    const refusedBoardName: RefusedBoardName | null =
      rawRefused &&
      typeof rawRefused.groupCode === "string" &&
      rawRefused.groupCode.trim() &&
      typeof rawRefused.name === "string" &&
      rawRefused.name.trim()
        ? {
            groupCode: rawRefused.groupCode.trim(),
            name: rawRefused.name.trim().slice(0, 12),
            ...(typeof rawRefused.error === "string" && rawRefused.error.trim()
              ? { error: rawRefused.error.trim() }
              : {}),
            ...(refusedOwnerUid !== undefined ? { ownerUid: refusedOwnerUid } : {}),
          }
        : null;
    const packVersion =
      typeof raw.packVersion === "string" && raw.packVersion.trim()
        ? raw.packVersion.trim()
        : null;
    const packChanged = raw.packChanged === true;
    return {
      packId: pack.id,
      ...(packVersion ? { packVersion } : {}),
      ...(packChanged ? { packChanged: true } : {}),
      ...(raw.betCheckBeforeCardTwo === true ? { betCheckBeforeCardTwo: true } : {}),
      ...(raw.fromFriendQuestion === true ? { fromFriendQuestion: true } : {}),
      ...(raw.cardOnePickedInAd === true ? { cardOnePickedInAd: true } : {}),
      groupCode,
      joinedGroups,
      ...(Object.keys(groupEntries).length > 0 ? { groupEntries } : {}),
      ...(groupEntriesByOwner ? { groupEntriesByOwner } : {}),
      ...(resultOwnerUid ? { resultOwnerUid } : {}),
      ...(refusedBoardName ? { refusedBoardName } : {}),
      boardNickname,
      boardEntryId,
      boardEntryKey,
      linkSenderName,
      linkSenderEntryId,
      phase,
      index,
      turn,
      here,
      link,
    };
  } catch {
    return null;
  }
}

export function saveGame(game: SavedGame): boolean {
  const key = slotFor(game.packId);
  const serialized = JSON.stringify(game);
  try {
    pruneExpiredSavedGames();
    window.localStorage.setItem(key, serialized);
  } catch {
    let previous: string | null = null;
    try {
      previous = window.localStorage.getItem(key);
    } catch {
      /* May be unavailable. */
    }
    try {
      window.sessionStorage.setItem(key, JSON.stringify({ previous, game: serialized }));
    } catch {
      /* Both stores unavailable. */
    }
    return false;
  }
  try {
    window.sessionStorage.removeItem(key);
  } catch {
    /* Durable write succeeded. */
  }
  if (game.phase === "results") {
    try {
      window.localStorage.setItem(FINISHED_ANY_SLOT, "1");
    } catch {
      /* The game itself is saved. */
    }
  }
  notifyGuessStorageChanged();
  return true;
}

export function clearGame(packId?: string): void {
  if (packId) {
    try {
      window.sessionStorage.removeItem(slotFor(packId));
    } catch {
      /* No tab backup to clear. */
    }
  }
  try {
    if (!packId) {
      window.localStorage.removeItem(SLOT);
      notifyGuessStorageChanged();
      return;
    }
    window.localStorage.removeItem(slotFor(packId));
    const legacyText = window.localStorage.getItem(SLOT);
    if (!legacyText) {
      notifyGuessStorageChanged();
      return;
    }
    const parsed = JSON.parse(legacyText) as Record<string, unknown>;
    if (parsed && typeof parsed.byPack === "object" && parsed.byPack !== null && !Array.isArray(parsed.byPack)) {
      const map = { ...(parsed.byPack as Record<string, unknown>) };
      if (!(packId in map)) return;
      delete map[packId];
      if (Object.keys(map).length === 0) {
        window.localStorage.removeItem(SLOT);
      } else {
        window.localStorage.setItem(SLOT, JSON.stringify({ byPack: map }));
      }
      notifyGuessStorageChanged();
      return;
    }
    if (parsed && parsed.packId === packId) {
      window.localStorage.removeItem(SLOT);
    }
    notifyGuessStorageChanged();
  } catch {
    // Storage is blocked or the old slot is unreadable. Nothing to clear.
  }
}

function loadDayEntryIdList(slotKey: string): number[] {
  if (typeof window === "undefined") return [];
  try {
    const raw = window.localStorage.getItem(slotKey);
    if (!raw) return [];
    const parsed = JSON.parse(raw) as unknown;
    if (!Array.isArray(parsed)) return [];
    const ids = new Set<number>();
    for (const item of parsed) {
      if (typeof item === "number" && Number.isInteger(item) && item > 0) {
        ids.add(item);
      }
    }
    return Array.from(ids);
  } catch {
    return [];
  }
}

function saveDayEntryIdToList(slotKey: string, entryId: number): number[] {
  if (!Number.isInteger(entryId) || entryId <= 0) {
    return loadDayEntryIdList(slotKey);
  }
  const existing = loadDayEntryIdList(slotKey);
  const next = existing.includes(entryId) ? existing : [...existing, entryId];
  try {
    window.localStorage.setItem(slotKey, JSON.stringify(next));
  } catch {
    // Storage is a convenience. The current screen keeps working without it.
  }
  return next;
}

export function loadReportedBoardEntryIds(day: string): number[] {
  const cleanDay = day.trim();
  return cleanDay ? loadDayEntryIdList(reportedEntriesSlotFor(cleanDay)) : [];
}

export function saveReportedBoardEntryId(day: string, entryId: number): number[] {
  const cleanDay = day.trim();
  if (!cleanDay) return [];
  return saveDayEntryIdToList(reportedEntriesSlotFor(cleanDay), entryId);
}

export function loadOwnBoardEntryIds(day: string): number[] {
  const cleanDay = day.trim();
  return cleanDay ? loadDayEntryIdList(ownEntriesSlotFor(cleanDay)) : [];
}

export function normalizeBlockedBoardName(raw: string): string {
  return raw.trim().toLowerCase();
}

export function loadBlockedBoardNames(): string[] {
  if (typeof window === "undefined") return [];
  try {
    const raw = window.localStorage.getItem(BLOCKED_BOARD_NAMES_SLOT);
    if (!raw) return [];
    const parsed = JSON.parse(raw) as unknown;
    if (!Array.isArray(parsed)) return [];
    const seen = new Set<string>();
    const names: string[] = [];
    for (const item of parsed) {
      if (typeof item !== "string") continue;
      const trimmed = item.trim();
      const key = normalizeBlockedBoardName(trimmed);
      if (!key || key === "you" || key === "pure luck" || seen.has(key)) continue;
      seen.add(key);
      names.push(trimmed);
    }
    return names;
  } catch {
    return [];
  }
}

function writeBlockedBoardNames(names: string[]): void {
  if (typeof window === "undefined") return;
  try {
    if (names.length === 0) {
      window.localStorage.removeItem(BLOCKED_BOARD_NAMES_SLOT);
    } else {
      window.localStorage.setItem(BLOCKED_BOARD_NAMES_SLOT, JSON.stringify(names));
    }
  } catch {
    // Storage is a convenience. The current screen keeps working without it.
  }
}

export function addBlockedBoardName(raw: string): string[] {
  const trimmed = raw.trim();
  const key = normalizeBlockedBoardName(trimmed);
  const existing = loadBlockedBoardNames();
  if (!key || key === "you" || key === "pure luck") return existing;
  if (existing.some((n) => normalizeBlockedBoardName(n) === key)) return existing;
  const next = [...existing, trimmed];
  writeBlockedBoardNames(next);
  return next;
}

export function removeBlockedBoardName(raw: string): string[] {
  const key = normalizeBlockedBoardName(raw);
  const existing = loadBlockedBoardNames();
  if (!key) return existing;
  const next = existing.filter((n) => normalizeBlockedBoardName(n) !== key);
  writeBlockedBoardNames(next);
  return next;
}

export function clearBlockedBoardNames(): void {
  if (typeof window === "undefined") return;
  try {
    window.localStorage.removeItem(BLOCKED_BOARD_NAMES_SLOT);
  } catch {
    // Browser storage is best-effort.
  }
}

export function clearAllGuessDeviceData(): void {
  if (typeof window === "undefined") return;
  try {
    const storage = window.localStorage;
    const toRemove: string[] = [];
    for (let i = 0; i < storage.length; i++) {
      const k = storage.key(i);
      if (k && k.startsWith("bainluck_guess_")) {
        toRemove.push(k);
      }
    }
    for (const k of toRemove) {
      storage.removeItem(k);
    }
    storage.removeItem(SLOT);
  } catch {
    // Browser storage is best-effort.
  }
}

export function saveOwnBoardEntryId(day: string, entryId: number): number[] {
  const cleanDay = day.trim();
  if (!cleanDay) return [];
  return saveDayEntryIdToList(ownEntriesSlotFor(cleanDay), entryId);
}

export interface SavedDailySubmissionRecord {
  fingerprint: string;
  groupCode: string | null;
  entryId: number | null;
  nickname: string | null;
  packVersion?: string | null;
  ownerUid?: string | null;
}

function normalizeSubmissionOwnerUid(ownerUid?: string | null): string | null {
  return typeof ownerUid === "string" && ownerUid.trim() ? ownerUid.trim() : null;
}

export function buildDailySubmissionFingerprint(
  answers: readonly number[],
  stepTimes: readonly number[],
  packVersion?: string | null,
): string {
  const version = typeof packVersion === "string" && packVersion.trim() ? packVersion.trim() : null;
  const body = `${answers.join(",")}|${stepTimes.join(",")}`;
  return version ? `v:${version}|${body}` : body;
}

function readExplicitSubmissionOwner(rec: { ownerUid?: unknown }): { known: boolean; owner: string | null } {
  if (!Object.prototype.hasOwnProperty.call(rec, "ownerUid")) {
    return { known: false, owner: null };
  }
  if (rec.ownerUid === null) {
    return { known: true, owner: null };
  }
  if (typeof rec.ownerUid === "string") {
    return { known: true, owner: normalizeSubmissionOwnerUid(rec.ownerUid) };
  }
  return { known: false, owner: null };
}

export function loadSavedDailySubmission(
  day: string,
  fingerprint: string,
  ownerUid?: string | null,
): SavedDailySubmissionRecord | null {
  if (typeof window === "undefined") return null;
  const cleanDay = day.trim();
  if (!cleanDay || !fingerprint) return null;
  const requestedOwner = normalizeSubmissionOwnerUid(ownerUid);
  try {
    const raw = window.localStorage.getItem(`${SAVED_SUBMISSIONS_PREFIX}${cleanDay}`);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as unknown;
    const list = Array.isArray(parsed) ? parsed : [];
    for (const item of list) {
      if (item && typeof item === "object" && (item as { fingerprint?: unknown }).fingerprint === fingerprint) {
        const rec = item as {
          fingerprint: string;
          groupCode?: unknown;
          entryId?: unknown;
          nickname?: unknown;
          packVersion?: unknown;
          ownerUid?: unknown;
        };
        const recordOwner = readExplicitSubmissionOwner(rec);
        if (!recordOwner.known || recordOwner.owner !== requestedOwner) {
          continue;
        }
        const packVersion =
          typeof rec.packVersion === "string" && rec.packVersion.trim() ? rec.packVersion.trim() : null;
        return {
          fingerprint: rec.fingerprint,
          groupCode: typeof rec.groupCode === "string" && rec.groupCode.trim() ? rec.groupCode.trim() : null,
          entryId: typeof rec.entryId === "number" && rec.entryId > 0 ? rec.entryId : null,
          nickname: typeof rec.nickname === "string" && rec.nickname.trim() ? rec.nickname.trim() : null,
          ...(packVersion ? { packVersion } : {}),
          ownerUid: recordOwner.owner,
        };
      }
    }
    return null;
  } catch {
    return null;
  }
}

export function saveSavedDailySubmission(day: string, record: SavedDailySubmissionRecord): void {
  if (typeof window === "undefined") return;
  const cleanDay = day.trim();
  if (!cleanDay || !record.fingerprint) return;
  const key = `${SAVED_SUBMISSIONS_PREFIX}${cleanDay}`;
  const incomingOwner = normalizeSubmissionOwnerUid(record.ownerUid);
  try {
    const raw = window.localStorage.getItem(key);
    const parsed = raw ? (JSON.parse(raw) as unknown) : [];
    const existing = Array.isArray(parsed)
      ? parsed.filter(
          (item): item is SavedDailySubmissionRecord =>
            Boolean(item && typeof item === "object" && typeof (item as { fingerprint?: unknown }).fingerprint === "string"),
        )
      : [];
    const idx = existing.findIndex((r) => {
      if (r.fingerprint !== record.fingerprint) return false;
      const existingOwner = readExplicitSubmissionOwner(r);
      return existingOwner.known && existingOwner.owner === incomingOwner;
    });
    const incomingVersion =
      typeof record.packVersion === "string" && record.packVersion.trim() ? record.packVersion.trim() : null;
    const prevVersion =
      idx >= 0 && typeof existing[idx].packVersion === "string" && existing[idx].packVersion?.trim()
        ? existing[idx].packVersion!.trim()
        : null;
    const resolvedVersion = incomingVersion ?? prevVersion;
    const merged: SavedDailySubmissionRecord = {
      fingerprint: record.fingerprint,
      groupCode: record.groupCode ?? (idx >= 0 ? existing[idx].groupCode : null),
      entryId: record.entryId ?? (idx >= 0 ? existing[idx].entryId : null),
      nickname: record.nickname ?? (idx >= 0 ? existing[idx].nickname : null),
      ...(resolvedVersion ? { packVersion: resolvedVersion } : {}),
      ownerUid: incomingOwner,
    };
    const next = idx >= 0 ? existing.map((r, i) => (i === idx ? merged : r)) : [...existing, merged];
    window.localStorage.setItem(key, JSON.stringify(next));
  } catch {
    // Browser storage is best-effort; never block the results screen.
  }
}

export function loadGuessLastSignedIn(): boolean {
  if (typeof window === "undefined") return false;
  try {
    const raw = window.localStorage.getItem(LAST_AUTH_STATE_SLOT);
    if (raw === "in") return true;
    if (raw === "out") return false;
    return (
      window.localStorage.getItem(PREVIOUSLY_SIGNED_IN_MARKER) === "true" ||
      Boolean(window.localStorage.getItem(BACKEND_SESSION_MARKER))
    );
  } catch {
    return false;
  }
}

export function saveGuessLastSignedIn(signedIn: boolean): void {
  if (typeof window === "undefined") return;
  try {
    window.localStorage.setItem(LAST_AUTH_STATE_SLOT, signedIn ? "in" : "out");
  } catch {
    // Browser storage is best-effort.
  }
}
