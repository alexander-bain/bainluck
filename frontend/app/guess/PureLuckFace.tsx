"use client";

export type PureLuckPose = "idle" | "picking" | "right" | "wrong" | "grumpy" | "ooh";

export const PURE_LUCK_LABELS: Record<PureLuckPose, string> = {
  idle: "Pure Luck",
  picking: "Pure Luck, picking with its eyes shut",
  right: "Pure Luck got it right",
  wrong: "Pure Luck missed",
  grumpy: "Pure Luck, grumpy that you beat it",
  ooh: "Pure Luck, surprised it won",
};

const MIN_FACE_SIZE = 22;
const FULL_BODY_MIN_SIZE = 44;

export function pureLuckFaceSrc(pose: PureLuckPose, size = 24): string {
  const px = Math.max(MIN_FACE_SIZE, Math.round(size));
  return px < FULL_BODY_MIN_SIZE
    ? `/guess/pure-luck-${pose}-head.png`
    : `/guess/pure-luck-${pose}.png`;
}

/** Final-result pose from already-displayed totals (845: A). */
export function pureLuckResultPose(playerScore: number, pureLuckScore: number): PureLuckPose {
  if (playerScore > pureLuckScore) return "grumpy";
  if (pureLuckScore > playerScore) return "ooh";
  return "idle";
}

/** Final-result pose from Showdown cards-won and total-miss tiebreak (845: A). */
export function showdownLuckResultPose(
  player: { cardsWon: number; totalMiss: number },
  pureLuck: { cardsWon: number; totalMiss: number },
): PureLuckPose {
  if (player.cardsWon !== pureLuck.cardsWon) {
    return player.cardsWon > pureLuck.cardsWon ? "grumpy" : "ooh";
  }
  if (player.totalMiss !== pureLuck.totalMiss) {
    return player.totalMiss < pureLuck.totalMiss ? "grumpy" : "ooh";
  }
  return "idle";
}

/** Pure Luck's clover drawing. Fixed square box prevents layout shifts across poses; head artwork below 44px, full figure at 44px and up. */
export default function PureLuckFace({
  pose,
  size = 24,
  className = "",
}: {
  pose: PureLuckPose;
  size?: number;
  className?: string;
}) {
  const px = Math.max(MIN_FACE_SIZE, Math.round(size));
  return (
    <img
      src={pureLuckFaceSrc(pose, px)}
      alt={PURE_LUCK_LABELS[pose]}
      width={px}
      height={px}
      data-testid="pure-luck-face"
      data-pose={pose}
      className={`inline-block shrink-0 object-contain ${className}`.trim()}
      style={{ width: px, height: px }}
    />
  );
}
