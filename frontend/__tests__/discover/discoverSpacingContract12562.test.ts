/**
 * #12562: the server keeps grouped cards apart by predicting the order this page
 * shows. Two copies of one rule, so both are held to the same made-up lists in
 * contracts/discover_spacing.json (the server's half:
 * backend/tests/test_discover_spacing_contract_12562.py).
 */
import { readFileSync } from "fs";
import { join } from "path";
import ts from "typescript";
import { placeCollections, splitCollections } from "@/lib/discover/collectionFeed";
import { spaceBySport } from "@/lib/discover/spacedOrder";
import { conceptDomainToCategory } from "@/lib/discoverInteractions";
import type { FeedItem } from "@/lib/types";

type Card = FeedItem & { id: string };
interface Deck {
  name: string;
  served: Card[];
  shown: string[];
  grouped_cards_touch: boolean;
}

const ROOT = join(__dirname, "..", "..", "..");
const { decks } = JSON.parse(readFileSync(join(ROOT, "contracts/discover_spacing.json"), "utf8")) as { decks: Deck[] };
const page = readFileSync(join(ROOT, "frontend/app/discover/page.tsx"), "utf8");

/** The page's own rule, read from the page: a Next page may not export it. */
const source = /^function getItemCategory\(item: FeedItem\): string \{\n[\s\S]*?^\}\n/m.exec(page)![0];
const getItemCategory = new Function(
  "conceptDomainToCategory",
  `${ts.transpileModule(source, { compilerOptions: { target: ts.ScriptTarget.ES2020 } }).outputText}; return getItemCategory;`,
)(conceptDomainToCategory) as (item: FeedItem) => string;

const idOf = (card: FeedItem) => (card as Card).id;

/** The page's composition (`orderList`), without the reader's own likes and hides. */
function shownOrder(served: Card[]): Card[] {
  const { ordinary, anchored } = splitCollections(served, idOf);
  const spaced = spaceBySport(spaceBySport(ordinary, getItemCategory), getItemCategory);
  return placeCollections<FeedItem>(spaced, anchored, (card) => [idOf(card)], (card) => card) as Card[];
}

const isRoundup = (card: Card) => card.type === "bundle" && (card.data as { kind?: string }).kind === "roundup";
const isGrouped = (card: Card) => card.type === "bundle" || card.type === "collection";

describe("Discover shows a served list in the order the server predicts (#12562)", () => {
  it.each(decks.map((deck) => [deck.name, deck] as const))("%s", (_name, deck) => {
    const shown = shownOrder(deck.served);
    expect(shown.map(idOf)).toEqual(deck.shown);
    const touch = shown.some(
      (card, i) => i > 0 && isGrouped(card) && isGrouped(shown[i - 1]) && (isRoundup(card) || isRoundup(shown[i - 1])),
    );
    expect(touch).toBe(deck.grouped_cards_touch);
  });

  it("the page still composes in this order", () => {
    expect(page).toContain("groupRelatedMarkets(spaceBySport(cards, getItemCategory))");
    expect(page).toMatch(/const ordered = spaceBySport\([\s\S]*?return placeCollections</);
  });
});
