import { flushFunnelCounts, recordGuessFirstDayFact, type FirstDayFactKey } from "../funnelCount";

export async function sendAnonymousGuessReturnFunnelStep(
  fact: FirstDayFactKey,
): Promise<void> {
  if (typeof window === "undefined") return;
  const recorded = recordGuessFirstDayFact(fact, { flushImmediately: true });
  if (recorded) {
    await flushFunnelCounts();
  }
}
