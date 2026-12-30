/** @jest-environment jsdom */
import React, { act } from "react";
import { createRoot } from "react-dom/client";

// No version of card 1 is drawn here, so every ad visitor sees it as it was. `cardOneVersions15273` has the rest.
jest.mock("@/lib/guess/versions", () => ({ ...jest.requireActual("@/lib/guess/versions"), drawVersion: jest.fn() }));
jest.mock("@/hooks", () => ({
  usePageTracking: jest.fn(),
  useScrollDepth: jest.fn(),
  useEngagementTime: jest.fn(),
}));

import GuessPageClient from "@/app/guess/GuessPageClient";
import { checkAndRecordFunnelReturn } from "@/lib/funnelCount";
import { captureDailyFunnelAttribution, resetDailyFunnelAttributionForTests } from "@/lib/guess/dailyFunnelAttribution";
import {
  FIRST_DAY_GROUP_STORE,
  noteFirstDayStage,
  noteGameOpened,
  resetFirstDayGroupForTests,
} from "@/lib/guess/firstDayGroup";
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
/** Each message as "stages it adds" in short: after>reached, "back" for a return, "?" when unsure. */
const messages = () =>
  sent().map((m) => `${m.after ?? ""}>${m.reached}${m.returned ? " back" : ""}${m.unsure ? " ?" : ""}`);
const answers = async () => {
  for (let i = 0; i < 6; i++) await Promise.resolve();
};

/** What the game does when it opens, on a fresh page load. */
async function open(search: string, now: Date): Promise<void> {
  window.history.replaceState(null, "", `/guess${search}`);
  resetDailyFunnelAttributionForTests();
  resetFirstDayGroupForTests();
  captureDailyFunnelAttribution(search);
  noteGameOpened(now);
  checkAndRecordFunnelReturn("G", now);
  await answers();
}
async function reach(stage: "card_1" | "card_5" | "finish", now: Date): Promise<void> {
  noteFirstDayStage(stage, now);
  await answers();
}
const kept = () => JSON.parse(window.localStorage.getItem(FIRST_DAY_GROUP_STORE) ?? "null");
const reply = (status: number) => async () => ({ ok: status < 300, status, json: async () => ({}) }) as unknown as Response;

beforeEach(() => {
  window.localStorage.clear();
  window.sessionStorage.clear();
  resetDailyFunnelAttributionForTests();
  resetFirstDayGroupForTests();
  globalThis.fetch = jest.fn(reply(202)) as unknown as typeof fetch;
});

afterEach(() => {
  globalThis.fetch = realFetch;
  window.localStorage.clear();
  window.sessionStorage.clear();
  window.history.replaceState(null, "", "/");
  jest.restoreAllMocks();
});

describe("#15273: a new browser's first-day group", () => {
  it("counts each stage once, and a next-day return under the first day and the first link", async () => {
    await open(AD_LINK, DAY_ONE);
    await open(AD_LINK, DAY_ONE);
    await reach("card_1", DAY_ONE);
    await reach("card_1", DAY_ONE);
    await reach("card_5", DAY_ONE);
    expect(messages()).toEqual([">visit", "visit>card_1", "card_1>card_5"]);

    // The return comes by a friend's link. It still belongs to the ad.
    await open("?utm_source=share&utm_content=one_question", DAY_TWO);
    await open("", DAY_TWO);
    await reach("finish", DAY_TWO);
    expect(messages()).toEqual([">visit", "visit>card_1", "card_1>card_5", "card_5>card_5 back"]);
    for (const body of sent()) expect(body).toMatchObject({ first_day: "2025-11-18", ...AD_TAGS });
    expect(kept()).toBeNull();
  });

  it("tells a return by a second ad tap from one without", async () => {
    for (const [link, byAd] of [[AD_LINK, true], ["", false]] as const) {
      window.localStorage.clear();
      await open(AD_LINK, DAY_ONE);
      await open(link, DAY_TWO);
      expect(sent().at(-1)).toMatchObject({ returned: true, returned_by_ad: byAd });
    }

    // The ad's page stays open overnight, and Play opens the game again without the ad's link.
    window.localStorage.clear();
    await open(AD_LINK, DAY_ONE);
    window.history.replaceState(null, "", "/guess?from=start");
    noteGameOpened(DAY_TWO);
    expect(sent().at(-1)).toMatchObject({ ...AD_TAGS, returned: true, returned_by_ad: false });
    await answers();
  });

  it("brings a refused stage with the next one, and a refused return at the next opening", async () => {
    await open(AD_LINK, DAY_ONE);
    jest.mocked(globalThis.fetch).mockImplementation(reply(409));
    await reach("card_1", DAY_ONE);
    jest.mocked(globalThis.fetch).mockImplementation(reply(202));
    await reach("card_5", DAY_ONE);
    expect(messages()).toEqual([">visit", "visit>card_1", "visit>card_5"]);

    jest.mocked(globalThis.fetch).mockImplementation(reply(409));
    await open("", DAY_TWO);
    jest.mocked(globalThis.fetch).mockImplementation(reply(202));
    await open("", DAY_THREE);
    expect(messages().slice(3)).toEqual(["card_5>card_5 back", "card_5>card_5 back"]);
    expect(kept()).toBeNull();
  });

  it("still counts the return when a refused first-day save lands the next day", async () => {
    jest.useFakeTimers({ doNotFake: ["nextTick", "setImmediate", "queueMicrotask"], now: DAY_ONE });
    try {
      await open(AD_LINK, DAY_ONE);
      jest.mocked(globalThis.fetch).mockImplementationOnce(reply(409));
      await reach("card_1", DAY_ONE);
      // The tab sleeps overnight, and its retry runs when it wakes.
      jest.setSystemTime(DAY_TWO);
      jest.advanceTimersByTime(5_000);
      await answers();
      expect(messages()).toEqual([">visit", "visit>card_1", "visit>card_1"]);
      await open("?from=start", DAY_TWO);
      expect(messages().slice(3)).toEqual(["card_1>card_1 back"]);
      expect(kept()).toBeNull();
    } finally {
      jest.useRealTimers();
    }
  });

  it("sends one message at a time, and says it is unsure after one that got no answer", async () => {
    let answer: (response: Response) => void = () => {};
    jest.mocked(globalThis.fetch).mockImplementationOnce(() => new Promise((resolve) => (answer = resolve)));
    await open(AD_LINK, DAY_ONE);
    await reach("card_1", DAY_ONE);
    await reach("card_5", DAY_ONE);
    expect(messages()).toEqual([">visit"]);
    answer({ ok: true, status: 202 } as Response);
    await answers();
    expect(messages()).toEqual([">visit", "visit>card_5"]);

    // The page closes before the next answer comes.
    jest.mocked(globalThis.fetch).mockImplementationOnce(() => new Promise(() => {}));
    await reach("finish", DAY_ONE);
    await open("", DAY_ONE);
    expect(messages().slice(2)).toEqual(["card_5>finish", "card_5>finish ?"]);

    jest.mocked(globalThis.fetch).mockRejectedValueOnce(new TypeError("offline"));
    await open("", DAY_TWO);
    await open("", DAY_TWO);
    expect(messages().slice(4)).toEqual(["finish>finish back", "finish>finish back ?"]);

    // The server lost its own confirmation.
    window.localStorage.clear();
    jest.mocked(globalThis.fetch).mockImplementationOnce(reply(503));
    await open(AD_LINK, DAY_ONE);
    await reach("card_1", DAY_ONE);
    expect(messages().slice(6)).toEqual([">visit", ">card_1 ?"]);
  });

  it("keeps a named campaign, so test visits stay out of the players' groups", async () => {
    await open("?c=test", DAY_ONE);
    expect(sent()[0]).toMatchObject({ utm_source: "direct", utm_campaign: "test" });
    window.localStorage.clear();
    window.sessionStorage.clear();
    await open(`${AD_LINK}&c=m01`, DAY_ONE);
    expect(sent()[1]).toMatchObject({ ...AD_TAGS, utm_campaign: "m01" });
  });

  it("counts no return after a day away, and forgets the group", async () => {
    await open(AD_LINK, DAY_ONE);
    await open(AD_LINK, DAY_THREE);
    expect(messages()).toEqual([">visit"]);
    expect(kept()).toBeNull();
    await reach("card_1", DAY_THREE);
    expect(messages()).toEqual([">visit"]);
  });

  it("puts a browser that had played before in no group", async () => {
    checkAndRecordFunnelReturn("G", DAY_ONE);
    await open(AD_LINK, DAY_TWO);
    await reach("card_1", DAY_TWO);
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
    resetFirstDayGroupForTests();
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
      if (String(input).includes("2025-01-02")) {
        return { ok: false, status: 404, json: async () => ({ detail: "No game that day" }) } as unknown as Response;
      }
      const day = new Date().toISOString().slice(0, 10);
      const body = String(input).includes("/api/guess/today")
        ? { day, today_day: day, is_today: true, edition_code: PACK.code, pack: { ...PACK, id: day } }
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
    expect(messages()).toEqual([">visit"]);
    await act(async () => host.querySelector<HTMLElement>('[data-testid="card"] [data-testid^="tap-"]')?.click());
    await act(answers);
    expect(messages()).toEqual([">visit", "visit>card_1"]);

    await act(async () => root?.unmount());
    jest.setSystemTime(DAY_TWO);
    await openPage("/guess?from=start");
    expect(messages()).toEqual([">visit", "visit>card_1", "card_1>card_1 back"]);
    expect(sent()[2]).toMatchObject({ first_day: "2025-11-18", ...AD_TAGS });
  });

  it("counts someone whose link was to a day that is gone and who gets today's cards", async () => {
    await openPage("/guess?day=2025-01-02&utm_source=share&utm_content=old_link");
    expect(messages()).toEqual([">visit"]);
    expect(sent()[0]).toMatchObject({ utm_source: "share", utm_content: "old_link" });
  });
});
