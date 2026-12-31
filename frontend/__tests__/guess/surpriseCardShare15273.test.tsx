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

import GuessPageClient from "@/app/guess/GuessPageClient";
import { resetDailyFunnelAttributionForTests } from "@/lib/guess/dailyFunnelAttribution";
import { emptyEntry, fullGuess } from "@/lib/guess/engine";
import { INVITE_TEST } from "@/lib/guess/fiveCardInvite";
import { saveFriendAnswer } from "@/lib/guess/friendAnswers";
import { friendQuestionFrom, pickInWords, questionInWords } from "@/lib/guess/oneQuestion";
import { GUESS_PACK } from "@/lib/guess/pack";
import { buildGuessShareMetadata } from "@/lib/guess/sharePreview";
import { loadGame, saveBetCheckAnswer, saveGame } from "@/lib/guess/storage";
import { cardToSend, tapGap } from "@/lib/guess/surprise";
import type { GamePack, TapCard } from "@/lib/guess/types";
import { resetVersionsForTests, VERSIONS_STORE } from "@/lib/guess/versions";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const DAY = "2025-11-18";
const EARLIER_DAY = "2025-11-17";
const PACK: GamePack = { ...GUESS_PACK, id: DAY, code: "p15273surp" };
const EARLIER_PACK: GamePack = { ...PACK, id: EARLIER_DAY, code: "p15273old" };
const AD = "/guess?utm_source=meta&utm_medium=paid_social&utm_campaign=made_up&utm_content=card_1";
const TAGS = "utm_content=five_card_surprise&utm_source=share&utm_medium=web&utm_campaign=game";
const RIGHT = PACK.cards.slice(0, 5).map(fullGuess);
const WRONG = RIGHT.map((guess) => 1 - guess);
/** Points between the two answers on each of the five: 60, 26 or 48, 64, 28 or 11, 42. */
const GAPS = [10, 22, 14, 17, 8];

const friendLink = (card: number, pick: number, day = DAY) => `/guess?c=invite&day=${day}&ask=${pick}&card=${card}&${TAGS}`;

function reply(status: number, body: unknown): Response {
  return { ok: status >= 200 && status < 300, status, json: async () => body } as unknown as Response;
}

describe("#15273: which of the five cards is offered", () => {
  it("measures a card by the numbers it already carries", () => {
    expect(PACK.cards.slice(0, 5).map((card, i) => tapGap(card as TapCard, WRONG[i]))).toEqual(GAPS);
    expect(PACK.cards.slice(0, 5).map((card, i) => tapGap(card as TapCard, RIGHT[i]))).toEqual(GAPS);
  });

  it("offers the biggest miss, else the closest call, and the earlier card on a tie", () => {
    expect(cardToSend(PACK, WRONG)).toEqual({ index: 1, why: "miss" });
    expect(cardToSend(PACK, [RIGHT[0], RIGHT[1], WRONG[2], RIGHT[3], WRONG[4]])).toEqual({ index: 2, why: "miss" });
    expect(cardToSend(PACK, RIGHT)).toEqual({ index: 4, why: "close" });
    const twins = { ...PACK, cards: PACK.cards.map((card, i) => (i < 5 ? PACK.cards[0] : card)) };
    expect(cardToSend(twins, Array(5).fill(WRONG[0]))).toEqual({ index: 0, why: "miss" });
    expect(cardToSend(PACK, [])).toBeNull();
  });
});

describe("#15273: sending it, and the friend who opens it", () => {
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
        await Promise.resolve();
        await Promise.resolve();
        await Promise.resolve();
      });
    }
  }

  async function click(el: HTMLElement | null): Promise<void> {
    if (!el) throw new Error("Nothing to click");
    // A person's taps are apart, and a new screen ignores the first half second.
    jest.setSystemTime(Date.now() + 1000);
    await act(async () => el.click());
  }

  async function open(address: string): Promise<void> {
    window.history.replaceState(null, "", address);
    root = createRoot(host);
    await act(async () => root?.render(<GuessPageClient />));
    await settle(() => ["card", "guess-home-container", "friend-already-answered"].some((id) => find(id) !== null));
  }

  async function close(): Promise<void> {
    await act(async () => root?.unmount());
    root = null;
  }

  async function answer(place: number): Promise<void> {
    await click(find(`tap-${place}`));
    if (find("lock-button")) await click(find("lock-button"));
  }

  function counted(): { step: string; utm_source: string; utm_content: string }[] {
    return jest
      .mocked(globalThis.fetch)
      .mock.calls.filter(([input]) => String(input).includes("/api/guess/funnel/event"))
      .map(([, init]) => JSON.parse(String(init?.body)));
  }
  const steps = () => counted().map((event) => event.step);

  beforeEach(() => {
    jest.useFakeTimers({
      doNotFake: ["nextTick", "setImmediate", "clearImmediate", "setTimeout", "clearTimeout", "queueMicrotask"],
      now: new Date("2025-11-18T19:00:00Z"),
    });
    window.localStorage.clear();
    window.sessionStorage.clear();
    resetDailyFunnelAttributionForTests();
    // This file is about version a of the invitation. `fiveCardInviteVersions15273` has the other two.
    resetVersionsForTests();
    window.sessionStorage.setItem(
      VERSIONS_STORE,
      JSON.stringify({ [INVITE_TEST]: { round: DAY, version: "a", owed: [], told: [] } }),
    );
    window.scrollTo = jest.fn();
    share = jest.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "share", { configurable: true, value: share });
    globalThis.fetch = jest.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/api/guess/today") && url.includes(EARLIER_DAY)) {
        return reply(200, { day: EARLIER_DAY, today_day: DAY, is_today: false, edition_code: EARLIER_PACK.code, pack: EARLIER_PACK });
      }
      if (url.includes("/api/guess/today")) {
        return reply(200, { day: DAY, today_day: DAY, is_today: true, edition_code: PACK.code, pack: PACK });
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
    Object.defineProperty(navigator, "share", { configurable: true, value: realShare });
    window.localStorage.clear();
    window.sessionStorage.clear();
    window.history.replaceState(null, "", "/");
    jest.useRealTimers();
  });

  it("keeps the other four behind one button, and sends the one that is picked", async () => {
    await open(AD);
    for (let i = 0; i < 5; i++) {
      await answer(RIGHT[i]);
      await click(find("next-button"));
    }
    // However long a card's name is, a short phone keeps the button clear of the privacy banner.
    expect(find("five-card-ask-line")?.className).toContain("[@media(max-height:599px)]:line-clamp-2");
    expect(find("five-card-ask-line")?.textContent).toBe(
      "The closest call: Kelce catches seven touchdowns. Would a friend get it?",
    );
    expect(find("five-card-others")).toBeNull();

    await click(find("five-card-other"));
    expect(host.querySelectorAll('[data-testid="five-card-others"] li')).toHaveLength(4);
    await click(find("five-card-other-1"));
    expect(find("five-card-others")).toBeNull();
    expect(find("five-card-ask-line")?.textContent).toBe("Card 1: Harry Potter series tops 75. Would a friend get it?");

    await click(find("ask-a-friend-send"));
    await settle(() => steps().includes("five_card_share"));
    const link = new URL((share.mock.calls[0][0] as { url: string }).url);
    // A link for card 1 is the one friends have been sent all along.
    expect(link.searchParams.get("card")).toBeNull();
    expect(friendQuestionFrom(link.searchParams, PACK)).toEqual({ index: 0, pick: RIGHT[0] });
  });

  it("opens a friend on that card, then plays the day's game with their answer kept", async () => {
    await open(friendLink(3, 0));
    expect(find("friend-ask")?.textContent).toContain(`Your friend said ${pickInWords(PACK.cards[2], 0)}`);
    expect(find("prompt")?.textContent).toBe(PACK.cards[2].prompt);
    // Nothing on the screen says who was right until they have answered.
    expect(host.textContent).not.toContain("64%");
    await click(find("tap-1"));
    expect(find("friend-compare")?.textContent).toBe("You got it. Your friend didn't.");
    expect(steps()).toEqual(["landing", "card_1_tap", "card_1"]);

    await click(find("ask-a-friend-send"));
    await settle(() => steps().includes("question_share"));
    const passedOn = new URL((share.mock.calls[0][0] as { url: string }).url);
    expect(friendQuestionFrom(passedOn.searchParams, PACK)).toEqual({ index: 2, pick: 1 });
    expect(passedOn.searchParams.get("utm_content")).toBe("one_question_passed_on");

    await click(find("friend-card-play"));
    await settle(() => find("card") !== null && find("friend-card-answered") === null);
    expect(find("bet-check-gate")).toBeNull();
    expect(find("prompt")?.textContent).toBe(PACK.cards[0].prompt);
    await answer(0);
    await click(find("next-button"));
    expect(find("no-betting-note")).not.toBeNull();
    await answer(0);
    expect(find("kept-answer-note")).toBeNull();
    expect(steps()).not.toContain("card_3");

    // Card 3 is not asked twice: its result comes up, and it counts now.
    await click(find("next-button"));
    expect(find("reveal")).not.toBeNull();
    expect(find("prompt")?.textContent).toBe(PACK.cards[2].prompt);
    expect(find("kept-answer-note")).not.toBeNull();
    expect(steps()).toContain("card_3");
    await click(find("next-button"));
    expect(find("prompt")?.textContent).toBe(PACK.cards[3].prompt);
    expect(find("card")).not.toBeNull();
    expect(loadGame(PACK)?.here[0].guesses.slice(0, 4)).toEqual([0, 0, 1, null]);
    for (const event of counted()) expect(event).toMatchObject({ utm_source: "share", utm_content: "five_card_surprise" });
  });

  it("still has the answer after a reload", async () => {
    saveBetCheckAnswer("no");
    await open(friendLink(2, 0));
    await click(find("tap-1"));
    await click(find("friend-card-play"));
    await settle(() => find("friend-card-answered") === null);
    await answer(0);
    await close();

    // The same link again: they are told how they compared, not asked twice.
    await open(friendLink(2, 0));
    expect(find("friend-card")).toBeNull();
    expect(find("friend-already-answered")?.textContent).toContain("You got it. Your friend didn't.");
    await click(find("carry-on"));
    await click(find("next-button"));
    expect(find("kept-answer-note")).not.toBeNull();
    expect(loadGame(PACK)?.here[0].guesses[1]).toBe(1);
  });

  it("comes back to the result, not the card, when they leave before the game starts", async () => {
    await open(friendLink(3, 1));
    await click(find("tap-0"));
    expect(find("friend-compare")?.textContent).toBe("Your friend got this one.");
    await close();

    // The answer was on screen, so the first one stands, also if the link now holds another pick.
    await open(friendLink(3, 0));
    expect(find("tap-1")).toBeNull();
    expect(find("friend-compare")?.textContent).toBe("You and your friend both missed it.");
    await close();

    // So does it in a game begun without the link.
    saveBetCheckAnswer("no");
    await open("/guess?from=start");
    await answer(0);
    await click(find("next-button"));
    await answer(0);
    await click(find("next-button"));
    expect(find("kept-answer-note")).not.toBeNull();
    expect(loadGame(PACK)?.here[0].guesses[2]).toBe(0);
  });

  it("shows no later card early in a game two people are playing on this phone", async () => {
    const here = ["Jordan", "Taylor"].map((name) => ({
      ...emptyEntry(PACK, name, "here"),
      guesses: PACK.cards.map((_, i) => (i === 0 ? 0 : null)),
    }));
    saveGame({ packId: DAY, phase: "play", index: 1, turn: 0, here, link: [] });
    await open(friendLink(3, 0));
    expect(find("friend-card")).toBeNull();
    expect(find("carry-on")).not.toBeNull();
  });

  it("gives the answer to the first of two players, and the second still takes a turn", async () => {
    await open(friendLink(2, 0));
    await click(find("tap-1"));
    await close();
    const here = ["Jordan", "Taylor"].map((name) => ({
      ...emptyEntry(PACK, name, "here"),
      guesses: PACK.cards.map((_, i) => (i === 0 ? 0 : null)),
    }));
    saveGame({ packId: DAY, phase: "reveal", index: 0, turn: 0, here, link: [] });
    await open("/guess");
    await click(find("carry-on"));
    await click(find("next-button"));
    expect(find("card")).not.toBeNull();
    expect(find("reveal")).toBeNull();
    await answer(0);
    expect(find("reveal")).not.toBeNull();
    expect(loadGame(PACK)?.here.map((player) => player.guesses[1])).toEqual([1, 0]);
  });

  test.each([
    ["before the game gets to it", 1],
    ["while it is up", 2],
  ])("honors an answer given in another tab %s", async (_when, cardsPlayed) => {
    saveBetCheckAnswer("no");
    await open("/guess?from=start");
    for (let i = 0; i < cardsPlayed; i++) {
      await answer(0);
      await click(find("next-button"));
    }
    // Another tab of this browser opens the link to card 3 and misses it.
    expect(saveFriendAnswer(PACK, { index: 2, pick: 0 })).toBe(0);
    expect(saveFriendAnswer(PACK, { index: 2, pick: 1 })).toBe(0);
    if (cardsPlayed === 1) {
      await answer(0);
      await click(find("next-button"));
    } else {
      await answer(1);
    }
    expect(find("reveal")).not.toBeNull();
    expect(find("prompt")?.textContent).toBe(PACK.cards[2].prompt);
    expect(find("kept-answer-note")).not.toBeNull();
    expect(loadGame(PACK)?.here[0].guesses[2]).toBe(0);
  });

  it("keeps two friends' cards at once", async () => {
    await open(friendLink(4, 0));
    await click(find("tap-1"));
    await click(find("friend-card-play"));
    await settle(() => find("friend-card-answered") === null);
    await answer(0);
    await close();

    await open(friendLink(3, 0));
    await click(find("tap-1"));
    await click(find("friend-card-play"));
    await settle(() => find("carry-on") !== null);
    await click(find("carry-on"));
    await click(find("next-button"));
    await answer(0);
    for (const card of [2, 3]) {
      await click(find("next-button"));
      expect(find("prompt")?.textContent).toBe(PACK.cards[card].prompt);
      expect(find("kept-answer-note")).not.toBeNull();
    }
    expect(loadGame(PACK)?.here[0].guesses.slice(0, 4)).toEqual([0, 0, 1, 1]);
  });

  it("leaves the card to the next player on the same phone", async () => {
    saveBetCheckAnswer("no");
    await open(friendLink(2, 0));
    await click(find("tap-1"));
    await click(find("friend-card-play"));
    await settle(() => find("friend-card-answered") === null);
    for (let i = 0; i < PACK.cards.length; i++) {
      if (find("card")) {
        if (find("tap-0")) await click(find("tap-0"));
        if (find("lock-button")) await click(find("lock-button"));
      }
      await click(find("next-button"));
      if (find("round-button")) await click(find("round-button"));
    }
    await settle(() => find("again-button") !== null);
    await click(find("again-button"));
    await click(find("start-button"));
    await settle(() => find("card") !== null);
    await answer(0);
    await click(find("next-button"));
    expect(find("prompt")?.textContent).toBe(PACK.cards[1].prompt);
    expect(find("card")).not.toBeNull();
    expect(find("reveal")).toBeNull();
    expect(find("kept-answer-note")).toBeNull();
  });

  it("sends a friend with an earlier day's card on to today's game", async () => {
    await open(friendLink(5, 0, EARLIER_DAY));
    await click(find("tap-0"));
    expect(find("friend-compare")?.textContent).toBe("You and your friend both got it.");
    expect(find("friend-card-play")).toBeNull();
    expect(find("todays-game-link")?.getAttribute("href")).toContain("utm_content=one_question_next");
  });

  it("tells a friend who had played that card how they compare", async () => {
    const here = [{ ...emptyEntry(PACK, "You", "here"), guesses: PACK.cards.map(fullGuess) }];
    saveGame({ packId: DAY, phase: "results", index: PACK.cards.length - 1, turn: 0, here, link: [] });
    await open(friendLink(4, WRONG[3]));
    expect(find("friend-already-answered")?.textContent).toContain(questionInWords(PACK.cards[3]));
    expect(find("friend-already-answered")?.textContent).toContain("You got it. Your friend didn't.");
    expect(find("friend-card")).toBeNull();
    expect(counted()).toEqual([expect.objectContaining({ step: "landing", utm_content: "one_question_back" })]);
  });

  test.each(["0", "16", "x", "2.5"])("a link with card %s opens the usual first screen", async (card) => {
    await open(`/guess?c=invite&day=${DAY}&ask=0&card=${card}&${TAGS}`);
    expect(find("guess-home-container")).not.toBeNull();
    expect(find("friend-card")).toBeNull();
  });

  it("opens FriendCard for a shareable card past card 5, and falls back to home for unsupported kinds", async () => {
    const chanceIdx = PACK.cards.findIndex((c, i) => i >= 5 && c.kind === "chance");
    if (chanceIdx >= 0) {
      await open(friendLink(chanceIdx + 1, 55));
      expect(find("friend-card")).not.toBeNull();
      expect(find("friend-card-lock")).not.toBeNull();
    }
    const unsupportedIdx = PACK.cards.findIndex((c, i) => i >= 5 && (c.kind === "count" || c.kind === "duo"));
    if (unsupportedIdx >= 0) {
      await open(friendLink(unsupportedIdx + 1, 1));
      expect(find("guess-home-container")).not.toBeNull();
      expect(find("friend-card")).toBeNull();
    }
  });

  it("previews that card, in words and in its picture, without the answer", () => {
    const meta = buildGuessShareMetadata({ pack: PACK, rawDay: DAY, rawAsk: "1", rawCard: "3" });
    expect(meta.openGraph?.title).toBe(questionInWords(PACK.cards[2]));
    expect(meta.openGraph?.images).toEqual([expect.objectContaining({ url: `/guess/share-image?q=1&day=${DAY}&card=3` })]);
    expect(String(meta.openGraph?.url)).toContain("card=3");
    expect(String(meta.openGraph?.title)).not.toContain("64");
  });
});
