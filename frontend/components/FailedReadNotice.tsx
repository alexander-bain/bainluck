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
      <p className="text-xs sm:text-sm text-text-secondary">{message}</p>
      {onRetry && (
        <button
          type="button"
          onClick={onRetry}
          className="mt-2 text-xs sm:text-sm font-medium text-accent-brand hover:underline transition-colors"
        >
          {retryLabel}
        </button>
      )}
    </div>
  );
}
