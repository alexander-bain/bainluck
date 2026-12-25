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
    axis: [0, 10000], rows: ["West", "South", name].map((label, i) => ({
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

function filter(query: string) {
  const input = host.querySelector<HTMLInputElement>("dialog input")!;
  act(() => {
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(input, query);
    input.dispatchEvent(new Event("input", { bubbles: true }));
  });
  return input;
}

it("finds a hidden name, preserves venue and jumps to the original position", async () => {
  const card = revenue(4, "O’Neill Café");
  await mount([revenue(1, "North"), card, { ...revenue(7, "O’Neill Café"), source: "polymarket" }]);
  const dialog = host.querySelector("dialog")!;
  dialog.close = jest.fn();
  const target = host.querySelectorAll("article")[2];
  target.parentElement!.scrollTo = jest.fn();
  expect(dialog.textContent).not.toContain("Café");
  filter("oneill cafe");
  expect(dialog.querySelectorAll("li")).toHaveLength(2);
  const input = filter("polymarket café Q4");
  expect(dialog.querySelectorAll("li")).toHaveLength(1);
  expect(dialog.querySelector("li")?.textContent).toContain("Polymarket · O’Neill Café");
  act(() => { input.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true })); });
  expect(document.activeElement).toBe(target);
  expect(global.fetch).toHaveBeenCalledTimes(1);
});

it("never joins different names and resets on clear and dialog close", async () => {
  await mount([revenue(1, "First Light"), revenue(4, "River")]);
  const input = filter("West Light");
  expect(host.querySelector("dialog li")).toBeNull();
  act(() => host.querySelector<HTMLButtonElement>('[aria-label="Clear filter"]')!.click());
  expect(document.activeElement).toBe(input);
  expect(input.value).toBe("");
  filter("river");
  act(() => { host.querySelector("dialog")!.dispatchEvent(new Event("close")); });
  expect(input.value).toBe("");
  expect(host.querySelectorAll("dialog li")).toHaveLength(2);
});

it("removes expired matches with the filter open", async () => {
  await mount([revenue(1, "First Light", 1000), revenue(4, "River"), revenue(7, "Fern")]);
  filter("first");
  expect(host.querySelectorAll("dialog li")).toHaveLength(1);
  await act(async () => jest.advanceTimersByTime(1000));
  expect(host.querySelector("dialog li")).toBeNull();
  expect(host.querySelector("dialog h2")?.textContent).toBe("0 matches");
});

function filmPodium(id: string, names: string[]): Extract<Comparison, { kind: "podium" }> {
  return {
    kind: "podium", source: "polymarket", title: "Opening weekend box office",
    expires_at: new Date(Date.now() + 60000).toISOString(), oldest_quote: null,
    market_ids: [id + "1", id + "2", id + "3"],
    rows: names.map((name, i) => ({
      name, probabilities: [.15, .2, .25], outcome_ids: [1, 2, 3].map(n => id + i + n),
    })),
  };
}

function enter() {
  act(() => {
    host.querySelector("dialog input")!.dispatchEvent(new KeyboardEvent("keydown", {
      key: "Enter", bubbles: true,
    }));
  });
}

it.each(["Mark", "Ken"])("never takes %s from inside the venue or heading", async word => {
  await mount([revenue(1, "Fern"), filmPodium("2", ["Rain", "Sky", word + " Rose", "Ivy Vale"])]);
  const dialog = host.querySelector("dialog")!;
  dialog.close = jest.fn();
  const target = host.querySelector("article")!;
  target.parentElement!.scrollTo = jest.fn();
  filter(word + " Vale");
  expect(dialog.querySelector("li")).toBeNull();
  enter();
  expect(dialog.close).not.toHaveBeenCalled();
  filter(word);
  expect(dialog.querySelector("li")?.textContent).toContain(word + " Rose");
});

it("keeps only the real title and still accepts explicit topic and venue filters", async () => {
  await mount([
    filmPodium("1", ["Rain", "Sky", "Mark Rose", "Ivy West"]),
    filmPodium("2", ["Light", "Wind", "Mark West", "Joy"]),
  ]);
  const dialog = host.querySelector("dialog")!;
  dialog.close = jest.fn();
  const target = host.querySelectorAll("article")[1];
  target.parentElement!.scrollTo = jest.fn();
  for (const query of ["Mark West", "Polymarket Mark West", "box office Mark West"]) {
    filter(query);
    expect(dialog.querySelectorAll("li")).toHaveLength(1);
    expect(dialog.querySelector("li")?.textContent).toContain("Mark West");
  }
  enter();
  expect(document.activeElement).toBe(target);
});
