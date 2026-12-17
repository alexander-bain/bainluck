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
  const isDuplicate = normalizedMessage === normalizedTitle;
  const claimsAbsenceOnRetryable =
    failure.retryable &&
    /\b(not found|no longer listed|does not exist|was removed)\b/i.test(failure.message);
  const status = marketError?.status;
  const hasHttpStatus = typeof status === "number";
  const isOpaqueTechnicalDetail =
    /\S{24,}/.test(failure.message) ||
    /\b(?:typeerror|fixtureerror|referenceerror|rangeerror|syntaxerror|cannot read|traceback|exception|sql|postgres|stack|errno|internal server|bad gateway|proxy)\b/i.test(
      failure.message,
    );
  const fallbackMessage =
    status === 410
      ? "This market was removed from the site and is not coming back."
      : !failure.retryable
        ? DEFAULT_EMPTY_MESSAGE
        : status === 429
          ? "We are being rate limited right now. Wait a moment and try again."
          : hasHttpStatus
            ? "The server had a problem. Try again in a moment."
            : "We could not load this market right now. Check your connection and try again.";

  return {
    title: failure.title,
    message:
      isDuplicate || claimsAbsenceOnRetryable || hasHttpStatus || isOpaqueTechnicalDetail
        ? fallbackMessage
        : failure.message,
    retryable: failure.retryable,
    tone: failure.tone,
  };
}
