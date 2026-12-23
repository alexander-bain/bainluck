"use client";

import { useState, useCallback, useEffect, useRef } from "react";
import useSWR from "swr";
import Link from "next/link";
import { fetchFuturesBrowse, fetchFuturesCategories, formatProbability } from "@/lib/api";
import { createSearchDebouncer } from "@/lib/searchDebounce";
import { toTitleCaseAcronymSafe } from "@/lib/titleCase";
import { isRenderedMove } from "@/lib/probabilityDisplay";
import { categoryEmoji } from "@/lib/categoryEmoji";
import { describeLoadFailure } from "@/lib/loadFailure";
import type { FuturesBrowseItem } from "@/lib/types";
import { FailedReadNotice } from "@/components/FailedReadNotice";

/**
 * How long the in-category search box waits for typing to settle before it asks
 * the server anything (LAT-P142). Exported so a test asserts the SHIPPED number
 * rather than a copy of it. 200 ms is `MobileSearchOverlay`'s value — the other
 * input in this app that gates a network call behind a debounce.
 */
export const SEARCH_DEBOUNCE_MS = 200;

// #4326 — the emoji map that used to live here is now `lib/categoryEmoji.ts`,
// read by Discover cards and /categories too. It carried its own answers for
// ten shelves; the two a reader was most likely to notice were `health` (💊
// here, 🏥 everywhere else including the app) and `economics` (📊 here, 📈 on
// the Discover card the reader had just tapped).
//
// The `other` fallback stays 📋 and is also the shared map's `other` entry, so
// an unnamed shelf reads the same on every surface.

// Overrides for labels the acronym-safe caser can't derive (single-token names
// that should split into words). Acronyms (mma/epl/mlb/…) and underscore names
// (horse_racing → "Horse Racing") are handled by toTitleCaseAcronymSafe.
const CATEGORY_LABELS: Record<string, string> = {
  aussierules: "Aussie Rules",
};

function formatCategoryName(s: string): string {
  if (CATEGORY_LABELS[s]) return CATEGORY_LABELS[s];
  return toTitleCaseAcronymSafe(s);
}

export function isValidCategoryEntry(c: unknown): boolean {
  return (
    Boolean(c) &&
    typeof c === "object" &&
    !Array.isArray(c) &&
    typeof (c as { key?: unknown }).key === "string" &&
    (c as { key: string }).key.trim().length > 0
  );
}

export function isMalformedCategoriesPayload(raw: unknown): boolean {
  if (raw === null) return true;
  if (raw === undefined) return false;
  if (typeof raw !== "object" || Array.isArray(raw)) return true;
  const cats = (raw as { categories?: unknown }).categories;
  if (!Array.isArray(cats)) return true;
  return cats.some((c) => !isValidCategoryEntry(c));
}

export async function fetchValidatedFuturesCategories() {
  const res = await fetchFuturesCategories();
  if (isMalformedCategoriesPayload(res)) {
    throw { status: 502, message: "Couldn't load categories." };
  }
  return res;
}

export function isValidCategoryBrowseItem(m: unknown): m is FuturesBrowseItem {
  if (!m || typeof m !== "object" || Array.isArray(m)) return false;
  const item = m as { id?: unknown; name?: unknown; top_outcomes?: unknown };
  return (
    typeof item.id === "number" &&
    Number.isFinite(item.id) &&
    typeof item.name === "string" &&
    item.name.trim().length > 0 &&
    Array.isArray(item.top_outcomes)
  );
}

export function isMalformedCategoryBrowsePayload(raw: unknown): boolean {
  if (raw === null) return true;
  if (raw === undefined) return false;
  if (typeof raw !== "object" || Array.isArray(raw)) return true;
  const items = (raw as { items?: unknown }).items;
  if (!Array.isArray(items)) return true;
  return items.some((m) => !isValidCategoryBrowseItem(m));
}

export default function CategoryBrowser() {
  const [expandedCategory, setExpandedCategory] = useState<string | null>(null);

  const {
    data: categoriesData,
    error: categoriesError,
    isLoading,
    mutate: retryCategories,
  } = useSWR("futures-categories", fetchValidatedFuturesCategories);

  const toggleCategory = useCallback((key: string) => {
    setExpandedCategory(prev => prev === key ? null : key);
  }, []);

  if (isLoading) {
    return (
      <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-4 gap-2">
        {Array.from({ length: 8 }).map((_, i) => (
          <div key={i} className="h-16 bg-surface-card rounded-card border border-surface-border animate-pulse" />
        ))}
      </div>
    );
  }

  const hasValidCachedCategories =
    categoriesData !== undefined && !isMalformedCategoriesPayload(categoriesData);

  if (!hasValidCachedCategories && (categoriesError || categoriesData !== undefined)) {
    const errStatus = (categoriesError as { status?: number } | null | undefined)?.status;
    if (!categoriesData && (errStatus === 404 || errStatus === 410)) {
      const desc = describeLoadFailure({ status: errStatus }, "category list");
      return (
        <div
          role="status"
          data-testid="categories-error"
          className="rounded-card border border-surface-border bg-surface-card px-5 py-6 text-center text-sm text-text-secondary space-y-2"
        >
          <p className="font-medium text-text-primary">{desc.title}</p>
          <p className="text-xs text-text-muted">{desc.message}</p>
          <Link
            href="/sports"
            className="inline-flex min-h-[44px] items-center text-xs font-medium text-accent-brand hover:underline"
          >
            Browse Sports
          </Link>
        </div>
      );
    }
    return (
      <FailedReadNotice
        message="Couldn't load categories."
        onRetry={() => { void retryCategories().catch(() => {}); }}
      />
    );
  }

  const validCategories = (categoriesData?.categories ?? []).filter(
    (c): c is NonNullable<typeof c> => isValidCategoryEntry(c),
  );

  if (validCategories.length === 0) {
    if (categoriesError) {
      return (
        <FailedReadNotice
          message="Couldn't load categories."
          onRetry={() => { void retryCategories().catch(() => {}); }}
        />
      );
    }
    return (
      <div
        className="rounded-card border border-surface-border bg-surface-card px-5 py-6 text-center text-sm text-text-secondary"
        data-testid="categories-empty-state"
      >
        No categories available right now.
      </div>
    );
  }

  const totalCount =
    typeof categoriesData?.total === "number" && Number.isFinite(categoriesData.total)
      ? categoriesData.total
      : null;

  return (
    <div className="space-y-4">
      {categoriesError && (
        <FailedReadNotice
          message="Couldn't refresh categories."
          onRetry={() => { void retryCategories().catch(() => {}); }}
        />
      )}
      <div className="flex items-center justify-between">
        <h2 className="text-sm font-semibold text-text-primary">
          Browse by category
        </h2>
        {totalCount !== null && (
          <span className="text-micro text-text-muted">
            {totalCount.toLocaleString()} markets
          </span>
        )}
      </div>

      <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-4 gap-2">
        {validCategories.map((cat) => {
          const categoryName = formatCategoryName(cat.key);
          const catCount =
            typeof cat.count === "number" && Number.isFinite(cat.count) ? cat.count : null;
          return (
            <button
              key={cat.key}
              onClick={() => toggleCategory(cat.key)}
              aria-expanded={expandedCategory === cat.key}
              aria-label={
                catCount !== null
                  ? `Browse ${categoryName} markets (${catCount})`
                  : `Browse ${categoryName} markets`
              }
              className={`flex items-center gap-2 p-3 rounded-card border transition-all text-left ${
                expandedCategory === cat.key
                  ? "bg-accent-brand/10 border-accent-brand/30 ring-1 ring-accent-brand/20"
                  : "bg-surface-card border-surface-border hover:bg-surface-elevated hover:border-text-muted"
              }`}
            >
              <span className="text-lg">{categoryEmoji(cat.key) ?? "📋"}</span>
              <div className="min-w-0">
                <div className="text-sm font-medium text-text-primary truncate">
                  {categoryName}
                </div>
                {catCount !== null && (
                  <div className="text-micro text-text-muted">{catCount}</div>
                )}
              </div>
            </button>
          );
        })}
      </div>

      {expandedCategory && (
        <CategoryMarkets
          key={expandedCategory}
          category={expandedCategory}
          onClose={() => setExpandedCategory(null)}
        />
      )}
    </div>
  );
}

export type BrowseSortMode = "biggest" | "soonest";

// Exported (named — the default export is still CategoryBrowser) so the debounce
// guards drive the SHIPPED component rather than a re-implementation of it. Same
// reason UX-P165 exported `CompactMarketCard` below. No behaviour change.
export function CategoryMarkets({ category, onClose }: { category: string; onClose: () => void }) {
  const [offset, setOffset] = useState(0);
  const [sort, setSort] = useState<BrowseSortMode>("biggest");
  const [allItems, setAllItems] = useState<FuturesBrowseItem[]>([]);
  // What the user has typed (renders instantly) vs what we have actually asked
  // the server for. LAT-P142 split these: the SWR key below reads the COMMITTED
  // one, so a keystroke no longer IS a request.
  const [searchQuery, setSearchQuery] = useState("");
  const [committedQuery, setCommittedQuery] = useState("");

  // LAT-P142 — why the SWR key reads `committedQuery` and not `searchQuery`.
  // Every keystroke used to BE a request, and the first two letters of a search
  // are the expensive ones: below three characters the trigram index cannot
  // serve `name ILIKE '%q%'` and Postgres scans (4,821 buffers vs 40, measured).
  // Full plan evidence and the deliberate absence of a minimum-length gate:
  // `lib/searchDebounce.ts`.
  const debouncerRef = useRef(createSearchDebouncer(SEARCH_DEBOUNCE_MS));

  useEffect(() => {
    // Already asked for: nothing to schedule. This also covers MOUNT, where both
    // are "" — without it the timer would fire and wipe the first page that had
    // just loaded.
    if (searchQuery === committedQuery) return;
    const debouncer = debouncerRef.current;
    debouncer.schedule(searchQuery, (q) => {
      setCommittedQuery(q);
      // Paging restarts with the query it belongs to. Held here rather than in
      // the keystroke handler so the list survives typing instead of flashing
      // skeletons on every letter.
      setOffset(0);
      setAllItems([]);
    });
    return () => debouncer.cancel();
  }, [searchQuery, committedQuery]);

  const handleSortChange = (nextSort: BrowseSortMode) => {
    if (nextSort === sort) return;
    setSort(nextSort);
    setOffset(0);
    setAllItems([]);
  };

  const { data, error: marketsError, isLoading, mutate: retryMarkets } = useSWR(
    ["futures-browse", category, offset, committedQuery, sort],
    async () => {
      const res = await fetchFuturesBrowse({
        category,
        q: committedQuery || undefined,
        sort: sort === "soonest" ? "soonest" : undefined,
        limit: 20,
        offset,
      });
      if (isMalformedCategoryBrowsePayload(res)) {
        throw { status: 502, message: "Couldn't load these markets." };
      }
      return res;
    },
    {
      onSuccess: (newData) => {
        if (isMalformedCategoryBrowsePayload(newData) || !newData) {
          return;
        }
        if (offset === 0) {
          setAllItems(newData.items);
        } else {
          setAllItems((prev) => {
            const seen = new Set(prev.map((m) => m.id));
            return [...prev, ...newData.items.filter((m) => !seen.has(m.id))];
          });
        }
      },
    }
  );

  const hasInvalidBrowsePayload = isMalformedCategoryBrowsePayload(data);

  // Sync from SWR cache hits too (e.g. toggling Biggest <-> Ending soon back).
  useEffect(() => {
    if (!data || isMalformedCategoryBrowsePayload(data)) {
      return;
    }
    if (offset === 0) {
      setAllItems(data.items);
    }
  }, [data, offset]);

  const handleLoadMore = () => {
    if (data?.has_more) {
      setOffset(prev => prev + 20);
    }
  };

  return (
    <div className="bg-surface-card rounded-card border border-surface-border p-4">
      <div className="flex flex-wrap items-center justify-between gap-2 mb-3">
        <h3 className="text-sm font-semibold text-text-primary flex items-center gap-2">
          <span>{categoryEmoji(category) ?? "📋"}</span>
          {formatCategoryName(category)}
          {data && !hasInvalidBrowsePayload && typeof data.total === "number" && Number.isFinite(data.total) && (
            <span className="text-micro text-text-muted font-normal">
              ({data.total})
            </span>
          )}
        </h3>
        <div className="flex items-center gap-2">
          <div
            role="group"
            aria-label="Sort markets"
            className="inline-flex items-center rounded-lg border border-surface-border bg-surface-deep p-0.5 text-micro"
          >
            <button
              type="button"
              onClick={() => handleSortChange("biggest")}
              aria-pressed={sort === "biggest"}
              className={`px-2.5 py-1 rounded-md font-medium transition-colors ${
                sort === "biggest"
                  ? "bg-surface-card text-text-primary border border-surface-border shadow-sm"
                  : "text-text-secondary hover:text-text-primary border border-transparent"
              }`}
            >
              Biggest
            </button>
            <button
              type="button"
              onClick={() => handleSortChange("soonest")}
              aria-pressed={sort === "soonest"}
              className={`px-2.5 py-1 rounded-md font-medium transition-colors ${
                sort === "soonest"
                  ? "bg-surface-card text-text-primary border border-surface-border shadow-sm"
                  : "text-text-secondary hover:text-text-primary border border-transparent"
              }`}
            >
              Ending soon
            </button>
          </div>
          <button
            onClick={onClose}
            aria-label="Close category"
            className="text-text-muted hover:text-text-primary transition-colors p-1"
          >
            <svg width="16" height="16" aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={2}>
              <path strokeLinecap="round" strokeLinejoin="round" d="M6 18L18 6M6 6l12 12" />
            </svg>
          </button>
        </div>
      </div>

      {/* Search within category */}
      <input
        type="text"
        value={searchQuery}
        onChange={(e) => setSearchQuery(e.target.value)}
        placeholder={`Search ${category}...`}
        aria-label={`Search within ${category}`}
        className="w-full px-3 py-1.5 text-xs border border-surface-border rounded-lg bg-surface-deep focus:outline-none focus:border-accent-brand/40 transition-colors mb-3"
      />

      {/* Market list */}
      <div className="space-y-1.5">
        {allItems.map((market) => (
          <CompactMarketCard key={market.id} market={market} />
        ))}
      </div>

      {isLoading && (
        <div className="space-y-1.5 mt-1.5">
          {Array.from({ length: 3 }).map((_, i) => (
            <div key={i} className="h-12 bg-surface-border/30 rounded animate-pulse" />
          ))}
        </div>
      )}

      {!isLoading && (marketsError || hasInvalidBrowsePayload) && (() => {
        const errStatus = (marketsError as { status?: number } | null | undefined)?.status;
        if (!hasInvalidBrowsePayload && (errStatus === 404 || errStatus === 410)) {
          const desc = describeLoadFailure({ status: errStatus }, "category");
          return (
            <div
              role="status"
              data-testid="category-markets-error"
              className="rounded-lg border border-surface-border bg-surface-deep px-4 py-4 text-center text-xs text-text-secondary space-y-2"
            >
              <p className="font-medium text-text-primary">{desc.title}</p>
              <p className="text-text-muted">{desc.message}</p>
              <button
                type="button"
                onClick={onClose}
                className="min-h-[44px] px-3 font-semibold text-accent-brand hover:underline"
              >
                Back to categories
              </button>
            </div>
          );
        }
        return (
          <FailedReadNotice
            compact
            message="Couldn't load these markets."
            onRetry={() => { void retryMarkets().catch(() => {}); }}
          />
        );
      })()}

      {!isLoading && !marketsError && !hasInvalidBrowsePayload && allItems.length === 0 && (
        <p className="text-xs text-text-secondary py-4 text-center">No markets found</p>
      )}

      {data?.has_more && !hasInvalidBrowsePayload && !isLoading && (
        <button
          onClick={handleLoadMore}
          aria-label={`Load more ${category} markets`}
          className="w-full mt-3 py-2 text-xs font-medium text-text-secondary hover:text-text-primary border border-surface-border rounded-lg hover:bg-surface-elevated transition-colors"
        >
          {typeof data.total === "number" && Number.isFinite(data.total)
            ? `Load more (${Math.max(0, data.total - allItems.length)} remaining)`
            : "Load more"}
        </button>
      )}
    </div>
  );
}

// UX-P165: exported (named — the default export is still CategoryBrowser) so the
// capture rig can render the shipped card. The first supported outcome is
// the market's one-line description.
export function CompactMarketCard({ market }: { market: FuturesBrowseItem }) {
  const outcomes = Array.isArray(market.top_outcomes) ? market.top_outcomes : [];
  const leader = outcomes.find((outcome) => outcome && outcome.probability != null);

  return (
    <Link href={`/futures/${market.id}`}>
      <div className="flex items-center justify-between gap-3 px-3 py-2 rounded-lg hover:bg-surface-elevated transition-colors">
        <div className="flex-1 min-w-0">
          <div className="text-xs font-medium text-text-primary truncate">
            {market.name}
          </div>
          {leader && (
            <div className="text-[11px] text-text-muted truncate">
              {leader.name}
              {leader.probability !== null && (
                <span className="ml-1 font-mono font-bold text-text-secondary">
                  {formatProbability(leader.probability, { open: true })}
                </span>
              )}
            </div>
          )}
        </div>
        <div className="flex-shrink-0 flex items-center gap-2">
          {/* UX-P275. This badge is an arrow with NO magnitude, so "ask the
              string" needs saying out loud: it inherits the same one-decimal
              threshold as every surface that does print one, because a direction
              claim off a rounding residue is the defect in its purest form — a
              green ▲ on a market that did not move. */}
          {isRenderedMove(leader?.movement) && (
            <span className={`text-[10px] font-medium ${
              leader!.movement! > 0 ? "text-accent-live" : "text-accent-danger"
            }`}>
              {leader!.movement! > 0 ? "▲" : "▼"}
            </span>
          )}
          <span className="text-micro text-text-muted">
            {market.outcome_count}
          </span>
        </div>
      </div>
    </Link>
  );
}
