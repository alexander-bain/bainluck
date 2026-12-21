/**
 * Call 380 item 3 (#15876, revised): three one-tap Fix reasons stored as a short
 * prefix tag inside the existing labeling `note` field so nothing new is stored.
 */

export interface FixReasonOption {
  readonly id: string;
  readonly tag: `[${string}]`;
  readonly label: string;
}

export const FIX_REASON_OPTIONS: readonly FixReasonOption[] = [
  { id: "name", tag: "[name]", label: "Name unclear" },
  { id: "second", tag: "[second]", label: "Second line unclear" },
  { id: "fact", tag: "[fact]", label: "Wrong fact" },
] as const;

export const FIX_NOTE_MAX_LENGTH = 300;
const LONGEST_TAG_PREFIX_LEN =
  Math.max(...FIX_REASON_OPTIONS.map((r) => r.tag.length)) + 1; // "[second] " = 9
export const MAX_FIX_NOTE_INPUT_LENGTH = 150;
export const MAX_OPTIONAL_NOTE_INPUT_LENGTH =
  FIX_NOTE_MAX_LENGTH - LONGEST_TAG_PREFIX_LEN - MAX_FIX_NOTE_INPUT_LENGTH - 1; // 140

const KNOWN_TAG_PREFIX_RE = new RegExp(
  `^(?:${FIX_REASON_OPTIONS.map((r) => r.tag.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("|")})\\s*`,
);

function stripLeadingFixTags(raw: string): string {
  let out = raw.trim();
  while (KNOWN_TAG_PREFIX_RE.test(out)) {
    out = out.replace(KNOWN_TAG_PREFIX_RE, "").trim();
  }
  return out;
}

/**
 * Combine optional reason tag, Fix field text, and optional card note in exact
 * order: `[tag, fixText, optionalNote]`, preserving everything typed within
 * the 300-character server limit and avoiding duplicate or stacked reason tags.
 */
export function formatFixReasonNote(
  reasonTag: string | null | undefined,
  fixText: string | null | undefined,
  optionalText?: string | null | undefined,
): string {
  const cleanTag = (reasonTag ?? "").trim();
  const cleanFix = stripLeadingFixTags(fixText ?? "");
  const cleanOptional = stripLeadingFixTags(optionalText ?? "");
  const parts: string[] = [];
  if (cleanTag) {
    parts.push(cleanTag);
  }
  if (cleanFix) parts.push(cleanFix);
  if (cleanOptional) parts.push(cleanOptional);
  return parts.join(" ").slice(0, FIX_NOTE_MAX_LENGTH);
}
