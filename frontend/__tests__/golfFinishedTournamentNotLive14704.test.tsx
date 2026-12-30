/**
 * #14704 — settled means settled: a finished golf tournament's page does not say LIVE.
 *
 * WHAT A READER COULD SEE: `/sport/golf/<league>` lists each tournament as a card
 * that opens `/sport/golf/<league>/<slug>`. Since #9212 the card of a finished
 * tournament reads "Final … Won", because the server names a `champion` once the
 * tournament is over. The page that card opens asked the calendar alone, and the
 * calendar window runs to 00:00Z after the last day — so for the rest of that day
 * it printed **LIVE** beside the title of a tournament that already had a winner,
 * and (when the tour has no leaderboard to show) a **24h** column of moves
 * beside its field.
 *
 * The moment below is #9212's own: 2026-09-27 21:27Z, the FedEx Open de France,
 * hours after Matthew Fitzpatrick won it. `tournament.champion` is what
 * `GET /api/golf/tournaments/{slug}` serves beside `schedule_status`
 * (`backend/app/routes/golf.py`, the route's own return). The control is the
 * same payload with no champion, which must still read LIVE: the window itself
 * is not what changed.
 */
import "./helpers/minimalDom";
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";

const mockParams = { sport: "golf", league: "dpworld", slug: "fedex-open-de-france" };

jest.mock("next/navigation", () => ({
  __esModule: true,
  useParams: () => mockParams,
}));
jest.mock("next/link", () => ({
  __esModule: true,
  default: ({ href, children }: { href: string; children: React.ReactNode }) => (
    <a href={href}>{children}</a>
  ),
}));
jest.mock("@/hooks", () => ({
  usePageTracking: () => {},
  useScrollDepth: () => {},
  useEngagementTime: () => {},
}));
jest.mock("@/components/EvolutionView", () => ({
  EvolutionView: () => null,
}));

const mockFetchGolfTournament = jest.fn();
const mockFetchGolfLeaderboard = jest.fn();
const mockFetchSportHierarchyDetail = jest.fn();

jest.mock("@/lib/api", () => ({
  fetchGolfTournament: (...args: unknown[]) => mockFetchGolfTournament(...args),
  fetchGolfLeaderboard: (...args: unknown[]) => mockFetchGolfLeaderboard(...args),
  fetchSportHierarchyDetail: (...args: unknown[]) => mockFetchSportHierarchyDetail(...args),
  fetchFuturesHistory: jest.fn(),
  formatProbability: (p: number | null | undefined) => (p == null ? "-" : `${Math.round(p * 100)}%`),
}));

import SportEventDetailPage from "@/app/sport/[sport]/[league]/[slug]/page";

/** 21:27Z on the final day — inside the calendar window, which runs to 00:00Z. */
const NOW = "2026-09-27T21:27:00Z";

type MinimalNode = { tagName?: string; childNodes?: MinimalNode[]; textContent: string };

function walk(node: MinimalNode): MinimalNode[] {
  return [node, ...(node.childNodes ?? []).flatMap(walk)];
}

/** The header chip itself, not any text that merely contains the word. */
const liveChips = (host: MinimalNode) =>
  walk(host).filter((n) => n.tagName === "SPAN" && n.textContent.trim() === "LIVE");

type Served = {
  champion: string | null;
  schedule_status: string | null;
  start_date?: string | null;
  end_date?: string | null;
};

function payload(tournament: Served) {
  return {
    tournament: {
      name: "FedEx Open de France",
      slug: "fedex-open-de-france",
      key: "fedex_open_de_france",
      is_major: false,
      is_womens: false,
      start_date: "2026-09-24T00:00:00+00:00",
      end_date: "2026-09-27T00:00:00+00:00",
      venue: null,
      location: null,
      commence_time: null,
      resolution_date: null,
      ...tournament,
    },
    golfers: [
      { name: "Matthew Fitzpatrick", probability: 1.0, rank: 1, movement_24h: 0.179, american_odds: null, opening_probability: null, sources: {} },
      { name: "Jayden Schaper", probability: 0.004, rank: 2, movement_24h: null, american_odds: null, opening_probability: null, sources: {} },
    ],
    markets: [],
    evolution_market_id: null,
    biggest_movers: [],
    h2h_matchups: [],
  };
}

/**
 * Mount the page at the pinned instant and wait for its tournament to load.
 * Only `Date` is faked, so the page's own promises and timers run for real and
 * the wait below counts turns rather than reading a clock.
 */
async function render(tournament: Served) {
  mockFetchGolfTournament.mockResolvedValue(payload(tournament));
  const host = document.createElement("div") as unknown as MinimalNode;
  const root: Root = createRoot(host as unknown as Element);
  act(() => {
    root.render(<SportEventDetailPage />);
  });
  for (let turn = 0; turn < 50 && !host.textContent.includes("FedEx Open de France"); turn++) {
    await act(async () => {
      await new Promise<void>((resolve) => setTimeout(resolve, 0));
    });
  }
  const seen = { text: host.textContent, liveChips: liveChips(host).length };
  await act(async () => {
    root.unmount();
  });
  return seen;
}

beforeEach(() => {
  jest.useFakeTimers({
    now: new Date(NOW),
    doNotFake: [
      "hrtime", "nextTick", "performance", "queueMicrotask",
      "requestAnimationFrame", "cancelAnimationFrame", "requestIdleCallback", "cancelIdleCallback",
      "setImmediate", "clearImmediate", "setInterval", "clearInterval", "setTimeout", "clearTimeout",
    ],
  });
  mockFetchSportHierarchyDetail.mockResolvedValue({
    name: "Golf",
    slug: "golf",
    leagues: [{ name: "DP World Tour", slug: "dpworld", sport_keys: [] }],
  });
  mockFetchGolfLeaderboard.mockResolvedValue({ players: [] });
});

afterEach(() => {
  jest.useRealTimers();
});

describe("#14704 — the older golf tournament page stops reading as live once the tournament is over", () => {
  it("the specimen: a champion is named inside the last calendar day — no LIVE, no 24h move", async () => {
    const seen = await render({ champion: "Matthew Fitzpatrick", schedule_status: "upcoming" });
    expect(seen.text).toContain("FedEx Open de France");
    expect(seen.liveChips).toBe(0);
    expect(seen.text).not.toContain("LIVE");
    expect(seen.text).not.toContain("24h");
    expect(seen.text).not.toContain("+17.9%");
    // The field itself is still listed: this change removes two live claims, no rows.
    expect(seen.text).toContain("Matthew Fitzpatrick");
    expect(seen.text).toContain("Jayden Schaper");
  });

  it("control: no champion at the same instant — the window still reads LIVE, with its 24h move", async () => {
    const seen = await render({ champion: null, schedule_status: "upcoming" });
    expect(seen.text).toContain("FedEx Open de France");
    expect(seen.liveChips).toBe(1);
    expect(seen.text).toContain("24h");
    expect(seen.text).toContain("+17.9%");
  });

  it("a schedule that says completed is over too, with or without a named champion", async () => {
    // With a champion: the shape `routes/golf.py` serves from a graded winner market.
    for (const champion of ["Matthew Fitzpatrick", null]) {
      const seen = await render({ champion, schedule_status: "completed" });
      expect(seen.text).toContain("FedEx Open de France");
      expect(seen.liveChips).toBe(0);
      expect(seen.text).not.toContain("24h");
    }
  });

  it("with no dates served, the page answers as the card does: live only when the schedule says in-progress", async () => {
    // The one answer that differs from the page's old calendar-only test, which
    // could not say LIVE without both dates. Same arm, same order as the card.
    const undated = { champion: null, start_date: null, end_date: null };
    expect((await render({ ...undated, schedule_status: "in-progress" })).liveChips).toBe(1);
    expect((await render({ ...undated, schedule_status: "upcoming" })).liveChips).toBe(0);
    expect((await render({ ...undated, schedule_status: "in-progress", champion: "Matthew Fitzpatrick" })).liveChips).toBe(0);
  });
});
