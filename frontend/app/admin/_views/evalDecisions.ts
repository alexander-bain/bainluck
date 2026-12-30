import { adminFetchJSON } from "@/lib/adminFetch";

/**
 * Saved answers to "is this match right?" and "is this worth featuring?".
 *
 * Both calls throw when the server does not take them. They used to swallow it:
 * a failed save still said "recorded", and a failed read came back as an empty
 * list, which asked for everything again.
 */
export type EvalAnswer = "correct" | "wrong" | "interesting" | "skip" | "never";

export interface EvalDecision {
  market_name: string;
  decision: EvalAnswer;
  context: string;
  timestamp: string;
}

interface DecisionRow {
  source_name: string;
  decision: EvalAnswer;
  context?: { reason?: string } | null;
  created_at?: string | null;
}

export async function fetchEvalDecisions(secret: string): Promise<EvalDecision[]> {
  const data = await adminFetchJSON<{ decisions?: DecisionRow[] }>("/api/admin/eval/decisions", secret);
  return (data.decisions ?? []).map((d) => ({
    market_name: d.source_name,
    decision: d.decision,
    context: d.context?.reason ?? "",
    timestamp: d.created_at ?? "",
  }));
}

export async function saveEvalDecision(
  secret: string,
  answer: { sourceName: string; decision: EvalAnswer; category: "grid" | "futures"; reason: string },
): Promise<void> {
  const params = new URLSearchParams({
    source_name: answer.sourceName,
    decision: answer.decision,
    category: answer.category,
    reason: answer.reason,
  });
  await adminFetchJSON(`/api/admin/eval/decision?${params}`, secret, { method: "POST" });
}
