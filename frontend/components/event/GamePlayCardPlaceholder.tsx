import { GAME_PLAY_CARD_SLOT_CLASS } from "@/lib/gamePlayCardLayout";

export default function GamePlayCardPlaceholder() {
  return (
    <div
      className={`${GAME_PLAY_CARD_SLOT_CLASS} animate-pulse flex items-start gap-3`}
      data-testid="game-play-card-placeholder"
      aria-hidden="true"
    >
      <div className="shrink-0 flex flex-col gap-1">
        <div className="h-6 w-16 rounded bg-surface-elevated" />
        <div className="h-2.5 w-12 rounded bg-surface-elevated" />
      </div>
      <div className="h-5 w-14 rounded bg-surface-elevated" />
      <div className="flex-1 min-w-0 space-y-1.5 pt-0.5">
        <div className="h-3.5 w-40 rounded bg-surface-elevated" />
      </div>
    </div>
  );
}
