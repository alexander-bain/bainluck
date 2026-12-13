/**
 * @jest-environment jsdom
 *
 * Guards for #15382 Checker follow-ups (a), (b), (c), (d), and (h):
 * - (a) ThemeBundleCard, DeadlineFamilyCard, RoundupCard, and BundleActionBar strip
 *       `machinery-` from shared `item_id` query parameters.
 * - (b) next.config.mjs strips `machinery-` from `item_id` query parameters while preserving UTM params.
 * - (c) CollectionHub uses the served `storedSlug` (from the backend payload) rather than URL prefix
 *       to identify machinery collections and render `machinery-collection-error` on incomplete reads.
 * - (d) normalizeStoryRoute / resolveReminderSlotForRoute maps legacy `/collections/machinery-*`
 *       reminder routes to canonical `/containers/*` pages.
 * - (h) next.config.mjs redirect `:slug([a-z0-9-]+)` does not match invalid slug characters so
 *       `/collections/<invalid>` reaches page notFound().
 */
import React, { act } from "react";
import { execFileSync } from "node:child_process";
import { createRoot } from "react-dom/client";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const mockBars: { shareUrl: string; contentType?: string; itemId?: string | number }[] = [];

jest.mock("next/link", () => {
  // eslint-disable-next-line @typescript-eslint/no-require-imports
  const ReactLib = require("react");
  return {
    __esModule: true,
    default: ({ href, children, ...props }: { href: string; children: React.ReactNode }) =>
      ReactLib.createElement("a", { href, ...props }, children),
  };
});

jest.mock("next/navigation", () => ({
  __esModule: true,
  useRouter: () => ({ push: jest.fn(), replace: jest.fn(), prefetch: jest.fn() }),
  usePathname: () => "/containers/harbor-week",
  useSearchParams: () => new URLSearchParams(),
}));

jest.mock("@/components/Analytics", () => ({
  __esModule: true,
  useAnalyticsContext: () => ({ track: () => {} }),
}));

jest.mock("@/lib/analytics", () => ({
  trackEvent: jest.fn(),
}));

jest.mock("@/components/discover/shared", () => {
  const actual = jest.requireActual("@/components/discover/shared");
  const ReactLib = require("react");
  return {
    ...actual,
    ActionBar: (props: { shareUrl: string; contentType?: string; itemId?: string | number }) => {
      mockBars.push({
        shareUrl: props.shareUrl,
        contentType: props.contentType,
        itemId: props.itemId,
      });
      return ReactLib.createElement("div", { "data-testid": "action-bar-stub" });
    },
  };
});

import CollectionHub from "@/components/collections/CollectionHub";
import { BundleActionBar } from "@/components/discover/BundleActionBar";
import { DeadlineFamilyCard } from "@/components/discover/DeadlineFamilyCard";
import { RoundupCard } from "@/components/discover/roundup/RoundupCard";
import { ThemeBundleCard } from "@/components/discover/ThemeBundleCard";
import { parseCollection } from "@/lib/collections";
import type { DeadlineFamilyCardModel } from "@/lib/discover/deadlineFamilyCard";
import { normalizeStoryRoute, resolveReminderSlotForRoute } from "@/lib/reminderEdition";
import type { FeedItem } from "@/lib/types";

const sampleItem = {
  type: "futures",
  id: 901,
  data: {
    id: 901,
    name: "Harbor City vs Cedar Valley",
    status: "open",
    top_outcomes: [{ id: 1, name: "Harbor City", probability: 0.62, rendered_percent: 62 }],
  },
} as unknown as FeedItem;

describe("#15382 items (a), (b), (c), (d), and (h)", () => {
  beforeEach(() => {
    mockBars.length = 0;
  });

  it("(a) BundleActionBar, ThemeBundleCard, DeadlineFamilyCard, and RoundupCard strip machinery- from collection item_id", async () => {
    const renderSync = async (node: React.ReactElement) => {
      const host = document.createElement("div");
      document.body.appendChild(host);
      const root = createRoot(host);
      try {
        await act(async () => {
          root.render(node);
        });
      } finally {
        await act(async () => {
          root.unmount();
        });
        host.remove();
      }
    };

    const cases: { name: string; node: React.ReactElement }[] = [
      {
        name: "BundleActionBar",
        node: (
          <BundleActionBar
            items={[sampleItem]}
            title="Harbor Week"
            storyKey="roundup:machinery-harbor-week"
            sharePath="/containers/harbor-week"
            shareContentType="collection"
            shareItemId="machinery-harbor-week"
          />
        ),
      },
      {
        name: "ThemeBundleCard",
        node: (
          <ThemeBundleCard
            items={[sampleItem]}
            title="Harbor Week"
            sharedQuestion="Who wins Harbor Week?"
            storyKey="story:harbor_week"
            bundleId="bundle:harbor_week"
            collectionRef={{
              slug: "machinery-harbor-week",
              name: "Harbor Week",
              revision: 1,
              collection_count: 4,
            }}
          />
        ),
      },
      {
        name: "DeadlineFamilyCard",
        node: (
          <DeadlineFamilyCard
            items={[sampleItem]}
            sharePath="/containers/harbor-week"
            shareContentType="collection"
            shareItemId="machinery-harbor-week"
            model={{
              storyKey: "deadline_family:harbor_week",
              title: "By End of Month",
              sharedQuestion: "Settled by month end",
              category: "politics",
              source: "kalshi",
              familyState: "open",
              selectionReason: "closest_50",
              representedCount: 2,
              expandLabel: "Show all",
              collapseLabel: "Hide",
              members: [],
              representative: {
                marketId: 901,
                yesOutcomeId: 1,
                deadlineLabel: "Month End",
                accessibleLabel: "Harbor City",
                yesProbability: 0.62,
                yesPercentText: "62%",
                isSettled: false,
                showHeroMovementBadge: false,
                showRowMovementBadge: false,
              },
            } as unknown as DeadlineFamilyCardModel}
          />
        ),
      },
      {
        name: "RoundupCard",
        node: (
          <RoundupCard
            title="Harbor Week"
            bundleId="roundup:machinery-harbor-week"
            storyKey="roundup:machinery-harbor-week"
            items={[sampleItem]}
            contract={{
              kicker: "ROUND-UP",
              tag: "SPORTS",
              footer: "Harbor Week",
              rows: [
                { market_id: 901, label: "Harbor City", probability: 0.62, observed_at: new Date().toISOString() },
                { market_id: 902, label: "Cedar Valley", probability: 0.38, observed_at: new Date().toISOString() },
                { market_id: 903, label: "Pine Ridge", probability: 0.21, observed_at: new Date().toISOString() },
              ],
            }}
            collectionRef={{
              slug: "machinery-harbor-week",
              name: "Harbor Week",
              revision: 1,
              collection_count: 3,
            }}
          />
        ),
      },
    ];

    for (const c of cases) {
      mockBars.length = 0;
      await renderSync(c.node);
      expect(mockBars.length).toBeGreaterThanOrEqual(1);
      for (const bar of mockBars) {
        const url = new URL(bar.shareUrl);
        expect(url.pathname).toBe("/containers/harbor-week");
        expect(url.searchParams.get("content_type")).toBe("collection");
        expect(url.searchParams.get("item_id")).toBe("harbor-week");
        expect(bar.shareUrl).not.toContain("machinery-");
      }
    }
  });

  it("(b) & (h) next.config.mjs strips item_id=machinery-* while keeping tracking params and ignores invalid slugs", () => {
    const rawRedirects = execFileSync(
      process.execPath,
      [
        "--input-type=module",
        "-e",
        "import cfg from './next.config.mjs'; cfg.redirects().then(r => process.stdout.write(JSON.stringify(r)));",
      ],
      { cwd: process.cwd(), encoding: "utf8" },
    );
    const redirects = JSON.parse(rawRedirects);

    const { match: matchPath } = require("next/dist/compiled/path-to-regexp");
    const {
      matchHas,
      prepareDestination,
    } = require("next/dist/shared/lib/router/utils/prepare-destination");

    const runRedirect = (pathname: string, query: Record<string, string>) => {
      for (const rule of redirects) {
        const matched = matchPath(rule.source, { decode: decodeURIComponent })(pathname);
        if (!matched) continue;
        const hasParams = matchHas({ headers: {} }, query, rule.has, rule.missing);
        if (!hasParams) continue;
        return prepareDestination({
          appendParamsToQuery: false,
          destination: rule.destination,
          params: { ...matched.params, ...hasParams },
          query,
        });
      }
      return null;
    };

    const stripped = runRedirect("/collections/machinery-harbor-week", {
      utm_source: "share",
      item_id: "machinery-harbor-week",
    });
    expect(stripped?.parsedDestination.pathname).toBe("/containers/harbor-week");
    expect(stripped?.parsedDestination.query).toEqual({
      utm_source: "share",
      item_id: "harbor-week",
    });

    const cleanWithOldItemId = runRedirect("/containers/harbor-week", {
      utm_source: "share",
      item_id: "machinery-harbor-week",
    });
    expect(cleanWithOldItemId?.parsedDestination.pathname).toBe("/containers/harbor-week");
    expect(cleanWithOldItemId?.parsedDestination.query).toEqual({
      utm_source: "share",
      item_id: "harbor-week",
    });

    expect(runRedirect("/collections/Not_Valid!", {})).toBeNull();
  });

  it("(c) CollectionHub identifies machinery containers from served storedSlug and renders incomplete-read notice at clean URL", async () => {
    const incompleteHub = parseCollection(
      {
        slug: "machinery-harbor-week",
        state: "unpublished",
      },
      "harbor-week",
    );
    expect(incompleteHub.slug).toBe("harbor-week");
    expect(incompleteHub.storedSlug).toBe("machinery-harbor-week");

    const origFetch = global.fetch;
    global.fetch = jest.fn(async () => ({
      ok: true,
      status: 200,
      json: async () => ({
        slug: "machinery-harbor-week",
        state: "unpublished",
      }),
    })) as unknown as typeof fetch;

    const host = document.createElement("div");
    document.body.appendChild(host);
    const root = createRoot(host);
    try {
      await act(async () => {
        root.render(<CollectionHub slug="harbor-week" initialHub={incompleteHub} />);
        await new Promise((resolve) => setTimeout(resolve, 0));
      });
      await act(async () => {
        await new Promise((resolve) => setTimeout(resolve, 0));
      });
      const errNode = host.querySelector('[data-testid="machinery-collection-error"]');
      expect(errNode).not.toBeNull();
      expect(errNode?.textContent).toContain("Couldn't load this collection. Please try again.");
    } finally {
      await act(async () => {
        root.unmount();
      });
      host.remove();
      global.fetch = origFetch;
    }
  });

  it("(d) normalizeStoryRoute and resolveReminderSlotForRoute match legacy /collections/machinery-* slots at clean /containers/* path", () => {
    expect(normalizeStoryRoute("/collections/machinery-harbor-week?foo=1")).toBe("/containers/harbor-week");
    const testDay = new Date(Date.now() - 86_400_000).toISOString().slice(0, 10);
    const slot = resolveReminderSlotForRoute(
      {
        day: testDay,
        slots: {
          of2: {
            slot: "of2",
            kind: "level",
            route: "/collections/machinery-harbor-week",
            prompt_line: "Harbor Week",
            dated_answer: "Harbor City led at 62%.",
            observed_label: "Mon",
          },
        },
      },
      { slot: "of2", day: testDay, pathname: "/containers/harbor-week" },
    );
    expect(slot?.route).toBe("/collections/machinery-harbor-week");
  });
});
