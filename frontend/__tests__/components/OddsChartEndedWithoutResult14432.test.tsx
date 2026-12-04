import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import OddsChart from "@/components/OddsChart";
import { computeSharedChartDomain } from "@/lib/eventKeyStats";
import type { EventHistoryResponse } from "@/lib/types";

jest.mock("@/components/Analytics/AnalyticsProvider", () => ({
  useAnalyticsContext: () => ({ track: () => undefined }),
}));

jest.mock("recharts", () => ({
  ...jest.requireActual("recharts"),
  ResponsiveContainer: ({ children }: { children: React.ReactElement }) =>
    React.cloneElement(children, { width: 390, height: 300 }),
}));

const kickoff = "2026-11-21T17:00:00Z";
const firstReading = "2026-11-21T18:30:00Z";
const lastReading = "2026-11-21T19:31:32Z";
const emptyReading = "2026-11-21T20:45:00Z";
const syntheticEdge = "2026-11-21T21:15:00Z";
const sportsbookReading = {
  over_under: null,
  projected_home_score: null,
  projected_away_score: null,
  bookmaker: "average",
};
const body: EventHistoryResponse = {
  event_id: 1,
  home_team: "Home",
  away_team: "Away",
  status: "suspended",
  points: 3,
  history: [
    { ...sportsbookReading, timestamp: firstReading, home_probability: 0.59, away_probability: 0.41, valid_until: syntheticEdge },
    { ...sportsbookReading, timestamp: lastReading, home_probability: 0.67, away_probability: 0.33 },
    { ...sportsbookReading, timestamp: emptyReading, home_probability: null, away_probability: null },
  ],
  win_prob_history: {
    polymarket: [
      { timestamp: firstReading, home_probability: 0.59, away_probability: 0.41 },
      { timestamp: syntheticEdge, home_probability: 0.99, away_probability: 0.01, live_edge: true },
    ],
  },
  aggregate_line: [
    { timestamp: firstReading, home_probability: 0.59 },
    { timestamp: lastReading, home_probability: 0.67 },
    { timestamp: syntheticEdge, home_probability: 0.99 },
  ],
};

describe("#14432 the ended-game chart stops at a reported point", () => {
  beforeEach(() => jest.useFakeTimers({ now: new Date("2026-11-22T12:00:00Z") }));
  afterEach(() => jest.useRealTimers());

  it.each(["all", "live"] as const)("clips null readings, carry, the synthetic edge and late markers in the %s range", (range) => {
    const domain = computeSharedChartDomain(
      body, range, "suspended", kickoff, "icehockey_ahl", null, syntheticEdge, true,
    )!;
    const html = renderToStaticMarkup(<OddsChart
      homeTeam={body.home_team}
      awayTeam={body.away_team}
      history={body.history}
      winProbHistory={body.win_prob_history}
      aggregateLine={body.aggregate_line}
      eventStatus="suspended"
      commenceTime={kickoff}
      externalTimeRange={range}
      chartStartTime={domain.start}
      chartEndTime={domain.end}
      sharedTicks={domain.ticks}
      chartLabelFormat={domain.labelFormat}
      periodBoundaries={[{ label: "P3", timestamp: syntheticEdge }]}
      endedWithoutResult
    />);

    expect(domain.end).toBe("2026-11-21T19:31:32.000Z");
    expect(html).toContain('data-callout-label="67%"');
    expect(html).toContain(`data-chart-endpoint-at="${lastReading}"`);
    const lastMinute = Date.parse("2026-11-21T19:31:00Z");
    expect(html).toContain(`data-drawn-extent="${Date.parse(firstReading)},${lastMinute}"`);
    expect(html).toMatch(new RegExp(`data-category-span="\\d+,${lastMinute},\\d+"`));
  });

  it("keeps a lone pregame reading when every later point is synthetic", () => {
    const domain = computeSharedChartDomain(
      { ...body, history: body.history.slice(0, 1) },
      "live", "suspended", lastReading, "icehockey_ahl", null, syntheticEdge, true,
    )!;
    expect(domain.start).toBe("2026-11-21T18:30:00.000Z");
    expect(domain.end).toBe(domain.start);
  });

  it("paints the last percentage above the recorded-reading marks", () => {
    const lastPoint = { ...body.history[1], home_probability: 0.92, away_probability: 0.08 };
    const html = renderToStaticMarkup(<OddsChart
      history={[body.history[0], lastPoint]}
      homeTeam="St. Louis CITY SC"
      awayTeam="Los Angeles FC"
      sportKey="soccer_usa_mls"
      commenceTime={kickoff}
      eventStatus="suspended"
      externalTimeRange="live"
      chartEndTime={lastReading}
      endedWithoutResult
      atlasMode
    />);

    const readingMark = html.lastIndexOf('data-testid="atlas-chart-recorded-mark"');
    const callout = html.indexOf('data-testid="odds-chart-end-callout"');
    expect(readingMark).toBeGreaterThan(-1);
    expect(callout).toBeGreaterThan(readingMark);
    expect(html.slice(callout)).toContain(">92%</text>");
  });
});
