// These two summaries describe the published pregame price. They do not
// belong to the page's market cohort or change with its filters.
const horizons = ["30d+", "7–30d", "1–7d", "<24h"] as const;
const sources = {
  betting: "Sportsbooks",
  kalshi: "Kalshi",
  polymarket: "Polymarket",
  espn: "ESPN",
  stat_model: "Stat models",
};

function record(value: unknown): Record<string, unknown> | undefined {
  if (value && typeof value === "object" && !Array.isArray(value)) {
    return value as Record<string, unknown>;
  }
}

function published(value: unknown, key: string) {
  const group = record(value);
  if (group?.status === "unavailable") return "unavailable" as const;
  if (group?.price_basis !== "published_pregame_home_win") return;
  const rows = record(group[key]);
  if (!rows) return;
  const floor = group.minimum_n;
  if (floor !== undefined && (typeof floor !== "number" || !Number.isSafeInteger(floor))) return;
  return { rows, minimum: Math.max(50, typeof floor === "number" ? floor : 50) };
}

function score(value: unknown): value is number {
  return typeof value === "number" && value >= 0 && value <= 1;
}

function Result({ row, minimum, paired }: {
  row: unknown;
  minimum: number;
  paired: boolean;
}) {
  const cell = record(row);
  const n = cell?.n;
  const unavailable = <td colSpan={2} className="text-right text-text-secondary-strong">Unavailable</td>;
  if (typeof n !== "number" || !Number.isSafeInteger(n) || n < 0) {
    return <td colSpan={3} className="text-right text-text-secondary-strong">Unavailable</td>;
  }
  const count = <td className="text-right">{n.toLocaleString("en-US")}</td>;
  if (n < minimum || cell?.status === "withheld_low_n") {
    return <>{count}<td colSpan={2} className="text-right text-text-secondary-strong">Withheld</td></>;
  }
  if (cell?.status !== "reported") return <>{count}{unavailable}</>;
  if (!paired) {
    const { avg_prob, actual } = cell;
    if (!score(avg_prob) || !score(actual)) return <>{count}{unavailable}</>;
    return <>{count}
      <td className="text-right">{(avg_prob * 100).toFixed(1)}%</td>
      <td className="text-right font-semibold">{(actual * 100).toFixed(1)}%</td>
    </>;
  }
  const { blend, source } = record(cell.brier) ?? {};
  if (!score(blend) || !score(source)) return <>{count}{unavailable}</>;
  // Compare at display precision so an apparent tie never has a winner.
  const left = blend.toFixed(4);
  const right = source.toFixed(4);
  const better = "text-right font-semibold text-kit-accent";
  return <>{count}
    <td className={left < right ? better : "text-right"}>{left}</td>
    <td className={right < left ? better : "text-right"}>{right}</td>
  </>;
}

function GameTable({ data, paired }: {
  data: NonNullable<ReturnType<typeof published>>;
  paired: boolean;
}) {
  const title = paired ? "Our Combined Forecast vs. Individual Sources" : "Accuracy by Time Remaining";
  if (data === "unavailable") {
    return (
      <section className="rounded-xl border border-surface-border bg-surface-card p-4 sm:p-5">
        <h2 className="text-title-3 text-text-primary">{title}</h2>
        <p role="status" className="mt-1 text-sm text-text-secondary-strong">
          Settled game results are temporarily unavailable. Try again later.
        </p>
      </section>
    );
  }
  const rows = paired ? Object.entries(sources) : horizons.map(key => [key, key]);
  if (!rows.some(([key]) => record(data.rows[key]))) return null;
  const headers = paired ? ["Source", "Games", "Ours", "Theirs"] : ["Time", "Games", "Forecast", "Won"];
  return (
    <section className="rounded-xl border border-surface-border bg-surface-card p-4 sm:p-5">
      <p className="mb-1 text-xs font-semibold uppercase tracking-wide text-kit-accent">Settled games · Pregame</p>
      <h2 className="text-title-3 text-text-primary">{title}</h2>
      <p className="mb-4 mt-1 text-sm leading-relaxed text-text-secondary-strong">
        {paired
          ? "Each row compares our home win probability with one source in the same final pregame forecast. Lower Brier scores are better."
          : "How often did the home team win? Compare its average forecast with the win rate. Time is measured to settlement."}
      </p>
      <table className="w-full text-left text-sm tabular-nums text-text-primary" aria-label={title}>
        <thead className="text-xs text-text-secondary-strong">
          <tr>{headers.map((label, i) => (
            <th key={label} scope="col" className={i ? "pb-2 pl-1 text-right font-medium" : "pb-2 font-medium"}>{label}</th>
          ))}</tr>
        </thead>
        <tbody>{rows.map(([key, label]) => (
          <tr key={key} className="border-t border-surface-border">
            <th scope="row" className="py-3 font-medium">{label}</th>
            <Result row={data.rows[key]} minimum={data.minimum} paired={paired} />
          </tr>
        ))}</tbody>
      </table>
      <p className="rounded-lg bg-surface-deep p-3 text-xs leading-relaxed text-text-secondary-strong">
        {paired
          ? "Each source covers a different set of games. Compare across a row only."
          : "Each game counts once per time window, using its last published pregame forecast in that window."}
        {" "}Results cover up to 500 decisive games in each of three 30-day windows. We withhold scores below {data.minimum} games. Market filters do not apply.
      </p>
    </section>
  );
}

export default function SettledGames({ payload }: { payload: unknown }) {
  const body = record(payload);
  const time = published(body?.by_horizon, "cells");
  const comparison = published(body?.blended_vs_sources, "sources");
  return <>
    {time && <GameTable data={time} paired={false} />}
    {comparison && <GameTable data={comparison} paired />}
  </>;
}
