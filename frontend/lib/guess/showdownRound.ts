import { RODEO_TOPICS, type RodeoCard } from "./rodeo";
import { MAX_PLAYERS, PURE_LUCK, SHOWDOWN_CARDS, type Seat } from "./showdown";

export interface ShowdownRound {
  phase: "guess" | "reveal";
  names: string[];
  seats: Seat[];
  cards: RodeoCard[];
  index: number;
  guesses: number[];
  luckGuesses: number[];
  primaryGuesses: number[];
  history: number[][];
  secondHistory: number[][];
  answers: number[];
  roundId: string;
  readLabel: string;
  served: boolean;
}

function percents(value: unknown, count: number): value is number[] {
  return (
    Array.isArray(value) &&
    value.length === count &&
    value.every((n) => Number.isFinite(n) && n >= 0 && n <= 100)
  );
}

function isRound(value: unknown): value is ShowdownRound {
  if (!value || typeof value !== "object") return false;
  const r = value as Partial<ShowdownRound>;
  if (r.phase !== "guess" && r.phase !== "reveal") return false;
  if (!Number.isInteger(r.index) || r.index! < 0 || r.index! >= SHOWDOWN_CARDS) return false;
  if (
    !Array.isArray(r.names) ||
    r.names.length < 1 ||
    r.names.length > MAX_PLAYERS ||
    !r.names.every((name) => typeof name === "string")
  ) {
    return false;
  }
  const players = r.names.length;
  const locked = r.index! + (r.phase === "reveal" ? 1 : 0);
  return (
    Array.isArray(r.cards) &&
    r.cards.length === SHOWDOWN_CARDS &&
    r.cards.every(
      (c) =>
        c &&
        typeof c.id === "string" &&
        typeof c.prompt === "string" &&
        typeof c.sub === "string" &&
        RODEO_TOPICS.includes(c.topic) &&
        Number.isInteger(c.answer) &&
        c.answer >= 1 &&
        c.answer <= 99,
    ) &&
    Array.isArray(r.seats) &&
    r.seats.length === players + 1 &&
    r.seats.every(
      (s, i) =>
        s &&
        typeof s.name === "string" &&
        s.isLuck === (i === players) &&
        (!s.isLuck || s.name === PURE_LUCK) &&
        percents(s.misses, locked),
    ) &&
    percents(r.guesses, players) &&
    percents(r.luckGuesses, SHOWDOWN_CARDS) &&
    percents(r.primaryGuesses, locked) &&
    Array.isArray(r.history) &&
    r.history.length === locked + 1 &&
    r.history.every((row) => percents(row, players + 1)) &&
    Array.isArray(r.secondHistory) &&
    r.secondHistory.length === locked + 1 &&
    r.secondHistory.every((row) => percents(row, players + 1)) &&
    Array.isArray(r.answers) &&
    r.answers.length > 0 &&
    percents(r.answers, r.answers.length) &&
    typeof r.roundId === "string" &&
    r.roundId.length > 0 &&
    typeof r.readLabel === "string" &&
    typeof r.served === "boolean"
  );
}

function slot(owner: string | null): string {
  return owner
    ? `bainluck:guess:showdown-round:v1:user:${owner}`
    : "bainluck:guess:showdown-round:v1:guest";
}

/** Load an in-progress Showdown round for the current signed-in user or guest, if valid. */
export function loadShowdownRound(owner: string | null): ShowdownRound | null {
  try {
    const raw = window.localStorage.getItem(slot(owner));
    const round: unknown = raw ? JSON.parse(raw) : null;
    return isRound(round) ? round : null;
  } catch {
    return null;
  }
}

/** Persist or clear an in-progress Showdown round for the current signed-in user or guest. */
export function saveShowdownRound(owner: string | null, round: ShowdownRound | null): void {
  try {
    if (round) window.localStorage.setItem(slot(owner), JSON.stringify(round));
    else window.localStorage.removeItem(slot(owner));
  } catch {
    // The current game stays playable when browser storage is unavailable.
  }
}
