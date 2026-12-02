/**
 * #11996 (506: A) — Phone-first unified labeling page + helpers tests.
 */

import fs from "node:fs";
import path from "node:path";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";

const mockPageTracking = jest.fn();
const mockScrollDepth = jest.fn();
const mockEngagementTime = jest.fn();

jest.mock("next/navigation", () => ({
  useRouter: () => ({ push: jest.fn(), replace: jest.fn(), back: jest.fn() }),
  usePathname: () => "/grade/label",
  useSearchParams: () => new URLSearchParams(),
}));

jest.mock("@/hooks", () => ({
  usePageTracking: (arg: unknown) => mockPageTracking(arg),
  useScrollDepth: (arg: unknown) => mockScrollDepth(arg),
  useEngagementTime: (arg: unknown) => mockEngagementTime(arg),
}));

jest.mock("@/components/admin/AdminAuthProvider", () => ({
  __esModule: true,
  default: ({ children }: { children: React.ReactNode }) =>
    React.createElement(React.Fragment, null, children),
  useAdminAuth: () => ({
    secret: "test-secret-000",
    mode: "secret",
    email: null,
    clearSecret: jest.fn(),
  }),
}));

import UnifiedLabelPage from "@/app/grade/label/page";
import UnifiedLabelCard from "@/components/admin/UnifiedLabelCard";
import { saveWithOneRetry } from "@/lib/ranking/gradeSession";
import {
  batchDetailPath,
  batchFromSearch,
  batchSummaryPath,
  formatCheckFeedbackLines,
  formatPeerMatchLine,
  labelRequestInit,
  normalizeLabelerName,
} from "@/lib/ranking/unifiedLabelSession";

describe("#11996 (506: A) unified phone-first labeling page", () => {
  beforeEach(() => {
    mockPageTracking.mockClear();
    mockScrollDepth.mockClear();
    mockEngagementTime.mockClear();
  });

  test("registers all three GA4 hooks before any conditional return and renders shell cleanly", () => {
    const html = renderToStaticMarkup(React.createElement(UnifiedLabelPage));
    expect(mockPageTracking).toHaveBeenCalledWith({ pageType: "admin_grade" });
    expect(mockScrollDepth).toHaveBeenCalledWith({ pageType: "admin_grade" });
    expect(mockEngagementTime).toHaveBeenCalledWith({ pageType: "admin_grade" });
    expect(html).toContain("Loading labeling set");
  });

  test("uses light-mode design tokens only (no dark classes or raw hex)", () => {
    const files = [
      path.resolve(__dirname, "../../app/grade/label/page.tsx"),
      path.resolve(__dirname, "../../components/admin/UnifiedLabelCard.tsx"),
    ];
    for (const file of files) {
      const src = fs
        .readFileSync(file, "utf-8")
        .replace(/\/\*[\s\S]*?\*\//g, "")
        .replace(/\/\/.*$/gm, "");
      expect(src).not.toMatch(/\bdark:/);
      expect(src).not.toMatch(/\bbg-(?:slate|gray|zinc|neutral|stone)-9\d\d\b/);
      expect(src).not.toMatch(/#[0-9a-fA-F]{3,8}\b/);
    }
  });

  test("UnifiedLabelCard renders all three question kinds with inline context", () => {
    const claimHtml = renderToStaticMarkup(
      React.createElement(UnifiedLabelCard, {
        kind: "claim_truth",
        prompt: "Is this summary claim true, false, or can't you tell from the card?",
        card: {
          market_id: 72770923,
          title: "Amazon (AMZN) closes above ___ on Jan 15, 2025?",
          source: "Polymarket",
          category: "Economics",
          date_line: "Resolves Jan 15, 2025",
          outcomes: ["$240", "$245"],
          rules_note: "Single-day close threshold.",
          claim_text: "Belongs under US.",
          what_to_check: ["Named company in title?"],
        },
      }),
    );
    expect(claimHtml).toContain("Claim to check");
    expect(claimHtml).toContain("What to check");
    expect(claimHtml).toContain("Amazon (AMZN) closes above");

    const compareHtml = renderToStaticMarkup(
      React.createElement(UnifiedLabelCard, {
        kind: "compare_pair",
        prompt: "Which card is clearer?",
        card: {
          context_line: "Grouped NHL race",
          card_a: { label: "Card A", title: "100+ points race", subtitle: "Hockey", bullets: ["Connor McDavid · 74%"] },
          card_b: { label: "Card B", title: "Two tiny props", subtitle: "Split", bullets: ["72 separate cards"] },
          what_to_check: ["Easier on phone?"],
        },
      }),
    );
    expect(compareHtml).toContain("Card A");
    expect(compareHtml).toContain("Card B");
    expect(compareHtml).toContain("100+ points race");

    const triageHtml = renderToStaticMarkup(
      React.createElement(UnifiedLabelCard, {
        kind: "keep_fix_drop",
        prompt: "Keep, fix, or drop?",
        card: {
          title: "Spain General Election Winner",
          headline: "PSOE leads at 98%",
          source: "Kalshi + Polymarket",
          category: "Politics",
          date_line: "Jan 15, 2025",
          probability_text: "98% leader",
          outcomes: ["PSOE (98%)"],
          issue_context: "Both sources agree.",
          what_to_check: ["Clear for casual readers?"],
        },
      }),
    );
    expect(triageHtml).toContain("PSOE leads at 98%");
    expect(triageHtml).toContain("Both sources agree.");
  });

  test("pure helpers format peer agreement, check feedback, URLs, and 429 retry cleanly", async () => {
    expect(normalizeLabelerName("  Fable   Helper  ")).toBe("Fable Helper");
    expect(batchFromSearch("?batch=label-compare-v1")).toBe("label-compare-v1");
    expect(batchFromSearch("?batch=bad/slash")).toBeNull();
    expect(batchDetailPath("label-claim-v1")).toBe("/api/admin/ranking/label/batch/label-claim-v1");
    expect(batchSummaryPath("label-claim-v1")).toBe("/api/admin/ranking/label/summary?batch_id=label-claim-v1");
    expect(labelRequestInit("Fable Helper")).toEqual({
      headers: { "X-Grader-Name": "Fable%20Helper" },
    });

    expect(
      formatPeerMatchLine({
        batch_id: "label-claim-v1",
        surface: "label_claim",
        question_kind: "claim_truth",
        title: "Check a card claim",
        total_items: 12,
        grader: "Fable",
        grader_expert: false,
        grader_pool: "helper_separate",
        done_count: 12,
        peer_overlap_items: 0,
        peer_matched_items: 0,
        peer_agreement_rate: null,
        other_labeler_count: 0,
        check_performance: {
          planted_seen: 2,
          planted_caught: 2,
          catch_rate: 1,
          known_clean_seen: 2,
          false_alarms: 0,
          false_alarm_rate: 0,
          known_total: 4,
          known_exact_matches: 4,
          known_accuracy: 1,
        },
        helper_rows_kept_apart: true,
        expert_labeler_count: 0,
        helper_labeler_count: 1,
      }),
    ).toContain("first person to label");

    expect(
      formatPeerMatchLine({
        batch_id: "label-claim-v1",
        surface: "label_claim",
        question_kind: "claim_truth",
        title: "Check a card claim",
        total_items: 12,
        grader: "Fable",
        grader_expert: false,
        grader_pool: "helper_separate",
        done_count: 12,
        peer_overlap_items: 8,
        peer_matched_items: 7,
        peer_agreement_rate: 0.875,
        other_labeler_count: 1,
        check_performance: {
          planted_seen: 2,
          planted_caught: 2,
          catch_rate: 1,
          known_clean_seen: 2,
          false_alarms: 1,
          false_alarm_rate: 0.5,
          known_total: 4,
          known_exact_matches: 3,
          known_accuracy: 0.75,
        },
        helper_rows_kept_apart: true,
        expert_labeler_count: 1,
        helper_labeler_count: 1,
      }),
    ).toBe("Matched other labelers on 7 of 8 shared cards (88%).");

    expect(
      formatCheckFeedbackLines({
        planted_seen: 2,
        planted_caught: 2,
        catch_rate: 1,
        known_clean_seen: 2,
        false_alarms: 0,
        false_alarm_rate: 0,
        known_total: 4,
        known_exact_matches: 4,
        known_accuracy: 1,
      }),
    ).toEqual([
      "Caught 2 of 2 mistake checks",
      "Kept all 2 known-good checks clean (0 false alarms)",
    ]);

    let calls = 0;
    const waited: number[] = [];
    const res = await saveWithOneRetry(
      async () => {
        calls += 1;
        if (calls === 1) {
          return {
            status: 429,
            headers: { get: () => null },
            clone: () => ({ json: async () => ({ retry_after: 2 }) }),
          };
        }
        return {
          status: 200,
          headers: { get: () => null },
          clone: () => ({ json: async () => ({ status: "ok" }) }),
        };
      },
      async (ms) => {
        waited.push(ms);
      },
    );
    expect(calls).toBe(2);
    expect(waited).toEqual([2000]);
    expect(res.status).toBe(200);
  });
});
