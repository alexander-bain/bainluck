import { readFileSync } from "node:fs";
import { adoptPriceCards, type DiscoverPriceCards } from "@/lib/discover/priceRefresh";
import { renderToStaticMarkup } from "react-dom/server";
import fixture from "../../../contracts/discover_field_caption.json";
import { RoundupCard } from "@/components/discover/roundup/RoundupCard";
import { buildRoundupCardModel } from "@/lib/discover/roundupCard";
import { renderedOutcomeRowPercents } from "@/lib/renderedPercent";
import { formatProbabilityPercent } from "@/lib/probabilityDisplay";
import type { FeedItem } from "@/lib/types";

jest.mock("@/components/Analytics", () => ({ useAnalyticsContext: () => ({ track: () => {} }) }));

const now = Date.parse(fixture.saved_at);
const film = fixture.collections[0];
const original = process.env.NEXT_PUBLIC_DISCOVER_COLLECTION_EXPLANATIONS;
beforeEach(() => { process.env.NEXT_PUBLIC_DISCOVER_COLLECTION_EXPLANATIONS = "true"; });
afterEach(() => {
  if (original === undefined) delete process.env.NEXT_PUBLIC_DISCOVER_COLLECTION_EXPLANATIONS;
  else process.env.NEXT_PUBLIC_DISCOVER_COLLECTION_EXPLANATIONS = original;
});

function render(item: typeof film, patch = {}, data = {}, clock = now) {
  const contract = {
    kicker: item.kicker, footer: "Chance of winning", caption: item.expected,
    rows: [...item.rows].reverse(), ...patch,
  };
  const field = {
    id: item.field.id, status: "open", outcome_count: item.rows.length,
    top_outcomes: item.field.outcomes.map(o => ({ ...o, is_winner: false })), ...data,
  };
  const parent = { type: "futures", data: field } as unknown as FeedItem;
  return renderToStaticMarkup(<RoundupCard previewOnly title={item.title} contract={contract}
    collectionRef={null} items={[parent]} bundleId={item.slug} nowMs={clock} />);
}

test.each(fixture.collections)("shows the server caption and market-page percents for $slug", item => {
  const html = render(item);
  expect(html).toContain(item.expected.commentary);
  const detail = item.field.outcomes;
  const current = renderedOutcomeRowPercents(detail.map(o => o.probability));
  const contract = { kicker: item.kicker, footer: "Chance of winning", rows: item.rows };
  const { model } = buildRoundupCardModel(item.title, contract, now);
  for (const [i, outcome] of detail.entries()) {
    const row = model!.rows.find(r => r.marketId === outcome.id)!;
    expect(row.label).toBe(outcome.name);
    expect(row.digits + "%").toBe(formatProbabilityPercent(outcome.probability, {
      rendered: current[i] ?? undefined,
    }));
  }
});

function withheld(html: string) {
  expect(html).not.toContain(film.expected.commentary);
  expect(html).not.toContain("roundup-collection-explanation");
  expect(html).toContain("roundup-rows");
}

test("opt-out and exact six-hour expiry remove only the words", () => {
  withheld(render(film, {}, {}, now + 5 * 3600000));
  delete process.env.NEXT_PUBLIC_DISCOVER_COLLECTION_EXPLANATIONS;
  withheld(render(film));
});

test.each([
  { probability: 0.16 }, { observed_at: null }, { observed_at: "bad" },
  { observed_at: fixture.saved_at }, { rendered_percent: 16 }, { is_out: true },
  { market_id: 91 }, { outcome_id: 9 }, { source_mark: { state: "none" } },
  { source_mark: { state: "single", sources: [{ observed_at: null }] } },
  { resolution_source: "settlement" }, { id: 1 }, { name: "Different entry" },
])("a single changed live tail withdraws the claim %j", patch => {
  const top_outcomes = film.field.outcomes.map((o, i) => i === 2 ? { ...o, ...patch } : o);
  withheld(render(film, {}, { top_outcomes }));
});

test.each([
  { mutually_exclusive: false }, { status: "settled" }, { id: 99 }, { outcome_count: 4 }, { top_outcomes: [] },
  { field_price_coverage_incomplete: true }, { top_outcomes: film.field.outcomes.slice(0, 2) },
])("partial or wrong parent %j cannot fall back to static bars", data => {
  withheld(render(film, {}, data));
});

test("a correct overlay cannot rescue altered bars or a damaged binding", () => {
  const rows = film.rows.map((r, i) => i === 0 ? { ...r, unfloored_percent: 56 } : r);
  withheld(render(film, { rows }));
  const order = { ...film.expected.order, readings: null };
  withheld(render(film, { caption: { ...film.expected, order } }));
});

test("a three-row preview needs matching IDs and observations for the entire field", () => {
  const teams = fixture.collections[1];
  const board = teams.field.outcomes.map(o => ({
    label: o.name, probability: o.probability,
    source_mark: {
      market_id: teams.field.id, outcome_id: o.id, state: "single",
      sources: [{ observed_at: o.observed_at, probability: o.probability }],
    },
  }));
  function fromBoard(rows: unknown[]) {
    return render(teams, {}, {
      top_outcomes: teams.field.outcomes.slice(0, 3),
      discover_card: { distribution_outcomes: rows, remaining_outcome_count: 0, field_is_a_race: true },
    });
  }
  expect(fromBoard(board)).toContain(teams.expected.commentary);
  const tail = board[3], mark = tail.source_mark;
  for (const patch of [
    { label: "Other club" }, { probability: .11 }, { source_mark: null },
    { source_mark: { ...mark, market_id: 99 } }, { source_mark: { ...mark, outcome_id: 1 } },
    { source_mark: { ...mark, sources: [{ observed_at: null }] } },
    { source_mark: { ...mark, sources: [{ observed_at: fixture.saved_at }] } },
  ]) {
    withheld(fromBoard([...board.slice(0, 3), { ...tail, ...patch }]));
  }
  withheld(fromBoard(board.slice(0, 3)));
  withheld(fromBoard([{ ...board[0], probability: .42 }, ...board.slice(1)]));
});

// The backend integration test supplies the unedited public leaves, including
// the price disposition. Nothing here copies observation times from the fixture.
const wirePath = process.env.DISCOVER_FIELD_WIRE_FILE;
if (wirePath) {
  type Wire = { initial: FeedItem; refresh: DiscoverPriceCards; section: FeedItem };
  const wires: Record<string, Wire[]> = JSON.parse(readFileSync(wirePath, "utf8"));
  for (const scenario of ["fresh", "revision", "stale", "changed"]) {
    fixture.collections.forEach((entry, index) => {
      const { initial, refresh, section } = wires[scenario][index];
      const key = `futures-${entry.field.id}`;
      test.each(["feed", "refresh", "section"])(
        `${entry.slug} ${scenario}: %s serialized member`, path => {
          // The clock fence rightly rejects a rollback. Refresh an already
          // stale page in that case and require actual adoption on every path.
          const held = scenario === "stale" ? initial : wires.fresh[index].initial;
          const parent = path === "feed" ? initial : path === "section" ? section :
            adoptPriceCards(new Map(), [held], refresh, new Set([key])).get(key)?.item;
          expect(parent).toBeDefined();
          const html = renderToStaticMarkup(<RoundupCard
            title={entry.title} bundleId={entry.slug} nowMs={now} items={[parent!]}
            collectionRef={{ slug: entry.slug, name: entry.title, revision: 1, collection_count: 3 }}
            contract={{ kicker: entry.kicker, footer: "Chance of winning", caption: entry.expected, rows: entry.rows }}
          />);
          expect(html).toContain("roundup-rows");
          expect(html.includes("roundup-collection-explanation")).toBe(scenario === "fresh");
          if (scenario === "fresh") expect(html).toContain(entry.expected.commentary);
        },
      );
    });
  }
}
