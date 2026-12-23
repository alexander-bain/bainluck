"use client";

import { useState, useEffect, useRef, useCallback } from "react";
import { useRouter } from "next/navigation";
import { fetchSearchCompletions, fetchTypeahead, fetchTrendingSearches } from "@/lib/api";
import type { SearchCompletion, TypeaheadSuggestion } from "@/lib/api";
import { formatProbabilityPercent } from "@/lib/probabilityDisplay";
import { useAnalyticsContext } from "@/components/Analytics";
import { buildTeamPageUrl } from "@/lib/teamUrls";
import { eventPath } from "@/lib/eventKey";
import { matchCuratedConcepts } from "@/lib/curatedConcepts";
import { getRecentSearches, saveRecentSearch } from "@/lib/recentSearches";
import { TypeaheadRequestGate } from "@/lib/typeaheadRace";
import { typeaheadWithCollections } from "@/lib/discover/collectionFeed";
import { FailedReadNotice } from "@/components/FailedReadNotice";
// #1620: row presentation is shared with MobileSearchOverlay so the two
// dropdowns cannot drift again. Logic there, classes here.
import {
  completionTypeLabel,
  countAnswersShown,
  filterCatalogCompletions,
  suggestionDisplayText,
  suggestionSubtitle,
  suggestionTypeLabel,
  teamFallbackIcon,
  isMovementWorthShowing,
  toPercent,
  outcomePercent,
} from "@/lib/searchSuggestionDisplay";

interface SearchBarProps {
  initialQuery?: string;
  placeholder?: string;
  compact?: boolean;
}

export default function SearchBar({
  initialQuery = "",
  placeholder = "Search teams, games, futures...",
  compact = false,
}: SearchBarProps) {
  const router = useRouter();
  const { track } = useAnalyticsContext();
  const [query, setQuery] = useState(initialQuery);
  const [suggestions, setSuggestions] = useState<TypeaheadSuggestion[]>([]);
  const [completions, setCompletions] = useState<SearchCompletion[]>([]);
  const [didYouMean, setDidYouMean] = useState<string | null>(null);
  const [isOpen, setIsOpen] = useState(false);
  const [suggestError, setSuggestError] = useState(false);
  const [showRecent, setShowRecent] = useState(false);
  const [selectedIndex, setSelectedIndex] = useState(-1);
  const [loading, setLoading] = useState(false);
  const [recentSearches, setRecentSearches] = useState<string[]>([]);
  const [trendingSearches, setTrendingSearches] = useState<string[]>([]);

  const inputRef = useRef<HTMLInputElement>(null);
  const dropdownRef = useRef<HTMLDivElement>(null);
  const debounceRef = useRef<NodeJS.Timeout | null>(null);
  // Stale-response / cancellation guard (L2-198). Cancels the previous in-flight
  // typeahead so a slow earlier keystroke can't clobber a newer one, and refuses
  // to publish any request that no longer owns the gate (cleared field, navigated
  // away, unmounted). Shared primitive: see lib/typeaheadRace.ts.
  const gate = useRef(new TypeaheadRequestGate()).current;
  const lastQueryRef = useRef(query);

  // Load recent searches on mount; trending cached for 5 min
  useEffect(() => {
    setRecentSearches(getRecentSearches());
    const TRENDING_CACHE_KEY = "bainluck:trending";
    const TRENDING_TTL = 300_000;
    const cached = sessionStorage.getItem(TRENDING_CACHE_KEY);
    if (cached) {
      try {
        const { data, ts } = JSON.parse(cached);
        if (Date.now() - ts < TRENDING_TTL) { setTrendingSearches(data); return; }
      } catch {}
    }
    fetchTrendingSearches()
      .then((res) => {
        const top = res.trending.map((t) => t.query).slice(0, 5);
        setTrendingSearches(top);
        sessionStorage.setItem(TRENDING_CACHE_KEY, JSON.stringify({ data: top, ts: Date.now() }));
      })
      .catch(() => {});
  }, []);

  // Cmd+K / Ctrl+K global shortcut
  useEffect(() => {
    function handleGlobalKey(e: KeyboardEvent) {
      if ((e.metaKey || e.ctrlKey) && e.key === "k") {
        e.preventDefault();
        inputRef.current?.focus();
      }
    }
    document.addEventListener("keydown", handleGlobalKey);
    return () => document.removeEventListener("keydown", handleGlobalKey);
  }, []);

  // Abort any in-flight typeahead when the search bar unmounts (navigation
  // away) so a late response can't call setState on a dead surface (L2-198).
  useEffect(() => () => { gate.cancel(); }, [gate]);

  const fetchSuggestions = useCallback(async (q: string) => {
    if (q.trim().length < 2) {
      // Clearing (or shortening below the threshold) must also cancel any
      // in-flight request — otherwise a slow response for the prior, longer
      // query lands after the field is cleared and repopulates the dropdown
      // (L2-198 stale-response race). Cancel, drop ownership, and reset state.
      gate.cancel();
      setSuggestions([]);
      setCompletions([]);
      setDidYouMean(null);
      setSuggestError(false);
      setLoading(false);
      setIsOpen(false);
      return;
    }

    // Cancel any in-flight typeahead so stale results can't overwrite fresh ones.
    const controller = gate.begin();
    const completionQuery = q.trim();
    let hasCompletions = false;

    setLoading(true);
    setSuggestError(false);
    setShowRecent(false);
    setCompletions([]);
    if (typeof fetchSearchCompletions === "function") {
      void fetchSearchCompletions(completionQuery, controller.signal)
        .then((res) => {
          if (!gate.owns(controller)) return;
          const items = Array.isArray(res?.completions) ? res.completions : [];
          hasCompletions = items.length > 0;
          setCompletions(items);
          if (hasCompletions) setIsOpen(true);
        })
        .catch(() => {
          if (!gate.owns(controller)) return;
          setCompletions([]);
        });
    }
    // L2-96: curated concept hubs (e.g. "midterms" → the 2026 elections page)
    // whose phrase no market NAME contains, so the backend won't derive them.
    const curated = matchCuratedConcepts(q);
    try {
      const data = await fetchTypeahead(q, controller.signal);
      // Request-generation guard (L2-198): only the owning request may publish.
      // Belt-and-suspenders with the AbortController — if the transport ever
      // resolves a superseded/cleared/unmounted request, this still drops it so
      // query N-1 can never overwrite query N.
      if (!gate.owns(controller)) return;
      const backendSuggestions = typeaheadWithCollections(data.suggestions, data.collections);
      const backendKeys = new Set(
        backendSuggestions.map((s) => s.event_key || s.href).filter(Boolean)
      );
      const merged = [
        ...curated.filter((c) => !backendKeys.has(c.event_key || c.href)),
        ...backendSuggestions,
      ];
      // L2-158 Item 3 (frontend half): for team-name queries, float the matching
      // team page to the top so "pats"/"celtics" lands on the team page first.
      // (Backend relevance ranking is the separate gold-query program.)
      setSuggestions(rankTeamsFirst(merged, q));
      setDidYouMean(data.did_you_mean ?? null);
      setIsOpen(merged.length > 0 || hasCompletions);
      // #993 Slice A: measure real exposure of the answer-in-typeahead so the
      // Alex-test interviews can be cross-checked against it.
      const withAnswer = countAnswersShown(data.suggestions);
      if (withAnswer > 0) {
        track("answer_visible_typeahead", {
          query: q,
          answers_shown: withAnswer,
          surface: "desktop",
        });
      }
    } catch (err) {
      // A newer keystroke aborted this request — a fresher one owns the state.
      if (err instanceof DOMException && err.name === "AbortError") return;
      // A superseded/cleared request must not publish its fallback either.
      if (!gate.owns(controller)) return;
      // Backend down/slow: still surface curated hubs AND report failed read so
      // a failed typeahead never silently closes the dropdown on a typed query.
      setSuggestError(true);
      setSuggestions(curated);
      setIsOpen(true);
    } finally {
      // Only the latest request clears the loading flag; a superseded (aborted)
      // request must not turn the spinner off out from under the fresh one.
      if (gate.owns(controller)) setLoading(false);
    }
  }, [track, gate]);

  useEffect(() => {
    if (lastQueryRef.current !== query) {
      lastQueryRef.current = query;
      gate.cancel();
      setSuggestions((prev) => (prev.length === 0 ? prev : []));
      setCompletions((prev) => (prev.length === 0 ? prev : []));
      setDidYouMean((prev) => (prev === null ? prev : null));
      setSuggestError(false);
    }
    if (debounceRef.current) clearTimeout(debounceRef.current);
    debounceRef.current = setTimeout(() => {
      fetchSuggestions(query);
    }, 150);
    return () => {
      if (debounceRef.current) clearTimeout(debounceRef.current);
    };
  }, [query, fetchSuggestions, gate]);

  useEffect(() => {
    function handleClick(e: MouseEvent) {
      if (
        dropdownRef.current &&
        !dropdownRef.current.contains(e.target as Node) &&
        inputRef.current &&
        !inputRef.current.contains(e.target as Node)
      ) {
        setIsOpen(false);
        setShowRecent(false);
      }
    }
    document.addEventListener("mousedown", handleClick);
    return () => document.removeEventListener("mousedown", handleClick);
  }, []);

  // Drop any in-flight typeahead once the user commits to a destination, so a
  // late response can't reopen the dropdown after navigation (L2-198).
  const cancelInFlightTypeahead = () => gate.cancel();

  const navigateToSearch = (q: string) => {
    cancelInFlightTypeahead();
    saveRecentSearch(q);
    setRecentSearches(getRecentSearches());
    router.push(`/search?q=${encodeURIComponent(q)}`);
    setIsOpen(false);
    setShowRecent(false);
  };

  const selectSuggestion = (suggestion: TypeaheadSuggestion) => {
    cancelInFlightTypeahead();
    setIsOpen(false);
    setShowRecent(false);
    setQuery("");

    saveRecentSearch(suggestion.text);
    setRecentSearches(getRecentSearches());

    const teamUrl = suggestion.team_slug
      ? buildTeamPageUrl(suggestion.text, suggestion.sport_key)
      : null;
    track('navigation_click', {
      click_type: 'search_typeahead' as const,
      from_page: 'search',
      to_page: suggestion.type === 'event' ? `/events/${suggestion.event_id}`
        : suggestion.type === 'event_concept' ? (suggestion.event_key ? eventPath(suggestion.event_key) : `/search?q=${suggestion.text}`)
        : suggestion.type === 'hub' ? (suggestion.href || `/hub/${suggestion.competition}`)
        : suggestion.type === 'futures' ? `/futures/${suggestion.market_id}`
        : teamUrl || `/search?q=${suggestion.text}`,
    });

    switch (suggestion.type) {
      case "hub":
        // L2-88: competition-hub landing shortcut (/hub/<slug>).
        router.push(suggestion.href || `/hub/${suggestion.competition ?? ""}`);
        break;
      case "team":
        if (teamUrl) {
          router.push(teamUrl);
        } else {
          router.push(`/search?q=${encodeURIComponent(suggestion.text)}`);
        }
        break;
      case "event":
        if (suggestion.event_id) {
          router.push(`/events/${suggestion.event_id}`);
        }
        break;
      case "event_concept":
        // L2-65: tournament concept page (/event/[key]).
        if (suggestion.event_key) {
          router.push(eventPath(suggestion.event_key));
        }
        break;
      case "futures":
        if (suggestion.market_id) {
          router.push(`/futures/${suggestion.market_id}`);
        }
        break;
    }
  };

  const handleKeyDown = (e: React.KeyboardEvent) => {
    if (showRecent && recentSearches.length > 0) {
      switch (e.key) {
        case "ArrowDown":
          e.preventDefault();
          setSelectedIndex((prev) =>
            prev < recentSearches.length - 1 ? prev + 1 : prev
          );
          return;
        case "ArrowUp":
          e.preventDefault();
          setSelectedIndex((prev) => (prev > 0 ? prev - 1 : -1));
          return;
        case "Enter":
          e.preventDefault();
          if (selectedIndex >= 0 && recentSearches[selectedIndex]) {
            setQuery(recentSearches[selectedIndex]);
            setShowRecent(false);
          }
          return;
        case "Escape":
          setShowRecent(false);
          setSelectedIndex(-1);
          return;
      }
    }

    if (!isOpen) {
      if (e.key === "Enter" && query.length >= 2) {
        navigateToSearch(query);
      }
      return;
    }

    switch (e.key) {
      case "ArrowDown":
        e.preventDefault();
        setSelectedIndex((prev) =>
          prev < suggestions.length - 1 ? prev + 1 : prev
        );
        break;
      case "ArrowUp":
        e.preventDefault();
        setSelectedIndex((prev) => (prev > 0 ? prev - 1 : -1));
        break;
      case "Enter":
        e.preventDefault();
        if (selectedIndex >= 0 && suggestions[selectedIndex]) {
          selectSuggestion(suggestions[selectedIndex]);
        } else if (query.length >= 2) {
          navigateToSearch(query);
        }
        break;
      case "Escape":
        setIsOpen(false);
        setSelectedIndex(-1);
        break;
    }
  };

  const visibleCompletions = filterCatalogCompletions(completions, suggestions);

  const selectCompletion = (item: SearchCompletion) => {
    setQuery(item.text);
    navigateToSearch(item.text);
  };

  const handleFocus = () => {
    if (suggestions.length > 0 || visibleCompletions.length > 0 || suggestError) {
      setIsOpen(true);
    } else if (!query && (recentSearches.length > 0 || trendingSearches.length > 0)) {
      setShowRecent(true);
      setSelectedIndex(-1);
    }
  };

  return (
    <div className="relative" role="search" aria-label="Site search">
      <div className="relative">
        <input
          ref={inputRef}
          type="text"
          value={query}
          onChange={(e) => {
            setQuery(e.target.value);
            setSelectedIndex(-1);
            if (!e.target.value) setShowRecent(recentSearches.length > 0);
          }}
          onFocus={handleFocus}
          onKeyDown={handleKeyDown}
          placeholder={placeholder}
          aria-label="Search teams, games, and futures"
          aria-autocomplete="list"
          aria-expanded={isOpen || showRecent}
          role="combobox"
          autoComplete="off"
          className={`w-full bg-surface-elevated border border-surface-border rounded-full text-text-primary placeholder-text-muted focus:outline-none focus:ring-2 focus:ring-accent-brand/30 focus:border-accent-brand/40 transition-colors ${
            compact ? "px-4 py-1.5 text-sm pr-16" : "px-5 py-2.5 text-base pr-20"
          }`}
        />
        <div
          className={`absolute right-3 top-1/2 -translate-y-1/2 flex items-center gap-1.5 text-text-muted ${
            compact ? "text-sm" : "text-base"
          }`}
        >
          {loading ? (
            <span className="animate-pulse">...</span>
          ) : (
            <>
              <kbd className="hidden lg:inline-flex items-center gap-0.5 px-1.5 py-0.5 text-[10px] font-mono text-text-muted/60 bg-surface-card border border-surface-border rounded">
                <span className="text-[9px]">{"⌘"}</span>K
              </kbd>
              <span className="text-sm">{"\u{1F50D}"}</span>
            </>
          )}
        </div>
      </div>

      {/* Recent + trending searches dropdown */}
      {showRecent && !isOpen && (recentSearches.length > 0 || trendingSearches.length > 0) && (
        <div
          ref={dropdownRef}
          className="absolute z-50 w-full min-w-[360px] sm:min-w-[480px] right-0 mt-1 bg-surface-card rounded-xl shadow-lg border border-surface-border overflow-hidden"
          role="listbox"
          aria-label="Search suggestions"
        >
          {recentSearches.length > 0 && (
            <>
              <div className="px-4 py-2 text-xs text-text-muted font-medium uppercase tracking-wide">
                Recent
              </div>
              {recentSearches.map((s, idx) => (
                <button
                  key={s}
                  onClick={() => {
                    setQuery(s);
                    setShowRecent(false);
                  }}
                  onMouseEnter={() => setSelectedIndex(idx)}
                  className={`w-full text-left px-4 py-2 flex items-center gap-3 text-sm transition-colors ${
                    idx === selectedIndex ? "bg-surface-elevated" : "hover:bg-surface-elevated/50"
                  }`}
                >
                  <span className="text-text-muted text-xs">{"\u{1F552}"}</span>
                  <span className="text-text-primary">{s}</span>
                </button>
              ))}
            </>
          )}
          {trendingSearches.length > 0 && (
            <>
              <div className="px-4 py-2 text-xs text-text-muted font-medium uppercase tracking-wide border-t border-surface-border">
                Trending
              </div>
              <div className="px-4 pb-3 flex flex-wrap gap-1.5">
                {trendingSearches.map((t) => (
                  <button
                    key={t}
                    onClick={() => {
                      setQuery(t);
                      setShowRecent(false);
                    }}
                    className="px-3 py-1 text-xs font-medium rounded-full bg-surface-elevated text-text-secondary hover:text-text-primary hover:bg-surface-border transition-colors"
                  >
                    {t}
                  </button>
                ))}
              </div>
            </>
          )}
        </div>
      )}

      {/* Typeahead dropdown */}
      {isOpen && (suggestions.length > 0 || visibleCompletions.length > 0 || suggestError) && (
        <div
          ref={dropdownRef}
          className="absolute z-50 w-full min-w-[360px] sm:min-w-[480px] right-0 mt-1 bg-surface-card rounded-xl shadow-lg border border-surface-border overflow-hidden"
          role="listbox"
          aria-label="Search results"
        >
          {suggestError && (
            <FailedReadNotice
              compact
              message="Couldn't load suggestions."
              onRetry={() => void fetchSuggestions(query)}
              className="px-4 py-3 text-center border-b border-surface-border"
            />
          )}
          {didYouMean && (
            <button
              onClick={() => {
                setQuery(didYouMean);
                setDidYouMean(null);
              }}
              className="w-full text-left px-4 py-2 text-xs text-text-secondary border-b border-surface-border hover:bg-surface-elevated/50"
            >
              Showing results for <span className="font-medium text-text-primary">{didYouMean}</span>
            </button>
          )}
          {suggestions.map((suggestion, idx) => (
            <button
              key={`${suggestion.type}-${suggestion.text}-${idx}`}
              onClick={() => selectSuggestion(suggestion)}
              onMouseEnter={() => setSelectedIndex(idx)}
              role="option"
              aria-selected={idx === selectedIndex}
              // UX-P086: same marks as the phone overlay, so one browser pack
              // grades both surfaces and the desktop side stays the control.
              data-testid="search-suggestion"
              data-suggestion-type={suggestion.type}
              className={`w-full text-left px-4 py-2.5 flex items-center gap-3 transition-colors ${
                idx === selectedIndex ? "bg-surface-elevated" : "hover:bg-surface-elevated/50"
              }`}
            >
              <span className="text-sm flex-shrink-0 w-5 text-center">
                {suggestion.type === "team" && (
                  suggestion.logo ? (
                    <img
                      src={suggestion.logo}
                      alt=""
                      className="w-5 h-5 rounded-sm"
                    />
                  ) : (
                    <span>{teamFallbackIcon(suggestion)}</span>
                  )
                )}
                {suggestion.type === "event" && (
                  suggestion.status === "live" ? (
                    <span className="text-red-500">{"\u{1F534}"}</span>
                  ) : (
                    <span>{"\u{1F4C5}"}</span>
                  )
                )}
                {suggestion.type === "futures" && <span>{"\u{1F4C8}"}</span>}
                {suggestion.type === "event_concept" && <span>{"\u{1F3C6}"}</span>}
                {suggestion.type === "hub" && <span>{suggestion.emoji || "\u{1F3DF}"}</span>}
              </span>

              <div className="flex-1 min-w-0">
                {/* #5197: two lines, not one. `truncate` cut every one of five
                    consecutive rows to the identical "New York Mets vs. New
                    York Yank…" — the shared matchup is 36 characters and the
                    row holds ~30, so the distinguishing tail ("7th Inning
                    Winner") was exactly what went. Unlike #4866 the matchup
                    cannot be dropped here: a dropdown has no page context. */}
                <div className="text-sm text-text-primary line-clamp-2" data-testid="search-suggestion-title">
                  {suggestionDisplayText(suggestion)}
                </div>
                {(() => {
                  const sub = suggestionSubtitle(suggestion);
                  if (!sub) return null;
                  if (sub.kind === "futures-answer") {
                    // #993 Slice A: lead with the answer — leader + probability
                    // (already #23-normalized server-side), then the runner-up
                    // as space allows, with a movement arrow when |Δ24h| ≥ 2pts.
                    const { leader, second, movement } = sub.answer;
                    return (
                      <div className="text-xs text-text-secondary truncate" data-testid="search-answer">
                        <span className="text-text-primary font-medium">
                          {leader.name}{" "}
                          {formatProbabilityPercent(leader.probability, { rendered: outcomePercent(leader), open: true })}
                        </span>
                        {isMovementWorthShowing(movement) && (
                          <span className={movement > 0 ? "text-accent-live" : "text-accent-danger"}>
                            {" "}{movement > 0 ? "↑" : "↓"}{Math.abs(toPercent(movement))}
                          </span>
                        )}
                        {second && (
                          <span className="text-text-muted">
                            {" · "}{second.name}{" "}
                            {formatProbabilityPercent(second.probability, { rendered: outcomePercent(second), open: true })}
                          </span>
                        )}
                      </div>
                    );
                  }
                  if (sub.kind === "team-season") {
                    // T2-1 (#5058): the friend's task answered without a click.
                    return (
                      <div
                        className="text-xs text-text-secondary overflow-hidden"
                        data-testid="search-team-season"
                      >
                        {sub.answers.map((a, i) => (
                          <span key={a.key}>
                            {/* The separator sits OUTSIDE the nowrap span on
                                purpose: its spaces are the only break
                                opportunity in the line. */}
                            {i > 0 && <span className="text-text-muted">{" · "}</span>}
                            <span className="whitespace-nowrap">
                              {a.label}{" "}
                              <span className="text-text-primary font-medium">
                                {formatProbabilityPercent(a.probability, { rendered: toPercent(a.probability), open: true })}
                              </span>
                            </span>
                          </span>
                        ))}
                      </div>
                    );
                  }
                  if (sub.kind === "futures-label") {
                    return <div className="text-xs text-accent-brand">{sub.text}</div>;
                  }
                  return <div className="text-xs text-charcoal">{sub.text}</div>;
                })()}
              </div>

              <span className="text-xs text-text-muted flex-shrink-0">
                {suggestionTypeLabel(suggestion)}
              </span>
            </button>
          ))}

          {visibleCompletions.length > 0 && (
            <div data-testid="search-completions" className={suggestions.length > 0 ? "border-t border-surface-border" : ""}>
              <div className="px-4 pt-2 pb-1 text-[11px] font-medium uppercase tracking-wide text-text-muted">
                Completions
              </div>
              {visibleCompletions.map((item, idx) => (
                <button
                  key={`${item.type}-${item.text}-${idx}`}
                  type="button"
                  onClick={() => selectCompletion(item)}
                  data-testid="search-completion"
                  className="w-full min-h-[44px] text-left px-4 py-2 flex items-center justify-between gap-3 hover:bg-surface-elevated/50 transition-colors"
                >
                  <span className="text-sm text-text-primary truncate">{item.text}</span>
                  <span className="text-xs text-text-muted flex-shrink-0">
                    {completionTypeLabel(item.type)}
                  </span>
                </button>
              ))}
            </div>
          )}

          {query.length >= 2 && (
            <button
              onClick={() => navigateToSearch(query)}
              className="w-full text-left px-4 py-2 bg-surface-elevated/50 text-sm text-text-secondary hover:bg-surface-elevated border-t border-surface-border"
            >
              See all results for &ldquo;{query}&rdquo;
            </button>
          )}
        </div>
      )}
    </div>
  );
}


/**
 * Stable-partition typeahead suggestions so team pages matching the query rank
 * first. #12290 uses the server's owned-name verdict, including aliases. An
 * older cached response falls back to the prior name/abbreviation heuristic.
 * Relative order is preserved
 * within both the promoted and non-promoted groups; when nothing matches the
 * list is returned unchanged.
 */
export function rankTeamsFirst(
  list: TypeaheadSuggestion[],
  query: string,
): TypeaheadSuggestion[] {
  const q = query.trim().toLowerCase();
  if (!q) return list;
  const isStrongTeam = (s: TypeaheadSuggestion): boolean => {
    if (s.type !== "team") return false;
    // #12290: the server owns aliases that the public response does not carry.
    // Keep the old fallback for responses cached before this additive field.
    if (typeof s.query_names_team === "boolean") return s.query_names_team;
    const name = (s.text || "").toLowerCase();
    if (!name) return false;
    if (name.startsWith(q) || q.startsWith(name)) return true;
    if (q.length >= 3 && name.includes(q)) return true;
    const abbr = (s.abbreviation || "").toLowerCase();
    return abbr.length > 0 && abbr === q;
  };
  const promoted = list.filter(isStrongTeam);
  if (promoted.length === 0) return list;
  const rest = list.filter((s) => !isStrongTeam(s));
  return [...promoted, ...rest];
}

// formatFuturesName / formatEventTime moved to lib/searchSuggestionDisplay.ts
// (#1620) so the phone dropdown gets the same treatment. Do not re-declare them
// here — __tests__/components/searchDropdownParity.test.ts fails if you do.
