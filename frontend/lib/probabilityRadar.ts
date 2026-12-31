// Your Probability Radar & Taste Profile (#16662).
//
// Every number and every sentence here is worked out by the server from the
// signed-in person's own picks (`backend/app/utils/probability_radar.py`). This
// file only fetches and names them: the page never computes a number of its own,
// so the website and the app can never disagree about one.

import { API_URL } from "./api";
import { ABOVE_NINETY_NINE_PERCENT, BELOW_ONE_PERCENT } from "./probabilityDisplay";

export interface RadarAccuracyRow {
  picks: number;
  percent: number;
  /** Points above (or below) the 50% a random guess gets. */
  vs_luck: number;
  /** False while there are too few picks to call this a strength. */
  enough: boolean;
}

export interface RadarTopicAccuracy extends RadarAccuracyRow {
  key: string;
  label: string;
}

export interface RadarBiasBucket {
  key: string;
  label: string;
  range: string;
  picks: number;
  /** Guess minus the world's number, in whole points. */
  points: number;
  lean: "high" | "low" | "close";
  enough: boolean;
}

export interface RadarTasteTopic {
  key: string;
  label: string;
  cards: number;
  fun: number;
  percent: number;
  enough: boolean;
}

/** One bar beside the takeaway: "You 75% right". Null is a number nobody has yet. */
export interface RadarBar {
  label: string;
  percent: number | null;
  word: string;
}

/** What an edition says first: one short sentence, and the bars that show it. */
export interface RadarTakeaway {
  title: string;
  bars: RadarBar[];
  /** What it rests on: "From 12 guesses." Empty when there is nothing yet. */
  basis: string;
}

/** One specific thing somebody is good at, or keeps missing, with the count behind it. */
export interface RadarEdge {
  key: string;
  label: string;
  /** The claim with its count: "Right on 7 of 8". */
  line: string;
  picks: number;
}

export interface RadarEdition {
  number: number;
  unlocked_at: string;
  /** The most specific thing to say. Null for a sparse account. Read it with `leadOf`. */
  lead?: RadarTakeaway | null;
  /** Best first. Read these two with `edgesOf`. */
  specific_edges?: RadarEdge[];
  blind_spots?: RadarEdge[];
  /** Not sent by a server from before the plain-words card. Read it with `takeawayOf`. */
  takeaway?: RadarTakeaway;
  scout: { text: string; written_by: "model" | "plain" };
  accuracy: { overall: RadarAccuracyRow | null; topics: RadarTopicAccuracy[] };
  bias: RadarBiasBucket[];
  taste: { pairs: number; cards: number; percent: number | null; topics: RadarTasteTopic[] };
  delta_line: string | null;
  /** What this person had played and graded when the edition was made. */
  counts: { game_rounds: number; daily_rounds: number; game_picks: number; graded_pairs: number };
}

export interface RadarStep {
  kind: "grade" | "daily" | "game";
  left: number;
  /** The words on its button: "Grade 2 more pairs". An older server sends none. */
  button?: string;
  href: string;
}

export interface RadarProgress {
  /** The edition this bar is filling. */
  edition: number;
  earned: boolean;
  percent: number;
  /** The one to do next comes first. */
  steps: RadarStep[];
  /** What is left on the bar: "2 pairs to go". An older server sends none. */
  count?: string;
  /** The rule behind the bar, the same on every page that shows it. */
  line: string;
}

export interface RadarWheelhouseMarket {
  market_id: number;
  title: string;
  /** The leading answer, or null for a Yes-or-No market (then `percent` is Yes). */
  answer: string | null;
  percent: number;
  topic_label: string;
  href: string;
  /** One sentence on why this person is shown it. Read the picks with `picksOf`. */
  why?: string;
}

export interface ProbabilityRadar {
  edition: RadarEdition | null;
  progress: RadarProgress;
  /** True when the page should ask the server to add an earned edition or its report. */
  refresh: boolean;
  wheelhouse: RadarWheelhouseMarket[];
}

export class RadarError extends Error {
  constructor(
    public readonly status: number,
    message: string,
  ) {
    super(message);
    this.name = "RadarError";
  }
}

export const RADAR_LOAD_FAILED = "Could not load your radar. Try again in a minute.";

async function ask(path: string, method: "GET" | "POST", token: string, signal?: AbortSignal): Promise<ProbabilityRadar> {
  let res: Response;
  try {
    res = await fetch(`${API_URL}${path}`, {
      method,
      cache: "no-store",
      headers: { Authorization: `Bearer ${token}` },
      signal,
    });
  } catch (err) {
    if (err instanceof DOMException && err.name === "AbortError") throw err;
    throw new RadarError(0, RADAR_LOAD_FAILED);
  }
  if (!res.ok) throw new RadarError(res.status, RADAR_LOAD_FAILED);
  let body: unknown;
  try {
    body = await res.json();
  } catch {
    throw new RadarError(res.status, RADAR_LOAD_FAILED);
  }
  // A reply that is not a radar (an older server, a stand-in, a proxy's page) is a
  // failed read. It is never handed on to be drawn: the page it sits on must stand.
  if (!isRadar(body)) throw new RadarError(res.status, RADAR_LOAD_FAILED);
  return body;
}

const isObject = (value: unknown): value is Record<string, unknown> =>
  typeof value === "object" && value !== null && !Array.isArray(value);

/** Enough of the shape that every part the pages draw is there. */
export function isRadar(body: unknown): body is ProbabilityRadar {
  if (!isObject(body)) return false;
  const { progress, edition, wheelhouse } = body;
  if (!isObject(progress) || !Array.isArray(wheelhouse)) return false;
  if (typeof progress.edition !== "number" || typeof progress.percent !== "number") return false;
  if (typeof progress.line !== "string" || !Array.isArray(progress.steps)) return false;
  if (edition === null) return true;
  if (!isObject(edition) || typeof edition.number !== "number") return false;
  const { scout, accuracy, taste, counts } = edition;
  return (
    isObject(scout) &&
    typeof scout.text === "string" &&
    isObject(accuracy) &&
    Array.isArray(accuracy.topics) &&
    Array.isArray(edition.bias) &&
    isObject(taste) &&
    Array.isArray(taste.topics) &&
    isObject(counts)
  );
}

/**
 * The edition's takeaway. The website and the server go live minutes apart, and a server
 * from before the plain-words card sends none: its report leads then, with no bars.
 */
export function takeawayOf(edition: RadarEdition): RadarTakeaway {
  const sent: unknown = edition.takeaway;
  if (isObject(sent) && typeof sent.title === "string" && Array.isArray(sent.bars)) return edition.takeaway!;
  return { title: edition.scout.text, bars: [], basis: "" };
}

// The parts below are newer than some servers that answer this page. Each is read by a
// small reader that takes a missing or misshapen one as not sent, and never throws.

const text = (value: unknown): string => (typeof value === "string" ? value.trim() : "");
const list = (value: unknown): Record<string, unknown>[] => (Array.isArray(value) ? value.filter(isObject) : []);
const isCount = (value: unknown): value is number => typeof value === "number" && Number.isFinite(value);
const isPercent = (value: unknown): value is number => isCount(value) && value >= 0 && value <= 100;

/** The first of each: a server that sends one twice has not found two. */
const firstOfEach = <T>(items: T[], name: (item: T) => string): T[] =>
  items.filter((item, at) => items.findIndex((other) => name(other) === name(item)) === at);

const isBar = (bar: RadarBar): boolean =>
  isObject(bar) && text(bar.label) !== "" && typeof bar.word === "string" && (bar.percent === null || isPercent(bar.percent));

/**
 * What the card says first: the server's most specific sentence, or else the takeaway.
 * A lead that does not say what it rests on is not shown.
 */
export function leadOf(edition: RadarEdition): RadarTakeaway {
  const sent = edition.lead;
  const whole = isObject(sent) && text(sent.title) && text(sent.basis) && Array.isArray(sent.bars) && sent.bars.every(isBar);
  if (!sent || !whole) return takeawayOf(edition);
  return { ...sent, bars: sent.bars.map((bar) => ({ ...bar, percent: bar.percent === null ? null : Math.round(bar.percent) })) };
}

/** Fewer guesses than this say nothing about anybody. The server holds the same line. */
const FEWEST_PICKS = 5;

const edgesIn = (sent: unknown, most: number): RadarEdge[] => {
  const edges = list(sent)
    .map((edge) => ({
      key: text(edge.key) || text(edge.label),
      label: text(edge.label),
      line: text(edge.line),
      picks: isCount(edge.picks) ? edge.picks : 0,
    }))
    .filter((edge) => edge.label && edge.line && edge.picks >= FEWEST_PICKS);
  return firstOfEach(edges, (edge) => edge.key).slice(0, most);
};

/** What this person is good at and what they keep missing. Never one without its count. */
export function edgesOf(edition: RadarEdition): { strengths: RadarEdge[]; blindSpots: RadarEdge[] } {
  return { strengths: edgesIn(edition.specific_edges, 3), blindSpots: edgesIn(edition.blind_spots, 2) };
}

/** A market on somebody's radar, ready to draw. */
export interface RadarPick {
  title: string;
  answer: string | null;
  percent: number;
  /** Null from a server that does not say why. */
  why: string | null;
  href: string;
}

/** A pick only ever leads to a market's own page. */
const MARKET_PAGE = /^\/futures\/\d+$/;

/** The open markets picked for this person, in the server's order. */
export function picksOf(radar: ProbabilityRadar): RadarPick[] {
  const picks = list(radar.wheelhouse).flatMap((market) => {
    const [title, href, answer] = [text(market.title), text(market.href), text(market.answer) || null];
    if (!title || !MARKET_PAGE.test(href) || !isPercent(market.percent)) return [];
    // Null means a Yes-or-No market. An answer that cannot be read does not: its number
    // would be shown as the chance of yes, and it is the chance of something else.
    if (answer === null && market.answer !== null) return [];
    return [{ title, answer, percent: market.percent, why: text(market.why) || null, href }];
  });
  return firstOfEach(picks, (pick) => pick.href).slice(0, 3);
}

/** An open market's chance. Nothing still open is certain, so it never reads 0% or 100%. */
export function openChance(percent: number): string {
  const whole = Math.round(percent);
  if (whole >= 100) return ABOVE_NINETY_NINE_PERCENT;
  if (whole <= 0) return BELOW_ONE_PERCENT;
  return `${whole}%`;
}

/**
 * How much room a closed card takes: with no picks, with picks, or with picks and the
 * strengths or blind spots as well.
 */
export type RadarRoom = "small" | "picks" | "full";

export function roomOf(radar: ProbabilityRadar): RadarRoom {
  if (picksOf(radar).length === 0) return "small";
  const { strengths, blindSpots } = radar.edition ? edgesOf(radar.edition) : { strengths: [], blindSpots: [] };
  return strengths.length + blindSpots.length > 0 ? "full" : "picks";
}

const LAST_ROOM = "bainluck_radar_room";

/** The room the last radar took in this browser, so the wait for the next can take the same. */
export function lastRoom(): RadarRoom {
  try {
    const kept = window.localStorage.getItem(LAST_ROOM);
    return kept === "picks" || kept === "full" ? kept : "small";
  } catch {
    return "small";
  }
}

export function rememberRoom(room: RadarRoom): void {
  try {
    window.localStorage.setItem(LAST_ROOM, room);
  } catch {
    // Storage is off: the wait takes the smallest room.
  }
}

/** What a card says before there is an edition: the same bars, with nothing on yours yet. */
export const NO_EDITION_YET: RadarTakeaway = {
  title: "Can you beat a coin flip?",
  bars: [
    { label: "You", percent: null, word: "right" },
    { label: "A coin flip", percent: 50, word: "right" },
  ],
  basis: "This card shows how often your guesses are right, and what you're best at: sports, movies, space, money or odd stuff.",
};

/** Read the radar. Changes nothing on the server. */
export function fetchProbabilityRadar(token: string, signal?: AbortSignal): Promise<ProbabilityRadar> {
  return ask("/api/radar/me", "GET", token, signal);
}

/** Add the edition that has been earned, and its report. Safe to call twice. */
export function refreshProbabilityRadar(token: string, signal?: AbortSignal): Promise<ProbabilityRadar> {
  return ask("/api/radar/me/refresh", "POST", token, signal);
}

const points = (size: number) => `${size} ${size === 1 ? "point" : "points"}`;

/** What a topic's number says beside a coin flip: "25 points ahead of a coin flip". */
export function coinWords(vsLuck: number): string {
  if (vsLuck === 0) return "Even with a coin flip";
  return `${points(Math.abs(vsLuck))} ${vsLuck > 0 ? "ahead of" : "behind"} a coin flip`;
}

/** What a lean says: "14 points too high", or "About right" when it is close. */
export function leanWords(bucket: Pick<RadarBiasBucket, "points" | "lean">): string {
  if (bucket.lean === "close") return "About right";
  return `${points(Math.abs(bucket.points))} too ${bucket.lean}`;
}

export function countWords(count: number, one: string, many: string): string {
  return `${count} ${count === 1 ? one : many}`;
}
