"use client";

export type PureLuckPose = "idle" | "picking" | "right" | "wrong";

export const PURE_LUCK_LABELS: Record<PureLuckPose, string> = {
  idle: "Pure Luck",
  picking: "Pure Luck, picking with its eyes shut",
  right: "Pure Luck got it right",
  wrong: "Pure Luck missed",
};

const MIN_FACE_SIZE = 22;

/** Pure Luck's clover face. Renders a fixed-size SVG pose without animation or cropping. */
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
      src={`/guess/pure-luck-${pose}.svg`}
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
