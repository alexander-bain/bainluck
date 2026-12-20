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

let mockAuthState: {
  secret: string;
  mode: "secret" | "account";
  email: string | null;
  displayName: string | null;
  accessLevel: "reader" | "labeler" | "admin" | "owner" | null;
  clearSecret: jest.Mock;
} = {
  secret: "test-secret-000",
  mode: "secret",
  email: null,
  displayName: null,
  accessLevel: null,
  clearSecret: jest.fn(),
};

jest.mock("@/components/admin/AdminAuthProvider", () => ({
  __esModule: true,
  default: ({ children }: { children: React.ReactNode }) =>
    React.createElement(React.Fragment, null, children),
  useAdminAuth: () => mockAuthState,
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

  test("registers all three GA4 hooks before any conditional return and hides admin links from labeler accounts", () => {
    mockAuthState = {
      secret: "tok-labeler",
      mode: "account",
      email: "jordan@example.com",
      displayName: "Jordan",
      accessLevel: "labeler",
      clearSecret: jest.fn(),
    };
    const labelerHtml = renderToStaticMarkup(React.createElement(UnifiedLabelPage));
    expect(mockPageTracking).toHaveBeenCalledWith({ pageType: "admin_grade" });
    expect(mockScrollDepth).toHaveBeenCalledWith({ pageType: "admin_grade" });
    expect(mockEngagementTime).toHaveBeenCalledWith({ pageType: "admin_grade" });
    expect(labelerHtml).toContain("Loading labeling set");
    expect(labelerHtml).not.toContain("/grade/pair");
    expect(labelerHtml).not.toContain("/grade/groupings");
    expect(labelerHtml).not.toContain("Morning card grade");

    mockAuthState = {
      secret: "tok-admin",
      mode: "account",
      email: "admin@example.com",
      displayName: "Admin",
      accessLevel: "admin",
      clearSecret: jest.fn(),
    };
    const adminHtml = renderToStaticMarkup(React.createElement(UnifiedLabelPage));
    // Call 373 item 2: footer links to other grading screens are removed from Shell;
    // waiting admin screens appear as inbox rows only when they have work waiting.
    expect(adminHtml).not.toContain("Morning card grade");
    expect(adminHtml).not.toContain("/grade/pair");
    expect(adminHtml).not.toContain("/grade/groupings");

    const labelPageSrc = fs.readFileSync(
      path.resolve(__dirname, "../../app/grade/label/page.tsx"),
      "utf-8",
    );
    expect(labelPageSrc).toContain("left");
    expect(labelPageSrc).not.toContain("examples ·");
    expect(labelPageSrc).toContain("aria-pressed={false}");
    expect(labelPageSrc).toContain("[@media(hover:hover)]:hover:bg-surface-elevated");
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

  test("one fun grade covers two full titles side by side with their class", () => {
    const html = renderToStaticMarkup(
      React.createElement(UnifiedLabelCard, {
        kind: "compare_pair",
        prompt: "Would these be fun together?",
        card: {
          layout: "fun_pair",
          context_line: "Rivals",
          card_a: { label: "A", title: "Blue orchard", preview_rows: [{ label: "Ignore", percent: 12 }] },
          card_b: { label: "B", title: "Gold orchard" },
          what_to_check: [],
        },
      }),
    );
    for (const text of ["grid-cols-2", "Blue orchard", "Gold orchard", "Rivals"]) {
      expect(html).toContain(text);
    }
    expect(html).not.toMatch(/Compare A vs B|Ignore|%/);
  });

  test("UnifiedLabelCard renders all three question kinds as real phone reader cards without internal notes", () => {
    const claimHtml = renderToStaticMarkup(
      React.createElement(UnifiedLabelCard, {
        kind: "claim_truth",
        prompt: "Is this summary claim true, false, or can't you tell from the card?",
        card: {
          market_id: 72770923,
          title: "Amazon (AMZN) closes above ___ on Jan 15, 2025?",
          source: "",
          category: "Economics",
          date_line: "Resolves Jan 15, 2025",
          outcomes: ["$240", "$245"],
          rules_note: "Single-day close threshold.",
          claim_text: "Belongs under US.",
          what_to_check: ["Check if one company is named in the title."],
        },
      }),
    );
    expect(claimHtml).toContain("Claim to check");
    expect(claimHtml).toContain("Check if one company is named in the title.");
    expect(claimHtml).toContain("Amazon (AMZN) closes above");

    const compareHtml = renderToStaticMarkup(
      React.createElement(UnifiedLabelCard, {
        kind: "compare_pair",
        prompt: "Which framing helps a casual football fan more?",
        card: {
          context_line: "internal-note-should-not-render",
          card_a: {
            label: "Card A",
            category: "College Football",
            eyebrow_date: "2025 Season",
            title: "Alabama 2025 Regular Season Wins",
            layout: "rows",
            preview_rows: [
              { label: "10 or more wins", percent: 58 },
              { label: "9 or more wins", percent: 76 },
            ],
          },
          card_b: {
            label: "Card B",
            category: "College Football",
            eyebrow_date: "2025 Season",
            title: "College Football: 2025 Regular Season Wins",
            layout: "rows",
            preview_rows: [
              { label: "Alabama · 10+ wins", percent: 58 },
              { label: "Washington · 8+ wins", percent: 44 },
            ],
            footer_note: "+ 28 more teams",
          },
          what_to_check: ["Check which card is easier to understand at a glance on a phone."],
        },
      }),
    );
    expect(compareHtml).toContain("Card A");
    expect(compareHtml).toContain("Card B");
    expect(compareHtml).toContain("Alabama 2025 Regular Season Wins");
    expect(compareHtml).toContain("quiet-fill-percent-box");
    expect(compareHtml).toContain("+ 28 more teams");
    expect(compareHtml).not.toContain("internal-note-should-not-render");

    const triageHtml = renderToStaticMarkup(
      React.createElement(UnifiedLabelCard, {
        kind: "keep_fix_drop",
        prompt: "Should a reader see this card as-is, fix a detail, or drop it?",
        card: {
          title: "Will Boston Bruins advance to the Second Round of the 2025 Stanley Cup Playoffs?",
          headline: "Up 39 points recently",
          source: "internal-venue-should-not-render",
          category: "Hockey",
          date_line: "Jan 15, 2025",
          layout: "binary",
          preview_rows: [
            { label: "Yes", percent: 52 },
            { label: "No", percent: 48 },
          ],
          outcomes: ["Yes", "No"],
          issue_context: "internal-context-should-not-render",
          what_to_check: ["Check if the headline makes sense alongside 52% Yes."],
        },
      }),
    );
    expect(triageHtml).toContain("Up 39 points recently");
    expect(triageHtml).toContain("Yes 52%");
    expect(triageHtml).toContain("No 48%");
    expect(triageHtml).not.toContain("internal-venue-should-not-render");
    expect(triageHtml).not.toContain("internal-context-should-not-render");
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
    ).toBe("No shared peer answers to compare against yet.");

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
