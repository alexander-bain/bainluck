/**
 * #13551 — a set of long chances says "1 in 8" beside "12%" instead of drawing three
 * nearly empty bars. The look was loved on Nov 23 and earned its own pile in the owner's
 * blind sort on Nov 28; every other machine-made set on Discover is drawn as bars.
 *
 * His rule for it: the percent is added beside it, never replaced. And a card is one
 * look: a single row that does not fit sends the whole card back to bars.
 *
 *   npx jest --testPathPatterns=longChancesSayOneInN13551
 */

import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import {
  MachineryDiscoverCard,
  type MachineryCardContract,
} from "@/components/collections/MachinerySectionRenderer";
import { oneInNRows } from "@/lib/oneInN";

const row = (name: string, percent: number | null, extra: Record<string, unknown> = {}) => ({
  outcome_id: name.length,
  name,
  probability: percent === null ? null : percent / 100,
  rendered_percent: percent,
  ...extra,
});
const LONG_CHANCES = [row("A hotel opens on the moon", 18), row("A dog wins a mayor's race", 12), row("Snow falls on Lantern Beach", 11)];

function card(rows: Record<string, unknown>[], over: Partial<MachineryCardContract> = {}): string {
  return renderToStaticMarkup(
    <MachineryDiscoverCard
      card={{
        slug: "machinery-made-up", form_id: "benchmark_strip", look: "one_in_n", kicker: "ODD · LONG SHOTS",
        title: "Long shots", subtitle: "", footer: "", section_count: 1, destination_href: "/collections/machinery-made-up",
        rows, ...over,
      }}
    />,
  );
}
const words = (html: string) => html.replace(/<[^>]*>/g, " ").replace(/&#x27;/g, "'").replace(/\s+/g, " ").trim();
const hasBars = (html: string) => html.includes("h-1.5 w-full");

test("18, 12 and 11 percent read 1 in 6, 1 in 8 and 1 in 9, with the percent beside each and no bar", () => {
  const html = card(LONG_CHANCES);
  expect(words(html)).toContain("A hotel opens on the moon 1 in 6 18%");
  expect(words(html)).toContain("A dog wins a mayor's race 1 in 8 12%");
  expect(words(html)).toContain("Snow falls on Lantern Beach 1 in 9 11%");
  expect(hasBars(html)).toBe(false);
});

test.each([
  ["a row above 25%", row("Even money", 50)],
  ["a row under 1%", { ...row("Almost never", 1), probability: 0.004, rendered_percent: 0 }],
  ["a 0.5% row, which prints 1% but is 1 in 200", { ...row("Hardly ever", 1), probability: 0.005 }],
  ["a 0.99% row, which prints 1%", { ...row("Hardly ever", 1), probability: 0.0099 }],
  ["a decided row", row("Already out", 5, { settled_out: true })],
  ["a row that happened", row("Done", 100)],
  ["a row with no number", row("Nobody has priced it", null)],
  ["a row with a whole percent but no chance behind it", { ...row("Half sent", 12), probability: null }],
])("%s sends the whole card back to bars", (_why, odd) => {
  const html = card([...LONG_CHANCES.slice(0, 2), odd]);
  expect(html).not.toMatch(/1 in \d/);
  expect(hasBars(html)).toBe(true);
  expect(words(html)).toContain("18%");
});

// The numbers the server sends for these chances. A half rounds up on most markets and down on
// one priced from both sides of an order book, so 12.5% arrives as 13 or as 12.
test.each([
  [0.01, 1, "1 in 100"],
  [0.014, 1, "1 in 100"],
  [0.015, 2, "1 in 50"],
  [0.044, 4, "1 in 25"],
  [0.045, 5, "1 in 20"],
  [0.045, 4, "1 in 25"],
  [0.095, 10, "1 in 10"],
  [0.095, 9, "1 in 11"],
  [0.125, 13, "1 in 8"],
  [0.125, 12, "1 in 8"],
  [0.254, 25, "1 in 4"],
])("a chance of %f sent as %i percent says %s beside that percent", (probability, percent, odds) => {
  const edge = { ...row("On the edge", percent), probability };
  expect(words(card([...LONG_CHANCES.slice(0, 2), edge]))).toContain(`On the edge ${odds} ${percent}%`);
  // The chance can reach the page as text (#12334); it reads the same.
  expect(oneInNRows([{ ...edge, probability: String(probability) }])).toEqual([{ odds, percent: `${percent}%` }]);
});

test("a set that does not ask for the look is drawn exactly as before", () => {
  const bars = card(LONG_CHANCES, { look: "bars" });
  expect(card(LONG_CHANCES, { look: undefined })).toBe(bars);
  expect(bars).not.toMatch(/1 in \d/);
  expect(hasBars(bars)).toBe(true);
});

test("N is the nearest whole number to the percent beside it, from 1% to 25%", () => {
  let longer = Infinity;
  for (let percent = 1; percent <= 25; percent++) {
    const [{ odds, percent: printed }] = oneInNRows([row("x", percent)])!;
    expect(printed).toBe(`${percent}%`);
    expect(odds).toMatch(/^1 in \d+$/);
    const n = Number(odds.replace("1 in ", ""));
    expect(Math.abs(n - 100 / percent)).toBeLessThanOrEqual(0.5);
    expect(Math.abs(100 / n - percent)).toBeLessThanOrEqual(2); // never more than 2 points apart
    expect(n).toBeLessThanOrEqual(longer); // a bigger percent never gets a longer "1 in N"
    longer = n;
  }
  expect(oneInNRows([row("x", 8)])![0].odds).toBe("1 in 12"); // the server's rule for a half
  expect(oneInNRows([row("x", 26)])).toBeNull();
  expect(oneInNRows([])).toBeNull();
});
