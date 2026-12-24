/** @jest-environment jsdom */
/**
 * #11492 — A TEAM NAME ON A CHAMPIONSHIP GRID OPENS THAT TEAM'S PAGE.
 *
 * ═══ WHAT WAS WRONG ═══
 *
 * `TournamentProgressionTable` draws a row's name through `TeamNameLink`, which
 * builds the address from a SPORT KEY (`baseball_mlb`). Neither page that shows
 * a championship grid handed it one:
 *
 *     /playoffs/[sport]         the grid's slug           "mlb"
 *     /sport/[sport]/[league]   the grid's display name   "MLB Playoffs 2026"
 *
 * `buildTeamPageUrl` can read neither, so on all 13 team grids every name came
 * out as plain text that still underlined under a finger. It looked like a
 * link and went nowhere, while the team page it should have opened was there
 * all along.
 *
 * ═══ WHAT THIS GUARDS ═══
 *
 * Both pages are rendered for real and the assertions read the ADDRESS that
 * ends up in the row. A page that stops asking for the sport key fails here
 * even when the lookup itself is still right, which is the half a test of the
 * lookup alone cannot see.
 *
 * The addresses are written out, not rebuilt with `buildTeamPageUrl`: the
 * point is that they are the ones the team route answers to. Five of the 13
 * are not what the slug would suggest (`la-liga` lives at
 * `/sport/soccer/laliga`, `champions-league` at `/sport/soccer/ucl`, and the
 * three college grids at `ncaab`, `wncaab` and `ncaaf`).
 *
 * The other direction is guarded too. A name with no team page (a golfer, a
 * row on a table that knows no sport key) stays plain text and no longer
 * underlines, so nothing on the grid looks tappable unless it is.
 */

import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";

import NBA_PRODUCTION from "./fixtures/uxp175_playoffs_nba_control.json";
import LA_LIGA_PRODUCTION from "./fixtures/uxp173_playoffs_laliga_after.json";
import NCAAB_PRODUCTION from "./fixtures/uxp176_playoffs_ncaab_control.json";

let mockGridPayload: unknown;
let mockParams: Record<string, string> = {};

jest.mock("swr", () => ({
  __esModule: true,
  // The playoffs page holds two SWR reads: the grid, and a golf-only schedule.
  // Only the grid resolves.
  default: (key: unknown) => ({
    data: Array.isArray(key) && key[0] === "championship-grid" ? mockGridPayload : undefined,
    error: undefined,
    isLoading: false,
    mutate: () => undefined,
  }),
}));

jest.mock("next/navigation", () => ({
  __esModule: true,
  useRouter: () => ({ push: () => {}, replace: () => {}, prefetch: () => {} }),
  usePathname: () => "/",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => mockParams,
}));

jest.mock("next/dynamic", () => ({
  __esModule: true,
  default: () =>
    function MockDynamic() {
      return null;
    },
}));

jest.mock("next/link", () => ({
  __esModule: true,
  default: ({
    href,
    children,
    ...rest
  }: {
    href: string;
    children: React.ReactNode;
  }) => (
    <a href={href} {...rest}>
      {children}
    </a>
  ),
}));

jest.mock("@/components/Analytics", () => ({
  __esModule: true,
  useAnalyticsContext: () => ({ track: () => {} }),
}));

jest.mock("@/hooks", () => ({
  __esModule: true,
  usePageTracking: () => undefined,
  useScrollDepth: () => undefined,
  useEngagementTime: () => undefined,
  useAnalytics: () => ({
    track: () => {},
    trackEventCardClick: () => {},
    trackFuturesCardClick: () => {},
  }),
}));

jest.mock("@/hooks/useLeaguePriceStream", () => ({
  __esModule: true,
  useLeaguePriceStream: () => ({ sections: {}, upcomingGames: [] }),
}));

jest.mock("@/lib/api", () => ({
  ...jest.requireActual("@/lib/api"),
  fetchSportHierarchyDetail: jest.fn(),
  fetchChampionshipGrid: jest.fn(),
  fetchLeagueMarkets: jest.fn(),
}));

import PlayoffGridPage from "@/app/playoffs/[sport]/page";
import LeagueShowcasePage from "@/app/sport/[sport]/[league]/page";
import TournamentProgressionTable from "@/components/TournamentProgressionTable";
import {
  fetchChampionshipGrid,
  fetchLeagueMarkets,
  fetchSportHierarchyDetail,
} from "@/lib/api";
import { gridSlugToSportKey, sportKeyToGridSlug } from "@/lib/gridSlug";
import { PLAYOFF_LEAGUES } from "@/lib/playoffLeagues";
import type {
  ChampionshipGridResponse,
  ChampionshipGridTeam,
  ProgressionResponse,
} from "@/lib/types";

(
  globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }
).IS_REACT_ACT_ENVIRONMENT = true;

// ---------------------------------------------------------------------------
// The 13 team grids, and where each one's team pages live.
// ---------------------------------------------------------------------------

/** grid slug -> [sport key, the team route's `/sport/<sport>/<league>`]. */
const TEAM_GRIDS: Record<string, [sportKey: string, leaguePath: string]> = {
  nba: ["basketball_nba", "/sport/basketball/nba"],
  nfl: ["americanfootball_nfl", "/sport/football/nfl"],
  mlb: ["baseball_mlb", "/sport/baseball/mlb"],
  nhl: ["icehockey_nhl", "/sport/hockey/nhl"],
  wnba: ["basketball_wnba", "/sport/basketball/wnba"],
  "ncaa-basketball": ["basketball_ncaab", "/sport/basketball/ncaab"],
  "ncaa-women-basketball": ["basketball_wncaab", "/sport/basketball/wncaab"],
  "ncaa-football": ["americanfootball_ncaaf", "/sport/football/ncaaf"],
  epl: ["soccer_epl", "/sport/soccer/epl"],
  "la-liga": ["soccer_spain_la_liga", "/sport/soccer/laliga"],
  "champions-league": ["soccer_uefa_champs_league", "/sport/soccer/ucl"],
  bundesliga: ["soccer_germany_bundesliga", "/sport/soccer/bundesliga"],
  mls: ["soccer_usa_mls", "/sport/soccer/mls"],
};

const TEAM_GRID_ROWS = Object.entries(TEAM_GRIDS).map(([slug, [sportKey, leaguePath]]) => ({
  slug,
  sportKey,
  leaguePath,
}));

// ---------------------------------------------------------------------------
// Made-up payloads. No real team, no real number.
// ---------------------------------------------------------------------------

const INVENTED_TEAM = "Harbor City Lanterns";
const INVENTED_GOLFER = "Avery Longmeadow";

function inventedRow(name: string): ChampionshipGridTeam {
  return {
    name,
    short_name: "HCL",
    team_id: 1,
    logo_url: null,
    primary_color: null,
    secondary_color: null,
    record: "10-2",
    conference: null,
    division: null,
    region: null,
    seed: null,
    cells: {
      championship: {
        merged_probability: 0.25,
        sources: [{ source: "kalshi", probability: 0.25 }],
        trend_24h: null,
        state: "live",
      },
    },
  };
}

function inventedGrid(slug: string, name: string): ChampionshipGridResponse {
  return {
    league: slug,
    name: "Made-up Cup 2020",
    season: "2020",
    columns: [{ key: "championship", label: "Champion", order: 1, sequential: false }],
    teams: [inventedRow(name)],
    grouped_teams: null,
    movers: [],
    trend_chart: { column: "championship", top: 5, timeline: [] },
    team_count: 1,
    last_updated: "2020-01-01T00:00:00+00:00",
    sources_available: ["kalshi"],
  };
}

// ---------------------------------------------------------------------------
// Reading a rendered grid the way a reader meets it: row by row.
// ---------------------------------------------------------------------------

interface GridRowName {
  /** What the name cell prints. */
  text: string;
  /** Where a tap on the name goes, or null when the name is plain text. */
  href: string | null;
  classes: string;
}

/**
 * One entry per grid row, in page order. The name is found by the phone-width
 * cap every name carries (#4261), so a link and a plain name are found the
 * same way and neither can be skipped by looking only for `<a>`.
 */
function gridRowNames(scope: ParentNode): GridRowName[] {
  return Array.from(scope.querySelectorAll("table tbody tr")).map((row) => {
    const name = row.querySelector('[class*="max-w-[104px]"]');
    if (!name) throw new Error(`A grid row has no name: ${row.textContent}`);
    return {
      text: name.textContent ?? "",
      href: name.tagName === "A" ? name.getAttribute("href") : null,
      classes: name.getAttribute("class") ?? "",
    };
  });
}

const hierarchyMock = fetchSportHierarchyDetail as jest.Mock;
const gridMock = fetchChampionshipGrid as jest.Mock;
const marketsMock = fetchLeagueMarkets as jest.Mock;

const mounted: { root: Root; host: HTMLElement }[] = [];

/** Mount for real, effects and all: the league page loads its grid in one. */
function mount(ui: React.ReactElement): HTMLElement {
  const host = document.createElement("div");
  document.body.append(host);
  const root = createRoot(host);
  mounted.push({ root, host });
  act(() => {
    root.render(ui);
  });
  return host;
}

afterEach(() => {
  for (const { root, host } of mounted.splice(0)) {
    act(() => root.unmount());
    host.remove();
  }
  hierarchyMock.mockReset();
  gridMock.mockReset();
  marketsMock.mockReset();
});

/** The shipped `/playoffs/[sport]` page, given this grid payload. */
function playoffsPage(slug: string, payload: unknown): HTMLElement {
  mockGridPayload = payload;
  return mount(<PlayoffGridPage params={{ sport: slug }} />);
}

/** The shipped `/sport/[sport]/[league]` page, once its grid has loaded. */
async function leaguePage(route: {
  sport: string;
  league: string;
  sportName: string;
  leagueName: string;
  sportKey: string;
  /** The register's grid slug. Absent for a league that has none of its own. */
  gridSlug?: string;
  grid: unknown;
}): Promise<HTMLElement> {
  mockParams = { sport: route.sport, league: route.league };
  hierarchyMock.mockResolvedValue({
    slug: route.sport,
    name: route.sportName,
    leagues: [
      {
        slug: route.league,
        name: route.leagueName,
        sport_keys: [route.sportKey],
        ...(route.gridSlug ? { grid_slug: route.gridSlug } : {}),
      },
    ],
  });
  gridMock.mockResolvedValue(route.grid);
  marketsMock.mockResolvedValue({
    sport_key: route.sportKey,
    total_markets: 0,
    sections: {},
    upcoming_games: [],
    recent_results: [],
    unreported_games: [],
  });

  const host = mount(<LeagueShowcasePage />);
  // Hierarchy first, then the grid and the markets together: let both settle.
  for (let turn = 0; turn < 25 && !host.querySelector("table"); turn += 1) {
    await act(async () => {
      await Promise.resolve();
    });
  }
  return host;
}

// ===========================================================================

describe("#11492 — the sport key a championship grid is about", () => {
  it.each(TEAM_GRID_ROWS)("$slug is $sportKey, and back", ({ slug, sportKey }) => {
    expect(gridSlugToSportKey(slug)).toBe(sportKey);
    // One table read both ways: the team page asks for this grid by the same
    // row. For the women's college grid that row is new here; the key used to
    // reach it only through the server's "wncaab" alias.
    expect(sportKeyToGridSlug(sportKey)).toBe(slug);
  });

  it("covers every team grid the site lists, so a new grid cannot ship unlinked", () => {
    // `PLAYOFF_LEAGUES` is the registry behind the grid picker. A fourteenth
    // team grid added there without a row here is this defect again, for one
    // league, and nobody would see it until a reader tapped a name.
    const listed = PLAYOFF_LEAGUES.map((l) => l.slug).filter((slug) => slug !== "golf");
    expect(listed.sort()).toEqual(Object.keys(TEAM_GRIDS).sort());
    for (const slug of listed) expect(gridSlugToSportKey(slug)).not.toBeNull();
  });

  it("says null, and never guesses, when there is no team page to open", () => {
    // Golf's rows are golfers. An unknown slug stays unknown: a guessed key
    // with an underscore in it would be turned into an address that exists
    // nowhere.
    expect(gridSlugToSportKey("golf")).toBeNull();
    expect(gridSlugToSportKey("curling")).toBeNull();
    expect(gridSlugToSportKey("MLB Playoffs 2026")).toBeNull();
    expect(gridSlugToSportKey("")).toBeNull();
    expect(gridSlugToSportKey(null)).toBeNull();
    expect(gridSlugToSportKey(undefined)).toBeNull();
    // Not a key of the table, and not something a plain object lookup may
    // answer with a function.
    expect(gridSlugToSportKey("constructor")).toBeNull();
    // A payload that is not a string must not throw and blank the page.
    expect(gridSlugToSportKey(42 as unknown as string)).toBeNull();
  });
});

describe("#11492 — /playoffs/[sport]: a team name opens the team's page", () => {
  it.each(TEAM_GRID_ROWS)(
    "$slug: a made-up team links under $leaguePath/team/",
    ({ slug, leaguePath }) => {
      const rows = gridRowNames(playoffsPage(slug, inventedGrid(slug, INVENTED_TEAM)));
      expect(rows).toEqual([
        expect.objectContaining({
          text: INVENTED_TEAM,
          href: `${leaguePath}/team/harbor-city-lanterns`,
        }),
      ]);
    },
  );

  it("NBA, split by conference: every row of every table links (production payload)", () => {
    // The grouped branch of the page. The payload is verbatim production.
    const rows = gridRowNames(playoffsPage("nba", NBA_PRODUCTION));
    expect(rows).toHaveLength(30);
    const byName = new Map(rows.map((r) => [r.text, r.href]));
    expect(byName.get("Boston Celtics")).toBe("/sport/basketball/nba/team/boston-celtics");
    expect(byName.get("Oklahoma City Thunder")).toBe(
      "/sport/basketball/nba/team/oklahoma-city-thunder",
    );
    expect(byName.get("Philadelphia 76ers")).toBe("/sport/basketball/nba/team/philadelphia-76ers");
    for (const row of rows) expect(row.href).toMatch(/^\/sport\/basketball\/nba\/team\/[a-z0-9-]+$/);
  });

  it("La Liga, one flat table: the address is the team route's `laliga`, not the slug", () => {
    // The flat branch. `la-liga` is the grid's slug and names no route: the
    // team pages live under `/sport/soccer/laliga`.
    const rows = gridRowNames(playoffsPage("la-liga", LA_LIGA_PRODUCTION));
    expect(rows).toHaveLength(20);
    const byName = new Map(rows.map((r) => [r.text, r.href]));
    expect(byName.get("Real Madrid")).toBe("/sport/soccer/laliga/team/real-madrid");
    expect(byName.get("Atletico Madrid")).toBe("/sport/soccer/laliga/team/atletico-madrid");
    for (const row of rows) expect(row.href).toMatch(/^\/sport\/soccer\/laliga\/team\/[a-z0-9-]+$/);
  });

  it("a college grid prints the school and links to the team (ruling 194-A)", () => {
    const rows = gridRowNames(playoffsPage("ncaa-basketball", NCAAB_PRODUCTION));
    expect(rows).toHaveLength(68);
    // The row prints "Florida"; the address is the Gators' own.
    expect(rows).toContainEqual(
      expect.objectContaining({
        text: "Florida",
        href: "/sport/basketball/ncaab/team/florida-gators",
      }),
    );
    for (const row of rows) expect(row.href).toMatch(/^\/sport\/basketball\/ncaab\/team\//);
  });

  it("a linked name keeps the underline that says it is a link", () => {
    const [row] = gridRowNames(playoffsPage("mlb", inventedGrid("mlb", INVENTED_TEAM)));
    expect(row.classes.split(" ")).toContain("hover:underline");
  });

  it("golf: a golfer has no team page, so the name is plain text and does not underline", () => {
    const page = playoffsPage("golf", inventedGrid("golf", INVENTED_GOLFER));
    const rows = gridRowNames(page);
    expect(rows).toHaveLength(1);
    expect(rows[0].text).toContain(INVENTED_GOLFER);
    expect(rows[0].href).toBeNull();
    expect(rows[0].classes).not.toContain("underline");
    // Nothing in the table is a link, and the column still knows it is golf.
    expect(page.querySelectorAll("table a")).toHaveLength(0);
    expect(page.querySelector("table thead")?.textContent).toContain("Golfer");
  });
});

describe("#11492 — /sport/[sport]/[league]: the same grid, the same links", () => {
  it("NBA: every row links to its team page (production payload)", async () => {
    const page = await leaguePage({
      sport: "basketball",
      league: "nba",
      sportName: "Basketball",
      leagueName: "NBA",
      sportKey: "basketball_nba",
      gridSlug: "nba",
      grid: NBA_PRODUCTION,
    });
    const rows = gridRowNames(page);
    expect(rows).toHaveLength(30);
    const byName = new Map(rows.map((r) => [r.text, r.href]));
    expect(byName.get("Boston Celtics")).toBe("/sport/basketball/nba/team/boston-celtics");
    expect(byName.get("San Antonio Spurs")).toBe("/sport/basketball/nba/team/san-antonio-spurs");
    for (const row of rows) expect(row.href).toMatch(/^\/sport\/basketball\/nba\/team\/[a-z0-9-]+$/);
  });

  it("La Liga: the address is the page the reader is already under", async () => {
    const page = await leaguePage({
      sport: "soccer",
      league: "laliga",
      sportName: "Soccer",
      leagueName: "La Liga",
      sportKey: "soccer_spain_la_liga",
      gridSlug: "la-liga",
      grid: LA_LIGA_PRODUCTION,
    });
    const rows = gridRowNames(page);
    expect(rows).toHaveLength(20);
    const byName = new Map(rows.map((r) => [r.text, r.href]));
    expect(byName.get("Barcelona")).toBe("/sport/soccer/laliga/team/barcelona");
    expect(byName.get("Real Madrid")).toBe("/sport/soccer/laliga/team/real-madrid");
    for (const row of rows) expect(row.href).toMatch(/^\/sport\/soccer\/laliga\/team\/[a-z0-9-]+$/);
  });

  it("a college league page prints the school and links to the team (ruling 194-A)", async () => {
    // The grid's display name ("NCAA Tournament 2026") also hid from the name
    // cell that this is a college grid, so this page printed the mascot the
    // playoffs page already dropped. The sport key tells it both things.
    const page = await leaguePage({
      sport: "basketball",
      league: "ncaab",
      sportName: "Basketball",
      leagueName: "NCAA Men's Basketball",
      sportKey: "basketball_ncaab",
      gridSlug: "ncaa-basketball",
      grid: NCAAB_PRODUCTION,
    });
    const rows = gridRowNames(page);
    expect(rows).toHaveLength(68);
    expect(rows).toContainEqual(
      expect.objectContaining({
        text: "Florida",
        href: "/sport/basketball/ncaab/team/florida-gators",
      }),
    );
  });

  it("links from the grid that was served, not from the page's own sport key", async () => {
    // The two can differ. A league with no grid of its own asks for one by the
    // tail of its sport key, so College Baseball (`baseball_ncaa`) asks for
    // "ncaa", and the server reads "ncaa" as an alias of the men's basketball
    // grid (`_SLUG_ALIASES` in backend/app/config/league_configs.py). Whatever
    // grid comes back, its names are that grid's teams and must lead to them.
    // Built from the page's key they would read `/sport/baseball/ncaa/team/…`,
    // an address the link builder's underscore fallback makes up.
    const page = await leaguePage({
      sport: "baseball",
      league: "ncaa",
      sportName: "Baseball",
      leagueName: "College Baseball",
      sportKey: "baseball_ncaa",
      grid: inventedGrid("ncaa-basketball", INVENTED_TEAM),
    });
    expect(gridMock).toHaveBeenCalledWith("ncaa");
    expect(gridRowNames(page)).toEqual([
      expect.objectContaining({ href: "/sport/basketball/ncaab/team/harbor-city-lanterns" }),
    ]);
  });
});

describe("#11492 — a name with no team page does not look like a link", () => {
  function table(sport: string, name: string): GridRowName {
    const data: ProgressionResponse = {
      sport,
      tournament_name: null,
      stages: [
        {
          key: "win",
          label: "Win",
          order: 1,
          market_id: null,
          market_name: null,
        },
      ],
      participants: [
        {
          name,
          team_id: 1,
          logo_url: null,
          primary_color: null,
          conference: null,
          region: null,
          seed: null,
          record: null,
          probabilities: { win: 0.25 },
          changes_24h: {},
          status: {},
        },
      ],
    };
    const [row] = gridRowNames(mount(<TournamentProgressionTable data={data} />));
    return row;
  }

  it("a sport CATEGORY is not a sport key: plain text, no underline", () => {
    // What `/futures/[id]` hands the same table. "basketball" names no league,
    // so there is no team page to choose and the name must not pretend.
    const row = table("basketball", INVENTED_TEAM);
    expect(row.text).toBe(INVENTED_TEAM);
    expect(row.href).toBeNull();
    expect(row.classes).not.toContain("underline");
  });

  it("an unknown grid slug: plain text, no underline", () => {
    const row = table("curling", INVENTED_TEAM);
    expect(row.href).toBeNull();
    expect(row.classes).not.toContain("underline");
  });

  it("CONTROL: with a sport key the same row is a link and underlines", () => {
    // Non-vacuity for the two rows above: the table CAN link, and the missing
    // underline there is the missing link, not a class that was dropped.
    const row = table("baseball_mlb", INVENTED_TEAM);
    expect(row.href).toBe("/sport/baseball/mlb/team/harbor-city-lanterns");
    expect(row.classes.split(" ")).toContain("hover:underline");
  });
});
