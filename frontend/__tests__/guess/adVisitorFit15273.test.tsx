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

/** Each time the first screen is drawn while a saved game is waiting. */
const mockHomeDrawnWithSavedGame: string[] = [];
jest.mock("@/app/guess/DailyHome", () => {
  const actual = jest.requireActual("@/app/guess/DailyHome");
  return {
    ...actual,
    dailyHome: (daily: { saved: { phase: string } | null }) => {
      if (daily.saved) mockHomeDrawnWithSavedGame.push(daily.saved.phase);
      return actual.dailyHome(daily);
    },
  };
});

import GuessPageClient from "@/app/guess/GuessPageClient";
import { adGameToCarryOn, adScreenToFit } from "@/app/guess/useAdVisitorFit";
import { resetDailyFunnelAttributionForTests } from "@/lib/guess/dailyFunnelAttribution";
import { emptyEntry } from "@/lib/guess/engine";
import { VIEW_MARGIN_PX } from "@/lib/guess/keepInView";
import { INVITE_TEST } from "@/lib/guess/fiveCardInvite";
import { GUESS_PACK } from "@/lib/guess/pack";
import { saveBetCheckAnswer, saveGame } from "@/lib/guess/storage";
import type { GamePack } from "@/lib/guess/types";
import { resetVersionsForTests, VERSIONS_STORE } from "@/lib/guess/versions";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const DAY = "2025-11-18";
const PACK: GamePack = { ...GUESS_PACK, id: DAY, code: "p15273fit" };
const AD = "/guess?utm_source=meta&utm_medium=paid&utm_campaign=made_up&utm_content=ad1";

function reply(status: number, body: unknown): Response {
  return { ok: status >= 200 && status < 300, status, json: async () => body } as unknown as Response;
}

describe("#15273: what only a visitor from a paid ad gets on a short phone, and after a reload", () => {
  const realFetch = globalThis.fetch;
  const realScrollTo = window.scrollTo;
  const realScrollBy = window.scrollBy;
  const realRect = Element.prototype.getBoundingClientRect;
  const realHeight = window.innerHeight;
  let host: HTMLDivElement;
  let root: ReturnType<typeof createRoot> | null = null;
  let scrollBy: jest.Mock;
  /** Where things are on the screen, by test id or tag. Anything not listed has no size. */
  let layout: Record<string, [number, number]>;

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
    await settle(() => ["card", "guess-home-container", "reveal", "five-card-result", "results"].some((id) => find(id) !== null));
  }
  async function close(): Promise<void> {
    await act(async () => root?.unmount());
    root = null;
  }
  async function answer(): Promise<void> {
    jest.setSystemTime(Date.now() + 1000);
    await click(find("tap-0"));
    if (find("lock-button")) await click(find("lock-button"));
    jest.setSystemTime(Date.now() + 1000);
  }
  /** Answer `cards` cards and leave the last one's result up. */
  async function play(cards: number): Promise<void> {
    for (let i = 0; i < cards; i++) {
      if (i > 0) await click(find("next-button"));
      await answer();
    }
  }
  const steps = (): string[] =>
    jest
      .mocked(globalThis.fetch)
      .mock.calls.filter(([input]) => String(input).includes("/api/guess/funnel/event"))
      .map(([, init]) => JSON.parse(String(init?.body)).step);
  const moved = (): number[] => scrollBy.mock.calls.map(([options]) => (options as ScrollToOptions).top ?? 0);

  /** A 375 by 553 phone: header to 57, privacy banner from 446, tab bar from 496. */
  function shortPhone(): void {
    Object.defineProperty(window, "innerHeight", { configurable: true, value: 553 });
    for (const html of [
      '<header data-fit="header" style="position: sticky"></header>',
      '<nav aria-label="Mobile navigation" data-fit="tabs" style="position: fixed"></nav>',
      '<div data-testid="consent-banner" data-fit="banner" style="position: fixed"></div>',
    ]) {
      const holder = document.createElement("div");
      holder.innerHTML = html;
      document.body.appendChild(holder.firstElementChild as HTMLElement);
    }
    layout = { ...layout, header: [0, 57], tabs: [496, 553], banner: [446, 496] };
  }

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
    saveBetCheckAnswer("no");
    window.scrollTo = jest.fn();
    scrollBy = jest.fn();
    window.scrollBy = scrollBy as unknown as typeof window.scrollBy;
    layout = {};
    Element.prototype.getBoundingClientRect = function (this: Element) {
      const name = this.getAttribute("data-fit") ?? this.getAttribute("data-testid") ?? "";
      const [top, bottom] = layout[name] ?? [0, 0];
      const width = bottom > top ? 300 : 0;
      return { top, bottom, left: 0, right: width, width, height: bottom - top, x: 0, y: top, toJSON: () => ({}) } as DOMRect;
    };
    globalThis.fetch = jest.fn(async (input: RequestInfo | URL) => {
      if (String(input).includes("/api/guess/today")) {
        return reply(200, { day: DAY, today_day: DAY, is_today: true, edition_code: PACK.code, pack: PACK });
      }
      return reply(200, { entries: [] });
    }) as typeof fetch;
    host = document.body.appendChild(document.createElement("div"));
  });

  afterEach(async () => {
    if (root) await close();
    document.body.innerHTML = "";
    globalThis.fetch = realFetch;
    window.scrollTo = realScrollTo;
    window.scrollBy = realScrollBy;
    Element.prototype.getBoundingClientRect = realRect;
    Object.defineProperty(window, "innerHeight", { configurable: true, value: realHeight });
    window.localStorage.clear();
    window.sessionStorage.clear();
    window.history.replaceState(null, "", "/");
    jest.useRealTimers();
  });

  // --- a reload goes back to the card ---------------------------------------------------------

  it("a reload of the ad's link in the middle of a card goes back to that card, not to Carry on", async () => {
    await open(AD);
    await play(2);
    await click(find("next-button"));
    expect(find("prompt")?.textContent).toBe(PACK.cards[2].prompt);
    await close();

    // The screen with the Carry on button is never drawn on the way, not even for one frame.
    mockHomeDrawnWithSavedGame.length = 0;
    await open(AD);
    expect(mockHomeDrawnWithSavedGame).toEqual([]);
    expect(find("guess-home-container")).toBeNull();
    expect(find("carry-on")).toBeNull();
    expect(find("prompt")?.textContent).toBe(PACK.cards[2].prompt);
    // Still an ad visitor's game: a tap is the answer.
    expect(find("one-tap-hint")).not.toBeNull();
    await answer();
    expect(find("reveal")).not.toBeNull();
    expect(steps()).toEqual(["landing", "card_1_tap", "card_1", "card_2", "card_3"]);
  });

  it("a reload before the first tap is card 1 again", async () => {
    await open(AD);
    expect(find("prompt")?.textContent).toBe(PACK.cards[0].prompt);
    await close();
    await open(AD);
    expect(find("carry-on")).toBeNull();
    expect(find("prompt")?.textContent).toBe(PACK.cards[0].prompt);
    expect(find("ad-visitor-identity")).not.toBeNull();
    expect(find("bet-check-gate")).toBeNull();
  });

  it("a reload on an answer goes back to that answer", async () => {
    await open(AD);
    await play(1);
    await close();
    await open(AD);
    expect(find("carry-on")).toBeNull();
    expect(find("reveal")).not.toBeNull();
    await click(find("next-button"));
    expect(find("prompt")?.textContent).toBe(PACK.cards[1].prompt);
    expect(find("no-betting-note")).not.toBeNull();
  });

  it("a reload on the five-card score goes back to the score, counted once", async () => {
    await open(AD);
    await play(5);
    await click(find("next-button"));
    expect(find("five-card-score")).not.toBeNull();
    await close();
    await open(AD);
    expect(find("carry-on")).toBeNull();
    expect(find("five-card-score")).not.toBeNull();
    expect(steps().filter((step) => step === "five_card_result")).toHaveLength(1);
  });

  it("any other way back still offers Carry on", async () => {
    await open(AD);
    await play(2);
    await click(find("next-button"));
    await close();
    for (const address of ["/guess", "/guess?from=start", "/guess?utm_source=friend&utm_medium=social"]) {
      mockHomeDrawnWithSavedGame.length = 0;
      await open(address);
      expect(mockHomeDrawnWithSavedGame.length).toBeGreaterThan(0);
      expect(find("carry-on")).not.toBeNull();
      expect(find("card")).toBeNull();
      await close();
    }
  });

  it("a game that was not started from an ad still offers Carry on when an ad's link opens it", async () => {
    const you = emptyEntry(PACK, "You", "here");
    you.guesses[0] = 1;
    saveGame({ packId: DAY, phase: "play", index: 1, turn: 0, here: [you], link: [] });
    await open(AD);
    expect(find("carry-on")).not.toBeNull();
    expect(find("card")).toBeNull();
  });

  it("says when a reloaded ad link carries on, and when it does not", () => {
    const you = emptyEntry(PACK, "You", "here");
    const saved = { packId: DAY, phase: "play" as const, index: 2, turn: 0, here: [you], link: [], betCheckBeforeCardTwo: true };
    const home = { phase: "home" as const, index: 0, turn: 0, here: [], link: [] };
    const base = { hydrated: true, game: home, saved, packChanged: false };
    expect(adGameToCarryOn(base, true)).toBe(true);
    expect(adGameToCarryOn({ ...base, saved: { ...saved, phase: "reveal" } }, true)).toBe(true);
    expect(adGameToCarryOn({ ...base, saved: { ...saved, phase: "round" } }, true)).toBe(true);
    // Not this visit's link, not yet read from the phone, or already on a card.
    expect(adGameToCarryOn(base, false)).toBe(false);
    expect(adGameToCarryOn({ ...base, hydrated: false }, true)).toBe(false);
    expect(adGameToCarryOn({ ...base, game: { ...home, phase: "play" } }, true)).toBe(false);
    // Nothing saved, a game from Play, a finished game, a changed set, a phone being passed round.
    expect(adGameToCarryOn({ ...base, saved: null }, true)).toBe(false);
    expect(adGameToCarryOn({ ...base, saved: { ...saved, betCheckBeforeCardTwo: undefined } }, true)).toBe(false);
    expect(adGameToCarryOn({ ...base, saved: { ...saved, phase: "results" } }, true)).toBe(false);
    expect(adGameToCarryOn({ ...base, saved: { ...saved, phase: "home" } }, true)).toBe(false);
    expect(adGameToCarryOn({ ...base, packChanged: true }, true)).toBe(false);
    expect(adGameToCarryOn({ ...base, saved: { ...saved, packChanged: true } }, true)).toBe(false);
    expect(adGameToCarryOn({ ...base, saved: { ...saved, here: [you, emptyEntry(PACK, "Sam", "here")] } }, true)).toBe(false);
  });

  // --- the answers are on screen when a card comes up -------------------------------------------

  it("moves the page so both answers of an ad visitor's card can be tapped on a short phone", async () => {
    shortPhone();
    // Card 1 is left as it arrives, even with its answers below the fold.
    layout = { ...layout, card: [136, 900], prompt: [300, 390], "tap-0": [601, 785], "tap-1": [601, 785], banner: [0, 0] };
    await open(AD);
    expect(find("prompt")?.textContent).toBe(PACK.cards[0].prompt);
    expect(moved()).toEqual([]);

    // Card 2 comes up with one answer half under the banner and one below the fold.
    layout = { ...layout, banner: [446, 496], card: [285, 620], prompt: [330, 370], "tap-0": [441, 505], "tap-1": [535, 599] };
    await answer();
    expect(moved()).toEqual([]);
    await click(find("next-button"));
    expect(find("prompt")?.textContent).toBe(PACK.cards[1].prompt);
    expect(moved()).toEqual([599 + VIEW_MARGIN_PX - 446]);
    expect(scrollBy).toHaveBeenLastCalledWith({ top: 161, left: 0, behavior: "instant" });

    // Once for the card: drawing it again moves nothing, though the answers still measure as hidden.
    await click(find("board-chip-toggle"));
    await click(find("board-chip-toggle"));
    expect(find("prompt")?.textContent).toBe(PACK.cards[1].prompt);
    expect(moved()).toHaveLength(1);
    // Nor does tapping its answer, or the answer screen.
    await answer();
    expect(find("reveal")).not.toBeNull();
    expect(moved()).toHaveLength(1);

    // Card 3 is taller than the clear area: its own words stay on screen.
    layout = { ...layout, card: [200, 900], prompt: [240, 420], "tap-0": [700, 764], "tap-1": [790, 854] };
    await click(find("next-button"));
    expect(moved()).toEqual([161, 240 - VIEW_MARGIN_PX - 57]);
  });

  it("never moves the no-betting box of card 2 off the screen (ruling 912)", async () => {
    shortPhone();
    await open(AD);
    // Card 2 with its no-betting box drawn above the card: the box and both answers do not fit.
    layout = {
      ...layout,
      "card1-intro-box": [200, 248],
      card: [285, 620],
      prompt: [330, 370],
      "tap-0": [441, 505],
      "tap-1": [535, 599],
    };
    await answer();
    await click(find("next-button"));
    expect(find("no-betting-note")).not.toBeNull();
    // Both answers want 161; the box allows 200 - 8 - 57, and the box wins.
    expect(moved()).toEqual([200 - VIEW_MARGIN_PX - 57]);

    // Card 3 has no such box: its own words decide again.
    layout = { ...layout, "card1-intro-box": [0, 0], card: [200, 900], prompt: [240, 420], "tap-0": [700, 764], "tap-1": [790, 854] };
    await answer();
    await click(find("next-button"));
    expect(find("no-betting-note")).toBeNull();
    expect(moved()).toEqual([135, 240 - VIEW_MARGIN_PX - 57]);
  });

  it("moves nothing on a phone where the answers already show", async () => {
    Object.defineProperty(window, "innerHeight", { configurable: true, value: 844 });
    layout = { card: [285, 620], prompt: [330, 370], "tap-0": [441, 505], "tap-1": [535, 599] };
    await open(AD);
    await play(1);
    await click(find("next-button"));
    expect(moved()).toEqual([]);
  });

  it("moves nothing for a player who did not come from an ad", async () => {
    shortPhone();
    layout = { ...layout, card: [285, 620], prompt: [330, 370], "tap-0": [441, 505], "tap-1": [535, 599] };
    await open("/guess?from=start");
    await play(1);
    await click(find("next-button"));
    expect(find("prompt")?.textContent).toBe(PACK.cards[1].prompt);
    expect(moved()).toEqual([]);
  });

  it("shows both buttons under the five-card score", async () => {
    shortPhone();
    layout = { ...layout, card: [136, 400], prompt: [150, 190], "tap-0": [200, 264], "tap-1": [280, 344] };
    await open(AD);
    await play(5);
    expect(moved()).toEqual([]);
    // The privacy banner is up and the line over the second button wraps: the tallest this screen gets.
    layout = { ...layout, "five-card-score": [141, 186], "round-button": [334, 386], "ask-a-friend-send": [460, 504] };
    await click(find("next-button"));
    expect(find("five-card-score")).not.toBeNull();
    expect(moved()).toEqual([504 + VIEW_MARGIN_PX - 446]);
    // All of the second button clears the banner, and the score stays under the header.
    expect(504 - moved()[0]).toBeLessThanOrEqual(446 - VIEW_MARGIN_PX);
    expect(141 - moved()[0]).toBeGreaterThanOrEqual(57 + VIEW_MARGIN_PX);
    // What keeps it that short: one line where there were two, and closer rows on a short phone.
    expect(find("five-card-stop-note")?.parentElement).toBe(find("five-card-played")?.parentElement);
    expect(find("five-card-result")?.className).toContain("[@media(max-height:599px)]:space-y-2");
  });

  it("counts the app line as seen when it clears the bars, not when the page has moved for the buttons", async () => {
    const agent = jest
      .spyOn(window.navigator, "userAgent", "get")
      .mockReturnValue("Mozilla/5.0 (iPhone; CPU iPhone OS 18_5 like Mac OS X) AppleWebKit/605.1.15 Mobile/15E148 [FBAN/FBIOS]");
    const seen = () => steps().filter((step) => step === "five_card_app_seen").length;
    // Everything on the score screen, from the top of the page; the bars stay where they are.
    const at = (y: number): Record<string, [number, number]> => ({
      "five-card-score": [141 - y, 186 - y],
      "round-button": [334 - y, 386 - y],
      "ask-a-friend-send": [460 - y, 504 - y],
      "five-card-app-link": [512 - y, 556 - y],
    });
    const scrollTo = async (y: number) => {
      layout = { ...layout, ...at(y) };
      await act(async () => void window.dispatchEvent(new Event("scroll")));
    };
    try {
      shortPhone();
      await open(AD);
      await play(5);
      layout = { ...layout, ...at(0) };
      scrollBy.mockImplementation((options: ScrollToOptions) => {
        layout = { ...layout, ...at(options.top ?? 0) };
      });
      await click(find("next-button"));
      // Moved for the two buttons, exactly as without this line. It sits at 446 to 490, behind the banner.
      expect(moved()).toEqual([66]);
      expect(layout["five-card-app-link"]).toEqual([446, 490]);
      expect(seen()).toBe(0);
      await scrollTo(100);
      expect(seen()).toBe(0);
      await scrollTo(146);
      expect(seen()).toBe(1);
      await scrollTo(66);
      await scrollTo(146);
      expect(seen()).toBe(1);
      expect(moved()).toEqual([66]);
      await close();

      // Another visit: tapped at 100, with 34 of its 44 pixels showing, and gone to the App Store from there.
      resetDailyFunnelAttributionForTests();
      window.localStorage.clear();
      window.sessionStorage.clear();
      saveBetCheckAnswer("no");
      jest.mocked(globalThis.fetch).mockClear();
      await open(AD);
      await play(5);
      layout = { ...layout, ...at(0) };
      await click(find("next-button"));
      await scrollTo(100);
      expect(seen()).toBe(0);
      jest.setSystemTime(Date.now() + 1000);
      find("five-card-app-link")!.addEventListener("click", (event) => event.preventDefault());
      await click(find("five-card-app-link"));
      expect(steps().slice(-2)).toEqual(["five_card_app_seen", "five_card_app_tap"]);
    } finally {
      agent.mockRestore();
    }
  });

  it("a double tap on See your score presses nothing on the score screen", async () => {
    const share = jest.fn(async () => undefined);
    Object.defineProperty(navigator, "share", { configurable: true, value: share });
    Object.defineProperty(navigator, "clipboard", { configurable: true, value: { writeText: jest.fn(async () => undefined) } });
    await open(AD);
    await play(5);
    await click(find("next-button"));
    expect(find("five-card-score")).not.toBeNull();

    // The same instant, then 200 ms and 499 ms after: the second half of the double tap.
    for (const wait of [0, 200, 299]) {
      jest.setSystemTime(Date.now() + wait);
      await click(find("round-button"));
      await click(find("ask-a-friend-send"));
      await settle(() => false);
      expect(find("five-card-score")).not.toBeNull();
      expect(find("card")).toBeNull();
      expect(share).not.toHaveBeenCalled();
      expect(steps()).not.toContain("five_card_share");
    }

    // Half a second on, the screen's own buttons work, and drawing the screen again does not start the wait over.
    jest.setSystemTime(Date.now() + 1);
    await act(async () => root?.render(<GuessPageClient />));
    expect(find("five-card-score")).not.toBeNull();
    await click(find("ask-a-friend-send"));
    await settle(() => steps().includes("five_card_share"));
    expect(steps().filter((step) => step === "five_card_share")).toHaveLength(1);
    await click(find("round-button"));
    expect(find("prompt")?.textContent).toBe(PACK.cards[5].prompt);
    Reflect.deleteProperty(navigator, "share");
    Reflect.deleteProperty(navigator, "clipboard");
  });

  it("names what must be reachable on each of an ad visitor's screens", () => {
    const you = emptyEntry(PACK, "You", "here");
    const tapCard = PACK.cards[0];
    const sliderCard = PACK.cards[10];
    const game = { phase: "play" as const, index: 0, turn: 0, here: [you], link: [] };
    const ad = { adGame: true, adFiveCards: false, game, card: tapCard };
    const words = '[data-testid="card1-intro-box"], [data-testid="five-card-bar"], [data-testid="card"] [data-testid="prompt"]';
    // The first card is the screen the ad opens on: it is never moved.
    expect(adScreenToFit(ad)).toBeNull();
    expect(adScreenToFit({ ...ad, game: { ...game, index: 1 } })).toEqual({
      key: "play:1:0",
      targets: '[data-testid="card"] [data-testid^="tap-"]',
      anchor: words,
    });
    expect(adScreenToFit({ ...ad, game: { ...game, index: 10 }, card: sliderCard })).toEqual({
      key: "play:10:0",
      targets: '[data-testid="card"] [data-testid="guess-number-slider"]',
      anchor: words,
    });
    expect(adScreenToFit({ ...ad, adFiveCards: true, game: { ...game, index: 4, phase: "round" } })?.key).toBe("five");
    // Not an ad visitor's game, a phone being passed round, an answer, a step's end that is not the five-card score.
    const second = { ...ad, game: { ...game, index: 1 } };
    expect(adScreenToFit(second)).not.toBeNull();
    expect(adScreenToFit({ ...second, adGame: false })).toBeNull();
    expect(adScreenToFit({ ...second, game: { ...second.game, here: [you, emptyEntry(PACK, "Sam", "here")] } })).toBeNull();
    expect(adScreenToFit({ ...second, game: { ...second.game, phase: "reveal" } })).toBeNull();
    expect(adScreenToFit({ ...ad, game: { ...game, index: 9, phase: "round" } })).toBeNull();
    expect(adScreenToFit({ ...ad, game: { ...game, phase: "results" } })).toBeNull();
    expect(adScreenToFit({ ...ad, game: { ...game, phase: "home" } })).toBeNull();
  });
});
