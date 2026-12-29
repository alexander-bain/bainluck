// The calendar note behind "Remind me tomorrow" (#15273): who gets it, which day, and what it says.
import { GET } from "@/app/guess/reminder/route";
import { captureDailyFunnelAttribution, resetDailyFunnelAttributionForTests } from "@/lib/guess/dailyFunnelAttribution";
import { isPaidAdLink } from "@/lib/guess/adLink";
import { remindDay, remindLabel } from "@/lib/guess/remindDay";
import { pacificTodayPackId } from "@/lib/guess/storage";
import {
  googleCalendarUrl,
  remindCalendarFile,
  remindCalendarFileUrl,
  remindedGameUrl,
  remindHref,
  remindWay,
} from "@/lib/guess/remindTomorrow";

const IPHONE = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_5 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/15E148";
const MAC = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.5 Safari/605.1.15";
const ANDROID = "Mozilla/5.0 (Linux; Android 15; Pixel 9; wv) AppleWebKit/537.36 Chrome/131.0.0.0 Mobile Safari/537.36";

/** A place's minutes ahead of UTC at a moment, clock changes included. */
const offsetIn = (zone: string) => (at: Date) => {
  const parts = new Intl.DateTimeFormat("en-US", {
    timeZone: zone, hourCycle: "h23", year: "numeric", month: "numeric", day: "numeric", hour: "numeric", minute: "numeric",
  }).formatToParts(at);
  const n = (type: string) => Number(parts.find((part) => part.type === type)?.value);
  return Math.round((Date.UTC(n("year"), n("month") - 1, n("day"), n("hour"), n("minute")) - at.getTime()) / 60_000);
};
/** The file with its folded lines put back together, as a calendar reads it. */
const unfold = (file: string) => file.replace(/\r\n /g, "").split("\r\n");

describe("#15273: who is offered the calendar note", () => {
  test.each([
    ["Facebook on Android", `${ANDROID} [FB_IAB/FB4A;FBAV/500.0.0.0;]`, "android"],
    ["Instagram on Android", `${ANDROID} Instagram 400.0.0.0 Android (35/15; 420dpi; 1080x2400; Google)`, "android"],
    ["Chrome on Android", ANDROID, "android"],
    ["Instagram on an iPhone", `${IPHONE} Instagram 400.0.0.0 (iPhone15,2; iOS 18_5; en_US)`, "instagram-iphone"],
    // These are offered the app.
    ["Facebook on an iPhone", `${IPHONE} [FBAN/FBIOS;FBAV/500.0.0.0]`, null],
    ["Safari on an iPhone", IPHONE, null],
    ["a Mac", MAC, null],
    ["Windows", "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36", null],
    ["no browser named", "", null],
  ])("%s", (_where, userAgent, way) => {
    expect(remindWay({ userAgent })).toBe(way);
  });
});

describe("#15273: the day and the words of the calendar note", () => {
  test.each<[string, string, string, string, string | null]>([
    // where, now (UTC), time zone, the game played, the reminder's day
    ["Los Angeles, noon", "2025-12-29T20:00:00Z", "America/Los_Angeles", "2025-12-29", "2025-12-30"],
    ["Los Angeles, just before the game changes", "2025-12-30T07:59:00Z", "America/Los_Angeles", "2025-12-29", "2025-12-30"],
    ["New York, 8 AM: not the 9 AM an hour away", "2025-12-29T13:00:00Z", "America/New_York", "2025-12-29", "2025-12-30"],
    ["New York, 1 AM, still the game of the day before", "2025-12-30T06:00:00Z", "America/New_York", "2025-12-29", "2025-12-30"],
    ["Honolulu, noon", "2025-12-29T22:00:00Z", "Pacific/Honolulu", "2025-12-29", "2025-12-30"],
    // The next game came out there an hour ago, so tomorrow at 9 AM is still that one.
    ["Honolulu, 11 PM", "2025-12-30T09:00:00Z", "Pacific/Honolulu", "2025-12-30", null],
    ["London, evening", "2025-12-29T20:00:00Z", "Europe/London", "2025-12-29", "2025-12-30"],
    ["Berlin: the game changes at exactly 9 AM", "2025-12-29T20:00:00Z", "Europe/Berlin", "2025-12-29", "2025-12-30"],
    // 9 AM tomorrow is 11 PM Pacific today: the game they just finished.
    ["Athens, evening", "2025-12-29T20:00:00Z", "Europe/Athens", "2025-12-29", null],
    ["Athens, 11 AM, on the new game", "2025-12-30T09:00:00Z", "Europe/Athens", "2025-12-30", null],
    ["Sydney, 7 AM: not the 9 AM two hours away", "2025-12-29T20:00:00Z", "Australia/Sydney", "2025-12-29", "2025-12-31"],
    ["Sydney, 3 PM: tomorrow's 9 AM has the next one", "2025-12-30T04:00:00Z", "Australia/Sydney", "2025-12-29", "2025-12-31"],
    // The clocks go forward overnight, so 9 AM comes an hour sooner than today's clock says.
    ["Athens, the night of the spring change", "2025-03-29T18:00:00Z", "Europe/Athens", "2025-03-29", null],
    ["New York, the night of the spring change", "2025-03-08T20:00:00Z", "America/New_York", "2025-03-08", "2025-03-09"],
    // Pacific time changes two weeks before Europe. In between, the next game is out in Athens at exactly 9 AM.
    ["Athens, between the two spring changes", "2025-03-20T19:00:00Z", "Europe/Athens", "2025-03-20", "2025-03-21"],
    ["New York, a set not named by its day", "2025-12-29T20:00:00Z", "America/New_York", "made-up", "2025-12-30"],
  ])("%s", (_where, now, zone, played, day) => {
    const offsetAt = offsetIn(zone);
    const got = remindDay(played, new Date(now), offsetAt);
    expect(got).toBe(day);
    if (got === null) return;
    // At the time in the note, the game that is out is a later one, and it is still to come.
    const nine = Date.parse(`${got}T09:00:00Z`);
    const rings = new Date(nine - offsetAt(new Date(nine)) * 60_000);
    expect(rings.getTime() + offsetAt(rings) * 60_000).toBe(nine);
    expect(pacificTodayPackId(rings)).not.toBe(played);
    expect(rings.getTime() > Date.parse(now)).toBe(true);
    // Both links carry that same time.
    expect(new URL(googleCalendarUrl(got)).searchParams.get("dates")).toMatch(/T090000\/.*T090500$/);
    expect(remindCalendarFile(got)).toMatch(new RegExp(`DTSTART:${got.replace(/-/g, "")}T090000\\r`));
  });

  it("says tomorrow only when it is", () => {
    // 1 AM and 11 PM on this machine's clock, for the same 9 AM.
    expect(remindLabel("2025-12-30", new Date(2025, 11, 30, 1))).toBe("Remind me this morning");
    expect(remindLabel("2025-12-30", new Date(2025, 11, 29, 23))).toBe("Remind me tomorrow");
    expect(remindLabel("2026-01-01", new Date(2025, 11, 31, 12))).toBe("Remind me tomorrow");
  });

  it("fills in Google Calendar at 9 AM on the phone's own clock, with the game's link", () => {
    const url = new URL(googleCalendarUrl("2025-11-19"));
    expect(url.origin + url.pathname).toBe("https://calendar.google.com/calendar/render");
    expect(Object.fromEntries(url.searchParams)).toEqual({
      action: "TEMPLATE",
      text: "Play today's Bain Luck game",
      // No Z and no time zone named.
      dates: "20251119T090000/20251119T090500",
      details: remindedGameUrl(),
    });
  });

  it("counts a visit from the note on a row of its own, and not as an ad's", () => {
    const { search, pathname } = new URL(remindedGameUrl());
    expect(pathname).toBe("/guess");
    resetDailyFunnelAttributionForTests();
    expect(captureDailyFunnelAttribution(search, 390)).toEqual({
      utm_source: "calendar",
      utm_medium: "reminder",
      utm_campaign: "remind_me_tomorrow",
      utm_content: "none",
    });
    resetDailyFunnelAttributionForTests();
    expect(isPaidAdLink(new URLSearchParams(search))).toBe(false);
  });

  it("opens outside the in-app browser: the phone's own app on Android, Safari from Instagram", () => {
    const android = remindHref("android", "2025-11-19");
    const [data, extras] = android.split("#Intent;");
    expect(data.replace(/^intent:/, "https:")).toBe(googleCalendarUrl("2025-11-19"));
    expect(extras.split(";")).toEqual([
      "scheme=https",
      "action=android.intent.action.VIEW",
      `S.browser_fallback_url=${encodeURIComponent(googleCalendarUrl("2025-11-19"))}`,
      "end",
    ]);
    expect(remindHref("instagram-iphone", "2025-11-19")).toBe(
      `instagram://extbrowser/?url=${encodeURIComponent(remindCalendarFileUrl("2025-11-19"))}`,
    );
  });
});

describe("#15273: the calendar file", () => {
  it("is one event at 9 AM with an alert, in lines a calendar takes", () => {
    const file = remindCalendarFile("2025-11-19")!;
    expect(file.endsWith("END:VCALENDAR\r\n")).toBe(true);
    for (const line of file.split("\r\n")) expect(line.length).toBeLessThanOrEqual(75);
    const lines = unfold(file);
    expect(lines.filter((line) => line === "BEGIN:VEVENT")).toHaveLength(1);
    expect(lines).toEqual(
      expect.arrayContaining([
        "DTSTART:20251119T090000",
        "DTEND:20251119T090500",
        "SUMMARY:Play today's Bain Luck game",
        `URL:${remindedGameUrl()}`,
        `DESCRIPTION:${remindedGameUrl()}`,
        "TRIGGER:PT0M",
      ]),
    );
  });

  it("is served as a calendar, and only for a real day", async () => {
    const ok = GET(new Request(remindCalendarFileUrl("2025-11-19")));
    expect(ok.status).toBe(200);
    expect(ok.headers.get("content-type")).toBe("text/calendar; charset=utf-8");
    expect(ok.headers.get("content-disposition")).toMatch(/^inline;/);
    expect(await ok.text()).toBe(remindCalendarFile("2025-11-19"));

    for (const day of ["", "tomorrow", "2025-02-30", "2025-13-01", "2025-11-19\r\nX:1"]) {
      const bad = GET(new Request(`https://www.bainluck.com/guess/reminder?day=${encodeURIComponent(day)}`));
      expect(bad.status).toBe(404);
    }
    expect(GET(new Request("https://www.bainluck.com/guess/reminder")).status).toBe(404);
  });
});
