/**
 * @jest-environment jsdom
 */

import React, { act } from "react";

import DiscoverCard from "@/components/DiscoverCard";
import { createPriceDelivery, PRICE_CARDS_REQUEST_TIMEOUT_MS } from "@/lib/discover/priceDelivery";
import {
  adoptPriceCards,
  collectAbsentPriceKeys,
  isHeldFieldCoverageNotice,
  selectPriceWindow,
  withholdFailedPriceCards,
  type DiscoverPriceCards,
  type PriceBook,
} from "@/lib/discover/priceRefresh";
import { reconcilePage1 } from "@/lib/discover/feedPaging";
import { readFeedSnapshot, writeFeedSnapshot } from "@/lib/discover/feedRestore";
import { useDiscoverPriceStream } from "@/hooks/useDiscoverPriceStream";
import type { DiscoverGroupedItem } from "@/components/discover/types";
import type { FeedFuturesData, FeedItem } from "@/lib/types";
import { createRoot, type Root } from "react-dom/client";

async function renderHtml(node: React.ReactElement): Promise<string> {
  const el = document.createElement("div");
  document.body.appendChild(el);
  const r: Root = createRoot(el);
  await act(async () => {
    r.render(node);
  });
  const html = el.innerHTML;
  await act(async () => {
    r.unmount();
  });
  el.remove();
  return html;
}

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

jest.mock("next/navigation", () => ({
  useRouter: () => ({ push: jest.fn(), prefetch: jest.fn() }),
  usePathname: () => "/discover",
}));

jest.mock("@/components/AuthProvider", () => ({
  useOptionalAuthContext: () => ({
    user: null,
    isAuthenticated: false,
    isLoading: false,
  }),
}));

jest.mock("@/lib/api", () => {
  const actual = jest.requireActual("@/lib/api");
  return {
    ...actual,
    fetchDiscoverPriceCards: jest.fn(),
  };
});

import { fetchDiscoverPriceCards } from "@/lib/api";

const T1 = "2026-09-29T00:00:01.000001+00:00";
const T2 = "2026-09-29T00:00:02.000001+00:00";
const T3 = "2026-09-29T00:00:03.000001+00:00";

function madeUpFutures(id: number, prob = 0.64, extra: Record<string, unknown> = {}): FeedItem {
  return {
    type: "futures",
    score: 90,
    headline: `Oak Port pier opens leads at ${Math.round(prob * 100)}%`,
    reason: `Currently ${Math.round(prob * 100)}% likelihood.`,
    context_summary: null,
    data: {
      id,
      name: `Will Oak Port Pier #${id} open before winter?`,
      llm_sport_category: "City",
      status: "open",
      source: "kalshi",
      group_id: `g-${id}`,
      canonical_market_key: `k-${id}`,
      outcome_count: 2,
      outcome_observed_at: { [String(id * 10)]: T1, [String(id * 10 + 1)]: T1 },
      top_outcomes: [
        { id: id * 10, name: "Yes", probability: prob, movement: 0.04, price_observed_at: T1 },
        { id: id * 10 + 1, name: "No", probability: Number((1 - prob).toFixed(2)), movement: -0.04, price_observed_at: T1 },
      ],
      ...extra,
    },
  } as unknown as FeedItem;
}

function madeUpEvent(id: number, prob = 0.61, extra: Record<string, unknown> = {}): FeedItem {
  return {
    type: "event",
    score: 88,
    headline: `Harbor Gulls at ${Math.round(prob * 100)}%`,
    reason: "Opening matchup estimate.",
    context_summary: null,
    data: {
      id,
      sport: "basketball_nba",
      away_team: "Cedar Wolves",
      home_team: "Harbor Gulls",
      status: "scheduled",
      commence_time: "2026-10-10T23:00:00Z",
      blend_fold_revision: { "1": 3 },
      hero_probability_observed_at: T1,
      current_odds: {
        home_probability: prob,
        away_probability: Number((1 - prob).toFixed(2)),
      },
      ...extra,
    },
  } as unknown as FeedItem;
}

describe("Call 328 — absent feed cards reconcile, timeout/error withhold, viewport+50 window, coverage polling", () => {
  beforeEach(() => {
    sessionStorage.clear();
    jest.clearAllMocks();
  });

  afterEach(() => {
    jest.useRealTimers();
  });

  it("Rule 1 & 2: keeps painted cards while in flight, updates settled/open in seat, and withholds missing/unresolved/refused/withheld with 'No recent probability'", async () => {
    const heldA = madeUpFutures(101, 0.64);
    const heldB = madeUpFutures(102, 0.42);
    const heldC = madeUpEvent(201, 0.61);
    const heldD = madeUpFutures(103, 0.55);
    const freshReplacement = [madeUpFutures(103, 0.55)];

    const reconciled = reconcilePage1([heldA, heldB, heldC, heldD], freshReplacement, (i) => `${i.type}-${(i.data as { id: number }).id}`);
    expect(reconciled).toHaveLength(4);
    const absentKeys = collectAbsentPriceKeys([heldA, heldB, heldC, heldD], freshReplacement);
    expect(absentKeys).toEqual(new Set(["futures-101", "futures-102", "event-201"]));

    // 101 settled, 102 missing (no item in response.items!), 201 unresolved/refused
    const settled101 = madeUpFutures(101, 1.0, {
      status: "resolved",
      resolved: true,
      winner: "Yes",
      top_outcomes: [],
    });
    const book = adoptPriceCards(
      new Map(),
      reconciled,
      {
        built_at: 200,
        items: [settled101],
        dispositions: {
          "futures-101": "updated",
          "futures-102": "missing",
          "event-201": "unresolved",
        },
      },
      new Set(["futures-101", "futures-102", "event-201"]),
      { absentKeys },
    );

    // Settled card renders settled in its seat
    const htmlSettled = await renderHtml(
      <DiscoverCard groupedItem={{ type: "single", item: book.get("futures-101")!.item }} positionIndex={0} onDismiss={() => {}} />,
    );
    expect(htmlSettled).toContain("Yes");
    expect(htmlSettled).toContain("Resolved");

    // Missing futures card stays in its seat saying "No recent probability" with zero stale percentages
    const withheldFutures = book.get("futures-102")!.item;
    expect(isHeldFieldCoverageNotice(withheldFutures)).toBe(true);
    const htmlWithheldFutures = await renderHtml(
      <DiscoverCard groupedItem={{ type: "single", item: withheldFutures }} positionIndex={0} onDismiss={() => {}} />,
    );
    expect(htmlWithheldFutures).toContain("No recent probability");
    expect(htmlWithheldFutures).not.toContain("42%");

    // Unresolved & refused absent cards also withhold their stale numbers
    const bookRefused = adoptPriceCards(
      new Map(),
      reconciled,
      {
        built_at: 201,
        items: [],
        dispositions: {
          "futures-102": "refused",
          "event-201": "withheld",
        },
      },
      new Set(["futures-102", "event-201"]),
      { absentKeys },
    );
    const htmlWithheldEvent = await renderHtml(
      <DiscoverCard groupedItem={{ type: "single", item: bookRefused.get("event-201")!.item }} positionIndex={0} onDismiss={() => {}} />,
    );
    expect(htmlWithheldEvent).toContain("No recent probability");
    expect(htmlWithheldEvent).not.toContain("61%");
    expect(
      await renderHtml(
        <DiscoverCard groupedItem={{ type: "single", item: bookRefused.get("futures-102")!.item }} positionIndex={0} onDismiss={() => {}} />,
      ),
    ).toContain("No recent probability");
  });

  it("Rule 2 (open update): adopts fresh open numbers for an absent held card", () => {
    const held = madeUpFutures(105, 0.35);
    const absentKeys = collectAbsentPriceKeys([held], []);
    const updated = madeUpFutures(105, 0.78, {
      outcome_observed_at: { "1050": T2, "1051": T2 },
      top_outcomes: [
        { id: 1050, name: "Yes", probability: 0.78, price_observed_at: T2 },
        { id: 1051, name: "No", probability: 0.22, price_observed_at: T2 },
      ],
    });
    const book = adoptPriceCards(
      new Map(),
      [held],
      {
        built_at: 250,
        items: [updated],
        dispositions: { "futures-105": "updated" },
      },
      new Set(["futures-105"]),
      { absentKeys },
    );
    expect((book.get("futures-105")!.item.data as FeedFuturesData).top_outcomes[0].probability).toBe(0.78);
  });

  it("Rule 3: at 3.0s timeout withholds absent cards without aborting; a 3.5s response still updates absent and fed cards and keeps normal cadence", async () => {
    jest.useFakeTimers();
    jest.setSystemTime(0);

    const absentCard = madeUpFutures(106, 0.58);
    const liveCard = madeUpFutures(107, 0.41);
    const absentKeys = new Set(["futures-106"]);
    let book: PriceBook = new Map();
    let resolveFirst!: (value: DiscoverPriceCards) => void;
    let firstSignal: AbortSignal | undefined;
    const fetchMock = jest
      .fn<Promise<DiscoverPriceCards>, [FeedItem[], AbortSignal]>()
      // 1st attempt settles slowly at 3,500ms (past the 3,000ms mark)
      .mockImplementationOnce(
        (_items, signal) =>
          new Promise((resolve) => {
            firstSignal = signal;
            resolveFirst = resolve;
          }),
      )
      // 2nd attempt resolves on usual 2s cadence (not delayed 60s)
      .mockResolvedValueOnce({
        built_at: 500,
        items: [
          madeUpFutures(106, 0.75, {
            outcome_observed_at: { "1060": T3, "1061": T3 },
            top_outcomes: [
              { id: 1060, name: "Yes", probability: 0.75, price_observed_at: T3 },
              { id: 1061, name: "No", probability: 0.25, price_observed_at: T3 },
            ],
          }),
        ],
        dispositions: { "futures-106": "updated" },
      });

    const rejectedReasons: string[] = [];
    const delivery = createPriceDelivery({
      visible: () => [absentCard, liveCard],
      fetch: fetchMock,
      requestTimeoutMs: PRICE_CARDS_REQUEST_TIMEOUT_MS,
      accept: (res, requested) => {
        book = adoptPriceCards(book, [absentCard, liveCard], res, requested, { absentKeys });
      },
      onReject: (requested, reason) => {
        rejectedReasons.push(reason);
        book = withholdFailedPriceCards(book, [absentCard, liveCard], requested, absentKeys);
      },
      now: () => Date.now(),
      setTimer: setTimeout,
      clearTimer: clearTimeout,
    });

    delivery.start();
    await jest.advanceTimersByTimeAsync(0);
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(book.size).toBe(0);

    // At 3,000ms the absent card becomes withheld ("No recent probability"),
    // live card is kept untouched, and the request is NOT aborted.
    await jest.advanceTimersByTimeAsync(PRICE_CARDS_REQUEST_TIMEOUT_MS);
    expect(rejectedReasons).toEqual(["timeout"]);
    expect(firstSignal?.aborted).toBe(false);
    const htmlAt3s = await renderHtml(
      <DiscoverCard groupedItem={{ type: "single", item: book.get("futures-106")!.item }} positionIndex={0} onDismiss={() => {}} />,
    );
    expect(htmlAt3s).toContain("No recent probability");
    expect(htmlAt3s).not.toContain("58%");
    expect(book.has("futures-107")).toBe(false);

    // At 3,500ms the in-flight response lands and updates BOTH the absent card and the live card.
    await jest.advanceTimersByTimeAsync(500);
    await act(async () => {
      resolveFirst({
        built_at: 400,
        items: [
          madeUpFutures(106, 0.72, {
            outcome_observed_at: { "1060": T2, "1061": T2 },
            top_outcomes: [
              { id: 1060, name: "Yes", probability: 0.72, price_observed_at: T2 },
              { id: 1061, name: "No", probability: 0.28, price_observed_at: T2 },
            ],
          }),
          madeUpFutures(107, 0.66, {
            outcome_observed_at: { "1070": T2, "1071": T2 },
            top_outcomes: [
              { id: 1070, name: "Yes", probability: 0.66, price_observed_at: T2 },
              { id: 1071, name: "No", probability: 0.34, price_observed_at: T2 },
            ],
          }),
        ],
        dispositions: { "futures-106": "updated", "futures-107": "updated" },
      });
    });
    const htmlAt35s = await renderHtml(
      <DiscoverCard groupedItem={{ type: "single", item: book.get("futures-106")!.item }} positionIndex={0} onDismiss={() => {}} />,
    );
    expect(htmlAt35s).not.toContain("No recent probability");
    expect(htmlAt35s).toContain("72%");
    expect((book.get("futures-106")!.item.data as FeedFuturesData).top_outcomes[0].probability).toBe(0.72);
    expect((book.get("futures-107")!.item.data as FeedFuturesData).top_outcomes[0].probability).toBe(0.66);

    // Usual 2s cadence (not 60s backoff) still fires the next ask cleanly.
    delivery.invalidate();
    await jest.advanceTimersByTimeAsync(2_000);
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect((book.get("futures-106")!.item.data as FeedFuturesData).top_outcomes[0].probability).toBe(0.75);
    delivery.stop();
  });

  it("Rule 3b: a real request error still backs off 60s and withholds absent cards", async () => {
    jest.useFakeTimers();
    jest.setSystemTime(0);

    const held = madeUpFutures(108, 0.52);
    const absentKeys = new Set(["futures-108"]);
    let book: PriceBook = new Map();
    const fetchMock = jest
      .fn<Promise<DiscoverPriceCards>, [FeedItem[], AbortSignal]>()
      .mockRejectedValueOnce(new Error("network down"))
      .mockResolvedValueOnce({
        built_at: 600,
        items: [
          madeUpFutures(108, 0.64, {
            outcome_observed_at: { "1080": T2, "1081": T2 },
            top_outcomes: [
              { id: 1080, name: "Yes", probability: 0.64, price_observed_at: T2 },
              { id: 1081, name: "No", probability: 0.36, price_observed_at: T2 },
            ],
          }),
        ],
        dispositions: { "futures-108": "updated" },
      });

    const rejectedReasons: string[] = [];
    const delivery = createPriceDelivery({
      visible: () => [held],
      fetch: fetchMock,
      requestTimeoutMs: PRICE_CARDS_REQUEST_TIMEOUT_MS,
      accept: (res, requested) => {
        book = adoptPriceCards(book, [held], res, requested, { absentKeys });
      },
      onReject: (requested, reason) => {
        rejectedReasons.push(reason);
        book = withholdFailedPriceCards(book, [held], requested, absentKeys);
      },
      now: () => Date.now(),
      setTimer: setTimeout,
      clearTimer: clearTimeout,
    });

    delivery.start();
    await jest.advanceTimersByTimeAsync(0);
    expect(rejectedReasons).toEqual(["error"]);
    expect((book.get("futures-108")!.item.data as FeedFuturesData).top_outcomes).toEqual([]);

    // Does not retry at 5s because 60s error cooldown applies; retries at 60s.
    delivery.invalidate();
    await jest.advanceTimersByTimeAsync(5_000);
    expect(fetchMock).toHaveBeenCalledTimes(1);
    await jest.advanceTimersByTimeAsync(55_000);
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect((book.get("futures-108")!.item.data as FeedFuturesData).top_outcomes[0].probability).toBe(0.64);
    delivery.stop();
  });

  it("Rule 4: places absent priorityKeys first ahead of visible cards and 50 ahead in display order", () => {
    const all = Array.from({ length: 80 }, (_, idx) => madeUpFutures(300 + idx, 0.5));
    const windowItems = selectPriceWindow(all, new Set(["futures-305", "futures-306"]), new Set(["futures-300", "futures-370"]), 50);
    // Absent priorityKeys (300, 370) come first, then visible (305, 306), then up to 50 ahead (307..356)
    expect(windowItems.map((i) => (i.data as { id: number }).id)).toEqual([
      300,
      370,
      305,
      306,
      ...Array.from({ length: 50 }, (_, i) => 307 + i),
    ]);
  });

  it("Rule 4b: load-more page-2 cards are never flagged absent by a page-0 refresh and keep prices on timeout/error", () => {
    const page1 = [madeUpFutures(601, 0.61), madeUpFutures(602, 0.44)];
    const page2 = [madeUpFutures(603, 0.73)];
    const freshPage0 = [page1[0]];

    // Compare only page1 against freshPage0 (never pass page2 cards to collectAbsentPriceKeys)
    const absentKeys = collectAbsentPriceKeys(page1, freshPage0);
    expect(absentKeys).toEqual(new Set(["futures-602"]));
    expect(absentKeys.has("futures-603")).toBe(false);

    const allHeld = [...page1, ...page2];
    const afterFailure = withholdFailedPriceCards(
      new Map(),
      allHeld,
      new Set(["futures-602", "futures-603"]),
      absentKeys,
    );
    expect(isHeldFieldCoverageNotice(afterFailure.get("futures-602")!.item)).toBe(true);
    expect(afterFailure.has("futures-603")).toBe(false);
    expect((page2[0].data as FeedFuturesData).top_outcomes[0].probability).toBe(0.73);
  });

  it("Rule 5: restored 30-minute snapshot cards missing from first fresh page are asked via price-cards at once", async () => {
    const snapA = madeUpFutures(401, 0.66);
    const snapB = madeUpFutures(402, 0.48);
    writeFeedSnapshot({
      page1: [snapA, snapB],
      rest: [],
      visibleCount: 20,
      hasMore: false,
    });
    const restored = readFeedSnapshot<FeedItem>();
    expect(restored?.page1).toHaveLength(2);

    const freshFirstPage = [snapB];
    const absentKeys = collectAbsentPriceKeys(restored!.page1, freshFirstPage);
    expect(absentKeys).toEqual(new Set(["futures-401"]));

    (fetchDiscoverPriceCards as jest.Mock).mockResolvedValue({
      built_at: 500,
      items: [],
      dispositions: { "futures-401": "missing" },
    } satisfies DiscoverPriceCards);

    let capturedGroups: DiscoverGroupedItem[] = [];
    function Harness() {
      const stream = useDiscoverPriceStream(
        [{ type: "single", item: snapA }, { type: "single", item: snapB }],
        "anon",
        absentKeys,
      );
      capturedGroups = stream.items;
      return <DiscoverCard groupedItem={stream.items[0]} positionIndex={0} onDismiss={() => {}} />;
    }

    const host = document.createElement("div");
    document.body.appendChild(host);
    const root: Root = createRoot(host);
    await act(async () => {
      root.render(<Harness />);
    });
    await act(async () => {
      await new Promise((r) => setTimeout(r, 30));
    });

    expect(fetchDiscoverPriceCards).toHaveBeenCalledTimes(1);
    expect((fetchDiscoverPriceCards as jest.Mock).mock.calls[0][1]).toContain(401);
    const cardItem = capturedGroups[0].item!;
    expect(isHeldFieldCoverageNotice(cardItem)).toBe(true);
    expect(host.textContent).toContain("No recent probability");
    expect(host.textContent).not.toContain("66%");

    await act(async () => {
      root.unmount();
    });
    host.remove();
  });

  it("Rule 6: a card marked by the server as lacking coverage keeps being polled and recovers when prices return", () => {
    const incompleteCard = madeUpFutures(501, 0.45, {
      field_price_coverage_incomplete: true,
      top_outcomes: [],
      outcome_observed_at: { "5010": T1 },
    });
    // Included in selectPriceWindow even when coverage is incomplete
    const selected = selectPriceWindow([incompleteCard], new Set(["futures-501"]));
    expect(selected).toHaveLength(1);

    // Recovered price from server replaces incomplete state cleanly
    const recovered = madeUpFutures(501, 0.67, {
      field_price_coverage_incomplete: false,
      outcome_observed_at: { "5010": T2, "5011": T2 },
      top_outcomes: [
        { id: 5010, name: "Yes", probability: 0.67, price_observed_at: T2 },
        { id: 5011, name: "No", probability: 0.33, price_observed_at: T2 },
      ],
    });
    const book = adoptPriceCards(
      new Map(),
      [incompleteCard],
      {
        built_at: 300,
        items: [recovered],
        dispositions: { "futures-501": "updated" },
      },
      new Set(["futures-501"]),
    );
    expect((book.get("futures-501")!.item.data as FeedFuturesData).top_outcomes[0].probability).toBe(0.67);
    expect((book.get("futures-501")!.item.data as FeedFuturesData).field_price_coverage_incomplete).toBe(false);
  });
});
