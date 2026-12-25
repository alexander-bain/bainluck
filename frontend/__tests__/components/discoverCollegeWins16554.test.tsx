/** @jest-environment jsdom */

import { act } from "react";
import { createRoot } from "react-dom/client";
import { ComparisonCard, comparisonId, type Comparison } from "@/components/discover/comparisons/ComparisonCard";

jest.mock("next/link", () => ({
  __esModule: true,
  default: ({ prefetch: _, ...props }: React.ComponentProps<"a"> & { prefetch: boolean }) => <a {...props} />,
}));

const card: Extract<Comparison, { kind: "college_wins" }> = {
  kind: "college_wins", source: "kalshi", year: 2030, thresholds: [24, 27],
  expires_at: "2030-12-14T15:00:00Z", oldest_quote: "2030-12-13T15:00:00Z",
  rows: ["Fir", "Pine", "Oak"].map((name, i) => ({
    name, market_id: String(i + 1), outcome_ids: [String(i * 10 + 4), String(i * 10 + 7)],
    probabilities: [[.95, .52], [.78, .27], [.37, .005]][i] as [number, number],
  })),
};

it("compares two direct chances on one scale and keeps each school on its own market", () => {
  const flags = globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT?: boolean };
  const initial = flags.IS_REACT_ACT_ENVIRONMENT;
  flags.IS_REACT_ACT_ENVIRONMENT = true;
  const host = document.createElement("div");
  const root = createRoot(host);
  jest.useFakeTimers({ now: new Date("2030-12-14T12:00:00Z") });
  try {
    act(() => root.render(<ComparisonCard card={card} />));
    expect(comparisonId(card)).toBe("kalshi/1/2/3");
    expect(host.textContent).toContain("2030–31 regular season");
    expect(host.textContent).toContain("Men’s college basketball");
    expect(Array.from(host.querySelectorAll("li a"), el => el.getAttribute("href")))
      .toEqual(["/futures/1", "/futures/2", "/futures/3"]);
    expect(Array.from(host.querySelectorAll(".winLine"), el => el.textContent)).toEqual([
      "24+ wins, 95%", "27+ wins, 52%", "24+ wins, 78%", "27+ wins, 27%", "24+ wins, 37%", "27+ wins, 1%",
    ]);
    expect(Array.from(host.querySelectorAll<HTMLElement>(".winTrack span"), el => el.style.width))
      .toEqual(["95%", "52%", "78%", "27%", "37%", "0.5%"]);
  } finally {
    act(() => root.unmount());
    jest.useRealTimers();
    flags.IS_REACT_ACT_ENVIRONMENT = initial;
  }
});
