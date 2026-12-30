/** @jest-environment jsdom */
import fs from "fs";
import path from "path";
import React, { act } from "react";
import { createRoot } from "react-dom/client";
import StoryModuleStack from "@/components/events/StoryModuleStack";
import { adoptFoldedQuote, applyLiveFrameRail } from "@/lib/eventLivePush";
import {
  WITHHELD_COPY,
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

  it("never contains banned 'stale' or 'price' jargon in WITHHELD_COPY", () => {
    for (const text of Object.values(WITHHELD_COPY)) {
      expect(text.toLowerCase()).not.toContain("stale");
      expect(text.toLowerCase()).not.toMatch(/\bprice[ds]?\b/);
    }
  });

  it("keeps commentary and modules consistent across live price pushes (Checker #8164830776)", () => {
    const baseTs = "2026-12-28T16:56:00Z";
    const pushTs = "2026-12-28T16:56:05Z";
    const phases = ["in_play", "intermission", "delayed"] as const;
    const newPrices = [
      { p: 0.78, pct: "78%", delta: "+33.0 pts", keepCloseFinish: false },
      { p: 0.22, pct: "22%", delta: "-23.0 pts", keepCloseFinish: false },
      { p: 0.58, pct: "58%", delta: "+13.0 pts", keepCloseFinish: true },
    ];

    for (const phase of phases) {
      for (const useRev of [false, true]) {
        const prevEvent = {
          id: 1,
          home_team: "Buffalo Bills",
          away_team: "Miami Dolphins",
          status: "live",
          hero_probability: 0.55,
          hero_probability_away: 0.45,
          hero_probability_source: "blend",
          hero_probability_observed_at: baseTs,
          opening_odds: { home_probability: 0.45 },
          win_probability_sources: { kalshi: { value: 0.55, updated_at: baseTs } },
          ...(useRev ? { blend_fold_revision: { "1": 1 } } : {}),
          story_ranked_modules: rankHeroModules(phase, [
            { kind: "live_swing", title: "Biggest Swing", item_count: 1, signal_boost: 5 },
            { kind: "threshold_sweat", title: "Close Finish Watch", item_count: 1 },
            { kind: "prop_spotlight", title: "Key Markets", item_count: 1 },
          ]),
          story_commentary: {
            schema_version: 1,
            phase,
            phase_label: phase === "in_play" ? "Live" : phase === "intermission" ? "Intermission" : "Delayed",
            status: "ready" as const,
            withheld_reason: null,
            as_of: baseTs,
            source_label: "Combined probability",
            lines: [
              {
                kind: "headline_prob",
                text: `Live: Buffalo Bills stands at 55%.`,
                metrics: { current_prob: 0.55, current_pct: "55%" },
              },
              {
                kind: "baseline_delta",
                text: "Compared with opening (45%), Buffalo Bills moved +10.0 pts.",
                metrics: { baseline_pct: "45%", delta_pts: 10 },
              },
            ],
          },
        };

        // Changed prices (18 cases: 3 phases x 2 rev modes x 3 new prices)
        for (const np of newPrices) {
          const res = applyLiveFrameRail(prevEvent, {
            event_id: 1,
            source: "kalshi",
            p: np.p,
            source_value: np.p,
            updated_at: pushTs,
            ...(useRev ? { rev: { "1": 2 } } : {}),
          });
          expect(res.next).toBeDefined();
          const next = res.next!;
          expect(next.hero_probability).toBe(np.p);
          expect(next.story_commentary.status).toBe("ready");
          expect(next.story_commentary.as_of).toBe(pushTs);
          expect(next.story_commentary.lines[0].text).toContain(np.pct);
          expect(next.story_commentary.lines[0].metrics?.current_prob).toBe(np.p);
          expect(next.story_commentary.lines[1].text).toContain(np.delta);
          const kinds = next.story_ranked_modules.modules.map((m) => m.kind);
          expect(kinds.includes("threshold_sweat")).toBe(np.keepCloseFinish);
          if (!np.keepCloseFinish) {
            expect(
              next.story_ranked_modules.withheld_modules.some(
                (w) => w.kind === "threshold_sweat" && w.reason === "outside_range"
              )
            ).toBe(true);
          }
        }

        // Unchanged price + unchanged observation clock control (6 cases)
        const same = applyLiveFrameRail(prevEvent, {
          event_id: 1,
          source: "kalshi",
          p: 0.55,
          source_value: 0.55,
          updated_at: baseTs,
          ...(useRev ? { rev: { "1": 2 } } : {}),
        });
        expect(same.next).toBeDefined();
        expect(same.next!.story_commentary).toBe(prevEvent.story_commentary);
        expect(same.next!.story_ranked_modules).toBe(prevEvent.story_ranked_modules);

        // Flat price with a newer observation clock refreshes as_of (Checker #8173079585).
        const clockOnly = applyLiveFrameRail(prevEvent, {
          event_id: 1,
          source: "kalshi",
          p: 0.55,
          source_value: 0.55,
          updated_at: pushTs,
          ...(useRev ? { rev: { "1": 2 } } : {}),
        });
        expect(clockOnly.next).toBeDefined();
        expect(clockOnly.next!.story_commentary.as_of).toBe(pushTs);
        expect(clockOnly.next!.story_commentary.lines[0].text).toContain("55%");
        expect(clockOnly.next!.story_commentary.lines[0].text).not.toMatch(/\bprice[ds]?\b/i);
      }
    }

    // Defense in depth: StoryModuleStack withholds commentary when headlineProbability disagrees.
    const mismatchHtml = renderHtml(
      <StoryModuleStack
        rankedModules={rankHeroModules("in_play", BASE_MODULES)}
        commentary={{
          ...READY_COMMENTARY,
          lines: [
            {
              kind: "headline_prob",
              text: "Live: Buffalo Bills stands at 55%.",
              metrics: { current_prob: 0.55, current_pct: "55%" },
            },
          ],
        }}
        headlineProbability={0.78}
        headlineLabel="Buffalo Bills"
      />
    );
    expect(mismatchHtml).toContain("78%");
    expect(mismatchHtml).not.toContain("55%");
    expect(mismatchHtml).toContain("live probability updated");
  });

  it("clears recoverable warnings and adds newly eligible modules on fresh live updates (Checker #8170011578)", () => {
    const agedTs = "2026-12-28T13:56:00Z";
    const freshTs = "2026-12-28T16:56:05Z";
    const phases = ["in_play", "intermission", "delayed"] as const;
    const modes = ["unversioned", "versioned", "folded"] as const;

    const runUpdate = (
      prev: Record<string, unknown>,
      mode: (typeof modes)[number],
      nextProb: number,
      ts: string,
    ): Record<string, unknown> => {
      if (mode === "folded") {
        const out = adoptFoldedQuote(
          prev,
          {
            event_id: 1,
            status: "live",
            folded_quote: {
              event_id: 1,
              hero_probability: nextProb,
              hero_probability_away: 1 - nextProb,
              hero_probability_source: "blend",
              hero_probability_observed_at: ts,
              blend_fold_revision: { "1": 2 },
              hero_sportsbook_count: null,
              win_probability_sources: {
                kalshi: {
                  value: nextProb,
                  updated_at: ts,
                  display_name: "Kalshi",
                  type: "prediction_market",
                  color: "#006747",
                },
              },
              status: "live",
              sport: "football",
              hero_settled_result: null,
            },
          },
          1,
        );
        expect(out.handled).toBe(true);
        return out.next as Record<string, unknown>;
      }
      const res = applyLiveFrameRail(prev, {
        event_id: 1,
        source: "kalshi",
        p: nextProb,
        source_value: nextProb,
        updated_at: ts,
        ...(mode === "versioned" ? { rev: { "1": 2 } } : {}),
      });
      return res.next as Record<string, unknown>;
    };

    for (const phase of phases) {
      for (const mode of modes) {
        const base = (overrides: Record<string, unknown>) => ({
          id: 1,
          home_team: "Buffalo Bills",
          away_team: "Miami Dolphins",
          status: "live",
          sport: "football",
          hero_probability_source: "blend",
          opening_odds: { home_probability: 0.45 },
          win_probability_sources: { kalshi: { value: 0.55, updated_at: agedTs } },
          ...(mode !== "unversioned" ? { blend_fold_revision: { "1": 1 } } : {}),
          ...overrides,
        });

        // 1. Recover from stale_quote (aged 3h) on fresh 58%
        const fromStale = runUpdate(
          base({
            hero_probability: 0.55,
            hero_probability_observed_at: agedTs,
            story_ranked_modules: rankHeroModules(phase, [
              { kind: "pre_game_outlook", title: "Matchup Preview", item_count: 1, is_fresh: false },
              { kind: "live_swing", title: "Biggest Swing", item_count: 1, is_fresh: false },
              { kind: "threshold_sweat", title: "Close Finish Watch", item_count: 1, is_fresh: false },
            ]),
            story_commentary: {
              schema_version: 1,
              phase,
              phase_label: phase === "in_play" ? "Live" : phase === "intermission" ? "Intermission" : "Delayed",
              status: "withheld",
              withheld_reason: "stale_quote",
              as_of: agedTs,
              source_label: "Blended market",
              lines: [],
            },
          }),
          mode,
          0.58,
          freshTs,
        );
        const staleComm = fromStale.story_commentary as GroundedCommentaryPayload;
        expect(staleComm.status).toBe("ready");
        expect(staleComm.withheld_reason).toBeNull();
        expect(staleComm.lines[0].text).toContain("58%");
        expect(staleComm.lines[0].text.toLowerCase()).not.toMatch(/\bprice[ds]?\b/);
        expect((fromStale.story_ranked_modules as ReturnType<typeof rankHeroModules>).modules.map((m) => m.kind)).toEqual(
          expect.arrayContaining(["live_swing", "threshold_sweat"])
        );

        // 2. Recover from missing_timestamp on fresh 58%
        const fromMissing = runUpdate(
          base({
            hero_probability: 0.55,
            hero_probability_observed_at: null,
            story_ranked_modules: rankHeroModules(phase, []),
            story_commentary: {
              schema_version: 1,
              phase,
              phase_label: phase === "in_play" ? "Live" : phase === "intermission" ? "Intermission" : "Delayed",
              status: "withheld",
              withheld_reason: "missing_timestamp",
              as_of: null,
              source_label: "Blended market",
              lines: [],
            },
          }),
          mode,
          0.58,
          freshTs,
        );
        expect((fromMissing.story_commentary as GroundedCommentaryPayload).status).toBe("ready");

        // 3. Pinned blend stays withheld
        const fromPinned = runUpdate(
          base({
            hero_probability: 0.55,
            hero_probability_observed_at: agedTs,
            live_probability_pinned: { pinned: true },
            story_ranked_modules: rankHeroModules(phase, []),
            story_commentary: {
              schema_version: 1,
              phase,
              phase_label: phase === "in_play" ? "Live" : phase === "intermission" ? "Intermission" : "Delayed",
              status: "withheld",
              withheld_reason: "pinned_quote",
              as_of: agedTs,
              source_label: "Blended market",
              lines: [],
            },
          }),
          mode,
          0.58,
          freshTs,
        );
        expect((fromPinned.story_commentary as GroundedCommentaryPayload).status).toBe("withheld");
        expect((fromPinned.story_commentary as GroundedCommentaryPayload).withheld_reason).toBe("pinned_quote");

        // 4. Move 78% -> 58%: Close Finish Watch (threshold_sweat) newly appears
        const from78 = runUpdate(
          base({
            hero_probability: 0.78,
            hero_probability_observed_at: freshTs,
            win_probability_sources: { kalshi: { value: 0.78, updated_at: freshTs } },
            story_ranked_modules: rankHeroModules(phase, [
              { kind: "pre_game_outlook", title: "Matchup Preview", item_count: 1 },
              { kind: "live_swing", title: "Biggest Swing", item_count: 1, signal_boost: 16.5 },
            ]),
            story_commentary: {
              ...READY_COMMENTARY,
              phase,
              as_of: freshTs,
            },
          }),
          mode,
          0.58,
          "2026-12-28T16:56:10Z",
        );
        expect((from78.story_ranked_modules as ReturnType<typeof rankHeroModules>).modules.map((m) => m.kind)).toContain(
          "threshold_sweat"
        );

        // 5. Move 45% -> 58%: Biggest Swing (live_swing) newly appears
        const from45 = runUpdate(
          base({
            hero_probability: 0.45,
            hero_probability_observed_at: freshTs,
            win_probability_sources: { kalshi: { value: 0.45, updated_at: freshTs } },
            story_ranked_modules: rankHeroModules(phase, [
              { kind: "pre_game_outlook", title: "Matchup Preview", item_count: 1 },
              { kind: "threshold_sweat", title: "Close Finish Watch", item_count: 1 },
            ]),
            story_commentary: {
              ...READY_COMMENTARY,
              phase,
              as_of: freshTs,
            },
          }),
          mode,
          0.58,
          "2026-12-28T16:56:10Z",
        );
        expect((from45.story_ranked_modules as ReturnType<typeof rankHeroModules>).modules.map((m) => m.kind)).toContain(
          "live_swing"
        );
      }
    }
  });

  it("withholds commentary and modules when source removal ages the observation clock at the same probability (Checker #8173079585)", () => {
    const freshTs = "2026-12-28T16:58:00Z";
    const agedTs = "2026-12-28T14:00:00Z";
    for (const phase of ["in_play", "intermission", "delayed"] as const) {
      const prevEvent = {
        id: 1,
        home_team: "Buffalo Bills",
        away_team: "Miami Dolphins",
        status: "live",
        sport: "football",
        hero_probability: 0.55,
        hero_probability_away: 0.45,
        hero_probability_source: "blend",
        hero_probability_observed_at: freshTs,
        blend_fold_revision: { "1": 1 },
        opening_odds: { home_probability: 0.45 },
        win_probability_sources: {
          kalshi: { value: 0.55, updated_at: agedTs, display_name: "Kalshi", type: "prediction_market", color: "#006747" },
          polymarket: { value: 0.55, updated_at: freshTs, display_name: "Polymarket", type: "prediction_market", color: "#2563EB" },
        },
        story_ranked_modules: rankHeroModules(phase, [
          { kind: "pre_game_outlook", title: "Matchup Preview", item_count: 1 },
          { kind: "live_swing", title: "Biggest Swing", item_count: 1, signal_boost: 5 },
          { kind: "threshold_sweat", title: "Close Finish Watch", item_count: 1 },
        ]),
        story_commentary: {
          schema_version: 1,
          phase,
          phase_label: phase === "in_play" ? "Live" : phase === "intermission" ? "Intermission" : "Delayed",
          status: "ready" as const,
          withheld_reason: null,
          as_of: freshTs,
          source_label: "Combined probability",
          lines: [
            { kind: "headline_prob", text: "Live: Buffalo Bills stands at 55%.", metrics: { current_prob: 0.55, current_pct: "55%" } },
          ],
        },
      };

      const out = adoptFoldedQuote(
        prevEvent,
        {
          event_id: 1,
          status: "live",
          folded_quote: {
            event_id: 1,
            hero_probability: 0.55,
            hero_probability_away: 0.45,
            hero_probability_source: "blend",
            hero_probability_observed_at: agedTs,
            blend_fold_revision: { "1": 2 },
            hero_sportsbook_count: null,
            win_probability_sources: {
              kalshi: { value: 0.55, updated_at: agedTs, display_name: "Kalshi", type: "prediction_market", color: "#006747" },
            },
            status: "live",
            sport: "football",
            hero_settled_result: null,
          },
        },
        1,
      );
      expect(out.handled).toBe(true);
      const next = out.next as typeof prevEvent;
      expect(next.story_commentary.status).toBe("withheld");
      expect(next.story_commentary.withheld_reason).toBe("stale_quote");
      expect(next.story_commentary.as_of).toBe(agedTs);
      expect(next.story_commentary.lines).toEqual([]);
      expect(next.story_ranked_modules.modules).toEqual([]);
    }
  });

  it("recomputes and withholds pre_event Matchup Preview and source_label in both directions (with and without price history)", () => {
    const freshTs = "2026-12-28T16:58:00Z";
    const agedTs = "2026-12-28T14:00:00Z";

    for (const hasPriceHistory of [false, true]) {
      const baseModules = [
        { kind: "pre_game_outlook", title: "Matchup Preview", item_count: 1, reason: "opening_and_pregame_line" },
        ...(hasPriceHistory
          ? [{ kind: "prop_spotlight", title: "Key Markets", item_count: 1, reason: "price_history_available" }]
          : []),
      ];

      // 1. Fresh -> Aged at the same probability (only fresh source disappears)
      const freshPrev = {
        id: 7,
        home_team: "Buffalo Bills",
        away_team: "Miami Dolphins",
        status: "scheduled",
        sport: "football",
        hero_probability: 0.55,
        hero_probability_away: 0.45,
        hero_probability_source: "blend",
        hero_probability_observed_at: freshTs,
        blend_fold_revision: { "7": 1 },
        opening_odds: { home_probability: 0.45 },
        win_probability_sources: {
          kalshi: { value: 0.55, updated_at: agedTs, display_name: "Kalshi", type: "prediction_market", color: "#006747" },
          polymarket: { value: 0.55, updated_at: freshTs, display_name: "Polymarket", type: "prediction_market", color: "#2563EB" },
        },
        story_ranked_modules: rankHeroModules("pre_event", baseModules),
        story_commentary: {
          schema_version: 1,
          phase: "pre_event" as const,
          phase_label: "Pre-Game",
          status: "ready" as const,
          withheld_reason: null,
          as_of: freshTs,
          source_label: "Blended market",
          lines: [
            { kind: "headline_prob", text: "Pre-game: Buffalo Bills vs. Miami Dolphins stands at 55% for Buffalo Bills.", metrics: { current_prob: 0.55, current_pct: "55%" } },
          ],
        },
      };

      const dropped = adoptFoldedQuote(
        freshPrev,
        {
          event_id: 7,
          status: "scheduled",
          folded_quote: {
            event_id: 7,
            hero_probability: 0.55,
            hero_probability_away: 0.45,
            hero_probability_source: "blend",
            hero_probability_observed_at: agedTs,
            blend_fold_revision: { "7": 2 },
            hero_sportsbook_count: null,
            win_probability_sources: {
              kalshi: { value: 0.55, updated_at: agedTs, display_name: "Kalshi", type: "prediction_market", color: "#006747" },
            },
            status: "scheduled",
            sport: "football",
            hero_settled_result: null,
          },
        },
        7,
      );
      expect(dropped.handled).toBe(true);
      const afterDrop = dropped.next as typeof freshPrev;
      expect(afterDrop.story_commentary.status).toBe("withheld");
      expect(afterDrop.story_commentary.withheld_reason).toBe("stale_quote");
      expect(afterDrop.story_commentary.as_of).toBe(agedTs);
      expect(afterDrop.story_commentary.source_label).toBe("Combined probability");
      expect(afterDrop.story_commentary.lines).toEqual([]);
      expect(afterDrop.story_ranked_modules.modules.map((m) => m.kind)).toEqual(
        hasPriceHistory ? ["prop_spotlight"] : [],
      );
      expect(afterDrop.story_ranked_modules.withheld_modules).toContainEqual({
        kind: "pre_game_outlook",
        title: "Matchup Preview",
        reason: "stale",
      });

      // 2. Aged -> Fresh at the same probability (fresh source returns)
      const returned = adoptFoldedQuote(
        afterDrop,
        {
          event_id: 7,
          status: "scheduled",
          folded_quote: {
            event_id: 7,
            hero_probability: 0.55,
            hero_probability_away: 0.45,
            hero_probability_source: "blend",
            hero_probability_observed_at: freshTs,
            blend_fold_revision: { "7": 3 },
            hero_sportsbook_count: null,
            win_probability_sources: {
              kalshi: { value: 0.55, updated_at: agedTs, display_name: "Kalshi", type: "prediction_market", color: "#006747" },
              polymarket: { value: 0.55, updated_at: freshTs, display_name: "Polymarket", type: "prediction_market", color: "#2563EB" },
            },
            status: "scheduled",
            sport: "football",
            hero_settled_result: null,
          },
        },
        7,
      );
      expect(returned.handled).toBe(true);
      const afterReturn = returned.next as typeof freshPrev;
      expect(afterReturn.story_commentary.status).toBe("ready");
      expect(afterReturn.story_commentary.withheld_reason).toBeNull();
      expect(afterReturn.story_commentary.as_of).toBe(freshTs);
      expect(afterReturn.story_commentary.source_label).toBe("Combined probability");
      expect(afterReturn.story_commentary.lines[0].text).toContain("Pre-game:");
      expect(afterReturn.story_commentary.lines[0].text).not.toMatch(/\bprice[ds]?\b/i);
      expect(afterReturn.story_ranked_modules.modules.map((m) => m.kind)).toEqual(
        hasPriceHistory ? ["pre_game_outlook", "prop_spotlight"] : ["pre_game_outlook"],
      );
      expect(afterReturn.story_ranked_modules.withheld_modules).toEqual([]);
    }
  });
});
