"use client";

import Figure from "@/components/evals/Figure";
import TruthChip from "@/components/evals/TruthChip";
import {
  DAILY_RANKING_COPY as COPY,
  DAILY_RANKING_MEASURES,
  DAILY_RANKING_VERDICTS,
  isDailyRankingWin,
  readDailyRankingDays,
  type DailyRankingDay,
} from "@/lib/evals/dailyRanking";
import type { FigureTruth } from "@/lib/evals/truth";

export interface DailyRankingProps {
  data?: unknown;
  error?: boolean;
  loading?: boolean;
}

export function DailyResult({ row }: { row: DailyRankingDay }) {
  const truth: FigureTruth = {
    kind: "last_run",
    asOf: row.day,
    source: { href: "/api/evals/daily-ranking", label: COPY.sourceLabel },
  };
  const win = isDailyRankingWin(row);

  return (
    <article
      data-testid={`daily-ranking-day-${row.day}`}
      data-truth-scope="last_run"
      data-daily-ranking-decision={row.decision}
      data-daily-ranking-win={win ? "true" : "false"}
      className="space-y-2 border-t border-surface-border pt-3"
    >
      <TruthChip truth={truth} />
      <table className="w-full table-fixed text-right text-sm tabular-nums text-text-primary">
        <caption className="sr-only">{COPY.caption}</caption>
        <thead className="text-caption text-text-secondary">
          <tr>
            <th scope="col" className="w-2/5 text-left">
              {COPY.columnLabel}
            </th>
            <th scope="col">{COPY.championLabel}</th>
            <th scope="col">{COPY.challengerLabel}</th>
          </tr>
        </thead>
        <tbody>
          {DAILY_RANKING_MEASURES.map(([key, label]) => (
            <tr
              key={key}
              className={key === "great_20" ? "bg-surface-deep text-base font-semibold" : ""}
            >
              <th className="py-1.5 text-left font-medium" scope="row">
                {label}
              </th>
              {(["champion", "challenger"] as const).map((side) => {
                const counts = row[side];
                return (
                  <td key={side} className="py-1.5 pr-1">
                    {counts !== null ? (
                      <Figure truth={truth} value={String(counts[key])}>
                        {String(counts[key])}
                      </Figure>
                    ) : (
                      <span
                        data-testid={`daily-ranking-unscored-${row.day}-${side}-${key}`}
                        className="text-caption text-text-secondary"
                      >
                        {COPY.unscoredLabel}
                      </span>
                    )}
                  </td>
                );
              })}
            </tr>
          ))}
        </tbody>
      </table>
      <p className={win ? "text-sm font-semibold text-text-primary" : "text-sm text-text-primary"}>
        {DAILY_RANKING_VERDICTS[row.decision]}
      </p>
      <p className="text-caption text-text-secondary">
        <Figure truth={truth} value={`${row.graded}/${row.eligible}`}>
          {`${row.graded} of ${row.eligible}`}
        </Figure>{" "}
        {COPY.gradedSuffix}
      </p>
    </article>
  );
}

export default function DailyRanking({ data, error = false, loading = false }: DailyRankingProps) {
  if (loading) {
    return (
      <p role="status" className="text-sm text-text-secondary">
        {COPY.loadingLabel}
      </p>
    );
  }
  const days = data !== undefined ? readDailyRankingDays(data) : null;
  if (error || (data !== undefined && !days)) {
    return (
      <p role="status" className="text-sm text-text-secondary">
        {COPY.unavailableLabel}
      </p>
    );
  }
  if (!days) {
    return null;
  }

  return (
    <div data-testid="evals-daily-ranking" className="space-y-3">
      <h3 className="text-caption font-semibold text-text-primary">{COPY.heading}</h3>
      {days.length > 0 ? (
        <>
          <DailyResult row={days[0]} />
          {days.length > 1 && (
            <details>
              <summary className="cursor-pointer py-2 text-sm text-accent-brand">
                {COPY.earlierDaysLabel}
              </summary>
              {days.slice(1).map((day) => (
                <DailyResult key={day.day} row={day} />
              ))}
            </details>
          )}
          <p className="text-caption text-text-secondary">{COPY.footnote}</p>
        </>
      ) : (
        <p className="text-sm text-text-secondary">{COPY.emptyLabel}</p>
      )}
    </div>
  );
}
