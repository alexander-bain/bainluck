import Link from "next/link";

import type { RadarProgress, RadarStep, RadarTakeaway } from "@/lib/probabilityRadar";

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

/** The takeaway: one sentence, large, and the bars that show it. */
export function Takeaway({ takeaway }: { takeaway: RadarTakeaway }) {
  const { title, bars, basis } = takeaway;
  return (
    <div data-testid="radar-takeaway">
      <p className="text-balance text-2xl font-black leading-tight text-text-primary" data-testid="radar-takeaway-title">
        {title}
      </p>
      {bars.length > 0 && (
        <dl className="mt-3 space-y-1.5">
          {bars.map((bar, index) => (
            <div key={bar.label} className="flex items-center gap-2.5 text-sm font-bold text-text-primary" data-testid="radar-bar">
              <dt className="w-[5.5rem] shrink-0 leading-tight">{bar.label}</dt>
              <dd className="flex min-w-0 flex-1 items-center gap-2.5">
                <span className="h-3 min-w-0 flex-1 overflow-hidden rounded-full bg-kit-track" aria-hidden="true">
                  {bar.percent !== null && (
                    <span
                      className={`block h-full rounded-full ${index > 0 ? "bg-text-muted" : trails(bars) ? "bg-accent-warning" : "bg-accent-brand"}`}
                      style={{ width: `${Math.max(3, bar.percent)}%` }}
                    />
                  )}
                </span>
                <span className="w-24 shrink-0 whitespace-nowrap text-right">
                  <span className="text-lg font-black tabular-nums">{bar.percent === null ? "?" : `${bar.percent}%`}</span>
                  {bar.percent !== null && ` ${bar.word}`}
                </span>
              </dd>
            </div>
          ))}
        </dl>
      )}
      {basis && <p className="mt-2 text-sm leading-snug text-text-secondary-strong">{basis}</p>}
    </div>
  );
}

/** The first bar is shorter than the one it is measured against. */
const trails = ([first, second]: RadarTakeaway["bars"]) =>
  first?.percent != null && second?.percent != null && first.percent < second.percent;

/** The bar toward the next edition. Never empty to the eye, never full before it is earned. */
export function EditionProgressBar({ progress }: { progress: RadarProgress }) {
  const shown = progress.earned ? 100 : Math.max(3, Math.min(99, progress.percent));
  return (
    <div
      role="progressbar"
      aria-label={progress.edition === 1 ? "Your first edition" : "Your next edition"}
      aria-valuemin={0}
      aria-valuemax={100}
      aria-valuenow={progress.percent}
      aria-valuetext={progress.count ?? `${progress.percent}%`}
      data-testid="radar-progress-bar"
      className="h-3 w-full overflow-hidden rounded-full bg-surface-border"
    >
      <div className="h-full rounded-full bg-text-primary" style={{ width: `${shown}%` }} />
    </div>
  );
}

/** The next edition: what is left, the bar, and the rule behind it. The words are the server's. */
export function EditionProgress({ progress }: { progress: RadarProgress }) {
  return (
    <div className="space-y-2" data-testid="radar-progress">
      <div className="flex items-baseline justify-between gap-3 text-sm font-black text-text-primary">
        <span>{progress.edition === 1 ? "Your first edition" : "Your next edition"}</span>
        <span className="shrink-0 tabular-nums" data-testid="radar-progress-count">
          {progress.count ?? `${progress.percent}%`}
        </span>
      </div>
      <EditionProgressBar progress={progress} />
      <p className="text-sm leading-snug text-text-secondary-strong" data-testid="radar-progress-line">
        {progress.line}
      </p>
    </div>
  );
}

const OLDER_BUTTONS: Record<RadarStep["kind"], string> = {
  daily: "Play today's Daily",
  grade: "Grade pairs",
  game: "Play the Rodeo",
};
const buttonWords = (step: RadarStep) => step.button ?? OLDER_BUTTONS[step.kind];

/** One thing to do next, as the only button. Any other way is a line under it. */
export function NextStep({ steps }: { steps: RadarStep[] }) {
  const [next, other] = steps;
  if (!next) return null;
  const otherWords = other ? buttonWords(other) : "";
  return (
    <div data-testid="radar-steps">
      <Link href={next.href} className={`${RADAR_PRIMARY} w-full`}>
        {buttonWords(next)}
      </Link>
      {other && (
        <p className="-mb-2 text-center text-sm text-text-secondary-strong">
          or{" "}
          <Link
            href={other.href}
            className="inline-flex min-h-[44px] items-center font-bold text-text-primary underline underline-offset-4"
          >
            {otherWords.charAt(0).toLowerCase() + otherWords.slice(1)}
          </Link>
        </p>
      )}
    </div>
  );
}

export const RADAR_PANEL = "rounded-3xl border-2 border-surface-border bg-surface-card p-4";
export const RADAR_PRIMARY =
  "inline-flex min-h-[48px] items-center justify-center rounded-2xl bg-text-primary px-3 text-center text-base font-black text-text-inverse transition-transform active:scale-95";
export const RADAR_QUIET =
  "inline-flex min-h-[48px] items-center justify-center rounded-2xl border-2 border-surface-border bg-surface-card px-3 text-center text-base font-black text-text-primary transition-transform active:scale-95";
