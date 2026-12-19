import React from "react";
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
import {
  fetchCollection,
  forgetAcceptedCollections,
  parseCollection,
} from "@/lib/collections";

describe("#15454 unavailable collection state", () => {
  const realFetch = global.fetch;

  beforeEach(() => {
    forgetAcceptedCollections();
  });

  afterEach(() => {
    global.fetch = realFetch;
  });

  it("maps 404 to unavailable with 'Nothing on this list right now.'", async () => {
    global.fetch = jest.fn(async () => ({
      ok: false,
      status: 404,
      json: async () => ({ detail: "Not found" }),
    })) as unknown as typeof fetch;

    const hub = await fetchCollection("harbor-tonight-list");
    expect(hub.state).toBe("unavailable");
    expect(hub.note).toBe("Nothing on this list right now.");
  });

  it("renders 'Nothing on this list right now.' and a Back to Discover link when unavailable", () => {
    const unavailableHub = parseCollection(
      { slug: "harbor-tonight-list", state: "unavailable" },
      "harbor-tonight-list",
    );
    const html = renderToStaticMarkup(
      <CollectionHub slug="harbor-tonight-list" initialHub={unavailableHub} />,
    );

    expect(html).toContain("Nothing on this list right now.");
    expect(html).not.toContain("This collection isn&#x27;t available right now.");
    expect(html).not.toContain("This collection isn't available right now.");
    expect(html).toMatch(/<a[^>]*href="\/discover"[^>]*>Back to Discover<\/a>/);
  });

  it("keeps other non-published states on their own messages", () => {
    const emptyHub = parseCollection(
      {
        slug: "harbor-tonight-list",
        state: "empty",
        container: { slug: "harbor-tonight-list", name: "Harbor Tonight", kind: "roundup" },
        sections: [],
      },
      "harbor-tonight-list",
    );
    const html = renderToStaticMarkup(
      <CollectionHub slug="harbor-tonight-list" initialHub={emptyHub} />,
    );

    expect(html).toContain("There are no markets in this collection right now.");
    expect(html).not.toContain("Nothing on this list right now.");
  });
});
