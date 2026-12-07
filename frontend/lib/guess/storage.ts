// Where finished and unfinished games wait on this phone, keyed per set
// (`bainluck_guess_v1:<set id>`) so multiple editions (`c1`, `d1`, daily PT
// packs) never overwrite each other. Browser storage only: it never leaves the
// device on its own, and the game works without it by simply not remembering.

import { isValidGroupCode } from "./api";
import { isValidGuess, MAX_CARD_SECONDS } from "./engine";
import type { GamePack, PlayerEntry } from "./types";

export type Phase = "home" | "play" | "reveal" | "round" | "results";

export interface SavedGame {
  packId: string;
  groupCode?: string | null;
  joinedGroups?: string[];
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
const BET_CHECK_SLOT = "bainluck_guess_bet_check_v1";
const PENDING_GROUP_PREFIX = "bainluck_guess_group_v1:";
const REPORTED_ENTRIES_PREFIX = "bainluck_guess_reported_v1:";
const slotFor = (packId: string) => `${SLOT}:${packId}`;
const pendingGroupSlotFor = (day: string) => `${PENDING_GROUP_PREFIX}${day.trim()}`;
const reportedEntriesSlotFor = (day: string) => `${REPORTED_ENTRIES_PREFIX}${day.trim()}`;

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
  if (typeof window === "undefined" || !window.localStorage) return false;
  try {
    const todayPackId = pacificTodayPackId(now);
    const perSetText = window.localStorage.getItem(slotFor(todayPackId));
    const raw = perSetText
      ? (JSON.parse(perSetText) as Record<string, unknown>)
      : readLegacyRaw(todayPackId);
    return Boolean(raw && raw.packId === todayPackId && raw.phase === "results");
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

export function loadTodayPendingPlayHref(now: Date = new Date()): string {
  if (typeof window === "undefined" || !window.localStorage) return "/guess";
  const todayDay = pacificTodayPackId(now);
  const group = loadPendingGroup(todayDay);
  if (!group) return "/guess";
  return `/guess?group=${encodeURIComponent(group)}&day=${encodeURIComponent(todayDay)}`;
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
  return {
    name: r.name.slice(0, 16),
    guesses: pack.cards.map((card, i) => {
      const g = typeof guesses[i] === "number" ? (guesses[i] as number) : null;
      return isValidGuess(card, g) ? g : null;
    }),
    ratings: pack.cards.map((_, i) => (typeof ratings[i] === "number" ? Math.max(0, Math.min(5, ratings[i] as number)) : 0)),
    good: pack.cards.map((_, i) => good[i] === true),
    times: pack.steps.map((_, s) => {
      const t = times[s];
      return typeof t === "number" && Number.isFinite(t) && t > 0 ? Math.min(pack.perRound * MAX_CARD_SECONDS, t) : 0;
    }),
    fun,
    from,
  };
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

export function loadGame(pack: GamePack): SavedGame | null {
  try {
    pruneExpiredSavedGames();
    const perSetText = window.localStorage.getItem(slotFor(pack.id));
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
    return { packId: pack.id, groupCode, joinedGroups, phase, index, turn, here, link };
  } catch {
    return null;
  }
}

export function saveGame(game: SavedGame): void {
  try {
    pruneExpiredSavedGames();
    window.localStorage.setItem(slotFor(game.packId), JSON.stringify(game));
    notifyGuessStorageChanged();
  } catch {
    // Storage is a convenience. A phone that refuses it still plays.
  }
}

export function clearGame(packId?: string): void {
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

export function loadReportedBoardEntryIds(day: string): number[] {
  const cleanDay = day.trim();
  if (!cleanDay || typeof window === "undefined" || !window.localStorage) return [];
  try {
    const raw = window.localStorage.getItem(reportedEntriesSlotFor(cleanDay));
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

export function saveReportedBoardEntryId(day: string, entryId: number): number[] {
  const cleanDay = day.trim();
  if (!cleanDay || !Number.isInteger(entryId) || entryId <= 0) {
    return cleanDay ? loadReportedBoardEntryIds(cleanDay) : [];
  }
  const existing = loadReportedBoardEntryIds(cleanDay);
  const next = existing.includes(entryId) ? existing : [...existing, entryId];
  try {
    window.localStorage.setItem(reportedEntriesSlotFor(cleanDay), JSON.stringify(next));
  } catch {
    // Storage is a convenience. Reporting still works on this screen.
  }
  return next;
}
