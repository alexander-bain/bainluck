import * as React from "react";
import {
  containerPath,
  fetchCollection,
  fetchCollectionWeekNavigation,
  isNflWeekCollectionSlug,
  type CollectionHub,
  type CollectionWeekNavigation,
} from "@/lib/collections";
import {
  fetchLiveKeptCollection,
  type LiveKeptCollectionSpec,
} from "@/lib/liveCollections";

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

/**
 * NOW 2.3: Resolve an owner-kept question-kind collection from `GET /api/containers/live-sets`
 * when no legacy published container holds `slug`.
 */
export const loadServerLiveCollection = withRequestCache(
  async (slug: string): Promise<LiveKeptCollectionSpec | null> => {
    if (!containerPath(slug)) return null;
    try {
      return await fetchLiveKeptCollection(slug, AbortSignal.timeout(2500));
    } catch {
      return null;
    }
  },
);

/** #14341: prefetch week links on the server so first paint holds still instead of jumping after load. */
export const loadServerWeekNavigation = withRequestCache(
  async (slug: string): Promise<CollectionWeekNavigation | null> => {
    if (!isNflWeekCollectionSlug(slug)) return null;
    try {
      return await fetchCollectionWeekNavigation(slug, AbortSignal.timeout(1500));
    } catch {
      return null;
    }
  },
);
