/** @jest-environment jsdom */

import { act, type ComponentProps } from "react";
import { createRoot, type Root } from "react-dom/client";
import { ScoreLines, type ScoreLine } from "@/components/discover/comparisons/ScoreLines";

jest.mock("next/link", () => ({
  __esModule: true,
  default: ({ prefetch, ...rest }: ComponentProps<"a"> & { prefetch: boolean }) => <a {...rest} />,
}));

const flags = globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT?: boolean };
const original = flags.IS_REACT_ACT_ENVIRONMENT;
const rows = ["Rain Ladder", "Daybreak", "Seabird"].map((name, i) => ({ name, market_id: String(i + 1) }));
let host: HTMLElement;
let root: Root;
let lines: ScoreLine[];

beforeEach(() => {
  jest.useFakeTimers();
  flags.IS_REACT_ACT_ENVIRONMENT = true;
  host = document.createElement("div");
  root = createRoot(host);
  lines = [70, 75, 80, 90].map((minimum, i) => ({
    minimum,
    oldest_quote: new Date(Date.now() - i * 1000).toISOString(),
    expires_at: new Date(Date.now() + (i + 1) * 1000).toISOString(),
    prices: rows.map((r, j) => ({
      market_id: r.market_id, outcome_id: r.market_id + minimum,
      probability: [[.9, .7, .4, .003], [.9, .8, .6, .2], [.8, .3, .2, .1]][j][i],
    })).reverse(),
  }));
});

afterEach(() => {
  act(() => root.unmount());
  flags.IS_REACT_ACT_ENVIRONMENT = original;
  jest.useRealTimers();
});

function render() {
  act(() => root.render(
    <ScoreLines rows={rows} lines={[...lines].reverse()} renderFooter={t => <footer>{t}</footer>}>
      Ranges
    </ScoreLines>,
  ));
}

function choose(value: string) {
  act(() => {
    const select = host.querySelector("select")!;
    select.value = value;
    select.dispatchEvent(new Event("change", { bubbles: true }));
  });
}

it("keeps each film with its own chances, ties and oldest visible update", () => {
  render();
  choose("70/75/80");
  const [lower, higher] = Array.from(host.querySelectorAll("button"));
  expect(lower.disabled).toBe(true);
  expect(host.querySelectorAll("td:first-of-type .leader")).toHaveLength(2);
  expect(host.querySelector("footer")?.textContent).toBe(lines[2].oldest_quote);
  act(() => higher.click());
  expect(higher.disabled).toBe(true);
  const links = host.querySelectorAll("tbody tr:first-child a");
  expect(Array.from(links, a => a.textContent)).toEqual(["70%", "40%", "<1%"]);
  expect(links[2].getAttribute("href")).toBe("/futures/1");
  expect(links[2].getAttribute("aria-label")).toContain("90% or higher");
  expect(host.querySelector("footer")?.textContent).toBe(lines[3].oldest_quote);
  act(() => lower.click());
  lines[0].prices[2].probability = .93;
  render();
  expect(host.querySelector("td a")?.textContent).toBe("93%");
  choose("80");
  expect(host.querySelectorAll("li")).toHaveLength(3);
});

it("returns to ranges when a chosen cutoff expires despite another valid trio", () => {
  render();
  choose("70/75/80");
  expect(host.querySelectorAll("td")).toHaveLength(9);
  jest.advanceTimersByTime(1000);
  render();
  expect(host.querySelector("table")).toBeNull();
  expect(host.querySelector("select")?.value).toBe("");
  choose("75/80/90");
  expect(host.querySelectorAll("td")).toHaveLength(9);
});

it.each(["crossed", "duplicate", "reused", "foreign"])("refuses %s quotes", defect => {
  lines.pop();
  const p = lines[1].prices[0];
  if (defect === "crossed") p.probability = .81;
  if (defect === "duplicate") lines[1].minimum = 70;
  if (defect === "reused") p.outcome_id = lines[2].prices[0].outcome_id;
  if (defect === "foreign") p.market_id = "44";
  render();
  expect(host.textContent).not.toContain("Compare three scores");
  expect(host.textContent).toContain("Ranges");
});

function explore() {
  lines[3].minimum = 85;
  render();
  choose("all-80");
  return host.querySelector("input[type=range]") as HTMLInputElement;
}

it("steps through every shared cutoff, keeping the selected film prices and links together", () => {
  const slider = explore();
  expect([slider.min, slider.max, slider.step, slider.value]).toEqual(["70", "85", "5", "80"]);
  expect(host.querySelectorAll("[data-selected]")).toHaveLength(12);
  expect(host.querySelector("footer")?.textContent).toBe(lines[3].oldest_quote);
  const prices = () => Array.from(host.querySelectorAll("li a"), a => [
    a.getAttribute("href"), a.querySelector("strong")?.textContent,
  ]);
  expect(prices()).toEqual([["/futures/1", "40%"], ["/futures/2", "60%"], ["/futures/3", "20%"]]);
  act(() => {
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(slider, "85");
    slider.dispatchEvent(new Event("input", { bubbles: true }));
  });
  expect(slider.getAttribute("aria-valuetext")).toBe("85% or higher");
  expect(prices()).toEqual([["/futures/1", "<1%"], ["/futures/2", "20%"], ["/futures/3", "10%"]]);
  const bars = host.querySelectorAll<HTMLElement>('[data-selected="true"] > span');
  expect(Array.from(bars, b => b.style.height)).toEqual(["0.3%", "20%", "10%"]);
  lines[3].prices.reverse();
  lines[3].prices[0].probability = .08;
  render();
  expect(prices()[0]).toEqual(["/futures/1", "8%"]);
  expect(slider.value).toBe("85");
  choose("75");
  expect(host.querySelector("input")).toBeNull();
  expect(host.querySelector("ul")?.getAttribute("aria-label")).toContain("75%");
});

it("keeps irregular cutoffs in the table without inventing stops in the gap", () => {
  render();
  expect(host.textContent).not.toContain("Explore all cutoffs");
  choose("70/75/80");
  act(() => host.querySelectorAll("button")[1].click());
  expect(host.querySelector("thead")?.textContent).toContain("90%+");
  expect(host.querySelectorAll("td")).toHaveLength(9);
});

it.each(["crossed", "missing", "expired", "reused", "bad stamp"])(
  "retires the full chart if even an unselected cutoff is %s", defect => {
    expect(explore()).toBeTruthy();
    if (defect === "crossed") lines[0].prices[0].probability = .1;
    if (defect === "missing") lines[0].prices.pop();
    if (defect === "expired") jest.advanceTimersByTime(1000);
    if (defect === "reused") lines[0].prices[0].outcome_id = lines[1].prices[0].outcome_id;
    if (defect === "bad stamp") lines[0].oldest_quote = "";
    render();
    expect(host.textContent).not.toContain("Explore all cutoffs");
    expect(host.querySelector("input")).toBeNull();
    expect(host.textContent).toContain("Ranges");
  },
);
