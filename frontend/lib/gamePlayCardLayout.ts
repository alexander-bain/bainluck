/**
 * Shared outer slot spacing + minimum height floor for `GamePlayCard` and
 * `GamePlayCardPlaceholder`:
 * - Phone (`< 640 px`): `min-h-[91px]` (`103 px` with `12 px` top margin) holds
 *   all common states plus two-line scoring-play sentences (`102 px`) and
 *   carried-and-dated score readouts (`103 px`) at one uniform footprint.
 * - Tablet / desktop (`sm:` >= `640 px`): `sm:min-h-[74px]` (`86 px` with
 *   `12 px` top margin) matches the single-row layout without adding slack.
 */
export const GAME_PLAY_CARD_SLOT_CLASS =
  "mt-3 border-t border-surface-border pt-3 min-h-[91px] sm:min-h-[74px]";
