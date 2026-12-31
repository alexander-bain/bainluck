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

let mockAuth: Record<string, unknown> | null = null;
jest.mock("@/components/AuthProvider", () => ({
  ...jest.requireActual("@/components/AuthProvider"),
  useOptionalAuthContext: () => mockAuth,
}));

import { pureLuckLine } from "@/app/guess/FiveCardResult";
import GuessPageClient from "@/app/guess/GuessPageClient";
import { PRIMARY } from "@/app/guess/playStyles";
import { resetDailyFunnelAttributionForTests } from "@/lib/guess/dailyFunnelAttribution";
import { coinEntry, emptyEntry, stepScore } from "@/lib/guess/engine";
import { INVITE_TEST } from "@/lib/guess/fiveCardInvite";
import { friendQuestionFrom, pickInWords, questionShareText } from "@/lib/guess/oneQuestion";
import { GUESS_PACK } from "@/lib/guess/pack";
import { saveBetCheckAnswer } from "@/lib/guess/storage";
import type { GamePack } from "@/lib/guess/types";
import { AFTER_FIVE_TEST, resetVersionsForTests, VERSIONS_STORE } from "@/lib/guess/versions";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const DAY = "2025-11-18";
const PACK: GamePack = { ...GUESS_PACK, id: DAY, code: "p15273five" };
const AD = "/guess?utm_source=meta&utm_medium=paid_social&utm_campaign=made_up&utm_content=card_1";
const PLAIN = "/guess?from=start";

/** The score for tapping the first choice on all five cards. */
const FIRST_CHOICES = { ...emptyEntry(PACK, "You", "here"), guesses: PACK.cards.map((_, i) => (i < 5 ? 0 : null)) };
const RIGHT = stepScore(PACK, FIRST_CHOICES, 0).right;
const PURE_LUCK = stepScore(PACK, coinEntry(PACK), 0).right;
/** Of those five answers, card 2 is the one furthest from the right one: 26% tapped, 48% on the other. */
const SHARE_TEXT = questionShareText(PACK.cards[1], 0);

function reply(status: number, body: unknown): Response {
  return { ok: status >= 200 && status < 300, status, json: async () => body } as unknown as Response;
}

describe("#15273: five cards are a whole game for someone who came from a paid ad", () => {
  const realFetch = globalThis.fetch;
  const realScrollTo = window.scrollTo;
  const realShare = (navigator as { share?: unknown }).share;
  const realClipboard = (navigator as { clipboard?: unknown }).clipboard;
  let host: HTMLDivElement;
  let root: ReturnType<typeof createRoot> | null = null;
  let fiveCardDayReply: () => Response;

  const find = (testId: string) => host.querySelector<HTMLElement>(`[data-testid="${testId}"]`);

  async function settle(done: () => boolean): Promise<void> {
    for (let i = 0; i < 35 && !done(); i++) {
      await act(async () => {
        await Promise.resolve();
        await Promise.resolve();
        await Promise.resolve();
      });
    }
  }

  async function click(el: HTMLElement | null): Promise<void> {
    if (!el) throw new Error("Nothing to click");
    // A person's taps are apart. The five-card score takes no tap in its first half second,
    // so that a double tap on "See your score" presses nothing on it (`FirstMomentShield`).
    jest.setSystemTime(Date.now() + 1000);
    await act(async () => el.click());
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

  /** Tap the first choice on the card in play and wait for its result. */
  async function answer(): Promise<void> {
    // A tap in the first moment of a new card is ignored as half of a double tap.
    jest.setSystemTime(Date.now() + 1000);
    await click(find("tap-0"));
    if (find("lock-button")) await click(find("lock-button"));
    jest.setSystemTime(Date.now() + 1000);
  }

  /** Answer cards until the last one's result is up. */
  async function play(cards: number): Promise<void> {
    for (let i = 0; i < cards; i++) {
      if (i > 0) await click(find("next-button"));
      await answer();
    }
  }

  function counted(): { step: string; utm_source: string; utm_content: string }[] {
    return jest
      .mocked(globalThis.fetch)
      .mock.calls.filter(([input]) => String(input).includes("/api/guess/funnel/event"))
      .map(([, init]) => JSON.parse(String(init?.body)));
  }
  const steps = () => counted().map((event) => event.step);

  /** The days this browser asked the server to count, in order. */
  function daysCounted(): unknown[] {
    return jest
      .mocked(globalThis.fetch)
      .mock.calls.filter(([input]) => String(input).includes("/api/guess/me/five-card-day"))
      .map(([, init]) => JSON.parse(String(init?.body)));
  }

  function signIn(uid: string): void {
    mockAuth = {
      user: { uid, displayName: null },
      isAuthenticated: true,
      isAuthAvailable: true,
      isLoading: false,
      authError: null,
      getToken: async () => `token-${uid}`,
    };
  }

  function setSharing(share: unknown, clipboard: unknown): void {
    Object.defineProperty(navigator, "share", { configurable: true, value: share });
    Object.defineProperty(navigator, "clipboard", { configurable: true, value: clipboard });
  }

  beforeEach(() => {
    jest.useFakeTimers({
      doNotFake: ["nextTick", "setImmediate", "clearImmediate", "setTimeout", "clearTimeout", "queueMicrotask"],
      now: new Date("2025-11-18T19:00:00Z"),
    });
    window.localStorage.clear();
    window.sessionStorage.clear();
    resetDailyFunnelAttributionForTests();
    saveBetCheckAnswer("no");
    // This file is about version a of the way on and of the invitation.
    // `afterFiveVersions15273` and `fiveCardInviteVersions15273` have the others.
    const versionA = { round: DAY, version: "a", owed: [], told: [] };
    resetVersionsForTests();
    window.sessionStorage.setItem(
      VERSIONS_STORE,
      JSON.stringify({ [AFTER_FIVE_TEST]: versionA, [INVITE_TEST]: versionA }),
    );
    window.scrollTo = jest.fn();
    mockAuth = null;
    fiveCardDayReply = () => reply(200, { day_pt: DAY, streak: 3 });
    globalThis.fetch = jest.fn(async (input: RequestInfo | URL) => {
      const address = String(input);
      if (address.includes("/api/guess/today")) {
        return reply(200, { day: DAY, today_day: DAY, is_today: true, edition_code: PACK.code, pack: PACK });
      }
      if (address.includes("/api/guess/me/five-card-day")) return fiveCardDayReply();
      if (address.includes("/api/guess/me/games")) {
        return reply(200, { day_pt: DAY, daily_played: false, daily_game: null, games: [], daily_days_played: 2, daily_streak: 2 });
      }
      return reply(200, { entries: [] });
    }) as typeof fetch;
    host = document.body.appendChild(document.createElement("div"));
  });

  afterEach(async () => {
    if (root) await close();
    host.remove();
    globalThis.fetch = realFetch;
    window.scrollTo = realScrollTo;
    setSharing(realShare, realClipboard);
    window.localStorage.clear();
    window.sessionStorage.clear();
    window.history.replaceState(null, "", "/");
    jest.useRealTimers();
  });

  it("makes five cards the day's game for an ad visitor, and offers the other ten for the leaderboard", async () => {
    await open(AD);
    await play(5);
    expect(find("next-button")?.textContent).toBe("See your score");
    expect(steps()).not.toContain("five_card_result");

    await click(find("next-button"));
    expect(find("five-card-score")?.textContent).toBe(`You got ${RIGHT} of 5`);
    expect(find("five-card-pure-luck")?.textContent).toBe(pureLuckLine(RIGHT, PURE_LUCK));
    expect(host.querySelectorAll('[data-testid^="five-card-mark-"]')).toHaveLength(5);
    expect(host.querySelectorAll('[aria-label$=": right"]')).toHaveLength(RIGHT);
    expect(find("five-card-played")?.textContent).toBe("You've played today's game.");
    expect(find("five-card-stop-note")?.textContent).toBe("You can stop here.");
    expect(find("five-card-rank-note")?.textContent).toBe("Then you get your next score. All 15 put you on today's leaderboard.");
    // The other ten are the main button. One card for a friend comes under it.
    expect(find("round-button")?.className).toBe(PRIMARY);
    expect(find("five-card-ask-line")?.textContent).toBe(
      "Your biggest miss: A Canadian Stanley Cup, or the Yankees in the World Series. Would a friend get it?",
    );
    expect(find("ask-a-friend-send")?.textContent).toBe("Ask a friend that one");
    expect(find("ask-a-friend-send")?.className).not.toContain(PRIMARY);
    expect(
      find("round-button")!.compareDocumentPosition(find("ask-a-friend-send")!) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
    // The way back tomorrow is an iPhone app, and this browser is not on an Apple device.
    expect(find("five-card-app")).toBeNull();
    expect(find("five-card-remind")).toBeNull();
    // Nobody is signed in, so there is no streak to keep or to show.
    expect(find("five-card-streak")).toBeNull();
    expect(daysCounted()).toEqual([]);
    expect(find("step-headline")).toBeNull();
    expect(host.querySelector('[data-testid^="return-"]')).toBeNull();
    expect(host.textContent).not.toContain("cards to go");
    expect(find("five-card-result")?.textContent).not.toMatch(/\b(bet|odds|books?|bookmakers?|markets?)\b/i);
    // Five cards are not a finish.
    expect(steps()).toEqual(["landing", "card_1_tap", "card_1", "card_2", "card_3", "card_4", "card_5", "five_card_result"]);

    expect(find("round-button")?.textContent).toBe("Play 5 more");
    await click(find("round-button"));
    expect(find("prompt")?.textContent).toBe(PACK.cards[5].prompt);

    // From here the game is the one everybody plays.
    await play(5);
    expect(find("next-button")?.textContent).toBe("See how Medium went");
    await click(find("next-button"));
    expect(find("five-card-result")).toBeNull();
    expect(find("step-headline")?.textContent).toContain("5 cards to go.");
    expect(steps().filter((step) => step === "five_card_result")).toHaveLength(1);
    expect(steps()).not.toContain("card_15_finish");
  });

  it("ends with the way back tomorrow on an iPhone in Facebook, under both buttons and safe from a double tap", async () => {
    const agent = jest
      .spyOn(window.navigator, "userAgent", "get")
      .mockReturnValue("Mozilla/5.0 (iPhone; CPU iPhone OS 18_5 like Mac OS X) AppleWebKit/605.1.15 Mobile/15E148 [FBAN/FBIOS]");
    try {
      await open(AD);
      await play(5);
      expect(find("five-card-app")).toBeNull();
      await click(find("next-button"));
      const link = find("five-card-app-link");
      expect(
        find("ask-a-friend-send")!.compareDocumentPosition(link!) & Node.DOCUMENT_POSITION_FOLLOWING,
      ).toBeTruthy();
      expect(find("round-button")?.className).toBe(PRIMARY);
      // Nothing has a place on the screen here, so it is not seen (`adVisitorFit15273`, `fiveCardAppLink15273`).
      expect(steps()).not.toContain("five_card_app_seen");

      // The App Store does not open in a test.
      link!.addEventListener("click", (event) => event.preventDefault());
      await act(async () => link!.click());
      expect(steps()).not.toContain("five_card_app_tap");
      await click(link);
      expect(steps().filter((step) => step === "five_card_app_tap")).toHaveLength(1);
      expect(counted().at(-1)).toMatchObject({ step: "five_card_app_tap", utm_source: "meta", utm_content: "card_1" });
    } finally {
      agent.mockRestore();
    }
  });

  it("offers a reminder on Android, under both buttons and safe from a double tap", async () => {
    const agent = jest
      .spyOn(window.navigator, "userAgent", "get")
      .mockReturnValue("Mozilla/5.0 (Linux; Android 15; Pixel 9; wv) AppleWebKit/537.36 Chrome/131.0.0.0 Mobile Safari/537.36 [FB_IAB/FB4A]");
    try {
      await open(AD);
      await play(5);
      await click(find("next-button"));
      expect(find("five-card-app")).toBeNull();
      const link = find("five-card-remind-link");
      expect(
        find("ask-a-friend-send")!.compareDocumentPosition(link!) & Node.DOCUMENT_POSITION_FOLLOWING,
      ).toBeTruthy();
      // The calendar does not open in a test.
      link!.addEventListener("click", (event) => event.preventDefault());
      await act(async () => link!.click());
      expect(steps()).not.toContain("five_card_remind_tap");
      await click(link);
      expect(steps().filter((step) => step === "five_card_remind_tap")).toHaveLength(1);
    } finally {
      agent.mockRestore();
    }
  });

  it("brings the score back, without counting it again, when an ad visitor reopens the game", async () => {
    await open(AD);
    await play(5);
    await click(find("next-button"));
    await close();

    await open("/guess");
    await click(find("carry-on"));
    expect(find("five-card-score")?.textContent).toBe(`You got ${RIGHT} of 5`);
    expect(steps().filter((step) => step === "five_card_result")).toHaveLength(1);
  });

  it("counts the day for a signed-in player's streak, and shows the streak only once it is kept", async () => {
    signIn("p1");
    fiveCardDayReply = () => reply(500, {});
    await open(AD);
    await play(5);
    expect(daysCounted()).toEqual([]);
    await click(find("next-button"));
    await settle(() => daysCounted().length > 0);
    await settle(() => false);
    expect(daysCounted()).toEqual([{ day_pt: DAY }]);
    expect(find("five-card-streak")).toBeNull();

    // It failed, so the next card tries again.
    fiveCardDayReply = () => reply(200, { day_pt: DAY, streak: 3 });
    await click(find("round-button"));
    await settle(() => daysCounted().length > 1);
    await settle(() => false);
    expect(daysCounted()).toHaveLength(2);

    // Kept: no more asking on later cards.
    await play(2);
    await settle(() => false);
    expect(daysCounted()).toHaveLength(2);
  });

  it("shows the streak with today in it, and gives a day played here to one account only", async () => {
    signIn("p1");
    await open(AD);
    await play(5);
    await click(find("next-button"));
    await settle(() => find("five-card-streak") !== null);
    expect(find("five-card-streak")?.textContent).toBe("3-day streak.");
    // In the place of the line that was there, so the buttons under it stay where they were.
    expect(find("five-card-stop-note")).toBeNull();
    expect(find("five-card-streak")?.parentElement).toBe(find("five-card-played")?.parentElement);
    await close();

    signIn("p2");
    await open("/guess");
    await click(find("carry-on"));
    await settle(() => false);
    expect(find("five-card-score")).not.toBeNull();
    expect(find("five-card-streak")).toBeNull();
    expect(daysCounted()).toHaveLength(1);
  });

  it("counts nothing for a streak after five cards of a plain visit", async () => {
    signIn("p1");
    await open(PLAIN);
    await play(5);
    await click(find("next-button"));
    await settle(() => false);
    expect(find("step-headline")?.textContent).toContain("10 cards to go.");
    expect(daysCounted()).toEqual([]);
  });

  it("leaves everyone else's fifth card and step screen as they were", async () => {
    await open(PLAIN);
    await play(5);
    expect(find("next-button")?.textContent).toBe("See how Easy went");
    await click(find("next-button"));
    expect(find("five-card-result")).toBeNull();
    expect(find("five-card-ask")).toBeNull();
    expect(find("step-headline")?.textContent).toContain("10 cards to go.");
    expect(find("round-button")?.textContent).toBe("On to Medium");
    expect(steps()).toEqual(["landing", "card_1_tap", "card_1", "card_2", "card_3", "card_4", "card_5"]);
  });

  it("sends the biggest miss in one tap, and counts only a share that went out, apart from one on card 1", async () => {
    const share = jest
      .fn()
      .mockRejectedValueOnce(Object.assign(new Error("closed"), { name: "AbortError" }))
      .mockResolvedValue(undefined);
    setSharing(share, undefined);
    await open(AD);
    await play(5);
    await click(find("next-button"));

    await click(find("ask-a-friend-send"));
    expect(steps()).not.toContain("five_card_share");

    await click(find("ask-a-friend-send"));
    await settle(() => steps().includes("five_card_share"));
    expect(steps().filter((step) => step === "five_card_share")).toHaveLength(1);
    expect(counted().at(-1)).toMatchObject({ step: "five_card_share", utm_source: "meta", utm_content: "card_1" });

    const sent = share.mock.calls[1][0] as { text: string; url: string };
    expect(sent.text).toBe(SHARE_TEXT);
    const link = new URL(sent.url);
    expect(link.pathname).toBe("/guess");
    expect(link.searchParams.get("day")).toBe(DAY);
    expect(link.searchParams.get("utm_source")).toBe("share");
    expect(link.searchParams.get("utm_medium")).toBe("web");
    expect(link.searchParams.get("utm_content")).toBe("five_card_surprise");
    // The link opens the question with this player's pick. Their score and other answers stay here,
    // and so does the news that they missed it: on a card with two answers that gives it away.
    expect(friendQuestionFrom(link.searchParams, PACK)).toEqual({ index: 1, pick: 0 });
    expect(sent.text).not.toMatch(/miss|got|wrong|right|surpris|26|48/i);
    expect(link.hash).toBe("");
    expect(sent.text).not.toContain(`${RIGHT} of 5`);
    expect(steps()).not.toContain("question_share");
  });

  it("copies the message where there is no share sheet, as in an app's own browser", async () => {
    const writeText = jest.fn().mockRejectedValueOnce(new Error("blocked")).mockResolvedValue(undefined);
    setSharing(undefined, { writeText });
    await open(AD);
    await play(5);
    await click(find("next-button"));

    await click(find("ask-a-friend-send"));
    await settle(() => (find("ask-a-friend")?.textContent ?? "").includes("Sharing is blocked here."));
    expect(find("ask-a-friend")?.querySelector("input")?.value).toContain("utm_content=five_card_surprise");
    expect(steps()).not.toContain("five_card_share");

    await click(find("ask-a-friend-send"));
    await settle(() => steps().includes("five_card_share"));
    expect(find("ask-a-friend-send")?.textContent).toBe("Copied. Now paste it to a friend");
    expect(writeText).toHaveBeenLastCalledWith(expect.stringContaining(`${SHARE_TEXT}\nhttps://`));
  });

  it("opens a friend on the question, counts them on a row of their own, and lets them pass it on", async () => {
    const share = jest.fn().mockResolvedValue(undefined);
    setSharing(share, undefined);
    await open(
      `/guess?c=invite&day=${DAY}&ask=0&utm_content=five_card_question&utm_source=share&utm_medium=web&utm_campaign=game`,
    );
    expect(find("guess-home-container")).toBeNull();
    expect(find("friend-ask")?.textContent).toContain(`Your friend said ${pickInWords(PACK.cards[0], 0)}`);
    await click(find("tap-0"));
    await click(find("ask-a-friend-send"));
    await settle(() => steps().includes("question_share"));
    expect(steps()).toEqual(["landing", "card_1_tap", "card_1", "question_share"]);
    for (const event of counted()) expect(event).toMatchObject({ utm_source: "share", utm_content: "five_card_question" });
  });

  it("still opens the usual first screen for a whole-game link sent before this", async () => {
    await open(`/guess?c=invite&day=${DAY}&utm_content=five_card&utm_source=share&utm_medium=web&utm_campaign=game`);
    expect(find("guess-home-container")).not.toBeNull();
    expect(counted()).toEqual([expect.objectContaining({ step: "landing", utm_content: "five_card" })]);
  });

  test.each([
    [4, 2, "You beat Pure Luck, the pretend player that picks at random. It got 2."],
    [2, 2, "You tied Pure Luck, the pretend player that picks at random."],
    [1, 3, "Pure Luck, the pretend player that picks at random, got 3."],
  ])("%s against %s says who did better", (mine, pureLuck, line) => {
    expect(pureLuckLine(mine, pureLuck)).toBe(line);
  });

  test.each([
    ["ad_a", "ad_b"],
    ["ad_b", "ad_a"],
  ])("Checker #8230601431: resuming %s's five-card score via %s and sharing never credits five_card_share to %s", async (firstAd, secondAd) => {
    const share = jest.fn().mockResolvedValue(undefined);
    setSharing(share, undefined);

    const firstUrl = `/guess?utm_source=meta&utm_medium=paid_social&utm_campaign=camp_res&utm_content=${firstAd}`;
    const secondUrl = `/guess?utm_source=meta&utm_medium=paid_social&utm_campaign=camp_res&utm_content=${secondAd}`;

    // Reach firstAd's five-card result without sharing.
    await open(firstUrl);
    await play(5);
    await click(find("next-button"));
    expect(find("five-card-score")).not.toBeNull();
    expect(counted().some((e) => e.step === "five_card_result" && e.utm_content === firstAd)).toBe(true);

    // Open secondAd in the same browser (full reload clears in-memory funnel state), resume to the five-card score, and share once.
    await close();
    resetDailyFunnelAttributionForTests();
    await open(secondUrl);
    if (find("carry-on")) await click(find("carry-on"));
    expect(find("five-card-score")).not.toBeNull();
    await click(find("ask-a-friend-send"));
    await settle(() => share.mock.calls.length === 1);

    // secondAd never recorded five_card_result, so it must NOT receive five_card_share.
    const secondAdEvents = counted().filter((e) => e.utm_content === secondAd);
    expect(secondAdEvents.map((e) => e.step)).not.toContain("five_card_result");
    expect(secondAdEvents.map((e) => e.step)).not.toContain("five_card_share");
  });
});
