/** @jest-environment jsdom */
/**
 * #14341 — NFL week collections render week navigation immediately from server-prefetched
 * initialNavigation so first paint holds still instead of jumping 94 pt after hydration.
 */

import React from "react";
import { createRoot, type Root } from "react-dom/client";
import { act } from "react-dom/test-utils";

jest.mock("@/lib/api", () => ({ API_URL: "http://fixture.invalid" }));
jest.mock("next/link", () => ({
  __esModule: true,
  default: ({ href, children, ...props }: { href: string; children: React.ReactNode }) => (
    <a href={href} {...props}>
      {children}
    </a>
  ),
}));
jest.mock("@/components/collections/CollectionMemberCard", () => ({
  CollectionMemberCard: ({ member }: { member: { href: string; key: string } }) => (
    <a href={member.href}>{member.key}</a>
  ),
}));

import CollectionHub from "@/components/collections/CollectionHub";
import { forgetAcceptedCollections, parseCollection } from "@/lib/collections";
import { nflHub } from "./fixtures";

describe("#14341 server-prefetched week navigation holds collection top still", () => {
  let element: HTMLDivElement;
  let root: Root;

  beforeEach(() => {
    (globalThis as unknown as { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
    forgetAcceptedCollections();
    sessionStorage.clear();
    element = document.createElement("div");
    document.body.append(element);
    root = createRoot(element);
  });

  afterEach(() => {
    act(() => root.unmount());
    element.remove();
    jest.restoreAllMocks();
    forgetAcceptedCollections();
  });

  it("renders initialNavigation links immediately on first mount without firing an initial week-navigation fetch", async () => {
    const slug = "nfl-2026-week-15";
    const body = {
      ...nflHub(),
      slug,
      container: { ...nflHub().container, slug },
      edition: { kind: "nfl_week", league: "nfl", season: 2026, stage: "Regular Season", week: 15 },
    };
    const initialHub = parseCollection(body, slug);
    const initialNavigation = {
      slug,
      state: "available" as const,
      previous: {
    href: "/collections/nfl-2026-week-14",
        slug: "nfl-2026-week-14",
        label: "NFL 2026 · Week 14",
        edition: { kind: "nfl_week" as const, league: "nfl", season: 2026, stage: "Regular Season", week: 14 },
        destination: {
          kind: "container" as const,
      href: "/collections/nfl-2026-week-14",
        slug: "nfl-2026-week-14",
          web: "/collections/nfl-2026-week-14",
          api: "/api/containers/nfl-2026-week-14",
        },
      },
      next: null,
    };

    const fetchMock = jest.fn(async () => ({
      ok: true,
      status: 200,
      json: async () => initialNavigation,
    }));
    global.fetch = fetchMock as unknown as typeof fetch;

    await act(async () => {
      root.render(<CollectionHub slug={slug} initialHub={initialHub} initialNavigation={initialNavigation} />);
    });

    const hub = element.querySelector(`[data-collection-hub="${slug}"]`);
    expect(hub?.className).toContain("min-h-[85vh]");
    const nav = element.querySelector('nav[aria-label="Available NFL weeks"]');
    expect(nav).not.toBeNull();
    expect(nav?.textContent).toContain("NFL 2026 · Week 14");
    expect(element.querySelector("[data-week-links-reserved]")).toBeNull();
    expect(fetchMock).not.toHaveBeenCalled();

    // A later focus refresh re-queries week-navigation while reserving the held links.
    await act(async () => {
      window.dispatchEvent(new Event("focus"));
    });
    expect(fetchMock).toHaveBeenCalled();
  });

  it("reserves viewport height on CollectionHub even for short loaded collections (#14341)", async () => {
    const slug = "nfl-2026-week-15";
    const initialHub = parseCollection(
      {
        ...nflHub(),
        slug,
        members: [],
        sections: [],
        container: { ...nflHub().container, slug, members: [], sections: [] },
        edition: { kind: "nfl_week", league: "nfl", season: 2026, stage: "Regular Season", week: 15 },
      },
      slug,
    );
    global.fetch = jest.fn(async () => ({ ok: true, status: 200, json: async () => ({}) })) as unknown as typeof fetch;

    await act(async () => {
      root.render(<CollectionHub slug={slug} initialHub={initialHub} initialNavigation={null} />);
    });

    const hub = element.querySelector(`[data-collection-hub="${slug}"]`);
    expect(hub).not.toBeNull();
    expect(hub?.className).toContain("min-h-[85vh]");
  });
});
