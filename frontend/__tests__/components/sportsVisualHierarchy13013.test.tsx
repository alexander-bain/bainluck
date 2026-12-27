/** @jest-environment jsdom */
/**
 * #13013 — Sports tab visual hierarchy & live-game scannability on Web:
 *   - Clean band headers (no raw emojis, bold title, high-contrast tabular counts)
 *   - Canonical league grouping inside Live Now and Upcoming (matching dayRow / iOS 401:B)
 *   - Zero duplicate league badges inside grouped league blocks, while keeping
 *     the badge visible in singleton/mixed/Top Games/Finished/tucked contexts
 *   - Crisp live-card accent rail (border-l-accent-danger + data-live-card="true")
 */

import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import type { FeedItem } from "@/lib/types";
import { groupSportsBandItems } from "@/lib/sports/bandGroups";

(globalThis as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT = true;

const NOW = Date.parse("2026-12-27T01:30:00Z");
const HOUR = 60 * 60 * 1000;
const at = (hours: number) => new Date(NOW + hours * HOUR).toISOString();

const reads: { feed: unknown; finished: unknown; grouped: unknown } = {
  feed: undefined,
  finished: undefined,
  grouped: undefined,
};

jest.mock("next/link", () => ({
  __esModule: true,
  default: ({ href, children, ...rest }: { href: string; children: React.ReactNode }) => (
    <a href={href} {...rest}>
      {children}
    </a>
  ),
}));
jest.mock("swr", () => ({
  __esModule: true,
  default: (key: readonly string[] | string | null) => {
    const name = Array.isArray(key) ? key[0] : key;
    if (typeof key === "string" && key.startsWith("sports-day:")) {
      return {
        data: {
          day: "2026-12-25",
          day_kind: "past",
          timezone: "UTC",
          total: 2,
          truncated: false,
          items: [
            makeGame(901, "basketball_nba", "NBA", "Brook Lynxes", "Glen Stags", "completed", -26, {
              home_score: 102,
              away_score: 99,
            }),
            makeGame(902, "icehockey_nhl", "NHL", "Cove Seals", "Sound Loons", "completed", -27, {
              home_score: 3,
              away_score: 2,
            }),
          ],
        },
        error: undefined,
        isValidating: false,
        mutate: () => undefined,
      };
    }
    const data =
      name === "feed-sports-anon"
        ? reads.feed
        : name === "feed-sports-finished-anon"
          ? reads.finished
          : name === "grouped-feed-anon"
            ? reads.grouped
            : undefined;
    return { data, error: undefined, isLoading: data === undefined, mutate: () => undefined };
  },
}));
jest.mock("@/lib/api", () => ({
  ...jest.requireActual("@/lib/api"),
  __esModule: true,
  fetchFeed: jest.fn(),
  fetchGroupedFeed: jest.fn(),
  fetchSportHierarchy: jest.fn(),
}));
jest.mock("@/hooks", () => ({
  __esModule: true,
  useAnalytics: () => ({ track: () => undefined }),
  usePageTracking: () => undefined,
  useScrollDepth: () => undefined,
  useEngagementTime: () => undefined,
}));
jest.mock("@/components/AuthProvider", () => ({
  __esModule: true,
  useAuthContext: () => ({ user: null, isAuthenticated: false }),
  useOptionalAuthContext: () => null,
}));
jest.mock("@/hooks/useCategoryInterests", () => ({
  ...jest.requireActual("@/hooks/useCategoryInterests"),
  __esModule: true,
  useCategoryInterests: () => ({
    interests: {},
    setInterest: () => true,
    loadError: null,
    retryLoad: () => undefined,
  }),
}));
jest.mock("@/hooks/useDiscoverPriceStream", () => ({
  __esModule: true,
  useDiscoverPriceStream: (groups: unknown[]) => ({
    items: groups,
    setPriceVisibility: () => undefined,
  }),
}));
jest.mock("@/components/Analytics", () => ({
  __esModule: true,
  useAnalyticsContext: () => ({ track: () => undefined }),
}));
jest.mock("@/components/motion", () => {
  const react = jest.requireActual("react");
  const div = react.forwardRef(
    (
      { initial: _i, animate: _a, transition: _t, ...rest }: Record<string, unknown>,
      ref: unknown,
    ) => react.createElement("div", { ...rest, ref }),
  );
  div.displayName = "motion.div";
  return { __esModule: true, motion: { div } };
});
jest.mock("@/components/LeagueChips", () => ({ __esModule: true, default: () => null }));
jest.mock("@/components/OnboardingBanner", () => ({ __esModule: true, default: () => null }));

import SportsPage from "@/app/sports/page";
import SportsDayRow from "@/components/sports/SportsDayRow";

function makeGame(
  id: number,
  sport: string,
  sportName: string,
  away: string,
  home: string,
  status: "live" | "scheduled" | "completed",
  hoursOffset: number,
  over: Record<string, unknown> = {},
): FeedItem {
  return {
    type: "event",
    score: 80 - id,
    data: {
      id,
      external_id: `fx-${id}`,
      sport,
      sport_name: sportName,
      away_team: away,
      home_team: home,
      commence_time: at(hoursOffset),
      status,
      away_score: status === "scheduled" ? null : 2,
      home_score: status === "scheduled" ? null : 1,
      current_odds: { home_probability: 0.55, away_probability: 0.45 },
      event_tags: ["tier:1"],
      ...over,
    },
  } as unknown as FeedItem;
}

const RAW_EMOJIS = ["🔴", "⭐", "📅", "🏁", "🎯", "📊"];

describe("groupSportsBandItems (#13013)", () => {
  test("groups Live Now and Upcoming in canonical league order while preserving within-league order", () => {
    const items = [
      makeGame(1, "soccer_usa_mls", "MLS", "Harbor Rovers", "North Port", "live", -1),
      makeGame(2, "icehockey_nhl", "NHL", "Lake Comets", "Red Foxes", "live", -1),
      makeGame(3, "basketball_nba", "NBA", "Harbor Gulls", "Pine Owls", "live", -1),
      makeGame(4, "americanfootball_nfl", "NFL", "Port Falcons", "Ridge Eagles", "live", -1),
      makeGame(5, "basketball_nba", "NBA", "Stone Bears", "Cedar Hawks", "live", -1),
      makeGame(6, "soccer_epl", "EPL", "Summit City", "Valley United", "live", -1),
      makeGame(7, "icehockey_nhl", "NHL", "River Kings", "Bay Wolves", "live", -1),
    ];

    const blocks = groupSportsBandItems("live", items);
    expect(blocks.map((b) => (b.kind === "league" ? `league:${b.group.key}` : "singletons"))).toEqual([
      "league:americanfootball_nfl",
      "league:basketball_nba",
      "league:icehockey_nhl",
      "singletons",
    ]);
    const nba = blocks[1];
    expect(nba.kind === "league" && nba.group.items.map((i) => (i.data as { id: number }).id)).toEqual([3, 5]);
    const nhl = blocks[2];
    expect(nhl.kind === "league" && nhl.group.items.map((i) => (i.data as { id: number }).id)).toEqual([2, 7]);
    const singletons = blocks[3];
    expect(singletons.kind === "singletons" && singletons.showHeading).toBe(true);
    expect(singletons.kind === "singletons" && singletons.items.map((i) => (i.data as { id: number }).id)).toEqual([6, 1]);
  });

  test("omits redundant heading when every league in the band has only one game", () => {
    const items = [
      makeGame(1, "soccer_epl", "EPL", "Summit City", "Valley United", "live", -1),
      makeGame(2, "basketball_nba", "NBA", "Harbor Gulls", "Pine Owls", "live", -1),
    ];
    const blocks = groupSportsBandItems("live", items);
    expect(blocks).toHaveLength(1);
    expect(blocks[0].kind).toBe("singletons");
    if (blocks[0].kind === "singletons") {
      expect(blocks[0].showHeading).toBe(false);
      expect(blocks[0].items.map((i) => (i.data as { id: number }).id)).toEqual([2, 1]);
    }
  });

  test("leaves non-live/upcoming bands ungrouped", () => {
    const items = [
      makeGame(1, "basketball_nba", "NBA", "Harbor Gulls", "Pine Owls", "scheduled", 3),
      makeGame(2, "basketball_nba", "NBA", "Stone Bears", "Cedar Hawks", "scheduled", 4),
    ];
    for (const key of ["top-games", "finished", "markets"]) {
      const blocks = groupSportsBandItems(key, items);
      expect(blocks).toHaveLength(1);
      expect(blocks[0].kind).toBe("singletons");
      if (blocks[0].kind === "singletons") expect(blocks[0].showHeading).toBe(false);
    }
  });

  test("keeps a live headline in a lower-ranked league ahead of non-headline games in a higher-ranked league", () => {
    const items = [
      makeGame(1, "basketball_nba", "NBA", "Harbor Gulls", "Pine Owls", "live", -1, {
        event_tags: ["importance:exhibition"],
      }),
      makeGame(2, "basketball_nba", "NBA", "Stone Bears", "Cedar Hawks", "live", -1, {
        event_tags: ["importance:exhibition"],
      }),
      makeGame(3, "soccer_epl", "EPL", "Summit City", "Valley United", "live", -1, {
        event_tags: ["tier:1", "importance:playoff"],
      }),
    ];

    const blocks = groupSportsBandItems("live", items);
    expect(blocks).toHaveLength(2);
    expect(blocks[0].kind).toBe("singletons");
    if (blocks[0].kind === "singletons") {
      expect(blocks[0].items.map((i) => (i.data as { id: number }).id)).toEqual([3]);
      expect(blocks[0].showHeading).toBe(false);
    }
    expect(blocks[1].kind).toBe("league");
    if (blocks[1].kind === "league") {
      expect(blocks[1].group.key).toBe("basketball_nba");
      expect(blocks[1].group.items.map((i) => (i.data as { id: number }).id)).toEqual([1, 2]);
    }
  });

  test("places postseason headline leagues ahead of regular-season tier:1 leagues", () => {
    const items = [
      makeGame(1, "basketball_nba", "NBA", "Harbor Gulls", "Pine Owls", "live", -1, {
        event_tags: ["tier:1", "importance:regular_season"],
      }),
      makeGame(2, "basketball_nba", "NBA", "Stone Bears", "Cedar Hawks", "live", -1, {
        event_tags: ["tier:1", "importance:regular_season"],
      }),
      makeGame(3, "icehockey_nhl", "NHL", "Lake Comets", "Red Foxes", "live", -1, {
        event_tags: ["tier:1", "importance:playoff"],
      }),
    ];

    const blocks = groupSportsBandItems("live", items);
    expect(blocks.map((b) => (b.kind === "league" ? b.group.key : b.id))).toEqual([
      "icehockey_nhl",
      "basketball_nba",
    ]);
  });

  test("never drops non-event items and keeps major tournaments ahead of non-headline games", () => {
    const majorTournament = {
      type: "tournament",
      score: 90,
      data: { key: "made-up-open", name: "Made-Up Open", is_major: true, golfers: [] },
    } as unknown as FeedItem;
    const minorTournament = {
      type: "tournament",
      score: 40,
      data: { key: "made-up-classic", name: "Made-Up Classic", is_major: false, golfers: [] },
    } as unknown as FeedItem;
    const items = [
      makeGame(1, "basketball_nba", "NBA", "Harbor Gulls", "Pine Owls", "live", -1, {
        event_tags: ["importance:exhibition"],
      }),
      makeGame(2, "basketball_nba", "NBA", "Stone Bears", "Cedar Hawks", "live", -1, {
        event_tags: ["importance:exhibition"],
      }),
      majorTournament,
      minorTournament,
    ];

    const blocks = groupSportsBandItems("live", items);
    const flattened = blocks.flatMap((b) => (b.kind === "league" ? b.group.items : b.items));
    expect(flattened).toHaveLength(4);
    expect(flattened[0]).toBe(majorTournament);
    expect(flattened[flattened.length - 1]).toBe(minorTournament);
  });
});

describe("/sports visual hierarchy and zero duplicate badges (#13013)", () => {
  let host: HTMLDivElement;
  let root: Root;

  beforeEach(() => {
    jest.spyOn(Date, "now").mockReturnValue(NOW);
    jest.useFakeTimers({ now: new Date(NOW) });
    Object.defineProperty(globalThis, "IntersectionObserver", {
      configurable: true,
      value: class {
        observe() {}
        disconnect() {}
      },
    });
    window.history.replaceState(null, "", "/sports");
    reads.feed = undefined;
    reads.finished = undefined;
    reads.grouped = undefined;
    host = document.body.appendChild(document.createElement("div"));
    root = createRoot(host);
  });

  afterEach(async () => {
    await act(async () => root.unmount());
    host.remove();
    jest.useRealTimers();
    jest.restoreAllMocks();
  });

  async function paint() {
    await act(async () => {
      root.render(<SportsPage />);
    });
  }

  test("renders clean emoji-free headings, canonical league groups, zero duplicate badges inside league groups, and live-card rail", async () => {
    reads.feed = {
      items: [
        makeGame(1, "icehockey_nhl", "NHL", "Lake Comets", "Red Foxes", "live", -1),
        makeGame(2, "basketball_nba", "NBA", "Harbor Gulls", "Pine Owls", "live", -1),
        makeGame(3, "soccer_epl", "EPL", "Summit City", "Valley United", "live", -1, {
          current_odds: { home_probability: 0.3, away_probability: 0.45, draw_probability: 0.25 },
        }),
        makeGame(4, "basketball_nba", "NBA", "Stone Bears", "Cedar Hawks", "live", -1),
        makeGame(5, "soccer_usa_mls", "MLS", "Harbor Rovers", "North Port", "live", -1, {
          current_odds: { home_probability: 0.35, away_probability: 0.35, draw_probability: 0.3 },
        }),
        makeGame(6, "icehockey_nhl", "NHL", "River Kings", "Bay Wolves", "live", -1),
        makeGame(7, "icehockey_ahl", "AHL", "Birch Badgers", "Elm Otters", "live", -1, {
          sports_all_tucked: true,
          event_tags: ["tier:3"],
        }),
        makeGame(10, "basketball_nba", "NBA", "Mesa Suns", "Creek Foxes", "scheduled", 3),
        makeGame(11, "americanfootball_nfl", "NFL", "Port Falcons", "Ridge Eagles", "scheduled", 16),
        makeGame(12, "americanfootball_nfl", "NFL", "Coast Sharks", "Meadow Wolves", "scheduled", 18),
        makeGame(13, "basketball_nba", "NBA", "Dune Hawks", "Cliff Bears", "scheduled", 4),
      ],
      total: 11,
      limit: 20,
      offset: 0,
      has_more: false,
    };
    reads.finished = {
      items: [
        makeGame(21, "basketball_nba", "NBA", "Brook Lynxes", "Glen Stags", "completed", -4, {
          ended_at: at(-1.5),
          prematch_odds: { home_probability: 0.55, away_probability: 0.45 },
        }),
      ],
      total: 1,
      limit: 40,
      offset: 0,
      has_more: false,
    };
    reads.grouped = { feed: [], total: 0, limit: 20, offset: 0 };

    await paint();

    const h2s = [...host.querySelectorAll("h2")];
    expect(h2s.map((h) => h.textContent)).toEqual(["Live Now", "Upcoming", "Finished"]);
    for (const h of h2s) {
      for (const emoji of RAW_EMOJIS) {
        expect(h.parentElement?.textContent ?? "").not.toContain(emoji);
      }
    }

    const liveSection = host.querySelector('[data-section-key="live"]')!;
    const liveH3s = [...liveSection.querySelectorAll("h3")].map((h) => h.textContent);
    expect(liveH3s).toEqual(["NBA2", "NHL2", "More leagues2"]);

    // Zero duplicate league badges inside grouped league blocks
    const nbaGroup = host.querySelector('[data-testid="sports-league-group-live-basketball_nba"]')!;
    expect(nbaGroup.querySelectorAll('[data-testid="event-card-sport-label"]')).toHaveLength(0);
    const nhlGroup = host.querySelector('[data-testid="sports-league-group-live-icehockey_nhl"]')!;
    expect(nhlGroup.querySelectorAll('[data-testid="event-card-sport-label"]')).toHaveLength(0);

    // Mixed "More leagues" block keeps each card's own league badge
    const moreHeading = host.querySelector('[data-testid="sports-league-heading-live-more"]')!;
    const moreGrid = moreHeading.nextElementSibling!;
    expect(moreGrid.querySelectorAll('[data-testid="event-card-sport-label"]')).toHaveLength(2);

    // Upcoming canonical order + zero duplicate badges
    const upcomingSection = host.querySelector('[data-section-key="upcoming"]')!;
    expect([...upcomingSection.querySelectorAll("h3")].map((h) => h.textContent)).toEqual([
      "NFL2",
      "NBA2",
    ]);
    expect(upcomingSection.querySelectorAll('[data-testid="event-card-sport-label"]')).toHaveLength(0);

    // Finished keeps per-card league label
    const finishedSection = host.querySelector('[data-section-key="results"]')!;
    expect(finishedSection.querySelectorAll('[data-testid="event-card-sport-label"]')).toHaveLength(1);

    // Expanded tucked row keeps per-card league label
    const tuckedBtn = host.querySelector('[data-testid="tucked-games-row"]') as HTMLButtonElement;
    await act(async () => {
      tuckedBtn.click();
    });
    const tuckedGrid = host.querySelector("#sports-more-live")!;
    expect(tuckedGrid.querySelectorAll('[data-testid="event-card-sport-label"]')).toHaveLength(1);

    // Live cards have left accent border & data-live-card; upcoming/finished do not
    const liveCards = liveSection.querySelectorAll('[data-live-card="true"]');
    expect(liveCards).toHaveLength(7);
    expect(liveCards[0].className).toContain("border-l-accent-danger");
    expect(upcomingSection.querySelectorAll('[data-live-card="true"]')).toHaveLength(0);
    expect(finishedSection.querySelectorAll('[data-live-card="true"]')).toHaveLength(0);
  });

  test("keeps sport labels visible when Live Now has only singletons, and in Top Games", async () => {
    reads.feed = {
      items: [
        makeGame(1, "icehockey_ahl", "AHL", "Birch Badgers", "Elm Otters", "live", -1, {
          event_tags: ["tier:3"],
        }),
        makeGame(2, "soccer_usa_mls", "MLS", "Harbor Rovers", "North Port", "live", -1, {
          event_tags: ["tier:2"],
        }),
        makeGame(10, "americanfootball_nfl", "NFL", "Port Falcons", "Ridge Eagles", "scheduled", 3),
      ],
      total: 3,
      limit: 20,
      offset: 0,
      has_more: false,
    };
    reads.finished = { items: [], total: 0, limit: 40, offset: 0, has_more: false };
    reads.grouped = { feed: [], total: 0, limit: 20, offset: 0 };

    await paint();

    const topGames = host.querySelector('[data-section-key="top-games"]')!;
    expect(topGames.querySelectorAll('[data-testid="event-card-sport-label"]')).toHaveLength(1);

    const liveSection = host.querySelector('[data-section-key="live"]')!;
    expect(liveSection.querySelectorAll("h3")).toHaveLength(0);
    expect(liveSection.querySelectorAll('[data-testid="event-card-sport-label"]')).toHaveLength(2);
  });

  test("SportsDayRow other-day view uses clean emoji-free header and hides duplicate card sport labels", async () => {
    await act(async () => {
      root.render(
        <SportsDayRow leaguePills={null}>
          <div>Today content</div>
        </SportsDayRow>,
      );
    });
    const yesterday = [...host.querySelectorAll("button")].find((b) =>
      b.textContent?.includes("Yesterday"),
    )!;
    await act(async () => {
      yesterday.click();
    });
    const dayView = host.querySelector('[data-testid="sports-day-games"]')!;
    const h2 = dayView.querySelector("h2")!;
    expect(h2.textContent).toBe("Finals");
    for (const emoji of RAW_EMOJIS) {
      expect(h2.parentElement?.textContent ?? "").not.toContain(emoji);
    }
    expect(dayView.querySelectorAll('[data-testid="event-card-sport-label"]')).toHaveLength(0);
  });
});
