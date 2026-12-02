// #14234: League page and team page finished rows show the server's pregame
// chance beside the final score, and render the score alone when absent
// (never inventing a number or falling back to opening_odds under Ruling 199).

import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import type { LeagueGameBrief, TeamGameBrief } from "../lib/api";
import { leagueGameToEvent } from "../lib/leagueCards";
import LeagueGameRail from "../components/LeagueGameRail";
import { RecentGameCard } from "../components/TeamGameCards";

jest.mock("next/link", () => ({
  __esModule: true,
  default: ({ href, children }: { href: string; children: React.ReactNode }) => (
    <a href={href}>{children}</a>
  ),
}));

jest.mock("../hooks", () => ({
  __esModule: true,
  useAnalytics: () => ({ trackEventCardClick: jest.fn() }),
}));

beforeAll(() => {
  jest.useFakeTimers({ now: new Date("2026-12-02T12:00:00Z") });
});

afterAll(() => {
  jest.useRealTimers();
});

function makeLeagueResult(over: Partial<LeagueGameBrief> = {}): LeagueGameBrief {
  return {
    id: 15356451,
    home_team: "Dallas Mavericks",
    away_team: "Boston Celtics",
    commence_time: "2026-12-01T01:30:00+00:00",
    completed_at: "2026-12-01T04:05:00+00:00",
    status: "completed",
    home_score: 101,
    away_score: 125,
    home_win_probability: 0.0,
    sport: "basketball_nba",
    ...over,
  } as LeagueGameBrief;
}

function makeTeamResult(over: Partial<TeamGameBrief> = {}): TeamGameBrief {
  return {
    id: 15356451,
    home_team: "Dallas Mavericks",
    away_team: "Boston Celtics",
    home_score: 101,
    away_score: 125,
    status: "completed",
    commence_time: "2026-12-01T01:30:00+00:00",
    completed_at: "2026-12-01T04:05:00+00:00",
    sport_key: "basketball_nba",
    is_home: false,
    opponent: "Dallas Mavericks",
    win_probability: 1.0,
    pregame_win_probability: 0.58,
    ...over,
  } as TeamGameBrief;
}

describe("#14234: league page and team page finished pregame chances", () => {
  test("leagueGameToEvent forwards prematch_odds verbatim when present", () => {
    const mapped = leagueGameToEvent(
      makeLeagueResult({
        prematch_odds: {
          home_probability: 0.42,
          away_probability: 0.58,
          home_rendered_percent: 42,
          away_rendered_percent: 58,
          source: "kalshi",
        },
      }),
    );
    expect(mapped.prematch_odds?.away_rendered_percent).toBe(58);
    expect(mapped.prematch_odds?.home_rendered_percent).toBe(42);
  });

  test("league Recent Results renders Pregame 58% / 42% beside Final score when prematch_odds is present", () => {
    const html = renderToStaticMarkup(
      <LeagueGameRail
        title="Recent Results"
        settled
        games={[
          makeLeagueResult({
            prematch_odds: {
              home_probability: 0.42,
              away_probability: 0.58,
              home_rendered_percent: 42,
              away_rendered_percent: 58,
              source: "kalshi",
            },
          }),
        ]}
      />,
    );
    expect(html).toContain("Pregame");
    expect(html).toContain("Final");
    expect(html).toContain("58%");
    expect(html).toContain("42%");
    expect(html).toContain("125");
    expect(html).toContain("101");
  });

  test("league Recent Results renders score alone when prematch_odds is absent even if opening_odds is present (Ruling 199)", () => {
    const html = renderToStaticMarkup(
      <LeagueGameRail
        title="Recent Results"
        settled
        games={[
          makeLeagueResult({
            opening_odds: { home_probability: 0.43, away_probability: 0.57 },
            prematch_odds: undefined,
          }),
        ]}
      />,
    );
    expect(html).toContain("Final");
    expect(html).toContain("125");
    expect(html).toContain("101");
    expect(html).not.toContain("Pregame");
    expect(html).not.toContain("57%");
    expect(html).not.toContain("43%");
    expect(html).not.toContain("%");
  });

  test("team RecentGameCard renders Pregame 58% / 42% beside Final score when pregame_win_probability is present", () => {
    const html = renderToStaticMarkup(
      <RecentGameCard
        game={makeTeamResult({ pregame_win_probability: 0.58 })}
      />,
    );
    expect(html).toContain("Pregame");
    expect(html).toContain("Final");
    expect(html).toContain("58%");
    expect(html).toContain("42%");
    expect(html).toContain("125");
    expect(html).toContain("101");
  });

  test("team RecentGameCard renders score alone when pregame_win_probability is missing", () => {
    const html = renderToStaticMarkup(
      <RecentGameCard
        game={makeTeamResult({ pregame_win_probability: null })}
      />,
    );
    expect(html).toContain("Final");
    expect(html).toContain("125");
    expect(html).toContain("101");
    expect(html).not.toContain("Pregame");
    expect(html).not.toContain("%");
  });
});
