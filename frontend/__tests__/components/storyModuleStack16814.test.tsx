/** @jest-environment jsdom */
import fs from "fs";
import path from "path";
import React, { act } from "react";
import { createRoot } from "react-dom/client";
import StoryModuleStack from "@/components/events/StoryModuleStack";
import {
  rankHeroModules,
  type GroundedCommentaryPayload,
  type StoryModuleInput,
} from "@/lib/storyComposerModules";

const FIXED_NOW = new Date("2026-12-28T17:00:00Z");

const BASE_MODULES: StoryModuleInput[] = [
  { kind: "pre_game_outlook", title: "Matchup Preview", item_count: 1, summary: "Opening odds & key lines" },
  { kind: "live_swing", title: "Biggest Swing", item_count: 2, summary: "+7.5 pts over 1h" },
  { kind: "cross_event_ripple", title: "Season Ripples", item_count: 3, summary: "Division & playoff odds" },
  { kind: "threshold_sweat", title: "On the Bubble", item_count: 2, summary: "Close to 50/50 cut" },
  { kind: "series_picture", title: "Series Picture", item_count: 1, summary: "Series clinching odds" },
  { kind: "prop_spotlight", title: "Key Props", item_count: 4, summary: "Tightest active props" },
  { kind: "final_recap", title: "Final Recap", item_count: 1, summary: "Result vs. opening line" },
];

const READY_COMMENTARY: GroundedCommentaryPayload = {
  schema_version: 1,
  phase: "in_play",
  phase_label: "Live",
  status: "ready",
  withheld_reason: null,
  as_of: "2026-12-28T16:56:00Z",
  source_label: "Kalshi · Sportsbooks",
  lines: [
    { kind: "headline_prob", text: "Live: Buffalo Bills is priced at 64%." },
    { kind: "baseline_delta", text: "Compared with kickoff (52%), Buffalo Bills moved +12.0 pts." },
    { kind: "live_swing_1h", text: "Over the past hour, Buffalo Bills shifted +7.5 pts." },
  ],
};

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

describe("StoryModuleStack (#16814 Slice 2)", () => {
  beforeEach(() => {
    jest.useFakeTimers({ now: FIXED_NOW });
  });

  afterEach(() => {
    jest.useRealTimers();
  });

  it("returns null when neither rankedModules nor commentary is provided", () => {
    expect(renderHtml(<StoryModuleStack rankedModules={null} commentary={null} />)).toBe("");
  });

  it("ranks modules differently across pre_event, in_play, intermission, and settled phases", () => {
    const pre = rankHeroModules("pre_event", BASE_MODULES);
    expect(pre.modules.slice(0, 3).map((m) => m.kind)).toEqual([
      "pre_game_outlook",
      "series_picture",
      "prop_spotlight",
    ]);

    const live = rankHeroModules("in_play", BASE_MODULES);
    expect(live.modules.slice(0, 3).map((m) => m.kind)).toEqual([
      "live_swing",
      "cross_event_ripple",
      "threshold_sweat",
    ]);

    const intermission = rankHeroModules("intermission", BASE_MODULES);
    expect(intermission.modules.slice(0, 3).map((m) => m.kind)).toEqual([
      "cross_event_ripple",
      "series_picture",
      "threshold_sweat",
    ]);

    const settled = rankHeroModules("settled", BASE_MODULES);
    expect(settled.modules.map((m) => m.kind)).toEqual([
      "final_recap",
      "series_picture",
      "cross_event_ripple",
    ]);
  });

  it("renders grounded commentary with zero causal language and overflow-safe layout", () => {
    const ranked = rankHeroModules("in_play", BASE_MODULES);
    const html = renderHtml(
      <StoryModuleStack
        rankedModules={ranked}
        commentary={READY_COMMENTARY}
        headlineProbability={0.64}
        headlineLabel="Buffalo Bills"
      />
    );
    expect(html).toContain('data-testid="story-module-stack"');
    expect(html).toContain('data-phase="in_play"');
    expect(html).toContain("Live: Buffalo Bills is priced at 64%.");
    expect(html).toContain("+12.0 pts");
    expect(html).toContain("+7.5 pts");
    expect(html).toContain("Source: Kalshi · Sportsbooks");
    expect(html).toContain("Observed market readings only");
    expect(html).toContain("overflow-hidden");
    expect(html).toContain("grid-cols-1");
    expect(html).toContain("sm:grid-cols-2");
    expect(html).toContain("lg:grid-cols-3");
    expect(html.toLowerCase()).not.toContain("because");
    expect(html.toLowerCase()).not.toContain("caused");
    expect(html.toLowerCase()).not.toContain("due to");
  });

  it("withholds stale commentary honestly and uses shared boundary formatting", () => {
    const ranked = rankHeroModules("delayed", BASE_MODULES);
    const staleCommentary: GroundedCommentaryPayload = {
      ...READY_COMMENTARY,
      phase: "delayed",
      phase_label: "Delayed",
      status: "withheld",
      withheld_reason: "stale_quote",
      lines: [],
    };
    const html = renderHtml(
      <StoryModuleStack
        rankedModules={ranked}
        commentary={staleCommentary}
        headlineProbability={0.996}
        headlineLabel="Leader"
      />
    );
    expect(html).toContain("Commentary withheld — latest verified quote is out of date.");
    expect(html.toLowerCase()).not.toContain("stale");
    expect(html).toContain("&gt;99%");
    expect(html).not.toContain("100%");
    expect(html).not.toContain("Live: Buffalo Bills");

    const lowHtml = renderHtml(
      <StoryModuleStack
        rankedModules={ranked}
        commentary={staleCommentary}
        headlineProbability={0.004}
        headlineLabel="Longshot"
      />
    );
    expect(lowHtml).toContain("&lt;1%");
    expect(lowHtml).not.toContain(">0%<");

    // Shared rendered-percent contract parity (0.525 -> 53%, 0.005 -> 1%, 0.584 -> 58%, 0.586 -> 59%).
    for (const [p, expected] of [
      [0.525, "53%"],
      [0.005, "1%"],
      [0.584, "58%"],
      [0.586, "59%"],
    ] as const) {
      const h = renderHtml(
        <StoryModuleStack
          rankedModules={ranked}
          commentary={staleCommentary}
          headlineProbability={p}
          headlineLabel="Team"
        />
      );
      expect(h).toContain(`>${expected}<`);
    }
  });

  it("matches Python half-up score rounding at the 0.125 vs 4.12 tie boundary", () => {
    const swing: StoryModuleInput = {
      kind: "live_swing",
      title: "Biggest Swing",
      item_count: 1,
      signal_boost: 0.125,
    };
    const ripple: StoryModuleInput = {
      kind: "cross_event_ripple",
      title: "Season Ripples",
      item_count: 1,
      signal_boost: 4.12,
    };

    for (const items of [[swing, ripple], [ripple, swing]]) {
      const full = rankHeroModules("in_play", items);
      expect(full.modules.map((m) => [m.kind, m.score])).toEqual([
        ["live_swing", 96.13],
        ["cross_event_ripple", 96.12],
      ]);
      const capped = rankHeroModules("in_play", items, 1);
      expect(capped.modules.map((m) => m.kind)).toEqual(["live_swing"]);
      expect(capped.withheld_modules.map((w) => [w.kind, w.reason])).toEqual([
        ["cross_event_ripple", "over_display_cap"],
      ]);
    }

    const tieCtrl = rankHeroModules("in_play", [{ ...swing, signal_boost: 0.124 }, ripple]);
    expect(tieCtrl.modules.map((m) => [m.kind, m.score])).toEqual([
      ["cross_event_ripple", 96.12],
      ["live_swing", 96.12],
    ]);
    const upCtrl = rankHeroModules("in_play", [{ ...swing, signal_boost: 0.126 }, ripple]);
    expect(upCtrl.modules.map((m) => [m.kind, m.score])).toEqual([
      ["live_swing", 96.13],
      ["cross_event_ripple", 96.12],
    ]);
  });

  it("withholds unrecognized phases instead of defaulting to pre_event and uses design tokens", () => {
    const unknown = rankHeroModules("overtime_mystery", BASE_MODULES.slice(0, 1));
    expect(unknown.phase).toBeNull();
    expect(unknown.modules).toEqual([]);
    expect(unknown.withheld_modules).toEqual([
      { kind: "pre_game_outlook", title: "Matchup Preview", reason: "unknown_phase" },
    ]);

    const html = renderHtml(
      <StoryModuleStack
        rankedModules={unknown}
        commentary={{
          ...READY_COMMENTARY,
          phase: null,
          phase_label: "Unknown",
          status: "withheld",
          withheld_reason: "unknown_phase",
          lines: [],
        }}
      />
    );
    expect(html).toContain('data-phase="unknown"');
    expect(html).toContain("Unknown");
    expect(html).toContain("Commentary withheld — event phase is unrecognized.");
    expect(html).toContain("bg-surface-card");
    expect(html).toContain("border-surface-border");
    expect(html).not.toMatch(/\b(?:bg-white|(?:bg|text|border)-(?:stone|emerald|amber)-\d)/);
  });

  it("is mounted inside its own SectionErrorBoundary on the event detail page (#16814 Slice 3)", () => {
    const pagePath = path.join(process.cwd(), "app/events/[id]/page.tsx");
    const source = fs.readFileSync(pagePath, "utf8");
    expect(source).toContain('import("@/components/events/StoryModuleStack")');
    expect(source).toContain(
      "!venueVoided && (event.story_ranked_modules || event.story_commentary)"
    );
    const boundaryIdx = source.indexOf('<SectionErrorBoundary label="Below the chart"');
    const mountIdx = source.indexOf("<StoryModuleStack", boundaryIdx);
    const closeIdx = source.indexOf("</SectionErrorBoundary>", mountIdx);
    expect(boundaryIdx).toBeGreaterThan(-1);
    expect(mountIdx).toBeGreaterThan(boundaryIdx);
    expect(closeIdx).toBeGreaterThan(mountIdx);
  });
});
