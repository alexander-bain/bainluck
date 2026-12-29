import {
  formatProbabilityPercent,
  probabilityValue,
} from "@/lib/probabilityDisplay";
import { isComplementPair, renderedLeaderPercent, renderedPercent } from "@/lib/renderedPercent";

export interface TwoOutcomeInput {
  id?: number;
  name?: string | null;
  probability?: number | string | null;
  rendered_percent?: number | null;
}

export interface TwoOutcomeOptions {
  outcomeCount?: number | null;
  outcomePricesAreIndependent?: boolean | null;
  mutuallyExclusive?: boolean | null;
  isThresholdLadder?: boolean | null;
}

export interface RenderedOutcomePercent {
  id?: number;
  name: string;
  probability: number;
  renderedPercent: number | null;
  percentText: string;
}

/**
 * #14071: the number a card's headline prints for the first of two answers, by the
 * headline's own rule, so the line under it cannot give that answer a second one.
 * With no percent served it is the market page's number too: the likelier side is
 * rounded and the other gets the rest.
 */
function headlinePercent(first: TwoOutcomeInput, probA: number, probB: number): number | null {
  const served = first.rendered_percent;
  const row = served === undefined ? { probability: probA } : { probability: probA, rendered_percent: served };
  return renderedLeaderPercent([row, { probability: probB }], row) ?? renderedPercent(probA);
}

/**
 * Decision 659: format both sides of a two-outcome market as `(first, second)`
 * using served whole-number `rendered_percent` when both sides carry it. Otherwise
 * the first side gets the headline's number and the second the rest of the hundred.
 *
 * Returns `null` unless there are exactly two mutually-exclusive outcomes
 * forming a complement pair (`isComplementPair`), with finite numeric
 * probabilities and non-empty names.
 */
export function twoOutcomePair<T extends TwoOutcomeInput>(
  outcomes: readonly T[] | null | undefined,
  preferredFirst?: T | null,
  options?: TwoOutcomeOptions,
): [RenderedOutcomePercent, RenderedOutcomePercent] | null {
  if (!outcomes || outcomes.length !== 2) return null;
  if (options?.outcomePricesAreIndependent === true) return null;
  if (options?.mutuallyExclusive === false) return null;
  if (options?.isThresholdLadder === true) return null;
  if (typeof options?.outcomeCount === "number" && options.outcomeCount !== 2) {
    return null;
  }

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
  if (!isComplementPair([probA, probB])) return null;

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
    pctA = headlinePercent(firstRaw, probA, probB);
    pctB = pctA === null ? null : 100 - pctA;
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
