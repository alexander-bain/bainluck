/**
 * #14758 item 3 + riding items:
 *   1. `PageShareControl` (652: A) renders native "Send to a friend" + "Copy link"
 *      on phones (no text box) and toggle + "Copy link" -> message box + "Copy"
 *      on desktop, with every outgoing URL built via `buildOutgoingShareUrl`.
 *   2. Game (`/events/[id]`), market (`/futures/[id]`), and set (`/collections/[slug]`)
 *      pages mount `<PageShareControl />` cleanly.
 *   3. Set cards on Discover (`RoundupCard`, `ThemeBundleCard`) route shared links to
 *      the set's own `/collections/<slug>` page with `content_type=collection`.
 *   4. Card and page share sentences read as plain 592: A sentences (`"% chance"`),
 *      without long dashes (`—`) or `?.`.
 */

import React from "react";
import { readFileSync } from "fs";
import { join } from "path";
import { renderToStaticMarkup } from "react-dom/server";

const mockBars: { shareUrl: string; shareText?: string; contentType?: string; itemId?: string | number }[] = [];

jest.mock("next/link", () => {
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
}));

jest.mock("@/components/Analytics", () => ({
  __esModule: true,
  useAnalyticsContext: () => ({ track: () => {} }),
}));

jest.mock("@/components/discover/shared", () => {
  const actual = jest.requireActual("@/components/discover/shared");
  const ReactLib = require("react");
  return {
    ...actual,
    ActionBar: (props: {
      shareUrl: string;
      shareText?: string;
      contentType?: string;
      itemId?: string | number;
    }) => {
      mockBars.push({
        shareUrl: props.shareUrl,
        shareText: props.shareText,
        contentType: props.contentType,
        itemId: props.itemId,
      });
      return ReactLib.createElement("div", { "data-testid": "action-bar-stub" });
    },
  };
});

import PageShareControl from "@/components/PageShareControl";
import { RoundupCard } from "@/components/discover/roundup/RoundupCard";
import { ThemeBundleCard } from "@/components/discover/ThemeBundleCard";
import {
  buildBundleShareText,
  buildGameShareSentence,
  buildLadderShareText,
  buildMarketShareSentence,
} from "@/lib/share";
import type { FeedItem } from "@/lib/types";

const FRONTEND_ROOT = join(__dirname, "../..");

describe("#14758 item 3 — PageShareControl (652: A)", () => {
  const originalSiteUrl = process.env.NEXT_PUBLIC_SITE_URL;

  beforeEach(() => {
    delete process.env.NEXT_PUBLIC_SITE_URL;
  });

  afterAll(() => {
    if (originalSiteUrl === undefined) {
      delete process.env.NEXT_PUBLIC_SITE_URL;
    } else {
      process.env.NEXT_PUBLIC_SITE_URL = originalSiteUrl;
    }
  });

  it("phone mode shows 'Send to a friend' and small 'Copy link' with no text box", () => {
    const html = renderToStaticMarkup(
      <PageShareControl
        path="/futures/60641373"
        contentType="futures"
        itemId={60641373}
        title="Will Example Co IPO next year?"
        shareSentence="Will Example Co IPO next year? 37% chance."
        sourceSection="futures_page"
        forceCanShare
      />,
    );
    expect(html).toContain('data-mode="native"');
    expect(html).toContain("Send to a friend");
    expect(html).toContain("Copy link");
    expect(html).not.toContain("<textarea");
  });

  it("desktop mode reveals read-only message box with 592: A sentence and tagged page URL", () => {
    const html = renderToStaticMarkup(
      <PageShareControl
        path="/collections/machinery-oscars-best-picture"
        contentType="collection"
        itemId="machinery-oscars-best-picture"
        title="Oscars Best Picture"
        shareSentence="Oscars Best Picture. The Odyssey leads at 48% chance across 8 markets."
        sourceSection="collection_page"
        forceCanShare={false}
        defaultDesktopOpen
      />,
    );
    expect(html).toContain('data-mode="desktop"');
    expect(html).toContain("Send to a friend");
    expect(html).toContain("Copy link");
    expect(html).toContain("<textarea");
    expect(html).toContain("Oscars Best Picture. The Odyssey leads at 48% chance across 8 markets.");
    expect(html).toContain(
      "https://www.bainluck.com/collections/machinery-oscars-best-picture?utm_source=share&amp;utm_medium=web&amp;utm_campaign=page&amp;content_type=collection&amp;item_id=machinery-oscars-best-picture",
    );
  });

  it("is mounted on the game, market, and set pages", () => {
    const eventPage = readFileSync(join(FRONTEND_ROOT, "app/events/[id]/page.tsx"), "utf8");
    const futuresPage = readFileSync(join(FRONTEND_ROOT, "app/futures/[id]/page.tsx"), "utf8");
    const collectionHub = readFileSync(join(FRONTEND_ROOT, "components/collections/CollectionHub.tsx"), "utf8");

    expect(eventPage).toContain("<PageShareControl");
    expect(eventPage).toContain('sourceSection="event_page"');
    expect(futuresPage).toContain("<PageShareControl");
    expect(futuresPage).toContain('sourceSection="futures_page"');
    expect(collectionHub).toContain("<PageShareControl");
    expect(collectionHub).toContain('sourceSection="collection_page"');
  });
});

describe("#14758 — set card links open the set page with canonical tags", () => {
  const sampleItem = {
    type: "futures",
    id: 901,
    data: {
      id: 901,
      name: "Oscar Winner: Best Picture",
      status: "open",
      top_outcomes: [{ id: 1, name: "The Odyssey", probability: 0.48, rendered_percent: 48 }],
    },
  } as unknown as FeedItem;

  beforeEach(() => {
    mockBars.length = 0;
  });

  it("RoundupCard shares /collections/<slug> with content_type=collection", () => {
    renderToStaticMarkup(
      <RoundupCard
        title="Oscars Best Picture"
        bundleId="roundup:machinery-oscars-best-picture"
        storyKey="roundup:machinery-oscars-best-picture"
        items={[sampleItem]}
        contract={{
          title: "Oscars Best Picture",
          kicker: "Oscars",
          rows: [
            { market_id: 901, label: "The Odyssey", probability: 0.48 },
            { market_id: 902, label: "Hamnet", probability: 0.24 },
            { market_id: 903, label: "Sinners", probability: 0.14 },
          ],
          footer: "8 markets",
          machinery_card: {
            version: 1,
            slug: "machinery-oscars-best-picture",
            family_fingerprint: "oscars",
            page_fingerprint: "oscars-best-picture",
            title: "Oscars Best Picture",
            kicker: "Oscars",
            section_count: 1,
            variants: ["rows"],
            sections: [],
          },
        } as never}
        collectionRef={{
          slug: "machinery-oscars-best-picture",
          name: "Oscars Best Picture",
          revision: 1,
          collection_count: 8,
        }}
      />,
    );

    expect(mockBars.length).toBe(1);
    const url = new URL(mockBars[0].shareUrl);
    expect(url.pathname).toBe("/collections/machinery-oscars-best-picture");
    expect(url.searchParams.get("utm_source")).toBe("share");
    expect(url.searchParams.get("utm_medium")).toBe("web");
    expect(url.searchParams.get("utm_campaign")).toBe("card");
    expect(url.searchParams.get("content_type")).toBe("collection");
    expect(url.searchParams.get("item_id")).toBe("machinery-oscars-best-picture");
  });

  it("ThemeBundleCard with admitted collectionRef shares /collections/<slug>", () => {
    renderToStaticMarkup(
      <ThemeBundleCard
        items={[sampleItem]}
        title="Oscars 2027"
        sharedQuestion="Who wins at the 2027 Oscars?"
        storyKey="story:oscars_2027"
        bundleId="bundle:oscars_2027"
        collectionRef={{
          slug: "oscars-2027",
          name: "Oscars 2027",
          revision: 2,
          collection_count: 12,
        }}
      />,
    );

    expect(mockBars.length).toBe(1);
    const url = new URL(mockBars[0].shareUrl);
    expect(url.pathname).toBe("/collections/oscars-2027");
    expect(url.searchParams.get("content_type")).toBe("collection");
    expect(url.searchParams.get("item_id")).toBe("oscars-2027");
  });
});

describe("#14758 — plain 592: A share sentences (no long dash)", () => {
  it("formats binary, multi-outcome, and resolved markets as plain sentences", () => {
    const binary = buildMarketShareSentence({
      name: "Will Example Co IPO next year?",
      leaderName: "Yes",
      percent: "37%",
    });
    const multi = buildMarketShareSentence({
      name: "Who wins the NBA Finals?",
      leaderName: "Boston Celtics",
      percent: "74%",
    });
    const settled = buildMarketShareSentence({
      name: "NBA Champion?",
      resolved: true,
      winner: "Boston Celtics",
    });
    expect(binary).toBe("Will Example Co IPO next year? 37% chance.");
    expect(multi).toBe("Who wins the NBA Finals? Boston Celtics leads at 74% chance.");
    expect(settled).toBe("NBA Champion? Boston Celtics won.");
    for (const s of [binary, multi, settled]) {
      expect(s).not.toContain("—");
      expect(s).not.toContain("?.");
    }
  });

  it("formats open and finished games cleanly", () => {
    expect(
      buildGameShareSentence({
        awayLabel: "Knicks",
        homeLabel: "Celtics",
        awayPct: 38,
        homePct: 62,
      }),
    ).toBe("Celtics 62% chance, Knicks 38% chance.");
    expect(
      buildGameShareSentence({
        awayLabel: "Knicks",
        homeLabel: "Celtics",
        awayPct: 38,
        homePct: 62,
        isFinished: true,
        winnerName: "Boston Celtics",
      }),
    ).toBe("Boston Celtics won Knicks vs Celtics.");
  });

  it("formats sets and ladders cleanly with 592: A wording and no long dash", () => {
    const bundleSentence = buildBundleShareText(
      "Oscars Best Picture",
      [{ name: "Oscar Winner: Best Picture", leaderLabel: "The Odyssey", percent: "48%" }],
      8,
    );
    const ladderSentence = buildLadderShareText(
      "Microsoft closes above ___?",
      "$490",
      0.74,
      5,
      "threshold",
    );
    expect(bundleSentence).toBe("Oscars Best Picture. The Odyssey leads at 48% chance across 8 markets.");
    expect(ladderSentence).toBe("Microsoft closes above ___? $490 leads at 74% chance across 5 outcomes.");
    expect(bundleSentence).not.toContain("—");
    expect(ladderSentence).not.toContain("—");
  });
});
