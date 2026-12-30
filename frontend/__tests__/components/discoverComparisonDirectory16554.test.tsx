/** @jest-environment jsdom */

import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { SWRConfig } from "swr";
import type { Comparison } from "@/components/discover/comparisons/ComparisonCard";
import ComparisonShelf from "@/components/discover/comparisons/ComparisonShelf";

jest.mock("@/lib/api", () => ({ API_URL: "" }));

const flags = globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT?: boolean };
const previous = flags.IS_REACT_ACT_ENVIRONMENT;
const originalFetch = global.fetch;
let root: Root;
let host: HTMLElement;

function revenue(id: number, name: string, ttl = 60000): Extract<Comparison, { measure: "revenue" }> {
  return {
    kind: "shared_ladder", source: "kalshi", measure: "revenue", method: "linear_quartiles",
    period: "q4 2030", oldest_quote: null, expires_at: new Date(Date.now() + ttl).toISOString(),
    axis: [0, 10000], rows: [name, "West", "South"].map((label, i) => ({
      name: label, low: 500, median: 600, high: 800, market_id: String(id + i),
    })),
  };
}

beforeEach(() => {
  jest.useFakeTimers({ now: Date.UTC(2030, 0, 1) });
  flags.IS_REACT_ACT_ENVIRONMENT = true;
  host = document.createElement("div");
  document.body.appendChild(host);
  root = createRoot(host);
});

afterEach(async () => {
  await act(async () => root.unmount());
  host.remove();
  flags.IS_REACT_ACT_ENVIRONMENT = previous;
  global.fetch = originalFetch;
  jest.useRealTimers();
});

async function mount(cards: Comparison[]) {
  global.fetch = jest.fn().mockResolvedValue({ ok: true, json: async () => ({ cards }) });
  await act(async () => root.render(<SWRConfig value={{ provider: () => new Map() }}>
    <ComparisonShelf preview={false} />
  </SWRConfig>));
}

it("jumps to the chosen group without moving any links or fetching again", async () => {
  await mount([revenue(1, "Fern"), revenue(4, "Juniper"), { ...revenue(7, "Cedar"), source: "polymarket" }]);
  const dialog = host.querySelector("dialog")!;
  dialog.showModal = jest.fn();
  dialog.close = jest.fn();
  const links = () => Array.from(host.querySelectorAll("a"), a => a.getAttribute("href"));
  const before = links();
  const target = host.querySelectorAll("article")[1];
  const rail = target.parentElement!;
  rail.scrollTo = jest.fn();
  Object.defineProperty(target, "offsetLeft", { value: 350 });
  act(() => host.querySelector<HTMLButtonElement>("button[aria-haspopup]")!.click());
  expect(dialog.showModal).toHaveBeenCalledTimes(1);
  const items = dialog.querySelectorAll("li button");
  expect(items[0].textContent).toContain("Kalshi · Fern");
  expect(items[1].textContent).toContain("Kalshi · Juniper");
  expect(items[2].textContent).toContain("Polymarket · Cedar");
  act(() => (items[1] as HTMLButtonElement).click());
  expect(rail.scrollTo).toHaveBeenCalledWith({ left: 350, behavior: "instant" });
  expect(document.activeElement).toBe(target);
  expect(dialog.close).toHaveBeenCalledTimes(1);
  expect(links()).toEqual(before);
  expect(global.fetch).toHaveBeenCalledTimes(1);
});

it("removes expired destinations and hides the list for a single remaining card", async () => {
  await mount([revenue(1, "Fern", 1000), revenue(4, "Juniper", 2000), revenue(7, "Cedar")]);
  await act(async () => jest.advanceTimersByTime(1100));
  expect(host.querySelectorAll("dialog li")).toHaveLength(2);
  expect(host.textContent).not.toContain("Fern");
  await act(async () => jest.advanceTimersByTime(1000));
  expect(host.querySelector("button[aria-haspopup]")).toBeNull();
  expect(host.querySelectorAll("article")).toHaveLength(1);
});
