// The calendar note behind "Remind me tomorrow" (#15273): who gets it, which day, and what it says.
import { GET } from "@/app/guess/reminder/route";
import { captureDailyFunnelAttribution, resetDailyFunnelAttributionForTests } from "@/lib/guess/dailyFunnelAttribution";
import { isPaidAdLink } from "@/lib/guess/adLink";
import {
  googleCalendarUrl,
  remindCalendarFile,
  remindCalendarFileUrl,
  remindDay,
  remindedGameUrl,
  remindHref,
  remindWay,
} from "@/lib/guess/remindTomorrow";

const IPHONE = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_5 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/15E148";
const MAC = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.5 Safari/605.1.15";
const ANDROID = "Mozilla/5.0 (Linux; Android 15; Pixel 9; wv) AppleWebKit/537.36 Chrome/131.0.0.0 Mobile Safari/537.36";

const at = (iso: string) => new Date(iso);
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
  it("is the day after the game's own, at the next 9 AM still to come", () => {
    expect(remindDay("2025-11-18", at("2025-11-18T19:00:00"))).toBe("2025-11-19");
    // Past midnight on the same game: 9 AM is still ahead.
    expect(remindDay("2025-11-18", at("2025-11-19T01:00:00"))).toBe("2025-11-19");
    // A phone so far ahead that 9 AM has gone.
    expect(remindDay("2025-11-18", at("2025-11-19T09:00:00"))).toBe("2025-11-20");
    expect(remindDay("2025-12-31", at("2025-12-31T12:00:00"))).toBe("2026-01-01");
    // A set that is not named by its day.
    expect(remindDay("made-up", at("2025-11-18T19:00:00"))).toBe("2025-11-19");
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
