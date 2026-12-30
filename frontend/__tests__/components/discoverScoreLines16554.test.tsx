/** @jest-environment jsdom */

import { act, type ReactNode } from "react";
import { createRoot, type Root } from "react-dom/client";
import { SWRConfig } from "swr";
import ComparisonShelf from "@/components/discover/comparisons/ComparisonShelf";
import type { Comparison } from "@/components/discover/comparisons/ComparisonCard";

jest.mock("@/lib/api", () => ({ API_URL: "" }));
jest.mock("next/link", () => ({
  __esModule: true,
  default: ({ href, children }: { href: string; children: ReactNode }) => <a href={href}>{children}</a>,
}));

const originalFetch = global.fetch;
const flags = globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT?: boolean };
const originalAct = flags.IS_REACT_ACT_ENVIRONMENT;
let root: Root;
let host: HTMLElement;

beforeEach(() => {
  jest.useFakeTimers();
  flags.IS_REACT_ACT_ENVIRONMENT = true;
  host = document.createElement("div");
  root = createRoot(host);
});

afterEach(async () => {
  await act(async () => root.unmount());
  flags.IS_REACT_ACT_ENVIRONMENT = originalAct;
  global.fetch = originalFetch;
  jest.useRealTimers();
});

function movies(): Extract<Comparison, { measure: "rotten tomatoes score" }> {
  const rows = ["Rain Ladder", "Daybreak", "Seabird"].map((name, i) => ({
    name, market_id: String(i + 1), low: 70, high: 79, band_probability: .33,
  }));
  return {
    kind: "shared_ladder", source: "kalshi", measure: "rotten tomatoes score", method: "peak_quoted_bin",
    rows, axis: [0, 100], period: "2030-01", oldest_quote: null,
    expires_at: new Date(Date.now() + 30000).toISOString(),
    score_lines: [70, 80].map((minimum, i) => ({
      minimum, oldest_quote: new Date(Date.now() - 3600000).toISOString(),
      expires_at: new Date(Date.now() + (i + 1) * 1000).toISOString(),
      prices: rows.map((r, j) => ({
        market_id: r.market_id, outcome_id: r.market_id + minimum,
        probability: (i ? [.48, .29, .003] : [.81, .62, .333])[j],
      })).reverse(),
    })),
  };
}

async function mount(card: Comparison) {
  global.fetch = jest.fn().mockResolvedValue({ ok: true, json: async () => ({ cards: [card] }) });
  await act(async () => {
    root.render(
      <SWRConfig value={{ provider: () => new Map() }}>
        <ComparisonShelf preview={false} />
      </SWRConfig>,
    );
  });
}

async function choose(value: string) {
  await act(async () => {
    const picker = host.querySelector("select")!;
    picker.value = value;
    picker.dispatchEvent(new Event("change", { bubbles: true }));
  });
}

it("compares one cutoff without swapping links or rounding a tiny chance to zero", async () => {
  await mount(movies());
  expect(host.textContent).toContain("Most likely quoted score");
  expect(Array.from(host.querySelectorAll("option"), o => o.textContent)).toEqual([
    "Most likely score ranges", "Score of 70% or higher", "Score of 80% or higher",
  ]);
  expect(host.querySelector("footer")?.textContent).toBe("Update time unavailable");
  await choose("80");
  expect(host.querySelector("footer")?.textContent).toContain("Oldest update ·");
  expect(host.querySelector("ul")?.getAttribute("aria-label")).toContain("80% or higher");
  expect(Array.from(host.querySelectorAll("li a"), a => [
    a.getAttribute("href"), a.querySelector("strong")?.textContent,
    parseFloat(a.querySelector<HTMLElement>(".fill")!.style.width),
  ])).toEqual([
    ["/futures/1", "48%", expect.closeTo(48, 6)],
    ["/futures/2", "29%", expect.closeTo(29, 6)],
    ["/futures/3", "<1%", expect.closeTo(0.3, 6)],
  ]);
  await choose("");
  expect(host.querySelector("footer")?.textContent).toBe("Update time unavailable");
  expect(host.querySelectorAll(".range")).toHaveLength(3);
  expect(global.fetch).toHaveBeenCalledTimes(1);
});

it("retires cached cutoffs individually and keeps the original card until its own close", async () => {
  await mount(movies());
  await choose("70");
  await act(async () => jest.advanceTimersByTimeAsync(1000));
  expect(host.querySelector("select")?.value).toBe("");
  expect(host.querySelectorAll("option")).toHaveLength(2);
  expect(host.querySelectorAll(".range")).toHaveLength(3);
  await choose("80");
  await act(async () => jest.advanceTimersByTimeAsync(1000));
  expect(host.querySelector("select")).toBeNull();
  expect(host.querySelectorAll(".range")).toHaveLength(3);
  await act(async () => jest.advanceTimersByTimeAsync(28000));
  expect(host.querySelector("article")).toBeNull();
});

it("ignores a missing film, duplicate outcome or expired option", async () => {
  const card = movies();
  const [first, second] = card.score_lines!;
  first.prices[0].market_id = "8";
  second.prices[1].outcome_id = second.prices[0].outcome_id;
  card.score_lines!.push({ ...movies().score_lines![0], expires_at: new Date().toISOString() });
  await mount(card);
  expect(host.querySelector("select")).toBeNull();
  expect(host.querySelectorAll(".range")).toHaveLength(3);
});
