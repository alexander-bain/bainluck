"use client";

// The chance you are back tomorrow, and what you say it is.

import { ACCOUNT_SAVE_RETRY_COPY } from "@/lib/guess/sync";
import type { ReturnSelfForecast } from "@/lib/guess/returnForecast";

import { PANEL } from "./playStyles";

export function ReturnForecastCard({
  forecast,
  selfForecast,
  onChooseSelf,
  selfForecastPending = false,
  onRetrySelfForecast,
  showSelfForecast = false,
  checklist = null,
  className = PANEL,
}: {
  forecast: { pct: number | null; basis: string };
  selfForecast: ReturnSelfForecast | null;
  onChooseSelf: (val: ReturnSelfForecast) => void;
  selfForecastPending?: boolean;
  onRetrySelfForecast?: () => void;
  showSelfForecast?: boolean;
  checklist?: React.ReactNode;
  className?: string;
}) {
  const hasNumber = forecast.pct !== null;
  if (!hasNumber && !showSelfForecast) {
    return null;
  }

  const selfPrompt = (
    <>
      <div className="text-xs font-black text-text-primary">Back tomorrow?</div>
      <div className="mt-2 grid grid-cols-3 gap-2">
        {(
          [
            { value: "yes", label: "Yes" },
            { value: "maybe", label: "Maybe" },
            { value: "no", label: "No" },
          ] as const
        ).map((opt) => {
          const selected = selfForecast === opt.value;
          return (
            <button
              key={opt.value}
              type="button"
              aria-pressed={selected}
              onClick={() => onChooseSelf(opt.value)}
              data-testid={`return-self-${opt.value}`}
              className={`min-h-[44px] rounded-2xl border-2 px-2 text-sm font-black active:scale-95 ${
                selected
                  ? "border-text-primary bg-text-primary text-white"
                  : "border-surface-border bg-surface-card text-text-primary"
              }`}
            >
              {opt.label}
            </button>
          );
        })}
      </div>
      {selfForecastPending && onRetrySelfForecast && (
        <button
          type="button"
          onClick={onRetrySelfForecast}
          data-testid="return-forecast-sync-retry"
          className="mt-2 min-h-[44px] text-xs font-bold text-accent-danger underline underline-offset-2"
        >
          {ACCOUNT_SAVE_RETRY_COPY}
        </button>
      )}
    </>
  );

  if (!hasNumber) {
    return (
      <section className={className} data-testid="return-self-forecast">
        {selfPrompt}
        {selfForecast === "yes" ? checklist : null}
      </section>
    );
  }

  return (
    <section className={className} data-testid="return-forecast-card">
      <div className="flex items-baseline justify-between gap-2">
        <span className="text-sm font-black text-text-primary">Chance you&apos;re back tomorrow</span>
        <span className="text-lg font-black tabular-nums text-text-primary" data-testid="return-forecast-pct">
          {forecast.pct}%
        </span>
      </div>
      <p className="mt-1 text-sm font-medium text-text-primary" data-testid="return-forecast-basis">
        {forecast.basis}
      </p>
      {showSelfForecast && (
        <div className="mt-3 border-t border-surface-border pt-3" data-testid="return-self-forecast">
          {selfPrompt}
          {selfForecast === "yes" ? checklist : null}
        </div>
      )}
    </section>
  );
}
