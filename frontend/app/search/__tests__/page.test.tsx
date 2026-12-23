/** @jest-environment jsdom */
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import SearchPage from "../page";

let mockParams: URLSearchParams;
const mockSearch = jest.fn();
jest.mock("next/navigation", () => ({
  useSearchParams: () => mockParams,
  useRouter: () => ({ push: jest.fn(), replace: jest.fn() }),
}));
jest.mock("@/lib/api", () => ({
  searchEvents: (...args: unknown[]) => mockSearch(...args),
  fetchSearchSuggestions: async () => ({ suggestions: [] }),
}));
jest.mock("@/hooks", () => ({
  usePinnedEvents: () => ({ isPinned: () => false }),
  usePinnedFutures: () => ({ isPinned: () => false }),
  usePageTracking: jest.fn(),
  useScrollDepth: jest.fn(),
  useEngagementTime: jest.fn(),
  useAnalytics: () => ({ track: jest.fn() }),
}));
jest.mock("@/hooks/useSearchPriceStream", () => ({
  useSearchPriceStream: () => ({ patchMarket: (m: unknown) => m, patchEvent: (e: unknown) => e }),
}));
jest.mock("@/components/EventCard", () => function EventCard() {
  return <p>Game result</p>;
});
jest.mock("@/components/FuturesCard", () => function FuturesCard({ market }: { market: { name: string } }) {
  return <p data-card="">{market.name}</p>;
});

const open = { id: 1, name: "First", status: "open" };
const second = { ...open, id: 2, name: "Second" };
const past = { id: 3, name: "Last", status: "resolved" };
const unknown = { ...open, id: 4, name: "Uncertain", resolution_date: "invalid" };
const completed = { id: 5, name: "Finished", status: "completed" };
const mixed = { headline: past, members: [open, second], label: "Group", family_key: "group" };
const host = document.createElement("div");
let root: Root;

beforeEach(() => {
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  mockParams = new URLSearchParams({ q: "fixture" });
  root = createRoot(host);
});
afterEach(async () => { await act(async () => { root.unmount(); }); });

async function show(data: object) {
  mockSearch.mockResolvedValueOnce({ teams: [], results: [], futures: [], futures_families: [], ...data });
  await act(async () => { root.render(<SearchPage />); });
}

test("mixed groups split and count visible cards, with only the first open card highlighted", async () => {
  await show({ results: [completed], futures: [past, open, second, unknown], futures_families: [mixed] });
  const headings = Array.from(host.querySelectorAll("section[aria-label]"), el => el.getAttribute("aria-label"));
  expect(headings).toEqual(["Open markets", "Other markets", "Closed and past markets", "Games"]);
  expect(host.querySelector('[data-testid="search-type-choice-futures"]')?.textContent).toBe("Markets (4)");
  expect(host.querySelector('[data-testid="search-type-choice-all"]')?.textContent).toBe("All (5)");
  const cards = Array.from(host.querySelectorAll("[data-card]"));
  expect(cards.map(el => el.textContent)).toEqual(["First", "Second", "Uncertain", "Last"]);
  expect(host.textContent?.match(/Top open match/g)).toHaveLength(1);
  expect(cards[0].parentElement?.parentElement?.textContent).toBe("Top open matchFirst");
});

test("a family-only response still shows all members of a split group", async () => {
  await show({ futures_families: [mixed] });
  expect(host.textContent).toContain("3 results · 3 markets");
  expect(host.querySelectorAll("[data-card]")).toHaveLength(3);
});

test.each(["page two", "number search", "past only"])("no top match on %s", async scenario => {
  if (scenario === "page two") mockParams.set("page", "2");
  const numeric = scenario === "number search";
  await show({
    futures: scenario === "past only" ? [past] : [open],
    number_search: numeric ? { kind: "close_races", pool_limit: 400 } : null,
  });
  expect(host.querySelectorAll("[data-card]")).toHaveLength(1);
  if (numeric) expect(host.querySelector('[data-testid="number-search-banner"]')).not.toBeNull();
  expect(host.textContent).not.toContain("Top open match");
});
