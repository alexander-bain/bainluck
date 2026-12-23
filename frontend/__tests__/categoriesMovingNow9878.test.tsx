// "Moving now" on the browse page (#9878) is an owner-only preview. The browse
// page must look exactly as it did for everyone else, and must not even ask the
// server what is moving until the owner's switch is on.

import React from "react";
import { renderToStaticMarkup } from "react-dom/server";

import tagCounts from "./fixtures/uxp266_tag_counts.20260902.json";

let ownerPreviewOn = false;
const swrKeys: unknown[] = [];

jest.mock("@/hooks/useOwnerRipplesPreview", () => ({
  __esModule: true,
  useOwnerRipplesPreview: () => ownerPreviewOn,
}));
jest.mock("swr", () => ({
  __esModule: true,
  default: (key: unknown) => {
    swrKeys.push(key);
    if (key === "tag-counts") {
      return { data: tagCounts, error: undefined, isLoading: false };
    }
    return {
      data: {
        storylines: [
          {
            key: "k1",
            tag: "Surging",
            link: null,
            label: null,
            lead: {
              market_id: 101,
              outcome_id: 1001,
              title: "League champion",
              outcome: "Harbor City",
              before_percent: 30,
              now_percent: 52,
              points: 22,
              window_hours: 6,
              tag: "Surging",
            },
            ripples: [],
          },
        ],
        generated_at: "",
        considered: { markets: 1, outcomes: 1, moves: 1 },
      },
      error: undefined,
      isLoading: false,
      mutate: () => undefined,
    };
  },
}));
jest.mock("next/link", () => ({
  __esModule: true,
  default: ({ href, children }: { href: string; children: React.ReactNode }) => (
    <a href={href}>{children}</a>
  ),
}));
const analyticsCalls: string[] = [];
jest.mock("@/hooks", () => ({
  __esModule: true,
  usePageTracking: () => void analyticsCalls.push("usePageTracking"),
  useScrollDepth: () => void analyticsCalls.push("useScrollDepth"),
  useEngagementTime: () => void analyticsCalls.push("useEngagementTime"),
}));

import CategoriesIndexPage from "../app/categories/page";

function render(previewOn: boolean): string {
  ownerPreviewOn = previewOn;
  swrKeys.length = 0;
  analyticsCalls.length = 0;
  return renderToStaticMarkup(<CategoriesIndexPage />);
}

describe("the browse page", () => {
  it("is unchanged for a reader, and asks nothing about moves", () => {
    const html = render(false);
    expect(html).not.toContain("Moving now");
    expect(html).not.toContain("League champion");
    expect(swrKeys).toEqual(["tag-counts"]);
    expect(html).toContain("Categories");
    expect(html).toContain('href="/categories/');
  });

  it("draws the strip above the tiles once the owner's switch is on", () => {
    const html = render(true);
    expect(html).toContain("Moving now");
    expect(html).toContain("League champion");
    expect(swrKeys).toEqual(["tag-counts", ["moving-now", 6]]);
    expect(html.indexOf("Moving now")).toBeLessThan(html.indexOf('href="/categories/'));
    expect(html.indexOf("Browse events and futures")).toBeLessThan(html.indexOf("Moving now"));
  });

  it("the switch changes nothing else on the page", () => {
    const off = render(false);
    const on = render(true);
    const strip = on.slice(on.indexOf("<section aria-label=\"Moving now\""), on.indexOf("</section>") + "</section>".length);
    expect(strip).toContain("League champion");
    expect(on.replace(strip, "")).toBe(off);
  });

  it("still starts the three page measurements either way", () => {
    for (const previewOn of [false, true]) {
      render(previewOn);
      expect(analyticsCalls).toEqual(["usePageTracking", "useScrollDepth", "useEngagementTime"]);
    }
  });
});
