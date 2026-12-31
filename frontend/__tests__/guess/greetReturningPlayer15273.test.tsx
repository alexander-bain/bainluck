/** @jest-environment jsdom */
// What someone back for today's game reads above card 1: yesterday's score and their days in a row (#15273).
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";

jest.mock("@/hooks", () => ({
  usePageTracking: jest.fn(),
  useScrollDepth: jest.fn(),
  useEngagementTime: jest.fn(),
}));

import GuessPageClient from "@/app/guess/GuessPageClient";
import { resetDailyFunnelAttributionForTests } from "@/lib/guess/dailyFunnelAttribution";
import { fullPoints, isValidGuess, pointsFor, totalPoints } from "@/lib/guess/engine";
import { GUESS_PACK } from "@/lib/guess/pack";
import { saveBetCheckAnswer, saveGame, saveGuessLastSignedIn, type Phase } from "@/lib/guess/storage";
import type { GamePack, PackCard, PlayerEntry } from "@/lib/guess/types";
import { resetVersionsForTests } from "@/lib/guess/versions";
import { daysInARow, resetGreetingForTests, yesterdayLine } from "@/lib/guess/yesterday";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const TODAY = "2025-11-18";
const YESTERDAY = "2025-11-17";
const AD = "/guess?utm_source=meta&utm_medium=paid_social&utm_campaign=made_up&utm_content=ad_a";
const packOf = (id: string): GamePack => ({ ...GUESS_PACK, id });

/** A guess that gets the card right, or one that doesn't. */
function guess(card: PackCard, right: boolean): number {
  for (let value = 0; value <= 100; value += 1) {
    if (isValidGuess(card, value) && (pointsFor(card, value) === fullPoints(card)) === right) return value;
  }
  throw new Error(`No such guess for ${card.id}`);
}

/** Leaves a day's game on this browser, as playing it does. */
function played(day: string, right: number, { answers = 5, phase = "round" as Phase, people = 1, version = "" } = {}): PlayerEntry {
  const pack = packOf(day);
  const me: PlayerEntry = {
    name: "You",
    guesses: pack.cards.map((card, i) => (i < answers ? guess(card, i < right) : null)),
    ratings: pack.cards.map(() => 0),
    good: pack.cards.map(() => false),
    times: pack.steps.map(() => 10),
    fun: 0,
    from: "here",
  };
  const here = Array.from({ length: people }, (_, i) => ({ ...me, name: i === 0 ? "You" : `Friend ${i}` }));
  saveGame({ packId: day, phase, index: Math.max(0, answers - 1), turn: 0, here, link: [], ...(version ? { packVersion: version } : {}) });
  return me;
}

describe("#15273: a greeting for someone who played yesterday", () => {
  const realFetch = globalThis.fetch;
  const realScrollTo = window.scrollTo;
  let packVersion: string | undefined;
  let status: number;
  let root: Root | null = null;
  let host: HTMLDivElement;
  const askedForYesterday = () =>
    jest.mocked(globalThis.fetch).mock.calls.filter(([input]) => String(input).endsWith(`/api/guess/today?day=${YESTERDAY}`)).length;

  beforeEach(() => {
    jest.useFakeTimers({
      doNotFake: ["nextTick", "setImmediate", "clearImmediate", "setTimeout", "clearTimeout", "queueMicrotask"],
      now: new Date(`${TODAY}T19:00:00Z`),
    });
    window.localStorage.clear();
    window.sessionStorage.clear();
    resetGreetingForTests();
    resetVersionsForTests();
    resetDailyFunnelAttributionForTests();
    packVersion = undefined;
    status = 200;
    window.scrollTo = jest.fn();
    globalThis.fetch = jest.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (!url.includes("/api/guess/today")) return { ok: true, status: 200, json: async () => ({ entries: [] }) } as unknown as Response;
      const day = url.includes("?day=") ? url.split("?day=")[1] : TODAY;
      const code = day === TODAY ? 200 : status;
      return {
        ok: code === 200,
        status: code,
        json: async () => ({ day, today_day: TODAY, is_today: day === TODAY, edition_code: "x", pack_version: packVersion, pack: packOf(day) }),
      } as unknown as Response;
    }) as typeof fetch;
    host = document.body.appendChild(document.createElement("div"));
  });

  afterEach(async () => {
    await act(async () => root?.unmount());
    root = null;
    host.remove();
    globalThis.fetch = realFetch;
    window.scrollTo = realScrollTo;
    window.localStorage.clear();
    window.sessionStorage.clear();
    window.history.replaceState(null, "", "/");
    jest.useRealTimers();
  });

  it("says yesterday's five-card score, and the day this makes", async () => {
    played(YESTERDAY, 3);
    expect(await yesterdayLine(TODAY)).toBe("You got 3 of 5 yesterday. Day 2!");
  });

  it("counts days in a row back to the first gap", async () => {
    for (const day of [YESTERDAY, "2025-11-16", "2025-11-15", "2025-11-13"]) played(day, 1);
    expect(daysInARow(YESTERDAY)).toBe(3);
    expect(await yesterdayLine(TODAY)).toBe("You got 1 of 5 yesterday. Day 4!");
  });

  it("says the points of a finished game, and no score at all for none right", async () => {
    const me = played(YESTERDAY, 8, { answers: 15, phase: "results" });
    expect(await yesterdayLine(TODAY)).toBe(`You scored ${totalPoints(packOf(YESTERDAY), me)} yesterday. Day 2!`);
    resetGreetingForTests();
    played(YESTERDAY, 0);
    expect(await yesterdayLine(TODAY)).toBe("Welcome back! Day 2!");
  });

  it("leaves the days to the account of someone signed in", async () => {
    played(YESTERDAY, 3);
    saveGuessLastSignedIn(true);
    expect(await yesterdayLine(TODAY)).toBe("You got 3 of 5 yesterday.");
  });

  test.each([
    ["nothing is kept from yesterday", () => undefined],
    ["the last game was two days ago", () => played("2025-11-16", 3)],
    ["yesterday stopped before card 5", () => played(YESTERDAY, 3, { answers: 4, phase: "reveal" })],
    ["several people played on this phone", () => played(YESTERDAY, 3, { people: 2 })],
  ])("says nothing and asks for nothing when %s", async (_why, leave) => {
    leave();
    expect(await yesterdayLine(TODAY)).toBeNull();
    expect(askedForYesterday()).toBe(0);
  });

  it("says nothing when yesterday's cards can't be had, or changed since", async () => {
    played(YESTERDAY, 3, { version: "one" });
    packVersion = "two";
    expect(await yesterdayLine(TODAY)).toBeNull();
    resetGreetingForTests();
    packVersion = "one";
    status = 503;
    expect(await yesterdayLine(TODAY)).toBeNull();
    resetGreetingForTests();
    status = 200;
    expect(await yesterdayLine(TODAY)).toBe("You got 3 of 5 yesterday. Day 2!");
  });

  const find = (testId: string) => host.querySelector<HTMLElement>(`[data-testid="${testId}"]`);
  const lineAboveCard = () => find("identity-row-guessing-game")?.querySelector('[data-testid="identity-word"]')?.textContent ?? null;

  async function settle(): Promise<void> {
    for (let i = 0; i < 20; i += 1) {
      await act(async () => {
        for (let turn = 0; turn < 4; turn += 1) await Promise.resolve();
      });
    }
  }

  async function open(address: string): Promise<void> {
    if (root) await act(async () => root?.unmount());
    window.history.replaceState(null, "", address);
    root = createRoot(host);
    await act(async () => root?.render(<GuessPageClient />));
    await settle();
  }

  async function click(testId: string): Promise<void> {
    const button = find(testId);
    if (!button) throw new Error(`No ${testId}`);
    await act(async () => button.click());
    await settle();
  }

  async function openTheAd(): Promise<string | null> {
    saveBetCheckAnswer("no");
    jest.spyOn(Math, "random").mockReturnValue(0);
    await open(AD);
    jest.mocked(Math.random).mockRestore();
    return lineAboveCard();
  }

  it("takes the place of the line above an ad visitor's card 1", async () => {
    played(YESTERDAY, 3);
    expect(await openTheAd()).toBe("You got 3 of 5 yesterday. Day 2!");
    // What the game is not stays above it.
    expect(find("identity-row-not-gambling")).not.toBeNull();
  });

  it("leaves a new visitor's line as it was", async () => {
    expect(await openTheAd()).toBe("5 quick guesses, then your score");
    expect(askedForYesterday()).toBe(0);
  });

  // A friend sent one question shares the ad visitor's line, and is no ad visitor.
  const friendLink = (card: number) =>
    `/guess?c=invite&day=${TODAY}&ask=0&card=${card}&utm_source=share&utm_medium=web&utm_campaign=game&utm_content=one_question`;

  test.each([2, 3, 4, 5])("leaves a friend's line as it was when they go on from card %i", async (card) => {
    played(YESTERDAY, 3);
    await open(friendLink(card));
    await click("tap-0");
    jest.setSystemTime(Date.now() + 1000);
    await click("friend-card-play");
    expect(find("prompt")?.textContent).toBe(GUESS_PACK.cards[0].prompt);
    expect(lineAboveCard()).toBe("A free daily guessing game");
    expect(askedForYesterday()).toBe(0);
  });

  it("leaves a friend's line as it was when they carry on with card 1 later", async () => {
    played(YESTERDAY, 3);
    await open(friendLink(1));
    expect(find("friend-ask")).not.toBeNull();
    await open("/guess");
    await click("carry-on");
    expect(find("prompt")?.textContent).toBe(GUESS_PACK.cards[0].prompt);
    expect(lineAboveCard()).toBe("A free daily guessing game");
    expect(askedForYesterday()).toBe(0);
  });
});
