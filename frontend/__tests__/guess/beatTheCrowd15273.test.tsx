/** @jest-environment jsdom */
import React, { act } from "react";
import { createRoot } from "react-dom/client";

jest.mock("@/hooks", () => ({
  usePageTracking: jest.fn(),
  useScrollDepth: jest.fn(),
  useEngagementTime: jest.fn(),
}));

import GuessPageClient from "@/app/guess/GuessPageClient";
import { BOTS_RECORD_STORE } from "@/lib/guess/bots";
import { addToCrowd, crowdAverageLine, crowdVerdict, CROWD_SENT_KEY, loadCrowd, rightOfFirstTen } from "@/lib/guess/crowd";
import { resetDailyFunnelAttributionForTests } from "@/lib/guess/dailyFunnelAttribution";
import { fullGuess } from "@/lib/guess/engine";
import { GUESS_PACK } from "@/lib/guess/pack";
import { saveBetCheckAnswer } from "@/lib/guess/storage";
import type { GamePack } from "@/lib/guess/types";
import { AFTER_FIVE_TEST, resetVersionsForTests, RIVALS_TEST, TOMORROW_TEST, VERSIONS_STORE } from "@/lib/guess/versions";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const DAY = "2025-11-18";
const PACK: GamePack = { ...GUESS_PACK, id: DAY, code: "crowd1" };
const AD = "/guess?utm_source=meta&utm_medium=paid_social&utm_campaign=made_up&utm_content=ad_a";
/** Always the first answer: how many of the first ten that gets. */
const RIGHT = PACK.cards.slice(0, 10).filter((card) => fullGuess(card) === 0).length;

describe("#15273: the crowd is the rival after card 10", () => {
  const realFetch = globalThis.fetch;
  const realScrollTo = window.scrollTo;
  let host: HTMLDivElement;
  let root: ReturnType<typeof createRoot> | null = null;
  let crowd: unknown;
  let bots: unknown[];
  /** What the server holds of the group a finished game is saved in. */
  let saved: Record<string, unknown>[];
  const find = (testId: string) => host.querySelector<HTMLElement>(`[data-testid="${testId}"]`);
  const text = (testId: string) => find(testId)?.textContent ?? null;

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

  async function playFive(): Promise<void> {
    for (let i = 0; i < 5; i++) {
      await click("tap-0");
      if (find("lock-button")) await click("lock-button");
      await click("next-button");
    }
  }

  const calls = (part: string, method?: string) =>
    jest
      .mocked(globalThis.fetch)
      .mock.calls.filter(([input, init]) => String(input).includes(part) && (init?.method ?? "GET") === (method ?? "GET"));
  const sent = () => calls("/api/guess/crowd", "POST").map(([, init]) => JSON.parse(String(init?.body)));
  const counted = () =>
    calls("/api/guess/versions/step", "POST")
      .map(([, init]) => JSON.parse(String(init?.body)))
      .filter((message) => message.test === RIVALS_TEST)
      .map((message) => [message.version, ...message.steps]);

  beforeEach(() => {
    jest.useFakeTimers({
      doNotFake: ["nextTick", "setImmediate", "clearImmediate", "setTimeout", "clearTimeout", "queueMicrotask"],
      now: new Date(`${DAY}T19:00:00Z`),
    });
    window.localStorage.clear();
    window.sessionStorage.clear();
    resetVersionsForTests();
    // The five-card score on its own screen. `afterFiveVersions15273` has the bar above card 6.
    window.sessionStorage.setItem(
      VERSIONS_STORE,
      JSON.stringify({ [AFTER_FIVE_TEST]: { round: DAY, version: "a", owed: [], told: [] } }),
    );
    resetDailyFunnelAttributionForTests();
    saveBetCheckAnswer("no");
    window.scrollTo = jest.fn();
    crowd = { day: DAY, cards: 10, source: "week", players: 90, right: 45 };
    bots = [];
    saved = [];
    globalThis.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const group = url.match(/\/api\/guess\/groups\/([^/?#]+)/)?.[1];
      if (group) {
        const sentGame = init?.method === "POST" ? JSON.parse(String(init.body)) : null;
        if (sentGame) {
          saved.push({
            day: DAY,
            entry_id: 101,
            nickname: sentGame.nickname,
            answers: sentGame.answers,
            step_times: sentGame.step_times,
            points: 100,
            step_points: [30, 30, 40],
            total_time_seconds: 30,
          });
        }
        const board = { day: DAY, group_code: group, steps: PACK.steps.map(({ name }) => ({ name })), entries: [...saved] };
        const answer = sentGame ? { ...board, entry_id: 101, entry_key: "key-101" } : board;
        return { ok: true, status: sentGame ? 201 : 200, json: async () => answer } as unknown as Response;
      }
      const body = url.includes("/api/guess/today")
        ? { day: DAY, today_day: DAY, is_today: true, edition_code: PACK.code, pack: PACK }
        : url.includes("/api/guess/crowd")
          ? crowd
          : url.includes("/api/guess/bots")
            ? { bots }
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
    jest.restoreAllMocks();
    jest.useRealTimers();
  });

  test("version b names the crowd at five and compares with it at ten", async () => {
    jest.spyOn(Math, "random").mockReturnValue(0.9);
    await open(AD);
    await playFive();
    await settle(() => find("five-card-next-rival") !== null);
    expect(text("five-card-next-rival")).toBe("Can you beat the crowd? See after card 10.");
    expect(find("five-card-rank-note")).toBeNull();
    expect(sent()).toEqual([]);

    await click("round-button");
    await playFive();
    expect(text("crowd-score")).toBe(`You got ${RIGHT} of 10`);
    expect(text("crowd-verdict")).toBe(crowdVerdict(RIGHT, { source: "week", players: 90, right: 45 }));
    expect(text("crowd-average")).toBe("Over the past week, people got 0.5 of 10 on average.");
    expect(text("round-button")).toBe("Play 5 more");
    expect(text("crowd-rank-note")).toBe("All 15 put you on today's leaderboard.");
    expect(sent()).toEqual([{ day: DAY, cards: 10, right: RIGHT }]);
    await settle(() => counted().flat().includes("card_10"));
    expect(counted().every(([version]) => version === "b")).toBe(true);
    expect(counted().flatMap(([, ...steps]) => steps)).toEqual(["five_card_result", "card_6", "card_10"]);

    await click("round-button");
    expect(text("prompt")).toBe(PACK.cards[10].prompt);
  });

  test("with bots, the stop after ten names them and the results compare with them", async () => {
    bots = [{ key: "fable", name: "Fable", answers: PACK.cards.map((card) => fullGuess(card)), reasons: PACK.cards.map(() => "") }];
    jest.spyOn(Math, "random").mockReturnValue(0.9);
    await open(AD);
    await playFive();
    await settle(() => find("five-card-next-rival") !== null);
    await click("round-button");
    await playFive();
    expect(text("crowd-next-rival")).toBe("Can you beat Fable? See after card 15.");
    await click("round-button");
    for (let i = 0; i < 5; i++) {
      await click("lock-button");
      await click("next-button");
    }
    expect(text("bots-headline")).toBe("Fable beat you today.");

    await settle(() => saved.length > 0);
    // Twice, because the first reload saves the game again.
    for (let reload = 0; reload < 2; reload++) {
      const address = `${window.location.pathname}${window.location.search}`;
      await act(async () => root?.unmount());
      resetVersionsForTests();
      await open(address);
      await settle(() => find("bots-headline") !== null);
      expect(text("bots-headline")).toBe("Fable beat you today.");
    }
    expect(saved).toHaveLength(1);
  });

  test("the ad that promises the bots shows them to the half that would not get them, and counts in neither", async () => {
    bots = [{ key: "fable", name: "Fable", answers: PACK.cards.map((card) => fullGuess(card)), reasons: PACK.cards.map(() => "") }];
    jest.spyOn(Math, "random").mockReturnValue(0);
    await open(AD.replace("ad_a", "rival_ai_bots"));
    await playFive();
    await settle(() => find("five-card-bots") !== null);
    expect(text("five-card-bots")).toBe("AI bot Fable played these same cards. Can you beat it? See after card 15.");
    await click("round-button");
    await playFive();
    expect(text("crowd-next-rival")).toBe("Can you beat Fable? See after card 15.");
    await click("round-button");
    for (let i = 0; i < 5; i++) {
      await click("lock-button");
      await click("next-button");
    }
    await settle(() => find("bots-headline") !== null);
    expect(text("bots-headline")).toBe("Fable beat you today.");
    expect(counted()).toEqual([]);
  });

  const BOTS_AD = AD.replace("ad_a", "rival_ai_bots");
  const BOTS_LINE = "AI bots Fable, Astra and Gemini played these same cards. Can you beat them? See after card 15.";
  const threeBots = () =>
    ["Fable", "Astra", "Gemini"].map((name) => ({
      key: name.toLowerCase(),
      name,
      answers: PACK.cards.map((card) => fullGuess(card)),
      reasons: PACK.cards.map(() => "MADE-UP REASON"),
    }));
  /** Every test a count was sent for. */
  const countedTests = () =>
    calls("/api/guess/versions/step", "POST").map(([, init]) => JSON.parse(String(init?.body)).test as string);

  test.each([0, 0.9])("that ad's five-card score names the three bots to everyone it brings (draw %s)", async (draw) => {
    bots = threeBots();
    // As a new browser comes: nothing drawn for what follows card 5.
    window.sessionStorage.clear();
    jest.spyOn(Math, "random").mockReturnValue(draw);
    await open(BOTS_AD);
    await playFive();
    await settle(() => find("five-card-bots") !== null);

    expect(find("five-card-score")).not.toBeNull();
    expect(find("five-card-bar")).toBeNull();
    expect(text("five-card-bots")).toBe(BOTS_LINE);
    expect(find("five-card-next-rival")).toBeNull();
    expect(find("five-card-rank-note")).toBeNull();
    expect(find("five-card-next-bots")).toBeNull();
    expect(text("five-card-pure-luck")).toContain("Pure Luck");
    // Names only: not how any of them did, nor what they said.
    expect(host.textContent).not.toContain("MADE-UP REASON");
    for (const name of ["Fable", "Astra", "Gemini"]) expect(host.textContent?.split(name)).toHaveLength(2);

    await click("round-button");
    await playFive();
    expect(text("crowd-next-rival")).toBe("Can you beat the AI bots? See after card 15.");
    for (const test of [AFTER_FIVE_TEST, RIVALS_TEST, TOMORROW_TEST]) expect(countedTests()).not.toContain(test);
  });

  test("on a day no bot played, that ad's five-card score names none", async () => {
    jest.spyOn(Math, "random").mockReturnValue(0);
    await open(BOTS_AD);
    await playFive();
    await settle(() => find("five-card-next-rival") !== null);
    expect(find("five-card-bots")).toBeNull();
    expect(text("five-card-next-rival")).toBe("Can you beat the crowd? See after card 10.");
  });

  test.each([0, 0.9])("any other ad's five-card score doesn't say the bots played these cards (draw %s)", async (draw) => {
    bots = threeBots();
    jest.spyOn(Math, "random").mockReturnValue(draw);
    await open(AD);
    await playFive();
    await settle(() => calls("/api/guess/bots").length > 0);
    await settle(() => find(draw === 0 ? "five-card-rank-note" : "five-card-next-rival") !== null);
    expect(find("five-card-bots")).toBeNull();
    expect(host.textContent).not.toContain("played these same cards");
  });

  /** This browser's own storage stays, and the version went with the old tab. */
  async function reopen(address: string): Promise<void> {
    await act(async () => root?.unmount());
    window.sessionStorage.clear();
    resetVersionsForTests();
    resetDailyFunnelAttributionForTests();
    await open(address);
  }

  async function playToTheEnd(from: number): Promise<void> {
    for (let i = from; i < 15; i++) {
      if (find("round-button")) await click("round-button");
      if (find("tap-0")) await click("tap-0");
      if (find("lock-button")) await click("lock-button");
      await click("next-button");
    }
  }

  test("a game left at card 6 and picked up from that ad in a new tab still has the crowd and the bots", async () => {
    bots = [{ key: "fable", name: "Fable", answers: PACK.cards.map((card) => fullGuess(card)), reasons: PACK.cards.map(() => "") }];
    jest.spyOn(Math, "random").mockReturnValue(0);
    const address = AD.replace("ad_a", "rival_ai_bots");
    await open(address);
    await playFive();
    await click("round-button");
    await click("tap-0");
    if (find("lock-button")) await click("lock-button");
    await click("next-button");

    await reopen(address);
    expect(find("carry-on")).toBeNull();
    expect(text("prompt")).toBe(PACK.cards[6].prompt);
    for (let i = 6; i < 10; i++) {
      await click("tap-0");
      if (find("lock-button")) await click("lock-button");
      await click("next-button");
    }
    await settle(() => find("crowd-next-rival") !== null);
    expect(text("crowd-next-rival")).toBe("Can you beat Fable? See after card 15.");
    await playToTheEnd(10);
    await settle(() => find("bots-headline") !== null);
    expect(text("bots-headline")).toBe("Fable beat you today.");
    expect(counted()).toEqual([]);
  }, 15_000);

  test.each([
    ["that ad, then a plain link", AD.replace("ad_a", "rival_ai_bots"), "/guess"],
    ["a plain link, then that ad", "/guess?from=start", AD.replace("ad_a", "rival_ai_bots")],
  ])("a game begun from %s has the bots in its results", async (_name, first, second) => {
    bots = [{ key: "fable", name: "Fable", answers: PACK.cards.map((card) => fullGuess(card)), reasons: PACK.cards.map(() => "") }];
    jest.spyOn(Math, "random").mockReturnValue(0);
    await open(first);
    await playFive();
    await click("round-button");

    await reopen(second);
    await click("carry-on");
    await playToTheEnd(5);
    await settle(() => find("bots-headline") !== null);
    expect(text("bots-headline")).toBe("Fable beat you today.");
    expect(counted()).toEqual([]);
  }, 15_000);

  test.each([
    ["a plain link", "/guess"],
    ["another ad", AD],
  ])("a game begun from that ad and picked up before card 5 from %s names the bots at five", async (_name, second) => {
    bots = threeBots();
    jest.spyOn(Math, "random").mockReturnValue(0.9);
    await open(BOTS_AD);
    for (let i = 0; i < 2; i++) {
      await click("tap-0");
      if (find("lock-button")) await click("lock-button");
      await click("next-button");
    }

    await reopen(second);
    if (find("carry-on")) await click("carry-on");
    expect(text("prompt")).toBe(PACK.cards[2].prompt);
    for (let i = 2; i < 5; i++) {
      await click("tap-0");
      if (find("lock-button")) await click("lock-button");
      await click("next-button");
    }
    await settle(() => find("five-card-bots") !== null);
    expect(text("five-card-bots")).toBe(BOTS_LINE);
    for (const test of [AFTER_FIVE_TEST, RIVALS_TEST, TOMORROW_TEST]) expect(countedTests()).not.toContain(test);
  }, 15_000);

  const LEFT_BEFORE_SCORE: [string, string, number][] = [
    ["a plain link", "/guess", 0],
    ["a plain link", "/guess", 0.9],
    ["another ad", AD, 0],
    ["another ad", AD, 0.9],
  ];
  test.each(LEFT_BEFORE_SCORE)(
    "a game begun from that ad, left between card 5 and its score and picked up from %s, stays out of the tests (%s, draw %s)",
    async (_name, second, draw) => {
      bots = threeBots();
      window.sessionStorage.clear();
      jest.spyOn(Math, "random").mockReturnValue(draw);
      await open(BOTS_AD);
      for (let i = 0; i < 5; i++) {
        await click("tap-0");
        if (find("lock-button")) await click("lock-button");
        if (i < 4) await click("next-button");
      }

      await reopen(second);
      if (find("carry-on")) await click("carry-on");
      // The names are here before the score opens, which is when a version would be drawn.
      await settle(() => calls("/api/guess/bots").length > 1);
      await settle(() => false);
      await click("next-button");
      await settle(() => find("five-card-bots") !== null);
      expect(text("five-card-bots")).toBe(BOTS_LINE);
      expect(find("five-card-next-bots")).toBeNull();
      for (const name of ["Fable", "Astra", "Gemini"]) expect(host.textContent?.split(name)).toHaveLength(2);

      await click("round-button");
      for (let i = 5; i < 10; i++) {
        await click("tap-0");
        if (find("lock-button")) await click("lock-button");
        await click("next-button");
      }
      // The crowd after card 10 too, as in the tab it was begun in.
      await settle(() => find("crowd-next-rival") !== null);
      expect(text("crowd-next-rival")).toBe("Can you beat the AI bots? See after card 15.");
      await playToTheEnd(10);
      await settle(() => find("bots-headline") !== null);
      expect(find("bots-headline")).not.toBeNull();
      for (const test of [AFTER_FIVE_TEST, RIVALS_TEST, TOMORROW_TEST]) expect(countedTests()).not.toContain(test);
    },
    15_000,
  );

  test("a finished game still has the bots in a new tab", async () => {
    bots = [{ key: "fable", name: "Fable", answers: PACK.cards.map((card) => fullGuess(card)), reasons: PACK.cards.map(() => "") }];
    jest.spyOn(Math, "random").mockReturnValue(0.9);
    await open(AD);
    await playFive();
    await click("round-button");
    await playFive();
    await click("round-button");
    for (let i = 0; i < 5; i++) {
      await click("lock-button");
      await click("next-button");
    }
    await settle(() => saved.length > 0 && find("bots-headline") !== null);
    expect(text("bots-headline")).toBe("Fable beat you today.");

    // This browser's own storage stays, and the version went with the old tab.
    const address = `${window.location.pathname}${window.location.search}`;
    await act(async () => root?.unmount());
    window.sessionStorage.clear();
    resetVersionsForTests();
    await open(address);
    await settle(() => find("bots-headline") !== null);
    expect(text("bots-headline")).toBe("Fable beat you today.");
    expect(window.localStorage.getItem(BOTS_RECORD_STORE)).toBeNull();
  }, 15_000);

  test.each([
    ["1", "Fable beat you today."],
    [null, null],
  ])("an ordinary visit has the bots in its results only where a record is kept: %s", async (kept, headline) => {
    bots = [{ key: "fable", name: "Fable", answers: PACK.cards.map((card) => fullGuess(card)), reasons: PACK.cards.map(() => "") }];
    if (kept) window.localStorage.setItem(BOTS_RECORD_STORE, kept);
    await open("/guess?from=start");
    for (let i = 0; i < 15; i++) {
      if (find("tap-0")) await click("tap-0");
      if (find("lock-button")) await click("lock-button");
      await click("next-button");
      if (find("round-button")) await click("round-button");
    }
    await settle(() => find("winner") !== null && (kept === null || find("bots-headline") !== null));
    expect(find("winner")).not.toBeNull();
    expect(text("bots-headline")).toBe(headline);
    expect(calls("/api/guess/bots").length > 0).toBe(kept !== null);
  });

  test("version a sees no crowd and still adds to it", async () => {
    jest.spyOn(Math, "random").mockReturnValue(0);
    await open(AD);
    await playFive();
    expect(find("five-card-next-rival")).toBeNull();
    await click("round-button");
    await playFive();
    expect(find("crowd-result")).toBeNull();
    expect(find("step-headline")).not.toBeNull();
    expect(calls("/api/guess/crowd")).toEqual([]);
    expect(sent()).toHaveLength(1);
  });

  test("with too few games there is no crowd, and both stops stay as they were", async () => {
    crowd = { day: DAY, cards: 10, source: "none", players: 0, right: 0 };
    jest.spyOn(Math, "random").mockReturnValue(0.9);
    await open(AD);
    await playFive();
    await settle(() => calls("/api/guess/crowd").length > 0);
    expect(find("five-card-next-rival")).toBeNull();
    expect(find("five-card-rank-note")).not.toBeNull();
    await click("round-button");
    await playFive();
    expect(find("crowd-result")).toBeNull();
    expect(find("step-headline")).not.toBeNull();
  });

  test("a day is added once in a browser, with nothing but the day and the number", () => {
    addToCrowd(DAY, 4);
    addToCrowd(DAY, 9);
    expect(sent()).toEqual([{ day: DAY, cards: 10, right: 4 }]);
    expect(calls("/api/guess/crowd", "POST")[0][1]?.credentials).toBe("omit");
    expect(window.localStorage.getItem(CROWD_SENT_KEY)).toBe(DAY);
  });

  test("the words follow the numbers, and today's average is never called the week's", () => {
    const today = { source: "today", players: 50, right: 270 } as const;
    expect([5, 6].map((mine) => crowdVerdict(mine, today))).toEqual(["The crowd is ahead of you.", "You beat the crowd!"]);
    expect(crowdAverageLine(5, today)).toBe("Today, people get 5.4 of 10 on average.");
  });

  test.each([
    [124, "You beat the crowd!", "just under 5"],
    [125, "You tied the crowd.", "5"],
    [126, "The crowd is ahead of you.", "just over 5"],
  ])("a close call is never rounded into a tie: %s right answers from 25 players", (right, verdict, average) => {
    const crowd = { source: "today", players: 25, right } as const;
    expect(crowdVerdict(5, crowd)).toBe(verdict);
    expect(crowdAverageLine(5, crowd)).toBe(`Today, people get ${average} of 10 on average.`);
  });

  test.each(["look", "words"])("a tab opened with ?%s adds nothing, and a real game after it counts", async (name) => {
    await open(`${AD}&${name}=b`);
    await playFive();
    // `look=b` also shows the bar, which has no stop after card 5.
    if (find("round-button")) await click("round-button");
    await playFive();
    expect(sent()).toEqual([]);
    expect(window.localStorage.getItem(CROWD_SENT_KEY)).toBeNull();

    // A new tab: this browser's own storage stays and the tab's doesn't.
    window.sessionStorage.clear();
    resetVersionsForTests();
    window.history.replaceState(null, "", "/guess");
    addToCrowd(DAY, 4);
    expect(sent()).toHaveLength(1);
  });

  test("a score out of ten needs ten answered tap cards, and a failed load is no crowd", async () => {
    const all = PACK.cards.map((card) => fullGuess(card));
    expect(rightOfFirstTen(PACK, all)).toBe(10);
    expect(rightOfFirstTen(PACK, all.slice(0, 9))).toBeNull();
    expect(rightOfFirstTen({ ...PACK, cards: PACK.cards.slice(5) }, all.slice(5))).toBeNull();
    jest.mocked(globalThis.fetch).mockRejectedValueOnce(new Error("offline"));
    expect(await loadCrowd(DAY)).toBeNull();
  });
});
