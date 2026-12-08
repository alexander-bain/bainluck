/**
 * @jest-environment jsdom
 */
/**
 * Game Page & My Stuff Item 5 — every card in every section on My Stuff
 * exposes the bookmark pin control with the same 6-pin limit as Pinned.
 */

import React, { act } from "react";
import { createRoot } from "react-dom/client";
import { SWRConfig, unstable_serialize } from "swr";
import { PIN_PATH } from "@/components/PinButton";
import { bindToPrincipal, myStuffKey } from "@/lib/myStuffIdentity";
import type {
  FeedEventData,
  FeedFuturesData,
  FeedItem,
  FeedResponse,
  FeedTournamentData,
  FuturesMarketDetailResponse,
  GolfTournament,
  TeamFuturesResponse,
} from "@/lib/types";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const mockLinkClick = jest.fn();
const mockToggleEventPin = jest.fn();
const mockToggleFuturesPin = jest.fn();

let pinnedEventState: {
  pinnedIds: number[];
  togglePin?: (id: number) => void;
  isMaxReached?: boolean;
} = {
  pinnedIds: [1002],
  togglePin: (id: number) => mockToggleEventPin(id),
  isMaxReached: false,
};

let pinnedFuturesState: {
  pinnedIds: number[];
  togglePin?: (id: number) => void;
  isMaxReached?: boolean;
} = {
  pinnedIds: [3002],
  togglePin: (id: number) => mockToggleFuturesPin(id),
  isMaxReached: false,
};

jest.mock("next/link", () => {
  const ReactLib = require("react");
  return {
    __esModule: true,
    default: ({
      href,
      children,
      onClick,
      ...props
    }: {
      href: string;
      children: React.ReactNode;
      onClick?: (e: React.MouseEvent<HTMLAnchorElement>) => void;
    }) =>
      ReactLib.createElement(
        "a",
        {
          href,
          onClick: (e: React.MouseEvent<HTMLAnchorElement>) => {
            e.preventDefault();
            mockLinkClick(href);
            onClick?.(e);
          },
          ...props,
        },
        children,
      ),
  };
});

jest.mock("next/navigation", () => ({
  __esModule: true,
  useRouter: () => ({ push: jest.fn(), replace: jest.fn(), prefetch: jest.fn() }),
  usePathname: () => "/my-stuff",
  useSearchParams: () => new URLSearchParams(),
}));

jest.mock("@/components/Analytics", () => ({
  useAnalyticsContext: () => ({ track: jest.fn() }),
}));

jest.mock("@/components/AuthProvider", () => {
  const auth = {
    user: { uid: "item5-viewer" },
    isAuthenticated: true,
    isLoading: false,
  };
  return {
    useAuthContext: () => auth,
    useOptionalAuthContext: () => auth,
  };
});

jest.mock("@/hooks", () => ({
  useAnalytics: () => ({ trackEventCardClick: jest.fn(), trackFuturesCardClick: jest.fn() }),
  usePageTracking: jest.fn(),
  useScrollDepth: jest.fn(),
  useEngagementTime: jest.fn(),
  usePinnedEvents: () => pinnedEventState,
  usePinnedFutures: () => pinnedFuturesState,
}));

jest.mock("@/components/EntityImage", () => ({
  __esModule: true,
  default: () => null,
}));

jest.mock("@/lib/api", () => {
  const actual = jest.requireActual("@/lib/api");
  return {
    ...actual,
    fetchFeed: jest.fn(),
    fetchMyTeamFutures: jest.fn(),
    fetchEventsByIdsSettled: jest.fn().mockResolvedValue({ items: [], failedIds: [] }),
    fetchFuturesByIdsSettled: jest.fn().mockResolvedValue({ items: [], failedIds: [] }),
  };
});

import MyStuffPage from "@/app/my-stuff/page";
import FeedCard from "@/components/FeedCard";
import TournamentCard from "@/components/TournamentCard";

const PRINCIPAL = "user:item5-viewer";
const HOUR = 3_600_000;

function makeEventData(over: Partial<FeedEventData>): FeedEventData {
  return {
    id: 1001,
    external_id: "evt-1001",
    sport: "basketball_nba",
    sport_name: "NBA",
    home_team: "Boston Celtics",
    away_team: "New York Knicks",
    commence_time: new Date(Date.now() - HOUR).toISOString(),
    status: "live",
    home_score: 88,
    away_score: 84,
    current_odds: { home_probability: 0.65, away_probability: 0.35 },
    opening_odds: { home_probability: 0.58, away_probability: 0.42, favorite: "home" },
    ...over,
  };
}

function makeFeedAndTeamData(): {
  feed: FeedResponse;
  teamFutures: TeamFuturesResponse;
  pinnedExtraFuture: FuturesMarketDetailResponse;
} {
  const livePinnedEvent = makeEventData({
    id: 1002,
    external_id: "evt-1002",
    home_team: "Kansas City Chiefs",
    away_team: "Buffalo Bills",
    sport: "americanfootball_nfl",
    sport_name: "NFL",
    status: "live",
  });
  const liveEvent = makeEventData({
    id: 1001,
    external_id: "evt-1001",
    home_team: "Boston Celtics",
    away_team: "New York Knicks",
    status: "live",
  });
  const upcomingEvent = makeEventData({
    id: 1003,
    external_id: "evt-1003",
    home_team: "Los Angeles Lakers",
    away_team: "Golden State Warriors",
    status: "scheduled",
    home_score: null,
    away_score: null,
    commence_time: new Date(Date.now() + 12 * HOUR).toISOString(),
  });
  const completedEvent = makeEventData({
    id: 1004,
    external_id: "evt-1004",
    home_team: "Boston Red Sox",
    away_team: "New York Yankees",
    sport: "baseball_mlb",
    sport_name: "MLB",
    status: "completed",
    home_score: 5,
    away_score: 3,
    commence_time: new Date(Date.now() - 8 * HOUR).toISOString(),
  });

  const upcomingTournament: FeedTournamentData = {
    key: "test-pga-open",
    name: "Test PGA Classic",
    slug: "test-pga-open",
    is_major: false,
    tour: "pga",
    tour_label: "PGA Tour",
    commence_time: new Date(Date.now() + 48 * HOUR).toISOString(),
    resolution_date: new Date(Date.now() + 96 * HOUR).toISOString(),
    start_date: new Date(Date.now() + 48 * HOUR).toISOString(),
    end_date: new Date(Date.now() + 96 * HOUR).toISOString(),
    venue: "Pebble Beach",
    location: "CA",
    schedule_status: "scheduled",
    source_count: 1,
    market_ids: [2001],
    golfers: [
      { name: "Scottie Scheffler", probability: 0.18, rank: 1, movement_24h: 0.01 },
      { name: "Rory McIlroy", probability: 0.12, rank: 2, movement_24h: -0.01 },
    ],
  };

  const followedGolfFuture: FeedFuturesData = {
    id: 3001,
    name: "Test PGA Classic - Top 10 Finish",
    sport: "golf",
    sport_name: "Golf",
    llm_sport_category: "golf",
    market_tier: 1,
    status: "open",
    canonical_market_key: "golf_test_pga_top10",
    source: "kalshi",
    source_count: 1,
    resolution_date: new Date(Date.now() + 96 * HOUR).toISOString(),
    outcome_count: 2,
    top_outcomes: [
      { id: 31, name: "Scottie Scheffler", probability: 0.52, movement: 0.02, rank: 1 },
      { id: 32, name: "Tommy Fleetwood", probability: 0.34, movement: -0.01, rank: 2 },
    ],
  };

  const items: FeedItem[] = [
    { type: "event", score: 90, reason: "pinned team", headline: null, data: livePinnedEvent },
    { type: "event", score: 85, reason: "your team", headline: null, data: liveEvent },
    { type: "event", score: 75, reason: "your team", headline: null, data: upcomingEvent },
    { type: "tournament", score: 70, reason: "followed sport", headline: null, data: upcomingTournament },
    { type: "event", score: 65, reason: "your team", headline: null, data: completedEvent },
    { type: "futures", score: 60, reason: "followed sport", headline: null, data: followedGolfFuture },
  ];

  const feed: FeedResponse = {
    items,
    total: items.length,
    limit: 50,
    offset: 0,
    has_more: false,
    personalization: { team_count: 1, sport_affinities_count: 1, pinned_events: 1, pinned_futures: 1 },
    matched_teams: ["Boston Celtics"],
  };

  const teamFutures: TeamFuturesResponse = {
    team_ids: [10],
    total_count: 4,
    items: [
      {
        outcome_id: 41,
        outcome_name: "Boston Celtics",
        market_id: 4001,
        market_name: "2026 NBA Championship Winner",
        market_tier: 1,
        category: "basketball",
        source: "kalshi",
        probability: 0.24,
        probability_change_24h: 0.02,
        rank: 1,
        total_outcomes: 30,
        resolution_date: "2026-06-20T00:00:00Z",
        season_year: "2025-26",
        matched_team: { id: 10, name: "Boston Celtics", logo_small: null, primary_color: "#007A33" },
      },
      {
        outcome_id: 42,
        outcome_name: "Boston Celtics",
        market_id: 4002,
        market_name: "Boston Celtics Make NBA Playoffs?",
        market_tier: 3,
        category: "basketball",
        source: "kalshi",
        probability: 0.91,
        probability_change_24h: 0.01,
        rank: 1,
        total_outcomes: 2,
        resolution_date: "2026-04-20T00:00:00Z",
        season_year: "2025-26",
        matched_team: { id: 10, name: "Boston Celtics", logo_small: null, primary_color: "#007A33" },
      },
      {
        outcome_id: 43,
        outcome_name: "Jayson Tatum",
        market_id: 4003,
        market_name: "2026 NBA MVP Winner",
        market_tier: 2,
        category: "basketball",
        source: "polymarket",
        probability: 0.19,
        probability_change_24h: 0.015,
        rank: 3,
        total_outcomes: 15,
        resolution_date: "2026-05-15T00:00:00Z",
        season_year: "2025-26",
        matched_team: { id: 10, name: "Boston Celtics", logo_small: null, primary_color: "#007A33" },
      },
      {
        outcome_id: 44,
        outcome_name: "Yes",
        market_id: 4004,
        market_name: "Boston Celtics Over 54.5 Regular Season Wins",
        market_tier: 4,
        category: "basketball",
        source: "kalshi",
        probability: 0.62,
        probability_change_24h: 0.03,
        rank: 1,
        total_outcomes: 2,
        resolution_date: "2026-04-12T00:00:00Z",
        season_year: "2025-26",
        matched_team: { id: 10, name: "Boston Celtics", logo_small: null, primary_color: "#007A33" },
      },
    ],
  };

  const pinnedExtraFuture: FuturesMarketDetailResponse = {
    id: 3002,
    name: "NFL: Chiefs Make Playoffs",
    description: null,
    sport: "americanfootball_nfl",
    sport_name: "NFL",
    category: "american_football",
    llm_sport_category: "football",
    source: "kalshi",
    external_id: "kalshi-3002",
    status: "open",
    mutually_exclusive: true,
    commence_time: null,
    outcome_count: 2,
    resolution_date: "2026-01-10T00:00:00Z",
    created_at: new Date().toISOString(),
    updated_at: new Date().toISOString(),
    outcomes: [
      {
        id: 3021,
        name: "Yes",
        probability: 0.88,
        american_odds: -733,
        movement: 0.01,
        is_winner: null,
        opening_probability: 0.8,
        rank: 1,
        rank_change_24h: 0,
        probability_change_24h: 0.01,
        opening_american_odds: -400,
        last_updated: null,
      },
      {
        id: 3022,
        name: "No",
        probability: 0.12,
        american_odds: 733,
        movement: -0.01,
        is_winner: null,
        opening_probability: 0.2,
        rank: 2,
        rank_change_24h: 0,
        probability_change_24h: -0.01,
        opening_american_odds: 400,
        last_updated: null,
      },
    ],
  };

  return { feed, teamFutures, pinnedExtraFuture };
}

function pinButtonsIn(container: Element | null): HTMLButtonElement[] {
  if (!container) return [];
  return Array.from(container.querySelectorAll("button")).filter((btn) =>
    Boolean(Array.from(btn.querySelectorAll("svg path")).some((p) => p.getAttribute("d") === PIN_PATH)),
  );
}

function mountMyStuff(extraPinnedFutures: FuturesMarketDetailResponse[] = []) {
  const { feed, teamFutures, pinnedExtraFuture } = makeFeedAndTeamData();
  const missingFuturesIds = pinnedFuturesState.pinnedIds.filter((id) => id !== 3001);
  const allExtraFutures = [pinnedExtraFuture, ...extraPinnedFutures];
  const fallback: Record<string, unknown> = {
    [unstable_serialize(myStuffKey(PRINCIPAL, "feed"))]: bindToPrincipal(PRINCIPAL, feed),
    [unstable_serialize(myStuffKey(PRINCIPAL, "team-futures"))]: bindToPrincipal(PRINCIPAL, teamFutures),
  };
  if (missingFuturesIds.length > 0) {
    fallback[unstable_serialize(myStuffKey(PRINCIPAL, "pinned-futures", missingFuturesIds))] =
      bindToPrincipal(PRINCIPAL, { items: allExtraFutures, failedIds: [] });
  }
  const host = document.createElement("div");
  document.body.appendChild(host);
  const root = createRoot(host);
  act(() => {
    root.render(
      <SWRConfig value={{ provider: () => new Map(), fallback }}>
        <MyStuffPage />
      </SWRConfig>,
    );
  });
  return {
    host,
    cleanup: () => {
      act(() => root.unmount());
      document.body.removeChild(host);
    },
  };
}

function findSectionByHeading(host: HTMLElement, textMatch: RegExp): HTMLElement | null {
  const headings = Array.from(host.querySelectorAll("section h2"));
  const h = headings.find((el) => textMatch.test(el.textContent ?? ""));
  return (h?.closest("section") as HTMLElement | null) ?? null;
}

describe("My Stuff Item 5 — pin control across every section & 6-pin ceiling", () => {
  beforeEach(() => {
    mockLinkClick.mockReset();
    mockToggleEventPin.mockReset();
    mockToggleFuturesPin.mockReset();
    pinnedEventState = {
      pinnedIds: [1002],
      togglePin: (id: number) => mockToggleEventPin(id),
      isMaxReached: false,
    };
    pinnedFuturesState = {
      pinnedIds: [3002],
      togglePin: (id: number) => mockToggleFuturesPin(id),
      isMaxReached: false,
    };
  });

  it.each(["true", "false"])(
    "renders working pin buttons on every card in every My Stuff section (183A=%s)",
    (flagValue) => {
      const prev = process.env.NEXT_PUBLIC_GAME_CARD_183A;
      process.env.NEXT_PUBLIC_GAME_CARD_183A = flagValue;
      const mounted = mountMyStuff();
      try {
        const pinnedSec = findSectionByHeading(mounted.host, /^Pinned$/);
        const liveSec = findSectionByHeading(mounted.host, /Live/);
        const upcomingSec = findSectionByHeading(mounted.host, /^Upcoming$/);
        const completedSec = findSectionByHeading(mounted.host, /^Recently Completed$/);
        const sportWeekSec = findSectionByHeading(mounted.host, /^Your Sports This Week$/);
        const teamsOddsSec = findSectionByHeading(mounted.host, /^Your Teams' Odds$/);

        expect(pinnedSec).not.toBeNull();
        expect(liveSec).not.toBeNull();
        expect(upcomingSec).not.toBeNull();
        expect(completedSec).not.toBeNull();
        expect(sportWeekSec).not.toBeNull();
        expect(teamsOddsSec).not.toBeNull();

        // Every section has the exact expected pin controls:
        // Pinned: event 1002 + futures 3002 => 2 buttons
        const pinnedBtns = pinButtonsIn(pinnedSec);
        expect(pinnedBtns).toHaveLength(2);
        // Live: pinned 1002 + unpinned 1001 => 2 buttons
        const liveBtns = pinButtonsIn(liveSec);
        expect(liveBtns).toHaveLength(2);
        // Upcoming: event 1003 + tournament 2001 => 2 buttons
        const upcomingBtns = pinButtonsIn(upcomingSec);
        expect(upcomingBtns).toHaveLength(2);
        // Recently Completed: event 1004 => 1 button
        const completedBtns = pinButtonsIn(completedSec);
        expect(completedBtns).toHaveLength(1);
        // Your Sports This Week: futures 3001 => 1 button
        const sportBtns = pinButtonsIn(sportWeekSec);
        expect(sportBtns).toHaveLength(1);
        // Your Teams' Odds: ProgressionLadder (4001) + Awards & Players (4003) + Other Markets (4004) => 3 buttons
        const teamBtns = pinButtonsIn(teamsOddsSec);
        expect(teamBtns).toHaveLength(3);

        // Clicking pins toggles the exact IDs and does NOT trigger parent <Link> navigation
        act(() => {
          pinnedBtns[0].click(); // event 1002
          pinnedBtns[1].click(); // futures 3002
          liveBtns[1].click(); // event 1001
          upcomingBtns[0].click(); // event 1003
          upcomingBtns[1].click(); // tournament market 2001
          completedBtns[0].click(); // event 1004
          sportBtns[0].click(); // futures 3001
          teamBtns[0].click(); // progression championship 4001
          teamBtns[1].click(); // award 4003
          teamBtns[2].click(); // other 4004
        });

        expect(mockToggleEventPin.mock.calls.map((c) => c[0])).toEqual([1002, 1001, 1003, 1004]);
        expect(mockToggleFuturesPin.mock.calls.map((c) => c[0])).toEqual([
          3002, 2001, 3001, 4001, 4003, 4004,
        ]);
        expect(mockLinkClick).not.toHaveBeenCalled();
      } finally {
        mounted.cleanup();
        if (prev === undefined) delete process.env.NEXT_PUBLIC_GAME_CARD_183A;
        else process.env.NEXT_PUBLIC_GAME_CARD_183A = prev;
      }
    },
  );

  it("enforces the 6-pin limit across every section while keeping already-pinned items unpinnable (even when isMaxReached is omitted)", () => {
    const prev = process.env.NEXT_PUBLIC_GAME_CARD_183A;
    process.env.NEXT_PUBLIC_GAME_CARD_183A = "true";
    // 6 pinned events (includes 1002), 6 pinned futures (includes 3002 and 4003);
    // intentionally omit isMaxReached to also verify length >= 6 fallback.
    pinnedEventState = {
      pinnedIds: [1002, 9101, 9102, 9103, 9104, 9105],
      togglePin: (id: number) => mockToggleEventPin(id),
    };
    pinnedFuturesState = {
      pinnedIds: [3002, 4003, 9201, 9202, 9203, 9204],
      togglePin: (id: number) => mockToggleFuturesPin(id),
    };

    const mounted = mountMyStuff();
    try {
      const pinnedSec = findSectionByHeading(mounted.host, /^Pinned$/);
      const liveSec = findSectionByHeading(mounted.host, /Live/);
      const upcomingSec = findSectionByHeading(mounted.host, /^Upcoming$/);
      const completedSec = findSectionByHeading(mounted.host, /^Recently Completed$/);
      const sportWeekSec = findSectionByHeading(mounted.host, /^Your Sports This Week$/);
      const teamsOddsSec = findSectionByHeading(mounted.host, /^Your Teams' Odds$/);

      // Pinned cards stay enabled so user can unpin at 6 (including EventCard183A with pinDisabled=true)
      const pinnedBtns = pinButtonsIn(pinnedSec);
      for (const btn of pinnedBtns) {
        expect(btn.disabled).toBe(false);
        expect(btn.getAttribute("title")).toBe("Unpin");
      }
      act(() => {
        pinnedBtns[0].click(); // event 1002 in EventCard183A with pinDisabled=true
      });
      expect(mockToggleEventPin.mock.calls.map((c) => c[0])).toEqual([1002]);
      mockToggleEventPin.mockClear();

      // Live: [0] is 1002 (pinned -> enabled), [1] is 1001 (unpinned -> disabled Max 6)
      const liveBtns = pinButtonsIn(liveSec);
      expect(liveBtns[0].disabled).toBe(false);
      expect(liveBtns[0].getAttribute("title")).toBe("Unpin");
      expect(liveBtns[1].disabled).toBe(true);
      expect(liveBtns[1].getAttribute("title")).toBe("Max 6 pins");

      // Upcoming (unpinned event 1003 & tournament 2001) + Recently Completed (1004) + Sport Week (3001): all disabled
      for (const btn of [
        ...pinButtonsIn(upcomingSec),
        ...pinButtonsIn(completedSec),
        ...pinButtonsIn(sportWeekSec),
      ]) {
        expect(btn.disabled).toBe(true);
        expect(btn.getAttribute("title")).toBe("Max 6 pins");
      }

      // Your Teams' Odds: ProgressionLadder 4001 (disabled), Award 4003 (PINNED -> enabled!), Other 4004 (disabled)
      const teamBtns = pinButtonsIn(teamsOddsSec);
      expect(teamBtns[0].disabled).toBe(true);
      expect(teamBtns[1].disabled).toBe(false);
      expect(teamBtns[1].getAttribute("title")).toBe("Unpin");
      expect(teamBtns[2].disabled).toBe(true);

      // Click all buttons: only the already-pinned IDs fire toggles; disabled buttons do not
      act(() => {
        liveBtns.forEach((b) => b.click());
        pinButtonsIn(upcomingSec).forEach((b) => b.click());
        pinButtonsIn(completedSec).forEach((b) => b.click());
        pinButtonsIn(sportWeekSec).forEach((b) => b.click());
        teamBtns.forEach((b) => b.click());
      });

      expect(mockToggleEventPin.mock.calls.map((c) => c[0])).toEqual([1002]);
      expect(mockToggleFuturesPin.mock.calls.map((c) => c[0])).toEqual([4003]);
    } finally {
      mounted.cleanup();
      if (prev === undefined) delete process.env.NEXT_PUBLIC_GAME_CARD_183A;
      else process.env.NEXT_PUBLIC_GAME_CARD_183A = prev;
    }
  });

  it("renders PinButton inside both stroke-play TournamentCard and CupCard head-to-head", () => {
    const strokeTournament: GolfTournament = {
      key: "us-open",
      name: "US Open",
      is_major: true,
      commence_time: null,
      resolution_date: null,
      market_ids: [501],
      golfers: [
        { name: "Bryson DeChambeau", probability: 0.14, rank: 1, movement_24h: 0.01, american_odds: 600, opening_probability: 0.1, sources: {} },
      ],
    };
    const cupTournament: GolfTournament = {
      key: "ryder-cup",
      name: "Ryder Cup 2027",
      is_major: true,
      commence_time: null,
      resolution_date: null,
      market_ids: [502],
      golfers: [
        { name: "Team Europe", probability: 0.54, rank: 1, movement_24h: 0.02, american_odds: -115, opening_probability: 0.5, sources: {} },
        { name: "Team USA", probability: 0.46, rank: 2, movement_24h: -0.02, american_odds: 115, opening_probability: 0.5, sources: {} },
      ],
    };

    const onStrokePin = jest.fn();
    const onCupPin = jest.fn();
    const host = document.createElement("div");
    document.body.appendChild(host);
    const root = createRoot(host);
    try {
      act(() => {
        root.render(
          <>
            <TournamentCard
              tournament={strokeTournament}
              pin={{ pinned: false, onToggle: onStrokePin, atMax: true, noun: "market" }}
            />
            <TournamentCard
              tournament={cupTournament}
              pin={{ pinned: true, onToggle: onCupPin, atMax: true, noun: "market" }}
            />
          </>,
        );
      });

      const buttons = pinButtonsIn(host);
      expect(buttons).toHaveLength(2);
      expect(buttons[0].disabled).toBe(true);
      expect(buttons[0].getAttribute("title")).toBe("Max 6 pins");
      expect(buttons[1].disabled).toBe(false);
      expect(buttons[1].getAttribute("title")).toBe("Unpin");

      act(() => {
        buttons[0].click();
        buttons[1].click();
      });
      expect(onStrokePin).not.toHaveBeenCalled();
      expect(onCupPin).toHaveBeenCalledTimes(1);
    } finally {
      act(() => root.unmount());
      document.body.removeChild(host);
    }
  });

  it("selects the pinned market or falls back to the first market on a 3-market tournament FeedCard", () => {
    const threeMarketTournament: FeedTournamentData = {
      key: "test-3mkt-open",
      name: "Three Market Open",
      slug: "test-3mkt-open",
      is_major: false,
      tour: "pga",
      tour_label: "PGA Tour",
      commence_time: null,
      resolution_date: null,
      start_date: null,
      end_date: null,
      venue: "Pebble Beach",
      location: "CA",
      schedule_status: "scheduled",
      source_count: 1,
      market_ids: [2001, 2002, 2003],
      golfers: [
        { name: "Scottie Scheffler", probability: 0.22, rank: 1, movement_24h: 0.01 },
        { name: "Rory McIlroy", probability: 0.14, rank: 2, movement_24h: -0.01 },
      ],
    };
    const item: FeedItem = {
      type: "tournament",
      score: 70,
      reason: "followed sport",
      headline: null,
      data: threeMarketTournament,
    };

    const host = document.createElement("div");
    document.body.appendChild(host);
    const root = createRoot(host);
    try {
      // Case A: middle market (2002) is pinned -> button shows Unpin and toggles 2002
      const onTogglePinnedCase = jest.fn();
      act(() => {
        root.render(
          <FeedCard
            item={item}
            futuresPinFor={(id) => ({
              pinned: id === 2002,
              onToggle: () => onTogglePinnedCase(id),
              atMax: false,
              noun: "market",
            })}
          />,
        );
      });
      const btnsA = pinButtonsIn(host);
      expect(btnsA).toHaveLength(1);
      expect(btnsA[0].getAttribute("aria-pressed")).toBe("true");
      expect(btnsA[0].getAttribute("title")).toBe("Unpin");
      act(() => {
        btnsA[0].click();
      });
      expect(onTogglePinnedCase).toHaveBeenCalledTimes(1);
      expect(onTogglePinnedCase).toHaveBeenCalledWith(2002);

      // Case B: none pinned -> button shows Pin and defaults to first market (2001)
      const onToggleUnpinnedCase = jest.fn();
      act(() => {
        root.render(
          <FeedCard
            item={item}
            futuresPinFor={(id) => ({
              pinned: false,
              onToggle: () => onToggleUnpinnedCase(id),
              atMax: false,
              noun: "market",
            })}
          />,
        );
      });
      const btnsB = pinButtonsIn(host);
      expect(btnsB).toHaveLength(1);
      expect(btnsB[0].getAttribute("aria-pressed")).toBe("false");
      expect(btnsB[0].getAttribute("title")).toBe("Pin");
      act(() => {
        btnsB[0].click();
      });
      expect(onToggleUnpinnedCase).toHaveBeenCalledTimes(1);
      expect(onToggleUnpinnedCase).toHaveBeenCalledWith(2001);
    } finally {
      act(() => root.unmount());
      document.body.removeChild(host);
    }
  });
});
