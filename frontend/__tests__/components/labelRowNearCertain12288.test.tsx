/**
 * @jest-environment jsdom
 *
 * #12288: an open market never reads 100% on the grading card.
 *
 * `contracts/label_row_near_certain.json` holds the rows the server sends
 * (backend/tests/test_label_row_near_certain_12288.py builds the open ones from their
 * prices). Each is drawn here by the real card, on both ways a draft reaches it.
 */
import React, { act } from "react";
import { createRoot } from "react-dom/client";

import UnifiedLabelCard from "@/components/admin/UnifiedLabelCard";
import type { KeepFixDropCardData, ReaderCardRow } from "@/lib/ranking/unifiedLabelSession";
import TABLE from "../../../contracts/label_row_near_certain.json";

(globalThis as unknown as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

type Kind = "keep_fix_drop" | "assigned_card";

const CASES = [
  ...TABLE.open.map((c) => [`open at ${c.price}`, c] as const),
  ...TABLE.settled.map((c) => ["settled", c] as const),
];

async function draw(row: Omit<ReaderCardRow, "label">, source: string, layout: "rows" | "bars", kind: Kind) {
  const card: KeepFixDropCardData = {
    title: "Five made-up markets",
    headline: "Winter games",
    source,
    category: "Collection preview",
    date_line: "As it looked Jan 8, 2032 · 12:00 PM PT",
    layout,
    preview_rows: [{ label: "Lower score · Marsh", ...row }],
    outcomes: ["Lower score · Marsh"],
    what_to_check: [],
  };
  const page = document.createElement("div");
  await act(async () => {
    createRoot(page).render(
      <UnifiedLabelCard kind={kind} prompt="Great, keep, fix, dull, or drop this card?" card={card} />,
    );
  });
  return page;
}

const box = (page: Element) => page.querySelector('[data-testid="quiet-fill-percent-box"]');

beforeAll(() => {
  jest.useFakeTimers({ now: new Date("2032-01-09T20:00:00Z") });
});
afterAll(() => {
  jest.useRealTimers();
});

describe.each(["keep_fix_drop", "assigned_card"] as const)("a row of a %s draft", (kind) => {
  describe.each(["discover", ""])("from source %p", (source) => {
    test.each(CASES)("%s prints its number in a filled box", async (_name, c) => {
      const drawn = box(await draw(c.row, source, "rows", kind));
      expect({ prints: drawn?.textContent, fills: Number(drawn?.getAttribute("data-quiet-fill-pct")) }).toEqual({
        prints: c.prints,
        fills: c.fills,
      });
    });

    test.each(CASES)("%s fills its bar", async (_name, c) => {
      const page = await draw(c.row, source, "bars", kind);
      const bars = [...page.querySelectorAll<HTMLElement>(".h-1\\.5 .bg-accent-brand")];
      expect(bars.map((bar) => bar.style.width)).toEqual([`${c.fills}%`]);
    });
  });
});

test("words that are not a percent keep their plain box", async () => {
  const page = await draw({ percent: null, display_value: "Live" }, "discover", "rows", "keep_fix_drop");
  expect(page.textContent).toContain("Live");
  expect(box(page)).toBeNull();
});
