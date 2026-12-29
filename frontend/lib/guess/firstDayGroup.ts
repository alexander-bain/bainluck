/**
 * Which players come back the next day, by the link they first came from and how far they got
 * on that first day (#15273). The odds of one player coming back are the rate of their group.
 *
 * The browser does the remembering, as it already does for its first-open day (569: A). It keeps
 * three things on the device: the first day, that link's own tags, and how far this browser got.
 * It sends one count for each stage it reaches, and one more if it opens the game again the next
 * day. Then it forgets all three. The server only ever adds one to a total (608: A). Nothing sent
 * says who or which device this is, which cards came up or what was answered.
 *
 * Only a browser opening the game for the first time gets a group. One that played before this
 * shipped, or that can't keep anything, is in none, so it is left out of both halves of a rate.
 */

import { diffPacificDays, FIRST_OPEN_PREFIX, pacificTodayString } from "../funnelCount";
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
}

const API_URL = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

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

function send(event: FirstDayStage | `back_${FirstDayStage}`, group: FirstDayGroup): void {
  if (typeof fetch !== "function") return;
  const { utm_source, utm_medium, utm_campaign, utm_content } = group.tags;
  const request = fetch(`${API_URL}/api/guess/funnel/first-day`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ event, first_day: group.day, utm_source, utm_medium, utm_campaign, utm_content }),
    keepalive: true,
    credentials: "omit",
  });
  if (request && typeof request.catch === "function") void request.catch(() => {});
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
      if (daysOn === 0) return;
      // Forgotten before it is sent, so a return can't be counted twice.
      window.localStorage.removeItem(FIRST_DAY_GROUP_STORE);
      if (daysOn === 1) send(`back_${group.reached}`, group);
      return;
    }
    if (window.localStorage.getItem(`${FIRST_OPEN_PREFIX}_G`)) return;
    const started: FirstDayGroup = {
      day: today,
      tags: getCurrentDailyFunnelAttribution() ?? captureDailyFunnelAttribution(),
      reached: "visit",
    };
    window.localStorage.setItem(FIRST_DAY_GROUP_STORE, JSON.stringify(started));
    send("visit", started);
  } catch {
    // Storage is blocked: this browser is in no group.
  }
}

/** This browser got to a stage. Only its first day counts, and each stage once. */
export function noteFirstDayStage(stage: FirstDayStage, now: Date = new Date()): void {
  if (typeof window === "undefined") return;
  try {
    const group = readGroup();
    if (!group || group.day !== pacificTodayString(now)) return;
    const newly = STAGES.slice(STAGES.indexOf(group.reached) + 1, STAGES.indexOf(stage) + 1);
    if (newly.length === 0) return;
    const reached: FirstDayGroup = { ...group, reached: stage };
    window.localStorage.setItem(FIRST_DAY_GROUP_STORE, JSON.stringify(reached));
    for (const step of newly) send(step, reached);
  } catch {
    // Storage is blocked: this browser is in no group.
  }
}
