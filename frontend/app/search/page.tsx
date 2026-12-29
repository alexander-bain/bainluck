"use client";

import { Suspense, useState, useEffect, useMemo, useRef } from "react";
import useSWR from "swr";
import { useSearchParams, useRouter } from "next/navigation";
import { markSearchDestination } from "@/lib/searchFunnel";
import Link from "next/link";
import { searchEvents, fetchSearchSuggestions, fetchFuturesCategories } from "@/lib/api";
import {
  buildAroundChanceQuery,
  describeNumberSearchRule,
  formatNumberSearchCardBadge,
  NUMBER_SEARCH_AROUND_PRESETS,
  NUMBER_SEARCH_SHORTCUTS,
  searchShortcutHref,
} from "@/lib/searchNumberShortcuts";
import { getLeagueDisplay, getEmojiForLeague, getSportLabel } from "@/lib/sportCategories";
import { usePinnedEvents, usePinnedFutures, usePageTracking, useScrollDepth, useEngagementTime, useAnalytics } from "@/hooks";
import { useSearchPriceStream } from "@/hooks/useSearchPriceStream";
import { useSearchResultRestoration } from "@/hooks/useSearchResultRestoration";
import { patchSearchFamilies, searchAnswerMarkets } from "@/lib/searchFuturesStream";
import EventCard from "@/components/EventCard";
import FuturesCard from "@/components/FuturesCard";
import SearchFamilyCard from "@/components/SearchFamilyCard";
import SearchInstantAnswerStrip from "@/components/SearchInstantAnswerStrip";
import { drawnSearchMarkets } from "@/lib/searchInstantAnswer";
import SearchMatchedOutcomeLine from "@/components/SearchMatchedOutcomeLine";
import SearchTeamCard from "@/components/SearchTeamCard";
import DiscoverCollectionCard from "@/components/discover/DiscoverCollectionCard";
import { admitSearchCollection } from "@/lib/discover/collectionFeed";
import { marketResults } from "./marketResults";
import CategoryBrowser, { fetchValidatedFuturesCategories } from "@/components/CategoryBrowser";
import { FailedReadNotice } from "@/components/FailedReadNotice";
import LoadingState from "@/components/LoadingState";
import SearchErrorFallback, {
  describeSearchFailure,
  SearchRefreshErrorBanner,
  type MaybeSearchApiError,
} from "@/components/SearchErrorFallback";
import SearchDegradedState from "@/components/SearchDegradedState";
import SearchTypeChoices from "@/components/SearchTypeChoices";
import { classifySearchTypeChoices, hasSearchTeamPage, type SearchResultKind } from "@/lib/searchTypeChoices";
import { searchAnswerState } from "@/lib/searchAnswerState";
import LeagueChips from "@/components/LeagueChips";
import { END_OF_FEED_CATEGORIES } from "@/components/discover/EndOfFeedCard";
import { eventPath } from "@/lib/eventKey";
import { hostCuesForEvents } from "@/lib/sameFixtureHostCue";
import { trackEvent } from "@/lib/analytics";
import type { FuturesFamily, FuturesMarket, SearchResponse, SearchSuggestion } from "@/lib/types";

// Stable, so an absent answer does not reset the live-price book each render.
const NO_FUTURES: FuturesMarket[] = [];
const NO_FAMILIES: FuturesFamily[] = [];
const NO_EVENTS: SearchResponse["results"] = [];

// Representative example queries spanning the search gold-set's classes (a team,
// a season future, a politics question) — a self-contained zero-state that works
// regardless of the backend ranking repair (#244) and softens the gap while it
// lands (companion to #1228's 89%-miss finding).
const EXAMPLE_QUERIES = ["Lakers", "Super Bowl", "2028 election"];

function SearchLoading() {
  return (
    <div data-testid="search-loading-slot">
      <LoadingState message="Loading search..." />
    </div>
  );
}

function NumberSearchShortcuts({
  activeKind,
  onSelect,
}: {
  activeKind?: string | null;
  onSelect?: (query: string) => void;
}) {
  const router = useRouter();
  const [aroundPct, setAroundPct] = useState<number>(40);

  return (
    <section className="mt-6" aria-label="Explore by chance" data-testid="number-search-shortcuts">
      <div className="flex flex-wrap items-baseline justify-between gap-2 mb-3">
        <h2 className="text-sm font-medium text-text-secondary">By chance</h2>
        <span className="text-xs text-text-muted">Live markets · sorted by match</span>
      </div>
      <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
        {NUMBER_SEARCH_SHORTCUTS.map((shortcut) => {
          const isActive = activeKind === shortcut.kind;
          if (shortcut.kind === "around_chance") {
            const targetQuery = buildAroundChanceQuery(aroundPct);
            const low = Math.max(0, aroundPct - 3);
            const high = Math.min(100, aroundPct + 3);
            return (
              <div
                key={shortcut.kind}
                data-testid={`number-shortcut-${shortcut.kind}`}
                className={`rounded-card border px-3.5 py-2.5 flex flex-col justify-between gap-2 ${
                  isActive
                    ? "border-text-primary bg-surface-elevated"
                    : "border-surface-border bg-surface-card"
                }`}
              >
                <div className="flex items-start justify-between gap-2">
                  <div>
                    <Link
                      href={searchShortcutHref(targetQuery)}
                      onClick={() => onSelect?.(targetQuery)}
                      className="text-sm font-semibold text-text-primary hover:underline inline-flex items-center min-h-[28px]"
                      data-testid="number-shortcut-around-link"
                    >
                      Around {aroundPct}%
                    </Link>
                    <p className="text-xs text-text-secondary mt-0.5">
                      {low}% to {high}%, nearest first
                    </p>
                  </div>
                  <button
                    type="button"
                    onClick={() => {
                      onSelect?.(targetQuery);
                      router.push(searchShortcutHref(targetQuery));
                    }}
                    className="min-h-[44px] px-3 rounded-lg border border-surface-border bg-surface-elevated text-xs font-semibold text-text-primary hover:border-text-primary transition-colors shrink-0"
                    data-testid="number-shortcut-around-go"
                  >
                    Search
                  </button>
                </div>
                <div className="flex flex-wrap gap-1.5" role="group" aria-label="Preset percentages">
                  {NUMBER_SEARCH_AROUND_PRESETS.map((pct) => (
                    <button
                      key={pct}
                      type="button"
                      onClick={() => setAroundPct(pct)}
                      aria-pressed={aroundPct === pct}
                      data-testid={`number-shortcut-preset-${pct}`}
                      className={`min-h-[36px] px-2.5 rounded-full text-xs font-medium border transition-colors ${
                        aroundPct === pct
                          ? "border-text-primary bg-text-primary text-surface-deep"
                          : "border-surface-border bg-surface-elevated text-text-secondary hover:text-text-primary"
                      }`}
                    >
                      {pct}%
                    </button>
                  ))}
                </div>
              </div>
            );
          }

          return (
            <Link
              key={shortcut.kind}
              href={searchShortcutHref(shortcut.query)}
              onClick={() => onSelect?.(shortcut.query)}
              data-testid={`number-shortcut-${shortcut.kind}`}
              className={`min-h-[44px] rounded-card border px-3.5 py-2.5 flex flex-col justify-center hover:border-text-primary hover:bg-surface-elevated transition-colors ${
                isActive
                  ? "border-text-primary bg-surface-elevated"
                  : "border-surface-border bg-surface-card"
              }`}
            >
              <span className="text-sm font-semibold text-text-primary">{shortcut.label}</span>
              <span className="text-xs text-text-secondary mt-0.5">{shortcut.rangeNote}</span>
            </Link>
          );
        })}
      </div>
    </section>
  );
}

function SuggestionChips({ suggestions }: { suggestions: SearchSuggestion[] }) {
  const router = useRouter();

  if (suggestions.length === 0) return null;

  return (
    <div className="pt-6" data-testid="search-suggestions">
      <h2 className="text-sm font-medium text-text-secondary mb-3">Right now</h2>
      <div className="flex flex-wrap gap-2">
        {suggestions.map((s, i) => (
          <button
            key={`${s.query}-${i}`}
            onClick={() => {
              if (s.type === "event" && s.event_id) {
                router.push(`/events/${s.event_id}`);
              } else if (s.type === "futures" && s.market_id) {
                router.push(`/futures/${s.market_id}`);
              } else {
                router.push(`/search?q=${encodeURIComponent(s.query)}`);
              }
            }}
            className="px-3 py-2 rounded-full bg-surface-card border border-surface-border text-sm text-text-primary hover:border-text-primary hover:bg-surface-elevated transition-colors text-left"
          >
            <span className="font-medium">{s.query}</span>
            <span className="text-text-secondary ml-1.5">{s.label}</span>
          </button>
        ))}
      </div>
    </div>
  );
}

// Honest zero-result state (L2-167 Item 2): "No results for X" + tappable
// suggestions — example queries, top leagues, and category browse — so a dead-end
// search always offers a next step. Purely presentational + navigational; the GA4
// page hooks live on the parent SearchContent.
function SearchZeroState({
  query,
  sportFilter,
  didYouMean,
  onClearFilter,
}: {
  query: string;
  sportFilter?: string;
  didYouMean?: string | null;
  onClearFilter: () => void;
}) {
  return (
    <div className="max-w-3xl mx-auto">
      <div role="status" className="mb-6 rounded-xl border border-surface-border bg-surface-card px-5 py-8 text-center">
        <h1 className="text-title-2 break-words text-text-primary mb-2">
          No results for &quot;{query}&quot;
        </h1>
        <p className="text-text-secondary">
          We couldn&apos;t find any teams, games, or markets
          {sportFilter && ` in ${getLeagueDisplay(sportFilter)}`} matching that. Try a shorter name or check the spelling.
        </p>
        {didYouMean && (
          <Link
            href={`/search?q=${encodeURIComponent(didYouMean)}`}
            className="mt-3 inline-block text-sm text-text-secondary hover:text-text-primary transition-colors"
          >
            Did you mean{" "}
            <span className="font-medium text-accent-brand">{didYouMean}</span>?
          </Link>
        )}
        {sportFilter && (
          <button
            onClick={onClearFilter}
            className="mt-4 block mx-auto text-sm text-text-primary underline hover:no-underline"
          >
            Clear sport filter
          </button>
        )}
      </div>

      {/* Example queries — representative of the gold-set classes */}
      <div className="mb-8">
        <p className="text-xs font-medium text-text-muted uppercase tracking-wide mb-3 text-center">
          Try searching for
        </p>
        <div className="flex flex-wrap justify-center gap-2">
          {EXAMPLE_QUERIES.map((q) => (
            <Link
              key={q}
              href={`/search?q=${encodeURIComponent(q)}`}
              className="px-3 py-2 rounded-full bg-surface-card border border-surface-border text-sm font-medium text-text-primary hover:border-text-primary hover:bg-surface-elevated transition-colors"
            >
              {q}
            </Link>
          ))}
        </div>
      </div>

      {/* Top leagues */}
      <div className="mb-8">
        <p className="text-xs font-medium text-text-muted uppercase tracking-wide mb-3">
          Jump to a league
        </p>
        <LeagueChips />
      </div>

      {/* Browse by category */}
      <div>
        <p className="text-xs font-medium text-text-muted uppercase tracking-wide mb-3">
          Browse by category
        </p>
        <div className="flex flex-wrap gap-2">
          {END_OF_FEED_CATEGORIES.map((c) => (
            <Link
              key={c.href}
              href={c.href}
              onClick={() =>
                trackEvent("navigation_click", {
                  click_type: "nav_tab",
                  from_page: "search_no_results",
                  to_page: c.href,
                })
              }
              className="rounded-full bg-surface-elevated text-text-secondary text-sm px-3 py-1.5 hover:text-text-primary hover:bg-surface-border transition-colors"
            >
              {c.label}
            </Link>
          ))}
        </div>
      </div>
    </div>
  );
}

function SectionHeader({ title, count }: { title: string; count: number }) {
  return (
    <h2 className="text-xs font-medium text-text-secondary uppercase tracking-wide mb-3 flex items-center gap-2">
      <span>{title}</span>
      <span className="text-text-muted">({count})</span>
    </h2>
  );
}

function hasInvalidSearchRecord(
  list: unknown,
  requiredStringKeys: string[] = [],
): boolean {
  if (list == null) return false;
  if (!Array.isArray(list)) return true;
  return list.some((item) => {
    if (!item || typeof item !== "object" || Array.isArray(item)) return true;
    const record = item as Record<string, unknown>;
    return requiredStringKeys.some(
      (key) => typeof record[key] !== "string" || record[key].trim().length === 0,
    );
  });
}

function SearchContent() {
  const searchParams = useSearchParams();
  const router = useRouter();
  const query = searchParams.get("q") || "";
  const sportFilter = searchParams.get("sport") || undefined;
  const pageParam = searchParams.get("page");
  const currentPage = pageParam ? parseInt(pageParam, 10) : 1;

  const { track } = useAnalytics();
  // Track one page_view when the search surface is entered — NOT on every query
  // change (query stays within the same /search route). search_submit /
  // search_result_click carry the per-query funnel signal instead.
  usePageTracking({ pageType: 'search', pageTitle: 'Search' });
  useScrollDepth({ pageType: 'search' });
  useEngagementTime({ pageType: 'search' });

  // SEARCH funnel step 1 (measurement_spec §2): fire once per mount when the
  // search surface opens, noting whether it opened already carrying a query.
  const searchOpenedRef = useRef(false);
  useEffect(() => {
    if (searchOpenedRef.current) return;
    searchOpenedRef.current = true;
    track('search_opened', { has_query: query.length >= 2, surface: 'search' });
  }, [query, track]);

  const [results, setResults] = useState<SearchResponse | null>(null);
  const resultsRef = useRef<SearchResponse | null>(null);
  resultsRef.current = results;
  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState<MaybeSearchApiError>(null);
  // #9731: Back from a result lands on that result again. `resultsKey` names the
  // search the results on screen answer, so nothing lands on another one's list;
  // an answer with nothing in it has nothing to land on, so the landing waits.
  const searchKey = JSON.stringify([query, sportFilter ?? "", currentPage]);
  const [resultsKey, setResultsKey] = useState<string | null>(null);
  const listsResults = [
    results?.results, results?.futures, results?.futures_families,
    results?.teams, results?.event_concepts, results?.collections,
  ].some((list) => (list?.length ?? 0) > 0);
  const rememberResultPosition = useSearchResultRestoration(
    searchKey,
    !isLoading && !error && resultsKey === searchKey && listsResults,
  );
  const [refreshError, setRefreshError] = useState<MaybeSearchApiError>(null);
  const [refreshTick, setRefreshTick] = useState(0);
  const prevRefreshTickRef = useRef(0);
  const prevSearchKeyRef = useRef<string | null>(null);
  const [isRefreshingNumbers, setIsRefreshingNumbers] = useState(false);
  const [suggestions, setSuggestions] = useState<SearchSuggestion[]>([]);
  const [suggestionsSettled, setSuggestionsSettled] = useState(false);
  const [suggestionsError, setSuggestionsError] = useState<MaybeSearchApiError>(null);
  const [suggestionsRetryTick, setSuggestionsRetryTick] = useState(0);
  const [selectedResultType, setSelectedResultType] = useState<SearchResultKind | null>(null);

  useEffect(() => {
    setSelectedResultType(null);
  }, [query, sportFilter, currentPage]);

  const isZeroState = !query || query.length < 2;
  const { isLoading: categoriesLoading } = useSWR(
    isZeroState ? "futures-categories" : null,
    fetchValidatedFuturesCategories,
  );

  const { isPinned, togglePin, isMaxReached } = usePinnedEvents();
  const {
    isPinned: isFuturesPinned,
    togglePin: toggleFuturesPin,
    isMaxReached: isFuturesMaxReached
  } = usePinnedFutures();

  // #10090: the open Kalshi/Polymarket futures cards, flat and in families,
  // re-price live while the page is open (`hooks/useSearchPriceStream`), and
  // so do its scheduled and live games.
  // Called before any early return; the input is memoised on the answer, since
  // a new array is a new answer and resets the live-price book.
  const answerMarkets = useMemo(
    () => searchAnswerMarkets(results?.futures ?? NO_FUTURES, results?.futures_families ?? NO_FAMILIES),
    [results],
  );
  const answerEvents = results?.results ?? NO_EVENTS;
  const { patchMarket: patchLive, patchEvent } = useSearchPriceStream(answerMarkets, answerEvents);
  const liveEvents = useMemo(() => {
    const next = answerEvents.map(patchEvent);
    return next.every((e, i) => e === answerEvents[i]) ? answerEvents : next;
  }, [answerEvents, patchEvent]);
  const liveFutures = useMemo(() => {
    const served = results?.futures ?? NO_FUTURES;
    const next = served.map(patchLive);
    return next.every((m, i) => m === served[i]) ? served : next;
  }, [results, patchLive]);
  const liveFamilies = useMemo(
    () => patchSearchFamilies(results?.futures_families ?? NO_FAMILIES, patchLive),
    [results, patchLive],
  );

  useEffect(() => {
    if (!query || query.length < 2) {
      prevSearchKeyRef.current = null;
      setResults(null);
      setError(null);
      setRefreshError(null);
      setIsLoading(false);
      setIsRefreshingNumbers(false);
      return;
    }

    const isRefresh = refreshTick > prevRefreshTickRef.current && prevSearchKeyRef.current === searchKey;
    prevRefreshTickRef.current = refreshTick;
    prevSearchKeyRef.current = searchKey;
    if (!isRefresh) {
      setResults(null);
      setIsLoading(true);
    }
    setError(null);
    setRefreshError(null);

    // Ignore-flag guard (L2-198): the results query is driven by the URL `q`
    // param, which changes rapidly as the user re-searches. Without this, a slow
    // response for an earlier query can land after a newer one and overwrite the
    // results (query N-1 clobbering query N). The cleanup flips `ignore` when the
    // effect re-runs (new query) or the page unmounts (navigation away), so a
    // superseded/late response is dropped instead of published.
    let ignore = false;
    // #10727: the same cleanup also aborts the superseded request, so it stops
    // downloading and never retries. `ignore` stays as the publication guard
    // for a response that resolved before the abort landed.
    const controller = new AbortController();

    searchEvents({
      q: query,
      sport: sportFilter,
      page: currentPage,
      per_page: 25,
    }, { signal: controller.signal, ...(isRefresh ? { cache: "no-store" as RequestCache } : {}) })
      .then((data) => {
        if (ignore) return;
        const hasReadableShape = Boolean(
          data &&
            typeof data === "object" &&
            !Array.isArray(data) &&
            (Array.isArray(data.results) ||
              Array.isArray(data.futures) ||
              Array.isArray(data.teams) ||
              Array.isArray(data.event_concepts) ||
              Array.isArray(data.collections) ||
              Array.isArray(data.degraded)),
        );
        const hasInvalidRecords =
          hasInvalidSearchRecord(data?.results) ||
          hasInvalidSearchRecord(data?.futures) ||
          hasInvalidSearchRecord(data?.futures_families) ||
          hasInvalidSearchRecord(data?.teams) ||
          hasInvalidSearchRecord(data?.event_concepts) ||
          hasInvalidSearchRecord(data?.collections) ||
          hasInvalidSearchRecord(data?.sports);
        if (!hasReadableShape || hasInvalidRecords) {
          throw { status: 502, message: "Search returned an unreadable response." };
        }
        setResults(data);
        setResultsKey(searchKey);
        setRefreshError(null);
        setIsLoading(false);
        setIsRefreshingNumbers(false);
        const eventCount = data.results?.length ?? 0;
        const futuresCount = data.futures?.length ?? 0;
        const collectionCount = (data.collections ?? []).filter((card) => admitSearchCollection(card)).length;
        track('search_submit', {
          query,
          results_count: eventCount,
          futures_count: futuresCount,
          surface: 'search',
        });
        // Queue 310 Item 3 — separates "search failed the reader" from "the
        // reader wandered off". Gated on BOTH counts: `results_count` alone is
        // events only, so a query answered entirely by futures would otherwise
        // be reported as a miss.
        // `query` is passed RAW on purpose — the sanitation boundary turns it
        // into query_hash/length/word_count and hard-drops the text, and that
        // hash is what joins this to search_submit / search_result_click.
        if (eventCount === 0 && futuresCount === 0 && collectionCount === 0) {
          track('search_no_results', {
            query,
            results_count: 0,
            surface: 'search',
          });
        }
      })
      .catch((err) => {
        if (ignore) return;
        const nextErr =
          err && typeof err === "object"
            ? (err as MaybeSearchApiError)
            : { message: String(err) };
        if (isRefresh && resultsRef.current !== null) {
          setRefreshError(nextErr);
        } else {
          setError(nextErr);
        }
        setIsLoading(false);
        setIsRefreshingNumbers(false);
      });

    return () => { ignore = true; controller.abort(); };
  }, [query, sportFilter, currentPage, searchKey, refreshTick]);

  useEffect(() => {
    if (!isZeroState) return;
    setSuggestionsSettled(false);
    setSuggestionsError(null);
    let ignore = false;
    fetchSearchSuggestions()
      .then((data) => {
        if (ignore) return;
        if (
          !data ||
          !Array.isArray(data.suggestions) ||
          hasInvalidSearchRecord(data.suggestions, ["query"])
        ) {
          setSuggestions([]);
          setSuggestionsError({ status: 502, message: "Suggestions returned an unreadable response." });
          setSuggestionsSettled(true);
          return;
        }
        setSuggestions(data.suggestions);
        setSuggestionsError(null);
        setSuggestionsSettled(true);
      })
      .catch((err) => {
        if (ignore) return;
        const nextErr =
          err && typeof err === "object"
            ? (err as MaybeSearchApiError)
            : { message: String(err) };
        setSuggestions([]);
        setSuggestionsError(nextErr);
        setSuggestionsSettled(true);
      });
    return () => { ignore = true; };
  }, [isZeroState, suggestionsRetryTick]);

  const setFilter = (sport: string | undefined) => {
    const params = new URLSearchParams();
    params.set("q", query);
    if (sport) params.set("sport", sport);
    router.push(`/search?${params.toString()}`);
  };

  const goToPage = (page: number) => {
    const params = new URLSearchParams();
    params.set("q", query);
    if (sportFilter) params.set("sport", sportFilter);
    params.set("page", page.toString());
    router.push(`/search?${params.toString()}`);
  };

  // Zero-state: wait for both suggestions and categories before painting
  // either section so CategoryBrowser never mounts high and jumps when
  // suggestions settle (#14341).
  if (isZeroState) {
    if (!suggestionsSettled || categoriesLoading) {
      return (
        <div key="search-zero-loading" className="max-w-3xl mx-auto" data-testid="search-zero-loading">
          <div className="text-center py-8">
            <p className="text-sm text-text-secondary">Loading suggestions...</p>
          </div>
        </div>
      );
    }
    return (
      <div key="search-zero-loaded" className="max-w-3xl mx-auto" data-testid="search-zero-loaded">
        <NumberSearchShortcuts />
        {suggestionsError ? (
          (() => {
            const desc = describeSearchFailure(suggestionsError, "suggestion list");
            if (!desc.retryable) {
              return (
                <div className="pt-6" data-testid="search-suggestions-error">
                  <div
                    role="status"
                    className="rounded-card border border-surface-border bg-surface-card px-4 py-3 text-sm text-text-secondary space-y-1.5"
                  >
                    <p className="font-medium text-text-primary">{desc.title}</p>
                    <p className="text-xs text-text-muted">{desc.message}</p>
                    <Link
                      href="/discover"
                      className="inline-flex min-h-[44px] items-center text-xs font-medium text-accent-brand hover:underline"
                    >
                      Browse Discover
                    </Link>
                  </div>
                </div>
              );
            }
            return (
              <div className="pt-6" data-testid="search-suggestions-error">
                <FailedReadNotice
                  compact
                  message="Couldn't load suggestions."
                  onRetry={() => setSuggestionsRetryTick((t) => t + 1)}
                />
              </div>
            );
          })()
        ) : (
          <SuggestionChips suggestions={suggestions} />
        )}
        <div className="mt-8">
          <CategoryBrowser />
        </div>
      </div>
    );
  }

  if (isLoading) {
    return (
      <div role="status" aria-live="polite" className="break-words rounded-xl border border-surface-border bg-surface-card px-5" data-testid="search-results-loading">
        <LoadingState message={`Searching for "${query}"...`} />
      </div>
    );
  }

  if (error) {
    return (
      <SearchErrorFallback
        error={error}
        onRetry={() => {
          setIsLoading(true);
          setError(null);
          setRefreshTick((t) => t + 1);
        }}
      />
    );
  }

  const linkedTeams = (results?.teams ?? []).filter((team) => hasSearchTeamPage(team));
  const hasTeams = linkedTeams.length > 0;
  const hasFutures = liveFutures.length > 0 || liveFamilies.length > 0;
  const hasEvents = results?.results && results.results.length > 0;
  const collections = (results?.collections ?? []).flatMap((card) => {
    const entry = admitSearchCollection(card);
    return entry ? [entry] : [];
  });
  const hasCollections = collections.length > 0;
  // #7529 — a split-squad home-and-home puts the same two clubs on this
  // page twice at the same minute; the cue is the only thing telling those
  // two cards apart. Empty map on every other query.
  const hostCues = hostCuesForEvents(results?.results ?? []);
  // #999 L2-65: event concepts (tournament pages) as first-class results.
  const eventConcepts = results?.event_concepts ?? [];
  const hasEventConcepts = eventConcepts.length > 0;

  const markets = marketResults(liveFutures, liveFamilies, Date.now());
  // #14073: the strip prints each row's number off the card that draws it, re-priced
  // live: a market on a card of its own by that card's rule, a market drawn as a row
  // of a group by the group's. Read off `marketResults`, which decides which it is.
  const instantAnswerDrawn = drawnSearchMarkets(markets);

  // #2239: an empty answer is two different facts and they had one rendering.
  // `/api/events/search` sheds stages against its 20,000 ms deadline and names
  // them in `degraded`; the page used to print "No results for X" over that —
  // an absence claim built from a request that gave up. See
  // `lib/searchAnswerState.ts` for why content still wins over `degraded`.
  const answerState = searchAnswerState({
    hasEvents: !!hasEvents,
    hasFutures: !!hasFutures,
    hasTeams: !!hasTeams,
    hasEventConcepts,
    hasCollections,
    degraded: results?.degraded,
  });

  if (results && answerState === "degraded") {
    return (
      <SearchDegradedState
        query={query}
        onRetry={() => {
          setIsLoading(true);
          setResults(null);
          setError(null);
          setRefreshTick((t) => t + 1);
        }}
      />
    );
  }

  const numberSearchMeta = results?.number_search ?? null;
  const numberSearchSummary = numberSearchMeta ? describeNumberSearchRule(numberSearchMeta) : null;
  const triggerNumberSearchRefresh = () => {
    setIsRefreshingNumbers(true);
    setRefreshTick((t) => t + 1);
  };

  if (!results || answerState === "empty") {
    if (numberSearchSummary) {
      return (
        <div>
          <div className="mb-4">
            <Link
              href="/search"
              className="text-sm text-text-secondary hover:text-text-primary inline-block"
            >
              ← Back to search
            </Link>
          </div>

          <div
            className="mb-4 rounded-card border border-surface-border bg-surface-card p-4 flex flex-wrap items-center justify-between gap-3"
            data-testid="number-search-banner"
          >
            <div className="min-w-0">
              <h1 className="text-title-2 font-semibold text-text-primary">{numberSearchSummary.title}</h1>
              <p className="text-xs text-text-secondary mt-1">{numberSearchSummary.rule}</p>
            </div>
            <button
              type="button"
              onClick={triggerNumberSearchRefresh}
              disabled={isRefreshingNumbers}
              data-testid="number-search-refresh"
              className="min-h-[44px] px-3.5 rounded-lg border border-surface-border bg-surface-elevated text-xs font-semibold text-text-primary hover:border-text-primary transition-colors shrink-0 disabled:opacity-60"
            >
              {isRefreshingNumbers ? "Refreshing..." : "Refresh numbers"}
            </button>
          </div>

          <SearchRefreshErrorBanner
            error={refreshError}
            onRetry={triggerNumberSearchRefresh}
            isRetrying={isRefreshingNumbers}
          />

          <div
            className="rounded-card border border-surface-border bg-surface-card p-5 text-sm text-text-secondary"
            data-testid="number-search-empty"
          >
            <p className="text-text-primary font-medium">
              Nothing fits right now. The numbers move, so try again later.
            </p>
            {sportFilter && (
              <button
                type="button"
                onClick={() => setFilter(undefined)}
                className="mt-3 text-xs font-medium text-text-primary underline hover:no-underline"
              >
                Clear sport filter
              </button>
            )}
          </div>

          <NumberSearchShortcuts activeKind={numberSearchMeta?.kind ?? null} />
        </div>
      );
    }

    return (
      <SearchZeroState
        query={query}
        sportFilter={sportFilter}
        didYouMean={results?.did_you_mean}
        onClearFilter={() => setFilter(undefined)}
      />
    );
  }

  // The type filters must count the groups actually rendered after splitting
  // mixed-status families. Include siblings absent from the flat response.
  const families = markets.open.flatMap(row => row.family ? [row.family] : []);
  const flatFutures = [...markets.open, ...markets.other, ...markets.past]
    .filter(row => !row.family).map(row => row.market);
  const futuresDisplayCount = families.length + flatFutures.length;
  const teamQuery = linkedTeams.some((team) => team.query_names_team === true);
  const totalEventsCount = results.pagination?.total_results ?? liveEvents.length;
  const totalPagesCount = results.pagination?.total_pages ?? 1;
  const hasPrevPage = results.pagination?.has_prev ?? currentPage > 1;
  const hasNextPage = results.pagination?.has_next ?? currentPage < totalPagesCount;
  const totalCount = linkedTeams.length
    + totalEventsCount
    + futuresDisplayCount
    + eventConcepts.length
    + collections.length;

  const rawTypeChoices = classifySearchTypeChoices({
    query,
    teams: linkedTeams,
    events: liveEvents,
    eventsTotalCount: totalEventsCount,
    futures: flatFutures,
    families,
    eventConcepts,
    collections,
  });
  const typeChoices = numberSearchSummary
    ? { mode: "single-type" as const, groups: rawTypeChoices.groups, uniqueExactHit: null }
    : rawTypeChoices;
  const activeTypeFilter =
    typeChoices.mode === "labeled-choices" &&
    selectedResultType &&
    typeChoices.groups.some((group) => group.kind === selectedResultType)
      ? selectedResultType
      : null;
  const showCollectionsSection =
    hasCollections && (!activeTypeFilter || activeTypeFilter === "collection");
  const showEventConceptsSection =
    hasEventConcepts && (!activeTypeFilter || activeTypeFilter === "event_concept");
  const showTeamsSection =
    hasTeams && (!activeTypeFilter || activeTypeFilter === "team");
  const showEventsSection =
    hasEvents && (!activeTypeFilter || activeTypeFilter === "event");
  const showFuturesSection =
    hasFutures && (!activeTypeFilter || activeTypeFilter === "futures");
  const exactHitKind =
    typeChoices.mode === "exact-hit" ? typeChoices.uniqueExactHit?.kind ?? null : null;

  const teamsSectionNode = showTeamsSection && (
    <section className="mb-8" aria-label="Teams" data-testid="search-section-team">
      <SectionHeader title="Teams" count={linkedTeams.length} />
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-3">
        {linkedTeams.map((team) => (
          <SearchTeamCard key={team.id} team={team} sports={results.sports} />
        ))}
      </div>
    </section>
  );

  const collectionsSectionNode = showCollectionsSection && (
    <section className="mb-8" aria-label="Collections" data-testid="search-section-collection">
      <SectionHeader title="Collections" count={collections.length} />
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-3">
        {collections.map((entry) => <DiscoverCollectionCard key={entry.slug} entry={entry} />)}
      </div>
    </section>
  );

  const eventConceptsSectionNode = showEventConceptsSection && (
    <section className="mb-8" aria-label="Events" data-testid="search-section-event_concept">
      <SectionHeader title="Events" count={eventConcepts.length} />
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-3">
        {eventConcepts.map((ec, index) => (
          <Link
            key={ec.key}
            href={eventPath(ec.key)}
            onClick={() => {
              track("search_result_click", { query, result_type: "event_concept", result_id: ec.key, position: index, surface: "search" });
              markSearchDestination({ query, result_type: "event_concept", result_id: ec.key, rank: index });
            }}
            className="flex items-center justify-between gap-2 rounded-card border border-surface-border bg-surface-card px-4 py-3 shadow-card hover:border-text-muted transition-colors group"
          >
            <div className="min-w-0">
              <div className="text-[11px] uppercase tracking-wide text-text-muted">{ec.domain}</div>
              <div className="text-sm font-semibold text-text-primary truncate group-hover:text-accent-brand transition-colors">
                {ec.name}
              </div>
            </div>
            <span className="text-text-muted group-hover:text-accent-brand transition-colors" aria-hidden="true">→</span>
          </Link>
        ))}
      </div>
    </section>
  );

  const eventsSectionNode = showEventsSection && (
    <section className="mb-8" aria-label="Games" data-testid="search-section-event">
      <SectionHeader
        title={typeChoices.mode === "labeled-choices" ? "Games" : (results.game_set?.title ?? "Games")}
        count={totalEventsCount}
      />
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-4">
        {liveEvents.map((event, index) => (
          <div key={event.id} onClick={() => {
            track('search_result_click', {
              query: query,
              result_type: 'event',
              result_id: event.id,
              position: index,
              surface: 'search',
            });
            markSearchDestination({ query, result_type: 'event', result_id: event.id, rank: index });
          }}>
            <EventCard
              event={event}
              showSport={!sportFilter}
              sourceSection="search_results"
              positionIndex={index}
              isPinned={isPinned(event.id)}
              onPinToggle={togglePin}
              pinDisabled={isMaxReached}
              hostCue={hostCues.get(event.id) ?? null}
            />
          </div>
        ))}
      </div>
    </section>
  );

  function marketSection(title: string, rows: typeof markets.open, offset: number) {
    if (!rows.length) return null;
    return (
      <section className="mb-8" aria-label={title}>
        <SectionHeader title={title} count={rows.length} />
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {rows.map(({ family, market }, i) => {
            const index = offset + i;
            const lead = index === 0 && rows === markets.open && !numberSearchSummary && currentPage === 1;
            const cardReason = numberSearchMeta ? formatNumberSearchCardBadge(market) : null;
            const clicked = (result_type: "futures" | "family_headline" | "family_member", result_id: number) => {
              track("search_result_click", { query, result_type, result_id, position: index, surface: "search" });
              markSearchDestination({ query, result_type, result_id, rank: index });
            };
            return (
              <div
                key={market.id}
                className={lead
                  ? "col-span-full min-w-0 rounded-xl bg-accent-brand/5 p-2 ring-1 ring-inset ring-accent-brand/40"
                  : family ? "min-w-0 sm:col-span-2" : "min-w-0"}
              >
                {lead && (
                  <p className="mb-2 flex items-center gap-2 px-1 text-sm font-semibold text-kit-accent">
                    <span aria-hidden="true" className="h-2 w-2 rounded-full bg-kit-accent" />
                    Top open match
                  </p>
                )}
                {family ? (
                  <SearchFamilyCard family={family} onRowClick={clicked} />
                ) : (
                  <div onClick={() => clicked("futures", market.id)}>
                    {cardReason && (
                      <div
                        className="mb-1.5 inline-flex items-center rounded-full border border-surface-border bg-surface-elevated px-2.5 py-0.5 text-xs font-semibold text-text-secondary tabular-nums"
                        data-testid={`number-search-card-badge-${market.id}`}
                      >
                        {cardReason}
                      </div>
                    )}
                    <SearchMatchedOutcomeLine market={market} />
                    <FuturesCard
                      market={market}
                      showSport={!sportFilter}
                      isPinned={isFuturesPinned(market.id)}
                      onPinToggle={toggleFuturesPin}
                      pinDisabled={isFuturesMaxReached}
                      games={answerEvents}
                      readsOpenFieldOuts
                    />
                  </div>
                )}
              </div>
            );
          })}
        </div>
      </section>
    );
  }

  const futuresSectionNode = showFuturesSection && (
    <div data-testid="search-section-futures">
      {marketSection("Open markets", markets.open, 0)}
      {marketSection("Other markets", markets.other, markets.open.length)}
      {marketSection("Closed and past markets", markets.past, markets.open.length + markets.other.length)}
    </div>
  );
  // A past game can be the strongest text match. Keep it reachable below
  // the open answers even when the response also contains scheduled games.
  const marketsFirst = showFuturesSection && markets.open.length > 0 &&
    liveEvents.some(e => e.status === "completed" || e.status === "closed");

  return (
    <div onClickCapture={rememberResultPosition}>
      {/* Header */}
      <div className="mb-6">
        <Link
          href="/"
          className="text-sm text-text-secondary hover:text-text-primary mb-2 inline-block"
        >
          ← Back
        </Link>
        <h1 className="text-title-1 break-words text-text-primary">
          Results for &quot;{query}&quot;
        </h1>
        <p className="text-text-secondary mt-1">
          {totalCount} result{totalCount !== 1 ? "s" : ""}
          {hasTeams && ` · ${linkedTeams.length} team${linkedTeams.length !== 1 ? "s" : ""}`}
          {hasEvents && ` · ${totalEventsCount} game${totalEventsCount !== 1 ? "s" : ""}`}
          {hasFutures && futuresDisplayCount > 0 && ` · ${futuresDisplayCount} market${futuresDisplayCount !== 1 ? "s" : ""}`}
          {hasEventConcepts && ` · ${eventConcepts.length} event${eventConcepts.length !== 1 ? "s" : ""}`}
          {hasCollections && ` · ${collections.length} collection${collections.length !== 1 ? "s" : ""}`}
        </p>
      </div>

      {/* #15578: Active number-search rule & refresh */}
      {numberSearchSummary && (
        <div
          className="mb-6 rounded-card border border-surface-border bg-surface-card p-4 flex flex-wrap items-center justify-between gap-3"
          data-testid="number-search-banner"
        >
          <div className="min-w-0">
            <div className="text-sm font-semibold text-text-primary">{numberSearchSummary.title}</div>
            <p className="text-xs text-text-secondary mt-0.5">{numberSearchSummary.rule}</p>
          </div>
          <button
            type="button"
            onClick={triggerNumberSearchRefresh}
            disabled={isRefreshingNumbers}
            data-testid="number-search-refresh"
            className="min-h-[44px] px-3.5 rounded-lg border border-surface-border bg-surface-elevated text-xs font-semibold text-text-primary hover:border-text-primary transition-colors shrink-0 disabled:opacity-60"
          >
            {isRefreshingNumbers ? "Refreshing..." : "Refresh numbers"}
          </button>
        </div>
      )}

      <SearchRefreshErrorBanner
        error={refreshError}
        onRetry={triggerNumberSearchRefresh}
        isRetrying={isRefreshingNumbers}
      />

      {/* Fuzzy correction banner */}
      {results.did_you_mean && (
        <div className="mb-4 text-sm text-text-secondary">
          Showing results for <span className="font-medium text-text-primary">{results.did_you_mean}</span>
        </div>
      )}

      {/* #14073: the searched thing's own numbers, before anything is scrolled. */}
      {currentPage === 1 && !sportFilter && !numberSearchSummary && (
        <SearchInstantAnswerStrip
          answer={results.instant_answer}
          markets={instantAnswerDrawn.flat}
          grouped={instantAnswerDrawn.grouped}
          onRowClick={(result_id, position) => {
            track("search_result_click", { query, result_type: "instant_answer", result_id, position, surface: "search" });
            markSearchDestination({ query, result_type: "instant_answer", result_id, rank: position });
          }}
        />
      )}

      {/* Sport filters */}
      {Array.isArray(results.sports) && results.sports.length > 1 && (
        <div className="mb-6 flex flex-wrap gap-2">
          <button
            onClick={() => setFilter(undefined)}
            className={`px-3 py-1.5 rounded-full text-sm font-medium transition-colors ${
              !sportFilter
                ? "bg-text-primary text-surface-deep"
                : "bg-surface-card border border-surface-border text-text-secondary hover:border-text-primary"
            }`}
          >
            All
          </button>
          {results.sports.map((sport) => (
            <button
              key={sport.key}
              onClick={() => setFilter(sport.key)}
              className={`px-3 py-1.5 rounded-full text-sm font-medium transition-colors flex items-center gap-1 ${
                sportFilter === sport.key
                  ? "bg-text-primary text-surface-deep"
                  : "bg-surface-card border border-surface-border text-text-secondary hover:border-text-primary"
              }`}
            >
              <span>{getEmojiForLeague(sport.key)}</span>
              {/* #4247: 15 `sports` rows store the raw key as their name
                  ("mma_other", "esports"), so the served name reaches the chip
                  unlabelled. #4358: routing ALL of them through the map instead
                  re-cased the 161 that do carry a brand ("Dutch Eredivisie" ->
                  "NETHERLANDS EREDIVISIE"). Prefer the served name; the map
                  answers only for the rows that named themselves after a key. */}
              <span>{getSportLabel(sport.key, sport.name)}</span>
              <span className="text-xs opacity-75">({sport.count})</span>
            </button>
          ))}
        </div>
      )}

      <SearchTypeChoices
        decision={typeChoices}
        query={query}
        totalCount={totalCount}
        selectedType={activeTypeFilter}
        onSelectType={setSelectedResultType}
      />

      {exactHitKind === "collection" && collectionsSectionNode}
      {exactHitKind === "event_concept" && eventConceptsSectionNode}
      {(exactHitKind === "team" || (!exactHitKind && teamQuery)) && teamsSectionNode}
      {exactHitKind === "event" && !marketsFirst && eventsSectionNode}
      {exactHitKind === "futures" && futuresSectionNode}

      {exactHitKind !== "collection" && collectionsSectionNode}
      {exactHitKind !== "event_concept" && eventConceptsSectionNode}
      {exactHitKind !== "team" && !(!exactHitKind && teamQuery) && teamsSectionNode}
      {exactHitKind !== "event" && !marketsFirst && eventsSectionNode}
      {exactHitKind !== "futures" && futuresSectionNode}
      {marketsFirst && eventsSectionNode}

      {/* Pagination */}
      {totalPagesCount > 1 && (
        <div className="mt-8 flex justify-center gap-2">
          <button
            onClick={() => goToPage(currentPage - 1)}
            disabled={!hasPrevPage}
            className={`px-4 py-2 rounded-lg text-sm font-medium transition-colors ${
              hasPrevPage
                ? "bg-surface-card border border-surface-border text-text-primary hover:bg-surface-elevated"
                : "bg-surface-deep text-text-muted cursor-not-allowed"
            }`}
          >
            ← Previous
          </button>
          <span className="px-4 py-2 text-sm text-text-secondary">
            Page {currentPage} of {totalPagesCount}
          </span>
          <button
            onClick={() => goToPage(currentPage + 1)}
            disabled={!hasNextPage}
            className={`px-4 py-2 rounded-lg text-sm font-medium transition-colors ${
              hasNextPage
                ? "bg-surface-card border border-surface-border text-text-primary hover:bg-surface-elevated"
                : "bg-surface-deep text-text-muted cursor-not-allowed"
            }`}
          >
            Next →
          </button>
        </div>
      )}
    </div>
  );
}

export default function SearchPage() {
  return (
    <div className="min-h-screen flow-root" data-testid="search-page-shell">
      <Suspense fallback={<SearchLoading />}>
        <SearchContent />
      </Suspense>
    </div>
  );
}
