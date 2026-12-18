"use client";

import Link from "next/link";

import ErrorState from "@/components/ErrorState";
import { describeLoadFailure } from "@/lib/loadFailure";

export type MaybeSearchApiError = {
  status?: number;
  message?: string;
} | null | undefined;

const SAFE_500_SEARCH_MESSAGE = "The server had a problem. Try again in a moment.";
const SAFE_4XX_SEARCH_MESSAGE =
  "The search request could not be completed. Try again or browse Discover.";
const SAFE_4XX_SUGGESTION_MESSAGE =
  "Suggestions could not be loaded right now. Try again in a moment.";

export function describeSearchFailure(error: MaybeSearchApiError, subject = "search") {
  const status = error?.status;
  const rawMsg = typeof error?.message === "string" ? error.message.trim() : "";
  const isKnownTransportWrapper =
    /^Request timeout:/i.test(rawMsg) ||
    /^Request failed after \d+ attempts:/i.test(rawMsg);

  if (isKnownTransportWrapper) {
    return describeLoadFailure(error, subject);
  }

  if (typeof status === "number" && status >= 500 && subject === "search") {
    return {
      ...describeLoadFailure({ status }, subject),
      message: SAFE_500_SEARCH_MESSAGE,
    };
  }

  if (typeof status === "number") {
    const desc = describeLoadFailure({ status }, subject);
    if (status >= 400 && status < 500 && status !== 404 && status !== 410 && status !== 429) {
      return {
        ...desc,
        message:
          subject === "suggestion list" ? SAFE_4XX_SUGGESTION_MESSAGE : SAFE_4XX_SEARCH_MESSAGE,
      };
    }
    return desc;
  }

  return describeLoadFailure(undefined, subject);
}

/**
 * Full-section search failure fallback (#15847).
 * Uses `describeSearchFailure` so 500/429/network failures show an explicit
 * failure heading (never "No results", never raw server exceptions or machine codes)
 * plus a clean retry button and browse links.
 */
export default function SearchErrorFallback({
  error,
  onRetry,
}: {
  error: MaybeSearchApiError;
  onRetry?: () => void;
}) {
  const failure = describeSearchFailure(error);
  return (
    <div data-testid="search-error-state" className="max-w-3xl mx-auto">
      <ErrorState
        title={failure.title}
        message={failure.message}
        onRetry={failure.retryable ? onRetry : undefined}
        className="py-10"
      />
      <div className="flex flex-wrap justify-center gap-3 pb-10">
        <Link
          href="/discover"
          className="inline-flex min-h-[44px] items-center rounded-full border border-surface-border bg-surface-card px-4 text-sm font-medium text-text-primary hover:bg-surface-elevated transition-colors"
          data-testid="search-error-discover-link"
        >
          Browse Discover
        </Link>
        <Link
          href="/search"
          className="inline-flex min-h-[44px] items-center rounded-full border border-surface-border bg-surface-card px-4 text-sm font-medium text-text-secondary hover:text-text-primary transition-colors"
          data-testid="search-error-home-link"
        >
          All searches
        </Link>
      </div>
    </div>
  );
}

/**
 * Inline refresh-failure banner for Search (#15847).
 * Keeps previously loaded results visible instead of replacing them when a
 * subsequent refresh (such as "Refresh numbers") fails.
 */
export function SearchRefreshErrorBanner({
  error,
  onRetry,
  isRetrying = false,
}: {
  error: MaybeSearchApiError;
  onRetry?: () => void;
  isRetrying?: boolean;
}) {
  if (!error) return null;
  const failure = describeSearchFailure(error);
  return (
    <div
      role="alert"
      data-testid="search-refresh-error"
      className="mb-4 min-w-0 rounded-card border border-status-loss/30 bg-status-loss/10 px-4 py-3 flex flex-wrap items-center justify-between gap-3"
    >
      <div className="min-w-0">
        <div className="text-sm font-semibold text-text-primary break-words [overflow-wrap:anywhere]">
          {failure.title}
        </div>
        <p className="text-xs text-text-secondary mt-0.5 break-words [overflow-wrap:anywhere]">
          {failure.message}
        </p>
      </div>
      {failure.retryable && onRetry && (
        <button
          type="button"
          onClick={onRetry}
          disabled={isRetrying}
          data-testid="search-refresh-retry"
          className="min-h-[44px] px-3.5 rounded-lg border border-surface-border bg-surface-card text-xs font-semibold text-text-primary hover:border-text-primary transition-colors shrink-0 disabled:opacity-60"
        >
          {isRetrying ? "Refreshing..." : "Try again"}
        </button>
      )}
    </div>
  );
}
