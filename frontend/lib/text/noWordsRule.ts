const PLACEHOLDER_TOKEN_RE = /<[^<>]*>/g;
const FORMAT_CHARS_RE = new RegExp("\\p{Cf}", "gu");
const FILLER_LO_CHARS_RE = /[\u115F\u1160\u3164\uFFA0]/g;
const HAS_LETTER_OR_DIGIT_RE = new RegExp("[\\p{L}\\p{N}]", "u");
const NON_LETTER_OR_DIGIT_RE = new RegExp("[^\\p{L}\\p{N}]", "gu");

export const PLACEHOLDER_WORDS: ReadonlySet<string> = new Set([
  "tbd",
  "tba",
  "tbc",
  "na",
  "none",
  "null",
  "undefined",
  "nan",
  "empty",
  "placeholder",
  "untitled",
  "todo",
  "lorem",
  "ipsum",
  "loremipsum",
]);

function stripFormatAndFillers(text: string): string {
  return text.replace(FORMAT_CHARS_RE, "").replace(FILLER_LO_CHARS_RE, "");
}

/**
 * Call 379 item 1 (#14562) shared no-words rule (v2):
 * 1. Drop anything inside `<...>`.
 * 2. Drop Unicode format characters (`Cf`) and the four fillers.
 * 3. Fold with `NFKC`, then drop format characters and fillers again.
 * 4. If no letter or digit remains, it has no words.
 * 5. Split on spaces, lower-case, and strip everything except letters and digits.
 * 6. No words if every word is in `PLACEHOLDER_WORDS`.
 * 7. No words if the words run together are in `PLACEHOLDER_WORDS`.
 */
export function isPlaceholderCardText(value?: string | null): boolean {
  const raw = String(value ?? "");
  const noTags = raw.replace(PLACEHOLDER_TOKEN_RE, " ");
  const cleanedOnce = stripFormatAndFillers(noTags);
  const folded = stripFormatAndFillers(cleanedOnce.normalize("NFKC"));
  if (!HAS_LETTER_OR_DIGIT_RE.test(folded)) {
    return true;
  }
  const words = folded
    .trim()
    .split(/\s+/)
    .map((word) => word.toLowerCase().replace(NON_LETTER_OR_DIGIT_RE, ""))
    .filter(Boolean);
  if (words.length === 0) {
    return true;
  }
  if (words.every((word) => PLACEHOLDER_WORDS.has(word))) {
    return true;
  }
  return PLACEHOLDER_WORDS.has(words.join(""));
}
