"use client";

import { useMemo, useState, useCallback, useEffect, useRef } from "react";
import ErrorBoundary from "@/components/ErrorBoundary";
import Link from "next/link";
import useSWR from "swr";
import { useAuthContext } from "@/components/AuthProvider";
import AccountPitchCard from "@/components/AccountPitchCard";
import { dismissMoment, isMomentDismissed } from "@/lib/accountPitchMoments";
import { fetchFeed, fetchMyTeamFutures, type SettledBatchResult } from "@/lib/api";
import { sourceHex } from "@/lib/sourceColors";
import type { FeedItem, FeedEventData, FeedFuturesData, FeedTournamentData, TeamFutureItem } from "@/lib/types";
import FeedCard, { type FeedCardPinBinding } from "@/components/FeedCard";
import { SkeletonGrid } from "@/components/SkeletonCard";
import ErrorMessage from "@/components/ErrorMessage";
import { getCategoryForLeague } from "@/lib/sportCategories";
import { usePinnedEvents, usePinnedFutures, usePageTracking, useScrollDepth, useEngagementTime } from "@/hooks";
import { readPinnedEventsBatch, readPinnedFuturesBatch } from "@/lib/pinnedBatch";
import { FailedReadNotice } from "@/components/FailedReadNotice";
import type { Event, FuturesMarketDetailResponse } from "@/lib/types";
import EventCard from "@/components/EventCard";
import { hostCuesForEvents } from "@/lib/sameFixtureHostCue";
import FuturesCard from "@/components/FuturesCard";
import ProgressionLadder from "@/components/ProgressionLadder";
import { PinButton } from "@/components/PinButton";
import { Button } from "@/components/ui/button";
import { useRouter } from "next/navigation";
import {
  resolveMyStuffPrincipal,
  myStuffKey,
  bindToPrincipal,
  dataForPrincipal,
} from "@/lib/myStuffIdentity";
import { classifyMyStuffOutcome, reportMyStuffTelemetry } from "@/lib/myStuffTelemetry";
import {
  PROGRESSION_STAGES,
  detectMarketTypeFromName,
  extractMarketType,
} from "@/lib/myStuffProgression";
import { groupAwardRows, type AwardNominee } from "@/lib/myStuffAwards";
import { MY_STUFF_FEED_PARAMS, followedSportFutures } from "@/lib/myStuffSections";
import { isTournamentDecided, isTournamentLive } from "@/lib/tournamentLive";
import { feedItemHasRenderableContent } from "@/components/discover/utils";
import EntityImage from "@/components/EntityImage";
import {
  eventSectionKey,
  isAgedOutWithoutResult,
  liveSectionTitle,
} from "@/lib/eventState";
import { authoritySourceStoppageLabel, authorityStoppageLabel } from "@/lib/gameTimeLabel";
import { isStoredOpeningChance } from "@/lib/probabilityEvidence";

export default function MyStuffPage() {
  // Analytics hooks must be called before conditional returns
  usePageTracking({ pageType: 'my_stuff', pageTitle: 'My Teams' });
  useScrollDepth({ pageType: 'my_stuff' });
  useEngagementTime({ pageType: 'my_stuff' });

  const { user, isAuthenticated, isLoading: authLoading, signInWithGoogle, signInWithApple } = useAuthContext();

  // The stable resolved principal for this viewer (L2-217 Item 1 / C88). Null
  // while auth restore is in flight, when nobody is signed in, and in the
  // supersession window where a user object exists without a usable uid — all
  // of which must render NO personalized data rather than a guess.
  const principal = resolveMyStuffPrincipal({
    isLoading: authLoading,
    isAuthenticated,
    uid: user?.uid,
  });

  // State A: Not authenticated (#14536 Places 2 & 3 — pinned items on top, or
  // honest empty state + unified `Make Bain Luck yours` card).
  if (!authLoading && !isAuthenticated) {
    return (
      <SignedOutMyStuffView
        onSignInGoogle={signInWithGoogle}
        onSignInApple={signInWithApple}
      />
    );
  }

  // Auth still resolving, or signed in without a stable principal yet — show a
  // skeleton. Never a previous account's content, and never a request.
  if (authLoading || !principal) {
    return <SkeletonGrid count={4} />;
  }

  // State B & C: Authenticated — render the feed. Keying the subtree on the
  // principal makes an account switch a REMOUNT, so no derived state (merged
  // futures, expansion, pinned recovery) can survive from the previous account
  // even for one frame. Same-principal renders reuse the identical key, so
  // ordinary revalidation and SWR reuse are unchanged.
  return <MyTeamsFeed key={principal} principal={principal} />;
}

// ---------------------------------------------------------------------------
// Signed-out view (State A — #14536 Places 2 & 3)
// ---------------------------------------------------------------------------

function unwrapPinnedBatch<T>(
  raw: SettledBatchResult<T> | T[] | undefined,
  fallbackFailedIds: number[],
): { items: T[] | undefined; failedIds: number[] } {
  if (!raw) return { items: undefined, failedIds: fallbackFailedIds };
  if (Array.isArray(raw)) return { items: raw, failedIds: [] };
  return { items: raw.items, failedIds: raw.failedIds };
}

function SignedOutMyStuffView({
  onSignInGoogle,
  onSignInApple,
}: {
  onSignInGoogle: () => Promise<void>;
  onSignInApple: () => Promise<void>;
}) {
  const { pinnedIds, isPinned, togglePin, isMaxReached } = usePinnedEvents();
  const {
    pinnedIds: pinnedFuturesIds,
    isPinned: isFuturesPinned,
    togglePin: toggleFuturesPin,
    isMaxReached: isFuturesMaxReached,
  } = usePinnedFutures();
  const [pitchDismissed, setPitchDismissed] = useState<boolean>(() =>
    isMomentDismissed("my_stuff"),
  );

  const {
    data: pinnedEventsBatch,
    error: pinnedEventsBatchError,
    mutate: mutateSignedOutPinnedEvents,
  } = useSWR(
    pinnedIds.length > 0 ? myStuffKey("anonymous", "pinned-events", pinnedIds) : null,
    () => readPinnedEventsBatch(pinnedIds),
  );
  const {
    data: pinnedFuturesBatch,
    error: pinnedFuturesBatchError,
    mutate: mutateSignedOutPinnedFutures,
  } = useSWR(
    pinnedFuturesIds.length > 0 ? myStuffKey("anonymous", "pinned-futures", pinnedFuturesIds) : null,
    () => readPinnedFuturesBatch(pinnedFuturesIds),
  );

  const { items: pinnedEvents, failedIds: failedPinnedEventIds } = unwrapPinnedBatch(
    pinnedEventsBatch,
    pinnedEventsBatchError ? pinnedIds : [],
  );
  const { items: pinnedFutures, failedIds: failedPinnedFuturesIds } = unwrapPinnedBatch(
    pinnedFuturesBatch,
    pinnedFuturesBatchError ? pinnedFuturesIds : [],
  );

  const pinnedHostCues = hostCuesForEvents(pinnedEvents ?? []);
  const hasPinned = pinnedIds.length > 0 || pinnedFuturesIds.length > 0;

  return (
    <div className="max-w-lg mx-auto space-y-6 py-4" data-testid="mystuff-signed-out">
      {hasPinned ? (
        <section className="space-y-3" data-testid="mystuff-signed-out-pinned">
          <h1 className="text-xl font-bold text-text-primary">My Stuff</h1>
          <div
            className="grid gap-3"
            style={{ gridTemplateColumns: "repeat(auto-fill, minmax(min(100%, 280px), 1fr))" }}
          >
            {(pinnedEvents ?? []).map((event, idx) => (
              <EventCard
                key={`pinned-${event.id}`}
                event={event}
                showSport
                sourceSection="pinned"
                positionIndex={idx}
                isPinned={isPinned(event.id)}
                onPinToggle={togglePin}
                pinDisabled={isMaxReached}
                hostCue={pinnedHostCues.get(event.id) ?? null}
              />
            ))}
            {(pinnedFutures ?? []).map((market) => (
              <FuturesCard
                key={`pinned-f-${market.id}`}
                market={market}
                showSport
                isPinned={isFuturesPinned(market.id)}
                onPinToggle={toggleFuturesPin}
                pinDisabled={isFuturesMaxReached}
              />
            ))}
            {failedPinnedEventIds.map((id) => (
              <FailedReadNotice
                key={`pinned-failed-${id}`}
                compact
                message="Couldn't load."
                onRetry={() => void mutateSignedOutPinnedEvents()}
              />
            ))}
            {failedPinnedFuturesIds.map((id) => (
              <FailedReadNotice
                key={`pinned-f-failed-${id}`}
                compact
                message="Couldn't load."
                onRetry={() => void mutateSignedOutPinnedFutures()}
              />
            ))}
          </div>
        </section>
      ) : (
        <section className="py-4 space-y-2" data-testid="mystuff-signed-out-empty">
          <h1 className="text-xl font-bold text-text-primary">
            Pin a game or a market and it lands here.
          </h1>
          <p className="text-sm text-text-secondary">
            Tap the pin on any game or market. No account needed.
          </p>
        </section>
      )}

      {!pitchDismissed && (
        <AccountPitchCard
          moment="my_stuff"
          testId="mystuff-account-pitch"
          onSignInGoogle={onSignInGoogle}
          onSignInApple={onSignInApple}
          onDismiss={() => {
            dismissMoment("my_stuff");
            setPitchDismissed(true);
          }}
        />
      )}
    </div>
  );
}

// ---------------------------------------------------------------------------
// Team-filtered feed (State B + C)
// ---------------------------------------------------------------------------

function MyTeamsFeed({ principal }: { principal: string }) {
  // Pinned items
  const { pinnedIds = [], togglePin, isMaxReached } = usePinnedEvents();
  const {
    pinnedIds: pinnedFuturesIds = [],
    togglePin: toggleFuturesPin,
    isMaxReached: isFuturesMaxReached,
  } = usePinnedFutures();

  const safeToggleEventPin = useCallback(
    (eventId: number) => {
      togglePin?.(eventId);
    },
    [togglePin],
  );
  const safeToggleFuturesPin = useCallback(
    (futuresId: number) => {
      toggleFuturesPin?.(futuresId);
    },
    [toggleFuturesPin],
  );
  const eventsAtMax = Boolean(isMaxReached) || pinnedIds.length >= 6;
  const futuresAtMax = Boolean(isFuturesMaxReached) || pinnedFuturesIds.length >= 6;

  const eventPinFor = useCallback(
    (eventId: number): FeedCardPinBinding => ({
      pinned: pinnedIds.includes(eventId),
      onToggle: () => safeToggleEventPin(eventId),
      atMax: eventsAtMax,
      noun: "game",
    }),
    [pinnedIds, safeToggleEventPin, eventsAtMax],
  );
  const futuresPinFor = useCallback(
    (futuresId: number): FeedCardPinBinding => ({
      pinned: pinnedFuturesIds.includes(futuresId),
      onToggle: () => safeToggleFuturesPin(futuresId),
      atMax: futuresAtMax,
      noun: "market",
    }),
    [pinnedFuturesIds, safeToggleFuturesPin, futuresAtMax],
  );

  // Load-start anchor for the attribution packet: the first render of this
  // subtree for THIS principal (the subtree is keyed on it, so a switch
  // restarts the clock rather than measuring from the previous account's load).
  const loadStartRef = useRef<number>(
    typeof performance !== "undefined" ? performance.now() : 0,
  );
  const networkMsRef = useRef<number | null>(null);
  const emittedDataReadyRef = useRef(false);
  const emittedFirstRenderRef = useRef(false);

  // Every authenticated record below is keyed by the resolved principal and its
  // payload is bound to the principal that fetched it (L2-217 Item 1 / C88), so
  // account B can neither read account A's cached entry (different key) nor
  // render a late account-A response (bound principal mismatch). Nothing is
  // globally flushed — unrelated surfaces' caches are untouched.
  const {
    data: feedRecord,
    error: feedError,
    isLoading: feedLoading,
    mutate: refreshFeed,
  } = useSWR(
    myStuffKey(principal, "feed"),
    async () => {
      const t0 = typeof performance !== "undefined" ? performance.now() : 0;
      // FUTURES ARE ON, and the flag's history is the reason this line needs a
      // comment. `include_futures: false` was added in Feb 2026 with the layout
      // redesign that moved team odds to `/api/feed/my-team-futures`: once that
      // endpoint owned them, the feed's futures half was pure duplication and
      // pure cost, so it was switched off.
      //
      // ux/1070 item 5 makes it not duplication. A followed sport with no teams
      // — golf, tennis — is admitted by `_score_futures` and by nothing else;
      // `my-team-futures` cannot serve it, because there is no team to hang it
      // off. With the flag off, that whole admission path is unreachable and
      // the ship is invisible, which is exactly how it was first shipped and
      // caught (CERT-942). The page-side dedupe below is what keeps the team
      // half from printing twice now that it arrives again.
      //
      // The params are imported, not written here, so the request test asserts
      // against the object this page actually sends.
      const data = await fetchFeed(MY_STUFF_FEED_PARAMS);
      networkMsRef.current =
        (typeof performance !== "undefined" ? performance.now() : 0) - t0;
      return bindToPrincipal(principal, data);
    },
    { refreshInterval: 60000 },
  );
  const feedData = dataForPrincipal(feedRecord, principal);

  // Fetch team futures ("Your Teams' Odds") — OPTIONAL. It renders as a sibling
  // section and never gates the team feed above it.
  const { data: teamFuturesRecord, error: teamFuturesError } = useSWR(
    myStuffKey(principal, "team-futures"),
    async () => bindToPrincipal(principal, await fetchMyTeamFutures(100)),
    { refreshInterval: 300000 }, // 5 min
  );
  const teamFuturesData = dataForPrincipal(teamFuturesRecord, principal);

  // State B check (must be after all hooks)
  const teamCount = feedData?.personalization?.team_count ?? null;

  // Pinned events from feed data
  const feedEventIds = useMemo(() => {
    if (!feedData) return new Set<number>();
    return new Set(
      feedData.items
        .filter(i => i.type === "event")
        .map(i => (i.data as FeedEventData).id)
    );
  }, [feedData]);

  const missingPinnedIds = useMemo(() => {
    return pinnedIds.filter(id => !feedEventIds.has(id));
  }, [feedEventIds, pinnedIds]);

  const {
    data: fetchedPinnedEventsRecord,
    error: fetchedPinnedEventsError,
    mutate: mutatePinnedEvents,
  } = useSWR(
    missingPinnedIds.length > 0 ? myStuffKey(principal, "pinned-events", missingPinnedIds) : null,
    async () => bindToPrincipal(principal, await readPinnedEventsBatch(missingPinnedIds)),
  );
  const fetchedPinnedEventsRaw = dataForPrincipal(fetchedPinnedEventsRecord, principal);
  const { items: fetchedPinnedEvents, failedIds: rawFailedPinnedEventIds } = unwrapPinnedBatch(
    fetchedPinnedEventsRaw,
    fetchedPinnedEventsError ? missingPinnedIds : [],
  );
  const failedPinnedEventIds = useMemo(
    () => rawFailedPinnedEventIds.filter((id) => !feedEventIds.has(id)),
    [rawFailedPinnedEventIds, feedEventIds],
  );

  const pinnedEvents = useMemo(() => {
    const feedEventMap = new Map<number, Event>();
    if (feedData) {
      for (const item of feedData.items) {
        if (item.type === "event") {
          const d = item.data as FeedEventData;
          feedEventMap.set(d.id, {
            id: d.id,
            external_id: d.external_id,
            sport: d.sport,
            home_team: d.home_team,
            away_team: d.away_team,
            commence_time: d.commence_time,
            status: d.status,
            home_score: d.home_score,
            away_score: d.away_score,
            // #12824: older feeds can store an opening chance in current_odds.
            current_odds: d.current_odds && !isStoredOpeningChance(d) ? {
              home_probability: d.current_odds.home_probability,
              away_probability: d.current_odds.away_probability,
              bookmaker_count: d.current_odds.bookmaker_count,
              projected_home_score: null,
              projected_away_score: null,
            } : undefined,
            opening_odds: d.opening_odds ? {
              home_probability: d.opening_odds.home_probability,
              away_probability: d.opening_odds.away_probability ?? null,
              favorite: d.opening_odds.favorite ?? null,
            } : undefined,
          } as Event);
        }
      }
    }
    const fetchedMap = new Map((fetchedPinnedEvents ?? []).map(e => [e.id, e]));
    return pinnedIds
      .map(id => fetchedMap.get(id) ?? feedEventMap.get(id))
      .filter((e): e is Event => e !== undefined);
  }, [feedData, fetchedPinnedEvents, pinnedIds]);

  // ux/1070 item 5: the markets that arrived because of a SPORT follow rather
  // than a team follow — golf and tennis, which have no team block to live in.
  // Computed HERE, above the pinned-futures dedupe, because that dedupe has to
  // ask "will the page render this from the feed?" and the answer is this list.
  //
  // `feedItemHasRenderableContent` is the SAME fail-closed guard `FeedCard`
  // applies at its own leaf (L2-215 / #1486), applied here so the two agree. A
  // futures item with no `top_outcomes` and no settled reading makes `FeedCard`
  // return `null`, so counting it here would print "Your Sports This Week 5"
  // above a grid holding three cards — a heading and a count that describe
  // markets nobody can see. It is not hypothetical for this section: six of the
  // eighteen in-window golf markets on production carry zero outcomes.
  //
  // The partition itself stays in `lib/myStuffSections` and stays pure — it is
  // about sport SHAPE. Whether a card can draw is a rendering question and is
  // composed here, where the renderer is.
  const followedSportItems = useMemo(
    () =>
      feedData
        ? followedSportFutures(feedData.items).filter(feedItemHasRenderableContent)
        : [],
    [feedData],
  );

  // Pinned futures.
  //
  // THE SET IS WHAT THE PAGE ACTUALLY RENDERS FROM THE FEED, not every futures
  // item in it — and the distinction only started to matter when futures were
  // switched back on above. A pinned market in this set is deliberately NOT
  // re-fetched, because it will already be drawn once in "Your Sports This
  // Week"; drawing it in Pinned as well is the double-print this guards.
  //
  // Reading it as "every futures item" instead would silently DELETE pinned
  // team-sport markets: the feed now carries them again, so they would be
  // skipped here as though something else were drawing them, while the section
  // loop below drops every futures item and `followedSportFutures` keeps only
  // the non-team sports. Nothing would draw them at all.
  const feedFuturesIds = useMemo(
    () => new Set(followedSportItems.map(i => (i.data as FeedFuturesData).id)),
    [followedSportItems],
  );

  const missingPinnedFuturesIds = useMemo(() => {
    return pinnedFuturesIds.filter(id => !feedFuturesIds.has(id));
  }, [feedFuturesIds, pinnedFuturesIds]);

  const {
    data: fetchedPinnedFuturesRecord,
    error: fetchedPinnedFuturesError,
    mutate: mutatePinnedFutures,
  } = useSWR(
    missingPinnedFuturesIds.length > 0
      ? myStuffKey(principal, "pinned-futures", missingPinnedFuturesIds)
      : null,
    async () => bindToPrincipal(principal, await readPinnedFuturesBatch(missingPinnedFuturesIds)),
  );
  const fetchedPinnedFuturesRaw = dataForPrincipal(fetchedPinnedFuturesRecord, principal);
  const { items: fetchedPinnedFutures, failedIds: rawFailedPinnedFuturesIds } = unwrapPinnedBatch(
    fetchedPinnedFuturesRaw,
    fetchedPinnedFuturesError ? missingPinnedFuturesIds : [],
  );
  const failedPinnedFuturesIds = useMemo(
    () => rawFailedPinnedFuturesIds.filter((id) => !feedFuturesIds.has(id)),
    [rawFailedPinnedFuturesIds, feedFuturesIds],
  );

  const pinnedFutures = useMemo(() => {
    const fetchedMap = new Map((fetchedPinnedFutures ?? []).map(f => [f.id, f]));
    return pinnedFuturesIds
      .map(id => fetchedMap.get(id))
      .filter((f): f is FuturesMarketDetailResponse => f !== undefined);
  }, [fetchedPinnedFutures, pinnedFuturesIds]);

  // Group feed items into sections: Live → Upcoming → Recently Completed
  const feedSections = useMemo(() => {
    if (!feedData || feedData.items.length === 0) return [];

    const liveNow: FeedItem[] = [];
    const upcoming: FeedItem[] = [];
    const recentlyCompleted: FeedItem[] = [];

    for (const item of feedData.items) {
      if (item.type === "futures") {
        // Team-sport futures arrive again — merged, laddered and deduped across
        // sources — from `/api/feed/my-team-futures`, so they are skipped here.
        // A FOLLOWED sport with no teams (golf, tennis) has no team block to
        // arrive in and gets its own section below; dropping it here would
        // throw away a market the server admitted on purpose (ux/1070 item 5).
        continue;
      }
      if (item.type === "tournament") {
        // #7065 — the shared decider, not a third copy. The `schedule_status ===
        // "in-progress"` test that stood here is dead in production (0 of 94
        // schedule rows / 0 of 7 tournaments, measured 2026-08-29), so this
        // `else` was unconditional and a tournament inside its own window was
        // filed under Upcoming while its card drew `● LIVE`. Exactly the
        // live/048 + CERT-786 failure in the paragraph below, one card type
        // over: every copy of a decision ends in an `else` that means
        // "upcoming", and the copies drift.
        const td = item.data as FeedTournamentData;
        // #9212 — a decided tournament is a result, asked before the window.
        if (isTournamentDecided(td)) {
          recentlyCompleted.push(item);
        } else if (isTournamentLive(td)) {
          liveNow.push(item);
        } else {
          upcoming.push(item);
        }
        continue;
      }
      const data = item.data as FeedEventData;
      const stoppage = authorityStoppageLabel(data.espn?.period);
      const sourceStoppage = authoritySourceStoppageLabel(data.espn?.period);
      // #14177 (520: A Rule 4 / 515: A): a game aged out past its sport length
      // with no result leaves My Stuff's landing (stays on its team page).
      if (
        isAgedOutWithoutResult(data.status, data.commence_time, data.sport, undefined, {
          stoppage,
          sourceStoppage,
          venueSettled: data.venue_settled,
          venueSettledResult: data.venue_settled_result,
          venueClosedNoWinner: data.venue_closed_no_winner,
        })
      ) {
        continue;
      }
      const section = eventSectionKey(data.status, data.commence_time, undefined, {
        sport: data.sport,
        stoppage,
        source_stoppage: sourceStoppage,
        venue_settled: data.venue_settled,
        venue_settled_result: data.venue_settled_result,
        venue_closed_no_winner: data.venue_closed_no_winner,
      });
      if (section === "live") {
        liveNow.push(item);
      } else if (section === "finished") {
        recentlyCompleted.push(item);
      } else {
        upcoming.push(item);
      }
    }

    // Sort upcoming by commence_time ascending — soonest games first.
    // The backend sorts by interestingness score which is great for discovery
    // feeds, but in My Stuff the user wants time-proximity ordering.
    upcoming.sort((a, b) => {
      const da = (a.data as FeedEventData).commence_time;
      const db_ = (b.data as FeedEventData).commence_time;
      return new Date(da).getTime() - new Date(db_).getTime();
    });

    // Sort recently completed by commence_time descending — most recent first
    recentlyCompleted.sort((a, b) => {
      const da = (a.data as FeedEventData).commence_time;
      const db_ = (b.data as FeedEventData).commence_time;
      return new Date(db_).getTime() - new Date(da).getTime();
    });

    const sections: { key: string; emoji: string; title: string; accent: string; items: FeedItem[] }[] = [];
    if (liveNow.length > 0)
      sections.push({
        key: "live",
        emoji: "\uD83D\uDD34",
        title: liveSectionTitle(),
        accent: "text-accent-live",
        items: liveNow,
      });
    if (upcoming.length > 0)
      sections.push({ key: "upcoming", emoji: "\uD83C\uDFDF\uFE0F", title: "Upcoming", accent: "text-text-secondary", items: upcoming });
    if (recentlyCompleted.length > 0)
      sections.push({ key: "completed", emoji: "\u2705", title: "Recently Completed", accent: "text-text-muted", items: recentlyCompleted });

    return sections;
  }, [feedData]);

  const hasEvents = feedSections.length > 0;
  const hasFutures = Boolean(teamFuturesData && teamFuturesData.items.length > 0);
  const hasPinned =
    pinnedEvents.length > 0 ||
    pinnedFutures.length > 0 ||
    failedPinnedEventIds.length > 0 ||
    failedPinnedFuturesIds.length > 0;
  // #7529 — pin both halves of a split-squad home-and-home and this grid shows
  // the same two clubs at the same minute twice; the host is what tells them
  // apart. Empty map on every other set of pins.
  const pinnedHostCues = useMemo(() => hostCuesForEvents(pinnedEvents), [pinnedEvents]);
  const hasFollowedSport = followedSportItems.length > 0;
  const hasContent = hasEvents || hasFutures || hasPinned || hasFollowedSport;

  // ---- Attribution (L2-217 Item 3 / C88) ------------------------------------
  // Two distinct milestones, both hook-ordered ABOVE every conditional return.
  // `data_ready` fires when the REQUIRED team feed is assigned; `first_render`
  // fires only once a real card is actually committed to the DOM. An empty
  // success, a required failure, or a superseded identity therefore reports a
  // classified outcome but never a first-card time.
  const requiredRenderableCount =
    feedSections.reduce((n, s) => n + s.items.length, 0) +
    followedSportItems.length;
  const requiredSettled = Boolean(feedData) || Boolean(feedError);
  const outcomeClass = classifyMyStuffOutcome({
    identityReady: true,
    dispatchPrincipal: principal,
    currentPrincipal: principal,
    requiredRequest: feedData ? "success" : feedError ? "failure" : "not_started",
    optionalRequest: teamFuturesData ? "success" : teamFuturesError ? "failure" : "not_started",
    requiredItemCount: requiredRenderableCount,
    fromCache: networkMsRef.current == null,
  });

  useEffect(() => {
    if (!requiredSettled || emittedDataReadyRef.current) return;
    emittedDataReadyRef.current = true;
    reportMyStuffTelemetry({
      stage: "data_ready",
      outcomeClass,
      itemCount: requiredRenderableCount,
      networkMs: networkMsRef.current,
      requiredDataReadyMs: performance.now() - loadStartRef.current,
      cacheOutcome: networkMsRef.current == null ? "hit" : "miss",
    });
  }, [requiredSettled, outcomeClass, requiredRenderableCount]);

  useEffect(() => {
    // A REAL card on screen — not a model assignment, and never an empty
    // success. This effect runs after React has committed the card subtree.
    if (emittedFirstRenderRef.current) return;
    if (!hasContent || requiredRenderableCount + pinnedEvents.length + pinnedFutures.length === 0) {
      return;
    }
    emittedFirstRenderRef.current = true;
    reportMyStuffTelemetry({
      stage: "first_render",
      outcomeClass,
      itemCount: requiredRenderableCount + pinnedEvents.length + pinnedFutures.length,
      networkMs: networkMsRef.current,
      requiredDataReadyMs: performance.now() - loadStartRef.current,
      firstRenderMs: performance.now() - loadStartRef.current,
      cacheOutcome: networkMsRef.current == null ? "hit" : "miss",
    });
  }, [hasContent, requiredRenderableCount, pinnedEvents.length, pinnedFutures.length, outcomeClass]);

  // State B: Authenticated but no teams followed
  if (feedData && teamCount === 0) {
    return <OnboardingPrompt />;
  }

  return (
    <ErrorBoundary fallback={<div className="p-8 text-center"><h2>Something went wrong</h2><button onClick={() => window.location.reload()} className="mt-2 text-sm text-accent-brand hover:underline">Reload page</button></div>}>
    <div className="space-y-5">
      {/* Header */}
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-xl font-bold text-text-primary">My Teams</h1>
          {feedData?.matched_teams && feedData.matched_teams.length > 0 && (
            <p className="text-xs text-text-muted mt-0.5">
              {feedData.matched_teams.join(" \u00B7 ")}
            </p>
          )}
        </div>
        <Link
          href="/preferences"
          className="text-xs text-accent-brand font-medium hover:opacity-80 transition-opacity"
        >
          Edit
        </Link>
      </div>

      {/* Error */}
      {feedError && (
        <ErrorMessage
          message={feedError.message}
          onRetry={() => refreshFeed()}
        />
      )}

      {/* Loading */}
      {feedLoading && !feedData && <SkeletonGrid count={4} />}

      {/* Still waiting for auth token — show skeleton instead of misleading "No games" */}
      {feedData?.requires_auth && <SkeletonGrid count={4} />}

      {/* Content */}
      {feedData && !feedData.requires_auth && (
        <>
          {!hasContent ? (
            <div className="text-center py-12" data-empty-state-name="my-stuff-no-teams">
              <p className="text-sm text-text-secondary mb-1">
                No games or markets right now for your teams
              </p>
              {/* Ruling 142: state what the page follows, not when it refills. */}
              <p className="text-xs text-text-muted">
                This page shows the teams you follow.
              </p>
            </div>
          ) : (
            <div className="space-y-6">
              {/* Pinned Section */}
              {hasPinned && (
                <section>
                  <div className="flex items-center gap-2 mb-3">
                    <span className="text-sm">&#128204;</span>
                    <h2 className="text-sm font-semibold text-text-primary">
                      Pinned
                    </h2>
                    <span className="text-micro text-text-muted">
                      {pinnedEvents.length + pinnedFutures.length + failedPinnedEventIds.length + failedPinnedFuturesIds.length}
                    </span>
                  </div>
                  <div className="grid gap-3" style={{ gridTemplateColumns: "repeat(auto-fill, minmax(min(100%, 320px), 1fr))" }}>
                    {pinnedEvents.map((event, index) => (
                      <EventCard
                        key={`pinned-${event.id}`}
                        event={event}
                        showSport={true}
                        sourceSection="my_stuff"
                        positionIndex={index}
                        highlightLabel={event.highlight?.label}
                        isPinned={true}
                        onPinToggle={safeToggleEventPin}
                        pinDisabled={eventsAtMax}
                        hostCue={pinnedHostCues.get(event.id) ?? null}
                      />
                    ))}
                    {pinnedFutures.map((market) => (
                      <FuturesCard
                        key={`pinned-futures-${market.id}`}
                        market={market}
                        showSport={true}
                        isPinned={true}
                        onPinToggle={safeToggleFuturesPin}
                        pinDisabled={futuresAtMax}
                      />
                    ))}
                    {failedPinnedEventIds.map((id) => (
                      <FailedReadNotice
                        key={`pinned-failed-${id}`}
                        compact
                        message="Couldn't load."
                        onRetry={() => void mutatePinnedEvents()}
                      />
                    ))}
                    {failedPinnedFuturesIds.map((id) => (
                      <FailedReadNotice
                        key={`pinned-futures-failed-${id}`}
                        compact
                        message="Couldn't load."
                        onRetry={() => void mutatePinnedFutures()}
                      />
                    ))}
                  </div>
                </section>
              )}

              {/* Event sections: Live → Upcoming → Recently Completed */}
              {feedSections.map((section) => (
                <section key={section.key}>
                  <div className="flex items-center gap-2 mb-3">
                    <span className="text-sm">{section.emoji}</span>
                    <h2 className={`text-sm font-semibold ${section.accent}`}>
                      {section.title}
                    </h2>
                    <span className="text-[11px] text-text-muted bg-surface-elevated px-1.5 py-0.5 rounded-full font-medium">
                      {section.items.length}
                    </span>
                  </div>
                  <div
                    className="grid gap-3"
                    style={{ gridTemplateColumns: "repeat(auto-fill, minmax(min(100%, 320px), 1fr))" }}
                  >
                    {section.items.map((item) => {
                      const key = item.type === "event"
                        ? `my-event-${(item.data as FeedEventData).id}`
                        : item.type === "tournament"
                        ? `my-tournament-${(item.data as FeedTournamentData).key}`
                        : `my-futures-${(item.data as FeedFuturesData).id}`;
                      const category = item.type === "event"
                        ? getCategoryForLeague((item.data as FeedEventData).sport ?? "")?.key ?? "other"
                        : item.type === "tournament"
                        ? "golf"
                        : (item.data as FeedFuturesData).llm_sport_category ?? "other";
                      return (
                        <FeedCard
                          key={key}
                          item={item}
                          category={category}
                          eventPinFor={eventPinFor}
                          futuresPinFor={futuresPinFor}
                        />
                      );
                    })}
                  </div>
                </section>
              ))}

              {/* ux/1070 item 5 — the sports you follow that have no teams.
                  A PGA follow used to reach this page as a single tournament
                  card with four names on it; the tournament's own grid
                  (Winner · Top 5 · Top 10 · Top 20 · Make the Cut) was in the
                  database and had nowhere to be rendered. */}
              {hasFollowedSport && (
                <section>
                  <div className="flex items-center gap-2 mb-3">
                    <span className="text-sm">&#127937;</span>
                    <h2 className="text-sm font-semibold text-text-primary">
                      Your Sports This Week
                    </h2>
                    <span className="text-[11px] text-text-muted bg-surface-elevated px-1.5 py-0.5 rounded-full font-medium">
                      {followedSportItems.length}
                    </span>
                  </div>
                  <div
                    className="grid gap-3"
                    style={{ gridTemplateColumns: "repeat(auto-fill, minmax(min(100%, 320px), 1fr))" }}
                  >
                    {followedSportItems.map((item) => (
                      <FeedCard
                        key={`my-sport-${(item.data as FeedFuturesData).id}`}
                        item={item}
                        category={
                          (item.data as FeedFuturesData).llm_sport_category ?? "other"
                        }
                        eventPinFor={eventPinFor}
                        futuresPinFor={futuresPinFor}
                      />
                    ))}
                  </div>
                </section>
              )}

              {/* Your Teams' Odds Section */}
              {hasFutures && (
                <TeamFuturesSection
                  items={teamFuturesData!.items}
                  teamIds={teamFuturesData!.team_ids}
                  totalCount={teamFuturesData!.total_count}
                  futuresPinFor={futuresPinFor}
                />
              )}
            </div>
          )}
        </>
      )}
    </div>
    </ErrorBoundary>
  );
}

// ---------------------------------------------------------------------------
// Your Teams' Odds section — grouped by market type with cross-source merging
// and playoff journey detection
// ---------------------------------------------------------------------------

const INITIAL_SHOW = 10;

// Source display helpers (same palette as CombinedFeedCard)
const SOURCE_LABELS: Record<string, string> = {
  odds_api: "Sportsbooks",
  kalshi: "Kalshi",
  polymarket: "Polymarket",
};

/** Merged view of the same outcome across multiple sources. */
interface MergedTeamFuture {
  /** Primary item used for display metadata (team logo, market name, rank). */
  primary: TeamFutureItem;
  /** Per-source probability data. */
  sources: {
    source: string;
    probability: number | null;
    change: number | null;
    market_id: number;
  }[];
  /** Average probability across sources. */
  avgProbability: number | null;
  /** Best movement (largest absolute change). */
  bestChange: number | null;
  /** Extracted market_type from canonical_market_key (e.g., "championship", "make_playoffs"). */
  marketType: string | null;
}

/** Convert hex color (e.g. "1D428A" or "#1D428A") to RGB string (e.g. "29, 66, 138"). */
function hexToRgb(hex: string): string {
  const h = hex.replace(/^#/, "");
  const r = parseInt(h.substring(0, 2), 16);
  const g = parseInt(h.substring(2, 4), 16);
  const b = parseInt(h.substring(4, 6), 16);
  return `${r}, ${g}, ${b}`;
}

/** A team's playoff journey — multiple stages from "Make Playoffs" to "Championship". */
interface PlayoffJourney {
  teamId: number;
  teamName: string;
  teamLogo: string | null;
  teamColor: string | null;
  /** Stages sorted by progression order (make_playoffs → championship). */
  stages: {
    merged: MergedTeamFuture;
    stageOrder: number;
    stageLabel: string;
  }[];
}

/**
 * Merge TeamFutureItems that share the same canonical_market_key + outcome_name
 * into single entries with multi-source probabilities.
 */
function mergeTeamFutures(items: TeamFutureItem[]): MergedTeamFuture[] {
  const byKey = new Map<string, MergedTeamFuture>();

  for (const item of items) {
    // Name-based detection is the primary and only signal for progression
    // stage classification.  Canonical keys can be wrong — e.g., "Where will
    // Joey Bosa play in 2026-27?" may carry a championship canonical key,
    // which would misclassify a player-destination market as a championship
    // progression stage, showing wrong probabilities and linking to the
    // wrong futures page.
    //
    // Canonical key is still used as fallback for non-progression grouping
    // (cross-source merging of "Other Markets").
    const nameDetected = detectMarketTypeFromName(item.market_name || "");
    const keyDetected = extractMarketType(item.canonical_market_key);
    const detectedType = nameDetected ?? keyDetected;

    // Only classify as progression if the NAME matches a progression pattern.
    const isProgression = nameDetected != null && PROGRESSION_STAGES[nameDetected] != null;

    // Build grouping key.
    // For progression stages, merge ALL markets of the same type for the
    // same team into one row — the key is purely: type + team_id.
    // For non-progression items, use canonical_market_key (cross-source
    // merge) or fall back to per-market grouping.
    let groupKey: string;
    if (isProgression) {
      groupKey = `progression:${detectedType}:team_${item.matched_team.id}`;
    } else if (item.canonical_market_key) {
      const outcomeName = (item.outcome_name || "").toLowerCase().trim();
      groupKey = `${item.canonical_market_key}::${outcomeName}`;
    } else {
      const outcomeName = (item.outcome_name || "").toLowerCase().trim();
      groupKey = `market_${item.market_id}::${outcomeName}`;
    }

    if (!byKey.has(groupKey)) {
      byKey.set(groupKey, {
        primary: item,
        sources: [],
        avgProbability: null,
        bestChange: null,
        // Guard: if canonical key gave a progression type but name detection
        // didn't confirm it, null it out so detectPlayoffJourneys won't pick
        // it up (e.g. "Where will Joey Bosa play?" with championship key).
        marketType: (!isProgression && detectedType && PROGRESSION_STAGES[detectedType]) ? null : detectedType,
      });
    }

    const entry = byKey.get(groupKey)!;
    const srcName = item.source || "unknown";
    const existingIdx = entry.sources.findIndex((s: MergedTeamFuture["sources"][0]) => s.source === srcName);
    if (existingIdx >= 0) {
      // Same source already present — keep the higher probability
      const existing = entry.sources[existingIdx];
      if (item.probability != null && (existing.probability == null || item.probability > existing.probability)) {
        entry.sources[existingIdx] = {
          source: srcName,
          probability: item.probability,
          change: item.probability_change_24h,
          market_id: item.market_id,
        };
      }
    } else {
      entry.sources.push({
        source: srcName,
        probability: item.probability,
        change: item.probability_change_24h,
        market_id: item.market_id,
      });
    }

    // Use the item with the highest rank (best rank = lowest number) as primary
    if (
      item.rank !== null &&
      (entry.primary.rank === null || item.rank < entry.primary.rank)
    ) {
      entry.primary = item;
    }
  }

  // Compute averages
  for (const entry of Array.from(byKey.values())) {
    const probs = entry.sources
      .map((s: MergedTeamFuture["sources"][0]) => s.probability)
      .filter((p: number | null): p is number => p !== null && p > 0);
    entry.avgProbability =
      probs.length > 0 ? probs.reduce((a: number, b: number) => a + b, 0) / probs.length : null;

    // Best movement: largest absolute change
    let best: number | null = null;
    for (const s of entry.sources) {
      if (s.change !== null && (best === null || Math.abs(s.change) > Math.abs(best))) {
        best = s.change;
      }
    }
    entry.bestChange = best;
  }

  return Array.from(byKey.values());
}

/**
 * L2-112 Item 4: every team-futures card should show a season. Prefer the
 * backend season_year; fall back to the resolution_date's year so a card never
 * renders a bare "PLAYOFFS" (or a market with no season) when season_year is null.
 */
function deriveSeasonYear(item: TeamFutureItem): string | undefined {
  if (item.season_year) return item.season_year;
  if (item.resolution_date) {
    const y = new Date(item.resolution_date).getFullYear();
    if (!Number.isNaN(y)) return String(y);
  }
  return undefined;
}

/**
 * Detect playoff journeys: teams with any progression stages.
 * Returns journeys and remaining items that aren't part of any journey.
 */
function detectPlayoffJourneys(merged: MergedTeamFuture[]): {
  journeys: PlayoffJourney[];
  remaining: MergedTeamFuture[];
} {
  // Group by team across progression stages
  const teamStages = new Map<number, { team: TeamFutureItem["matched_team"]; stages: { merged: MergedTeamFuture; stageOrder: number; stageLabel: string }[] }>();
  const remaining: MergedTeamFuture[] = [];

  for (const m of merged) {
    const mType = m.marketType;
    const stage = mType ? PROGRESSION_STAGES[mType] : null;

    if (!stage) {
      remaining.push(m);
      continue;
    }

    const teamId = m.primary.matched_team.id;
    if (!teamStages.has(teamId)) {
      teamStages.set(teamId, {
        team: m.primary.matched_team,
        stages: [],
      });
    }

    teamStages.get(teamId)!.stages.push({
      merged: m,
      stageOrder: stage.order,
      stageLabel: stage.label,
    });
  }

  // Build journeys for teams with 1+ stages
  const journeys: PlayoffJourney[] = [];
  for (const [teamId, data] of Array.from(teamStages.entries())) {
    // Sort by progression order (make_playoffs first → championship last)
    data.stages.sort((a, b) => a.stageOrder - b.stageOrder);

    // NOTE: No monotonicity enforcement.  Division Winner is NOT a
    // prerequisite for Conference or Championship (wild card teams exist).
    // Showing the actual market probabilities is more accurate than
    // artificially bumping earlier stages to match later ones.

    journeys.push({
      teamId,
      teamName: data.team.name,
      teamLogo: data.team.logo_small,
      teamColor: data.team.primary_color,
      stages: data.stages,
    });
  }

  // L2-112 Item 4 stopgap: the map is keyed by matched_team.id, so a single real
  // team represented by two source-specific team ids yields two identical cards.
  // Fold journeys whose team names normalize equal, merging their stages (keeping
  // the higher-probability stage per progression order). The proper fix is the
  // server-side identity graph (Epic-A) collapsing those ids upstream.
  const foldedByName = new Map<string, PlayoffJourney>();
  for (const j of journeys) {
    const nameKey = j.teamName.trim().toLowerCase();
    const existing = foldedByName.get(nameKey);
    if (!existing) {
      foldedByName.set(nameKey, j);
      continue;
    }
    const byOrder = new Map<number, PlayoffJourney["stages"][number]>();
    for (const s of [...existing.stages, ...j.stages]) {
      const prev = byOrder.get(s.stageOrder);
      if (!prev || (s.merged.avgProbability ?? -1) > (prev.merged.avgProbability ?? -1)) {
        byOrder.set(s.stageOrder, s);
      }
    }
    existing.stages = Array.from(byOrder.values()).sort((a, b) => a.stageOrder - b.stageOrder);
    existing.teamLogo = existing.teamLogo || j.teamLogo;
    existing.teamColor = existing.teamColor || j.teamColor;
  }
  const dedupedJourneys = Array.from(foldedByName.values());

  // Sort journeys by highest stage probability (championship preferred, fallback to any)
  dedupedJourneys.sort((a, b) => {
    const bestProb = (j: PlayoffJourney) => {
      const champ = j.stages.find((s) => s.stageOrder === 4)?.merged.avgProbability;
      if (champ != null) return champ;
      return j.stages[j.stages.length - 1]?.merged.avgProbability ?? 0;
    };
    return bestProb(b) - bestProb(a);
  });

  return { journeys: dedupedJourneys, remaining };
}

function TeamFuturesSection({
  items,
  teamIds,
  totalCount,
  futuresPinFor,
}: {
  items: TeamFutureItem[];
  teamIds: number[];
  totalCount: number;
  futuresPinFor?: (futuresId: number) => FeedCardPinBinding | undefined;
}) {
  const [expanded, setExpanded] = useState(false);
  const [copied, setCopied] = useState(false);
  const router = useRouter();

  // Merge cross-source duplicates, detect journeys, then group remainder
  const { journeys, awards, other, uniqueCount } = useMemo(() => {
    const merged = mergeTeamFutures(items);
    const { journeys: detectedJourneys, remaining } = detectPlayoffJourneys(merged);

    const awardItems: MergedTeamFuture[] = [];
    const otherItems: MergedTeamFuture[] = [];

    for (const m of remaining) {
      const name = (m.primary.market_name || "").toLowerCase();
      if (
        name.includes("mvp") ||
        name.includes("award") ||
        name.includes("player") ||
        name.includes("rookie") ||
        name.includes("defensive") ||
        name.includes("coach") ||
        name.includes("cy young") ||
        name.includes("heisman") ||
        name.includes("improved") ||
        name.includes("sixth man") ||
        name.includes("clutch")
      ) {
        awardItems.push(m);
      } else {
        otherItems.push(m);
      }
    }

    const sortByProb = (a: MergedTeamFuture, b: MergedTeamFuture) =>
      (b.avgProbability ?? 0) - (a.avgProbability ?? 0);
    awardItems.sort(sortByProb);
    otherItems.sort(sortByProb);

    // Count unique entries: each journey counts as 1 + individual items
    const count = detectedJourneys.length + awardItems.length + otherItems.length;

    return {
      journeys: detectedJourneys,
      awards: awardItems,
      other: otherItems,
      uniqueCount: count,
    };
  }, [items]);

  const handleShare = useCallback(async () => {
    const url = `${window.location.origin}/share/my-odds?teams=${teamIds.join(",")}`;
    try {
      await navigator.clipboard.writeText(url);
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    } catch {
      window.prompt("Copy this link:", url);
    }
  }, [teamIds]);

  // Apply show-more limit to flat items (journeys always show)
  const allFlatItems = [...awards, ...other];
  const displayedFlat = expanded
    ? allFlatItems
    : allFlatItems.slice(0, Math.max(0, INITIAL_SHOW - journeys.length));
  const displayedAwards = displayedFlat.filter((m) => awards.includes(m));
  const displayedOther = displayedFlat.filter((m) => other.includes(m));
  const totalItems = journeys.length + allFlatItems.length;

  return (
    <section>
      <div className="flex items-center justify-between mb-3">
        <div className="flex items-center gap-2">
          <span className="text-sm">&#127919;</span>
          <h2 className="text-sm font-semibold text-text-primary">
            Your Teams&apos; Odds
          </h2>
          <span className="text-[11px] text-text-muted bg-surface-elevated px-1.5 py-0.5 rounded-full font-medium">
            {uniqueCount}
          </span>
        </div>
        <Button variant="text" size="sm" onClick={handleShare}>
          {copied ? "Copied!" : "Share"}
        </Button>
      </div>

      {/* Playoff Journey cards — using ProgressionLadder from demo */}
      {journeys.length > 0 && (
        <div className="grid gap-3 mb-3" style={{ gridTemplateColumns: "repeat(auto-fill, minmax(min(100%, 320px), 1fr))" }}>
          {journeys.map((journey) => {
            // BR52 + L2-112 Item 4: season from any stage, falling back to the
            // resolution-date year so every card shows a season (not bare "PLAYOFFS").
            const seasonYear = journey.stages
              .map((s) => deriveSeasonYear(s.merged.primary))
              .find((y) => y != null) ?? undefined;
            const pinStage =
              journey.stages.find((s) => futuresPinFor?.(s.merged.primary.market_id)?.pinned) ??
              journey.stages.find((s) => s.stageOrder === 4) ??
              journey.stages[journey.stages.length - 1];
            const stagePin = pinStage
              ? futuresPinFor?.(pinStage.merged.primary.market_id)
              : undefined;
            return (
            <ProgressionLadder
              key={journey.teamId}
              entityName={journey.teamName}
              stages={journey.stages.map((s) => ({
                id: s.merged.primary.market_id,
                name: s.merged.primary.market_name || "",
                stage_name: s.stageLabel,
                stage_order: s.stageOrder,
                probability: s.merged.avgProbability,
                status:
                  s.merged.avgProbability !== null && s.merged.avgProbability >= 0.99
                    ? ("achieved" as const)
                    : undefined,
              }))}
              logoUrl={journey.teamLogo || undefined}
              teamColors={
                journey.teamColor
                  ? { primary: hexToRgb(journey.teamColor), secondary: "128, 128, 128" }
                  : undefined
              }
              onStageClick={(stage) => router.push(`/futures/${stage.id}`)}
              seasonYear={seasonYear}
              pin={stagePin}
            />
            );
          })}
        </div>
      )}

      {/* Remaining items (awards + other) */}
      {(displayedAwards.length > 0 || displayedOther.length > 0) && (
        <div className="bg-surface-card border border-surface-border rounded-card overflow-hidden">
          {displayedAwards.length > 0 && (
            <AwardsGroup items={displayedAwards} futuresPinFor={futuresPinFor} />
          )}
          {displayedOther.length > 0 && (
            <MergedFuturesGroup
              label="Other Markets"
              items={displayedOther}
              borderTop={displayedAwards.length > 0}
              futuresPinFor={futuresPinFor}
            />
          )}
        </div>
      )}

      {totalItems > INITIAL_SHOW && (
        <Button
          variant="text"
          size="sm"
          onClick={() => setExpanded(!expanded)}
          className="mt-2 w-full text-center py-1.5"
        >
          {expanded
            ? "Show less"
            : `See all ${uniqueCount} markets \u2192`}
        </Button>
      )}
    </section>
  );
}

// ---------------------------------------------------------------------------
// Flat items (awards, other) — individual rows with cross-source merging
// ---------------------------------------------------------------------------

// ---------------------------------------------------------------------------
// Awards & Players — ux/1070 item 4
//
// The award is a HEADING and the nominees are rows under it. Before this, the
// three Red Sox names on the AL MVP market were three rows each repeating "AL
// MVP Winner? · 2026", each wearing the team crest and none wearing a face.
// The card contract (#2910) row is: the nominee, the number, the movement.
// ---------------------------------------------------------------------------

function AwardsGroup({
  items,
  futuresPinFor,
}: {
  items: MergedTeamFuture[];
  futuresPinFor?: (futuresId: number) => FeedCardPinBinding | undefined;
}) {
  const groups = useMemo(
    () =>
      groupAwardRows(
        items.map((m) => ({
          key: `${m.primary.market_id}-${m.primary.outcome_id}`,
          marketId: m.primary.market_id,
          marketName: m.primary.market_name || "",
          outcomeName: m.primary.outcome_name || "",
          teamName: m.primary.matched_team.name || "",
          seasonLabel: deriveSeasonYear(m.primary),
          probability: m.sources.length > 1 ? m.avgProbability : m.primary.probability,
          change: m.bestChange,
          rank: m.primary.rank,
          totalOutcomes: m.primary.total_outcomes,
          sources: m.sources.map((s) => ({
            source: s.source,
            probability: s.probability,
          })),
        })),
      ),
    [items],
  );

  return (
    <div>
      <p className="text-[10px] uppercase tracking-widest text-text-muted px-3 pt-2.5 pb-1">
        Awards &amp; Players
      </p>
      {groups.map((group) => {
        const groupPin = futuresPinFor?.(group.marketId);
        return (
        <div key={group.marketId} className="border-t border-surface-border/40">
          <div className="flex items-center justify-between gap-2 hover:bg-surface-elevated/50 transition-colors">
            <Link
              href={`/futures/${group.marketId}`}
              className="flex-1 min-w-0 flex items-baseline gap-1.5 px-3 pt-2 pb-1"
            >
              <span className="text-xs font-semibold text-text-primary">
                {group.title}
              </span>
              {group.seasonLabel && (
                <span className="text-[11px] text-text-muted">
                  {group.seasonLabel}
                </span>
              )}
            </Link>
            {groupPin && (
              <div className="pr-2 pt-1 flex-shrink-0">
                <PinButton
                  variant="icon"
                  pinned={groupPin.pinned}
                  onToggle={groupPin.onToggle}
                  atMax={groupPin.atMax}
                  noun={groupPin.noun ?? "market"}
                />
              </div>
            )}
          </div>
          <div className="divide-y divide-surface-border/40">
            {group.nominees.map((nominee) => (
              <AwardNomineeRow key={nominee.key} nominee={nominee} />
            ))}
          </div>
        </div>
        );
      })}
    </div>
  );
}

function AwardNomineeRow({ nominee }: { nominee: AwardNominee }) {
  const pct =
    nominee.probability !== null ? Math.round(nominee.probability * 100) : null;
  const change = nominee.change;
  const showChange =
    change !== null && change !== 0 && Math.abs(change) >= 0.001;

  return (
    <Link
      href={`/futures/${nominee.marketId}`}
      className="flex items-center gap-2.5 px-3 py-2 hover:bg-surface-elevated/50 transition-colors"
    >
      {/* The nominee's own face. `showsFace` is false for a team-named outcome
          ("Boston" on Best Record), which keeps its crest. */}
      {nominee.showsFace ? (
        <EntityImage
          type="wikipedia"
          name={nominee.outcomeName}
          size={24}
          className="flex-shrink-0 rounded-full"
        />
      ) : (
        <div className="w-6 h-6 flex-shrink-0 rounded-full bg-surface-elevated" />
      )}
      <p className="flex-1 min-w-0 text-sm text-text-primary truncate">
        {nominee.outcomeName}
      </p>
      {nominee.rank && nominee.totalOutcomes && (
        <span className="text-[11px] text-text-muted flex-shrink-0 tabular-nums">
          #{nominee.rank} of {nominee.totalOutcomes}
        </span>
      )}
      <span className="text-sm font-bold text-text-primary font-mono tabular-nums flex-shrink-0 w-10 text-right">
        {pct !== null ? `${pct}%` : "-"}
      </span>
      <span
        className={`text-[11px] font-medium flex-shrink-0 w-11 text-right ${
          showChange
            ? change! > 0
              ? "text-accent-live"
              : "text-accent-danger"
            : "text-transparent"
        }`}
      >
        {showChange
          ? `${change! > 0 ? "↑" : "↓"}${Math.abs(change! * 100).toFixed(1)}%`
          : " "}
      </span>
    </Link>
  );
}

function MergedFuturesGroup({
  label,
  items,
  borderTop = false,
  futuresPinFor,
}: {
  label: string;
  items: MergedTeamFuture[];
  borderTop?: boolean;
  futuresPinFor?: (futuresId: number) => FeedCardPinBinding | undefined;
}) {
  return (
    <div className={borderTop ? "border-t border-surface-border" : ""}>
      <p className="text-[10px] uppercase tracking-widest text-text-muted px-3 pt-2.5 pb-1">
        {label}
      </p>
      <div className="divide-y divide-surface-border/40">
        {items.map((m) => (
          <MergedTeamFutureRow
            key={`${m.primary.market_id}-${m.primary.outcome_id}`}
            merged={m}
            pin={futuresPinFor?.(m.primary.market_id)}
          />
        ))}
      </div>
    </div>
  );
}

function MergedTeamFutureRow({
  merged,
  pin,
}: {
  merged: MergedTeamFuture;
  pin?: FeedCardPinBinding;
}) {
  const { primary, sources, avgProbability, bestChange } = merged;
  const isMultiSource = sources.length > 1;

  // Display average probability for multi-source, single probability otherwise
  const displayProb = isMultiSource ? avgProbability : primary.probability;
  const probPct = displayProb !== null ? Math.round(displayProb * 100) : null;
  const probStr = probPct !== null ? `${probPct}%` : "-";

  // Movement indicator
  let changeEl: React.ReactNode = null;
  const change = bestChange;
  if (change !== null && change !== 0 && Math.abs(change) >= 0.001) {
    const isUp = change > 0;
    changeEl = (
      <span className={`text-[11px] font-medium ${isUp ? "text-accent-live" : "text-accent-danger"}`}>
        {isUp ? "\u2191" : "\u2193"}{Math.abs(change * 100).toFixed(1)}%
      </span>
    );
  }

  // Make market name more readable
  const marketName = (primary.market_name || "")
    .replace(/\s*Winner\s*$/i, "")
    .replace(/\s*20\d{2}(-\d{2})?\s*$/i, "")
    .replace(/\s*20\d{2}-\d{2}\s*/i, " ")
    .trim();

  // L2-112 Item 4: season label with resolution-date fallback (every card shows one).
  const seasonLabel = deriveSeasonYear(primary);

  // Build rank context
  const rankStr = primary.rank && primary.total_outcomes
    ? `#${primary.rank} of ${primary.total_outcomes}`
    : primary.rank
      ? `#${primary.rank}`
      : null;

  // Link to primary market's detail page
  const linkMarketId = primary.market_id;

  return (
    <div className="flex items-center gap-1 pr-2 hover:bg-surface-elevated/50 transition-colors">
      <Link
        href={`/futures/${linkMarketId}`}
        className="flex-1 min-w-0 flex items-center gap-3 px-3 py-2.5 group"
      >
      {/* Team logo */}
      <div className="w-7 h-7 flex-shrink-0">
        {primary.matched_team.logo_small ? (
          <img
            src={primary.matched_team.logo_small}
            alt={primary.matched_team.name}
            className="w-7 h-7 object-contain"
          />
        ) : (
          <div
            className="w-7 h-7 rounded-full flex items-center justify-center text-[11px] font-bold text-white"
            style={{ backgroundColor: primary.matched_team.primary_color || "#666" }}
          >
            {(primary.matched_team.name || "?")[0]}
          </div>
        )}
      </div>

      {/* Market info */}
      <div className="flex-1 min-w-0">
        <p className="text-sm text-text-primary truncate leading-tight">
          <span className="font-medium">{primary.outcome_name}</span>
        </p>
        <div className="flex items-center gap-1.5 mt-0.5">
          <p className="text-[11px] text-text-muted truncate">
            {marketName}
            {seasonLabel && <span className="text-text-muted/70"> &middot; {seasonLabel}</span>}
            {rankStr && <span className="text-text-muted/70"> &middot; {rankStr}</span>}
          </p>
          {/* Source dots */}
          {isMultiSource && (
            <div className="flex items-center gap-1 flex-shrink-0">
              {sources.map((s) => (
                <div
                  key={s.source}
                  className="w-1.5 h-1.5 rounded-full"
                  style={{ backgroundColor: sourceHex(s.source) }}
                  title={SOURCE_LABELS[s.source] || s.source}
                />
              ))}
            </div>
          )}
        </div>
        {/* Probability bar */}
        {probPct !== null && (
          <div className="h-1 rounded-full bg-surface-border mt-1.5 overflow-hidden max-w-[140px]">
            <div
              className="h-full rounded-full transition-all"
              style={{
                width: `${Math.min(probPct, 100)}%`,
                backgroundColor: primary.matched_team.primary_color || "var(--accent-futures)",
                opacity: 0.7,
              }}
            />
          </div>
        )}
      </div>

      {/* Probability + source breakdown */}
      <div className="flex flex-col items-end flex-shrink-0 gap-0.5">
        {isMultiSource ? (
          <>
            {/* Per-source probabilities */}
            <div className="flex items-center gap-1.5">
              {sources.map((s) => {
                const p = s.probability !== null ? Math.round(s.probability * 100) : null;
                return (
                  <span
                    key={s.source}
                    className="text-[11px] font-mono font-semibold tabular-nums"
                    style={{ color: sourceHex(s.source) }}
                    title={SOURCE_LABELS[s.source] || s.source}
                  >
                    {p !== null ? `${p}%` : "—"}
                  </span>
                );
              })}
            </div>
            {changeEl}
          </>
        ) : (
          <>
            <p className="text-sm font-bold text-text-primary font-mono tabular-nums">
              {probStr}
            </p>
            {changeEl}
          </>
        )}
      </div>
      </Link>
      {pin && (
        <div className="flex-shrink-0">
          <PinButton
            variant="icon"
            pinned={pin.pinned}
            onToggle={pin.onToggle}
            atMax={pin.atMax}
            noun={pin.noun ?? "market"}
          />
        </div>
      )}
    </div>
  );
}

// ---------------------------------------------------------------------------
// Onboarding prompt (State B)
// ---------------------------------------------------------------------------

function OnboardingPrompt() {
  return (
    <div className="max-w-lg mx-auto">
      <h1 className="text-xl font-bold text-text-primary mb-6">My Teams</h1>
      <div className="text-center py-12 px-4">
        <div className="w-16 h-16 mx-auto mb-4 rounded-full bg-surface-elevated flex items-center justify-center">
          <span className="text-2xl">&#127942;</span>
        </div>
        <h2 className="text-lg font-semibold text-text-primary mb-2">
          Follow some teams to get started
        </h2>
        <p className="text-sm text-text-secondary mb-6 max-w-xs mx-auto">
          Tell us your favorite teams and we&apos;ll show their games and championship odds here.
        </p>
        <Button asChild>
          <Link href="/onboarding">
            Set up your teams
          </Link>
        </Button>
      </div>
    </div>
  );
}
