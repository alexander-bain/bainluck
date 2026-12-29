// "Remind me tomorrow" for someone who cannot be offered the app (#15273): a note in their own calendar.
//
// Nothing about them is sent to us or kept. There are two ways in, one for each browser this is for:
//
//  - Android: Google Calendar's own "new event" address, handed to the phone to open. That is the
//    Calendar app where there is one, and otherwise their real browser, where they may be signed in.
//  - Instagram on an iPhone: a calendar file, opened in Safari, which offers to add it. Instagram's
//    own browser is reported not to open one.
//
// Both rest on what developers report. Neither was tried inside Facebook's or Instagram's browser.

import { getSiteUrl } from "@/lib/siteUrl";

/** 9 AM on the phone's own clock, as the app's reminder. */
export const REMIND_HOUR = 9;
const MINUTES = 5;
const DAY = /^\d{4}-\d{2}-\d{2}$/;

const TITLE = "Play today's Bain Luck game";

export type RemindWay = "android" | "instagram-iphone";

/** Which way works in this browser, or null where the line is not offered. */
export function remindWay(nav?: { userAgent?: string }): RemindWay | null {
  const src = nav ?? (typeof navigator !== "undefined" ? navigator : undefined);
  const ua = src?.userAgent ?? "";
  if (/\bandroid\b/i.test(ua)) return "android";
  if (/\b(iphone|ipad|ipod)\b/i.test(ua) && /\binstagram\b/i.test(ua)) return "instagram-iphone";
  return null;
}

const two = (n: number) => String(n).padStart(2, "0");

/** Whether `day` is `YYYY-MM-DD` and a day there is. */
export function isDay(day: string): boolean {
  if (!DAY.test(day)) return false;
  const at = new Date(`${day}T00:00:00Z`);
  return !Number.isNaN(at.getTime()) && at.toISOString().slice(0, 10) === day;
}

/** The game's address in the note, with tags of its own so the people who use it can be counted. */
export function remindedGameUrl(): string {
  return `${getSiteUrl()}/guess?utm_source=calendar&utm_medium=reminder&utm_campaign=remind_me_tomorrow`;
}

/** Start and end with no time zone: 9 AM wherever the phone is. */
function times(day: string): { start: string; end: string } {
  const date = day.replace(/-/g, "");
  return { start: `${date}T${two(REMIND_HOUR)}0000`, end: `${date}T${two(REMIND_HOUR)}${two(MINUTES)}00` };
}

export function googleCalendarUrl(day: string): string {
  const { start, end } = times(day);
  const params = new URLSearchParams({
    action: "TEMPLATE",
    text: TITLE,
    dates: `${start}/${end}`,
    details: remindedGameUrl(),
  });
  return `https://calendar.google.com/calendar/render?${params.toString()}`;
}

/** Calendar files allow 75 bytes to a line; the rest goes on the next, after a space. All of it is ASCII. */
function fold(line: string): string {
  const parts = [line.slice(0, 75)];
  for (let i = 75; i < line.length; i += 74) parts.push(` ${line.slice(i, i + 74)}`);
  return parts.join("\r\n");
}

/** The calendar file for a day, or null when `day` is not one. */
export function remindCalendarFile(day: string): string | null {
  if (!isDay(day)) return null;
  const { start, end } = times(day);
  return [
    "BEGIN:VCALENDAR",
    "VERSION:2.0",
    "PRODID:-//Bain Luck//Daily//EN",
    "METHOD:PUBLISH",
    "BEGIN:VEVENT",
    `UID:daily-${day}@bainluck.com`,
    `DTSTAMP:${day.replace(/-/g, "")}T000000Z`,
    `DTSTART:${start}`,
    `DTEND:${end}`,
    `SUMMARY:${TITLE}`,
    `DESCRIPTION:${remindedGameUrl()}`,
    `URL:${remindedGameUrl()}`,
    "TRANSP:TRANSPARENT",
    "BEGIN:VALARM",
    "ACTION:DISPLAY",
    `DESCRIPTION:${TITLE}`,
    "TRIGGER:PT0M",
    "END:VALARM",
    "END:VEVENT",
    "END:VCALENDAR",
  ].map((line) => `${fold(line)}\r\n`).join("");
}

export function remindCalendarFileUrl(day: string): string {
  return `${getSiteUrl()}/guess/reminder?day=${day}`;
}

/** What the line links to. */
export function remindHref(way: RemindWay, day: string): string {
  if (way === "instagram-iphone") {
    return `instagram://extbrowser/?url=${encodeURIComponent(remindCalendarFileUrl(day))}`;
  }
  const google = googleCalendarUrl(day);
  // The fallback is for a phone that opens nothing with it: the same page, in this browser.
  return `intent://${google.slice("https://".length)}#Intent;scheme=https;action=android.intent.action.VIEW;S.browser_fallback_url=${encodeURIComponent(google)};end`;
}
