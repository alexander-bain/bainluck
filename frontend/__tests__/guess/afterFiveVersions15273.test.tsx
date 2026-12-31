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
import { coinEntry, emptyEntry, stepScore } from "@/lib/guess/engine";
import { INVITE_TEST } from "@/lib/guess/fiveCardInvite";
import { saveBetCheckAnswer } from "@/lib/guess/storage";
import type { GamePack } from "@/lib/guess/types";
import { AFTER_FIVE_TEST, resetVersionsForTests } from "@/lib/guess/versions";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const DAY = "2025-11-18";
const PACK: GamePack = { ...GUESS_PACK, id: DAY, code: "after5" };
/** The first choice on every card. */
const RIGHT = stepScore(PACK, { ...emptyEntry(PACK, "You", "here"), guesses: PACK.cards.map((_, i) => (i < 5 ? 0 : null)) }, 0).right;
const AD = "/guess?utm_source=meta&utm_medium=paid_social&utm_campaign=made_up&utm_content=ad_a";

describe("#15273: an ad visitor's five-card score, on its own screen or in a bar above card 6", () => {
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
  function counted(test: string = AFTER_FIVE_TEST): string[][] {
    return jest
      .mocked(globalThis.fetch)
      .mock.calls.filter(([input]) => String(input).includes("/api/guess/versions/step"))
      .map(([, init]) => JSON.parse(String(init?.body)))
      .filter((message) => message.test === test)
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

  /** Every count this visit sent to the Daily funnel, which has no version in it. */
  const funnel = (): string[] =>
    jest
      .mocked(globalThis.fetch)
      .mock.calls.filter(([input]) => String(input).includes("/api/guess/funnel/event"))
      .map(([, init]) => JSON.parse(String(init?.body)).step);

  it("a: the score has its own screen, and its button leads to card 6", async () => {
    jest.spyOn(Math, "random").mockReturnValue(0);
    await open(AD);
    for (let i = 0; i < 5; i++) {
      await answer();
      if (i < 4) await click("next-button");
    }
    expect(find("next-button")?.textContent).toBe("See your score");
    expect(counted()).toEqual([]);
    await click("next-button");
    expect(find("five-card-score")?.textContent).toBe(`You got ${RIGHT} of 5`);
    expect(find("round-button")?.textContent).toBe("Play 5 more");
    expect(find("five-card-rank-note")?.textContent).toBe("Then you get your next score. All 15 put you on today's leaderboard.");
    expect(counted()).toEqual([["a", "five_card_result"]]);
    expect(counted(INVITE_TEST)).toEqual([["a", "five_card_result"]]);

    // Counted for everyone as card_6, and as five_card_continue for a visit that had its score.
    await click("round-button");
    expect(find("prompt")?.textContent).toBe(PACK.cards[5].prompt);
    expect(find("five-card-bar")).toBeNull();
    expect(find("board")).not.toBeNull();
    await answer();
    await settle(() => counted().length > 1);
    expect(counted()).toEqual([["a", "five_card_result"], ["a", "card_6"]]);
    expect(funnel().filter((step) => step === "card_6")).toHaveLength(1);
    expect(funnel().filter((step) => step === "five_card_continue")).toHaveLength(1);
  });

  it("b: the game goes straight on, with the score in a bar above card 6", async () => {
    jest.spyOn(Math, "random").mockReturnValue(0.9);
    await open(AD);
    for (let i = 0; i < 5; i++) {
      await answer();
      expect(find("next-button")?.textContent).toBe("Next card");
      await click("next-button");
    }
    expect(find("five-card-result")).toBeNull();
    expect(find("prompt")?.textContent).toBe(PACK.cards[5].prompt);
    expect(find("five-card-bar-score")?.textContent).toBe(`You got ${RIGHT} of 5`);
    expect(find("five-card-bar-note")?.textContent).toBe("You can stop here, or play 5 more.");
    // The bar takes the place of the board and the marks, so the answers stay as high as before.
    expect(find("board")).toBeNull();
    expect(find("card-progress-marks")).toBeNull();
    // The score was reached, so both versions divide by the same step. Nobody drew an invitation.
    expect(counted()).toEqual([["b", "five_card_result"]]);
    expect(counted(INVITE_TEST)).toEqual([]);
    expect(funnel().filter((step) => step === "five_card_result")).toHaveLength(1);

    // Only card 6 has it.
    await answer();
    expect(find("five-card-bar")).toBeNull();
    expect(find("board")).not.toBeNull();
    await settle(() => counted().length > 1);
    expect(counted()).toEqual([["b", "five_card_result"], ["b", "card_6"]]);
    // The bar's score is one they reached too, so going on from it counts the same.
    expect(funnel().filter((step) => step === "five_card_continue")).toHaveLength(1);
    await click("next-button");
    expect(find("prompt")?.textContent).toBe(PACK.cards[6].prompt);
    expect(find("five-card-bar")).toBeNull();
  });

  it("b: the bar opens the whole score, with the share and Pure Luck, and its button leads back", async () => {
    jest.spyOn(Math, "random").mockReturnValue(0.9);
    await open(AD);
    await playToScore();
    await click("five-card-bar-open");
    expect(find("five-card-score")?.textContent).toBe(`You got ${RIGHT} of 5`);
    const pureLuck = stepScore(PACK, coinEntry(PACK), 0).right;
    expect(find("five-card-pure-luck")?.textContent).toContain(pureLuck === RIGHT ? "You tied" : `got ${pureLuck}.`);
    // Not in the test of the three ways to ask, so the friend must not arrive as one of theirs.
    const share = jest.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "share", { configurable: true, value: share });
    await click("ask-a-friend-send");
    Reflect.deleteProperty(navigator, "share");
    expect(new URL(share.mock.calls[0][0].url).searchParams.get("utm_content")).toBe("five_card_surprise_bar");
    expect(find("five-card-stop-note")?.textContent).toBe("You can stop here.");

    await click("round-button");
    expect(find("prompt")?.textContent).toBe(PACK.cards[5].prompt);
    expect(find("five-card-bar")).not.toBeNull();
    // None of the five answers was lost or asked for again, and nothing was counted twice.
    expect(find("five-card-bar-score")?.textContent).toBe(`You got ${RIGHT} of 5`);
    expect(counted()).toEqual([["b", "five_card_result"], ["b", "five_card_share"]]);
    expect(funnel().filter((step) => step === "five_card_result")).toHaveLength(1);
  });

  it("a bar shown by the link's own ?look=b counts nobody, on either side of a share", async () => {
    jest.spyOn(Math, "random").mockReturnValue(0);
    await open(`${AD}&look=b`);
    await playToScore();
    await click("five-card-bar-open");
    const share = jest.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "share", { configurable: true, value: share });
    await click("ask-a-friend-send");
    Reflect.deleteProperty(navigator, "share");
    expect(new URL(share.mock.calls[0][0].url).searchParams.get("utm_content")).toBe("five_card_surprise_other");
    expect(counted()).toEqual([]);
  });

  it("b: time on card 6 counts before and after a look at the score, and the look doesn't", async () => {
    const wait = (seconds: number) => jest.setSystemTime(Date.now() + seconds * 1000);
    jest.spyOn(Math, "random").mockReturnValue(0.9);
    await open(AD);
    await playToScore();
    wait(7);
    await click("five-card-bar-open");
    wait(13);
    await click("round-button");
    wait(2);
    await answer();
    // Each click here takes a second on both sides: 1 + 7 + 1 before the look, 1 + 2 + 1 after it.
    const kept = Object.values({ ...window.localStorage }).find((value) => value.includes('"times"'));
    expect(JSON.parse(kept ?? "{}").here[0].times[1]).toBe(13);
  });

  it("b: a double tap on Next card doesn't open the score", async () => {
    jest.spyOn(Math, "random").mockReturnValue(0.9);
    await open(AD);
    for (let i = 0; i < 5; i++) {
      await answer();
      if (i < 4) await click("next-button");
    }
    jest.setSystemTime(Date.now() + 1000);
    await act(async () => find("next-button")?.click());
    await act(async () => find("five-card-bar-open")?.click());
    expect(find("five-card-bar")).not.toBeNull();
    expect(find("five-card-result")).toBeNull();
  });

  it("b: a reload on card 6 brings the bar back, counted once", async () => {
    const random = jest.spyOn(Math, "random").mockReturnValue(0.9);
    await open(AD);
    await playToScore();
    await close();
    resetVersionsForTests();
    random.mockReturnValue(0);
    await open("/guess");
    await click("carry-on");
    expect(find("five-card-bar-score")?.textContent).toBe(`You got ${RIGHT} of 5`);
    expect(counted()).toEqual([["b", "five_card_result"]]);
  });

  it("draws nothing for an ordinary visitor, and card 6 is not a way on from the score", async () => {
    // As if the roll were the bar's: it is never made.
    jest.spyOn(Math, "random").mockReturnValue(0.9);
    await open("/guess?from=start");
    await playToScore();
    expect(find("five-card-result")).toBeNull();
    expect(find("five-card-bar")).toBeNull();
    expect(find("round-button")?.textContent).toBe("On to Medium");
    expect(counted()).toEqual([]);
    await click("round-button");
    await answer();
    expect(funnel()).toContain("card_6");
    expect(funnel()).not.toContain("five_card_continue");
  });
});
