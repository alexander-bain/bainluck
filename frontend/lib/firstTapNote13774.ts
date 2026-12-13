export type FirstTapKind = "follow" | "pin";

export const FIRST_FOLLOW_NOTE = "Following: always in My Stuff from now on." as const;
export const FIRST_PIN_NOTE = "Pinned: it stays at the top of My Stuff." as const;

export const FIRST_TAP_NOTE_COPY: Record<FirstTapKind, string> = {
  follow: FIRST_FOLLOW_NOTE,
  pin: FIRST_PIN_NOTE,
};

export const FIRST_TAP_FADE_MS = 5000;
export const FIRST_TAP_HIDE_MS = 5500;

const memorySeenKeys = new Set<string>();

export function firstTapStorageKey(kind: FirstTapKind, userId?: string | null): string {
  const scope = userId && userId.trim().length > 0 ? `user:${userId.trim()}` : "device";
  return `bainluck:first-tap-note:${kind}:${scope}`;
}

export function hasSeenFirstTapNote(kind: FirstTapKind, userId?: string | null): boolean {
  if (typeof window === "undefined") return false;
  const key = firstTapStorageKey(kind, userId);
  try {
    return window.localStorage.getItem(key) === "1";
  } catch {
    return memorySeenKeys.has(key);
  }
}

export function claimFirstTapNote(kind: FirstTapKind, userId?: string | null): boolean {
  if (typeof window === "undefined") return false;
  const key = firstTapStorageKey(kind, userId);
  try {
    if (window.localStorage.getItem(key) === "1") {
      return false;
    }
    window.localStorage.setItem(key, "1");
    return true;
  } catch {
    if (memorySeenKeys.has(key)) {
      return false;
    }
    memorySeenKeys.add(key);
    return true;
  }
}
