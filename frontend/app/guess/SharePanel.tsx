"use client";

// Sending the game to somebody.

import { type ReactNode, useState } from "react";

import { ManualChallengeLink } from "./BackTomorrowChecklist";
import { PRIMARY } from "./playStyles";

/** The message to send, with a phone share-sheet view or desktop text-box fallback (#14729 652: A). */
export function SharePanel({
  message,
  shareUrl,
  shareText,
  canShare,
  smallLink,
  testId,
  onShared,
  shouldAskName,
  nameAskOpen,
  onOpenNameAsk,
  renderNameAsk,
}: {
  message: string;
  shareUrl: string;
  shareText?: string;
  canShare: boolean;
  /** Only a small text link with these words. Where there is no share sheet it copies the message. */
  smallLink?: string;
  testId: string;
  onShared?: (method: "native_share" | "copy") => void;
  shouldAskName?: boolean;
  nameAskOpen?: boolean;
  onOpenNameAsk?: () => void;
  renderNameAsk?: (actions: {
    shareWith: (urlOverride?: string, textOverride?: string) => void;
  }) => ReactNode;
}) {
  const [copied, setCopied] = useState<"" | "yes" | "select" | "share-failed">("");
  const [sent, setSent] = useState(false);
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(canShare ? shareUrl : message);
      setCopied("yes");
      onShared?.("copy");
    } catch {
      setCopied("select");
    }
  };
  const executeShare = async (targetUrl = shareUrl, targetText = shareText ?? "Play today's Oddly Fun.") => {
    setSent(false);
    setCopied("");
    try {
      await navigator.share({
        url: targetUrl,
        text: targetText,
      });
      setCopied("");
      setSent(true);
      onShared?.("native_share");
    } catch (error) {
      if (!(error instanceof Error && error.name === "AbortError")) setCopied("share-failed");
    }
  };
  const share = async () => {
    if (shouldAskName) {
      onOpenNameAsk?.();
      return;
    }
    await executeShare();
  };
  const linkHasGroup = /[?&]group=[^&#]+/.test(shareUrl);
  const failure = (copied === "select" || copied === "share-failed") && (
    <div role="status">
      <p className="mt-1 text-xs text-text-secondary">
        {copied === "select" ? "Copying is blocked here." : "The share sheet couldn’t send the link."}
      </p>
      <ManualChallengeLink url={shareUrl} />
    </div>
  );
  if (smallLink) {
    return (
      <div data-testid={testId} className="text-center">
        <button
          type="button"
          className="min-h-[44px] px-3 text-sm font-semibold text-text-secondary underline underline-offset-2"
          onClick={canShare ? share : copy}
          data-testid={`${testId}-share`}
        >
          {copied === "yes" ? "Copied. Now paste it to a friend" : sent ? "Sent" : smallLink}
        </button>
        {failure}
      </div>
    );
  }
  if (canShare) {
    return (
      <div data-testid={testId} className="mt-2">
        {nameAskOpen && renderNameAsk ? (
          renderNameAsk({
            shareWith: (urlOverride, textOverride) => {
              void executeShare(urlOverride, textOverride);
            },
          })
        ) : (
          <>
            <button type="button" className={PRIMARY} onClick={share} data-testid={`${testId}-share`}>
              Send to a friend
            </button>
            {sent && (
              <p className="mt-2 text-xs font-semibold text-accent-success" data-testid={`${testId}-sent`}>
                {linkHasGroup ? "Sent. When they finish, their score shows up on this board." : "Sent."}
              </p>
            )}
            <button
              type="button"
              className="mt-2 block w-full py-1.5 text-center text-xs font-bold text-text-secondary underline"
              onClick={copy}
              data-testid={`${testId}-copy`}
            >
              {copied === "yes" ? "Link copied" : "Copy link"}
            </button>
            {failure}
          </>
        )}
      </div>
    );
  }
  return (
    <div data-testid={testId}>
      <textarea
        readOnly
        value={message}
        rows={4}
        onFocus={(e) => e.currentTarget.select()}
        data-testid={`${testId}-text`}
        aria-label="The message to send"
        className="mt-2 w-full rounded-2xl border-2 border-surface-border bg-surface-elevated p-3 text-sm text-text-primary [overflow-wrap:anywhere]"
      />
      <div className="mt-2 flex gap-2">
        <button type="button" className={PRIMARY} onClick={copy} data-testid={`${testId}-copy`}>
          {copied === "yes" ? "Copied" : "Copy"}
        </button>
      </div>
      {copied === "select" && <p className="mt-2 text-sm text-text-secondary">Copying is blocked here. Tap the message, select all, and copy it.</p>}
    </div>
  );
}

/** Collapsible "Send today's game" share box shared by Home and card reveals (#14729). */
export function SendTodaysGame({
  message,
  shareUrl,
  shareText,
  dayPossessive,
  canShare,
  carriesOwnAnswers,
  testId,
  onShared,
}: {
  message: string;
  shareUrl: string;
  shareText?: string;
  dayPossessive: string;
  canShare: boolean;
  carriesOwnAnswers: boolean;
  testId: string;
  onShared: (method: "native_share" | "copy") => void;
}) {
  return (
    <details
      className="rounded-2xl border-2 border-surface-border bg-surface-card px-3 py-2 text-sm text-text-primary"
      data-testid={testId}
    >
      <summary className="min-h-[28px] cursor-pointer font-bold">Send {dayPossessive} game</summary>
      <p className="mt-1 text-text-secondary">
        {carriesOwnAnswers
          ? "They play the same cards and see your answers if you have played any so far."
          : "They play the same cards."}
      </p>
      <SharePanel message={message} shareUrl={shareUrl} shareText={shareText} canShare={canShare} testId={`${testId}-panel`} onShared={onShared} />
    </details>
  );
}
