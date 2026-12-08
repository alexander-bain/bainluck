/** @jest-environment jsdom */
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";

import ScoreCurveCard, { summarizeScoreCurve } from "@/app/guess/ScoreCurveCard";
import type { ScoreCurve } from "@/lib/guess/api";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

function makeRandomCurve(randomCounts: Record<string, number>): ScoreCurve {
  return {
    source: "random_games",
    sample_count: 10000,
    player_count: 12,
    player_threshold: 30,
    random_games_count: 10000,
    random_counts: randomCounts,
    player_counts: { "75": 12 },
  };
}

const PLAYERS_CURVE: ScoreCurve = {
  source: "players",
  sample_count: 42,
  player_count: 42,
  player_threshold: 30,
  random_games_count: 10000,
  random_counts: { "60": 10000 },
  player_counts: {
    "25": 4,
    "48": 10,
    "66": 12,
    "84": 9,
    "92": 4,
    "104": 3,
  },
};

describe("715: A Pure Luck score-count sentence (#15176)", () => {
  let host: HTMLDivElement;
  let root: Root | null = null;

  beforeEach(() => {
    host = document.createElement("div");
    document.body.appendChild(host);
  });

  afterEach(() => {
    if (root) {
      act(() => {
        root?.unmount();
      });
      root = null;
    }
    host.remove();
  });

  it.each([
    {
      label: "beat N >= 2 times with comma formatting and tie excluded",
      curve: makeRandomCurve({ "40": 3500, "75": 288, "80": 4212, "95": 2000 }),
      playerScore: 75,
      expected: "Pure Luck played today's game 10,000 times. It beat your score 6,212 times.",
    },
    {
      label: "beat once",
      curve: makeRandomCurve({ "40": 9000, "85": 999, "86": 1 }),
      playerScore: 85,
      expected: "Pure Luck played today's game 10,000 times. It beat your score once.",
    },
    {
      label: "never beat (including tied top score)",
      curve: makeRandomCurve({ "40": 9500, "92": 500 }),
      playerScore: 92,
      expected: "Pure Luck played today's game 10,000 times. It never beat your score.",
    },
    {
      label: "30+ real players stays unchanged",
      curve: PLAYERS_CURVE,
      playerScore: 92,
      expected: "You beat 83% of today's players",
    },
  ])("formats headline table case: $label", ({ curve, playerScore, expected }) => {
    const summary = summarizeScoreCurve(curve, playerScore);
    expect(summary?.headline).toBe(expected);
  });

  it("never renders '%' or 'random' in visible text or aria-labels when Pure Luck is shown", async () => {
    root = createRoot(host);
    const cases: Array<{ score: number; curve: ScoreCurve }> = [
      { score: 75, curve: makeRandomCurve({ "40": 3500, "75": 288, "80": 4212, "95": 2000 }) },
      { score: 85, curve: makeRandomCurve({ "40": 9000, "85": 999, "86": 1 }) },
      { score: 92, curve: makeRandomCurve({ "40": 9500, "92": 500 }) },
    ];

    for (const { score, curve } of cases) {
      await act(async () => {
        root!.render(<ScoreCurveCard scoreCurve={curve} playerScore={score} />);
      });
      const card = host.querySelector('[data-testid="score-curve-card"]');
      expect(card).not.toBeNull();
      expect(card?.textContent ?? "").not.toContain("%");
      expect((card?.textContent ?? "").toLowerCase()).not.toContain("random");

      const labeledNodes = card?.querySelectorAll("[aria-label]") ?? [];
      for (const node of Array.from(labeledNodes)) {
        const label = node.getAttribute("aria-label") ?? "";
        expect(label).not.toContain("%");
        expect(label.toLowerCase()).not.toContain("random");
      }
    }
  });
});
