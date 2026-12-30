/**
 * #16554: who finishes #1, #2 and #3 on one list, side by side.
 *
 * `rankTable` decides whether the board is complete. When it is not, this draws no part of it, only
 * `otherwise`: the card that the surface already has for #1. The card names no source, no time and
 * no number of contenders; a surface that shows them puts them around it.
 */

import { ArrowUpRight } from "lucide-react";
import Link from "next/link";
import { useId, type ReactNode } from "react";

import { QuietFillPercentBox } from "@/components/discover/QuietFillPercentBox";
import { rankTable, type RankBoard } from "@/lib/rankTable";

export default function RankTableCard({ board, otherwise = null }: { board: RankBoard; otherwise?: ReactNode }) {
  const titleId = useId();
  const table = rankTable(board);
  if (!table) return <>{otherwise}</>;

  return (
    <article aria-labelledby={titleId} className="rounded-2xl border border-surface-border bg-surface-card p-4">
      <h3 id={titleId} className="text-base font-semibold leading-snug text-text-primary">
        {table.title}
      </h3>
      <p className="mt-0.5 text-sm text-text-secondary">{table.period} · Chance of each place</p>

      {/* Three places fit a card on a phone. With larger text the numbers scroll, and the names stay.
          `relative` keeps the words for screen readers inside, or they would widen the page. */}
      <div className="relative mt-2 overflow-x-auto">
        <table
          aria-labelledby={titleId}
          className="w-full table-fixed border-collapse text-left"
          style={{ minWidth: `${5.75 + 3.5 * table.columns.length}rem` }}
        >
          <thead>
            <tr>
              <th scope="col" className="sticky left-0 z-10 bg-surface-card pr-2 text-xs font-medium text-text-secondary">
                {table.subject}
              </th>
              {table.columns.map(({ label, marketId }) => (
                <th key={label} scope="col" className="w-14 pl-1">
                  <Link
                    href={`/futures/${marketId}`}
                    prefetch={false}
                    className="flex min-h-11 items-center justify-end gap-0.5 rounded-md pr-1 font-mono text-sm font-semibold text-text-primary underline-offset-4 hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring"
                  >
                    {label}
                    <span className="sr-only"> market</span>
                    <ArrowUpRight size={12} aria-hidden="true" className="text-text-secondary" />
                  </Link>
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {table.rows.map((row) => (
              <tr key={row.key} className="border-t border-surface-border">
                <th scope="row" className="sticky left-0 z-10 bg-surface-card py-2 pr-2 font-normal">
                  <span className="flex items-center gap-2 [container-type:inline-size]">
                    {/* A narrow card keeps the words of a name whole and leaves the picture out. */}
                    {row.art && <span className="shrink-0 [@container(max-width:6.5rem)]:hidden">{row.art}</span>}
                    <span className="min-w-0 [overflow-wrap:anywhere]">
                      <span className="block text-sm font-medium leading-snug text-text-primary">{row.name}</span>
                      {row.detail && <span className="block text-xs leading-snug text-text-secondary">{row.detail}</span>}
                    </span>
                  </span>
                </th>
                {row.cells.map((cell, i) => (
                  <td key={table.columns[i].label} className="py-2 pl-1">
                    <QuietFillPercentBox
                      fullWidth
                      percent={cell.percent}
                      tone={cell.leads ? "emerald" : "slate"}
                      className="h-9"
                      testId="rank-chance"
                    >
                      <span
                        className={`font-mono text-sm tabular-nums ${
                          cell.leads ? "font-bold text-text-primary" : "font-medium text-text-secondary-strong"
                        }`}
                      >
                        {cell.label}
                      </span>
                      {cell.leads && <span className="sr-only">, highest</span>}
                    </QuietFillPercentBox>
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <p className="mt-2 text-xs leading-relaxed text-text-secondary">
        Listed by chance of #1
        {table.elsewhere.map(({ label, highest }) => ` · The highest chance of ${label}, ${highest}, is not in this table`)}
      </p>
    </article>
  );
}
