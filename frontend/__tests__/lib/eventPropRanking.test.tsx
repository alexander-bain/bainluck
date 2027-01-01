import React from "react";
import { renderToStaticMarkup } from "react-dom/server";

import {
  competitiveTensionWeight,
  eventPhaseFromStatus,
  headlineStatSalience,
  rankCompactLadderRows,
  rankEventProps,
} from "@/lib/eventPropRanking";
import CompactMarketMap from "@/components/event/CompactMarketMap";
import EventProps from "@/components/event/EventProps";
import PropsSection, { type PropMark } from "@/components/event/PropsSection";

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
});
