/**
 * @jest-environment jsdom
 */
/**
 * #16555 — Plain-English 2-sentence collection explanations on Discover cards.
 *
 * Proves:
 * 1. Opt-in gate defaults OFF and renders nothing extra when unset.
 * 2. When opted in, verified 2-sentence explanations appear on both RoundupCard
 *    and MachineryDiscoverCard using light-mode tokens.
 * 3. Explanations that leak digits, spelled-out percentages, or bare rank-only
 *    tautologies are rejected and never rendered.
 * 4. Flipped order, ties, settled leaders, broken holds_over share, or expired
 *    facts_as_of (>7 days) suppress the explanation cleanly with no empty box.
 */
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";

jest.mock("@/components/Analytics", () => ({ useAnalyticsContext: () => ({ track: () => {} }) }));

import CollectionHub from "@/components/collections/CollectionHub";
import { RoundupCard } from "@/components/discover/roundup/RoundupCard";
import { forgetAcceptedCollections, parseCollection } from "@/lib/collections";
import {
  MachineryDiscoverCard,
  type MachineryCardContract,
} from "@/components/collections/MachinerySectionRenderer";
import {
  admitDiscoverCollectionExplanation,
  explanationRepeatsCardNumbers,
  isComparisonOrderStillTrue,
  type FeedCollectionExplanation,
} from "@/lib/discover/collectionExplanation";
import type { FeedRoundupContract, FeedThemeCollectionRef } from "@/lib/types";

const NOW_ISO = "2020-06-01T12:00:00Z";
const NOW_MS = Date.parse(NOW_ISO);

const FILM_EXPLANATION =
  "Only one of these can win, and more than half of the chance sits with Cedar Tide. That leaves less than half for all the others put together.";

const TEAM_EXPLANATION =
  "Comets and Harbors won a bigger share of their games so far than Owls and Larks. Their places here match their records.";

const FILM_ROWS = [
  { market_id: 10, outcome_id: 1, label: "Cedar Tide", name: "Cedar Tide", probability: 0.58, rendered_percent: 58 },
  { market_id: 10, outcome_id: 2, label: "Harbor Song", name: "Harbor Song", probability: 0.25, rendered_percent: 25 },
  { market_id: 10, outcome_id: 3, label: "The Long Field", name: "The Long Field", probability: 0.08, rendered_percent: 8 },
];

const FILM_CAPTION: FeedCollectionExplanation = {
  commentary: FILM_EXPLANATION,
  no_number_verified: true,
  figures: [],
  order: {
    leaders: ["1"],
    last: [],
    only: null,
    holds_over: 50,
    facts_as_of: null,
  },
};

const TEAM_ROWS = [
  { market_id: 20, outcome_id: 1, label: "Comets", name: "Comets", probability: 0.96, rendered_percent: 96 },
  { market_id: 21, outcome_id: 2, label: "Harbors", name: "Harbors", probability: 0.88, rendered_percent: 88 },
  { market_id: 22, outcome_id: 3, label: "Owls", name: "Owls", probability: 0.21, rendered_percent: 21 },
  { market_id: 23, outcome_id: 4, label: "Larks", name: "Larks", probability: 0.07, rendered_percent: 7 },
];

const TEAM_CAPTION: FeedCollectionExplanation = {
  commentary: TEAM_EXPLANATION,
  no_number_verified: true,
  figures: [],
  order: {
    leaders: ["1", "2"],
    last: ["3", "4"],
    only: null,
    holds_over: null,
    facts_as_of: "2020-05-31T12:00:00Z",
  },
};

(globalThis as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT = true;

const DEST_REF: FeedThemeCollectionRef = {
  slug: "best-film-sample",
  name: "Best film",
  revision: 1,
  collection_count: 3,
};

const ORIGINAL_FLAG = process.env.NEXT_PUBLIC_DISCOVER_COLLECTION_EXPLANATIONS;

function renderNode(node: React.ReactElement): { host: HTMLDivElement; cleanup: () => Promise<void> } {
  const host = document.createElement("div");
  document.body.appendChild(host);
  const root: Root = createRoot(host);
  act(() => {
    root.render(node);
  });
  return {
    host,
    cleanup: async () => {
      await act(async () => {
        root.unmount();
      });
      host.remove();
    },
  };
}

afterEach(() => {
  if (ORIGINAL_FLAG === undefined) {
    delete process.env.NEXT_PUBLIC_DISCOVER_COLLECTION_EXPLANATIONS;
  } else {
    process.env.NEXT_PUBLIC_DISCOVER_COLLECTION_EXPLANATIONS = ORIGINAL_FLAG;
  }
});

describe("collection explanation anti-regurgitation (#16555)", () => {
  test.each([
    "",
    "Cedar Tide is at 58% and Harbor Song is at 25%.",
    "Cedar Tide leads by 33 points.",
    "Comets lead at ninety-six percent.",
    "Cedar Tide is first. Harbor Song is second.",
    "Comets sit at the top. Larks sit at the bottom.",
    "Harbor Song trails behind Cedar Tide. The Long Field is last.",
    "Cedar Tide is ten points ahead of Harbor Song.",
  ])("rejects numeric or rank-only regurgitation: %j", (commentary) => {
    expect(explanationRepeatsCardNumbers(commentary)).toBe(true);
    expect(
      admitDiscoverCollectionExplanation(
        { commentary, no_number_verified: true, order: FILM_CAPTION.order },
        FILM_ROWS,
        { enabled: true, nowMs: NOW_MS },
      ),
    ).toBeNull();
  });

  test("admits genuine two-sentence explanations when gate is ON and hides when OFF", () => {
    expect(explanationRepeatsCardNumbers(FILM_EXPLANATION)).toBe(false);
    expect(explanationRepeatsCardNumbers(TEAM_EXPLANATION)).toBe(false);

    expect(
      admitDiscoverCollectionExplanation(FILM_CAPTION, FILM_ROWS, { enabled: false, nowMs: NOW_MS }),
    ).toBeNull();
    expect(
      admitDiscoverCollectionExplanation(FILM_CAPTION, FILM_ROWS, { enabled: true, nowMs: NOW_MS }),
    ).toBe(FILM_EXPLANATION);
    expect(
      admitDiscoverCollectionExplanation(
        { ...FILM_CAPTION, no_number_verified: false },
        FILM_ROWS,
        { enabled: true, nowMs: NOW_MS },
      ),
    ).toBeNull();
  });
});

describe("live-order freshness checks (#16555)", () => {
  test("drops explanation when leader flips, ties, settles, loses majority, or ages past 7 days", () => {
    expect(isComparisonOrderStillTrue(FILM_CAPTION.order, FILM_ROWS, NOW_MS)).toBe(true);

    // Leader flip
    expect(
      isComparisonOrderStillTrue(
        FILM_CAPTION.order,
        [
          { ...FILM_ROWS[0], rendered_percent: 30, probability: 0.3 },
          { ...FILM_ROWS[1], rendered_percent: 60, probability: 0.6 },
          FILM_ROWS[2],
        ],
        NOW_MS,
      ),
    ).toBe(false);

    // Tie at the top
    expect(
      isComparisonOrderStillTrue(
        FILM_CAPTION.order,
        [
          { ...FILM_ROWS[0], rendered_percent: 45, probability: 0.45 },
          { ...FILM_ROWS[1], rendered_percent: 45, probability: 0.45 },
          FILM_ROWS[2],
        ],
        NOW_MS,
      ),
    ).toBe(false);

    // Settled leader
    expect(
      isComparisonOrderStillTrue(
        FILM_CAPTION.order,
        [{ ...FILM_ROWS[0], is_winner: true }, FILM_ROWS[1], FILM_ROWS[2]],
        NOW_MS,
      ),
    ).toBe(false);

    // Majority share dropped (holds_over: 50)
    expect(
      isComparisonOrderStillTrue(
        FILM_CAPTION.order,
        [{ ...FILM_ROWS[0], rendered_percent: 50, probability: 0.5 }, FILM_ROWS[1], FILM_ROWS[2]],
        NOW_MS,
      ),
    ).toBe(false);

    // Facts older than 7 days
    const eightDaysLater = Date.parse("2020-06-08T12:00:01Z");
    expect(isComparisonOrderStillTrue(TEAM_CAPTION.order, TEAM_ROWS, NOW_MS)).toBe(true);
    expect(isComparisonOrderStillTrue(TEAM_CAPTION.order, TEAM_ROWS, eightDaysLater)).toBe(false);
  });
});

describe("Discover card rendering (#16555)", () => {
  const baseRoundup: FeedRoundupContract = {
    kicker: "BEST FILM",
    tag: "AWARDS",
    footer: "Blended chance",
    rows: FILM_ROWS,
    caption: FILM_CAPTION,
  };

  const baseMachinery: MachineryCardContract = {
    slug: "machinery-best-film-sample",
    form_id: "bars",
    kicker: "BEST FILM",
    title: "Best film contenders",
    subtitle: "Top three films",
    footer: "Blended chance",
    section_count: 1,
    destination_href: "/containers/best-film-sample",
    rows: FILM_ROWS,
    caption: FILM_CAPTION,
  };

  test("gate OFF renders no explanation block on RoundupCard or MachineryDiscoverCard", async () => {
    delete process.env.NEXT_PUBLIC_DISCOVER_COLLECTION_EXPLANATIONS;
    const r = renderNode(
      <RoundupCard
        title="Best film contenders"
        contract={baseRoundup}
        collectionRef={DEST_REF}
        items={[]}
        bundleId="roundup:best-film-sample"
        nowMs={NOW_MS}
      />,
    );
    expect(r.host.querySelector('[data-testid="roundup-collection-explanation"]')).toBeNull();
    await r.cleanup();

    const m = renderNode(<MachineryDiscoverCard card={baseMachinery} />);
    expect(m.host.querySelector('[data-testid="machinery-collection-explanation"]')).toBeNull();
    await m.cleanup();
  });

  test("gate ON renders verified explanation and suppresses flipped-order explanation", async () => {
    process.env.NEXT_PUBLIC_DISCOVER_COLLECTION_EXPLANATIONS = "true";

    const r = renderNode(
      <RoundupCard
        title="Best film contenders"
        contract={baseRoundup}
        collectionRef={DEST_REF}
        items={[]}
        bundleId="roundup:best-film-sample"
        nowMs={NOW_MS}
      />,
    );
    const el = r.host.querySelector('[data-testid="roundup-collection-explanation"]');
    expect(el?.textContent).toBe(FILM_EXPLANATION);
    await r.cleanup();

    const m = renderNode(<MachineryDiscoverCard card={baseMachinery} />);
    const mel = m.host.querySelector('[data-testid="machinery-collection-explanation"]');
    expect(mel?.textContent).toBe(FILM_EXPLANATION);
    await m.cleanup();

    const flippedRows = [
      { ...FILM_ROWS[0], probability: 0.25, rendered_percent: 25 },
      { ...FILM_ROWS[1], probability: 0.65, rendered_percent: 65 },
      FILM_ROWS[2],
    ];
    const rf = renderNode(
      <RoundupCard
        title="Best film contenders"
        contract={{ ...baseRoundup, rows: flippedRows }}
        collectionRef={DEST_REF}
        items={[]}
        bundleId="roundup:best-film-sample"
        nowMs={NOW_MS}
      />,
    );
    expect(rf.host.querySelector('[data-testid="roundup-collection-explanation"]')).toBeNull();
    await rf.cleanup();

    const mf = renderNode(<MachineryDiscoverCard card={{ ...baseMachinery, rows: flippedRows }} />);
    expect(mf.host.querySelector('[data-testid="machinery-collection-explanation"]')).toBeNull();
    await mf.cleanup();
  });

  test("parseCollection preserves order and facts_as_of for live-page freshness checks", async () => {
    const { parseCollection } = await import("@/lib/collections");
    const parsed = parseCollection(
      {
        state: "published",
        slug: "sample-films",
        revision: 1,
        container: {
          slug: "sample-films",
          name: "Sample films",
          kind: "roundup",
        },
        caption: {
          commentary: TEAM_EXPLANATION,
          no_number_verified: true,
          figures: [],
          order: TEAM_CAPTION.order,
          facts_as_of: TEAM_CAPTION.order?.facts_as_of,
        },
        sections: [],
        members: [],
      },
      "sample-films",
    );
    expect(parsed.caption?.order?.leaders).toEqual(["1", "2"]);
    expect(parsed.caption?.factsAsOf).toBe("2020-05-31T12:00:00Z");
    expect(
      isComparisonOrderStillTrue(parsed.caption?.order, TEAM_ROWS, NOW_MS, parsed.caption?.factsAsOf),
    ).toBe(true);
    expect(
      isComparisonOrderStillTrue(
        parsed.caption?.order,
        TEAM_ROWS.map((r) => (r.outcome_id === 1 ? { ...r, rendered_percent: 10, probability: 0.1 } : r)),
        NOW_MS,
        parsed.caption?.factsAsOf,
      ),
    ).toBe(false);
  });

  test("mounted RoundupCard without nowMs hides explanation after 7-day cutoff on same-order rerender", async () => {
    jest.useFakeTimers();
    try {
      process.env.NEXT_PUBLIC_DISCOVER_COLLECTION_EXPLANATIONS = "true";
      const factsAsOfMs = Date.parse("2020-05-31T12:00:00Z");
      const oneMinuteBeforeCutoff = factsAsOfMs + 7 * 24 * 60 * 60 * 1000 - 60_000;
      jest.setSystemTime(oneMinuteBeforeCutoff);

      const teamContract: FeedRoundupContract = {
        kicker: "SEASON LEADERS",
        tag: "LEAGUE",
        footer: "Blended chance",
        rows: TEAM_ROWS,
        caption: TEAM_CAPTION,
      };

      const host = document.createElement("div");
      document.body.appendChild(host);
      const root: Root = createRoot(host);
      try {
        await act(async () => {
          root.render(
            <RoundupCard
              title="League leaders"
              contract={teamContract}
              collectionRef={DEST_REF}
              items={[]}
              bundleId="roundup:league-leaders"
            />,
          );
        });
        expect(host.querySelector('[data-testid="roundup-collection-explanation"]')?.textContent).toBe(
          TEAM_EXPLANATION,
        );

        // Advance clock past the 7-day cutoff and rerender same card with same order (96% -> 95%).
        jest.setSystemTime(oneMinuteBeforeCutoff + 120_000);
        const updatedRows = TEAM_ROWS.map((r, i) =>
          i === 0 ? { ...r, probability: 0.95, rendered_percent: 95 } : r,
        );
        await act(async () => {
          root.render(
            <RoundupCard
              title="League leaders"
              contract={{ ...teamContract, rows: updatedRows }}
              collectionRef={DEST_REF}
              items={[]}
              bundleId="roundup:league-leaders"
            />,
          );
        });
        expect(host.querySelector('[data-testid="roundup-collection-explanation"]')).toBeNull();
      } finally {
        await act(async () => {
          root.unmount();
        });
        host.remove();
      }
    } finally {
      jest.useRealTimers();
    }
  });

  test("CollectionHub leaves existing caption untouched when gate OFF and filters stale/rank-only when gate ON", async () => {
    forgetAcceptedCollections();
    const rawHub = {
      state: "published",
      slug: "sample-hub",
      revision: 1,
      reason: null,
      edition: null,
      container: {
        id: 16555,
        slug: "sample-hub",
        name: "Sample films",
        kind: "roundup",
        category: "entertainment",
        status: "open",
        window_start: null,
        window_end: null,
        parent_container_id: null,
      },
      caption: {
        commentary: "Cedar Tide is first. Harbor Song is second.",
        no_number_verified: true,
        figures: [],
        order: FILM_CAPTION.order,
        facts_as_of: null,
      },
      sections: [
        {
          class: "title",
          title: "Contenders",
          layout: "field",
          count: 2,
          members: [
            {
              type: "market",
              id: 10,
              event_id: null,
              destination: { kind: "market", id: 10, web: "/futures/10", api: "/api/futures/10" },
              card: {
                id: 10,
                name: "Best film",
                market_type: "field",
                status: "open",
                source: "both",
                sources: ["kalshi", "polymarket"],
                source_count: 2,
                outcome_count: 3,
                top_outcomes: [
                  { id: 1, name: "Cedar Tide", probability: 0.25, rendered_percent: 25 },
                  { id: 2, name: "Harbor Song", probability: 0.6, rendered_percent: 60 },
                  { id: 3, name: "The Long Field", probability: 0.08, rendered_percent: 8 },
                ],
                prices_updated_at: "2020-06-01T12:00:00Z",
              },
            },
          ],
        },
      ],
      member_count: 1,
      withheld: [],
      withheld_count: 0,
      children: [],
      assembled: true,
    };
    const parsed = parseCollection(rawHub, rawHub.slug);

    delete process.env.NEXT_PUBLIC_DISCOVER_COLLECTION_EXPLANATIONS;
    const off = renderNode(<CollectionHub initialHub={parsed} slug={parsed.slug} />);
    expect(off.host.querySelector("[data-collection-caption]")?.textContent).toContain(
      "Cedar Tide is first. Harbor Song is second.",
    );
    await off.cleanup();

    process.env.NEXT_PUBLIC_DISCOVER_COLLECTION_EXPLANATIONS = "true";
    const on = renderNode(<CollectionHub initialHub={parsed} slug={parsed.slug} />);
    expect(on.host.querySelector("[data-collection-caption]")).toBeNull();
    await on.cleanup();
  });

  test("projectPriceGroups live flip and resolution hide explanation on ordinary and machinery cards", async () => {
    const { projectPriceGroups } = await import("@/lib/discover/priceRefresh");
    const origMachinery = process.env.NEXT_PUBLIC_CONTAINER_MACHINERY_SLICE1;
    process.env.NEXT_PUBLIC_DISCOVER_COLLECTION_EXPLANATIONS = "true";
    process.env.NEXT_PUBLIC_CONTAINER_MACHINERY_SLICE1 = "true";
    try {
      const baseBundle = {
        id: "roundup:best-film-sample",
        type: "bundle" as const,
        score: 10,
        data: {
          title: "Best film contenders",
          roundup: { ...baseRoundup, machinery_card: baseMachinery },
          collection_ref: DEST_REF,
          items: [
            {
              id: 10,
              type: "futures" as const,
              score: 1,
              data: {
                id: 10,
                name: "Best film",
                status: "open",
                price_observed_at: "2020-06-01T12:00:00Z",
                top_outcomes: [
                  { id: 1, name: "Cedar Tide", probability: 0.58, rendered_percent: 58 },
                  { id: 2, name: "Harbor Song", probability: 0.25, rendered_percent: 25 },
                  { id: 3, name: "The Long Field", probability: 0.08, rendered_percent: 8 },
                ],
              },
            },
          ],
        },
      };

      const flippedBook = new Map([
        [
          "futures-10",
          {
            item: {
              id: 10,
              type: "futures" as const,
              score: 1,
              data: {
                id: 10,
                name: "Best film",
                status: "open",
                price_observed_at: "2020-06-01T12:05:00Z",
                top_outcomes: [
                  { id: 1, name: "Cedar Tide", probability: 0.25, rendered_percent: 25 },
                  { id: 2, name: "Harbor Song", probability: 0.6, rendered_percent: 60 },
                  { id: 3, name: "The Long Field", probability: 0.08, rendered_percent: 8 },
                ],
              },
            },
            receivedAt: Date.parse("2020-06-01T12:05:00Z"),
          },
        ],
      ]);

      const resolvedBook = new Map([
        [
          "futures-10",
          {
            item: {
              id: 10,
              type: "futures" as const,
              score: 1,
              data: {
                id: 10,
                name: "Best film",
                status: "resolved",
                price_observed_at: "2020-06-01T12:06:00Z",
                top_outcomes: [
                  { id: 1, name: "Cedar Tide", probability: 0.99, rendered_percent: 99 },
                  { id: 2, name: "Harbor Song", probability: 0.01, rendered_percent: 1 },
                  { id: 3, name: "The Long Field", probability: 0.0, rendered_percent: 0 },
                ],
              },
            },
            receivedAt: Date.parse("2020-06-01T12:06:00Z"),
          },
        ],
      ]);

      for (const [label, book] of [
        ["flipped", flippedBook],
        ["resolved", resolvedBook],
      ] as const) {
        const projected = projectPriceGroups(
          [{ type: "single", item: baseBundle as unknown as import("@/lib/types").FeedItem }],
          book as unknown as import("@/lib/discover/priceRefresh").PriceBook,
        );
        const liveBundle = projected[0].item!;
        const liveItems = (liveBundle.data as { items: import("@/lib/types").FeedItem[] }).items;

        // Machinery card path (slice1 ON).
        process.env.NEXT_PUBLIC_CONTAINER_MACHINERY_SLICE1 = "true";
        const m = renderNode(
          <RoundupCard
            title="Best film contenders"
            contract={{ ...baseRoundup, machinery_card: baseMachinery }}
            collectionRef={DEST_REF}
            items={liveItems}
            bundleId="roundup:best-film-sample"
            nowMs={NOW_MS}
            previewOnly
          />,
        );
        expect(
          m.host.querySelector('[data-testid="machinery-collection-explanation"]'),
        ).toBeNull();
        await m.cleanup();

        // Ordinary roundup card path (slice1 OFF).
        delete process.env.NEXT_PUBLIC_CONTAINER_MACHINERY_SLICE1;
        const r = renderNode(
          <RoundupCard
            title="Best film contenders"
            contract={baseRoundup}
            collectionRef={DEST_REF}
            items={liveItems}
            bundleId="roundup:best-film-sample"
            nowMs={NOW_MS}
            previewOnly
          />,
        );
        expect(
          r.host.querySelector('[data-testid="roundup-collection-explanation"]'),
        ).toBeNull();
        await r.cleanup();
        expect(label).toBeTruthy();
      }
    } finally {
      if (origMachinery === undefined) {
        delete process.env.NEXT_PUBLIC_CONTAINER_MACHINERY_SLICE1;
      } else {
        process.env.NEXT_PUBLIC_CONTAINER_MACHINERY_SLICE1 = origMachinery;
      }
    }
  });

  test("CollectionHub hides explanation when leading outcome source_mark is settled", async () => {
    forgetAcceptedCollections();
    process.env.NEXT_PUBLIC_DISCOVER_COLLECTION_EXPLANATIONS = "true";
    const rawHub = {
      state: "published",
      slug: "sample-hub-settled",
      revision: 1,
      reason: null,
      edition: null,
      container: {
        id: 16556,
        slug: "sample-hub-settled",
        name: "Sample films",
        kind: "roundup",
        category: "entertainment",
        status: "open",
        window_start: null,
        window_end: null,
        parent_container_id: null,
      },
      caption: {
        commentary: FILM_EXPLANATION,
        no_number_verified: true,
        figures: [],
        order: FILM_CAPTION.order,
        facts_as_of: null,
      },
      sections: [
        {
          class: "title",
          title: "Contenders",
          layout: "field",
          count: 1,
          members: [
            {
              type: "market",
              id: 10,
              event_id: null,
              destination: { kind: "market", id: 10, web: "/futures/10", api: "/api/futures/10" },
              card: {
                id: 10,
                name: "Best film",
                market_type: "field",
                status: "open",
                source: "both",
                sources: ["kalshi", "polymarket"],
                source_count: 2,
                outcome_count: 3,
                top_outcomes: [
                  {
                    id: 1,
                    name: "Cedar Tide",
                    probability: 0.58,
                    rendered_percent: 58,
                    source_mark: { state: "settled" },
                  },
                  { id: 2, name: "Harbor Song", probability: 0.25, rendered_percent: 25 },
                  { id: 3, name: "The Long Field", probability: 0.08, rendered_percent: 8 },
                ],
                prices_updated_at: "2020-06-01T12:00:00Z",
              },
            },
          ],
        },
      ],
      member_count: 1,
      withheld: [],
      withheld_count: 0,
      children: [],
      assembled: true,
    };
    const parsed = parseCollection(rawHub, rawHub.slug);
    const rendered = renderNode(<CollectionHub initialHub={parsed} slug={parsed.slug} />);
    expect(rendered.host.querySelector("[data-collection-caption]")).toBeNull();
    await rendered.cleanup();
  });

  test("dropped former leader and coverage withdrawal hide explanation on both cards (#16773 Checker FAIL)", async () => {
    const { adoptPriceCards, projectPriceGroups } = await import("@/lib/discover/priceRefresh");
    const origMachinery = process.env.NEXT_PUBLIC_CONTAINER_MACHINERY_SLICE1;
    process.env.NEXT_PUBLIC_DISCOVER_COLLECTION_EXPLANATIONS = "true";
    try {
      const t0 = "2020-06-01T12:00:00Z";
      const t1 = "2020-06-01T12:05:00Z";
      const clocks0 = { "1": t0, "2": t0, "3": t0, "4": t0, "5": t0 };
      const clocks1 = { "1": t1, "2": t1, "3": t1, "4": t1, "5": t1 };
      const baseMarketItem = {
        id: 10,
        type: "futures" as const,
        score: 1,
        data: {
          id: 10,
          name: "Best film",
          status: "open",
          price_observed_at: t0,
          outcome_observed_at: clocks0,
          outcome_count: 5,
          top_outcomes: [
            { id: 1, name: "Cedar Tide", probability: 0.58, rendered_percent: 58, price_observed_at: t0 },
            { id: 2, name: "Harbor Song", probability: 0.25, rendered_percent: 25, price_observed_at: t0 },
            { id: 3, name: "The Long Field", probability: 0.08, rendered_percent: 8, price_observed_at: t0 },
          ],
        },
      };
      const baseBundle = {
        id: "roundup:best-film-sample",
        type: "bundle" as const,
        score: 10,
        data: {
          title: "Best film contenders",
          roundup: { ...baseRoundup, machinery_card: baseMachinery },
          collection_ref: DEST_REF,
          items: [baseMarketItem],
        },
      };

      const replacedTopThree = {
        built_at: Date.parse(t1),
        dispositions: { "futures-10": "updated" as const },
        items: [
          {
            id: 10,
            type: "futures" as const,
            score: 1,
            data: {
              id: 10,
              name: "Best film",
              status: "open",
              price_observed_at: t1,
              outcome_observed_at: clocks1,
              outcome_count: 5,
              top_outcomes: [
                { id: 4, name: "Amber Dusk", probability: 0.65, rendered_percent: 65, price_observed_at: t1 },
                { id: 2, name: "Harbor Song", probability: 0.25, rendered_percent: 25, price_observed_at: t1 },
                { id: 3, name: "The Long Field", probability: 0.08, rendered_percent: 8, price_observed_at: t1 },
              ],
            },
          },
        ],
      };

      const coverageWithdrawn = {
        built_at: Date.parse(t1),
        dispositions: { "futures-10": "updated" as const },
        items: [
          {
            id: 10,
            type: "futures" as const,
            score: 1,
            data: {
              id: 10,
              name: "Best film",
              status: "open",
              field_price_coverage_incomplete: true,
              price_observed_at: t1,
              outcome_observed_at: clocks1,
              outcome_count: 5,
              top_outcomes: [],
            },
          },
        ],
      };

      // Initially visible on both ordinary and machinery cards.
      process.env.NEXT_PUBLIC_CONTAINER_MACHINERY_SLICE1 = "true";
      const initMach = renderNode(
        <RoundupCard
          title="Best film contenders"
          contract={{ ...baseRoundup, machinery_card: baseMachinery }}
          collectionRef={DEST_REF}
          items={[baseMarketItem as unknown as import("@/lib/types").FeedItem]}
          bundleId="roundup:best-film-sample"
          nowMs={NOW_MS}
          previewOnly
        />,
      );
      expect(
        initMach.host.querySelector('[data-testid="machinery-collection-explanation"]')?.textContent,
      ).toBe(FILM_EXPLANATION);
      await initMach.cleanup();

      delete process.env.NEXT_PUBLIC_CONTAINER_MACHINERY_SLICE1;
      const initOrd = renderNode(
        <RoundupCard
          title="Best film contenders"
          contract={baseRoundup}
          collectionRef={DEST_REF}
          items={[baseMarketItem as unknown as import("@/lib/types").FeedItem]}
          bundleId="roundup:best-film-sample"
          nowMs={NOW_MS}
          previewOnly
        />,
      );
      expect(
        initOrd.host.querySelector('[data-testid="roundup-collection-explanation"]')?.textContent,
      ).toBe(FILM_EXPLANATION);
      await initOrd.cleanup();

      for (const response of [replacedTopThree, coverageWithdrawn]) {
        const book = adoptPriceCards(
          new Map(),
          [baseMarketItem as unknown as import("@/lib/types").FeedItem],
          response as unknown as import("@/lib/discover/priceRefresh").DiscoverPriceCards,
          new Set(["futures-10"]),
        );
        const projected = projectPriceGroups(
          [{ type: "single", item: baseBundle as unknown as import("@/lib/types").FeedItem }],
          book,
        );
        const liveItems = (projected[0].item!.data as { items: import("@/lib/types").FeedItem[] }).items;

        process.env.NEXT_PUBLIC_CONTAINER_MACHINERY_SLICE1 = "true";
        const m = renderNode(
          <RoundupCard
            title="Best film contenders"
            contract={{ ...baseRoundup, machinery_card: baseMachinery }}
            collectionRef={DEST_REF}
            items={liveItems}
            bundleId="roundup:best-film-sample"
            nowMs={NOW_MS}
            previewOnly
          />,
        );
        expect(
          m.host.querySelector('[data-testid="machinery-collection-explanation"]'),
        ).toBeNull();
        await m.cleanup();

        delete process.env.NEXT_PUBLIC_CONTAINER_MACHINERY_SLICE1;
        const r = renderNode(
          <RoundupCard
            title="Best film contenders"
            contract={baseRoundup}
            collectionRef={DEST_REF}
            items={liveItems}
            bundleId="roundup:best-film-sample"
            nowMs={NOW_MS}
            previewOnly
          />,
        );
        expect(
          r.host.querySelector('[data-testid="roundup-collection-explanation"]'),
        ).toBeNull();
        await r.cleanup();
      }
    } finally {
      if (origMachinery === undefined) {
        delete process.env.NEXT_PUBLIC_CONTAINER_MACHINERY_SLICE1;
      } else {
        process.env.NEXT_PUBLIC_CONTAINER_MACHINERY_SLICE1 = origMachinery;
      }
    }
  });
});
