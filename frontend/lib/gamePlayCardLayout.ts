/**
 * Shared outer slot spacing + minimum height floor for `GamePlayCard` and
 * `GamePlayCardPlaceholder` so short states (score-only, no probability,
 * soccer draw / away withheld, live with no score yet) and wider viewports
 * (tablet / desktop single-row layout) share the same 86 px footprint
 * (`74 px` border-box height + `12 px` top margin).
 */
export const GAME_PLAY_CARD_SLOT_CLASS = "mt-3 border-t border-surface-border pt-3 min-h-[74px]";
