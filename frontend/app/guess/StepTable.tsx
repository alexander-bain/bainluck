"use client";

// Everybody's score step by step, on the results.

import { useState } from "react";

import { timeLabel } from "@/lib/guess/engine";
import { normalizeBlockedBoardName } from "@/lib/guess/storage";
import type { GamePack } from "@/lib/guess/types";

import {
  AdminHideConfirmStrip,
  BlockedNamesUndoStrip,
  type BoardAdminModerationProps,
  type BoardBlockProps,
  BoardReportConfirmStrip,
  type BoardReportProps,
} from "./BoardModeration";
import { percent } from "./DailyBoard";
import PureLuckFace, { type PureLuckPose } from "./PureLuckFace";

export interface StepRow {
  entryId: number | null;
  isMine: boolean;
  isHouse: boolean;
  name: string;
  dot: string;
  /** True for someone whose game came in the link. */
  earlier: boolean;
  /** True when this stored/link row matches the friend who sent the link (`?n=`). */
  isSender?: boolean;
  /** Each step's score as the player reads it: "4 of 5", or points. */
  labels: string[];
  /** Points earned in each step, or null when not played. */
  stepPoints: (number | null)[];
  /** Seconds spent deciding in each step; 0 when not timed (the Coin, an older link). */
  times: number[];
  total: number;
  /** Our estimate of this player's chance to finish first, or null when it is not shown. */
  chance: number | null;
}

/** Every player's score step by step. `shown` is how many steps have been played. */
export function StepTable({
  pack,
  rows,
  shown,
  pureLuckPose = "idle",
  adminModeration,
  boardReport,
  boardBlock,
  hiddenBlockedNames = [],
}: {
  pack: GamePack;
  rows: StepRow[];
  shown: number;
  pureLuckPose?: PureLuckPose;
  adminModeration?: BoardAdminModerationProps;
  boardReport?: BoardReportProps;
  boardBlock?: BoardBlockProps;
  hiddenBlockedNames?: string[];
}) {
  const steps = pack.steps.slice(0, shown);
  const [openMenuKey, setOpenMenuKey] = useState<string | null>(null);
  const confirmHere = adminModeration?.confirmTarget?.board === "group" ? adminModeration.confirmTarget : null;
  const reportConfirmHere = boardReport?.confirmTarget?.board === "group" ? boardReport.confirmTarget : null;
  const visibleRows: StepRow[] = [];
  const mergedHiddenNames = [...hiddenBlockedNames];
  const hiddenSeenKeys = new Set(hiddenBlockedNames.map((n) => normalizeBlockedBoardName(n)).filter(Boolean));
  for (const row of rows) {
    const isMineRow = !row.earlier && !row.isHouse;
    const nameKey = normalizeBlockedBoardName(row.name);
    if (!row.isHouse && !isMineRow && row.entryId !== null && boardReport?.reportedEntryIds.has(row.entryId)) {
      continue;
    }
    if (!row.isHouse && !isMineRow && nameKey && boardBlock?.blockedKeySet.has(nameKey)) {
      if (!hiddenSeenKeys.has(nameKey)) {
        hiddenSeenKeys.add(nameKey);
        mergedHiddenNames.push(row.name.trim());
      }
      continue;
    }
    visibleRows.push(row);
  }
  return (
    <div className="rounded-3xl border-2 border-surface-border bg-surface-card p-2.5 sm:p-4 overflow-x-auto" data-testid="step-table">
      {confirmHere && adminModeration && (
        <div className="mb-2">
          <AdminHideConfirmStrip
            target={confirmHere}
            busy={adminModeration.busy}
            error={adminModeration.error}
            onConfirm={adminModeration.onConfirmHide}
            onCancel={adminModeration.onCancelHide}
          />
        </div>
      )}
      {reportConfirmHere && boardReport && (
        <div className="mb-2">
          <BoardReportConfirmStrip
            target={reportConfirmHere}
            busy={boardReport.busy}
            error={boardReport.error}
            onConfirm={boardReport.onConfirmReport}
            onCancel={boardReport.onCancelReport}
          />
        </div>
      )}
      {boardReport?.confirmedBoard === "group" && (
        <p
          className="mb-2 rounded-2xl border border-surface-border bg-surface-elevated px-3 py-2 text-xs font-semibold text-text-primary"
          role="status"
          data-testid="group-board-report-confirmed"
        >
          Reported and hidden.
        </p>
      )}
      <table className="w-full text-left">
        <thead>
          <tr className="text-xs font-bold min-[390px]:font-black min-[390px]:uppercase tracking-normal min-[390px]:tracking-wide text-text-secondary">
            <th className="pb-1 pr-1 font-bold min-[390px]:font-black">Your group</th>
            {steps.map((step) => (
              <th key={step.name} className="pb-1 pl-1 text-right font-bold min-[390px]:font-black whitespace-nowrap">
                {step.name}
              </th>
            ))}
            {shown > 1 && <th className="pb-1 pl-1 text-right font-bold min-[390px]:font-black whitespace-nowrap">Total</th>}
          </tr>
        </thead>
        <tbody>
          {visibleRows.map((row, rowIdx) => {
            const isMineRow = !row.earlier && !row.isHouse;
            const entryId = row.entryId;
            const menuKey = entryId !== null ? `id:${entryId}` : `row:${rowIdx}:${normalizeBlockedBoardName(row.name)}`;
            const rowTestKey = entryId !== null ? String(entryId) : String(rowIdx);
            const hasReported = Boolean(boardReport && entryId !== null && boardReport.reportedEntryIds.has(entryId));
            const canReportRow = Boolean(boardReport && !row.isHouse && entryId !== null && !row.isMine && !hasReported);
            const canHideRow = Boolean(adminModeration && !row.isHouse && entryId !== null && !row.isMine);
            const nameKey = normalizeBlockedBoardName(row.name);
            const canBlockRow = Boolean(boardBlock && !row.isHouse && !isMineRow && !row.isMine && nameKey && nameKey !== "you");
            const showRowMenu = canBlockRow || (entryId !== null && (canReportRow || canHideRow));
            const menuOpen = showRowMenu && openMenuKey === menuKey;
            return (
              <tr
                key={row.isHouse ? "house-row" : row.entryId !== null ? `entry-${row.entryId}` : `player-${row.name}-${rowIdx}`}
                data-testid={isMineRow ? "step-table-row-me" : undefined}
                data-sender={row.isSender ? "yes" : undefined}
                className={`border-t border-surface-border align-top ${isMineRow ? "bg-surface-elevated" : ""}`}
              >
              <td className="py-1.5 pr-1">
                <div className="flex items-start justify-between gap-1">
                  <div className="min-w-0">
                    <span className="flex flex-wrap items-center gap-x-1.5 gap-y-0.5">
                      {row.isHouse ? (
                        <PureLuckFace pose={pureLuckPose} size={22} />
                      ) : (
                        <span className={`h-2.5 w-2.5 shrink-0 rounded-full ${row.dot}`} aria-hidden="true" />
                      )}
                      <span className="min-w-0 break-words text-xs min-[390px]:text-sm font-bold leading-tight text-text-primary">
                        {row.name}
                      </span>
                    </span>
                    {row.earlier && (
                      <span className="block pl-4 text-xs text-text-secondary">
                        {row.isSender ? "sent the link" : "played earlier"}
                      </span>
                    )}
                    {row.chance !== null && <span className="block pl-4 text-xs tabular-nums text-text-secondary">{percent(row.chance)} to win</span>}
                  </div>
                  {showRowMenu && (
                    <button
                      type="button"
                      className="inline-flex min-h-[44px] min-w-[44px] shrink-0 items-center justify-center rounded-xl px-1.5 text-sm font-black text-text-secondary hover:bg-surface-elevated hover:text-text-primary active:scale-95"
                      aria-label={`More options for ${row.name}`}
                      aria-expanded={menuOpen}
                      data-testid={`group-row-menu-${rowTestKey}`}
                      onClick={() => setOpenMenuKey((prev) => (prev === menuKey ? null : menuKey))}
                    >
                      ⋯
                    </button>
                  )}
                </div>
                {hasReported && entryId !== null && (
                  <p
                    className="mt-1 pl-4 text-xs font-semibold text-text-secondary-strong"
                    role="status"
                    data-testid={`group-reported-${entryId}`}
                  >
                    Reported. Thank you.
                  </p>
                )}
                {menuOpen && (
                  <div
                    role="menu"
                    data-testid={`group-row-menu-panel-${rowTestKey}`}
                    className="mt-1 inline-flex flex-nowrap items-center gap-1 whitespace-nowrap rounded-2xl border border-surface-border bg-surface-card p-1"
                  >
                    {canBlockRow && (
                      <button
                        type="button"
                        role="menuitem"
                        className="inline-flex min-h-[44px] min-w-[44px] items-center justify-center rounded-xl px-2.5 text-xs font-bold text-text-secondary-strong hover:bg-surface-elevated hover:text-text-primary active:scale-95"
                        aria-label={`Block ${row.name}`}
                        onClick={() => {
                          setOpenMenuKey(null);
                          boardBlock!.onBlockName(row.name);
                        }}
                        data-testid={`group-block-${rowTestKey}`}
                      >
                        Block
                      </button>
                    )}
                    {canReportRow && entryId !== null && (
                      <button
                        type="button"
                        role="menuitem"
                        className="inline-flex min-h-[44px] min-w-[44px] items-center justify-center rounded-xl px-2.5 text-xs font-bold text-text-secondary-strong hover:bg-surface-elevated hover:text-text-primary active:scale-95"
                        aria-label={`Report ${row.name}`}
                        onClick={() => {
                          setOpenMenuKey(null);
                          boardReport!.onRequestReport({
                            board: "group",
                            entryId,
                            nickname: row.name,
                          });
                        }}
                        data-testid={`group-report-${entryId}`}
                      >
                        Report
                      </button>
                    )}
                    {canHideRow && entryId !== null && (
                      <button
                        type="button"
                        role="menuitem"
                        className="inline-flex min-h-[44px] min-w-[44px] items-center justify-center rounded-xl border border-surface-border px-2.5 text-xs font-bold text-text-secondary hover:bg-surface-elevated hover:text-text-primary active:scale-95"
                        onClick={() => {
                          setOpenMenuKey(null);
                          adminModeration!.onRequestHide({
                            board: "group",
                            entryId,
                            nickname: row.name,
                          });
                        }}
                        data-testid={`group-hide-${entryId}`}
                      >
                        Hide
                      </button>
                    )}
                  </div>
                )}
              </td>
              {steps.map((step, s) => {
                const pts = row.stepPoints[s];
                const countLabel = row.labels[s];
                const showCountSubLabel = countLabel !== "–" && pts !== null && countLabel !== String(pts);
                return (
                  <td key={step.name} className="py-1.5 pl-1 text-right">
                    <span className="block whitespace-nowrap text-xs min-[390px]:text-sm font-black tabular-nums text-text-primary">
                      {pts !== null ? pts : "–"}
                    </span>
                    {showCountSubLabel && (
                      <span className="block whitespace-nowrap text-xs tabular-nums text-text-secondary">{countLabel}</span>
                    )}
                    {row.times[s] > 0 && <span className="block text-xs tabular-nums text-text-secondary">{timeLabel(row.times[s])}</span>}
                  </td>
                );
              })}
              {shown > 1 && <td className="py-1.5 pl-1 text-right text-xs min-[390px]:text-sm font-black tabular-nums text-text-primary">{row.total}</td>}
            </tr>
            );
          })}
        </tbody>
      </table>
      <p className="mt-2 text-sm text-text-secondary">
        The time is how long you took to decide. It is not part of the score.
        {visibleRows.some((row) => row.chance !== null) && " The chance to win is our estimate, from the cards so far."}
      </p>
      {boardBlock && (
        <BlockedNamesUndoStrip
          names={mergedHiddenNames}
          onUnblock={boardBlock.onUnblockName}
          testIdPrefix="group"
        />
      )}
    </div>
  );
}
