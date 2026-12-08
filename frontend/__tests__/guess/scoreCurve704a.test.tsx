/** @jest-environment jsdom */
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";

import ScoreCurveCard, { summarizeScoreCurve } from "@/app/guess/ScoreCurveCard";
import type { ScoreCurve } from "@/lib/guess/api";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const RANDOM_CURVE: ScoreCurve = {
  source: "random_games",
  sample_count: 10000,
  player_count: 12,
  player_threshold: 30,
  random_games_count: 10000,
  random_counts: {
    "15": 500,
    "45": 2000,
    "65": 3500,
    "78": 2300,
    "89": 700,
    "95": 600,
    "112": 400,
  },
  player_counts: { "75": 12 },
};

const PLAYERS_CURVE: ScoreCurve = {
  source: "players",
  sample_count: 42,
  player_count: 42,
  player_threshold: 30,
  random_games_count: 10000,
  random_counts: RANDOM_CURVE.random_counts,
  player_counts: {
    "25": 4,
    "48": 10,
    "66": 12,
    "84": 9,
    "92": 4,
    "104": 3,
  },
};

describe("704: A / Call 224 score curve card", () => {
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

  it("renders nothing and leaves no gap when score_curve is absent or empty", async () => {
    root = createRoot(host);
    for (const empty of [
      null,
      undefined,
      { ...RANDOM_CURVE, random_counts: {} },
      { ...PLAYERS_CURVE, player_counts: {} },
    ]) {
      await act(async () => {
        root!.render(<ScoreCurveCard scoreCurve={empty} playerScore={89} />);
      });
      expect(host.querySelector('[data-testid="score-curve-card"]')).toBeNull();
      expect(host.textContent).toBe("");
    }
  });

  it("uses exact counts (never buckets), counts ties as not beaten, and follows Call 224 copy & structure", async () => {
    root = createRoot(host);
    // For score 89 in RANDOM_CURVE: strictly lower = 500+2000+3500+2300 = 8300 -> 83%. (89 itself is tied -> not beaten)
    await act(async () => {
      root!.render(<ScoreCurveCard scoreCurve={RANDOM_CURVE} playerScore={89} />);
    });

    const card = host.querySelector('[data-testid="score-curve-card"]');
    const headline = host.querySelector('[data-testid="score-curve-headline"]');
    const poly = host.querySelector('[data-testid="score-curve-polyline"]');
    const ticks = host.querySelector('[data-testid="score-curve-axis-ticks"]');
    const youLabel = host.querySelector('[data-testid="score-curve-you-label"]');

    expect(card).not.toBeNull();
    expect(headline?.textContent).toBe("Pure Luck played today's game 10,000 times. It beat your score 1,000 times.");
    expect(card?.textContent).not.toContain("Score curve");
    expect(card?.textContent).not.toContain("%");
    expect((card?.textContent ?? "").toLowerCase()).not.toContain("random");
    expect(youLabel?.textContent).toBe("You · 89");
    expect(poly?.tagName.toLowerCase()).toBe("polyline");
    expect(ticks?.className).toContain("text-text-primary");
    expect(ticks?.textContent).toContain("10");
    expect(ticks?.textContent).toContain("120");

    // Headline appears first in DOM order before the SVG chart
    expect(Boolean(headline!.compareDocumentPosition(poly!) & Node.DOCUMENT_POSITION_FOLLOWING)).toBe(true);

    // Players state (30+): uses "today's players" wording
    // For score 92 in PLAYERS_CURVE: strictly lower = 4+10+12+9 = 35 / 42 = 83.33% -> 83%
    await act(async () => {
      root!.render(<ScoreCurveCard scoreCurve={PLAYERS_CURVE} playerScore={92} />);
    });
    expect(host.querySelector('[data-testid="score-curve-headline"]')?.textContent).toBe(
      "You beat 83% of today's players",
    );
    expect(host.querySelector('[data-testid="score-curve-you-label"]')?.textContent).toBe("You · 92");
    expect(host.textContent).not.toContain("42 players");
  });

  it("rounds down and never reads 100% unless every other score is strictly lower", () => {
    const nearlyAllLower: ScoreCurve = {
      ...RANDOM_CURVE,
      random_games_count: 10000,
      random_counts: { "50": 9996, "90": 4 },
    };
    expect(summarizeScoreCurve(nearlyAllLower, 90)?.beatPercent).toBe(99);
    expect(summarizeScoreCurve(nearlyAllLower, 91)?.beatPercent).toBe(100);
  });

  it("clamps the 'You · score' pill inside the card bounds at both extremes", async () => {
    root = createRoot(host);
    for (const edgeScore of [0, 150]) {
      await act(async () => {
        root!.render(<ScoreCurveCard scoreCurve={RANDOM_CURVE} playerScore={edgeScore} />);
      });
      const label = host.querySelector('[data-testid="score-curve-you-label"]')!;
      const rect = label.previousElementSibling as SVGRectElement;
      const x = Number(rect.getAttribute("x"));
      const width = Number(rect.getAttribute("width"));
      expect(x).toBeGreaterThanOrEqual(10);
      expect(x + width).toBeLessThanOrEqual(316);
    }
  });

  it("excludes the player's own game from 30+ player counts when me is named, leaves counts unchanged when absent, and never touches random_games", async () => {
    const thirtyPlayerCurve: ScoreCurve = {
      source: "players",
      sample_count: 30,
      player_count: 30,
      player_threshold: 30,
      random_games_count: 10000,
      random_counts: RANDOM_CURVE.random_counts,
      player_counts: {
        "40": 10,
        "60": 10,
        "80": 9,
        "104": 1,
      },
    };

    // Board reply names me (104): subtracting own game leaves 29 strictly lower -> 100%.
    const withMe = summarizeScoreCurve(thirtyPlayerCurve, 104, 104);
    expect(withMe?.beatPercent).toBe(100);
    expect(withMe?.headline).toBe("You beat 100% of today's players");

    // Board reply does NOT name me: counts stay as-is -> 29 / 30 = 96%.
    const withoutMe = summarizeScoreCurve(thirtyPlayerCurve, 104, null);
    expect(withoutMe?.beatPercent).toBe(96);
    expect(withoutMe?.headline).toBe("You beat 96% of today's players");

    // Mounted DOM renders the exclusion headline when excludedOwnScore is passed.
    root = createRoot(host);
    await act(async () => {
      root!.render(<ScoreCurveCard scoreCurve={thirtyPlayerCurve} playerScore={104} excludedOwnScore={104} />);
    });
    expect(host.querySelector('[data-testid="score-curve-headline"]')?.textContent).toBe(
      "You beat 100% of today's players",
    );

    // 10,000 Pure Luck games are never altered even if excludedOwnScore matches a bucket.
    const randomSummary = summarizeScoreCurve(RANDOM_CURVE, 89, 89);
    expect(randomSummary?.beatPercent).toBe(83);
    expect(randomSummary?.headline).toBe("Pure Luck played today's game 10,000 times. It beat your score 1,000 times.");

    // Sole player whose own game was the only score hides cleanly.
    const soleCurve: ScoreCurve = { ...thirtyPlayerCurve, sample_count: 1, player_count: 1, player_counts: { "72": 1 } };
    expect(summarizeScoreCurve(soleCurve, 72, 72)).toBeNull();
  });
});
