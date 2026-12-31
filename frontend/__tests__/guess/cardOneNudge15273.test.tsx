/** @jest-environment jsdom */
import React, { act } from "react";
import { createRoot } from "react-dom/client";

jest.mock("@/hooks", () => ({
  usePageTracking: jest.fn(),
  useScrollDepth: jest.fn(),
  useEngagementTime: jest.fn(),
}));

import GuessPageClient from "@/app/guess/GuessPageClient";
import { NUDGE_AFTER_MS } from "@/app/guess/useCardOneNudge";
import { resetAdPickForTests } from "@/lib/guess/adPick";
import { resetDailyFunnelAttributionForTests } from "@/lib/guess/dailyFunnelAttribution";
import { GUESS_PACK } from "@/lib/guess/pack";
import type { GamePack, SideCard, VersusCard } from "@/lib/guess/types";
import { CARD_ONE_NUDGE_TEST, resetVersionsForTests, VERSIONS_STORE } from "@/lib/guess/versions";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const DAY = "2025-11-18";
const AD = "/guess?utm_source=meta&utm_medium=paid&utm_campaign=made_up&utm_content=ad_a";
const versus = GUESS_PACK.cards.find((card) => card.kind === "versus");
const side = GUESS_PACK.cards.find((card) => card.kind === "side");
if (versus?.kind !== "versus" || side?.kind !== "side") throw new Error("The set has no card of each kind");
const opensOn = (first: VersusCard | SideCard): GamePack => ({
  ...GUESS_PACK,
  id: DAY,
  code: `nudge${first.kind}`,
  cards: [first, ...GUESS_PACK.cards.filter((card) => card !== first)],
});
/** Two things that card 1 doesn't ask about, or the ad's visitor would start on card 1. */
const OPENER = {
  ...versus,
  id: "ad_question",
  prompt: "Which of the ad's two is more likely?",
  options: versus.options.map((option, place) => ({ ...option, label: `The ad's side ${place + 1}`, short: `Side ${place + 1}` })),
} as VersusCard;

const realFetch = globalThis.fetch;
const realScrollTo = window.scrollTo;
let host: HTMLDivElement;
let root: ReturnType<typeof createRoot> | null = null;
let pack: GamePack;

const find = (testId: string) => host.querySelector<HTMLElement>(`[data-testid="${testId}"]`);
const settle = async () => {
  for (let i = 0; i < 6; i++) await Promise.resolve();
};
const pass = async (ms: number) =>
  act(async () => {
    jest.advanceTimersByTime(ms);
    await settle();
  });
const tap = async (testId: string) => {
  await pass(1000);
  await act(async () => {
    find(testId)?.click();
    await settle();
  });
};
const steps = () =>
  jest
    .mocked(globalThis.fetch)
    .mock.calls.filter(([input]) => String(input).includes("/api/guess/versions/step"))
    .map(([, init]) => JSON.parse(String(init?.body)))
    .filter((sent) => sent.test === CARD_ONE_NUDGE_TEST)
    .flatMap((sent) => sent.steps.map((step: string) => `${sent.version}:${step}`));
/** 0 draws the card as it is, 0.9 draws the nudge. */
const draw = (roll: number) => jest.spyOn(Math, "random").mockReturnValue(roll);
const moving = () => host.querySelectorAll(".answer-nudge").length;
const saysTapYourGuess = () => find("nudge-words") !== null;

async function open(address: string): Promise<void> {
  window.history.replaceState(null, "", address);
  root = createRoot(host);
  await act(async () => root?.render(<GuessPageClient />));
  const up = ["ad-opener", "ad-opener-answered", "card", "guess-home-container"];
  for (let i = 0; i < 35 && !up.some((id) => find(id)); i++) await pass(1);
}

beforeEach(() => {
  jest.useFakeTimers({
    doNotFake: ["nextTick", "setImmediate", "clearImmediate", "queueMicrotask"],
    now: new Date(`${DAY}T19:00:00Z`),
  });
  window.localStorage.clear();
  window.sessionStorage.clear();
  resetAdPickForTests();
  resetVersionsForTests();
  resetDailyFunnelAttributionForTests();
  window.scrollTo = jest.fn();
  pack = opensOn(versus);
  globalThis.fetch = jest.fn(async (input: RequestInfo | URL) => {
    const url = String(input);
    const body = url.includes("/api/guess/openers/")
      ? { name: "boston", card: OPENER }
      : url.includes("/api/guess/today")
        ? { day: DAY, today_day: DAY, is_today: true, edition_code: pack.code, pack }
        : { entries: [] };
    return { ok: true, status: 200, json: async () => body } as unknown as Response;
  }) as typeof fetch;
  host = document.body.appendChild(document.createElement("div"));
});

afterEach(async () => {
  if (root) await act(async () => root?.unmount());
  root = null;
  host.remove();
  globalThis.fetch = realFetch;
  window.scrollTo = realScrollTo;
  window.localStorage.clear();
  window.sessionStorage.clear();
  window.history.replaceState(null, "", "/");
  jest.useRealTimers();
  jest.restoreAllMocks();
});

describe("#15273: a nudge on an ad visitor's first card", () => {
  it("comes once the wait is over with no tap, and leaves the answer to them", async () => {
    draw(0.9);
    await open(AD);
    await pass(NUDGE_AFTER_MS - 100);
    expect(moving()).toBe(0);
    expect(saysTapYourGuess()).toBe(false);
    expect(steps()).toEqual(["b:landing"]);

    await pass(200);
    expect(moving()).toBe(2);
    expect(saysTapYourGuess()).toBe(true);
    expect(steps()).toEqual(["b:landing", "b:nudge_due"]);

    // The words look like a button. A tap on them must not answer for the half underneath.
    expect(find("between-halves")?.className).not.toContain("pointer-events-none");
    await tap("between-halves");
    expect(find("reveal")).toBeNull();

    await tap("tap-0");
    expect(find("reveal")).not.toBeNull();
    expect(saysTapYourGuess()).toBe(false);
    expect(steps()).toEqual(["b:landing", "b:nudge_due", "b:card_1", "b:card_1_waited"]);
  });

  it("leaves the card alone for the other half, and counts the same wait", async () => {
    draw(0);
    await open(AD);
    await pass(NUDGE_AFTER_MS + 100);
    expect(moving()).toBe(0);
    expect(saysTapYourGuess()).toBe(false);
    expect(find("one-tap-hint")?.textContent).toBe("Tap your answer");
    expect(steps()).toEqual(["a:landing", "a:nudge_due"]);
  });

  it("never comes to someone who answered in time, on card 1 or later", async () => {
    draw(0.9);
    await open(AD);
    await tap("tap-0");
    await tap("next-button");
    expect(find("card")?.textContent).toContain(pack.cards[1].prompt);
    await pass(NUDGE_AFTER_MS * 2);
    expect(moving()).toBe(0);
    expect(steps()).toEqual(["b:landing", "b:card_1"]);
  });

  it.each(["versus", "side"] as const)("moves both answers on every look of a %s card", async (kind) => {
    pack = opensOn(kind === "versus" ? versus : side);
    for (const look of ["a", "b", "c", "d"]) {
      window.localStorage.clear();
      window.sessionStorage.clear();
      resetVersionsForTests();
      await open(`${AD}&look=${look}&nudge=b`);
      await pass(NUDGE_AFTER_MS + 100);
      const [first, second] = Array.from(host.querySelectorAll('[data-testid^="tap-"]'));
      expect(first.className).toContain("answer-nudge");
      expect(first.className).not.toContain("answer-nudge-second");
      expect(second.className).toContain("answer-nudge-second");
      expect(saysTapYourGuess()).toBe(true);
      // Beside the answers on every look, and not in the line under them, which a short phone's notice covers.
      const cue = find("nudge-words") as Node;
      expect(cue.compareDocumentPosition(second) & Node.DOCUMENT_POSITION_FOLLOWING || find("between-halves")?.contains(cue)).toBeTruthy();
      expect(find("between-halves")?.textContent).toBe(look === "c" || look === "d" ? "Tap your guess" : undefined);
      await act(async () => root?.unmount());
      root = null;
    }
    // A version asked for by its link counts nothing.
    expect(steps()).toEqual([]);
  });

  it("nudges on the ad's own question, and not again on the day's card 1", async () => {
    draw(0.9);
    await open(`${AD}&opener=boston`);
    expect(find("ad-opener")).not.toBeNull();
    await pass(NUDGE_AFTER_MS + 100);
    expect(moving()).toBe(2);
    await tap("tap-0");
    await tap("ad-opener-play");
    expect(find("card")).not.toBeNull();
    await pass(NUDGE_AFTER_MS + 100);
    expect(moving()).toBe(0);
    expect(steps()).toEqual(["b:landing", "b:nudge_due", "b:card_1", "b:card_1_waited"]);
  });

  it("doesn't come back on the day's card 1 in a preview either", async () => {
    await open(`${AD}&opener=boston&nudge=b`);
    await pass(NUDGE_AFTER_MS + 100);
    expect(moving()).toBe(2);
    await tap("tap-0");
    await tap("ad-opener-play");
    await pass(NUDGE_AFTER_MS + 100);
    expect(find("card")).not.toBeNull();
    expect(moving()).toBe(0);
    expect(steps()).toEqual([]);
  });

  describe("once the ad's question was answered in the ad", () => {
    const PLAIN = `${AD}&opener=boston`;
    const PICKED = `${PLAIN}&pick=side-1&over=side-2`;
    /** The same browser on another link. `newTab` forgets what the tab kept. */
    const goTo = async (address: string, newTab = false) => {
      await act(async () => root?.unmount());
      if (newTab) window.sessionStorage.clear();
      resetAdPickForTests();
      resetVersionsForTests();
      resetDailyFunnelAttributionForTests();
      await open(address);
    };
    const answersCardOneAfterTheWait = async () => {
      expect(find("card")).not.toBeNull();
      await pass(NUDGE_AFTER_MS + 100);
      expect(moving()).toBe(0);
      await tap("tap-0");
      expect(find("reveal")).not.toBeNull();
    };

    it("is over for a tab that had waited on that question", async () => {
      draw(0.9);
      await open(PLAIN);
      await pass(NUDGE_AFTER_MS + 100);
      await goTo(PICKED);
      expect(find("ad-opener-answered")).not.toBeNull();
      await tap("ad-opener-play");
      await answersCardOneAfterTheWait();
      expect(steps()).toEqual(["b:landing", "b:nudge_due"]);
    });

    it("doesn't draw that tab again when it opens the ad's plain link", async () => {
      draw(0.9);
      await open(PLAIN);
      await pass(NUDGE_AFTER_MS + 100);
      await goTo(PICKED);
      draw(0);
      await goTo(PLAIN);
      await answersCardOneAfterTheWait();
      expect(steps()).toEqual(["b:landing", "b:nudge_due"]);
    });

    it.each([["the same tab", false], ["a new tab", true]] as const)("never draws a visitor who began with the pick, in %s", async (_, newTab) => {
      draw(0.9);
      await open(PICKED);
      await goTo(PLAIN, newTab);
      await answersCardOneAfterTheWait();
      expect(steps()).toEqual([]);
    });
  });

  it("waits for someone who has left for another app", async () => {
    draw(0.9);
    const seen = jest.spyOn(document, "visibilityState", "get").mockReturnValue("hidden");
    await open(AD);
    await pass(NUDGE_AFTER_MS * 3);
    expect(moving()).toBe(0);
    expect(steps()).toEqual(["b:landing"]);
    seen.mockReturnValue("visible");
    await act(async () => {
      document.dispatchEvent(new Event("visibilitychange"));
      await settle();
    });
    expect(moving()).toBe(2);
    expect(steps()).toEqual(["b:landing", "b:nudge_due"]);
  });

  it("isn't there for anyone who didn't come from an ad", async () => {
    draw(0.9);
    await open("/guess?from=start&nudge=b");
    await pass(NUDGE_AFTER_MS + 100);
    expect(moving()).toBe(0);
    expect(window.sessionStorage.getItem(VERSIONS_STORE)).toBeNull();
    expect(steps()).toEqual([]);
  });
});
