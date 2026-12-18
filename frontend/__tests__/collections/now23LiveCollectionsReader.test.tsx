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
  formatLiveMemberPrice,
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
    refilled_at: "2026-12-18T00:30:00+00:00",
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
                    { mark: "number", value: 0, display: "0%", unit: "%" },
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

  it("never formats missing, null, or unpriced member prices as 0 or 0%", () => {
    expect(formatLiveMemberPrice({ probability: null })).toBe("—");
    expect(formatLiveMemberPrice({ probability: undefined })).toBe("—");
    expect(formatLiveMemberPrice({ probability: 0, rendered_percent: null })).toBe("—");
    expect(formatLiveMemberPrice({ outcomes: [{ name: "Yes", current_probability: null }] })).toBe("—");
    expect(formatLiveMemberPrice({ probability: 0.44 })).toBe("44%");

    // Direct KitCardRenderer guard on null numeric value
    const kitHtml = renderToStaticMarkup(
      <KitCardRenderer
        spec={{
          kit_version: 1,
          id: "direct-null-price",
          layout: "stack",
          variant: null,
          refusal_reason: null,
          body: {
            items: [
              {
                id: "item-1",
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
            ],
          },
        }}
      />,
    );
    expect(kitHtml).toContain("Harbor Signal");
    expect(kitHtml).not.toContain(">0%<");
    expect(kitHtml).not.toContain(">0<");
    expect(kitHtml).toContain("—");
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
});
