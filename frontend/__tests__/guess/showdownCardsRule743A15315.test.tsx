/** @jest-environment jsdom */
/**
 * #15315 Step 6 (Decision 743: A) — Website Showdown is won on cards:
 * - Closest guess wins each card; most cards of ten wins; smaller total miss breaks ties.
 * - All ten cards always play.
 * - One-line rule shown before card 1 and on the result.
 * - Board shows 1st chance, plus 2nd chance when there are 3 or more seats.
 * - When Pure Luck takes the most cards, states so in plain words, shows its 10 guesses,
 *   and names the best person.
 */
import fs from "fs";
import path from "path";
import React, { act } from "react";
import { createRoot } from "react-dom/client";

jest.mock("@/hooks", () => ({
  usePageTracking: jest.fn(),
  useScrollDepth: jest.fn(),
  useEngagementTime: jest.fn(),
}));

const mockCards = Array.from({ length: 12 }, (_, idx) => ({
  id: `srv-demo-743a-${idx + 1}`,
  topic: "Weather",
  prompt: `Sample card ${idx + 1}: will Station ${idx + 1} pass 50%?`,
  sub: "Invented card for test",
  answer: 50,
}));

jest.mock("@/lib/guess/rodeoServed", () => ({
  useRodeoDeck: () => ({
    ready: true,
    cards: mockCards,
    readLabel: "Nov 15, 2024",
    served: true,
  }),
}));

import ShowdownPage from "@/app/guess/showdown/page";
import { ShowdownSharedResult } from "@/app/guess/showdown/ShowdownSharedResult";
import {
  bestHumanByCards,
  cardsWonBySeat,
  finalTiebreakNote,
  placeChancesByCards,
  PURE_LUCK,
  type Seat,
  sharedCardNote,
  SHOWDOWN_CARD_RULE_LINE,
  SHOWDOWN_CARDS,
  SHOWDOWN_MISS_RULE_LINE,
  standingsByCards,
  winnersByCards,
} from "@/lib/guess/showdown";
import type { ShowdownSubmittedRoundView } from "@/lib/guess/showdownApi";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

/** Made-up rounds, as [Maya, Devon] guesses. Every answer is 50. */
const pairs = (count: number, maya: number, devon: number) =>
  Array.from({ length: count }, (): [number, number] => [maya, devon]);
const ROUNDS = {
  // Maya takes five, both miss the sixth by ten, Devon takes four: 6 and 5.
  shared: [...pairs(5, 40, 20), ...pairs(1, 40, 60), ...pairs(4, 20, 40)],
  // Five cards each. Maya misses by 225 in all, Devon by 200.
  tiebreak: [...pairs(5, 40, 10), ...pairs(5, 15, 50)],
  clear: [...pairs(6, 40, 20), ...pairs(4, 20, 40)],
  exactTie: [...pairs(5, 40, 20), ...pairs(5, 20, 40)],
};

function seeded(start: number): () => number {
  let seed = start;
  return () => {
    seed = (seed * 16807) % 2147483647;
    return seed / 2147483647;
  };
}

function setRangeValue(input: HTMLInputElement, value: number) {
  const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set;
  setter?.call(input, String(value));
  input.dispatchEvent(new Event("input", { bubbles: true }));
  input.dispatchEvent(new Event("change", { bubbles: true }));
}

function setTextValue(input: HTMLInputElement, value: string) {
  const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set;
  setter?.call(input, value);
  input.dispatchEvent(new Event("input", { bubbles: true }));
  input.dispatchEvent(new Event("change", { bubbles: true }));
}

describe("#15315 Step 6 (743: A) — Showdown cards-won rule", () => {
  it("counts closest guess per card and breaks card ties by smaller total miss", () => {
    const maya: Seat = { name: "Maya", misses: [2, 2, 20, 20], isLuck: false }; // 2 cards, miss 44
    const devon: Seat = { name: "Devon", misses: [10, 10, 5, 5], isLuck: false }; // 2 cards, miss 30
    const luck: Seat = { name: PURE_LUCK, misses: [30, 30, 30, 30], isLuck: true }; // 0 cards, miss 120
    const seats = [maya, devon, luck];

    expect(cardsWonBySeat(seats)).toEqual([2, 2, 0]);
    const board = standingsByCards(seats);
    expect(board.map((r) => r.name)).toEqual(["Devon", "Maya", PURE_LUCK]);
    expect(winnersByCards(seats).map((w) => w.name)).toEqual(["Devon"]);
    expect(bestHumanByCards(seats).map((h) => h.name)).toEqual(["Devon"]);
  });

  it("awards a card to all tied closest guesses and reports 1st/2nd chances summing to 100", () => {
    const seats: Seat[] = [
      { name: "Maya", misses: [4, 1, 2], isLuck: false }, // won card 0, tied card 1, won card 2 -> 3 cards
      { name: "Devon", misses: [10, 1, 8], isLuck: false }, // tied card 1 -> 1 card
      { name: PURE_LUCK, misses: [25, 25, 25], isLuck: true }, // 0 cards
    ];
    expect(cardsWonBySeat(seats)).toEqual([3, 1, 0]);

    const open = placeChancesByCards(seats, 7, [50, 30, 70], seeded(17), 500);
    expect(Math.round(open.first.reduce((s, n) => s + n, 0))).toBe(100);
    expect(Math.round(open.second.reduce((s, n) => s + n, 0))).toBe(100);
    expect(open.first[0]).toBeGreaterThan(open.first[1]);

    const done = placeChancesByCards(seats, 0, [50], seeded(17), 100);
    expect(done.first).toEqual([100, 0, 0]);
    expect(done.second).toEqual([0, 100, 0]);
  });

  describe("ShowdownPage UI", () => {
    let host: HTMLDivElement;
    let root: ReturnType<typeof createRoot> | null = null;
    const origRandom = Math.random;
    const origScrollTo = window.scrollTo;

    beforeEach(() => {
      window.localStorage.clear();
      window.scrollTo = jest.fn();
      host = document.createElement("div");
      document.body.appendChild(host);
      root = createRoot(host);
    });

    afterEach(async () => {
      Math.random = origRandom;
      window.scrollTo = origScrollTo;
      if (root) {
        await act(async () => {
          root?.unmount();
        });
        root = null;
      }
      host.remove();
      window.localStorage.clear();
    });

    it("shows the 1-line rule, Chance 2nd for 3+ seats, plays all 10 cards, and explains a Pure Luck win with best person", async () => {
      // Pure Luck draws 50 on every card (answer = 50 -> miss 0).
      Math.random = jest.fn(() => 0.5);

      await act(async () => {
        root!.render(<ShowdownPage />);
      });

      const setupRule = host.querySelector('[data-testid="showdown-setup"] [data-testid="showdown-rule-line"]');
      expect(setupRule?.textContent).toBe(SHOWDOWN_CARD_RULE_LINE);

      await act(async () => {
        setTextValue(host.querySelector("#showdown-name-0") as HTMLInputElement, "Maya");
        setTextValue(host.querySelector("#showdown-name-1") as HTMLInputElement, "Devon");
        (host.querySelector('[data-testid="showdown-start"]') as HTMLButtonElement).click();
      });

      for (let i = 0; i < SHOWDOWN_CARDS; i += 1) {
        expect(host.querySelector('[data-testid="showdown-count"]')?.textContent).toBe(
          `Card ${i + 1} of ${SHOWDOWN_CARDS}`,
        );
        await act(async () => {
          // Make Devon consistently closer than Maya so Devon is clearly best person while Pure Luck sweeps 10/10.
          setRangeValue(host.querySelector("#showdown-slider-0") as HTMLInputElement, 90);
          setRangeValue(host.querySelector("#showdown-slider-1") as HTMLInputElement, 70);
          (host.querySelector('[data-testid="showdown-show"]') as HTMLButtonElement).click();
        });

        if (i < SHOWDOWN_CARDS - 1) {
          expect(host.querySelector('[data-testid="showdown-second-header"]')).not.toBeNull();
          expect(host.querySelector('[data-testid="showdown-second-0"]')).not.toBeNull();
          expect(host.querySelector('[data-testid="showdown-second-1"]')).not.toBeNull();
          expect(host.querySelector('[data-testid="showdown-second-2"]')).not.toBeNull();
        }

        await act(async () => {
          (host.querySelector('[data-testid="showdown-next"]') as HTMLButtonElement).click();
        });
      }

      const finalPanel = host.querySelector('[data-testid="showdown-final"]');
      expect(finalPanel).not.toBeNull();
      expect(finalPanel?.querySelector('[data-testid="showdown-rule-line"]')?.textContent).toBe(SHOWDOWN_CARD_RULE_LINE);
      expect(finalPanel?.querySelector('[data-testid="showdown-luck-won-note"]')?.textContent).toContain(PURE_LUCK);
      expect(finalPanel?.querySelector('[data-testid="showdown-luck-guesses"]')?.textContent).toContain("50%");
      const bestPerson = finalPanel?.querySelector('[data-testid="showdown-best-person"]')?.textContent ?? "";
      expect(bestPerson).toContain("Devon");
      expect(bestPerson).not.toContain("Maya");
    });

    it("#16138: a finished round says why the cards won add up to more than ten", async () => {
      // Pure Luck says 1 on every card and never comes closest.
      Math.random = jest.fn(() => 0.01);
      await act(async () => {
        root!.render(<ShowdownPage />);
      });
      await act(async () => {
        setTextValue(host.querySelector("#showdown-name-0") as HTMLInputElement, "Maya");
        setTextValue(host.querySelector("#showdown-name-1") as HTMLInputElement, "Devon");
        (host.querySelector('[data-testid="showdown-start"]') as HTMLButtonElement).click();
      });
      for (const [maya, devon] of ROUNDS.shared) {
        await act(async () => {
          setRangeValue(host.querySelector("#showdown-slider-0") as HTMLInputElement, maya);
          setRangeValue(host.querySelector("#showdown-slider-1") as HTMLInputElement, devon);
          (host.querySelector('[data-testid="showdown-show"]') as HTMLButtonElement).click();
        });
        await act(async () => {
          (host.querySelector('[data-testid="showdown-next"]') as HTMLButtonElement).click();
        });
      }

      const finalPanel = host.querySelector('[data-testid="showdown-final"]');
      expect(finalPanel?.querySelector("h2")?.textContent).toBe("Maya wins with 6 of 10 cards");
      expect(finalPanel?.querySelector('[data-testid="showdown-shared-card-note"]')?.textContent).toBe(
        "Cards won add up to 11 because tied closest guesses each earn a card.",
      );
      expect(finalPanel?.querySelector('[data-testid="showdown-tiebreak-note"]')).toBeNull();
      expect(host.querySelector('[data-testid="showdown-miss-rule"]')?.textContent).toBe(SHOWDOWN_MISS_RULE_LINE);
    });

    it("hides Chance 2nd when only 1 player + Pure Luck (2 seats) are playing", async () => {
      Math.random = jest.fn(() => 0.4);

      await act(async () => {
        root!.render(<ShowdownPage />);
      });

      await act(async () => {
        (host.querySelector('[data-testid="showdown-remove"]') as HTMLButtonElement).click();
      });
      await act(async () => {
        (host.querySelector('[data-testid="showdown-start"]') as HTMLButtonElement).click();
      });
      await act(async () => {
        (host.querySelector('[data-testid="showdown-show"]') as HTMLButtonElement).click();
      });

      expect(host.querySelector('[data-testid="showdown-board"]')).not.toBeNull();
      expect(host.querySelector('[data-testid="showdown-second-header"]')).toBeNull();
    });
  });

  describe("#16138 — the two notes on a finished round", () => {
    let host: HTMLDivElement;
    let root: ReturnType<typeof createRoot>;

    beforeEach(() => {
      host = document.createElement("div");
      document.body.appendChild(host);
      root = createRoot(host);
    });
    afterEach(async () => {
      await act(async () => root.unmount());
      host.remove();
    });

    /** Draws the result of a round played by link. Pure Luck says `luck` on every card. */
    async function openLinkResult(guesses: readonly (readonly [number, number])[], luck = 0) {
      const round: ShowdownSubmittedRoundView = {
        round_code: "madeUpRound",
        share_path: "/guess/showdown/r/madeUpRound",
        created_at: "2020-01-02T03:00:00Z",
        expires_at: "2020-01-09T03:00:00Z",
        seat_count: 2,
        seats_remaining: 4,
        viewer_seat: 1,
        cards: mockCards.slice(0, SHOWDOWN_CARDS),
        luck_guesses: guesses.map(() => luck),
        seats: ["Maya", "Devon"].map((nickname, seat) => ({
          seat_number: seat + 1,
          nickname,
          guesses: guesses.map((pair) => pair[seat]),
          submitted_at: "2020-01-02T03:10:00Z",
        })),
        result: { rankings: [], winner_seat_numbers: [], is_tie: false, pure_luck: { total_miss: 0 } },
        rematch_round_code: null,
      };
      await act(async () => root.render(<ShowdownSharedResult round={round} seatToken="" />));
    }
    const headline = () => host.querySelector('[data-testid="showdown-final"] h2')?.textContent;
    const note = (which: "tiebreak" | "shared-card") =>
      host.querySelector(`[data-testid="showdown-final"] [data-testid="showdown-${which}-note"]`)?.textContent ?? null;

    it("a card two players share is why eleven cards were won out of ten", async () => {
      await openLinkResult(ROUNDS.shared);
      expect(headline()).toBe("Maya wins with 6 of 10 cards");
      expect(note("shared-card")).toBe("Cards won add up to 11 because tied closest guesses each earn a card.");
      expect(note("tiebreak")).toBeNull();
    });

    it("five cards each is settled by the smaller total miss, and says both numbers", async () => {
      await openLinkResult(ROUNDS.tiebreak);
      expect(headline()).toBe("Devon wins with 5 of 10 cards");
      expect(note("tiebreak")).toBe("Devon won the tiebreak on total miss (200 vs 225 for Maya).");
      expect(note("shared-card")).toBeNull();
    });

    it.each([
      ["a clear win", ROUNDS.clear, "Maya wins with 6 of 10 cards"],
      ["an exact tie", ROUNDS.exactTie, "Maya and Devon tie with 5 of 10 cards"],
    ])("%s needs neither note", async (_name, guesses, says) => {
      await openLinkResult(guesses);
      expect(headline()).toBe(says);
      expect(host.querySelector('[data-testid="showdown-rule-line"]')?.textContent).toBe(SHOWDOWN_CARD_RULE_LINE);
      expect(note("tiebreak")).toBeNull();
      expect(note("shared-card")).toBeNull();
    });

    it("leaves the tiebreak out of a round Pure Luck won, which has a note of its own", async () => {
      await openLinkResult(ROUNDS.tiebreak, 50);
      expect(headline()).toBe(`${PURE_LUCK} wins with 10 of 10 cards`);
      expect(note("tiebreak")).toBeNull();
      // Devon said 50 five times too, so those five cards were shared with Pure Luck.
      expect(note("shared-card")).toBe("Cards won add up to 15 because tied closest guesses each earn a card.");
    });

    it("uses the app's own words", () => {
      const swift = fs.readFileSync(
        path.join(__dirname, "../../../ios/Bain Luck/Bain Luck/Utilities/ShowdownCopy14973.swift"),
        "utf8",
      );
      /** The app's line that holds `words`, with each `\(hole)` filled in. */
      const appSays = (words: string, holes: Record<string, string | number> = {}) => {
        const lines = swift.split("\n").map((line) => line.match(/"(.*)"$/)?.[1]).filter((line) => line?.includes(words));
        expect(lines).toHaveLength(1);
        return lines[0]!.replace(/\\\(([\w.]+)\)/g, (_, hole) => String(holes[hole]));
      };
      const row = (name: string, cardsWon: number, totalMiss: number) => ({
        seat: 0, name, isLuck: false, cardsWon, totalMiss, average: null, last: null, wonLast: false,
      });
      const [ana, bo, cy, dee] = [row("Ana", 4, 110), row("Bo", 4, 175), row("Cy", 4, 175), row("Dee", 4, 180)];

      expect(SHOWDOWN_MISS_RULE_LINE).toBe(appSays("Smaller miss is better"));
      expect(sharedCardNote([ana, bo, cy])).toBe(appSays("Cards won add up to", { totalAwarded: 12 }));
      expect(finalTiebreakNote([ana, bo, cy], [ana])).toBe(
        appSays("won the tiebreak on total miss", {
          winnerNames: "Ana", "top.totalMiss": 110, otherMiss: 175, otherNames: "Bo and Cy",
        }),
      );
      expect(finalTiebreakNote([ana, bo, dee], [ana])).toBe(
        appSays("won the tiebreak on lower total miss", { winnerNames: "Ana", "top.totalMiss": 110 }),
      );
    });
  });
});
