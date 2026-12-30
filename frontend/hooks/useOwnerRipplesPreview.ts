"use client";

import { useEffect, useState } from "react";
import { SIGNED_IN_MARKER } from "@/hooks/useAuth";
import { hasStoredAccountSession, probeAdminAccount } from "@/lib/adminAccountSession";
import { adminFetchJSON } from "@/lib/adminFetch";
import { BACKEND_AUTH_KEY } from "@/lib/firebase";
import { resolveOwnerRipplesPreview } from "@/lib/moves/ownerRipplesSwitch";

export interface UseOwnerRipplesPreviewOptions {
  searchParams?: Pick<URLSearchParams, "get"> | null;
  storage?: (Pick<Storage, "getItem"> & Pick<Storage, "setItem">) | null;
  probe?: () => Promise<{ token: string } | null>;
}

// The same admin check the game page's owner strip uses (#13511).
function defaultOwnerProbe(): Promise<{ token: string } | null> {
  return probeAdminAccount({
    hasStoredSession: () =>
      hasStoredAccountSession(SIGNED_IN_MARKER, BACKEND_AUTH_KEY),
    getToken: async () =>
      (await import("@/lib/firebase")).getIdTokenAfterAuthReady(),
    whoami: (token) => adminFetchJSON("/api/admin/whoami", token),
  });
}

function browserStorage(): Storage | null {
  try {
    return typeof window !== "undefined" ? window.localStorage : null;
  } catch {
    return null;
  }
}

/**
 * Whether this browser shows the owner-only "Moving now" preview (#9878).
 *
 * False on the server and on first paint, so the page renders the same for
 * everyone until the check has answered. The address bar is read inside the
 * effect, not with `useSearchParams`, so a statically rendered page needs no
 * Suspense boundary for it.
 */
export function useOwnerRipplesPreview({
  searchParams,
  storage,
  probe,
}: UseOwnerRipplesPreviewOptions = {}): boolean {
  const [show, setShow] = useState(false);

  useEffect(() => {
    let cancelled = false;
    const params =
      searchParams !== undefined
        ? searchParams
        : new URLSearchParams(window.location.search);
    resolveOwnerRipplesPreview({
      storage: storage !== undefined ? storage : browserStorage(),
      searchParams: params,
      probe: probe ?? defaultOwnerProbe,
    }).then((enabled) => {
      if (!cancelled) setShow(enabled);
    });
    return () => {
      cancelled = true;
    };
  }, [probe, searchParams, storage]);

  return show;
}
