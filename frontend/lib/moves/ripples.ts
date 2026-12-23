// "Moving now" (#9878): markets whose chance moved sharply and held, with the
// related markets that moved alongside them. The server decides what counts as
// a move; this file only reads its answer and words it.
//
// The types live here, not in lib/types.ts, because four open PRs edit that
// file. They move there once those land.

import { API_URL } from "@/lib/api";

export type RippleTag = "Surging" | "Plunging" | "Reversing";
export type RippleLink = "event" | "team" | "subject" | "league";

export interface RippleMove {
  market_id: number;
  outcome_id: number;
  title: string;
  outcome: string;
  before_percent: number;
  now_percent: number;
  /** Signed whole points; always `now_percent - before_percent`. */
  points: number;
  window_hours: number;
  tag: RippleTag;
}

export interface RippleStoryline {
  key: string;
  tag: RippleTag;
  link: RippleLink | null;
  label: string | null;
  lead: RippleMove;
  ripples: RippleMove[];
}

export interface BreakingRipplesResponse {
  storylines: RippleStoryline[];
  generated_at: string;
  considered: { markets: number; outcomes: number; moves: number };
}

const TAGS: ReadonlySet<string> = new Set(["Surging", "Plunging", "Reversing"]);

function isWholePercent(value: unknown): value is number {
  return (
    typeof value === "number" &&
    Number.isInteger(value) &&
    value >= 0 &&
    value <= 100
  );
}

/**
 * A move the strip can print. Anything else is dropped, never repaired: a row
 * whose two numbers and their difference disagree would put a false claim on
 * the page.
 */
export function isRippleMove(value: unknown): value is RippleMove {
  if (typeof value !== "object" || value === null) return false;
  const move = value as Record<string, unknown>;
  return (
    Number.isInteger(move.market_id) &&
    typeof move.title === "string" &&
    move.title.trim().length > 0 &&
    typeof move.outcome === "string" &&
    isWholePercent(move.before_percent) &&
    isWholePercent(move.now_percent) &&
    typeof move.points === "number" &&
    move.points !== 0 &&
    move.points === move.now_percent - move.before_percent &&
    typeof move.window_hours === "number" &&
    Number.isInteger(move.window_hours) &&
    move.window_hours > 0 &&
    typeof move.tag === "string" &&
    TAGS.has(move.tag)
  );
}

/**
 * Read the endpoint's body. A body without a list of storylines is a failed
 * read and throws, so it can never be shown as "nothing is moving".
 */
export function readBreakingRipples(body: unknown): BreakingRipplesResponse {
  if (typeof body !== "object" || body === null) {
    throw new Error("Moving now: the answer was not an object");
  }
  const raw = body as Record<string, unknown>;
  if (!Array.isArray(raw.storylines)) {
    throw new Error("Moving now: the answer has no list of storylines");
  }
  const storylines: RippleStoryline[] = [];
  for (const item of raw.storylines) {
    if (typeof item !== "object" || item === null) continue;
    const story = item as Record<string, unknown>;
    if (!isRippleMove(story.lead)) continue;
    const ripples = Array.isArray(story.ripples)
      ? story.ripples.filter(isRippleMove)
      : [];
    storylines.push({
      key:
        typeof story.key === "string" && story.key
          ? story.key
          : `m${story.lead.market_id}`,
      tag: story.lead.tag,
      link:
        story.link === "event" ||
        story.link === "team" ||
        story.link === "subject" ||
        story.link === "league"
          ? story.link
          : null,
      label:
        typeof story.label === "string" && story.label.trim()
          ? story.label.trim()
          : null,
      lead: story.lead,
      ripples,
    });
  }
  const considered = (raw.considered ?? {}) as Record<string, unknown>;
  const count = (value: unknown) =>
    typeof value === "number" && value >= 0 ? value : 0;
  return {
    storylines,
    generated_at: typeof raw.generated_at === "string" ? raw.generated_at : "",
    considered: {
      markets: count(considered.markets),
      outcomes: count(considered.outcomes),
      moves: count(considered.moves),
    },
  };
}

export async function fetchBreakingRipples(
  limit = 6,
): Promise<BreakingRipplesResponse> {
  const response = await fetch(
    `${API_URL}/api/market-moves/ripples?limit=${limit}`,
  );
  if (!response.ok) {
    throw new Error(`Moving now: the server answered ${response.status}`);
  }
  return readBreakingRipples(await response.json());
}

/** "Last hour", "Last 6 hours", "Last day": the span the two numbers are read across. */
export function spanLabel(windowHours: number): string {
  if (windowHours <= 1) return "Last hour";
  if (windowHours === 24) return "Last day";
  if (windowHours % 24 === 0) return `Last ${windowHours / 24} days`;
  return `Last ${windowHours} hours`;
}

/** "Up 22 points in the last 6 hours". Points are the gap between the two printed numbers. */
export function describeMove(
  move: Pick<RippleMove, "points" | "window_hours">,
): string {
  const size = Math.abs(move.points);
  const direction = move.points > 0 ? "Up" : "Down";
  const span = spanLabel(move.window_hours).toLowerCase();
  return `${direction} ${size} ${size === 1 ? "point" : "points"} in the ${span}`;
}

/** Who or what the chance belongs to in a field. Null for a yes-or-no market. */
export function moveSubject(
  move: Pick<RippleMove, "title" | "outcome">,
): string | null {
  const outcome = move.outcome.trim();
  if (!outcome || /^(yes|no)$/i.test(outcome)) return null;
  return outcome;
}

/** The whole move in one spoken line, for a screen reader. */
export function readMoveAloud(move: RippleMove): string {
  const subject = moveSubject(move);
  const what = subject ? `${move.title}, ${subject}` : move.title;
  return `${what}: ${move.before_percent}% to ${move.now_percent}%. ${describeMove(move)}.`;
}

/**
 * Heading for the fold under a lead. It says what the markets share and that
 * they moved, never why. Markets joined only by league and timing are not
 * called related: that they moved at the same time is all that is known.
 */
export function describeRipples(
  storyline: Pick<RippleStoryline, "ripples" | "label" | "link">,
): string | null {
  const count = storyline.ripples.length;
  if (count === 0) return null;
  const one = count === 1;
  if (storyline.link === "league") {
    const league = storyline.label ? `${storyline.label} ` : "";
    return `${count} other ${league}${one ? "market" : "markets"} moved at the same time`;
  }
  const moved = `${count} related ${one ? "market" : "markets"} also moved`;
  return storyline.label ? `${storyline.label}: ${moved}` : moved;
}
