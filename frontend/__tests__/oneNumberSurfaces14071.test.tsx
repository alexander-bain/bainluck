/**
 * #14071: every surface prints one number for one answer.
 *
 * `contracts/one_number_surfaces.json` says what each surface prints for some made-up
 * answers, most of them on a half per cent. The collector that audits the live site
 * reads its numbers from the same table (backend/tests/test_one_number_surfaces_14071.py),
 * so this file is what keeps its idea of the website true: the real card, page and title
 * are drawn from the same answers here.
 */
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";

let MARKET: unknown = null;

jest.mock("next/navigation", () => ({
  useSearchParams: () => new URLSearchParams(""),
  useRouter: () => ({ replace: () => {}, push: () => {} }),
}));
jest.mock("swr", () => ({
  __esModule: true,
  default: (key: unknown) => ({
    data: (Array.isArray(key) ? key[0] : key) === "futures-market" ? MARKET : undefined,
    error: null,
    isLoading: false,
    mutate: () => {},
  }),
}));
jest.mock("@/hooks", () => ({
  usePageTracking: () => {},
  useScrollDepth: () => {},
  useEngagementTime: () => {},
  usePinnedFutures: () => ({ isPinned: () => false, togglePin: () => {}, isMaxReached: false }),
}));
jest.mock("@/components/Analytics", () => ({
  useAnalyticsContext: () => ({ track: () => {} }),
}));

import { generateMetadata } from "@/app/futures/[id]/layout";
import FuturesDetailPage from "@/app/futures/[id]/page";
import { EventCard } from "@/components/discover/EventCard";
import { FuturesCard } from "@/components/discover/FuturesCard";
import { RoundupCard } from "@/components/discover/roundup/RoundupCard";
import { ThemeBundleCard } from "@/components/discover/ThemeBundleCard";
import { heroPrintedPair } from "@/components/EventHeroProbabilityPair";
import { futuresDistributionBoard, servedPercentFor } from "@/lib/discover/futuresBoard";
import { resolveProbability } from "@/lib/eventKeyStats";
import { buildEventShareCopy } from "@/lib/eventShareMeta";
import type {
  EventDetailResponse,
  FeedBundleData,
  FeedEventData,
  FeedFuturesData,
  FeedItem,
} from "@/lib/types";
import CONTRACT from "../../contracts/one_number_surfaces.json";

type Prints = Record<string, string>;

const nothing = { liked: false, setLiked: () => {}, trending: false };

function draw(item: FeedItem): string {
  if (item.type === "event") {
    return renderToStaticMarkup(
      <EventCard item={item} data={item.data as FeedEventData} {...nothing} />,
    );
  }
  if (item.type === "futures") {
    return renderToStaticMarkup(
      <FuturesCard item={item} data={item.data as FeedFuturesData} {...nothing} />,
    );
  }
  const bundle = item.data as FeedBundleData;
  if (bundle.kind === "roundup") {
    return renderToStaticMarkup(
      <RoundupCard
        bundleId={bundle.id}
        title={bundle.title}
        contract={bundle.roundup}
        collectionRef={null}
        items={[]}
        previewOnly
      />,
    );
  }
  return renderToStaticMarkup(
    <ThemeBundleCard items={bundle.items} title={bundle.title} storyKey={bundle.story_key} />,
  );
}

/** What a reader sees, one piece of text per line. */
function lines(html: string): string[] {
  return html
    .replace(/<(style|script|svg)[\s\S]*?<\/\1>/g, "")
    .replace(/<[^>]+>/g, "\n")
    .replace(/&lt;/g, "<")
    .replace(/&gt;/g, ">")
    .replace(/&amp;/g, "&")
    .replace(/&#x27;/g, "'")
    .split("\n")
    .map((line) => line.trim())
    .filter(Boolean);
}

/** Every whole percent on screen, whole again where a card draws its mark, digits and sign apart. */
function percents(html: string): string[] {
  const found = lines(html).join("\n").match(/(?:[<>]\n?)?\b\d+\n?%/g) ?? [];
  return found.map((text) => text.replace(/\n/g, ""));
}

describe("the numbers a reader sees are the ones the collector reads", () => {
  test.each(CONTRACT.cards.map((c) => [c.name, c] as const))("card: %s", (_name, c) => {
    const prints = c.prints as unknown as Prints;
    const seen = percents(draw(c.item as unknown as FeedItem));
    expect(seen).toEqual(expect.arrayContaining(c.draws.map((answer) => prints[answer])));
    // And none of its own: a second rounding would show here as a number nobody serves.
    for (const text of seen) expect(Object.values(prints)).toContain(text);
  });

  test.each(CONTRACT.pages.map((c) => [c.name, c] as const))("title: %s", async (_name, c) => {
    const realFetch = globalThis.fetch;
    globalThis.fetch = (async () => ({ ok: true, status: 200, json: async () => c.page })) as unknown as typeof fetch;
    try {
      const meta = await generateMetadata({ params: Promise.resolve({ id: String(c.page.id) }) });
      expect(meta.title).toBe(c.title);
    } finally {
      globalThis.fetch = realFetch;
    }
  });

  test.each(CONTRACT.pages.filter((c) => c.prints).map((c) => [c.name, c] as const))(
    "market page: %s",
    (_name, c) => {
      MARKET = {
        source: "kalshi",
        category: "entertainment",
        llm_sport_category: "entertainment",
        outcome_count: c.page.outcomes.length,
        bookmakers: [],
        ...c.page,
        outcomes: c.page.outcomes.map((row, i) => ({
          rank: i + 1,
          opening_probability: null,
          probability_change_24h: null,
          american_odds: null,
          opening_american_odds: null,
          is_winner: false,
          resolution_source: null,
          last_updated: "2097-03-01T10:00:00+00:00",
          ...row,
        })),
      };
      const html = renderToStaticMarkup(
        <FuturesDetailPage params={{ id: String(c.page.id) } as never} />,
      );
      const hero = html.match(/data-testid="hero-percent"[^>]*>(\d+)</)?.[1];
      const prints = c.prints as unknown as Prints;
      expect(`${hero}%`).toBe(prints[c.page.outcomes[0].name]);
      const rows = ("ladder_prints" in c ? c.ladder_prints : prints) as Prints;
      const text = lines(html).join(" ");
      for (const [answer, percent] of Object.entries(rows)) {
        expect([answer, text.includes(percent)]).toEqual([answer, true]);
      }
    },
  );

  test.each(CONTRACT.games.map((c) => [c.name, c] as const))("game page and title: %s", (_name, c) => {
    const event = c.page as unknown as EventDetailResponse;
    const top = resolveProbability(event, undefined, null, false, false);
    const pair = heroPrintedPair({ ...top, homePct: top.homePct, awayPct: top.awayPct });
    expect({ away: pair.away, home: pair.home }).toEqual(c.prints);
    expect(buildEventShareCopy(event).title).toBe(c.title);
  });
});

describe("the percent served with an answer", () => {
  const top_outcomes = [
    { id: 1, name: "Above 10", probability: 0.795, rendered_percent: 79 },
    { id: 2, name: "Above 20", probability: 0.31, rendered_percent: 31 },
    { id: 3, name: "Above 30", probability: 0.31, rendered_percent: 30 },
  ] as FeedFuturesData["top_outcomes"];

  test("goes to the answer it was served with, then to any other at that price", () => {
    expect(servedPercentFor({ top_outcomes }, { label: "Above 30", probability: 0.31 })).toBe(30);
    expect(servedPercentFor({ top_outcomes }, { label: "Above 40", probability: 0.795 })).toBe(79);
  });

  test("is not worn by a row whose price has moved since", () => {
    expect(servedPercentFor({ top_outcomes }, { label: "above 10 ", probability: 0.795 })).toBe(79);
    expect(servedPercentFor({ top_outcomes }, { label: "Above 10", probability: 0.7 })).toBeNull();
    expect(servedPercentFor({ top_outcomes: [] }, { label: "Above 10", probability: 0.795 })).toBeNull();
  });

  test("goes to a race's rows only with the rows themselves, for all of them or none", () => {
    const chances = [0.405, 0.3, 0.195, 0.1];
    const board = (shares: Array<number | undefined>, race: boolean) =>
      futuresDistributionBoard({
        top_outcomes: chances.slice(0, 3).map((probability, i) => ({
          id: i, name: `Runner ${i}`, probability, rendered_percent: [40, 30, 19][i],
        })),
        discover_card: {
          suggested_format: "outcome_distribution",
          field_is_a_race: race,
          remaining_outcome_count: 0,
          distribution_outcomes: chances.map((probability, i) => ({
            label: `Runner ${i}`, probability, rendered_percent: shares[i],
          })),
        },
      } as unknown as FeedFuturesData)?.rowPercents;
    expect(board([40, 30, 20, 10], true)).toEqual([40, 30, 20, 10]);
    expect(board([40, 30, 20, undefined], true)).toEqual([null, null, null, null]);
    expect(board([], true)).toEqual([null, null, null, null]);
    expect(board([], false)).toEqual([40, 30, 19, null]);
  });
});
