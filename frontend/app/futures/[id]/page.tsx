"use client";

import { useState, useMemo, useEffect, useRef } from "react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import useSWR from "swr";
import { useFuturesDetailStream } from "@/hooks/useFuturesDetailStream";
import {
  VERIFIED_TITLE,
  heroContributorLabels,
  heroValueIsSourceOwn,
  relatedEventsOnDetailScale,
  verifiedHistoryLabel,
} from "@/lib/verifiedTitleDetail";
import {
  fetchFuturesMarket,
  fetchFuturesHistory,
  fetchRelatedEvents,
  fetchProgression,
  fetchFuturesGroup,
  fetchEventConcept,
  fetchPairedMetricByMarket,
} from "@/lib/api";
import AwardCategoryPairedCard from "@/components/discover/forms/AwardCategoryPairedCard";
import type { FuturesHistoryResponse, FuturesOutcome } from "@/lib/types";
import { FuturesMoverSpotlight } from "@/components/futures/FuturesMoverSpotlight";
import { NoRecentProbabilityOutcomes } from "@/components/futures/NoRecentProbabilityOutcomes";
import { ParentLadderNotice } from "@/components/futures/ParentLadderNotice";
import { RelatedBoardLine, RelatedMarkets } from "@/components/futures/RelatedBoardLine";
import {
  marketEventKey,
  eventPath,
  conceptDisplayLabel,
  hubLabel,
  hubPath,
  categoryPageLabel,
  categoryPagePath,
  sportPagePath,
} from "@/lib/eventKey";
import { isCadenceDormant, priceCadenceNote } from "@/lib/priceCadenceCopy";
import { newestInstant } from "@/lib/seriesFreshness";
import FuturesTrendRangeControls from "@/components/futures/FuturesTrendRangeControls";
import FuturesTrendEmptyState from "@/components/futures/FuturesTrendEmptyState";
import {
  defaultFuturesRange,
  futuresRangeHeldNote,
  futuresRangeHours,
  isFuturesRangeKey,
  type FuturesRangeKey,
} from "@/lib/futuresHistoryRange";
import { archiveWidenedRange, historyRangeDataAttributes, historyRangeOption, servedPartialHistory } from "@/lib/historyRange";
import { renderedOutcomeRowPercents } from "@/lib/renderedPercent";
import ErrorMessage from "@/components/ErrorMessage";
import { FailedReadNotice } from "@/components/FailedReadNotice";
import { describeLoadFailure } from "@/lib/loadFailure";
import { resolveFuturesLoadError } from "@/lib/futures/loadError";
import { usePinnedFutures } from "@/hooks";
import { usePageTracking, useScrollDepth, useEngagementTime } from "@/hooks";
import { useAnalyticsContext } from "@/components/Analytics";
import { FuturesHero } from "@/components/FuturesHero";
import { FuturesChart } from "@/components/FuturesChart";
import AtlasDetailsSheet from "@/components/atlas/AtlasDetailsSheet";
import {
  ATLAS_STATE_COPY,
  formatAtlasAttribution,
  formatAtlasMarketHeading,
  formatAtlasScheduledResolutionPT,
  formatAtlasTimestampPT,
  resolveAtlasOptIn,
} from "@/components/atlas/atlasStateCopy";
import FuturesShapeBody, {
  buildAtlasFieldCohort,
  resolveAtlasBodyKind,
  retainContenderColors,
} from "@/components/futures/FuturesShapeBody";
import { SERIES_COLORS } from "@/lib/seriesColors";
import { formatProbabilityPercent } from "@/lib/probabilityDisplay";
import TournamentProgressionTable from "@/components/TournamentProgressionTable";
import QuantityGroup, { buildThresholdRungs, type QuantityRung } from "@/components/QuantityGroup";
import ProgressionTable from "@/components/ProgressionTable";
import OutcomeRow, {
  outcomeRowPrintsMove,
  outcomeRowShowsEntityImage,
  outcomeRowVerdict,
} from "@/components/futures/OutcomeRow";
import RelatedByTag from "@/components/RelatedByTag";
import FuturesBackControl from "@/components/futures/FuturesBackControl";
import GamesThisWeek from "@/components/futures/GamesThisWeek";
import ReminderStoryAnswerCard from "@/components/ReminderStoryAnswerCard";
import { toTitleCaseAcronymSafe } from "@/lib/titleCase";
import { categoryKeyLabel } from "@/lib/sportCategories";
import { renderedPricesAsOf } from "@/lib/futuresCardPriceAge";
import { openFieldLegIsOut } from "@/lib/openFieldLegOut";
import {
  asOfLabel,
  gradedWinner,
  rangeMovementCaption,
  readableOpeningProbability,
  boardOutcomeLabel,
  chartHistoryForSelection,
  chartSeedsWithLead,
  currentUnavailableNote,
  currentOutcomeBound,
  hasCurrentPrice,
  CHECK_AN_OUTCOME_CHART_NOTE,
  NO_CURRENT_PRICES_CHART_NOTE,
  movementWindowLabel,
  noPricedOutcomesNote,
  partitionOutcomesByPrice,
  pickCaptionSubject,
  pickChartSeedOutcomes,
  pickHeroOutcome,
  servedLeadOutcome,
  sortFuturesOutcomes,
  visibleChartOutcomes,
  withoutBoardNamePrefix,
  editionTitle,
} from "@/lib/futuresDetailDisplay";
import type { FuturesSortField, FuturesSortDirection } from "@/lib/futuresDetailDisplay";
import { historyFillPending } from "@/lib/futuresHistoryFill";
import { gamesOnThisBoard, pickBiggestMoves } from "@/lib/futuresPageRanking";
import { useFuturesHistoryFillRetry } from "@/hooks/useFuturesHistoryFillRetry";
import { PinButton } from "@/components/PinButton";
import PageShareControl from "@/components/PageShareControl";
import {
  buildMarketShareSentence,
  pickMarketShareOutcome,
  resolveOpenMarketSharePercent,
} from "@/lib/share";
import { resolveShape, SHAPE_DUEL, SHAPE_QUANTITY } from "@/lib/marketShape";
import { numericalScaleOrderIndices, orderByNumericalScale } from "@/lib/numericalScaleOrder";
import {
  buildOutcomeLadderRungs,
  buildSettledOutcomeLadderRungs,
  ladderInclusionRanks,
  ladderNeedsWideLabels,
  ladderOrderFor,
  thresholdLadderTitles,
  tieGroupRanks,
} from "@/lib/futuresLadder";
import { buildAmbientPoints } from "@/lib/futuresAmbient";
import { formatResolvesLabel } from "@/lib/gameTimeLabel";
import { settlementBannerText } from "@/lib/settlementBanner";
import { independentOutcomesNote } from "@/lib/outcomeExclusivity";
import {
  boardResultCertainty,
  isResultUnknown,
  isVoided,
  settledChartCaption,
  VOIDED_CHART_CAPTION,
  withSettledResultCertainty,
} from "@/lib/settledResultDisplay";

interface FuturesDetailPageProps {
  params: { id: string };
}

/**
 * Category emoji for non-image hero backgrounds
 */
function getCategoryEmoji(category: string | null): string {
  if (!category) return "🍀";
  switch (category.toLowerCase()) {
    case "politics": return "🏛";
    case "geopolitics": return "🌍";
    case "economics": return "📈";
    case "tech": return "💻";
    case "entertainment": return "🎬";
    case "culture": return "🎭";
    case "weather": return "🌤";
    case "health": return "🏥";
    default: return "🍀";
  }
}

// UX-P230: aliases of the sorter's own types, so the buttons and the comparator
// can never disagree about which fields exist.
type SortField = FuturesSortField;
type SortDirection = FuturesSortDirection;

export default function FuturesDetailPage({ params }: FuturesDetailPageProps) {
  const marketId = parseInt(params.id, 10);
  const isValidId = !isNaN(marketId) && marketId > 0;
  const searchParams = useSearchParams();
  const sharedSource = searchParams.get("utm_source");
  const sharedMedium = searchParams.get("utm_medium") || undefined;
  const sharedCampaign = searchParams.get("utm_campaign") || undefined;
  const isSharedLink = sharedSource === "share";

  // Analytics hooks must be called before conditional returns
  usePageTracking({
    pageType: 'futures_detail',
    pageTitle: 'Futures Market',
    additionalParams: { event_id: marketId },
    deps: [marketId],
  });
  useScrollDepth({ pageType: 'futures_detail' });
  useEngagementTime({ pageType: 'futures_detail' });
  const { track } = useAnalyticsContext();

  const [sortField, setSortField] = useState<SortField>("probability");
  const [sortDirection, setSortDirection] = useState<SortDirection>("desc");
  const [userChoseSort, setUserChoseSort] = useState(false);
  const [selectedOutcomes, setSelectedOutcomes] = useState<Set<number>>(new Set());
  const [showAllOutcomes, setShowAllOutcomes] = useState(false);
  const [trendView, setTrendView] = useState<"evolution" | "progression">("evolution");
  const [detailsSheetOpen, setDetailsSheetOpen] = useState(false);
  const [atlasSelectedOutcomeId, setAtlasSelectedOutcomeId] = useState<number | null>(null);
  const atlasEnabled = resolveAtlasOptIn(searchParams);

  // #7545 — the reader's chosen history rung. `null` means "not chosen yet", which
  // is NOT the same as 1W: until the market loads we cannot tell whether its
  // default is a week, a month or its whole life, and defaulting to a week first
  // would fire a throwaway 168h fetch on every settled market.
  const rangeParam = searchParams.get("range");
  const [pickedRange, setPickedRange] = useState<FuturesRangeKey | null>(
    isFuturesRangeKey(rangeParam) ? rangeParam : null
  );

  // Pinned futures
  const { isPinned, togglePin, isMaxReached } = usePinnedFutures();
  const marketIsPinned = isPinned(marketId);

  const {
    data: servedMarket,
    error: marketError,
    isLoading: marketLoading,
    mutate: refreshMarket,
  } = useSWR(
    // #10224: this page opts in to `verified_title`. Its own key, so a source
    // caller sharing `["futures-market", id]` (EvolutionView) never reads a
    // verified body from cache, nor this page a source one. An ineligible or
    // old-server response is source mode and renders exactly as before.
    isValidId ? ["futures-market", marketId, VERIFIED_TITLE] : null,
    () => fetchFuturesMarket(marketId, { representation: VERIFIED_TITLE }),
    { refreshInterval: 0, keepPreviousData: true, revalidateOnFocus: false, revalidateOnReconnect: false }
  );
  // #698 — every consumer below (rows, hero, sort, ladder, chart caption) reads
  // ONE effective settled-result decision per row, made here once. A resolved
  // Polymarket row whose result is unknown keeps its name and price but stops
  // reading as graded, so no surface on this page can call it Lost, 0% or a
  // champion while another says "Result unknown". See `lib/settledResultDisplay`.
  const market = useMemo(() => withSettledResultCertainty(servedMarket), [servedMarket]);

  // #12577: Award category pages (e.g. Best Picture Winner #6173044 or Nominees #5165726)
  // surface the paired Nominated % + Wins % card with posters alongside the category board.
  const isPairedCandidateCategory =
    market?.llm_sport_category === "entertainment" ||
    market?.category === "entertainment" ||
    market?.llm_sport_category === "hockey" ||
    market?.category === "hockey";
  const { data: pairedMetricData } = useSWR(
    isValidId && isPairedCandidateCategory ? ["paired-metric-by-market", marketId] : null,
    () => fetchPairedMetricByMarket(marketId),
    { revalidateOnFocus: false },
  );
  const pairedMetricSet = pairedMetricData?.set ?? null;

  // #7545 — the history window is a RUNG THE READER CAN SEE AND MOVE, not a
  // number derived behind the chart.
  //
  // What this replaces: the page used to compute one `historyHours` on mount —
  // 168h, or up to 720h for a market that had gone quiet, or up to 4320h for a
  // settled one — fetch it once, and offer no control. Two costs, both measured
  // on production 2026-09-20 and both recorded in `lib/futuresHistoryRange.ts`:
  // months of real history the reader could not reach (112921 served 161 points
  // at the default and 4,527 at `hours=8760`), and a span that moved on its own
  // as the backend's sparse-window extension tripped in and out.
  //
  // The rung the page OPENS on still honours all three of those intents — see
  // `defaultFuturesRange` — but it is now a named rung with a lit chip, and the
  // reader can leave it.
  const effectiveRange: FuturesRangeKey = pickedRange ?? defaultFuturesRange(market);

  // `created_at` sizes "All", so "All" reaches the market's own open instead of
  // the 4320h constant that truncated 112921 at 180 days with 213 available.
  const historyHours = useMemo(
    () => futuresRangeHours(effectiveRange, market?.created_at),
    [effectiveRange, market?.created_at]
  );

  // #683 (Root ruling B): "All" also asks the server for the question's whole
  // history, so archive intervals the venue recorded before our own first
  // capture are read too. `historyHours` stays the floor an older server serves.
  const historyRange = historyRangeOption(effectiveRange)?.range;

  // Put the choice in the URL so it survives a refresh and travels in a shared
  // link. `history.replaceState` rather than `router.replace`: this is the same
  // page with a different chip lit, so it should not push a navigation, refetch
  // the route, or move the reader's scroll position away from the chart they
  // just tapped under.
  const selectRange = (next: FuturesRangeKey) => {
    setPickedRange(next);
    // No `track()` here: the analytics taxonomy in `lib/analytics/types.ts` is a
    // governed vocabulary with its own sanitize layer, and inventing an event
    // name for it is a separate change from this one.
    if (typeof window === "undefined") return;
    const url = new URL(window.location.href);
    url.searchParams.set("range", next);
    window.history.replaceState(window.history.state, "", url.toString());
  };

  // #10244: ONE chart in both modes — this market's own `/history`, the
  // de-vigged consensus. A verified detail briefly drew the opted-in
  // `/probability-timeline` instead, whose sportsbook line is a median of raw,
  // margin-inclusive prices: on /futures/86832 it ended the Bills at 13.3%
  // under "Sportsbooks history" while the sportsbooks' own number was 11.2%.
  // The card says whose history it is (`verifiedHistoryLabel` below); the
  // geometry is the source page's, unchanged.
  const isMalformedHistoryPoint = (pt: unknown): boolean => {
    if (!pt || typeof pt !== "object" || Array.isArray(pt)) return true;
    const point = pt as { timestamp?: unknown; probability?: unknown };
    if (typeof point.timestamp !== "string" || point.timestamp.trim().length === 0) return true;
    if (Number.isNaN(Date.parse(point.timestamp))) return true;
    if (!("probability" in point)) return true;
    if (
      point.probability !== null &&
      (typeof point.probability !== "number" ||
        !Number.isFinite(point.probability) ||
        point.probability < 0 ||
        point.probability > 1)
    ) {
      return true;
    }
    return false;
  };
  const isMalformedHistoryOutcome = (entry: unknown): boolean => {
    if (!entry || typeof entry !== "object" || Array.isArray(entry)) return true;
    const candidate = entry as { outcome_id?: unknown; name?: unknown; history?: unknown };
    if (typeof candidate.outcome_id !== "number" || !Number.isInteger(candidate.outcome_id)) {
      return true;
    }
    if (typeof candidate.name !== "string" || candidate.name.trim().length === 0) {
      return true;
    }
    if (!Array.isArray(candidate.history)) return true;
    return candidate.history.some(isMalformedHistoryPoint);
  };
  const isMalformedHistoryPayload = (payload: unknown): boolean => {
    if (
      !payload ||
      typeof payload !== "object" ||
      Array.isArray(payload) ||
      !Array.isArray((payload as { outcomes?: unknown }).outcomes)
    ) {
      return true;
    }
    const outcomes = (payload as { outcomes: unknown[] }).outcomes;
    const seenIds = new Set<number>();
    for (const entry of outcomes) {
      if (isMalformedHistoryOutcome(entry)) return true;
      const outcomeId = (entry as { outcome_id: number }).outcome_id;
      if (seenIds.has(outcomeId)) return true;
      seenIds.add(outcomeId);
    }
    return false;
  };

  const {
    data: historyData,
    error: historyError,
    isLoading: historyLoading,
    mutate: refreshHistory,
  } = useSWR(
    market ? ["futures-history", marketId, historyHours, historyRange ?? ""] : null,
    async () => {
      const res = await fetchFuturesHistory(
        marketId, historyHours, undefined, undefined, undefined,
        historyRange ? { range: historyRange } : undefined,
      );
      if (isMalformedHistoryPayload(res)) {
        throw { status: 502, message: "Probability history returned an unreadable response." };
      }
      return res;
    },
    // #7545 — hold the previous rung's chart on screen while the next one loads.
    // Without this the card unmounts on every chip tap, which takes the CHIPS
    // down with it: the reader's own tap removes the control they just used, and
    // a wide "All" fetch (1.18 MB on /futures/1) leaves them looking at an empty
    // slot for the whole request. Keyed by hours, so the return trip to an
    // already-loaded rung is served from cache with no flash at all.
    { keepPreviousData: true, revalidateOnFocus: false, revalidateOnReconnect: false }
  );

  const historyMalformed =
    historyData !== undefined && isMalformedHistoryPayload(historyData);

  // #7547 — WHICH rung the history on screen was fetched for. The chip above
  // lights at the tap, but `keepPreviousData` keeps drawing the last rung that
  // arrived until the new one does — on /futures/199045 a week of prices sat
  // under a lit "All" for the whole >6 s request, unlabelled. SWR reports
  // `isLoading` only while the CURRENT key has no data of its own, and `error`
  // for the current key; data that is neither is the current rung's, so that
  // is the only moment this record moves. A late answer for a rung the reader
  // has already left fills its own cache key and never reaches this line.
  const shownHistory = useRef<{ marketId: number; range: FuturesRangeKey } | null>(null);
  // The history of the range this page opened on, for the biggest move above the
  // standings: a tap on another range changes the chart, not who moved most.
  const openedHistory = useRef<{ marketId: number; range: FuturesRangeKey; body: FuturesHistoryResponse } | null>(null);
  if (historyData && !historyMalformed && !historyLoading && !historyError) {
    shownHistory.current = { marketId, range: effectiveRange };
    if (openedHistory.current?.marketId !== marketId || openedHistory.current.range === effectiveRange) {
      openedHistory.current = { marketId, range: effectiveRange, body: historyData };
    }
  }
  // A body kept from another market is never drawn under this one's title.
  const historyIsForeign = shownHistory.current != null && shownHistory.current.marketId !== marketId;
  // Loading first: SWR keeps the last `error` while a retry is in flight, and
  // a reader who just tapped "Try again" is waiting, not failed.
  const heldRangeState: "loading" | "failed" | null = historyLoading
    ? "loading"
    : historyError ? "failed" : null;
  const heldRangeNote = shownHistory.current && !historyIsForeign && heldRangeState
    ? futuresRangeHeldNote(effectiveRange, shownHistory.current.range, heldRangeState, market?.created_at)
    : null;

  // #883 — the first reader stops getting the cold chart. A thin first answer
  // that says the venue's history is on its way (`venue_history.fill`) is
  // re-asked on a bounded schedule (lib/futuresHistoryFill.ts) until an answer
  // says anything else. Bound to the rung on screen: a range tap, a new market
  // or unmount aborts the in-flight read and cancels the next one, so a late
  // answer can never land under another rung's chips.
  useFuturesHistoryFillRetry({
    inFlight: !historyLoading && !historyError && !historyMalformed && historyFillPending(historyData),
    rungKey: `${marketId}:${historyHours}:${historyRange ?? ""}`,
    refetch: (signal) => fetchFuturesHistory(
      marketId, historyHours, undefined, undefined, undefined,
      { fresh: true, signal, ...(historyRange ? { range: historyRange } : {}) },
    ),
    apply: (body) => refreshHistory(body, { revalidate: false }),
  });

  // L2-175 Item 3a: a UFC/boxing fight belongs to its CARD. Fetch the card concept
  // (combat only) so the breadcrumb can name it ("← UFC Fight Night · Aug 2") and we
  // can rail the card's OTHER fights — the hierarchy the URL pair implies but never
  // expressed. Combat-scoped so non-combat futures pay no extra request.
  const cardConceptKey = market
    ? market.event_concept_key || marketEventKey(market)
    : null;
  const isCombatCard = !!cardConceptKey && /^event:(ufc|boxing|mma):/i.test(cardConceptKey);
  const { data: cardConcept } = useSWR(
    isCombatCard ? ["event-concept-card", cardConceptKey] : null,
    () => fetchEventConcept(cardConceptKey as string),
    { revalidateOnFocus: false },
  );
  // The card's other fights (exclude props and THIS fight); each links to its page.
  const siblingFights = (cardConcept?.children || []).filter(
    (c) => c.kind !== "prop" && typeof c.market_id === "number" && c.market_id !== marketId,
  );

  // Track futures detail view once data loads
  const hasTrackedFutures = useRef(false);
  const hasTrackedSharedOpen = useRef(false);
  useEffect(() => {
    if (market && !hasTrackedFutures.current) {
      hasTrackedFutures.current = true;
      track('futures_detail_view', {
        market_id: marketId,
        category: market.display_category || market.category || 'unknown',
        source_count: market.source_count ?? 1,
      });
    }
  }, [market, marketId, track]);

  useEffect(() => {
    if (market && isSharedLink && !hasTrackedSharedOpen.current) {
      hasTrackedSharedOpen.current = true;
      track("shared_link_open", {
        content_type: "futures",
        item_id: marketId,
        source: sharedSource,
        medium: sharedMedium,
        campaign: sharedCampaign,
      });
    }
  }, [isSharedLink, market, marketId, sharedCampaign, sharedMedium, sharedSource, track]);

  // Related events (upcoming/recent games featuring contender teams)
  const { data: relatedEventsData } = useSWR(
    market ? ["futures-related-events", marketId] : null,
    () => fetchRelatedEvents(marketId),
    { revalidateOnFocus: false }
  );

  // Tournament progression (cross-stage table)
  const { data: progressionData } = useSWR(
    market ? ["futures-progression", marketId] : null,
    () => fetchProgression(marketId, 40),
    { revalidateOnFocus: false, refreshInterval: 120_000 }
  );
  const progressionStages = Array.isArray(progressionData?.stages)
    ? progressionData.stages
    : [];
  const hasProgression = progressionStages.length >= 2;

  // Market group (cross-source comparison + threshold variants)
  const { data: groupData } = useSWR(
    market?.group_id ? ["futures-group", market.group_id] : null,
    () => fetchFuturesGroup(market!.group_id!),
    { revalidateOnFocus: false }
  );
  const groupMarkets = Array.isArray(groupData?.markets) ? groupData.markets : [];
  const thresholdGroups = groupData?.threshold_groups ?? {};
  const thresholdEntries = market?.ladder_treatment_refused
    ? []
    : Object.entries(thresholdGroups).filter(([, outcomes]) => outcomes.length >= 2);
  // #8167 — one decision for the whole set: a card's heading can depend on what
  // its SIBLINGS are called, so the headings are computed together and consumed
  // positionally beside the same array.
  const thresholdLadderHeadings = thresholdLadderTitles(
    thresholdEntries.map(([stem, outcomes]) => ({
      stem,
      outcomeNames: outcomes.map((o) => o.name),
    })),
    groupData?.group_title,
    market?.name,
  );

  // Q478 — dispatch on the SHAPE FIELD (`market_type`, #194), the one value every
  // surface is supposed to key off (lib/marketShape.ts). Until now the detail page
  // never read it: the ladder could only be reached through the backend's
  // `threshold_groups`, whose threshold parser is numeric-only, so a date ladder
  // ("Before April" … "Before 2027") rendered as a ranked leaderboard with rank
  // badges and "BA"/"BJ" initial avatars. `resolveShape` prefers the stored field
  // and keeps its structural fallback for the rows the #194 backfill hasn't reached.
  const marketShape = market
    ? resolveShape({
        market_type: market.market_type,
        outcomeNames: (market.outcomes ?? []).map((o) => o.name),
        groupId: market.group_id,
        groupSize: groupMarkets.length || undefined,
      })
    : null;
  // `threshold_groups` still owns the CROSS-MARKET ladder (many markets, one
  // question) — this covers the other half: one market whose own outcomes are the
  // rungs. Only one of the two ever draws, so the page can't print the ladder twice.
  //
  // Q481 (CERT-605) — A SETTLED MARKET NEVER LADDERS. Two measured reasons, and the
  // second is why "just add Won/Lost chrome to the rungs" is not the fix:
  //
  //  1. The ladder cannot show a RESULT. `QuantityRung` carries no winner state, so
  //     a resolved market drew four percentage bars under a "Final Results" heading
  //     while suppressing the one render that says `Won`/`Lost`/`Settled`. That is
  //     the `settled means settled` ruling broken on 278,151 markets — 96.6% of all
  //     `quantity` rows (resolved 278,151 vs open 9,678, production 2026-08-31).
  //  2. The ladder cannot ORDER a settled market either. Its rung order comes from
  //     ascending price, and settlement collapses price: of 1,500 settled quantity
  //     markets carrying a true winner, 1,260 (84%) hold two or fewer distinct
  //     probabilities and 60 hold exactly one. With every rung at 0% or 100% the
  //     order falls through to the stable-sort tiebreak — serve order — which for
  //     109349 is `2027, October, April, July`, i.e. the backwards timeline this
  //     queue exists to fix, now wearing a ladder's clothes. `opening_probability`
  //     is not a rescue: only 891 of those 1,500 (59.4%) have it on every row.
  //
  // #2437 AMENDS the sentence below: a resolved market now ladders when it can
  // do so honestly (cumulative + a stated winner + all-date rungs — see the memo
  // below). Everything else still takes the graded table, exactly as it did
  // before Q478. This costs the ship NOTHING it ever measured:
  // `census_quantity_ladder_q478.py` counts
  // `WHERE m.market_type = 'quantity' AND m.status = 'open'`, so the whole
  // 2,882 -> 9,491 win is open markets and every one of them still ladders.
  // Laddering settled markets was unmeasured scope, not a claim.
  // (#2437 is the follow-up that sentence filed; the memo below is its answer.)
  // #2437 — the settled half of the own-outcome ladder. Q481's gate returned []
  // for every resolved market because a settled ladder could neither grade nor
  // order itself. Both halves have since landed elsewhere: #4568's chronological
  // tiebreak orders date rungs from their labels (settlement-proof), and
  // `outcomeRowVerdict` is the one settled-state decision the table already
  // speaks. So a resolved market ladders exactly when it CAN do so honestly —
  // cumulative, at least one stated winner, every rung a parseable date — and
  // `buildSettledOutcomeLadderRungs` returns null (this memo: []) for every
  // rung set it cannot order, which keeps the graded table. A null there is a
  // refusal, never a fallback to serve order.
  const ownLadderRungs = useMemo(() => {
    if (marketShape !== SHAPE_QUANTITY) return [];
    if (market?.ladder_treatment_refused) return [];
    if (thresholdEntries.length > 0) return [];
    const outcomes = market?.outcomes ?? [];
    if (outcomes.length < 2) return [];
    if (market?.status === "resolved") {
      return (
        buildSettledOutcomeLadderRungs(
          outcomes.map((o) => ({
            id: o.id,
            name: o.name,
            probability: o.probability,
            verdict: outcomeRowVerdict(o, true),
          })),
          ladderOrderFor(market?.mutually_exclusive),
        ) ?? []
      );
    }
    return buildOutcomeLadderRungs(
      outcomes.map((o) => ({ id: o.id, name: o.name, probability: o.probability })),
      ladderOrderFor(market?.mutually_exclusive),
    );
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [
    marketShape,
    market?.ladder_treatment_refused,
    thresholdEntries.length,
    market?.outcomes,
    market?.mutually_exclusive,
    market?.status,
  ]);
  const hasOwnLadder = ownLadderRungs.length > 0;
  // D102 / #4568 — the same partition the ranked table below uses, on the rungs.
  // `buildOutcomeLadderRungs` already sorts a null probability to the end of a
  // cumulative ladder (POSITIVE_INFINITY), so this folds a block that was
  // already contiguous at the foot rather than reordering anything.
  const { listed: pricedRungs, folded: numberlessRungs } = useMemo(
    () => partitionOutcomesByPrice(ownLadderRungs),
    [ownLadderRungs],
  );
  // Progression-ordered markets (e.g., playoff rounds)
  const progressionMarkets = groupMarkets
    .filter((m) => m.group_position !== null && m.group_position !== undefined)
    .sort((a, b) => (a.group_position ?? 0) - (b.group_position ?? 0));
  const hasGroupProgression = progressionMarkets.length >= 2;
  // #10243 — on a verified page each row prints the detail's own number for its
  // outcome id (the table's), never the route's source value beside it.
  const relatedEvents = relatedEventsOnDetailScale(
    market,
    Array.isArray(relatedEventsData?.events) ? relatedEventsData.events : [],
  );

  // Sort outcomes. UX-P230: the comparators live in futuresDetailDisplay so all
  // six field×direction combinations can be exercised, not just the page default.
  // UX-P232 (CERT-598): the settled flag goes with them. On a resolved market the
  // hero features the GRADED WINNER (`pickHeroOutcome` below), whose frozen last
  // price is routinely not the highest on the board — so without this the section
  // headed "Final Results" led with a loser. `market.status`, never `is_winner`
  // alone: a stray flag must not make a live market claim a result.
  // #9574 — tied rungs keep the ladder's order. Cumulative markets only
  // (`ladderOrderFor`): a disjoint set has no nesting to break a tie with.
  const tieRanks = useMemo(
    () =>
      market?.outcomes && ladderOrderFor(market.mutually_exclusive) === "cumulative"
        ? ladderInclusionRanks(market.outcomes)
        : null,
    [market?.outcomes, market?.mutually_exclusive],
  );
  // …and so do their rank badges (see `tieGroupRanks`).
  const tieBadgeRanks = useMemo(
    () => tieGroupRanks(market?.outcomes ?? [], tieRanks),
    [market?.outcomes, tieRanks],
  );
  const normalizedOutcomes = useMemo(() => {
    if (!market?.outcomes) return [];
    if (market.status === "open" && market.mutually_exclusive === true) {
      return market.outcomes.map((outcome) => {
        if (
          outcome.is_out !== true &&
          !openFieldLegIsOut({ status: market.status, market_type: market.market_type }, outcome)
        ) {
          return outcome;
        }
        return {
          ...outcome,
          is_out: true,
          probability: null,
          opening_probability: null,
          probability_change_24h: null,
        };
      });
    }
    return market.outcomes;
  }, [market?.outcomes, market?.status, market?.market_type, market?.mutually_exclusive]);

  // #15366: "Last move" is offered only when some row in the table can print one,
  // shown or behind "Show more". If a refresh takes the last move away while the
  // reader is sorting by it, the table falls back to probability.
  const canSortByMove = normalizedOutcomes.some((o) =>
    outcomeRowPrintsMove(o, market?.status === "resolved"),
  );
  const moveSortGone = sortField === "change" && !canSortByMove;
  const activeSortField: SortField = moveSortGone ? "probability" : sortField;
  const activeSortDirection: SortDirection = moveSortGone ? "desc" : sortDirection;

  const sortedOutcomes = useMemo(() => {
    if (normalizedOutcomes.length === 0) return [];
    const resolved = market?.status === "resolved";
    if (
      !userChoseSort &&
      !resolved &&
      activeSortField === "probability" &&
      activeSortDirection === "desc" &&
      numericalScaleOrderIndices(normalizedOutcomes, { marketType: market?.market_type }) !== null
    ) {
      return orderByNumericalScale(normalizedOutcomes, { marketType: market?.market_type });
    }
    return sortFuturesOutcomes(
      normalizedOutcomes,
      activeSortField,
      activeSortDirection,
      resolved,
      tieRanks,
    );
  }, [normalizedOutcomes, market?.status, market?.market_type, tieRanks, activeSortField, activeSortDirection, userChoseSort]);

  // #2831: a two-outcome market prints both sides of one question, so the pair is
  // decided ONCE — here, over `market.outcomes` — and looked up per row by id.
  //
  // Derived from the UNSORTED market set on purpose. The rows below are sortable,
  // and a rule anchored on display order would print 93/7 by probability and 8/92
  // by name for the same market. `renderedOutcomeRowPercents` picks the favourite
  // whatever position it arrives in, and the id lookup means re-ordering the rows
  // cannot re-assign a number to a different outcome.
  //
  // Both price columns get it: the current pair and the OPENING pair are each two
  // sides of one question, exactly as `EventCard` treats its `opened` pair.
  const renderedById = useMemo(() => {
    const outs = market?.outcomes ?? [];
    const current = renderedOutcomeRowPercents(outs.map((o) => o.probability));
    // #8313: a side-swapped opening is withheld from the pair, not paired with its sibling.
    const opening = renderedOutcomeRowPercents(outs.map((o) => readableOpeningProbability(o)));
    return new Map(
      outs.map((o, i) => [o.id, { current: o.rendered_percent ?? current[i] ?? null, opening: opening[i] ?? null }]),
    );
  }, [market?.outcomes]);

  // #14071: a ladder on this page prints the number the page has for the answer, not
  // a second rounding of its price. A rung that states a result keeps its result, and
  // a rung of another market, which has no number here, still rounds its own price.
  const withPagePercent = (rung: QuantityRung): QuantityRung =>
    rung.verdict ? rung : { ...rung, renderedPercent: renderedById.get(rung.key as number)?.current };

  // #8892 — on a live game container the server names the match-winner leg,
  // and that leg leads: the hero, its movement and the row badge follow it.
  // Null on every other board, which keeps the price rule below untouched.
  const leadOutcome = useMemo(
    () => servedLeadOutcome(normalizedOutcomes, market?.lead_outcome_id, market?.status),
    [normalizedOutcomes, market?.lead_outcome_id, market?.status],
  );

  // The week's games, the ones that decide most on this board first, each side
  // with the number its row prints. A duel's two numbers belong to its one
  // contest (#2553), so its games are not worth more or less: they stay as served.
  const gamesThisWeek =
    marketShape === SHAPE_DUEL
      ? { events: relatedEvents, ranked: false }
      : gamesOnThisBoard(
          relatedEvents,
          normalizedOutcomes.map(({ id, probability }) => ({
            id, probability, rendered: renderedById.get(id)?.current,
          })),
        );

  // The leader is the outcome with highest probability (independent of sort),
  // unless the server named a lead leg (#8892).
  const leader = useMemo(() => {
    if (leadOutcome) return leadOutcome;
    const eligible = market?.status === "resolved" ? normalizedOutcomes : normalizedOutcomes.filter(hasCurrentPrice);
    return [...eligible].sort(
      (a, b) => (b.probability ?? 0) - (a.probability ?? 0)
    )[0] ?? null;
  }, [normalizedOutcomes, market?.status, leadOutcome]);

  useFuturesDetailStream({
    marketId, market, history: historyData, historyHours, historyRange,
    setMarket: next => refreshMarket(next, { revalidate: false }),
    setHistory: next =>
      isMalformedHistoryPayload(next)
        ? Promise.resolve(undefined)
        : refreshHistory(next, { revalidate: false }),
    representation: VERIFIED_TITLE,
  });
  const historyLabel = verifiedHistoryLabel(market, historyData?.history_basis);
  const historyOutcomes =
    !historyMalformed && Array.isArray(historyData?.outcomes)
      ? historyData.outcomes
      : [];

  // L2-156 Item 2 — the chart is never an empty "select outcomes below" state.
  // Default to the top 2-3 outcomes; on a settled market default to the WINNER
  // (is_winner, which may not be the highest current probability) + runner-up.
  // Only seed ids that actually have history rows, so the chart renders on first
  // paint rather than filtering down to nothing. Seeds once per market.
  // #10453 — an open market with NO current price seeds nothing and stays
  // unseeded, so prices that arrive later still seed the normal defaults. A
  // reader's own checkbox ends seeding for good (`toggleOutcomeSelection`), so a
  // late price never overwrites a deliberate choice.
  const didInitSelection = useRef(false);
  useEffect(() => {
    if (didInitSelection.current) return;
    if (!market?.outcomes || market.outcomes.length === 0) return;

    // #7439 — the seed rule moved into `pickChartSeedOutcomes` so it could be
    // asserted directly; while it was inline the only available test was a
    // source grep, which cannot tell a correct filter from an inverted one.
    // Behaviour on settled markets is unchanged (L2-156 Item 2); on a LIVE,
    // non-mutually-exclusive field it no longer seeds a row already graded won,
    // which is what drew a flat 100% line across an open market's trend.
    const priceSeeds: FuturesOutcome[] = pickChartSeedOutcomes(
      market.outcomes,
      market.status === "resolved",
      market.mutually_exclusive,
    );

    // Prefer ids that have history rows. If history hasn't loaded yet, fall back to
    // the computed seed — the effect re-runs when historyOutcomes arrives.
    const historyIds = new Set(historyOutcomes.map((o) => o.outcome_id));
    // #8892 — a container's chart draws the line its hero leads with (see helper).
    const seeds = chartSeedsWithLead(priceSeeds, leadOutcome, historyIds);
    let seedIds = seeds.map((o) => o.id);
    if (historyIds.size > 0) {
      const withHistory = seedIds.filter((id) => historyIds.has(id));
      if (withHistory.length > 0) seedIds = withHistory;
    }

    if (seedIds.length > 0) {
      didInitSelection.current = true;
      setSelectedOutcomes(new Set(seedIds));
    }
  }, [market?.outcomes, market?.status, market?.mutually_exclusive, historyOutcomes, leadOutcome]);

  // #883: the clarification that EXPLAINS the blend line's movement (#871-style,
  // deterministic from opening vs current — no per-source detail, blend-only).
  // Pure logic in lib/futuresDetailDisplay.ts (unit-tested).
  //
  // #8016 — ITS SUBJECT COMES FROM THE CHART, NOT FROM THE LEG LIST. `leader` is
  // the highest-probability row of the WHOLE field, and the chart deliberately
  // does not draw all of it (#7439 drops graded rows from a live non-mutex
  // board), so the caption could name a leg with no line: /futures/109257
  // captioned "Lionel Messi up 81.0 pts from opening." under a legend reading
  // Burnham · Putin · bin Salman. The subject is now the leading DRAWN line, and
  // there is deliberately no fallback to `leader` — a chart drawing nothing gets
  // no sentence (notice 34). `leader` itself is untouched: the hero's movement
  // pill asks a different question and keeps its own answer.
  //
  // #10453 — `chartHistory` is the history the chart is actually offered: with
  // nothing selected, an open market offers only rows priced now, so the
  // chart's five-line fallback cannot draw withheld rows as the leaders. On the
  // same market the caption's subject must be priced too — a withheld row has
  // no current number to say "up N pts" about.
  const { listed: pricedOutcomes, folded: unpricedOutcomes } = useMemo(
    () =>
      partitionOutcomesByPrice(
        sortedOutcomes,
        // #698: a settled row whose result is unknown is listed too — it keeps
        // its name and "Result unknown" in the table, never a closed fold.
        (outcome) =>
          outcome.is_out === true ||
          currentOutcomeBound(outcome, market?.status === "resolved") !== null ||
          outcomeRowVerdict(outcome, market?.status === "resolved") !== null ||
          isResultUnknown(outcome, market?.status === "resolved"),
      ),
    [sortedOutcomes, market?.status],
  );

  // #883 Step F5 (Decide 47: E): resolve body kind, 3-leader cohort, retained
  // per-identity colors, and end labels for the journey under ?atlas=1.
  const atlasBodyKind = useMemo(
    () =>
      market
        ? resolveAtlasBodyKind({
            marketShape,
            outcomeCount: market.outcomes?.length ?? 0,
            mutuallyExclusive: market.mutually_exclusive,
            hasThresholdGroups: thresholdEntries.length > 0,
          })
        : null,
    [market, marketShape, thresholdEntries.length],
  );
  const atlasOwnsOutcomes = atlasEnabled && (
    atlasBodyKind === "one-leg" || atlasBodyKind === "duel" ||
    atlasBodyKind === "field" || atlasBodyKind === "qualifier"
  );

  const toFoldedOutcomeItem = (outcome: FuturesOutcome) => ({
    key: outcome.id,
    name: outcome.name,
    history: !atlasOwnsOutcomes && historyOutcomes.some((entry) => entry.outcome_id === outcome.id)
      ? {
          selected: selectedOutcomes.has(outcome.id),
          toggle: () => toggleOutcomeSelection(outcome.id),
        }
      : undefined,
  });
  const foldedOutcomes = unpricedOutcomes.map(toFoldedOutcomeItem);
  // #15378 Fault 3: when an open field has options still in play with no recent
  // probability alongside settled-out options, lead with "No recent probability",
  // list the options still in play by name, and fold the out options as "<N> are out".
  const openFieldNoLivePrices =
    market?.status !== "resolved" &&
    unpricedOutcomes.length > 0 &&
    pricedOutcomes.length > 0 &&
    pricedOutcomes.every((outcome) => outcome.is_out === true);
  const foldedOutOutcomes = openFieldNoLivePrices
    ? pricedOutcomes.map(toFoldedOutcomeItem)
    : [];
  // Who moved most, for the strip above the standings. Lines are matched to rows by
  // outcome id, so another market's history, kept until this one's loads, names nobody.
  const openedHistoryBody = openedHistory.current?.body;
  const biggestMoves = useMemo(
    () =>
      market
        ? pickBiggestMoves({ market, outcomes: normalizedOutcomes, history: openedHistoryBody, now: Date.now() })
        : null,
    [market, normalizedOutcomes, openedHistoryBody],
  );
  const atlasSelectableOutcomes = market?.status === "resolved" ? sortedOutcomes : pricedOutcomes;
  const atlasSelectedOutcome = atlasSelectableOutcomes.find((outcome) => outcome.id === atlasSelectedOutcomeId) ?? null;

  const atlasActiveSubjectOutcome = useMemo(() => {
    if (!market?.outcomes) return null;
    const resolved = market.status === "resolved";
    const champ = gradedWinner(
      market.outcomes,
      leader,
      market.status,
      market.market_type,
      market.mutually_exclusive,
    );
    const singleLost =
      resolved &&
      champ === null &&
      market.outcomes.length === 1 &&
      outcomeRowVerdict(market.outcomes[0], true) === "lost"
        ? market.outcomes[0]
        : null;
    const hero =
      leadOutcome ??
      pickHeroOutcome(market.outcomes, leader, resolved, market.mutually_exclusive);
    return atlasSelectedOutcome ?? champ ?? singleLost ?? hero;
  }, [market, leader, leadOutcome, atlasSelectedOutcome]);

  const atlasChartCohort = useMemo(() => {
    // #15378 Fault 4: with no option still in play priced, the only rows left are
    // out. They have no line, and the chart card says there is no recent probability.
    if (
      !atlasEnabled ||
      openFieldNoLivePrices ||
      (atlasBodyKind !== "field" && atlasBodyKind !== "qualifier")
    ) {
      return [];
    }
    const chartOutcomes = pricedOutcomes.filter(
      (outcome) => currentOutcomeBound(outcome, market?.status === "resolved") === null,
    );
    return buildAtlasFieldCohort(chartOutcomes, atlasSelectedOutcomeId, 3);
  }, [atlasEnabled, openFieldNoLivePrices, atlasBodyKind, pricedOutcomes, atlasSelectedOutcomeId, market?.status]);

  const atlasColorSlotsRef = useRef<Record<string, number>>({});
  const atlasOutcomeColors = useMemo(() => {
    if (!atlasEnabled || (atlasBodyKind !== "field" && atlasBodyKind !== "qualifier")) {
      return undefined;
    }
    const cohortIds = atlasChartCohort.map((o) => String(o.id));
    const slots = retainContenderColors(atlasColorSlotsRef.current, cohortIds, 3);
    atlasColorSlotsRef.current = slots;
    const colorMap = new Map<number, string>();
    for (const outcome of atlasChartCohort) {
      const slot = slots[String(outcome.id)] ?? 0;
      colorMap.set(outcome.id, SERIES_COLORS[slot % SERIES_COLORS.length]);
    }
    return colorMap;
  }, [atlasEnabled, atlasBodyKind, atlasChartCohort]);

  const effectiveSelectedOutcomes = useMemo(() => {
    if (!atlasEnabled) return selectedOutcomes;
    if (atlasBodyKind === "field" || atlasBodyKind === "qualifier") {
      return new Set(atlasChartCohort.map((o) => o.id));
    }
    if (atlasBodyKind === "duel" || atlasBodyKind === "one-leg") {
      return atlasActiveSubjectOutcome
        ? new Set([atlasActiveSubjectOutcome.id])
        : selectedOutcomes;
    }
    return selectedOutcomes;
  }, [
    atlasEnabled,
    atlasBodyKind,
    atlasChartCohort,
    atlasActiveSubjectOutcome,
    selectedOutcomes,
  ]);

  const atlasOutcomeEndLabels = useMemo(() => {
    if (!atlasEnabled || !market?.outcomes) return undefined;
    const resolved = market.status === "resolved";
    const map = new Map<number, string>();
    for (const outcome of market.outcomes) {
      const verdict = outcomeRowVerdict(outcome, resolved);
      if (verdict === "won") {
        map.set(outcome.id, ATLAS_STATE_COPY.wonWithCheck);
      } else if (verdict === "lost") {
        map.set(outcome.id, ATLAS_STATE_COPY.lostWithCross);
      } else if (!resolved && hasCurrentPrice(outcome) && outcome.probability != null) {
        const rendered = renderedById.get(outcome.id)?.current;
        map.set(
          outcome.id,
          formatProbabilityPercent(outcome.probability, {
            rendered: rendered ?? undefined,
          }),
        );
      }
    }
    return map;
  }, [atlasEnabled, market?.outcomes, market?.status, renderedById]);

  const pricedIds = useMemo(
    () =>
      market?.status === "resolved"
        ? null
        : new Set((market?.outcomes ?? []).filter(hasCurrentPrice).map((o) => o.id)),
    [market?.outcomes, market?.status],
  );
  const chartHistory = useMemo(
    () => chartHistoryForSelection(historyOutcomes, effectiveSelectedOutcomes, pricedIds),
    [historyOutcomes, effectiveSelectedOutcomes, pricedIds],
  );
  const drawnChartOutcomes = useMemo(
    () => visibleChartOutcomes(chartHistory, effectiveSelectedOutcomes),
    [chartHistory, effectiveSelectedOutcomes],
  );
  const captionSubject = useMemo(() => {
    const drawnIds = new Set(drawnChartOutcomes.map((o) => o.outcome_id));
    const candidates = (market?.outcomes ?? []).filter(
      (o) => pricedIds === null || pricedIds.has(o.id),
    );
    return pickCaptionSubject(candidates, drawnIds);
  }, [drawnChartOutcomes, market?.outcomes, pricedIds]);
  const unpricedLineNote = useMemo(
    () =>
      pricedIds === null
        ? null
        : currentUnavailableNote(
            drawnChartOutcomes
              .filter((o) => !pricedIds.has(o.outcome_id))
              .map((o) => withoutBoardNamePrefix(o.name, market?.name)),
          ),
    [drawnChartOutcomes, pricedIds, market?.name],
  );

  // #10266: the chart colours each team from its place in the market's own
  // outcome order, which a range tap does not refetch (the history response's
  // order and membership change with `hours=`), so a team keeps its colour on
  // 1W, 1M and All.
  const chartSeriesOrder = useMemo(
    () => (market?.outcomes ?? []).map((o) => ({ id: o.id, name: o.name })),
    [market?.outcomes],
  );

  // #883 — the caption describes the drawn line over the range on screen and
  // dates where that move starts (`rangeMovementCaption`). It replaced an
  // undated "up N pts from opening" that compared two numbers the chart does
  // not draw, and contradicted the chart on 7 of 18 audited pages.
  const movementExplanation = useMemo(
    () => rangeMovementCaption(captionSubject, drawnChartOutcomes, market?.name),
    [captionSubject, drawnChartOutcomes, market?.name]
  );

  // #8135 — when did this BOARD last print a number? The cadence promise below
  // is a claim about the market, not about whichever lines the reader has left
  // selected, so it reads every outcome the page holds. That is also the
  // conservative side: the more outcomes counted, the newer this instant, and a
  // promise is only withdrawn once nothing on the board has moved.
  //
  // The chart computes its own freshness over the DRAWN outcomes (#2961) and the
  // two are meant to differ: a board can still be printing numbers while the one
  // line on screen is behind. Same filter on both, so neither counts a priceless
  // row as an observation.
  const boardLastObservationMs = useMemo(
    () =>
      newestInstant(
        historyOutcomes.flatMap((o) =>
          o.history
            .filter((p) => p.probability !== null)
            .map((p) => p.timestamp),
        ),
      ),
    [historyOutcomes]
  );

  // Limit displayed outcomes unless "show all" is enabled
  const displayedOutcomes = showAllOutcomes
    ? pricedOutcomes
    : pricedOutcomes.slice(0, 25);

  const toggleSort = (field: SortField) => {
    setUserChoseSort(true);
    if (activeSortField === field) {
      setSortField(field);
      setSortDirection(activeSortDirection === "asc" ? "desc" : "asc");
    } else {
      setSortField(field);
      setSortDirection(field === "name" ? "asc" : "desc");
    }
  };

  const toggleOutcomeSelection = (outcomeId: number) => {
    // #10453 — the reader has chosen; no later seed may replace their choice.
    didInitSelection.current = true;
    setSelectedOutcomes((prev) => {
      const next = new Set(prev);
      if (next.has(outcomeId)) {
        next.delete(outcomeId);
      } else {
        next.add(outcomeId);
      }
      return next;
    });
  };

  const backLink = (
    <div className="flex items-center gap-2">
      {/* #1763 decision 1: the /futures index is retired, so this pointed at a
          redirect and the label became a lie — "Back to Futures" landing on
          Discover. The staged brief called the index orphaned with ZERO inbound
          links; this is the one, and it lives on the very page the retirement
          keeps alive. When decision 3 rebuilds a real /futures landing, this is
          the link that should point back at it. */}
      {/* #10265: a reader who tapped in from one of our pages (a live game's
          Bigger Picture card, a team page, a hub) goes back to that exact
          entry and their place on it; everyone else still lands on Discover.
          One control for the loading, error and loaded views. */}
      <FuturesBackControl />
    </div>
  );

  if (marketLoading) {
    // #883 L2-49: skeleton mirrors the blend-only anatomy (title → big number →
    // chart → movement → related), not a spinner void, so the layout doesn't
    // jump when data lands.
    return (
      <div className="space-y-6" aria-busy="true" aria-label="Loading market">
        {backLink}
        {isValidId && <ReminderStoryAnswerCard pathname={`/futures/${marketId}`} />}
        <div className="animate-pulse space-y-6">
          {/* Hero: category + title + big number */}
          <div className="space-y-4">
            <div className="h-3 w-24 rounded bg-surface-elevated" />
            <div className="h-6 w-3/4 rounded bg-surface-elevated" />
            <div className="h-14 w-40 rounded bg-surface-elevated" />
          </div>
          {/* Chart card + movement line */}
          <div className="bg-surface-card rounded-card shadow-card p-6 space-y-4">
            <div className="h-5 w-40 rounded bg-surface-elevated" />
            <div className="h-40 w-full rounded bg-surface-elevated" />
            <div className="h-3 w-56 rounded bg-surface-elevated" />
          </div>
          {/* Related / outcomes cards */}
          {[0, 1].map((i) => (
            <div key={i} className="bg-surface-card rounded-card shadow-card p-6 space-y-3">
              <div className="h-5 w-36 rounded bg-surface-elevated" />
              <div className="h-4 w-full rounded bg-surface-elevated" />
              <div className="h-4 w-5/6 rounded bg-surface-elevated" />
            </div>
          ))}
        </div>
      </div>
    );
  }

  if (
    !isValidId ||
    !market ||
    typeof market.name !== "string" ||
    !Array.isArray(market.outcomes)
  ) {
    const failure = resolveFuturesLoadError(isValidId, marketError);
    return (
      <div className="space-y-6" data-testid="futures-error-state">
        {backLink}
        <ErrorMessage
          title={failure.title}
          message={failure.message}
          tone={failure.tone}
          onRetry={failure.retryable ? () => refreshMarket() : undefined}
        />
        <div className="flex flex-wrap items-center gap-3">
          <Link
            href="/search"
            className="inline-flex min-h-[44px] items-center rounded-full border border-surface-border bg-surface-card px-4 text-sm font-medium text-text-primary hover:bg-surface-elevated transition-colors"
            data-testid="futures-error-search-link"
          >
            Search games &amp; markets
          </Link>
        </div>
      </div>
    );
  }

  const isResolved = market.status === "resolved";
  // #1541 — the provider stopped offering it. NOT `isResolved`: nothing proved
  // the competition finished, so no "Final Results", no settled hero. It only
  // stands down the furniture that reads as a live market below.
  const isWithdrawn = market.status === "withdrawn";
  // The Probability Trend card draws only a body it can name for THIS market.
  const trendCardShown = !!historyData && !historyMalformed && historyOutcomes.length > 0 && !historyIsForeign;
  // #7545's empty state, for the current rung's empty answer — or, #7547, for a
  // held empty rung while the picked one loads, so tapping "Try a longer range"
  // no longer removes the card (and its chips) for the length of the request.
  // #13916: a market with no options has nothing to chart, so it draws no chart card.
  const hasNoOptions = market.outcomes.length === 0;
  const trendEmptyShown = !hasNoOptions && historyOutcomes.length === 0 && !historyIsForeign && !historyMalformed
    && (heldRangeNote != null || (!historyLoading && !historyError));
  const historyTimedOut = (historyError as { status?: number } | undefined)?.status === 504;
  // #8135 / #10074: the Probability Trend card's ONE cadence sentence. Printed by the
  // range controls on a sparse board; the chart's empty state is told it is already
  // on screen so "Final — probabilities no longer update" does not appear twice.
  const trendCadenceNote = historyData?.sparse
    ? priceCadenceNote(isResolved, {
        dormant: isCadenceDormant(boardLastObservationMs),
      })
    : null;
  // #7060 — the banner is gated on settlement EVIDENCE (`status`), never on a
  // scheduled date having gone by. See `lib/settlementBanner.ts`.
  const settlementBanner = settlementBannerText(market);
  // #3358: whether the "Last move" column is worth any width is a decision about the
  // WHOLE table, so it is made here and passed down, never re-derived per row. On
  // this issue's own market and on `/futures/202` every row prints `–`, and that dead
  // 80px column is most of why the name column had 26px to print a name in.
  const showLastMove = displayedOutcomes.some((o) =>
    outcomeRowPrintsMove(o, isResolved),
  );
  // #4483: whether the rows draw an entity picture is also a whole-table decision,
  // and it reuses the `marketShape` already resolved above rather than resolving a
  // second time — two calls are two chances to disagree.
  //
  // This is the OTHER half of the Q478 comment up there. Q478 routed a date/threshold
  // ladder away from the ranked table so it would stop drawing "BA"/"BJ" avatars —
  // but Q481 then ruled that a SETTLED quantity market never ladders, so it falls
  // back to this very table and draws them again. That is exactly how #4483's
  // specimen (a resolved `quantity` market) ends up with four identical `A5` chips:
  // the avatar was fixed on the ladder path and left standing on the fallback path.
  //
  // #6632: the names are the THIRD input, and deliberately the same whole set
  // `marketShape` was resolved from above — `market.outcomes`, not
  // `displayedOutcomes`. The "show more" toggle must not be able to change what the
  // board IS, and #4416's rule is all-or-nothing over the shipped set.
  const showEntityImage = outcomeRowShowsEntityImage(
    market.llm_sport_category,
    marketShape,
    (market.outcomes ?? []).map((o) => o.name),
  );
  // UX-P233 (board item 11): "as of Aug 28" when the prices are older than a day,
  // null when they are current. One line for the whole board — see the render.
  //
  // #7785 — THE FLOOR OVER THE ROWS THIS PAGE DRAWS, NOT THE LEADER'S STAMP.
  //
  // This read `asOfLabel(leader?.last_updated)`, and `leader` is the
  // HIGHEST-PROBABILITY outcome. #6018 rejected exactly that rule for the search
  // card in as many words — "taking the newest would let one refreshed favourite
  // vouch for four stale rungs" — and shipped `renderedPricesAsOf`, which every
  // other surface (card, My Stuff, the iOS twin) has read since. The one surface
  // that puts the most rows under a single label kept the ceiling.
  //
  // Because the leader is also the most-polled row, the failure is SILENCE
  // rather than a visibly wrong date: `asOfLabel` returns null and the header
  // says nothing. Production, 2026-09-21 at 390px: `/futures/12046267` (the WNBA
  // title board) drew Minnesota's 46% written that morning above Phoenix,
  // Toronto and Los Angeles at 0% last written 2026-09-19, under a bare "All
  // Outcomes". `/futures/275` (Pro Baseball Champion) is the same shape. Across
  // the served payloads of the 199 busiest open tier-1/2 boards, the leader rule
  // labels 37 and the floor labels 41.
  //
  // WHICH ROWS. The claim is "nothing you can see here is older than this", so
  // the scope is what the branch below actually renders:
  //
  //   - the ranked table draws `displayedOutcomes` — the 25-cap matters. On the
  //     391 open tier-1–3 boards with more than 25 priced rows the two scopes
  //     print a different date on 17, and on 7 of those the wider scope would
  //     date the header from rows BELOW the cap that the reader cannot see,
  //     which is #6018's own named mirror-image lie.
  //   - the ladder draws every priced rung: `QuantityGroup` is neither `compact`
  //     nor given `maxRungs` here, and `buildOutcomeLadderRungs` is a 1:1 map
  //     over `market.outcomes` that filters nothing, so `pricedRungs` and
  //     `pricedOutcomes` are the same membership under the same
  //     `probability == null` predicate.
  //
  // `renderedPricesAsOf` (not a second opinion written here) also carries #6803:
  // a rung showing no number has no age this sentence is about, and 0 IS a price
  // and keeps its vote. Open fields can also list settled rows. Their verdicts
  // do not date the live prices in that table (#14730).
  const asOfRows = hasOwnLadder
    ? pricedOutcomes
    : displayedOutcomes.filter((outcome) =>
      outcome.is_out !== true && outcomeRowVerdict(outcome, isResolved) === null,
    );
  const marketAsOf = asOfLabel(renderedPricesAsOf({ outcomes: asOfRows }));
  // #883 L2-49: on a resolved market the hero features the actual WINNER (which
  // may differ from the highest-probability outcome), labeled as final — not a
  // live probability. Falls back to the leader if no winner is flagged yet.
  //
  // #6301 — RENAMED from `resolvedWinner`, which is what this variable was called
  // while it held a rider who lost. It is the FEATURED row on a settled market and
  // the fallback means it is frequently not a winner at all; the old name read as
  // a guarantee the value never made, and every misuse below started by trusting it.
  const resolvedFeatured = isResolved ? pickHeroOutcome(market.outcomes, leader, true) : null;
  // #7439 — on a LIVE, non-mutually-exclusive field the hero features the live
  // leader, not a row already graded won (which sits at 1.0 and wins the sort
  // forever). `mutually_exclusive` is passed through rather than read inside the
  // helper because the mutex half of that population must NOT move — see the
  // fork documented on `pickHeroOutcome`. `resolvedFeatured` above passes a
  // literal `true` and is unaffected.
  // #8892 — a named lead leg outranks `pickLiveLeader`: a game container is
  // `mutually_exclusive: false`, so without this the hero kept its O/U leg.
  const heroOutcome =
    leadOutcome ??
    pickHeroOutcome(market.outcomes, leader, isResolved, market.mutually_exclusive);
  // #6301 — the GRADE, asked for BY NAME through the one helper that owns the test.
  // `gradedWinner` returns the featured row only when `is_winner === true`, and null
  // on every settled field that never graded one. `layout.tsx` adopted it under #6079
  // and this page did not, which is the whole of why the unfurl title was right about
  // the Vuelta while the page it links to was wrong.
  // #7906 — `market_type` is passed so a board that graded MANY winners (72 of the
  // 163 golfers on this page's own specimen made the cut) crowns none of them,
  // while a cumulative ladder — the one shape whose plural grades are the design —
  // still names its rung. See the helper's block comment.
  const gradedChampion = gradedWinner(
    market.outcomes,
    leader,
    market.status,
    market.market_type,
    market.mutually_exclusive,
  );
  // #6301 — A SETTLED FIELD WITH NO WINNER NAMES NOBODY.
  //
  // `pickHeroOutcome` answers "which row does this surface feature", and on a
  // resolved market with nothing graded it answers with the price leader. That
  // is the right answer to its question (#6079 settled this: the subject and
  // the verdict are two questions) and it is the wrong thing to print in 24px
  // above a table whose first row says that rider LOST.
  //
  // Production, `/futures/58675941` — *Vuelta a Espana 2026: Winner*:
  //
  //     Tadej Pogacar   RESOLVED
  //     Final Results
  //      1  Tadej Pogacar   Lost   0%   Settled
  //
  // All 30 outcomes carry `is_winner:false` and `probability:0.0`; the only
  // thing that singled him out is `rank: 1`, a stale PRE-RACE rank frozen from
  // when he was the favourite. Enric Mas Nicolau won that race, and we crown him
  // correctly on our Kalshi copy of the same question.
  //
  // The chip was already honest — it reads grey "Resolved", not "Won", because
  // `resolvedWon` has always been gated on the grade. The NAME beside it was
  // not, and a name in the hero position IS the crowning.
  //
  // 🔴 NOT a blanket suppression on settled markets, and the difference is the
  // whole fix: this declines only when the grade is ABSENT. A field with a real
  // champion still names them. `all_losers`' own producer comment says it means
  // "the winning outcome isn't in our DB" — a statement of absence, which this
  // page was reading as an answer (#4923: no verdict beats a wrong one).
  //
  // Declined SILENTLY (notice 34): `FuturesHero` already guards its name on
  // `outcomeName &&`, so withholding it leaves the title and the grey chip and
  // no hole. The "Final Results" table below is honest and carries the page.
  const heroNamesNobody = isResolved && gradedChampion === null;
  // #698 — how much of this settled board has no result to state. `all` puts
  // "Result unknown" beside the RESOLVED chip and in the chart caption; `some`
  // keeps every definite row and says so in the caption. A field whose rows all
  // definitely LOST is not unknown (an independent field may have no winner).
  const resultCertainty = boardResultCertainty(market.outcomes, isResolved);
  // #12656 — a void is the venue's word about the whole market, so every row has it.
  const marketVoided = isResolved && market.outcomes.length > 0 && market.outcomes.every(isVoided);
  // #883 Step F1: on a settled one-leg market where the single supplied side
  // explicitly lost (`outcomeRowVerdict === "lost"`), lead with "✗ Lost" and that
  // side's name under `?atlas=1`. Multi-outcome fields with no graded winner keep
  // `heroNamesNobody` (#6301).
  const settledSingleLostOutcome =
    isResolved &&
    gradedChampion === null &&
    market.outcomes.length === 1 &&
    outcomeRowVerdict(market.outcomes[0], true) === "lost"
      ? market.outcomes[0]
      : null;
  const atlasSubjectOutcome =
    atlasSelectedOutcome ?? gradedChampion ?? settledSingleLostOutcome ?? heroOutcome;
  const atlasOpeningProbability = atlasSubjectOutcome
    ? readableOpeningProbability(atlasSubjectOutcome)
    : null;
  const atlasRenderedOpening = atlasSubjectOutcome
    ? renderedById.get(atlasSubjectOutcome.id)?.opening ?? null
    : null;
  const atlasScheduledResolutionLabel = formatAtlasScheduledResolutionPT(
    market.resolution_date,
  );
  const atlasScheduledResolution =
    !isResolved &&
    !isWithdrawn &&
    formatResolvesLabel(market.resolution_date) &&
    atlasScheduledResolutionLabel
      ? `Scheduled resolution ${atlasScheduledResolutionLabel}`
      : undefined;
  const atlasLastObservedAt =
    atlasSubjectOutcome?.observed_at || market.prices_updated_at || null;
  const atlasLastObserved = !isResolved
    ? formatAtlasTimestampPT(atlasLastObservedAt)
    : null;
  const heroContributorList = heroNamesNobody
    ? undefined
    : heroContributorLabels(market, heroOutcome);
  // L2-161 Hero C: the hero outcome's own 7-day curve, drawn as ambient texture
  // behind the numeral. Empty ⇒ the hero falls back to a plain numeral.
  // #10224 — the ambient curve is the requested source's history, so it draws
  // behind a verified numeral only when that numeral IS the source's own value.
  const ambientPoints = heroValueIsSourceOwn(market, heroOutcome)
    ? buildAmbientPoints(historyOutcomes, heroOutcome?.id ?? null)
    : [];

  // lane1-Q479 (defect 13). Counted off `market.outcomes`, not `outcome_count`:
  // the note is a claim about the rows the reader can actually see and add up,
  // and those two numbers are not the same field.
  // CERT-609: `source` is load-bearing, not decoration. Polymarket's parser turns
  // an ABSENT `negRisk` key into `false`, so only Kalshi's `false` is affirmative.
  const independenceNote = independentOutcomesNote(
    market.mutually_exclusive,
    market.outcomes?.length ?? 0,
    isResolved,
    market.source
  );

  // #6989 — every row in the ranked table below is numberless, so the table's
  // furniture is making claims about numbers that are not on screen. ONE call
  // decides all three suppressions and the sentence, so a future edit cannot
  // teach the chips and the caption two different answers to the same question.
  // The disclosure also serves as the empty state when it holds the whole field.
  const noPricesNote = noPricedOutcomesNote(pricedOutcomes.length, market.outcomes.length);
  const suppressAllOutcomesFurniture = Boolean(noPricesNote) || openFieldNoLivePrices;
  const atlasListedOutcomes = atlasOwnsOutcomes && !isResolved ? pricedOutcomes : market.outcomes;

  // L2-65 Item 1b / B7 L2-91: link UP to the richer event-concept surface. Prefer
  // the server-derived key (covers UFC/boxing/F1/golf-majors/tennis/awards and never
  // dead-links); fall back to the client resolver for older payloads. When there's
  // no specific concept but the competition has a hub (/hub/mma, /hub/golf, …), link
  // that instead. Where neither exists, no link — honest.
  const conceptKey = market.event_concept_key || marketEventKey(market);
  const conceptLabel = conceptDisplayLabel(conceptKey, market.name);
  // L2-175 Item 3a: a named card breadcrumb ("← UFC Fight Night · Aug 2") when the
  // combat card concept resolved — beats the generic "the full fight card".
  const cardDate = cardConcept?.event?.start_date ? new Date(cardConcept.event.start_date) : null;
  const cardDateLabel =
    cardDate && !Number.isNaN(cardDate.getTime())
      ? cardDate.toLocaleDateString("en-US", { month: "short", day: "numeric" })
      : null;
  const cardName = cardConcept?.event?.name || null;
  const hubSlug = !conceptKey ? market.hub_slug || null : null;
  const hubLinkLabel = hubLabel(hubSlug);
  // L2-94: fallbacks below the hub — a themed-category market (politics/economics/
  // weather/entertainment) up-links to its section page; a hub-less sport futures
  // market (soccer, …) up-links to its sport page. First of concept/hub/category/
  // sport that resolves wins; no link where none does (honest).
  const categorySlug = !conceptKey && !hubSlug ? market.category_page || null : null;
  const categoryLinkLabel = categoryPageLabel(categorySlug);
  const sportPageKey =
    !conceptKey && !hubSlug && !categorySlug ? market.sport_page_key || null : null;
  const sportLinkLabel = sportPageKey ? market.sport_name || null : null;

  return (
    <div className="space-y-6">
      {/* Navigation */}
      {backLink}

      <ReminderStoryAnswerCard pathname={`/futures/${marketId}`} />

      {isSharedLink && (
        <div className="rounded-card border border-accent-brand/20 bg-accent-brand/5 px-4 py-3 flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
          <div>
            <p className="text-sm font-semibold text-text-primary">Shared from Discover</p>
            <p className="text-xs text-text-secondary">Explore the rest of today&apos;s probability stories.</p>
          </div>
          <Link
            href="/discover"
            className="inline-flex items-center justify-center rounded-lg bg-accent-brand px-3 py-2 text-sm font-semibold text-white hover:opacity-90 transition-opacity"
          >
            Open Discover
          </Link>
        </div>
      )}

      {/* Settled market banner — #7060/#7058. The decision and the words live in
          `lib/settlementBanner.ts`: this page is a client component, so that is
          the only place a guard test can reach them. A `resolution_date` is a
          SCHEDULE and never reaches this render. */}
      {settlementBanner && (
        // #1541 — primary text on the warning tint. `text-amber-400` measured
        // ~1.43:1 on production at 390px; the sentence is the whole message.
        <div className="bg-accent-warning/10 border border-accent-warning/30 rounded-lg px-4 py-3 text-sm text-text-primary">
          {settlementBanner}
        </div>
      )}

      {/* #14658: a single-date container_member links directly back to its ladder. */}
      <ParentLadderNotice parentLadder={market.parent_ladder} />

      {/* Probability Hero — design spec FD-1 (resolved-aware, #883 L2-49) */}
      <FuturesHero
        name={editionTitle(market.name, market.edition_year)}
        probability={heroNamesNobody ? null : heroOutcome?.probability ?? null}
        // #8482 — the hero is the same outcome as one of the rows below, so it
        // prints that row's decided integer, not a second rounding of its own.
        rendered={heroOutcome ? renderedById.get(heroOutcome.id)?.current ?? null : null}
        // #6301 — the number travels with the name, and this half is DEFENSIVE
        // rather than a visible repair. Measured before writing it: every `pct`
        // site in `FuturesHero` is gated on `!resolved` (the 64px numeral, the
        // Yes/No bar) or on `resolvedWon` (the "Markets gave this just X%" note),
        // and `heroNamesNobody` implies `resolved && !resolvedWon` — so on today's
        // component this ternary changes no pixel and no test can kill it. It is
        // stated as an equivalent mutant in the PR rather than counted as a guard.
        //
        // It is kept because the coupling is the thing that stops a REOPENING: the
        // settled hero is one design change away from carrying a numeral again, and
        // `/futures/60010606` (Vuelta Stage 3, void at the venue, 184 legs, 0
        // winners) serves its rank-1 loser at `probability: 0.35` — not the 0.0 the
        // all-losers fields serve. The day that branch prints a number, it would
        // print "35%" under no name at all.
        outcomeName={
          (heroNamesNobody && !(atlasEnabled && settledSingleLostOutcome)) || !heroOutcome
            ? undefined
            : boardOutcomeLabel(
                (settledSingleLostOutcome ?? heroOutcome).name,
                market.name,
              )
        }
        movement={!isResolved && leader?.probability_change_24h != null ? leader.probability_change_24h * 100 : null}
        // UX-P233 (board item 11): the pill used to render a bare "↓ 71.5 pts"
        // with no window at all, directly above a caption reading "Amazon up 13.5
        // pts from opening" — two true numbers about one outcome, reading as a
        // contradiction. It now says which window it covers. NOT "24h": see
        // `movementWindowLabel` for why the payload disproves that word.
        movementLabel={movementWindowLabel(leader?.last_updated)}
        sourceCount={market.source_count ?? undefined}
        // #10224 — on a verified title page, the shown outcome's own contributors
        // (never the market's union; bookmakers stay provenance). Undefined in
        // source mode or on an unlabellable value ⇒ the footer above, unchanged.
        sourceLabels={heroContributorList}
        // UX-P054 (#1719) — the third copy of the "Resolves <date>" rule, and the
        // one the authority guard could not see: it named this line as its blind
        // spot because it sits outside `components/` and `lib/`.
        //
        // The year was already right here. What was missing is the authority's
        // past-date rule, so an unresolved market whose scheduled date had gone
        // would assert "Resolves Dec 19, 2025". `resolution_date` is the SCHEDULED
        // resolution, never an observed one, so the page must neither state it as
        // upcoming nor infer settlement from it — it says nothing.
        //
        // REACHABILITY IS UNPROVEN, DELIBERATELY NOT OVERCLAIMED: 8,609 open
        // markets carry a passed date (UX-P053), but 0 were reachable via
        // /api/futures/browse (200 sampled) or /api/events/search (10 queries).
        // This lands for the mechanism — one formatter, no third copy — not on a
        // prevalence claim.
        resolveDate={isResolved || isWithdrawn ? undefined : formatResolvesLabel(market.resolution_date) || undefined}
        categoryEmoji={getCategoryEmoji(market.llm_sport_category)}
        // #8290 — a null `sport_name` used to hand the raw key to the eyebrow,
        // which printed `TABLE_TENNIS`. The key goes through the category map.
        categoryLabel={market.sport_name || categoryKeyLabel(market.llm_sport_category)}
        isMultiOutcome={(market.outcome_count ?? 0) > 2}
        sparklinePoints={ambientPoints}
        resolved={isResolved}
        resolvedWon={gradedChampion !== null}
        resolvedLost={settledSingleLostOutcome !== null}
        resultUnknown={resultCertainty === "all"}
        voided={marketVoided}
        atlas={atlasEnabled}
        showMissingProbability={!hasNoOptions && !openFieldNoLivePrices && (pricedOutcomes.length > 0 || foldedOutcomes.length === 0)}
        openingProbability={atlasOpeningProbability}
        renderedOpening={atlasRenderedOpening}
        scheduledResolutionLabel={atlasScheduledResolution}
        lastObservedLabel={atlasLastObserved}
        onOpenDetails={atlasEnabled ? () => setDetailsSheetOpen(true) : undefined}
      />

      {!isResolved && market.lone_quote_withheld_outcome_id != null && (
        <p className="text-sm text-text-secondary" data-testid="futures-lone-quote-withheld">
          {ATLAS_STATE_COPY.noRecentPrice}
        </p>
      )}

      {market.settlement_note && !atlasEnabled && (
        <button
          type="button"
          onClick={() => setDetailsSheetOpen(true)}
          className="self-start text-sm font-medium text-accent-brand underline underline-offset-2"
        >
          {isResolved ? "Where this result comes from" : "Where this number comes from"}
        </button>
      )}

      {(atlasEnabled || market.settlement_note) && (
        <AtlasDetailsSheet
          open={detailsSheetOpen}
          onClose={() => setDetailsSheetOpen(false)}
          subjectName={
            atlasSubjectOutcome
              ? boardOutcomeLabel(atlasSubjectOutcome.name, market.name)
              : formatAtlasMarketHeading(editionTitle(market.name, market.edition_year))
          }
          marketTitle={
            formatAtlasMarketHeading(editionTitle(market.name, market.edition_year)) ||
            editionTitle(market.name, market.edition_year)
          }
          isSettled={isResolved}
          settledResult={
            gradedChampion !== null
              ? "won"
              : settledSingleLostOutcome !== null
                ? "lost"
                : null
          }
          openingProbability={atlasOpeningProbability}
          renderedOpening={atlasRenderedOpening}
          lastProbability={atlasSubjectOutcome?.probability ?? null}
          renderedLast={
            atlasSubjectOutcome
              ? renderedById.get(atlasSubjectOutcome.id)?.current ?? null
              : null
          }
          lastObservedAt={atlasLastObservedAt}
          resolutionDate={market.resolution_date}
          source={market.source}
          sourceCount={market.source_count ?? null}
          sourceLabels={heroContributorList}
          externalId={market.external_id}
          rulesText={market.settlement_note ?? market.description}
        />
      )}

      {market.outcome_prices_are_independent && (
        <p className="text-sm text-text-secondary">Each row is its own market.</p>
      )}

      {pairedMetricSet && (
        <section data-testid="futures-paired-award-category-section">
          <AwardCategoryPairedCard
            set={pairedMetricSet}
            surface="category"
            defaultExpanded
            currentMarketId={market.id}
          />
        </section>
      )}

      {/* L2-65 / B7 L2-91: breadcrumb UP into the richer event-concept surface
          (leaderboard, race chart, matchups), or the competition hub when there's no
          specific concept. */}
      {conceptKey && cardName ? (
        // L2-175 Item 3a: the named card breadcrumb — a fight belongs to its card.
        <Link
          href={eventPath(conceptKey)}
          className="inline-flex items-center gap-1 text-sm font-medium text-accent-brand hover:underline"
        >
          <span aria-hidden="true">←</span>
          {cardName}
          {cardDateLabel ? ` · ${cardDateLabel}` : ""}
        </Link>
      ) : conceptKey && conceptLabel ? (
        <Link
          href={eventPath(conceptKey)}
          className="inline-flex items-center gap-1 text-sm font-medium text-accent-brand hover:underline"
        >
          Part of: {conceptLabel}
          <span aria-hidden="true">→</span>
        </Link>
      ) : hubSlug && hubLinkLabel ? (
        <Link
          href={hubPath(hubSlug)}
          className="inline-flex items-center gap-1 text-sm font-medium text-accent-brand hover:underline"
        >
          Part of: {hubLinkLabel}
          <span aria-hidden="true">→</span>
        </Link>
      ) : categorySlug && categoryLinkLabel ? (
        <Link
          href={categoryPagePath(categorySlug)}
          className="inline-flex items-center gap-1 text-sm font-medium text-accent-brand hover:underline"
        >
          All {categoryLinkLabel}
          <span aria-hidden="true">→</span>
        </Link>
      ) : sportPageKey && sportLinkLabel ? (
        <Link
          href={sportPagePath(sportPageKey)}
          className="inline-flex items-center gap-1 text-sm font-medium text-accent-brand hover:underline"
        >
          All {sportLinkLabel}
          <span aria-hidden="true">→</span>
        </Link>
      ) : null}

      {/* L2-175 Item 3a: the card's OTHER fights — the sibling rail the card concept
          already carries. Each links to its own fight page (data exists; give the
          hierarchy a home). */}
      {siblingFights.length > 0 && (
        <div>
          <div className="text-xs font-semibold uppercase tracking-wide text-text-muted mb-2">
            Also on this card
          </div>
          <div className="flex gap-2 overflow-x-auto pb-1 -mx-1 px-1">
            {siblingFights.map((f) => (
              <Link
                key={f.market_id}
                href={`/futures/${f.market_id}`}
                className="flex-shrink-0 rounded-lg border border-surface-border bg-surface-card px-3 py-2 text-sm text-text-primary hover:shadow-card-hover transition-shadow"
              >
                {f.market_name || f.name || "Fight"}
              </Link>
            ))}
          </div>
        </div>
      )}

      {/* Context line (auto-upgrades when #870 ships) */}
      {market.hook_description && (
        <p className="text-[13px] leading-relaxed text-text-secondary mb-4 max-w-2xl">{market.hook_description}</p>
      )}

      {/* UX-P234 (board item 15): the pin. This used to be a bare word inside a
          container whose own comment read "Legacy hero kept for share/pin actions"
          — scaffolding that shipped. It is now the SAME affordance the Discover
          feed and the card surfaces use (`components/PinButton`), so a pin looks
          like a pin wherever a reader meets one. That comment is retired with the
          thing it described; there is no legacy hero here, only the pin. */}
      <div className="flex flex-wrap items-start gap-3 mb-4">
        <PinButton
          pinned={marketIsPinned}
          onToggle={() => togglePin(marketId)}
          atMax={isMaxReached}
          noun="market"
          variant="labelled"
        />
        {(() => {
          const marketTitle = editionTitle(market.name, market.edition_year);
          const sharePick = pickMarketShareOutcome(market.outcomes, heroOutcome);
          const shareOutcome = sharePick.outcome;
          const shareRenderedPct = shareOutcome ? renderedById.get(shareOutcome.id)?.current ?? null : null;
          return (
            <PageShareControl
              path={`/futures/${market.id}`}
              contentType="futures"
              itemId={market.id}
              title={marketTitle}
              shareSentence={buildMarketShareSentence({
                name: marketTitle,
                leaderName: shareOutcome ? boardOutcomeLabel(shareOutcome.name, market.name) : null,
                percent: !isResolved && shareOutcome
                  ? resolveOpenMarketSharePercent(shareOutcome.probability, shareRenderedPct)
                  : null,
                resolved: isResolved,
                winner: gradedChampion ? boardOutcomeLabel(gradedChampion.name, market.name) : null,
                isBinaryYesNo: sharePick.isBinaryYesNo,
              })}
              sourceSection="futures_page"
            />
          );
        })()}
      </div>

      {/* #883 blend-only: cross-source CombinedMarketCard removed — one blended
          number, not a source-by-source comparison table. */}

      {/* Blended probability trend line — directly under the hero (anatomy:
          title → blend line → why it moved → related markets). Single leader
          line by default, fixed 0–100 axis, no smoothing. */}
      {/* #7547: only when there is no held chart. A failed rung over a chart
          that did arrive says so inside that card, next to its chips. */}
      {/* #14341: hold the Probability Trend card slot while initial /history
          loads so the settled chart does not shift outcomes & related-by-tag down. */}
      {historyLoading && !historyError && !trendCardShown && !trendEmptyShown && !hasNoOptions && (
        <div
          data-testid="futures-trend-loading"
          aria-busy="true"
          className="bg-surface-card rounded-card shadow-card p-6 min-h-[387px]"
        >
          <h2 className="text-title-3 font-semibold text-text-primary flex items-center gap-2 mb-4">
            <span>📈</span>
            Probability Trend
          </h2>
          <div className="h-[290px] w-full animate-pulse rounded-lg bg-surface-elevated" />
        </div>
      )}
      {((historyError && !historyTimedOut) || historyMalformed) && !historyLoading && !trendCardShown && !trendEmptyShown && !hasNoOptions && (() => {
        const histDesc = historyError
          ? describeLoadFailure(
              historyError as { status?: number; message?: string } | null | undefined,
              "probability history",
            )
          : null;
        if (histDesc && !histDesc.retryable) {
          return (
            <div
              data-testid="futures-history-error"
              className="bg-surface-card rounded-card shadow-card p-6"
            >
              <h2 className="text-title-3 font-semibold text-text-primary flex items-center gap-2 mb-4">
                <span>📈</span>
                Probability Trend
              </h2>
              <div role="status" className="text-sm text-text-secondary space-y-1">
                <p className="font-medium text-text-primary">{histDesc.title}</p>
                <p className="text-xs text-text-muted">{histDesc.message}</p>
                <Link
                  href="/discover"
                  className="mt-2 inline-flex min-h-[44px] items-center text-xs font-medium text-accent-brand hover:underline"
                >
                  Browse Discover
                </Link>
              </div>
            </div>
          );
        }
        return (
          <div
            data-testid="futures-history-error"
            className="bg-surface-card rounded-card shadow-card p-6"
          >
            <h2 className="text-title-3 font-semibold text-text-primary flex items-center gap-2 mb-4">
              <span>📈</span>
              Probability Trend
            </h2>
            <FailedReadNotice
              compact
              message={
                (historyError as { status?: number } | undefined)?.status === 429
                  ? "Rate limit exceeded while loading probability history."
                  : "Couldn't load probability history."
              }
              onRetry={() => void refreshHistory()}
            />
          </div>
        );
      })()}
      {historyData && trendCardShown && (
        <div
          className="bg-surface-card rounded-card shadow-card p-6"
          {...historyRangeDataAttributes(historyData)}
          data-range-picked={effectiveRange}
          data-range-shown={shownHistory.current?.range ?? effectiveRange}
          aria-busy={heldRangeNote != null && heldRangeState === "loading"}
        >
          {/* The title row holds only what never changes while the reader is on
              the page (title, history basis, the Over Time / By Stage toggle).
              The chips and their notes sit full width beneath it: inside the
              row, a note appearing or clearing re-ran the row's width split,
              so the title and toggle rewrapped and the chart jumped ~30 px
              each way on every range tap (#7547, shopper 390px readback). */}
          <div className="mb-4">
            <div className="flex items-center justify-between">
              <div>
                <h2 className="text-title-3 font-semibold text-text-primary flex items-center gap-2">
                  <span>📈</span>
                  Probability Trend
                </h2>
                {/* The label follows the history this response actually drew. */}
                {historyLabel && (
                  <p data-testid="futures-trend-history-basis" className="text-[12px] text-text-muted mt-1">
                    {historyLabel}
                  </p>
                )}
              </div>
              {/* Tab toggle: Over Time / By Stage */}
              {hasProgression && (
                <div className="flex bg-white/5 rounded-lg p-0.5 gap-0.5">
                  <button
                    onClick={() => setTrendView("evolution")}
                    className={`px-3 py-1 text-xs font-medium rounded-md transition-colors ${
                      trendView === "evolution"
                        ? "bg-white/10 text-text-primary"
                        : "text-text-secondary hover:text-text-primary"
                    }`}
                  >
                    Over Time
                  </button>
                  <button
                    onClick={() => setTrendView("progression")}
                    className={`px-3 py-1 text-xs font-medium rounded-md transition-colors ${
                      trendView === "progression"
                        ? "bg-white/10 text-text-primary"
                        : "text-text-secondary hover:text-text-primary"
                    }`}
                  >
                    By Stage
                  </button>
                </div>
              )}
            </div>
            {/* #7545 — the rung the reader is on, and one line reconciling it
                with what came back. This replaces two captions that could only
                describe a window the reader never chose ("Extended to 30 days
                for more data"): the chip now says what was asked for, and
                `rangeCoverageNote` says what arrived when they differ. */}
            <FuturesTrendRangeControls
              className="mt-2"
              range={effectiveRange}
              onSelect={selectRange}
              requestedHours={historyHours}
              /* #683: when the drawn span began at an archive interval,
                 `actual_hours` no longer says what is on screen, so the
                 sparse-data note would understate it. A full read that began
                 at `hours` keeps the note: that widening is still real. */
              actualHours={archiveWidenedRange(historyData) ? undefined : historyData.actual_hours}
              /* #7547: the held chart names its own rung until the picked one
                 arrives; a failed request offers the retry, never an empty state. */
              heldNote={heldRangeNote}
              onRetry={heldRangeState === "failed" ? () => { void refreshHistory(); } : undefined}
              /* #8135: `sparse` asks how MUCH history there is; `dormant` asks
                 whether any of it is recent. The specimen was sparse, open and
                 four weeks cold, so the old gate returned the live promise over
                 a chart captioned "Last number 29 days ago". */
              cadenceNote={trendCadenceNote}
            />
          </div>
          {trendView === "progression" && hasProgression && progressionData ? (
            <TournamentProgressionTable data={progressionData} />
          ) : chartHistory.length === 0 ? (
            // #10453 — an open market with no current price and nothing checked.
            // The chart would fall back to five withheld lines; it draws none,
            // and the reader can open the disclosure to choose a historical line.
            <p
              data-testid="futures-trend-no-current-prices"
              className="py-6 text-center text-[13px] text-text-secondary"
            >
              {pricedIds !== null && pricedIds.size > 0
                ? CHECK_AN_OUTCOME_CHART_NOTE
                : NO_CURRENT_PRICES_CHART_NOTE}
            </p>
          ) : (
            // #883 slice 2 (L2-47): the hero shows the SINGLE leader blend line for
            // ALL market sizes — including >10-outcome markets that previously
            // rendered the multi-line TournamentChart (a tangle of lines that
            // contradicts "one clean number + why it moved"). selectedOutcomes is
            // seeded to the leader; the full per-outcome breakdown lives in the
            // "All Outcomes" table down in the rail. Fixed 0-100% axis, no smoothing.
            // #4259: "fixed 0-100%" above was the bug for the FIELD case. This page
            // plots many-outcome markets (championship/award) whose leader sits in
            // single digits, so every line drew on the floor. `fieldCeiling` steps the
            // top down the #2451 ladder — zero stays the floor, the labels state the
            // top. A binary market, and a resolved one whose winner is at 100%, both
            // land back on the 1.0 rung untouched. See lib/chartCeiling.ts.
            // #7813: the ONE call site that passes a board name, for the same
            // reason the hero and the All Outcomes rows take one (#6765) — this
            // page's `<h1>` is the board's name, so a legend entry that repeats
            // it wraps to two lines to say `Set 1 Winner`. The chart's other
            // seven call sites pass nothing and are byte-identical; the rule is
            // a property of THIS page, not of the names.
            // #7547: a held rung stays drawn, dimmed, while the picked one loads.
            <div className={heldRangeNote != null && heldRangeState === "loading" ? "opacity-60 transition-opacity" : "transition-opacity"}>
              <FuturesChart
                historyData={chartHistory}
                selectedOutcomes={effectiveSelectedOutcomes}
                onToggleOutcome={atlasEnabled ? undefined : toggleOutcomeSelection}
                stepInterpolation={historyData.sparse}
                fixedYAxis
                fieldCeiling
                settled={isResolved}
                marketName={market?.name}
                cadenceNoteShown={trendCadenceNote != null}
                seriesOrder={chartSeriesOrder}
                historyWithheld={servedPartialHistory(historyData)}
                outcomeColors={atlasOutcomeColors}
                highlightedOutcomeId={
                  atlasEnabled &&
                  (atlasBodyKind === "field" || atlasBodyKind === "qualifier")
                    ? atlasSelectedOutcomeId
                    : undefined
                }
                atlas={atlasEnabled}
                atlasIncludesOpening={
                  (shownHistory.current?.range ?? effectiveRange) === "all" &&
                  !servedPartialHistory(historyData)
                }
                outcomeEndLabels={atlasOutcomeEndLabels}
              />
            </div>
          )}
          {/* The clarification: WHY the blend line moved (#871-style). Suppressed
              on resolved markets — the present-tense mover reads wrong once final
              (#883 L2-49); the resolved result is shown in the hero + outcomes. */}
          {movementExplanation && !isResolved && (
            <p data-testid="futures-trend-caption" className="text-[13px] leading-relaxed text-text-secondary mt-3">
              {movementExplanation}
            </p>
          )}
          {unpricedLineNote && !(trendView === "progression" && hasProgression && progressionData) && (
            <p
              data-testid="futures-trend-unpriced-line"
              className="text-[13px] leading-relaxed text-text-secondary mt-3"
            >
              {unpricedLineNote}
            </p>
          )}
          {isResolved && resolvedFeatured && (
            <p className="text-[13px] leading-relaxed text-text-secondary mt-3">
              {/* #6301 — the caption's own verdict comes from the grade, never from
                  the featured row. Unchanged in behaviour (it already tested
                  `is_winner`); it now asks the same helper as the hero above it so
                  the two can never drift into naming different champions. */}
              {/* #6765 — the market name is passed here for the same reason it is
                  passed to the hero three hundred lines up: this sentence sits on
                  the board whose `<h1>` already asked the question, so "Settled —
                  Korea Open: A vs B Set 1 O/U 9.5 won." is the title again plus
                  four words. The helper refuses every shape it cannot shorten, so
                  a normal champion's name reaches this sentence untouched. */}
              {/* #698 — and from the same effective verdicts as the rows: a board
                  with no stated result says so instead of a bare "Settled.". */}
              <span data-testid="futures-settled-caption">
                {marketVoided ? VOIDED_CHART_CAPTION : settledChartCaption(
                  resultCertainty,
                  gradedChampion ? boardOutcomeLabel(gradedChampion.name, market?.name) : null,
                )}
              </span>
            </p>
          )}
        </div>
      )}

      {/* Honest empty/sparse state: market loaded but no usable price history.
          Never render a broken/degenerate chart — say so plainly. (#883 L2-49) */}
      {/* #7545 — WHICH emptiness this is, and a way out of it. See
          FuturesTrendEmptyState: once the reader picks the window, an empty
          payload no longer means "this market has no history". */}
      {trendEmptyShown && (
        <FuturesTrendEmptyState
          range={effectiveRange}
          onSelect={selectRange}
          requestedHours={historyHours}
          actualHours={archiveWidenedRange(historyData) ? undefined : historyData?.actual_hours}
          createdAt={market?.created_at}
          historyWithheld={servedPartialHistory(historyData)}
          shownRange={shownHistory.current?.range}
          heldNote={heldRangeNote}
          onRetry={heldRangeState === "failed" ? () => { void refreshHistory(); } : undefined}
        />
      )}

      {/* Threshold ladder — one question, many rungs, heat-strip.
          QuantityGroup (Queue L2-118) replaced the old ThresholdGrid: a "≥ N"
          market is one continuous question, not N yes/no cards. */}
      {/* #7398 — the map key is a SCOPE KEY, and it used to be handed straight
          to `title`: `# OR BELOW` over the 20-rung Treasury board, `ABOVE #`
          over the Strait of Hormuz. `thresholdLadderTitle` refuses any scope
          key as a heading and prints the payload's own `group_title` only when
          it says something this page's `<h1>` does not. */}
      {/* #8019 — and when BOTH are refused the rungs name their own subject.
          This board draws one ladder per NFL team and every rung reads `≥ N`,
          so without the fourth argument the reader meets 32 unlabelled stacks,
          two of them identical. The outcome names are the only place the team
          survives. */}
      {/* #8167 — a SPREAD board writes the same fact without a colon ("Atlanta
          wins by over 2.5 runs"), so #8019's separator rule finds nothing and
          the two sides drew as identical unlabelled stacks. The headings are
          decided for the whole page at once because what distinguishes these
          cards is the words their siblings do NOT share — see
          `thresholdLadderTitles`. Each card is still decided on its own first. */}
      {atlasEnabled && (
        atlasOwnsOutcomes && openFieldNoLivePrices ? (
          <NoRecentProbabilityOutcomes
            outcomes={foldedOutcomes}
            outOutcomes={foldedOutOutcomes}
            hasListedOutcomes={false}
            testId="futures-more-outcomes"
            className="rounded-card border border-surface-border bg-surface-card p-6 shadow-card"
          />
        ) : (
        <>
        <FuturesShapeBody
          outcomes={atlasListedOutcomes}
          totalOutcomeCount={market.outcomes.length}
          sortedOutcomes={atlasOwnsOutcomes && !isResolved ? pricedOutcomes : sortedOutcomes}
          pricedOutcomes={pricedOutcomes}
          renderedById={renderedById}
          marketName={market.name}
          marketShape={marketShape}
          mutuallyExclusive={market.mutually_exclusive}
          isResolved={isResolved}
          sourceCount={market.source_count ?? null}
          hasThresholdGroups={thresholdEntries.length > 0}
          independenceNote={independenceNote}
          selectedOutcomeId={atlasSubjectOutcome?.id ?? null}
          outcomeColors={atlasOutcomeColors}
          onSelectOutcome={(outcomeId) => {
            setAtlasSelectedOutcomeId(outcomeId);
            didInitSelection.current = true;
            if (atlasBodyKind !== "field" && atlasBodyKind !== "qualifier") {
              setSelectedOutcomes(new Set([outcomeId]));
            }
          }}
          onOpenDetails={() => setDetailsSheetOpen(true)}
        />
        {atlasOwnsOutcomes && !isResolved && (
          <NoRecentProbabilityOutcomes
            outcomes={foldedOutcomes}
            hasListedOutcomes={pricedOutcomes.length > 0}
            testId="futures-more-outcomes"
            className="px-6"
          />
        )}
        </>
        )
      )}

      {thresholdEntries.map(([stem, outcomes], i) => {
        const rungs = buildThresholdRungs(outcomes).filter(hasCurrentPrice);
        if (rungs.length === 0) return null;
        return (
          <QuantityGroup
            key={stem}
            title={thresholdLadderHeadings[i]}
            rungs={rungs.map(withPagePercent)}
            atlas={atlasEnabled}
            onRungSelect={
              atlasEnabled
                ? (rung) => {
                    if (typeof rung.key === "number") {
                      setAtlasSelectedOutcomeId(rung.key);
                      didInitSelection.current = true;
                      setSelectedOutcomes(new Set([rung.key]));
                    }
                  }
                : undefined
            }
          />
        );
      })}

      {/* Q478 — the same ladder for a market whose OWN outcomes are the rungs.
          Rungs already carry their final position in `value`, so QuantityGroup's
          sort is a no-op over them rather than a second opinion. */}
      {/* Q481 — the title was not a ternary on `isResolved`, because `hasOwnLadder`
          was false for every resolved market and the "Final Results" arm was dead
          code. #2437 re-arms it: a settled date ladder ladders again, and its
          rungs state verdicts, so the heading says what the rows are. */}
      {/* D102 / #4568 — the SECOND renderer of this page's outcome set, and the
          one #4568's own specimens sit on. `108555` (Starlink) drew three bare
          `-` rungs at the foot of its ladder while `114175` drew five in the
          ranked table below; the two paths are chosen by market SHAPE, so a fix
          to either one alone leaves the issue live on half its evidence.
          `partitionOutcomesByPrice` is the same rule both call — notice 35's
          one-family rule, and ux/1316's lesson that a rule landing on one of two
          renderers is the defect, not the fix. */}
      {hasOwnLadder && (
        <>
          {pricedRungs.length > 0 && (
            /* #7785 — and the ladder carries the SAME freshness line as the
               ranked table. `marketAsOf` used to render only in the
               `!hasOwnLadder` branch below, so a quantity-shaped board had no
               as-of anywhere on the page: measured on the served payloads of
               the 199 busiest open tier-1/2 boards, 8 of the 59 ladder-shaped
               ones draw prices 2 to 159 days old with nothing saying so. (The
               oldest of those are ALSO drawing rungs whose dates have passed —
               a backend-owned defect, #7784, which this does not fix and does
               not hide.) `hint` is QuantityGroup's existing header slot and
               defaults to `undefined` on a non-interactive group, which this
               one is, so no other caller of the component changes. */
            <QuantityGroup
              title={isResolved ? "Final Results" : "All Outcomes"}
              rungs={pricedRungs.map(withPagePercent)}
              // #2437 — the freshness line is a claim about PRICES, and a settled
              // ladder prints results. The ranked table suppresses it on resolved
              // markets (`!isResolved`, below); the ladder does the same, now that
              // it can render a resolved market at all.
              hint={!isResolved ? marketAsOf ?? undefined : undefined}
              wideLabels={ladderNeedsWideLabels(pricedRungs)}
              atlas={atlasEnabled}
              onRungSelect={
                atlasEnabled
                  ? (rung) => {
                      if (typeof rung.key === "number") {
                        setAtlasSelectedOutcomeId(rung.key);
                        didInitSelection.current = true;
                        setSelectedOutcomes(new Set([rung.key]));
                      }
                    }
                  : undefined
              }
            />
          )}
          <NoRecentProbabilityOutcomes
            outcomes={numberlessRungs.map((rung) => ({ key: rung.key, name: rung.label }))}
            hasListedOutcomes={pricedRungs.length > 0}
            testId="futures-more-rungs"
            className="px-6"
            resolved={isResolved}
          />
        </>
      )}

      {/* Progression (e.g., playoff rounds ordered by stage) */}
      {hasGroupProgression && (
        <div className="bg-surface-card rounded-card shadow-card p-6">
          <h2 className="text-title-3 font-semibold text-text-primary mb-4 flex items-center gap-2">
            <span>🏅</span>
            Round by Round
          </h2>
          <ProgressionTable
            markets={progressionMarkets.map((m) => ({
              id: m.id,
              name: m.name,
              source: m.source,
              group_position: m.group_position,
              status: m.status,
              outcomes: m.outcomes.filter(hasCurrentPrice).map((o) => ({
                id: o.id,
                name: o.name,
                probability: o.probability,
                american_odds: o.american_odds,
                source: m.source,
                market_id: m.id,
              })),
            }))}
          />
        </div>
      )}

      {/* #883 blend-only: per-source SourceAggregationBlock removed — the blend
          is the product; source divergence is an upstream data-quality bug, not a
          surface to expose. Users see ONE clean number. */}

      {/* All Outcomes Table — suppressed when the quantity ladder above already
          rendered these same outcomes, and under ?atlas=1 when FuturesShapeBody
          (two-sided dial or named-leaders block + "N more" sheet) owns the body
          slot (#883 Step F5, Decide 47: E). */}
      {!hasOwnLadder && !atlasOwnsOutcomes && (
      <div
        data-testid={
          atlasEnabled && marketShape === SHAPE_QUANTITY && market?.ladder_treatment_refused
            ? "atlas-refused-ladder-list"
            : undefined
        }
        className="bg-surface-card rounded-card shadow-card p-6"
      >
        <div className="flex items-center justify-between mb-4">
          <h2 className="text-title-3 font-semibold text-text-primary flex items-center gap-2">
            <span>📊</span>
            {isResolved ? "Final Results" : "All Outcomes"}
            {/* UX-P233 (board item 11): ONE as-of for the whole table, so every
                number under it is interpretable without repeating a date on all
                eight rows. Absent entirely when the prices are genuinely fresh —
                a label on a current price is noise, not honesty. #7785: read
                from the OLDEST of the rows drawn below, not from the leader —
                see `marketAsOf`. */}
            {/* #6989: and absent when NO row prints a number. The date is read
                from the leader, and on an all-withheld market the leader is a
                withheld leg — so this was dating prices the reader cannot see. */}
            {!isResolved && marketAsOf && !suppressAllOutcomesFurniture && (
              <span
                data-testid="market-as-of"
                className="text-xs font-normal text-text-muted"
              >
                {marketAsOf}
              </span>
            )}
          </h2>
          {!openFieldNoLivePrices && pricedOutcomes.length > 25 && (
            <button
              onClick={() => setShowAllOutcomes(!showAllOutcomes)}
              className="text-sm text-text-secondary hover:text-text-primary transition-colors"
            >
              {showAllOutcomes
                ? "Show less"
                : `Show all ${pricedOutcomes.length}`}
            </button>
          )}
        </div>

        {/* lane1-Q479 (defect 13): a ranked list of rows each showing a percent is
            the geometry of a race, and a reader adds up a race. When the SOURCE has
            told us the set is NOT one — Kalshi's event `mutually_exclusive`, already
            on this payload and already read by the backend — the page has to say so,
            because on 109441 the honest answer to "why don't these eight add to 100?"
            is "they were never meant to".
            Only a positive denial prints: the column defaults to TRUE, so `true`
            and absent are both silence rather than the opposite claim.
            CERT-609: and only Kalshi's denial is positive. Polymarket's `neg_risk`
            parser turns an ABSENT `negRisk` key into `false`, so its `false` is
            absence wearing evidence's clothes — see `lib/outcomeExclusivity.ts`.
            Never a renormalisation — the source says independent, and dividing by
            the sibling sum would invent the exclusivity it denies. */}
        {independenceNote && (
          <p
            data-testid="independent-outcomes-note"
            className="text-sm text-text-secondary mb-4"
          >
            {independenceNote}
          </p>
        )}

        {/* #6989 — the honest line, printed once, in place of the sort chips.
            "No outcomes" is not what this says and not what is true: the rows
            exist and are one tap away below; it is their PRICES that are not
            here. */}
        {noPricesNote && foldedOutcomes.length === 0 && (
          <p
            data-testid="futures-no-priced-outcomes"
            className="text-sm text-text-secondary"
          >
            {noPricesNote}
          </p>
        )}

        <FuturesMoverSpotlight
          moves={biggestMoves}
          marketName={market.name}
          renderedPercent={(id) => renderedById.get(id)?.current ?? null}
        />

        {/* Sort controls — #6989: three chips that reorder an empty list are a
            control panel with nothing behind it. Suppressed, not disabled: a
            greyed chip still invites the tap. */}
        {!suppressAllOutcomesFurniture && (
        <div data-testid="futures-sort-controls" className="flex gap-2 mb-4 flex-wrap">
          <SortButton
            label="Probability"
            field="probability"
            currentField={activeSortField}
            direction={activeSortDirection}
            onClick={() => toggleSort("probability")}
          />
          {canSortByMove && (
            <SortButton
              // UX-P233: was "24h Change". It sorts `probability_change_24h`, which
              // CAL-P159 proved is a per-write delta that freezes — every row on
              // 109441 is dated 2026-08-28. A control that names a window the data
              // does not have is the same false claim as the badge beside it.
              label="Last move"
              field="change"
              currentField={activeSortField}
              direction={activeSortDirection}
              onClick={() => toggleSort("change")}
            />
          )}
          <SortButton
            label="Name"
            field="name"
            currentField={activeSortField}
            direction={activeSortDirection}
            onClick={() => toggleSort("name")}
          />
        </div>
        )}

        {/* Outcomes list */}
        {!openFieldNoLivePrices && (
        <>
        <div className="space-y-2">
          {displayedOutcomes.map((outcome, index) => (
            <OutcomeRow
              key={outcome.id}
              outcome={
                tieBadgeRanks.has(outcome)
                  ? { ...outcome, rank_change_24h: null }
                  : outcome
              }
              rank={tieBadgeRanks.get(outcome) ?? outcome.rank ?? index + 1}
              isLeader={outcome.id === leader?.id}
              isSelected={selectedOutcomes.has(outcome.id)}
              onToggleSelect={() => toggleOutcomeSelection(outcome.id)}
              hasHistory={historyOutcomes.some(
                (h) => h.outcome_id === outcome.id
              )}
              marketCategory={market?.llm_sport_category}
              marketName={market?.name}
              isResolved={isResolved}
              rendered={renderedById.get(outcome.id)?.current ?? null}
              renderedOpening={renderedById.get(outcome.id)?.opening ?? null}
              showLastMove={showLastMove}
              showEntityImage={showEntityImage}
            />
          ))}
        </div>

        {/* Show more button */}
        {!showAllOutcomes && pricedOutcomes.length > 25 && (
          <button
            onClick={() => setShowAllOutcomes(true)}
            className="w-full mt-4 py-2 text-sm text-text-secondary hover:text-text-primary border border-surface-border rounded-lg hover:bg-charcoal/5 transition-colors"
          >
            Show {pricedOutcomes.length - 25} more outcomes
          </button>
        )}
        </>
        )}

        <NoRecentProbabilityOutcomes
          outcomes={foldedOutcomes}
          outOutcomes={foldedOutOutcomes}
          hasListedOutcomes={!openFieldNoLivePrices && pricedOutcomes.length > 0}
          testId="futures-more-outcomes"
          className={openFieldNoLivePrices ? undefined : "mt-4"}
          resolved={isResolved}
        />
      </div>
      )}

      <RelatedBoardLine board={market.related_board} />

      {/* #14341 + #883 Step F4: late-arriving auxiliary sections sit AFTER All Outcomes
          (headline -> journey -> body -> all outcomes -> related games/markets -> attribution)
          so resolving `relatedEvents` or `RelatedByTag` never shifts All Outcomes below.
          At most four markets go above the week's games, which can be twenty. */}
      {!isResolved && !isWithdrawn && (
        <RelatedMarkets
          boards={relatedEventsData?.related_boards}
          outcomes={normalizedOutcomes}
          marketName={market.name}
        />
      )}
      <GamesThisWeek
        events={gamesThisWeek.events}
        ranked={gamesThisWeek.ranked}
        marketResolved={isResolved || isWithdrawn}
        marketIsDuel={marketShape === SHAPE_DUEL}
      />

      {market?.llm_sport_category && (
        <RelatedByTag
          tags={[`sport:${market.llm_sport_category}`]}
          excludeId={market.id}
          excludeType="futures"
          limit={4}
          title={`More ${toTitleCaseAcronymSafe(market.llm_sport_category)}`}
          atlas={atlasEnabled}
        />
      )}

      {/* #883 Step F4: attribution footer — names contributing source(s) only,
          with no venue prices or comparison rows, and opens the shared details
          sheet on tap. */}
      {atlasEnabled && (
        <footer
          data-testid="atlas-attribution-footer"
          className="flex flex-wrap items-center justify-between gap-3 border-t border-surface-border pt-4 text-xs text-text-muted"
        >
          <span className="inline-flex items-baseline gap-1.5">
            <span className="font-semibold uppercase tracking-[0.06em]">Source</span>
            <span aria-hidden="true">·</span>
            <span
              data-testid="atlas-attribution-source"
              className="font-medium text-text-secondary"
            >
              {formatAtlasAttribution(market.source, {
                sourceCount: market.source_count ?? null,
                sourceLabels: heroContributorList,
              })}
            </span>
          </span>
          <button
            type="button"
            onClick={() => setDetailsSheetOpen(true)}
            data-testid="atlas-attribution-details-button"
            className="text-xs font-medium text-accent-brand hover:underline"
          >
            Market details
          </button>
        </footer>
      )}
    </div>
  );
}

/**
 * Sort button component
 */
function SortButton({
  label,
  field,
  currentField,
  direction,
  onClick,
}: {
  label: string;
  field: SortField;
  currentField: SortField;
  direction: SortDirection;
  onClick: () => void;
}) {
  const isActive = field === currentField;

  return (
    <button
      onClick={onClick}
      className={`px-3 py-1.5 text-xs font-medium rounded-full transition-colors flex items-center gap-1 ${
        isActive
          ? "bg-text-primary text-surface-deep"
          : "bg-surface-elevated text-text-secondary hover:bg-surface-border"
      }`}
    >
      {label}
      {isActive && (
        <span>{direction === "asc" ? "↑" : "↓"}</span>
      )}
    </button>
  );
}

