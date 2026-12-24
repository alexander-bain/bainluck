// What the Rodeo keeps on the device (#14919): the plays behind the handicap,
// and the best run. And the ids of the cards Showdown has dealt here (#14964).
// Nothing leaves the browser in this stage.
//
// Every read and write is guarded. A private window, a blocked store or a full
// one must leave the game playable with nothing remembered.

import { cleanRodeoCardSub, hasRodeoCardWords, RODEO_KEPT_PLAYS, RODEO_TOPICS, type RodeoCard, type RodeoPlay } from "./rodeo";
import { hasEverFinishedAnyDaily } from "./storage";

const RODEO_SLOT = "bainluck:guess:rodeo:v1";

export interface RodeoCardInProgress {
  card: RodeoCard;
  phase: "guess" | "reveal";
  guess: number;
  run: number;
  readLabel: string;
  served: boolean;
}

export interface RodeoSaved {
  current?: RodeoCardInProgress;
  plays: RodeoPlay[];
  best: number;
  run?: number;
}

const EMPTY: RodeoSaved = { plays: [], best: 0 };

function isPlay(value: unknown): value is RodeoPlay {
  if (typeof value !== "object" || value === null) return false;
  const p = value as Record<string, unknown>;
  return (
    typeof p.cardId === "string" &&
    typeof p.answer === "number" &&
    typeof p.guess === "number" &&
    typeof p.topic === "string" &&
    (RODEO_TOPICS as string[]).includes(p.topic)
  );
}

function isCurrent(value: unknown): value is RodeoCardInProgress {
  if (!value || typeof value !== "object") return false;
  const frame = value as Partial<RodeoCardInProgress>;
  const c = frame.card;
  return Boolean(
    c &&
      typeof c.id === "string" &&
      typeof c.prompt === "string" &&
      hasRodeoCardWords(c) &&
      typeof c.sub === "string" &&
      RODEO_TOPICS.includes(c.topic) &&
      Number.isInteger(c.answer) &&
      c.answer >= 1 &&
      c.answer <= 99 &&
      (frame.phase === "guess" || frame.phase === "reveal") &&
      Number.isInteger(frame.guess) &&
      frame.guess! >= 1 &&
      frame.guess! <= 99 &&
      Number.isSafeInteger(frame.run) &&
      frame.run! >= 0 &&
      typeof frame.readLabel === "string" &&
      typeof frame.served === "boolean",
  );
}

export function loadRodeo(): RodeoSaved {
  if (typeof window === "undefined") return EMPTY;
  try {
    const raw = window.localStorage.getItem(RODEO_SLOT);
    if (!raw) return EMPTY;
    const parsed = JSON.parse(raw) as { plays?: unknown; best?: unknown; run?: unknown; current?: unknown };
    const plays = Array.isArray(parsed.plays) ? parsed.plays.filter(isPlay) : [];
    const best = typeof parsed.best === "number" && parsed.best >= 0 ? Math.floor(parsed.best) : 0;
    const run =
      typeof parsed.run === "number" && Number.isSafeInteger(parsed.run) && parsed.run >= 0 && parsed.run <= best
        ? parsed.run
        : undefined;
    const current = isCurrent(parsed.current)
      ? {
          ...parsed.current,
          card: {
            ...parsed.current.card,
            sub: cleanRodeoCardSub(parsed.current.card.sub),
          },
        }
      : undefined;
    return {
      plays: plays.slice(-RODEO_KEPT_PLAYS),
      best,
      ...(run !== undefined ? { run } : {}),
      ...(current ? { current } : {}),
    };
  } catch {
    return EMPTY;
  }
}

export function saveRodeo(saved: RodeoSaved): void {
  if (typeof window === "undefined") return;
  try {
    window.localStorage.setItem(
      RODEO_SLOT,
      JSON.stringify({
        plays: saved.plays.slice(-RODEO_KEPT_PLAYS),
        best: saved.best,
        ...(saved.run !== undefined ? { run: saved.run } : {}),
        ...(saved.current ? { current: saved.current } : {}),
      }),
    );
  } catch {
    // The game goes on without it.
  }
}

// The cards Showdown has dealt on this device. Showdown kept them only while
// its page was open, and never looked at the Rodeo's plays, so a person who
// went from one game to the other was dealt a card they had just played
// (#14964). Ids only: no names, no guesses.
const SHOWDOWN_SEEN_SLOT = "bainluck:guess:showdown-seen:v1";
/** Enough for several trips through the bank; older ids fall off the front. */
export const SHOWDOWN_KEPT_SEEN = 300;

export function loadShowdownSeen(): string[] {
  if (typeof window === "undefined") return [];
  try {
    const raw = window.localStorage.getItem(SHOWDOWN_SEEN_SLOT);
    if (!raw) return [];
    const parsed: unknown = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    return parsed.filter((id): id is string => typeof id === "string").slice(-SHOWDOWN_KEPT_SEEN);
  } catch {
    return [];
  }
}

export function saveShowdownSeen(ids: string[]): void {
  if (typeof window === "undefined") return;
  try {
    window.localStorage.setItem(SHOWDOWN_SEEN_SLOT, JSON.stringify(ids.slice(-SHOWDOWN_KEPT_SEEN)));
  } catch {
    // The game goes on without it.
  }
}

/**
 * Every card this device has been dealt in either game, Showdown's last. Ids
 * only. Showdown's own page, the link page and a rematch all read this one
 * list, so none of them deals a card another has just shown (#16428).
 */
export function loadCardsSeenHere(): string[] {
  return [...loadRodeo().plays.map((play) => play.cardId), ...loadShowdownSeen()];
}

/** Put one Showdown card at the recent end of this device's list. */
export function rememberShowdownCard(id: string): void {
  saveShowdownSeen([...loadShowdownSeen().filter((previous) => previous !== id), id]);
}

// Which of the served cards were first in a past Daily, as the server marks
// them. Ids only, replaced at every visit that gets the served cards.
const FROM_DAILY_SLOT = "bainluck:guess:showdown-from-daily:v1";

export function saveCardsFromDaily(ids: string[]): void {
  if (typeof window === "undefined") return;
  try {
    window.localStorage.setItem(FROM_DAILY_SLOT, JSON.stringify(ids));
  } catch {
    // The game goes on without it.
  }
}

/**
 * The cards the people on this device know from the Daily, numbers and all
 * (#15481). None where no Daily was ever finished.
 */
export function loadCardsMetInDaily(): string[] {
  if (typeof window === "undefined" || !hasEverFinishedAnyDaily()) return [];
  try {
    const parsed: unknown = JSON.parse(window.localStorage.getItem(FROM_DAILY_SLOT) ?? "[]");
    return Array.isArray(parsed) ? parsed.filter((id): id is string => typeof id === "string") : [];
  } catch {
    return [];
  }
}

export function clearRodeo(): void {
  if (typeof window === "undefined") return;
  try {
    window.localStorage.removeItem(RODEO_SLOT);
  } catch {
    // Nothing to clear.
  }
}
