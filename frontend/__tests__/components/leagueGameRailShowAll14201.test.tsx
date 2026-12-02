/** @jest-environment jsdom */
// #14201 Call 79: Upcoming league rail shows the first 8 games and a "Show all N"
// button that opens the rest in place, leaving all analytics hooks untouched.

import React, { act } from "react";
import { createRoot } from "react-dom/client";
import fs from "fs";
import path from "path";
import type { LeagueGameBrief } from "../../lib/api";

jest.mock("next/link", () => ({
  __esModule: true,
  default: ({ href, children }: { href: string; children: React.ReactNode }) => (
    <a href={href}>{children}</a>
  ),
}));

jest.mock("../../hooks", () => ({
  __esModule: true,
  useAnalytics: () => ({ trackEventCardClick: jest.fn() }),
}));

import LeagueGameRail from "../../components/LeagueGameRail";

(
  globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }
).IS_REACT_ACT_ENVIRONMENT = true;

function makeUpcomingGames(count: number, settled = false): LeagueGameBrief[] {
  return Array.from({ length: count }, (_, idx) => {
    const num = idx + 1;
    return {
      id: 9000 + num,
      home_team: `Home Team ${num}`,
      away_team: `Away Team ${num}`,
      commence_time: `2030-08-${String((idx % 28) + 1).padStart(2, "0")}T23:00:00+00:00`,
      status: settled ? "completed" : "scheduled",
      home_score: settled ? 102 : null,
      away_score: settled ? 98 : null,
      home_win_probability: 0.6,
      sport: "basketball_nba",
    } as LeagueGameBrief;
  });
}

describe("LeagueGameRail — #14201 Call 79 (8 visible + Show all N)", () => {
  let host: HTMLDivElement;
  let root: ReturnType<typeof createRoot>;

  beforeEach(() => {
    host = document.createElement("div");
    document.body.append(host);
    root = createRoot(host);
  });

  afterEach(() => {
    act(() => root.unmount());
    host.remove();
  });

  test("with 24 upcoming games, renders 8 cards + 'Show all 24', then all 24 in place after click", () => {
    const games = makeUpcomingGames(24);
    act(() => {
      root.render(
        React.createElement(LeagueGameRail, {
          title: "Upcoming Games",
          games,
        }),
      );
    });

    const initialCards = host.querySelectorAll('a[href^="/events/"]');
    expect(initialCards).toHaveLength(8);
    expect(host.textContent).toContain("Home Team 8");
    expect(host.textContent).not.toContain("Home Team 9");

    const showAllBtn = host.querySelector(
      'button[data-testid="league-rail-show-all"]',
    ) as HTMLButtonElement | null;
    expect(showAllBtn).not.toBeNull();
    expect(showAllBtn?.textContent?.trim()).toBe("Show all 24");

    act(() => {
      showAllBtn!.click();
    });

    const expandedCards = host.querySelectorAll('a[href^="/events/"]');
    expect(expandedCards).toHaveLength(24);
    expect(host.textContent).toContain("Home Team 9");
    expect(host.textContent).toContain("Home Team 24");
    expect(
      host.querySelector('button[data-testid="league-rail-show-all"]'),
    ).toBeNull();
    expect(host.textContent).not.toContain("Show fewer");
  });

  test("with 8 upcoming games, renders all 8 with no Show all button", () => {
    act(() => {
      root.render(
        React.createElement(LeagueGameRail, {
          title: "Upcoming Games",
          games: makeUpcomingGames(8),
        }),
      );
    });

    expect(host.querySelectorAll('a[href^="/events/"]')).toHaveLength(8);
    expect(
      host.querySelector('button[data-testid="league-rail-show-all"]'),
    ).toBeNull();
  });

  test("settled rail renders all cards with no Show all cap", () => {
    act(() => {
      root.render(
        React.createElement(LeagueGameRail, {
          title: "Recent Results",
          games: makeUpcomingGames(12, true),
          settled: true,
        }),
      );
    });

    expect(host.querySelectorAll('a[href^="/events/"]')).toHaveLength(12);
    expect(
      host.querySelector('button[data-testid="league-rail-show-all"]'),
    ).toBeNull();
  });

  test("sport/[sport]/[league]/page.tsx keeps all three GA4 analytics hooks", () => {
    const pageSrc = fs.readFileSync(
      path.join(
        __dirname,
        "../../app/sport/[sport]/[league]/page.tsx",
      ),
      "utf8",
    );
    expect(pageSrc).toContain("usePageTracking(");
    expect(pageSrc).toContain("useScrollDepth(");
    expect(pageSrc).toContain("useEngagementTime(");
  });
});
