// What the Rodeo keeps on the device (#14919): the plays behind the handicap,
// and the best run. Nothing leaves the browser in this stage.
//
// Every read and write is guarded. A private window, a blocked store or a full
// one must leave the game playable with nothing remembered.

import { RODEO_KEPT_PLAYS, RODEO_TOPICS, type RodeoPlay } from "./rodeo";

const RODEO_SLOT = "bainluck:guess:rodeo:v1";

export interface RodeoSaved {
  plays: RodeoPlay[];
  best: number;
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
    const parsed = JSON.parse(raw) as { plays?: unknown; best?: unknown };
    const plays = Array.isArray(parsed.plays) ? parsed.plays.filter(isPlay) : [];
    const best = typeof parsed.best === "number" && parsed.best >= 0 ? Math.floor(parsed.best) : 0;
    return { plays: plays.slice(-RODEO_KEPT_PLAYS), best };
  } catch {
    return EMPTY;
  }
}

export function saveRodeo(saved: RodeoSaved): void {
  if (typeof window === "undefined") return;
  try {
    window.localStorage.setItem(
      RODEO_SLOT,
      JSON.stringify({ plays: saved.plays.slice(-RODEO_KEPT_PLAYS), best: saved.best }),
    );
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
