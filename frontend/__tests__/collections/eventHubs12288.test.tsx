import "../helpers/minimalDom";
import React, { act } from "react";
import { createRoot } from "react-dom/client";
import { renderToStaticMarkup } from "react-dom/server";
import CollectionHub from "@/components/collections/CollectionHub";
import DiscoverCollectionCard from "@/components/discover/DiscoverCollectionCard";
import { admitCollection, admitSearchCollection, typeaheadWithCollections } from "@/lib/discover/collectionFeed";
import {
  acceptedCollection, fetchCollection, forgetAcceptedCollections, parseCollection, reconcileCollectionContext,
} from "@/lib/collections";
import { fetchLiveKeptCollection } from "@/lib/liveCollections";
import type { FeedCollectionData, FeedItem } from "@/lib/types";

jest.mock("next/link", () => function MockLink({ href, children, ...rest }: React.AnchorHTMLAttributes<HTMLAnchorElement>) {
  return React.createElement("a", { href, ...rest }, children);
});
jest.mock("next/navigation", () => ({ useRouter: () => ({ push: jest.fn(), prefetch: jest.fn() }) }));
jest.mock("@/components/Analytics", () => ({ useAnalyticsContext: () => ({ track: jest.fn() }) }));
jest.mock("@/lib/analytics", () => ({ trackEvent: jest.fn() }));

const slug = "event-0123456789abcdef0123";
const href = `/containers/${slug}`;
const destination = { kind: "container", slug, web: href, api: `/api${href}` };
const summary = {
  type: "collection", id: 98, slug, edition: { kind: "event_hub" }, name: "Final rounds",
  state: "published", revision: 9, game_count: 0, question_count: 2, destination,
} satisfies FeedCollectionData;
function card(data: FeedCollectionData): FeedItem {
  return { type: "collection", data, score: 1, reason: "", headline: null };
}

const members = [
  { id: 71, name: "Winner · East", probability: 0.63, rendered_percent: 63 },
  { id: 72, name: "Semifinal · West", probability: 0.54, rendered_percent: 54 },
];
const page = {
  state: "published", kind: "event_hub", slug, revision: 9, title: summary.name,
  kit_page_version: 1, kicker: "Event", caption: "2 open markets",
  market_count: members.length, covered_market_ids: members.map((m) => m.id), members,
  sections: members.map((m, index) => ({
    id: `section-${m.id}`, kit_version: 1, layout: "stack", kicker: index ? "Related" : "Featured market",
    common_headline: index ? "Related markets" : "Overall result",
    body: { items: [{ id: String(m.id), route: { kind: "market", id: m.id }, marks: [
      { mark: "word", text: m.name },
      { mark: "number", value: m.rendered_percent, display: `${m.rendered_percent}%`, unit: "%" },
    ] }] },
  })),
};

afterEach(() => {
  jest.restoreAllMocks();
  forgetAcceptedCollections();
});

it("opens the same published page from Discover, Search and typeahead", () => {
  const entry = admitCollection(card(summary));
  expect(entry).toEqual({ slug, name: summary.name, href, subtitle: "2 markets" });
  expect(renderToStaticMarkup(<DiscoverCollectionCard entry={entry!} />)).toContain(`href="${href}"`);
  expect(admitSearchCollection(summary)).toEqual(entry);
  expect(typeaheadWithCollections([], [summary])).toEqual([{ type: "hub", text: summary.name, href }]);
});

it("refuses malformed, empty, unpublished or mismatched summaries on all three surfaces", () => {
  const badSlug = slug.slice(0, -1);
  for (const patch of [
    { slug: badSlug, destination: { ...destination, slug: badSlug, web: `/containers/${badSlug}`, api: `/api/containers/${badSlug}` } },
    { edition: null }, { revision: 0 }, { id: -1 }, { state: "preview" },
    { game_count: 1 }, { question_count: 0, has_members: true },
    { destination: { ...destination, web: `/collections/${slug}` } },
    { destination: { ...destination, api: "/api/containers/other" } },
  ]) {
    const bad = { ...summary, ...patch };
    expect(admitCollection(card(bad))).toBeNull();
    expect(admitSearchCollection(bad)).toBeNull();
    expect(typeaheadWithCollections([], [bad])).toEqual([]);
  }
});

it("renders the ordered Kit and every canonical market link on first paint", () => {
  const initialHub = parseCollection(page, slug);
  const html = renderToStaticMarkup(<CollectionHub slug={slug} initialHub={initialHub} />);
  expect(html.split(summary.name)).toHaveLength(2);
  expect(html).toContain("Overall result");
  expect(html.indexOf("Related markets")).toBeGreaterThan(html.indexOf("Overall result"));
  expect(html).not.toContain("Standard card fallback");
  for (const member of members) {
    expect(html).toContain(`href="/futures/${member.id}"`);
    expect(html).toContain(`${member.rendered_percent}%`);
  }
  const context = { slug, memberKey: "market:72", offset: 12, expanded: [] };
  expect(reconcileCollectionContext(context, initialHub)).toEqual(context);
});

it("rejects previews, wrong destinations, partial coverage and missing prices", () => {
  expect(parseCollection({ ...page, state: "preview" }, slug).eventKit).toBeUndefined();
  for (const patch of [
    { slug: `machinery-${slug}` }, { kind: "other" }, { revision: null }, { kit_page_version: 2 },
    { sections: [] }, { members: [] }, { covered_market_ids: [71, 73] },
    { members: [members[0], members[0]] },
    { members: [{ ...members[0], probability: null }, members[1]] },
    { members: [{ ...members[0], href: "/futures/99" }, members[1]] },
  ]) expect(() => parseCollection({ ...page, ...patch }, slug)).toThrow();
});

it("accepts a direct server 404 without retrying during hydration", async () => {
  const fetcher = jest.spyOn(global, "fetch").mockResolvedValue({ ok: false, status: 404 } as Response);
  const initialHub = await fetchCollection(slug);
  const host = document.createElement("div");
  const root = createRoot(host);
  try {
    await act(async () => root.render(<CollectionHub slug={slug} initialHub={initialHub} />));
    expect(host.textContent).toContain("Back to Discover");
    expect(fetcher).toHaveBeenCalledTimes(1);
  } finally {
    await act(async () => root.unmount());
  }
});

it("refreshes the direct page, then removes it on withdrawal without legacy reads or cached links", async () => {
  Object.assign(window, { setTimeout, clearTimeout, setInterval, clearInterval });
  const listeners = jest.spyOn(window, "addEventListener");
  const fetcher = jest.spyOn(global, "fetch")
    .mockResolvedValueOnce({ ok: true, status: 200, json: async () => page } as Response)
    .mockResolvedValueOnce({ ok: false, status: 404 } as Response);
  const host = document.createElement("div");
  const root = createRoot(host);
  try {
    await act(async () => root.render(<CollectionHub slug={slug} />));
    expect(host.textContent).toContain(summary.name);
    const focus = listeners.mock.calls.find(([type]) => type === "focus")?.[1];
    if (typeof focus !== "function") throw new Error("Missing focus refresh");
    await act(async () => { focus(new Event("focus")); });
    expect(host.textContent).toContain("Back to Discover");
    expect(host.textContent).not.toContain(summary.name);
    expect(acceptedCollection(slug)).toBeNull();
    expect(await fetchLiveKeptCollection(slug)).toBeNull();
    await expect(fetchCollection(`machinery-${slug}`)).rejects.toThrow();
    expect(fetcher).toHaveBeenCalledTimes(2);
    for (const [url, options] of fetcher.mock.calls) {
      expect(String(url).endsWith(destination.api)).toBe(true);
      expect(options?.headers).toBeUndefined();
    }
  } finally {
    await act(async () => root.unmount());
  }
});
