"use client";

import {
  createContext,
  useContext,
  useState,
  useEffect,
  useCallback,
  useRef,
  type ReactNode,
} from "react";

import AdminSecretPrompt from "@/components/admin/AdminSecretPrompt";
import LabelAccessGate from "@/components/admin/LabelAccessGate";
import { useOptionalAuthContext } from "@/components/AuthProvider";
import {
  ADMIN_AUTH_INITIAL,
  adminAuthAccount,
  adminAuthClear,
  adminAuthRefreshToken,
  adminAuthSubmit,
  type AdminAuthMode,
} from "@/lib/adminAuthState";
import {
  accessLevelMeets,
  hasStoredAccountSession,
  probeAccessSession,
  readAccessWhoami,
  type AdminAccessLevel,
  type AdminRequiredLevel,
} from "@/lib/adminAccountSession";
import { adminFetchJSON } from "@/lib/adminFetch";
import { BACKEND_AUTH_KEY } from "@/lib/firebase";
import { SIGNED_IN_MARKER } from "@/hooks/useAuth";

/** How often the account token is re-minted. Firebase ID tokens last an hour. */
const ACCOUNT_TOKEN_REFRESH_MS = 10 * 60 * 1000;

interface AdminAuthContextValue {
  secret: string;
  /** Which credential this tab is presenting — `account` since #5952. */
  mode: AdminAuthMode;
  /** The signed-in admin's email as the SERVER resolved it, or null. Display only. */
  email: string | null;
  /** Stable per-sign-in identifier preserved across token refresh (even when email is null). */
  accountSessionId?: number | null;
  /** Resolved display name for the signed-in account, or null. Display only. */
  displayName?: string | null;
  /** Resolved server access level (`reader`..`owner` or `token`), if known. */
  accessLevel?: AdminAccessLevel | null;
  /** True while a changed account token is waiting for server identity verification. */
  credentialPending?: boolean;
  clearSecret: (opts?: { rejected?: boolean }) => void;
}

const AdminAuthContext = createContext<AdminAuthContextValue | null>(null);

export function useAdminAuth(): AdminAuthContextValue {
  const ctx = useContext(AdminAuthContext);
  if (!ctx) throw new Error("useAdminAuth must be used inside AdminAuthProvider");
  return ctx;
}

export default function AdminAuthProvider({
  children,
  minLevel = "admin",
  allowSecretFallback = true,
}: {
  children: ReactNode;
  minLevel?: AdminRequiredLevel;
  allowSecretFallback?: boolean;
}) {
  const authCtx = useOptionalAuthContext();
  const authUserUid = authCtx?.user?.uid ?? null;
  const authUserEmail = authCtx?.user?.email ?? null;
  const [auth, setAuth] = useState(ADMIN_AUTH_INITIAL);
  const [pendingAccount, setPendingAccount] = useState<{
    signedIn: boolean;
    email: string | null;
  }>({ signedIn: false, email: null });
  const [probeTick, setProbeTick] = useState(0);
  const [checking, setChecking] = useState(true);
  const [credentialPending, setCredentialPending] = useState(false);
  const resolvedUserIdRef = useRef<number | null>(null);
  const probeGenRef = useRef(0);
  const refreshGenRef = useRef(0);
  const authSecretRef = useRef(auth.secret);
  authSecretRef.current = auth.secret;

  const clearSecret = useCallback((opts?: { rejected?: boolean }) => {
    probeGenRef.current += 1;
    refreshGenRef.current += 1;
    resolvedUserIdRef.current = null;
    setCredentialPending(false);
    setAuth(adminAuthClear(opts));
  }, []);

  const recheckAccess = useCallback(() => {
    probeGenRef.current += 1;
    refreshGenRef.current += 1;
    resolvedUserIdRef.current = null;
    setCredentialPending(false);
    setChecking(true);
    setAuth((prev) => (prev.mode === "account" ? ADMIN_AUTH_INITIAL : prev));
    setProbeTick((t) => t + 1);
  }, []);

  // Always listen for cross-tab fallback session changes — even while
  // `checking === true` — so a switch-back or sign-out during an in-flight
  // probe immediately invalidates that superseded probe.
  useEffect(() => {
    const onStorage = (event: StorageEvent) => {
      if (
        event.key === BACKEND_AUTH_KEY ||
        event.key === SIGNED_IN_MARKER ||
        event.key === null
      ) {
        recheckAccess();
      }
    };
    window.addEventListener("storage", onStorage);
    return () => {
      window.removeEventListener("storage", onStorage);
    };
  }, [recheckAccess]);

  useEffect(() => {
    const myProbeGen = ++probeGenRef.current;
    refreshGenRef.current += 1;
    resolvedUserIdRef.current = null;
    setCredentialPending(false);
    setChecking(true);
    setAuth((prev) => (prev.mode === "account" ? ADMIN_AUTH_INITIAL : prev));
    // SECURITY (Queue #252 Item 3, C-ADHOC-4): admin token is in-memory only.
    // It is NEVER written to localStorage or sessionStorage — it lives in
    // React state for this tab session and is lost on reload by design (that's
    // the feature: no persistent credential on disk, no cross-tab leakage).
    // The prior localStorage persistence (bainluck_admin_secret) is removed.
    // Defensively clear any stale persisted copy left by the pre-existing
    // shared provider (a0368f76 → 05189102) so old browsers do not retain it.
    try {
      localStorage.removeItem("bainluck_admin_secret");
      sessionStorage.removeItem("bainluck_admin_secret");
    } catch {
      // no-op: storage may be unavailable, but in-memory secret still works
    }

    // Strip any stale ?secret= left in the URL (leaks via history/Referer).
    try {
      const params = new URLSearchParams(window.location.search);
      if (params.has("secret")) {
        params.delete("secret");
        const clean =
          window.location.pathname +
          (params.toString() ? `?${params.toString()}` : "") +
          window.location.hash;
        window.history.replaceState(null, "", clean);
      }
    } catch {
      // no-op: URL cleanup is best-effort
    }

    // #5952: before falling back to the prompt, ask the server whether the
    // account this browser is already signed in with is an admin. This is the
    // ship — Alex opens /admin and it opens, with no second password.
    //
    // The typed secret is still here and still works: it is what a lane, a
    // second machine, or Alex-with-no-session uses, and it is the fallback for
    // every way the account path can say no. Nothing about the account path is
    // persisted either; the token is minted fresh from the account session on
    // each load, which is what makes a reload survive without storing anything.
    let cancelled = false;
    (async () => {
      try {
        const session = await probeAccessSession({
          hasStoredSession: () =>
            Boolean(authUserUid) ||
            hasStoredAccountSession(SIGNED_IN_MARKER, BACKEND_AUTH_KEY),
          getToken: async () =>
            (await import("@/lib/firebase")).getIdTokenAfterAuthReady(),
          whoami: (token) => adminFetchJSON("/api/admin/access-levels/me", token),
        });
        if (!cancelled && myProbeGen === probeGenRef.current) {
          if (session && accessLevelMeets(session.accessLevel, minLevel)) {
            const liveToken = await (
              await import("@/lib/firebase")
            )
              .getIdToken()
              .catch(() => null);
            if (cancelled || myProbeGen !== probeGenRef.current) return;
            if (liveToken !== session.token) {
              // Credential changed (switch-back or sign-out) while this probe
              // was in flight: discard the superseded response and re-probe.
              recheckAccess();
              return;
            }
            resolvedUserIdRef.current = session.userId;
            setPendingAccount({ signedIn: false, email: null });
            setAuth(
              adminAuthAccount(
                session.token,
                session.email,
                session.accessLevel,
                session.displayName ?? null
              )
            );
          } else {
            resolvedUserIdRef.current = null;
            const signedIn = Boolean(session || authUserUid);
            setPendingAccount({
              signedIn,
              email: session?.email ?? authUserEmail ?? null,
            });
            setAuth((prev) => (prev.mode === "account" ? ADMIN_AUTH_INITIAL : prev));
          }
        }
      } finally {
        // ALWAYS, on every path. `checking` renders "Loading admin..." and
        // nothing else clears it, so anything that escapes this block — a
        // chunk that fails to load, a rejected dynamic import, a future edit
        // that adds an unguarded await — strands the reader on a spinner with
        // no prompt and no error. The prompt is the safe resting state; the
        // account path is an optimisation on top of it, and an optimisation
        // must never be able to take the fallback down with it.
        if (!cancelled && myProbeGen === probeGenRef.current) setChecking(false);
      }
    })();

    return () => {
      cancelled = true;
      probeGenRef.current += 1;
      refreshGenRef.current += 1;
      setCredentialPending(false);
    };
  }, [minLevel, authUserUid, authUserEmail, probeTick, recheckAccess]);

  // #5952: keep the account token fresh. A Firebase ID token expires in an
  // hour and /admin is a tab that stays open all day; without this the
  // dashboard would start 403ing mid-afternoon and read as a rejected
  // credential. `getIdToken` returns the cached token until it is near expiry,
  // so this is almost always free. `adminAuthRefreshToken` is a no-op unless
  // the tab is actually on the account path.
  useEffect(() => {
    if (checking || auth.mode !== "account" || !authSecretRef.current) return;
    let cancelled = false;

    const refresh = async () => {
      const myRefreshGen = ++refreshGenRef.current;
      try {
        const token = await (await import("@/lib/firebase")).getIdToken();
        if (cancelled) return;
        if (!token) {
          recheckAccess();
          return;
        }
        if (myRefreshGen !== refreshGenRef.current) return;
        if (token === authSecretRef.current) {
          setCredentialPending(false);
          return;
        }
        // A different credential was observed: freeze the current form and any
        // pending retries immediately while identity verification is in flight.
        setCredentialPending(true);
        const body = await adminFetchJSON("/api/admin/access-levels/me", token);
        if (cancelled) return;
        const refreshed = readAccessWhoami(body, token);
        const isSameAccountAuthorized = Boolean(
          refreshed &&
            accessLevelMeets(refreshed.accessLevel, minLevel) &&
            refreshed.userId !== null &&
            refreshed.userId === resolvedUserIdRef.current,
        );
        if (!isSameAccountAuthorized) {
          // Different account, missing user id, or unauthorized credential:
          // immediately unmount A and re-probe even if a newer refresh is still
          // pending, so A cannot submit or retry while the second lookup hangs.
          recheckAccess();
          return;
        }
        if (myRefreshGen === refreshGenRef.current) {
          setAuth((prev) => adminAuthRefreshToken(prev, token));
          setCredentialPending(false);
        }
      } catch {
        // A failed refresh probe is never allowed to swap credentials;
        // re-probe if the active token cannot be verified.
        if (!cancelled) recheckAccess();
      }
    };

    const timer = setInterval(refresh, ACCOUNT_TOKEN_REFRESH_MS);
    // Coming back to a tab left open past the token's life or returning from an
    // offline period is the common case, so refresh on focus and online.
    window.addEventListener("focus", refresh);
    window.addEventListener("online", refresh);
    return () => {
      cancelled = true;
      refreshGenRef.current += 1;
      setCredentialPending(false);
      clearInterval(timer);
      window.removeEventListener("focus", refresh);
      window.removeEventListener("online", refresh);
    };
  }, [checking, authUserUid, auth.mode, minLevel, recheckAccess]);

  if (checking) {
    return (
      <div className="min-h-screen flex items-center justify-center bg-surface-deep">
        <div className="text-sm text-text-muted animate-pulse">
          {allowSecretFallback ? "Loading admin..." : "Checking account..."}
        </div>
      </div>
    );
  }

  if (!auth.secret) {
    if (!allowSecretFallback) {
      return (
        <LabelAccessGate
          signedIn={pendingAccount.signedIn || Boolean(authUserUid)}
          email={pendingAccount.email ?? authUserEmail}
          onRecheck={recheckAccess}
        />
      );
    }
    return (
      <AdminSecretPrompt
        rejected={auth.rejected}
        onSubmit={(value) => setAuth(adminAuthSubmit(value))}
      />
    );
  }

  return (
    <AdminAuthContext.Provider
      value={{
        secret: auth.secret,
        mode: auth.mode,
        email: auth.email,
        accountSessionId: auth.accountSessionId ?? null,
        displayName: auth.displayName ?? null,
        accessLevel: auth.accessLevel ?? null,
        credentialPending,
        clearSecret,
      }}
    >
      {children}
    </AdminAuthContext.Provider>
  );
}
