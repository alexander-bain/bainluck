"use client";

import { ATLAS_STATE_COPY } from "@/components/atlas/atlasStateCopy";
import type { GameMarketsResponse } from "@/lib/api";
import {
  PERIOD_ROW_SUM_NOTE,
  buildGameLineBrowserRows,
  type NormalizedOutcomeLeg,
} from "@/lib/gameLineBrowserRows";
import { formatProbabilityPercent } from "@/lib/probabilityDisplay";
import { isPregameStatus, isSettledStatus } from "@/lib/settledQuote";
import MarketBrowser from "./MarketBrowser";

function renderOutcomeStatus(
  leg: NormalizedOutcomeLeg,
  { settled, atlasMode }: { settled: boolean; atlasMode: boolean },
) {
  if (leg.verdict != null) {
    return (
      <span
        data-testid="outcome-verdict"
        data-verdict={leg.verdict}
        className={
          leg.verdict === "won"
            ? "font-mono tabular-nums font-bold text-emerald-600"
            : "font-mono tabular-nums text-text-muted"
        }
      >
        {atlasMode
          ? leg.verdict === "won"
            ? ATLAS_STATE_COPY.wonWithCheck
            : ATLAS_STATE_COPY.lostWithCross
          : leg.verdict === "won"
            ? "Won"
            : "Lost"}
      </span>
    );
  }
  if (leg.probability != null) {
    return (
      <strong className="font-mono tabular-nums whitespace-nowrap">
        {settled ? "Last quote " : ""}
        {formatProbabilityPercent(leg.probability, { open: !settled })}
      </strong>
    );
  }
  if (leg.stale && atlasMode && !settled) {
    return (
      <span
        className="text-xs text-text-secondary whitespace-nowrap"
        data-testid="atlas-no-recent-probability"
      >
        {ATLAS_STATE_COPY.noRecentPrice}
      </span>
    );
  }
  return null;
}

/** The original quoted lines remain reachable when a family has no map. */
export default function GameLineBrowser({
  data,
  status,
  sport,
  atlasMode = false,
}: {
  data: GameMarketsResponse;
  status?: string;
  sport?: string | null;
  atlasMode?: boolean;
}) {
  const settled = isSettledStatus(status);
  const live = !settled && !isPregameStatus(status);
  const now = Date.now();
  const rows = buildGameLineBrowserRows({
    data,
    status,
    sport,
    now,
    settled,
    live,
  });
  const notTotal100Keys = new Set(
    rows.filter((row) => row.notTotal100).map((row) => row.key),
  );

  const items = rows.map((row) => ({
    key: row.key,
    group: row.group,
    search: row.search,
    content: (
      <div
        className="py-3 border-b border-surface-border"
        data-quote={row.anyStale ? "stale" : undefined}
        data-period={row.periodKey ?? undefined}
      >
        <div className="text-sm font-medium">{row.title}</div>
        {row.outcomes.length === 1 ? (
          <div className="flex justify-between gap-4 mt-1 text-sm">
            <span>{row.outcomes[0].label}</span>
            {renderOutcomeStatus(row.outcomes[0], { settled, atlasMode })}
          </div>
        ) : (
          <div className="flex flex-wrap items-baseline gap-x-5 gap-y-1.5 mt-1.5 text-sm">
            {row.outcomes.map((leg) => (
              <span
                key={leg.key}
                className="inline-flex items-baseline gap-1.5 whitespace-nowrap"
              >
                <span className="text-text-secondary">{leg.label}</span>
                {renderOutcomeStatus(leg, { settled, atlasMode })}
              </span>
            ))}
          </div>
        )}
      </div>
    ),
  }));

  if (!items.length) return null;
  return (
    <details className="rounded-xl border border-surface-border bg-surface-card p-4">
      <summary className="cursor-pointer min-h-11 text-sm font-semibold">
        Team scoring &amp; period lines
      </summary>
      <MarketBrowser
        label="Quoted lines"
        items={items}
        footer={(visible) =>
          visible.some((item) => notTotal100Keys.has(item.key)) ? (
            <p
              data-testid="period-row-sum-note"
              className="mt-3 text-xs text-text-secondary"
            >
              {PERIOD_ROW_SUM_NOTE}
            </p>
          ) : null
        }
      />
    </details>
  );
}
