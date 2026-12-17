"use client";

export default function EvalsRefreshNotice({
  message,
  onRetry,
  testId,
}: {
  message: string;
  onRetry: () => void;
  testId: string;
}) {
  return (
    <div
      role="status"
      data-testid={`${testId}-notice`}
      className="rounded-lg border border-surface-border bg-surface-elevated px-3 py-2 flex flex-wrap items-center justify-between gap-2 text-caption text-text-secondary"
    >
      <span className="min-w-0 break-words [overflow-wrap:anywhere]">{message}</span>
      <button
        type="button"
        onClick={onRetry}
        data-testid={testId}
        className="inline-flex min-h-[44px] items-center rounded-xl border border-surface-border bg-surface-card px-3 text-caption font-semibold text-text-primary hover:bg-surface-border transition-colors shrink-0"
      >
        Try again
      </button>
    </div>
  );
}
