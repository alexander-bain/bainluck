"use client";

import { useCallback, useEffect, useState } from "react";
import { SIGNED_IN_MARKER } from "@/hooks/useAuth";
import { hasStoredAccountSession, probeAdminAccount } from "@/lib/adminAccountSession";
import { adminFetchJSON } from "@/lib/adminFetch";
import { BACKEND_AUTH_KEY } from "@/lib/firebase";
import {
  readOwnerNuggetsPreference,
  resolveOwnerNuggetsAuthorization,
  scheduleNuggetSectionJump,
  writeOwnerNuggetsPreference,
} from "@/lib/event/ownerNuggetsSwitch";

export interface UseOwnerNuggetsPreviewOptions {
  eventId: number | string;
  searchParams?: Pick<URLSearchParams, "get"> | null;
  storage?: Pick<Storage, "getItem" | "setItem"> | null;
  probe?: () => Promise<{ token: string } | null>;
  doc?: Document;
}

export interface UseOwnerNuggetsPreviewResult {
  isOwner: boolean;
  switchOn: boolean;
  listsOpen: boolean;
  shouldFetch: boolean;
  toggleSwitch: () => void;
  toggleLists: () => void;
  openSection: (targetSection: string) => void;
}

function defaultOwnerProbe(): Promise<{ token: string } | null> {
  return probeAdminAccount({
    hasStoredSession: () =>
      hasStoredAccountSession(SIGNED_IN_MARKER, BACKEND_AUTH_KEY),
    getToken: async () =>
      (await import("@/lib/firebase")).getIdTokenAfterAuthReady(),
    whoami: (token) => adminFetchJSON("/api/admin/whoami", token),
  });
}

/**
 * Owner-only preview controller for the event page's ranked strip of 8
 * (#13511 Step 2). Probes `/api/admin/whoami` only when `?nuggets=1/0` or the
 * stored slot indicates the browser asked for the preview.
 */
export function useOwnerNuggetsPreview({
  eventId,
  searchParams,
  storage,
  probe,
  doc,
}: UseOwnerNuggetsPreviewOptions): UseOwnerNuggetsPreviewResult {
  const resolvedStorage =
    storage !== undefined
      ? storage
      : typeof window !== "undefined"
        ? window.localStorage
        : null;
  const resolvedProbe = probe ?? defaultOwnerProbe;
  const resolvedDoc =
    doc ?? (typeof document !== "undefined" ? document : undefined);

  const [isOwner, setIsOwner] = useState(false);
  const [switchOn, setSwitchOn] = useState(false);
  const [listsOpen, setListsOpen] = useState(false);
  const [pendingJumpTarget, setPendingJumpTarget] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    resolveOwnerNuggetsAuthorization({
      storage: resolvedStorage,
      searchParams,
      probe: resolvedProbe,
    }).then((authorized) => {
      if (!cancelled) {
        setIsOwner(authorized);
      }
    });
    return () => {
      cancelled = true;
    };
  }, [resolvedProbe, resolvedStorage, searchParams]);

  useEffect(() => {
    if (!isOwner) {
      setSwitchOn(false);
      return;
    }
    const param = searchParams?.get("nuggets");
    if (param === "1") {
      writeOwnerNuggetsPreference(true, resolvedStorage);
      setSwitchOn(true);
      return;
    }
    if (param === "0") {
      writeOwnerNuggetsPreference(false, resolvedStorage);
      setSwitchOn(false);
      return;
    }
    setSwitchOn(readOwnerNuggetsPreference(resolvedStorage, searchParams));
  }, [isOwner, resolvedStorage, searchParams]);

  useEffect(() => {
    setListsOpen(false);
    setPendingJumpTarget(null);
  }, [eventId]);

  useEffect(() => {
    if (!pendingJumpTarget || !listsOpen) return;
    return scheduleNuggetSectionJump({
      targetSection: pendingJumpTarget,
      doc: resolvedDoc,
      onComplete: () => setPendingJumpTarget(null),
    });
  }, [listsOpen, pendingJumpTarget, resolvedDoc]);

  const toggleSwitch = useCallback(() => {
    setSwitchOn((prev) => {
      const next = !prev;
      writeOwnerNuggetsPreference(next, resolvedStorage);
      if (!next) setListsOpen(false);
      return next;
    });
  }, [resolvedStorage]);

  const toggleLists = useCallback(() => {
    setListsOpen((prev) => !prev);
  }, []);

  const openSection = useCallback((targetSection: string) => {
    setListsOpen(true);
    setPendingJumpTarget(targetSection);
  }, []);

  return {
    isOwner,
    switchOn,
    listsOpen,
    shouldFetch: isOwner && switchOn,
    toggleSwitch,
    toggleLists,
    openSection,
  };
}
