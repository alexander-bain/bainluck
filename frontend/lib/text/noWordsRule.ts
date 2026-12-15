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
 * Call 377 item 5 / Call 378 no-words rule (`is_placeholder_card_text` twin):
 * 1. Remove anything inside `<...>`.
 * 2. Remove Unicode format characters (`Cf`) and Hangul/halfwidth filler characters.
 * 3. If no letter or digit remains, it has no words; otherwise trim edge spaces/punctuation,
 *    lower-case, and check whole-phrase placeholder words.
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
