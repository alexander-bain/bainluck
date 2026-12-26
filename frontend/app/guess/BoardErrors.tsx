"use client";

// What a board says when it could not be read.

import { GuessApiError } from "@/lib/guess/api";

import { PANEL, QUIET } from "./playStyles";

export interface BoardErrorState {
  title: string;
  message: string;
  canRetry: boolean;
  showDailyLink: boolean;
}

export function toInitialBoardError(raw: string | null): BoardErrorState | null {
  if (!raw) return null;
  return {
    title: "Could not load the group board.",
    message: raw,
    canRetry: true,
    showDailyLink: true,
  };
}

export function describeGroupBoardError(err: unknown): BoardErrorState {
  if (err instanceof GuessApiError && err.status === 404) {
    return {
      title: "Group not found.",
      message: "That group link could not be found. Play today's cards to start a fresh group board.",
      canRetry: false,
      showDailyLink: true,
    };
  }
  if (err instanceof GuessApiError && err.status === 410) {
    return {
      title: "Group expired.",
      message: "That group link has expired. Play today's cards to start a fresh group board.",
      canRetry: false,
      showDailyLink: true,
    };
  }
  if (err instanceof GuessApiError && err.status === 429) {
    return {
      title: "Too many requests.",
      message: "Too many requests from here right now. Wait a moment and try again.",
      canRetry: true,
      showDailyLink: true,
    };
  }
  return {
    title: "Could not load the group board.",
    message: "Could not load the group board right now.",
    canRetry: true,
    showDailyLink: true,
  };
}

export interface PublicBoardErrorState {
  message: string;
  canRetry: boolean;
}

export function describePublicBoardError(err: unknown, dayPossessive: string): PublicBoardErrorState {
  if (err instanceof GuessApiError && err.status === 404) {
    return {
      message: "This board could not be found.",
      canRetry: false,
    };
  }
  if (err instanceof GuessApiError && err.status === 410) {
    return {
      message: "This board is no longer open.",
      canRetry: false,
    };
  }
  if (err instanceof GuessApiError && err.status === 429) {
    return {
      message: "Too many requests from here right now. Wait a moment and try again.",
      canRetry: true,
    };
  }
  return {
    message: `Could not load ${dayPossessive} board right now.`,
    canRetry: true,
  };
}

export function BoardErrorBanner({
  error,
  canRetry,
  onRetry,
  onLeaveGroup,
}: {
  error: BoardErrorState;
  canRetry: boolean;
  onRetry: () => void;
  onLeaveGroup?: () => void;
}) {
  return (
    <div className={PANEL} data-testid="board-error" role="alert">
      <div className="text-sm font-black text-text-primary break-words [overflow-wrap:anywhere]" data-testid="board-error-title">
        {error.title}
      </div>
      <p className="mt-1 text-sm text-text-secondary break-words [overflow-wrap:anywhere]">{error.message}</p>
      {(canRetry || (error.showDailyLink && onLeaveGroup)) && (
        <div className="mt-3 flex flex-wrap items-center gap-2">
          {canRetry && (
            <button type="button" className={QUIET} onClick={onRetry} data-testid="board-retry">
              Try again
            </button>
          )}
          {error.showDailyLink && onLeaveGroup && (
            <button
              type="button"
              className={QUIET}
              onClick={onLeaveGroup}
              data-testid="board-error-daily-link"
            >
              Play today&apos;s cards
            </button>
          )}
        </div>
      )}
    </div>
  );
}
