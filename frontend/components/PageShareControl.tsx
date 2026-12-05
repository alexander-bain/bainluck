"use client";

import { useEffect, useRef, useState } from "react";
import { Check, Share2 } from "lucide-react";
import { trackEvent } from "@/lib/analytics";
import { buildOutgoingShareUrl, type ShareContentType } from "@/lib/share";

export interface PageShareControlProps {
  path: string;
  contentType: ShareContentType;
  itemId: string | number;
  title: string;
  shareSentence: string;
  sourceSection: string;
  className?: string;
  defaultDesktopOpen?: boolean;
  /** Optional override for unit tests inspecting phone vs desktop render paths. */
  forceCanShare?: boolean;
}

/**
 * Unified 652: A send control for game, market, and set pages (#14758 item 3).
 *
 * - On browsers with `navigator.share` (phones): one primary "Send to a friend"
 *   button invoking the OS share sheet with the canonical tracked link + plain
 *   sentence, and a small "Copy link" underneath. No text box.
 * - On browsers without `navigator.share` (desktops): "Send to a friend" toggle
 *   + small "Copy link", revealing a read-only message box and "Copy" button.
 */
export default function PageShareControl({
  path,
  contentType,
  itemId,
  title,
  shareSentence,
  sourceSection,
  className = "",
  defaultDesktopOpen = false,
  forceCanShare,
}: PageShareControlProps) {
  const [detectedCanShare, setDetectedCanShare] = useState(false);
  const [desktopOpen, setDesktopOpen] = useState(defaultDesktopOpen);
  const [copiedState, setCopiedState] = useState<"" | "link" | "message" | "blocked">("");
  const [sent, setSent] = useState(false);
  const textareaRef = useRef<HTMLTextAreaElement | null>(null);

  useEffect(() => {
    setDetectedCanShare(
      typeof navigator !== "undefined" && typeof navigator.share === "function",
    );
  }, []);

  const canShare = forceCanShare ?? detectedCanShare;
  const shareUrl = buildOutgoingShareUrl({
    path,
    surface: "page",
    contentType,
    itemId,
  });
  const message = `${shareSentence}\n${shareUrl}`;

  useEffect(() => {
    if (canShare || !desktopOpen) return;
    const el = textareaRef.current;
    if (!el) return;
    const syncHeight = () => {
      el.style.height = "auto";
      el.style.height = `${el.scrollHeight + 2}px`;
    };
    syncHeight();
    const ro = typeof ResizeObserver !== "undefined" ? new ResizeObserver(syncHeight) : null;
    ro?.observe(el);
    return () => ro?.disconnect();
  }, [canShare, desktopOpen, message]);

  const trackShare = (method: "native" | "clipboard") => {
    trackEvent(
      "share",
      {
        content_type: contentType,
        item_id: itemId,
        method,
        item_name: title,
        source_section: sourceSection,
        url: shareUrl,
      },
      { immediate: true },
    );
  };

  const handleNativeShare = async () => {
    if (typeof navigator === "undefined" || typeof navigator.share !== "function") {
      return;
    }
    try {
      await navigator.share({
        title,
        text: shareSentence,
        url: shareUrl,
      });
      setSent(true);
      trackShare("native");
    } catch {
      // Cancelled share sheet is not a share event.
    }
  };

  const handleCopy = async (kind: "link" | "message") => {
    const payload = kind === "link" ? shareUrl : message;
    try {
      await navigator.clipboard.writeText(payload);
      setCopiedState(kind);
      trackShare("clipboard");
      window.setTimeout(() => {
        setCopiedState((prev) => (prev === kind ? "" : prev));
      }, 1800);
    } catch {
      setCopiedState("blocked");
    }
  };

  if (canShare) {
    return (
      <div
        data-testid="page-share-control"
        data-mode="native"
        className={`flex flex-col items-start gap-1.5 ${className}`.trim()}
      >
        <button
          type="button"
          onClick={handleNativeShare}
          data-testid="page-share-send"
          className="inline-flex min-h-[40px] items-center justify-center gap-2 rounded-xl bg-accent-brand px-4 py-2 text-sm font-semibold text-white shadow-sm transition-opacity hover:opacity-90"
        >
          <Share2 size={15} strokeWidth={2} aria-hidden="true" />
          Send to a friend
        </button>
        {sent && (
          <p className="text-xs font-semibold text-accent-success" data-testid="page-share-sent">
            Sent.
          </p>
        )}
        <button
          type="button"
          onClick={() => void handleCopy("link")}
          data-testid="page-share-copy"
          className="py-1 text-xs font-semibold text-text-secondary underline underline-offset-2 hover:text-text-primary"
        >
          {copiedState === "link" ? "Link copied" : "Copy link"}
        </button>
        {copiedState === "blocked" && (
          <p className="text-xs text-text-secondary">Copying is blocked here.</p>
        )}
      </div>
    );
  }

  return (
    <div
      data-testid="page-share-control"
      data-mode="desktop"
      className={`space-y-2 ${desktopOpen ? "basis-full " : ""}${className}`.trim()}
    >
      <div className="flex flex-wrap items-center gap-3">
        <button
          type="button"
          onClick={() => setDesktopOpen((open) => !open)}
          aria-expanded={desktopOpen}
          data-testid="page-share-toggle"
          className="inline-flex min-h-[36px] items-center justify-center gap-1.5 rounded-xl bg-accent-brand px-3.5 py-1.5 text-sm font-semibold text-white shadow-sm transition-opacity hover:opacity-90"
        >
          <Share2 size={14} strokeWidth={2} aria-hidden="true" />
          Send to a friend
        </button>
        <button
          type="button"
          onClick={() => void handleCopy("link")}
          data-testid="page-share-quick-copy"
          className="inline-flex items-center gap-1 py-1 text-xs font-semibold text-text-secondary underline underline-offset-2 hover:text-text-primary"
        >
          {copiedState === "link" && <Check size={13} strokeWidth={2.4} aria-hidden="true" />}
          {copiedState === "link" ? "Link copied" : "Copy link"}
        </button>
      </div>
      {copiedState === "blocked" && !desktopOpen && (
        <p className="text-xs text-text-secondary">Copying is blocked here.</p>
      )}
      {desktopOpen && (
        <div
          data-testid="page-share-panel"
          className="w-full max-w-lg rounded-xl border border-surface-border bg-surface-card p-3 space-y-2 shadow-sm"
        >
          <textarea
            ref={textareaRef}
            readOnly
            value={message}
            rows={2}
            onFocus={(e) => e.currentTarget.select()}
            data-testid="page-share-text"
            aria-label="The message to send"
            className="w-full resize-none overflow-hidden rounded-lg border border-surface-border bg-surface-elevated p-2.5 text-sm text-text-primary [overflow-wrap:anywhere] focus:outline-none focus:ring-2 focus:ring-accent-brand/40"
          />
          <div className="flex items-center gap-3">
            <button
              type="button"
              onClick={() => void handleCopy("message")}
              data-testid="page-share-copy"
              className="inline-flex min-h-[36px] items-center justify-center gap-1.5 rounded-lg bg-accent-brand px-3.5 py-1.5 text-sm font-semibold text-white transition-opacity hover:opacity-90"
            >
              {copiedState === "message" && <Check size={14} strokeWidth={2.4} aria-hidden="true" />}
              {copiedState === "message" ? "Copied" : "Copy"}
            </button>
          </div>
          {copiedState === "blocked" && (
            <p className="text-xs text-text-secondary">
              Copying is blocked here. Select the message and copy it.
            </p>
          )}
        </div>
      )}
    </div>
  );
}
