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
import { friendQuestionFrom, questionShareText } from "@/lib/guess/oneQuestion";
import { GUESS_PACK } from "@/lib/guess/pack";
import { saveBetCheckAnswer } from "@/lib/guess/storage";
import { isSurprise, SURPRISE_POINTS, tapGap } from "@/lib/guess/surprise";
import type { GamePack, TapCard } from "@/lib/guess/types";
import { resetVersionsForTests, SURPRISE_SEND_TEST } from "@/lib/guess/versions";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const DAY = "2025-11-18";
const PACK: GamePack = { ...GUESS_PACK, id: DAY, code: "p15273sats" };
const AD = "/guess?utm_source=meta&utm_medium=paid_social&utm_campaign=made_up&utm_content=ad_a";
const FROM_A_FRIEND =
  `/guess?c=invite&day=${DAY}&ask=0&utm_content=one_question&utm_source=share&utm_medium=web&utm_campaign=game`;
const FIVE = PACK.cards.slice(0, 5) as TapCard[];
const RIGHT = FIVE.map(fullGuess);
const WRONG = RIGHT.map((guess) => 1 - guess);
/** The first of the five that is missed by enough, after card 1. */
const LATER = FIVE.findIndex((card, i) => i > 0 && isSurprise(card, WRONG[i]));

describe("#15273: which answers surprise", () => {
  it("is a miss, and not by a little", () => {
    FIVE.forEach((card, i) => {
      expect(isSurprise(card, RIGHT[i])).toBe(false);
      expect(isSurprise(card, WRONG[i])).toBe(tapGap(card, WRONG[i]) >= SURPRISE_POINTS);
      expect(isSurprise(card, null)).toBe(false);
    });
    // The set has both kinds, or this file would test only one side.
    expect(new Set(FIVE.map((card, i) => isSurprise(card, WRONG[i])))).toEqual(new Set([true, false]));
    expect(PACK.cards.filter((card) => card.kind === "chance").some((card) => isSurprise(card, 1))).toBe(false);
  });
});

describe("#15273: sending a card right after a surprise", () => {
  const realFetch = globalThis.fetch;
  const realScrollTo = window.scrollTo;
  const realShare = (navigator as { share?: unknown }).share;
  let host: HTMLDivElement;
  let root: ReturnType<typeof createRoot> | null = null;
  let share: jest.Mock;
  const find = (testId: string) => host.querySelector<HTMLElement>(`[data-testid="${testId}"]`);

  async function settle(done: () => boolean): Promise<void> {
    for (let i = 0; i < 35 && !done(); i++) {
      await act(async () => {
        for (let turn = 0; turn < 4; turn++) await Promise.resolve();
      });
    }
  }

  async function click(testId: string, wait = 1000): Promise<void> {
    const el = find(testId);
    if (!el) throw new Error(`Nothing to click: ${testId}`);
    jest.setSystemTime(Date.now() + wait);
    await act(async () => el.click());
  }

  async function open(address: string): Promise<void> {
    window.history.replaceState(null, "", address);
    root = createRoot(host);
    await act(async () => root?.render(<GuessPageClient />));
    await settle(() => ["card", "guess-home-container"].some((id) => find(id) !== null));
  }

  async function answer(place: number): Promise<void> {
    await click(`tap-${place}`);
    if (find("lock-button")) await click("lock-button");
  }

  const bodies = (path: string) =>
    jest
      .mocked(globalThis.fetch)
      .mock.calls.filter(([input]) => String(input).includes(path))
      .map(([, init]) => JSON.parse(String(init?.body)));
  const versionSteps = (test: string): string[] =>
    bodies("/api/guess/versions/step").filter((sent) => sent.test === test).flatMap((sent) => sent.steps);
  const funnelSteps = (): string[] => bodies("/api/guess/funnel/event").map((sent) => sent.step);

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
    globalThis.fetch = realFetch;
    window.scrollTo = realScrollTo;
    Object.defineProperty(navigator, "share", { configurable: true, value: realShare });
    window.localStorage.clear();
    window.sessionStorage.clear();
    window.history.replaceState(null, "", "/");
    jest.restoreAllMocks();
    jest.useRealTimers();
  });

  it("puts the button beside the one for the next card, for half of ad visitors", async () => {
    jest.spyOn(Math, "random").mockReturnValue(0.9);
    await open(AD);
    await answer(WRONG[0]);
    expect(find("tap-note")?.textContent).toBe("Not this time. Would a friend get it?");
    // One pinned row holds both, so the way to the next card stays where it was.
    expect(find("next-button-sticky")?.contains(find("send-row-button"))).toBe(true);
    expect(find("next-button-sticky")?.contains(find("next-button"))).toBe(true);
    expect(find("ask-a-friend")).toBeNull();

    await click("next-button");
    for (let i = 1; i < LATER; i++) {
      await answer(RIGHT[i]);
      expect(find("send-row-button")).toBeNull();
      expect(find("tap-note")?.textContent).toBe("You got it.");
      await click("next-button");
    }
    await answer(WRONG[LATER]);
    await click("send-row-button");
    await settle(() => find("send-row-button")?.textContent === "Sent");
    expect(find("send-row-button")?.textContent).toBe("Sent");
    const { text, url } = share.mock.calls[0][0];
    expect(text).toBe(questionShareText(FIVE[LATER], WRONG[LATER]));
    const link = new URL(url).searchParams;
    expect(link.get("utm_content")).toBe("card_surprise");
    expect(friendQuestionFrom(link, PACK)).toEqual({ index: LATER, pick: WRONG[LATER] });

    await settle(() => versionSteps(SURPRISE_SEND_TEST).includes("question_share"));
    expect(funnelSteps()).toContain("question_share");
    expect(versionSteps(SURPRISE_SEND_TEST).filter((step) => step === "surprise")).toHaveLength(1);
    // No other test's messages carry the steps that only this one counts.
    const others = bodies("/api/guess/versions/step").filter((sent) => sent.test !== SURPRISE_SEND_TEST);
    expect(others.length).toBeGreaterThan(0);
    for (const sent of others) for (const step of ["surprise", "question_share"]) expect(sent.steps).not.toContain(step);
  });

  it("gives the other half the next card alone, and counts their surprise too", async () => {
    jest.spyOn(Math, "random").mockReturnValue(0);
    await open(AD);
    await answer(WRONG[0]);
    expect(find("send-row-button")).toBeNull();
    expect(find("tap-note")?.textContent).toBe("Not this time.");
    expect(find("ask-a-friend")).toBeNull();
    expect(find("next-button")).not.toBeNull();
    await settle(() => versionSteps(SURPRISE_SEND_TEST).includes("surprise"));
    expect(versionSteps(SURPRISE_SEND_TEST)).toContain("surprise");
  });

  it("ignores the second half of a double tap on the answer", async () => {
    jest.spyOn(Math, "random").mockReturnValue(0.9);
    await open(AD);
    await answer(WRONG[0]);
    await click("send-row-button", 100);
    expect(share).not.toHaveBeenCalled();
    await click("send-row-button", 1000);
    expect(share).toHaveBeenCalledTimes(1);
  });

  it("gives the link itself where sharing is blocked", async () => {
    jest.spyOn(Math, "random").mockReturnValue(0.9);
    share.mockRejectedValue(new Error("blocked"));
    await open(AD);
    await answer(WRONG[0]);
    await click("send-row-button");
    await settle(() => (find("send-row-status")?.textContent ?? "") !== "");
    expect(find("send-row-status")?.textContent).toContain("Sharing is blocked here.");
    expect(find("send-row-status")?.querySelector("input")?.value).toContain("utm_content=card_surprise");
    expect(find("next-button")).not.toBeNull();
  });

  it("offers it to a friend too, on the cards after the one they were sent", async () => {
    await open(FROM_A_FRIEND);
    await click(`tap-${WRONG[0]}`);
    expect(find("friend-compare")).not.toBeNull();
    expect(find("send-row-button")).toBeNull();
    await click(find("friend-card-play") ? "friend-card-play" : "next-button");
    for (let i = 1; i < LATER; i++) {
      await answer(RIGHT[i]);
      await click("next-button");
    }
    await answer(WRONG[LATER]);
    await click("send-row-button");
    const link = new URL(share.mock.calls[0][0].url).searchParams;
    expect(link.get("utm_content")).toBe("one_question_passed_on");
    expect(friendQuestionFrom(link, PACK)).toEqual({ index: LATER, pick: WRONG[LATER] });
    expect(bodies("/api/guess/versions/step")).toEqual([]);
  });

  it("changes nothing for a player from neither", async () => {
    jest.spyOn(Math, "random").mockReturnValue(0.9);
    await open("/guess?from=start");
    await answer(WRONG[0]);
    expect(find("reveal")).not.toBeNull();
    expect(find("send-row-button")).toBeNull();
    expect(find("tap-note")?.textContent).toBe("Not this time.");
  });
});
