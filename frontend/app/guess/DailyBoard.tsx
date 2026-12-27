"use client";

// The board above every card of the Daily, and the two charts of the game so far.

import type { GuessSkillProfile } from "@/lib/guess/skillProfile";
import { pointsByCard, standings } from "@/lib/guess/engine";
import type { GamePack, PlayerEntry } from "@/lib/guess/types";
import { winChanceHistory } from "@/lib/guess/winChance";

import { LineChart, type ChartSeries } from "./GameCharts";
import PureLuckFace, { type PureLuckPose } from "./PureLuckFace";

export const DOTS = [
  "bg-emerald-600",
  "bg-violet-600",
  "bg-amber-500",
  "bg-sky-600",
  "bg-rose-500",
  "bg-teal-600",
  "bg-fuchsia-600",
  "bg-orange-500",
];
const LINES = [
  "text-emerald-600",
  "text-violet-600",
  "text-amber-500",
  "text-sky-600",
  "text-rose-500",
  "text-teal-600",
  "text-fuchsia-600",
  "text-orange-500",
];
export const HOUSE_DOT = "bg-text-muted";
const HOUSE_LINE = "text-text-muted";

const CHART_LINES = 8;

// The chance of winning is an estimate from played-out games, so
// it never prints a flat 0% or 100% while cards are still to come.
export function percent(value: number): string {
  if (value >= 0.995) return "99%+";
  if (value < 0.005) return "<1%";
  return `${Math.round(value * 100)}%`;
}

export interface BoardRow {
  name: string;
  points: number;
  chance: number | null;
  dot: string;
  pureLuckPose?: PureLuckPose;
  /** True for the player whose guess this is, when several people share the phone. */
  turn: boolean;
}

/** The board that is always there: every player's points, and our estimate of their chance to win. */
export function buildChartData(
  pack: GamePack,
  people: PlayerEntry[],
  board: PlayerEntry[],
  playedCount: number,
  ownEntryIdSet?: Set<number>,
  entrySkills?: readonly (GuessSkillProfile | null)[],
) {
  const clamped = Math.max(0, Math.min(pack.cards.length, playedCount));
  const charted = standings(pack, board, clamped).slice(0, CHART_LINES).map((s) => s.entry);
  const chartLabelOf = (entry: PlayerEntry) => {
    if (entry.from === "house") return entry.name;
    const eid = entry.entryId ?? null;
    const isOwn = entry.from === "here" || (eid !== null && Boolean(ownEntryIdSet?.has(eid)));
    if (isOwn && /^Player\s+\d+$/i.test(entry.name.trim())) return "You";
    return entry.name;
  };
  const colorOf = (entry: PlayerEntry) => {
    if (entry.from === "house") return HOUSE_LINE;
    const i = people.findIndex((p) => p.name === entry.name);
    return LINES[(i < 0 ? 0 : i) % LINES.length];
  };
  const pointSeries: ChartSeries[] = charted.map((entry) => {
    const by = pointsByCard(pack, entry).slice(0, clamped);
    const running = [0];
    by.forEach((p) => running.push(running[running.length - 1] + p));
    return { name: chartLabelOf(entry), values: running, color: colorOf(entry), dashed: entry.from === "house" };
  });
  const history = winChanceHistory(pack, board, clamped, entrySkills);
  const chanceSeries: ChartSeries[] = charted.map((entry) => {
    const at = board.findIndex((b) => b.name === entry.name);
    return { name: chartLabelOf(entry), values: history.map((h) => (h[at] ?? 0) * 100), color: colorOf(entry), dashed: entry.from === "house" };
  });
  const topPoints = Math.max(20, ...pointSeries.map((s) => s.values[s.values.length - 1] ?? 0));
  return { pointSeries, chanceSeries, topPoints };
}

export function GameChartsPair({
  pointSeries,
  chanceSeries,
  topPoints,
  roundAt,
  showChance,
}: {
  pointSeries: ChartSeries[];
  chanceSeries: ChartSeries[];
  topPoints: number;
  roundAt: number;
  showChance: boolean;
}) {
  return (
    <>
      <LineChart title="Points, card by card" series={pointSeries} yMax={topPoints} yLabel={(v) => String(Math.round(v))} roundAt={roundAt} />
      {showChance && (
        <LineChart
          title="Chance of winning, card by card"
          note="Our estimate after each card, from the cards played so far."
          series={chanceSeries}
          yMax={100}
          yLabel={(v) => `${Math.round(v)}%`}
          roundAt={roundAt}
        />
      )}
    </>
  );
}

export function GameBoardWithGraphs({
  rows,
  pack,
  people,
  board,
  done,
  canToggle,
  open,
  onToggle,
  ownEntryIdSet,
  boardSkills,
}: {
  rows: BoardRow[];
  pack: GamePack;
  people: PlayerEntry[];
  board: PlayerEntry[];
  done: number;
  canToggle: boolean;
  open: boolean;
  onToggle: () => void;
  ownEntryIdSet?: Set<number>;
  boardSkills?: readonly (GuessSkillProfile | null)[];
}) {
  const chartData = canToggle && open ? buildChartData(pack, people, board, done, ownEntryIdSet, boardSkills) : null;
  return (
    <>
      <Board rows={rows} onToggleGraphs={canToggle ? onToggle : undefined} graphsOpen={open} />
      {chartData && (
        <div className="space-y-2" data-testid="board-graphs-panel">
          <GameChartsPair
            pointSeries={chartData.pointSeries}
            chanceSeries={chartData.chanceSeries}
            topPoints={chartData.topPoints}
            roundAt={pack.perRound}
            showChance={board.length > 1}
          />
        </div>
      )}
    </>
  );
}

function Board({
  rows,
  onToggleGraphs,
  graphsOpen,
}: {
  rows: BoardRow[];
  onToggleGraphs?: () => void;
  graphsOpen?: boolean;
}) {
  if (rows.length === 0) return null;
  const twoUp = rows.length === 2;
  return (
    <ol
      className="sticky top-14 z-40 -mx-1 flex flex-wrap gap-1.5 bg-surface-deep px-1 py-1.5"
      data-testid="board"
      aria-label="The board"
    >
      {rows.map((row, idx) => {
        const isLong = row.name.length > 14;
        const chipContent = twoUp ? (
          <>
            <span className="flex w-full flex-wrap items-center justify-between gap-x-1.5 gap-y-0.5">
              <span className={isLong ? "flex min-w-0 items-center gap-1.5" : "flex items-center gap-1.5"}>
                {row.pureLuckPose ? (
                  <PureLuckFace pose={row.pureLuckPose} size={22} />
                ) : (
                  <span className={`h-2.5 w-2.5 shrink-0 rounded-full ${row.dot}`} aria-hidden="true" />
                )}
                <span
                  className={
                    isLong
                      ? "min-w-0 [overflow-wrap:anywhere] text-sm font-bold text-text-primary"
                      : "text-sm font-bold text-text-primary"
                  }
                >
                  {row.name}
                </span>
              </span>
              <span className="shrink-0 text-sm font-black tabular-nums text-text-primary">{row.points}</span>
            </span>
            {row.chance !== null && (
              <span className="pl-4 text-xs font-bold tabular-nums text-text-secondary">
                {percent(row.chance)} to win
              </span>
            )}
          </>
        ) : (
          <>
            {row.pureLuckPose ? (
              <PureLuckFace pose={row.pureLuckPose} size={22} />
            ) : (
              <span className={`h-2.5 w-2.5 shrink-0 rounded-full ${row.dot}`} aria-hidden="true" />
            )}
            <span
              className={
                isLong
                  ? "min-w-0 [overflow-wrap:anywhere] text-sm font-bold text-text-primary"
                  : "text-sm font-bold text-text-primary"
              }
            >
              {row.name}
            </span>
            <span className="shrink-0 text-sm font-black tabular-nums text-text-primary">{row.points}</span>
            {row.chance !== null && (
              <span
                className={
                  isLong
                    ? "text-xs font-bold tabular-nums text-text-secondary"
                    : "whitespace-nowrap text-xs font-bold tabular-nums text-text-secondary"
                }
              >
                {percent(row.chance)} to win
              </span>
            )}
          </>
        );
        const chipBase = twoUp
          ? "flex min-h-[44px] flex-col items-start justify-center gap-0.5 rounded-2xl border-2 bg-surface-card px-2.5 py-1.5 text-left"
          : isLong
            ? "flex min-h-[44px] min-w-0 max-w-full flex-wrap items-center gap-1.5 rounded-2xl border-2 bg-surface-card py-1.5 pl-2.5 pr-3"
            : "flex shrink-0 items-center gap-1.5 rounded-full border-2 bg-surface-card py-1 pl-2 pr-3";
        const borderTone = row.turn ? "border-text-primary" : "border-surface-border";
        const itemLayout = twoUp ? "flex-1 basis-0 min-w-0" : isLong ? "min-w-0 max-w-full" : "shrink-0";
        if (onToggleGraphs) {
          return (
            <li
              key={row.name}
              className={itemLayout}
              data-turn={row.turn ? "yes" : undefined}
            >
              <button
                type="button"
                onClick={onToggleGraphs}
                aria-expanded={Boolean(graphsOpen)}
                data-testid={idx === 0 ? "board-chip-toggle" : `board-chip-${idx}`}
                className={`${chipBase} ${twoUp ? "w-full " : ""}${borderTone} cursor-pointer`}
              >
                {chipContent}
              </button>
            </li>
          );
        }
        return (
          <li
            key={row.name}
            className={`${chipBase} ${twoUp ? "flex-1 basis-0 min-w-0 " : ""}${borderTone}`}
            data-turn={row.turn ? "yes" : undefined}
          >
            {chipContent}
          </li>
        );
      })}
    </ol>
  );
}
