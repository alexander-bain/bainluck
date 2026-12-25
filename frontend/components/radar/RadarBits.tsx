import type { ReactNode } from "react";

import type { RadarProgress } from "@/lib/probabilityRadar";

/**
 * Small pieces shared by the Probability Radar card and its progress strip (#16662).
 *
 * Light-mode tokens only. The only inline styles are widths and positions that
 * come from a number.
 */

/** The radar mark: three rings, a sweep, and one blip. Decorative. */
export function RadarMark({ className = "h-9 w-9" }: { className?: string }) {
  return (
    <svg viewBox="0 0 36 36" className={`${className} shrink-0 text-kit-accent`} aria-hidden="true" focusable="false">
      <circle cx="18" cy="18" r="17" className="fill-surface-elevated" />
      <path d="M18 18 L18 1 A17 17 0 0 1 33.5 11 Z" className="fill-accent-brand" opacity="0.28" />
      <circle cx="18" cy="18" r="16" fill="none" stroke="currentColor" strokeWidth="1.5" />
      <circle cx="18" cy="18" r="10.5" fill="none" stroke="currentColor" strokeWidth="1.25" opacity="0.55" />
      <circle cx="18" cy="18" r="5" fill="none" stroke="currentColor" strokeWidth="1.25" opacity="0.4" />
      <line x1="18" y1="18" x2="18" y2="2" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
      <circle cx="25.5" cy="10.5" r="2.4" className="fill-accent-brand" />
    </svg>
  );
}

/** The bar toward the next edition. Never empty to the eye, never full before it is earned. */
export function EditionProgressBar({ progress }: { progress: RadarProgress }) {
  const shown = progress.earned ? 100 : Math.max(3, Math.min(99, progress.percent));
  return (
    <div
      role="progressbar"
      aria-label={`Edition ${progress.edition} unlocked`}
      aria-valuemin={0}
      aria-valuemax={100}
      aria-valuenow={progress.percent}
      aria-valuetext={`${progress.percent}%`}
      data-testid="radar-progress-bar"
      className="h-3 w-full overflow-hidden rounded-full bg-kit-track"
    >
      <div className="h-full rounded-full bg-accent-brand" style={{ width: `${shown}%` }} />
    </div>
  );
}

/** The bar and the one sentence under it. The sentence is the server's, word for word. */
export function EditionProgress({ progress, children }: { progress: RadarProgress; children?: ReactNode }) {
  return (
    <div className="space-y-2" data-testid="radar-progress">
      <div className="flex items-baseline justify-between gap-3">
        <span className="text-xs font-black uppercase tracking-wide text-text-secondary-strong">
          Edition {progress.edition}
        </span>
        <span className="text-sm font-black tabular-nums text-text-primary" aria-hidden="true">
          {progress.percent}%
        </span>
      </div>
      <EditionProgressBar progress={progress} />
      <p className="text-sm leading-snug text-text-primary" data-testid="radar-progress-line">
        {progress.line}
      </p>
      {children}
    </div>
  );
}

export const RADAR_PANEL = "rounded-3xl border-2 border-surface-border bg-surface-card p-4";
export const RADAR_PRIMARY =
  "inline-flex min-h-[48px] items-center justify-center rounded-2xl bg-text-primary px-3 text-center text-base font-black text-text-inverse transition-transform active:scale-95";
export const RADAR_QUIET =
  "inline-flex min-h-[48px] items-center justify-center rounded-2xl border-2 border-surface-border bg-surface-card px-3 text-center text-base font-black text-text-primary transition-transform active:scale-95";
