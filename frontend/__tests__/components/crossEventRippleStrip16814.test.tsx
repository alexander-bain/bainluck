/** @jest-environment jsdom */
import React, { useEffect, useRef } from "react";
import { act } from "react";
import { createRoot } from "react-dom/client";
import useSWR, { SWRConfig } from "swr";
import CrossEventRippleStrip from "@/components/events/CrossEventRippleStrip";
import { relatedFuturesSwrOptions } from "@/lib/relatedFuturesRefresh";
import type { StoryComposition } from "@/lib/types";

function renderHtml(node: React.ReactElement): string {
  const host = document.createElement("div");
  document.body.appendChild(host);
  const root = createRoot(host);
  try {
    act(() => {
      root.render(node);
    });
    return host.innerHTML;
  } finally {
    act(() => {
      root.unmount();
    });
    host.remove();
  }
}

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

const FIXED_NOW = new Date("2026-12-27T19:55:00Z");

describe("CrossEventRippleStrip (#16814)", () => {
  beforeEach(() => {
    jest.useFakeTimers({ now: FIXED_NOW });
  });

  afterEach(() => {
    jest.useRealTimers();
  });

  it("returns null when composition is missing or has no fresh ripples", () => {
    expect(renderHtml(<CrossEventRippleStrip composition={null} />)).toBe("");
    expect(
      renderHtml(
        <CrossEventRippleStrip
          composition={{ ...SAMPLE_LIVE_COMPOSITION, ripples: [] }}
        />
      )
    ).toBe("");
  });

  it("renders fresh 1h divisional & playoff ripples with source marks and no invented causation", () => {
    const html = renderHtml(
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
    const html = renderHtml(
      <CrossEventRippleStrip composition={SAMPLE_LIVE_COMPOSITION} />
    );
    expect(html).toContain("overflow-hidden");
    expect(html).toContain("grid-cols-1");
    expect(html).toContain("sm:grid-cols-2");
    expect(html).toContain("lg:grid-cols-3");
  });

  it("prefers source display name over lowercase source key", () => {
    const html = renderHtml(
      <CrossEventRippleStrip
        composition={{
          ...SAMPLE_LIVE_COMPOSITION,
          ripples: [
            {
              ...SAMPLE_LIVE_COMPOSITION.ripples[0],
              source_mark: {
                state: "single",
                sources: [{ key: "kalshi", name: "Kalshi" }],
              },
            },
          ],
        }}
      />
    );
    expect(html).toContain(">Kalshi<");
    expect(html).not.toContain(">kalshi<");
  });

  it("configures live refresh while active and stops polling once settled", () => {
    for (const active of ["scheduled", "upcoming", "live", "in_progress", "delayed", "suspended"]) {
      expect(relatedFuturesSwrOptions(active)).toEqual({
        revalidateOnFocus: true,
        dedupingInterval: 15000,
        refreshInterval: 60000,
      });
    }
    for (const settled of ["completed", "final", "resolved", "closed", "settled"]) {
      expect(relatedFuturesSwrOptions(settled)).toEqual({
        revalidateOnFocus: false,
        dedupingInterval: 300000,
        refreshInterval: 0,
      });
    }
  });

  it("refreshes an open page through scheduled -> live -> halftime -> delayed -> resumed -> final", async () => {
    const phases: Array<{ status: string; composition: StoryComposition }> = [
      { status: "scheduled", composition: { ...SAMPLE_LIVE_COMPOSITION, phase: "pre_event", ripples: [] } },
      { status: "live", composition: { ...SAMPLE_LIVE_COMPOSITION, phase: "in_play" } },
      { status: "live", composition: { ...SAMPLE_LIVE_COMPOSITION, phase: "intermission" } },
      { status: "delayed", composition: { ...SAMPLE_LIVE_COMPOSITION, phase: "delayed" } },
      { status: "live", composition: { ...SAMPLE_LIVE_COMPOSITION, phase: "in_play" } },
      { status: "completed", composition: { ...SAMPLE_LIVE_COMPOSITION, phase: "settled", ripples: [] } },
    ];
    let current = phases[0];
    const fetcher = jest.fn(async () => ({ story_composition: current.composition }));

    function Harness({ status }: { status: string }) {
      const { data, mutate } = useSWR(
        ["related-futures", 999],
        fetcher,
        relatedFuturesSwrOptions(status)
      );
      const prevStatus = useRef<string | undefined>(undefined);
      useEffect(() => {
        if (prevStatus.current !== undefined && prevStatus.current !== status) {
          void mutate();
        }
        prevStatus.current = status;
      }, [status, mutate]);
      return <CrossEventRippleStrip composition={data?.story_composition} />;
    }

    const host = document.createElement("div");
    document.body.appendChild(host);
    const root = createRoot(host);
    try {
      await act(async () => {
        root.render(
          <SWRConfig value={{ provider: () => new Map() }}>
            <Harness status="scheduled" />
          </SWRConfig>
        );
      });
      await act(async () => {
        await Promise.resolve();
      });
      expect(fetcher).toHaveBeenCalledTimes(1);
      expect(host.textContent).toBe("");

      // Advance 61s while live: refreshInterval polls and displays +4.2 pts strip.
      current = phases[1];
      await act(async () => {
        jest.advanceTimersByTime(61000);
        await Promise.resolve();
      });
      expect(fetcher.mock.calls.length).toBeGreaterThanOrEqual(2);
      expect(host.textContent).toContain("+4.2 pts");

      // Advance through halftime -> delayed -> resumed.
      for (const next of [phases[2], phases[3], phases[4]]) {
        current = next;
        await act(async () => {
          root.render(
            <SWRConfig value={{ provider: () => new Map() }}>
              <Harness status={next.status} />
            </SWRConfig>
          );
          jest.advanceTimersByTime(61000);
          await Promise.resolve();
        });
        expect(host.textContent).toContain("+4.2 pts");
      }

      // Final: clears strip and stops polling.
      current = phases[5];
      await act(async () => {
        root.render(
          <SWRConfig value={{ provider: () => new Map() }}>
            <Harness status="completed" />
          </SWRConfig>
        );
        await Promise.resolve();
      });
      expect(host.textContent).toBe("");
      const callsAtFinal = fetcher.mock.calls.length;
      await act(async () => {
        jest.advanceTimersByTime(180000);
        await Promise.resolve();
      });
      expect(fetcher.mock.calls.length).toBe(callsAtFinal);
    } finally {
      await act(async () => {
        root.unmount();
      });
      host.remove();
    }
  });

  it("suppresses settled, voided, cancelled, pinned, withheld, and non-finite ripples", () => {
    const valid = SAMPLE_LIVE_COMPOSITION.ripples[0];
    const filteredHtml = renderHtml(
      <CrossEventRippleStrip
        composition={{
          ...SAMPLE_LIVE_COMPOSITION,
          ripples: [
            valid,
            { ...valid, market_id: 201, label: "Settled Market", status: "resolved" },
            { ...valid, market_id: 202, label: "Voided Market", status: "voided" },
            { ...valid, market_id: 203, label: "Cancelled Market", status: "cancelled" },
            { ...valid, market_id: 204, label: "Settled Flag", settled: true },
            { ...valid, market_id: 205, label: "Winner Flag", is_winner: true },
            { ...valid, market_id: 206, label: "Pinned Mark", source_mark: { state: "pinned", label: "Pinned" } },
            { ...valid, market_id: 207, label: "Withheld Mark", source_mark: { state: "withheld", label: "Withheld" } },
            { ...valid, market_id: 208, label: "Withheld Bool", source_mark: { state: "quoted", withheld: true } },
            { ...valid, market_id: 209, label: "NaN Delta", delta_1h_points: Number.NaN },
          ],
        }}
      />
    );
    expect(filteredHtml).toContain("Win AFC East");
    for (const hidden of [
      "Settled Market",
      "Voided Market",
      "Cancelled Market",
      "Settled Flag",
      "Winner Flag",
      "Pinned Mark",
      "Withheld Mark",
      "Withheld Bool",
      "NaN Delta",
    ]) {
      expect(filteredHtml).not.toContain(hidden);
    }

    // Returns empty string when every ripple is suppressed.
    expect(
      renderHtml(
        <CrossEventRippleStrip
          composition={{
            ...SAMPLE_LIVE_COMPOSITION,
            ripples: [{ ...valid, status: "settled" }],
          }}
        />
      )
    ).toBe("");
  });

  it("hides withheld baseline zero-bid output while rendering valid +8.0 pts control", () => {
    // When baseline zero-bid withholding omits the move server-side, strip renders nothing.
    expect(
      renderHtml(
        <CrossEventRippleStrip
          composition={{
            ...SAMPLE_LIVE_COMPOSITION,
            ripples: [],
            ripple_context: {
              ...SAMPLE_LIVE_COMPOSITION.ripple_context,
              withheld_unmoved_count: 1,
            },
          }}
        />
      )
    ).toBe("");

    // Valid opening quote control (5%/7% -> 13%/15%) renders 14% and +8.0 pts.
    const validControlHtml = renderHtml(
      <CrossEventRippleStrip
        composition={{
          ...SAMPLE_LIVE_COMPOSITION,
          ripples: [
            {
              ...SAMPLE_LIVE_COMPOSITION.ripples[0],
              probability: 0.14,
              delta_1h: 0.08,
              delta_1h_points: 8.0,
              source_mark: {
                state: "single",
                label: "Kalshi",
                sources: ["kalshi"],
              },
            },
          ],
        }}
      />
    );
    expect(validControlHtml).toContain("14%");
    expect(validControlHtml).toContain("+8.0 pts");
  });
});
