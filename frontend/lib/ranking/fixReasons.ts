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

/**
 * Prefix a selected one-tap reason tag onto any optional note text within the
 * existing 300-character note budget.
 */
export function formatFixReasonNote(
  reasonTag: string | null | undefined,
  noteText: string | null | undefined,
): string {
  const cleanNote = (noteText ?? "").trim();
  const cleanTag = (reasonTag ?? "").trim();
  if (!cleanTag) {
    return cleanNote.slice(0, FIX_NOTE_MAX_LENGTH);
  }
  if (!cleanNote) {
    return cleanTag.slice(0, FIX_NOTE_MAX_LENGTH);
  }
  if (cleanNote.startsWith(cleanTag)) {
    return cleanNote.slice(0, FIX_NOTE_MAX_LENGTH);
  }
  const combined = `${cleanTag} ${cleanNote}`;
  return combined.slice(0, FIX_NOTE_MAX_LENGTH);
}
