/** @jest-environment jsdom */
/**
 * #14703: the answer under a search suggestion never rounds onto "0%" or "100%".
 * Both search boxes print it: the one in the header and the full-screen one on a
 * phone. They put a percent sign after the server's whole number, so 0.2% read
 * "0%" and 99.8% read "100%". An ordinary number stays the server's own whole
 * percent (#14707).
 */
import React, { act } from "react";
import { createRoot } from "react-dom/client";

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

import MobileSearchOverlay from "@/components/MobileSearchOverlay";
import SearchBar from "@/components/SearchBar";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

async function settle(): Promise<void> {
  for (let i = 0; i < 8; i += 1) {
    await act(async () => {
      await Promise.resolve();
    });
  }
}

/** Types a search into the box and returns the answer line under the suggestion. */
async function answerFor(box: React.ReactElement, leader: [number, number], second: [number, number]): Promise<string> {
  mockFetchTypeahead.mockResolvedValue({
    suggestions: [
      {
        type: "futures",
        text: "Harbour Cup Winner",
        market_id: 1,
        top_outcomes: [
          { name: "Riverton", probability: leader[0], rendered_percent: leader[1], movement: null },
          { name: "Lakeside", probability: second[0], rendered_percent: second[1], movement: null },
        ],
      },
    ],
    collections: [],
  });
  const host = document.createElement("div");
  document.body.appendChild(host);
  const root = createRoot(host);
  await act(async () => root.render(box));
  await settle();
  const input = document.body.querySelector("input") as HTMLInputElement;
  await act(async () => {
    input.focus();
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set?.call(input, "harbour");
    input.dispatchEvent(new Event("input", { bubbles: true }));
  });
  await act(async () => {
    jest.advanceTimersByTime(400);
  });
  await settle();
  const answer = document.body.querySelector('[data-testid="search-answer"]')?.textContent ?? "no answer drawn";
  await act(async () => root.unmount());
  return answer.replace(/\s+/g, " ").trim();
}

describe.each([
  ["the header's search box", () => <SearchBar />],
  ["the phone's search screen", () => <MobileSearchOverlay isOpen onClose={jest.fn()} />],
])("#14703: %s", (_name, box) => {
  beforeEach(() => jest.useFakeTimers());
  afterEach(() => {
    jest.useRealTimers();
    document.body.innerHTML = "";
  });

  test("a chance that only rounds to 100 or 0 is a bound", async () => {
    expect(await answerFor(box(), [0.998, 100], [0.002, 0])).toBe("Riverton >99% · Lakeside <1%");
  });

  test("control: a quote exactly at 1 or 0 keeps its number, as everywhere else", async () => {
    expect(await answerFor(box(), [1, 100], [0, 0])).toBe("Riverton 100% · Lakeside 0%");
  });

  test("control: an ordinary answer keeps the server's own whole percent", async () => {
    expect(await answerFor(box(), [0.195, 19], [0.154999, 16])).toBe("Riverton 19% · Lakeside 16%");
  });
});
