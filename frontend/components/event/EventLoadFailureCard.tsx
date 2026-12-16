"use client";

import Link from "next/link";

import type { LoadFailure } from "@/lib/loadFailure";

const DEFAULT_MISSING_EVENT_MESSAGE =
  "This event does not exist, or it has been removed.";

export function nonDuplicateEventMessage(
  failure: Pick<LoadFailure, "title" | "message"> & { retryable?: boolean },
): string {
  if (failure.message.trim().toLowerCase() === failure.title.trim().toLowerCase()) {
    return failure.retryable === false ? DEFAULT_MISSING_EVENT_MESSAGE : "";
  }
  return failure.message;
}

/**
 * Next-step navigation shown beneath `/events/[id]` error and empty states (#15847)
 * so game pages and shared game links (`?shared=1`) never dead-end without links.
 */
export default function EventLoadFailureLinks() {
  return (
    <div className="flex flex-wrap items-center gap-3">
      <Link
        href="/discover"
        className="inline-flex min-h-[44px] items-center rounded-full border border-surface-border bg-surface-card px-4 text-sm font-medium text-text-primary hover:bg-surface-elevated transition-colors"
        data-testid="event-error-discover-link"
      >
        Back to Discover
      </Link>
      <Link
        href="/search"
        className="inline-flex min-h-[44px] items-center rounded-full border border-surface-border bg-surface-card px-4 text-sm font-medium text-text-secondary hover:text-text-primary transition-colors"
        data-testid="event-error-search-link"
      >
        Search games &amp; markets
      </Link>
    </div>
  );
}
