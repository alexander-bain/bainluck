import { formatProbabilityPercent } from "@/lib/probabilityDisplay";
import { renderedPercent } from "@/lib/renderedPercent";

/**
 * The percent that a kernel prints (#14071:). `served` is the whole percent that the
 * server sends with the answer, the one the market's own page prints. Without it the
 * chance is rounded by the shared rule. An open chance never reads 0% or 100%.
 */
export function kernelPercent(
  probability: number | null | undefined,
  served?: number | null,
): string | null {
  if (probability == null) return null;
  return formatProbabilityPercent(probability, { rendered: served });
}

/** The same percent as a bar width, 0 to 100. */
export function kernelBarPercent(
  probability: number | null | undefined,
  served?: number | null,
): number {
  return Math.max(0, Math.min(100, served ?? renderedPercent(probability) ?? 0));
}
