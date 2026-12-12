/** @jest-environment jsdom */
import {
  _resetFunnelQueueForTest,
  isReminderLandingPath,
  parseReminderLinkParams,
  recordFunnelStep,
  recordReminderArrival,
  recordReminderPlayed,
  resolveWebFunnelCampaign,
} from "@/lib/funnelCount";
import {
  _resetSignedInPlaySignalForTest,
  recordSignedInDailyPlaySignal,
} from "@/lib/guess/reminderPlaySignal";

describe("#15245 Child I — reminder link arrival and play counting", () => {
  const origFetch = globalThis.fetch;
  let fetchCalls: Array<{ url: string; init?: RequestInit }>;
  let visibilityStateValue: DocumentVisibilityState;

  beforeEach(() => {
    window.localStorage.clear();
    window.sessionStorage.clear();
    _resetFunnelQueueForTest();
    _resetSignedInPlaySignalForTest();
    fetchCalls = [];
    visibilityStateValue = "visible";
    Object.defineProperty(document, "visibilityState", {
      configurable: true,
      get: () => visibilityStateValue,
    });
    window.history.replaceState({}, "", "/");
    globalThis.fetch = jest.fn(async (url: string, init?: RequestInit) => {
      fetchCalls.push({ url: String(url), init });
      return { ok: true, status: 200, json: async () => ({ ok: true }) };
    }) as unknown as typeof fetch;
  });

  afterEach(() => {
    _resetFunnelQueueForTest();
    _resetSignedInPlaySignalForTest();
    globalThis.fetch = origFetch;
  });

  function funnelBodies() {
    return fetchCalls
      .filter((c) => c.url.includes("/api/funnel/count"))
      .map((c) => ({
        init: c.init,
        body: JSON.parse(String(c.init?.body ?? "{}")) as Record<string, unknown>,
      }));
  }

  it("attributes only the last qualifying slot after two story taps while preserving existing acquisition campaign", async () => {
    const nov15 = new Date("2025-11-15T18:00:00Z"); // 10:00 AM PT on 2025-11-15
    // Existing returning browser with "invite" first acquisition campaign
    window.localStorage.setItem("bl_617a_first_campaign", "invite");

    // Tap 1: of1 story link on futures page
    window.history.replaceState({}, "", "/futures/60527938?c=of1&day=2025-11-15");
    expect(
      recordReminderArrival({
        pathname: "/futures/60527938",
        search: "?c=of1&day=2025-11-15",
        now: nov15,
      }),
    ).toBe(true);

    // Original acquisition campaign stays "invite"
    expect(resolveWebFunnelCampaign()).toBe("invite");
    expect(window.localStorage.getItem("bl_617a_first_campaign")).toBe("invite");

    // Tap 2: of2 story link on events page (last tap wins)
    window.history.replaceState({}, "", "/events/442100?c=of2&day=2025-11-15");
    expect(
      recordReminderArrival({
        pathname: "/events/442100",
        search: "?c=of2&day=2025-11-15",
        now: nov15,
      }),
    ).toBe(true);

    // Refresh on same slot/day emits no duplicate arrival
    expect(
      recordReminderArrival({
        pathname: "/events/442100",
        search: "?c=of2&day=2025-11-15",
        now: nov15,
      }),
    ).toBe(false);

    // First accepted answer on 2025-11-15 attributes play ONLY to of2
    window.history.replaceState({}, "", "/guess?c=ofgame&day=2025-11-15");
    expect(recordReminderPlayed("2025-11-15", { now: nov15 })).toBe(true);
    // Replaying / refreshing emits no second play
    expect(recordReminderPlayed("2025-11-15", { now: nov15 })).toBe(false);

    await Promise.resolve();

    const posts = funnelBodies();
    expect(posts).toHaveLength(3);
    for (const p of posts) {
      expect(p.init?.credentials).toBe("omit");
    }
    expect(posts.map((p) => [p.body.step, p.body.campaign, p.body.day_pt])).toEqual([
      ["reminder_arrived", "of1", "2025-11-15"],
      ["reminder_arrived", "of2", "2025-11-15"],
      ["reminder_played", "of2", "2025-11-15"],
    ]);

    // Ordinary acquisition campaign on subsequent general funnel steps stays "invite"
    expect(recordFunnelStep("G", "easy_finished", { now: nov15, flushImmediately: true })).toBe(true);
    const allPosts = funnelBodies();
    const lastItems = Array.isArray(allPosts[3].body.items)
      ? (allPosts[3].body.items as Array<{ campaign?: string }>)
      : [allPosts[3].body as { campaign?: string }];
    expect(lastItems[0].campaign).toBe("invite");
  });

  it("ignores hidden/prefetch pages until visible, and counts on visibility change", () => {
    const nov15 = new Date("2025-11-15T18:00:00Z");
    visibilityStateValue = "hidden";

    expect(
      recordReminderArrival({
        pathname: "/collections/weekend-slate",
        search: "?c=of3&day=2025-11-15",
        now: nov15,
      }),
    ).toBe(false);
    expect(funnelBodies()).toHaveLength(0);

    // Tab becomes visible -> arrival emits once
    visibilityStateValue = "visible";
    document.dispatchEvent(new Event("visibilitychange"));
    expect(funnelBodies()).toHaveLength(1);
    expect(funnelBodies()[0].body).toMatchObject({
      step: "reminder_arrived",
      campaign: "of3",
      day_pt: "2025-11-15",
      door: "G",
      app_version: "web",
      count: 1,
    });
  });

  it("expires yesterday's tap on direct visit tomorrow and does not credit an old email opened on a new day", () => {
    const day1 = new Date("2025-11-15T18:00:00Z");
    const day2 = new Date("2025-11-16T18:00:00Z");

    // Player taps on Nov 15 without playing
    recordReminderArrival({
      pathname: "/guess",
      search: "?c=ofgame&day=2025-11-15",
      now: day1,
    });

    // Direct visit tomorrow (Nov 16) playing Nov 16 game -> expired, zero play
    expect(recordReminderPlayed("2025-11-16", { now: day2 })).toBe(false);

    // Old email (day=2025-11-15) opened on Nov 16 counts arrival for that edition,
    // but playing Nov 16's edition never credits Nov 15.
    expect(
      recordReminderArrival({
        pathname: "/guess",
        search: "?c=of1&day=2025-11-15",
        now: day2,
      }),
    ).toBe(true);
    expect(recordReminderPlayed("2025-11-16", { now: day2 })).toBe(false);

    const playedPosts = funnelBodies().filter((p) => p.body.step === "reminder_played");
    expect(playedPosts).toHaveLength(0);
  });

  it("ignores unknown codes, stop tokens, missing dates, and non-matching routes; never leaks PII or board codes", () => {
    expect(parseReminderLinkParams("?c=unknown&day=2025-11-15")).toBeNull();
    expect(parseReminderLinkParams("?c=of1&day=bad-date")).toBeNull();
    expect(parseReminderLinkParams("?c=of1&stop=secret-tok&email=a@b.com&group=abc123&day=2025-11-15")).toEqual({
      slot: "of1",
      day: "2025-11-15",
    });
    expect(isReminderLandingPath("/guess")).toBe(true);
    expect(isReminderLandingPath("/futures/60527938")).toBe(true);
    expect(isReminderLandingPath("/events/442100")).toBe(true);
    expect(isReminderLandingPath("/collections/top")).toBe(true);
    expect(isReminderLandingPath("/privacy")).toBe(false);

    const serializedBefore = funnelBodies();
    expect(serializedBefore).toHaveLength(0);
  });

  it("sends signed-in Child G play-day signal separately from anonymous /api/funnel/count once per day", async () => {
    const getToken = jest.fn(async () => "jwt-token-maya");

    const ok1 = await recordSignedInDailyPlaySignal("2025-11-15", {
      userKey: "u-maya",
      getToken,
    });
    const ok2 = await recordSignedInDailyPlaySignal("2025-11-15", {
      userKey: "u-maya",
      getToken,
    });

    expect(ok1).toBe(true);
    expect(ok2).toBe(false);
    expect(getToken).toHaveBeenCalledTimes(1);

    const playCalls = fetchCalls.filter((c) => c.url.includes("/api/guess/me/play-day"));
    expect(playCalls).toHaveLength(1);
    expect(playCalls[0].init?.method).toBe("POST");
    expect((playCalls[0].init?.headers as Record<string, string>)?.Authorization).toBe("Bearer jwt-token-maya");
    expect(JSON.parse(String(playCalls[0].init?.body))).toEqual({
      day: "2025-11-15",
      source: "first_answer",
    });
    expect(funnelBodies()).toHaveLength(0);
  });

  it("flushes reminder counts separately from ordinary funnel steps so a 422 on reminder never drops ordinary steps", async () => {
    const nov15 = new Date("2025-11-15T18:00:00Z");
    globalThis.fetch = jest.fn(async (url: string, init?: RequestInit) => {
      const s = String(url);
      fetchCalls.push({ url: s, init });
      const parsed = JSON.parse(String(init?.body ?? "{}")) as { step?: string };
      if (parsed.step === "reminder_arrived" || parsed.step === "reminder_played") {
        return { ok: false, status: 422, json: async () => ({ detail: "rejected reminder" }) };
      }
      return { ok: true, status: 200, json: async () => ({ ok: true }) };
    }) as unknown as typeof fetch;

    recordFunnelStep("G", "first_card_answered", { now: nov15 });
    recordReminderArrival({
      pathname: "/guess",
      search: "?c=ofgame&day=2025-11-15",
      now: nov15,
      flushImmediately: true,
    });

    await Promise.resolve();
    await Promise.resolve();

    const posts = funnelBodies();
    expect(posts).toHaveLength(2);
    expect(posts[0].body.step).toBe("first_card_answered");
    expect(posts[1].body.step).toBe("reminder_arrived");
  });

  it("retries signed-in daily play signal after 404/network error and writes localStorage only after res.ok", async () => {
    const getToken = jest.fn(async () => "jwt-token-maya");
    let attempt = 0;
    globalThis.fetch = jest.fn(async (url: string, init?: RequestInit) => {
      attempt += 1;
      fetchCalls.push({ url: String(url), init });
      if (attempt === 1) {
        return { ok: false, status: 404, json: async () => ({ detail: "Not found" }) };
      }
      if (attempt === 2) {
        throw new Error("Network unavailable");
      }
      return { ok: true, status: 200, json: async () => ({ ok: true }) };
    }) as unknown as typeof fetch;

    expect(
      await recordSignedInDailyPlaySignal("2025-11-15", { userKey: "u-maya", getToken }),
    ).toBe(false);
    expect(window.localStorage.getItem("bl_15245_signed_play_v1:2025-11-15")).toBeNull();

    expect(
      await recordSignedInDailyPlaySignal("2025-11-15", { userKey: "u-maya", getToken }),
    ).toBe(false);
    expect(window.localStorage.getItem("bl_15245_signed_play_v1:2025-11-15")).toBeNull();

    expect(
      await recordSignedInDailyPlaySignal("2025-11-15", { userKey: "u-maya", getToken }),
    ).toBe(true);
    expect(window.localStorage.getItem("bl_15245_signed_play_v1:2025-11-15")).toBe("u-maya:2025-11-15");

    // Once acknowledged, a fourth call does not re-POST.
    expect(
      await recordSignedInDailyPlaySignal("2025-11-15", { userKey: "u-maya", getToken }),
    ).toBe(false);
    expect(fetchCalls.filter((c) => c.url.includes("/api/guess/me/play-day"))).toHaveLength(3);
  });
});
