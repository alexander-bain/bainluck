/**
 * @jest-environment jsdom
 */

import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";

import SignedInStatsPanel, {
  formatAverageScore,
  formatStatDayLabel,
  formatTodayRankLabel,
  MAX_DISPLAYED_TOPICS,
  selectTopTopicRows,
  sortTopicAccuracy,
  STATS_PANEL_HEIGHT_CLASS,
} from "@/app/guess/SignedInStatsPanel";
import * as guessAnalytics from "@/lib/guess/analytics";
import { ALL_COPY_BANS, findBannedCopy } from "@/lib/copyBans";
import type { GuessUserStatsResponse } from "@/lib/guess/api";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

function flush() {
  return act(async () => {
    await new Promise((r) => setTimeout(r, 0));
  });
}

describe("#15594 — SignedInStatsPanel", () => {
  let host: HTMLElement;
  let root: Root;

  beforeEach(() => {
    jest.useFakeTimers({
      now: new Date("2025-11-15T20:00:00Z"),
      doNotFake: ["setTimeout", "clearTimeout"],
    });
    host = document.createElement("div");
    document.body.appendChild(host);
    root = createRoot(host);
  });

  afterEach(async () => {
    await act(async () => {
      root.unmount();
    });
    host.remove();
    jest.useRealTimers();
  });

  const populatedStats: GuessUserStatsResponse = {
    available: true,
    error: null,
    days_played: 6,
    current_streak: 4,
    best_streak: 5,
    best_score: 215,
    average_score: 184.5,
    accuracy_by_topic: {
      Sports: { hits: 14, cards: 20, earned_points: 200, max_points: 400, accuracy: 0.7 },
      Stars: { hits: 18, cards: 20, earned_points: 300, max_points: 400, accuracy: 0.9 },
      EmptyTopic: { hits: 0, cards: 0, earned_points: 0, max_points: 0, accuracy: 0 },
      "Odd stuff": { hits: 8, cards: 16, earned_points: 120, max_points: 320, accuracy: 0.5 },
    },
    recent_plays: [
      { day: "2025-11-15", score: 215, correct_count: 11 },
      { day: "2025-11-14", score: 192, correct_count: 10 },
      { day: "2025-11-13", score: 178, correct_count: 9 },
      { day: "2025-11-12", score: 185, correct_count: 10 },
      { day: "2025-11-11", score: 172, correct_count: 8 },
      { day: "2025-11-09", score: 165, correct_count: 7 },
    ],
  };

  it("renders nothing when signed out so no fabricated or zeroed stats appear", async () => {
    await act(async () => {
      root.render(
        <SignedInStatsPanel
          isAuthenticated={false}
          stats={populatedStats}
          loading={false}
          error={null}
        />,
      );
    });
    expect(host.innerHTML).toBe("");
  });

  it("renders fixed-height loading placeholder, leading finding, sorted topic bars, and three small numbers when signed in, plus signed-out ask when provided", async () => {
    await act(async () => {
      root.render(
        <SignedInStatsPanel
          isAuthenticated
          stats={null}
          loading
          error={null}
        />,
      );
    });
    const loadingCard = host.querySelector('[data-testid="signed-in-stats-loading"]') as HTMLElement;
    expect(loadingCard).not.toBeNull();
    expect(loadingCard.className).toContain("h-[292px]");

    await act(async () => {
      root.render(
        <SignedInStatsPanel
          isAuthenticated
          stats={populatedStats}
          loading={false}
          error={null}
        />,
      );
    });
    await flush();

    const loadedCard = host.querySelector('[data-testid="signed-in-stats"]') as HTMLElement;
    expect(loadedCard.className).toContain("h-[292px]");
    expect(host.querySelector('[data-testid="stats-topics-section"]')?.className ?? "").not.toContain(
      "overflow-y-auto",
    );
    expect(host.querySelector('[data-testid="stats-finding"]')?.textContent).toBe(
      "Strongest on Stars at 90% (18 of 20).",
    );
    expect(host.querySelector('[data-testid="stats-current-streak"]')?.textContent).toBe("4-day streak");
    expect(host.querySelector('[data-testid="stats-best-score"]')?.textContent).toBe("215");
    expect(host.querySelector('[data-testid="stats-average-score"]')?.textContent).toBe("185");
    expect(host.querySelector('[data-testid="stats-today-rank"]')?.textContent).toBe("--");
    expect(host.querySelector('[data-testid="stats-days-played"]')?.textContent).toBe("You, over 6 days");
    expect(host.querySelector('[data-testid="stats-sparse-note"]')).toBeNull();

    expect(host.querySelector('[data-testid="stats-topic-EmptyTopic"]')).toBeNull();
    const topicIds = Array.from(host.querySelectorAll('[data-testid^="stats-topic-"]')).map((el) =>
      el.getAttribute("data-testid"),
    );
    expect(topicIds).toEqual([
      "stats-topic-Stars",
      "stats-topic-Sports",
      "stats-topic-Odd stuff",
    ]);
    expect(host.querySelector('[data-testid="stats-topic-Stars"]')?.textContent).toContain("90% (18 of 20)");

    await act(async () => {
      root.render(
        <SignedInStatsPanel
          isAuthenticated={false}
          authLoading={true}
          rememberedSignedIn={false}
          stats={null}
          loading={false}
          error={null}
          signedOutAsk={{
            visible: true,
            dayPossessive: "today's",
            authError: null,
            onApple: jest.fn(),
            onGoogle: jest.fn(),
          }}
        />,
      );
    });
    const signInAsk = host.querySelector('[data-testid="results-sign-in-ask"]') as HTMLElement;
    expect(signInAsk.className).toContain("space-y-3");
    expect(signInAsk.className).not.toContain("h-[292px]");
    expect(signInAsk.textContent).toContain("You, over time");
    expect(host.querySelector('[data-testid="results-sign-in-profile-line"]')?.textContent).toBe(
      "Add today's answers to your profile. Free.",
    );

    await act(async () => {
      root.render(
        <SignedInStatsPanel
          isAuthenticated={false}
          authLoading={true}
          rememberedSignedIn={true}
          stats={null}
          loading={false}
          error={null}
          signedOutAsk={{
            visible: true,
            dayPossessive: "today's",
            authError: null,
            onApple: jest.fn(),
            onGoogle: jest.fn(),
          }}
        />,
      );
    });
    const rememberedLoading = host.querySelector('[data-testid="signed-in-stats-loading"]') as HTMLElement;
    expect(rememberedLoading).not.toBeNull();
    expect(rememberedLoading.className).toContain("h-[292px]");
  });

  it("explains single-day/sparse stats cleanly without hiding or fabricating numbers", async () => {
    const singleDay: GuessUserStatsResponse = {
      available: true,
      error: null,
      days_played: 1,
      current_streak: 1,
      best_streak: 1,
      best_score: 140,
      average_score: 140,
      accuracy_by_topic: {
        "Odd stuff": { hits: 3, cards: 4, earned_points: 60, max_points: 80, accuracy: 0.75 },
      },
      recent_plays: [{ day: "2025-11-15", score: 140, correct_count: 7 }],
    };

    await act(async () => {
      root.render(
        <SignedInStatsPanel
          isAuthenticated
          stats={singleDay}
          loading={false}
          error={null}
        />,
      );
    });

    expect(host.querySelector('[data-testid="stats-days-played"]')?.textContent).toBe("You, over 1 day");
    expect(host.querySelector('[data-testid="stats-current-streak"]')?.textContent).toBe("1-day streak");
    expect(host.querySelector('[data-testid="stats-sparse-note"]')?.textContent).toContain(
      "Early read from 1 day played.",
    );
    expect(host.querySelector('[data-testid="stats-topic-Odd stuff"]')?.textContent).toContain("75% (3 of 4)");
  });

  it("renders Pure Luck topic lead, all-player comparisons, slider bias, friend record, and Today percentile (#15642 Slice 5)", async () => {
    const todayRank = formatTodayRankLabel(
      {
        source: "players",
        sample_count: 100,
        player_count: 100,
        player_threshold: 10,
        random_games_count: 10000,
        random_counts: {},
        player_counts: { "50": 50, "80": 45, "131": 4, "140": 1 },
      },
      131,
      null,
    );
    expect(todayRank).toBe("Top 5%");

    const fullSlice5: GuessUserStatsResponse = {
      available: true,
      error: null,
      days_played: 12,
      current_streak: 5,
      best_streak: 5,
      best_score: 131,
      average_score: 93,
      accuracy_by_topic: {
        Sports: { hits: 17, cards: 25, earned_points: 200, max_points: 500, accuracy: 0.68, all_accuracy: 0.51, all_cards: 500 },
        "Odd stuff": { hits: 13, cards: 25, earned_points: 150, max_points: 500, accuracy: 0.52, all_accuracy: 0.49, all_cards: 400 },
        Stars: { hits: 10, cards: 24, earned_points: 110, max_points: 480, accuracy: 0.41, all_accuracy: 0.5, all_cards: 420 },
      },
      recent_plays: [],
      pure_luck_lead: { topic: "Sports", beat_days: 10, total_days: 12 },
      slider_bias: { topic: "Stars", mean_points: 9.1, rounded_points: 9, direction: "high", cards: 12 },
      friend_record: { nickname: "Sam", wins: 3, games: 4 },
    };

    await act(async () => {
      root.render(
        <SignedInStatsPanel
          isAuthenticated
          stats={fullSlice5}
          loading={false}
          error={null}
          todayRankLabel={todayRank}
        />,
      );
    });

    expect(host.querySelector('[data-testid="stats-days-played"]')?.textContent).toBe("You, over 12 days");
    expect(host.querySelector('[data-testid="stats-current-streak"]')?.textContent).toBe("5-day streak");
    expect(host.querySelector('[data-testid="stats-finding"]')?.textContent).toBe(
      "You have beaten Pure Luck on Sports 10 days out of 12.",
    );
    expect(host.querySelector('[data-testid="stats-topic-Sports"]')?.textContent).toContain("68% · all 51%");
    expect(host.querySelector('[data-testid="stats-topic-Stars"]')?.textContent).toContain("41% · all 50%");
    expect(host.querySelector('[data-testid="stats-insight-line"]')?.textContent).toBe(
      "On Stars your sliders run 9 points high. You have beaten Sam 3 games out of 4.",
    );
    expect(host.querySelector('[data-testid="stats-best-score"]')?.textContent).toBe("131");
    expect(host.querySelector('[data-testid="stats-average-score"]')?.textContent).toBe("93");
    expect(host.querySelector('[data-testid="stats-today-rank"]')?.textContent).toBe("Top 5%");
    const renderedText = host.textContent ?? "";
    expect(findBannedCopy(renderedText, ALL_COPY_BANS)).toEqual([]);
  });

  it("handles zero-day, unavailable, and failed-fetch states gracefully", async () => {
    const onRetry = jest.fn();
    await act(async () => {
      root.render(
        <SignedInStatsPanel
          isAuthenticated
          stats={null}
          loading={false}
          error="Could not load your saved stats right now."
          onRetry={onRetry}
        />,
      );
    });
    const unavailable = host.querySelector('[data-testid="signed-in-stats-unavailable"]');
    expect(unavailable?.textContent).toContain("Could not load your saved stats right now.");
    const retryBtn = host.querySelector('[data-testid="signed-in-stats-retry"]') as HTMLButtonElement;
    await act(async () => {
      retryBtn.click();
    });
    expect(onRetry).toHaveBeenCalledTimes(1);

    await act(async () => {
      root.render(
        <SignedInStatsPanel
          isAuthenticated
          stats={{
            available: true,
            error: null,
            days_played: 0,
            current_streak: 0,
            best_streak: 0,
            best_score: null,
            average_score: null,
            accuracy_by_topic: {},
            recent_plays: [],
          }}
          loading={false}
          error={null}
        />,
      );
    });
    expect(host.querySelector('[data-testid="signed-in-stats-empty"]')?.textContent).toContain(
      "Your Daily stats appear after your first finished day.",
    );

    const renderedText = host.textContent ?? "";
    expect(renderedText).not.toContain("—");
    expect(findBannedCopy(renderedText, ALL_COPY_BANS)).toEqual([]);
  });

  it("formats dates cleanly without timezone shift and sorts topics deterministically", () => {
    expect(formatStatDayLabel("2025-11-01")).toBe("Nov 1");
    expect(formatAverageScore(null)).toBe("--");
    expect(formatAverageScore(180)).toBe("180");
    expect(formatAverageScore(184.56)).toBe("185");
    expect(
      sortTopicAccuracy({
        B: { hits: 1, cards: 2, earned_points: 20, max_points: 40, accuracy: 0.5 },
        A: { hits: 2, cards: 4, earned_points: 40, max_points: 80, accuracy: 0.5 },
      }).map(([k]) => k),
    ).toEqual(["A", "B"]);
  });

  it("shows only the three topics with the most cards, renders older topic names if top-3, and holds fixed height while auth loads", async () => {
    const selected = selectTopTopicRows(
      {
        Sports: { hits: 14, cards: 20, earned_points: 200, max_points: 400, accuracy: 0.7 },
        Stars: { hits: 16, cards: 20, earned_points: 260, max_points: 400, accuracy: 0.8 },
        "Odd stuff": { hits: 9, cards: 15, earned_points: 150, max_points: 300, accuracy: 0.6 },
        News: { hits: 3, cards: 3, earned_points: 60, max_points: 60, accuracy: 1.0 },
      },
      MAX_DISPLAYED_TOPICS,
    ).map(([k]) => k);
    expect(selected).toEqual(["Stars", "Sports", "Odd stuff"]);

    await act(async () => {
      root.render(
        <SignedInStatsPanel
          isAuthenticated={false}
          authLoading
          rememberedSignedIn
          stats={null}
          loading={false}
          error={null}
        />,
      );
    });
    const authLoadingCard = host.querySelector('[data-testid="signed-in-stats-loading"]') as HTMLElement;
    expect(authLoadingCard).not.toBeNull();
    expect(authLoadingCard.className).toContain(STATS_PANEL_HEIGHT_CLASS);

    await act(async () => {
      root.render(
        <SignedInStatsPanel
          isAuthenticated
          stats={{
            available: true,
            error: null,
            days_played: 3,
            current_streak: 2,
            best_streak: 2,
            best_score: 210,
            average_score: 185,
            accuracy_by_topic: {
              Sports: { hits: 10, cards: 15, earned_points: 160, max_points: 300, accuracy: 0.6667 },
              Stars: { hits: 12, cards: 15, earned_points: 200, max_points: 300, accuracy: 0.8 },
              News: { hits: 9, cards: 10, earned_points: 140, max_points: 200, accuracy: 0.9 },
              "Odd stuff": { hits: 4, cards: 5, earned_points: 80, max_points: 100, accuracy: 0.8 },
            },
            recent_plays: [],
          }}
          loading={false}
          error={null}
        />,
      );
    });
    const rows = Array.from(host.querySelectorAll('[data-testid^="stats-topic-"]')).map((el) =>
      el.getAttribute("data-testid"),
    );
    expect(rows).toEqual(["stats-topic-News", "stats-topic-Stars", "stats-topic-Sports"]);
  });

  it("places topics with fewer than 5 cards below established topics even at 100%", async () => {
    const ordered = sortTopicAccuracy({
      Weather: { hits: 1, cards: 1, earned_points: 20, max_points: 20, accuracy: 1.0 },
      Science: { hits: 4, cards: 4, earned_points: 80, max_points: 80, accuracy: 1.0 },
      Sports: { hits: 5, cards: 5, earned_points: 100, max_points: 100, accuracy: 1.0 },
      Stars: { hits: 6, cards: 10, earned_points: 120, max_points: 200, accuracy: 0.6 },
    }).map(([k]) => k);
    expect(ordered).toEqual(["Sports", "Stars", "Science", "Weather"]);

    await act(async () => {
      root.render(
        <SignedInStatsPanel
          isAuthenticated
          stats={{
            available: true,
            error: null,
            days_played: 3,
            current_streak: 2,
            best_streak: 2,
            best_score: 210,
            average_score: 185,
            accuracy_by_topic: {
              "Odd stuff": { hits: 1, cards: 1, earned_points: 20, max_points: 20, accuracy: 1.0 },
              Sports: { hits: 6, cards: 10, earned_points: 120, max_points: 200, accuracy: 0.6 },
            },
            recent_plays: [],
          }}
          loading={false}
          error={null}
        />,
      );
    });
    const rows = Array.from(host.querySelectorAll('[data-testid^="stats-topic-"]')).map((el) =>
      el.getAttribute("data-testid"),
    );
    expect(rows).toEqual(["stats-topic-Sports", "stats-topic-Odd stuff"]);
  });

  it("clamps the longest insight line (12-letter nickname, two-word topic, two-digit counts) to two lines", async () => {
    await act(async () => {
      root.render(
        <SignedInStatsPanel
          isAuthenticated
          stats={{
            available: true,
            error: null,
            days_played: 24,
            current_streak: 8,
            best_streak: 12,
            best_score: 245,
            average_score: 192,
            accuracy_by_topic: {
              "World Leaders": { hits: 32, cards: 48, earned_points: 600, max_points: 960, accuracy: 0.6667 },
            },
            recent_plays: [],
            pure_luck_lead: { topic: "World Leaders", beat_days: 15, total_days: 24 },
            slider_bias: { topic: "World Leaders", mean_points: 14.0, rounded_points: 14, direction: "high", cards: 24 },
            friend_record: { nickname: "ChristopherX", wins: 12, games: 24 },
          }}
          loading={false}
          error={null}
        />,
      );
    });
    const insight = host.querySelector('[data-testid="stats-insight-line"]') as HTMLElement | null;
    expect(insight).not.toBeNull();
    expect(insight?.className).toContain("line-clamp-2");
    expect(insight?.textContent).toBe(
      "On World Leaders your sliders run 14 points high. You have beaten ChristopherX 12 games out of 24.",
    );
  });

  it("reports game: 'daily' when a signed-out Daily player opens Sign in and chooses a provider", async () => {
    const shownSpy = jest.spyOn(guessAnalytics, "trackGuessSignInGateShown").mockImplementation(() => {});
    const tapSpy = jest.spyOn(guessAnalytics, "trackGuessSignInGateTap").mockImplementation(() => {});
    const onApple = jest.fn();
    const onGoogle = jest.fn();
    try {
      await act(async () => {
        root.render(
          <SignedInStatsPanel
            isAuthenticated={false}
            stats={null}
            loading={false}
            error={null}
            signedOutAsk={{ visible: true, dayPossessive: "today's", onApple, onGoogle, authError: null }}
          />,
        );
      });

      const signInBtn = host.querySelector('[data-testid="results-sign-in-button"]') as HTMLButtonElement;
      await act(async () => {
        signInBtn.click();
      });
      expect(shownSpy).toHaveBeenCalledWith({ game: "daily" });

      const appleBtn = host.querySelector('[data-testid="results-sign-in-apple"]') as HTMLButtonElement;
      const googleBtn = host.querySelector('[data-testid="results-sign-in-google"]') as HTMLButtonElement;
      await act(async () => {
        appleBtn.click();
        googleBtn.click();
      });
      expect(tapSpy).toHaveBeenNthCalledWith(1, { game: "daily", action: "apple" });
      expect(tapSpy).toHaveBeenNthCalledWith(2, { game: "daily", action: "google" });
      expect(onApple).toHaveBeenCalledTimes(1);
      expect(onGoogle).toHaveBeenCalledTimes(1);
    } finally {
      shownSpy.mockRestore();
      tapSpy.mockRestore();
    }
  });
});
