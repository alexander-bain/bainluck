/** The level the checklist gives a category nobody has set: neither liked nor turned down. */
export const NORMAL_LEVEL = 0.3;
const LIKED_LEVEL = 1.0;

export type Levels = Record<string, number>;

export function isLikedLevel(level: number | undefined): boolean {
  return (level ?? NORMAL_LEVEL) >= 0.8;
}

/** A tap likes a category. A second tap gives back what the account held, so Less and Hide survive it. */
export function levelAfterTap(shown: number | undefined, stored: number | undefined): number {
  if (!isLikedLevel(shown)) return LIKED_LEVEL;
  return stored !== undefined && !isLikedLevel(stored) ? stored : NORMAL_LEVEL;
}

/**
 * The levels to save for a person who already has some (427: A, #13779): theirs, exactly as
 * served, with only the categories tapped in this sitting changed. The save replaces the
 * whole store, so a category this page does not show has to travel with it.
 */
export function levelsAfterChecklist(stored: Levels, shown: Levels, tapped: Iterable<string>): Levels {
  const kept = { ...stored };
  // The server's one Golf level repeats what the four tours say, and would undo a tour.
  delete kept.golf;
  for (const key of tapped) kept[key] = shown[key];
  return kept;
}

/** Only the categories somebody tapped and left liked: what may be added to levels nobody could read. */
export function likesTapped(shown: Levels, tapped: Iterable<string>): Levels {
  return Object.fromEntries(Array.from(tapped).filter((key) => isLikedLevel(shown[key])).map((key) => [key, shown[key]]));
}
