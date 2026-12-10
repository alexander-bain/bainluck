import * as React from "react";
import { containerPath, fetchCollection, type CollectionHub } from "@/lib/collections";

type CacheFn = <T extends (...args: never[]) => unknown>(fn: T) => T;
const reactCache = (React as unknown as { cache?: CacheFn }).cache;
const withRequestCache: CacheFn = (fn) => (typeof reactCache === "function" ? reactCache(fn) : fn);

/**
 * #13103 / #15382: One server-side container read per request, shared between
 * `layout.tsx` (`generateMetadata`) and `page.tsx`.
 */
export const loadServerCollection = withRequestCache(
  async (slug: string): Promise<CollectionHub | null> => {
    if (!containerPath(slug)) return null;
    try {
      return await fetchCollection(slug, AbortSignal.timeout(2500));
    } catch {
      return null;
    }
  },
);
