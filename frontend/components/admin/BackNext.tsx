const STEP = "inline-flex min-h-11 items-center gap-1.5 whitespace-nowrap rounded-lg border border-surface-border bg-surface-card px-3 text-sm font-semibold text-text-primary [@media(hover:hover)]:hover:bg-surface-elevated disabled:opacity-40";

/** One card back while grading, and on again from a card that already has its grade. */
export default function BackNext({ busy, back, next, shortcut }: {
  busy: boolean;
  /** Missing on the first card. */
  back?: () => void;
  /** Missing on a card that has no grade yet. */
  next?: () => void;
  /** The key that steps back, where the page has one. */
  shortcut?: string;
}) {
  return (
    <div className="flex shrink-0 items-center gap-2">
      <button type="button" data-testid="label-back-button" disabled={busy || !back} onClick={back} className={STEP}>
        ← Back
        {shortcut && <kbd aria-hidden="true" className="hidden rounded border border-surface-border px-1.5 text-xs text-text-secondary-strong sm:inline-block">{shortcut}</kbd>}
      </button>
      {next && <button type="button" data-testid="label-forward-button" disabled={busy} onClick={next} className={STEP}>Next →</button>}
    </div>
  );
}
