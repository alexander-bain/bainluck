// What the Rodeo keeps on the device (#14919): the plays behind the handicap,
// and the best run. And the ids of the cards Showdown has dealt here (#14964).
// Nothing leaves the browser in this stage.
//
// Every read and write is guarded. A private window, a blocked store or a full
// one must leave the game playable with nothing remembered.

import { RODEO_KEPT_PLAYS, RODEO_TOPICS, type RodeoPlay } from "./rodeo";

const RODEO_SLOT = "bainluck:guess:rodeo:v1";

export interface RodeoSaved {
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

export function loadRodeo(): RodeoSaved {
  if (typeof window === "undefined") return EMPTY;
  try {
    const raw = window.localStorage.getItem(RODEO_SLOT);
    if (!raw) return EMPTY;
    const parsed = JSON.parse(raw) as { plays?: unknown; best?: unknown; run?: unknown };
    const plays = Array.isArray(parsed.plays) ? parsed.plays.filter(isPlay) : [];
    const best = typeof parsed.best === "number" && parsed.best >= 0 ? Math.floor(parsed.best) : 0;
    const run =
      typeof parsed.run === "number" && Number.isSafeInteger(parsed.run) && parsed.run >= 0 && parsed.run <= best
        ? parsed.run
        : undefined;
    return { plays: plays.slice(-RODEO_KEPT_PLAYS), best, ...(run !== undefined ? { run } : {}) };
  } catch {
    return EMPTY;
  }
}

export function saveRodeo(saved: RodeoSaved): void {
  if (typeof window === "undefined") return;
  try {
    window.localStorage.setItem(
      RODEO_SLOT,
      JSON.stringify({ plays: saved.plays.slice(-RODEO_KEPT_PLAYS), best: saved.best, run: saved.run }),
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

export function clearRodeo(): void {
  if (typeof window === "undefined") return;
  try {
    window.localStorage.removeItem(RODEO_SLOT);
  } catch {
    // Nothing to clear.
  }
}
