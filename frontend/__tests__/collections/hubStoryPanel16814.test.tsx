/** @jest-environment jsdom */
import fs from "fs";
import path from "path";
import React, { act } from "react";
import { createRoot } from "react-dom/client";
import HubStoryPanel from "@/components/collections/HubStoryPanel";
import {
  HUB_WITHHELD_COPY,
  parseHubStoryFields,
  type GroundedCommentaryPayload,
  type StoryRankedModulesPayload,
} from "@/lib/hubStoryComposer";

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

const RANKED_LIVE: StoryRankedModulesPayload = {
  schema_version: 1,
  phase: "in_play",
  phase_label: "Live",
  modules: [
    { kind: "live_swing", title: "Live Games", rank: 1, score: 96, item_count: 2, reason: "active_events" },
    { kind: "cross_event_ripple", title: "Related Collections", rank: 2, score: 92, item_count: 2, reason: "related_collections" },
    { kind: "threshold_sweat", title: "Close Probability Watch", rank: 3, score: 88, item_count: 3, reason: "competitive_win_range" },
  ],
  withheld_modules: [{ kind: "final_recap", title: "Final Recap", reason: "ineligible_for_phase" }],
};

const COMM_LIVE: GroundedCommentaryPayload = {
  schema_version: 1,
  phase: "in_play",
  phase_label: "Live",
  status: "ready",
  withheld_reason: null,
  as_of: "2026-12-28T19:55:00Z",
  source_label: "Combined probabilities",
  lines: [
    { kind: "hub_summary", text: "Live: 2 live events and 4 upcoming in NFL Week 12." },
    { kind: "close_watch_summary", text: "3 entries currently between 35% and 65% probability." },
  ],
};

describe("HubStoryPanel (#16814 & #12288)", () => {
  beforeEach(() => {
    jest.useFakeTimers({ now: new Date("2026-12-28T20:00:00Z") });
  });

  afterEach(() => {
    jest.useRealTimers();
  });

  it("returns null when neither rankedModules nor commentary is provided", () => {
    expect(renderHtml(<HubStoryPanel rankedModules={null} commentary={null} />)).toBe("");
  });

  it("uses ruling-138 wording in HUB_WITHHELD_COPY (zero 'price' or 'stale')", () => {
    for (const copy of Object.values(HUB_WITHHELD_COPY)) {
      expect(copy.toLowerCase()).not.toContain("stale");
      expect(copy.toLowerCase()).not.toMatch(/\bprice[ds]?\b/);
      expect(copy.toLowerCase()).not.toContain("kalshi");
      expect(copy.toLowerCase()).not.toContain("polymarket");
    }
  });

  it("renders live collection brief with design-system tokens and zero raw palette colors", () => {
    const html = renderHtml(<HubStoryPanel rankedModules={RANKED_LIVE} commentary={COMM_LIVE} />);
    expect(html).toContain('data-testid="hub-story-panel"');
    expect(html).toContain('data-phase="in_play"');
    expect(html).toContain("Collection Brief");
    expect(html).toContain("Live: 2 live events and 4 upcoming in NFL Week 12.");
    expect(html).toContain("Observed probabilities only");
    expect(html).toContain("bg-surface-card");
    expect(html).toContain("border-surface-border");
    expect(html).not.toMatch(/\b(?:bg-white|(?:bg|text|border)-(?:stone|emerald|amber)-\d)/);
    expect(html.toLowerCase()).not.toMatch(/\bprice[ds]?\b/);
    expect(html.toLowerCase()).not.toContain("because");
  });

  it("renders explicit ruling-138 withheld messages cleanly", () => {
    const html = renderHtml(
      <HubStoryPanel
        rankedModules={{ ...RANKED_LIVE, modules: [] }}
        commentary={{
          ...COMM_LIVE,
          status: "withheld",
          withheld_reason: "pinned_quote",
          lines: [],
        }}
      />
    );
    expect(html).toContain("Summary withheld — live probability has not moved recently.");
    expect(html.toLowerCase()).not.toMatch(/\bprice[ds]?\b/);
  });

  it("parses valid payloads defensively and ignores malformed values", () => {
    const empty = parseHubStoryFields({ story_ranked_modules: "bad", story_commentary: 123 });
    expect(empty).toEqual({});

    const parsed = parseHubStoryFields({
      story_ranked_modules: RANKED_LIVE,
      story_commentary: COMM_LIVE,
    });
    expect(parsed.storyRankedModules?.phase).toBe("in_play");
    expect(parsed.storyCommentary?.status).toBe("ready");
  });

  it("is wired into CollectionHub beneath the header", () => {
    const hubPath = path.join(process.cwd(), "components/collections/CollectionHub.tsx");
    const source = fs.readFileSync(hubPath, "utf8");
    expect(source).toContain('import HubStoryPanel from "./HubStoryPanel"');
    expect(source).toContain("<HubStoryPanel");
    expect(source.indexOf("<HubStoryPanel")).toBeGreaterThan(source.indexOf("</header>"));
  });
});
