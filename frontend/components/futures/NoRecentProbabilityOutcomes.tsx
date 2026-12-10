import React from "react";
import { ATLAS_STATE_COPY } from "@/components/atlas/atlasStateCopy";

export interface NoRecentOutcomeItem {
  key: string | number;
  name: string;
  history?: { selected: boolean; toggle: () => void };
}

interface Props {
  outcomes: readonly NoRecentOutcomeItem[];
  hasListedOutcomes: boolean;
  testId: string;
  className?: string;
  resolved?: boolean;
  outOutcomes?: readonly NoRecentOutcomeItem[];
}

function renderOutcomeName({ name, history }: NoRecentOutcomeItem) {
  if (!history) return name;
  return (
    <button
      type="button"
      data-testid="futures-folded-outcome-history"
      data-outcome-name={name}
      aria-label={`Show history for ${name}`}
      aria-pressed={history.selected}
      onClick={history.toggle}
      className="text-left underline decoration-surface-border underline-offset-4 hover:decoration-text-primary"
    >
      {name}
    </button>
  );
}

export function NoRecentProbabilityOutcomes({
  outcomes, hasListedOutcomes, testId, className, resolved = false, outOutcomes = [],
}: Props) {
  if (!resolved && !hasListedOutcomes && outOutcomes.length > 0 && outcomes.length > 0) {
    const outSummary = outOutcomes.length === 1 ? "1 is out" : `${outOutcomes.length} are out`;
    return (
      <div data-testid={testId} className={className}>
        <p data-testid="futures-no-recent-probability" className="text-sm font-medium text-text-secondary">
          {ATLAS_STATE_COPY.noRecentPrice}
        </p>
        <ul
          data-testid="futures-in-play-outcomes"
          className="mt-3 divide-y divide-surface-border border-t border-surface-border text-sm text-text-primary"
        >
          {outcomes.map((item) => (
            <li key={item.key} className="py-2.5">
              {renderOutcomeName(item)}
            </li>
          ))}
        </ul>
        <details data-testid="futures-out-outcomes" className="mt-2">
          <summary className="cursor-pointer select-none py-3 text-sm font-medium text-text-secondary">
            {outSummary}
          </summary>
          <ul className="mt-1 space-y-2 text-sm text-text-secondary">
            {outOutcomes.map((item) => (
              <li key={item.key}>
                {renderOutcomeName(item)}
              </li>
            ))}
          </ul>
        </details>
      </div>
    );
  }

  if (outcomes.length === 0) return null;
  const others = outcomes.length === 1 ? "1 other" : `${outcomes.length} others`;
  const summary = resolved
    ? `More outcomes (${outcomes.length})`
    : hasListedOutcomes
      ? `${others}: no recent probability`
      : ATLAS_STATE_COPY.noRecentPrice;
  return (
    <details data-testid={testId} className={className}>
      <summary className="cursor-pointer select-none py-3 text-sm font-medium text-text-secondary">
        {summary}
      </summary>
      <ul className="mt-1 space-y-2 text-sm text-text-primary">
        {outcomes.map((item) => (
          <li key={item.key}>
            {renderOutcomeName(item)}
          </li>
        ))}
      </ul>
    </details>
  );
}
