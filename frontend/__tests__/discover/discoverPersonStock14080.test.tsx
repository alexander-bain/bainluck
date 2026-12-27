import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import DiscoverCard from "@/components/DiscoverCard";
import { resolveDiscoverFuturesVisual } from "@/lib/discover/discoverEntityVisual";
import type { FeedBundleData, FeedFuturesData, FeedItem } from "@/lib/types";

jest.mock("next/navigation", () => ({
  useRouter: () => ({ push: jest.fn(), prefetch: jest.fn() }),
}));

const stock = "https://images.pexels.com/photos/901234567/pexels-photo-901234567.jpeg";
const portrait = "https://example.invalid/mira-vale.svg";
const title = "How many Mira Vale appearances will be reported?";

function market(name: string, image: string | null, id = 2): FeedItem {
  const data: FeedFuturesData = {
    id, name, status: "open", sport: null, sport_name: "Entertainment",
    llm_sport_category: "entertainment", source: "kalshi", source_count: 1,
    market_tier: null, resolution_date: null, canonical_market_key: null,
    top_outcomes: [{ id, name: "Yes", probability: id === 2 ? 0.62 : 0.38, movement: null, rank: 1 }],
    outcome_count: 2,
    image_url: image,
    image_presentation: image === portrait ? "portrait" : "photo",
  };
  return { type: "futures", score: 80, reason: "", headline: "", data };
}

function render(item: FeedItem) {
  return renderToStaticMarkup(
    <DiscoverCard groupedItem={{ type: "single", item }} positionIndex={0} />,
  );
}

function bundle(kind: "comparison" | "theme", image?: string | null): FeedItem {
  const data: FeedBundleData = {
    id: `${kind}:appearances:2-3`, kind, title: "Mira Vale", shared_question: title,
    item_count: 2, member_ids: [2, 3],
    items: [market("Second appearance?", stock), market("Third appearance?", null, 3)],
    image_url: image,
    image_presentation: image ? "portrait" : null,
  };
  return { type: "bundle", score: 80, reason: "", headline: "", data };
}

describe.each(["theme", "comparison"] as const)("%s bundle", (kind) => {
  it("respects a withheld banner even with a cached stock image on the lead member", () => {
    const html = render(bundle(kind, null));
    expect(html).toContain("Mira Vale");
    expect(html).not.toContain("bundle-hero-banner");
    expect(html).not.toContain("pexels.com");
  });

  it("shows an explicit portrait and only borrows member art for legacy payloads", () => {
    const html = render(bundle(kind, portrait));
    expect(html).toContain("bundle-hero-banner");
    expect(html).toContain(portrait);
    expect(html).not.toContain("pexels.com");
    const legacy = bundle(kind);
    expect(render(legacy)).not.toContain("pexels.com");
    Object.assign(legacy.data, { title: "Concerts", shared_question: "How many concerts are planned?" });
    expect(render(legacy)).toContain(stock);
  });
});

it.each(["Jr.", "Sr.", "II", "III", "IV"])("protects a counted name ending in %s on a cached card (comma and non-comma)", (suffix) => {
  for (const sep of [" ", ", "]) {
    const label = `Mira Vale${sep}${suffix}`;
    const item = market(`How many ${label} appearances will be reported?`, stock);
    const visual = resolveDiscoverFuturesVisual(item.data as FeedFuturesData);
    expect(visual.imageUrl).toBeNull();
    expect(visual.monogram).toMatchObject({ kind: "person", label, initials: "MV" });
    const html = render(item);
    expect(html).toContain("futures-hero-monogram");
    expect(html).toContain(">MV<");
    expect(html).not.toContain("pexels.com");
  }
});

it("keeps a served portrait and honors a person monogram on a rewritten title", () => {
  expect(render(market(title, portrait))).toContain(portrait);
  const item = market("Another appearance?", stock);
  Object.assign(item.data, { image_monogram: { kind: "person", label: "Mira Vale", initials: "MV" } });
  expect(render(item)).not.toContain("pexels.com");
});
