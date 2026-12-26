/** @jest-environment jsdom */

import { act } from "react";
import { createRoot } from "react-dom/client";
import { ComparisonCard, type Comparison } from "@/components/discover/comparisons/ComparisonCard";
import ComparisonShelf from "@/components/discover/comparisons/ComparisonShelf";
import { SWRConfig } from "swr";

let mockQuery = "";
jest.mock("next/navigation", () => ({ useSearchParams: () => new URLSearchParams(mockQuery) }));
jest.mock("@/lib/api", () => ({ API_URL: "" }));
jest.mock("next/link", () => ({
  __esModule: true,
  default: ({ prefetch: _, ...props }: React.ComponentProps<"a"> & { prefetch: boolean }) => <a {...props} />,
}));
jest.mock("next/image", () => ({
  __esModule: true,
  default: ({ unoptimized: _, ...props }: React.ComponentProps<"img"> & { unoptimized: boolean }) => (
    // eslint-disable-next-line @next/next/no-img-element
    <img {...props} alt="" />
  ),
}));

const flags = globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT?: boolean };
const initial = flags.IS_REACT_ACT_ENVIRONMENT;
const host = document.createElement("div");
const savedFetch = global.fetch;
let root: ReturnType<typeof createRoot>;
beforeEach(() => {
  jest.spyOn(Date, "now").mockReturnValue(Date.parse("2032-01-01T12:00:00Z"));
  flags.IS_REACT_ACT_ENVIRONMENT = true;
  root = createRoot(host);
});
afterEach(() => {
  act(() => root.unmount());
  flags.IS_REACT_ACT_ENVIRONMENT = initial;
  jest.restoreAllMocks();
  global.fetch = savedFetch;
  mockQuery = "";
});

type Table = Extract<Comparison, {kind: "milestones"}>;
const table: Table = {
  kind: "milestones", source: "kalshi", subject: "Team", cu: "threshold",
  title: "Wins · 2032", section: "Thresholds", expires_at: "2032-01-01T13:00:00Z", oldest_quote: null,
  by_subject: true, market_ids: ["1", "2", "3", "4", "5", "6"],
  columns: ["≥ 5 wins", "≥ 7 wins"], field_highs: [.88, .55],
  rows: ["Eastmere", "Aster Vale", "Lakehaven"].map((name, i) => ({
    name, probabilities: [[.88, .34], [.72, .55], [.63, .24]][i],
    cell_markets: [String(i * 2 + 1), String(i * 2 + 2)],
    outcome_ids: [String(11 + i * 2), String(12 + i * 2)],
    entity_art: { kind: "crest", url: "https://a.espncdn.com/invented/" + i + ".png" },
  })),
};

it("keeps each quote attached to the correct parent while sorting, with and without artwork", () => {
  for (const art of [true, false]) {
    const rows = table.rows.map(r => ({ ...r, entity_art: art ? r.entity_art : undefined }));
    act(() => root.render(<ComparisonCard card={{ ...table, rows }} />));
    expect(host.querySelectorAll("tbody img")).toHaveLength(art ? 3 : 0);
    const select = host.querySelector("select")!;
    for (const i of [1, 0]) {
      act(() => {
        select.value = String(i);
        select.dispatchEvent(new Event("change", { bubbles: true }));
      });
      expect(host.querySelector("tbody th")!.textContent).toBe(rows[i].name);
      for (const tr of Array.from(host.querySelectorAll("tbody tr"))) {
        const row = rows.find(r => r.name === tr.querySelector("th")!.textContent)!;
        const links = Array.from(tr.querySelectorAll("a"));
        expect(links.map(a => a.getAttribute("href"))).toEqual(row.cell_markets!.map(id => "/futures/" + id));
      }
    }
  }
});

it.each(["", "cu=0", "cu=1"])("passes the CU flag only on explicit opt-in (%s)", async query => {
  mockQuery = query;
  global.fetch = jest.fn().mockResolvedValue({ ok: true, json: async () => ({ cards: [] }) });
  await act(async () => {
    root.render(<SWRConfig value={{ provider: () => new Map() }}><ComparisonShelf preview={false} /></SWRConfig>);
  });
  expect(global.fetch).toHaveBeenCalledTimes(1);
  const url = (global.fetch as jest.Mock).mock.calls[0][0];
  expect(new URL(url, "https://example.invalid").searchParams.get("cu")).toBe(query === "cu=1" ? "1" : null);
});

it.each(["threshold", "field"] as const)("keeps long %s labels visible and linked after sorting", cu => {
  const columns = ["≥ 10000 USD", "≥ 9007199254740993.01 USD", "≥ 9007199254740993.02 USD"];
  const rows = table.rows.map((row, i) => ({
    ...row,
    probabilities: [...row.probabilities, [.33, .31, .18][i]],
    cell_markets: [...row.cell_markets!, String(7 + i)],
    outcome_ids: [...row.outcome_ids, String(17 + i)],
  }));
  act(() => root.render(<ComparisonCard card={{
    ...table, cu, columns, rows, field_highs: [.88, .55, .33],
    market_ids: [...table.market_ids, "7", "8", "9"],
  }} />));
  const buttons = Array.from(host.querySelectorAll<HTMLButtonElement>('[role="group"] button'));
  expect(buttons.map(b => b.children[1].textContent)).toEqual([
    "≥ 10,000 USD", "≥ 9,007,199,254,740,993.01 USD", "≥ 9,007,199,254,740,993.02 USD",
  ]);
  const heads = Array.from(host.querySelectorAll("thead th")).slice(1);
  expect(heads.map(th => th.textContent)).toEqual(columns.map((text, i) => "ABC"[i] + " " + text));
  for (const index of [1, 2, 0]) {
    act(() => buttons[index].click());
    expect(buttons.filter(b => b.getAttribute("aria-pressed") === "true")).toEqual([buttons[index]]);
    expect(heads.filter(th => th.getAttribute("aria-sort") === "descending")).toEqual([heads[index]]);
    const sorted = [...rows].sort((a, b) => b.probabilities[index] - a.probabilities[index]);
    const links = Array.from(host.querySelectorAll("tbody a"));
    expect(links.map(a => a.getAttribute("href"))).toEqual(
      sorted.flatMap(row => row.cell_markets.map(id => "/futures/" + id))
    );
    links.forEach((link, i) => expect(link.getAttribute("aria-label")).toContain(columns[i % 3]));
  }
});

it("leaves the existing comparison picker alone for long non-CU labels", () => {
  act(() => root.render(<ComparisonCard card={{
    ...table, cu: undefined, columns: ["10 touchdowns", "12 touchdowns"],
  }} />));
  expect(host.querySelectorAll("select option")).toHaveLength(2);
  expect(host.querySelector('[role="group"]')).toBeNull();
});
