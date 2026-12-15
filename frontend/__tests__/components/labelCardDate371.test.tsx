import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import UnifiedLabelCard, {
  formatLabelCardEyebrowDate,
} from "@/components/admin/UnifiedLabelCard";

describe("Call 371 item 7 (#14562): reader date format on labeling cards", () => {
  beforeAll(() => {
    jest.useFakeTimers();
    jest.setSystemTime(new Date("2026-12-14T20:00:00Z"));
  });

  afterAll(() => {
    jest.useRealTimers();
  });

  test("formats raw ISO dates in card top lines across all card kinds while keeping reader labels intact", () => {
    expect(formatLabelCardEyebrowDate("2028-07-26")).toBe("Jul 26, 2028");
    expect(formatLabelCardEyebrowDate("2028-07-26T00:00:00Z")).toBe("Jul 26, 2028");
    expect(formatLabelCardEyebrowDate("Nov 30, 2025")).toBe("Nov 30, 2025");
    expect(formatLabelCardEyebrowDate("2026–27 Season")).toBe("2026–27 Season");

    const singleHtml = renderToStaticMarkup(
      React.createElement(UnifiedLabelCard, {
        kind: "discover_single",
        prompt: "Worth showing in Discover?",
        card: {
          title: "Will Northbridge Lab open a third studio?",
          headline: null,
          category: "Tech",
          date_line: "2028-07-26",
          layout: "binary",
          preview_rows: [
            { label: "Yes", percent: 62 },
            { label: "No", percent: 38 },
          ],
          outcomes: ["Yes", "No"],
          what_to_check: ["Check if a casual reader understands what happens next."],
        },
      }),
    );
    expect(singleHtml).not.toContain("2028-07-26");
    expect(singleHtml).toContain("Tech · Jul 26, 2028");

    const claimHtml = renderToStaticMarkup(
      React.createElement(UnifiedLabelCard, {
        kind: "claim_truth",
        prompt: "Is this claim true?",
        card: {
          market_id: 900001,
          title: "Harbor Cinema weekend opening threshold",
          category: "Entertainment",
          date_line: "2028-07-26",
          outcomes: ["Yes", "No"],
          rules_note: "Counts domestic Friday-Sunday box office.",
          claim_text: "Opens before summer 2029.",
          what_to_check: ["Check the summary claim."],
        },
      }),
    );
    expect(claimHtml).not.toContain("2028-07-26");
    expect(claimHtml).toContain("Entertainment · Jul 26, 2028");

    const compareHtml = renderToStaticMarkup(
      React.createElement(UnifiedLabelCard, {
        kind: "compare_pair",
        prompt: "Which framing is clearer?",
        card: {
          card_a: {
            label: "Card A",
            category: "Science",
            eyebrow_date: "2028-07-26",
            title: "Redwood Observatory mirror alignment",
            layout: "binary",
            preview_rows: [
              { label: "Yes", percent: 71 },
              { label: "No", percent: 29 },
            ],
          },
          card_b: {
            label: "Card B",
            category: "Science",
            eyebrow_date: "Nov 30, 2025",
            title: "Redwood Observatory test launch",
            layout: "binary",
            preview_rows: [
              { label: "Yes", percent: 55 },
              { label: "No", percent: 45 },
            ],
          },
          what_to_check: ["Compare which card is clearer on a phone."],
        },
      }),
    );
    expect(compareHtml).not.toContain("2028-07-26");
    expect(compareHtml).toContain("Science · Jul 26, 2028");
    expect(compareHtml).toContain("Science · Nov 30, 2025");
  });
});
