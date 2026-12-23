"use client";

import { useState, useEffect, useRef, useCallback } from "react";
import { createPortal } from "react-dom";
import { useRouter } from "next/navigation";
import { fetchSearchCompletions, fetchTypeahead } from "@/lib/api";
import type { SearchCompletion, TypeaheadSuggestion } from "@/lib/api";
import { formatProbabilityPercent } from "@/lib/probabilityDisplay";
import { buildTeamPageUrl } from "@/lib/teamUrls";
import { eventPath } from "@/lib/eventKey";
import { matchCuratedConcepts } from "@/lib/curatedConcepts";
import { getRecentSearches, saveRecentSearch } from "@/lib/recentSearches";
import { TypeaheadRequestGate } from "@/lib/typeaheadRace";
import { typeaheadWithCollections } from "@/lib/discover/collectionFeed";
// #1620: shared with the desktop SearchBar. Phones never received #993 Slice A
// because this component rendered its own, poorer row. Logic there, classes here.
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
import { useAnalyticsContext } from "@/components/Analytics";

interface Props {
  isOpen: boolean;
  onClose: () => void;
}

export default function MobileSearchOverlay({ isOpen, onClose }: Props) {
  const router = useRouter();
  const { track } = useAnalyticsContext();
  const inputRef = useRef<HTMLInputElement>(null);
  const [query, setQuery] = useState("");
  const [suggestions, setSuggestions] = useState<TypeaheadSuggestion[]>([]);
  const [completions, setCompletions] = useState<SearchCompletion[]>([]);
  const [didYouMean, setDidYouMean] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const debounceRef = useRef<NodeJS.Timeout | null>(null);
  const lastQueryRef = useRef(query);
  // Stale-response / cancellation guard (L2-178 introduced abort; L2-198 closes
  // the residual clear/close/unmount races and shares the primitive with the
  // desktop SearchBar). Cancels the previous in-flight typeahead and refuses to
  // publish any request that no longer owns the gate. See lib/typeaheadRace.ts.
  const gate = useRef(new TypeaheadRequestGate()).current;
  const recentSearches = getRecentSearches();
  // LAT-P178: the overlay MUST be portalled out of the header subtree.
  //
  // `MobileSearchTrigger` renders this component as a sibling of the search
  // button, i.e. inside `<header class="... backdrop-blur-lg">`. A non-`none`
  // `backdrop-filter` makes that element the CONTAINING BLOCK for every
  // `position: fixed` descendant, so the root `fixed inset-0` below resolved
  // against the 57px-tall header instead of the viewport: the overlay computed
  // to 56px, its `flex-1` results list to height 0, and the suggestions painted
  // clipped underneath the page. They were in the DOM and Playwright called
  // them "visible", but `elementFromPoint` at their centre returned the page
  // header — so on a phone the box looked empty and nothing was tappable.
  // Alex hit exactly this ("attempted a search but typeahead never appeared").
  // Portalling to `document.body` leaves the header's containing block behind
  // and is invisible to the design system; removing the blur would not be.
  const [portalTarget, setPortalTarget] = useState<HTMLElement | null>(null);
  useEffect(() => setPortalTarget(document.body), []);

  useEffect(() => {
    if (isOpen) {
      setTimeout(() => inputRef.current?.focus(), 100);
      document.body.style.overflow = "hidden";
    } else {
      document.body.style.overflow = "";
      // Closing must cancel any in-flight typeahead and clear ALL derived state
      // (suggestions AND did-you-mean) — otherwise a slow response lands after
      // close and flashes stale results/spelling on the next reopen (L2-198).
      gate.cancel();
      setQuery("");
      setSuggestions([]);
      setDidYouMean(null);
      setLoading(false);
    }
    return () => { document.body.style.overflow = ""; };
  }, [isOpen, gate]);

  // Abort any in-flight typeahead on unmount so a late response can't call
  // setState on a dead surface (L2-198).
  useEffect(() => () => { gate.cancel(); }, [gate]);

  const fetchSuggestions = useCallback(async (q: string) => {
    if (q.trim().length < 2) {
      // Clearing/shortening below threshold must also cancel the in-flight
      // request so a slow response for the prior query can't repopulate a
      // cleared field (L2-198 stale-response race).
      gate.cancel();
      setSuggestions([]);
      setCompletions([]);
      setDidYouMean(null);
      setLoading(false);
      return;
    }
    // Cancel any in-flight typeahead so stale results can't overwrite fresh ones.
    const controller = gate.begin();
    const completionQuery = q.trim();

    setLoading(true);
    setCompletions([]);
    if (typeof fetchSearchCompletions === "function") {
      void fetchSearchCompletions(completionQuery, controller.signal)
        .then((res) => {
          if (!gate.owns(controller)) return;
          setCompletions(Array.isArray(res?.completions) ? res.completions : []);
        })
        .catch(() => {
          if (!gate.owns(controller)) return;
          setCompletions([]);
        });
    }
    // L2-96: curated concept hubs (e.g. "midterms") not derivable from market names.
    const curated = matchCuratedConcepts(q);
    try {
      const data = await fetchTypeahead(q, controller.signal);
      // Request-generation guard (L2-198): only the owning request publishes, so
      // a superseded/cleared/closed request can never overwrite fresh results.
      if (!gate.owns(controller)) return;
      const backendSuggestions = typeaheadWithCollections(data.suggestions, data.collections);
      const backendKeys = new Set(
        backendSuggestions.map((s) => s.event_key || s.href).filter(Boolean)
      );
      setSuggestions([
        ...curated.filter((c) => !backendKeys.has(c.event_key || c.href)),
        ...backendSuggestions,
      ]);
      setDidYouMean(data.did_you_mean ?? null);
      // #1620: the phone reports answer exposure too. Until now only the desktop
      // dropdown emitted this, so `answer_visible_typeahead` described half the
      // user base — and the half that HAD the feature.
      const withAnswer = countAnswersShown(data.suggestions);
      if (withAnswer > 0) {
        track("answer_visible_typeahead", {
          query: q,
          answers_shown: withAnswer,
          surface: "mobile",
        });
      }
    } catch (err) {
      // A newer keystroke aborted this request — a fresher one owns the state.
      if (err instanceof DOMException && err.name === "AbortError") return;
      // A superseded/cleared request must not publish its fallback either.
      if (!gate.owns(controller)) return;
      setSuggestions(curated);
    } finally {
      // Only the latest request clears the spinner; a superseded (aborted)
      // request must not turn it off out from under the fresh one.
      if (gate.owns(controller)) setLoading(false);
    }
  }, [gate, track]);

  useEffect(() => {
    if (lastQueryRef.current !== query) {
      lastQueryRef.current = query;
      gate.cancel();
      setSuggestions((prev) => (prev.length === 0 ? prev : []));
      setCompletions((prev) => (prev.length === 0 ? prev : []));
      setDidYouMean((prev) => (prev === null ? prev : null));
    }
    if (debounceRef.current) clearTimeout(debounceRef.current);
    debounceRef.current = setTimeout(() => fetchSuggestions(query), 200);
    return () => { if (debounceRef.current) clearTimeout(debounceRef.current); };
  }, [query, fetchSuggestions, gate]);

  const navigate = (url: string, searchText?: string) => {
    if (searchText) saveRecentSearch(searchText);
    onClose();
    router.push(url);
  };

  const selectSuggestion = (s: TypeaheadSuggestion) => {
    saveRecentSearch(s.text);
    onClose();
    switch (s.type) {
      case "team": {
        const url = s.team_slug ? buildTeamPageUrl(s.text, s.sport_key) : null;
        router.push(url || `/search?q=${encodeURIComponent(s.text)}`);
        break;
      }
      case "event":
        if (s.event_id) router.push(`/events/${s.event_id}`);
        break;
      case "futures":
        if (s.market_id) router.push(`/futures/${s.market_id}`);
        break;
      case "event_concept":
        // L2-96: event-concept hub page (/event/[key]) — was previously a no-op
        // on mobile, so concept suggestions (tournaments, elections) dead-clicked.
        if (s.event_key) router.push(eventPath(s.event_key));
        break;
      case "hub":
        // L2-88 parity with desktop: competition-hub landing shortcut.
        router.push(s.href || `/hub/${s.competition ?? ""}`);
        break;
    }
  };

  if (!isOpen || !portalTarget) return null;

  const showRecent = !query && recentSearches.length > 0;
  const visibleCompletions = filterCatalogCompletions(completions, suggestions);

  return createPortal(
    <div className="fixed inset-0 z-[100] bg-surface-deep flex flex-col" role="dialog" aria-label="Search" aria-modal="true">
      {/* Header */}
      <div className="flex items-center gap-3 px-4 pt-safe-top pb-3 border-b border-surface-border bg-surface-card" role="search">
        <div className="flex-1 relative">
          <input
            ref={inputRef}
            type="text"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && query.length >= 2) {
                navigate(`/search?q=${encodeURIComponent(query)}`, query);
              }
            }}
            placeholder="Search teams, games, futures..."
            aria-label="Search teams, games, and futures"
            className="w-full bg-surface-elevated border border-surface-border rounded-full px-4 py-2.5 text-base text-text-primary placeholder-text-muted focus:outline-none focus:ring-2 focus:ring-accent-brand/30"
            autoComplete="off"
            autoCapitalize="off"
            spellCheck={false}
          />
          {loading && (
            <span className="absolute right-4 top-1/2 -translate-y-1/2 text-text-muted animate-pulse">...</span>
          )}
        </div>
        <button
          onClick={onClose}
          aria-label="Close search"
          className="text-sm font-medium text-text-secondary hover:text-text-primary px-1"
        >
          Cancel
        </button>
      </div>

      {/* Results */}
      <div className="flex-1 overflow-y-auto">
        {/* Did you mean */}
        {didYouMean && (
          <button
            onClick={() => { setQuery(didYouMean); setDidYouMean(null); }}
            className="w-full text-left px-5 py-3 text-sm text-text-secondary border-b border-surface-border"
          >
            Showing results for <span className="font-medium text-text-primary">{didYouMean}</span>
          </button>
        )}

        {/* Recent searches */}
        {showRecent && (
          <div>
            <div className="px-5 pt-4 pb-2 text-xs text-text-muted font-medium uppercase tracking-wide">
              Recent
            </div>
            {recentSearches.map((s) => (
              <button
                key={s}
                onClick={() => setQuery(s)}
                className="w-full text-left px-5 py-3 flex items-center gap-3 hover:bg-surface-elevated/50 active:bg-surface-elevated"
              >
                <span className="text-text-muted text-sm">{"\u{1F552}"}</span>
                <span className="text-text-primary text-base">{s}</span>
              </button>
            ))}
          </div>
        )}

        {/* Suggestions */}
        {suggestions.map((s, idx) => (
          <button
            key={`${s.type}-${s.text}-${idx}`}
            onClick={() => selectSuggestion(s)}
            // UX-P086: marked so the browser rail can photograph THIS surface.
            // #1620's fix shipped in cycle 35 and was never rendered-proven on a
            // phone; the desktop and phone rows are now marked identically so one
            // pack grades both and neither can drift unphotographed again.
            data-testid="search-suggestion"
            data-suggestion-type={s.type}
            className="w-full text-left px-5 py-3 flex items-center gap-3 hover:bg-surface-elevated/50 active:bg-surface-elevated"
          >
            <span className="text-base flex-shrink-0 w-6 text-center">
              {s.type === "team" && (s.logo ? <img src={s.logo} alt="" className="w-6 h-6 rounded-sm" /> : teamFallbackIcon(s))}
              {s.type === "event" && (s.status === "live" ? <span className="text-red-500">{"\u{1F534}"}</span> : "\u{1F4C5}")}
              {s.type === "futures" && "\u{1F4C8}"}
              {s.type === "event_concept" && "\u{1F3C6}"}
              {s.type === "hub" && (s.emoji || "\u{1F3DF}")}
            </span>
            <div className="flex-1 min-w-0">
              {/* #5197: two lines, not one — see the note in SearchBar.tsx.
                  This is the surface the defect was shot on (390px). */}
              <div className="text-base text-text-primary line-clamp-2" data-testid="search-suggestion-title">
                {suggestionDisplayText(s)}
              </div>
              {(() => {
                const sub = suggestionSubtitle(s);
                if (!sub) return null;
                if (sub.kind === "futures-answer") {
                  // #993 Slice A, finally on the phone: lead with the answer.
                  const { leader, second, movement } = sub.answer;
                  return (
                    <div className="text-xs text-text-secondary truncate mt-0.5" data-testid="search-answer">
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
                  // T2-1 (#5058). The phone is the surface the friend's task is
                  // graded on, so this ships to both dropdowns in one change —
                  // #993 Slice A reached desktop only and sat unnoticed on the
                  // phone for months, which is the whole reason this module
                  // holds the logic and the components hold only classes.
                  return (
                    <div
                      className="text-xs text-text-secondary overflow-hidden mt-0.5"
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
                  return <div className="text-xs text-accent-brand mt-0.5">{sub.text}</div>;
                }
                return <div className="text-xs text-text-muted mt-0.5">{sub.text}</div>;
              })()}
            </div>
            <span className="text-xs text-text-muted flex-shrink-0">
              {suggestionTypeLabel(s)}
            </span>
          </button>
        ))}

        {/* Catalog title completions (840: D) */}
        {visibleCompletions.length > 0 && (
          <div data-testid="search-completions" className={suggestions.length > 0 ? "border-t border-surface-border" : ""}>
            <div className="px-5 pt-3 pb-1 text-xs font-medium uppercase tracking-wide text-text-muted">
              Completions
            </div>
            {visibleCompletions.map((item, idx) => (
              <button
                key={`${item.type}-${item.text}-${idx}`}
                type="button"
                onClick={() => navigate(`/search?q=${encodeURIComponent(item.text)}`, item.text)}
                data-testid="search-completion"
                className="w-full min-h-[44px] text-left px-5 py-3 flex items-center justify-between gap-3 hover:bg-surface-elevated/50 active:bg-surface-elevated"
              >
                <span className="text-base text-text-primary truncate">{item.text}</span>
                <span className="text-xs text-text-muted flex-shrink-0">
                  {completionTypeLabel(item.type)}
                </span>
              </button>
            ))}
          </div>
        )}

        {/* Full search link */}
        {query.length >= 2 && (
          <button
            onClick={() => navigate(`/search?q=${encodeURIComponent(query)}`, query)}
            className="w-full text-left px-5 py-3 text-base text-text-secondary hover:bg-surface-elevated/50 border-t border-surface-border"
          >
            See all results for &ldquo;{query}&rdquo;
          </button>
        )}
      </div>
    </div>,
    portalTarget
  );
}
