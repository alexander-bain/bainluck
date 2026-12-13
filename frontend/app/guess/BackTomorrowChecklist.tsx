"use client";

import { useState } from "react";

import { APP_STORE_CAMPAIGNS, appStoreCampaignUrl } from "@/lib/brandCopy";
import { preloadFirebaseAuth } from "@/lib/firebase";

import { VerdictCircleMark } from "./CardReveal";
import SignInProviderButtons from "./SignInProviderButtons";

/**
 * Call 252 (#15229) / #15585 (Ruling 778: C): on Apple devices that can install
 * the app, the "Get the app" row is on; on non-Apple devices it stays off so
 * the result screen stays unchanged ("0 of 2").
 */
export const SHOW_WEBSITE_GET_APP_ROW = true;

/**
 * Whether this browser runs on an Apple device that can install the Bain Luck
 * app (iPhone, iPad, iPod, iPadOS desktop-mode Macintosh, or macOS). Devices
 * such as Android, Windows, Linux, or ChromeOS cannot install from the Apple
 * App Store and return false.
 */
export function canInstallAppleApp(nav?: {
  userAgent?: string;
}): boolean {
  const src = nav ?? (typeof navigator !== "undefined" ? navigator : undefined);
  if (!src) return false;
  const ua = (src.userAgent || "").toLowerCase();
  return /iphone|ipad|ipod|macintosh|mac os x/.test(ua);
}

/**
 * Call 265 (#15261): kept off until the morning daily email can actually send (#15245).
 * Gates the checklist's daily-email reminder section, email-preference reads/writes,
 * and the /privacy daily-email row (Ruling 738: B).
 */
export const SHOW_WEBSITE_DAILY_EMAIL_REMINDER = false;

/** Decision 728 / Call 252 copy kept in one place so any line can be edited safely. */
export const BACK_TOMORROW_CHECKLIST_COPY = {
  heading: "Get set for tomorrow",
  signIn: {
    id: "sign-in",
    title: "Sign in",
    line: "Keeps your scores day to day.",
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
  reminder: {
    label: "One email a day from Pure Luck",
    appleButton: "Continue with Apple",
    googleButton: "Continue with Google",
    turnOnButton: "Remind me tomorrow",
    confirmedLine: "One email a day from pureluck@bainluck.com.",
    turnOffButton: "Turn off",
    cancelledError: "Sign-in was cancelled. Try again when ready.",
    failedError: "Could not save that right now. Try again.",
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

export function ManualChallengeLink({ url }: { url: string }) {
  return (
    <label className="mt-2 block text-sm font-semibold text-text-primary">
      Select and copy the game link
      <input
        readOnly
        value={url}
        onFocus={(event) => event.currentTarget.select()}
        className="mt-1 block w-full rounded-xl border border-surface-border p-2"
      />
    </label>
  );
}

export type ReminderEmailStatus = "unknown" | "off" | "saving" | "on";

/** Call 247 / Decision 728 checklist opened in place after a "Yes" to "Back tomorrow?". */
export function BackTomorrowChecklist({
  isAuthenticated,
  challengeDone,
  manualLink,
  challengeCopied = false,
  getAppDone = false,
  showGetAppRow = SHOW_WEBSITE_GET_APP_ROW,
  showDailyEmailReminder = SHOW_WEBSITE_DAILY_EMAIL_REMINDER,
  reminderStatus = "unknown",
  reminderError = null,
  onSignIn,
  onSignInWithApple,
  onSignInWithGoogle,
  signInError = null,
  onGetApp,
  onSendChallenge,
  onRemindWithApple,
  onRemindWithGoogle,
  onTurnOnReminder,
  onTurnOffReminder,
}: {
  isAuthenticated: boolean;
  challengeDone: boolean;
  manualLink?: string;
  challengeCopied?: boolean;
  getAppDone?: boolean;
  showGetAppRow?: boolean;
  showDailyEmailReminder?: boolean;
  reminderStatus?: ReminderEmailStatus;
  reminderError?: string | null;
  onSignIn?: () => void;
  onSignInWithApple?: () => void;
  onSignInWithGoogle?: () => void;
  signInError?: string | null;
  onGetApp?: () => void;
  onSendChallenge: () => void;
  onRemindWithApple?: () => void;
  onRemindWithGoogle?: () => void;
  onTurnOnReminder?: () => void;
  onTurnOffReminder?: () => void;
}) {
  const [signInChoicesOpen, setSignInChoicesOpen] = useState(false);
  const supportsSignInChoices = Boolean(onSignInWithApple && onSignInWithGoogle);
  const getAppHref = appStoreCampaignUrl(APP_STORE_CAMPAIGNS.gameGetTheApp);
  const rows = [
    {
      ...BACK_TOMORROW_CHECKLIST_COPY.signIn,
      done: isAuthenticated,
      onAction: () => {
        if (supportsSignInChoices) {
          void preloadFirebaseAuth().catch(() => {});
          setSignInChoicesOpen(true);
          return;
        }
        onSignIn?.();
      },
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
            className="rounded-2xl border border-surface-border bg-surface-elevated/50 px-3 py-2.5 space-y-2.5"
          >
            <div className="flex flex-wrap items-center justify-between gap-2.5">
              <div className="flex min-w-[140px] flex-1 items-start gap-2.5">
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
              {!row.done && !(row.id === "sign-in" && supportsSignInChoices && signInChoicesOpen) ? (
                row.id === "get-app" ? (
                  <a
                    href={getAppHref}
                    target="_blank"
                    rel="noopener noreferrer"
                    onClick={row.onAction}
                    data-testid={`checklist-btn-${row.id}`}
                    className="inline-flex min-h-[44px] shrink-0 items-center justify-center rounded-xl bg-text-primary px-4 text-sm font-black text-white active:scale-95"
                  >
                    {row.button}
                  </a>
                ) : (
                  <button
                    type="button"
                    onClick={row.onAction}
                    data-testid={`checklist-btn-${row.id}`}
                    className="min-h-[44px] shrink-0 rounded-xl bg-text-primary px-4 text-sm font-black text-white active:scale-95"
                  >
                    {row.button}
                  </button>
                )
              ) : row.done && row.id === "challenge" && challengeCopied ? (
                <span
                  className="shrink-0 text-sm font-black text-accent-brand"
                  data-testid="checklist-copied-challenge"
                >
                  Link copied
                </span>
              ) : null}
            </div>
            {row.id === "sign-in" && !row.done && supportsSignInChoices && signInChoicesOpen && (
              <SignInProviderButtons
                testIdPrefix="checklist-sign-in"
                errorText={signInError}
                onApple={onSignInWithApple!}
                onGoogle={onSignInWithGoogle!}
              />
            )}
            {row.id === "challenge" && !row.done && manualLink && <ManualChallengeLink url={manualLink} />}
            {row.id === "sign-in" && showDailyEmailReminder && (
              <div
                className="border-t border-surface-border pt-2.5 space-y-2"
                data-testid="checklist-reminder-section"
              >
                {!isAuthenticated ? (
                  <>
                    <p
                      className="text-sm font-bold leading-snug text-text-primary"
                      data-testid="checklist-reminder-label"
                    >
                      {BACK_TOMORROW_CHECKLIST_COPY.reminder.label}
                    </p>
                    <div className="flex flex-wrap gap-2">
                      <button
                        type="button"
                        disabled={reminderStatus === "saving"}
                        onClick={onRemindWithApple}
                        data-testid="checklist-remind-apple"
                        className="min-h-[44px] flex-1 basis-[140px] rounded-xl bg-text-primary px-3 text-sm font-black text-white active:scale-95 disabled:opacity-50"
                      >
                        {BACK_TOMORROW_CHECKLIST_COPY.reminder.appleButton}
                      </button>
                      <button
                        type="button"
                        disabled={reminderStatus === "saving"}
                        onClick={onRemindWithGoogle}
                        data-testid="checklist-remind-google"
                        className="min-h-[44px] flex-1 basis-[140px] rounded-xl border-2 border-surface-border bg-surface-card px-3 text-sm font-black text-text-primary active:scale-95 disabled:opacity-50"
                      >
                        {BACK_TOMORROW_CHECKLIST_COPY.reminder.googleButton}
                      </button>
                    </div>
                  </>
                ) : reminderStatus === "on" ? (
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <p
                      className="min-w-[160px] max-w-full flex-1 break-words text-sm font-medium leading-snug text-text-primary"
                      data-testid="checklist-reminder-confirmed"
                    >
                      {BACK_TOMORROW_CHECKLIST_COPY.reminder.confirmedLine.split("@")[0]}@<wbr />
                      {BACK_TOMORROW_CHECKLIST_COPY.reminder.confirmedLine.split("@")[1]}
                    </p>
                    <button
                      type="button"
                      onClick={onTurnOffReminder}
                      data-testid="checklist-remind-off"
                      className="min-h-[44px] max-w-full rounded-xl border-2 border-surface-border bg-surface-card px-4 py-2 text-center text-sm font-black leading-snug text-text-primary active:scale-95"
                    >
                      {BACK_TOMORROW_CHECKLIST_COPY.reminder.turnOffButton}
                    </button>
                  </div>
                ) : (
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <p
                      className="min-w-[160px] flex-1 text-sm font-medium leading-snug text-text-primary"
                      data-testid="checklist-reminder-label"
                    >
                      {BACK_TOMORROW_CHECKLIST_COPY.reminder.label}
                    </p>
                    <button
                      type="button"
                      disabled={reminderStatus === "saving"}
                      onClick={onTurnOnReminder}
                      data-testid="checklist-remind-on"
                      className="min-h-[44px] max-w-full rounded-xl bg-text-primary px-4 py-2 text-center text-sm font-black leading-snug text-white active:scale-95 disabled:opacity-50"
                    >
                      {BACK_TOMORROW_CHECKLIST_COPY.reminder.turnOnButton}
                    </button>
                  </div>
                )}
                {reminderError && (
                  <p
                    role="alert"
                    data-testid="checklist-reminder-error"
                    className="text-sm font-bold text-accent-danger"
                  >
                    {reminderError}
                  </p>
                )}
              </div>
            )}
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
  ownScore = false,
  dayPossessive = "today's",
}: {
  onSendChallenge?: () => void;
  challengeCopied?: boolean;
  checklistOpen?: boolean;
  ownScore?: boolean;
  dayPossessive?: string;
}) {
  if (!onSendChallenge && !checklistOpen) {
    return <p className="text-sm text-text-secondary">One score on the board.</p>;
  }
  if (checklistOpen) {
    return (
      <div
        className="flex min-h-[68px] items-center rounded-2xl border border-surface-border bg-surface-elevated/50 px-3 py-2.5"
        data-testid="solo-board-plain-note"
      >
        <p className="text-sm font-medium leading-snug text-text-primary">
          {ownScore ? `You're the first score on ${dayPossessive} board.` : "One score on the board."}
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

export const COME_BACK_ASK_COPY = {
  heading: "Tomorrow's game, on your phone.",
  reasons: [
    "A reminder at 9:00 AM when the cards are ready",
    "A 1 on the icon until the day is played",
    "The crown icon for winning a group",
  ],
  getApp: "Get the app",
  emailInstead: "Email me instead",
  noThanks: "No thanks",
  emailNote: "Email is not ready yet.",
  appDoneNote: "Thanks, noted.",
} as const;

/**
 * #15642 Slice 3: The one come-back ask on Daily results ("Tomorrow's game,
 * on your phone."), folding in the `notify_channel` one-tap choices under the
 * button while keeping their analytics/funnel event names intact.
 */
export function ComeBackAskCard({
  done = false,
  notifyAnswer = null,
  onGetApp,
  onEmailInstead,
  onNoThanks,
}: {
  done?: boolean;
  notifyAnswer?: string | null;
  onGetApp: () => void;
  onEmailInstead: () => void;
  onNoThanks: () => void;
}) {
  if (notifyAnswer === "dont") return null;

  const getAppHref = appStoreCampaignUrl(APP_STORE_CAMPAIGNS.gameGetTheApp);
  const appTapped = done || notifyAnswer === "app_notification";
  const emailTapped = !appTapped && notifyAnswer === "email";

  return (
    <section
      className="rounded-3xl border-2 border-surface-border bg-surface-card p-4 space-y-3"
      data-testid="come-back-ask-card"
      data-done={appTapped ? "yes" : "no"}
    >
      <div className="flex items-start gap-2.5">
        {appTapped && <VerdictCircleMark outcome="right" testId="come-back-get-app-mark" />}
        <h2 className="text-base font-black leading-snug text-text-primary">
          {COME_BACK_ASK_COPY.heading}
        </h2>
      </div>

      <ul className="space-y-1.5 text-sm font-medium text-text-primary" data-testid="come-back-ask-reasons">
        {COME_BACK_ASK_COPY.reasons.map((reason) => (
          <li key={reason} className="flex items-start gap-2 leading-snug">
            <span className="mt-0.5 font-black text-accent-brand" aria-hidden="true">
              ✓
            </span>
            <span>{reason}</span>
          </li>
        ))}
      </ul>

      {!appTapped && (
        <div className="space-y-2 pt-0.5">
          <a
            href={getAppHref}
            target="_blank"
            rel="noopener noreferrer"
            onClick={onGetApp}
            data-testid="come-back-get-app-button"
            className="flex min-h-[48px] w-full items-center justify-center rounded-2xl bg-text-primary px-4 text-sm font-black text-white transition-transform active:scale-95"
          >
            {COME_BACK_ASK_COPY.getApp}
          </a>
          <div className="grid grid-cols-2 gap-2">
            <button
              type="button"
              disabled={emailTapped}
              aria-pressed={emailTapped}
              onClick={onEmailInstead}
              data-testid="come-back-email-button"
              className={`min-h-[44px] rounded-xl border-2 px-3 text-xs font-bold transition-transform ${
                emailTapped
                  ? "border-text-primary bg-surface-elevated text-text-primary"
                  : "border-surface-border bg-surface-card text-text-primary active:scale-95"
              }`}
            >
              {COME_BACK_ASK_COPY.emailInstead}
            </button>
            <button
              type="button"
              onClick={onNoThanks}
              data-testid="come-back-no-thanks-button"
              className="min-h-[44px] rounded-xl border-2 border-surface-border bg-surface-card px-3 text-xs font-bold text-text-secondary-strong transition-transform active:scale-95"
            >
              {COME_BACK_ASK_COPY.noThanks}
            </button>
          </div>
        </div>
      )}

      {appTapped && (
        <p className="text-sm font-semibold text-text-secondary" data-testid="come-back-ask-note">
          {COME_BACK_ASK_COPY.appDoneNote}
        </p>
      )}
      {emailTapped && (
        <p className="text-sm font-semibold text-text-secondary" data-testid="come-back-ask-note">
          {COME_BACK_ASK_COPY.emailNote}
        </p>
      )}
    </section>
  );
}
