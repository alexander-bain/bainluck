"use client";

import { createContext, useContext, useMemo } from "react";
import { adminFetch, adminFetchJSON } from "@/lib/adminFetch";

// Injected by a local rehearsal. Never derive these from the browser's live
// account token, a URL parameter, public build settings or browser storage.
type Session = { uid: string; origin: string; bearer: string };
export const LocalSearchSession = createContext<Session | null>(null);

function loopback(origin: string): boolean {
  try {
    const url = new URL(origin);
    return url.origin === origin && ["http:", "https:"].includes(url.protocol) &&
      ["127.0.0.1", "[::1]", "localhost"].includes(url.hostname);
  } catch {
    return false;
  }
}

export type LocalSearchPost = (
  action: "search-preview" | "answers",
  body: Record<string, unknown>,
  signal?: AbortSignal,
) => Promise<Response>;

export type LocalInbox = {
  id: string;
  read: typeof adminFetchJSON;
  post: LocalSearchPost;
};

const options: RequestInit = {
  cache: "no-store", redirect: "error", credentials: "omit", referrerPolicy: "no-referrer",
};

// Invalid local configurations must never fall back to the normal provider.
export function useLocalInbox(uid?: string): LocalInbox | "invalid" | null {
  const local = useContext(LocalSearchSession);
  return useMemo(() => {
    if (!local) return null;
    const { origin, bearer } = local;
    if (process.env.NODE_ENV === "production" || typeof window === "undefined" ||
        !loopback(window.location.origin) || !loopback(origin) ||
        !uid || uid !== local.uid || !bearer.trim()) return "invalid";
    return {
      id: `${uid}:${origin}`,
      read: async <T>(path: string) => {
        if (!path.startsWith("/api/admin/ranking/label/")) throw new Error("Invalid label path");
        try {
          return await adminFetchJSON<T>(origin + path, bearer, options);
        } catch {
          throw new Error("Could not load the local assignment.");
        }
      },
      post: (action: "search-preview" | "answers", body: Record<string, unknown>, signal?: AbortSignal) =>
        adminFetch(`${origin}/api/admin/ranking/label/${action}`, bearer, {
          ...options,
          method: "POST",
          signal,
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(body),
        }),
    };
  }, [local, uid]);
}
