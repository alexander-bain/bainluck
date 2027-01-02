/**
 * Shows ad visitors different versions of a screen at the same time, and counts each version apart
 * (#15273). A visit draws one version at random and keeps it until its tab closes.
 *
 * What is kept is in `sessionStorage`, so the browser drops it with the tab: the round, the version
 * and which steps were counted. The server only adds to totals for a version and the ad's own tags.
 * Nothing sent says who or which device this is, or what was answered.
 *
 * A test is `card_one_N`, `after_five_N`, `share_N` or `tomorrow_N`; the server refuses any other name.
 * To start a new one, take the next number, so its counts never mix with an earlier one's.
 * To end one, take out its `drawVersion` call and keep the winner's look.
 */

import { isPaidAdLink } from "./adLink";
import { noteFirstDayTomorrow } from "./firstDayGroup";

/**
 * Card 1, for both kinds a day can open on: one question to put above or below 50%, and the more
 * likely of two. a: as it was. b: no small text, bigger answers. c: the ad's own split screen.
 * d (December 30): c with the clover ad's opponent on it.
 *
 * Since January 1 a visit draws only a or c. About one in three of their visitors reached card 5, against
 * one in four of b's and d's. `&look=b` and `&look=d` still show those, and a tab that drew one keeps it.
 */
export const CARD_ONE_TEST = "card_one_1";
export const CARD_ONE_VERSIONS = ["a", "b", "c", "d"] as const;
export const CARD_ONE_DRAWN = ["a", "c"] as const;
export type CardOneVersion = (typeof CARD_ONE_VERSIONS)[number];

/**
 * Card 1's words. a: the full question. b: the card's short name for it, eight words at most, large,
 * with the full question small under it, on a card whose short names fit (`hasShortQuestion`).
 *
 * Ended December 31: about as many answered with either, so everyone keeps the full question. No visit
 * draws it any more. `&words=b` still shows b, for the next idea about card 1's words.
 */
export const CARD_ONE_WORDS_TEST = "card_one_2";
export const CARD_ONE_WORDS_VERSIONS = ["a", "b"] as const;
export type CardOneWordsVersion = (typeof CARD_ONE_WORDS_VERSIONS)[number];

/**
 * A visitor's first card, the ad's own question included, after some seconds with no tap
 * (`useCardOneNudge.ts`). a: as it was. b: the two answers move gently and "Tap your guess" shows.
 * Drawn apart from the looks above, so a visit counts in each on its own.
 */
export const CARD_ONE_NUDGE_TEST = "card_one_3";
export const CARD_ONE_NUDGE_VERSIONS = ["a", "b"] as const;
export type CardOneNudgeVersion = (typeof CARD_ONE_NUDGE_VERSIONS)[number];

/**
 * The clover picks first on card 1 (`useCloverFirst.tsx`). a: as it was. b: a moment after the card
 * comes up, the clover says which answer it picked and asks for theirs. Drawn apart from the looks and
 * the nudge, for the same visitors as the looks.
 */
export const CLOVER_FIRST_TEST = "card_one_4";
export const CLOVER_FIRST_VERSIONS = ["a", "b"] as const;
export type CloverFirstVersion = (typeof CLOVER_FIRST_VERSIONS)[number];

/**
 * Where the five-card score shows. a: on a screen of its own, before card 6. b: in a slim bar above
 * card 6, so the game never stops, and a tap on the bar opens that same screen. `after_five_1` was
 * three buttons on the screen.
 */
export const AFTER_FIVE_TEST = "after_five_2";
export const AFTER_FIVE_VERSIONS = ["a", "b"] as const;
export type AfterFiveVersion = (typeof AFTER_FIVE_VERSIONS)[number];

/**
 * The next rival. a: as it was. b: the five-card score says the crowd is next, the stop after card 10
 * compares the player with everyone's average and names the AI bots, and the results compare the player
 * with them. Drawn apart from the ways on above, so a visit counts in both tests. The two are the same
 * on a day with no average and no bots. `after_five_3` was b without the bots.
 */
export const RIVALS_TEST = "after_five_4";
export const RIVALS_VERSIONS = ["a", "b"] as const;

/** The five-card score. a: as it was. b: it says that the AI bots play the next cards overnight.
 * Drawn only on a browser's first day (`firstDayGroup.ts`), which is what the returns are counted for. */
export const TOMORROW_TEST = "tomorrow_1";
export const TOMORROW_VERSIONS = ["a", "b"] as const;

/**
 * Right after an answer that surprised them (`surprise.ts`), on any of the first five cards.
 * a: "Next card" alone, as it was. b: "Ask a friend" beside it.
 *
 * `share_1` was three invitations on the five-card score. It ended December 31 with none of them sent,
 * and the score screen no longer asks.
 */
export const SURPRISE_SEND_TEST = "share_2";
export const SURPRISE_SEND_VERSIONS = ["a", "b"] as const;
export type SurpriseSendVersion = (typeof SURPRISE_SEND_VERSIONS)[number];

/**
 * After an ad's own question, answered before the day's cards (`AdOpenerCard.tsx`).
 * a: the button for the day's cards alone, as it was. b: one beside it that sends that question.
 */
export const OPENER_SEND_TEST = "share_3";
export const OPENER_SEND_VERSIONS = ["a", "b"] as const;
export type OpenerSendVersion = (typeof OPENER_SEND_VERSIONS)[number];

/**
 * After an answer worth daring a friend with (`dareMoment` in `surprise.ts`), on cards 6 to 15 only.
 * a: "Next card" alone, as it was. b: "Stump a friend on this one" beside it, as for players from no ad.
 * Drawn at the first such answer (`useDailyGame.ts`), so both versions have the same base: `surprise`.
 * To end it, take out that call, and keep b by dropping the version from `DailyCard.tsx` if it won.
 */
export const AD_DARE_TEST = "share_4";
export const AD_DARE_VERSIONS = ["a", "b"] as const;
export type AdDareVersion = (typeof AD_DARE_VERSIONS)[number];

export const VERSIONS_STORE = "bl_guess_versions";

/** The steps a version is compared on. The server refuses any other. */
const COUNTED = new Set([
  "landing",
  "card_1",
  "card_2",
  "card_3",
  "card_4",
  "card_5",
  "five_card_result",
  "five_card_share",
  "card_6",
  "card_10",
  "card_15_finish",
  "surprise",
  "question_share",
  "rival_share",
  "nudge_due",
  "card_1_waited",
]);

/** Steps that only one test counts, so another test's messages never carry them. `share_4` counts the
 *  first two as well, by name (`countVersionStep`'s `onlyFor`), and then `share_2` doesn't.
 *  `question_share` is strictly a pre-score send for `share_2` (`guess_versions.py:14-15`). */
const COUNTED_BY: Record<string, string> = {
  surprise: SURPRISE_SEND_TEST,
  question_share: SURPRISE_SEND_TEST,
  rival_share: OPENER_SEND_TEST,
  nudge_due: CARD_ONE_NUDGE_TEST,
  card_1_waited: CARD_ONE_NUDGE_TEST,
};

interface AdTags {
  utm_source: string;
  utm_content: string;
}

interface Drawn {
  round: string;
  version: string;
  /** Reached, and not sent or refused. */
  owed: string[];
  /** Sent. A step whose answer never came stays here, so a reload can't count it twice. */
  told: string[];
  /** The ad the visit's first step came from. Every later step goes to the same ad. */
  tags?: AdTags;
  /** This tab was shown a version by its link, so nothing more of it counts. */
  out?: boolean;
  /** Not in this test any more that day, and not drawn for it again. What it counted stays counted. */
  left?: boolean;
}

const API_URL = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

let drawn: Record<string, Drawn> | null = null;
const busy = new Set<string>();
/** The round whose first card was answered since the page loaded. A preview counts nothing, so it can't tell from its counts. */
let answered: string | null = null;

/** Forget everything, as a new tab does. */
export function resetVersionsForTests(): void {
  drawn = null;
  busy.clear();
  answered = null;
}

function all(): Record<string, Drawn> {
  if (drawn) return drawn;
  drawn = {};
  try {
    const kept = JSON.parse(window.sessionStorage.getItem(VERSIONS_STORE) ?? "null") as Record<string, Drawn> | null;
    for (const [test, one] of Object.entries(kept ?? {})) {
      if (typeof one?.round === "string" && typeof one.version === "string" && Array.isArray(one.owed) && Array.isArray(one.told)) {
        drawn[test] = one;
      }
    }
  } catch {
    // Nothing readable: this page load keeps its own.
  }
  return drawn;
}

function keep(): void {
  try {
    window.sessionStorage.setItem(VERSIONS_STORE, JSON.stringify(drawn));
  } catch {
    // A browser that keeps nothing still holds its version until the page is reloaded.
  }
}

/**
 * `?look=b` on an ad's link shows one version, for a picture or a check. Card 1's words have their
 * own, `&words=b`, so that each look can be seen with both, and so have the nudge, `&nudge=b`, and the
 * clover that picks first, `&clover=b`.
 */
const ASKED = ["look", "words", "nudge", "clover"] as const;
function asked(name: (typeof ASKED)[number]): string | null {
  const params = new URLSearchParams(window.location.search);
  return isPaidAdLink(params) ? params.get(name) : null;
}

const anyAsked = () => ASKED.some((name) => asked(name) !== null);

/** A tab that has used any of them stops counting for good, also for a version it drew before. */
function isLooking(): boolean {
  const rows = Object.values(all());
  if (anyAsked() && rows.some((one) => !one.out)) {
    for (const one of rows) one.out = true;
    keep();
  }
  return anyAsked() || rows.some((one) => one.out);
}

/** Whether this tab was opened to look at a version. Reads no storage for anyone who isn't in a test. */
export function isPreviewTab(): boolean {
  if (typeof window === "undefined") return false;
  return drawn === null ? anyAsked() : isLooking();
}

/** Picks up what this tab drew before a reload. Only an ad visitor's game reads the tab's storage. */
export function resumeVersions(): void {
  if (typeof window !== "undefined") all();
}

/** Draws this visit's version of a test, once. Call it before the visit's landing is counted. */
export function drawVersion(test: string, versions: readonly string[], round: string): void {
  if (typeof window === "undefined") return;
  const looking = isLooking();
  const mine = all();
  if (mine[test]?.round === round) return;
  mine[test] = { round, version: versions[Math.floor(Math.random() * versions.length)], owed: [], told: [] };
  if (looking) mine[test].out = true;
  keep();
}

/** Keeps this tab out of a test for the day, whether or not it had drawn a version of it. `shown` is what it sees from then on. */
export function leaveTest(test: string, round: string, shown?: string): void {
  if (typeof window === "undefined") return;
  const mine = all();
  const before = mine[test]?.round === round ? mine[test] : { round, version: "a", owed: [], told: [] };
  mine[test] = { ...before, version: shown ?? before.version, left: true };
  keep();
}

/**
 * For someone an ad promised the AI bots to: the rivals, and the five-card score on its own screen, where
 * the bots are named. Without the line about the next cards, which would name them a second time. Such a
 * game counts in none of the three tests.
 */
export function showPromisedBots(round: string): void {
  leaveTest(RIVALS_TEST, round, "b");
  leaveTest(AFTER_FIVE_TEST, round, "a");
  leaveTest(TOMORROW_TEST, round, "a");
}

/** Whether `showPromisedBots` was called for this day in this tab. */
export function hasPromisedBots(round: string): boolean {
  if (typeof window === "undefined") return false;
  const mine = all()[RIVALS_TEST];
  return mine?.round === round && mine.left === true && mine.version === "b";
}

/** The version to show. Anyone who isn't in the test sees `a`, the screen as it was. */
export function versionOf<V extends string>(test: string, versions: readonly V[], round: string): V | "a" {
  if (typeof window === "undefined") return "a";
  const mine = all()[test];
  const name =
    test === CARD_ONE_WORDS_TEST ? "words" : test === CARD_ONE_NUDGE_TEST ? "nudge" : test === CLOVER_FIRST_TEST ? "clover" : "look";
  const version = asked(name) ?? (mine?.round === round ? mine.version : "a");
  return versions.find((one) => one === version) ?? "a";
}

/** The version this visit drew, if it counts. Null for one that was shown a version by its link. */
export function countedVersion(test: string, round: string): string | null {
  const mine = all()[test];
  return mine?.round === round && !mine.out && !mine.left ? mine.version : null;
}

export const cardOneVersion = (round: string): CardOneVersion => versionOf(CARD_ONE_TEST, CARD_ONE_VERSIONS, round);
export const cardOneWords = (round: string): CardOneWordsVersion =>
  versionOf(CARD_ONE_WORDS_TEST, CARD_ONE_WORDS_VERSIONS, round);
export const cloverFirst = (round: string): CloverFirstVersion => versionOf(CLOVER_FIRST_TEST, CLOVER_FIRST_VERSIONS, round);
const counted = (one: Drawn, step: string): boolean => one.told.includes(step) || one.owed.includes(step);

/** Null for anyone who isn't in the test, and once this visit has answered its first card. */
export function cardOneNudge(round: string): CardOneNudgeVersion | null {
  if (typeof window === "undefined") return null;
  const mine = all()[CARD_ONE_NUDGE_TEST];
  if (mine?.round !== round || mine.left || answered === round || counted(mine, "card_1")) return null;
  return versionOf(CARD_ONE_NUDGE_TEST, CARD_ONE_NUDGE_VERSIONS, round);
}
export const adDareVersion = (round: string): AdDareVersion => versionOf(AD_DARE_TEST, AD_DARE_VERSIONS, round);
export const surpriseSendVersion = (round: string): SurpriseSendVersion =>
  versionOf(SURPRISE_SEND_TEST, SURPRISE_SEND_VERSIONS, round);
export const openerSendVersion = (round: string): OpenerSendVersion =>
  versionOf(OPENER_SEND_TEST, OPENER_SEND_VERSIONS, round);
export const afterFiveVersion = (round: string): AfterFiveVersion => versionOf(AFTER_FIVE_TEST, AFTER_FIVE_VERSIONS, round);

/**
 * Counts a step for every test this visit is in, once a visit, reloads included. The visit keeps the
 * version and the ad it began with, whatever link this tab opens next, so that every answer has its
 * own landing in the same row. With `onlyFor`, that one test alone counts it.
 */
export function countVersionStep(step: string, round: string, tags: AdTags, onlyFor?: string): void {
  if (step === "card_1") answered = round;
  // Nothing drawn or picked up: not an ad visitor's game, so the tab's storage isn't touched.
  if (drawn === null || !COUNTED.has(step) || isLooking()) return;
  const only = onlyFor ?? COUNTED_BY[step];
  const today = Object.entries(all()).filter(([, one]) => one.round === round);
  const rows = today.filter(([test]) => !only || only === test);
  // From any test of the visit: one drawn in the middle of the game has no step of its own yet.
  const first = today.find(([, one]) => one.tags)?.[1].tags ?? {
    utm_source: tags.utm_source,
    utm_content: tags.utm_content,
  };
  for (const [test, one] of rows) {
    if (one.left || counted(one, step)) continue;
    // `share_2.question_share` is strictly a pre-score send (`guess_versions.py:14-15`).
    if (test === SURPRISE_SEND_TEST && step === "question_share" && counted(one, "card_15_finish")) continue;
    one.tags ??= first;
    one.owed.push(step);
    keep();
    tell(test, one);
  }
  // Answered after the nudge's wait, in either version. Set against `nudge_due`, it is the share of the
  // people who were still there that answered; `card_1` also holds those who answered in time.
  const nudge = all()[CARD_ONE_NUDGE_TEST];
  if (step === "card_1" && nudge?.round === round && counted(nudge, "nudge_due")) countVersionStep("card_1_waited", round, tags);
}

function tell(test: string, one: Drawn): void {
  if (busy.has(test) || one.owed.length === 0 || typeof fetch !== "function") return;
  const steps = one.owed;
  busy.add(test);
  // Written down as sent before the answer comes, in case the page is reloaded in between.
  one.owed = [];
  one.told.push(...steps);
  keep();
  const settle = (nothingStored: boolean) => {
    busy.delete(test);
    // The next day's return is set against this score, so it says which one only while the score counts.
    if (test === TOMORROW_TEST && steps.includes("five_card_result")) {
      noteFirstDayTomorrow(one.round, nothingStored ? null : one.version);
    }
    if (nothingStored) {
      // A refused step goes out again with the next one. After any other failure it may have been
      // stored, so it isn't sent twice. Both happen to every version alike.
      one.told = one.told.filter((step) => !steps.includes(step));
      one.owed = [...steps, ...one.owed];
      keep();
      return;
    }
    tell(test, one);
  };
  try {
    Promise.resolve(
      fetch(`${API_URL}/api/guess/versions/step`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          test,
          version: one.version,
          steps,
          ...one.tags,
        }),
        keepalive: true,
        credentials: "omit",
      }),
    ).then(
      (response) => settle(response?.status >= 400 && response.status < 500),
      () => settle(false),
    );
  } catch {
    settle(true);
  }
}
