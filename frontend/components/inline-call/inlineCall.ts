// One reader's own chance on a page that already prints Bain Luck's (#15273): the words that
// compare the two, and the small record that brings the call back after a reload. Browser storage
// only. Nothing here sends anything, and nothing here grades anyone.

import { isPaidAdLink } from "@/lib/guess/adLink";
import { getCurrentDailyFunnelAttribution } from "@/lib/guess/dailyFunnelAttribution";
import { hasPlayedTodayGame } from "@/lib/guess/storage";
import { countOf } from "@/lib/plural";
import { ABOVE_NINETY_NINE_PERCENT, BELOW_ONE_PERCENT } from "@/lib/probabilityDisplay";

/** What a tap can say. Five, so they fit across the narrowest phone. */
export const INLINE_CALL_CHANCES = [10, 30, 50, 70, 90] as const;

/** Straight to the cards. The tag counts arrivals; with no `utm_medium` it is never read as a paid ad's link. */
export const INLINE_CALL_PLAY_HREF = "/guess?from=start&utm_content=inline_call";

/**
 * The way on from an answer. Someone who has played today gets the start page's words and address for
 * that. A visit that came from a paid ad keeps the ad for its later steps: a tag of our own here would
 * replace the ad's. Reads this browser, so call it only once there is an answer to show.
 */
export function inlineCallWayIn(): { href: string; words: string } {
  if (hasPlayedTodayGame()) return { href: "/guess?view=today", words: "See today's game" };
  const visit = new URLSearchParams({ ...getCurrentDailyFunnelAttribution() });
  return { href: isPaidAdLink(visit) ? "/guess?from=start" : INLINE_CALL_PLAY_HREF, words: "Play today's 5 cards" };
}

export type InlineCallKind = "event" | "futures";

export interface InlineCall {
  kind: InlineCallKind;
  id: number;
  /** Whose chance it is. A page that later asks about someone else doesn't bring this call back. */
  subject: string;
  /** What the reader said, a whole percent. */
  said: number;
  /** Bain Luck's whole percent at the tap, and the way the page printed it then. */
  percent: number;
  printed: string;
}

const SLOT = "bainluck_inline_call_v1";
const KEPT = 20;
const CLOSE_POINTS = 2;

/** `<1%` and `>99%` are not whole points, so a gap from them has a direction and no size. */
export function isOpenEnded(printed: string): boolean {
  return printed === BELOW_ONE_PERCENT || printed === ABOVE_NINETY_NINE_PERCENT;
}

/**
 * What is said of a call, as three sentences: the reader's, Bain Luck's, and how far apart. `moved`
 * is true once the page prints another number than the one the call was compared with, so that the
 * older number is never stated as today's.
 */
export function inlineCallLines(call: InlineCall, moved: boolean): [string, string, string] {
  const yours = `You said ${call.said}%.`;
  const ours = moved ? `Bain Luck said ${call.printed} then.` : `Bain Luck says ${call.printed}.`;
  const gap = call.said - call.percent;
  if (gap === 0) return [yours, ours, `You and Bain Luck ${moved ? "agreed" : "agree"}.`];
  const you = moved ? "You were" : "You're";
  const way = `${gap > 0 ? "higher" : "lower"} on ${call.subject}.`;
  if (isOpenEnded(call.printed)) return [yours, ours, `${you} ${way}`];
  const points = Math.abs(gap);
  const close = points <= CLOSE_POINTS ? "Close to the same. " : "";
  return [yours, ours, `${close}${you} ${countOf(points, "point", "points")} ${way}`];
}

function isInlineCall(value: unknown): value is InlineCall {
  if (typeof value !== "object" || value === null) return false;
  const call = value as Record<string, unknown>;
  const { percent } = call;
  return (
    (call.kind === "event" || call.kind === "futures") &&
    typeof call.id === "number" && Number.isInteger(call.id) && call.id > 0 &&
    typeof call.subject === "string" && call.subject !== "" &&
    INLINE_CALL_CHANCES.some((chance) => chance === call.said) &&
    typeof percent === "number" && Number.isInteger(percent) && percent >= 0 && percent <= 100 &&
    (call.printed === `${percent}%` ||
      (percent <= 1 && call.printed === BELOW_ONE_PERCENT) ||
      (percent >= 99 && call.printed === ABOVE_NINETY_NINE_PERCENT))
  );
}

/** Newest first. Anything that isn't a whole, sensible call is left out. */
function readCalls(): InlineCall[] {
  try {
    const stored: unknown = JSON.parse(window.localStorage.getItem(SLOT) ?? "[]");
    return Array.isArray(stored) ? stored.filter(isInlineCall).slice(0, KEPT) : [];
  } catch {
    return [];
  }
}

export function loadInlineCall(kind: InlineCallKind, id: number, subject: string): InlineCall | null {
  return readCalls().find((call) => call.kind === kind && call.id === id && call.subject === subject) ?? null;
}

/** One call per page, the newest 20. Where storage is blocked the call lasts as long as the page does. */
export function saveInlineCall(call: InlineCall): void {
  const others = readCalls().filter((old) => old.kind !== call.kind || old.id !== call.id);
  try {
    window.localStorage.setItem(SLOT, JSON.stringify([call, ...others].slice(0, KEPT)));
  } catch {
    // Blocked or full: the page still holds it.
  }
}
