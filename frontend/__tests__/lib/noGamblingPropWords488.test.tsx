/**
 * #12538 / Rulings 488 and 489: A — no gambling jargon ("HIT", "MISS",
 * "What hit") on any finished prop anywhere on the website.
 *
 * A reader sees a check (✓) or cross (✗), and "Happened" or "Did not happen"
 * where a word is needed. Screen readers announce "happened" / "did not
 * happen" for mark-only badges.
 */

import React from "react";
import { renderToStaticMarkup } from "react-dom/server";

import PlayerPropsDashboard from "@/components/PlayerPropsDashboard";
import MarketMap from "@/components/MarketMap";
import CompactMarketMap from "@/components/event/CompactMarketMap";
import PropsSection, { type PropMark } from "@/components/event/PropsSection";
import PropDivergenceDetail from "@/components/PropDivergenceDetail";
import PropTravelBar from "@/components/PropTravelBar";
import TotalPointsSpectrum from "@/components/TotalPointsSpectrum";
import { TeamFutureRow } from "@/components/TeamFutureRow";
import { QuantityKernel } from "@/components/discover/kernels/QuantityKernel";
import {
  formatGradedLabel,
  PROP_HIT_LABEL,
  PROP_HIT_MARK,
  PROP_MISS_LABEL,
  PROP_MISS_MARK,
  propMarkAriaLabel,
} from "@/lib/propGrade";
import type { GameMarketsResponse, TeamFutureItem } from "@/lib/api";
import type { DivergenceRow } from "@/lib/propDivergence";
import { renderedTokens } from "../helpers/renderedTokens";

const FORBIDDEN_PROP_WORDS = /\b(?:hit|hits|miss|misses|missed|what hit|cleared)\b/i;

function assertNoGamblingWords(html: string, surfaceName: string): void {
  const tokens = renderedTokens(html);
  const offenders = tokens.filter((token) => FORBIDDEN_PROP_WORDS.test(token));
  expect({ surfaceName, offenders }).toEqual({ surfaceName, offenders: [] });
  expect(html).not.toMatch(/what hit/i);
  expect(html).not.toMatch(/[—–-]\s*(?:hit|miss(?:ed)?)\b/i);
}

describe("#12538 rulings 488 & 489: A — finished props never print HIT/MISS", () => {
  it("formatGradedLabel normalizes cached '— hit' / '— miss' suffixes", () => {
    expect(formatGradedLabel("47 — hit", "hit")).toBe("47 — Happened");
    expect(formatGradedLabel("47 — miss", "miss")).toBe("47 — Did not happen");
    expect(formatGradedLabel("47 — Happened", "hit")).toBe("47 — Happened");
    expect(formatGradedLabel(null, "hit")).toBe(PROP_HIT_LABEL);
    expect(formatGradedLabel(null, "miss")).toBe(PROP_MISS_LABEL);
  });

  it("renders check/cross and Happened / Did not happen across finished surfaces", () => {
    const propsItems: PropMark[] = [
      {
        key: "olave-40",
        label: "Chris Olave: 40+",
        pregame_mark: 0.62,
        current: 0.99,
        graded_result: "hit",
        graded_label: "47 — hit",
      },
      {
        key: "olave-50",
        label: "Chris Olave: 50+",
        pregame_mark: 0.48,
        current: 0.01,
        graded_result: "miss",
        graded_label: "47 — miss",
      },
    ];
    const propsHtml = renderToStaticMarkup(
      <PropsSection items={propsItems} state="graded" />,
    );
    assertNoGamblingWords(propsHtml, "PropsSection");
    expect(propsHtml).toContain("What happened");
    expect(propsHtml).toContain(`${PROP_HIT_MARK} 47 — Happened`);
    expect(propsHtml).toContain(`${PROP_MISS_MARK} 47 — Did not happen`);

    const dashboardData = {
      player_props: [
        // Single-verdict group (happened)
        {
          market_name: "New Orleans at Cincinnati: Receiving Yards",
          outcome_name: "Ja'Marr Chase: 60+",
          threshold: 60,
          over_probability: 0.99,
          pregame_mark: 0.65,
          actual: 82,
          hit: true,
        },
        // Single-verdict group (did not happen)
        {
          market_name: "New Orleans at Cincinnati: Rushing Yards",
          outcome_name: "Chase Brown: 80+",
          threshold: 80,
          over_probability: 0.01,
          pregame_mark: 0.45,
          actual: 54,
          hit: false,
        },
        // Split ladder (cleared 141+, missed 142+)
        {
          market_name: "New Orleans at Cincinnati: Receiving Yards",
          outcome_name: "Chris Olave: 141+",
          threshold: 141,
          over_probability: 0.99,
          pregame_mark: 0.5,
          actual: 141,
          hit: true,
        },
        {
          market_name: "New Orleans at Cincinnati: Receiving Yards",
          outcome_name: "Chris Olave: 142+",
          threshold: 142,
          over_probability: 0.01,
          pregame_mark: 0.45,
          actual: 141,
          hit: false,
        },
      ],
      totals: [
        {
          market_name: "Total Points",
          outcome_name: "Over 44.5",
          market_type: "game_total",
          threshold: 44.5,
          over_probability: 0.52,
          source: "kalshi",
          movement: null,
        },
      ],
      home_score: 19,
      away_score: 9,
      other: [],
    } as unknown as GameMarketsResponse;

    const dashHtml = renderToStaticMarkup(
      <PlayerPropsDashboard
        data={dashboardData}
        eventStatus="completed"
        homeTeam="Cincinnati Bengals"
        awayTeam="New Orleans Saints"
      />,
    );
    assertNoGamblingWords(dashHtml, "PlayerPropsDashboard");
    expect(dashHtml).toContain(PROP_HIT_LABEL);
    expect(dashHtml).toContain(PROP_MISS_LABEL);
    expect(dashHtml).toContain(`aria-label="${propMarkAriaLabel(true)}"`);
    expect(dashHtml).toContain(`aria-label="${propMarkAriaLabel(false)}"`);
    expect(dashHtml).toContain(PROP_HIT_MARK);
    expect(dashHtml).toContain(PROP_MISS_MARK);
    // Settled verdict chips (single badge AND split ladder marks) must use
    // semantic green/red tokens rather than team accent colors or inline hexes.
    expect(dashHtml).toContain(
      `class="inline-flex items-center gap-1 text-[10px] font-semibold tracking-wide px-1.5 py-0.5 rounded text-accent-brand bg-accent-brand/15"`,
    );
    expect(dashHtml).toContain(
      `class="inline-flex items-center gap-1 text-[10px] font-semibold tracking-wide px-1.5 py-0.5 rounded text-accent-danger bg-accent-danger/15"`,
    );
    expect(dashHtml).toContain(
      `role="img" aria-label="${propMarkAriaLabel(true)}" class="text-[10px] font-semibold tracking-wide px-1.5 py-0.5 rounded text-accent-brand bg-accent-brand/15">${PROP_HIT_MARK}</span>`,
    );
    expect(dashHtml).toContain(
      `role="img" aria-label="${propMarkAriaLabel(false)}" class="text-[10px] font-semibold tracking-wide px-1.5 py-0.5 rounded text-accent-danger bg-accent-danger/15">${PROP_MISS_MARK}</span>`,
    );
    expect(dashHtml).not.toContain("rgba(239,68,68");

    const spectrumHtml = renderToStaticMarkup(
      <TotalPointsSpectrum data={dashboardData} eventStatus="completed" />,
    );
    assertNoGamblingWords(spectrumHtml, "TotalPointsSpectrum");
    expect(spectrumHtml).toContain(PROP_MISS_MARK);
    expect(spectrumHtml).toContain(PROP_MISS_LABEL);

    const teamRow: TeamFutureItem = {
      market_id: 1,
      market_name: "NFC West Champion",
      outcome_name: "Seattle Seahawks",
      probability: 1,
      display_tier: 4,
      market_tier: 4,
      is_winner: true,
    } as TeamFutureItem;
    const teamRowHtml = renderToStaticMarkup(<TeamFutureRow item={teamRow} />);
    assertNoGamblingWords(teamRowHtml, "TeamFutureRow");
    expect(teamRowHtml).toContain("What happened");

    const divRow: DivergenceRow = {
      key: "olave-1",
      label: "Chris Olave: 40+",
      player: "Chris Olave",
      stat: "receiving_yards",
      threshold: 40,
      pregameMark: 0.5,
      current: 0.99,
      travel: 0.49,
      direction: "over",
      surprising: true,
      sentence: "Olave's 40+ was marked 50% — and it happened.",
      settled: true,
      pregame: false,
      conviction: 0,
      scriptSide: "toss_up",
      structural: false,
      resolution: 1,
      surprise: 0.5,
      grade: { state: "HIT", reason: "explicit_hit", hit: true, actual: 47 },
    };
    const travelHtml = renderToStaticMarkup(<PropTravelBar row={divRow} />);
    assertNoGamblingWords(travelHtml, "PropTravelBar");
    expect(travelHtml).toContain(`aria-label="Chris Olave: 40+: marked 50%, happened"`);
    expect(travelHtml).toContain(PROP_HIT_MARK);

    const detailHtml = renderToStaticMarkup(
      <PropDivergenceDetail
        playerProps={dashboardData.player_props!}
        status="completed"
      />,
    );
    assertNoGamblingWords(detailHtml, "PropDivergenceDetail");

    const kernelHtml = renderToStaticMarkup(
      <QuantityKernel
        state="settled"
        title="Ja'Marr Chase receiving yards?"
        categorySlug="nfl"
        categoryLabel="NFL"
        categoryEmoji="🏈"
        settledRungs={[
          { label: "60+", hit: true, landed: true, detail: "82" },
          { label: "100+", hit: false },
        ]}
      />,
    );
    assertNoGamblingWords(kernelHtml, "QuantityKernel");
    expect(kernelHtml).toContain(PROP_HIT_LABEL);
    expect(kernelHtml).toContain(PROP_MISS_LABEL);
  });

  it("490: B — pregame threshold ladder reads 'chance of at least', non-threshold props do not gain 'at least'", () => {
    const pregameLadderData = {
      player_props: [
        {
          market_name: "New Orleans at Cincinnati: Receiving Yards",
          outcome_name: "Ja'Marr Chase: 60+",
          threshold: 60,
          over_probability: 0.72,
          pregame_mark: 0.72,
          source: "kalshi",
        },
        {
          market_name: "New Orleans at Cincinnati: Receiving Yards",
          outcome_name: "Ja'Marr Chase: 80+",
          threshold: 80,
          over_probability: 0.51,
          pregame_mark: 0.51,
          source: "kalshi",
        },
        {
          market_name: "New Orleans at Cincinnati: Receiving Yards",
          outcome_name: "Ja'Marr Chase: 100+",
          threshold: 100,
          over_probability: 0.31,
          pregame_mark: 0.31,
          source: "kalshi",
        },
      ],
      other: [
        {
          market_name: "First Touchdown Scorer",
          outcome_name: "Ja'Marr Chase",
          probability: 0.14,
          source: "kalshi",
        },
      ],
      totals: [],
    } as unknown as GameMarketsResponse;

    const dashPreHtml = renderToStaticMarkup(
      <PlayerPropsDashboard
        data={pregameLadderData}
        eventStatus="scheduled"
        homeTeam="Cincinnati Bengals"
        awayTeam="New Orleans Saints"
      />,
    );
    expect(dashPreHtml).toContain("chance of at least");
    expect(dashPreHtml).not.toMatch(/chance of hitting/i);

    const nonThresholdItems: PropMark[] = [
      {
        key: "ftd-chase",
        label: "First Touchdown Scorer: Ja'Marr Chase",
        pregame_mark: 0.14,
        current: 0.14,
      },
      {
        key: "btts-yes",
        label: "Both teams to score: Yes",
        pregame_mark: 0.52,
        current: 0.52,
      },
    ];
    const nonThresholdHtml = renderToStaticMarkup(
      <PropsSection items={nonThresholdItems} state="script" />,
    );
    expect(nonThresholdHtml).not.toMatch(/at least/i);
    expect(nonThresholdHtml).not.toMatch(/chance of hitting/i);
  });

  it("mutation self-test: catches legacy HIT / MISS / What hit copy", () => {
    expect(() =>
      assertNoGamblingWords("<span>HIT</span>", "mutant-hit"),
    ).toThrow();
    expect(() =>
      assertNoGamblingWords("<span>MISS</span>", "mutant-miss"),
    ).toThrow();
    expect(() =>
      assertNoGamblingWords("<span>What hit</span>", "mutant-what-hit"),
    ).toThrow();
    expect(() =>
      assertNoGamblingWords("<span>47 — hit</span>", "mutant-backend-label"),
    ).toThrow();
    expect(() =>
      assertNoGamblingWords("<span>cleared</span>", "mutant-cleared"),
    ).toThrow();
    expect(() =>
      assertNoGamblingWords("<span>not cleared</span>", "mutant-not-cleared"),
    ).toThrow();
  });

  it("489: A / #14095 — market maps use check/cross + Happened/Did not happen in game-page tokens", () => {
    const mapProps = {
      variant: "total" as const,
      title: "Total points map",
      subtitle: "46 points scored",
      headline: "Final 46 points",
      rangeMin: 30,
      rangeMax: 60,
      density: [1, 2, 1],
      accentRgb: "16,185,129",
      axisLabels: { left: "30", mid: "45", right: "60" },
      markers: [],
      status: "done" as const,
      bandDrawsShape: true,
      ladder: [
        { label: "Over 44.5", probability: 100, side: "left" as const, outcome: "cleared" as const },
        { label: "Over 47.5", probability: 0, side: "right" as const, outcome: "missed" as const },
      ],
    };

    for (const [name, html] of [
      ["MarketMap", renderToStaticMarkup(<MarketMap {...mapProps} />)],
      ["CompactMarketMap", renderToStaticMarkup(<CompactMarketMap {...mapProps} />)],
    ] as const) {
      assertNoGamblingWords(html, name);
      expect(html).not.toMatch(/not cleared/i);
      expect(html).not.toMatch(/\bcleared\b/i);
      expect(html).toContain(`${PROP_HIT_MARK}`);
      expect(html).toContain(PROP_HIT_LABEL);
      expect(html).toContain(`${PROP_MISS_MARK}`);
      expect(html).toContain(PROP_MISS_LABEL);
      expect(html).toContain("text-accent-brand bg-accent-brand/15");
      expect(html).toContain("text-accent-danger bg-accent-danger/15");
    }
  });
});
