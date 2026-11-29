import {
  buildMarketSection,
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
  });

  it("places team stat lines and D/ST rows under Team Lines and never under Player Props in Additional Markets", () => {
    const section = buildMarketSection([
      {
        market_name: "Michigan vs Ohio St.: Team Receiving Touchdowns",
        outcome_name: "Michigan: Receiving Touchdowns O/U 1.5",
        probability: 0.44,
        source: "kalshi",
        _market_id: 201,
      },
      {
        market_name: "Michigan vs Ohio St.: Team Receiving Yards",
        outcome_name: "Ohio St.: Receiving Yards O/U 225.5",
        probability: 0.51,
        source: "kalshi",
        _market_id: 202,
      },
      {
        market_name: "Michigan vs Ohio St.: Team Rushing Yards",
        outcome_name: "Michigan: Rushing Yards O/U 165.5",
        probability: 0.47,
        source: "kalshi",
        _market_id: 203,
      },
      {
        market_name: "New Orleans vs Cincinnati: Team Field Goals",
        outcome_name: "New Orleans: Field Goals O/U 1.5",
        probability: 0.55,
        source: "kalshi",
        _market_id: 204,
      },
      {
        market_name: "New Orleans at Cincinnati: Defense/ST",
        outcome_name: "NO Saints D/ST: Fantasy Points O/U 5.5",
        probability: 0.46,
        source: "kalshi",
        _market_id: 205,
      },
      {
        market_name: "New Orleans at Cincinnati: Defense/ST Touchdowns",
        outcome_name: "CIN Bengals D/ST: Touchdowns O/U 0.5",
        probability: 0.14,
        source: "kalshi",
        _market_id: 206,
      },
    ]);

    const categoryTitles = section.categories.map((c) => c.title);
    expect(categoryTitles).toContain(TEAM_LINES_CATEGORY);
    expect(categoryTitles).not.toContain(PLAYER_PROPS_CATEGORY);

    const teamLinesCategory = section.categories.find((c) => c.title === TEAM_LINES_CATEGORY);
    expect(teamLinesCategory).toBeDefined();
    expect(teamLinesCategory!.cards.length).toBeGreaterThanOrEqual(4);
  });
});
