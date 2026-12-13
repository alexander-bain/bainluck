/**
 * Sticky class for the active card's pinned action button so it clears both
 * the mobile tab bar (57px + safe area) and any active privacy consent banner
 * (`--consent-banner-height`), settling cleanly when the banner is dismissed
 * without shifting surrounding elements (#15155, Call 311).
 */
export const GAME_STICKY_CTA_CLASS =
  "sticky bottom-[calc(57px+env(safe-area-inset-bottom)+var(--consent-banner-height,0px)+8px)] z-40 mt-3 md:bottom-4";
