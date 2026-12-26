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

function thresholdCard(
  id: number, columns: string[], cu: "field" | "threshold" = "threshold",
): Extract<Comparison, { kind: "milestones" }> {
  const parents = (row: number) => columns.map((_, i) => String(id * 100 + row * 10 + i));
  const market_ids = cu === "field" ? parents(0) : [0, 1, 2].flatMap(parents);
  return {
    kind: "milestones", source: "kalshi", title: "Market cap · 2030", section: "Thresholds",
    subject: "Organization", columns, cu, market_ids, by_subject: true,
    expires_at: new Date(Date.now() + 60000).toISOString(), oldest_quote: null,
    field_highs: [.75, .52].slice(0, columns.length),
    rows: ["East Bay", "Silver Hill", "Fern"].map((name, i) => ({
      name, probabilities: [.75 - i / 10, .52 - i / 10].slice(0, columns.length),
      cell_markets: cu === "field" ? parents(0) : parents(i), outcome_ids: parents(i),
    })),
  };
}

it.each(["field", "threshold"] as const)("finds the printed %s amount and keeps the original jump", async cu => {
  await mount([
    revenue(20, "North"),
    thresholdCard(11, ["≥ 9007199254740993.01 USD", "≥ 9007199254740994.02 USD"], cu),
    thresholdCard(13, ["≥ 9007199254740993.02 USD", "≥ 9007199254740994.01 USD"], cu),
  ]);
  const dialog = host.querySelector("dialog")!;
  dialog.close = jest.fn();
  const target = host.querySelectorAll("article")[2];
  target.parentElement!.scrollTo = jest.fn();
  for (const amount of ["≥ 9,007,199,254,740,993.02 USD", "9007199254740993.02", ">=9007199254740993.02"]) {
    filter("Kalshi " + amount + " Silver Hill");
    expect(dialog.querySelectorAll("li")).toHaveLength(1);
    expect(dialog.querySelector("li")?.textContent).toContain("≥ 9,007,199,254,740,993.02 USD");
    expect(dialog.querySelector("li")?.textContent).toContain("Silver Hill");
  }
  enter();
  expect(document.activeElement).toBe(target);
});

it.each(["10.25", "≤ 10.75", "-10.75", "10.75%", "10.75 %", "10,75", "≥ 10.75 East Hill"])(
  "never jumps on a mismatched threshold or name (%s)", async query => {
    await mount([revenue(20, "North"), thresholdCard(11, ["≥ 10.75 USD", "≥ 11.25 USD"])]);
    const dialog = host.querySelector("dialog")!;
    dialog.close = jest.fn();
    host.querySelector("article")!.parentElement!.scrollTo = jest.fn();
    filter(query);
    enter();
    expect(dialog.querySelector("li")).toBeNull();
    expect(dialog.close).not.toHaveBeenCalled();
  }
);

it("keeps a signed percentage together on a single threshold", async () => {
  await mount([
    revenue(20, "North"),
    thresholdCard(11, ["≤ -10.75%"]),
    thresholdCard(12, ["≤ 10.75%"]),
  ]);
  for (const text of ["≤ -10.75%", "<=−10.75 %", "-10.75"]) {
    filter(text);
    expect(host.querySelectorAll("dialog li")).toHaveLength(1);
    expect(host.querySelector("dialog li")?.textContent).toContain("≤ -10.75%");
  }
});

it("keeps an ordinary year and name query separate from an amount", async () => {
  await mount([revenue(20, "North"), thresholdCard(11, ["≥ 1000 USD", "≥ 1500 USD"])]);
  filter("2030 East Bay");
  expect(host.querySelectorAll("dialog li")).toHaveLength(1);
  expect(host.querySelector("dialog li")?.textContent).toContain("East Bay");
  filter("2030, ≥ 1,500 USD East Bay");
  expect(host.querySelector("dialog li")?.textContent).toContain("≥ 1,500 USD");
});
it("cannot build a decimal from two rank cutoffs on a mixed shelf", async () => {
  const podium = filmPodium("7", ["North", "West", "East", "Fern"]);
  await mount([
    { ...podium, rank_type: "top", columns: [5, 10, 25] },
    thresholdCard(11, ["≥ 10.75 USD", "≥ 11.25 USD"]),
  ]);
  const dialog = host.querySelector("dialog")!;
  dialog.close = jest.fn();
  host.querySelector("article")!.parentElement!.scrollTo = jest.fn();
  filter("10.25");
  enter();
  expect(dialog.querySelector("li")).toBeNull();
  expect(dialog.close).not.toHaveBeenCalled();
  filter("Top 10");
  expect(dialog.querySelectorAll("li")).toHaveLength(1);
});

function temperature(id: number, unit: string) {
  const card = thresholdCard(id, ["10", "11"].map(n => "≥ " + n + " " + unit));
  card.title = "High temperature · 2030";
  card.subject = "Place";
  card.rows[0].name = "Cedar Falls";
  return card;
}

it("keeps a copied unit with the number even when a place supplies its letters", async () => {
  await mount([temperature(11, "°F"), temperature(12, "°C")]);
  const dialog = host.querySelector("dialog")!;
  dialog.close = jest.fn();
  const target = host.querySelectorAll("article")[1];
  target.parentElement!.scrollTo = jest.fn();
  for (const query of ["≥ 11 °C", "11°C", "≥ 11 °C Cedar Falls"]) {
    filter(query);
    expect(dialog.querySelectorAll("li")).toHaveLength(1);
    expect(dialog.querySelector("li")?.textContent).toContain("≥ 11 °C");
  }
  enter();
  expect(document.activeElement).toBe(target);
});

it("stays in the directory if the requested unit is absent", async () => {
  await mount([temperature(11, "°F"), filmPodium("7", ["North", "West", "East", "Fern"])]);
  const dialog = host.querySelector("dialog")!;
  dialog.close = jest.fn();
  host.querySelector("article")!.parentElement!.scrollTo = jest.fn();
  for (const query of ["≥ 11 °C", "11°C", "≥ 11 C", "11 C", "≥ 11 $", "$11", "≥ 11%"]) {
    filter(query);
    enter();
    expect(dialog.querySelector("li")).toBeNull();
    expect(dialog.close).not.toHaveBeenCalled();
  }
});

it("keeps prefixed amounts out of rank tables and jumps only for the right currency", async () => {
  const podium = filmPodium("7", ["North", "West", "East", "Fern"]);
  await mount([
    { ...podium, title: "AP poll", rank_type: "top", columns: [5, 10, 25] },
    thresholdCard(11, ["≥ 10.75 EUR", "≥ 11.25 EUR"]),
    thresholdCard(12, ["≥ 10.75 USD", "≥ 11.25 USD"]),
  ]);
  const dialog = host.querySelector("dialog")!;
  dialog.close = jest.fn();
  const target = host.querySelectorAll("article")[2];
  target.parentElement!.scrollTo = jest.fn();
  for (const query of ["$10.25", "≥ $10.25", "≥$10.25", "US$10.25", "≤ $10.75", "$10.75 EUR"]) {
    filter(query);
    enter();
    expect(dialog.querySelector("li")).toBeNull();
    expect(dialog.close).not.toHaveBeenCalled();
  }
  for (const query of ["Top 10", "Top 10 AP", "AP Top 25"]) {
    filter(query);
    expect(dialog.querySelectorAll("li")).toHaveLength(1);
    expect(dialog.querySelector("strong")?.textContent).toBe("AP poll");
  }
  for (const query of ["$10.75", "≥ $10.75", ">=US$10.75 East Bay"]) {
    filter(query);
    expect(dialog.querySelectorAll("li")).toHaveLength(1);
    expect(dialog.querySelector("li")?.textContent).toContain("≥ 10.75 USD");
  }
  enter();
  expect(document.activeElement).toBe(target);
});

it.each(["R. Vale", "R. J. Vale", "R.J. Vale"])("keeps a rank and the initials in %s in either order", async name => {
  const draft = filmPodium("7", [name, "West", "East", "Fern"]);
  await mount([
    thresholdCard(11, ["≥ 10.75 USD", "≥ 11.25 USD"]),
    { ...draft, rank_type: "top", columns: [5, 10, 25] },
  ]);
  const dialog = host.querySelector("dialog")!;
  dialog.close = jest.fn();
  const target = host.querySelectorAll("article")[1];
  target.parentElement!.scrollTo = jest.fn();
  for (const query of [name + " Top 10", "Top 10 " + name]) {
    filter(query);
    expect(dialog.querySelectorAll("li")).toHaveLength(1);
    expect(dialog.querySelector("li")?.textContent).toContain(name);
  }
  enter();
  expect(document.activeElement).toBe(target);
});

it("never jumps to a rank for missing cents and finds a quoted fraction of a dollar", async () => {
  const draft = filmPodium("7", ["North", "West", "East", "Fern"]);
  await mount([
    { ...draft, rank_type: "top", columns: [5, 10, 25] },
    thresholdCard(11, ["≥ 0.05 USD", "≥ 0.75 USD"]),
  ]);
  const dialog = host.querySelector("dialog")!;
  dialog.close = jest.fn();
  const target = host.querySelectorAll("article")[1];
  target.parentElement!.scrollTo = jest.fn();
  for (const query of ["$0.25", "≥ $0.25", "$.25", "≥ $.25", ">=$.25", ".25", "≤ $.05"]) {
    filter(query);
    enter();
    expect(dialog.querySelector("li")).toBeNull();
    expect(dialog.close).not.toHaveBeenCalled();
  }
  for (const query of ["$0.05", "≥ $0.05", "$.05", "≥ $.05", ">=US$.05"]) {
    filter(query);
    expect(dialog.querySelectorAll("li")).toHaveLength(1);
    expect(dialog.querySelector("li")?.textContent).toContain("≥ 0.05 USD");
  }
  enter();
  expect(document.activeElement).toBe(target);
});
