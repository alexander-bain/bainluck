/**
 * Which players come back the next day, by the link they first came from and how far they got
 * on that first day (#15273). The odds of one player coming back are the rate of their group.
 *
 * The browser does the remembering, as it already does for its first-open day (569: A). It keeps
 * the first day, that link's own tags and how far this browser got, and works out by itself whether
 * it came back the next day. The server only ever adds to totals (608: A). Nothing sent says who or
 * which device this is, which cards came up or what was answered.
 *
 * One message carries everything the server hasn't confirmed yet, and the server stores all of it
 * or none. So a refused save can't leave a browser counted at card 5 but not at card 1: the next
 * message brings both. If the browser can't tell whether a message was stored, it asks again and
 * says it is unsure, so the totals show how many may have been counted twice.
 *
 * Only a browser opening the game for the first time gets a group. One that played before this
 * shipped, or that can't keep anything, is in none, so it is left out of both halves of a rate.
 */

import { diffPacificDays, FIRST_OPEN_PREFIX, pacificTodayString, resolveWebFunnelCampaign } from "../funnelCount";
import { isPaidAdLink } from "./adLink";
import {
  captureDailyFunnelAttribution,
  getCurrentDailyFunnelAttribution,
  type DailyFunnelUtmTags,
} from "./dailyFunnelAttribution";

export const FIRST_DAY_GROUP_STORE = "bl_guess_first_day_group";

/** How far a browser got on its first day, in order. */
const STAGES = ["visit", "card_1", "card_5", "finish"] as const;
export type FirstDayStage = (typeof STAGES)[number];

interface FirstDayGroup {
  day: string;
  tags: DailyFunnelUtmTags;
  reached: FirstDayStage;
  /** The furthest stage the server has confirmed. */
  told: FirstDayStage | null;
  /** It opened the game again the next day, and the server hasn't confirmed that yet. */
  returned?: boolean;
  /** That return opened on a paid ad's link: a new tap on an ad, or the ad's page reopened. */
  returnedByAd?: boolean;
  /** Which stop after card 10 it had: with the line about the next game (b) or without (a). Sent only with a return. */
  tomorrow?: "a" | "b";
  /** A message went out and no answer has come. */
  asking?: boolean;
  /** An earlier message may have been stored, so what is sent next may already be counted. */
  unsure?: boolean;
}

const API_URL = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";
/** The server takes a first day until two days after it. */
const LAST_DAY_ON = 2;
const RETRY_MS = 5_000;

let busy = false;
let retried = false;

/** Forget what this page load was doing, as a fresh page does. */
export function resetFirstDayGroupForTests(): void {
  busy = false;
  retried = false;
}

function readGroup(): FirstDayGroup | null {
  const raw = window.localStorage.getItem(FIRST_DAY_GROUP_STORE);
  if (!raw) return null;
  try {
    const kept = JSON.parse(raw) as Partial<FirstDayGroup> | null;
    if (typeof kept?.day !== "string" || !kept.tags || !STAGES.includes(kept.reached as FirstDayStage)) return null;
    return kept as FirstDayGroup;
  } catch {
    return null;
  }
}

function keep(group: FirstDayGroup): void {
  window.localStorage.setItem(FIRST_DAY_GROUP_STORE, JSON.stringify(group));
}

function forget(): void {
  window.localStorage.removeItem(FIRST_DAY_GROUP_STORE);
}

const owes = (group: FirstDayGroup) => Boolean(group.returned) || group.told !== group.reached;

/** The first link's tags. A name on the closed campaign list (`?c=`) comes before `utm_campaign`, as in the counter beside this one. */
function firstLinkTags(): DailyFunnelUtmTags {
  const tags = getCurrentDailyFunnelAttribution() ?? captureDailyFunnelAttribution();
  const named = resolveWebFunnelCampaign();
  return named === "none" ? tags : { ...tags, utm_campaign: named };
}

/** Send what the server hasn't confirmed, one message at a time. */
function tell(now: Date): void {
  if (busy || typeof fetch !== "function") return;
  const group = readGroup();
  if (!group || !owes(group)) return;
  const message: FirstDayGroup = { ...group, asking: true, unsure: Boolean(group.unsure || group.asking) };
  keep(message);
  const { utm_source, utm_medium, utm_campaign, utm_content } = message.tags;
  busy = true;
  Promise.resolve(
    fetch(`${API_URL}/api/guess/funnel/first-day`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        first_day: message.day,
        utm_source,
        utm_medium,
        utm_campaign,
        utm_content,
        after: message.told,
        reached: message.reached,
        returned: Boolean(message.returned),
        returned_by_ad: Boolean(message.returnedByAd),
        unsure: message.unsure,
        ...(message.returned && message.tomorrow ? { tomorrow: message.tomorrow } : {}),
      }),
      keepalive: true,
      credentials: "omit",
    }),
  ).then(
    // Only a 4xx says that nothing was stored.
    (response) =>
      settle(message, response?.ok ? "stored" : response?.status < 500 ? "refused" : "no answer", now),
    () => settle(message, "no answer", now),
  );
}

function settle(message: FirstDayGroup, answer: "stored" | "refused" | "no answer", now: Date): void {
  busy = false;
  try {
    const group = readGroup();
    if (!group || group.day !== message.day) return;
    if (answer === "stored") {
      // A first-day save that lands the next day is not a return, and one may still come that day.
      const daysOn = diffPacificDays(message.day, pacificTodayString(now));
      if (message.returned || daysOn === LAST_DAY_ON) {
        forget();
        return;
      }
      keep({ ...group, told: message.reached, asking: false, unsure: false });
      tell(now);
      return;
    }
    keep({ ...group, asking: false, unsure: message.unsure || answer === "no answer" });
    if (retried) return;
    retried = true;
    setTimeout(() => {
      try {
        tell(new Date());
      } catch {
        // Storage is blocked now. The next opening tries again.
      }
    }, RETRY_MS);
  } catch {
    // Storage is blocked now. The next opening tries again.
  }
}

/**
 * The game opened. Starts a group for a browser that has never opened it, and counts a return for
 * one whose first day was yesterday. Call it before the first-open day is stored.
 */
export function noteGameOpened(now: Date = new Date()): void {
  if (typeof window === "undefined") return;
  try {
    const today = pacificTodayString(now);
    const group = readGroup();
    if (group) {
      const daysOn = diffPacificDays(group.day, today);
      const tooLate = daysOn === null || daysOn < 0 || daysOn > LAST_DAY_ON;
      if (tooLate || (daysOn === LAST_DAY_ON && !owes(group))) {
        forget();
        return;
      }
      if (daysOn === 1 && !group.returned) {
        // The address itself: a page left open overnight still holds yesterday's tags in memory.
        const returnedByAd = isPaidAdLink(new URLSearchParams(window.location.search));
        keep({ ...group, returned: true, returnedByAd });
      }
    } else {
      if (window.localStorage.getItem(`${FIRST_OPEN_PREFIX}_G`)) return;
      keep({ day: today, tags: firstLinkTags(), reached: "visit", told: null });
    }
    tell(now);
  } catch {
    // Storage is blocked: this browser is in no group.
  }
}

/** This browser got to a stage. Only its first day counts. */
export function noteFirstDayStage(stage: FirstDayStage, now: Date = new Date()): void {
  if (typeof window === "undefined") return;
  try {
    const group = readGroup();
    if (!group || group.day !== pacificTodayString(now)) return;
    if (STAGES.indexOf(stage) > STAGES.indexOf(group.reached)) keep({ ...group, reached: stage });
    tell(now);
  } catch {
    // Storage is blocked: this browser is in no group.
  }
}

/** Whether today is the first day of a browser that is in a group, so that its return tomorrow can be counted. */
export function isFirstDay(now: Date = new Date()): boolean {
  if (typeof window === "undefined") return false;
  try {
    return readGroup()?.day === pacificTodayString(now);
  } catch {
    return false;
  }
}

/**
 * Keeps which stop after card 10 this browser had on its first day, so that a return can say so. Null when
 * the server refused to count that card 10: a return may only be set against one that was counted.
 */
export function noteFirstDayTomorrow(day: string, version: string | null): void {
  if (typeof window === "undefined") return;
  try {
    const group = readGroup();
    if (group?.day === day) keep({ ...group, tomorrow: version === "a" || version === "b" ? version : undefined });
  } catch {
    // Storage is blocked: this browser is in no group.
  }
}
