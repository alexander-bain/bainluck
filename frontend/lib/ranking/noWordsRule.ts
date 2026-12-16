import type {
  ClaimTruthCardData,
  ComparePairCardData,
  KeepFixDropCardData,
  UnifiedLabelItem,
} from "@/lib/ranking/unifiedLabelSession";
import { isPlaceholderCardText, PLACEHOLDER_WORDS } from "@/lib/text/noWordsRule";

export { isPlaceholderCardText, PLACEHOLDER_WORDS };

/**
 * Check whether a rendered labeling item lacks usable card subject words across
 * unified sets (single card, compare pair, claim check).
 */
export function itemLacksCardWords(
  item?: Pick<UnifiedLabelItem, "kind" | "card"> | null,
): boolean {
  if (!item || !item.card) return true;
  if (item.kind === "compare_pair") {
    const pair = item.card as ComparePairCardData;
    const sides = [pair.card_a, pair.card_b];
    return sides.some(
      (side) =>
        !side ||
        (isPlaceholderCardText(side.title) && isPlaceholderCardText(side.headline)),
    );
  }
  if (item.kind === "claim_truth") {
    const claim = item.card as ClaimTruthCardData;
    return isPlaceholderCardText(claim.title) || isPlaceholderCardText(claim.claim_text);
  }
  const card = item.card as KeepFixDropCardData;
  return isPlaceholderCardText(card.title) && isPlaceholderCardText(card.headline);
}

export function sizePairLacksWords(pair: {
  left?: { title?: string | null } | null;
  right?: { title?: string | null } | null;
}): boolean {
  return (
    isPlaceholderCardText(pair.left?.title) ||
    isPlaceholderCardText(pair.right?.title)
  );
}

export function filterUsableDeckItems<T>(
  items: readonly T[],
  lacksWords: (item: T) => boolean,
): { usable: T[]; heldBackCount: number } {
  const usable: T[] = [];
  let heldBackCount = 0;
  for (const item of items) {
    if (lacksWords(item)) {
      heldBackCount += 1;
    } else {
      usable.push(item);
    }
  }
  return { usable, heldBackCount };
}

export function formatHeldBackNoWordsNotice(
  heldBackCount: number,
  noun: "card" | "pair" = "card",
): string | null {
  if (heldBackCount <= 0) return null;
  const word = heldBackCount === 1 ? noun : `${noun}s`;
  const verb = heldBackCount === 1 ? "was" : "were";
  return `${heldBackCount} ${word} had no words and ${verb} held back.`;
}
