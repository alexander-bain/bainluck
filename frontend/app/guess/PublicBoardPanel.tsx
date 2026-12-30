"use client";

// The board of everybody who played that day.

import { useMemo, useState } from "react";

import { formatDayLabel, formatOrdinal, type PublicBoardResponse } from "@/lib/guess/api";
import { normalizeBlockedBoardName } from "@/lib/guess/storage";
import type { GamePack } from "@/lib/guess/types";

import { SoloBoardInviteCard } from "./BackTomorrowChecklist";
import type { PublicBoardErrorState } from "./BoardErrors";
import {
  AdminHideConfirmStrip,
  BlockedNamesUndoStrip,
  type BoardAdminModerationProps,
  type BoardBlockProps,
  BoardReportConfirmStrip,
  type BoardReportProps,
} from "./BoardModeration";
import { QUIET } from "./playStyles";
import PureLuckFace, { pureLuckResultPose } from "./PureLuckFace";

export function PublicBoardPanel({
  pack,
  isToday,
  board,
  loading,
  error,
  myEntryIds,
  primaryEntryId,
  herePlayerCount,
  playerScoreForLuck = null,
  onPageChange,
  onRetry,
  onSendChallenge,
  challengeCopied = false,
  checklistOpen = false,
  adminModeration,
  boardReport,
  boardBlock,
  groupEntryIds,
}: {
  pack: GamePack;
  isToday: boolean;
  board: PublicBoardResponse | null;
  loading: boolean;
  error: PublicBoardErrorState | null;
  myEntryIds: Set<number>;
  primaryEntryId: number | null;
  herePlayerCount: number;
  playerScoreForLuck?: number | null;
  onPageChange: (nextPage: number) => void;
  onRetry: () => void;
  onSendChallenge?: () => void;
  challengeCopied?: boolean;
  checklistOpen?: boolean;
  adminModeration?: BoardAdminModerationProps;
  boardReport?: BoardReportProps;
  boardBlock?: BoardBlockProps;
  groupEntryIds?: Set<number>;
}) {
  const [openMenuEntryId, setOpenMenuEntryId] = useState<number | null>(null);
  const stepNames = pack.steps.map((s) => s.name);
  const dayLabel = formatDayLabel(pack.id);
  const dayPossessive = isToday ? "today's" : `${dayLabel}'s`;
  const headingText = isToday ? "Everyone today" : `Everyone on ${dayLabel}`;
  const readyBoard =
    board && typeof board.total_count === "number" && Array.isArray(board.entries) ? board : null;
  const isSoloBoard = Boolean(readyBoard && readyBoard.total_count === 1 && readyBoard.entries.length === 1);
  const confirmHere = adminModeration?.confirmTarget?.board === "public" ? adminModeration.confirmTarget : null;
  const reportConfirmHere = boardReport?.confirmTarget?.board === "public" ? boardReport.confirmTarget : null;
  const effectivePrimaryId = readyBoard?.me?.entry_id ?? primaryEntryId ?? null;
  const effectiveMyEntryIds = useMemo(() => {
    const ids = new Set(myEntryIds);
    if (typeof readyBoard?.me?.entry_id === "number" && readyBoard.me.entry_id > 0) {
      ids.add(readyBoard.me.entry_id);
    }
    return ids;
  }, [myEntryIds, readyBoard?.me?.entry_id]);
  const myRankedEntries = useMemo(() => {
    if (!readyBoard) return [];
    const seen = new Map<number, (typeof readyBoard.entries)[number]>();
    for (const entry of readyBoard.entries) {
      if (effectiveMyEntryIds.has(entry.entry_id)) {
        seen.set(entry.entry_id, entry);
      }
    }
    if (readyBoard.me && !seen.has(readyBoard.me.entry_id)) {
      seen.set(readyBoard.me.entry_id, readyBoard.me);
    }
    return Array.from(seen.values()).sort((a, b) => a.rank - b.rank || a.nickname.localeCompare(b.nickname));
  }, [readyBoard, effectiveMyEntryIds]);
  const multiHere = herePlayerCount > 1 || myRankedEntries.length > 1;
  const placeSummary = useMemo(() => {
    if (!readyBoard || isSoloBoard) return null;
    if (multiHere && myRankedEntries.length > 0) {
      return `${myRankedEntries.map((e) => `${e.nickname} finished ${formatOrdinal(e.rank)}`).join(", ")} of ${readyBoard.total_count}.`;
    }
    if (readyBoard.me) {
      return `You finished ${formatOrdinal(readyBoard.me.rank)} of ${readyBoard.total_count}.`;
    }
    return null;
  }, [readyBoard, isSoloBoard, multiHere, myRankedEntries]);
  const { visibleBoardRows, hiddenBlockedNames } = useMemo(() => {
    if (!readyBoard) {
      return {
        visibleBoardRows: [] as Array<
          | { kind: "human"; entry: PublicBoardResponse["entries"][number] }
          | { kind: "pure_luck"; entry: NonNullable<PublicBoardResponse["pure_luck"]> }
        >,
        hiddenBlockedNames: [] as string[],
      };
    }
    const items: Array<
      | { kind: "human"; entry: PublicBoardResponse["entries"][number] }
      | { kind: "pure_luck"; entry: NonNullable<PublicBoardResponse["pure_luck"]> }
    > = [];
    const hiddenNames: string[] = [];
    const hiddenKeys = new Set<string>();
    const pureLuck = readyBoard.pure_luck ?? null;
    const entries = readyBoard.entries;
    const isLastPage = readyBoard.page >= readyBoard.total_pages;
    const includePureLuck = Boolean(
      pureLuck &&
        (entries.length === 0
          ? readyBoard.page === 1
          : (readyBoard.page === 1 || pureLuck.rank >= entries[0].rank) &&
            (isLastPage || pureLuck.rank <= entries[entries.length - 1].rank)),
    );
    let inserted = false;
    for (const entry of entries) {
      const isMine = effectiveMyEntryIds.has(entry.entry_id);
      if (!isMine && boardReport?.reportedEntryIds.has(entry.entry_id)) {
        continue;
      }
      const nameKey = normalizeBlockedBoardName(entry.nickname);
      if (!isMine && nameKey && boardBlock?.blockedKeySet.has(nameKey)) {
        if (!hiddenKeys.has(nameKey)) {
          hiddenKeys.add(nameKey);
          hiddenNames.push(entry.nickname.trim());
        }
        continue;
      }
      if (
        includePureLuck &&
        !inserted &&
        pureLuck &&
        entry.points < pureLuck.points
      ) {
        items.push({ kind: "pure_luck", entry: pureLuck });
        inserted = true;
      }
      items.push({ kind: "human", entry });
    }
    if (includePureLuck && !inserted && pureLuck) {
      items.push({ kind: "pure_luck", entry: pureLuck });
    }
    return { visibleBoardRows: items, hiddenBlockedNames: hiddenNames };
  }, [readyBoard, effectiveMyEntryIds, boardBlock, boardReport]);
  return (
    <section className="rounded-3xl border-2 border-surface-border bg-surface-card p-2.5 sm:p-4 space-y-2.5" data-testid="public-board">
      <div className="flex items-baseline justify-between gap-2">
        <h3 className="text-sm font-black text-text-primary">{headingText}</h3>
        {readyBoard && (
          <span className="shrink-0 whitespace-nowrap text-xs font-bold tabular-nums text-text-secondary" data-testid="public-board-count">
            {readyBoard.total_count} {readyBoard.total_count === 1 ? "game" : "games"}
          </span>
        )}
      </div>

      {confirmHere && adminModeration && (
        <AdminHideConfirmStrip
          target={confirmHere}
          busy={adminModeration.busy}
          error={adminModeration.error}
          onConfirm={adminModeration.onConfirmHide}
          onCancel={adminModeration.onCancelHide}
        />
      )}

      {reportConfirmHere && boardReport && (
        <BoardReportConfirmStrip
          target={reportConfirmHere}
          busy={boardReport.busy}
          error={boardReport.error}
          onConfirm={boardReport.onConfirmReport}
          onCancel={boardReport.onCancelReport}
        />
      )}
      {boardReport?.confirmedBoard === "public" && (
        <p
          className="rounded-2xl border border-surface-border bg-surface-elevated px-3 py-2 text-xs font-semibold text-text-primary"
          role="status"
          data-testid="public-board-report-confirmed"
        >
          Reported and hidden.
        </p>
      )}

      {placeSummary && (
        <p
          className="rounded-2xl border border-surface-border bg-surface-elevated px-3 py-2 text-sm font-black text-text-primary"
          data-testid="public-board-place"
        >
          {placeSummary}
        </p>
      )}

      {error && (
        <div
          role="alert"
          className="rounded-2xl border border-status-loss/35 bg-status-loss/5 p-3 space-y-2"
          data-testid="public-board-error"
        >
          <p className="text-sm font-semibold text-text-primary break-words [overflow-wrap:anywhere]">{error.message}</p>
          {error.canRetry && (
            <button type="button" className={QUIET} onClick={onRetry} data-testid="public-board-retry">
              Try again
            </button>
          )}
        </div>
      )}

      {!error && loading && !readyBoard && (
        <p className="text-sm text-text-secondary" data-testid="public-board-loading">
          Loading {dayPossessive} board…
        </p>
      )}

      {readyBoard && readyBoard.entries.length === 0 && !readyBoard.pure_luck && (
        <div
          role="status"
          className="rounded-2xl border border-surface-border bg-surface-elevated p-3 space-y-2.5"
          data-testid="public-board-empty"
        >
          <p className="text-sm text-text-secondary">
            No finished games saved on {dayPossessive} public board yet.
          </p>
          {(onSendChallenge || isToday) && (
            <div className="flex flex-wrap items-center gap-2">
              {onSendChallenge && (
                <button
                  type="button"
                  className={QUIET}
                  onClick={onSendChallenge}
                  data-testid="public-board-empty-challenge"
                >
                  {challengeCopied ? "Link copied" : "Send to a friend"}
                </button>
              )}
              {isToday && (
                <a
                  href="/guess/rodeo"
                  className={`inline-flex items-center justify-center ${QUIET}`}
                  data-testid="public-board-empty-rodeo"
                >
                  Play the Rodeo
                </a>
              )}
            </div>
          )}
        </div>
      )}

      {readyBoard && isSoloBoard ? (
        <SoloBoardInviteCard
          onSendChallenge={onSendChallenge}
          challengeCopied={challengeCopied}
          checklistOpen={checklistOpen}
          dayPossessive={dayPossessive}
          ownScore={myRankedEntries.some((entry) => entry.entry_id === readyBoard.entries[0]?.entry_id)}
        />
      ) : (
        readyBoard &&
        (readyBoard.entries.length > 0 || Boolean(readyBoard.pure_luck)) && (
          <div className="overflow-x-auto" data-testid="public-board-scroll">
            <table className="w-full text-left" data-testid="public-board-table">
            <thead>
              <tr className="text-xs font-bold min-[390px]:font-black min-[390px]:uppercase tracking-normal min-[390px]:tracking-wide text-text-secondary">
                <th className="pb-1 pr-1 font-bold min-[390px]:font-black">#</th>
                <th className="pb-1 pr-1 font-bold min-[390px]:font-black">Player</th>
                {stepNames.map((name) => (
                  <th key={name} className="pb-1 pl-1 text-right font-bold min-[390px]:font-black whitespace-nowrap">
                    {name}
                  </th>
                ))}
                <th className="pb-1 pl-1 text-right font-bold min-[390px]:font-black whitespace-nowrap">Total</th>
              </tr>
            </thead>
            <tbody>
              {visibleBoardRows.map((row) => {
                if (row.kind === "pure_luck") {
                  const pl = row.entry;
                  return (
                    <tr
                      key="public-board-pure-luck"
                      data-testid="public-board-pure-luck-row"
                      className="border-t border-surface-border align-middle bg-surface-elevated/60"
                    >
                      <td
                        className="py-1.5 pr-1 text-xs font-black tabular-nums text-text-secondary"
                        data-testid="public-board-pure-luck-rank"
                      />
                      <td className="py-1.5 pr-1">
                        <span className="flex flex-wrap items-center gap-x-1.5 gap-y-0.5">
                          <span className="min-w-0 break-words text-xs min-[390px]:text-sm font-bold leading-tight text-text-primary">
                            {pl.nickname}
                          </span>
                          <span
                            data-testid="public-board-pure-luck-pill"
                            className="inline-flex shrink-0 items-center gap-1 rounded-full border border-surface-border bg-surface-card py-0.5 pl-1 pr-2 text-xs font-bold uppercase tracking-wide text-text-secondary"
                          >
                            <PureLuckFace
                              pose={
                                playerScoreForLuck !== null && playerScoreForLuck !== undefined
                                  ? pureLuckResultPose(playerScoreForLuck, pl.points)
                                  : "idle"
                              }
                              size={22}
                            />
                            <span>Random</span>
                          </span>
                        </span>
                      </td>
                      {stepNames.map((stepName, sIdx) => {
                        const pts = pl.step_points?.[sIdx];
                        const lbl = pl.step_labels?.[sIdx];
                        const showCount = Boolean(lbl && pts != null && lbl !== String(pts));
                        return (
                          <td
                            key={`pure-luck:${stepName}`}
                            className="py-1.5 pl-1 text-right whitespace-nowrap tabular-nums"
                          >
                            <span className="block text-xs font-bold text-text-secondary">
                              {pts != null ? pts : (lbl ?? 0)}
                            </span>
                            {showCount && <span className="block text-xs text-text-secondary">{lbl}</span>}
                          </td>
                        );
                      })}
                      <td className="py-1.5 pl-1 text-right text-xs min-[390px]:text-sm font-black tabular-nums text-text-primary">
                        {pl.points}
                      </td>
                    </tr>
                  );
                }
                const entry = row.entry;
                const isPrimary = effectivePrimaryId !== null && entry.entry_id === effectivePrimaryId;
                const isMine = effectiveMyEntryIds.has(entry.entry_id);
                const inGroup = Boolean(groupEntryIds?.has(entry.entry_id));
                const hasReported = Boolean(boardReport && boardReport.reportedEntryIds.has(entry.entry_id));
                const canReportRow = Boolean(boardReport && !isMine && !hasReported);
                const canHideRow = Boolean(adminModeration && !isMine);
                const nameKey = normalizeBlockedBoardName(entry.nickname);
                const canBlockRow = Boolean(boardBlock && !isMine && nameKey && nameKey !== "you");
                const showRowMenu = canReportRow || canHideRow || canBlockRow;
                const menuOpen = showRowMenu && openMenuEntryId === entry.entry_id;
                return (
                  <tr
                    key={entry.entry_id}
                    data-testid={isMine ? "public-board-row-me" : `public-board-row-${entry.entry_id}`}
                    className={`border-t border-surface-border align-top ${
                      isMine ? "bg-surface-elevated" : ""
                    }`}
                  >
                    <td className="py-1.5 pr-1 text-xs font-black tabular-nums text-text-secondary">
                      {entry.rank}
                    </td>
                    <td className="py-1.5 pr-1">
                      <div className="flex items-start justify-between gap-1">
                        <span className="flex flex-wrap items-center gap-x-1.5 gap-y-0.5">
                          <span className="min-w-0 break-words text-xs min-[390px]:text-sm font-bold leading-tight text-text-primary">
                            {isMine && /^Player\s+\d+$/i.test(entry.nickname.trim()) ? "You" : entry.nickname}
                          </span>
                          {isMine && (
                            <span
                              className="shrink-0 rounded-full bg-text-primary px-2 py-0.5 text-xs font-black uppercase tracking-wide text-white"
                              data-testid={multiHere ? "public-board-here-badge" : isPrimary ? "public-board-you-badge" : undefined}
                            >
                              {multiHere || !isPrimary ? "Here" : "You"}
                            </span>
                          )}
                          {inGroup && (
                            <span
                              className="shrink-0 rounded-full border border-surface-border bg-surface-elevated px-2 py-0.5 text-xs font-bold text-text-secondary"
                              data-testid={`public-board-group-tag-${entry.entry_id}`}
                            >
                              your group
                            </span>
                          )}
                          {entry.is_signed_in && (
                            <span
                              className="shrink-0 rounded-full border border-surface-border bg-surface-elevated px-2 py-0.5 text-xs font-bold text-text-secondary"
                              data-testid={`public-board-signed-in-${entry.entry_id}`}
                            >
                              Signed in
                            </span>
                          )}
                        </span>
                        {showRowMenu && (
                          <button
                            type="button"
                            className="inline-flex min-h-[44px] min-w-[44px] shrink-0 items-center justify-center rounded-xl px-1.5 text-sm font-black text-text-secondary hover:bg-surface-elevated hover:text-text-primary active:scale-95"
                            aria-label={`More options for ${entry.nickname}`}
                            aria-expanded={menuOpen}
                            data-testid={`public-row-menu-${entry.entry_id}`}
                            onClick={() => setOpenMenuEntryId((prev) => (prev === entry.entry_id ? null : entry.entry_id))}
                          >
                            ⋯
                          </button>
                        )}
                      </div>
                      {hasReported && (
                        <p
                          className="mt-1 text-xs font-semibold text-text-secondary-strong"
                          role="status"
                          data-testid={`public-reported-${entry.entry_id}`}
                        >
                          Reported. Thank you.
                        </p>
                      )}
                      {menuOpen && (
                        <div
                          role="menu"
                          data-testid={`public-row-menu-panel-${entry.entry_id}`}
                          className="mt-1 inline-flex flex-nowrap items-center gap-1 whitespace-nowrap rounded-2xl border border-surface-border bg-surface-card p-1"
                        >
                          {canBlockRow && (
                            <button
                              type="button"
                              role="menuitem"
                              className="inline-flex min-h-[44px] min-w-[44px] items-center justify-center rounded-xl px-2.5 text-xs font-bold text-text-secondary-strong hover:bg-surface-elevated hover:text-text-primary active:scale-95"
                              aria-label={`Block ${entry.nickname}`}
                              onClick={() => {
                                setOpenMenuEntryId(null);
                                boardBlock!.onBlockName(entry.nickname);
                              }}
                              data-testid={`public-block-${entry.entry_id}`}
                            >
                              Block
                            </button>
                          )}
                          {canReportRow && (
                            <button
                              type="button"
                              role="menuitem"
                              className="inline-flex min-h-[44px] min-w-[44px] items-center justify-center rounded-xl px-2.5 text-xs font-bold text-text-secondary-strong hover:bg-surface-elevated hover:text-text-primary active:scale-95"
                              aria-label={`Report ${entry.nickname}`}
                              onClick={() => {
                                setOpenMenuEntryId(null);
                                boardReport!.onRequestReport({
                                  board: "public",
                                  entryId: entry.entry_id,
                                  nickname: entry.nickname,
                                });
                              }}
                              data-testid={`public-report-${entry.entry_id}`}
                            >
                              Report
                            </button>
                          )}
                          {canHideRow && (
                            <button
                              type="button"
                              role="menuitem"
                              className="inline-flex min-h-[44px] min-w-[44px] items-center rounded-xl border border-surface-border px-3 text-xs font-bold text-text-secondary hover:bg-surface-elevated hover:text-text-primary active:scale-95"
                              onClick={() => {
                                setOpenMenuEntryId(null);
                                adminModeration!.onRequestHide({
                                  board: "public",
                                  entryId: entry.entry_id,
                                  nickname: entry.nickname,
                                });
                              }}
                              data-testid={`public-hide-${entry.entry_id}`}
                            >
                              Hide
                            </button>
                          )}
                        </div>
                      )}
                    </td>
                    {stepNames.map((stepName, sIdx) => {
                      const pts = entry.step_points?.[sIdx];
                      const lbl = entry.step_labels?.[sIdx];
                      const showCount = Boolean(lbl && pts != null && lbl !== String(pts));
                      return (
                        <td
                          key={`${entry.entry_id}:${stepName}`}
                          className="py-1.5 pl-1 text-right text-xs font-bold whitespace-nowrap tabular-nums text-text-secondary"
                        >
                          <span className="block">{pts != null ? pts : (lbl ?? 0)}</span>
                          {showCount && <span className="block font-normal">{lbl}</span>}
                        </td>
                      );
                    })}
                    <td className="py-1.5 pl-1 text-right text-xs min-[390px]:text-sm font-black tabular-nums text-text-primary">
                      {entry.points}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
        )
      )}

      {boardBlock && (
        <BlockedNamesUndoStrip
          names={hiddenBlockedNames}
          onUnblock={boardBlock.onUnblockName}
          testIdPrefix="public"
        />
      )}

      {readyBoard && readyBoard.total_pages > 1 && (
        <div className="flex items-center justify-between gap-2 pt-1" data-testid="public-board-pager">
          <button
            type="button"
            className={QUIET}
            disabled={readyBoard.page <= 1 || loading}
            onClick={() => onPageChange(readyBoard.page - 1)}
            data-testid="public-board-prev"
          >
            Previous
          </button>
          <span className="text-xs font-bold tabular-nums text-text-secondary" data-testid="public-board-page-label">
            Page {readyBoard.page} of {readyBoard.total_pages}
          </span>
          <button
            type="button"
            className={QUIET}
            disabled={readyBoard.page >= readyBoard.total_pages || loading}
            onClick={() => onPageChange(readyBoard.page + 1)}
            data-testid="public-board-next"
          >
            Next
          </button>
        </div>
      )}
    </section>
  );
}
