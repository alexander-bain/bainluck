import React from "react";
import { readFileSync } from "fs";
import { join } from "path";
import { renderToStaticMarkup } from "react-dom/server";

import {
  competitiveTensionWeight,
  eventPhaseFromStatus,
  headlineStatSalience,
  rankCompactLadderRows,
  rankEventProps,
} from "@/lib/eventPropRanking";
import CompactMarketMap from "@/components/event/CompactMarketMap";
import MarketMapSection from "@/components/MarketMapSection";
import EventProps from "@/components/event/EventProps";
import PropsSection, { type PropMark } from "@/components/event/PropsSection";
import type { GameMarketsResponse } from "@/lib/api";

describe("eventPropRanking pure contracts", () => {
  test("phase mapping covers scheduled, live, and final aliases", () => {
    expect(eventPhaseFromStatus("scheduled")).toBe("pregame");
    expect(eventPhaseFromStatus("live")).toBe("live");
    expect(eventPhaseFromStatus("in_progress")).toBe("live");
    expect(eventPhaseFromStatus("delayed")).toBe("live");
    expect(eventPhaseFromStatus("completed")).toBe("final");
    expect(eventPhaseFromStatus("final")).toBe("final");
    expect(eventPhaseFromStatus("settled")).toBe("final");
  });

  test("competitive tension peaks at 50% and sharply damps 99%/1% gimmies", () => {
    expect(competitiveTensionWeight(0.5)).toBeCloseTo(1.0, 5);
    expect(competitiveTensionWeight(0.25)).toBeGreaterThan(0.55);
    expect(competitiveTensionWeight(0.99)).toBeLessThan(0.05);
    expect(competitiveTensionWeight(0.01)).toBeLessThan(0.05);
    expect(competitiveTensionWeight(null)).toBe(0.05);
  });

  test("pregame ranks star headline stat ahead of bench 50/50 1.5 rebounds and 99% gimme", () => {
    const props = [
      { label: "Bench Guard: Over 1.5 rebounds", probability: 0.5 },
      { label: "Star Forward: Over 27.5 points", probability: 0.52 },
      { label: "Star Forward: Over 3.5 made threes", probability: 0.48 },
      { label: "Star Forward: Over 6.5 assists", probability: 0.46 },
      { label: "Reserve Center: Over 0.5 points", probability: 0.99 },
      { label: "Wing Defender: Over 2.5 turnovers", probability: 0.5 },
    ];
    const ranked = rankEventProps(props, (p) => p, { phase: "pregame" });
    expect(ranked[0].label).toBe("Star Forward: Over 27.5 points");
    expect(ranked[1].label).toBe("Star Forward: Over 3.5 made threes");
    expect(ranked.indexOf(props[0])).toBeGreaterThan(ranked.indexOf(props[1]));
    expect(ranked[ranked.length - 1].label).toBe("Reserve Center: Over 0.5 points");
  });

  test("pregame micro-line penalty does not penalize goals, home runs, or touchdowns", () => {
    expect(headlineStatSalience("Star Striker: Over 0.5 goals")).toBe(1.0);
    expect(headlineStatSalience("Slugger: Over 0.5 home runs")).toBe(1.0);
    expect(headlineStatSalience("Star RB: Over 0.5 touchdowns")).toBe(1.0);
    expect(headlineStatSalience("Bench Guard: Over 1.5 rebounds")).toBeLessThan(0.35);
  });

  test("live ranks biggest |current - pregame| swing first and falls back to star-tension when mark missing", () => {
    const props = [
      { label: "Bench Guard: Over 1.5 rebounds", pregame_mark: null, current: 0.5 },
      { label: "Star QB: Over 265.5 passing yards", pregame_mark: null, current: 0.5 },
      { label: "Star WR: Anytime TD", pregame_mark: 0.42, current: 0.78 }, // +36 pts
      { label: "Star RB: Over 74.5 rushing yards", pregame_mark: 0.55, current: 0.31 }, // -24 pts
      { label: "Backup TE: Over 1.5 receptions", pregame_mark: 0.5, current: 0.53 }, // +3 pts
    ];
    const ranked = rankEventProps(props, (p) => p, { phase: "live" });
    expect(ranked.map((p) => p.label)).toEqual([
      "Star WR: Anytime TD",
      "Star RB: Over 74.5 rushing yards",
      "Backup TE: Over 1.5 receptions",
      "Star QB: Over 265.5 passing yards",
      "Bench Guard: Over 1.5 rebounds",
    ]);
  });

  test("final leads settled 14% long-shot hit and >=80% favorite miss ahead of chalk and unsettled props", () => {
    const props = [
      {
        label: "Bench Player: Over 1.5 rebounds",
        pregame_mark: 0.5,
        settled: false,
        graded_result: null,
      },
      {
        label: "Star Guard: Over 22.5 points",
        pregame_mark: 0.72,
        settled: true,
        graded_result: "hit" as const,
      },
      {
        label: "Role Player: Over 3.5 made threes",
        pregame_mark: 0.14,
        settled: true,
        graded_result: "hit" as const,
      },
      {
        label: "Star Center: Over 19.5 points",
        pregame_mark: 0.86,
        settled: true,
        graded_result: "miss" as const,
      },
      {
        label: "Star Guard: Over 0.5 free throws",
        pregame_mark: 0.96,
        settled: true,
        graded_result: "hit" as const,
      },
    ];
    const ranked = rankEventProps(props, (p) => p, { phase: "final" });
    expect(ranked.map((p) => p.label)).toEqual([
      "Star Center: Over 19.5 points",
      "Role Player: Over 3.5 made threes",
      "Star Guard: Over 22.5 points",
      "Star Guard: Over 0.5 free throws",
      "Bench Player: Over 1.5 rebounds",
    ]);
  });

  test("rankCompactLadderRows orders headline props over bench coin-flip lines", () => {
    const rows = [
      { label: "Bench Guard: Over 1.5 rebounds", probability: 50 },
      { label: "Star Forward: Over 27.5 points", probability: 48 },
      { label: "Star Forward: Over 2.5 made threes", probability: 46 },
      { label: "Reserve Center: Over 1.5 fouls", probability: 50 },
      { label: "Star Forward: Over 0.5 points", probability: 99 },
      { label: "Star Guard: Over 24.5 points", probability: 54 },
    ];
    const ranked = rankCompactLadderRows(rows, "pre");
    expect(ranked[0].label).toBe("Star Forward: Over 27.5 points");
    expect(ranked[1].label).toBe("Star Guard: Over 24.5 points");
    expect(ranked[ranked.length - 1].label).toBe("Star Forward: Over 0.5 points");
  });
});

describe("component integration", () => {
  test("CompactMarketMap surfaces star headline lines ahead of bench 50/50 rebounds", () => {
    const html = renderToStaticMarkup(
      <CompactMarketMap
        variant="total"
        title="Props"
        subtitle="Top lines"
        headline=""
        rangeMin={0}
        rangeMax={50}
        density={[]}
        accentRgb="0,0,0"
        axisLabels={{ left: "0", mid: "25", right: "50" }}
        markers={[]}
        status="pre"
        bandDrawsShape={false}
        ladder={[
          { label: "Bench Guard: Over 1.5 rebounds", probability: 50, side: "mid" },
          { label: "Reserve Wing: Over 1.5 turnovers", probability: 50, side: "mid" },
          { label: "Star Forward: Over 27.5 points", probability: 52, side: "mid" },
          { label: "Star Guard: Over 24.5 points", probability: 48, side: "mid" },
          { label: "Star Guard: Over 3.5 made threes", probability: 45, side: "mid" },
          { label: "Star Forward: Over 5.5 assists", probability: 44, side: "mid" },
          { label: "Star Forward: Over 8.5 rebounds", probability: 49, side: "mid" },
          { label: "Backup Center: Over 0.5 points", probability: 99, side: "right" },
        ]}
      />,
    );
    expect(html.indexOf("Star Forward: Over 27.5 points")).toBeGreaterThan(-1);
    expect(html.indexOf("Star Forward: Over 27.5 points")).toBeLessThan(
      html.indexOf("Star Guard: Over 3.5 made threes"),
    );
    expect(html).toContain("Star Guard: Over 24.5 points");
    expect(html).not.toContain("Bench Guard: Over 1.5 rebounds");
    expect(html).not.toContain("Reserve Wing: Over 1.5 turnovers");
    expect(html).not.toContain("Backup Center: Over 0.5 points");
  });

  test("EventProps orders headline markets ahead of micro bench props within a group", () => {
    const html = renderToStaticMarkup(
      <EventProps
        eventStatus="scheduled"
        items={[
          {
            market_id: 1,
            name: "Bench Guard: Over 1.5 rebounds",
            market_name: "Bench Guard: Over 1.5 rebounds",
            prop_type: "occurrence",
            outcomes: [{ name: "Over", probability: 0.5 }],
          },
          {
            market_id: 2,
            name: "Star Forward: Over 27.5 points",
            market_name: "Star Forward: Over 27.5 points",
            prop_type: "occurrence",
            outcomes: [{ name: "Over", probability: 0.52 }],
          },
        ]}
      />,
    );
    expect(html.indexOf("Star Forward: Over 27.5 points")).toBeLessThan(
      html.indexOf("Bench Guard: Over 1.5 rebounds"),
    );
  });

  test("PropsSection in final state leads with settled 14% long-shot hit ahead of chalk hit", () => {
    const items: PropMark[] = [
      {
        key: "chalk",
        label: "Star Guard: Over 18.5 points",
        pregame_mark: 0.72,
        current: 1,
        graded_result: "hit",
        settled: true,
      },
      {
        key: "upset",
        label: "Role Player: Over 3.5 made threes",
        pregame_mark: 0.14,
        current: 1,
        graded_result: "hit",
        settled: true,
      },
    ];
    const html = renderToStaticMarkup(<PropsSection items={items} state="graded" />);
    expect(html.indexOf("Role Player: Over 3.5 made threes")).toBeLessThan(
      html.indexOf("Star Guard: Over 18.5 points"),
    );
  });

  test("PropsSection resolves player+stat+threshold from item.key when labels are bare Over/Under across 384 orders", () => {
    const families: { keyBase: string; prob: number }[] = [
      { keyBase: "Star Forward 27.5 Points", prob: 0.5 },
      { keyBase: "Star Guard 3.5 Made Threes", prob: 0.49 },
      { keyBase: "Bench Guard 1.5 Rebounds", prob: 0.5 },
      { keyBase: "Reserve Wing 1.5 Turnovers", prob: 0.5 },
    ];

    const permute = <T,>(arr: T[]): T[][] => {
      if (arr.length <= 1) return [arr];
      const out: T[][] = [];
      for (let i = 0; i < arr.length; i++) {
        const rest = [...arr.slice(0, i), ...arr.slice(i + 1)];
        for (const tail of permute(rest)) out.push([arr[i], ...tail]);
      }
      return out;
    };

    const perms = permute(families); // 4! = 24 family orders
    let checked = 0;
    for (const order of perms) {
      for (let mask = 0; mask < 16; mask++) {
        // 24 × 16 = 384 input orderings flipping Over/Under order per family
        const items: PropMark[] = [];
        order.forEach((f, idx) => {
          const flip = (mask >> idx) & 1;
          const over: PropMark = {
            key: `${f.keyBase}|Over`,
            label: "Over",
            pregame_mark: f.prob,
            current: f.prob,
          };
          const under: PropMark = {
            key: `${f.keyBase}|Under`,
            label: "Under",
            pregame_mark: 1 - f.prob,
            current: 1 - f.prob,
          };
          items.push(...(flip ? [under, over] : [over, under]));
        });
        const html = renderToStaticMarkup(<PropsSection items={items} state="script" />);
        const iStar = html.indexOf("Star Forward 27.5 Points");
        const iBench = html.indexOf("Bench Guard 1.5 Rebounds");
        expect(iStar).toBeGreaterThan(-1);
        expect(iBench).toBeGreaterThan(-1);
        expect(iStar).toBeLessThan(iBench);
        checked += 1;
      }
    }
    expect(checked).toBe(384);
  });

  test("MarketMapSection preserves pregame_mark percentage points on live totals ladder so 41pt and 47pt swings lead top 5", () => {
    const gameMarkets: GameMarketsResponse = {
      event_id: 99991,
      home_team: "Home Hawks",
      away_team: "Away Wolves",
      home_score: 54,
      away_score: 52,
      status: "live",
      totals: [
        { threshold: 205.5, over_probability: 0.9, pregame_mark: 0.89, source: "kalshi", market_type: "game_total", market_name: "Total Points", outcome_name: "Over 205.5", movement: 0.01 },
        { threshold: 209.5, over_probability: 0.85, pregame_mark: 0.84, source: "kalshi", market_type: "game_total", market_name: "Total Points", outcome_name: "Over 209.5", movement: 0.01 },
        { threshold: 213.5, over_probability: 0.78, pregame_mark: 0.76, source: "kalshi", market_type: "game_total", market_name: "Total Points", outcome_name: "Over 213.5", movement: 0.02 },
        { threshold: 217.5, over_probability: 0.68, pregame_mark: 0.27, source: "kalshi", market_type: "game_total", market_name: "Total Points", outcome_name: "Over 217.5", movement: 0.41 },
        { threshold: 221.5, over_probability: 0.56, pregame_mark: 0.55, source: "kalshi", market_type: "game_total", market_name: "Total Points", outcome_name: "Over 221.5", movement: 0.01 },
        { threshold: 225.5, over_probability: 0.45, pregame_mark: 0.44, source: "kalshi", market_type: "game_total", market_name: "Total Points", outcome_name: "Over 225.5", movement: 0.01 },
        { threshold: 229.5, over_probability: 0.22, pregame_mark: 0.69, source: "kalshi", market_type: "game_total", market_name: "Total Points", outcome_name: "Over 229.5", movement: -0.47 },
        { threshold: 233.5, over_probability: 0.14, pregame_mark: 0.13, source: "kalshi", market_type: "game_total", market_name: "Total Points", outcome_name: "Over 233.5", movement: 0.01 },
      ],
      player_props: [],
      team_totals: [],
      spreads: [],
      period_markets: [],
      matchups: [],
      other: [],
      pace: null,
      props_script: [],
    };
    const html = renderToStaticMarkup(
      <MarketMapSection
        compact
        gameMarkets={gameMarkets}
        eventStatus="live"
        homeTeam="Home Hawks"
        awayTeam="Away Wolves"
        homeScore={54}
        awayScore={52}
        sportKey="basketball_nba"
      />,
    );
    const ladderHtml = html.slice(html.indexOf("Chance of going over"));
    expect(ladderHtml).toContain("Over 229.5"); // 47-pt swing
    expect(ladderHtml).toContain("Over 217.5"); // 41-pt swing
    expect(ladderHtml.indexOf("Over 229.5")).toBeLessThan(ladderHtml.indexOf("Over 217.5"));
    expect(ladderHtml).not.toContain("Over 205.5");
    expect(ladderHtml).not.toContain("Over 233.5");
  });

  test("MarketMapSection compact preserves pregame_mark on live spreads ladder so swung margins lead top 5", () => {
    const gameMarkets: GameMarketsResponse = {
      event_id: 99992,
      home_team: "Home Hawks",
      away_team: "Away Wolves",
      home_score: 54,
      away_score: 52,
      status: "live",
      totals: [],
      player_props: [],
      team_totals: [],
      spreads: [
        { market_name: "Spread", outcome_name: "Home Hawks -2.5", threshold: -2.5, probability: 0.72, pregame_mark: 0.71, source: "kalshi" },
        { market_name: "Spread", outcome_name: "Home Hawks -4.5", threshold: -4.5, probability: 0.65, pregame_mark: 0.64, source: "kalshi" },
        { market_name: "Spread", outcome_name: "Home Hawks -6.5", threshold: -6.5, probability: 0.58, pregame_mark: 0.57, source: "kalshi" },
        { market_name: "Spread", outcome_name: "Home Hawks -8.5", threshold: -8.5, probability: 0.49, pregame_mark: 0.08, source: "kalshi" },
        { market_name: "Spread", outcome_name: "Home Hawks -10.5", threshold: -10.5, probability: 0.40, pregame_mark: 0.39, source: "kalshi" },
        { market_name: "Spread", outcome_name: "Home Hawks -12.5", threshold: -12.5, probability: 0.32, pregame_mark: 0.31, source: "kalshi" },
        { market_name: "Spread", outcome_name: "Home Hawks -14.5", threshold: -14.5, probability: 0.19, pregame_mark: 0.66, source: "kalshi" },
        { market_name: "Spread", outcome_name: "Home Hawks -16.5", threshold: -16.5, probability: 0.12, pregame_mark: 0.11, source: "kalshi" },
      ],
      period_markets: [],
      matchups: [],
      other: [],
      pace: null,
      props_script: [],
    };
    const html = renderToStaticMarkup(
      <MarketMapSection
        compact
        gameMarkets={gameMarkets}
        eventStatus="live"
        homeTeam="Home Hawks"
        awayTeam="Away Wolves"
        homeScore={54}
        awayScore={52}
        sportKey="basketball_nba"
      />,
    );
    const ladderHtml = html.slice(html.indexOf("Chance of winning by"));
    expect(ladderHtml).toContain("by 14.5+"); // 47-pt swing
    expect(ladderHtml).toContain("by 8.5+"); // 41-pt swing
    expect(ladderHtml.indexOf("by 14.5+")).toBeLessThan(ladderHtml.indexOf("by 8.5+"));
    expect(ladderHtml).not.toContain("by 2.5+");
    expect(ladderHtml).not.toContain("by 16.5+");
  });

  test("EventProps keeps confirmed 100% winners ahead of No confirmed winner cards on final events and preserves stage order on ties", () => {
    const html = renderToStaticMarkup(
      <EventProps
        eventStatus="final"
        items={[
          {
            market_id: 10,
            name: "Stage 1 Winner",
            market_name: "Stage 1 Winner",
            prop_type: "stage",
            settled: true,
            outcomes: [
              { name: "Rider A", probability: 0.55 },
              { name: "Rider B", probability: 0.45 },
            ],
          },
          {
            market_id: 11,
            name: "Stage 2 Winner",
            market_name: "Stage 2 Winner",
            prop_type: "stage",
            settled: true,
            outcomes: [
              { name: "Rider C", probability: 1.0, won: true },
              { name: "Rider D", probability: 0.0, won: false },
            ],
          },
          {
            market_id: 12,
            name: "Stage 3 Winner",
            market_name: "Stage 3 Winner",
            prop_type: "stage",
            settled: true,
            outcomes: [
              { name: "Rider E", probability: 0.5 },
              { name: "Rider F", probability: 0.5 },
            ],
          },
          {
            market_id: 13,
            name: "Stage 4 Winner",
            market_name: "Stage 4 Winner",
            prop_type: "stage",
            settled: true,
            outcomes: [
              { name: "Rider G", probability: 1.0, won: true },
              { name: "Rider H", probability: 0.0, won: false },
            ],
          },
        ]}
      />,
    );
    const iS2 = html.indexOf("Stage 2 Winner");
    const iS4 = html.indexOf("Stage 4 Winner");
    const iS1 = html.indexOf("Stage 1 Winner");
    const iS3 = html.indexOf("Stage 3 Winner");
    expect(iS2).toBeGreaterThan(-1);
    expect(iS2).toBeLessThan(iS4); // confirmed winners keep stage order on tie
    expect(iS4).toBeLessThan(iS1); // confirmed winners strictly ahead of unconfirmed
    expect(iS1).toBeLessThan(iS3); // unconfirmed settled stages keep stage order on tie
  });

  test("event/[domain]/[slug]/page.tsx passes eventStatus to EventProps", () => {
    const pageSrc = readFileSync(
      join(__dirname, "../../app/event/[domain]/[slug]/page.tsx"),
      "utf8",
    );
    const eventPropsCall = pageSrc.match(/<EventProps[\s\S]*?\/>/);
    expect(eventPropsCall).not.toBeNull();
    expect(eventPropsCall![0]).toContain("eventStatus={event.status}");
  });
});
