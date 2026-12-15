import type {
  ClaimTruthCardData,
  ComparePairCardData,
  KeepFixDropCardData,
  UnifiedLabelItem,
} from "@/lib/ranking/unifiedLabelSession";

const PLACEHOLDER_TOKEN_RE = /<[^<>]*>/g;
const FORMAT_CHARS_RE = new RegExp("\\p{Cf}", "gu");
const FILLER_LO_CHARS_RE = /[\u115F\u1160\u3164\uFFA0]/g;
const HAS_LETTER_OR_DIGIT_RE = new RegExp("[\\p{L}\\p{N}]", "u");
const EDGE_SPACE_OR_PUNCT_RE = new RegExp("^[\\s\\p{P}]+|[\\s\\p{P}]+$", "gu");

export const PLACEHOLDER_WORDS: ReadonlySet<string> = new Set([
  "tbd",
  "tba",
  "tbc",
  "n/a",
  "none",
  "null",
  "undefined",
  "nan",
  "empty",
  "placeholder",
  "untitled",
  "todo",
  "lorem ipsum",
]);

/**
 * Call 377 item 5 (#14562) website twin of `is_placeholder_card_text`:
 * 1. Remove anything inside `<...>`.
 * 2. Remove Unicode format characters (`Cf`) and the four `Lo` fillers
 *    (U+115F, U+1160, U+3164, U+FFA0).
 * 3. If no letter or digit remains, it has no words; otherwise trim spaces and
 *    edge punctuation, lower-case, and check whole-subject placeholder words.
 */
export function isPlaceholderCardText(value?: string | null): boolean {
  const raw = String(value ?? "");
  const stripped = raw.replace(PLACEHOLDER_TOKEN_RE, " ");
  const cleaned = stripped.replace(FORMAT_CHARS_RE, "").replace(FILLER_LO_CHARS_RE, "");
  if (!HAS_LETTER_OR_DIGIT_RE.test(cleaned)) {
    return true;
  }
  const trimmed = cleaned.replace(EDGE_SPACE_OR_PUNCT_RE, "");
  const normalized = trimmed.toLowerCase().split(/\s+/).filter(Boolean).join(" ");
  return PLACEHOLDER_WORDS.has(normalized);
}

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
