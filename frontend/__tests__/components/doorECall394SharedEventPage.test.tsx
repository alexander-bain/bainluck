import fs from "fs";
import path from "path";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";

const mockStreamRead = jest.fn(() => ({ data: undefined, connected: false }));
jest.mock("@/hooks/useGameMarketsStream", () => ({
  useGameMarketsStream: () => mockStreamRead(),
}));
jest.mock("next/dynamic", () => ({
  __esModule: true,
  default: () => function EmptyDynamic() {
    return null;
  },
}));

let mockEventPayload: unknown;
jest.mock("swr", () => ({
  __esModule: true,
  default: (key: unknown) => {
    const isEvent = Array.isArray(key) && key[0] === "event";
    return {
      data: isEvent ? mockEventPayload : undefined,
      error: undefined,
      isLoading: false,
      mutate: () => undefined,
    };
  },
}));

jest.mock("@/hooks", () => ({
  ...jest.requireActual("@/hooks"),
  __esModule: true,
  usePageTracking: () => undefined,
  useScrollDepth: () => undefined,
  useEngagementTime: () => undefined,
  usePinnedEvents: () => ({
    isPinned: () => false,
    togglePin: () => undefined,
    isMaxReached: false,
  }),
}));

jest.mock("@/hooks/useLiveEventStream", () => ({
  __esModule: true,
  useLiveEventStream: () => ({ frame: null, connected: false }),
}));

let mockSearchParams = new URLSearchParams();
jest.mock("next/navigation", () => ({
  __esModule: true,
  useRouter: () => ({ push: () => {}, replace: () => {}, prefetch: () => {} }),
  usePathname: () => "/events/15310172",
  useSearchParams: () => mockSearchParams,
  useParams: () => ({ id: "15310172" }),
}));

// eslint-disable-next-line @typescript-eslint/no-var-requires
const EventDetailPage = require("@/app/events/[id]/page").default;
// eslint-disable-next-line @typescript-eslint/no-var-requires
const { AnalyticsProvider } = require("@/components/Analytics");

const SAMPLE_EVENT = {
  id: 15310172,
  sport: "basketball_nba",
  sport_name: "NBA",
  home_team: "Redwood Stags",
  away_team: "Meadowlark Owls",
  commence_time: "2025-11-18T00:30:00Z",
  status: "scheduled",
  current_odds: {
    home_probability: 0.44,
    away_probability: 0.56,
    home_rendered_percent: 44,
    away_rendered_percent: 56,
    bookmaker_count: 8,
  },
  home_team_data: { name: "Redwood Stags", abbreviation: "STG" },
  away_team_data: { name: "Meadowlark Owls", abbreviation: "OWL" },
};

const PRODUCT_LINE =
  "One clean number, blended from algorithms, prediction markets and sportsbooks. Nothing to bet, nothing to buy.";

function drawPage(): string {
  return renderToStaticMarkup(
    React.createElement(
      AnalyticsProvider,
      null,
      React.createElement(EventDetailPage, { params: { id: "15310172" } }),
    ),
  );
}

describe("Call 394 (#14563): Door E shared-link line and /guess/start bridge on /events/[id]", () => {
  beforeEach(() => {
    mockEventPayload = SAMPLE_EVENT;
  });

  it("leaves ordinary /events/[id] visits unchanged with zero Door E intro or /guess/start bridge", () => {
    mockSearchParams = new URLSearchParams();
    const html = drawPage();

    expect(html).not.toContain(PRODUCT_LINE);
    expect(html).not.toContain('data-testid="shared-landing-more-discover"');
    expect(html).not.toContain('data-testid="shared-landing-door-e-intro"');
    expect(html).not.toContain('data-testid="shared-landing-guess-bridge"');
    expect(html).not.toContain('href="/guess/start"');
  });

  it.each(["utm_source=share", "shared=1"])(
    "shows the one-line explainer and a single /guess/start bridge when arriving via %s",
    (query) => {
      mockSearchParams = new URLSearchParams(query);
      const html = drawPage();

      expect(html).toContain('data-testid="shared-landing-more-discover"');
      expect(html).toContain('data-testid="shared-landing-door-e-intro"');
      expect(html).toContain(PRODUCT_LINE);
      expect(html).toContain('data-testid="shared-landing-guess-bridge"');
      expect(html.match(/href="\/guess\/start"/g)).toHaveLength(1);
      expect(html).not.toContain("Get the app");
    },
  );

  it("keeps all three GA4 page hooks on /events/[id]/page.tsx (#14563)", () => {
    const pageSrc = fs.readFileSync(
      path.join(__dirname, "..", "..", "app", "events", "[id]", "page.tsx"),
      "utf-8",
    );
    expect(pageSrc).toContain("usePageTracking(");
    expect(pageSrc).toContain("useScrollDepth(");
    expect(pageSrc).toContain("useEngagementTime(");
  });
});
