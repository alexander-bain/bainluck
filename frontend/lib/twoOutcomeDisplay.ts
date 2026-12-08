import {
  formatProbabilityPercent,
  probabilityValue,
} from "@/lib/probabilityDisplay";
import { renderedCardPercents } from "@/lib/renderedPercent";

export interface TwoOutcomeInput {
  id?: number;
  name?: string | null;
  probability?: number | string | null;
  rendered_percent?: number | null;
}

export interface RenderedOutcomePercent {
  id?: number;
  name: string;
  probability: number;
  renderedPercent: number | null;
  percentText: string;
}

/**
 * Decision 659: format both sides of a two-outcome market as `(first, second)`
 * using served whole-number `rendered_percent` when both sides carry it, or the
 * pair-rounded `renderedCardPercents` fallback otherwise.
 *
 * Returns `null` unless there are exactly two outcomes and both carry finite
 * numeric probabilities (and non-empty names).
 */
export function twoOutcomePair<T extends TwoOutcomeInput>(
  outcomes: readonly T[] | null | undefined,
  preferredFirst?: T | null,
): [RenderedOutcomePercent, RenderedOutcomePercent] | null {
  if (!outcomes || outcomes.length !== 2) return null;

  const firstIdx =
    preferredFirst && outcomes[1] === preferredFirst ? 1 : 0;
  const secondIdx = firstIdx === 0 ? 1 : 0;

  const firstRaw = outcomes[firstIdx];
  const secondRaw = outcomes[secondIdx];

  const nameA = (firstRaw?.name ?? "").trim();
  const nameB = (secondRaw?.name ?? "").trim();
  if (!nameA || !nameB) return null;

  const probA = probabilityValue(firstRaw?.probability);
  const probB = probabilityValue(secondRaw?.probability);
  if (!Number.isFinite(probA) || !Number.isFinite(probB)) return null;

  const servedA =
    typeof firstRaw.rendered_percent === "number" &&
    Number.isFinite(firstRaw.rendered_percent)
      ? firstRaw.rendered_percent
      : null;
  const servedB =
    typeof secondRaw.rendered_percent === "number" &&
    Number.isFinite(secondRaw.rendered_percent)
      ? secondRaw.rendered_percent
      : null;

  let pctA = servedA;
  let pctB = servedB;
  if (pctA === null || pctB === null) {
    const derived = renderedCardPercents([probA, probB]);
    pctA = derived[0] ?? null;
    pctB = derived[1] ?? null;
  }

  return [
    {
      id: firstRaw.id,
      name: nameA,
      probability: probA,
      renderedPercent: pctA,
      percentText: formatProbabilityPercent(probA, { rendered: pctA }),
    },
    {
      id: secondRaw.id,
      name: nameB,
      probability: probB,
      renderedPercent: pctB,
      percentText: formatProbabilityPercent(probB, { rendered: pctB }),
    },
  ];
}
