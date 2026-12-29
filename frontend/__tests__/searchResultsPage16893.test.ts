/**
 * #16893: what the Search results page draws of one answer.
 *
 * The nightly check of family-phrased searches read "the first market" off the answer's
 * flat list and "the page shows something" off any non-empty list. The page draws
 * neither that way. The check now reads a page through
 * `backend/app/utils/search_results_page.py`, and that file and the page's own functions
 * answer the same made-up cases here and in
 * `backend/tests/test_search_results_page_16893.py`.
 */
import fs from "fs";
import path from "path";

import { marketResults } from "@/app/search/marketResults";
import { admitSearchCollection } from "@/lib/discover/collectionFeed";
import { searchAnswerState } from "@/lib/searchAnswerState";
import { hasSearchTeamPage } from "@/lib/searchTypeChoices";
import type { FuturesFamily, FuturesMarket } from "@/lib/types";

interface Answer {
  futures?: FuturesMarket[];
  futures_families?: FuturesFamily[];
  teams?: { name: string; sport_key?: string }[];
  results?: unknown[];
  event_concepts?: unknown[];
  collections?: unknown[];
}

interface Case {
  name: string;
  answer: Answer;
  markets: { open: string[]; other: string[]; past: string[] };
  first: string | null;
  shows: boolean;
}

const shared = JSON.parse(
  fs.readFileSync(path.resolve(__dirname, "../../contracts/search_results_page.json"), "utf8"),
) as { now: string; cases: Case[] };
const now = Date.parse(shared.now);

function drawn(answer: Answer) {
  return marketResults(answer.futures ?? [], answer.futures_families ?? [], now);
}

/** The page's own test of whether it has anything to show (`app/search/page.tsx`). */
function shows(answer: Answer): boolean {
  const state = searchAnswerState({
    hasEvents: (answer.results ?? []).length > 0,
    hasFutures: (answer.futures ?? []).length > 0 || (answer.futures_families ?? []).length > 0,
    hasTeams: (answer.teams ?? []).filter((team) => hasSearchTeamPage(team as never)).length > 0,
    hasEventConcepts: (answer.event_concepts ?? []).length > 0,
    hasCollections: (answer.collections ?? []).some((card) => admitSearchCollection(card) !== null),
    degraded: null,
  });
  return state === "present";
}

describe("the results page and the nightly check read one answer the same way (#16893)", () => {
  it("reads the whole shared file", () => {
    expect(Number.isFinite(now)).toBe(true);
    expect(shared.cases.length).toBeGreaterThanOrEqual(20);
    expect(new Set(shared.cases.map((c) => c.name)).size).toBe(shared.cases.length);
  });

  it.each(shared.cases.map((c) => [c.name, c] as const))(
    "the market cards of each section, in order: %s",
    (_name, c) => {
      const groups = drawn(c.answer);
      expect({
        open: groups.open.map((row) => row.market.name),
        other: groups.other.map((row) => row.market.name),
        past: groups.past.map((row) => row.market.name),
      }).toEqual(c.markets);
    },
  );

  it.each(shared.cases.map((c) => [c.name, c] as const))("the first market card: %s", (_name, c) => {
    const groups = drawn(c.answer);
    const first = [...groups.open, ...groups.other, ...groups.past][0];
    expect(first ? first.market.name : null).toBe(c.first);
  });

  it.each(shared.cases.map((c) => [c.name, c] as const))(
    "whether the page has anything on it: %s",
    (_name, c) => {
      expect(shows(c.answer)).toBe(c.shows);
    },
  );

  it("draws its sections open, then other, then past, as the page's source says", () => {
    const source = fs.readFileSync(path.resolve(__dirname, "../app/search/page.tsx"), "utf8");
    const at = ["markets.open, 0)", "markets.other, markets.open.length)", "markets.past, markets.open.length + markets.other.length)"].map(
      (call) => source.indexOf(call),
    );
    expect(at.every((place) => place > 0)).toBe(true);
    expect([...at].sort((a, b) => a - b)).toEqual(at);
  });
});
