// One live call: the player picks who wins one real game, and sees the result when they come back
// (#15273).
//
// The call is kept in this browser and nowhere else. The two lists it reads are the same for
// everybody and are asked for without cookies, so nothing says who asked or which side they took.
// Every percent is printed as the server wrote it.

import { API_URL } from "../api";
import { withReaderZone } from "../readerClock";
import { pacificTodayPackId } from "./storage";
import type { GamePack, PackCard } from "./types";

export type CallSide = "home" | "away";

export interface TonightSide {
  name: string;
  percent: number;
  display: string;
}

/** A game that has not started, with the site's chance for each side. */
export interface TonightGame {
  event_id: number;
  sport_name: string | null;
  starts_at: string;
  home: TonightSide;
  away: TonightSide;
}

/** How a game that was called stands now. A side's chance is null once the game is over. */
export interface LiveCallState {
  status: "scheduled" | "live" | "settled" | "unknown";
  starts_at: string | null;
  home: { name: string; display: string | null } | null;
  away: { name: string; display: string | null } | null;
  winner: CallSide | "draw" | null;
}

export interface LiveCall {
  event_id: number;
  /** Where `name` was when it was called. `calledSide` says where it is now. */
  side: CallSide;
  name: string;
  /** The team on the other side. */
  other: string;
  /** The chance of `name` when it was called. */
  percent_display: string;
  starts_at: string;
  /** The Pacific day of the edition it was called on. One call a day. */
  day: string;
  called_at: string;
  /** The Pacific day its result was first on a screen in this browser. Missing until then. */
  told?: string;
}

export const LIVE_CALL_STORE = "bainluck_guess_live_call_v1";
const VERSION = 1;
const MOST_KEPT = 5;
const DAY_MS = 86_400_000;
const KEPT_MS = 7 * DAY_MS;
const MOST_OFFERED = 3;
/** "Tonight" starts here on the reader's own clock. */
const EVENING_HOUR = 17;

const ISO_DAY = /^\d{4}-\d{2}-\d{2}$/;
/** A whole percent, with the two ends as the server prints them. Never 0% or 100%. */
const CHANCE = /^(?:<1|>99|[1-9]\d?)%$/;
const STATUSES = new Set(["scheduled", "live", "settled", "unknown"]);

type Fields = Record<string, unknown>;

const fields = (value: unknown): Fields | null => (value && typeof value === "object" ? (value as Fields) : null);
const isName = (value: unknown): value is string => typeof value === "string" && value.trim().length > 0 && value.length <= 120;
const isId = (value: unknown): value is number => typeof value === "number" && Number.isInteger(value) && value > 0;
const isTime = (value: unknown): value is string => typeof value === "string" && !Number.isNaN(Date.parse(value));
const isChance = (value: unknown): value is string => typeof value === "string" && CHANCE.test(value);

// --- the server's two lists -------------------------------------------------------------------

async function read(path: string, signal?: AbortSignal): Promise<Fields | null> {
  try {
    const resp = await fetch(`${API_URL}/api/guess/daily/live-calls/${path}`, { method: "GET", credentials: "omit", signal });
    return resp.ok ? fields(await resp.json()) : null;
  } catch {
    return null;
  }
}

function tonightSide(value: unknown): TonightSide | null {
  const side = fields(value);
  if (!side || !isName(side.name) || !isChance(side.display)) return null;
  const percent = side.percent;
  if (typeof percent !== "number" || !Number.isInteger(percent) || percent < 0 || percent > 100) return null;
  return { name: side.name.trim(), percent, display: side.display };
}

function tonightGame(value: unknown): TonightGame | null {
  const game = fields(value);
  const home = tonightSide(game?.home);
  const away = tonightSide(game?.away);
  if (!game || !home || !away || home.name === away.name || !isId(game.event_id) || !isTime(game.starts_at)) return null;
  const sport = isName(game.sport_name) ? game.sport_name.trim() : null;
  return { event_id: game.event_id, sport_name: sport, starts_at: game.starts_at, home, away };
}

/** The games a player can call, biggest first. Null when they can't be read. */
export async function fetchTonightGames(options?: { signal?: AbortSignal }): Promise<TonightGame[] | null> {
  const body = await read("tonight", options?.signal);
  if (!body || !Array.isArray(body.games)) return null;
  return body.games.map(tonightGame).filter((game): game is TonightGame => game !== null);
}

function stateSide(value: unknown): LiveCallState["home"] {
  const side = fields(value);
  if (!side || !isName(side.name)) return null;
  return { name: side.name.trim(), display: isChance(side.display) ? side.display : null };
}

/** How one game stands. Null when it can't be read, which is never a result. */
export async function fetchLiveCall(eventId: number, options?: { signal?: AbortSignal }): Promise<LiveCallState | null> {
  const body = isId(eventId) ? await read(String(eventId), options?.signal) : null;
  if (!body || body.event_id !== eventId || !STATUSES.has(body.status as string)) return null;
  const winner = body.winner === "home" || body.winner === "away" || body.winner === "draw" ? body.winner : null;
  const status = body.status as LiveCallState["status"];
  return {
    status: status === "settled" && !winner ? "unknown" : status,
    starts_at: isTime(body.starts_at) ? body.starts_at : null,
    home: stateSide(body.home),
    away: stateSide(body.away),
    winner: status === "settled" ? winner : null,
  };
}

// --- the player's own calls -------------------------------------------------------------------

/** Where this browser can't keep anything, the calls last as long as the page does. */
let inMemory: LiveCall[] | null = null;

/** Forget what this page load holds, as a fresh page does. */
export function resetLiveCallsForTests(): void {
  inMemory = null;
}

function liveCall(value: unknown, now: number): LiveCall | null {
  const call = fields(value);
  if (
    !call ||
    !isId(call.event_id) ||
    (call.side !== "home" && call.side !== "away") ||
    !isName(call.name) ||
    !isName(call.other) ||
    !isChance(call.percent_display) ||
    !isTime(call.starts_at) ||
    !isTime(call.called_at) ||
    typeof call.day !== "string" ||
    !ISO_DAY.test(call.day)
  ) {
    return null;
  }
  const age = now - Date.parse(call.called_at);
  if (age > KEPT_MS || age < -DAY_MS) return null;
  const { event_id, side, name, other, percent_display, starts_at, day, called_at, told } = call;
  return {
    event_id, side, name, other, percent_display, starts_at, day, called_at,
    ...(typeof told === "string" && ISO_DAY.test(told) ? { told } : {}),
  };
}

/** The calls made in this browser in the last seven days, newest first. */
export function readLiveCalls(now: number = Date.now()): LiveCall[] {
  let calls: unknown = inMemory;
  if (!inMemory) {
    try {
      const kept = fields(JSON.parse(window.localStorage.getItem(LIVE_CALL_STORE) ?? "null"));
      calls = kept?.v === VERSION ? kept.calls : null;
    } catch {
      return [];
    }
  }
  if (!Array.isArray(calls)) return [];
  const days = new Set<string>();
  return calls
    .map((call) => liveCall(call, now))
    .filter((call): call is LiveCall => call !== null)
    .sort((a, b) => b.day.localeCompare(a.day))
    .filter((call) => !days.has(call.day) && days.add(call.day))
    .slice(0, MOST_KEPT);
}

export function liveCallOn(day: string, now: number = Date.now()): LiveCall | null {
  return readLiveCalls(now).find((call) => call.day === day) ?? null;
}

function keepLiveCalls(calls: LiveCall[]): void {
  try {
    window.localStorage.setItem(LIVE_CALL_STORE, JSON.stringify({ v: VERSION, calls }));
    inMemory = null;
  } catch {
    inMemory = calls;
  }
}

/** A call can be changed until its game starts. */
export function changeable(call: Pick<LiveCall, "starts_at">, now: number = Date.now()): boolean {
  return Date.parse(call.starts_at) > now;
}

/**
 * Keeps the day's one call, in place of an earlier one that can still be changed. Null, with nothing
 * kept, when this game or the one already called has started.
 */
export function makeLiveCall(game: TonightGame, side: CallSide, day: string, now: number = Date.now()): LiveCall | null {
  const before = liveCallOn(day, now);
  if (!changeable(game, now) || (before && !changeable(before, now))) return null;
  const call: LiveCall = {
    event_id: game.event_id,
    side,
    name: game[side].name,
    other: game[side === "home" ? "away" : "home"].name,
    percent_display: game[side].display,
    starts_at: game.starts_at,
    day,
    called_at: new Date(now).toISOString(),
  };
  keepLiveCalls([call, ...readLiveCalls(now).filter((one) => one.day !== day)].slice(0, MOST_KEPT));
  return call;
}

/**
 * Notes that the result of a game they called has been on the screen. Only a result counts: a game
 * that is on, put off or unread has still to be told. A game called on two days has one result.
 */
export function markCallTold(eventId: number, now: number = Date.now()): void {
  const calls = readLiveCalls(now);
  if (!calls.some((call) => call.event_id === eventId && !call.told)) return;
  const told = pacificTodayPackId(new Date(now));
  keepLiveCalls(calls.map((call) => (call.event_id === eventId && !call.told ? { ...call, told } : call)));
}

/**
 * The calls to tell a returning player about, newest first. Today's own is one once its game has
 * started, and only its result is news. Every call is told until its result has been on a screen,
 * and then for the rest of that day. A game called on two days is told once, by the later call.
 */
export function callsToTell(today: string, now: number = Date.now()): LiveCall[] {
  return readLiveCalls(now)
    .filter((call) => (call.day === today ? !changeable(call, now) : call.day < today))
    .filter((call) => !call.told || call.told === today)
    .filter((call, i, calls) => calls.findIndex((one) => one.event_id === call.event_id) === i);
}

// --- which three games ------------------------------------------------------------------------

/** Last words of team names that say nothing about the team on their own. */
const COMMON_ENDINGS = new Set(["City", "State", "Tech", "United", "College", "University"]);

/** The words with one space round each, so that a name is found only whole. */
const words = (text: string) => ` ${text.replace(/[^\p{L}\p{N}]+/gu, " ").trim()} `;

function cardWords(card: PackCard): string {
  const options = card.kind === "versus" || card.kind === "leader" ? card.options.flatMap((option) => [option.label, option.short]) : [];
  return words([card.topic, card.prompt, card.sub ?? "", card.short, card.context, ...options].join(" | "));
}

function namesTeam(text: string, team: string): boolean {
  if (text.includes(words(team))) return true;
  const last = team.trim().split(/\s+/).pop() ?? "";
  return last.length >= 4 && !COMMON_ENDINGS.has(last) && text.includes(words(last));
}

const teamsOf = (game: TonightGame) => [game.home.name, game.away.name].sort().join("\n");

/**
 * Up to three games: first those with a team on a card this player answered, then those in a league
 * named on one, then the rest, each in the server's order. Two games between the same teams would
 * read as one game shown twice, so only the first is offered. A game they have called and can still
 * change, `called`, comes before them all, so that it is never missing from the three.
 */
export function pickForPlayer(
  games: readonly TonightGame[],
  pack: GamePack,
  guesses: readonly (number | null)[],
  called: number | null = null,
): TonightGame[] {
  const answered = pack.cards.filter((_, i) => typeof guesses[i] === "number").map(cardWords);
  const rank = (game: TonightGame) => {
    if (game.event_id === called) return -1;
    if (answered.some((text) => namesTeam(text, game.home.name) || namesTeam(text, game.away.name))) return 0;
    const league = game.sport_name;
    return league && answered.some((text) => text.includes(words(league))) ? 1 : 2;
  };
  const teams = new Set<string>();
  return games
    .map((game) => ({ game, place: rank(game) }))
    .sort((a, b) => a.place - b.place)
    .map(({ game }) => game)
    .filter((game) => !teams.has(teamsOf(game)) && teams.add(teamsOf(game)))
    .slice(0, MOST_OFFERED);
}

// --- the words --------------------------------------------------------------------------------

/** Days from `now` to `at` on the reader's own calendar. */
function daysAhead(at: Date, now: number): number {
  const today = new Date(now);
  const midnight = (date: Date) => Date.UTC(date.getFullYear(), date.getMonth(), date.getDate());
  return Math.round((midnight(at) - midnight(today)) / DAY_MS);
}

/** "7:30 PM PT" today, "tomorrow 7:30 PM PT", then "Sat 7:30 PM PT". */
export function startWords(startsAt: string, now: number = Date.now()): string {
  const at = new Date(startsAt);
  // Held on one line: "7:30" at the end of a line and "PM PT" on the next reads as two things.
  const clock = withReaderZone(at.toLocaleTimeString("en-US", { hour: "numeric", minute: "2-digit" }), at).replace(/\s/g, "\u00a0");
  const days = daysAhead(at, now);
  if (days === 0) return clock;
  if (days === 1) return `tomorrow ${clock}`;
  const day: Intl.DateTimeFormatOptions = days > 1 && days < 7 ? { weekday: "short" } : { month: "short", day: "numeric" };
  return `${at.toLocaleDateString("en-US", day)} ${clock}`;
}

/** When the offered games are played, said only where it is true of every one. */
export function offerWords(games: readonly TonightGame[], now: number = Date.now()): { heading: string; line: string } {
  const starts = games.map((game) => new Date(game.starts_at));
  const tonight = starts.every((at) => daysAhead(at, now) === 0 && at.getHours() >= EVENING_HOUR);
  const tomorrow = starts.every((at) => daysAhead(at, now) === 1);
  return {
    heading: `Put 1 live call on ${tonight ? "tonight" : tomorrow ? "tomorrow" : "a game"}`,
    line: `Tap who you think wins. Come back ${tonight ? "tomorrow" : "after the game"} to see how you did.`,
  };
}

/**
 * A team's name without what two schedules may write differently: accents, capitals, stops and
 * spaces. The server folds names the same way.
 */
const teamKey = (name: string | undefined) =>
  (name ?? "").normalize("NFKD").replace(/\p{M}/gu, "").toLowerCase().replace(/[^\p{L}\p{N}]+/gu, "");

/**
 * The side that the called team is on now. A better schedule can correct home and away after the
 * call, on the same game, so the side that was kept says nothing about the game as it stands. Null
 * unless the game is between the same two teams: with one of them gone, it may be another game.
 */
export function calledSide(
  call: Pick<LiveCall, "name" | "other">,
  game: { home: { name: string } | null; away: { name: string } | null },
): CallSide | null {
  const [called, other, home, away] = [call.name, call.other, game.home?.name, game.away?.name].map(teamKey);
  if (!called || !other || called === other) return null;
  if (called === home && other === away) return "home";
  return called === away && other === home ? "away" : null;
}

/** A name at the end of a sentence. Some already end with a full stop. */
export const endWith = (name: string) => (name.endsWith(".") ? name : `${name}.`);

/**
 * What came of a call, as the sentence after its name. `named` names the team again, for a place
 * where both teams come before it and "they" could be either. Null when nobody can say, which
 * includes a game that is not certainly the one they called.
 */
export function callOutcome(
  call: LiveCall,
  state: LiveCallState | null,
  now: number = Date.now(),
  named = false,
): string | null {
  const side = state && calledSide(call, state);
  if (!state || !side) return null;
  switch (state.status) {
    case "settled":
      if (state.winner === "draw") return "It ended in a draw.";
      if (state.winner !== side) return `${call.other} won.`;
      return named ? `${call.name} won.` : "They won.";
    case "live": {
      const chance = state[side]?.display;
      if (!chance) return "The game is on.";
      return named ? `${call.name} now ${chance}.` : `Now ${chance}.`;
    }
    case "scheduled":
      return state.starts_at ? `Starts ${startWords(state.starts_at, now)}.` : "It has no start time yet.";
    default:
      return null;
  }
}

/**
 * The two teams as the site names a game: the visitors first. As they were when called, where
 * `state` can't say.
 */
export function matchup(call: LiveCall, state: LiveCallState | null): string {
  const side = (state && calledSide(call, state)) ?? call.side;
  return side === "away" ? `${call.name} vs ${call.other}` : `${call.other} vs ${call.name}`;
}
