import {
  buildMarketSection,
  categorizeMarketName,
  FALLBACK_CATEGORY,
  PLAYER_PROPS_CATEGORY,
  TEAM_LINES_CATEGORY,
} from "@/lib/otherMarketGroups";
import { groupPlayerProps } from "@/lib/playerPropsGrouping";

describe("Item 8: team lines are not filed under Player Props", () => {
  it("excludes team stat lines and D/ST rows in other[] from groupPlayerProps while keeping real players", () => {
    const result = groupPlayerProps({
      homeTeam: "Ohio St.",
      awayTeam: "Michigan",
      playerProps: [
        {
          market_name: "New Orleans at Cincinnati: Joe Burrow Passing Yards",
          outcome_name: "Joe Burrow: 250+",
          threshold: 250,
          over_probability: 0.58,
          source: "polymarket",
        },
        {
          market_name: "Buffalo at Miami: Josh Allen Rushing Yards",
          outcome_name: "Josh Allen: 35+",
          threshold: 35,
          over_probability: 0.52,
          source: "kalshi",
        },
        {
          market_name: "Houston at Jacksonville: C.J. Stroud Rushing Yards",
          outcome_name: "C.J. Stroud: 15+",
          threshold: 15,
          over_probability: 0.49,
          source: "kalshi",
        },
      ],
      other: [
        {
          market_name: "Michigan vs Ohio St.: Team Receiving Touchdowns",
          outcome_name: "Michigan: Receiving Touchdowns O/U 1.5",
          probability: 0.44,
          source: "kalshi",
        },
        {
          market_name: "Michigan vs Ohio St.: Team Receiving Yards",
          outcome_name: "Ohio St.: Receiving Yards O/U 225.5",
          probability: 0.51,
          source: "kalshi",
        },
        {
          market_name: "Michigan vs Ohio St.: Team Rushing Yards",
          outcome_name: "Michigan: Rushing Yards O/U 165.5",
          probability: 0.47,
          source: "kalshi",
        },
        {
          market_name: "New Orleans vs Cincinnati: Team Field Goals",
          outcome_name: "New Orleans: Field Goals O/U 1.5",
          probability: 0.55,
          source: "kalshi",
        },
        {
          market_name: "New Orleans at Cincinnati: Defense/ST",
          outcome_name: "NO Saints D/ST: Fantasy Points O/U 5.5",
          probability: 0.46,
          source: "kalshi",
        },
        {
          market_name: "New Orleans at Cincinnati: Defense/ST Touchdowns",
          outcome_name: "CIN Bengals D/ST: Touchdowns O/U 0.5",
          probability: 0.14,
          source: "kalshi",
        },
      ],
    });

    const subjects = result.players.map((p) => p.name);
    expect(subjects).toHaveLength(3);
    expect(subjects).toEqual(expect.arrayContaining(["Joe Burrow", "Josh Allen", "C.J. Stroud"]));

    const otherOnly = groupPlayerProps({
      homeTeam: "New Orleans Saints",
      awayTeam: "Cincinnati Bengals",
      playerProps: [],
      other: [
        {
          market_name: "New Orleans vs Cincinnati: Team Field Goals",
          outcome_name: "Cincinnati: Field Goals O/U 1.5",
          probability: 0.53,
          source: "kalshi",
        },
        {
          market_name: "New Orleans at Cincinnati: Defense/ST",
          outcome_name: "NO Saints D/ST: Fantasy Points O/U 5.5",
          probability: 0.46,
          source: "kalshi",
        },
        {
          market_name: "New Orleans at Cincinnati: Defense/ST Touchdowns",
          outcome_name: "CIN Bengals D/ST: Touchdowns O/U 0.5",
          probability: 0.14,
          source: "kalshi",
        },
      ],
    });
    expect(otherOnly.players).toEqual([]);

    // Real 15176004 wire rows in other[] must also be blocked by readOtherRow guard.
    const realOtherOnly = groupPlayerProps({
      homeTeam: "New Orleans Saints",
      awayTeam: "Cincinnati Bengals",
      playerProps: [
        {
          market_name: "New Orleans vs Cincinnati: Fantasy Points",
          outcome_name: "Joe Burrow: Over 23.6",
          threshold: 23.6,
          over_probability: 0.52,
          source: "kalshi",
        },
      ],
      other: [
        {
          market_name: "New Orleans vs Cincinnati: Team Field Goals",
          outcome_name: "Cincinnati: 1+",
          probability: 0.68,
          source: "kalshi",
        },
        {
          market_name: "New Orleans Saints vs Cincinnati Bengals: Touchdowns",
          outcome_name: "CIN Bengals D/ST: 1+",
          probability: 0.22,
          source: "kalshi",
        },
        {
          market_name: "New Orleans vs Cincinnati: Fantasy Points",
          outcome_name: "NO Saints D/ST: Over 3.7",
          probability: 0.505,
          source: "kalshi",
        },
        {
          market_name: "New Orleans vs Cincinnati: Fantasy Points",
          outcome_name: "CIN Bengals D/ST: Over 8.4",
          probability: 0.395,
          source: "kalshi",
        },
      ],
    });
    expect(realOtherOnly.players.map((p) => p.name)).toEqual(["Joe Burrow"]);
  });

  it("places real 15176004 team/D/ST stat lines under Team Lines (preserving Fantasy Points & keeping 1st TD D/ST with players)", () => {
    const section = buildMarketSection(
      [
        {
          market_name: "New Orleans vs Cincinnati: Team Field Goals",
          outcome_name: "Cincinnati: 1+",
          probability: 0.72,
          source: "kalshi",
          _market_id: 73016699,
        },
        {
          market_name: "New Orleans vs Cincinnati: Team Field Goals",
          outcome_name: "Cincinnati: 2+",
          probability: 0.44,
          source: "kalshi",
          _market_id: 73016699,
        },
        {
          market_name: "New Orleans Saints vs Cincinnati Bengals: Touchdowns",
          outcome_name: "CIN Bengals D/ST: 1+",
          probability: 0.22,
          source: "kalshi",
          _market_id: 72293918,
        },
        {
          market_name: "New Orleans Saints vs Cincinnati Bengals: Touchdowns",
          outcome_name: "NO Saints D/ST: 1+",
          probability: 0.16,
          source: "kalshi",
          _market_id: 72293918,
        },
        {
          market_name: "New Orleans vs Cincinnati: Fantasy Points",
          outcome_name: "NO Saints D/ST: Over 3.7",
          probability: 0.505,
          source: "kalshi",
          _market_id: 72895477,
        },
        {
          market_name: "New Orleans vs Cincinnati: Fantasy Points",
          outcome_name: "CIN Bengals D/ST: Over 8.4",
          probability: 0.395,
          source: "kalshi",
          _market_id: 72895477,
        },
        {
          market_name: "New Orleans vs Cincinnati: D/ST Touchdown",
          outcome_name: "D/ST touchdown",
          probability: 0.225,
          source: "kalshi",
          _market_id: 72895422,
        },
        {
          market_name: "New Orleans vs Cincinnati: 1st Touchdown",
          outcome_name: "Ja'Marr Chase",
          probability: 0.155,
          source: "kalshi",
          _market_id: 72293906,
        },
        {
          market_name: "New Orleans vs Cincinnati: 1st Touchdown",
          outcome_name: "Chase Brown",
          probability: 0.145,
          source: "kalshi",
          _market_id: 72293906,
        },
        {
          market_name: "New Orleans vs Cincinnati: 1st Touchdown",
          outcome_name: "CIN Bengals D/ST",
          probability: 0.03,
          source: "kalshi",
          _market_id: 72293906,
        },
        {
          market_name: "New Orleans vs Cincinnati: 1st Touchdown",
          outcome_name: "NO Saints D/ST",
          probability: 0.02,
          source: "kalshi",
          _market_id: 72293906,
        },
        {
          market_name: "New Orleans vs Cincinnati: Team Total",
          outcome_name: "Cincinnati: 21+",
          probability: 0.56,
          source: "kalshi",
          _market_id: 72109296,
        },
      ],
      {
        homeTeam: "New Orleans Saints",
        awayTeam: "Cincinnati Bengals",
      },
    );

    expect(section.withheld).toBe(0);
    expect(section.renderedOutcomes).toBe(12);

    const categoryTitles = section.categories.map((c) => c.title);
    expect(categoryTitles).toContain(TEAM_LINES_CATEGORY);
    expect(categoryTitles).toContain(FALLBACK_CATEGORY);
    expect(categoryTitles).not.toContain(PLAYER_PROPS_CATEGORY);

    expect(categorizeMarketName("New Orleans vs Cincinnati: Team Total").category).not.toBe(
      TEAM_LINES_CATEGORY,
    );
    expect(categorizeMarketName("Bengals Team Total: O/U 16.5").category).not.toBe(
      TEAM_LINES_CATEGORY,
    );

    const teamLines = section.categories.find((c) => c.title === TEAM_LINES_CATEGORY)!;
    const teamCardTitles = teamLines.cards.map((c) => c.title ?? c.name);
    expect(teamCardTitles).toEqual([
      "Team Field Goals",
      "Touchdowns",
      "Fantasy Points",
      "D/ST Touchdown",
    ]);

    const fantasyCard = teamLines.cards.find((c) => (c.title ?? c.name) === "Fantasy Points")!;
    expect(fantasyCard.outcomes.map((o) => o.label)).toEqual([
      "NO Saints D/ST: Over 3.7",
      "CIN Bengals D/ST: Over 8.4",
    ]);

    const otherMarkets = section.categories.find((c) => c.title === FALLBACK_CATEGORY)!;
    const firstTdCards = otherMarkets.cards.filter((c) => (c.title ?? c.name) === "1st Touchdown");
    expect(firstTdCards).toHaveLength(1);
    expect(firstTdCards[0].outcomes.map((o) => o.label)).toEqual([
      "Ja'Marr Chase",
      "Chase Brown",
      "CIN Bengals D/ST",
      "NO Saints D/ST",
    ]);
    expect(otherMarkets.cards.map((c) => c.title ?? c.name)).toContain("Team Total");
    expect(teamCardTitles).not.toContain("1st Touchdown");
    expect(teamCardTitles).not.toContain("Team Total");
  });

  it("does not run parsePropLabel on moved team or D/ST stat lines carrying O/U thresholds", () => {
    const section = buildMarketSection([
      {
        market_name: "New Orleans vs Cincinnati: Team Field Goals",
        outcome_name: "Cincinnati: Field Goals O/U 1.5",
        probability: 0.55,
        source: "kalshi",
        _market_id: 204,
      },
      {
        market_name: "New Orleans vs Cincinnati: Fantasy Points",
        outcome_name: "NO Saints D/ST: Fantasy Points O/U 5.5",
        probability: 0.46,
        source: "kalshi",
        _market_id: 205,
      },
      {
        market_name: "New Orleans vs Cincinnati: D/ST Touchdown",
        outcome_name: "CIN Bengals D/ST: Touchdowns O/U 0.5",
        probability: 0.14,
        source: "kalshi",
        _market_id: 206,
      },
      {
        market_name: "New Orleans vs Cincinnati: Team Rushing Yards",
        outcome_name: "Cincinnati: Rushing Yards O/U 165.5",
        probability: 0.47,
        source: "kalshi",
        _market_id: 207,
      },
    ]);

    expect(section.categories.map((c) => c.title)).toEqual([TEAM_LINES_CATEGORY]);
    expect(section.categories[0].cards.map((c) => c.title ?? c.name)).toEqual([
      "New Orleans vs Cincinnati: Team Field Goals",
      "New Orleans vs Cincinnati: Fantasy Points",
      "New Orleans vs Cincinnati: D/ST Touchdown",
      "New Orleans vs Cincinnati: Team Rushing Yards",
    ]);
  });
});
