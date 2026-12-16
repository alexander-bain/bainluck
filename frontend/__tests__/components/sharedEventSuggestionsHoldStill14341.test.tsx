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

function makeEventSuggestion(id: number): FeedItem {
  return {
    type: "event",
    score: 1,
    reason: "",
    headline: null,
    data: {
      id,
      sport: "basketball_nba",
      sport_name: "Basketball",
      home_team: "Cedar Creek Falcons",
      away_team: "Brookside Bears",
      commence_time: "2024-11-15T23:30:00Z",
      status: "upcoming",
      home_score: null,
      away_score: null,
      aggregate_home_prob: 0.54,
      aggregate_away_prob: 0.46,
      sources_count: 2,
    } as unknown as FeedItem["data"],
  };
}

const SAMPLE_FUTURES: FeedItem[] = [
  makeFuturesSuggestion(9101, "Meadowlark Symphony wins Regional Showcase", false),
  makeFuturesSuggestion(9102, "Harbor Bridge opens ahead of schedule", true),
  makeFuturesSuggestion(9103, "Riverstone Film Festival Best Score", false),
  makeFuturesSuggestion(9104, "Northwood Robotics autonomous prize", true),
];

// Measured in headless Chromium 159 at 390x664 and 390x844 on `EventCard183A`
// (`surface="standard"`) and `SharedFuturesTeaserCard`: 149.5px and 88px respectively.
const MEASURED_EVENT_TEASER_PX = 149.5;
const MEASURED_FUTURES_TEASER_PX = 88;
const SLOT_GAP_PX = 10;

function extractPxClassHeight(className: string, prefix: "min-h" | "h"): number {
  const match = className.match(new RegExp(`(?:^|\\s)${prefix}-\\[(\\d+(?:\\.\\d+)?)px\\]`));
  return match ? Number(match[1]) : 0;
}

function measurePreFooterSlotHeight(section: HTMLElement): {
  slot: HTMLElement | null;
  footerIndex: number;
  contributedHeight: number;
} {
  const children = Array.from(section.children) as HTMLElement[];
  const footer = section.querySelector('[data-testid="shared-landing-discover-footer"]') as HTMLElement | null;
  const footerIndex = footer ? children.indexOf(footer) : -1;
  const slot = section.querySelector('[data-testid="shared-landing-suggestions-slot"]') as HTMLElement | null;

  let contributedHeight = 0;
  for (let i = 2; i < footerIndex; i += 1) {
    const el = children[i];
    const gapAbove = SLOT_GAP_PX;
    const minH = extractPxClassHeight(el.className, "min-h");
    const fixedH = extractPxClassHeight(el.className, "h");
    const visibleItems = Array.from(el.children).filter(
      (child) => !(child as HTMLElement).className.includes("sr-only"),
    ) as HTMLElement[];
    let childrenSum = 0;
    for (let j = 0; j < visibleItems.length; j += 1) {
      const child = visibleItems[j];
      if (j > 0) childrenSum += SLOT_GAP_PX;
      const cMin = extractPxClassHeight(child.className, "min-h");
      const cH = extractPxClassHeight(child.className, "h");
      const measuredTypeHeight =
        child.dataset.testid === "shared-landing-event-teaser"
          ? MEASURED_EVENT_TEASER_PX
          : child.dataset.testid === "shared-landing-futures-teaser"
            ? MEASURED_FUTURES_TEASER_PX
            : 0;
      childrenSum += Math.max(cMin, cH, measuredTypeHeight);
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
    "keeps shared-landing-discover-footer at the exact same offset before and after %i late futures suggestions arrive",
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
      expect(before.contributedHeight).toBe(392);
      expect(section.querySelectorAll('[data-testid="shared-landing-suggestions-skeleton"]')).toHaveLength(4);
      expect(section.querySelector('[role="status"]')?.textContent).toContain("Loading");

      await act(async () => {
        resolveFeed({ items: SAMPLE_FUTURES.slice(0, count) } as unknown as FeedResponse);
      });
      await flushUi();

      const after = measurePreFooterSlotHeight(section);
      expect(after.slot).not.toBeNull();
      expect(after.footerIndex).toBe(before.footerIndex);
      expect(after.contributedHeight).toBe(before.contributedHeight);

      if (count > 0) {
        expect(section.querySelectorAll('[data-testid="shared-landing-futures-teaser"]')).toHaveLength(count);
        expect(section.querySelector('[data-testid="shared-landing-suggestions-empty"]')).toBeNull();
        expect(section.querySelector('[data-testid="shared-landing-suggestions-error"]')).toBeNull();
      } else {
        const emptyEl = section.querySelector('[data-testid="shared-landing-suggestions-empty"]');
        expect(emptyEl).not.toBeNull();
        expect(emptyEl?.textContent).toBe("No additional highlights to show right now. Open Discover to browse.");
        expect(section.querySelector('[data-testid="shared-landing-suggestions-error"]')).toBeNull();
      }
    },
  );

  it("caps mixed EventCard183A + futures selections to the 4-unit budget so the footer never moves", async () => {
    let resolveMixed!: (value: FeedResponse) => void;
    mockFetchFeed.mockImplementation(
      () =>
        new Promise<FeedResponse>((resolve) => {
          resolveMixed = resolve;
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

    await act(async () => {
      resolveMixed({
        items: [makeEventSuggestion(9201), ...SAMPLE_FUTURES.slice(0, 3)],
      } as unknown as FeedResponse);
    });
    await flushUi();

    const after = measurePreFooterSlotHeight(section);
    expect(after.footerIndex).toBe(before.footerIndex);
    expect(after.contributedHeight).toBe(before.contributedHeight);
    expect(section.querySelectorAll('[data-testid="shared-landing-event-teaser"]')).toHaveLength(1);
    expect(section.querySelectorAll('[data-testid="shared-landing-futures-teaser"]')).toHaveLength(2);
  });

  it("caps four EventCard183A items to two (budget 4) so the footer stays put", async () => {
    let resolveEvents!: (value: FeedResponse) => void;
    mockFetchFeed.mockImplementation(
      () =>
        new Promise<FeedResponse>((resolve) => {
          resolveEvents = resolve;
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

    await act(async () => {
      resolveEvents({
        items: [9201, 9202, 9203, 9204].map(makeEventSuggestion),
      } as unknown as FeedResponse);
    });
    await flushUi();

    const after = measurePreFooterSlotHeight(section);
    expect(after.footerIndex).toBe(before.footerIndex);
    expect(after.contributedHeight).toBe(before.contributedHeight);
    expect(section.querySelectorAll('[data-testid="shared-landing-event-teaser"]')).toHaveLength(2);
  });

  it("never masquerades a feed error as empty data and never collapses the held slot", async () => {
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
    const errorEl = section.querySelector('[data-testid="shared-landing-suggestions-error"]');
    expect(errorEl).not.toBeNull();
    expect(section.querySelector('[data-testid="shared-landing-suggestions-empty"]')).toBeNull();
    expect(errorEl?.textContent).toBe("Couldn't load more from Discover. Open Discover to browse.");
    expect(errorEl?.textContent).not.toBe("No additional highlights to show right now. Open Discover to browse.");
  });
});
