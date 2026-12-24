/** @jest-environment jsdom */
/**
 * #15557: Pure Luck picks one random whole number per card in the Rodeo, as in
 * the Daily and Showdown, and the topic prints as "Movies, TV and music".
 *
 * `rodeoPureLuck15557.json` holds made-up cards with the numbers and the words
 * the website and the iPhone app must both print. It sits beside this test and
 * not under `__tests__/fixtures/`, because a change there runs the server suite.
 */
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";

jest.mock("@/lib/analytics/core", () => ({ trackEvent: jest.fn() }));
jest.mock("@/hooks", () => ({
  usePageTracking: jest.fn(),
  useScrollDepth: jest.fn(),
  useEngagementTime: jest.fn(),
}));

import RodeoPage from "@/app/guess/rodeo/page";
import ShowdownPage from "@/app/guess/showdown/page";
import {
  handicap,
  insightLines,
  luckGuessFor,
  luckHandicap,
  RODEO_TOPICS,
  topicLabel,
  yardstickLine,
  type RodeoPlay,
} from "@/lib/guess/rodeo";
import { loadRodeo } from "@/lib/guess/rodeoStorage";

import shared from "./rodeoPureLuck15557.json";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const PLAYS = shared.plays as RodeoPlay[];

describe("Pure Luck picks at random on every Rodeo card (#15557)", () => {
  it("gives each made-up card the number the app must give it too", () => {
    const picks = shared.cards.map((card) => ({ cardId: card.cardId, pureLuck: luckGuessFor(card.cardId) }));
    expect(picks).toEqual(shared.cards);
    expect(new Set(picks.map((p) => p.pureLuck)).size).toBe(shared.cards.length);
  });

  it("covers the whole scale, 0 and 100 included, in whole numbers", () => {
    const picks = Array.from({ length: 5000 }, (_, i) => luckGuessFor(`made-up-${i}`));
    expect(picks.every((n) => Number.isInteger(n) && n >= 0 && n <= 100)).toBe(true);
    expect(new Set(picks).size).toBe(101);
    // The same card always gets the same pick.
    expect(luckGuessFor("made-up-7")).toBe(picks[7]);
  });

  it("says so in the yardstick line, with the numbers from the same cards", () => {
    expect(handicap(PLAYS)).toBeCloseTo(shared.expectedHandicap, 10);
    expect(luckHandicap(PLAYS)).toBeCloseTo(shared.expectedLuckHandicap, 10);
    expect(yardstickLine(PLAYS)).toBe(shared.expectedYardstickLine);
    expect(yardstickLine(PLAYS.slice(0, 1))).toBe(shared.expectedOneCardYardstickLine);
    for (const line of [yardstickLine(PLAYS), yardstickLine(PLAYS.slice(0, 1))]) {
      expect(line).not.toContain("always says");
      expect(line).not.toContain("50%");
    }
  });
});

describe("the topic prints as Movies, TV and music (#15557)", () => {
  it("has a printed name for every stored topic, and the stored names stay", () => {
    expect(RODEO_TOPICS).toEqual(Object.keys(shared.topicLabels));
    expect(Object.fromEntries(RODEO_TOPICS.map((topic) => [topic, topicLabel(topic)]))).toEqual(shared.topicLabels);
  });

  it("uses the printed name in both topic sentences", () => {
    const plays = (topic: RodeoPlay["topic"], miss: number): RodeoPlay[] =>
      Array.from({ length: 3 }, (_, i) => ({ cardId: `${topic}-${i}`, topic, answer: 50, guess: 50 + miss }));
    expect(insightLines([...plays("Screen and music", 2), ...plays("Sports", 12)])[0]).toBe(
      "Your best topic is Movies, TV and music: off by 2.0 on average over 3 cards.",
    );
    expect(insightLines([...plays("Screen and music", 12), ...plays("Sports", 2)])[1]).toBe(
      "Movies, TV and music costs you the most: off by 12.0 on average over 3 cards.",
    );
  });

  describe("on the pages", () => {
    const origFetch = globalThis.fetch;
    let host: HTMLDivElement;
    let root: Root | null = null;

    async function flushUi(rounds = 6): Promise<void> {
      for (let i = 0; i < rounds; i += 1) {
        await act(async () => {
          await Promise.resolve();
          await Promise.resolve();
        });
      }
    }

    async function tap(testId: string): Promise<void> {
      await act(async () => {
        host.querySelector<HTMLButtonElement>(`[data-testid="${testId}"]`)!.click();
      });
      await flushUi();
    }

    beforeEach(() => {
      window.localStorage.clear();
      host = document.createElement("div");
      document.body.appendChild(host);
      root = createRoot(host);
      const cards = Array.from({ length: 20 }, (_, i) => ({
        id: `made-up-${i}`,
        topic: "Screen and music",
        prompt: `Harbor Lights part ${i} wins the prize`,
        sub: "Harbor Lights prize",
        answer: 40,
      }));
      globalThis.fetch = jest.fn(async () => ({
        ok: true,
        json: async () => ({ cards, read_at: "2020-01-07T12:00:00Z" }),
      } as Response)) as typeof fetch;
      jest.spyOn(window, "scrollTo").mockImplementation(() => {});
    });

    afterEach(async () => {
      await act(async () => {
        root?.unmount();
      });
      root = null;
      host.remove();
      globalThis.fetch = origFetch;
      jest.restoreAllMocks();
    });

    it("the Rodeo card and its topic table never print the stored name, and the play keeps it", async () => {
      await act(async () => {
        root?.render(<RodeoPage />);
      });
      await flushUi();
      expect(host.querySelector('[data-testid="rodeo-card"]')!.textContent).toContain("Movies, TV and music");
      await tap("rodeo-lock");
      const scorecard = host.querySelector('[data-testid="rodeo-scorecard"]')!.textContent;
      expect(scorecard).toContain("Movies, TV and music");
      expect(scorecard).toContain("Pure Luck, picking at random, missed the same card by");
      expect(host.textContent).not.toContain("Screen and music");
      expect(loadRodeo().plays[0].topic).toBe("Screen and music");
    });

    it("the Showdown card prints it too", async () => {
      await act(async () => {
        root?.render(<ShowdownPage />);
      });
      await flushUi();
      await tap("showdown-start");
      expect(host.querySelector('[data-testid="showdown-card"]')!.textContent).toContain("Movies, TV and music");
      expect(host.textContent).not.toContain("Screen and music");
    });
  });
});
