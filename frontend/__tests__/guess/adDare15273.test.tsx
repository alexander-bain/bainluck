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
import { fullGuess } from "@/lib/guess/engine";
import { friendQuestionFrom } from "@/lib/guess/oneQuestion";
import { noteOpenGame } from "@/lib/guess/rivalBoard";
import { saveBetCheckAnswer } from "@/lib/guess/storage";
import type { ChanceCard, FourCard, GamePack, PackCard, SideCard, VersusCard } from "@/lib/guess/types";
import { AD_DARE_TEST, resetVersionsForTests, SURPRISE_SEND_TEST, VERSIONS_STORE } from "@/lib/guess/versions";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const DAY = "2024-07-15";
const DARE = "Stump a friend on this one";
const base = (n: number) => ({
  id: `synthetic-${n}`,
  ours: false,
  topic: "Made up",
  emoji: "🪁",
  prompt: `Synthetic card ${n}`,
  short: `Short ${n}`,
  context: `Context ${n}`,
});
const option = (name: string, percent: number) => ({ label: `The ${name}`, short: name, emoji: "🪁", percent });
const side = (n: number, answer: number): SideCard => ({ ...base(n), kind: "side", flavor: "side", extras: [], answer });
const versus = (n: number, a: number, b: number): VersusCard => ({
  ...base(n),
  kind: "versus",
  flavor: "versus",
  options: [option("kite record", a), option("lantern parade", b)],
});
const four = (n: number, answer: number, options: number[]): FourCard => ({ ...base(n), kind: "four", flavor: "four", extras: [], answer, options });
const chance = (n: number, answer: number): ChanceCard => ({ ...base(n), kind: "chance", flavor: "straight", extras: [], answer });

// The second answer to card 1 is a shock. Cards 6 and 10 are bold ones to get right; nothing else that is
// right is worth a dare.
const CARDS: PackCard[] = [
  versus(1, 71, 18), side(2, 84), side(3, 36), versus(4, 30, 24), side(5, 67),
  four(6, 8, [8, 27, 55, 83]), four(7, 34, [12, 34, 58, 79]), four(8, 55, [5, 20, 55, 70]), four(9, 30, [30, 50, 65, 80]), four(10, 90, [3, 21, 47, 90]),
  chance(11, 42), chance(12, 63), chance(13, 51), chance(14, 58), chance(15, 39),
];
const RIGHT = CARDS.map(fullGuess);
/** A miss on card 6 that is too small to be a shock. */
const NEAR_SIX = 1;
const PACK: GamePack = {
  id: DAY,
  code: "p15273addare",
  asOf: "Mon Jul 15, 9:00 AM PT",
  perRound: 5,
  steps: ["Easy", "Medium", "Hard"].map((name) => ({ name, how: "Tap." })),
  coinTaps: CARDS.map((_, i) => (i < 10 ? 0 : null)),
  topics: [],
  cards: CARDS,
};
const AD = "/guess?utm_source=meta&utm_medium=paid_social&utm_campaign=made_up&utm_content=ad_a";
/** What `Math.random` gives for each version of every test. */
const ROLL = { a: 0, b: 0.9 };

describe("#15273: daring a friend from cards 6 to 15, for half of ad visitors", () => {
  const realFetch = globalThis.fetch;
  const realScrollTo = window.scrollTo;
  const realShare = (navigator as { share?: unknown }).share;
  let host: HTMLDivElement;
  let root: ReturnType<typeof createRoot> | null = null;
  let share: jest.Mock;
  const find = (testId: string) => host.querySelector<HTMLElement>(`[data-testid="${testId}"]`);
  const offer = () => find("send-row-button")?.textContent ?? null;
  const sent = (part: string) =>
    jest
      .mocked(globalThis.fetch)
      .mock.calls.filter(([input, init]) => String(input).includes(part) && init?.method === "POST")
      .map(([input, init]) => ({ url: String(input), body: JSON.parse(String(init?.body)) }));
  /** Every step counted for a test, as "version:step:ad". */
  const counted = (test: string): string[] =>
    sent("/api/guess/versions/step")
      .filter(({ body }) => body.test === test)
      .flatMap(({ body }) => body.steps.map((step: string) => `${body.version}:${step}:${body.utm_content}`));
  const drawn = (): string[] => Object.keys(JSON.parse(window.sessionStorage.getItem(VERSIONS_STORE) ?? "{}"));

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
  }

  async function open(address: string): Promise<void> {
    window.history.replaceState(null, "", address);
    root = createRoot(host);
    await act(async () => root?.render(<GuessPageClient />));
    await settle(() => ["card", "guess-home-container"].some((id) => find(id) !== null));
  }

  async function answer(pick: number): Promise<void> {
    const slider = host.querySelector<HTMLInputElement>('input[type="range"]');
    if (slider) {
      await act(async () => {
        Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set?.call(slider, String(pick));
        slider.dispatchEvent(new Event("input", { bubbles: true }));
      });
    } else {
      await click(`tap-${pick}`);
    }
    if (find("lock-button")) await click("lock-button");
    expect(find("reveal")).not.toBeNull();
  }

  async function onward(): Promise<void> {
    await click("next-button");
    if (find("round-button")) await click("round-button");
  }

  async function play(picks: number[]): Promise<void> {
    for (const pick of picks) {
      await answer(pick);
      await onward();
    }
  }

  beforeEach(() => {
    jest.useFakeTimers({
      doNotFake: ["nextTick", "setImmediate", "clearImmediate", "setTimeout", "clearTimeout", "queueMicrotask"],
      now: new Date(`${DAY}T19:00:00Z`),
    });
    window.localStorage.clear();
    window.sessionStorage.clear();
    noteOpenGame(null);
    resetVersionsForTests();
    resetDailyFunnelAttributionForTests();
    saveBetCheckAnswer("no");
    window.scrollTo = jest.fn();
    share = jest.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "share", { configurable: true, value: share });
    globalThis.fetch = jest.fn(async (input: RequestInfo | URL) => {
      const body = String(input).includes("/api/guess/today")
        ? { day: DAY, today_day: DAY, is_today: true, edition_code: PACK.code, pack: PACK }
        : { entries: [] };
      return { ok: true, status: 200, json: async () => body } as unknown as Response;
    }) as typeof fetch;
    host = document.body.appendChild(document.createElement("div"));
  });

  afterEach(async () => {
    if (root) await act(async () => root?.unmount());
    root = null;
    host.remove();
    jest.restoreAllMocks();
    globalThis.fetch = realFetch;
    window.scrollTo = realScrollTo;
    Object.defineProperty(navigator, "share", { configurable: true, value: realShare });
    window.localStorage.clear();
    window.sessionStorage.clear();
    window.history.replaceState(null, "", "/");
    jest.useRealTimers();
  });

  it.each(["a", "b"] as const)("leaves the first five cards alone, and draws nobody there: %s", async (version) => {
    jest.spyOn(Math, "random").mockReturnValue(ROLL[version]);
    await open(AD);
    await answer(1);
    // The shock on card 1 is the older test's, with its own words.
    expect(offer()).toBe(version === "b" ? "Ask a friend" : null);
    await onward();
    for (const pick of RIGHT.slice(1, 5)) {
      await answer(pick);
      expect(host.textContent).not.toContain(DARE);
      await onward();
    }
    // Card 6, missed by a little.
    await answer(NEAR_SIX);
    expect(offer()).toBeNull();
    expect(drawn()).toContain(SURPRISE_SEND_TEST);
    expect(drawn()).not.toContain(AD_DARE_TEST);
    expect(counted(AD_DARE_TEST)).toEqual([]);
  });

  it("gives one half the button beside the next card, and counts who went on", async () => {
    jest.spyOn(Math, "random").mockReturnValue(ROLL.b);
    await open(AD);
    await play(RIGHT.slice(0, 5));
    await answer(RIGHT[5]);
    expect(offer()).toBe(DARE);
    expect(find("next-button-sticky")?.contains(find("send-row-button"))).toBe(true);
    expect(find("next-button-sticky")?.contains(find("next-button"))).toBe(true);
    expect(find("shares-board-note")).not.toBeNull();
    await settle(() => counted(AD_DARE_TEST).length > 0);
    expect(counted(AD_DARE_TEST)).toEqual(["b:surprise:ad_a"]);
    await onward();

    // Cards with nothing to dare anybody with are as they were, and the second moment isn't counted again.
    for (const pick of RIGHT.slice(6, 9)) {
      await answer(pick);
      expect(offer()).toBeNull();
      await onward();
    }
    await answer(RIGHT[9]);
    expect(offer()).toBe(DARE);
    await settle(() => counted(AD_DARE_TEST).length > 1);
    expect(counted(AD_DARE_TEST)).toEqual(["b:surprise:ad_a", "b:card_10:ad_a"]);
  }, 30_000);

  it("gives the other half the next card alone, and counts the same", async () => {
    jest.spyOn(Math, "random").mockReturnValue(ROLL.a);
    await open(AD);
    await play(RIGHT.slice(0, 5));
    await answer(RIGHT[5]);
    expect(offer()).toBeNull();
    expect(find("shares-board-note")).toBeNull();
    expect(find("tap-note")?.textContent).toBe("You got it.");
    expect(find("next-button")).not.toBeNull();
    await onward();
    await play(RIGHT.slice(6, 9));
    await answer(RIGHT[9]);
    expect(offer()).toBeNull();
    await settle(() => counted(AD_DARE_TEST).length > 1);
    expect(counted(AD_DARE_TEST)).toEqual(["a:surprise:ad_a", "a:card_10:ad_a"]);
  }, 30_000);

  it("counts a dare apart from a card sent on the first five, and the friend apart from everyone else's", async () => {
    jest.spyOn(Math, "random").mockReturnValue(ROLL.b);
    await open(AD);
    await answer(1);
    await click("send-row-button");
    await settle(() => counted(SURPRISE_SEND_TEST).some((step) => step.includes("question_share")));
    await onward();
    await play(RIGHT.slice(1, 5));
    await answer(RIGHT[5]);
    await click("send-row-button");
    await settle(() => counted(AD_DARE_TEST).some((step) => step.includes("question_share")));

    for (const test of [SURPRISE_SEND_TEST, AD_DARE_TEST]) {
      for (const step of ["surprise", "question_share"]) {
        expect(counted(test).filter((one) => one === `b:${step}:ad_a`)).toHaveLength(1);
      }
    }
    // No other test's messages carry either step, and the page's own funnel counts one send.
    const others = sent("/api/guess/versions/step").filter(({ body }) => ![SURPRISE_SEND_TEST, AD_DARE_TEST].includes(body.test));
    for (const { body } of others) for (const step of ["surprise", "question_share"]) expect(body.steps).not.toContain(step);
    expect(sent("/api/guess/funnel/event").filter(({ body }) => body.step === "question_share")).toHaveLength(1);

    const { text, url } = share.mock.calls[1][0] as { text: string; url: string };
    expect(text).toBe("Synthetic card 6: what's the chance? I made my call. What's yours?");
    const params = new URL(url).searchParams;
    expect(params.get("utm_source")).toBe("share");
    expect(params.get("utm_content")).toBe("dare_ad");
    expect(params.get("rival")).toMatch(/^[a-z0-9]{10}$/);
    expect(friendQuestionFrom(params, PACK)).toEqual({ index: 5, pick: RIGHT[5] });
  }, 30_000);

  it("puts the sender's finished game on the board their link carried, and counts the finish", async () => {
    jest.spyOn(Math, "random").mockReturnValue(ROLL.b);
    await open(AD);
    await play(RIGHT.slice(0, 5));
    await answer(RIGHT[5]);
    await click("send-row-button");
    const rival = new URL((share.mock.calls[0][0] as { url: string }).url).searchParams.get("rival");
    await onward();
    await play(RIGHT.slice(6));
    await settle(() => sent("/api/guess/groups/").length > 0 && counted(AD_DARE_TEST).includes("b:card_15_finish:ad_a"));
    expect(sent("/api/guess/groups/").length).toBeGreaterThan(0);
    for (const { url } of sent("/api/guess/groups/")) expect(url).toContain(`/api/guess/groups/${rival}/entries`);
    expect(counted(AD_DARE_TEST)).toContain("b:card_15_finish:ad_a");
  }, 60_000);

  it("draws nobody who came from no ad: they have the button anyway", async () => {
    jest.spyOn(Math, "random").mockReturnValue(ROLL.a);
    await open("/guess?from=start");
    await play(RIGHT.slice(0, 5));
    await answer(RIGHT[5]);
    expect(offer()).toBe(DARE);
    expect(drawn()).toEqual([]);
    expect(sent("/api/guess/versions/step")).toEqual([]);
    await click("send-row-button");
    expect(new URL((share.mock.calls[0][0] as { url: string }).url).searchParams.get("utm_content")).toBe("dare");
  }, 30_000);
});
