import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import type { ChampionshipPathEntry, TeamFutureItem, TeamPageTeam } from "@/lib/api";
import { teamHeadline } from "@/lib/teamHeadline";
import { pickJourneyFuture } from "@/lib/teamSeasonJourney";
import { seasonFuturesRows } from "@/lib/teamSeasonFutures";
import { buildTeamShareCopy, teamCardCopy } from "@/lib/teamShareMeta";
import { TeamFutureRow } from "@/components/TeamFutureRow";

jest.mock("next/link", () => ({
  __esModule: true,
  default: ({ children, href }: { children: React.ReactNode; href: string }) => (
    <a href={href}>{children}</a>
  ),
}));

// #11634: a baseball club that was already out led its page with
// "CHAMPIONSHIP 27%". The 27% was one of its players' price for a fielding
// award. The club's championship path was empty, the award was filed as a prop
// (tier 5), and the fallback called any tier it had no word for "Championship".
// The shape below is that payload's; the club, the people and the prices are
// made up.

const CLUB = "Harbor City Gulls";

function row(extra: Partial<TeamFutureItem>): TeamFutureItem {
  return {
    market_id: 1, outcome_id: 10, outcome_name: CLUB, market_name: "Market",
    market_tier: 5, display_tier: 5, category: "baseball", source: "kalshi",
    probability: 0.05, probability_change_24h: 0.02, rank: null,
    total_outcomes: null, resolution_date: null, is_winner: false,
    ...extra,
  };
}

const FIELDING_AWARD = row({
  market_id: 501, outcome_id: 5010, outcome_name: "Milo Farrow",
  market_name: "Silver Mitt: Third Baseman", probability: 0.27,
});
const LEFTOVERS: TeamFutureItem[] = [
  FIELDING_AWARD,
  row({ market_id: 502, outcome_id: 5020, outcome_name: "Dane Whitlock", market_name: "Postseason: Strikeout Leader", probability: 0.31 }),
  row({ market_id: 503, outcome_id: 5030, market_name: "Otis Pell Next Team", probability: 0.49 }),
  row({ market_id: 504, outcome_id: 5040, market_name: "Which team will draft first?", market_tier: null, display_tier: null, probability: 0.62 }),
];

const TEAM: TeamPageTeam = {
  id: 77, slug: "harbor-city-gulls", name: CLUB, abbreviation: "HCG",
  sport_key: "baseball_mlb", sport_name: "MLB", location: null,
  primary_color: null, secondary_color: null, logo_small: null, logo_large: null,
  record: null, standings: null, season_stats: null, roster: null,
};

function shared(futures: TeamFutureItem[], championship_path: ChampionshipPathEntry[] = []) {
  const verdict = { kind: "team" as const, payload: { team: TEAM, championship_path, futures } };
  return {
    description: buildTeamShareCopy(verdict, "mlb").description,
    rows: teamCardCopy(verdict, "baseball", "mlb").rows,
  };
}

describe("a team page's top number is the team's own season (#11634)", () => {
  test("a club left with awards and props has no top number and no season journey", () => {
    expect(teamHeadline([], LEFTOVERS)).toBeNull();
    expect(pickJourneyFuture(LEFTOVERS)).toBeNull();
  });

  test("the shared link says no number either", () => {
    const { description, rows } = shared(LEFTOVERS);
    expect(rows).toEqual([]);
    expect(description).not.toMatch(/\d+%/);
    expect(description).not.toContain("Championship");
  });

  test.each([
    [1, "Championship"],
    [2, "Conference"],
    [4, "Division"],
  ])("a season market at tier %i still leads, as %s, beside dearer props", (tier, label) => {
    const season = row({
      market_id: 900 + tier, outcome_id: 9000 + tier, market_name: "Team season market",
      market_tier: tier, display_tier: tier, probability: 0.04,
    });
    const futures = [...LEFTOVERS, season];
    expect(teamHeadline([], futures)).toEqual({
      label, probability: 0.04, movement: 0.02, state: null,
    });
    expect(pickJourneyFuture(futures)?.marketId).toBe(900 + tier);
    expect(shared(futures).rows).toHaveLength(1);
  });

  // The word comes from the tier the server SHOWS the row at. A playoff
  // qualifier board is stored at tier 4 and shown at 5 (#10078), so it used to
  // read "Division 84%".
  test.each([3, 5])("a row stored at 4 but shown at %i is not a division title", (shown) => {
    const futures = [row({
      market_name: "Playoff Qualifiers", market_tier: 4, display_tier: shown, probability: 0.84,
    })];
    expect(teamHeadline([], futures)).toBeNull();
    expect(pickJourneyFuture(futures)).toBeNull();
  });

  test("a payload with no shown tier falls back to the stored one", () => {
    const { display_tier: _shown, ...stored } = row({ market_tier: 4, probability: 0.3 });
    expect(teamHeadline([], [stored])?.label).toBe("Division");
    expect(teamHeadline([], [{ ...stored, market_tier: 5 }])).toBeNull();
  });

  test("the path's own number stays, and the journey never charts an award under it", () => {
    const path: ChampionshipPathEntry[] = [{
      tier: 1, label: "Championship", market_name: "World Title", market_id: 999,
      probability: 0.12, rank: 4, movement: null,
    }];
    expect(teamHeadline(path, LEFTOVERS)).toMatchObject({ label: "Championship", probability: 0.12 });
    // The path's market is not in this page's futures list, so nothing here is
    // the line the hero's number is about.
    expect(pickJourneyFuture(LEFTOVERS, path)).toBeNull();
  });

  test("the award keeps its place, its own name and its price in Season Futures", () => {
    expect(seasonFuturesRows(LEFTOVERS, [])).toContain(FIELDING_AWARD);
    const html = renderToStaticMarkup(<TeamFutureRow item={FIELDING_AWARD} />);
    expect(html).toContain('href="/futures/501"');
    expect(html).toContain("Silver Mitt: Third Baseman");
    expect(html).toContain("27%");
    expect(html).not.toContain("Championship");
  });
});
