"use client";

// Reporting, blocking and hiding a name on a board.

import { useState } from "react";

import type { AdminHiddenEntry } from "@/lib/guess/api";
import { normalizeBlockedBoardName } from "@/lib/guess/storage";

import { PANEL } from "./playStyles";

export interface AdminHideTarget {
  board: "group" | "public";
  entryId: number;
  nickname: string;
}

export interface BoardAdminModerationProps {
  confirmTarget: AdminHideTarget | null;
  busy: boolean;
  error: string | null;
  onRequestHide: (target: AdminHideTarget) => void;
  onConfirmHide: () => void;
  onCancelHide: () => void;
}

export function AdminHideConfirmStrip({
  target,
  busy,
  error,
  onConfirm,
  onCancel,
}: {
  target: AdminHideTarget;
  busy: boolean;
  error: string | null;
  onConfirm: () => void;
  onCancel: () => void;
}) {
  return (
    <div
      className="mt-2 rounded-2xl border-2 border-surface-border bg-surface-elevated p-3"
      data-testid="admin-hide-confirm"
      role="region"
      aria-label={`Hide ${target.nickname}`}
    >
      <p className="text-sm font-bold text-text-primary">
        Hide {target.nickname} from both boards?
      </p>
      {error && <p className="mt-1 text-xs font-semibold text-accent-danger">{error}</p>}
      <div className="mt-2 flex flex-wrap gap-2">
        <button
          type="button"
          className="min-h-[36px] rounded-xl bg-text-primary px-3 text-xs font-black text-white disabled:opacity-50"
          disabled={busy}
          onClick={onConfirm}
          data-testid="admin-hide-confirm-yes"
        >
          {busy ? "Hiding…" : "Confirm hide"}
        </button>
        <button
          type="button"
          className="min-h-[36px] rounded-xl border border-surface-border bg-surface-card px-3 text-xs font-bold text-text-primary disabled:opacity-50"
          disabled={busy}
          onClick={onCancel}
          data-testid="admin-hide-confirm-cancel"
        >
          Cancel
        </button>
      </div>
    </div>
  );
}

export interface BoardReportTarget {
  board: "group" | "public";
  entryId: number;
  nickname: string;
}

export interface BoardReportProps {
  reportedEntryIds: Set<number>;
  confirmTarget: BoardReportTarget | null;
  confirmedBoard: "group" | "public" | null;
  busy: boolean;
  error: string | null;
  onRequestReport: (target: BoardReportTarget) => void;
  onConfirmReport: () => void;
  onCancelReport: () => void;
}

export interface BoardBlockProps {
  blockedNames: string[];
  blockedKeySet: Set<string>;
  onBlockName: (name: string) => void;
  onUnblockName: (name: string) => void;
}

export function BlockedNamesUndoStrip({
  names,
  onUnblock,
  testIdPrefix,
}: {
  names: string[];
  onUnblock: (name: string) => void;
  testIdPrefix: string;
}) {
  const [showNames, setShowNames] = useState(false);
  if (names.length === 0) return null;
  const label =
    names.length === 1
      ? "1 name hidden on this device."
      : `${names.length} names hidden on this device.`;
  return (
    <div
      className="mt-2 rounded-2xl border border-surface-border bg-surface-elevated px-3 py-2"
      data-testid={`${testIdPrefix}-blocked-strip`}
      role="status"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span className="text-xs font-semibold text-text-secondary">{label}</span>
        {names.length === 1 ? (
          <button
            type="button"
            onClick={() => onUnblock(names[0])}
            data-testid={`${testIdPrefix}-unblock`}
            className="inline-flex min-h-[44px] items-center rounded-xl border border-surface-border bg-surface-card px-3 text-xs font-bold text-text-primary hover:bg-surface-hover active:scale-95"
          >
            Unblock
          </button>
        ) : (
          <button
            type="button"
            onClick={() => setShowNames((v) => !v)}
            data-testid={`${testIdPrefix}-unblock-toggle`}
            className="inline-flex min-h-[44px] items-center rounded-xl border border-surface-border bg-surface-card px-3 text-xs font-bold text-text-primary hover:bg-surface-hover active:scale-95"
          >
            {showNames ? "Hide" : "Manage"}
          </button>
        )}
      </div>
      {names.length > 1 && showNames && (
        <div className="mt-2 flex flex-wrap gap-2">
          {names.map((name) => {
            const key = normalizeBlockedBoardName(name);
            return (
              <button
                key={key}
                type="button"
                onClick={() => onUnblock(name)}
                data-testid={`${testIdPrefix}-unblock-${key}`}
                aria-label={`Unblock ${name}`}
                className="inline-flex min-h-[44px] items-center rounded-xl border border-surface-border bg-surface-card px-2.5 text-xs font-bold text-text-primary hover:bg-surface-hover active:scale-95"
              >
                Unblock {name}
              </button>
            );
          })}
        </div>
      )}
    </div>
  );
}

export function BoardReportConfirmStrip({
  target,
  busy,
  error,
  onConfirm,
  onCancel,
}: {
  target: BoardReportTarget;
  busy: boolean;
  error: string | null;
  onConfirm: () => void;
  onCancel: () => void;
}) {
  return (
    <div
      className="mt-2 rounded-2xl border-2 border-surface-border bg-surface-elevated p-3"
      data-testid="board-report-confirm"
      role="region"
      aria-label={`Report ${target.nickname}`}
    >
      <p className="text-sm font-bold text-text-primary">
        Report {target.nickname} for review?
      </p>
      {error && (
        <p className="mt-1 text-xs font-semibold text-text-primary" role="alert" data-testid="board-report-error">
          {error}
        </p>
      )}
      <div className="mt-2 flex flex-wrap gap-2">
        <button
          type="button"
          className="min-h-[44px] rounded-xl bg-text-primary px-4 text-xs font-black text-white disabled:opacity-50"
          disabled={busy}
          onClick={onConfirm}
          data-testid="board-report-confirm-yes"
        >
          {busy ? "Sending…" : "Report name"}
        </button>
        <button
          type="button"
          className="min-h-[44px] rounded-xl border border-surface-border bg-surface-card px-4 text-xs font-bold text-text-primary disabled:opacity-50"
          disabled={busy}
          onClick={onCancel}
          data-testid="board-report-confirm-cancel"
        >
          Cancel
        </button>
      </div>
    </div>
  );
}

export function AdminHiddenPanel({
  isToday,
  dayLabel,
  entries,
  busyId,
  error,
  onUnhide,
}: {
  isToday: boolean;
  dayLabel: string;
  entries: AdminHiddenEntry[];
  busyId: number | null;
  error: string | null;
  onUnhide: (entryId: number) => void;
}) {
  if (entries.length === 0 && !error) return null;
  return (
    <section className={`${PANEL} space-y-2`} data-testid="admin-hidden-panel">
      <div className="flex items-baseline justify-between gap-2">
        <h3 className="text-sm font-black text-text-primary">
          {isToday ? "Hidden today" : `Hidden on ${dayLabel}`}
        </h3>
        <span className="text-xs font-bold tabular-nums text-text-secondary">{entries.length}</span>
      </div>
      {error && <p className="text-xs font-semibold text-accent-danger">{error}</p>}
      <ul className="space-y-1.5">
        {entries.map((entry) => (
          <li
            key={entry.entry_id}
            className="flex items-center justify-between gap-2 rounded-2xl border border-surface-border bg-surface-elevated px-3 py-2"
            data-testid={`admin-hidden-row-${entry.entry_id}`}
          >
            <div className="min-w-0">
              <div className="break-words [overflow-wrap:anywhere] text-sm font-bold text-text-primary">
                {entry.nickname}
              </div>
              <div className="text-xs text-text-secondary">{entry.points} points</div>
            </div>
            <button
              type="button"
              className="min-h-[36px] shrink-0 rounded-xl border border-surface-border bg-surface-card px-3 text-xs font-bold text-text-primary disabled:opacity-50"
              disabled={busyId === entry.entry_id}
              onClick={() => onUnhide(entry.entry_id)}
              data-testid={`admin-unhide-${entry.entry_id}`}
            >
              {busyId === entry.entry_id ? "Putting back…" : "Put back"}
            </button>
          </li>
        ))}
      </ul>
    </section>
  );
}
