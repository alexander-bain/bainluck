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
import { FIRST_DAY_GROUP_STORE, noteGameOpened, resetFirstDayGroupForTests } from "@/lib/guess/firstDayGroup";
import { BOTS_NEXT_STORE, keepNextBots, nextBotsLine, wasToldOfBots } from "@/lib/guess/nextBots";
import { GUESS_PACK } from "@/lib/guess/pack";
import { saveBetCheckAnswer } from "@/lib/guess/storage";
import type { GamePack } from "@/lib/guess/types";
import { AFTER_FIVE_TEST, resetVersionsForTests, TOMORROW_TEST, VERSIONS_STORE } from "@/lib/guess/versions";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const DAY = "2025-11-18";
const NEXT = "2025-11-19";
const PACK: GamePack = { ...GUESS_PACK, id: DAY, code: "next01" };
const AD = "/guess?utm_source=meta&utm_medium=paid_social&utm_campaign=made_up&utm_content=ad_a";
const bot = (key: string, name: string) => ({
  key,
  name,
  answers: PACK.cards.map((card) => fullGuess(card)),
  reasons: PACK.cards.map(() => ""),
});
const LINE =
  "Pure Luck and AI bots Fable and Astra play the next game's 15 cards overnight. Come back tomorrow and see if you can beat them.";

describe("#15273: the AI bots as a reason to come back", () => {
  const realFetch = globalThis.fetch;
  const realScrollTo = window.scrollTo;
  let host: HTMLDivElement;
  let root: ReturnType<typeof createRoot> | null = null;
  let bots: unknown[];
  let crowd: unknown;
  /** The server stores no version's steps. */
  let refused: boolean;
  const find = (testId: string) => host.querySelector<HTMLElement>(`[data-testid="${testId}"]`);
  /** Where the five-card score shows: a, on its own screen; b, in the bar above card 6. */
  const scoreShows = (version: "a" | "b") =>
    window.sessionStorage.setItem(
      VERSIONS_STORE,
      JSON.stringify({ [AFTER_FIVE_TEST]: { round: DAY, version, owed: [], told: [] } }),
    );
  const text = (testId: string) => find(testId)?.textContent ?? null;
  const line = () => find("next-game-bots")?.textContent ?? null;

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

  async function playFive(): Promise<void> {
    for (let i = 0; i < 5; i++) {
      if (find("tap-0")) await click("tap-0");
      if (find("lock-button")) await click("lock-button");
      await click("next-button");
    }
  }

  /** To the stop after card 10. The bar above card 6 has no stop of its own. */
  async function playTen(): Promise<void> {
    await playFive();
    if (find("round-button")) await click("round-button");
    await playFive();
  }

  const posted = (part: string) =>
    jest
      .mocked(globalThis.fetch)
      .mock.calls.filter(([input, init]) => String(input).includes(part) && init?.method === "POST")
      .map(([, init]) => JSON.parse(String(init?.body)));
  const counted = () =>
    posted("/api/guess/versions/step")
      .filter((message) => message.test === TOMORROW_TEST)
      .map((message) => [message.version, ...message.steps]);
  const firstDay = () => posted("/api/guess/funnel/first-day");
  const botDays = () =>
    jest
      .mocked(globalThis.fetch)
      .mock.calls.map(([input]) => String(input))
      .filter((url) => url.includes("/api/guess/bots"))
      .map((url) => new URL(url).searchParams.get("day"));

  beforeEach(() => {
    jest.useFakeTimers({
      doNotFake: ["nextTick", "setImmediate", "clearImmediate", "setTimeout", "clearTimeout", "queueMicrotask"],
      now: new Date(`${DAY}T19:00:00Z`),
    });
    window.localStorage.clear();
    window.sessionStorage.clear();
    resetVersionsForTests();
    scoreShows("b");
    resetFirstDayGroupForTests();
    resetDailyFunnelAttributionForTests();
    saveBetCheckAnswer("no");
    window.scrollTo = jest.fn();
    bots = [bot("fable", "Fable"), bot("astra", "Astra")];
    crowd = { day: DAY, cards: 10, source: "none", players: 0, right: 0 };
    refused = false;
    globalThis.fetch = jest.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (refused && url.includes("/api/guess/versions/step")) {
        return { ok: false, status: 409, json: async () => ({}) } as unknown as Response;
      }
      const body = url.includes("/api/guess/today")
        ? { day: DAY, today_day: DAY, is_today: true, edition_code: PACK.code, pack: PACK }
        : url.includes("/api/guess/bots")
          ? { bots }
          : url.includes("/api/guess/crowd")
            ? crowd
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
    [0, "a", null, null],
    [0.9, "b", LINE, JSON.stringify([NEXT])],
  ])("a roll of %s shows version %s, and its return says so", async (roll, version, words, told) => {
    jest.spyOn(Math, "random").mockReturnValue(roll);
    await open(AD);
    await playTen();
    expect(find("step-end-screen")).not.toBeNull();
    expect(text("round-button")).not.toBeNull();
    expect(line()).toBe(words);
    expect(counted()).toEqual([[version, "card_10"]]);
    expect(window.localStorage.getItem(BOTS_NEXT_STORE)).toBe(told);
    // Only today's games are ever asked for.
    expect(new Set(botDays())).toEqual(new Set([DAY]));

    expect(JSON.parse(window.localStorage.getItem(FIRST_DAY_GROUP_STORE) ?? "{}").tomorrow).toBe(version);
    for (const message of firstDay()) expect(message).not.toHaveProperty("tomorrow");
    resetFirstDayGroupForTests();
    noteGameOpened(new Date(`${NEXT}T19:00:00Z`));
    expect(firstDay().at(-1)).toMatchObject({ returned: true, tomorrow: version });
  });

  test.each(["a", "b"] as const)("nothing is said about the next game before card 10, with the score shown as %s", async (shows) => {
    scoreShows(shows);
    jest.spyOn(Math, "random").mockReturnValue(0.9);
    await open(AD);
    await playFive();
    await settle(() => botDays().length > 0);
    if (shows === "b") await click("five-card-bar-open");
    expect(find("five-card-score")).not.toBeNull();
    expect(line()).toBeNull();
    expect(host.textContent).not.toContain("overnight");
    expect(counted()).toEqual([]);
    expect(window.localStorage.getItem(BOTS_NEXT_STORE)).toBeNull();

    await click("round-button");
    await playFive();
    expect(line()).toBe(LINE);
  });

  test("the line is on the stop that compares with the crowd too, under its button", async () => {
    crowd = { day: DAY, cards: 10, source: "week", players: 90, right: 45 };
    jest.spyOn(Math, "random").mockReturnValue(0.9);
    await open(AD);
    await playTen();
    await settle(() => find("crowd-result") !== null);
    expect(find("crowd-result")).not.toBeNull();
    expect(line()).toBe(LINE);
    const button = find("round-button");
    expect(button && find("next-game-bots")?.compareDocumentPosition(button)).toBe(Node.DOCUMENT_POSITION_PRECEDING);
  });

  test("a return says which stop it had only if its card 10 was counted", async () => {
    refused = true;
    jest.spyOn(Math, "random").mockReturnValue(0.9);
    await open(AD);
    await playTen();
    expect(line()).toBe(LINE);
    const kept = () => JSON.parse(window.localStorage.getItem(FIRST_DAY_GROUP_STORE) ?? "{}");
    await settle(() => !("tomorrow" in kept()));
    expect(kept()).toMatchObject({ day: DAY, reached: "card_5" });
    expect(kept()).not.toHaveProperty("tomorrow");

    // The refused step goes out again with the next one, and then the stop counts.
    refused = false;
    await click("round-button");
    for (let i = 0; i < 5; i++) {
      await click("lock-button");
      await click("next-button");
    }
    await settle(() => "tomorrow" in kept());
    expect(kept().tomorrow).toBe("b");
  }, 15_000);

  test("on a day no bot played, nothing is said and nobody is counted", async () => {
    bots = [];
    jest.spyOn(Math, "random").mockReturnValue(0.9);
    await open(AD);
    await playTen();
    expect(find("step-end-screen")).not.toBeNull();
    expect(line()).toBeNull();
    expect(counted()).toEqual([]);
    expect(window.localStorage.getItem(BOTS_NEXT_STORE)).toBeNull();
  });

  test("whoever was told the day before gets the bots' scores, without an ad's link", async () => {
    window.localStorage.setItem(BOTS_NEXT_STORE, JSON.stringify([DAY]));
    await open("/guess?from=start");
    await playFive();
    expect(line()).toBeNull();
    await click("round-button");
    await playFive();
    await click("round-button");
    await playFive();
    expect(find("bots-headline")?.textContent).toBe("The AI bots beat you today.");
  });

  test.each([0, 1])("a game begun with %s bots done has every one that played by the end", async (early) => {
    const all = bots;
    bots = all.slice(0, early);
    window.localStorage.setItem(BOTS_NEXT_STORE, JSON.stringify([DAY]));
    await open("/guess?from=start");
    await settle(() => botDays().length > 0);
    bots = all;
    await playFive();
    await click("round-button");
    await playFive();
    await click("round-button");
    await playFive();
    await settle(() => find("bots-open-astra") !== null);
    expect(find("bots-open-fable")).not.toBeNull();
    expect(find("bots-open-astra")).not.toBeNull();
    // The first reply may still be in the browser's cache, so the last one doesn't come from there.
    const asked = jest.mocked(globalThis.fetch).mock.calls.filter(([input]) => String(input).includes("/api/guess/bots"));
    expect([asked[0], asked[asked.length - 1]].map(([, init]) => init?.cache)).toEqual(["default", "no-cache"]);
  }, 15_000);

  test("anyone else on an ordinary visit never asks for the bots", async () => {
    window.localStorage.setItem(BOTS_NEXT_STORE, JSON.stringify(["2025-11-17"]));
    await open("/guess?from=start");
    await playTen();
    expect(botDays()).toEqual([]);
    expect(line()).toBeNull();
  });

  test("a browser that first played earlier is in neither half, so each half's card 10s match its returns", async () => {
    window.localStorage.setItem(
      FIRST_DAY_GROUP_STORE,
      JSON.stringify({ day: "2025-11-17", tags: {}, reached: "card_5", told: "card_5", returned: true }),
    );
    jest.spyOn(Math, "random").mockReturnValue(0.9);
    await open(AD);
    await playTen();
    expect(find("step-end-screen")).not.toBeNull();
    expect(line()).toBeNull();
    expect(counted()).toEqual([]);
  });

  test("being told of the next game doesn't take away what was told of this one", () => {
    keepNextBots("2025-11-17");
    keepNextBots(DAY);
    keepNextBots(DAY);
    expect([DAY, NEXT, "2025-11-17"].map(wasToldOfBots)).toEqual([true, true, false]);
    window.localStorage.setItem(BOTS_NEXT_STORE, "not a list");
    expect(wasToldOfBots(DAY)).toBe(false);
    keepNextBots(DAY);
    expect(wasToldOfBots(NEXT)).toBe(true);
  });

  test("the line names who plays next, and stops when the next game is out", () => {
    const noon = new Date(`${DAY}T19:00:00Z`);
    expect(nextBotsLine(DAY, ["Fable"], 15, noon)).toBe(
      "Pure Luck and AI bot Fable play the next game's 15 cards overnight. Come back tomorrow and see if you can beat them.",
    );
    expect(nextBotsLine(DAY, ["Fable", "Astra", "Gemini"], 15, noon)).toContain("AI bots Fable, Astra and Gemini play");
    expect(nextBotsLine(DAY, [], 15, noon)).toBeNull();
    expect(nextBotsLine(DAY, ["Fable"], 15, new Date(`${NEXT}T08:00:00Z`))).toBeNull();
  });
});
