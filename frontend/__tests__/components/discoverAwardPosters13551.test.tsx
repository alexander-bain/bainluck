/** @jest-environment jsdom */

import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { AwardCountCard, type AwardCount } from "@/components/discover/comparisons/AwardCountCard";

jest.mock("next/link", () => ({
  __esModule: true,
  default: ({ prefetch: _, ...props }: React.ComponentProps<"a"> & { prefetch: boolean }) => <a {...props} />,
}));

const poster = { kind: "tmdb_poster", url: "https://image.tmdb.org/t/p/w185/lake.jpg", detail: "2019" };
const card: AwardCount = {
  kind: "award_count", source: "kalshi", year: 2020, edition: "77th",
  expires_at: "2020-02-20T00:00:00Z", oldest_quote: null, measure: "golden_globe_wins",
  threshold: 1, axis: [0, 3],
  rows: ["Glass Lake", "Red Cliffs", "Bright Water"].map((name, i) => ({
    name, market_id: String(30 + i), outcome_id: String(300 + i),
    median: 1, low: 0, high: 3, probability: .73,
    art: i === 0 ? poster : undefined,
  })),
};

const flags = globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT?: boolean };
const original = flags.IS_REACT_ACT_ENVIRONMENT;
let host: HTMLElement;
let root: Root;

beforeEach(() => {
  flags.IS_REACT_ACT_ENVIRONMENT = true;
  host = document.createElement("div");
  root = createRoot(host);
});
afterEach(() => {
  act(() => root.unmount());
  flags.IS_REACT_ACT_ENVIRONMENT = original;
});

it.each(["oscar_nominations", "golden_globe_wins"] as const)(
  "keeps every %s row readable and linked even if an image fails",
  measure => {
    act(() => root.render(<AwardCountCard card={{ ...card, measure }} />));
    const links = () => Array.from(host.querySelectorAll("a"), a => [a.href, a.getAttribute("aria-label")]);
    const before = links();
    const img = host.querySelector("img")!;
    expect(img.src).toBe(poster.url);
    expect(img.alt).toBe("");
    expect(img.closest("a")?.getAttribute("href")).toBe("/futures/30");
    expect(host.querySelectorAll("img")).toHaveLength(1);
    expect(host.querySelectorAll(".poster")).toHaveLength(3);
    expect(host.textContent).toContain("Posters by TMDB");
    act(() => { img.dispatchEvent(new Event("error")); });
    expect(host.querySelector("img")).toBeNull();
    expect(host.querySelectorAll(".poster svg")).toHaveLength(3);
    expect(links()).toEqual(before);
    expect(host.querySelectorAll("strong")).toHaveLength(3);
    expect(host.textContent).toContain("73%");
  },
);

it.each([
  undefined, { ...poster, detail: "2018" }, { ...poster, kind: "logo" },
  { ...poster, url: "https://image.tmdb.org.example.com/lake.jpg" },
  { ...poster, url: "http://image.tmdb.org/t/p/w185/lake.jpg" },
])("uses the original text layout without verified art (%p)", art => {
  const rows = card.rows.map(row => ({ ...row, art }));
  act(() => root.render(<AwardCountCard card={{ ...card, rows }} />));
  expect(host.querySelector("img, .poster")).toBeNull();
  expect(host.textContent).not.toContain("TMDB");
  expect(host.querySelectorAll("a")).toHaveLength(3);
});
