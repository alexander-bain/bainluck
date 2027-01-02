/**
 * #9878, #16965: from what the server sends to what a reader sees on Discover's movement cards and in
 * the collections behind them. The file is written by the server's own test
 * (`backend/tests/test_movement_cards_words.py`), so the two sides cannot drift apart. All names
 * and numbers are made up.
 */
import { readFileSync } from "fs";
import { join } from "path";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";

jest.mock("next/link", () => {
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
import { MachineryDiscoverCard } from "@/components/collections/MachinerySectionRenderer";
import { RoundupCard } from "@/components/discover/roundup/RoundupCard";
import { forgetAcceptedCollections, parseCollection } from "@/lib/collections";
import { patchMachineryVisualBlock } from "@/lib/machineryVisualBlockPatch";
import type { FeedBundleData, FeedItem, FeedRoundupContract, FeedRoundupRow } from "@/lib/types";

type Row = FeedRoundupRow & {
  name: string;
  market_id: number;
  rendered_percent: number;
  delta_label: string;
  destination: { web: string };
};
interface Served {
  feed_item: {
    data: Omit<FeedBundleData, "roundup"> & { roundup: Omit<FeedRoundupContract, "rows"> & { rows: Row[] } };
  };
  container: {
    slug: string;
    sections: { members: { id: number }[]; visual_block: { items: Record<string, unknown>[] } }[];
  };
}
const SERVED = JSON.parse(
  readFileSync(join(__dirname, "../../../backend/tests/fixtures/movement_cards_9878.json"), "utf8"),
) as { biggest_movers: Served; long_shots: Served };

/** The text of some markup, with one space where a reader sees a gap. */
const said = (html: string) =>
  html
    .replace(/<[^>]+>/g, " ")
    .replace(/&lt;/g, "<")
    .replace(/&gt;/g, ">")
    .replace(/&#x27;/g, "'")
    .replace(/\s+/g, " ")
    .replace(/(\d) %/g, "$1%")
    .trim();

const discoverCard = ({ feed_item: { data } }: Served) => {
  const html = renderToStaticMarkup(
    <RoundupCard
      title={data.title}
      bundleId={data.id}
      items={data.items}
      contract={data.roundup}
      collectionRef={data.collection_ref as React.ComponentProps<typeof RoundupCard>["collectionRef"]}
    />,
  );
  // The component draws nothing for a payload that it does not understand.
  expect(said(html)).toContain(data.title);
  return html;
};

const rowsOf = (html: string) => html.split('data-testid="leader-bar-row"').slice(1).map((part) => said(`<i ${part}`));

const collection = ({ container }: Served) => {
  forgetAcceptedCollections();
  const hub = parseCollection(container, container.slug);
  return { hub, html: renderToStaticMarkup(<CollectionHub slug={container.slug} initialHub={hub} />) };
};

describe("Biggest movers", () => {
  const movers = SERVED.biggest_movers;
  const rows = movers.feed_item.data.roundup.rows;

  it("says whose chance moved, where it is now, and from what since when", () => {
    const shown = rowsOf(discoverCard(movers));
    expect(rows).toHaveLength(5);
    expect(shown).toHaveLength(rows.length);
    rows.forEach((row, place) => {
      expect(shown[place]).toContain(`${row.label} ${row.rendered_percent}% ${row.delta_label}`);
    });
    expect(shown[0]).toContain("Harbor Seals: 2026 Pell Cup Winner 64% Up from 30% a week ago");
    expect(shown[1]).toContain("Down from 71% a week ago");
  });

  it("numbers no row: the largest move is not first in any race", () => {
    const html = discoverCard(movers);
    expect(html).not.toContain("leader-bar-rank");
    expect(said(html)).not.toMatch(/#\d/);
  });

  it("never prints 0% or 100% for an open chance, on the card or in the collection", () => {
    // The server rounds them to whole numbers, and sends the chance beside each.
    const near = structuredClone(movers);
    const [rare, sure] = [
      { rendered_percent: 0, probability: 0.004, delta_label: "Down from 20% a week ago" },
      { rendered_percent: 100, probability: 0.997, delta_label: "Up from 71% a week ago" },
    ];
    const served = [near.feed_item.data.roundup.machinery_card!.rows, near.container.sections[0].visual_block.items];
    for (const list of served) {
      Object.assign(list[0], rare);
      Object.assign(list[1], sure);
    }
    for (const html of [discoverCard(near), collection(near).html]) {
      const shown = rowsOf(html);
      expect(shown[0]).toContain(`${rows[0].label} <1% ${rare.delta_label}`);
      expect(shown[1]).toContain(`${rows[1].label} >99% ${sure.delta_label}`);
    }
  });

  it("is one link to its collection, with no other link inside", () => {
    const { machinery_card } = movers.feed_item.data.roundup;
    const html = renderToStaticMarkup(<MachineryDiscoverCard card={machinery_card!} />);
    expect(html.match(/<a /g)).toHaveLength(1);
    expect(html).toContain("/biggest-movers-this-week");
  });

  it("opens a collection that has every mover, each with its own market behind it", () => {
    const { hub, html } = collection(movers);
    expect(hub.note).toBeNull();
    expect(hub.members.map((member) => member.id)).toEqual(rows.map((row) => row.market_id));
    const shown = rowsOf(html);
    rows.forEach((row, place) => {
      expect(shown[place]).toContain(`${row.label} ${row.rendered_percent}% ${row.delta_label}`);
      expect(html).toContain(`<a href="${row.destination.web}" data-testid="leader-bar-row"`);
    });
    expect(html).not.toContain("leader-bar-rank");
  });

  it("keeps a row whole when a fresh price arrives: its percent and its move are one reading", () => {
    const block = collection(movers).hub.sections[0].visualBlock!;
    const [{ market_id: id }] = rows;
    const fresh = {
      type: "futures",
      data: { id, status: "open", top_outcomes: [{ id: 1, name: "Harbor Seals", probability: 0.2, rendered_percent: 20 }] },
    } as unknown as FeedItem;
    expect(patchMachineryVisualBlock(block, new Map([[`futures-${id}`, fresh]]))).toBe(block);
  });
});

describe("Long shots waking up", () => {
  const longShots = SERVED.long_shots;
  const rows = longShots.feed_item.data.roundup.rows;

  it("says how far each chance climbed and where it is now", () => {
    const html = said(discoverCard(longShots));
    expect(rows).toHaveLength(4);
    for (const row of rows) expect(html).toContain(`${row.rendered_percent}% ${row.label}`);
    expect(html).toContain("21% Will Cedar Bay open its pool by spring? · +14 pts");
  });

  it("opens a collection that has more of them than the card, each with its climb and its market", () => {
    const { hub, html } = collection(longShots);
    const listed = longShots.container.sections[0].visual_block.items as unknown as Row[];
    expect(hub.note).toBeNull();
    expect(listed).toHaveLength(6);
    expect(listed.slice(0, 4).map((row) => row.market_id)).toEqual(rows.map((row) => row.market_id));
    expect(hub.members.map((member) => member.id)).toEqual(listed.map((row) => row.market_id));
    const shown = rowsOf(html);
    expect(shown).toHaveLength(listed.length);
    listed.forEach((row, place) => {
      // Once: the card's own label ends in the climb too.
      expect(shown[place]).toContain(`${row.name} ${row.rendered_percent}% ${row.delta_label}`);
      expect(shown[place].match(/pts/g)).toHaveLength(1);
      expect(html).toContain(`<a href="${row.destination.web}" data-testid="leader-bar-row"`);
    });
  });
});
