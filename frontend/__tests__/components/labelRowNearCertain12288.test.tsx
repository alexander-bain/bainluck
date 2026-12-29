/**
 * #12288: an open market never reads 100% on the grading card.
 *
 * `contracts/label_row_near_certain.json` holds the rows the server sends
 * (backend/tests/test_label_row_near_certain_12288.py builds the open ones from their
 * prices). Each is drawn here by the real card, on both ways a draft reaches it.
 */
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";

import UnifiedLabelCard from "@/components/admin/UnifiedLabelCard";
import type { KeepFixDropCardData } from "@/lib/ranking/unifiedLabelSession";
import TABLE from "../../../contracts/label_row_near_certain.json";

type Case = (typeof TABLE.open)[number] | (typeof TABLE.settled)[number];

const name = (c: Case) => ("price" in c ? `open at ${c.price}` : "settled");
const CASES = [...TABLE.open, ...TABLE.settled].map((c) => [name(c), c] as const);

function draw(c: Case, source: string, layout: "rows" | "bars", kind: "keep_fix_drop" | "assigned_card") {
  const card: KeepFixDropCardData = {
    title: "Five made-up markets",
    headline: "Winter games",
    source,
    category: "Collection preview",
    date_line: "As it looked Jan 8, 2032 · 12:00 PM PT",
    layout,
    preview_rows: [{ label: "Lower score · Marsh", ...c.row }],
    outcomes: ["Lower score · Marsh"],
    what_to_check: [],
  };
  return renderToStaticMarkup(
    <UnifiedLabelCard kind={kind} prompt="Great, keep, fix, dull, or drop this card?" card={card} />,
  );
}

const box = (html: string) =>
  html.match(/data-quiet-fill-pct="(\d+)"[\s\S]*?<span class="relative[^>]*>([\s\S]*?)<\/span><\/span>/);
const words = (html: string) => html.replace(/<[^>]+>/g, "").replace(/&gt;/g, ">").replace(/&lt;/g, "<");

describe.each(["keep_fix_drop", "assigned_card"] as const)("a row of a %s draft", (kind) => {
  describe.each(["discover", ""])("from source %p", (source) => {
    test.each(CASES)("%s prints its number in a filled box", (_name, c) => {
      const [, fill, text] = box(draw(c, source, "rows", kind)) ?? [];
      expect({ prints: words(text ?? ""), fills: Number(fill) }).toEqual({ prints: c.prints, fills: c.fills });
    });

    test.each(CASES)("%s fills its bar", (_name, c) => {
      const widths = [...draw(c, source, "bars", kind).matchAll(/bg-accent-brand" style="width:(\d+)%"/g)];
      expect(widths.map((m) => Number(m[1]))).toEqual([c.fills]);
    });
  });
});

test("words that are not a percent keep their plain box", () => {
  const html = draw({ row: { percent: null, display_value: "Live" } } as unknown as Case, "discover", "rows", "keep_fix_drop");
  expect(words(html)).toContain("Live");
  expect(box(html)).toBeNull();
});
