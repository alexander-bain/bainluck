import type { FigureTruth } from "@/lib/evals/truth";

const stats = [
  { label: "Points", listed: 465, held: 465, shown: 451 },
  { label: "Rebounds", listed: 532, held: 532, shown: 507 },
  { label: "Assists", listed: 414, held: 414, shown: 351 },
];

export const KALSHI_NBA_COVERAGE = {
  stats,
  games: 11,
  listed: stats.reduce((total, stat) => total + stat.listed, 0),
  held: stats.reduce((total, stat) => total + stat.held, 0),
  shown: stats.reduce((total, stat) => total + stat.shown, 0),
  pregameMarks: 1199,
  missingFromPlayerRows: [
    { label: "Unshown with no chance on the market page", count: 17 },
    { label: "Unshown with a chance outside the display band", count: 66 },
    { label: "Unshown with a chance inside the display band", count: 19 },
  ],
  truth: {
    kind: "last_run",
    asOf: "2026-12-02T14:57:27Z",
    source: {
      label: "Kalshi NBA player-line read",
      href: "https://github.com/alexander-bain/bainluck/issues/14070#issuecomment-7349529917",
    },
  } satisfies FigureTruth,
};
