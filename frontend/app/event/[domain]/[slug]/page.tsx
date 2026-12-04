"use client";

// #999 Event Concept Pages — L2-64 visual design. L2-113: colon-free URL
// `/event/<domain>/<slug>` (was `/event/event%3A<domain>%3A<slug>` — the "looks
// TERRIBLE" URL Alex flagged). The API still keys on `event:<domain>:<slug>`, so
// this route just reconstructs that key from the two path segments. When the
// backend returns a prettier, self-resolving `event.slug` (combat headliner+date),
// we canonicalize + client-replace up to it. Generic /event rendering of any
// individual-competitor event via /api/event/{key}.

import { useParams, useRouter } from "next/navigation";
import { useCallback, useEffect, useMemo, useState } from "react";
import useSWR from "swr";
import { usePageTracking, useScrollDepth, useEngagementTime } from "@/hooks";
import { useEventConceptPriceStream } from "@/hooks/useEventConceptPriceStream";
import { usePairedMetricSetStream } from "@/hooks/usePairedMetricSetStream";
import Link from "next/link";
import { fetchEventConcept, fetchPairedMetricsByCeremony } from "@/lib/api";
import AwardCategoryPairedCard from "@/components/discover/forms/AwardCategoryPairedCard";
import {
  awardsRefreshInterval,
  marketsTracked,
  renderedFinishColumns,
  headlinerMatchup,
  settledChampion,
  raceChartHasHistory,
} from "@/lib/eventConceptDisplay";
import {
  CONCEPT_LOADING_CEILING_MS,
  conceptRenderState,
  isDeadKeyError,
} from "@/lib/conceptLoadingState";
import LoadingSpinner from "@/components/LoadingSpinner";
import ErrorMessage from "@/components/ErrorMessage";
import EventHeader from "@/components/event/EventHeader";
import CommentaryBox from "@/components/event/CommentaryBox";
import MoversStrip from "@/components/event/MoversStrip";
import NextEditionStrip from "@/components/event/NextEditionStrip";
import RaceToTitleChart from "@/components/event/RaceToTitleChart";
import TwoSidedTimeline from "@/components/event/TwoSidedTimeline";
import SoccerContainerHero from "@/components/event/SoccerContainerHero";
import EventLeaderboard from "@/components/event/EventLeaderboard";
import MatchupsRail from "@/components/event/MatchupsRail";
import EventProps from "@/components/event/EventProps";
import PropsSection, { type PropMark } from "@/components/event/PropsSection";
import SettledPathChart from "@/components/event/SettledPathChart";
import WinnerEvolutionChart from "@/components/event/WinnerEvolutionChart";
import BubbleWatch from "@/components/event/BubbleWatch";
import ScoringRecordsLadders, {
  scoringRecordChildren,
  scoringRecordMarketIds,
} from "@/components/event/ScoringRecordsLadders";

// Design tweaks (queue L2-64): global on/off for per-row sparklines and the
// today's-movers strip. Sparklines still degrade to nothing per-row when a
// competitor has no real history — we never invent a series.
const SHOW_SPARKLINE = true;
const SHOW_MOVERS = true;

/**
 * How often an open concept page revalidates (#7621 — see the call site).
 *
 * L2-66 freshness-as-a-feature: during live play, refetch at in-play cadence so
 * the fused leaderboard and the "as of" chip stay honestly fresh. L2-138:
 * tightened 45s → 30s, the top of Alex's 15-30s "updating before your eyes"
 * target, so the felt-live table and the chart move together. L2-91: an UPCOMING
 * event within ~24h of its start also polls, slowly (5 min), so a page left open
 * transitions countdown → live on its own when the server flips status. Only
 * near-start open pages poll; everything else returns 0 and swr does not arm a
 * timer at all.
 *
 * Module scope, NOT an inline arrow in the config: identity is a correctness
 * property for this option. `lib/eventLivePush.ts`'s `makeEventRefreshInterval`
 * carries the swr source and the production measurement behind that.
 */
function conceptRefreshInterval(latest?: { event?: { status?: string | null; start_date?: string | null } | null } | null): number {
  const status = latest?.event?.status;
  if (status === "live") return 30000;
  if (status === "upcoming" && latest?.event?.start_date) {
    const start = Date.parse(latest.event.start_date);
    if (!Number.isNaN(start)) {
      const hoursToStart = (start - Date.now()) / 3_600_000;
      if (hoursToStart <= 24 && hoursToStart >= -12) return 300000;
    }
  }
  return 0;
}

export default function EventConceptPage() {
  const params = useParams();
  const router = useRouter();
  // Segments arrive percent-encoded; decode once. The API key is the canonical
  // `event:<domain>:<slug>` form (unchanged) reconstructed from the two segments.
  const dec = (v: unknown) => {
    const s = (v as string) || "";
    try {
      return decodeURIComponent(s);
    } catch {
      return s;
    }
  };
  const domain = dec(params?.domain);
  const slug = dec(params?.slug);
  const decodedKey = domain && slug ? `event:${domain}:${slug}` : "";

  // A stable SWR callback per actual route, never reset by incidental renders.
  const refreshInterval = useMemo(() => {
    if (domain !== "awards") return conceptRefreshInterval;
    const openedAt = Date.now();
    return (latest: Parameters<typeof awardsRefreshInterval>[0]) => awardsRefreshInterval(latest, openedAt, Date.now(), decodedKey);
  }, [domain, decodedKey]);
  const [awardsHistoryOpen, setAwardsHistoryOpen] = useState(false);
  const [golfRaceDrawable, setGolfRaceDrawable] = useState(false);
  useEffect(() => {
    setGolfRaceDrawable(false);
  }, [decodedKey]);

  // GA4 hooks — before any conditional return (MANDATORY).
  usePageTracking({ pageType: "event_concept", pageTitle: `Event ${decodedKey}` });
  useScrollDepth({ pageType: "event_concept" });
  useEngagementTime({ pageType: "event_concept" });

  // L2-175 Item 2d: don't flash the "Event not found" error while the very first
  // fetch is still retrying (the backend can be slow/cold — #249's 45s half). We
  // keep the skeleton up until retries are genuinely exhausted, then show the error.
  //
  // UX-P031 (#1599): that guard could never let go. `retriesExhausted` is set only
  // from inside `onErrorRetry`, which SWR skips for a deduped or double-mounted
  // errored request, so a dead key sat on "Loading event…" forever — still spinning
  // at the browser-audit rail's 45s capture, on both viewports, five days apart.
  // The ceiling below is the escape that does NOT depend on that flag being set.
  // See lib/conceptLoadingState.ts for the full mechanism.
  const [retriesExhausted, setRetriesExhausted] = useState(false);
  const [ceilingReached, setCeilingReached] = useState(false);
  useEffect(() => {
    setRetriesExhausted(false);
    setCeilingReached(false);
    setAwardsHistoryOpen(false);
    const timer = setTimeout(() => setCeilingReached(true), CONCEPT_LOADING_CEILING_MS);
    return () => clearTimeout(timer);
  }, [decodedKey]);

  const { data, error, isLoading, isValidating, mutate: mutateConcept } = useSWR(
    decodedKey ? ["event-concept", decodedKey] : null,
    () => fetchEventConcept(decodedKey),
    {
      revalidateOnFocus: false,
      errorRetryCount: 3,
      onErrorRetry: (err, key, config, revalidate, { retryCount }) => {
        // UX-P031 (#1599): a 404 is the backend saying this key does not exist.
        // Retrying it three times cannot change the answer; it only buys six
        // more seconds of spinner in front of a page we already know is dead.
        if (isDeadKeyError(err)) {
          setRetriesExhausted(true);
          return;
        }
        if (retryCount >= 3) {
          setRetriesExhausted(true);
          return;
        }
        setTimeout(() => revalidate({ retryCount }), Math.min(4000, 1000 * 2 ** retryCount));
      },
      onSuccess: () => setRetriesExhausted(false),
      // L2-66 freshness-as-a-feature: during live play, refetch at in-play cadence
      // so the fused leaderboard + "as of" chip stay honestly fresh. L2-138:
      // tightened 45s → 30s (top of Alex's 15-30s "updating before your eyes"
      // target) — the FreshnessChip re-labels every 15s so the felt-live table
      // and the chart move together, Kalshi-beating without hammering the API.
      // L2-91: an UPCOMING event within ~24h of its start also polls slowly (5 min)
      // so a page left open transitions countdown → live on its own when the server
      // flips status — without a manual reload. Only near-start open pages poll.
      // #7621: hoisted to module scope, and that is load-bearing rather than
      // tidiness. swr keeps `refreshInterval` in its polling effect's dependency
      // array and clears the pending timeout on cleanup, so an inline arrow — a
      // new identity every render — restarts the countdown from zero each time
      // this component re-renders. The promise three lines above ("a page left
      // open transitions countdown → live on its own") is exactly what that
      // breaks, and it breaks silently: nothing errors, the page simply never
      // asks again. Safe to hoist because the callback is a pure function of its
      // argument and the clock.
      refreshInterval: refreshInterval,
    },
  );

  // #12577: Oscars event-concept page loads live paired Nominated % + Wins % category cards
  const isOscarsConcept =
    domain === "awards" &&
    (slug === "oscars" || slug === "the-oscars" || slug.startsWith("oscars-"));
  const { data: oscarsPairedData, mutate: mutatePaired } = useSWR(
    isOscarsConcept ? ["paired-metrics-ceremony", "oscars"] : null,
    () => fetchPairedMetricsByCeremony("oscars"),
    { revalidateOnFocus: false },
  );
  const oscarsPairedSets = oscarsPairedData?.sets ?? [];

  const refreshConcept = useCallback(() => {
    void mutateConcept();
  }, [mutateConcept]);
  const refreshPaired = useCallback(() => {
    void mutatePaired();
  }, [mutatePaired]);

  // #10090: live price stream (authority-v3 matchups + market_preview + server-blended invalidations).
  const liveData = useEventConceptPriceStream(data, refreshConcept);
  usePairedMetricSetStream(oscarsPairedSets, refreshPaired, isOscarsConcept);

  // L2-113: canonicalize + upgrade to the pretty, self-resolving slug the backend
  // supplies (combat: headliner+date). Discover/search cards link with the bare
  // date-token; once resolved we replace the URL so the address bar reads the
  // headliner and search engines index one canonical URL.
  const canonicalSlug = data?.event?.slug || slug;
  useEffect(() => {
    if (typeof document === "undefined" || !domain || !canonicalSlug) return;
    const href = `${window.location.origin}/event/${encodeURIComponent(
      domain,
    )}/${encodeURIComponent(canonicalSlug)}`;
    let link = document.querySelector<HTMLLinkElement>('link[rel="canonical"]');
    const created = !link;
    if (!link) {
      link = document.createElement("link");
      link.rel = "canonical";
      document.head.appendChild(link);
    }
    link.href = href;
    return () => {
      if (created && link && link.parentNode) link.parentNode.removeChild(link);
    };
  }, [domain, canonicalSlug]);

  useEffect(() => {
    if (data?.event?.slug && slug && data.event.slug !== slug) {
      router.replace(`/event/${encodeURIComponent(domain)}/${encodeURIComponent(data.event.slug)}`);
    }
  }, [data?.event?.slug, slug, domain, router]);

  // L2-71: per-competitor history rides IN the envelope (competitor.history), so
  // the leaderboard sparklines + race chart read from it directly. evolutionId is
  // still needed for the settled path-to-resolution chart.
  const evolutionId = data?.primary?.evolution_market_id ?? null;

  // L2-175 Item 2d: show the skeleton until we have data OR retries are genuinely
  // exhausted. During the retry window (error present, not yet given up) we keep the
  // spinner instead of flashing "Event not found" and then loading successfully.
  // UX-P031 (#1599): that decision now lives in a pure, tested function so the
  // "Event not found" terminal is provably reachable from every state.
  const renderState = conceptRenderState({
    hasData: !!data,
    error,
    isLoading,
    isValidating,
    retriesExhausted,
    ceilingReached,
  });
  if (renderState === "loading") {
    return (
      <div className="max-w-4xl mx-auto py-12">
        <LoadingSpinner text="Loading event..." />
      </div>
    );
  }
  if (renderState === "not-found" || !data) {
    return (
      <div className="max-w-4xl mx-auto py-12">
        <ErrorMessage
          title="Event not found"
          message="This event may have no markets yet, or the link is incorrect."
          // #5857: "it may have no markets yet" is the state of the world, not
          // a malfunction — the same reason the 404 branch of
          // `describeLoadFailure` is toned `info`.
          tone="info"
        />
      </div>
    );
  }

  const conceptData = liveData ?? data;
  const { event, primary, children, movers } = conceptData;
  // L2-121: the shared PropsSection body (THE SCRIPT → THE DIVERGENCE) — the ONE
  // props component under the DUEL/FIELD/CONTAINER heroes — replaces the plain
  // EventProps WHERE the envelope supplies props-script marks (golf today). Each
  // mark tracks its current-favorite outcome's opening → current probability. Its
  // markets are deduped out of BOTH rails below so nothing double-renders (Item 2:
  // "don't double-render" — the finish-position ladder is separate, reading
  // `sections`/competitor fields, not `children`). No marks (settled, or a domain
  // that doesn't emit them) → graceful fallback to EventProps.
  // L2-135 Item 3: the scoring/records families render as QuantityGroup ladders in
  // their own section, so drop their single-row props-script marks here — one
  // question, one place ("don't double-render").
  const scoringIds = scoringRecordMarketIds(conceptData.children);
  const scoringFamilyCount = scoringRecordChildren(conceptData.children).length;
  const propMarks: PropMark[] = (conceptData.props_script ?? [])
    .filter((p) => !(typeof p.market_id === "number" && scoringIds.has(p.market_id)))
    .map((p, i) => ({
      key: p.key ?? i,
      label: p.label,
      // Alex's ruling (The Open 2026): the SHAPE fields must reach PropsSection or
      // every mark falls back to the legacy row. Thread kind/question/outcomes
      // through — the map enumerates fields (no spread), so new ones need adding.
      kind: p.kind ?? null,
      question: p.question ?? null,
      outcomes: p.outcomes ?? null,
      pregame_mark: p.pregame_mark ?? null,
      current: p.current ?? null,
      graded_result: p.graded_result ?? null,
      graded_label: p.graded_label ?? null,
      // The Open 2026 p0: a graded completed-round mark renders WHAT HIT even
      // while the section is live. Must be threaded here — the map enumerates
      // fields (no spread), so a new field is dropped without this (2f6844a5).
      settled: p.settled ?? false,
      // L2-123 / #199: honest pending label for degenerate (unpriced) prop families.
      pending_label: p.pending_label ?? null,
    }));
  const hasPropsScript = propMarks.length > 0;
  const hasScoringRecords = scoringFamilyCount > 0;
  const propScriptIds = new Set(
    (conceptData.props_script ?? [])
      .map((p) => p.market_id ?? p.key)
      .filter((v): v is number => typeof v === "number"),
  );
  // L2-84: UFC cards tag children kind="fight"|"prop" so fights render in the
  // matchups rail and props get a dedicated section. Untagged children (golf /
  // tennis / f1) are treated as matchups (unchanged behavior). Props-script markets
  // are excluded from both so they render once, in PropsSection.
  // L2-130: matchup children (soccer games) have no market_id, so a props-script
  // exclusion can only apply to children that carry one.
  const inPropsScript = (c: (typeof children)[number]) =>
    typeof c.market_id === "number" && propScriptIds.has(c.market_id);
  // L2-175 Item 3b: on a co-equal combat CARD the main event renders in the hero
  // (TwoSidedTimeline, "Main event"), so it must NOT also appear in the Matchups
  // rail — one market, one display. Exclude the primary/evolution market from the
  // rail (backend puts the main event in BOTH primary.competitors and children[0]).
  const primaryMarketId =
    primary.kind === "co_equal_list" && event.domain !== "awards" && typeof primary.evolution_market_id === "number"
      ? primary.evolution_market_id
      : null;
  const fightChildren = children.filter(
    (c) =>
      c.kind !== "prop" &&
      !inPropsScript(c) &&
      !(primaryMarketId !== null && c.market_id === primaryMarketId),
  );
  const propChildren = children.filter(
    (c) => c.kind === "prop" && !inPropsScript(c),
  );
  const competitors = primary.competitors || [];
  const isCoEqual = primary.kind === "co_equal_list";
  const isSettled = event.status === "settled";
  const isLive = event.status === "live";
  const hasWinnerField = primary.kind === "winner_field" && competitors.length > 0;
  const golfSlug = event.domain === "golf" ? (event.slug || slug) : null;
  // #8372: the live/upcoming race chart mounts only when it can draw a line. The
  // Presidents Cup opened on an empty "Race to the title" card whose only content
  // was "history isn't available"; the leaderboard below already carries the
  // numbers, so the page leads with it instead. Its nav pill follows the section.
  // #13426: golf tournaments also try `/api/golf/tournaments/{slug}/probability-timeline`
  // even when per-competitor concept history is absent, hiding cleanly if both lack data.
  const showRace = hasWinnerField && !isSettled && raceChartHasHistory(competitors);
  const mountRace = hasWinnerField && !isSettled && (showRace || !!golfSlug);
  // L2-130: soccer tournaments (World Cup) are winner-field concepts whose CHILDREN
  // are team duels from the events plane. They open with a container hero (the live
  // /next match), NOT the RaceToTitleChart (the winner-field competitors carry no
  // per-outcome history, so the race chart would render its honest-empty state).
  const isSoccer = event.domain === "soccer";
  // Cycling (Tour de France) is a winner-field concept whose children are per-stage
  // winner markets — it falls through to the domain-agnostic race chart + leaderboard
  // + stage rail. Like soccer it has no dedicated hub page, so it up-links to /sports.
  const isCycling = event.domain === "cycling";
  const soccerHero =
    isSoccer && !isSettled ? headlinerMatchup(fightChildren) : null;
  // L2-116 → Alex's ruling (The Open 2026): the golfer grid is ONE box. The
  // finish-position columns (Top 5 … Top 40 … Make cut) no longer render as a
  // separate "Finish position" section — they append to the leaderboard rows.
  // Same single source of truth (`renderedFinishColumns`), so `marketsTracked`'s
  // count still matches exactly what renders. Suppressed once settled — a
  // concluded field shows the champion, not stale placement percentages
  // (settled-means-settled).
  const finishColumns =
    hasWinnerField && !isSettled
      ? renderedFinishColumns(conceptData).map((c) => ({ key: c.key, label: c.label }))
      : [];
  // L2-132: the WINNER EVOLUTION chart — the winner field's probability path so
  // far (the tournament's story to date). Soccer (World Cup) has no useful race
  // chart: its winner-field competitors carry no per-outcome history, and the
  // container hero shows the next match, not the title race. So this fetched-by-
  // evolution_market_id chart is the page's view of how the title picture moved.
  // Mounted while live/upcoming; settled events get SettledPathChart instead.
  const showWinnerEvolution =
    isSoccer && hasWinnerField && !isSettled && typeof evolutionId === "number";
  // L2-135: golf cut-line Bubble Watch — live, rounds 1–2 only (a cut is only a
  // live question before it's made). Reads make_cut_prob off the competitors; the
  // component self-suppresses when no golfer sits near the cut. Renders BELOW the
  // leaderboard (Alex's ruling: the leaderboard is the page's spine).
  const golfCurrentRound =
    competitors.find((c) => c.current_round != null)?.current_round ?? null;
  const showBubbleWatch =
    isLive &&
    event.domain === "golf" &&
    golfCurrentRound != null &&
    golfCurrentRound <= 2;

  // Section nav — only the sections that will actually render.
  const nav: { id: string; label: string }[] = [];
  if (soccerHero) nav.push({ id: "headliner", label: "Now" });
  else if ((showRace && evolutionId) || (mountRace && golfRaceDrawable))
    nav.push({ id: "race", label: "Race" });
  // L2-175 Item 3c: only surface the head-to-head pill when the section will
  // actually render (TwoSidedTimeline needs ≥2 competitors), and label it to MATCH
  // the section heading (primary.label — "Main event" for UFC) so the pill isn't
  // dead chrome pointing at a mistitled/absent anchor.
  if (isCoEqual && event.domain === "awards" && typeof primary.evolution_market_id === "number")
    nav.push({ id: `awards-category-${primary.evolution_market_id}`, label: primary.label || "Category" });
  else if (isCoEqual && competitors.length >= 2)
    nav.push({ id: "head-to-head", label: primary.label || "Head to head" });
  if (hasWinnerField) nav.push({ id: "leaderboard", label: "Leaderboard" });
  if (showBubbleWatch) nav.push({ id: "bubble-watch", label: "Bubble Watch" });
  if (showWinnerEvolution) nav.push({ id: "evolution", label: "Evolution" });
  if (fightChildren.length > 0)
    nav.push({ id: "matchups", label: event.domain === "awards" ? "Categories" : isSoccer ? "Matches" : "Matchups" });
  if (hasPropsScript) nav.push({ id: "props-script", label: "Props" });
  else if (propChildren.length > 0) nav.push({ id: "props", label: event.domain === "awards" ? "Nominations and more" : "Props" });
  // L2-148: golf's per-round Top-N props surface in a secondary EventProps section
  // ALONGSIDE the props-script — give it its own nav anchor when both render.
  //
  // #4897 / D111: these words used to be "More props", which is now the label of
  // THE SCRIPT's own fold inside PropsSection. On a concept page where both
  // render (golf: a props-script AND section-grouped round Top-N children) that
  // put "More props" on this nav pill, this section heading AND the fold toggle
  // — three controls, one name, two destinations. Alex ruled the FOLD's wording,
  // so this is the one that moves. "Other markets" is honest about what it holds:
  // whole markets grouped under their backend labels (Round Top N …), not the
  // script's leftover rows.
  if (hasPropsScript && propChildren.length > 0)
    nav.push({ id: "other-markets", label: "Other markets" });
  if (hasScoringRecords) nav.push({ id: "scoring-records", label: "Scoring" });
  if (isSettled && (evolutionId || golfSlug)) nav.push({ id: "path", label: "Path" });

  return (
    <div className="max-w-4xl mx-auto space-y-6 pb-12">
      {/* L2-130: hub/category up-link. Soccer (World Cup) and cycling (Tour de France)
          have no dedicated hub page, so these winner-field concepts up-link to the
          Sports feed (an existing, honest destination). */}
      {(isSoccer || isCycling) && (
        <Link
          href="/sports"
          className="inline-flex items-center gap-1 text-xs text-text-muted hover:text-text-primary transition-colors"
        >
          <span aria-hidden>←</span> Sports
        </Link>
      )}

      <EventHeader
        event={event}
        marketsTracked={marketsTracked(conceptData)}
        nav={nav}
        fallbackName={decodedKey}
        nextEdition={conceptData.competition?.next_edition}
      />

      {/* Same-day live feature (2026-07-19): AI live-commentary box — TOP of page,
          The Open Championship only, LIVE only. Backend emits `commentary` solely
          for that scoped, in-play case; honest-empty otherwise. */}
      <CommentaryBox commentary={conceptData.commentary} live={isLive} />

      {/* UX-P065: a settled edition of a standing competition says when the
          competition returns. Between editions is the DEFAULT state of a major's
          page (~51 weeks a year), and until now the page said nothing at all.
          Sits above the settled hero: it frames the champion, it never replaces
          them — settled stays settled. Honest-empty when no next edition. */}
      <NextEditionStrip competition={conceptData.competition} settled={isSettled} />

      <MoversStrip movers={movers} show={SHOW_MOVERS} />

      {isOscarsConcept && oscarsPairedSets.length > 0 && (
        <section
          id="paired-award-categories"
          data-testid="concept-paired-award-categories"
          className="space-y-4"
        >
          <div className="space-y-0.5">
            <h2 className="text-lg font-semibold text-text-primary">
              Nominated &amp; Wins by Category
            </h2>
            <p className="text-sm text-text-secondary">
              Each contender&apos;s chance of being nominated and chance of winning side by side.
            </p>
          </div>
          <div className="grid grid-cols-1 gap-4">
            {oscarsPairedSets.map((ps) => (
              <AwardCategoryPairedCard
                key={ps.set_id}
                set={ps}
                surface="collection"
              />
            ))}
          </div>
        </section>
      )}

      {/* Hero: co-equal two-sided timeline (combat), soccer container hero (the live
          /next match duel), or the winner-field chart. L2-156 Item 5: a settled
          winner-field event LEADS with the completed-journey chart in the hero slot
          (Alex expects the chart at the top), not buried at the bottom of the page. */}
      {isCoEqual && event.domain === "awards" ? (
        <section className="rounded-card border border-surface-border bg-surface-card p-4 space-y-3">
          <p className="text-sm text-text-secondary">Each category is announced independently.</p>
          {typeof primary.evolution_market_id === "number" && <Link href={`#awards-category-${primary.evolution_market_id}`} className="text-sm font-semibold text-accent-brand hover:underline">View {primary.label}</Link>}
          {typeof evolutionId === "number" && <details onToggle={(event) => setAwardsHistoryOpen(event.currentTarget.open)}>
            <summary className="text-sm text-text-secondary cursor-pointer">Probability history for {primary.label}</summary>
            {awardsHistoryOpen && <WinnerEvolutionChart marketId={evolutionId} domain="awards" live={false} />}
          </details>}
        </section>
      ) : isCoEqual ? (
        <TwoSidedTimeline
          competitors={competitors}
          label={primary.label}
          evolutionMarketId={evolutionId}
        />
      ) : soccerHero ? (
        <SoccerContainerHero matchups={fightChildren} sport={event.domain} />
      ) : hasWinnerField ? (
        isSettled ? (
          evolutionId || golfSlug ? (
            <SettledPathChart
              marketId={evolutionId}
              domain={event.domain}
              golfSlug={golfSlug}
              startDate={event.start_date}
              endDate={event.end_date}
              championName={settledChampion(competitors)?.name ?? null}
            />
          ) : null
        ) : mountRace ? (
          <RaceToTitleChart
            competitors={competitors}
            domain={event.domain}
            golfSlug={golfSlug}
            hideWhenEmpty={!!golfSlug && !showRace}
            onHasHistoryChange={golfSlug ? setGolfRaceDrawable : undefined}
            startDate={event.start_date}
            endDate={event.end_date}
          />
        ) : null
      ) : null}

      {hasWinnerField && (
        <EventLeaderboard
          competitors={competitors}
          overflowOutcomes={primary.overflow_outcomes}
          label={primary.label}
          showSparkline={SHOW_SPARKLINE}
          live={isLive}
          settled={isSettled}
          asOf={event.as_of}
          domain={event.domain}
          finishColumns={finishColumns}
        />
      )}

      {/* L2-135: Bubble Watch sits directly below the leaderboard spine. */}
      {showBubbleWatch && (
        <BubbleWatch
          competitors={competitors}
          currentRound={golfCurrentRound}
          domain={event.domain}
        />
      )}

      {showWinnerEvolution && typeof evolutionId === "number" && (
        <WinnerEvolutionChart
          marketId={evolutionId}
          domain={event.domain}
          live={isLive}
        />
      )}

      <MatchupsRail
        items={fightChildren}
        exclude={soccerHero}
        title={isSoccer ? "Matches" : undefined}
        // #6238 — the concept's domain is this page's only sport signal (the
        // child payload carries none), and `sportVocab` declares the `soccer`
        // row, so the duel cards can withhold the away complement. A non-soccer
        // domain matches nothing and keeps its two-sided reading.
        sport={event.domain}
      />

      {hasPropsScript && (
        <PropsSection
          items={propMarks}
          eventStatus={event.status}
          domain={event.domain}
        />
      )}

      {/* L2-147 Item 4: consume the backend-owned section split when present
          (GC / Stages / Jerseys …); prop_type grouping otherwise.
          L2-148: this ALSO runs alongside the props-script. Golf tags per-round
          Top-N children kind:"prop" (prop_type:"round") but only its round-LEADER
          markets reach the props-script — the round_top family was computed into
          propChildren and then dropped, because the page rendered PropsSection XOR
          EventProps. propChildren already excludes every props-script market, so
          there is no double-render; the leftover section-grouped props now surface
          under their backend labels (Round Top N …). Self-suppresses when empty
          (EventProps returns null on no items — the common no-leftover case). */}
      {event.domain === "awards" ? <MatchupsRail items={propChildren} sport="awards" title="Nominations and more" /> : <EventProps
        items={propChildren}
        sections={conceptData.sections}
        title={hasPropsScript ? "Other markets" : undefined}
        anchorId={hasPropsScript ? "other-markets" : undefined}
        domain={event.domain}
      />}

      {/* L2-135: Scoring & Records — the Under-N families as QuantityGroup ladders,
          not a wall of numbers. Suppressed once settled (settled-means-settled). */}
      {hasScoringRecords && !isSettled && (
        <ScoringRecordsLadders items={conceptData.children} />
      )}

      {/* Non-winner-field settled events (combat/soccer) keep the completed-journey
          chart here at the foot; winner-field settled events render it in the hero
          slot at the top instead (L2-156 Item 5), so this must not double-render. */}
      {isSettled && evolutionId && !hasWinnerField && (
        <SettledPathChart
          marketId={evolutionId}
          domain={event.domain}
          startDate={event.start_date}
          endDate={event.end_date}
          // L2-147 Item 3: highlight the champion's line in the completed journey
          // (leader color + first in the legend). Falls back to the default top
          // lines when the winner can't be named or matched (settled-means-settled).
          championName={settledChampion(competitors)?.name ?? null}
        />
      )}
    </div>
  );
}
