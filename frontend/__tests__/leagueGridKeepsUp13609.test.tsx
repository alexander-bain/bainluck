/** @jest-environment jsdom */
/**
 * #13609 — THE GRID ON A LEAGUE PAGE KEEPS UP WITH THE PRICES AROUND IT.
 *
 * The sections beside the grid move with the market. The grid was read once, from a copy the
 * server built once an hour, and then stood still for as long as the page was open. The server
 * now rebuilds a copy somebody is reading; this holds the other half, the page asking again.
 *
 * The real page is rendered. Every team, league and number is made up.
 */

import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";

let mockParams: Record<string, string> = { sport: "football", league: "nfl" };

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
  default: ({ href, children, ...rest }: { href: string; children: React.ReactNode }) => (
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

import LeagueShowcasePage from "@/app/sport/[sport]/[league]/page";
import { GRID_REREAD_MS } from "@/hooks/useGridReread";
import { fetchChampionshipGrid, fetchLeagueMarkets, fetchSportHierarchyDetail } from "@/lib/api";
import type { ChampionshipGridResponse } from "@/lib/types";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT =
  true;

const askForGrid = fetchChampionshipGrid as jest.Mock;

function gridAt(probability: number): ChampionshipGridResponse {
  return {
    league: "nfl",
    name: "Made-up Cup",
    season: null,
    columns: [{ key: "championship", label: "Champion", market_ids: [], sources: ["kalshi"] }],
    trend_chart: { timeline: [], outcomes: [] },
    teams: [
      {
        name: "Harbor City Lanterns",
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
            merged_probability: probability,
            sources: [{ source: "kalshi", probability }],
            trend_24h: null,
            state: "live",
          },
        },
      },
    ],
    grouped_teams: null,
    movers: [],
    team_count: 1,
    sources_available: ["kalshi"],
    championship_market_id: null,
  } as unknown as ChampionshipGridResponse;
}

let host: HTMLDivElement;
let root: Root;
let visibility: DocumentVisibilityState = "visible";

const minutes = (n: number) => act(async () => void (await jest.advanceTimersByTimeAsync(n * 60_000)));

beforeEach(async () => {
  jest.useFakeTimers();
  visibility = "visible";
  Object.defineProperty(document, "visibilityState", { configurable: true, get: () => visibility });
  mockParams = { sport: "football", league: "nfl" };
  (fetchSportHierarchyDetail as jest.Mock).mockResolvedValue({
    slug: "football",
    name: "Football",
    leagues: [
      { slug: "nfl", name: "NFL", sport_keys: ["americanfootball_nfl"], grid_slug: "nfl", event_count: 0 },
    ],
  });
  (fetchLeagueMarkets as jest.Mock).mockResolvedValue({ sections: {}, tier: "full" });
  askForGrid.mockReset().mockResolvedValue(gridAt(0.25));
  host = document.body.appendChild(document.createElement("div"));
  root = createRoot(host);
  await act(async () => void root.render(<LeagueShowcasePage />));
  await act(async () => void (await jest.advanceTimersByTimeAsync(0)));
});

afterEach(async () => {
  await act(async () => root.unmount());
  host.remove();
  jest.useRealTimers();
});

const champion = () => host.textContent ?? "";

test("an open page shows the new grid without a reload", async () => {
  expect(askForGrid).toHaveBeenCalledTimes(1);
  expect(champion()).toContain("25%");

  askForGrid.mockResolvedValue(gridAt(0.41));
  await minutes(1);
  expect(askForGrid).toHaveBeenCalledTimes(2);
  expect(askForGrid).toHaveBeenLastCalledWith("nfl");
  expect(champion()).toContain("41%");
  expect(champion()).not.toContain("25%");
});

test("rows that swap places never pull the page along", () => {
  // Chrome keeps the row at the top edge of the screen in place, so when a newer grid moved
  // that row by one, the whole page moved by one row under the reader.
  expect(host.querySelector("table")?.closest("section")?.className).toContain(
    "[overflow-anchor:none]"
  );
});

test("a read that fails or comes back empty leaves the grid the reader has", async () => {
  askForGrid.mockRejectedValueOnce(new Error("offline"));
  await minutes(1);
  askForGrid.mockResolvedValueOnce({ ...gridAt(0.5), teams: [] });
  await minutes(1);
  expect(askForGrid).toHaveBeenCalledTimes(3);
  expect(champion()).toContain("25%");
  expect(champion()).not.toContain("Couldn't load");
});

test("nobody looking, nothing asked", async () => {
  visibility = "hidden";
  await minutes(10);
  expect(askForGrid).toHaveBeenCalledTimes(1);

  visibility = "visible";
  await minutes(1);
  expect(askForGrid).toHaveBeenCalledTimes(2);
});

test("a page that has left stops asking", async () => {
  await act(async () => root.unmount());
  await jest.advanceTimersByTimeAsync(5 * GRID_REREAD_MS);
  expect(askForGrid).toHaveBeenCalledTimes(1);
  root = createRoot(host);
});
