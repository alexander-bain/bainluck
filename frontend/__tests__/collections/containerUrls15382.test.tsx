import React from "react";
import fs from "node:fs";
import path from "node:path";
import { renderToStaticMarkup } from "react-dom/server";

class MockRedirectError extends Error {
  readonly target: string;
  constructor(target: string) {
    super(`NEXT_REDIRECT:${target}`);
    this.target = target;
  }
}

class MockNotFoundError extends Error {
  constructor() {
    super("NEXT_NOT_FOUND");
  }
}

const mockUsePageTracking = jest.fn();

jest.mock("next/navigation", () => ({
  permanentRedirect: (target: string) => {
    throw new MockRedirectError(target);
  },
  notFound: () => {
    throw new MockNotFoundError();
  },
}));

jest.mock("@/hooks", () => ({
  usePageTracking: (opts: unknown) => mockUsePageTracking(opts),
  useScrollDepth: () => {},
  useEngagementTime: () => {},
}));

jest.mock("@/components/collections/CollectionHub", () => ({
  __esModule: true,
  default: ({ slug }: { slug: string }) => <div data-testid="mock-container-hub">{slug}</div>,
}));

import {
  collectionPath,
  containerPath,
  fetchCollection,
  parseCollection,
  publicContainerSlug,
} from "@/lib/collections";
import { isSharedSetLandingPath } from "@/lib/analytics/consentBanner";
import CollectionPage from "@/app/collections/[slug]/page";
import ContainerPage from "@/app/containers/[slug]/page";
import { generateMetadata } from "@/app/containers/[slug]/layout";
import CollectionPageClient from "@/app/containers/[slug]/CollectionPageClient";

const publishedRoundupPayload = (rawSlug: string) => ({
  slug: rawSlug,
  revision: 4,
  state: "published",
  container: {
    slug: rawSlug,
    name: "Harbor Championship Week",
    short_name: "Harbor Week",
    kind: "roundup",
  },
  member_count: 1,
  withheld_count: 0,
  sections: [
    {
      class: "match_winner",
      count: 1,
      members: [
        {
          id: 901,
          type: "market",
          destination: {
            kind: "market",
            id: 901,
            web: "/futures/901",
            api: "/api/futures/901",
          },
          card: {
            id: 901,
            name: "Harbor City vs Cedar Valley",
            status: "open",
            top_outcomes: [{ name: "Harbor City", probability: 0.62 }],
          },
        },
      ],
    },
  ],
  children: [
    {
      slug: "machinery-harbor-semis",
      name: "Harbor Semis",
      publication_state: "published",
      destination: {
        kind: "container",
        slug: "machinery-harbor-semis",
        api: "/api/containers/machinery-harbor-semis",
        web: "/collections/machinery-harbor-semis",
      },
    },
  ],
});

function captureRedirect(fn: () => unknown): string {
  try {
    fn();
  } catch (err) {
    if (err instanceof MockRedirectError) return err.target;
    throw err;
  }
  throw new Error("Expected permanentRedirect to throw");
}

describe("#15382 container addresses (/containers/<name> and permanent redirects)", () => {
  const originalFetch = global.fetch;

  beforeEach(() => {
    mockUsePageTracking.mockClear();
  });

  afterEach(() => {
    global.fetch = originalFetch;
  });

  it("strips machinery- and builds /containers/<name> without /collections/ or machinery", () => {
    expect(publicContainerSlug("machinery-nfl-week")).toBe("nfl-week");
    expect(publicContainerSlug("ai")).toBe("ai");
    expect(containerPath("machinery-nfl-week")).toBe("/containers/nfl-week");
    expect(collectionPath("machinery-nfl-week")).toBe("/containers/nfl-week");
    expect(containerPath("ai")).toBe("/containers/ai");
    expect(containerPath("machinery-nfl-week")).not.toContain("/collections/");
    expect(containerPath("machinery-nfl-week")).not.toContain("machinery");
    expect(containerPath("machinery-")).toBeNull();
  });

  it("permanently redirects old /collections/* addresses for public, preview, non-machinery, and unknown slugs without looping", () => {
    expect(captureRedirect(() => CollectionPage({ params: { slug: "machinery-nfl-week" } }))).toBe(
      "/containers/nfl-week",
    );
    expect(captureRedirect(() => CollectionPage({ params: { slug: "machinery-draft-preview" } }))).toBe(
      "/containers/draft-preview",
    );
    expect(captureRedirect(() => CollectionPage({ params: { slug: "ai" } }))).toBe(
      "/containers/ai",
    );
    expect(captureRedirect(() => CollectionPage({ params: { slug: "unknown-container-name" } }))).toBe(
      "/containers/unknown-container-name",
    );

    expect(() => CollectionPage({ params: { slug: "machinery-" } })).toThrow(MockNotFoundError);

    // The canonical unknown destination renders without issuing another redirect (no loop).
    expect(() => ContainerPage({ params: { slug: "unknown-container-name" } })).not.toThrow();
  });

  it("permanently redirects /containers/machinery-* to /containers/*", () => {
    expect(captureRedirect(() => ContainerPage({ params: { slug: "machinery-nfl-week" } }))).toBe(
      "/containers/nfl-week",
    );
  });

  it("resolves /containers/<name> via API fallback to machinery-<name> for public and preview containers, and returns unavailable for unknown", async () => {
    const requestedUrls: string[] = [];
    global.fetch = jest.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      requestedUrls.push(url);
      if (url.endsWith("/api/containers/machinery-harbor-week")) {
        return {
          ok: true,
          status: 200,
          json: async () => publishedRoundupPayload("machinery-harbor-week"),
        } as Response;
      }
      if (url.endsWith("/api/containers/machinery-draft-preview")) {
        return {
          ok: true,
          status: 200,
          json: async () => ({
            slug: "machinery-draft-preview",
            state: "unpublished",
          }),
        } as Response;
      }
      return {
        ok: false,
        status: 404,
        json: async () => ({}),
      } as Response;
    }) as typeof fetch;

    const publicHub = await fetchCollection("harbor-week");
    expect(publicHub.state).toBe("published");
    expect(publicHub.slug).toBe("harbor-week");
    expect(publicHub.children.map((c) => c.href)).toEqual(["/containers/harbor-semis"]);
    expect(requestedUrls.some((u) => u.endsWith("/api/containers/harbor-week"))).toBe(true);
    expect(requestedUrls.some((u) => u.endsWith("/api/containers/machinery-harbor-week"))).toBe(true);

    const previewHub = await fetchCollection("draft-preview");
    expect(previewHub.state).toBe("unpublished");
    expect(previewHub.slug).toBe("draft-preview");

    const unknownHub = await fetchCollection("does-not-exist");
    expect(unknownHub.state).toBe("unavailable");
    expect(unknownHub.slug).toBe("does-not-exist");
    expect(unknownHub.note).toBe("This collection isn't available right now.");

    const parsedFromCleanApi = parseCollection(publishedRoundupPayload("harbor-week"), "harbor-week");
    expect(parsedFromCleanApi.children[0].href).toBe("/containers/harbor-semis");
  });

  it("emits canonical, OG, and share-image metadata at /containers/<name> with no /collections/ or machinery", async () => {
    global.fetch = jest.fn(async () => ({
      ok: true,
      status: 200,
      json: async () => publishedRoundupPayload("machinery-harbor-week"),
    })) as unknown as typeof fetch;

    const meta = await generateMetadata({ params: { slug: "harbor-week" } });
    expect(meta.alternates?.canonical).toBe("/containers/harbor-week");
    expect(meta.openGraph?.url).toBe("/containers/harbor-week");
    const ogImages = Array.isArray(meta.openGraph?.images) ? meta.openGraph.images : [];
    const firstOgUrl = typeof ogImages[0] === "object" && ogImages[0] !== null && "url" in ogImages[0]
      ? String(ogImages[0].url)
      : "";
    expect(firstOgUrl).toBe("/containers/harbor-week/opengraph-image");
    const banner = String((meta.other as Record<string, unknown> | undefined)?.["apple-itunes-app"] ?? "");
    expect(banner).toContain("/containers/harbor-week");
    expect(banner).not.toContain("/collections/");
    expect(banner).not.toContain("machinery-");
  });

  it("configures permanent redirects in next.config.mjs and tracks analytics under /containers/<name>", () => {
    const nextConfigSrc = fs.readFileSync(path.join(process.cwd(), "next.config.mjs"), "utf8");
    expect(nextConfigSrc).toContain('source: "/collections/machinery-:slug([a-z0-9-]+)"');
    expect(nextConfigSrc).toContain('source: "/collections/:slug([a-z0-9-]+)"');
    expect(nextConfigSrc).toContain('source: "/containers/machinery-:slug([a-z0-9-]+)"');
    expect(nextConfigSrc).toContain('destination: "/containers/:slug"');

    renderToStaticMarkup(<CollectionPageClient slug="machinery-harbor-week" initialHub={null} />);
    expect(mockUsePageTracking).toHaveBeenCalledWith(
      expect.objectContaining({
        additionalParams: { page_path: "/containers/harbor-week" },
      }),
    );
    expect(isSharedSetLandingPath("/containers/harbor-week")).toBe(true);
  });
});
