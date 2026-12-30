/**
 * #14071: every surface prints one number for one answer.
 *
 * `contracts/one_number_surfaces.json` says what each surface prints for some made-up
 * answers, most of them on a half per cent. The collector that audits the live site
 * reads its numbers from the same table (backend/tests/test_one_number_surfaces_14071.py),
 * so this file is what keeps its idea of the website true: the real card, page and title
 * are drawn from the same answers here.
 */
import { JSDOM } from "jsdom";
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
import { FuturesCard, FuturesCompactRow } from "@/components/discover/FuturesCard";
import { GroupCard } from "@/components/discover/GroupCard";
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

/** The card a reader is given; `open` once a grouped card is tapped. */
function card(item: FeedItem, open = false): React.ReactElement {
  if (item.type === "event") {
    return <EventCard item={item} data={item.data as FeedEventData} {...nothing} />;
  }
  if (item.type === "futures") {
    return <FuturesCard item={item} data={item.data as FeedFuturesData} {...nothing} />;
  }
  const { id, kind, title, items, story_key, roundup } = item.data as FeedBundleData;
  if (kind === "roundup") {
    return (
      <RoundupCard bundleId={id} title={title} contract={roundup} collectionRef={null} items={[]} previewOnly />
    );
  }
  if (kind === "comparison") return <GroupCard items={items} title={title} startOpen={open} />;
  return <ThemeBundleCard items={items} title={title} storyKey={story_key} startOpen={open} />;
}

/** What is on screen, one piece of text per line. */
function lines(drawn: React.ReactElement): string[] {
  const { window } = new JSDOM(renderToStaticMarkup(drawn));
  window.document.querySelectorAll("style, script, svg").forEach((node) => node.remove());
  const texts = window.document.createTreeWalker(window.document.body, window.NodeFilter.SHOW_TEXT);
  const found: string[] = [];
  while (texts.nextNode()) found.push(texts.currentNode.textContent?.trim() ?? "");
  return found.filter(Boolean);
}

/** Every whole percent on screen, whole again where a card draws its mark, digits and sign apart. */
function percents(drawn: React.ReactElement): string[] {
  const found = lines(drawn).join("\n").match(/(?:[<>]\n?)?\b\d+\n?%/g) ?? [];
  return found.map((text) => text.replace(/\n/g, ""));
}

const setsAreOn = process.env.NEXT_PUBLIC_CONTAINER_MACHINERY_SLICE1;
beforeAll(() => {
  jest.useFakeTimers({ now: new Date("2097-03-01T10:01:00Z") });
  process.env.NEXT_PUBLIC_CONTAINER_MACHINERY_SLICE1 = "true"; // as on the website: the feed it asks for has them
});
afterAll(() => {
  jest.useRealTimers();
  if (setsAreOn === undefined) delete process.env.NEXT_PUBLIC_CONTAINER_MACHINERY_SLICE1;
  else process.env.NEXT_PUBLIC_CONTAINER_MACHINERY_SLICE1 = setsAreOn;
});

describe("the numbers a reader sees are the ones the collector reads", () => {
  describe.each([["closed", false], ["open", true]] as const)("%s", (_state, open) => {
    test.each(CONTRACT.cards.map((c) => [c.name, c] as const))("card: %s", (_name, c) => {
      const prints = c.prints as unknown as Prints;
      const seen = percents(card(c.item as unknown as FeedItem, open));
      expect(seen).toEqual(expect.arrayContaining(c.draws.map((answer) => prints[answer])));
      // And none of its own: a second rounding would show here as a number nobody serves.
      for (const text of seen) expect(Object.values(prints)).toContain(text);
    });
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
      const page = <FuturesDetailPage params={{ id: String(c.page.id) } as never} />;
      const drawn = JSDOM.fragment(renderToStaticMarkup(page));
      const hero = drawn.querySelector('[data-testid="hero-percent"]')?.textContent;
      const prints = c.prints as unknown as Prints;
      expect(`${hero}%`).toBe(prints[c.page.outcomes[0].name]);
      const text = lines(page).join(" ");
      for (const [answer, percent] of Object.entries(prints)) {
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

describe("a ladder whose amounts share 100, and the page it opens", () => {
  const ladders = CONTRACT.cards.filter((c) => c.name.startsWith("a ladder whose amounts share 100"));
  const pageOf = (id: number) => CONTRACT.pages.find((c) => c.page.id === id)!;
  /** What a card that rounds each chance by itself would say. */
  const rounded = (chance: number) => `${Math.round((chance * 1000) / 10)}%`;

  test.each(ladders.map((c) => [c.name, c] as const))("%s", (_name, c) => {
    const data = c.item.data as unknown as FeedFuturesData & { id: number };
    const page = pageOf(data.id);
    // Each amount beside its number, as drawn: the numbers alone could be in the wrong rows.
    const drawn = lines(card(c.item as unknown as FeedItem)).join(" ").replace(/ %/g, "%");
    const said = c.draws.map((amount) => [amount, drawn.split(`${amount} `)[1]?.match(/^\S*?\d+%/)?.[0]]);
    expect(Object.fromEntries(said)).toEqual(page.prints);
    // And the case is one where rounding gives another number, below the three highest.
    const lower = page.page.outcomes.slice(3) as Array<{ name: string; probability: number }>;
    const wrong = lower.filter((o) => rounded(o.probability) !== (page.prints as unknown as Prints)[o.name]);
    expect(wrong.length).toBeGreaterThan(0);
  });

  test("there are four of them", () => expect(ladders).toHaveLength(4));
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

  test("is on the board row of an answer below the three highest, which keeps its own", () => {
    const amount = (label: string, probability: number, rendered_percent?: number | null) => ({ label, probability, rendered_percent });
    const data = {
      top_outcomes,
      discover_card: {
        distribution_outcomes: [
          amount("Above 10", 0.795, 78),
          amount("Above 40", 0.31, 29),
          amount("Above 50", 0.31, null),
          amount(" ABOVE 60", 0.045, 4),
        ],
      },
    };
    const percent = (label: string, probability: number | null) => servedPercentFor(data, { label, probability });
    expect(percent("Above 10", 0.795)).toBe(79); // its own among the highest comes first
    expect(percent("Above 40", 0.31)).toBe(29); // then its own row, not the 31 of a higher one
    expect(percent("Above 50", 0.31)).toBe(31); // a row without one, then a higher answer's
    expect(percent("Above 60 ", 0.045)).toBe(4);
    expect(percent("Above 60", 0.055)).toBeNull(); // its price has moved since
    expect(percent("Above 70", 0.045)).toBeNull(); // another amount's share is not its own
    expect(percent("Above 60", null)).toBeNull();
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

describe("a closed row on a grouped card", () => {
  const { item } = CONTRACT.cards.find((c) => c.name.includes("closed and open"))!;
  const member = item.data.items![0] as unknown as FeedItem;

  test.each([
    ["the first date still likely", "When will the Ashfern ferry return?"],
    ["the date its title names", "Will the Ashfern ferry return by July 3, 2097?"],
  ])("prints the percent served at the price of %s", (_which, name) => {
    const data = { ...(member.data as FeedFuturesData), name };
    const row = <FuturesCompactRow item={{ ...member, data }} data={data} />;
    expect(lines(row)).toContain("July 3, 2097");
    expect(percents(row)).toEqual(["79%"]);
  });
});

describe("a grid of films", () => {
  const film = (id: number, name: string, chances: number[], served: number[]): FeedItem =>
    ({
      type: "futures",
      data: {
        id,
        name: `${name} · Rotten Tomatoes score`,
        status: "open",
        resolution_date: "2097-04-01T00:00:00Z",
        price_observed_at: "2097-03-01T10:00:00Z",
        top_outcomes: chances.map((probability, i) => ({
          id: id * 10 + i, name: `Above ${60 + i * 10}`, probability, rendered_percent: served[i],
        })),
        discover_card: {
          comparison_theme: "rotten_tomatoes_scores",
          suggested_format: "threshold_heatmap",
          threshold_points: chances.map((probability, i) => ({
            source: "outcome", label: `Above ${60 + i * 10}`, value: 60 + i * 10,
            direction: "above", unit: "", probability,
          })),
        },
      },
    }) as unknown as FeedItem;
  const films = [
    film(1, "Paper Kites", [0.885, 0.565, 0.21], [88, 56, 21]),
    film(2, "Low Tide", [0.72, 0.485, 0.12], [72, 48, 12]),
  ];

  test("prints the percent served with each score", () => {
    const grid = { type: "bundle", data: { id: "scores", kind: "comparison", title: "Scores", items: films } };
    const seen = percents(card(grid as unknown as FeedItem));
    expect(seen).toEqual(["88%", "56%", "21%", "72%", "48%", "12%"]);
  });
});
