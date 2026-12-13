import "../helpers/minimalDom";
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { SWRConfig } from "swr";

if (typeof document !== "undefined") {
  const origCreateElement = document.createElement.bind(document);
  document.createElement = ((tagName: string) => {
    const el = origCreateElement(tagName) as unknown as {
      removeChild?: (c: unknown) => unknown;
      appendChild?: (c: unknown) => unknown;
      firstChild?: unknown;
      childNodes?: unknown[];
      innerHTML?: string;
    };
    const origRemove = el.removeChild?.bind(el);
    if (origRemove) {
      el.removeChild = (c: unknown) => (c ? origRemove(c) : c);
    }
    if (!("firstChild" in el)) {
      Object.defineProperty(el, "firstChild", {
        get: () => (Array.isArray(el.childNodes) ? el.childNodes[0] ?? null : null),
        configurable: true,
      });
    }
    let html = "";
    Object.defineProperty(el, "innerHTML", {
      get: () => html,
      set: (val: string) => {
        html = String(val ?? "");
        const m = html.match(/^<([a-zA-Z0-9-]+)/);
        if (m && el.appendChild) {
          el.appendChild(origCreateElement(m[1]));
        }
      },
      configurable: true,
    });
    return el as unknown as HTMLElement;
  }) as typeof document.createElement;
}

if (typeof (globalThis as { localStorage?: unknown }).localStorage === "undefined") {
  const store = new Map<string, string>();
  Object.defineProperty(globalThis, "localStorage", {
    value: {
      getItem: (k: string) => store.get(k) ?? null,
      setItem: (k: string, v: string) => {
        store.set(k, String(v));
      },
      removeItem: (k: string) => {
        store.delete(k);
      },
      clear: () => {
        store.clear();
      },
    },
    configurable: true,
  });
}

if (typeof (globalThis as { sessionStorage?: unknown }).sessionStorage === "undefined") {
  const sStore = new Map<string, string>();
  Object.defineProperty(globalThis, "sessionStorage", {
    value: {
      getItem: (k: string) => sStore.get(k) ?? null,
      setItem: (k: string, v: string) => {
        sStore.set(k, String(v));
      },
      removeItem: (k: string) => {
        sStore.delete(k);
      },
      clear: () => {
        sStore.clear();
      },
    },
    configurable: true,
  });
}

let mockParams: Record<string, string> = {};

jest.mock("next/navigation", () => ({
  useRouter: () => ({ push: jest.fn(), replace: jest.fn() }),
  useParams: () => mockParams,
}));

jest.mock("next/link", () => ({
  __esModule: true,
  default: ({
    children,
    href,
    ...rest
  }: {
    children: React.ReactNode;
    href: string;
  }) => (
    <a href={href} {...rest}>
      {children}
    </a>
  ),
}));

jest.mock("@/components/Analytics", () => ({
  useAnalyticsContext: () => ({ track: jest.fn() }),
}));

jest.mock("@/hooks", () => ({
  usePageTracking: () => {},
  useScrollDepth: () => {},
  useEngagementTime: () => {},
}));

jest.mock("@/hooks/useTeamPropRaces", () => ({
  useTeamPropRaces: () => ({ families: [], coverage: null }),
}));

jest.mock("@/hooks/useTeamOutcomeStream", () => ({
  useTeamOutcomeStream: () => (f: unknown) => f,
}));

jest.mock("@/hooks/useTeamChampionshipStream", () => ({
  useTeamChampionshipStream: (_id: unknown, path: unknown) => path ?? [],
}));

jest.mock("@/hooks/useLeaguePriceStream", () => ({
  useLeaguePriceStream: () => ({ sections: {}, upcomingGames: [] }),
}));

jest.mock("@/components/FuturesChart", () => ({
  FuturesChart: ({
    historyData,
    historyWithheld,
  }: {
    historyData: unknown[];
    historyWithheld?: boolean;
  }) => (
    <div
      data-testid="mock-futures-chart"
      data-count={historyData.length}
      data-withheld={String(Boolean(historyWithheld))}
    />
  ),
}));

jest.mock("@/components/EvolutionView", () => ({
  EvolutionView: ({ marketName }: { marketName: string }) => (
    <div data-testid="mock-evolution-view">{marketName}</div>
  ),
}));

const mockFetchFuturesCategories = jest.fn();
const mockFetchFuturesBrowse = jest.fn();
const mockFetchTypeahead = jest.fn();
const mockFetchTrendingSearches = jest.fn();
const mockFetchFuturesHistory = jest.fn();
const mockFetchTeamPage = jest.fn();
const mockFetchChampionshipGrid = jest.fn();
const mockFetchSportHierarchyDetail = jest.fn();
const mockFetchLeagueMarkets = jest.fn();
const mockFetchGolfData = jest.fn();
const mockFetchProgression = jest.fn();
const mockFetchGolfTournament = jest.fn();
const mockFetchGolfLeaderboard = jest.fn();
const mockFetchGolfSchedule = jest.fn();

jest.mock("@/lib/api", () => ({
  fetchFuturesCategories: (...args: unknown[]) => mockFetchFuturesCategories(...args),
  fetchFuturesBrowse: (...args: unknown[]) => mockFetchFuturesBrowse(...args),
  fetchTypeahead: (...args: unknown[]) => mockFetchTypeahead(...args),
  fetchTrendingSearches: (...args: unknown[]) => mockFetchTrendingSearches(...args),
  fetchFuturesHistory: (...args: unknown[]) => mockFetchFuturesHistory(...args),
  fetchTeamPage: (...args: unknown[]) => mockFetchTeamPage(...args),
  fetchChampionshipGrid: (...args: unknown[]) => mockFetchChampionshipGrid(...args),
  fetchSportHierarchyDetail: (...args: unknown[]) => mockFetchSportHierarchyDetail(...args),
  fetchLeagueMarkets: (...args: unknown[]) => mockFetchLeagueMarkets(...args),
  fetchGolfData: (...args: unknown[]) => mockFetchGolfData(...args),
  fetchProgression: (...args: unknown[]) => mockFetchProgression(...args),
  fetchGolfTournament: (...args: unknown[]) => mockFetchGolfTournament(...args),
  fetchGolfLeaderboard: (...args: unknown[]) => mockFetchGolfLeaderboard(...args),
  fetchGolfSchedule: (...args: unknown[]) => mockFetchGolfSchedule(...args),
  formatProbability: (p: number | null | undefined) =>
    p == null ? "-" : `${Math.round(p * 100)}%`,
}));

import CategoryBrowser from "@/components/CategoryBrowser";
import SearchBar from "@/components/SearchBar";
import { TeamSeasonJourney } from "@/components/TeamSeasonJourney";
import { EvolutionViewWithFallback } from "@/components/golf/GolfWinnerEvolutionChart";
import SettledPathChart from "@/components/event/SettledPathChart";
import { TwoSidedHistoryTimeline } from "@/components/event/TwoSidedTimeline";
import WinnerEvolutionChart from "@/components/event/WinnerEvolutionChart";
import TeamPage from "@/app/sport/[sport]/[league]/team/[team]/page";
import LeagueShowcasePage from "@/app/sport/[sport]/[league]/page";
import GolfPage from "@/app/categories/golf/page";
import GolfTournamentPage from "@/app/categories/golf/tournaments/[slug]/page";
import SportEventDetailPage from "@/app/sport/[sport]/[league]/[slug]/page";
import PlayoffGridPage from "@/app/playoffs/[sport]/page";

type MinimalNode = {
  tagName?: string;
  childNodes?: MinimalNode[];
  textContent: string;
  [extra: string]: unknown;
};

function walkNodes(root: MinimalNode): MinimalNode[] {
  const out: MinimalNode[] = [root];
  for (const child of root.childNodes ?? []) {
    out.push(...walkNodes(child));
  }
  return out;
}

function getReactProps(node: MinimalNode): Record<string, unknown> {
  const key = Object.keys(node).find((k) => k.startsWith("__reactProps$"));
  return key ? ((node[key] as Record<string, unknown>) ?? {}) : {};
}

function findByTag(root: MinimalNode, tag: string): MinimalNode[] {
  const upper = tag.toUpperCase();
  return walkNodes(root).filter((n) => n.tagName?.toUpperCase() === upper);
}

function findButton(root: MinimalNode, label: string | RegExp): MinimalNode {
  const btn = findByTag(root, "button").find((b) => {
    const text = (b.textContent ?? "").trim();
    const aria = String(b["aria-label"] ?? "");
    return typeof label === "string"
      ? text === label || aria === label
      : label.test(text) || label.test(aria);
  });
  if (!btn) {
    throw new Error(`Button matching ${String(label)} not found in:\n${root.textContent}`);
  }
  return btn;
}

async function clickButton(root: MinimalNode, label: string | RegExp) {
  const btn = findButton(root, label);
  const props = getReactProps(btn);
  const onClick = props.onClick as (() => void) | undefined;
  if (!onClick) throw new Error(`No React onClick handler on ${String(label)}`);
  await act(async () => {
    onClick();
  });
}

async function waitFor(check: () => void, timeoutMs = 2000): Promise<void> {
  const deadline = Date.now() + timeoutMs;
  let lastError: unknown;
  while (Date.now() < deadline) {
    try {
      check();
      return;
    } catch (err) {
      lastError = err;
    }
    await act(async () => {
      await new Promise<void>((resolve) => {
        setTimeout(resolve, 0);
      });
    });
  }
  check();
  if (lastError) throw lastError;
}

function mount(ui: React.ReactElement): { host: MinimalNode; unmount: () => Promise<void> } {
  const host = document.createElement("div") as unknown as MinimalNode;
  const root: Root = createRoot(host as unknown as Element);
  act(() => {
    root.render(
      <SWRConfig
        value={{
          provider: () => new Map(),
          dedupingInterval: 0,
          loadingTimeout: 0,
          shouldRetryOnError: false,
        }}
      >
        {ui}
      </SWRConfig>
    );
  });
  return {
    host,
    unmount: async () => {
      await act(async () => {
        root.unmount();
      });
    },
  };
}

const twoPointHistory = {
  outcomes: [
    {
      outcome_id: 1,
      name: "Outcome A",
      probability: 0.45,
      history: [
        { timestamp: "2026-10-01T00:00:00Z", probability: 0.4 },
        { timestamp: "2026-10-02T00:00:00Z", probability: 0.45 },
      ],
    },
  ],
};

describe("#14655 approved failed-read UI rows (error != empty)", () => {
  beforeEach(() => {
    jest.resetAllMocks();
    mockParams = {};
    mockFetchTrendingSearches.mockResolvedValue({ trending: [] });
  });

  it("CategoryBrowser: rejected categories read shows retry, not null", async () => {
    mockFetchFuturesCategories
      .mockRejectedValueOnce(new Error("503"))
      .mockResolvedValueOnce({
        total: 12,
        categories: [{ key: "politics", count: 12 }],
      });

    const { host, unmount } = mount(<CategoryBrowser />);
    await waitFor(() => expect(host.textContent).toContain("Couldn't load categories."));

    await clickButton(host, "Try again");
    await waitFor(() => expect(host.textContent).toContain("Browse by category"));
    await unmount();
  });

  it("CategoryBrowser: rejected browse keeps 'No markets found' for empty 200 only", async () => {
    mockFetchFuturesCategories.mockResolvedValue({
      total: 1,
      categories: [{ key: "politics", count: 1 }],
    });
    mockFetchFuturesBrowse
      .mockRejectedValueOnce(new Error("503"))
      .mockResolvedValueOnce({ items: [], total: 0, has_more: false });

    const { host, unmount } = mount(<CategoryBrowser />);
    await waitFor(() => expect(host.textContent).toContain("Politics"));

    await clickButton(host, /Browse Politics markets/i);
    await waitFor(() => expect(host.textContent).toContain("Couldn't load these markets."));
    expect(host.textContent).not.toContain("No markets found");

    await clickButton(host, "Try again");
    await waitFor(() => expect(host.textContent).toContain("No markets found"));
    await unmount();
  });

  it("SearchBar: keeps dropdown open with retry when typeahead rejects", async () => {
    mockFetchTypeahead
      .mockRejectedValueOnce(new Error("503"))
      .mockResolvedValueOnce({
        suggestions: [
          {
            type: "team",
            text: "Boston Celtics",
            href: "/sport/basketball/nba/team/boston-celtics",
          },
        ],
        collections: [],
      });

    const { host, unmount } = mount(<SearchBar />);
    const input = findByTag(host, "input")[0];
    const onChange = getReactProps(input).onChange as
      | ((e: { target: { value: string } }) => void)
      | undefined;
    expect(onChange).toBeDefined();

    await act(async () => {
      onChange!({ target: { value: "celtics" } });
    });

    await waitFor(() => expect(host.textContent).toContain("Couldn't load suggestions."));

    await clickButton(host, "Try again");
    await waitFor(() => expect(host.textContent).toContain("Boston Celtics"));
    await unmount();
  });

  it("TeamSeasonJourney: shows heading + retry on rejection, hides on sparse 200", async () => {
    mockFetchFuturesHistory
      .mockRejectedValueOnce(new Error("503"))
      .mockResolvedValueOnce({
        outcomes: [{ outcome_id: 1, name: "NBA Champion", history: [] }],
      });

    const { host, unmount } = mount(
      <TeamSeasonJourney
        futures={[
          {
            market_id: 42,
            outcome_id: 1,
            market_name: "NBA Champion",
            outcome_name: "Celtics",
            probability: 0.25,
            is_championship: true,
          } as never,
        ]}
        teamColor="#008348"
        season="2026-27"
      />
    );
    await waitFor(() => {
      expect(host.textContent).toContain("Season Journey");
      expect(host.textContent).toContain("Couldn't load.");
    });

    await clickButton(host, "Try again");
    await waitFor(() => expect(host.textContent).toBe(""));
    await unmount();
  });

  it("GolfWinnerEvolutionChart: surfaces error instead of falling through on rejection", async () => {
    mockFetchFuturesHistory
      .mockRejectedValueOnce(new Error("503"))
      .mockResolvedValueOnce({
        outcomes: [
          ...twoPointHistory.outcomes,
          { ...twoPointHistory.outcomes[0], outcome_id: 2, name: "Outcome B" },
        ],
      });

    const { host, unmount } = mount(
      <EvolutionViewWithFallback
        marketIds={[101, 102]}
        marketNames={["Masters Winner", "Top 10"]}
        marketName="Masters — Win Probability"
        defaultTopN={5}
        hours={168}
      />
    );
    await waitFor(() => {
      expect(host.textContent).toContain("Couldn't load.");
      expect(host.textContent).toContain("Masters — Win Probability");
    });

    await clickButton(host, "Try again");
    await waitFor(() => {
      const ev = walkNodes(host).find((n) => n["data-testid"] === "mock-evolution-view");
      expect(ev?.textContent).toBe("Masters — Win Probability");
    });
    await unmount();
  });

  it("Event charts (Settled, TwoSided, WinnerEvolution): failed shows retry while empty hides and withheld stays distinct", async () => {
    mockFetchFuturesHistory
      .mockRejectedValueOnce(new Error("503"))
      .mockResolvedValueOnce(twoPointHistory);

    const settled = mount(<SettledPathChart marketId={501} />);
    await waitFor(() => {
      expect(settled.host.textContent).toContain("Path to resolution");
      expect(settled.host.textContent).toContain("Couldn't load.");
    });
    await clickButton(settled.host, "Try again");
    await waitFor(() =>
      expect(walkNodes(settled.host).some((n) => n["data-testid"] === "mock-futures-chart")).toBe(
        true
      )
    );
    await settled.unmount();

    mockFetchFuturesHistory
      .mockRejectedValueOnce(new Error("503"))
      .mockResolvedValueOnce({
        outcomes: [],
        history_range: { requested: "full", served_history: "partial" },
      });
    const twoSided = mount(<TwoSidedHistoryTimeline marketId={502} defaultHours={8760} />);
    await waitFor(() => {
      expect(twoSided.host.textContent).toContain("Probability timeline");
      expect(twoSided.host.textContent).toContain("Couldn't load.");
    });
    await clickButton(twoSided.host, "Try again");
    await waitFor(() => {
      const tsChart = walkNodes(twoSided.host).find(
        (n) => n["data-testid"] === "mock-futures-chart"
      );
      expect(tsChart?.["data-withheld"]).toBe("true");
    });
    await twoSided.unmount();

    mockFetchFuturesHistory
      .mockRejectedValueOnce(new Error("503"))
      .mockResolvedValueOnce({ outcomes: [] });
    const winner = mount(<WinnerEvolutionChart marketId={503} />);
    await waitFor(() => {
      expect(winner.host.textContent).toContain("Winner evolution");
      expect(winner.host.textContent).toContain("Couldn't load.");
    });
    await clickButton(winner.host, "Try again");
    await waitFor(() => expect(winner.host.textContent).toBe(""));
    await winner.unmount();
  });

  it("TeamPage: failed Division Race grid shows retry and keeps empty 200 hidden", async () => {
    mockParams = { sport: "football", league: "nfl", team: "kansas-city-chiefs" };
    mockFetchTeamPage.mockResolvedValue({
      team: {
        id: 7,
        name: "Kansas City Chiefs",
        slug: "kansas-city-chiefs",
        sport_key: "americanfootball_nfl",
        conference: "AFC",
        division: "AFC West",
        color: "#E31837",
      },
      championship_path: [],
      championship_path_market_ids: [],
      upcoming_events: [],
      recent_events: [],
      futures: [],
    });
    mockFetchChampionshipGrid
      .mockRejectedValueOnce(new Error("503"))
      .mockResolvedValueOnce({ teams: [] });

    const { host, unmount } = mount(<TeamPage />);
    try {
      await waitFor(() => {
        expect(host.textContent).toContain("Division Race");
        expect(host.textContent).toContain("Couldn't load.");
      });

      await clickButton(host, "Try again");
      await waitFor(() => {
        expect(host.textContent).toContain("Kansas City Chiefs");
        expect(host.textContent).not.toContain("Division Race");
        expect(host.textContent).not.toContain("Couldn't load.");
      });
    } finally {
      await unmount();
    }
  });

  it("LeaguePage: failed grid and markets show section retries while empty 200 stays silent", async () => {
    mockParams = { sport: "football", league: "nfl" };
    mockFetchSportHierarchyDetail.mockResolvedValue({
      name: "Football",
      slug: "football",
      leagues: [
        {
          name: "NFL",
          slug: "nfl",
          sport_keys: ["americanfootball_nfl"],
          grid_slug: "nfl",
          event_count: 1,
          futures_count: 1,
        },
      ],
    });
    mockFetchChampionshipGrid
      .mockRejectedValueOnce(new Error("503"))
      .mockResolvedValueOnce({
        name: "NFL",
        teams: [],
        stages: [],
        columns: [],
        sources_available: [],
      });
    mockFetchLeagueMarkets
      .mockRejectedValueOnce(new Error("503"))
      .mockResolvedValueOnce({
        markets: [],
        sections: {},
        events: [],
        upcoming_games: [],
        recent_results: [],
        unreported_games: [],
        total_markets: 0,
      });

    const { host, unmount } = mount(<LeagueShowcasePage />);
    try {
      await waitFor(() => {
        expect(host.textContent).toContain("Championship Odds");
        expect(host.textContent).toContain("League Markets");
        expect(host.textContent).toContain("Couldn't load.");
      });

      await clickButton(host, "Try again");
      await waitFor(() => expect(mockFetchChampionshipGrid).toHaveBeenCalledTimes(2));

      await clickButton(host, "Try again");
      await waitFor(() => {
        expect(mockFetchLeagueMarkets).toHaveBeenCalledTimes(2);
        expect(host.textContent).not.toContain("Couldn't load.");
      });
    } finally {
      await unmount();
    }
  });

  it("GolfPage: failed current event history and progression show retry while empty hides", async () => {
    mockFetchGolfData.mockResolvedValue({
      tournaments: [
        {
          key: "masters",
          name: "Masters Tournament",
          tour: "pga",
          market_id: 101,
          golfers: [],
        },
      ],
      current_event: {
        key: "masters",
        name: "Masters Tournament",
        golfer_count: 80,
        market_ids: [101],
        top_golfers: [],
      },
      biggest_movers: [],
      upcoming_events: [],
    });
    mockFetchFuturesHistory
      .mockRejectedValueOnce(new Error("503"))
      .mockRejectedValueOnce(new Error("503"))
      .mockResolvedValue({ outcomes: [] });
    mockFetchProgression
      .mockRejectedValueOnce(new Error("503"))
      .mockResolvedValue({ stages: [] });

    const { host, unmount } = mount(<GolfPage />);
    try {
      await waitFor(() => {
        expect(host.textContent).toContain("Win Probability");
        expect(host.textContent).toContain("Tournament Progression");
        expect(host.textContent).toContain("Couldn't load.");
      });

      const retryBtns = findByTag(host, "button").filter(
        (b) => (b.textContent ?? "").trim() === "Try again"
      );
      expect(retryBtns.length).toBeGreaterThanOrEqual(2);
      for (let i = 0; i < retryBtns.length; i++) {
        await clickButton(host, "Try again");
      }
      await waitFor(() => {
        expect(mockFetchProgression).toHaveBeenCalledTimes(2);
        expect(host.textContent).not.toContain("Couldn't load.");
      });
    } finally {
      await unmount();
    }
  });

  it("GolfTournamentPage: failed evolution history shows retry while sparse hides", async () => {
    mockParams = { slug: "masters" };
    mockFetchGolfTournament.mockResolvedValue({
      tournament: {
        key: "masters",
        name: "Masters Tournament",
        venue: "Augusta National",
      },
      golfers: [],
      markets: [],
      evolution_market_id: 901,
      overflow_outcomes: [],
      round_top_groups: [],
      related_futures: [],
    });
    mockFetchGolfLeaderboard.mockResolvedValue({ players: [], has_snapshot: false });
    mockFetchFuturesHistory
      .mockRejectedValueOnce(new Error("503"))
      .mockResolvedValueOnce({ outcomes: [] });

    const { host, unmount } = mount(<GolfTournamentPage />);
    try {
      await waitFor(() => {
        expect(host.textContent).toContain("Masters Tournament - Winner");
        expect(host.textContent).toContain("Couldn't load.");
      });

      await clickButton(host, "Try again");
      await waitFor(() => {
        expect(mockFetchFuturesHistory).toHaveBeenCalledTimes(2);
        expect(host.textContent).not.toContain("Couldn't load.");
      });
    } finally {
      await unmount();
    }
  });

  it("LeagueTournamentEventPage: failed evolution history shows retry while sparse hides", async () => {
    mockParams = { sport: "golf", league: "pga", slug: "masters" };
    mockFetchSportHierarchyDetail.mockResolvedValue({
      name: "Golf",
      slug: "golf",
      leagues: [{ name: "PGA Tour", slug: "pga", sport_keys: ["golf_pga"] }],
    });
    mockFetchGolfTournament.mockResolvedValue({
      tournament: {
        key: "masters",
        name: "Masters Tournament",
      },
      golfers: [],
      markets: [{ type: "winner", market_ids: [201] }],
      h2h_matchups: [],
    });
    mockFetchGolfLeaderboard.mockResolvedValue({ players: [], has_snapshot: false });
    mockFetchFuturesHistory
      .mockRejectedValueOnce(new Error("503"))
      .mockResolvedValueOnce({ outcomes: [] });

    const { host, unmount } = mount(<SportEventDetailPage />);
    try {
      await waitFor(() => {
        expect(host.textContent).toContain("Masters Tournament");
        expect(host.textContent).toContain("Couldn't load.");
      });

      await clickButton(host, "Try again");
      await waitFor(() => {
        expect(mockFetchFuturesHistory).toHaveBeenCalledTimes(2);
        expect(host.textContent).not.toContain("Couldn't load.");
      });
    } finally {
      await unmount();
    }
  });

  it("PlayoffsPage: failed golf schedule shows Schedule retry while empty hides", async () => {
    mockFetchChampionshipGrid.mockResolvedValue({
      sport: "golf",
      name: "PGA Tour",
      teams: [],
      stages: [],
      columns: [],
      sources_available: [],
    });
    mockFetchGolfSchedule
      .mockRejectedValueOnce(new Error("503"))
      .mockResolvedValueOnce({ tours: [] });

    const { host, unmount } = mount(<PlayoffGridPage params={{ sport: "golf" }} />);
    try {
      await waitFor(() => {
        expect(host.textContent).toContain("Schedule");
        expect(host.textContent).toContain("Couldn't load.");
      });

      await clickButton(host, "Try again");
      await waitFor(() => {
        expect(mockFetchGolfSchedule).toHaveBeenCalledTimes(2);
        expect(host.textContent).not.toContain("Couldn't load.");
      });
    } finally {
      await unmount();
    }
  });
});
