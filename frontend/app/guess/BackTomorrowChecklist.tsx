"use client";

import { VerdictCircleMark } from "./CardReveal";

/**
 * Call 252 (#15229): kept off until the App Store's version carries the game.
 * When false, the website draws a 2-row list ("1 of 2"); when true, 3 rows ("1 of 3").
 */
export const SHOW_WEBSITE_GET_APP_ROW = false;

/** Decision 728 / Call 252 copy kept in one place so any line can be edited safely. */
export const BACK_TOMORROW_CHECKLIST_COPY = {
  heading: "Get set for tomorrow",
  signIn: {
    id: "sign-in",
    title: "Sign in",
    line: "Unlocks the Rodeo and Showdown, and keeps your scores day to day.",
    button: "Sign in",
  },
  getApp: {
    id: "get-app",
    title: "Get the app",
    line: "It tells you when a new game is ready.",
    button: "Get the app",
  },
  challenge: {
    id: "challenge",
    title: "Challenge a friend",
    line: "Same 15 cards. Bragging rights.",
    button: "Send",
  },
} as const;

export interface ChecklistDoneState {
  challenge?: boolean;
  getApp?: boolean;
}

const CHECKLIST_STORAGE_PREFIX = "bainluck_guess_checklist_v1:";

export function loadChecklistDone(packId: string): ChecklistDoneState {
  if (typeof window === "undefined") return {};
  try {
    const raw = window.localStorage.getItem(`${CHECKLIST_STORAGE_PREFIX}${packId}`);
    if (!raw) return {};
    const parsed = JSON.parse(raw) as ChecklistDoneState;
    return {
      challenge: Boolean(parsed?.challenge),
      getApp: Boolean(parsed?.getApp),
    };
  } catch {
    return {};
  }
}

export function saveChecklistDone(packId: string, patch: ChecklistDoneState): ChecklistDoneState {
  const next = { ...loadChecklistDone(packId), ...patch };
  if (typeof window !== "undefined") {
    try {
      window.localStorage.setItem(`${CHECKLIST_STORAGE_PREFIX}${packId}`, JSON.stringify(next));
    } catch {
      // Ignore storage errors cleanly.
    }
  }
  return next;
}

/** Call 247 / Decision 728 checklist opened in place after a "Yes" to "Back tomorrow?". */
export function BackTomorrowChecklist({
  isAuthenticated,
  challengeDone,
  challengeCopied = false,
  getAppDone = false,
  showGetAppRow = SHOW_WEBSITE_GET_APP_ROW,
  onSignIn,
  onGetApp,
  onSendChallenge,
}: {
  isAuthenticated: boolean;
  challengeDone: boolean;
  challengeCopied?: boolean;
  getAppDone?: boolean;
  showGetAppRow?: boolean;
  onSignIn: () => void;
  onGetApp?: () => void;
  onSendChallenge: () => void;
}) {
  const rows = [
    {
      ...BACK_TOMORROW_CHECKLIST_COPY.signIn,
      done: isAuthenticated,
      onAction: onSignIn,
    },
    ...(showGetAppRow
      ? [
          {
            ...BACK_TOMORROW_CHECKLIST_COPY.getApp,
            done: getAppDone,
            onAction: onGetApp ?? (() => {}),
          },
        ]
      : []),
    {
      ...BACK_TOMORROW_CHECKLIST_COPY.challenge,
      done: challengeDone,
      onAction: onSendChallenge,
    },
  ];
  const doneCount = rows.filter((r) => r.done).length;

  return (
    <div
      className="mt-3 border-t border-surface-border pt-3 space-y-2.5"
      data-testid="back-tomorrow-checklist"
    >
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <span className="text-base font-black text-text-primary">
          {BACK_TOMORROW_CHECKLIST_COPY.heading}
        </span>
        <span
          className="rounded-full bg-surface-elevated px-2.5 py-0.5 text-xs font-black tabular-nums text-text-primary"
          data-testid="back-tomorrow-checklist-count"
        >
          {doneCount} of {rows.length}
        </span>
      </div>
      <ul className="space-y-2">
        {rows.map((row) => (
          <li
            key={row.id}
            data-testid={`checklist-row-${row.id}`}
            data-done={row.done ? "yes" : "no"}
            className="flex flex-wrap items-center justify-between gap-2.5 rounded-2xl border border-surface-border bg-surface-elevated/50 px-3 py-2.5"
          >
            <div className="flex min-w-[180px] flex-1 items-start gap-2.5">
              {row.done ? (
                <VerdictCircleMark
                  outcome="right"
                  testId={`checklist-mark-${row.id}`}
                />
              ) : (
                <span
                  aria-hidden="true"
                  data-testid={`checklist-mark-${row.id}`}
                  className="mt-[0.15em] inline-flex h-[1.15em] w-[1.15em] shrink-0 rounded-full border-2 border-surface-border bg-surface-card"
                />
              )}
              <div className="min-w-0 flex-1">
                <div className="text-sm font-black leading-snug text-text-primary">
                  {row.title}
                </div>
                <p className="mt-0.5 text-sm font-medium leading-snug text-text-primary">
                  {row.line}
                </p>
              </div>
            </div>
            {!row.done ? (
              <button
                type="button"
                onClick={row.onAction}
                data-testid={`checklist-btn-${row.id}`}
                className="min-h-[44px] shrink-0 rounded-xl bg-text-primary px-4 text-sm font-black text-white active:scale-95"
              >
                {row.button}
              </button>
            ) : row.id === "challenge" && challengeCopied ? (
              <span
                className="shrink-0 text-sm font-black text-accent-brand"
                data-testid="checklist-copied-challenge"
              >
                Link copied
              </span>
            ) : null}
          </li>
        ))}
      </ul>
    </div>
  );
}

/** #15234 / Decision 728: a board with one player draws no table, showing row 3's invitation once. */
export function SoloBoardInviteCard({
  onSendChallenge,
  challengeCopied = false,
  checklistOpen = false,
}: {
  onSendChallenge?: () => void;
  challengeCopied?: boolean;
  checklistOpen?: boolean;
}) {
  if (checklistOpen) {
    return (
      <div
        className="flex min-h-[68px] items-center rounded-2xl border border-surface-border bg-surface-elevated/50 px-3 py-2.5"
        data-testid="solo-board-plain-note"
      >
        <p className="text-sm font-medium leading-snug text-text-primary">
          You&apos;re the first score on today&apos;s board.
        </p>
      </div>
    );
  }
  return (
    <div
      className="flex flex-wrap items-center justify-between gap-2.5 rounded-2xl border border-surface-border bg-surface-elevated/50 px-3 py-2.5"
      data-testid="solo-board-invite"
    >
      <div className="min-w-[180px] flex-1">
        <div className="text-sm font-black leading-snug text-text-primary">
          {BACK_TOMORROW_CHECKLIST_COPY.challenge.title}
        </div>
        <p className="mt-0.5 text-sm font-medium leading-snug text-text-primary">
          {BACK_TOMORROW_CHECKLIST_COPY.challenge.line}
        </p>
      </div>
      {challengeCopied ? (
        <span
          className="shrink-0 text-sm font-black text-accent-brand"
          data-testid="solo-board-copied"
        >
          Link copied
        </span>
      ) : (
        <button
          type="button"
          onClick={onSendChallenge}
          data-testid="solo-board-invite-button"
          className="min-h-[44px] shrink-0 rounded-xl bg-text-primary px-4 text-sm font-black text-white active:scale-95"
        >
          {BACK_TOMORROW_CHECKLIST_COPY.challenge.button}
        </button>
      )}
    </div>
  );
}
