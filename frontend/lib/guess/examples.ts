// Server-rendered live market examples for /guess/start (#15061, 695: A).

import { API_URL } from "../api";

export const MIN_FIRST_SCREEN_EXAMPLE_PERCENT = 3;
export const MAX_FIRST_SCREEN_EXAMPLE_PERCENT = 97;
export const FIRST_SCREEN_EXAMPLES_REVALIDATE_S = 600;

export interface GuessFirstScreenExample {
  percent: number;
  clause: string;
  emoji?: string;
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
    const emoji = (item as { emoji?: unknown }).emoji;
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
    const cleanEmoji = typeof emoji === "string" && emoji.trim().length > 0 ? emoji.trim() : undefined;
    out.push(
      cleanEmoji
        ? { percent, clause: clause.trim(), emoji: cleanEmoji }
        : { percent, clause: clause.trim() },
    );
  }
  return out;
}

export function allFirstScreenExamplesHaveEmoji(
  examples: readonly GuessFirstScreenExample[],
): boolean {
  return (
    examples.length === 3 &&
    examples.every((example) => typeof example.emoji === "string" && example.emoji.trim().length > 0)
  );
}

/**
 * "a 7% chance" but "an 8% chance": the article follows how the number is said aloud.
 * Between 1 and 99 the numbers that start with a vowel sound are 8, 11, 18 and 80 to 89.
 */
export function articleForPercent(percent: number): "a" | "an" {
  return percent === 8 || percent === 11 || percent === 18 || (percent >= 80 && percent <= 89) ? "an" : "a";
}

export function formatFirstScreenExamplesSentence(
  examples: readonly GuessFirstScreenExample[] | null | undefined,
): string | null {
  const valid = normalizeFirstScreenExamples(examples);
  if (valid.length !== 3) return null;
  const [first, second, third] = valid;
  const chance = (example: GuessFirstScreenExample) =>
    `${articleForPercent(example.percent)} ${example.percent}% chance that ${example.clause}`;
  return `The world thinks there's ${chance(first)}, ${chance(second)}, and ${chance(third)}.`;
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

export async function fetchClientFirstScreenExamples(
  signal?: AbortSignal,
): Promise<GuessFirstScreenExample[]> {
  if (typeof fetch !== "function") return [];
  try {
    const res = await fetch(`${API_URL}/api/guess/examples`, { signal });
    if (!res.ok) return [];
    const data: unknown = await res.json();
    return normalizeFirstScreenExamples(data);
  } catch {
    return [];
  }
}
