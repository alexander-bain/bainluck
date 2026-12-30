/**
 * #12656 (175: A) — a market the venue voided says "Voided · neither side won",
 * and shows no chance.
 *
 * The real market page is drawn on made-up markets, and the header, the rows and
 * the chart's caption are read together, because the fault was a page that called
 * a voided match settled and printed 47% beside one side.
 */
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";

let mockQuery = "";
jest.mock("next/navigation", () => ({
  useSearchParams: () => new URLSearchParams(mockQuery),
  useRouter: () => ({ replace: () => {}, push: () => {} }),
}));

let mockMarket: unknown = null;
let mockHistory: unknown = undefined;
jest.mock("swr", () => ({
  __esModule: true,
  default: (key: unknown) => {
    const tag = Array.isArray(key) ? key[0] : key;
    const data =
      tag === "futures-market" ? mockMarket : tag === "futures-history" ? mockHistory : undefined;
    return { data, error: null, isLoading: false, mutate: () => {} };
  },
}));
jest.mock("@/hooks", () => ({
  usePageTracking: () => {},
  useScrollDepth: () => {},
  useEngagementTime: () => {},
  usePinnedFutures: () => ({ isPinned: () => false, togglePin: () => {}, isMaxReached: false }),
}));
jest.mock("@/components/Analytics", () => ({
  useAnalyticsContext: () => ({ track: () => {} }),
}));

import FuturesDetailPage from "../app/futures/[id]/page";
import FuturesCard from "@/components/FuturesCard";
import { outcomeRowVerdict } from "@/components/futures/OutcomeRow";
import { VOIDED_LABEL } from "@/lib/settledResultDisplay";
import type { FuturesMarket, SettlementDisplay } from "@/lib/types";

const VOID: SettlementDisplay = { verdict: "void", basis: "venue_voided" };
const UNKNOWN: SettlementDisplay = { verdict: "unknown", basis: "stepped_payout_series" };

type Leg = { chance: number | null; won?: boolean | null; source?: string | null; says?: SettlementDisplay };

function draw(home: Leg, away: Leg): string {
  const leg = (id: number, name: string, l: Leg) => ({
    id,
    name,
    probability: l.chance,
    american_odds: null,
    rank: id,
    rank_change_24h: null,
    probability_change_24h: null,
    opening_probability: 0.5,
    opening_american_odds: null,
    is_winner: l.won ?? null,
    resolution_source: l.source ?? null,
    last_updated: "2020-02-14T18:00:00+00:00",
    ...(l.says ? { settlement_display: l.says } : {}),
  });
  const outcomes = [leg(1, "Harbor Gulls", home), leg(2, "Pine Owls", away)];
  mockMarket = {
    id: 12656,
    name: "Harbor Gulls vs Pine Owls",
    description: null,
    sport: "soccer_other",
    sport_name: "Other Soccer",
    category: "game",
    llm_sport_category: "soccer",
    status: "resolved",
    source: "kalshi",
    external_id: "KXMADEUPMATCH-20FEB14",
    market_type: "winner",
    mutually_exclusive: true,
    commence_time: "2020-02-14T18:00:00+00:00",
    resolution_date: "2020-02-15T18:00:00+00:00",
    outcomes,
    outcome_count: 2,
    bookmakers: ["kalshi"],
    category_tags: [],
    created_at: "2020-02-10T18:00:00+00:00",
    updated_at: "2020-02-15T18:00:00+00:00",
  };
  mockHistory = {
    market_id: 12656,
    market_name: "Harbor Gulls vs Pine Owls",
    hours: 720,
    sparse: false,
    outcomes: outcomes.map((o) => ({
      outcome_id: o.id,
      name: o.name,
      history: [
        { timestamp: "2020-02-13T18:00:00Z", probability: 0.5, american_odds: null, bookmaker: "kalshi" },
        { timestamp: "2020-02-14T12:00:00Z", probability: 0.47, american_odds: null, bookmaker: "kalshi" },
      ],
    })),
  };
  return renderToStaticMarkup(<FuturesDetailPage params={{ id: "12656" }} />);
}

/** The page's second layout, opened with `?atlas=1`. */
function drawTheSecondLayout(home: Leg, away: Leg): string {
  mockQuery = "atlas=1";
  try {
    return draw(home, away);
  } finally {
    mockQuery = "";
  }
}

/** The same market as a card in a reader's pinned list, which is fed the same answer. */
function drawInTheList(home: Leg, away: Leg): string {
  draw(home, away);
  return renderToStaticMarkup(<FuturesCard market={mockMarket as FuturesMarket} isPinned />);
}

/** The words in the first element with this test id, or null when it is not drawn. */
function words(html: string, id: string): string | null {
  const m = new RegExp(`data-testid="${id}"[^>]*>([^<]*)<`).exec(html);
  return m ? m[1].trim() : null;
}
const rows = (html: string) =>
  html.split('data-testid="outcome-row"').slice(1).map((r) => r.split("</section>")[0]);

describe("a voided market", () => {
  const html = () => draw({ chance: null, says: VOID }, { chance: null, says: VOID });

  it("says the ruled words in the header, on both rows and under the chart", () => {
    const h = html();
    expect(VOIDED_LABEL).toBe("Voided · neither side won");
    expect(words(h, "hero-resolved-chip")).toBe("Resolved");
    expect(words(h, "hero-result-unknown")).toBe(VOIDED_LABEL);
    expect(rows(h)).toHaveLength(2);
    for (const row of rows(h)) expect(words(row, "outcome-result-unknown")).toBe(VOIDED_LABEL);
    expect(words(h, "futures-settled-caption")).toBe(
      "Voided · neither side won; chart shows recorded probabilities.",
    );
    expect(h).not.toContain("Result unknown");
  });

  it("shows no chance on a row, crowns nobody, and folds nobody away", () => {
    const h = html();
    for (const row of rows(h)) {
      expect(row).not.toMatch(/\d%/);
      expect(row).not.toContain('data-testid="outcome-price"');
      expect(row).not.toContain('data-testid="outcome-open"');
      expect(row).not.toContain('data-testid="outcome-verdict"');
    }
    expect(h).not.toContain('data-testid="hero-percent"');
    expect(h).not.toContain('data-testid="hero-resolved-name"');
    expect(h).not.toContain('data-testid="futures-more-outcomes"');
  });

  it("crowns nobody even when our own grader had picked a side", () => {
    const guess = { won: true, source: "binary_higher_wins", says: VOID };
    const h = draw({ chance: null, ...guess }, { chance: null, ...guess, won: false });
    expect(h).not.toContain('data-testid="hero-resolved-name"');
    expect(words(h, "hero-result-unknown")).toBe(VOIDED_LABEL);
    expect(outcomeRowVerdict({ is_winner: true, resolution_source: "game_score", settlement_display: VOID }, true)).toBeNull();
  });
});

describe("a voided market in the page's second layout", () => {
  const body = (html: string, id: string) =>
    html.includes(`data-testid="${id}"`) ? html.split(`data-testid="${id}"`)[1].split("</section>")[0] : null;

  it("says the ruled words in the header, beside both names and under the chart", () => {
    const h = drawTheSecondLayout({ chance: null, says: VOID }, { chance: null, says: VOID });
    expect(words(h, "hero-result-unknown")).toBe(VOIDED_LABEL);
    const list = body(h, "atlas-voided-body") ?? "";
    expect(list.split('data-testid="atlas-voided-row"')).toHaveLength(3);
    expect(list.split(VOIDED_LABEL)).toHaveLength(3);
    for (const name of ["Harbor Gulls", "Pine Owls"]) expect(list).toContain(name);
    expect(list).not.toMatch(/\d%/);
    expect(body(h, "atlas-duel-body")).toBeNull();
    expect(words(h, "futures-settled-caption")).toContain(VOIDED_LABEL);
  });

  it("still draws a graded market, and one nobody can call, as it did", () => {
    const graded = drawTheSecondLayout(
      { chance: 1, won: true, source: "api_settlement" },
      { chance: 0, won: false, source: "api_settlement" },
    );
    expect(body(graded, "atlas-duel-body")).toContain("✓ Won");
    const unknown = drawTheSecondLayout({ chance: 0.47, says: UNKNOWN }, { chance: 0.53, says: UNKNOWN });
    expect(body(unknown, "atlas-duel-body")).toContain("No recent probability");
    for (const h of [graded, unknown]) expect(h).not.toContain("Voided");
  });
});

describe("a voided market in a reader's pinned list", () => {
  it("says the ruled words once, with both names and no chance", () => {
    const h = drawInTheList({ chance: null, says: VOID }, { chance: null, says: VOID });
    expect(h.split(VOIDED_LABEL)).toHaveLength(2);
    expect(h).toContain("Harbor Gulls");
    expect(h).toContain("Pine Owls");
    expect(h).not.toMatch(/\d%/);
    expect(h).not.toContain('role="progressbar"');
  });

  it("puts no ✓ beside a side our own grader had picked", () => {
    const guess = { source: "binary_higher_wins", says: VOID };
    const h = drawInTheList({ chance: null, won: true, ...guess }, { chance: null, won: false, ...guess });
    expect(h).toContain(VOIDED_LABEL);
    expect(h).not.toContain("✓");
  });

  it("leaves a graded card and an unknown one as they were", () => {
    const graded = drawInTheList(
      { chance: 1, won: true, source: "api_settlement" },
      { chance: 0, won: false, source: "api_settlement" },
    );
    expect(graded).toContain("Won");
    expect(graded).toContain("Lost");
    const unknown = drawInTheList({ chance: 0.47, says: UNKNOWN }, { chance: 0.53, says: UNKNOWN });
    expect(unknown).toContain("47%");
    for (const h of [graded, unknown]) expect(h).not.toContain("Voided");
  });
});

describe("its neighbours are untouched", () => {
  it("a graded market still names its winner", () => {
    const h = draw(
      { chance: 1, won: true, source: "api_settlement" },
      { chance: 0, won: false, source: "api_settlement" },
    );
    expect(words(h, "hero-resolved-name")).toBe("Harbor Gulls");
    expect(rows(h).map((r) => words(r, "outcome-verdict"))).toEqual(["Won", "Lost"]);
    expect(h).not.toContain("Voided");
  });

  it("a result nobody knows still says so, with its last recorded chance", () => {
    const h = draw({ chance: 0.47, says: UNKNOWN }, { chance: 0.53, says: UNKNOWN });
    expect(words(h, "hero-result-unknown")).toBe("Result unknown");
    for (const row of rows(h)) {
      expect(words(row, "outcome-result-unknown")).toBe("Result unknown");
      expect(row).toContain("Last recorded");
    }
    expect(h).not.toContain("Voided");
  });
});
