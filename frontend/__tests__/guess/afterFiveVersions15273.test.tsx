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
import { GUESS_PACK } from "@/lib/guess/pack";
import { saveBetCheckAnswer } from "@/lib/guess/storage";
import type { GamePack } from "@/lib/guess/types";
import { AFTER_FIVE_TEST, resetVersionsForTests } from "@/lib/guess/versions";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const DAY = "2025-11-18";
const PACK: GamePack = { ...GUESS_PACK, id: DAY, code: "after5" };
const AD = "/guess?utm_source=meta&utm_medium=paid_social&utm_campaign=made_up&utm_content=ad_a";

describe("#15273: three ways on from an ad visitor's five-card score", () => {
  const realFetch = globalThis.fetch;
  const realScrollTo = window.scrollTo;
  let host: HTMLDivElement;
  let root: ReturnType<typeof createRoot> | null = null;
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
      .filter((message) => message.test === AFTER_FIVE_TEST)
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
    resetDailyFunnelAttributionForTests();
    saveBetCheckAnswer("no");
    window.scrollTo = jest.fn();
    globalThis.fetch = jest.fn(async (input: RequestInfo | URL) => {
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

  test.each([
    [0, "a", "Play 10 more to rank", "Finish all 15 to get on today's leaderboard.", null],
    [0.4, "b", "Answer card 6", null, PACK.cards[5].prompt],
    [0.9, "c", "Play 5 more", "Then you get your next score. All 15 put you on today's leaderboard.", null],
  ])("a roll of %s shows version %s: %s", async (roll, version, button, note, question) => {
    jest.spyOn(Math, "random").mockReturnValue(roll);
    await open(AD);
    await playToScore();
    expect(find("five-card-score")).not.toBeNull();
    expect(find("round-button")?.textContent).toBe(button);
    expect(find("five-card-rank-note")?.textContent ?? null).toBe(note);
    expect(find("five-card-next-question")?.textContent ?? null).toBe(question);
    // On a short phone the question's room comes from the line above it, and only in that version.
    const line = find("five-card-played")?.closest("div")?.className;
    if (question === null) expect(line).not.toContain("[@media(max-height:599px)]:hidden");
    else expect(line).toContain("[@media(max-height:599px)]:hidden");
    expect(counted()).toEqual([[version, "five_card_result"]]);

    // Every way on leads to card 6, counting both general card_6 and matched five_card_continue.
    await click("round-button");
    expect(find("prompt")?.textContent).toBe(PACK.cards[5].prompt);
    await answer();
    await settle(() => counted().length > 1);
    expect(counted()).toEqual([[version, "five_card_result"], [version, "card_6"]]);
    const funnel = jest.mocked(globalThis.fetch).mock.calls.filter(([input]) => String(input).includes("/api/guess/funnel/event"));
    const funnelSteps = funnel.map(([, init]) => JSON.parse(String(init?.body)).step);
    expect(funnelSteps.filter((s) => s === "card_6")).toHaveLength(1);
    expect(funnelSteps.filter((s) => s === "five_card_continue")).toHaveLength(1);
  });

  it("shows the same version after a reload, counted once", async () => {
    const random = jest.spyOn(Math, "random").mockReturnValue(0.9);
    await open(AD);
    await playToScore();
    await close();
    resetVersionsForTests();
    random.mockReturnValue(0);
    await open("/guess");
    await click("carry-on");
    expect(find("round-button")?.textContent).toBe("Play 5 more");
    expect(counted()).toEqual([["c", "five_card_result"]]);
  });

  it("draws nothing for an ordinary visitor and never emits five_card_continue on card 6", async () => {
    await open("/guess?from=start");
    await playToScore();
    expect(find("five-card-result")).toBeNull();
    expect(find("round-button")?.textContent).toBe("On to Medium");
    expect(counted()).toEqual([]);
    await click("round-button");
    await answer();
    const funnel = jest.mocked(globalThis.fetch).mock.calls.filter(([input]) => String(input).includes("/api/guess/funnel/event"));
    const funnelSteps = funnel.map(([, init]) => JSON.parse(String(init?.body)).step);
    expect(funnelSteps).toContain("card_6");
    expect(funnelSteps).not.toContain("five_card_continue");
  });
});
