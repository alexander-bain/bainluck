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
