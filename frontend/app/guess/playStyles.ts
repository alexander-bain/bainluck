// The Daily's buttons and panels.

/**
 * Sticky class for the active card's pinned answer button so it clears both
 * the mobile tab bar (57px + safe area) and any active privacy consent banner
 * (`--consent-banner-height`), settling cleanly when the banner is dismissed
 * without shifting surrounding elements (#15155).
 */
export const GAME_STICKY_CTA_CLASS =
  "sticky bottom-[calc(57px+env(safe-area-inset-bottom)+var(--consent-banner-height,0px)+8px)] z-40 mt-3 md:bottom-4";

export const PRIMARY =
  "min-h-[52px] w-full rounded-2xl bg-text-primary px-5 text-base font-black text-white disabled:opacity-40";
export const QUIET =
  "min-h-[44px] rounded-2xl border-2 border-surface-border bg-surface-card px-4 text-sm font-bold text-text-primary active:scale-95";
export const PANEL = "rounded-3xl border-2 border-surface-border bg-surface-card p-4";
