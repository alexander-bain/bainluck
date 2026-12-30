/** @jest-environment jsdom */
import React, { act } from "react";
import { createRoot } from "react-dom/client";

jest.mock("@/hooks", () => ({
  usePageTracking: jest.fn(),
  useScrollDepth: jest.fn(),
  useEngagementTime: jest.fn(),
}));

import GuessPageClient from "@/app/guess/GuessPageClient";
import { resetDailyFunnelAttributionForTests } from "@/lib/guess/dailyFunnelAttribution";
import { FIRST_DAY_GROUP_STORE, noteGameOpened, resetFirstDayGroupForTests } from "@/lib/guess/firstDayGroup";
import { GUESS_PACK } from "@/lib/guess/pack";
import { saveBetCheckAnswer } from "@/lib/guess/storage";
import { resetTomorrowFirstForTests } from "@/lib/guess/tomorrowFirst";
import type { GamePack } from "@/lib/guess/types";
import { resetVersionsForTests, TOMORROW_TEST } from "@/lib/guess/versions";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const DAY = "2025-11-18";
const PACK: GamePack = { ...GUESS_PACK, id: DAY, code: "after5" };
const LINE = "The Cubs win it all, or a robot walks on Mars";
const AD = "/guess?utm_source=meta&utm_medium=paid_social&utm_campaign=made_up&utm_content=ad_a";

describe("#15273: tomorrow's first card on an ad visitor's five-card score", () => {
  const realFetch = globalThis.fetch;
  const realScrollTo = window.scrollTo;
  let host: HTMLDivElement;
  let root: ReturnType<typeof createRoot> | null = null;
  /** What the server says about tomorrow. Null is its 404. */
  let tomorrow: { day: string; short: string } | null;
  const find = (testId: string) => host.querySelector<HTMLElement>(`[data-testid="${testId}"]`);

  async function settle(done: () => boolean): Promise<void> {
    for (let i = 0; i < 35 && !done(); i++) {
      await act(async () => {
        for (let turn = 0; turn < 4; turn++) await Promise.resolve();
      });
    }
  }

  async function click(testId: string): Promise<void> {
    const el = find(testId);
    if (!el) throw new Error(`Nothing to click: ${testId}`);
    jest.setSystemTime(Date.now() + 1000);
    await act(async () => el.click());
    jest.setSystemTime(Date.now() + 1000);
  }

  async function open(address: string): Promise<void> {
    window.history.replaceState(null, "", address);
    root = createRoot(host);
    await act(async () => root?.render(<GuessPageClient />));
    await settle(() => ["card", "guess-home-container"].some((id) => find(id) !== null));
  }

  async function close(): Promise<void> {
    await act(async () => root?.unmount());
    root = null;
  }

  async function answer(): Promise<void> {
    await click("tap-0");
    if (find("lock-button")) await click("lock-button");
  }

  async function playToScore(): Promise<void> {
    for (let i = 0; i < 5; i++) {
      await answer();
      await click("next-button");
    }
  }

  /** What was counted for this test: version, then steps. */
  function counted(): string[][] {
    return jest
      .mocked(globalThis.fetch)
      .mock.calls.filter(([input]) => String(input).includes("/api/guess/versions/step"))
      .map(([, init]) => JSON.parse(String(init?.body)))
      .filter((message) => message.test === TOMORROW_TEST)
      .map((message) => [message.version, ...message.steps]);
  }

  beforeEach(() => {
    jest.useFakeTimers({
      doNotFake: ["nextTick", "setImmediate", "clearImmediate", "setTimeout", "clearTimeout", "queueMicrotask"],
      now: new Date(`${DAY}T19:00:00Z`),
    });
    window.localStorage.clear();
    window.sessionStorage.clear();
    resetVersionsForTests();
    resetTomorrowFirstForTests();
    resetFirstDayGroupForTests();
    resetDailyFunnelAttributionForTests();
    tomorrow = { day: "2025-11-19", short: LINE };
    saveBetCheckAnswer("no");
    window.scrollTo = jest.fn();
    globalThis.fetch = jest.fn(async (input: RequestInfo | URL) => {
      if (String(input).endsWith("/api/guess/tomorrow")) {
        return { ok: tomorrow !== null, status: tomorrow ? 200 : 404, json: async () => tomorrow ?? {} } as unknown as Response;
      }
      const body = String(input).includes("/api/guess/today")
        ? { day: DAY, today_day: DAY, is_today: true, edition_code: PACK.code, pack: PACK }
        : { entries: [] };
      return { ok: true, status: 200, json: async () => body } as unknown as Response;
    }) as typeof fetch;
    host = document.body.appendChild(document.createElement("div"));
  });

  afterEach(async () => {
    if (root) await close();
    host.remove();
    globalThis.fetch = realFetch;
    window.scrollTo = realScrollTo;
    window.localStorage.clear();
    window.sessionStorage.clear();
    window.history.replaceState(null, "", "/");
    jest.restoreAllMocks();
    jest.useRealTimers();
  });

  const asks = () =>
    jest.mocked(globalThis.fetch).mock.calls.filter(([input]) => String(input).endsWith("/api/guess/tomorrow")).length;
  const line = () => find("five-card-tomorrow")?.textContent ?? null;

  test.each([
    [0, "a", null],
    [0.9, "b", `First up tomorrow: ${LINE}`],
  ])("a roll of %s shows version %s", async (roll, version, words) => {
    jest.spyOn(Math, "random").mockReturnValue(roll);
    await open(AD);
    await playToScore();
    expect(find("five-card-score")).not.toBeNull();
    expect(line()).toBe(words);
    expect(counted()).toEqual([[version, "five_card_result"]]);
    expect(asks()).toBe(1);
    expect(JSON.parse(window.localStorage.getItem(FIRST_DAY_GROUP_STORE) ?? "{}").tomorrow).toBe(version);

    // The next day, the return says which score it had, and nothing before it did.
    const firstDay = () =>
      jest
        .mocked(globalThis.fetch)
        .mock.calls.filter(([input]) => String(input).includes("/api/guess/funnel/first-day"))
        .map(([, init]) => JSON.parse(String(init?.body)));
    for (const message of firstDay()) expect(message).not.toHaveProperty("tomorrow");
    resetFirstDayGroupForTests();
    noteGameOpened(new Date("2025-11-19T19:00:00Z"));
    expect(firstDay().at(-1)).toMatchObject({ returned: true, tomorrow: version });
  });

  test.each([
    ["the server has nothing settled", null],
    ["the answer is about another day", { day: "2025-11-20", short: LINE }],
    ["the answer has no words", { day: "2025-11-19", short: "" }],
    ["the line is too long for the screen", { day: "2025-11-19", short: "x".repeat(121) }],
  ])("says nothing and counts nobody when %s", async (_why, answer) => {
    tomorrow = answer;
    jest.spyOn(Math, "random").mockReturnValue(0.9);
    await open(AD);
    await playToScore();
    expect(find("five-card-score")).not.toBeNull();
    expect(line()).toBeNull();
    expect(counted()).toEqual([]);
  });

  it("is still there after a reload, counted once", async () => {
    const random = jest.spyOn(Math, "random").mockReturnValue(0.9);
    await open(AD);
    await playToScore();
    await close();
    resetVersionsForTests();
    resetTomorrowFirstForTests();
    random.mockReturnValue(0);
    await open("/guess");
    await click("carry-on");
    await settle(() => line() !== null);
    expect(line()).toBe(`First up tomorrow: ${LINE}`);
    expect(counted()).toEqual([["b", "five_card_result"]]);
  });

  it("asks and draws nothing for an ordinary visitor", async () => {
    await open("/guess?from=start");
    await playToScore();
    expect(line()).toBeNull();
    expect(asks()).toBe(0);
    expect(counted()).toEqual([]);
  });
});
