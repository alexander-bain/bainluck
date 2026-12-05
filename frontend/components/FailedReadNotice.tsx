"use client";

interface FailedReadNoticeProps {
  heading?: string;
  message?: string;
  onRetry?: () => void;
  retryLabel?: string;
  compact?: boolean;
  className?: string;
}

/**
 * Honest inline state for a primary or interactive data fetch that failed,
 * distinct from a genuinely empty 200 answer (#14655).
 */
export function FailedReadNotice({
  heading,
  message = "Couldn't load.",
  onRetry,
  retryLabel = "Try again",
  compact = false,
  className,
}: FailedReadNoticeProps) {
  return (
    <div
      role="alert"
      className={
        className ??
        (compact
          ? "rounded-card border border-surface-border bg-surface-card px-4 py-3 text-center"
          : "rounded-card border border-surface-border bg-surface-card px-5 py-6 text-center")
      }
    >
      {heading && (
        <p className="text-sm font-semibold text-text-primary mb-1">{heading}</p>
      )}
      <p className="text-sm text-text-primary">{message}</p>
      {onRetry && (
        <button
          type="button"
          onClick={onRetry}
          className="mt-2 text-sm font-medium text-accent-brand hover:underline transition-colors"
        >
          {retryLabel}
        </button>
      )}
    </div>
  );
}

/**
 * Single counted failure notice for a Pinned section (#14655), avoiding
 * stacked identical per-item alerts while retrying only failing lookups.
 */
export function PinnedReadFailureNotice({
  failedCount,
  onRetry,
}: {
  failedCount: number;
  onRetry: () => void;
}) {
  if (failedCount <= 0) return null;
  const message =
    failedCount === 1
      ? "1 pinned item couldn't load."
      : `${failedCount} pinned items couldn't load.`;
  return <FailedReadNotice compact message={message} onRetry={onRetry} />;
}
