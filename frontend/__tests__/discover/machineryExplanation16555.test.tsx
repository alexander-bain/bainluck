import { renderToStaticMarkup } from "react-dom/server";
import fixtures from "../../../contracts/machinery_explanations.json";
import CollectionHub from "@/components/collections/CollectionHub";
import { MachineryDiscoverCard } from "@/components/collections/MachinerySectionRenderer";
import { RoundupCard } from "@/components/discover/roundup/RoundupCard";
import { parseCollection } from "@/lib/collections";
import { formatProbabilityPercent } from "@/lib/probabilityDisplay";
import type { FeedItem, FeedRoundupContract } from "@/lib/types";

jest.mock("@/components/Analytics", () => ({ useAnalyticsContext: () => ({ track: () => {} }) }));

type Wire = typeof fixtures[number];
const now = Date.parse("2020-06-01T12:00:00Z");
const marker = "machinery-collection-explanation";
const original = process.env;

beforeEach(() => {
  process.env = { ...original, NEXT_PUBLIC_DISCOVER_COLLECTION_EXPLANATIONS: "true",
    NEXT_PUBLIC_CONTAINER_MACHINERY_SLICE1: "true" };
  jest.spyOn(Date, "now").mockReturnValue(now);
});
afterEach(() => {
  process.env = original;
  jest.restoreAllMocks();
});

function card({ feed: { data } }: Wire) {
  return renderToStaticMarkup(<MachineryDiscoverCard card={data.roundup.machinery_card} items={data.items} />);
}

function hub({ hub: raw }: Wire) {
  const parsed = parseCollection(raw, raw.slug);
  return renderToStaticMarkup(<CollectionHub slug={parsed.slug} initialHub={parsed} />);
}

function roundup({ feed: { data } }: Wire) {
  return renderToStaticMarkup(<RoundupCard previewOnly title={data.title}
    contract={data.roundup as unknown as FeedRoundupContract} collectionRef={null}
    items={data.items as unknown as FeedItem[]} bundleId={data.id} nowMs={now} />);
}

test.each(fixtures)("server wire, both readers and expiry for $hub.slug", wire => {
  const text = wire.hub.machinery_explanation.commentary;
  expect(text).not.toMatch(/[\d%]|points?|kalshi|polymarket/i);
  expect(text.match(/\./g)).toHaveLength(2);
  for (const render of [card, hub, roundup]) {
    const html = render(wire);
    expect(html).toContain(text);
    for (const quote of wire.feed.data.items[0].data.top_outcomes) {
      const printed = formatProbabilityPercent(quote.probability);
      expect(html).toContain(printed.replace(/</g, "&lt;").replace(/>/g, "&gt;"));
    }
  }
  const cutoff = now + (6 * 60 - 2) * 60000;
  jest.spyOn(Date, "now").mockReturnValue(cutoff - 1);
  expect(card(wire)).toContain(text);
  jest.spyOn(Date, "now").mockReturnValue(cutoff);
  for (const render of [card, hub, roundup]) expect(render(wire)).not.toContain(marker);
  jest.spyOn(Date, "now").mockReturnValue(now);
  delete process.env.NEXT_PUBLIC_DISCOVER_COLLECTION_EXPLANATIONS;
  for (const render of [card, hub, roundup]) expect(render(wire)).not.toContain(marker);
});

const clone = (wire: Wire): Wire => JSON.parse(JSON.stringify(wire));

test.each(fixtures)("withdraw on tampered copy, reorder or missing leg in $hub.slug", original => {
  for (const commentary of ["A is first. B is last.", "Leads by ten points. Both can win.",
    "Only one can win. The gap is 5%.", "Only one can win. A is ahead."]) {
    const wire = clone(original);
    wire.hub.machinery_explanation.commentary = commentary;
    wire.feed.data.roundup.machinery_card.machinery_explanation.commentary = commentary;
    expect(card(wire)).not.toContain(marker);
    expect(hub(wire)).not.toContain(marker);
  }
  for (const side of ["market", "visual", "short", "drift", "revision"]) {
    const wire = clone(original);
    const section = wire.hub.sections[0];
    const quotes = section.members[0].card.top_outcomes;
    const visual = section.visual_block.items[0].outcomes;
    if (side === "market") quotes.reverse();
    if (side === "visual") visual.reverse();
    if (side === "short") quotes.pop();
    if (side === "drift") quotes[1].probability += 0.0001;
    if (side === "revision") Object.assign(quotes[2], { observed_at: null, price_observed_at: new Date(now).toISOString() });
    expect(hub(wire)).not.toContain(marker);
  }
});

test("2,304 changed snapshots lose the words while the real Discover card remains", () => {
  let checked = 0;
  for (const original of fixtures) {
    for (let minute = 0; minute < 24; minute++) {
      const fresh = clone(original);
      const data = fresh.feed.data;
      const visual = data.roundup.machinery_card;
      const legs = visual.machinery_explanation.machinery.legs;
      for (const [i, leg] of legs.entries()) {
        const stamp = new Date(now - (minute + i) * 60000).toISOString();
        leg.observed_at = stamp;
        for (const side of [data.items[0].data.top_outcomes[i], visual.rows[i]]) {
          side.observed_at = side.source_mark.sources[0].observed_at = stamp;
        }
      }
      expect(card(fresh)).toContain(marker);
      for (let i = 0; i < 3; i++) {
        for (let defect = 0; defect < 16; defect++) {
          const wire = clone(fresh);
          const { items, roundup } = wire.feed.data;
          const rows = roundup.machinery_card.rows;
          const quotes = items[0].data.top_outcomes;
          const r = rows[i], q = quotes[i];
          switch (defect) {
            case 0: rows.splice(i, 1); break;
            case 1: quotes.splice(i, 1); break;
            case 2: [rows[i], rows[(i + 1) % 3]] = [rows[(i + 1) % 3], rows[i]]; break;
            case 3: q.probability += 0.0001; break;
            case 4: r.probability += 0.0001; break;
            case 5: r.unfloored_percent++; break;
            case 6: Object.assign(q, { observed_at: null, price_observed_at: new Date(now).toISOString() }); break;
            case 7: Reflect.deleteProperty(r, "observed_at"); break;
            case 8: q.source_mark.state = "blended"; break;
            case 9: Object.assign(q, { is_winner: true }); break;
            case 10: r.outcome_id = rows[(i + 1) % 3].outcome_id; break;
            case 11: q.name += "?"; break;
            case 12: q.rendered_percent += 2; break;
            case 13: q.source_mark.sources[0].probability += 0.0001; break;
            default: {
              const stamp = new Date(now + (defect === 14 ? -6 : 1) * 3600000).toISOString();
              for (const side of [q, r]) side.observed_at = side.source_mark.sources[0].observed_at = stamp;
              roundup.machinery_card.machinery_explanation.machinery.legs[i].observed_at = stamp;
            }
          }
          const html = card(wire);
          expect(html).toContain("machinery-discover-card");
          expect(html).not.toContain(marker);
          checked++;
        }
      }
    }
  }
  expect(checked).toBe(2304);
}, 30000);
