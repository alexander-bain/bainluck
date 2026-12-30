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
import { GUESS_PACK } from "@/lib/guess/pack";
import { hasShortQuestion } from "@/lib/guess/shortQuestion";
import { loadGame } from "@/lib/guess/storage";
import type { GamePack, SideCard, VersusCard } from "@/lib/guess/types";
import {
  CARD_ONE_TEST,
  CARD_ONE_VERSIONS,
  CARD_ONE_WORDS_TEST,
  CARD_ONE_WORDS_VERSIONS,
  cardOneVersion,
  cardOneWords,
  countVersionStep,
  drawVersion,
  resumeVersions,
  resetVersionsForTests,
  VERSIONS_STORE,
} from "@/lib/guess/versions";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const DAY = "2025-11-18";
const AD = "?utm_source=meta&utm_medium=paid_social&utm_campaign=made_up&utm_content=ad_a";
const TAGS = { utm_source: "meta", utm_content: "ad_a" };
const realFetch = globalThis.fetch;

const answer = (status: number) => ({ ok: status < 300, status, json: async () => ({}) }) as unknown as Response;
const settle = async () => {
  for (let i = 0; i < 6; i++) await Promise.resolve();
};
function sentByAll(): { test: string; version: string; steps: string[]; [key: string]: unknown }[] {
  return jest
    .mocked(globalThis.fetch)
    .mock.calls.filter(([input]) => String(input).includes("/api/guess/versions/step"))
    .map(([, init]) => JSON.parse(String(init?.body)));
}
/** What one test counted. A visit is in both of card 1's tests. */
const sent = (test: string = CARD_ONE_TEST) => sentByAll().filter((message) => message.test === test);
/** 0 draws a, 0.4 draws b, 0.6 draws c, 0.9 draws d. */
const draw = (roll: number) => jest.spyOn(Math, "random").mockReturnValue(roll);

beforeEach(() => {
  window.localStorage.clear();
  window.sessionStorage.clear();
  window.history.replaceState(null, "", "/guess");
  resetVersionsForTests();
  resetDailyFunnelAttributionForTests();
  globalThis.fetch = jest.fn(async () => answer(202)) as unknown as typeof fetch;
});

afterEach(() => {
  globalThis.fetch = realFetch;
  window.localStorage.clear();
  window.sessionStorage.clear();
  window.history.replaceState(null, "", "/");
  jest.restoreAllMocks();
});

describe("#15273: versions of a screen", () => {
  it("draws every version, keeps one through a reload and counts each step once", async () => {
    for (const [roll, version] of [[0, "a"], [0.4, "b"], [0.9, "d"], [0.6, "c"]] as const) {
      window.sessionStorage.clear();
      resetVersionsForTests();
      draw(roll);
      drawVersion(CARD_ONE_TEST, CARD_ONE_VERSIONS, DAY);
      expect(cardOneVersion(DAY)).toBe(version);
    }
    countVersionStep("landing", DAY, TAGS);
    await settle();
    countVersionStep("card_1", DAY, TAGS);
    await settle();

    // A reload: the page forgets, the tab does not, and a new roll changes nothing.
    resetVersionsForTests();
    draw(0);
    drawVersion(CARD_ONE_TEST, CARD_ONE_VERSIONS, DAY);
    expect(cardOneVersion(DAY)).toBe("c");
    for (const step of ["landing", "card_1", "card_1_tap", "card_2"]) countVersionStep(step, DAY, TAGS);
    await settle();
    expect(sent()).toEqual(
      ["landing", "card_1", "card_2"].map((step) => ({ test: CARD_ONE_TEST, version: "c", steps: [step], ...TAGS })),
    );
  });

  it("sends a refused step again with the next one, and an unanswered one only once", async () => {
    draw(0.4);
    drawVersion(CARD_ONE_TEST, CARD_ONE_VERSIONS, DAY);
    jest.mocked(globalThis.fetch).mockResolvedValueOnce(answer(404));
    countVersionStep("landing", DAY, TAGS);
    await settle();
    jest.mocked(globalThis.fetch).mockResolvedValueOnce(answer(503));
    countVersionStep("card_1", DAY, TAGS);
    await settle();
    countVersionStep("card_2", DAY, TAGS);
    await settle();
    expect(sent().map((message) => message.steps)).toEqual([["landing"], ["landing", "card_1"], ["card_2"]]);
  });

  it("counts nobody who drew nothing, and nothing from another day's round", async () => {
    countVersionStep("landing", DAY, TAGS);
    drawVersion(CARD_ONE_TEST, CARD_ONE_VERSIONS, DAY);
    countVersionStep("card_1", "2025-11-19", TAGS);
    await settle();
    expect(sent()).toEqual([]);
    expect(cardOneVersion("2025-11-19")).toBe("a");
  });

  it("holds the version for the page when the browser keeps nothing", async () => {
    draw(0.6);
    jest.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new Error("blocked");
    });
    drawVersion(CARD_ONE_TEST, CARD_ONE_VERSIONS, DAY);
    countVersionStep("landing", DAY, TAGS);
    await settle();
    expect(cardOneVersion(DAY)).toBe("c");
    expect(sent()).toHaveLength(1);
  });

  it("doesn't send a step again when the page is reloaded before its answer comes", async () => {
    draw(0.4);
    drawVersion(CARD_ONE_TEST, CARD_ONE_VERSIONS, DAY);
    jest.mocked(globalThis.fetch).mockImplementation(() => new Promise<Response>(() => {}));
    countVersionStep("landing", DAY, TAGS);
    await settle();
    resetVersionsForTests();
    resumeVersions();
    countVersionStep("landing", DAY, TAGS);
    countVersionStep("card_1", DAY, TAGS);
    await settle();
    expect(sent().map((message) => message.steps)).toEqual([["landing"], ["card_1"]]);
  });

  it("keeps the answer with the ad the landing came from, whatever link the tab opens next", async () => {
    draw(0.4);
    drawVersion(CARD_ONE_TEST, CARD_ONE_VERSIONS, DAY);
    countVersionStep("landing", DAY, TAGS);
    await settle();
    resetVersionsForTests();
    const other = { utm_source: "meta", utm_content: "ad_b" };
    drawVersion(CARD_ONE_TEST, CARD_ONE_VERSIONS, DAY);
    countVersionStep("landing", DAY, other);
    countVersionStep("card_1", DAY, other);
    await settle();
    expect(sent().map((message) => [message.utm_content, message.version, message.steps])).toEqual([
      ["ad_a", "b", ["landing"]],
      ["ad_a", "b", ["card_1"]],
    ]);
  });

  it("shows the version an ad's link asks for, and counts nothing in that tab from then on", async () => {
    draw(0.9);
    drawVersion(CARD_ONE_TEST, CARD_ONE_VERSIONS, DAY);
    countVersionStep("landing", DAY, TAGS);
    await settle();
    expect(sent()).toHaveLength(1);

    resetVersionsForTests();
    window.history.replaceState(null, "", `/guess${AD}&look=b`);
    expect(cardOneVersion(DAY)).toBe("b");
    countVersionStep("card_1", DAY, TAGS);
    // The same tab goes back to the plain link, and to another day.
    window.history.replaceState(null, "", `/guess${AD}`);
    countVersionStep("card_1", DAY, TAGS);
    drawVersion(CARD_ONE_TEST, CARD_ONE_VERSIONS, "2025-11-19");
    countVersionStep("landing", "2025-11-19", TAGS);
    await settle();
    expect(sent()).toHaveLength(1);

    // On a link that isn't an ad's, `look` means nothing.
    window.sessionStorage.clear();
    resetVersionsForTests();
    window.history.replaceState(null, "", "/guess?look=b");
    expect(cardOneVersion(DAY)).toBe("a");
  });

  it("counts nothing on a fresh tab that opens with a version asked for", async () => {
    window.history.replaceState(null, "", `/guess${AD}&look=b`);
    drawVersion(CARD_ONE_TEST, CARD_ONE_VERSIONS, DAY);
    countVersionStep("landing", DAY, TAGS);
    window.history.replaceState(null, "", "/guess");
    countVersionStep("card_1", DAY, TAGS);
    await settle();
    expect(sent()).toEqual([]);
  });
});

describe("#15273: four versions of an ad visitor's card 1", () => {
  const versus = GUESS_PACK.cards.find((card) => card.kind === "versus");
  if (!versus || versus.kind !== "versus") throw new Error("The set has no card of two");
  const others = GUESS_PACK.cards.filter((card) => card !== versus);
  const MATCHUP: GamePack = { ...GUESS_PACK, id: DAY, code: "versions", cards: [versus, ...others] };
  // The other kind a day can open on: one question, above or below 50%.
  const side = GUESS_PACK.cards.find((card) => card.kind === "side");
  if (!side || side.kind !== "side") throw new Error("The set has no question to put above or below 50%");
  const QUESTION: GamePack = { ...MATCHUP, code: "versionsq", cards: [side, ...GUESS_PACK.cards.filter((card) => card !== side)] };
  let PACK = MATCHUP;
  const realScrollTo = window.scrollTo;
  let host: HTMLDivElement;
  let root: ReturnType<typeof createRoot> | null = null;
  const find = (testId: string) => host.querySelector<HTMLElement>(`[data-testid="${testId}"]`);

  async function open(address: string): Promise<void> {
    window.history.replaceState(null, "", address);
    root = createRoot(host);
    await act(async () => root?.render(<GuessPageClient />));
    for (let i = 0; i < 35 && !["card", "guess-home-container", "bet-check-gate"].some((id) => find(id)); i++) {
      await act(settle);
    }
  }
  /** A tab that already drew card 1's usual words, so a test of the look sees only the look. */
  const usualWords = () =>
    window.sessionStorage.setItem(
      VERSIONS_STORE,
      JSON.stringify({ [CARD_ONE_WORDS_TEST]: { round: DAY, version: "a", owed: [], told: [] } }),
    );
  const tap = async (place: number) => act(async () => find(`tap-${place}`)?.click());

  beforeEach(() => {
    PACK = MATCHUP;
    jest.useFakeTimers({
      doNotFake: ["nextTick", "setImmediate", "clearImmediate", "setTimeout", "clearTimeout", "queueMicrotask"],
      now: new Date(`${DAY}T19:00:00Z`),
    });
    window.scrollTo = jest.fn();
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
    window.scrollTo = realScrollTo;
    jest.useRealTimers();
  });

  it("a is the card as it was", async () => {
    draw(0);
    await open(`/guess${AD}`);
    expect(find("context")?.textContent).toBeTruthy();
    expect(find("card-topic-chip")).not.toBeNull();
    expect(find("one-tap-hint")).not.toBeNull();
    expect(find("card-one-split")).toBeNull();
    expect(find("tap-0")?.className).toContain("min-h-[64px]");
  });

  it("b drops the small text and makes the answers bigger", async () => {
    draw(0.4);
    await open(`/guess${AD}`);
    expect(find("ad-visitor-identity")).not.toBeNull();
    expect(find("prompt")?.textContent).toBe(versus.prompt);
    expect(find("context")).toBeNull();
    expect(find("card-topic-chip")).toBeNull();
    expect(find("tap-0")?.className).toContain("min-h-[112px]");
    await tap(1);
    // What the small text said is still there once they have answered.
    expect(find("reveal")).not.toBeNull();
    expect(find("context")?.textContent).toBeTruthy();
    expect(sent().map((message) => [message.version, ...message.steps])).toEqual([["b", "landing"], ["b", "card_1"]]);
  });

  it("c is the ad's split screen, where each half is an answer", async () => {
    usualWords();
    draw(0.6);
    await open(`/guess${AD}`);
    expect(find("ad-visitor-identity")).not.toBeNull();
    expect(find("prompt")?.textContent).toBe(`${versus.prompt} Tap one.`);
    expect(find("between-halves")?.textContent).toBe("OR");
    expect(find("identity-row-guessing-game")?.textContent).toBe("5 quick guesses, then your score");
    expect(find("card-one-split")?.querySelectorAll("button")).toHaveLength(2);
    expect(find("tap-0")?.getAttribute("aria-label")).toBe(versus.options[0].label);

    // The second half of a double tap on the ad is not an answer.
    await tap(0);
    expect(find("reveal")).toBeNull();
    jest.setSystemTime(Date.now() + 1000);
    await tap(0);
    expect(find("reveal")).not.toBeNull();
    expect(sent().map((message) => [message.version, ...message.steps])).toEqual([["c", "landing"], ["c", "card_1"]]);

    // Card 2 is the same for everyone.
    jest.setSystemTime(Date.now() + 1000);
    await act(async () => find("next-button")?.click());
    expect(find("card-one-split")).toBeNull();
    expect(find("no-betting-note")).not.toBeNull();
  });

  it("d is the split screen with the ad's clover to beat on it", async () => {
    usualWords();
    draw(0.9);
    await open(`/guess${AD}`);
    expect(find("ad-visitor-identity")).not.toBeNull();
    expect(find("identity-row-guessing-game")?.textContent).toBe("Beat this clover in 5 guesses");
    expect(find("prompt")?.textContent).toBe(`${versus.prompt} Tap one.`);
    expect(find("between-halves")?.querySelector("[data-pose]")?.getAttribute("data-pose")).toBe("picking");
    expect(find("card-one-split")?.querySelectorAll("button")).toHaveLength(2);

    jest.setSystemTime(Date.now() + 1000);
    await tap(1);
    expect(find("reveal")).not.toBeNull();
    expect(sent().map((message) => [message.version, ...message.steps])).toEqual([["d", "landing"], ["d", "card_1"]]);
  });

  it("runs all four versions on a day that opens on one question, and counts each", async () => {
    PACK = QUESTION;
    for (const [roll, version] of [[0, "a"], [0.4, "b"], [0.6, "c"], [0.9, "d"]] as const) {
      window.localStorage.clear();
      window.sessionStorage.clear();
      usualWords();
      resetVersionsForTests();
      resetDailyFunnelAttributionForTests();
      jest.mocked(globalThis.fetch).mockClear();
      draw(roll);
      await open(`/guess${AD}`);
      const split = find("card-one-split");
      expect(find("card")?.dataset.kind).toBe("side");
      expect(split !== null).toBe(version === "c" || version === "d");
      expect(find("context") !== null).toBe(version === "a");
      expect(find("prompt")?.textContent).toBe(split ? `${side.prompt}. Tap one.` : side.prompt);
      if (split) {
        // Above is the upper half, and each half makes the guess its words say.
        expect([...split.querySelectorAll("button")].map((half) => [half.dataset.testid, half.textContent])).toEqual([
          ["tap-1", "⬆️More likely than notAbove 50%"],
          ["tap-0", "⬇️Less likely than notBelow 50%"],
        ]);
        expect(find("between-halves")?.querySelector("[data-pose]") !== null).toBe(version === "d");
      } else {
        expect(find("tap-1")?.className).toContain(version === "b" ? "min-h-[112px]" : "min-h-[64px]");
      }
      jest.setSystemTime(Date.now() + 1000);
      await tap(1);
      expect(find("reveal")).not.toBeNull();
      expect(sent().map((message) => [message.version, ...message.steps])).toEqual([[version, "landing"], [version, "card_1"]]);
      expect(loadGame(PACK)?.here[0].guesses[0]).toBe(1);
      await act(async () => root?.unmount());
      root = null;
    }
  });

  it("counts on for a game reopened without the ad's link in the same tab", async () => {
    draw(0.4);
    await open(`/guess${AD}`);
    await tap(1);
    expect(sent()).toHaveLength(2);
    await act(async () => root?.unmount());
    resetVersionsForTests();
    resetDailyFunnelAttributionForTests();
    jest.setSystemTime(Date.now() + 1000);
    await open("/guess");
    await act(async () => find("carry-on")?.click());
    jest.setSystemTime(Date.now() + 1000);
    if (find("next-button")) await act(async () => find("next-button")?.click());
    jest.setSystemTime(Date.now() + 1000);
    await tap(0);
    if (find("lock-button")) await act(async () => find("lock-button")?.click());
    expect(sent().slice(2)).toEqual([{ test: CARD_ONE_TEST, version: "b", steps: ["card_2"], ...TAGS }]);
  });

  it("leaves everyone who didn't come from an ad on the card as it was, with nothing kept or read", async () => {
    draw(0.9);
    const read = jest.spyOn(Storage.prototype, "getItem");
    await open("/guess?from=start");
    expect(read.mock.calls.map(([key]) => key)).not.toContain(VERSIONS_STORE);
    expect(find("card-one-split")).toBeNull();
    expect(window.sessionStorage.getItem(VERSIONS_STORE)).toBeNull();
    expect(sentByAll()).toEqual([]);
  });

  describe("the short first question", () => {
    const KITES: SideCard = { ...side, prompt: "The kite club wins the town cup by June 2027", short: "Kite club wins the cup", sub: undefined };
    const PIE: VersusCard = {
      ...versus,
      options: [
        { ...versus.options[0], label: "The kite club wins the town cup by June 2027", short: "Kite club wins" },
        { ...versus.options[1], label: "The town runs out of pie before March 2027", short: "Pie runs out" },
      ],
    };
    const opensOn = (card: SideCard | VersusCard, code: string): GamePack => ({
      ...MATCHUP,
      code,
      cards: [card, ...GUESS_PACK.cards.filter((other) => other.id !== card.id)],
    });

    it("fits a card only when its short names have eight words at most, and fewer than the full words", () => {
      expect(hasShortQuestion(KITES)).toBe(true);
      expect(hasShortQuestion(PIE)).toBe(true);
      expect(hasShortQuestion({ ...KITES, short: "One two three four five six seven eight" })).toBe(true);
      expect(hasShortQuestion({ ...KITES, prompt: `${KITES.prompt} or later`, short: "One two three four five six seven eight nine" })).toBe(false);
      expect(hasShortQuestion({ ...KITES, short: KITES.prompt.split(" ").slice(0, 3).join(" "), prompt: "Three words only" })).toBe(false);
      expect(hasShortQuestion({ ...KITES, short: " " })).toBe(false);
      expect(hasShortQuestion({ ...PIE, options: [PIE.options[0], { ...PIE.options[1], short: PIE.options[1].label }] })).toBe(false);
    });

    it("stands large above the full question, which stays on the screen, and is counted in its own test", async () => {
      PACK = opensOn(KITES, "words");
      draw(0.6);
      await open(`/guess${AD}`);
      expect(find("card-one-split")).not.toBeNull();
      expect(find("prompt")?.textContent).toBe(KITES.short);
      expect(find("full-words")?.textContent).toBe(`${KITES.prompt}. Tap one.`);
      jest.setSystemTime(Date.now() + 1000);
      await tap(1);
      expect(find("reveal")).not.toBeNull();
      expect(find("prompt")?.textContent).toBe(KITES.prompt);
      expect(find("full-words")).toBeNull();
      expect(loadGame(PACK)?.here[0].guesses[0]).toBe(1);
      expect(sent(CARD_ONE_WORDS_TEST).map((message) => [message.version, ...message.steps])).toEqual([["b", "landing"], ["b", "card_1"]]);
      expect(sent().map((message) => [message.version, ...message.steps])).toEqual([["c", "landing"], ["c", "card_1"]]);
    });

    it("names each of two answers in short, with its full words under it, on every look", async () => {
      PACK = opensOn(PIE, "wordsm");
      for (const look of CARD_ONE_VERSIONS) {
        window.localStorage.clear();
        window.sessionStorage.clear();
        resetVersionsForTests();
        resetDailyFunnelAttributionForTests();
        await open(`/guess${AD}&look=${look}&words=b`);
        const split = look === "c" || look === "d";
        expect(find("card-one-split") !== null).toBe(split);
        expect(find("prompt")?.textContent).toBe(split ? `${PIE.prompt} Tap one.` : PIE.prompt);
        PIE.options.forEach((option, place) => {
          expect(find(`tap-${place}`)?.textContent).toBe(`${option.emoji}${option.short}${option.label}`);
          expect(find(`tap-${place}`)?.getAttribute("aria-label")).toBe(`${option.short}. ${option.label}`);
          // On a short phone a half's emoji moves into the name's line, so its full words end above the privacy banner.
          if (split) {
            const emoji = find(`tap-${place}`)?.querySelector("[aria-hidden]");
            expect(emoji?.className).toContain("[@media(max-height:599px)]:inline");
            expect(emoji?.parentElement?.textContent).toBe(`${option.emoji}${option.short}`);
          }
        });
        await act(async () => root?.unmount());
        root = null;
      }
      expect(sentByAll()).toEqual([]);
    });

    it("leaves half the ad visitors, and everyone else, on the full question", async () => {
      PACK = opensOn(KITES, "words");
      draw(0.4);
      await open(`/guess${AD}`);
      expect(find("prompt")?.textContent).toBe(KITES.prompt);
      expect(find("full-words")).toBeNull();
      expect(sent(CARD_ONE_WORDS_TEST).map((message) => [message.version, ...message.steps])).toEqual([["a", "landing"]]);
      await act(async () => root?.unmount());
      window.localStorage.clear();
      window.sessionStorage.clear();
      resetVersionsForTests();
      draw(0.9);
      await open("/guess?from=start&words=b");
      expect(find("full-words")).toBeNull();
      expect(cardOneWords(DAY)).toBe("a");
    });

    it("isn't tested on a day whose first card has no short name that fits", async () => {
      PACK = opensOn({ ...KITES, short: KITES.prompt }, "wordsn");
      draw(0.9);
      await open(`/guess${AD}`);
      expect(find("prompt")?.textContent).toBe(`${KITES.prompt}. Tap one.`);
      expect(sent()).toHaveLength(1);
      expect(sent(CARD_ONE_WORDS_TEST)).toEqual([]);
    });

    it("draws apart from the look", () => {
      jest.spyOn(Math, "random").mockReturnValueOnce(0.9).mockReturnValueOnce(0);
      drawVersion(CARD_ONE_TEST, CARD_ONE_VERSIONS, DAY);
      drawVersion(CARD_ONE_WORDS_TEST, CARD_ONE_WORDS_VERSIONS, DAY);
      expect([cardOneVersion(DAY), cardOneWords(DAY)]).toEqual(["d", "a"]);
    });
  });
});
