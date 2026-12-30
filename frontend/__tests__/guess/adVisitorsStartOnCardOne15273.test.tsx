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
import { withoutClosingMarket, withoutMarketWord } from "@/app/guess/DailyCard";
import { GAME_STICKY_CTA_CLASS } from "@/app/guess/playStyles";
import { isPaidAdLink } from "@/lib/guess/adLink";
import { resetDailyFunnelAttributionForTests } from "@/lib/guess/dailyFunnelAttribution";
import { emptyEntry, isTap } from "@/lib/guess/engine";
import { GUESS_PACK } from "@/lib/guess/pack";
import { hasAnsweredBetCheck, saveGame } from "@/lib/guess/storage";
import type { GamePack } from "@/lib/guess/types";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const DAY = "2025-11-18";
const PACK: GamePack = { ...GUESS_PACK, id: DAY, code: "p15273ad" };
const EARLIER_DAY = "2025-11-15";
const EARLIER_PACK: GamePack = { ...GUESS_PACK, id: EARLIER_DAY, code: "p15273old" };
const META_AD = "?utm_source=meta&utm_medium=paid_social&utm_campaign=made_up&utm_content=card_1";
const OLD_META_AD = "?utm_source=meta&utm_medium=paid&utm_campaign=made_up";

function reply(status: number, body: unknown): Response {
  return { ok: status >= 200 && status < 300, status, json: async () => body } as unknown as Response;
}

const BACK_TOMORROW_RULES = {
  base_pct: 24,
  base_basis: "Made up.",
  deltas: {},
  observed_bases: {
    plain: { key: "plain", n: 200, returned: 75, pct: 38, margin_pct: null, sentence: "Of 200 players on their first day, 75 came back the next day." },
  },
};
const NO_BETTING_NOTE = "There's no betting here: nothing to bet, nothing to buy. You just guess.";
const AD_PURE_LUCK_LINE = "Pure Luck is a pretend player that picks at random. Try to beat its score.";

describe("#15273: an ad opens on card 1, and its visitor is told there is no betting", () => {
  const realFetch = globalThis.fetch;
  const realScrollTo = window.scrollTo;
  let host: HTMLDivElement;
  let root: ReturnType<typeof createRoot> | null = null;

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
    await act(async () => el.click());
  }

  async function open(address: string): Promise<void> {
    window.history.replaceState(null, "", address);
    root = createRoot(host);
    await act(async () => root?.render(<GuessPageClient />));
    await settle(() => ["card", "bet-check-gate", "guess-home-container", "reveal"].some((id) => find(id) !== null));
  }

  /** True when the first part comes before the second on the page. */
  const comesBefore = (first: Element | null, second: Element | null) =>
    Boolean(first && second && first.compareDocumentPosition(second) & Node.DOCUMENT_POSITION_FOLLOWING);

  const board = () => host.querySelector('[aria-label="The board"]');

  const firstTap = () => host.querySelector<HTMLElement>('[data-testid="card"] [data-testid^="tap-"]');

  /** An ad visitor's one tap, and the moment it takes to read the result. */
  async function answerInOneTap(): Promise<void> {
    await click(firstTap());
    jest.setSystemTime(Date.now() + 1000);
  }

  /** On to the next card, and the moment it takes to read it. */
  async function nextCard(): Promise<void> {
    await click(find("next-button"));
    jest.setSystemTime(Date.now() + 1000);
  }

  function countedSteps(): string[] {
    return jest
      .mocked(globalThis.fetch)
      .mock.calls.filter(([input]) => String(input).includes("/api/guess/funnel/event"))
      .map(([, init]) => JSON.parse(String(init?.body)).step as string);
  }

  async function close(): Promise<void> {
    await act(async () => root?.unmount());
    root = null;
  }

  beforeEach(() => {
    jest.useFakeTimers({
      doNotFake: ["nextTick", "setImmediate", "clearImmediate", "setTimeout", "clearTimeout", "queueMicrotask"],
      now: new Date("2025-11-18T19:00:00Z"),
    });
    window.localStorage.clear();
    window.sessionStorage.clear();
    resetDailyFunnelAttributionForTests();
    window.scrollTo = jest.fn();
    globalThis.fetch = jest.fn(async (input: RequestInfo | URL) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/guess/today") && url.includes(EARLIER_DAY)) {
        return reply(200, {
          day: EARLIER_DAY, today_day: DAY, is_today: false, edition_code: EARLIER_PACK.code, pack: EARLIER_PACK,
        });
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
    window.localStorage.clear();
    window.sessionStorage.clear();
    jest.useRealTimers();
  });

  test.each([
    [META_AD, true],
    [OLD_META_AD, true],
    ["?utm_medium=PAID_SOCIAL", true],
    ["?utm_medium=social", false],
    ["?utm_medium=unpaid", false],
    ["?utm_medium=paidish", false],
    ["?from=start", false],
    ["", false],
  ])("%s is a paid ad link: %s", (search, expected) => {
    expect(isPaidAdLink(new URLSearchParams(search))).toBe(expected);
  });

  test.each([META_AD, OLD_META_AD])("%s opens on card 1, then says there is no betting on card 2", async (search) => {
    await open(`/guess${search}`);
    expect(find("prompt")?.textContent).toBe(PACK.cards[0].prompt);
    expect(find("guess-home-container")).toBeNull();
    expect(find("bet-check-gate")).toBeNull();

    await answerInOneTap();
    expect(find("reveal")).not.toBeNull();
    expect(find("bet-check-gate")).toBeNull();

    await click(find("next-button"));
    expect(find("bet-check-gate")).toBeNull();
    expect(find("prompt")?.textContent).toBe(PACK.cards[1].prompt);
    expect(find("no-betting-note")?.textContent).toBe(NO_BETTING_NOTE);
    expect(find("bet-check-reply")).toBeNull();
    expect(find("pure-luck-intro")).toBeNull();
    // Being told is not an answer, so nothing is saved or counted as one.
    expect(hasAnsweredBetCheck()).toBe(false);
    expect(countedSteps().filter((step) => step.startsWith("bet_check"))).toEqual([]);

    // Nothing is pinned over the answers the note pushed down.
    expect(find("lock-button-sticky")).toBeNull();
    jest.setSystemTime(Date.now() + 1000);
    await answerInOneTap();
    await nextCard();
    expect(find("prompt")?.textContent).toBe(PACK.cards[2].prompt);
    expect(find("no-betting-note")).toBeNull();
  });

  it("says how short the game is above an ad visitor's first card, and only there", async () => {
    await open(`/guess${META_AD}`);
    const identity = find("ad-visitor-identity");
    expect(comesBefore(identity, find("card"))).toBe(true);
    expect(identity?.querySelector('[data-testid="identity-row-not-gambling"] .sr-only')?.textContent).toBe("Not gambling");
    expect(identity?.querySelector('[data-testid="identity-row-not-market"] .sr-only')?.textContent).toBe(
      "Not a prediction market",
    );
    // One line through each crossed-out word, and none through what the game is.
    expect(identity?.querySelectorAll('[data-testid="identity-strike-line"]')).toHaveLength(4);
    const isGame = identity?.querySelector('[data-testid="identity-row-guessing-game"]');
    expect(isGame?.textContent).toBe("5 quick guesses, then your score");
    expect(isGame?.querySelector('[data-testid="identity-strike-line"]')).toBeNull();
    expect(find("ad-visitor-tagline")).toBeNull();
    // On a short phone the card's labels give way to the answers.
    expect(find("card-head-row")?.className).toContain("[@media(max-height:599px)]:hidden");

    await answerInOneTap();
    expect(find("ad-visitor-identity")).toBeNull();
    await click(find("next-button"));
    expect(find("ad-visitor-identity")).toBeNull();
    expect(find("card-head-row")?.className).not.toContain("hidden");
  });

  it("promises no early score where there is none after the first cards", async () => {
    // A slider among the first five: no score screen comes after them.
    const cards = [...PACK.cards];
    [cards[4], cards[14]] = [cards[14], cards[4]];
    const pack: GamePack = { ...PACK, cards };
    const served = globalThis.fetch;
    globalThis.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) =>
      String(input).includes("/api/guess/today")
        ? reply(200, { day: DAY, today_day: DAY, is_today: true, edition_code: PACK.code, pack })
        : served(input, init),
    ) as typeof fetch;

    await open(`/guess${META_AD}`);
    expect(find("identity-row-guessing-game")?.textContent).toBe("A free daily guessing game");
    expect(find("ad-visitor-tagline")?.textContent).toBe("Guess what the world thinks will happen.");
    expect(find("ad-visitor-tagline")?.className).toContain("[@media(max-height:599px)]:hidden");
  });

  it("shows the chance of coming back from card 2 on for an ad visitor, and on card 1 for everyone else", async () => {
    const otherReplies = globalThis.fetch;
    globalThis.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) =>
      String(input).includes("/api/guess/return-forecast")
        ? reply(200, { mode: "session", stage: "first_session", day: DAY, base_pct: 38, basis: "Made up.", rules: BACK_TOMORROW_RULES, yesterday: null })
        : otherReplies(input, init),
    ) as typeof fetch;

    await open(`/guess${META_AD}`);
    await settle(() => false);
    expect(find("return-forecast-card")).toBeNull();
    await answerInOneTap();
    await click(find("next-button"));
    expect(find("return-forecast-pct")?.textContent).toBe("38%");
    await close();
    window.localStorage.clear();

    await open("/guess?from=start");
    await settle(() => false);
    await click(find("bet-check-no"));
    expect(find("return-forecast-pct")?.textContent).toBe("38%");
  });

  test.each([
    ["The Mets are also in this market, which runs through November 1.", "The Mets are also in this group, which runs through November 1."],
    ["Both markets close on March 1.", "Both close on March 1."],
    ["This market closes on March 1.", "This card closes on March 1."],
    ["Each market needs an official result.", "Each one needs an official result."],
    ["The stock market has to close higher.", "The stock market has to close higher."],
    ["This market cap has to pass $5 trillion.", "This market cap has to pass $5 trillion."],
    ["", ""],
  ])("card 1 reads %s as %s", (written, shown) => {
    expect(withoutMarketWord(written)).toBe(shown);
  });

  test.each([
    [
      "The Wembanyama MVP and DPOY market closes June 20, 2027, and the Grammy Awards host market closes March 31, 2027.",
      "The Wembanyama MVP and DPOY guess closes June 20, 2027, and the Grammy Awards host guess closes March 31, 2027.",
    ],
    ["This market closes on March 1.", "This guess closes on March 1."],
    ["The stock market closes December 31, 2026.", "The stock market closes December 31, 2026."],
    ["The market closes higher on the day.", "The market closes higher on the day."],
    ["", ""],
  ])("a card reads %s as %s", (written, shown) => {
    expect(withoutClosingMarket(written)).toBe(shown);
  });

  it("says a guess closes, not a market, to an ad visitor and to everyone else, on any card", async () => {
    const written = "The host market closes March 31, 2027.";
    const pack: GamePack = {
      ...PACK,
      cards: PACK.cards.map((card, i) => (i < 2 ? { ...card, context: written } : card)),
    };
    const served = globalThis.fetch;
    globalThis.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) =>
      String(input).includes("/api/guess/today")
        ? reply(200, { day: DAY, today_day: DAY, is_today: true, edition_code: PACK.code, pack })
        : served(input, init),
    ) as typeof fetch;

    await open(`/guess${META_AD}`);
    expect(find("context")?.textContent).toBe("The host guess closes March 31, 2027.");
    await answerInOneTap();
    await nextCard();
    expect(find("context")?.textContent).toBe("The host guess closes March 31, 2027.");
    await close();
    window.localStorage.clear();

    await open("/guess?from=start");
    await settle(() => false);
    await click(find("bet-check-no"));
    expect(find("context")?.textContent).toBe("The host guess closes March 31, 2027.");
  });

  it("explains Pure Luck to an ad visitor under card 1 and beside its first score", async () => {
    await open(`/guess${META_AD}`);
    expect(find("pure-luck-intro")?.textContent).toBe(AD_PURE_LUCK_LINE);

    await answerInOneTap();
    expect(find("pure-luck-intro")?.textContent).toBe(AD_PURE_LUCK_LINE);
    expect(comesBefore(board(), find("pure-luck-intro"))).toBe(true);
    expect(comesBefore(find("pure-luck-intro"), find("reveal"))).toBe(true);
  });

  it("puts an ad visitor's answers first, and one tap is the answer", async () => {
    await open(`/guess${META_AD}`);
    const card = find("card");
    expect(comesBefore(card, board())).toBe(true);
    expect(comesBefore(card, find("pure-luck-intro"))).toBe(true);
    expect(find("one-tap-hint")?.textContent).toBe("Tap your answer");
    expect(find("lock-button")).toBeNull();

    await answerInOneTap();
    expect(find("reveal")).not.toBeNull();

    // Card 2 is laid out as it is for everyone.
    await nextCard();
    expect(comesBefore(board(), find("card"))).toBe(true);
  });

  it("takes one tap on every card with choices, and Lock in on a slider", async () => {
    await open(`/guess${META_AD}`);
    const slider = PACK.cards.findIndex((card) => !isTap(card));
    expect(slider).toBeGreaterThan(4);
    for (let i = 0; i < slider; i++) {
      expect(find("prompt")?.textContent).toBe(PACK.cards[i].prompt);
      expect(find("one-tap-hint")?.textContent).toBe("Tap your answer");
      expect(find("lock-button")).toBeNull();
      await answerInOneTap();
      expect(find("reveal")).not.toBeNull();
      await nextCard();
      if (find("round-button")) await click(find("round-button"));
      jest.setSystemTime(Date.now() + 1000);
    }
    expect(find("prompt")?.textContent).toBe(PACK.cards[slider].prompt);
    expect(find("one-tap-hint")).toBeNull();
    expect(find("lock-button")).not.toBeNull();
  });

  it("does not answer the next card when an ad visitor double taps Next card", async () => {
    await open(`/guess${META_AD}`);
    await answerInOneTap();
    await click(find("next-button"));
    await click(firstTap());
    expect(find("reveal")).toBeNull();
    expect(find("prompt")?.textContent).toBe(PACK.cards[1].prompt);

    jest.setSystemTime(Date.now() + 1000);
    await click(firstTap());
    expect(find("reveal")).not.toBeNull();
  });

  it("keeps the result up when an ad visitor double taps an answer", async () => {
    await open(`/guess${META_AD}`);
    await click(firstTap());
    await click(find("next-button"));
    expect(find("reveal")).not.toBeNull();

    jest.setSystemTime(Date.now() + 1000);
    await click(find("next-button"));
    expect(find("reveal")).toBeNull();
    expect(find("prompt")?.textContent).toBe(PACK.cards[1].prompt);
  });

  it("leaves card 1 as it was for everyone who presses Play", async () => {
    await open("/guess?from=start");
    await click(find("bet-check-no"));
    expect(comesBefore(board(), find("card"))).toBe(true);
    expect(comesBefore(find("pure-luck-intro"), find("card"))).toBe(true);
    expect(find("pure-luck-intro")?.textContent).toBe("You're up against Pure Luck, which picks at random. Beat it.");
    expect(find("ad-visitor-identity")).toBeNull();
    expect(find("card-head-row")?.className).not.toContain("hidden");
    expect(find("one-tap-hint")).toBeNull();
    expect(find("lock-button-sticky")?.className).toBe(GAME_STICKY_CTA_CLASS);
    await click(firstTap());
    expect(find("reveal")).toBeNull();
    await click(find("lock-button"));
    expect(find("reveal")).not.toBeNull();
    expect(find("pure-luck-intro")).toBeNull();
    await click(find("next-button"));
    expect(find("prompt")?.textContent).toBe(PACK.cards[1].prompt);
    expect(find("no-betting-note")).toBeNull();
    expect(find("lock-button-sticky")?.className).toBe(GAME_STICKY_CTA_CLASS);
  });

  it("counts the first tap on card 1 once, before the answer is locked in", async () => {
    await open("/guess?from=start");
    await click(find("bet-check-no"));
    expect(countedSteps()).toEqual(["landing"]);

    const taps = host.querySelectorAll<HTMLElement>('[data-testid="card"] [data-testid^="tap-"]');
    await click(taps[0]);
    await click(taps[1]);
    expect(countedSteps()).toEqual(["landing", "card_1_tap"]);

    await click(find("lock-button"));
    expect(countedSteps()).toEqual(["landing", "card_1_tap", "card_1"]);
  });

  it("counts an ad visitor's one tap as both steps on card 1, and as the answer on card 2", async () => {
    await open(`/guess${META_AD}`);
    expect(countedSteps()).toEqual(["landing"]);
    await answerInOneTap();
    expect(countedSteps()).toEqual(["landing", "card_1_tap", "card_1"]);

    await nextCard();
    await click(firstTap());
    expect(countedSteps()).toEqual(["landing", "card_1_tap", "card_1", "card_2"]);
  });

  it("counts each of the first five answers once", async () => {
    await open(`/guess${META_AD}`);
    for (let i = 0; i < 5; i++) {
      if (i > 0) await click(find("next-button"));
      jest.setSystemTime(Date.now() + 1000);
      await click(firstTap());
      if (find("lock-button")) await click(find("lock-button"));
      jest.setSystemTime(Date.now() + 1000);
    }
    expect(countedSteps()).toEqual(["landing", "card_1_tap", "card_1", "card_2", "card_3", "card_4", "card_5"]);
  });

  // Whether a game is an ad visitor's belongs to the game, not to the link it is reopened from.
  test.each([
    ["the first answer", "the ad", `/guess${META_AD}`],
    ["the first answer", "a plain link", "/guess"],
    ["card 2", "the ad", `/guess${META_AD}`],
    ["card 2", "a plain link", "/guess"],
  ])("still tells an ad visitor who left at %s and came back by %s", async (leftAt, _by, address) => {
    await open(`/guess${META_AD}`);
    await answerInOneTap();
    if (leftAt === "card 2") await click(find("next-button"));
    await close();

    await open(address);
    // The ad's own link goes straight back to the game; any other way back offers Carry on.
    if (address === "/guess") await click(find("carry-on"));
    else expect(find("carry-on")).toBeNull();
    if (leftAt === "the first answer") {
      expect(find("reveal")).not.toBeNull();
      await click(find("next-button"));
    }
    expect(find("bet-check-gate")).toBeNull();
    expect(find("prompt")?.textContent).toBe(PACK.cards[1].prompt);
    expect(find("no-betting-note")?.textContent).toBe(NO_BETTING_NOTE);
  });

  // Each saved game keeps its own start, so starting another day the plain way is still asked.
  test.each([`/guess${META_AD}`, "/guess"])(
    "asks on an earlier day started from Play, and still tells on the ad's game reopened by %s",
    async (address) => {
      await open(`/guess${META_AD}`);
      await answerInOneTap();
      await close();

      await open(`/guess?day=${EARLIER_DAY}`);
      await click(find("start-button"));
      expect(find("bet-check-gate")?.textContent).toContain("Quick one before you start");
      await close();

      await open(address);
      if (address === "/guess") await click(find("carry-on"));
      else expect(find("carry-on")).toBeNull();
      await click(find("next-button"));
      expect(find("bet-check-gate")).toBeNull();
      expect(find("no-betting-note")).not.toBeNull();
    },
  );

  it("still asks in a game that was started from Play and reopened by the ad", async () => {
    await open("/guess?from=start");
    await close();
    await open(`/guess${META_AD}`);
    await click(find("carry-on"));
    expect(find("card")).toBeNull();
    expect(find("bet-check-gate")?.textContent).toContain("Quick one before you start");
  });

  it("keeps the bet check before card 1 for everyone who presses Play", async () => {
    await open("/guess?from=start");
    expect(find("card")).toBeNull();
    expect(find("bet-check-gate")?.textContent).toContain(
      "Quick one before you start: can you bet on anything here?",
    );
  });

  test.each(["/guess?utm_source=friend&utm_medium=social", `/guess${META_AD}&group=grpmadeup1`])(
    "keeps the first screen for %s",
    async (address) => {
      await open(address);
      expect(find("guess-home-container")).not.toBeNull();
      expect(find("card")).toBeNull();
    },
  );

  it("keeps a started game: an ad link offers to carry on", async () => {
    const you = emptyEntry(PACK, "You", "here");
    you.guesses[0] = 50;
    saveGame({ packId: DAY, phase: "play", index: 3, turn: 0, here: [you], link: [] });
    await open(`/guess${META_AD}`);
    expect(find("carry-on")).not.toBeNull();
    expect(find("card")).toBeNull();
  });
});
