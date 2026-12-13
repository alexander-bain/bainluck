/**
 * #15366 Row 2 — "All N props" heading counts the props the list draws,
 * not the raw rows in `gameMarkets.player_props`.
 *
 * A binary Over/Under market emits two rows in `player_props` (Over and
 * inverted Under) so the favoured-side summary and divergence rail stay paired,
 * while the dashboard folds both sides onto a single rung. The heading must
 * equal the number of rungs emitted for that input.
 */

import fs from "fs";
import path from "path";

import {
  countDrawnPlayerPropRungs,
  countDrawnPlayerProps,
  groupPlayerProps,
  groupPlayerPropsWithCoverage,
  type PlayerPropRow,
} from "../lib/playerPropsGrouping";
import { countOf } from "../lib/plural";

const HOME_TEAM = "Boston Celtics";
const AWAY_TEAM = "New York Knicks";

function twoSidedProp(
  player: string,
  stat: string,
  threshold: number,
  overProb: number,
  team: "home" | "away" = "home",
): PlayerPropRow[] {
  const marketName = `${player}: ${stat} O/U ${threshold}`;
  return [
    {
      market_name: marketName,
      outcome_name: "Over",
      threshold,
      over_probability: overProb,
      source: "polymarket",
      player_team: team,
      _inverted: false,
    },
    {
      market_name: marketName,
      outcome_name: "Under",
      threshold,
      over_probability: overProb,
      source: "polymarket",
      player_team: team,
      _inverted: true,
    },
  ];
}

describe("#15366 Row 2: All N props heading counts drawn rungs", () => {
  it('heads a reply with seven two-sided props (14 rows) as "All 7 props" and matches fold rungs', () => {
    const playerProps: PlayerPropRow[] = [
      ...twoSidedProp("Maya Vance", "Points", 22.5, 0.54, "home"),
      ...twoSidedProp("Maya Vance", "Assists", 6.5, 0.48, "home"),
      ...twoSidedProp("Devon Cruz", "Points", 18.5, 0.42, "home"),
      ...twoSidedProp("Devon Cruz", "Rebounds", 7.5, 0.61, "home"),
      ...twoSidedProp("Owen Park", "Points", 25.5, 0.51, "away"),
      ...twoSidedProp("Owen Park", "Assists", 8.5, 0.39, "away"),
      ...twoSidedProp("Nia Brooks", "Rebounds", 9.5, 0.47, "away"),
    ];
    expect(playerProps).toHaveLength(14);

    const input = {
      playerProps,
      other: [],
      homeTeam: HOME_TEAM,
      awayTeam: AWAY_TEAM,
      boxScorePlayers: null,
    };

    const grouped = groupPlayerPropsWithCoverage(input);
    const drawn = countDrawnPlayerProps(input);

    expect(drawn).toBe(7);
    expect(drawn).toBe(countDrawnPlayerPropRungs(grouped.players));
    expect(drawn).toBe(grouped.representedScriptKeys.size / 2);
    expect(`All ${countOf(drawn, "prop", "props")}`).toBe("All 7 props");
  });

  it("counts an Under-only prop once", () => {
    const playerProps: PlayerPropRow[] = [
      {
        market_name: "Maya Vance: Points O/U 22.5",
        outcome_name: "Under",
        threshold: 22.5,
        over_probability: 0.36,
        source: "polymarket",
        player_team: "home",
        _inverted: true,
      },
    ];

    const drawn = countDrawnPlayerProps({
      playerProps,
      other: [],
      homeTeam: HOME_TEAM,
      awayTeam: AWAY_TEAM,
      boxScorePlayers: null,
    });

    expect(drawn).toBe(1);
    expect(`All ${countOf(drawn, "prop", "props")}`).toBe("All 1 prop");
  });

  it("counts all rungs of a ladder (3+ thresholds) and one rung for a 1-2 threshold line", () => {
    const ladderAndLine: PlayerPropRow[] = [
      ...twoSidedProp("Maya Vance", "Points", 19.5, 0.65, "home"),
      ...twoSidedProp("Maya Vance", "Points", 24.5, 0.42, "home"),
      ...twoSidedProp("Maya Vance", "Points", 29.5, 0.19, "home"),
      ...twoSidedProp("Devon Cruz", "Points", 17.5, 0.52, "away"),
      ...twoSidedProp("Devon Cruz", "Points", 21.5, 0.31, "away"),
    ];

    const input = {
      playerProps: ladderAndLine,
      other: [],
      homeTeam: HOME_TEAM,
      awayTeam: AWAY_TEAM,
      boxScorePlayers: null,
    };

    const grouped = groupPlayerProps(input);
    const drawn = countDrawnPlayerProps(input);

    // 3 rungs in Maya Vance's ladder + 1 displayed rung for Devon Cruz's 2-threshold line = 4
    expect(drawn).toBe(4);
    expect(drawn).toBe(countDrawnPlayerPropRungs(grouped.players));
  });

  it("wires event page heading to countDrawnPlayerProps instead of gameMarkets.player_props.length", () => {
    const pageSrc = fs.readFileSync(
      path.join(__dirname, "../app/events/[id]/page.tsx"),
      "utf8",
    );
    expect(pageSrc).toContain("countDrawnPlayerProps(");
    expect(pageSrc).not.toContain('All {countOf(gameMarkets.player_props.length, "prop", "props")}');
  });
});
