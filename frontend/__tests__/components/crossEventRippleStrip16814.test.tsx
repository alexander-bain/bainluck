import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import CrossEventRippleStrip from "@/components/events/CrossEventRippleStrip";
import type { StoryComposition } from "@/lib/types";

const SAMPLE_LIVE_COMPOSITION: StoryComposition = {
  schema_version: 1,
  surface: "team_event",
  phase: "in_play",
  modules: [
    {
      kind: "cross_event_ripple",
      title: "Season Ripples",
      rank: 1,
      score: 95,
      item_count: 3,
      reason: "fresh_1h_connected_movement",
    },
  ],
  filtered_prop_count: 2,
  ripples: [
    {
      market_id: 101,
      outcome_id: 1001,
      side: "home",
      team_name: "Buffalo Bills",
      edge_type: "same_division",
      edge_label: "AFC East race",
      label: "Win AFC East",
      market_name: "Will Buffalo Bills win the AFC East?",
      probability: 0.682,
      delta_1h: 0.042,
      delta_1h_points: 4.2,
      delta_window: "1h",
      last_updated: "2026-12-27T19:50:00Z",
      href: "/futures/101",
      source_mark: {
        state: "quoted",
        label: "Kalshi · Polymarket",
        sources: ["kalshi", "polymarket"],
      },
      phase: "in_play",
      attribution_note: "1-hour market movement",
    },
    {
      market_id: 104,
      outcome_id: 1004,
      side: "away",
      team_name: "Miami Dolphins",
      edge_type: "same_division",
      edge_label: "AFC East race",
      label: "Win AFC East",
      market_name: "Will Miami Dolphins win the AFC East?",
      probability: 0.285,
      delta_1h: -0.038,
      delta_1h_points: -3.8,
      delta_window: "1h",
      last_updated: "2026-12-27T19:50:00Z",
      href: "/futures/104",
      source_mark: {
        state: "quoted",
        label: "Kalshi",
        sources: ["kalshi"],
      },
      phase: "in_play",
      attribution_note: "1-hour market movement",
    },
    {
      market_id: 102,
      outcome_id: 1002,
      side: "home",
      team_name: "Buffalo Bills",
      edge_type: "playoff_spot",
      edge_label: "Playoff race",
      label: "Make Playoffs",
      market_name: "Will Buffalo Bills make the playoffs?",
      probability: 0.996,
      delta_1h: 0.015,
      delta_1h_points: 1.5,
      delta_window: "1h",
      last_updated: "2026-12-27T19:50:00Z",
      href: "/futures/102",
      source_mark: {
        state: "quoted",
        label: "Polymarket",
        sources: ["polymarket"],
      },
      phase: "in_play",
      attribution_note: "1-hour market movement",
    },
  ],
  ripple_context: {
    edge_types: ["playoff_spot", "same_division"],
    shared_division: "AFC East",
    shared_conference: "American Football Conference",
    withheld_stale_count: 1,
    withheld_unmoved_count: 1,
    game_price_fresh: true,
  },
};

describe("CrossEventRippleStrip (#16814)", () => {
  it("returns null when composition is missing or has no fresh ripples", () => {
    expect(renderToStaticMarkup(<CrossEventRippleStrip composition={null} />)).toBe("");
    expect(
      renderToStaticMarkup(
        <CrossEventRippleStrip
          composition={{ ...SAMPLE_LIVE_COMPOSITION, ripples: [] }}
        />
      )
    ).toBe("");
  });

  it("renders fresh 1h divisional & playoff ripples with source marks and no invented causation", () => {
    const html = renderToStaticMarkup(
      <CrossEventRippleStrip composition={SAMPLE_LIVE_COMPOSITION} />
    );

    expect(html).toContain('data-testid="cross-event-ripple-strip"');
    expect(html).toContain('data-phase="in_play"');
    expect(html).toContain("Season Ripples");
    expect(html).toContain("AFC East");
    expect(html).toContain("Buffalo Bills");
    expect(html).toContain("Miami Dolphins");
    expect(html).toContain("+4.2 pts");
    expect(html).toContain("-3.8 pts");
    expect(html).toContain("Kalshi · Polymarket");
    expect(html).toContain('href="/futures/101"');
    expect(html).toContain('href="/futures/104"');
    // Boundary formatting via shared formatProbabilityPercent (never rounds 0.996 to 100%).
    expect(html).toContain("&gt;99%");
    expect(html).not.toContain("100%");
    // No invented causal language.
    expect(html.toLowerCase()).not.toContain("because");
    expect(html.toLowerCase()).not.toContain("caused");
  });

  it("uses responsive overflow-safe layout classes for 390px and 1280px", () => {
    const html = renderToStaticMarkup(
      <CrossEventRippleStrip composition={SAMPLE_LIVE_COMPOSITION} />
    );
    expect(html).toContain("overflow-hidden");
    expect(html).toContain("grid-cols-1");
    expect(html).toContain("sm:grid-cols-2");
    expect(html).toContain("lg:grid-cols-3");
  });
});
