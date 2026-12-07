// Server-rendered live market examples for /guess/start (#15061, 695: A).

import { API_URL } from "../api";

export const MIN_FIRST_SCREEN_EXAMPLE_PERCENT = 3;
export const MAX_FIRST_SCREEN_EXAMPLE_PERCENT = 97;
export const FIRST_SCREEN_EXAMPLES_REVALIDATE_S = 600;

export interface GuessFirstScreenExample {
  percent: number;
  clause: string;
}

export function normalizeFirstScreenExamples(raw: unknown): GuessFirstScreenExample[] {
  const list = Array.isArray(raw)
    ? raw
    : raw && typeof raw === "object" && Array.isArray((raw as { examples?: unknown }).examples)
      ? (raw as { examples: unknown[] }).examples
      : null;
  if (!list || list.length !== 3) return [];

  const out: GuessFirstScreenExample[] = [];
  for (const item of list) {
    if (!item || typeof item !== "object") return [];
    const percent = (item as { percent?: unknown }).percent;
    const clause = (item as { clause?: unknown }).clause;
    if (
      typeof percent !== "number" ||
      !Number.isInteger(percent) ||
      percent <= 0 ||
      percent >= 100 ||
      percent < MIN_FIRST_SCREEN_EXAMPLE_PERCENT ||
      percent > MAX_FIRST_SCREEN_EXAMPLE_PERCENT
    ) {
      return [];
    }
    if (typeof clause !== "string" || clause.trim().length === 0) {
      return [];
    }
    out.push({ percent, clause: clause.trim() });
  }
  return out;
}

export function formatFirstScreenExamplesSentence(
  examples: readonly GuessFirstScreenExample[] | null | undefined,
): string | null {
  const valid = normalizeFirstScreenExamples(examples);
  if (valid.length !== 3) return null;
  const [first, second, third] = valid;
  return `The world thinks there's a ${first.percent}% chance that ${first.clause}, a ${second.percent}% chance that ${second.clause}, and a ${third.percent}% chance that ${third.clause}.`;
}

export async function fetchFirstScreenExamples(): Promise<GuessFirstScreenExample[]> {
  try {
    const res = await fetch(`${API_URL}/api/guess/examples`, {
      next: { revalidate: FIRST_SCREEN_EXAMPLES_REVALIDATE_S },
      signal: AbortSignal.timeout(2500),
    });
    if (!res.ok) return [];
    const data: unknown = await res.json();
    return normalizeFirstScreenExamples(data);
  } catch {
    return [];
  }
}
