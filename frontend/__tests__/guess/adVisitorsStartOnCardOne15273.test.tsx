/** @jest-environment jsdom */
import React, { act } from "react";
import { createRoot } from "react-dom/client";

jest.mock("@/hooks", () => ({
  usePageTracking: jest.fn(),
  useScrollDepth: jest.fn(),
  useEngagementTime: jest.fn(),
}));

import GuessPageClient from "@/app/guess/GuessPageClient";
import { GAME_STICKY_CTA_CLASS } from "@/app/guess/playStyles";
import { isPaidAdLink } from "@/lib/guess/adLink";
import { resetDailyFunnelAttributionForTests } from "@/lib/guess/dailyFunnelAttribution";
import { emptyEntry } from "@/lib/guess/engine";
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

const FREE_GAME_LINE = "Free guessing game, nothing to bet";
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
    await settle(() => ["card", "bet-check-gate", "guess-home-container"].some((id) => find(id) !== null));
  }

  /** True when the first part comes before the second on the page. */
  const comesBefore = (first: Element | null, second: Element | null) =>
    Boolean(first && second && first.compareDocumentPosition(second) & Node.DOCUMENT_POSITION_FOLLOWING);

  const board = () => host.querySelector('[aria-label="The board"]');

  const firstTap = () => host.querySelector<HTMLElement>('[data-testid="card"] [data-testid^="tap-"]');

  /** An ad visitor's one tap, and the moment it takes to read the result. */
  async function answerCardOne(): Promise<void> {
    await click(firstTap());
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

    await answerCardOne();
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

    // The button must not sit on the answers the note pushed down, until there is one to lock in.
    expect(find("lock-button-sticky")?.className).toBe("mt-3");
    await click(firstTap());
    expect(find("lock-button-sticky")?.className).toBe(GAME_STICKY_CTA_CLASS);
    await click(find("lock-button"));
    await click(find("next-button"));
    expect(find("prompt")?.textContent).toBe(PACK.cards[2].prompt);
    expect(find("no-betting-note")).toBeNull();
    expect(find("lock-button-sticky")?.className).toBe(GAME_STICKY_CTA_CLASS);
  });

  it("says what the game is above an ad visitor's first card, and only there", async () => {
    await open(`/guess${META_AD}`);
    expect(find("free-game-line")?.textContent).toBe(FREE_GAME_LINE);
    expect(comesBefore(find("free-game-line"), find("card"))).toBe(true);

    await answerCardOne();
    expect(find("free-game-line")).toBeNull();
    await click(find("next-button"));
    expect(find("free-game-line")).toBeNull();
  });

  it("explains Pure Luck to an ad visitor under card 1 and beside its first score", async () => {
    await open(`/guess${META_AD}`);
    expect(find("pure-luck-intro")?.textContent).toBe(AD_PURE_LUCK_LINE);

    await answerCardOne();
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

    await answerCardOne();
    expect(find("reveal")).not.toBeNull();

    // Card 2 is laid out as it is for everyone, and waits for Lock in.
    await click(find("next-button"));
    expect(comesBefore(board(), find("card"))).toBe(true);
    expect(find("one-tap-hint")).toBeNull();
    await click(firstTap());
    expect(find("reveal")).toBeNull();
    expect(find("lock-button-sticky")?.className).toBe(GAME_STICKY_CTA_CLASS);
    await click(find("lock-button"));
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
    expect(find("free-game-line")).toBeNull();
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

  it("counts an ad visitor's one tap as both steps, and nothing on card 2", async () => {
    await open(`/guess${META_AD}`);
    expect(countedSteps()).toEqual(["landing"]);
    await answerCardOne();
    expect(countedSteps()).toEqual(["landing", "card_1_tap", "card_1"]);

    await click(find("next-button"));
    await click(firstTap());
    expect(countedSteps()).toEqual(["landing", "card_1_tap", "card_1"]);
  });

  // Whether a game is an ad visitor's belongs to the game, not to the link it is reopened from.
  test.each([
    ["the first answer", "the ad", `/guess${META_AD}`],
    ["the first answer", "a plain link", "/guess"],
    ["card 2", "the ad", `/guess${META_AD}`],
    ["card 2", "a plain link", "/guess"],
  ])("still tells an ad visitor who left at %s and came back by %s", async (leftAt, _by, address) => {
    await open(`/guess${META_AD}`);
    await answerCardOne();
    if (leftAt === "card 2") await click(find("next-button"));
    await close();

    await open(address);
    await click(find("carry-on"));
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
      await answerCardOne();
      await close();

      await open(`/guess?day=${EARLIER_DAY}`);
      await click(find("start-button"));
      expect(find("bet-check-gate")?.textContent).toContain("Quick one before you start");
      await close();

      await open(address);
      await click(find("carry-on"));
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
