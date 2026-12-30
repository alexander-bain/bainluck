/** @jest-environment jsdom */
/**
 * #1206: the nightly check reads which row each search box shows first. It cannot open the
 * website, so `backend/app/utils/search_box_rows.py` repeats the order of the two boxes.
 * Here the two real boxes draw the shared cases that the server's tests answer as well.
 */
import React, { act } from "react";
import { createRoot } from "react-dom/client";
import { readFileSync } from "fs";
import { join } from "path";
import { matchCuratedConcepts } from "@/lib/curatedConcepts";

const mockFetchTypeahead = jest.fn();

jest.mock("next/navigation", () => ({
  useRouter: () => ({ push: jest.fn() }),
  usePathname: () => "/",
}));
jest.mock("@/components/Analytics", () => ({
  useAnalyticsContext: () => ({ track: jest.fn() }),
}));
jest.mock("@/lib/api", () => ({
  fetchTypeahead: (...args: unknown[]) => mockFetchTypeahead(...args),
  fetchSearchCompletions: jest.fn().mockResolvedValue({ completions: [] }),
  fetchTrendingSearches: jest.fn().mockResolvedValue({ queries: [] }),
}));

import SearchBar from "@/components/SearchBar";
import MobileSearchOverlay from "@/components/MobileSearchOverlay";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

interface SharedCase {
  name: string;
  query: string;
  answer: unknown;
  rows: Record<"app" | "phone website" | "wide website", string[]>;
}
const shared: { nightly_queries: string[]; cases: SharedCase[] } = JSON.parse(
  readFileSync(join(__dirname, "../../../contracts/search_box_first_row.json"), "utf8"),
);

const BOXES = {
  "phone website": <MobileSearchOverlay isOpen onClose={jest.fn()} />,
  "wide website": <SearchBar />,
};

async function rowsDrawn(box: React.ReactElement, query: string): Promise<string[]> {
  const host = document.createElement("div");
  document.body.appendChild(host);
  const root = createRoot(host);
  await act(async () => root.render(box));
  const input = document.body.querySelector("input") as HTMLInputElement;
  await act(async () => {
    input.focus();
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(input, query);
    input.dispatchEvent(new Event("input", { bubbles: true }));
  });
  await act(async () => { jest.advanceTimersByTime(250); });
  for (let i = 0; i < 8; i += 1) await act(async () => { await Promise.resolve(); });
  const titles = [
    ...document.body.querySelectorAll('[data-testid="search-suggestion"] [data-testid="search-suggestion-title"]'),
  ].map((row) => row.textContent ?? "");
  await act(async () => root.unmount());
  host.remove();
  return titles;
}

describe("the rows of the two search boxes (#1206)", () => {
  beforeEach(() => jest.useFakeTimers());
  afterEach(() => {
    jest.useRealTimers();
    document.body.innerHTML = "";
  });

  describe.each(Object.keys(BOXES) as (keyof typeof BOXES)[])("%s", (box) => {
    it.each(shared.cases.map((c) => [c.name, c] as const))("%s", async (_name, c) => {
      mockFetchTypeahead.mockResolvedValue(c.answer);
      expect(await rowsDrawn(BOXES[box], c.query)).toEqual(c.rows[box]);
      expect(mockFetchTypeahead).toHaveBeenCalled();
    });
  });

  it("puts no row of the website's own in front of a word that the nightly check types", () => {
    expect(shared.nightly_queries.length).toBeGreaterThanOrEqual(30);
    expect(shared.nightly_queries.filter((q) => matchCuratedConcepts(q).length > 0)).toEqual([]);
    expect(matchCuratedConcepts("midterms")).toHaveLength(1);
  });
});
