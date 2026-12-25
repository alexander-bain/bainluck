/** @jest-environment jsdom */

import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { AwardCountCard, type AwardCount } from "@/components/discover/comparisons/AwardCountCard";

jest.mock("next/link", () => ({
  __esModule: true,
  default: ({ prefetch: _, ...props }: React.ComponentProps<"a"> & { prefetch: boolean }) => <a {...props} />,
}));

const wins: AwardCount = {
  kind: "award_count", source: "kalshi", year: 2020, edition: "77th",
  expires_at: "2020-02-20T00:00:00Z", oldest_quote: null, measure: "golden_globe_wins",
  threshold: 1, axis: [0, 4],
  rows: ["Cliff", "Cove", "Canyon"].map((name, i) => ({
    name, market_id: String(30 + i), outcome_id: String(300 + i),
    median: 2 - i, low: 0, high: 4 - 2 * i, probability: [.998, .61, .003][i],
  })),
};

const flags = globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT?: boolean };
const originalAct = flags.IS_REACT_ACT_ENVIRONMENT;
let root: Root;

afterEach(() => {
  act(() => root.unmount());
  flags.IS_REACT_ACT_ENVIRONMENT = originalAct;
});

function view(card: AwardCount) {
  flags.IS_REACT_ACT_ENVIRONMENT = true;
  const host = document.createElement("div");
  root = createRoot(host);
  act(() => root.render(<AwardCountCard card={card} />));
  return host;
}

it("shows zero counts, a shared scale and the right market for each film", () => {
  const el = view(wins);
  expect(el.querySelector("h3")?.textContent).toBe("Golden Globe wins");
  expect(el.textContent).toContain("77th Golden Globes");
  expect(el.textContent).toContain("Chance of 1+");
  expect(el.textContent).toContain("Update time unavailable");
  expect(Array.from(el.querySelectorAll("a"), a => a.getAttribute("href"))).toEqual([
    "/futures/30", "/futures/31", "/futures/32",
  ]);
  expect(Array.from(el.querySelectorAll("strong"), node => node.textContent)).toEqual([">99%", "61%", "<1%"]);
  expect(Array.from(el.querySelectorAll("li b"), node => node.textContent)).toEqual(["2", "1", "0"]);
  expect(Array.from(el.querySelectorAll("li .dot"), node => (node as HTMLElement).style.left))
    .toEqual(["50%", "25%", "0%"]);
  expect(el.querySelectorAll("li .band")).toHaveLength(2);
  expect(el.querySelector("a")?.getAttribute("aria-label")).toContain(
    "Cliff, median 2, middle 50% from 0 to 4, >99% chance of 1 or more Golden Globe wins",
  );
});

it("labels nominations separately and uses the common quoted count", () => {
  const el = view({
    ...wins, measure: "oscar_nominations", edition: "", threshold: 3,
    oldest_quote: "2020-01-02T10:00:00Z",
  });
  expect(el.querySelector("h3")?.textContent).toBe("Oscar nominations");
  expect(el.textContent).toContain("Chance of 3+");
  expect(el.textContent).toContain("Oldest update");
  expect(el.textContent).not.toContain("Golden Globes");
});
