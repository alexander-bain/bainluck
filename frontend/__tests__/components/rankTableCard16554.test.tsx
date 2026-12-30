/** @jest-environment jsdom */
/**
 * #16554: the card that shows #1, #2 and #3 side by side. Which boards it may draw is tested in
 * `lib/rankTable16554.test.ts`; here is what a reader and a screen reader get. The boards are the
 * made-up ones of the component gallery (`/kernels-preview`).
 */

import { readFileSync } from "fs";
import { join } from "path";
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";

import KernelsPreviewPage from "@/app/kernels-preview/page";
import { INCOMPLETE_SHOWS, MODELS, SHOWS, SONGS, STANDINGS } from "@/app/kernels-preview/rankTableExamples";
import RankTableCard from "@/components/RankTableCard";
import { rankBoardGap } from "@/lib/rankTable";

jest.mock("@/hooks", () => ({
  usePageTracking: jest.fn(),
  useScrollDepth: jest.fn(),
  useEngagementTime: jest.fn(),
}));

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

let page: HTMLElement;
let root: Root;
beforeEach(() => {
  page = document.body.appendChild(document.createElement("div"));
  root = createRoot(page);
});
afterEach(() => {
  act(() => root.unmount());
  page.remove();
});

const draw = (element: React.ReactElement) => act(() => root.render(element));
const all = (selector: string, within: ParentNode = page) => [...within.querySelectorAll<HTMLElement>(selector)];
const words = (elements: HTMLElement[]) => elements.map((element) => element.textContent);
/** The words that name an element for a screen reader. */
const named = (element: HTMLElement) => document.getElementById(element.getAttribute("aria-labelledby") ?? "")?.textContent;
const gallery = () => page.querySelector<HTMLElement>('section[aria-label="Rank table"]')!;

describe("the rank table card (#16554)", () => {
  it("is a table: every number has its place above it and its contender beside it", () => {
    draw(<RankTableCard board={SONGS} />);
    const [table] = all("table");
    expect(named(table)).toBe("Songs of the week");
    expect(words(all('thead th[scope="col"]'))).toEqual(["Song", "#1 market", "#2 market", "#3 market"]);
    expect(all("tbody tr").map((row) => words(all('th[scope="row"], td', row)))).toEqual([
      ["Paper LanternsInes Merrow", "43%, highest", "21%", "10%"],
      ["Night FerryThe Calders", "31%", "28%, highest", "13%"],
      ["Slow OrbitTamsin Row", "9%", "18%", "18%"],
      ["Glass HarborJuno Vale", "6%", "11%", "14%"],
      ["Kite WeatherMoss & Dane", "4%", "8%", "9%"],
    ]);
  });

  it("opens each place's own market from the head of its column", () => {
    draw(<RankTableCard board={SONGS} />);
    expect(all("a").map((link) => [link.textContent, link.getAttribute("href")])).toEqual([
      ["#1 market", "/futures/990101"],
      ["#2 market", "/futures/990102"],
      ["#3 market", "/futures/990103"],
    ]);
  });

  it("says which period it is about, how it is ordered, and which highest chance is not in it", () => {
    draw(<RankTableCard board={SONGS} />);
    const [card] = all("article");
    expect(named(card)).toBe("Songs of the week");
    expect(words(all("p", card))).toEqual([
      "This week · Chance of each place",
      "Listed by chance of #1 · The highest chance of #3, 24%, is not in this table",
    ]);
    draw(<RankTableCard board={MODELS} />);
    expect(words(all("p"))).toEqual(["End of January · Chance of each place", "Listed by chance of #1"]);
  });

  it("marks the highest chance of a place with more than a color", () => {
    draw(<RankTableCard board={SONGS} />);
    const [highest, other] = all('[data-testid="rank-chance"]');
    expect(highest.dataset.quietFillTone).toBe("emerald");
    expect(words(all(".font-bold", highest))).toEqual(["43%"]);
    expect(words(all(".sr-only", highest))).toEqual([", highest"]);
    expect(other.dataset.quietFillTone).toBe("slate");
    expect(all(".font-bold, .sr-only", other)).toEqual([]);
  });

  it("keeps its words for screen readers inside the box that scrolls, so the page never does", () => {
    draw(<RankTableCard board={SONGS} />);
    const outside = all(".sr-only").filter((words) => !words.closest(".relative.overflow-x-auto"));
    expect(all(".sr-only")).not.toHaveLength(0);
    expect(outside).toEqual([]);
  });

  it("draws no part of an incomplete board: the card for #1 stays, or nothing", () => {
    draw(<RankTableCard board={INCOMPLETE_SHOWS} otherwise={<p>Most watched show</p>} />);
    expect(page.innerHTML).toBe("<p>Most watched show</p>");
    draw(<RankTableCard board={INCOMPLETE_SHOWS} />);
    expect(page.innerHTML).toBe("");
  });
});

describe("the rank tables in the component gallery (#16554)", () => {
  it("are complete boards, except the one that shows what happens without a number", () => {
    expect([SONGS, SHOWS, MODELS, STANDINGS].map(rankBoardGap)).toEqual([null, null, null, null]);
    expect(rankBoardGap(INCOMPLETE_SHOWS)).toBe("chance");
  });

  it("are four tables and one ordinary card", () => {
    draw(<KernelsPreviewPage />);
    expect(all("table", gallery()).map(named)).toEqual([
      "Songs of the week",
      "Most watched shows",
      "Best AI models",
      "Harbor Division",
    ]);
    expect(gallery().textContent).toMatch(/Most watched show(?!s)/);
  });

  it("use no word that a reader should not meet, and name no source", () => {
    draw(<KernelsPreviewPage />);
    const read = gallery().textContent ?? "";
    expect(read).toContain("Chance of each place");
    expect(read).not.toMatch(/kalshi|polymarket|sportsbook|bookmaker/i);
    expect(read).not.toMatch(/\b(un|re-)?pric(e|es|ed|ing)\b|\b(bets?|betting|odds|quotes?|questions?|blend(ed)?|will)\b/i);
  });
});

describe("the look of the rank table (#16554)", () => {
  const paths = ["components/RankTableCard.tsx", "lib/rankTable.ts", "app/kernels-preview/rankTableExamples.tsx"];
  it.each(paths)("%s takes its colors from the design system", (path) => {
    const source = readFileSync(join(__dirname, "../..", path), "utf8").replace(/#16554/g, "");
    expect(source).not.toMatch(/#[0-9a-f]{3}([0-9a-f]{3})?\b/i);
    expect(source).not.toMatch(/\bdark:|\b(rgb|hsl)a?\(/);
    expect(source).not.toMatch(/-(white|black|(gray|slate|zinc|neutral|stone|green|emerald|red|amber|yellow|blue|purple)-\d)/);
  });
});
