import { cleanRodeoCardSub, dealUnplayedFirst, hasRodeoCardWords, RODEO_TOPICS, sanitizeRodeoBank, type RodeoCard } from "./rodeo";
import type { ShowdownPublicCard } from "./showdownApi";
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
  /** Present when this round was dealt by the server so a friend can join by link. */
  serverRound?: {
    roundCode: string;
    sharePath: string;
    cards: ShowdownPublicCard[];
    seatTokens: string[];
    guessesByCard: number[][];
    confirmedSeats?: number;
  } | null;
}

function percents(value: unknown, count: number): value is number[] {
  return (
    Array.isArray(value) &&
    value.length === count &&
    value.every((n) => Number.isFinite(n) && n >= 0 && n <= 100)
  );
}

function isValidServerRound(
  value: unknown,
  players: number,
  index: number,
): boolean {
  if (value === undefined || value === null) return true;
  if (typeof value !== "object") return false;
  const sr = value as Partial<NonNullable<ShowdownRound["serverRound"]>>;
  return (
    typeof sr.roundCode === "string" &&
    sr.roundCode.length > 0 &&
    typeof sr.sharePath === "string" &&
    sr.sharePath.length > 0 &&
    Array.isArray(sr.cards) &&
    sr.cards.length === SHOWDOWN_CARDS &&
    sr.cards.every(
      (c) =>
        c &&
        typeof c.id === "string" &&
        typeof c.prompt === "string" &&
        hasRodeoCardWords(c) &&
        typeof c.sub === "string" &&
        typeof c.topic === "string",
    ) &&
    Array.isArray(sr.seatTokens) &&
    sr.seatTokens.length === players &&
    sr.seatTokens.every((t) => typeof t === "string" && t.length >= 16) &&
    Array.isArray(sr.guessesByCard) &&
    sr.guessesByCard.length >= index &&
    sr.guessesByCard.length <= SHOWDOWN_CARDS &&
    sr.guessesByCard.every((row) => percents(row, players)) &&
    (sr.confirmedSeats === undefined ||
      (Number.isInteger(sr.confirmedSeats) && sr.confirmedSeats >= 0 && sr.confirmedSeats <= players))
  );
}

function isRoundStructure(value: unknown, requireCardWords: boolean): value is ShowdownRound {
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
  if (!isValidServerRound(r.serverRound, players, r.index!)) return false;
  if (r.serverRound) {
    return (
      r.phase === "guess" &&
      percents(r.guesses, players) &&
      typeof r.roundId === "string" &&
      r.roundId.length > 0 &&
      typeof r.readLabel === "string" &&
      typeof r.served === "boolean"
    );
  }
  const locked = r.index! + (r.phase === "reveal" ? 1 : 0);
  return (
    Array.isArray(r.cards) &&
    r.cards.length === SHOWDOWN_CARDS &&
    r.cards.every(
      (c) =>
        c &&
        typeof c.id === "string" &&
        typeof c.prompt === "string" &&
        (!requireCardWords || hasRodeoCardWords(c)) &&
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

function repairLocalRoundCards(
  round: ShowdownRound,
  replacementBank?: readonly RodeoCard[],
  seenIds: readonly string[] = [],
): ShowdownRound | null {
  const cleanedCards = round.cards.map((c) => ({ ...c, sub: cleanRodeoCardSub(c.sub) }));
  if (cleanedCards.every((c) => hasRodeoCardWords(c))) {
    return { ...round, cards: cleanedCards };
  }
  if (!replacementBank || round.serverRound) return null;
  const locked = round.index + (round.phase === "reveal" ? 1 : 0);
  // Already-scored cards cannot be replaced cleanly without invalidating locked misses.
  if (cleanedCards.slice(0, locked).some((c) => !hasRodeoCardWords(c))) return null;

  const validBank = sanitizeRodeoBank(replacementBank);
  const keptIds = new Set(cleanedCards.filter((c) => hasRodeoCardWords(c)).map((c) => c.id));
  const pool = validBank.filter((c) => !keptIds.has(c.id));
  const order = dealUnplayedFirst(
    pool.map((c) => c.id),
    [...seenIds],
  );
  let cursor = 0;
  const nextCards = cleanedCards.map((c, idx) => {
    if (idx < locked || hasRodeoCardWords(c)) return c;
    const replacement = cursor < order.length ? pool[order[cursor++]] : null;
    return replacement;
  });
  if (nextCards.some((c) => c === null)) return null;
  const resolvedCards = nextCards as RodeoCard[];
  const nextAnswers =
    round.answers.length === resolvedCards.length
      ? resolvedCards.map((c) => c.answer)
      : round.answers;
  return { ...round, cards: resolvedCards, answers: nextAnswers };
}

function slot(owner: string | null): string {
  return owner
    ? `bainluck:guess:showdown-round:v1:user:${owner}`
    : "bainluck:guess:showdown-round:v1:guest";
}

function seatTokenSlot(roundCode: string, owner: string | null): string {
  const scope = owner ? `user:${owner}` : "guest";
  return `bainluck:guess:showdown-seat-token:v2:${scope}:${roundCode}`;
}

/** Read a stored Showdown seat token for the current account or guest on a shared round. */
export function loadShowdownSeatToken(roundCode: string, owner: string | null = null): string | null {
  try {
    const raw = window.localStorage.getItem(seatTokenSlot(roundCode, owner));
    return raw && raw.trim().length >= 16 ? raw.trim() : null;
  } catch {
    return null;
  }
}

/** Save a Showdown seat token for the current account or guest on a shared round. */
export function saveShowdownSeatToken(roundCode: string, seatToken: string, owner: string | null = null): void {
  try {
    if (seatToken.trim().length >= 16) {
      window.localStorage.setItem(seatTokenSlot(roundCode, owner), seatToken.trim());
    }
  } catch {
    // Shared Showdown stays playable even when browser storage is blocked.
  }
}

/** Load an in-progress Showdown round for the current signed-in user or guest, if valid. */
export function loadShowdownRound(
  owner: string | null,
  replacementBank?: readonly RodeoCard[],
  seenIds: readonly string[] = [],
): ShowdownRound | null {
  try {
    const raw = window.localStorage.getItem(slot(owner));
    const round: unknown = raw ? JSON.parse(raw) : null;
    if (!isRoundStructure(round, !replacementBank)) return null;
    return repairLocalRoundCards(round, replacementBank, seenIds);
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
