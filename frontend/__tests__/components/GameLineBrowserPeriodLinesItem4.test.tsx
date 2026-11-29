/** @jest-environment jsdom */
import React, { act } from "react";
import { createRoot } from "react-dom/client";
import GameLineBrowser from "@/components/event/GameLineBrowser";
import { PERIOD_ROW_SUM_NOTE } from "@/lib/gameLineBrowserRows";
import type { GameMarketsResponse } from "@/lib/api";

(
  globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }
).IS_REACT_ACT_ENVIRONMENT = true;

let host: HTMLDivElement;
let root: ReturnType<typeof createRoot>;

beforeEach(() => {
  host = document.createElement("div");
  document.body.append(host);
  root = createRoot(host);
});

afterEach(() => {
  act(() => root.unmount());
  host.remove();
});

function render(node: React.ReactNode) {
  act(() => root.render(node));
}

function openDisclosure() {
  const details = host.querySelector("details");
  expect(details).not.toBeNull();
  act(() => {
    details!.open = true;
  });
}

function switchTab(label: string) {
  const btn = Array.from(host.querySelectorAll("button")).find(
    (b) => b.textContent?.trim() === label,
  );
  expect(btn).toBeDefined();
  act(() => btn!.click());
}

describe("Item 4: GameLineBrowser ('Team scoring & period lines')", () => {
  test("consolidates 1Q..4Q and 1H into one row per period in game order (1Q, 2Q, 1H, 3Q, 4Q) with both teams and Tie, no venue, no Moneyline, no matchup title", () => {
    // Out-of-order mix of 3-way Kalshi quarter winners + 2-way Polymarket period moneylines,
    // matching real 15176004 (New Orleans Saints @ Cincinnati Bengals) wire shape.
    const data = {
      event_id: 15176004,
      away_team: "New Orleans Saints",
      home_team: "Cincinnati Bengals",
      status: "scheduled",
      team_totals: [
        {
          market_name: "New Orleans vs Cincinnati: Team Total",
          outcome_name: "New Orleans over 17.5 points",
          threshold: 17.5,
          over_probability: 0.44,
          source: "kalshi",
          market_type: "team_total",
          movement: null,
        },
      ],
      period_markets: [
        // 4Q out of order + overlapping 2-way Polymarket
        {
          market_name: "New Orleans vs Cincinnati: 4th Quarter Winner",
          outcome_name: "Cincinnati",
          threshold: null,
          probability: 0.53,
          source: "kalshi",
          market_type: "quarter_winner",
          period: "4Q",
        },
        {
          market_name: "New Orleans vs Cincinnati: 4th Quarter Winner",
          outcome_name: "Tie",
          threshold: null,
          probability: 0.125,
          source: "kalshi",
          market_type: "quarter_winner",
          period: "4Q",
        },
        {
          market_name: "New Orleans vs Cincinnati: 4th Quarter Winner",
          outcome_name: "New Orleans",
          threshold: null,
          probability: 0.31,
          source: "kalshi",
          market_type: "quarter_winner",
          period: "4Q",
        },
        {
          market_name: "Saints vs. Bengals: 4Q Moneyline",
          outcome_name: "Bengals",
          threshold: null,
          probability: 0.605,
          source: "polymarket",
          market_type: "quarter_winner",
          period: "4Q",
        },
        {
          market_name: "Saints vs. Bengals: 4Q Moneyline",
          outcome_name: "Saints",
          threshold: null,
          probability: 0.395,
          source: "polymarket",
          market_type: "quarter_winner",
          period: "4Q",
        },
        // 1H 2-way Moneyline
        {
          market_name: "Saints vs. Bengals: 1H Moneyline",
          outcome_name: "Bengals",
          threshold: null,
          probability: 0.75,
          source: "polymarket",
          market_type: "half_winner",
          period: "1H",
        },
        {
          market_name: "Saints vs. Bengals: 1H Moneyline",
          outcome_name: "Saints",
          threshold: null,
          probability: 0.25,
          source: "polymarket",
          market_type: "half_winner",
          period: "1H",
        },
        // 3Q spread + 3Q winner
        {
          market_name: "New Orleans vs Cincinnati: 3rd Quarter Winner",
          outcome_name: "New Orleans",
          threshold: null,
          probability: 0.29,
          source: "kalshi",
          market_type: "quarter_winner",
          period: "3Q",
        },
        {
          market_name: "New Orleans vs Cincinnati: 3rd Quarter Winner",
          outcome_name: "Cincinnati",
          threshold: null,
          probability: 0.525,
          source: "kalshi",
          market_type: "quarter_winner",
          period: "3Q",
        },
        {
          market_name: "New Orleans vs Cincinnati: 3rd Quarter Winner",
          outcome_name: "Tie",
          threshold: null,
          probability: 0.17,
          source: "kalshi",
          market_type: "quarter_winner",
          period: "3Q",
        },
        {
          market_name: "1Q Spread: Saints (-2.5)",
          outcome_name: "Saints",
          threshold: null,
          probability: 0.28,
          source: "polymarket",
          market_type: "quarter_spread",
          period: "1Q",
        },
        // 2Q winner
        {
          market_name: "New Orleans vs Cincinnati: 2nd Quarter Winner",
          outcome_name: "Tie",
          threshold: null,
          probability: 0.105,
          source: "kalshi",
          market_type: "quarter_winner",
          period: "2Q",
        },
        {
          market_name: "New Orleans vs Cincinnati: 2nd Quarter Winner",
          outcome_name: "Cincinnati",
          threshold: null,
          probability: 0.62,
          source: "kalshi",
          market_type: "quarter_winner",
          period: "2Q",
        },
        {
          market_name: "New Orleans vs Cincinnati: 2nd Quarter Winner",
          outcome_name: "New Orleans",
          threshold: null,
          probability: 0.25,
          source: "kalshi",
          market_type: "quarter_winner",
          period: "2Q",
        },
        // 1Q winner + overlapping 2-way Polymarket 1Q Moneyline
        {
          market_name: "Saints vs. Bengals: 1Q Moneyline",
          outcome_name: "Bengals",
          threshold: null,
          probability: 0.67,
          source: "polymarket",
          market_type: "quarter_winner",
          period: "1Q",
        },
        {
          market_name: "Saints vs. Bengals: 1Q Moneyline",
          outcome_name: "Saints",
          threshold: null,
          probability: 0.33,
          source: "polymarket",
          market_type: "quarter_winner",
          period: "1Q",
        },
        {
          market_name: "New Orleans vs Cincinnati: 1st Quarter Winner",
          outcome_name: "Cincinnati",
          threshold: null,
          probability: 0.54,
          source: "kalshi",
          market_type: "quarter_winner",
          period: "1Q",
        },
        {
          market_name: "New Orleans vs Cincinnati: 1st Quarter Winner",
          outcome_name: "New Orleans",
          threshold: null,
          probability: 0.23,
          source: "kalshi",
          market_type: "quarter_winner",
          period: "1Q",
        },
        {
          market_name: "New Orleans vs Cincinnati: 1st Quarter Winner",
          outcome_name: "Tie",
          threshold: null,
          probability: 0.195,
          source: "kalshi",
          market_type: "quarter_winner",
          period: "1Q",
        },
      ],
    } as unknown as GameMarketsResponse;

    render(<GameLineBrowser data={data} status="scheduled" sport="americanfootball_nfl" />);
    openDisclosure();

    // Team scoring should have stripped the repeated "New Orleans vs Cincinnati: " prefix and hidden venue
    const teamScoringRows = Array.from(host.querySelectorAll("div.py-3"));
    expect(teamScoringRows).toHaveLength(1);
    expect(teamScoringRows[0].children[0].textContent).toBe("Team Total");
    expect(host.textContent).not.toMatch(/\b(?:kalshi|polymarket|moneyline)\b/i);
    // Point 1: while viewing Team scoring, the Periods non-100 note is not rendered on screen.
    expect(host.querySelector('[data-testid="period-row-sum-note"]')).toBeNull();

    switchTab("Periods");

    const rows = Array.from(host.querySelectorAll("div.py-3"));
    expect(rows).toHaveLength(6); // 5 consolidated period-winner rows + 1 spread row

    const titles = rows.map((r) => r.children[0].textContent);
    expect(titles).toEqual([
      "First quarter",
      "Second quarter",
      "First half",
      "Third quarter",
      "Fourth quarter",
      "1Q Spread: Saints (-2.5)",
    ]);

    // Point 2: consistent page team names ("Saints" / "Bengals") across ALL rows (quarters AND halves).
    expect(rows[0].children[1].textContent).toBe(
      "Saints23%Bengals54%Tie20%",
    );
    expect(rows[1].children[1].textContent).toBe(
      "Saints25%Bengals62%Tie11%",
    );
    expect(rows[2].children[1].textContent).toBe("Saints25%Bengals75%");
    expect(rows[3].children[1].textContent).toBe(
      "Saints29%Bengals53%Tie17%",
    );
    expect(rows[4].children[1].textContent).toBe(
      "Saints31%Bengals53%Tie13%",
    );

    // Point 1: rows 1Q (97) and 2Q (98) do not sum to 100 -> render explanation once under Periods.
    const notes = host.querySelectorAll('[data-testid="period-row-sum-note"]');
    expect(notes).toHaveLength(1);
    expect(notes[0].textContent).toBe(PERIOD_ROW_SUM_NOTE);

    const periodText = host.textContent || "";
    expect(periodText).not.toMatch(/\b(?:kalshi|polymarket)\b/i);
    expect(periodText).not.toMatch(/moneyline/i);
    expect(periodText).not.toContain("New Orleans vs Cincinnati");
    expect(periodText).not.toContain("Saints vs. Bengals");
  });

  test("settled period winners (14792841 Michigan @ Ohio St.) render one row per quarter with Won/Lost verdicts on each team and Tie", () => {
    const data = {
      event_id: 14792841,
      away_team: "Michigan Wolverines",
      home_team: "Ohio State Buckeyes",
      status: "completed",
      team_totals: [],
      period_markets: [
        {
          market_name: "Michigan vs Ohio St.: 1st Quarter Winner",
          outcome_name: "Ohio St.",
          threshold: null,
          probability: 0.99,
          source: "kalshi",
          market_type: "quarter_winner",
          period: "1Q",
          is_winner: true,
          resolution_source: "api_settlement",
        },
        {
          market_name: "Michigan vs Ohio St.: 1st Quarter Winner",
          outcome_name: "Tie",
          threshold: null,
          probability: 0.03,
          source: "kalshi",
          market_type: "quarter_winner",
          period: "1Q",
          is_winner: false,
          resolution_source: "api_settlement",
        },
        {
          market_name: "Michigan vs Ohio St.: 1st Quarter Winner",
          outcome_name: "Michigan",
          threshold: null,
          probability: 0.01,
          source: "kalshi",
          market_type: "quarter_winner",
          period: "1Q",
          is_winner: false,
          resolution_source: "api_settlement",
        },
        {
          market_name: "Michigan vs Ohio St.: 2nd Quarter Winner",
          outcome_name: "Ohio St.",
          threshold: null,
          probability: 1.0,
          source: "kalshi",
          market_type: "quarter_winner",
          period: "2Q",
          is_winner: true,
          resolution_source: "api_settlement",
        },
        {
          market_name: "Michigan vs Ohio St.: 2nd Quarter Winner",
          outcome_name: "Michigan",
          threshold: null,
          probability: null,
          source: "kalshi",
          market_type: "quarter_winner",
          period: "2Q",
          is_winner: false,
          resolution_source: "api_settlement",
        },
        {
          market_name: "Michigan vs Ohio St.: 2nd Quarter Winner",
          outcome_name: "Tie",
          threshold: null,
          probability: null,
          source: "kalshi",
          market_type: "quarter_winner",
          period: "2Q",
          is_winner: false,
          resolution_source: "api_settlement",
        },
      ],
    } as unknown as GameMarketsResponse;

    render(<GameLineBrowser data={data} status="completed" sport="americanfootball_ncaaf" />);
    const rows = Array.from(host.querySelectorAll("div.py-3"));
    expect(rows).toHaveLength(2);
    expect(rows.map((r) => r.children[0].textContent)).toEqual([
      "First quarter",
      "Second quarter",
    ]);
    // Ordered Away (Michigan), Home (Ohio State), Tie using college team short names
    expect(rows[0].children[1].textContent).toBe(
      "MichiganLostOhio StateWonTieLost",
    );
    expect(rows[1].children[1].textContent).toBe(
      "MichiganLostOhio StateWonTieLost",
    );
    // Settled rows carry no non-100 probability-sum note.
    expect(host.querySelector('[data-testid="period-row-sum-note"]')).toBeNull();
    expect(rows[0].querySelectorAll('[data-testid="outcome-verdict"]')).toHaveLength(
      3,
    );
    expect(rows[0].querySelector("strong")).toBeNull();
    expect(host.textContent).not.toMatch(/\b(?:kalshi|polymarket|moneyline)\b/i);
    expect(host.textContent).not.toContain("Michigan vs Ohio St.");
  });

  test("live stale period quotes are withheld cleanly rather than showing pregame prices", () => {
    const NOW = Date.parse("2026-11-28T20:00:00Z");
    const nowSpy = jest.spyOn(Date, "now").mockReturnValue(NOW);
    try {
      const data = {
        event_id: 999,
        away_team: "Away Team",
        home_team: "Home Team",
        status: "in_progress",
        team_totals: [],
        period_markets: [
          {
            market_name: "Away Team vs Home Team: 1st Quarter Winner",
            outcome_name: "Away Team",
            threshold: null,
            probability: 0.45,
            source: "kalshi",
            market_type: "quarter_winner",
            period: "1Q",
            observed_at: "2026-11-28T17:00:00Z", // 3h old pregame quote
          },
          {
            market_name: "Away Team vs Home Team: 1st Quarter Winner",
            outcome_name: "Home Team",
            threshold: null,
            probability: 0.4,
            source: "kalshi",
            market_type: "quarter_winner",
            period: "1Q",
            observed_at: "2026-11-28T17:00:00Z",
          },
          {
            market_name: "Away Team vs Home Team: 1st Quarter Winner",
            outcome_name: "Tie",
            threshold: null,
            probability: 0.15,
            source: "kalshi",
            market_type: "quarter_winner",
            period: "1Q",
            observed_at: "2026-11-28T17:00:00Z",
          },
        ],
      } as unknown as GameMarketsResponse;

      render(<GameLineBrowser data={data} status="in_progress" atlasMode />);
      const row = host.querySelector('div.py-3[data-quote="stale"]');
      expect(row).not.toBeNull();
      expect(row!.querySelector("strong")).toBeNull();
      expect(
        row!.querySelectorAll('[data-testid="atlas-no-recent-probability"]'),
      ).toHaveLength(3);
    } finally {
      nowSpy.mockRestore();
    }
  });

  test("picks one market deterministically by most-recent observation when two sources quote the same period (never averages in the browser)", () => {
    const buildData = (kalshiTs: string, polyTs: string) =>
      ({
        event_id: 15176004,
        away_team: "New Orleans Saints",
        home_team: "Cincinnati Bengals",
        status: "scheduled",
        team_totals: [],
        period_markets: [
          {
            market_name: "New Orleans vs Cincinnati: 1st Quarter Winner",
            outcome_name: "New Orleans",
            threshold: null,
            probability: 0.3,
            source: "kalshi",
            market_type: "quarter_winner",
            period: "1Q",
            observed_at: kalshiTs,
          },
          {
            market_name: "New Orleans vs Cincinnati: 1st Quarter Winner",
            outcome_name: "Cincinnati",
            threshold: null,
            probability: 0.5,
            source: "kalshi",
            market_type: "quarter_winner",
            period: "1Q",
            observed_at: kalshiTs,
          },
          {
            market_name: "New Orleans vs Cincinnati: 1st Quarter Winner",
            outcome_name: "Tie",
            threshold: null,
            probability: 0.2,
            source: "kalshi",
            market_type: "quarter_winner",
            period: "1Q",
            observed_at: kalshiTs,
          },
          {
            market_name: "Saints vs. Bengals: 1Q Result",
            outcome_name: "Saints",
            threshold: null,
            probability: 0.4,
            source: "polymarket",
            market_type: "quarter_winner",
            period: "1Q",
            observed_at: polyTs,
          },
          {
            market_name: "Saints vs. Bengals: 1Q Result",
            outcome_name: "Bengals",
            threshold: null,
            probability: 0.45,
            source: "polymarket",
            market_type: "quarter_winner",
            period: "1Q",
            observed_at: polyTs,
          },
          {
            market_name: "Saints vs. Bengals: 1Q Result",
            outcome_name: "Tie",
            threshold: null,
            probability: 0.15,
            source: "polymarket",
            market_type: "quarter_winner",
            period: "1Q",
            observed_at: polyTs,
          },
        ],
      }) as unknown as GameMarketsResponse;

    // Polymarket newer -> selects 40% / 45% / 15% (not average 35%/48%/18% and not first-source 30%/50%/20%)
    render(
      <GameLineBrowser
        data={buildData("2026-11-28T12:00:00Z", "2026-11-28T12:05:00Z")}
        status="scheduled"
        sport="americanfootball_nfl"
      />,
    );
    expect(host.querySelector("div.py-3")!.children[1].textContent).toBe(
      "Saints40%Bengals45%Tie15%",
    );
    // Exact sum = 100 -> no non-100 explanation note
    expect(host.querySelector('[data-testid="period-row-sum-note"]')).toBeNull();

    // Flip timestamps so Kalshi is newer -> selects 30% / 50% / 20%
    render(
      <GameLineBrowser
        data={buildData("2026-11-28T12:10:00Z", "2026-11-28T12:05:00Z")}
        status="scheduled"
        sport="americanfootball_nfl"
      />,
    );
    expect(host.querySelector("div.py-3")!.children[1].textContent).toBe(
      "Saints30%Bengals50%Tie20%",
    );
  });

  test("takes the most recently read source verdict when two sources disagree on settled outcome (Won does not blindly beat Lost)", () => {
    const data = {
      event_id: 14792841,
      away_team: "Michigan Wolverines",
      home_team: "Ohio State Buckeyes",
      status: "completed",
      team_totals: [],
      period_markets: [
        // Older source says away Won, home Lost
        {
          market_name: "Michigan vs Ohio St.: 1st Quarter Winner",
          outcome_name: "Michigan",
          threshold: null,
          probability: null,
          source: "kalshi",
          market_type: "quarter_winner",
          period: "1Q",
          is_winner: true,
          resolution_source: "api_settlement",
          observed_at: "2026-11-28T12:00:00Z",
        },
        {
          market_name: "Michigan vs Ohio St.: 1st Quarter Winner",
          outcome_name: "Ohio St.",
          threshold: null,
          probability: null,
          source: "kalshi",
          market_type: "quarter_winner",
          period: "1Q",
          is_winner: false,
          resolution_source: "api_settlement",
          observed_at: "2026-11-28T12:00:00Z",
        },
        {
          market_name: "Michigan vs Ohio St.: 1st Quarter Winner",
          outcome_name: "Tie",
          threshold: null,
          probability: null,
          source: "kalshi",
          market_type: "quarter_winner",
          period: "1Q",
          is_winner: false,
          resolution_source: "api_settlement",
          observed_at: "2026-11-28T12:00:00Z",
        },
        // Newer source says away Lost, home Won
        {
          market_name: "Wolverines vs Buckeyes: 1Q Winner",
          outcome_name: "Wolverines",
          threshold: null,
          probability: null,
          source: "polymarket",
          market_type: "quarter_winner",
          period: "1Q",
          is_winner: false,
          resolution_source: "api_settlement",
          observed_at: "2026-11-28T12:05:00Z",
        },
        {
          market_name: "Wolverines vs Buckeyes: 1Q Winner",
          outcome_name: "Buckeyes",
          threshold: null,
          probability: null,
          source: "polymarket",
          market_type: "quarter_winner",
          period: "1Q",
          is_winner: true,
          resolution_source: "api_settlement",
          observed_at: "2026-11-28T12:05:00Z",
        },
        {
          market_name: "Wolverines vs Buckeyes: 1Q Winner",
          outcome_name: "Tie",
          threshold: null,
          probability: null,
          source: "polymarket",
          market_type: "quarter_winner",
          period: "1Q",
          is_winner: false,
          resolution_source: "api_settlement",
          observed_at: "2026-11-28T12:05:00Z",
        },
      ],
    } as unknown as GameMarketsResponse;

    render(
      <GameLineBrowser
        data={data}
        status="completed"
        sport="americanfootball_ncaaf"
      />,
    );
    const row = host.querySelector("div.py-3")!;
    expect(row.children[1].textContent).toBe("MichiganLostOhio StateWonTieLost");
  });

  test("strips Moneyline jargon to Winner on non-canonical titles, hides live probabilities once one side won, and keeps unmatched third side label verbatim", () => {
    const NOW = Date.parse("2026-11-28T20:00:00Z");
    const nowSpy = jest.spyOn(Date, "now").mockReturnValue(NOW);
    try {
      const data = {
        event_id: 15176004,
        away_team: "New Orleans Saints",
        home_team: "Cincinnati Bengals",
        status: "in_progress",
        team_totals: [
          {
            market_name: "New Orleans vs Cincinnati: First Drive Moneyline",
            outcome_name: "New Orleans over 0.5",
            threshold: 0.5,
            over_probability: 0.41,
            source: "kalshi",
            market_type: "team_total",
            observed_at: "2026-11-28T19:59:30Z",
          },
        ],
        period_markets: [
          {
            market_name: "New Orleans vs Cincinnati: First Quarter Winner",
            outcome_name: "Cincinnati",
            threshold: null,
            probability: null,
            source: "kalshi",
            market_type: "quarter_winner",
            period: "1Q",
            is_winner: true,
            resolution_source: "api_settlement",
            observed_at: "2026-11-28T19:59:30Z",
          },
          {
            market_name: "New Orleans vs Cincinnati: First Quarter Winner",
            outcome_name: "New Orleans",
            threshold: null,
            probability: 0.05,
            source: "kalshi",
            market_type: "quarter_winner",
            period: "1Q",
            is_winner: null,
            observed_at: "2026-11-28T19:59:30Z",
          },
          {
            market_name: "New Orleans vs Cincinnati: First Quarter Winner",
            outcome_name: "Neither side scores",
            threshold: null,
            probability: 0.03,
            source: "kalshi",
            market_type: "quarter_winner",
            period: "1Q",
            is_winner: null,
            observed_at: "2026-11-28T19:59:30Z",
          },
        ],
      } as unknown as GameMarketsResponse;

      render(
        <GameLineBrowser
          data={data}
          status="in_progress"
          sport="americanfootball_nfl"
        />,
      );
      openDisclosure();
      // Team scoring Moneyline -> Winner (not Moneyline)
      const teamRow = host.querySelector("div.py-3")!;
      expect(teamRow.children[0].textContent).toBe("First Drive Winner");
      expect(host.textContent).not.toMatch(/moneyline/i);

      // Periods: Bengals won during live game -> no 5% or 3% beside Saints or unmatched label
      switchTab("Periods");
      const periodRow = host.querySelector("div.py-3")!;
      expect(periodRow.children[1].textContent).toBe(
        "SaintsBengalsWonNeither side scores",
      );
      expect(periodRow.querySelector("strong")).toBeNull();
    } finally {
      nowSpy.mockRestore();
    }
  });

  test("keeps a three-way period market over a newer two-way market so Tie stays on the row", () => {
    const data = {
      event_id: 15176004,
      away_team: "New Orleans Saints",
      home_team: "Cincinnati Bengals",
      status: "scheduled",
      team_totals: [],
      period_markets: [
        {
          market_name: "New Orleans at Cincinnati: 1st Quarter Winner",
          outcome_name: "New Orleans",
          threshold: null,
          probability: 0.23,
          source: "polymarket",
          market_type: "quarter_winner",
          period: "1Q",
          observed_at: "2026-11-28T19:00:00Z",
        },
        {
          market_name: "New Orleans at Cincinnati: 1st Quarter Winner",
          outcome_name: "Cincinnati",
          threshold: null,
          probability: 0.54,
          source: "polymarket",
          market_type: "quarter_winner",
          period: "1Q",
          observed_at: "2026-11-28T19:00:00Z",
        },
        {
          market_name: "New Orleans at Cincinnati: 1st Quarter Winner",
          outcome_name: "Tie",
          threshold: null,
          probability: 0.2,
          source: "polymarket",
          market_type: "quarter_winner",
          period: "1Q",
          observed_at: "2026-11-28T19:00:00Z",
        },
        {
          market_name: "New Orleans at Cincinnati: 1st Quarter Winner (2-Way)",
          outcome_name: "Saints",
          threshold: null,
          probability: 0.3,
          source: "kalshi",
          market_type: "quarter_winner",
          period: "1Q",
          observed_at: "2026-11-28T19:55:00Z",
        },
        {
          market_name: "New Orleans at Cincinnati: 1st Quarter Winner (2-Way)",
          outcome_name: "Bengals",
          threshold: null,
          probability: 0.7,
          source: "kalshi",
          market_type: "quarter_winner",
          period: "1Q",
          observed_at: "2026-11-28T19:55:00Z",
        },
      ],
    } as unknown as GameMarketsResponse;

    render(
      <GameLineBrowser
        data={data}
        status="scheduled"
        sport="americanfootball_nfl"
      />,
    );
    openDisclosure();
    const row = host.querySelector("div.py-3")!;
    expect(row.children[1].textContent).toBe("Saints23%Bengals54%Tie20%");
    expect(row.textContent).not.toContain("30%");
    expect(row.textContent).not.toContain("70%");
  });

  test("chooses an older market with usable live numbers when a newer market has no usable numbers", () => {
    const NOW = Date.parse("2026-11-28T20:00:00Z");
    const nowSpy = jest.spyOn(Date, "now").mockReturnValue(NOW);
    try {
      const data = {
        event_id: 15176004,
        away_team: "New Orleans Saints",
        home_team: "Cincinnati Bengals",
        status: "in_progress",
        team_totals: [],
        period_markets: [
          // Newer market overall (19:59:50Z), but fresh leg has null price and priced legs are too old (18:00:00Z) -> hasUsable === false
          {
            market_name: "New Orleans vs Cincinnati: First Quarter Winner A",
            outcome_name: "New Orleans Saints",
            threshold: null,
            probability: null,
            source: "kalshi",
            market_type: "quarter_winner",
            period: "1Q",
            observed_at: "2026-11-28T19:59:50Z",
          },
          {
            market_name: "New Orleans vs Cincinnati: First Quarter Winner A",
            outcome_name: "Cincinnati Bengals",
            threshold: null,
            probability: 0.88,
            source: "kalshi",
            market_type: "quarter_winner",
            period: "1Q",
            observed_at: "2026-11-28T18:00:00Z",
          },
          {
            market_name: "New Orleans vs Cincinnati: First Quarter Winner A",
            outcome_name: "Tie",
            threshold: null,
            probability: 0.09,
            source: "kalshi",
            market_type: "quarter_winner",
            period: "1Q",
            observed_at: "2026-11-28T18:00:00Z",
          },
          // Slightly older market (19:59:30Z) with fresh usable live probabilities
          {
            market_name: "New Orleans vs Cincinnati: First Quarter Winner B",
            outcome_name: "New Orleans Saints",
            threshold: null,
            probability: 0.42,
            source: "polymarket",
            market_type: "quarter_winner",
            period: "1Q",
            observed_at: "2026-11-28T19:59:30Z",
          },
          {
            market_name: "New Orleans vs Cincinnati: First Quarter Winner B",
            outcome_name: "Cincinnati Bengals",
            threshold: null,
            probability: 0.48,
            source: "polymarket",
            market_type: "quarter_winner",
            period: "1Q",
            observed_at: "2026-11-28T19:59:30Z",
          },
          {
            market_name: "New Orleans vs Cincinnati: First Quarter Winner B",
            outcome_name: "Tie",
            threshold: null,
            probability: 0.1,
            source: "polymarket",
            market_type: "quarter_winner",
            period: "1Q",
            observed_at: "2026-11-28T19:59:30Z",
          },
        ],
      } as unknown as GameMarketsResponse;

      render(
        <GameLineBrowser
          data={data}
          status="in_progress"
          sport="americanfootball_nfl"
        />,
      );
      openDisclosure();
      const row = host.querySelector("div.py-3")!;
      expect(row.children[1].textContent).toBe("Saints42%Bengals48%Tie10%");
    } finally {
      nowSpy.mockRestore();
    }
  });

  test("shows the non-100 explanation when raw floats sum to 1.0 but rounded on-screen percents sum to 99", () => {
    const data = {
      event_id: 15176004,
      away_team: "New Orleans Saints",
      home_team: "Cincinnati Bengals",
      status: "scheduled",
      team_totals: [],
      period_markets: [
        {
          market_name: "New Orleans vs Cincinnati: 1st Quarter Winner",
          outcome_name: "New Orleans Saints",
          threshold: null,
          probability: 0.334,
          source: "kalshi",
          market_type: "quarter_winner",
          period: "1Q",
          observed_at: "2026-11-28T19:55:00Z",
        },
        {
          market_name: "New Orleans vs Cincinnati: 1st Quarter Winner",
          outcome_name: "Cincinnati Bengals",
          threshold: null,
          probability: 0.333,
          source: "kalshi",
          market_type: "quarter_winner",
          period: "1Q",
          observed_at: "2026-11-28T19:55:00Z",
        },
        {
          market_name: "New Orleans vs Cincinnati: 1st Quarter Winner",
          outcome_name: "Tie",
          threshold: null,
          probability: 0.333,
          source: "kalshi",
          market_type: "quarter_winner",
          period: "1Q",
          observed_at: "2026-11-28T19:55:00Z",
        },
      ],
    } as unknown as GameMarketsResponse;

    render(
      <GameLineBrowser
        data={data}
        status="scheduled"
        sport="americanfootball_nfl"
      />,
    );
    openDisclosure();
    const row = host.querySelector("div.py-3")!;
    expect(row.children[1].textContent).toBe("Saints33%Bengals33%Tie33%");
    const note = host.querySelector('[data-testid="period-row-sum-note"]');
    expect(note?.textContent).toBe(PERIOD_ROW_SUM_NOTE);
  });
});
