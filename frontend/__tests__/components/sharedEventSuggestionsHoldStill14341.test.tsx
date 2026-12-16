/**
 * @jest-environment jsdom
 */

import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { SWRConfig } from "swr";
import type { FeedItem, FeedResponse } from "@/lib/types";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

jest.mock("next/link", () => ({
  __esModule: true,
  default: ({
    href,
    children,
    ...rest
  }: {
    href: string;
    children: React.ReactNode;
    className?: string;
  }) => (
    <a href={href} {...rest}>
      {children}
    </a>
  ),
}));

const mockFetchFeed = jest.fn();

jest.mock("@/lib/api", () => ({
  __esModule: true,
  fetchFeed: (...args: unknown[]) => mockFetchFeed(...args),
}));

import { SharedMoreFromDiscoverSection } from "@/components/event/SharedEventLanding1D";

function makeFuturesSuggestion(id: number, name: string, withSubtitle: boolean): FeedItem {
  return {
    type: "futures",
    score: 1,
    reason: "",
    headline: null,
    data: {
      id,
      name,
      short_label: null,
      sport: "culture",
      sport_name: "Culture",
      llm_sport_category: "Culture",
      source: "kalshi",
      source_count: 2,
      market_tier: 1,
      status: "open",
      resolution_date: "2024-11-15T20:00:00Z",
      top_outcomes: [
        {
          id: id * 10 + 1,
          name: withSubtitle ? "Yes" : "Meadowlark Symphony",
          probability: 0.62,
          rank: 1,
          movement: withSubtitle ? 0 : 0.04,
          rendered_percent: 62,
        },
        {
          id: id * 10 + 2,
          name: withSubtitle ? "No" : "Harbor Choir",
          probability: 0.38,
          rank: 2,
          movement: 0,
          rendered_percent: 38,
        },
      ],
    },
  };
}

const SAMPLE_SUGGESTIONS: FeedItem[] = [
  makeFuturesSuggestion(9101, "Meadowlark Symphony wins Regional Showcase", false),
  makeFuturesSuggestion(9102, "Harbor Bridge opens ahead of schedule", true),
  makeFuturesSuggestion(9103, "Riverstone Film Festival Best Score", false),
  makeFuturesSuggestion(9104, "Northwood Robotics autonomous prize", true),
];

function extractPxClassHeight(className: string, prefix: "min-h" | "h"): number {
  const match = className.match(new RegExp(`(?:^|\\s)${prefix}-\\[(\\d+(?:\\.\\d+)?)px\\]`));
  return match ? Number(match[1]) : 0;
}

/**
 * Estimates vertical height reserved between the suggestions header and
 * `shared-landing-discover-footer` from the rendered DOM structure & Tailwind
 * height floors (`min-h-[Npx]`, `h-[Npx]`, `space-y-2.5` = 10px, unguarded card
 * natural height = 65.5px without subtitle / 85.5px with subtitle).
 */
function measurePreFooterSlotHeight(section: HTMLElement): {
  slot: HTMLElement | null;
  footerIndex: number;
  contributedHeight: number;
} {
  const children = Array.from(section.children) as HTMLElement[];
  const footer = section.querySelector('[data-testid="shared-landing-discover-footer"]') as HTMLElement | null;
  const footerIndex = footer ? children.indexOf(footer) : -1;
  const slot = section.querySelector('[data-testid="shared-landing-suggestions-slot"]') as HTMLElement | null;

  // Before the footer, every child beyond the Door E intro and section header adds gap + its box height.
  let contributedHeight = 0;
  for (let i = 2; i < footerIndex; i += 1) {
    const el = children[i];
    const gapAbove = 10; // parent <section className="space-y-2.5">
    const minH = extractPxClassHeight(el.className, "min-h");
    const fixedH = extractPxClassHeight(el.className, "h");
    const items = Array.from(el.children) as HTMLElement[];
    let childrenSum = 0;
    for (let j = 0; j < items.length; j += 1) {
      const child = items[j];
      if (j > 0) childrenSum += 10;
      const cMin = extractPxClassHeight(child.className, "min-h");
      const cH = extractPxClassHeight(child.className, "h");
      const hasSubtitle = child.querySelectorAll("p").length >= 2;
      const naturalCardHeight = child.dataset.testid === "shared-landing-futures-teaser"
        ? (hasSubtitle ? 85.5 : 65.5)
        : 0;
      childrenSum += Math.max(cMin, cH, naturalCardHeight);
    }
    contributedHeight += gapAbove + Math.max(minH, fixedH, childrenSum);
  }

  return { slot, footerIndex, contributedHeight };
}

async function flushUi() {
  for (let i = 0; i < 6; i += 1) {
    await act(async () => {
      await Promise.resolve();
    });
  }
}

describe("#14341 / #15967: SharedMoreFromDiscoverSection holds footer still while suggestions load", () => {
  let host: HTMLDivElement;
  let root: Root;

  beforeEach(() => {
    mockFetchFeed.mockReset();
    host = document.createElement("div");
    document.body.appendChild(host);
    root = createRoot(host);
  });

  afterEach(async () => {
    await act(async () => {
      root.unmount();
    });
    host.remove();
  });

  it.each([0, 1, 3, 4])(
    "keeps shared-landing-discover-footer at the exact same offset before and after %i late suggestions arrive",
    async (count) => {
      let resolveFeed!: (value: FeedResponse) => void;
      mockFetchFeed.mockImplementation(
        () =>
          new Promise<FeedResponse>((resolve) => {
            resolveFeed = resolve;
          }),
      );

      await act(async () => {
        root.render(
          <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}>
            <SharedMoreFromDiscoverSection currentEventId={555} />
          </SWRConfig>,
        );
      });

      const section = host.querySelector('[data-testid="shared-landing-more-discover"]') as HTMLElement;
      expect(section).not.toBeNull();

      const before = measurePreFooterSlotHeight(section);
      expect(before.slot).not.toBeNull();
      expect(before.footerIndex).toBe(3);
      expect(before.contributedHeight).toBeGreaterThan(0);

      await act(async () => {
        resolveFeed({ items: SAMPLE_SUGGESTIONS.slice(0, count) } as unknown as FeedResponse);
      });
      await flushUi();

      const after = measurePreFooterSlotHeight(section);
      expect(after.slot).not.toBeNull();
      expect(after.footerIndex).toBe(before.footerIndex);
      expect(after.contributedHeight).toBe(before.contributedHeight);

      if (count > 0) {
        const renderedCards = section.querySelectorAll('[data-testid="shared-landing-futures-teaser"]');
        expect(renderedCards).toHaveLength(count);
      } else {
        expect(section.querySelector('[data-testid="shared-landing-suggestions-empty"]')).not.toBeNull();
      }
    },
  );

  it("never collapses the held suggestions slot or shifts the footer if fetchFeed rejects", async () => {
    let rejectFeed!: (err: Error) => void;
    mockFetchFeed.mockImplementation(
      () =>
        new Promise<FeedResponse>((_, reject) => {
          rejectFeed = reject;
        }),
    );

    await act(async () => {
      root.render(
        <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}>
          <SharedMoreFromDiscoverSection currentEventId={555} />
        </SWRConfig>,
      );
    });

    const section = host.querySelector('[data-testid="shared-landing-more-discover"]') as HTMLElement;
    const before = measurePreFooterSlotHeight(section);
    expect(before.slot).not.toBeNull();

    await act(async () => {
      rejectFeed(new Error("feed unavailable"));
    });
    await flushUi();

    const after = measurePreFooterSlotHeight(section);
    expect(after.footerIndex).toBe(before.footerIndex);
    expect(after.contributedHeight).toBe(before.contributedHeight);
    expect(section.querySelector('[data-testid="shared-landing-suggestions-empty"]')).not.toBeNull();
  });
});
