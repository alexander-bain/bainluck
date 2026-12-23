import "../helpers/minimalDom";
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { renderToStaticMarkup } from "react-dom/server";

jest.mock("next/link", () => {
  // eslint-disable-next-line @typescript-eslint/no-require-imports
  const R = require("react");
  return {
    __esModule: true,
    default: ({ href, children, ...rest }: { href: string; children: React.ReactNode }) =>
      R.createElement("a", { href, ...rest }, children),
  };
});
jest.mock("next/navigation", () => ({
  useRouter: () => ({ push: () => {}, replace: () => {}, prefetch: () => {} }),
}));
jest.mock("@/components/Analytics", () => ({
  useAnalyticsContext: () => ({ track: () => {} }),
}));
jest.mock("@/lib/analytics", () => ({ trackEvent: () => {} }));

import CollectionHub from "@/components/collections/CollectionHub";
import { KitCardRenderer } from "@/components/discover/kit/KitCardRenderer";
import { generateMetadata } from "@/app/containers/[slug]/layout";
import {
  fetchLiveKeptCollection,
  findLiveKeptCollectionBySlug,
  formatLiveMemberPrice,
  liveCollectionMatchesSlug,
  parseLiveSetsEnvelope,
} from "@/lib/liveCollections";
import { forgetAcceptedCollections } from "@/lib/collections";

interface FakeEl {
  nodeType?: number;
  tagName?: string;
  childNodes?: FakeEl[];
  textContent?: string;
  [extra: string]: unknown;
}

function findAll(root: FakeEl | null | undefined, pred: (el: FakeEl) => boolean, out: FakeEl[] = []): FakeEl[] {
  if (!root) return out;
  if (root.nodeType === 1 && pred(root)) out.push(root);
  for (const ch of root.childNodes ?? []) findAll(ch, pred, out);
  return out;
}

const until = async (pred: () => boolean, what: string) => {
  const deadline = Date.now() + 2500;
  while (!pred()) {
    if (Date.now() > deadline) throw new Error(`timed out waiting for: ${what}`);
    await act(async () => {
      await new Promise((r) => setTimeout(r, 10));
    });
  }
};

function makeLivePayload() {
  return {
    kit_page_version: 1,
    status: "live",
    refilled_at: "2025-11-15T00:30:00+00:00",
    count: 1,
    collections: [
      {
        kit_page_version: 1,
        state: "live",
        kind: "question_kind",
        question_kind: "release_delays",
        slug: "release-delays",
        title: "Release Delays",
        kicker: "ENTERTAINMENT & TECH",
        caption: "1 view across 3 open markets",
        market_count: 3,
        section_count: 1,
        variants: ["plain_bar_stack"],
        covered_market_ids: [7101, 7102, 7103],
        members: [
          { id: 7101, name: "Will Comet Project be delayed past June?", probability: 0.44 },
          { id: 7102, name: "Will Harbor Signal ship late?", probability: null },
          { id: 7103, name: "Will Beacon Quest be pushed back?", outcomes: [] },
        ],
        sections: [
          {
            kit_version: 1,
            id: "sec-delays-1",
            layout: "stack",
            variant: "plain_bar_stack",
            kicker: "ENTERTAINMENT & TECH",
            common_headline: "Delayed launches",
            body: {
              items: [
                {
                  id: "row-7101",
                  route: { kind: "market", id: 7101, slug: null },
                  provenance: { market_id: 7101 },
                  marks: [
                    { mark: "word", text: "Comet Project", width: "flex" },
                    { mark: "number", value: 44, display: "44%", unit: "%" },
                  ],
                },
                {
                  id: "row-7102",
                  route: { kind: "market", id: 7102, slug: null },
                  provenance: { market_id: 7102 },
                  marks: [
                    { mark: "word", text: "Harbor Signal", width: "flex" },
                    // Simulated missing price incorrectly carrying null/0 display
                    { mark: "number", value: null, display: "0%", unit: "%" },
                  ],
                },
                {
                  id: "row-7103",
                  route: { kind: "market", id: 7103, slug: null },
                  provenance: { market_id: 7103 },
                  marks: [
                    { mark: "word", text: "Beacon Quest", width: "flex" },
                    // Out-of-range percent mark must sanitize to no reading ("—")
                    { mark: "number", value: 140, display: "140%", unit: "%" },
                  ],
                },
              ],
            },
          },
        ],
      },
    ],
  };
}

describe("NOW 2.3 live kept-kind collections website reader", () => {
  const realFetch = global.fetch;

  beforeEach(() => {
    forgetAcceptedCollections();
    Object.assign(window, { setTimeout, clearTimeout });
  });

  afterEach(() => {
    global.fetch = realFetch;
  });

  it("formats missing/invalid prices as '—', a real zero as <1%, and disambiguates outcomes", () => {
    expect(formatLiveMemberPrice({ probability: null })).toBe("—");
    expect(formatLiveMemberPrice({ probability: undefined })).toBe("—");
    expect(formatLiveMemberPrice({ probability: Number.NaN })).toBe("—");
    expect(formatLiveMemberPrice({ probability: 1.4 })).toBe("—");
    expect(formatLiveMemberPrice({ probability: -0.1 })).toBe("—");
    // These rows are open markets, so a quoted zero is its floor (#14703).
    expect(formatLiveMemberPrice({ probability: 0 })).toBe("<1%");
    expect(formatLiveMemberPrice({ probability: 0, rendered_percent: null })).toBe("<1%");
    expect(formatLiveMemberPrice({ probability: 0, rendered_percent: 0 })).toBe("<1%");
    expect(formatLiveMemberPrice({ probability: 0.44 })).toBe("44%");

    // Outcomes fallback: only Yes on a binary or matching outcome_id / primary_outcome_id
    expect(
      formatLiveMemberPrice({
        outcomes: [
          { name: "No", current_probability: 0.8 },
          { name: "Yes", current_probability: 0.2 },
        ],
      }),
    ).toBe("20%");
    expect(
      formatLiveMemberPrice({
        outcomes: [
          { name: "No", current_probability: 0.8 },
          { name: "Yes", current_probability: null },
        ],
      }),
    ).toBe("—");
    expect(formatLiveMemberPrice({ outcomes: [{ name: "No", current_probability: 0.8 }] })).toBe("—");
    expect(
      formatLiveMemberPrice({
        outcomes: [
          { id: 11, name: "Harbor", current_probability: 0.6 },
          { id: 12, name: "Beacon", current_probability: 0.4 },
        ],
      }),
    ).toBe("—");
    expect(
      formatLiveMemberPrice({
        outcome_id: 12,
        outcomes: [
          { id: 11, name: "Harbor", current_probability: 0.6 },
          { id: 12, name: "Beacon", current_probability: 0.4 },
        ],
      }),
    ).toBe("40%");
    expect(
      formatLiveMemberPrice({
        primary_outcome_id: 11,
        outcomes: [
          { id: 11, name: "Harbor", current_probability: 0.6 },
          { id: 12, name: "Beacon", current_probability: 0.4 },
        ],
      }),
    ).toBe("60%");

    // Direct KitCardRenderer preserves real 0% and rejects null or out-of-range %
    const kitHtml = renderToStaticMarkup(
      <KitCardRenderer
        spec={{
          kit_version: 1,
          id: "direct-price-guards",
          layout: "stack",
          variant: null,
          refusal_reason: null,
          body: {
            items: [
              {
                id: "item-null",
                marks: [
                  { mark: "word", text: "Harbor Signal" },
                  {
                    mark: "number",
                    value: null as unknown as number,
                    display: "0%",
                    unit: "%",
                  },
                ],
              },
              {
                id: "item-zero",
                marks: [
                  { mark: "word", text: "Lopsided Side" },
                  { mark: "number", value: 0, display: "0%", unit: "%" },
                ],
              },
              {
                id: "item-over-100",
                marks: [
                  { mark: "word", text: "Overheated Reading" },
                  { mark: "number", value: 140, display: "140%", unit: "%" },
                ],
              },
              {
                id: "item-non-percent",
                marks: [
                  { mark: "word", text: "Days Reading" },
                  { mark: "number", value: 140, display: "140d", unit: "days" },
                ],
              },
            ],
          },
        }}
      />,
    );
    expect(kitHtml).toContain("Harbor Signal");
    expect(kitHtml).toContain("Lopsided Side");
    expect(kitHtml).toContain(">0%<");
    expect(kitHtml).not.toContain("140%");
    expect(kitHtml).toContain("Days Reading");
    expect(kitHtml).toContain(">140d<");
    expect(kitHtml).toContain("—");
  });

  it("sanitizes out-of-range percent marks while keeping real 0% in section payloads", () => {
    const payload = makeLivePayload();
    const zeroPayload = {
      ...payload,
      collections: [
        {
          ...payload.collections[0],
          members: undefined,
          sections: [
            {
              ...payload.collections[0].sections[0],
              body: {
                items: [
                  {
                    id: "row-real-zero",
                    route: { kind: "market", id: 7104, slug: null },
                    provenance: { market_id: 7104 },
                    marks: [
                      { mark: "word", text: "True Zero Line", width: "flex" },
                      { mark: "number", value: 0, display: "0%", unit: "%" },
                    ],
                  },
                  {
                    id: "row-negative-pct",
                    route: { kind: "market", id: 7105, slug: null },
                    provenance: { market_id: 7105 },
                    marks: [
                      { mark: "word", text: "Negative Reading", width: "flex" },
                      { mark: "number", value: -5, display: "-5%", unit: "%" },
                    ],
                  },
                ],
              },
            },
          ],
        },
      ],
    };
    const parsed = parseLiveSetsEnvelope(zeroPayload);
    expect(parsed.collections[0].members).toEqual([
      { id: 7104, name: "True Zero Line", href: "/futures/7104", priceLabel: "0%" },
      { id: 7105, name: "Negative Reading", href: "/futures/7105", priceLabel: "—" },
    ]);
  });

  it("distinguishes empty/not_available/stale from unavailable (503) in live-sets envelope", () => {
    for (const status of ["empty", "not_available", "stale"] as const) {
      const parsed = parseLiveSetsEnvelope({
        kit_page_version: 1,
        status,
        refilled_at: null,
        count: 0,
        collections: [],
      });
      expect(parsed.status).toBe(status);
      expect(parsed.collections).toEqual([]);
    }

    expect(() =>
      parseLiveSetsEnvelope({
        kit_page_version: 1,
        status: "unavailable",
        refilled_at: null,
        count: 0,
        collections: [],
      }),
    ).toThrow(/Couldn't load/);
  });

  it("renders a kept kind collection at /containers/[slug] with title, members, and no zero for missing prices", async () => {
    const payload = makeLivePayload();
    global.fetch = jest.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith("/api/containers/live-sets")) {
        return {
          ok: true,
          status: 200,
          json: async () => payload,
        } as Response;
      }
      return {
        ok: false,
        status: 404,
        json: async () => ({ detail: "Not found" }),
      } as Response;
    }) as unknown as typeof fetch;

    const initialLive = await fetchLiveKeptCollection("release-delays");
    expect(initialLive).not.toBeNull();
    expect(initialLive?.title).toBe("Release Delays");

    const ssrHtml = renderToStaticMarkup(
      <CollectionHub slug="release-delays" initialLiveCollection={initialLive} />,
    );
    expect(ssrHtml).toContain("Release Delays");
    expect(ssrHtml).toContain("Will Comet Project be delayed past June?");
    expect(ssrHtml).toContain("Will Harbor Signal ship late?");
    expect(ssrHtml).toContain("Will Beacon Quest be pushed back?");
    expect(ssrHtml).toContain("44%");
    expect(ssrHtml).not.toContain(">0%<");
    expect(ssrHtml).not.toContain(">0<");
    expect(ssrHtml).not.toContain("Nothing on this list right now.");
    expect(ssrHtml).toContain('href="/futures/7101"');
    expect(ssrHtml).toContain('href="/futures/7102"');
    expect(ssrHtml).toContain('href="/futures/7103"');

    // Client mount fallback when SSR did not preload initialLiveCollection
    const host = document.createElement("div");
    const root: Root = createRoot(host);
    await act(async () => {
      root.render(<CollectionHub slug="release-delays" initialHub={null} />);
    });
    const h = host as unknown as FakeEl;
    await until(
      () => findAll(h, (el) => el["data-testid"] === "live-collection-view").length === 1,
      "client CollectionHub loads kept kind from live-sets",
    );
    expect(h.textContent).toContain("Release Delays");
    expect(h.textContent).toContain("Will Comet Project be delayed past June?");
    expect(h.textContent).not.toContain("0%");

    // Layout metadata picks up the live kept collection title and omits noindex
    const meta = await generateMetadata({ params: { slug: "release-delays" } });
    expect(meta.title).toBe("Release Delays");
    expect(meta.robots).toBeUndefined();

    await act(async () => root.unmount());
  });

  it("shows Retry instead of faking empty when /api/containers/live-sets returns 503", async () => {
    global.fetch = jest.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith("/api/containers/live-sets")) {
        return {
          ok: false,
          status: 503,
          json: async () => ({ status: "unavailable" }),
        } as Response;
      }
      return {
        ok: false,
        status: 404,
        json: async () => ({ detail: "Not found" }),
      } as Response;
    }) as unknown as typeof fetch;

    const host = document.createElement("div");
    const root: Root = createRoot(host);
    await act(async () => {
      root.render(<CollectionHub slug="release-delays" initialHub={null} />);
    });
    const h = host as unknown as FakeEl;
    await until(
      () => findAll(h, (el) => el.tagName === "BUTTON" && (el.textContent ?? "").includes("Try again")).length === 1,
      "Retry button on live-sets 503",
    );
    expect(h.textContent).toContain("Couldn't load this collection. Please try again.");
    expect(h.textContent).not.toContain("Nothing on this list right now.");
    await act(async () => root.unmount());
  });

  it("picks the unit:'%' mark (ignoring leading days or one_in_n marks) across items, rows, and series", () => {
    const parsed = parseLiveSetsEnvelope({
      kit_page_version: 1,
      status: "live",
      refilled_at: "2025-11-15T00:30:00+00:00",
      count: 1,
      collections: [
        {
          slug: "release-delays",
          title: "Release Delays",
          subtitle: "Dates shifting across entertainment and launches.",
          kind: "release_delay",
          sections: [
            {
              id: "sec-items",
              spec_version: "1",
              pattern: "compact_list",
              body: {
                items: [
                  {
                    id: "item-with-days",
                    route: { kind: "market", id: 8101, slug: null },
                    provenance: { market_id: 8101 },
                    marks: [
                      { mark: "word", text: "Harbor Cut", width: "flex" },
                      { mark: "number", value: 10, display: "10d", unit: "days" },
                      { mark: "number", value: 35, display: "35%", unit: "%" },
                    ],
                  },
                  {
                    id: "item-only-days",
                    route: { kind: "market", id: 8102, slug: null },
                    provenance: { market_id: 8102 },
                    marks: [
                      { mark: "word", text: "Missing Percent", width: "flex" },
                      { mark: "number", value: 15, display: "15d", unit: "days" },
                    ],
                  },
                ],
              },
            },
            {
              id: "sec-rows",
              spec_version: "1",
              pattern: "ranked_table",
              body: {
                rows: [
                  {
                    id: "row-with-one-in-n",
                    leading: [{ mark: "word", text: "North Star Prize" }],
                    cells: [
                      {
                        provenance: { market_id: 8103 },
                        marks: [
                          { mark: "number", value: 9, display: "1 in 9", unit: "one_in_n" },
                          { mark: "number", value: 11, display: "11%", unit: "%" },
                        ],
                      },
                    ],
                  },
                ],
              },
            },
            {
              id: "sec-series",
              spec_version: "1",
              pattern: "timeline",
              body: {
                series: [
                  {
                    id: "series-with-one-in-n",
                    leading: [{ mark: "word", text: "Cedar Festival Award" }],
                    marks: [
                      {
                        mark: "word",
                        text: "dot",
                        provenance: { market_id: 8104 },
                      },
                      { mark: "number", value: 12, display: "1 in 12", unit: "one_in_n" },
                      { mark: "number", value: 8, display: "8%", unit: "%" },
                    ],
                  },
                ],
              },
            },
          ],
        },
      ],
    });

    expect(parsed.collections[0].members).toEqual([
      { id: 8101, name: "Harbor Cut", href: "/futures/8101", priceLabel: "35%" },
      { id: 8102, name: "Missing Percent", href: "/futures/8102", priceLabel: "—" },
      { id: 8103, name: "North Star Prize", href: "/futures/8103", priceLabel: "11%" },
      { id: 8104, name: "Cedar Festival Award", href: "/futures/8104", priceLabel: "8%" },
    ]);
  });

  it("renders six-member live collection on both SSR and client reads when opened by normalized kind alias slug", async () => {
    const aliasMembers = [
      { id: 9201, name: "Harbor Role A", probability: 0.42 },
      { id: 9202, name: "Cedar Role B", probability: 0.31 },
      { id: 9203, name: "Pine Role C", probability: 0.19 },
      { id: 9204, name: "Maple Role D", probability: 0.08 },
      { id: 9205, name: "Brook Role E", probability: 0 },
      { id: 9206, name: "Ridge Role F", probability: null },
    ];
    const castingPayload = {
      kit_page_version: 1,
      status: "live",
      refilled_at: "2025-11-15T00:30:00+00:00",
      count: 1,
      collections: [
        {
          kit_page_version: 1,
          state: "live",
          kind: "question_kind",
          question_kind: "casting",
          slug: "casting-outlook",
          title: "Casting",
          kicker: "ENTERTAINMENT",
          caption: "6 open roles in active rumors",
          market_count: 6,
          section_count: 1,
          variants: ["plain_bar_stack"],
          covered_market_ids: aliasMembers.map((m) => m.id),
          members: aliasMembers,
          sections: [
            {
              kit_version: 1,
              id: "sec-casting-alias",
              layout: "stack",
              variant: "plain_bar_stack",
              common_headline: "Frontrunners",
              body: {
                items: aliasMembers.slice(0, 2).map((m) => ({
                  id: `row-${m.id}`,
                  route: { kind: "market", id: m.id, slug: null },
                  provenance: { market_id: m.id },
                  marks: [
                    { mark: "word", text: m.name, width: "flex" },
                    {
                      mark: "number",
                      value: typeof m.probability === "number" ? Math.round(m.probability * 100) : null,
                      display: typeof m.probability === "number" ? `${Math.round(m.probability * 100)}%` : "—",
                      unit: "%",
                    },
                  ],
                })),
              },
            },
          ],
        },
      ],
    };

    const parsedAlias = parseLiveSetsEnvelope(castingPayload);
    const ssrMatch = findLiveKeptCollectionBySlug(parsedAlias.collections, "casting");
    expect(ssrMatch?.slug).toBe("casting-outlook");
    expect(liveCollectionMatchesSlug(ssrMatch!, "casting")).toBe(true);

    // Prevent SSR mount from triggering immediate background network wipe of initialLiveCollection.
    global.fetch = jest.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith("/api/containers/live-sets")) {
        return {
          ok: true,
          status: 200,
          json: async () => castingPayload,
        } as Response;
      }
      return {
        ok: false,
        status: 404,
        json: async () => ({ detail: "Not found" }),
      } as Response;
    }) as unknown as typeof fetch;

    // 1. Initial SSR seed on alias URL ("casting" != "casting-outlook")
    const ssrHost = document.createElement("div");
    const ssrRoot: Root = createRoot(ssrHost);
    await act(async () => {
      ssrRoot.render(<CollectionHub slug="casting" initialHub={null} initialLiveCollection={ssrMatch} />);
    });
    const ssrEl = ssrHost as unknown as FakeEl;
    expect(ssrEl.textContent).toContain("Casting");
    expect(ssrEl.textContent).toContain("6 open roles in active rumors");
    expect(ssrEl.textContent).not.toContain("Nothing on this list right now.");
    for (const m of aliasMembers) {
      expect(findAll(ssrEl, (el) => el["href"] === `/futures/${m.id}`).length).toBeGreaterThanOrEqual(1);
    }
    await act(async () => ssrRoot.unmount());

    // 2. Client-only load on alias URL (no initialLiveCollection, legacy container 404 -> live-sets 200)
    const clientHost = document.createElement("div");
    const clientRoot: Root = createRoot(clientHost);
    await act(async () => {
      clientRoot.render(<CollectionHub slug="casting" initialHub={null} />);
    });
    const clientEl = clientHost as unknown as FakeEl;
    await until(
      () => findAll(clientEl, (el) => el["data-testid"] === "live-collection-members").length === 1,
      "Alias client live collection members",
    );
    expect(clientEl.textContent).toContain("Casting");
    expect(clientEl.textContent).toContain("6 open roles in active rumors");
    for (const m of aliasMembers) {
      expect(findAll(clientEl, (el) => el["href"] === `/futures/${m.id}`).length).toBeGreaterThanOrEqual(1);
    }
    await act(async () => clientRoot.unmount());
  });
});
