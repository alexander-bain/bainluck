// Signed-in cross-device sync for /guess (#15024, Decision 692: C).
//
// Talks to `/api/guess/me/games*` ONLY when the player is signed in.
// Never sends user names, emails, or other PII; opponent names stay off
// `meta_json`. A missing token or network failure leaves local play intact.

import { API_URL } from "../api";
import {
  duoParts,
  fullGuess,
  isTap,
  isValidGuess,
  pointsFor,
  totalPoints,
} from "./engine";
import type { RodeoCard, RodeoPlay } from "./rodeo";
import { averageMiss, type Seat } from "./showdown";
import type { GamePack, PackCard, PlayerEntry } from "./types";

export type GuessGameKind = "daily" | "rodeo" | "showdown";

export interface GuessUserAnswerPayload {
  card_index: number;
  card_id: string;
  card_kind: string;
  market_id: number | null;
  outcome_id: number | null;
  topic: string;
  categories_snapshot: string[];
  guess_value: number;
  answer_value: number;
  abs_error: number | null;
  signed_bias: number | null;
  is_correct: boolean | null;
  points: number;
}

export interface GuessUserGameSavePayload {
  game_kind: GuessGameKind;
  day_pt: string;
  client_game_id: string;
  edition_code: string | null;
  board_entry_id: number | null;
  score: number;
  correct_count: number;
  cards_count: number;
  avg_miss: number | null;
  step_times: number[];
  meta_json: Record<string, unknown>;
  answers: GuessUserAnswerPayload[];
}

export interface SyncedGuessAnswer {
  card_index: number;
  card_id: string;
  card_kind: string;
  market_id: number | null;
  outcome_id: number | null;
  topic: string;
  categories_snapshot: string[];
  guess_value: number;
  answer_value: number;
  abs_error: number | null;
  signed_bias: number | null;
  is_correct: boolean | null;
  points: number;
  answered_at: string | null;
}

export interface SyncedGuessGame {
  id: number;
  game_kind: GuessGameKind;
  day_pt: string;
  client_game_id: string;
  edition_code: string | null;
  board_entry_id: number | null;
  score: number;
  correct_count: number;
  cards_count: number;
  avg_miss: number | null;
  step_times: number[];
  meta_json: Record<string, unknown>;
  completed_at: string | null;
  answers?: SyncedGuessAnswer[];
}

export interface MyGuessGamesResponse {
  day_pt: string;
  daily_played: boolean;
  daily_game: SyncedGuessGame | null;
  games: SyncedGuessGame[];
  daily_days_played: number;
  daily_streak: number;
}

export interface CarryInResultItem {
  status: "saved" | "already_saved" | "kept_existing_daily";
  client_game_id: string;
  game_kind: GuessGameKind;
  day_pt: string;
  game: SyncedGuessGame;
}

export interface CarryInResponse {
  saved_count: number;
  already_saved_count: number;
  kept_existing_daily_count: number;
  results: CarryInResultItem[];
}

const CARRY_IN_PREFIX = "bainluck_guess_carry_in_v1:";
const PENDING_SYNC_PREFIX = "bainluck_guess_pending_sync_v1:";
const PENDING_GROUP_LINK_PREFIX = "bainluck_guess_pending_group_link_v1:";
const FIVE_CARD_DAY_KEY = "bainluck_guess_five_card_day_v1";

export interface PendingDailyGroupLink {
  day: string;
  groupCode: string;
  entryId: number;
  nickname: string;
  answers: number[];
  stepTimes: number[];
  packVersion: string | null;
}

export function hasCompleteDailyGroupLink(game: SyncedGuessGame | null | undefined): boolean {
  if (!game) return false;
  const hasEntryId = typeof game.board_entry_id === "number" && game.board_entry_id > 0;
  const hasGroupCode =
    typeof game.meta_json?.group_code === "string" && game.meta_json.group_code.trim().length > 0;
  return hasEntryId && hasGroupCode;
}

function pendingGroupLinkKey(userId: string): string {
  return `${PENDING_GROUP_LINK_PREFIX}${userId}`;
}

export function loadPendingDailyGroupLink(userId: string, dayPt: string): PendingDailyGroupLink | null {
  if (typeof window === "undefined" || !window.localStorage || !userId || !dayPt) return null;
  try {
    const raw = window.localStorage.getItem(pendingGroupLinkKey(userId));
    if (!raw) return null;
    const parsed = JSON.parse(raw) as Record<string, unknown>;
    const entry = parsed?.[dayPt] as Partial<PendingDailyGroupLink> | undefined;
    if (
      !entry ||
      entry.day !== dayPt ||
      typeof entry.groupCode !== "string" ||
      !entry.groupCode.trim() ||
      typeof entry.entryId !== "number" ||
      !Number.isInteger(entry.entryId) ||
      entry.entryId <= 0 ||
      typeof entry.nickname !== "string" ||
      !Array.isArray(entry.answers) ||
      !Array.isArray(entry.stepTimes)
    ) {
      return null;
    }
    return {
      day: entry.day,
      groupCode: entry.groupCode.trim(),
      entryId: entry.entryId,
      nickname: entry.nickname,
      answers: entry.answers,
      stepTimes: entry.stepTimes,
      packVersion: typeof entry.packVersion === "string" ? entry.packVersion : null,
    };
  } catch {
    return null;
  }
}

export function savePendingDailyGroupLink(userId: string, link: PendingDailyGroupLink): void {
  const cleanGroup = link.groupCode.trim();
  if (
    typeof window === "undefined" ||
    !window.localStorage ||
    !userId ||
    !link.day ||
    !cleanGroup ||
    !Number.isInteger(link.entryId) ||
    link.entryId <= 0
  ) {
    return;
  }
  try {
    const raw = window.localStorage.getItem(pendingGroupLinkKey(userId));
    const parsed = raw ? (JSON.parse(raw) as Record<string, PendingDailyGroupLink>) : {};
    const store = parsed && typeof parsed === "object" && !Array.isArray(parsed) ? parsed : {};
    // Preserve the first confirmed link for this account + day.
    if (loadPendingDailyGroupLink(userId, link.day)) return;
    store[link.day] = {
      ...link,
      groupCode: cleanGroup,
    };
    window.localStorage.setItem(pendingGroupLinkKey(userId), JSON.stringify(store));
  } catch {
    // Best-effort device storage; network/quota failures never throw.
  }
}

export function clearPendingDailyGroupLink(userId: string, dayPt: string): void {
  if (typeof window === "undefined" || !window.localStorage || !userId || !dayPt) return;
  try {
    const raw = window.localStorage.getItem(pendingGroupLinkKey(userId));
    if (!raw) return;
    const parsed = JSON.parse(raw) as Record<string, PendingDailyGroupLink>;
    if (!parsed || typeof parsed !== "object" || !(dayPt in parsed)) return;
    delete parsed[dayPt];
    if (Object.keys(parsed).length === 0) {
      window.localStorage.removeItem(pendingGroupLinkKey(userId));
    } else {
      window.localStorage.setItem(pendingGroupLinkKey(userId), JSON.stringify(parsed));
    }
  } catch {
    // Ignore storage cleanup errors.
  }
}

/** Call 248 / Call 259 copy shared with card-rating retries when an account write cannot save. */
export const ACCOUNT_SAVE_RETRY_COPY = "Not saved. Tap again.";

function clampInt(min: number, max: number, raw: number): number {
  if (!Number.isFinite(raw)) return min;
  return Math.max(min, Math.min(max, Math.round(raw)));
}

function roundOneDecimal(value: number): number {
  return Math.round(value * 10) / 10;
}

/** A card the Rodeo bank serves: `srv-4501` is CARD 4501. Its number is not a market's. */
const SERVED_CARD_ID_RE = /^srv-\d+$/i;

/**
 * The market a card id names outright (`m-77`, `market-77`), or null.
 *
 * #16675: a served card (`srv-4501`) is NOT read here any more. Its number is a row of
 * the card bank; the market it is about is a different number, sent with the card.
 * Saving the card number as the market made every signed-in Rodeo and Showdown answer
 * name the wrong market.
 */
export function parseMarketIdFromCardId(cardId: string): number | null {
  const m = /^(?:m|market)-(\d+)(?:-|$)/i.exec(cardId.trim());
  if (!m) return null;
  const parsed = Number.parseInt(m[1], 10);
  return Number.isInteger(parsed) && parsed > 0 ? parsed : null;
}

/** A market id as the server sends it with a card (a number, or digits), or null. */
export function readMarketId(raw: unknown): number | null {
  const text = typeof raw === "number" ? String(raw) : typeof raw === "string" ? raw.trim() : "";
  if (!/^[1-9]\d{0,9}$/.test(text)) return null;
  const parsed = Number.parseInt(text, 10);
  return parsed <= 2147483647 ? parsed : null;
}

/**
 * The market to save with an answer.
 *
 * For a served card it is the market the server sent with that card, or nothing when
 * the page does not have it (the server then fills it from the card bank by the card
 * id). It is never the card's own number. Any other card names its market in its id.
 */
export function marketIdForSave(cardId: string, served: unknown): number | null {
  if (SERVED_CARD_ID_RE.test(cardId.trim())) return readMarketId(served);
  return parseMarketIdFromCardId(cardId);
}

function cardAnswerPercent(card: PackCard): number {
  switch (card.kind) {
    case "side":
    case "four":
    case "chance":
      return clampInt(0, 100, card.answer);
    case "versus":
    case "leader": {
      const winnerIdx = fullGuess(card);
      const opt = card.options[winnerIdx];
      return clampInt(0, 100, opt ? opt.percent : 50);
    }
    case "count":
      return clampInt(0, 100, card.answer);
    case "duo": {
      return clampInt(0, 100, Math.round((card.parts[0].answer + card.parts[1].answer) / 2));
    }
  }
}

export function buildDailySyncPayload(
  pack: GamePack,
  player: PlayerEntry,
  options: {
    editionCode?: string | null;
    packVersion?: string | null;
    boardEntryId?: number | null;
    groupCode?: string | null;
    source: "live" | "device";
  },
): GuessUserGameSavePayload {
  const answers: GuessUserAnswerPayload[] = [];
  const sliderErrors: number[] = [];
  let correctCount = 0;
  const rawGuessOverrides: Record<string, number> = {};

  pack.cards.forEach((card, cardIndex) => {
    const rawGuess = player.guesses[cardIndex];
    const valid = isValidGuess(card, rawGuess);
    const guessNum = valid ? (rawGuess as number) : 0;
    const pts = pointsFor(card, valid ? guessNum : null);
    const answerVal = cardAnswerPercent(card);
    const topic = (card.topic || "general").trim().slice(0, 40) || "general";
    const cardId = (card.id || `card-${cardIndex}`).trim().slice(0, 80);

    let guessVal = clampInt(0, 100, guessNum);
    let absError: number | null = null;
    let signedBias: number | null = null;
    let isCorrect: boolean | null = null;

    if (isTap(card)) {
      isCorrect = valid && guessNum === fullGuess(card);
      if (isCorrect) correctCount += 1;
    } else if (card.kind === "duo") {
      if (valid) {
        const [ga, gb] = duoParts(guessNum);
        guessVal = clampInt(0, 100, Math.round((ga + gb) / 2));
        const errA = Math.abs(ga - card.parts[0].answer);
        const errB = Math.abs(gb - card.parts[1].answer);
        absError = roundOneDecimal((errA + errB) / 2);
        signedBias = roundOneDecimal((ga - card.parts[0].answer + (gb - card.parts[1].answer)) / 2);
        sliderErrors.push(absError);
        isCorrect = absError <= 10;
        if (isCorrect) correctCount += 1;
        rawGuessOverrides[String(cardIndex)] = guessNum;
      } else {
        isCorrect = false;
      }
    } else if (card.kind === "count") {
      if (valid) {
        if (guessNum > 100) {
          rawGuessOverrides[String(cardIndex)] = guessNum;
        }
        absError = Math.abs(guessNum - card.answer);
        signedBias = guessNum - card.answer;
        sliderErrors.push(absError);
        isCorrect = absError <= 10;
        if (isCorrect) correctCount += 1;
      } else {
        isCorrect = false;
      }
    } else {
      if (valid) {
        absError = Math.abs(guessVal - answerVal);
        signedBias = guessVal - answerVal;
        sliderErrors.push(absError);
        isCorrect = absError <= 10;
        if (isCorrect) correctCount += 1;
      } else {
        isCorrect = false;
      }
    }

    answers.push({
      card_index: cardIndex,
      card_id: cardId,
      card_kind: card.kind,
      market_id: parseMarketIdFromCardId(cardId),
      outcome_id: null,
      topic,
      categories_snapshot: [],
      guess_value: guessVal,
      answer_value: answerVal,
      abs_error: absError,
      signed_bias: signedBias,
      is_correct: isCorrect,
      points: pts,
    });
  });

  const avgMiss =
    sliderErrors.length > 0
      ? roundOneDecimal(sliderErrors.reduce((sum, e) => sum + e, 0) / sliderErrors.length)
      : null;

  const metaJson: Record<string, unknown> = {
    source: options.source,
  };
  if (typeof options.packVersion === "string" && options.packVersion.trim()) {
    metaJson.pack_version = options.packVersion.trim();
  }
  if (options.groupCode && options.groupCode.trim()) {
    metaJson.group_code = options.groupCode.trim();
  }
  if (Object.keys(rawGuessOverrides).length > 0) {
    metaJson.raw_guess_overrides = rawGuessOverrides;
  }

  return {
    game_kind: "daily",
    day_pt: pack.id,
    client_game_id: `web-daily-${pack.id}`.slice(0, 40),
    edition_code: (options.editionCode ?? pack.code ?? null)?.slice(0, 16) || null,
    board_entry_id:
      typeof options.boardEntryId === "number" && options.boardEntryId > 0
        ? options.boardEntryId
        : null,
    score: totalPoints(pack, player),
    correct_count: correctCount,
    cards_count: pack.cards.length,
    avg_miss: avgMiss,
    step_times: pack.steps.map((_, stepIdx) => {
      const t = player.times[stepIdx];
      return typeof t === "number" && Number.isFinite(t) && t >= 0 ? roundOneDecimal(t) : 0;
    }),
    meta_json: metaJson,
    answers,
  };
}

export function hydrateDailyFromSyncedGame(
  pack: GamePack,
  synced: SyncedGuessGame,
): {
  entry: PlayerEntry;
  boardEntryId: number | null;
  groupCode: string | null;
} {
  const answersByIndex = new Map<number, SyncedGuessAnswer>();
  for (const ans of synced.answers ?? []) {
    answersByIndex.set(ans.card_index, ans);
  }
  const overridesRaw = synced.meta_json?.raw_guess_overrides;
  const overrides =
    overridesRaw && typeof overridesRaw === "object" && !Array.isArray(overridesRaw)
      ? (overridesRaw as Record<string, unknown>)
      : null;

  const guesses = pack.cards.map((card, idx) => {
    const overrideVal = overrides?.[String(idx)];
    if (typeof overrideVal === "number" && isValidGuess(card, overrideVal)) {
      return overrideVal;
    }
    const row = answersByIndex.get(idx);
    if (row && isValidGuess(card, row.guess_value)) {
      return row.guess_value;
    }
    return null;
  });

  const times = pack.steps.map((_, idx) => {
    const raw = synced.step_times?.[idx];
    return typeof raw === "number" && Number.isFinite(raw) && raw >= 0 ? raw : 0;
  });

  const groupCodeRaw = synced.meta_json?.group_code;
  const groupCode =
    typeof groupCodeRaw === "string" && groupCodeRaw.trim().length > 0
      ? groupCodeRaw.trim()
      : null;
  const boardEntryId =
    typeof synced.board_entry_id === "number" && synced.board_entry_id > 0
      ? synced.board_entry_id
      : null;

  return {
    entry: {
      name: "You",
      guesses,
      ratings: pack.cards.map(() => 0),
      good: pack.cards.map(() => false),
      times,
      fun: 0,
      from: "here",
      entryId: boardEntryId ?? undefined,
    },
    boardEntryId,
    groupCode,
  };
}

export function buildRodeoRunSyncPayload(
  runPlays: RodeoPlay[],
  runLength: number,
  runId: string,
  options: { dayPt: string; source: "live" | "device" },
): GuessUserGameSavePayload {
  const answers: GuessUserAnswerPayload[] = runPlays.map((play, idx) => {
    const g = clampInt(0, 100, play.guess);
    const a = clampInt(0, 100, play.answer);
    const err = Math.abs(g - a);
    const cardId = (play.cardId || `rodeo-${idx}`).trim().slice(0, 80);
    return {
      card_index: idx,
      card_id: cardId,
      card_kind: "chance",
      market_id: marketIdForSave(cardId, play.marketId),
      outcome_id: null,
      topic: (play.topic || "general").trim().slice(0, 40) || "general",
      categories_snapshot: [],
      guess_value: g,
      answer_value: a,
      abs_error: err,
      signed_bias: g - a,
      is_correct: err <= 20,
      points: 0,
    };
  });
  const avgMiss =
    answers.length > 0
      ? roundOneDecimal(
          answers.reduce((sum, a) => sum + (a.abs_error ?? 0), 0) / answers.length,
        )
      : null;

  return {
    game_kind: "rodeo",
    day_pt: options.dayPt,
    client_game_id: `web-rodeo-${runId}`.slice(0, 40),
    edition_code: null,
    board_entry_id: null,
    score: Math.max(0, Math.trunc(runLength)),
    correct_count: Math.max(0, Math.trunc(runLength)),
    cards_count: answers.length,
    avg_miss: avgMiss,
    step_times: [],
    meta_json: { source: options.source },
    answers,
  };
}

export function buildShowdownSyncPayload(
  cards: RodeoCard[],
  primaryGuesses: number[],
  seats: Seat[],
  roundId: string,
  options: { dayPt: string; source: "live" | "device" },
): GuessUserGameSavePayload {
  const answers: GuessUserAnswerPayload[] = cards.map((card, idx) => {
    const rawGuess = primaryGuesses[idx] ?? 50;
    const g = clampInt(0, 100, rawGuess);
    const a = clampInt(0, 100, card.answer);
    const err = Math.abs(g - a);
    const cardId = (card.id || `showdown-${idx}`).trim().slice(0, 80);
    const pts = Math.max(0, 20 - err);
    return {
      card_index: idx,
      card_id: cardId,
      card_kind: "chance",
      market_id: marketIdForSave(cardId, card.marketId ?? card.market_id),
      outcome_id: null,
      topic: (card.topic || "general").trim().slice(0, 40) || "general",
      categories_snapshot: [],
      guess_value: g,
      answer_value: a,
      abs_error: err,
      signed_bias: g - a,
      is_correct: err <= 10,
      points: pts,
    };
  });

  const primaryAvg =
    answers.length > 0
      ? roundOneDecimal(
          answers.reduce((sum, a) => sum + (a.abs_error ?? 0), 0) / answers.length,
        )
      : null;
  const primaryPoints = answers.reduce((sum, a) => sum + a.points, 0);

  const luckSeat = seats.find((s) => s.isLuck);
  const luckAvg = luckSeat ? averageMiss(luckSeat.misses) : null;
  const otherHumanAvgs = seats
    .slice(1)
    .filter((s) => !s.isLuck)
    .map((s) => averageMiss(s.misses))
    .filter((v): v is number => v !== null);
  const bestOpponentAvg =
    luckAvg !== null && otherHumanAvgs.length > 0
      ? Math.min(luckAvg, ...otherHumanAvgs)
      : luckAvg ?? (otherHumanAvgs.length > 0 ? Math.min(...otherHumanAvgs) : null);

  let result: "win" | "loss" | "tie" = "tie";
  if (primaryAvg !== null && bestOpponentAvg !== null) {
    if (primaryAvg < bestOpponentAvg - 1e-9) result = "win";
    else if (primaryAvg > bestOpponentAvg + 1e-9) result = "loss";
    else result = "tie";
  }

  return {
    game_kind: "showdown",
    day_pt: options.dayPt,
    client_game_id: `web-showdown-${roundId}`.slice(0, 40),
    edition_code: null,
    board_entry_id: null,
    score: primaryPoints,
    correct_count: answers.filter((a) => a.is_correct).length,
    cards_count: answers.length,
    avg_miss: primaryAvg,
    step_times: [],
    meta_json: {
      source: options.source,
      opponent: "in_person",
      result,
      opponent_score:
        bestOpponentAvg !== null ? roundOneDecimal(bestOpponentAvg) : null,
    },
    answers,
  };
}

export function newClientGameToken(prefix = "r"): string {
  const ts = Date.now().toString(36);
  const rand = Math.random().toString(36).slice(2, 8);
  return `${prefix}-${ts}-${rand}`;
}

function carryInKey(userId: string, dayPt: string): string {
  return `${CARRY_IN_PREFIX}${userId}:${dayPt}`;
}

export function hasCarriedInDay(userId: string, dayPt: string): boolean {
  if (typeof window === "undefined" || !window.localStorage) return false;
  try {
    return window.localStorage.getItem(carryInKey(userId, dayPt)) === "1";
  } catch {
    return false;
  }
}

export function markCarriedInDay(userId: string, dayPt: string): void {
  if (typeof window === "undefined" || !window.localStorage) return;
  try {
    window.localStorage.setItem(carryInKey(userId, dayPt), "1");
  } catch {
    // Ignore storage failures in stripped environments.
  }
}

async function resolveSignedInHeaders(
  getToken?: () => Promise<string | null>,
): Promise<Record<string, string> | null> {
  if (typeof window === "undefined") return null;
  try {
    let token: string | null = null;
    if (getToken) {
      token = await getToken().catch(() => null);
    }
    if (!token) {
      const { getIdTokenAfterAuthReady } = await import("@/lib/firebase");
      token = await getIdTokenAfterAuthReady();
    }
    if (!token) return null;
    return {
      "Content-Type": "application/json",
      Authorization: `Bearer ${token}`,
    };
  } catch {
    return null;
  }
}

export async function fetchMyGuessGames(
  dayPt: string,
  options?: {
    includeAnswers?: boolean;
    gameKind?: GuessGameKind;
    getToken?: () => Promise<string | null>;
  },
): Promise<MyGuessGamesResponse | null> {
  const headers = await resolveSignedInHeaders(options?.getToken);
  if (!headers) return null;
  const params = new URLSearchParams({
    day: dayPt,
    include_answers: String(options?.includeAnswers ?? true),
  });
  if (options?.gameKind) {
    params.set("game_kind", options.gameKind);
  }
  const resp = await fetch(`${API_URL}/api/guess/me/games?${params.toString()}`, {
    method: "GET",
    headers,
    cache: "no-store",
  });
  if (!resp.ok) {
    return null;
  }
  return (await resp.json()) as MyGuessGamesResponse;
}

/** The server takes this many answers per game (`GuessUserGameSaveIn` in guess_sync.py). */
export const SAVED_ANSWERS_PER_GAME = 200;

/**
 * A Rodeo run can have more answers than are kept. It goes with its newest ones;
 * its score, counts and average stay those of the whole run (#15396 row 36).
 */
function withNewestAnswers(payload: GuessUserGameSavePayload): GuessUserGameSavePayload {
  if (payload.answers.length <= SAVED_ANSWERS_PER_GAME) return payload;
  return {
    ...payload,
    answers: payload.answers
      .slice(-SAVED_ANSWERS_PER_GAME)
      .map((answer, index) => ({ ...answer, card_index: index })),
  };
}

export async function saveMyGuessGame(
  payload: GuessUserGameSavePayload,
  options?: { getToken?: () => Promise<string | null> },
): Promise<{ status: string; game: SyncedGuessGame } | null> {
  const headers = await resolveSignedInHeaders(options?.getToken);
  if (!headers) return null;
  const resp = await fetch(`${API_URL}/api/guess/me/games`, {
    method: "POST",
    headers,
    body: JSON.stringify(withNewestAnswers(payload)),
  });
  if (!resp.ok) {
    return null;
  }
  return (await resp.json()) as { status: string; game: SyncedGuessGame };
}

export async function carryInMyGuessGames(
  games: GuessUserGameSavePayload[],
  options?: { getToken?: () => Promise<string | null> },
): Promise<CarryInResponse | null> {
  if (games.length === 0) return null;
  const headers = await resolveSignedInHeaders(options?.getToken);
  if (!headers) return null;
  const resp = await fetch(`${API_URL}/api/guess/me/games/carry-in`, {
    method: "POST",
    headers,
    body: JSON.stringify({ games: games.map(withNewestAnswers) }),
  });
  if (!resp.ok) {
    return null;
  }
  return (await resp.json()) as CarryInResponse;
}

/**
 * Counts the first five Daily cards as playing `dayPt`, and answers the account's streak with
 * that day in it (570: A, #15273). Null when nothing was kept.
 *
 * The first account to have the day on this browser keeps it, so signing in as somebody else
 * does not give them a day they did not play.
 */
export async function saveFiveCardDay(
  userId: string,
  dayPt: string,
  options?: { getToken?: () => Promise<string | null> },
): Promise<number | null> {
  const mine = `${dayPt}:${userId}`;
  try {
    const kept = window.localStorage.getItem(FIVE_CARD_DAY_KEY);
    if (kept?.startsWith(`${dayPt}:`) && kept !== mine) return null;
    const headers = await resolveSignedInHeaders(options?.getToken);
    if (!headers) return null;
    const resp = await fetch(`${API_URL}/api/guess/me/five-card-day`, {
      method: "POST",
      headers,
      body: JSON.stringify({ day_pt: dayPt }),
    });
    if (!resp.ok) return null;
    const { streak } = (await resp.json()) as { streak?: unknown };
    window.localStorage.setItem(FIVE_CARD_DAY_KEY, mine);
    return typeof streak === "number" ? streak : null;
  } catch {
    return null;
  }
}

function pendingSyncKey(userId: string): string {
  return `${PENDING_SYNC_PREFIX}${userId}`;
}

function writePendingGuessSaves(userId: string, list: GuessUserGameSavePayload[]): void {
  if (typeof window === "undefined" || !window.localStorage || !userId) return;
  try {
    if (list.length === 0) {
      window.localStorage.removeItem(pendingSyncKey(userId));
    } else {
      window.localStorage.setItem(pendingSyncKey(userId), JSON.stringify(list));
    }
  } catch {
    // Best-effort device queue; network failures still avoid throwing.
  }
}

export function loadPendingGuessSaves(userId: string): GuessUserGameSavePayload[] {
  if (typeof window === "undefined" || !window.localStorage || !userId) return [];
  try {
    const raw = window.localStorage.getItem(pendingSyncKey(userId));
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    return parsed.filter(
      (item): item is GuessUserGameSavePayload =>
        Boolean(item && typeof item === "object" && typeof (item as { client_game_id?: unknown }).client_game_id === "string"),
    );
  } catch {
    return [];
  }
}

export function enqueuePendingGuessSave(userId: string, payload: GuessUserGameSavePayload): void {
  if (!userId || !payload.client_game_id) return;
  const existing = loadPendingGuessSaves(userId).filter((item) => item.client_game_id !== payload.client_game_id);
  existing.push(payload);
  writePendingGuessSaves(userId, existing);
}

export function clearPendingGuessSave(userId: string, clientGameId: string): void {
  if (!userId || !clientGameId) return;
  const next = loadPendingGuessSaves(userId).filter((item) => item.client_game_id !== clientGameId);
  writePendingGuessSaves(userId, next);
}

/**
 * Enrich an unlinked pending Daily save with the confirmed group link so a
 * later flush/retry carries both fields without overwriting an existing first link.
 */
export function attachConfirmedGroupToPendingDailySave(
  userId: string,
  dayPt: string,
  boardEntryId: number,
  groupCode: string,
): void {
  const cleanGroup = groupCode.trim();
  if (!userId || !dayPt || !Number.isInteger(boardEntryId) || boardEntryId <= 0 || !cleanGroup) return;
  const existing = loadPendingGuessSaves(userId);
  let changed = false;
  const updated = existing.map((item) => {
    if (item.game_kind !== "daily" || item.day_pt !== dayPt) return item;
    const hasEntryId = typeof item.board_entry_id === "number" && item.board_entry_id > 0;
    const existingGroup =
      typeof item.meta_json?.group_code === "string" ? item.meta_json.group_code.trim() : "";
    if (hasEntryId || existingGroup) return item;
    changed = true;
    return {
      ...item,
      board_entry_id: boardEntryId,
      meta_json: {
        ...(item.meta_json ?? {}),
        group_code: cleanGroup,
      },
    };
  });
  if (changed) {
    writePendingGuessSaves(userId, updated);
  }
}

export async function saveOrQueueGuessGame(
  userId: string,
  payload: GuessUserGameSavePayload,
  options?: { getToken?: () => Promise<string | null> },
): Promise<{ saved: boolean; game: SyncedGuessGame | null }> {
  enqueuePendingGuessSave(userId, payload);
  try {
    const res = await saveMyGuessGame(payload, options);
    if (res?.game) {
      clearPendingGuessSave(userId, payload.client_game_id);
      return { saved: true, game: res.game };
    }
  } catch {
    // Keep pending payload in device storage for retry / reconnect.
  }
  return { saved: false, game: null };
}

export async function flushPendingGuessSaves(
  userId: string,
  options?: { gameKind?: GuessGameKind; getToken?: () => Promise<string | null> },
): Promise<{ flushed: SyncedGuessGame[]; remaining: GuessUserGameSavePayload[] }> {
  const all = loadPendingGuessSaves(userId);
  const matching = options?.gameKind ? all.filter((item) => item.game_kind === options.gameKind) : all;
  const flushed: SyncedGuessGame[] = [];
  for (const payload of matching) {
    try {
      const res = await saveMyGuessGame(payload, { getToken: options?.getToken });
      if (res?.game) {
        clearPendingGuessSave(userId, payload.client_game_id);
        flushed.push(res.game);
      }
    } catch {
      // Leave pending for the next retry or reconnect.
    }
  }
  const after = loadPendingGuessSaves(userId);
  const remaining = options?.gameKind ? after.filter((item) => item.game_kind === options.gameKind) : after;
  return { flushed, remaining };
}
