/** @jest-environment jsdom */
import { readFileSync } from "fs";
import { join } from "path";
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";

jest.mock("swr", () => ({
  __esModule: true,
  default: jest.fn(),
}));

import useSWR from "swr";
import { AdminFunnelSummarySection } from "@/components/admin/AdminEvalsStrip";
import {
  trackGuessBoardOpen,
  trackGuessDailyPrompt,
  trackGuessShowdownFinish,
  trackGuessShowdownStart,
  trackGuessSignInGateTap,
  trackGuessStartDoorTap,
} from "@/lib/guess/analytics";
import { DAILY_CHECK_INS } from "@/lib/guess/dailyCheckIn";
import {
  _resetFunnelQueueForTest,
  checkAndRecordFunnelReturn,
  flushFunnelCounts,
  FUNNEL_STEPS,
  inferWebFunnelDoor,
  recordFirstFollowOnce,
  recordFunnelStep,
  recordGuessFirstDayFact,
  type WebFunnelDoor,
} from "@/lib/funnelCount";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const useSWRMock = useSWR as jest.Mock;

describe("Anonymous funnel counter client (#14566, 608: A)", () => {
  const originalFetch = global.fetch;

  beforeEach(() => {
    jest.useFakeTimers({ now: new Date("2026-12-04T20:00:00Z") });
    window.localStorage.clear();
    window.sessionStorage.clear();
    window.history.replaceState({}, "", "/");
    _resetFunnelQueueForTest();
    delete (window as { gtag?: unknown }).gtag;
    global.fetch = jest.fn().mockResolvedValue({
      ok: true,
      status: 202,
      json: async () => ({ accepted: 1, incremented_total: 1 }),
    }) as unknown as typeof fetch;
  });

  afterEach(() => {
    jest.useRealTimers();
    global.fetch = originalFetch;
    useSWRMock.mockReset();
  });

  it("counts each step at most once per browser per door across mounts and days without cookies or gtag", async () => {
    // Explicit declined telemetry consent in storage must not block anonymous aggregate step counts.
    window.localStorage.setItem("bainluck_telemetry_consent_v1", "denied");

    // Two mounts on the same day count arrived once; a second day's play adds no first_card_answered.
    expect(recordFunnelStep("G", "arrived", { now: new Date("2026-12-04T20:00:00Z") })).toBe(true);
    expect(recordFunnelStep("G", "arrived", { now: new Date("2026-12-04T20:01:00Z") })).toBe(false);
    expect(recordFunnelStep("G", "first_card_answered", { now: new Date("2026-12-04T20:02:00Z") })).toBe(true);
    await flushFunnelCounts();

    const fetchMock = global.fetch as jest.Mock;
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url.endsWith("/api/funnel/count")).toBe(true);
    expect(init.credentials).toBe("omit");
    expect((window as { gtag?: unknown }).gtag).toBeUndefined();

    const parsed = JSON.parse(String(init.body));
    expect(parsed.items).toEqual([
      { step: "arrived", door: "G", day_pt: "2026-12-04", app_version: "web", campaign: "none", count: 1 },
      { step: "first_card_answered", door: "G", day_pt: "2026-12-04", app_version: "web", campaign: "none", count: 1 },
    ]);
    for (const item of parsed.items as Record<string, unknown>[]) {
      expect(Object.keys(item).sort()).toEqual(["app_version", "campaign", "count", "day_pt", "door", "step"]);
      for (const banned of ["user_id", "device_id", "session_id", "card_id", "answer", "group_code"]) {
        expect(item).not.toHaveProperty(banned);
      }
    }

    // Second day play must not count first_card_answered or arrived again for door G.
    expect(recordFunnelStep("G", "arrived", { now: new Date("2026-12-05T20:00:00Z") })).toBe(false);
    expect(recordFunnelStep("G", "first_card_answered", { now: new Date("2026-12-05T20:01:00Z") })).toBe(false);
    await flushFunnelCounts();
    expect(fetchMock).toHaveBeenCalledTimes(1);

    // A separate door (E) still counts its own step once.
    expect(recordFunnelStep("E", "arrived", { now: new Date("2026-12-05T20:02:00Z") })).toBe(true);
    await flushFunnelCounts();
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it("sends G and E only from website and ignores door S", async () => {
    expect(recordFunnelStep("S" as WebFunnelDoor, "arrived")).toBe(false);
    await flushFunnelCounts();
    expect(global.fetch).not.toHaveBeenCalled();

    window.history.replaceState({}, "", "/discover");
    expect(inferWebFunnelDoor()).toBeNull();
    expect(recordFirstFollowOnce()).toBe(false);

    window.history.replaceState({}, "", "/events/42");
    expect(inferWebFunnelDoor()).toBeNull();

    window.history.replaceState({}, "", "/events/42?utm_source=share");
    expect(inferWebFunnelDoor()).toBe("E");

    window.history.replaceState({}, "", "/guess");
    expect(inferWebFunnelDoor()).toBe("G");
  });

  it("derives opened_next_day and opened_within_week once locally from first-open PT date", async () => {
    // Day 0: sets first open date without emitting a return step
    checkAndRecordFunnelReturn("G", new Date("2026-12-01T20:00:00Z"));
    await flushFunnelCounts();
    expect(global.fetch).not.toHaveBeenCalled();

    // Day +1: emits opened_next_day and opened_within_week once
    checkAndRecordFunnelReturn("G", new Date("2026-12-02T20:00:00Z"));
    await flushFunnelCounts();
    const fetchMock = global.fetch as jest.Mock;
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const firstBody = JSON.parse(String((fetchMock.mock.calls[0][1] as RequestInit).body));
    expect(firstBody.items.map((item: { step: string }) => item.step)).toEqual([
      "opened_next_day",
      "opened_within_week",
    ]);

    // Repeat check later in week: no duplicate emission
    checkAndRecordFunnelReturn("G", new Date("2026-12-04T20:00:00Z"));
    await flushFunnelCounts();
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("records first_follow at most once per browser", async () => {
    expect(recordFirstFollowOnce("E")).toBe(true);
    expect(recordFirstFollowOnce("E")).toBe(false);
    await flushFunnelCounts();
    const fetchMock = global.fetch as jest.Mock;
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const body = JSON.parse(String((fetchMock.mock.calls[0][1] as RequestInit).body));
    expect(body).toEqual({
      step: "first_follow",
      door: "E",
      day_pt: "2026-12-04",
      app_version: "web",
      campaign: "none",
      count: 1,
    });
  });

  it("parses ?c=<name> for Decision 617: A campaigns and collapses unknown values to none", async () => {
    window.history.replaceState({}, "", "/guess?c=Family");
    expect(recordFunnelStep("G", "arrived", { now: new Date("2026-12-04T20:00:00Z") })).toBe(true);
    // Navigating internally drops ?c= from query string but preserves session campaign without cookies.
    window.history.replaceState({}, "", "/discover");
    expect(recordFirstFollowOnce("E")).toBe(true);
    await flushFunnelCounts();

    const fetchMock = global.fetch as jest.Mock;
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const body = JSON.parse(String((fetchMock.mock.calls[0][1] as RequestInit).body));
    expect(body.items.map((item: { campaign: string }) => item.campaign)).toEqual([
      "family",
      "family",
    ]);

    window.localStorage.clear();
    window.sessionStorage.clear();
    _resetFunnelQueueForTest();
    fetchMock.mockClear();

    window.history.replaceState({}, "", "/guess?c=arbitrary-tag");
    expect(recordFunnelStep("G", "arrived", { now: new Date("2026-12-04T20:00:00Z") })).toBe(true);
    await flushFunnelCounts();
    const fallbackBody = JSON.parse(String((fetchMock.mock.calls[0][1] as RequestInit).body));
    expect(fallbackBody.campaign).toBe("none");
  });

  it("reads utm_campaign as fallback to c and rejects share card / unknown values (#14566)", async () => {
    const fetchMock = global.fetch as jest.Mock;

    // ?utm_campaign=family counts under family
    window.history.replaceState({}, "", "/guess?utm_campaign=family");
    expect(recordFunnelStep("G", "arrived", { now: new Date("2026-12-04T20:00:00Z") })).toBe(true);
    await flushFunnelCounts();
    const utmBody = JSON.parse(String((fetchMock.mock.calls[0][1] as RequestInit).body));
    expect(utmBody.campaign).toBe("family");

    window.localStorage.clear();
    window.sessionStorage.clear();
    _resetFunnelQueueForTest();
    fetchMock.mockClear();

    // ?c=friends&utm_campaign=family gives c priority ("friends")
    window.history.replaceState({}, "", "/guess?c=friends&utm_campaign=family");
    expect(recordFunnelStep("G", "arrived", { now: new Date("2026-12-04T20:00:00Z") })).toBe(true);
    await flushFunnelCounts();
    const cPriorityBody = JSON.parse(String((fetchMock.mock.calls[0][1] as RequestInit).body));
    expect(cPriorityBody.campaign).toBe("friends");

    window.localStorage.clear();
    window.sessionStorage.clear();
    _resetFunnelQueueForTest();
    fetchMock.mockClear();

    // ?utm_campaign=card (share links) and made-up words stay "none" and store nothing
    window.history.replaceState({}, "", "/events/42?utm_source=twitter&utm_campaign=card");
    expect(recordFunnelStep("E", "arrived", { now: new Date("2026-12-04T20:00:00Z") })).toBe(true);
    await flushFunnelCounts();
    const cardBody = JSON.parse(String((fetchMock.mock.calls[0][1] as RequestInit).body));
    expect(cardBody.campaign).toBe("none");
    expect(window.sessionStorage.getItem("bl_617a_campaign")).toBeNull();

    window.localStorage.clear();
    window.sessionStorage.clear();
    _resetFunnelQueueForTest();
    fetchMock.mockClear();

    window.history.replaceState({}, "", "/guess?utm_campaign=madeupword");
    expect(recordFunnelStep("G", "arrived", { now: new Date("2026-12-04T20:00:00Z") })).toBe(true);
    await flushFunnelCounts();
    const madeUpBody = JSON.parse(String((fetchMock.mock.calls[0][1] as RequestInit).body));
    expect(madeUpBody.campaign).toBe("none");
    expect(window.sessionStorage.getItem("bl_617a_campaign")).toBeNull();
  });

  it.each([
    "?c=family&utm_campaign=friends",
    "?utm_campaign=family",
  ])("counts %s when session storage rejects the write", async (query) => {
    window.history.replaceState({}, "", `/guess${query}`);
    const session = window.sessionStorage;
    const setItem = Storage.prototype.setItem;
    const restricted = jest.spyOn(Storage.prototype, "setItem").mockImplementation(function (
      this: Storage, key: string, value: string,
    ) {
      if (this === session) throw new DOMException("Storage is restricted", "SecurityError");
      setItem.call(this, key, value);
    });
    try {
      expect(recordFunnelStep("G", "arrived")).toBe(true);
      await flushFunnelCounts();
      const [, init] = (global.fetch as jest.Mock).mock.calls[0];
      expect(JSON.parse(String(init.body)).campaign).toBe("family");
    } finally {
      restricted.mockRestore();
    }
  });

  it("leaves a stored session campaign intact on an unknown utm_campaign while c= still overrides/clears", async () => {
    const fetchMock = global.fetch as jest.Mock;

    // 1. Arriving on utm_campaign=game with "family" stored records "family" and keeps it.
    window.sessionStorage.setItem("bl_617a_campaign", "family");
    window.history.replaceState({}, "", "/guess?utm_source=share&utm_medium=web&utm_campaign=game");
    expect(recordFunnelStep("G", "arrived", { now: new Date("2026-12-04T20:00:00Z") })).toBe(true);
    await flushFunnelCounts();
    const keptBody = JSON.parse(String((fetchMock.mock.calls[0][1] as RequestInit).body));
    expect(keptBody.campaign).toBe("family");
    expect(window.sessionStorage.getItem("bl_617a_campaign")).toBe("family");

    window.localStorage.clear();
    window.sessionStorage.clear();
    _resetFunnelQueueForTest();
    fetchMock.mockClear();

    // 2. Arriving on utm_campaign=game with nothing stored records "none" and stores nothing.
    window.history.replaceState({}, "", "/guess?utm_source=share&utm_medium=web&utm_campaign=game");
    expect(recordFunnelStep("G", "arrived", { now: new Date("2026-12-04T20:00:00Z") })).toBe(true);
    await flushFunnelCounts();
    const emptyBody = JSON.parse(String((fetchMock.mock.calls[0][1] as RequestInit).body));
    expect(emptyBody.campaign).toBe("none");
    expect(window.sessionStorage.getItem("bl_617a_campaign")).toBeNull();

    window.localStorage.clear();
    window.sessionStorage.clear();
    _resetFunnelQueueForTest();
    fetchMock.mockClear();

    // 3. ?c=friends beside utm_campaign=game records "friends" (and updates sessionStorage).
    window.sessionStorage.setItem("bl_617a_campaign", "family");
    window.history.replaceState({}, "", "/guess?c=friends&utm_campaign=game");
    expect(recordFunnelStep("G", "arrived", { now: new Date("2026-12-04T20:00:00Z") })).toBe(true);
    await flushFunnelCounts();
    const explicitCBody = JSON.parse(String((fetchMock.mock.calls[0][1] as RequestInit).body));
    expect(explicitCBody.campaign).toBe("friends");
    expect(window.sessionStorage.getItem("bl_617a_campaign")).toBe("friends");

    window.localStorage.clear();
    _resetFunnelQueueForTest();
    fetchMock.mockClear();

    // 4. An unknown explicit c= still clears a stored session campaign and records "none".
    window.history.replaceState({}, "", "/guess?c=unknown&utm_campaign=family");
    expect(recordFunnelStep("G", "arrived", { now: new Date("2026-12-04T20:00:00Z") })).toBe(true);
    await flushFunnelCounts();
    const clearedCBody = JSON.parse(String((fetchMock.mock.calls[0][1] as RequestInit).body));
    expect(clearedCBody.campaign).toBe("none");
    expect(window.sessionStorage.getItem("bl_617a_campaign")).toBeNull();
  });

  it("renders morning funnel summary table per door in AdminFunnelSummarySection", async () => {
    useSWRMock.mockReturnValue({
      data: {
        window_days: 7,
        start_day: "2026-11-28",
        end_day: "2026-12-04",
        available: true,
        steps: ["arrived", "first_card_answered", "first_follow"],
        doors: [
          { door: "G", totals: { arrived: 24, first_card_answered: 19, first_follow: 4 }, per_day: [] },
          { door: "S", totals: { arrived: 12, first_card_answered: 0, first_follow: 6 }, per_day: [] },
          { door: "E", totals: { arrived: 8, first_card_answered: 0, first_follow: 3 }, per_day: [] },
        ],
      },
      error: undefined,
      isLoading: false,
    });

    const host = document.createElement("div");
    document.body.appendChild(host);
    let root: Root | null = null;
    await act(async () => {
      root = createRoot(host);
      root.render(<AdminFunnelSummarySection secret="test-secret" />);
    });
    const html = host.innerHTML;
    expect(html).toContain("New-Person Funnel (7d, Anonymous Step Counts)");
    expect(html).toContain("Door G (/guess)");
    expect(html).toContain("Door S (App Cold Open)");
    expect(html).toContain("Door E (Shared Link)");
    expect(html).toContain("24");
    expect(html).toContain("19");
    await act(async () => {
      root?.unmount();
    });
    host.remove();
  });

  it("emits d1_* on day 1 and back_after_* on day D+1 with strictly 6 closed fields", async () => {
    const day1 = new Date("2026-12-03T20:00:00Z");
    const day2 = new Date("2026-12-04T20:00:00Z");
    checkAndRecordFunnelReturn("G", day1);
    expect(recordFunnelStep("G", "all_fifteen_finished", { now: day1 })).toBe(true);
    expect(recordGuessFirstDayFact("back_yes", { now: day1 })).toBe(true);
    await flushFunnelCounts();

    const fetchMock = global.fetch as jest.Mock;
    const day1Items = JSON.parse(String((fetchMock.mock.calls[0][1] as RequestInit).body)).items as Record<
      string,
      unknown
    >[];
    expect(day1Items.map((i) => i.step)).toEqual([
      "all_fifteen_finished",
      "d1_all_fifteen_finished",
      "d1_back_yes",
    ]);
    for (const item of day1Items) {
      expect(Object.keys(item).sort()).toEqual(["app_version", "campaign", "count", "day_pt", "door", "step"]);
    }

    fetchMock.mockClear();
    checkAndRecordFunnelReturn("G", day2);
    await flushFunnelCounts();
    const day2Items = JSON.parse(String((fetchMock.mock.calls[0][1] as RequestInit).body)).items as Record<
      string,
      unknown
    >[];
    expect(day2Items.map((i) => i.step)).toEqual([
      "opened_next_day",
      "back_after_all_fifteen_finished",
      "back_after_back_yes",
      "opened_within_week",
    ]);
    for (const item of day2Items) {
      expect(Object.keys(item).sort()).toEqual(["app_version", "campaign", "count", "day_pt", "door", "step"]);
    }
  });

  it("supports Call 242 campaigns (test, invite, m01..m40) and persists first campaign across return visits (#15210)", async () => {
    const fetchMock = global.fetch as jest.Mock;

    for (const valid of ["test", "invite", "m01", "m40"]) {
      window.localStorage.clear();
      window.sessionStorage.clear();
      _resetFunnelQueueForTest();
      fetchMock.mockClear();
      window.history.replaceState({}, "", `/guess?c=${valid}&utm_campaign=game`);
      expect(recordFunnelStep("G", "arrived", { now: new Date("2026-12-03T20:00:00Z") })).toBe(true);
      await flushFunnelCounts();
      const body = JSON.parse(String((fetchMock.mock.calls[0][1] as RequestInit).body));
      expect(body.campaign).toBe(valid);
    }

    for (const invalid of ["m00", "m41", "m1"]) {
      window.localStorage.clear();
      window.sessionStorage.clear();
      _resetFunnelQueueForTest();
      fetchMock.mockClear();
      window.history.replaceState({}, "", `/guess?c=${invalid}`);
      expect(recordFunnelStep("G", "arrived", { now: new Date("2026-12-03T20:00:00Z") })).toBe(true);
      await flushFunnelCounts();
      const body = JSON.parse(String((fetchMock.mock.calls[0][1] as RequestInit).body));
      expect(body.campaign).toBe("none");
    }

    // Gap 2: return visit in a fresh session with no ?c= keeps the first campaign on device.
    window.localStorage.clear();
    window.sessionStorage.clear();
    _resetFunnelQueueForTest();
    fetchMock.mockClear();

    const day1 = new Date("2026-12-03T20:00:00Z");
    const day2 = new Date("2026-12-04T20:00:00Z");
    window.history.replaceState({}, "", "/guess?c=m07");
    checkAndRecordFunnelReturn("G", day1);
    expect(recordFunnelStep("G", "all_fifteen_finished", { now: day1 })).toBe(true);
    await flushFunnelCounts();
    expect(window.localStorage.getItem("bl_617a_first_campaign")).toBe("m07");

    // Simulate new browser session arriving cleanly without ?c=
    window.sessionStorage.clear();
    window.history.replaceState({}, "", "/guess");
    fetchMock.mockClear();
    checkAndRecordFunnelReturn("G", day2);
    await flushFunnelCounts();
    const day2Items = JSON.parse(String((fetchMock.mock.calls[0][1] as RequestInit).body)).items as {
      step: string;
      campaign: string;
    }[];
    expect(day2Items.map((i) => [i.step, i.campaign])).toEqual([
      ["opened_next_day", "m07"],
      ["back_after_all_fifteen_finished", "m07"],
      ["opened_within_week", "m07"],
    ]);
  });

  it("counts the four #15585 / 779 result taps even when telemetry consent is denied", async () => {
    window.localStorage.setItem("bainluck_telemetry_consent_v1", "denied");
    const fetchMock = global.fetch as jest.Mock;
    fetchMock.mockClear();

    for (const step of ["get_app_tap", "tell_app", "tell_email", "tell_none"] as const) {
      expect(recordFunnelStep("G", step, { now: new Date("2025-11-15T20:00:00Z") })).toBe(true);
    }
    await flushFunnelCounts();

    expect(fetchMock).toHaveBeenCalledTimes(1);
    const body = JSON.parse(String((fetchMock.mock.calls[0][1] as RequestInit).body));
    expect(body.items.map((i: { step: string }) => i.step)).toEqual([
      "get_app_tap",
      "tell_app",
      "tell_email",
      "tell_none",
    ]);
  });

  describe("the sixteen game taps are counted for everyone (#15588, 779)", () => {
    const day = { guess_day: "2020-01-07", has_group: false, is_legacy_pack: false };
    const answered = (prompt_topic: "length" | "difficulty" | "notify_channel", prompt_answer: string) =>
      trackGuessDailyPrompt({ ...day, prompt_topic, prompt_answer });
    const TAPS: Array<[string, () => void]> = [
      ["start_door_today", () => trackGuessStartDoorTap({ door: "today", played_today: false })],
      ["start_door_rodeo", () => trackGuessStartDoorTap({ door: "rodeo", played_today: false })],
      ["start_door_showdown", () => trackGuessStartDoorTap({ door: "showdown", played_today: false })],
      ["more_ways_door_rodeo", () => trackGuessStartDoorTap({ door: "rodeo", played_today: true }, "more_ways")],
      ["more_ways_door_showdown", () => trackGuessStartDoorTap({ door: "showdown", played_today: true }, "more_ways")],
      ["sign_in_gate_apple", () => trackGuessSignInGateTap({ game: "daily", action: "apple" })],
      ["sign_in_gate_google", () => trackGuessSignInGateTap({ game: "daily", action: "google" })],
      ["board_open", () => trackGuessBoardOpen({ ...day, board_surface: "start", board_trigger: "toggle" })],
      ["showdown_start", () => trackGuessShowdownStart({ player_count: 2 })],
      ["showdown_finish", () => trackGuessShowdownFinish({ player_count: 2, pure_luck_won: false })],
      ["check_in_length_shorter", () => answered("length", "too_short")],
      ["check_in_length_right", () => answered("length", "about_right")],
      ["check_in_length_longer", () => answered("length", "too_long")],
      ["check_in_difficulty_easier", () => answered("difficulty", "too_easy")],
      ["check_in_difficulty_right", () => answered("difficulty", "about_right")],
      ["check_in_difficulty_harder", () => answered("difficulty", "too_hard")],
    ];

    async function sentSteps(): Promise<Array<{ step: string; door: string }>> {
      await flushFunnelCounts();
      const calls = (global.fetch as jest.Mock).mock.calls as Array<[string, RequestInit]>;
      return calls.flatMap(([, init]) => {
        const body = JSON.parse(String(init.body));
        return (body.items ?? [body]) as Array<{ step: string; door: string }>;
      });
    }

    beforeEach(() => {
      // This person said no to analytics: no named event leaves the page.
      window.localStorage.setItem("bainluck_telemetry_consent_v1", "denied");
      (global.fetch as jest.Mock).mockClear();
    });

    it.each(TAPS)("%s is sent by its own tap, with the six closed fields and nothing more", async (step, tap) => {
      tap();
      const sent = await sentSteps();
      expect(sent.map((item) => [item.step, item.door])).toEqual([[step, "G"]]);
      expect(Object.keys(sent[0]).sort()).toEqual(["app_version", "campaign", "count", "day_pt", "door", "step"]);
      expect((window as { gtag?: unknown }).gtag).toBeUndefined();
    });

    it("no name on the closed list for these taps is left without a sender", () => {
      const listed = FUNNEL_STEPS.filter((step) => /^(start_door|more_ways_door|sign_in_gate|board_open|showdown|check_in)/.test(step));
      expect(TAPS.map(([step]) => step).sort()).toEqual([...listed].sort());
    });

    it("every answer the two check-ins offer has a step", async () => {
      for (const { topic, options } of DAILY_CHECK_INS.filter((c) => c.topic !== "notify_channel")) {
        for (const option of options) answered(topic, option.value);
      }
      expect(await sentSteps()).toHaveLength(6);
    });

    it("\"Today's game, together\" counts as today's game, and the come-back ask keeps its own steps", async () => {
      trackGuessStartDoorTap({ door: "together", played_today: true });
      answered("notify_channel", "email");
      expect((await sentSteps()).map((item) => item.step)).toEqual(["start_door_today"]);
    });

    it("a second tap on the same browser adds nothing", async () => {
      trackGuessShowdownStart({ player_count: 2 });
      await flushFunnelCounts();
      trackGuessShowdownStart({ player_count: 4 });
      expect(await sentSteps()).toHaveLength(1);
    });
  });

  it("marks a step sent only after the server accepts it, keeping refused or failed steps retriable (Call 306)", async () => {
    const fetchMock = global.fetch as jest.Mock;
    fetchMock.mockReset();

    // 1. Before flush resolves or when server returns 422, nothing is marked sent in storage.
    fetchMock.mockResolvedValueOnce({
      ok: false,
      status: 422,
      json: async () => ({ detail: "unknown step" }),
    } as unknown as Response);

    expect(recordFunnelStep("G", "tell_app", { now: new Date("2025-11-15T20:00:00Z") })).toBe(true);
    expect(window.localStorage.getItem("bl_608a_step_sent_G_tell_app")).toBeNull();
    await flushFunnelCounts();
    expect(window.localStorage.getItem("bl_608a_step_sent_G_tell_app")).toBeNull();

    // 2. Partial refusal in a batch: accepted sibling is marked sent; refused step stays un-marked and retries.
    fetchMock.mockResolvedValueOnce({
      ok: true,
      status: 202,
      json: async () => ({ accepted: 1, refused: ["tell_app"] }),
    } as unknown as Response);

    expect(recordFunnelStep("G", "tell_app", { now: new Date("2025-11-15T20:00:00Z") })).toBe(true);
    expect(recordFunnelStep("G", "all_fifteen_finished", { now: new Date("2025-11-15T20:00:00Z") })).toBe(true);
    await flushFunnelCounts();
    expect(window.localStorage.getItem("bl_608a_step_sent_G_all_fifteen_finished")).toBe("1");
    expect(window.localStorage.getItem("bl_608a_step_sent_G_tell_app")).toBeNull();

    // 3. Once accepted, tell_app is marked sent and never re-queued.
    fetchMock.mockResolvedValueOnce({
      ok: true,
      status: 202,
      json: async () => ({ accepted: 1, refused: [] }),
    } as unknown as Response);
    expect(recordFunnelStep("G", "tell_app", { now: new Date("2025-11-15T20:00:00Z") })).toBe(true);
    await flushFunnelCounts();
    expect(window.localStorage.getItem("bl_608a_step_sent_G_tell_app")).toBe("1");
    expect(recordFunnelStep("G", "tell_app", { now: new Date("2025-11-15T20:00:00Z") })).toBe(false);
  });

  it("matches every step in backend/app/routes/funnel.py FUNNEL_STEPS with zero drift", () => {
    const backendPath = join(__dirname, "..", "..", "..", "backend", "app", "routes", "funnel.py");
    const src = readFileSync(backendPath, "utf8");
    const match = src.match(/FUNNEL_STEPS\s*:\s*Tuple\[str,\s*\.\.\.\]\s*=\s*\(([\s\S]*?)\)/);
    expect(match).not.toBeNull();
    const backendSteps = Array.from(match![1].matchAll(/"([^"]+)"/g), (m) => m[1]);
    expect(backendSteps.length).toBeGreaterThan(20);
    expect(new Set(FUNNEL_STEPS)).toEqual(new Set(backendSteps));
    expect(FUNNEL_STEPS.length).toBe(backendSteps.length);
  });
});
