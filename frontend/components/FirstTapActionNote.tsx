"use client";

import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";

const useIsomorphicLayoutEffect =
  typeof window !== "undefined" ? useLayoutEffect : useEffect;
import * as AuthProviderModule from "@/components/AuthProvider";

const useResolvedAuth =
  typeof AuthProviderModule.useOptionalAuthContext === "function"
    ? AuthProviderModule.useOptionalAuthContext
    : typeof AuthProviderModule.useAuthContext === "function"
      ? AuthProviderModule.useAuthContext
      : () => null;
import { isMomentDismissed } from "@/lib/accountPitchMoments";
import {
  claimFirstTapNote,
  FIRST_TAP_FADE_MS,
  FIRST_TAP_HIDE_MS,
  FIRST_TAP_NOTE_COPY,
  type FirstTapKind,
} from "@/lib/firstTapNote13774";
import { cn } from "@/lib/utils";

export function useFirstTapNote(kind: FirstTapKind) {
  const auth = useResolvedAuth();
  const userId = auth?.user?.uid ?? null;
  const [phase, setPhase] = useState<"hidden" | "visible" | "fading">("hidden");
  const timersRef = useRef<{
    fade?: ReturnType<typeof setTimeout>;
    hide?: ReturnType<typeof setTimeout>;
  }>({});

  const clearTimers = useCallback(() => {
    if (timersRef.current.fade) clearTimeout(timersRef.current.fade);
    if (timersRef.current.hide) clearTimeout(timersRef.current.hide);
    timersRef.current = {};
  }, []);

  useEffect(() => {
    clearTimers();
    setPhase("hidden");
  }, [userId, clearTimers]);

  useEffect(() => clearTimers, [clearTimers]);

  const trigger = useCallback(() => {
    if (!claimFirstTapNote(kind, userId)) return false;
    // Signed-out first pin opens #14536's sheet carrying the same confirmation
    // sentence; keep it marked seen here without showing a duplicate note.
    if (
      kind === "pin" &&
      auth !== null &&
      !auth.isAuthenticated &&
      !auth.isLoading &&
      !isMomentDismissed("first_pin")
    ) {
      return false;
    }
    clearTimers();
    setPhase("visible");
    timersRef.current.fade = setTimeout(() => {
      setPhase("fading");
    }, FIRST_TAP_FADE_MS);
    timersRef.current.hide = setTimeout(() => {
      setPhase("hidden");
    }, FIRST_TAP_HIDE_MS);
    return true;
  }, [kind, userId, auth, clearTimers]);

  return {
    visible: phase !== "hidden",
    fading: phase === "fading",
    message: FIRST_TAP_NOTE_COPY[kind],
    trigger,
  };
}

const PLACEMENT_CLASSES = {
  "below-right": "top-full right-0 mt-1",
  "below-left": "top-full left-0 mt-1.5",
  "above-right": "bottom-full right-0 mb-1.5",
} as const;

export function FirstTapActionNote({
  kind,
  visible,
  fading = false,
  placement = "below-right",
  inline = false,
  className,
}: {
  kind: FirstTapKind;
  visible: boolean;
  fading?: boolean;
  placement?: keyof typeof PLACEMENT_CLASSES;
  /** Render inside pre-allocated layout space instead of floating overlay. */
  inline?: boolean;
  className?: string;
}) {
  const markerRef = useRef<HTMLSpanElement | null>(null);
  const [portalCoords, setPortalCoords] = useState<{
    top: number;
    left?: number;
    right?: number;
  } | null>(null);

  const shouldPortal =
    !inline && (placement === "below-right" || placement === "below-left");

  useIsomorphicLayoutEffect(() => {
    if (!visible || !shouldPortal || typeof window === "undefined") {
      setPortalCoords(null);
      return;
    }

    const update = () => {
      const anchor = markerRef.current?.parentElement;
      if (!anchor) return;
      const rect = anchor.getBoundingClientRect();
      const top = rect.bottom + window.scrollY + 4;
      if (placement === "below-right") {
        const right = Math.max(8, window.innerWidth - rect.right);
        setPortalCoords({ top, right });
      } else {
        const left = Math.max(8, rect.left + window.scrollX);
        setPortalCoords({ top, left });
      }
    };

    update();
    window.addEventListener("resize", update);
    return () => {
      window.removeEventListener("resize", update);
    };
  }, [visible, shouldPortal, placement]);

  if (!visible) return null;

  const badge = (
    <span
      role="status"
      aria-live="polite"
      data-testid={`first-tap-note-${kind}`}
      data-fading={fading ? "true" : "false"}
      style={
        shouldPortal && portalCoords
          ? {
              top: `${portalCoords.top}px`,
              maxWidth: `calc(100vw - ${(portalCoords.left ?? portalCoords.right ?? 8) + 8}px)`,
              ...(portalCoords.left !== undefined ? { left: `${portalCoords.left}px` } : {}),
              ...(portalCoords.right !== undefined ? { right: `${portalCoords.right}px` } : {}),
            }
          : undefined
      }
      className={cn(
        "pointer-events-none z-50 text-xs font-medium leading-snug text-text-primary whitespace-normal break-words transition-opacity duration-500",
        inline
          ? "inline-block max-w-full"
          : "absolute w-max max-w-[calc(100vw-1rem)] rounded-lg border border-surface-border bg-surface-card px-2.5 py-1 shadow-sm",
        !inline && (!shouldPortal || !portalCoords) && PLACEMENT_CLASSES[placement],
        fading ? "opacity-0" : "opacity-100",
        className,
      )}
    >
      {FIRST_TAP_NOTE_COPY[kind]}
    </span>
  );

  if (shouldPortal && portalCoords && typeof document !== "undefined") {
    return (
      <>
        <span ref={markerRef} className="hidden" aria-hidden="true" />
        {createPortal(badge, document.body)}
      </>
    );
  }

  return (
    <>
      {shouldPortal && <span ref={markerRef} className="hidden" aria-hidden="true" />}
      {badge}
    </>
  );
}
