"use client";

export type PureLuckPose = "idle" | "picking" | "right" | "wrong";

export const PURE_LUCK_LABELS: Record<PureLuckPose, string> = {
  idle: "Pure Luck",
  picking: "Pure Luck, picking with its eyes shut",
  right: "Pure Luck got it right",
  wrong: "Pure Luck missed",
};

const MIN_FACE_SIZE = 22;
const FULL_BODY_MIN_SIZE = 44;

export function pureLuckFaceSrc(pose: PureLuckPose, size = 24): string {
  const px = Math.max(MIN_FACE_SIZE, Math.round(size));
  return px < FULL_BODY_MIN_SIZE
    ? `/guess/pure-luck-${pose}-head.png`
    : `/guess/pure-luck-${pose}.png`;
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
