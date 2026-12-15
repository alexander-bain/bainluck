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
