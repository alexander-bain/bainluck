import { describeLoadFailure, type LoadFailureTone } from "@/lib/loadFailure";

export type MaybeApiError = {
  status?: number;
  message?: string;
} | null | undefined;

export interface FuturesLoadErrorView {
  title: string;
  message: string;
  retryable: boolean;
  tone: LoadFailureTone;
}

const DEFAULT_EMPTY_MESSAGE =
  "This market does not exist, or it has been removed.";

/**
 * Resolve what `/futures/[id]` shows when a market cannot be rendered (#15847).
 * Failures (`500`, `429`, offline) must never claim "Market not found"; `404`
 * and `410` stay neutral and avoid repeating the heading in the body.
 */
export function resolveFuturesLoadError(
  isValidId: boolean,
  marketError: MaybeApiError,
): FuturesLoadErrorView {
  if (!isValidId) {
    return {
      title: "Market not found",
      message:
        "This market ID is invalid. It may have been removed or the link is incorrect.",
      retryable: false,
      tone: "info",
    };
  }

  const failure = describeLoadFailure(marketError, "market");
  const normalizedTitle = failure.title.trim().toLowerCase();
  const normalizedMessage = failure.message.trim().toLowerCase();

  return {
    title: failure.title,
    message:
      normalizedMessage === normalizedTitle
        ? DEFAULT_EMPTY_MESSAGE
        : failure.message,
    retryable: failure.retryable,
    tone: failure.tone,
  };
}
