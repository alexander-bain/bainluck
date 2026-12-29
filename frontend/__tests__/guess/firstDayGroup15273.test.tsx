/** @jest-environment jsdom */
import React, { act } from "react";
import { createRoot } from "react-dom/client";

jest.mock("@/hooks", () => ({
  usePageTracking: jest.fn(),
  useScrollDepth: jest.fn(),
  useEngagementTime: jest.fn(),
}));

import GuessPageClient from "@/app/guess/GuessPageClient";
import { checkAndRecordFunnelReturn } from "@/lib/funnelCount";
import { captureDailyFunnelAttribution, resetDailyFunnelAttributionForTests } from "@/lib/guess/dailyFunnelAttribution";
import { FIRST_DAY_GROUP_STORE, noteFirstDayStage, noteGameOpened } from "@/lib/guess/firstDayGroup";
import { GUESS_PACK } from "@/lib/guess/pack";
import type { GamePack } from "@/lib/guess/types";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const DAY_ONE = new Date("2025-11-18T19:00:00Z");
const DAY_TWO = new Date("2025-11-19T19:00:00Z");
const DAY_THREE = new Date("2025-11-20T19:00:00Z");
const AD_LINK = "?utm_source=meta&utm_medium=paid&utm_campaign=made_up&utm_content=ad_a";
const AD_TAGS = { utm_source: "meta", utm_medium: "paid", utm_campaign: "made_up", utm_content: "ad_a" };

const realFetch = globalThis.fetch;

function sent(): Record<string, unknown>[] {
  return jest
    .mocked(globalThis.fetch)
    .mock.calls.filter(([input]) => String(input).includes("/api/guess/funnel/first-day"))
    .map(([, init]) => JSON.parse(String(init?.body)));
}
const events = () => sent().map((body) => body.event);

/** What the game does when it opens, on a fresh page load. */
function open(search: string, now: Date): void {
  resetDailyFunnelAttributionForTests();
  captureDailyFunnelAttribution(search);
  noteGameOpened(now);
  checkAndRecordFunnelReturn("G", now);
}

beforeEach(() => {
  window.localStorage.clear();
  window.sessionStorage.clear();
  resetDailyFunnelAttributionForTests();
  globalThis.fetch = jest.fn(async () => ({ ok: true, status: 202, json: async () => ({}) })) as unknown as typeof fetch;
});

afterEach(() => {
  globalThis.fetch = realFetch;
  window.localStorage.clear();
  jest.restoreAllMocks();
});

describe("#15273: a new browser's first-day group", () => {
  it("counts each stage once, and a next-day return under the first day and the first link", () => {
    open(AD_LINK, DAY_ONE);
    open(AD_LINK, DAY_ONE);
    noteFirstDayStage("card_1", DAY_ONE);
    noteFirstDayStage("card_1", DAY_ONE);
    noteFirstDayStage("card_5", DAY_ONE);
    expect(events()).toEqual(["visit", "card_1", "card_5"]);

    // The return comes by a friend's link. It still belongs to the ad.
    open("?utm_source=share&utm_content=one_question", DAY_TWO);
    open("", DAY_TWO);
    noteFirstDayStage("finish", DAY_TWO);
    expect(events()).toEqual(["visit", "card_1", "card_5", "back_card_5"]);
    for (const body of sent()) expect(body).toEqual({ event: body.event, first_day: "2025-11-18", ...AD_TAGS });
    expect(window.localStorage.getItem(FIRST_DAY_GROUP_STORE)).toBeNull();
  });

  it("counts no return after a day away, and forgets the group", () => {
    open(AD_LINK, DAY_ONE);
    open(AD_LINK, DAY_THREE);
    expect(events()).toEqual(["visit"]);
    expect(window.localStorage.getItem(FIRST_DAY_GROUP_STORE)).toBeNull();
    noteFirstDayStage("card_1", DAY_THREE);
    expect(events()).toEqual(["visit"]);
  });

  it("puts a browser that had played before in no group", () => {
    checkAndRecordFunnelReturn("G", DAY_ONE);
    open(AD_LINK, DAY_TWO);
    noteFirstDayStage("card_1", DAY_TWO);
    expect(sent()).toEqual([]);
  });

  it("puts a browser that can't keep anything in no group, and never breaks the game", () => {
    jest.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new Error("blocked");
    });
    expect(() => {
      noteGameOpened(DAY_ONE);
      noteFirstDayStage("card_1", DAY_ONE);
    }).not.toThrow();
    expect(sent()).toEqual([]);
  });
});

describe("#15273: the game tells it what happened", () => {
  const PACK: GamePack = { ...GUESS_PACK, id: "2025-11-18", code: "firstday" };
  const realScrollTo = window.scrollTo;
  let host: HTMLDivElement;
  let root: ReturnType<typeof createRoot> | null = null;
  const find = (testId: string) => host.querySelector<HTMLElement>(`[data-testid="${testId}"]`);

  async function openPage(address: string): Promise<void> {
    resetDailyFunnelAttributionForTests();
    window.history.replaceState(null, "", address);
    root = createRoot(host);
    await act(async () => root?.render(<GuessPageClient />));
    for (let i = 0; i < 35 && !find("card") && !find("guess-home-container"); i++) {
      await act(async () => {
        await Promise.resolve();
        await Promise.resolve();
      });
    }
  }

  beforeEach(() => {
    jest.useFakeTimers({
      doNotFake: ["nextTick", "setImmediate", "clearImmediate", "setTimeout", "clearTimeout", "queueMicrotask"],
      now: DAY_ONE,
    });
    window.scrollTo = jest.fn();
    globalThis.fetch = jest.fn(async (input: RequestInfo | URL) => {
      const today = String(input).includes("/api/guess/today");
      const body = today
        ? { day: PACK.id, today_day: PACK.id, is_today: true, edition_code: PACK.code, pack: PACK }
        : { entries: [] };
      return { ok: true, status: 200, json: async () => body } as unknown as Response;
    }) as typeof fetch;
    host = document.body.appendChild(document.createElement("div"));
  });

  afterEach(async () => {
    if (root) await act(async () => root?.unmount());
    root = null;
    host.remove();
    window.scrollTo = realScrollTo;
    window.history.replaceState(null, "", "/");
    jest.useRealTimers();
  });

  it("counts an ad visitor's opening and card 1, then their return", async () => {
    await openPage(`/guess${AD_LINK}`);
    expect(events()).toEqual(["visit"]);
    await act(async () => host.querySelector<HTMLElement>('[data-testid="card"] [data-testid^="tap-"]')?.click());
    expect(events()).toEqual(["visit", "card_1"]);

    await act(async () => root?.unmount());
    jest.setSystemTime(DAY_TWO);
    await openPage("/guess");
    expect(events()).toEqual(["visit", "card_1", "back_card_1"]);
    expect(sent()[2]).toEqual({ event: "back_card_1", first_day: "2025-11-18", ...AD_TAGS });
  });
});
