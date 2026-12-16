const PLACEHOLDER_TOKEN_RE = /<(?:\s*\/?\s*[A-Za-z!]|\s*>)[^<>]*>/g;
const HTML_LT_RE = /&lt;|&#0*60;|&#x0*3c;/gi;
const HTML_GT_RE = /&gt;|&#0*62;|&#x0*3e;/gi;
const NA_SLASH_RE = /(^|[^A-Za-z0-9])n\s*\/\s*a(?=$|[^A-Za-z0-9])/gi;
const SLASH_SEP_RE = /[\s/]+/;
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

function stripBracketTokens(text: string): string {
  let current = text;
  for (let i = 0; i < 16; i += 1) {
    const updated = current.replace(PLACEHOLDER_TOKEN_RE, " ");
    if (updated === current) return updated;
    current = updated;
  }
  return current;
}

/**
 * Call 379 shared no-words rule (with post-NFKC & entity/slash checks for cases 63, 65, 66, 69):
 * 1. Drop tag/bracket placeholders `<...>` repeatedly without hiding numeric thresholds.
 * 2. Drop Unicode format characters (`Cf`) and the four fillers.
 * 3. Fold with `NFKC`, decode escaped bracket entities (`&lt;`/`&gt;`), drop format/fillers, and strip bracket tokens again.
 * 4. If no letter or digit remains, it has no words.
 * 5. Collapse `N/A`, split on spaces and slashes, lower-case, and strip everything except letters and digits.
 * 6. No words if every word is in `PLACEHOLDER_WORDS`.
 * 7. No words if the words run together are in `PLACEHOLDER_WORDS`.
 */
export function isPlaceholderCardText(value?: string | null): boolean {
  const raw = String(value ?? "");
  const noTags = stripBracketTokens(raw);
  const cleanedOnce = stripFormatAndFillers(noTags);
  const decoded = cleanedOnce
    .normalize("NFKC")
    .replace(HTML_LT_RE, "<")
    .replace(HTML_GT_RE, ">");
  const folded = stripBracketTokens(stripFormatAndFillers(decoded));
  if (!HAS_LETTER_OR_DIGIT_RE.test(folded)) {
    return true;
  }
  const words = folded
    .replace(NA_SLASH_RE, "$1na")
    .trim()
    .split(SLASH_SEP_RE)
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
