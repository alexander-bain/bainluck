/**
 * #14552 + Decision 638: A — Outside-helper mixed frozen-100 labeling UI & results tests.
 */

import fs from "node:fs";
import path from "node:path";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";

import UnifiedLabelCard from "@/components/admin/UnifiedLabelCard";
import {
  answerBadgeClass,
  formatAnswerLabel,
  formatOwnerMatchSummary,
  type ComparePairCardData,
  type KeepFixDropCardData,
  type OwnerLabelHelperSetRow,
} from "@/lib/ranking/unifiedLabelSession";

describe("#14552 + 638:A mixed frozen-100 deck frontend", () => {
  it("renders discover_single, grouping_judge, keep_fix_drop, and compare_pair with kind pills and top question heading", () => {
    const singleCard: KeepFixDropCardData = {
      title: "Federal Reserve December Rate Decision",
      headline: "88% hold vs 12% cut",
      category: "Economics",
      date_line: "As it looked Jun 15, 2024",
      layout: "binary",
      preview_rows: [
        { label: "Hold", percent: 88 },
        { label: "Cut 25 bps", percent: 12 },
      ],
      outcomes: ["Hold", "Cut 25 bps"],
      what_to_check: ["Judge whether this Discover card deserves to be shown."],
    };

    const groupingCard: KeepFixDropCardData = {
      title: "Fed & Rates",
      headline: "Three Federal Reserve rate and chair odds grouped together",
      category: "Economics",
      date_line: "Grouping · As it looked Jun 24, 2024",
      layout: "rows",
      preview_rows: [
        { label: "Fed Decision in December?", percent: 85 },
        { label: "Next Fed Chair nominee", percent: 62 },
      ],
      outcomes: ["Fed Decision in December?", "Next Fed Chair nominee"],
      what_to_check: ["Do these rows tell one cohesive story together?"],
    };

    const compareCard: ComparePairCardData = {
      context_line: "",
      card_a: {
        label: "Card A",
        category: "Sports",
        eyebrow_date: "Jun 2024",
        title: "Celtics win NBA Finals",
        headline: "24% chance",
        layout: "binary",
        preview_rows: [
          { label: "Yes", percent: 24 },
          { label: "No", percent: 76 },
        ],
      },
      card_b: {
        label: "Card B",
        category: "Sports",
        eyebrow_date: "Jun 2024",
        title: "Boston Basketball Champion",
        headline: "Side A vs Side B",
        layout: "binary",
        preview_rows: [
          { label: "Yes", percent: 24 },
          { label: "No", percent: 76 },
        ],
      },
      what_to_check: ["Pick whichever card reads more clearly."],
    };

    const discoverHtml = renderToStaticMarkup(
      <UnifiedLabelCard
        kind="discover_single"
        prompt="How good is this Discover card?"
        card={singleCard}
      />,
    );
    expect(discoverHtml).toContain("Discover card");
    expect(discoverHtml).toContain("text-xl font-bold");
    expect(discoverHtml).toContain("How good is this Discover card?");
    expect(discoverHtml).toContain("As it looked Jun 15, 2024");

    const groupingHtml = renderToStaticMarkup(
      <UnifiedLabelCard
        kind="grouping_judge"
        prompt="Do these markets belong together as one card?"
        card={groupingCard}
      />,
    );
    expect(groupingHtml).toContain("Grouping");
    expect(groupingHtml).toContain("Do these markets belong together as one card?");
    expect(groupingHtml).toContain("Fed &amp; Rates");

    const triageHtml = renderToStaticMarkup(
      <UnifiedLabelCard
        kind="keep_fix_drop"
        prompt="Keep for readers, fix a detail, or drop it?"
        card={singleCard}
      />,
    );
    expect(triageHtml).toContain("Card check");

    const compareHtml = renderToStaticMarkup(
      <UnifiedLabelCard
        kind="compare_pair"
        prompt="Which card is clearer on a phone?"
        card={compareCard}
      />,
    );
    expect(compareHtml).toContain("Compare A vs B");
    expect(compareHtml).toContain("Celtics win NBA Finals");
  });

  it("formats outside-deck answers, grouping ratings, and owner match summary", () => {
    expect(formatAnswerLabel("great")).toBe("Great");
    expect(formatAnswerLabel("keep")).toBe("Keep");
    expect(formatAnswerLabel("fix")).toBe("Fix");
    expect(formatAnswerLabel("dull")).toBe("Dull");
    expect(formatAnswerLabel("drop")).toBe("Drop");
    expect(formatAnswerLabel("shareable")).toBe("Shareable");
    expect(formatAnswerLabel("interesting")).toBe("Interesting");
    expect(formatAnswerLabel("neither")).toBe("Neither");
    expect(formatAnswerLabel("amazing")).toBe("Amazing");
    expect(formatAnswerLabel("fine")).toBe("Fine");
    expect(formatAnswerLabel("no")).toBe("No");

    expect(answerBadgeClass("great")).toContain("accent-success");
    expect(answerBadgeClass("dull")).toContain("text-text-secondary-strong");
    expect(answerBadgeClass("shareable")).toContain("accent-success");
    expect(answerBadgeClass("amazing")).toContain("accent-success");
    expect(answerBadgeClass("interesting")).toContain("accent-warning");
    expect(answerBadgeClass("fine")).toContain("accent-warning");
    expect(answerBadgeClass("neither")).toContain("accent-danger");
    expect(answerBadgeClass("no")).toContain("accent-danger");

    expect(formatOwnerMatchSummary(undefined)).toBe("—");
    const row: OwnerLabelHelperSetRow = {
      batch_id: "label-outside-test-100-v1",
      title: "Outside",
      short_label: "Outside 100",
      total_items: 126,
      grader: "user:2",
      expert: false,
      pool: "helper_separate",
      done_count: 10,
      last_answered_at: null,
      peer_overlap_items: 0,
      peer_matched_items: 0,
      peer_agreement_rate: null,
      planted_seen: 1,
      planted_caught: 1,
      catch_rate: 1,
      known_clean_seen: 1,
      false_alarms: 0,
      false_alarm_rate: 0,
      known_total: 2,
      known_exact_matches: 2,
      known_accuracy: 1,
      owner_overlap_items: 8,
      owner_exact_matched_items: 6,
      owner_agreement_rate: 0.75,
      owner_binary_matched_items: 7,
      owner_binary_agreement_rate: 0.875,
    };
    expect(formatOwnerMatchSummary(row)).toBe("75% (6/8)");
  });

  it("uses per-item choices and sticky fixed-slot button dock in /grade/label", () => {
    const labelPageSrc = fs.readFileSync(
      path.join(__dirname, "..", "app", "grade", "label", "page.tsx"),
      "utf8",
    );
    expect(labelPageSrc).toContain("item.choices ?? batchDetail.choices");
    expect(labelPageSrc).toContain("ex.choices ?? batchDetail.choices");
    expect(labelPageSrc).toContain("batchDetail.items[itemIdx]?.choices ?? batchDetail.choices");
    expect(labelPageSrc).toMatch(/sticky bottom-(?:16 md:bottom-0|0)/);
  });

  it("renders percentages under 1 as <1% and explains full-card /grade owner comparison on results", () => {
    const underOneBinary: KeepFixDropCardData = {
      title: "Nashville Predators @ Anaheim Ducks",
      headline: null,
      category: "NHL",
      date_line: "Final · As it looked Jun 15, 2024",
      layout: "binary",
      preview_rows: [
        { label: "Nashville Predators", percent: 100 },
        { label: "Anaheim Ducks", percent: 0 },
      ],
      outcomes: ["Nashville Predators", "Anaheim Ducks"],
      what_to_check: ["Judge whether this Discover card deserves to be shown."],
    };
    const binaryHtml = renderToStaticMarkup(
      <UnifiedLabelCard kind="discover_single" prompt="Worth Discover?" card={underOneBinary} />,
    );
    expect(binaryHtml).toContain("Anaheim Ducks &lt;1%");
    expect(binaryHtml).not.toContain("Anaheim Ducks 0%");
    expect(binaryHtml).toContain("Final · As it looked Jun 15, 2024");

    const underOneRows: KeepFixDropCardData = {
      title: "Winner race",
      headline: "Clear leader",
      category: "Politics",
      date_line: "As it looked Jun 15, 2024",
      layout: "rows",
      preview_rows: [
        { label: "Leader", percent: 99 },
        { label: "Longshot", percent: 0 },
      ],
      outcomes: ["Leader", "Longshot"],
      what_to_check: ["Judge whether this Discover card deserves to be shown."],
    };
    const rowsHtml = renderToStaticMarkup(
      <UnifiedLabelCard kind="discover_single" prompt="Worth Discover?" card={underOneRows} />,
    );
    expect(rowsHtml).toContain("&lt;1%");

    const resultsSrc = fs.readFileSync(
      path.join(__dirname, "..", "app", "grade", "label", "results", "page.tsx"),
      "utf8",
    );
    expect(resultsSrc).toContain("full Discover card");
  });
});
