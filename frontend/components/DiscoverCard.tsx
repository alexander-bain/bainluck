"use client";

import { useState, useCallback } from "react";
import { ComparisonLink } from "./discover/comparisons/ComparisonLink";
import { discoverCardForm } from "@/lib/discoverCardForm";
import type { DiscoverFeedbackKind } from "@/lib/discoverFeedbackGate";
import { useRouter } from "next/navigation";
import { ThumbsUp, ThumbsDown } from "lucide-react";
import { trackEvent } from "@/lib/analytics";
import { getDiscoverItemAnalytics, recordDiscoverInteraction, sendDiscoverInteraction } from "@/lib/discoverInteractions";
import { isHeldFieldCoverageNotice } from "@/lib/discover/priceRefresh";
import type { FeedItem, FeedBundleData, FeedConceptData, FeedEventData, FeedFuturesData, FeedTournamentData } from "@/lib/types";
import type { DiscoverGroupedItem } from "./discover/types";
import { isTrending, suppressBareZeroFuturesCard, feedItemHasRenderableContent, feedItemHref } from "./discover/utils";
import { useSwipe } from "./discover/shared";
import { EventCard } from "./discover/EventCard";
import { FuturesCard } from "./discover/FuturesCard";
import { ComparisonCard } from "./discover/ComparisonCard";
import { TournamentCard } from "./discover/TournamentCard";
import { ConceptCard } from "./discover/ConceptCard";
import { GroupCard } from "./discover/GroupCard";
import { ThemeBundleCard } from "./discover/ThemeBundleCard";
import { RoundupCard } from "./discover/roundup/RoundupCard";
import { KIT_WAITING_CLASS, KitPreviewSlot, useKitWaiting } from "./discover/kit/KitPreviewSlot";

// ── Re-exports (public API) ──
// Consumer code (discover/page.tsx) imports these from this file for backward compat.

export type { DiscoverGroupedItem } from "./discover/types";
export { GuessCard } from "./discover/GuessCard";
export { DailyChallengeCard } from "./discover/DailyChallengeCard";
export { ResolutionCard } from "./discover/ResolutionCard";
export { ResolutionGroup } from "./discover/ResolutionGroup";

interface DiscoverCardProps {
  groupedItem: DiscoverGroupedItem;
  onDismiss?: () => void;
  positionIndex?: number;
  /**
   * Queue 309 Item 2 — the page sets this on the first card for a first-run
   * anonymous reader, so an otherwise-bare hero percentage says what it is.
   * Cards stay presentational: the cohort decision and its persistence live in
   * lib/discoverFirstRun.ts, never behind a storage read in here.
   */
  showProbabilityHint?: boolean;
  /**
   * UX-P234 (board item 16) — the pin binding for a futures card, built by the
   * page from `usePinnedFutures` and handed down. Same reason as
   * `showProbabilityHint` above: cards stay presentational and the storage read
   * stays out of here. A first draft called the hook inside the leaf card and it
   * threw outside `AuthProvider`, taking down ten suites.
   */
  pinFor?: (futuresId: number) => {
    pinned: boolean;
    onToggle: () => void;
    atMax: boolean;
    noun: string;
  };
  /**
   * #9643 / Call 133 — asked before a like or dismiss records anything.
   * `false` refuses recording (no liked state, no local profile write, no server
   * interaction); for a dismiss while signed out, `onDismiss` still runs so
   * the page hides the card for this visit on-device only.
   */
  onFeedbackAttempt?: (kind?: DiscoverFeedbackKind) => boolean;
  nowIso?: string;
  timeZone?: string;
}

// ── Main Export ──

export default function DiscoverCard({ groupedItem, onDismiss, positionIndex, showProbabilityHint, pinFor, onFeedbackAttempt, nowIso, timeZone }: DiscoverCardProps) {
  const kitWaiting = useKitWaiting();
  if (groupedItem.type === "group" && groupedItem.items) {
    return (
      // 227-A point 6: `display: contents` names the form without changing layout.
      <div data-card-form="group" className={`contents${kitWaiting ? " invisible" : ""}`}>
        <GroupCard
          items={groupedItem.items}
          title={groupedItem.groupTitle || ""}
          kind={groupedItem.groupKind}
          theme={groupedItem.groupTheme}
          setId={groupedItem.groupTitle ? `group:${groupedItem.groupTitle}` : undefined}
          positionIndex={positionIndex}
          onDismiss={onDismiss}
        />
      </div>
    );
  }
  const item = groupedItem.item!;
  return <SingleCard item={item} onDismiss={onDismiss} positionIndex={positionIndex} showProbabilityHint={showProbabilityHint} pinFor={pinFor} onFeedbackAttempt={onFeedbackAttempt} nowIso={nowIso} timeZone={timeZone} />;
}

// ── Single Card Wrapper (handles swipe + analytics delegation) ──

function SingleCard({ item, onDismiss, positionIndex, showProbabilityHint, pinFor, onFeedbackAttempt, nowIso, timeZone }: { item: FeedItem; onDismiss?: () => void; positionIndex?: number; showProbabilityHint?: boolean; pinFor?: DiscoverCardProps["pinFor"]; onFeedbackAttempt?: (kind?: DiscoverFeedbackKind) => boolean; nowIso?: string; timeZone?: string }) {
  const router = useRouter();
  const [liked, setLiked] = useState(false);
  const trending = isTrending(item);
  const analytics = getDiscoverItemAnalytics(item);
  const detailHref = feedItemHref(item);

  const trackAction = useCallback((action: "detail_click" | "like" | "like_undo" | "unlike" | "share" | "context_expand" | "context_collapse") => {
    trackEvent("feed_card_action", {
      action,
      ...analytics,
      position: positionIndex,
      surface: "discover",
    });
    recordDiscoverInteraction(analytics.category, action);
    sendDiscoverInteraction(analytics, action, positionIndex);
  }, [analytics, positionIndex]);

  // #9643 / Call 133 — the one gate for every preference write below. Taps, shares and
  // context toggles do not pass through it.
  const mayRecordFeedback = useCallback(
    (kind: DiscoverFeedbackKind) => onFeedbackAttempt?.(kind) ?? true,
    [onFeedbackAttempt],
  );

  const setLikedWithTracking = useCallback((next: boolean) => {
    if (!mayRecordFeedback("like")) return;
    setLiked(next);
    trackAction(next ? "like" : "like_undo");
  }, [mayRecordFeedback, trackAction]);

  const handleLike = useCallback(() => setLikedWithTracking(true), [setLikedWithTracking]);
  const handleSwipeLike = useCallback(() => {
    if (!mayRecordFeedback("like")) return;
    setLiked(true);
    trackAction("like");
    onDismiss?.();
  }, [mayRecordFeedback, onDismiss, trackAction]);
  const handleLessLike = useCallback(() => {
    if (mayRecordFeedback("dismiss")) {
      trackAction("unlike");
    }
    onDismiss?.();
  }, [mayRecordFeedback, onDismiss, trackAction]);
  // L2-175 Item 1: whole-card tap navigation. The card hero is not a link, so a
  // plain click on the top Discover cards did nothing. Navigate on a genuine,
  // unmodified click that didn't land on a real interactive child (the title
  // <Link>, like/share/dismiss buttons handle themselves), and wasn't a swipe
  // (useSwipe stops post-swipe clicks in onClickCapture).
  const handleTap = useCallback(
    (e: React.MouseEvent) => {
      if (!detailHref) return;
      if (e.defaultPrevented) return;
      if (e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
      const target = e.target as HTMLElement | null;
      if (target?.closest('a, button, [role="button"], input, textarea, select, label')) return;
      trackAction("detail_click");
      router.push(detailHref);
    },
    [detailHref, router, trackAction],
  );
  const swipe = useSwipe(handleLessLike, handleSwipeLike, handleTap);
  const kitWaiting = useKitWaiting();

  const cardStyle = {
    transform: `translateX(${swipe.offset}px) rotate(${swipe.offset * 0.02}deg)`,
    transition: swipe.offset === 0 ? "transform 0.3s ease" : "none",
  };

  // L2-164 Item 3: belt-and-suspenders 0% guard — never render a bare live-looking
  // sub-1% futures hero (the stale post-Open golf-card class). Suppress the whole
  // card here (not just the number) so no empty swipe wrapper is left behind; the
  // authoritative ranking-side suppression is #240's backend job.
  if (suppressBareZeroFuturesCard(item)) return null;

  // L2-215 Item 1: fail-closed defense-in-depth (#1486). The shared eligibility
  // boundary in the feed pages already drops empty predictive envelopes, but guard
  // the leaf too so a concept/bundle/tournament/futures with neither a renderable
  // probability nor an authoritative result can never render as a bare tile.
  if (!isHeldFieldCoverageNotice(item) && !feedItemHasRenderableContent(item)) return null;

  return (
    <div
      ref={swipe.ref}
      className={`relative touch-pan-y select-none${detailHref ? " cursor-pointer" : ""}${kitWaiting ? KIT_WAITING_CLASS : ""}`}
      {...swipe.handlers}
    >
      {/* Swipe-reveal backdrop (L2-160 — the handoff's "swipe & tap coexistence"
          treatment). The colored action panel sits BEHIND the card and is revealed
          as the whole card translates, so the horizontal drag never competes with
          in-card tap targets on game cards. Right = more like this, left = less. */}
      {swipe.swipeAction === "like" && (
        <div className="absolute inset-0 z-0 flex items-center justify-start gap-2.5 rounded-[10px] bg-emerald-500/10 pl-5 pointer-events-none">
          <ThumbsUp size={20} strokeWidth={2} className="text-accent-brand" aria-hidden="true" />
          <span className="text-sm font-semibold text-accent-brand">More like this</span>
        </div>
      )}
      {swipe.swipeAction === "dismiss" && (
        <div className="absolute inset-0 z-0 flex items-center justify-end gap-2.5 rounded-[10px] bg-rose-500/10 pr-5 pointer-events-none">
          <span className="text-sm font-semibold text-accent-danger">Less like this</span>
          <ThumbsDown size={20} strokeWidth={2} className="text-accent-danger" aria-hidden="true" />
        </div>
      )}

      <div className="relative z-10" style={cardStyle} data-card-form={discoverCardForm(item)}>
        {item.type === "event" && <EventCard item={item} data={item.data as FeedEventData} liked={liked} setLiked={setLikedWithTracking} onDismiss={handleLessLike} trending={trending} onDetailClick={() => trackAction("detail_click")} onShare={() => trackAction("share")} onContextExpand={() => trackAction("context_expand")} onContextCollapse={() => trackAction("context_collapse")} />}
        {item.type === "futures" && (item.data as FeedFuturesData).discover_card?.suggested_format === "outcome_distribution" && (item.data as FeedFuturesData).top_outcomes?.length >= 4 ? (
          <ComparisonCard item={item} data={item.data as FeedFuturesData} liked={liked} setLiked={setLikedWithTracking} onDismiss={handleLessLike} trending={trending} pin={pinFor?.((item.data as FeedFuturesData).id)} onDetailClick={() => trackAction("detail_click")} onShare={() => trackAction("share")} onContextExpand={() => trackAction("context_expand")} onContextCollapse={() => trackAction("context_collapse")} />
        ) : item.type === "futures" ? (
          <FuturesCard item={item} data={item.data as FeedFuturesData} liked={liked} setLiked={setLikedWithTracking} onDismiss={handleLessLike} trending={trending} showProbabilityHint={showProbabilityHint} pin={pinFor?.((item.data as FeedFuturesData).id)} onDetailClick={() => trackAction("detail_click")} onShare={() => trackAction("share")} onContextExpand={() => trackAction("context_expand")} onContextCollapse={() => trackAction("context_collapse")} />
        ) : null}
        {item.type === "futures" && !isHeldFieldCoverageNotice(item) && (
          <ComparisonLink market={item.data as FeedFuturesData} />
        )}
        {item.type === "tournament" && <TournamentCard data={item.data as FeedTournamentData} liked={liked} setLiked={setLikedWithTracking} onDismiss={handleLessLike} onDetailClick={() => trackAction("detail_click")} onShare={() => trackAction("share")} />}
        {/* L2-166: a `concept` item (UFC card / F1 GP / cycling grand tour) reaches
            the Discover feed too — without this branch it rendered an EMPTY card
            (the settled Tour de France WHAT-HIT marquee vanished on the landing
            page). Result-first settled grammar handled inside ConceptCard. */}
        {item.type === "concept" && <ConceptCard data={item.data as FeedConceptData} liked={liked} setLiked={setLikedWithTracking} onDismiss={handleLessLike} onDetailClick={() => trackAction("detail_click")} onShare={() => trackAction("share")} />}
        {/* #13551 — behind the owner's `?kit=1` a grouped card can wear its Kit
            v1 look. For everybody else the slot draws exactly the card below. */}
        {item.type === "bundle" && <KitPreviewSlot headline={item.headline} data={item.data as FeedBundleData} kit={(KitPreviewCard, spec, openAll) => (
          <KitPreviewCard item={item} spec={spec} positionIndex={positionIndex} onDismiss={onDismiss} onOpenAll={openAll} />
        )} today={(open) =>
        item.type === "bundle" && (item.data as FeedBundleData).kind === "roundup" ? (
          // #10357 — a round-up draws only from its own served contract and
          // opens only its own served container; it never falls through to the
          // grouped-card parts below.
          <RoundupCard
            title={(item.data as FeedBundleData).title}
            contract={(item.data as FeedBundleData).roundup}
            collectionRef={(item.data as FeedBundleData).collection_ref}
            items={(item.data as FeedBundleData).items}
            bundleId={(item.data as FeedBundleData).id}
            storyKey={(item.data as FeedBundleData).story_key}
            positionIndex={positionIndex}
            onDismiss={onDismiss}
          />
        ) : item.type === "bundle" && (item.data as FeedBundleData).kind === "theme" ? (
          <ThemeBundleCard
            startOpen={open}
            items={(item.data as FeedBundleData).items}
            title={(item.data as FeedBundleData).title}
            sharedQuestion={(item.data as FeedBundleData).shared_question}
            storyKey={(item.data as FeedBundleData).story_key ?? (item.data as FeedBundleData).group_id}
            positionIndex={positionIndex}
            bundleId={(item.data as FeedBundleData).id}
            collectionRef={(item.data as FeedBundleData).collection_ref}
            deadlineFamily={(item.data as FeedBundleData).deadline_family}
            imageUrl={(item.data as FeedBundleData).image_url}
            imagePresentation={(item.data as FeedBundleData).image_presentation}
            nowIso={nowIso}
            timeZone={timeZone}
            setId={(item.data as FeedBundleData).id}
            onDismiss={onDismiss}
          />
        ) : item.type === "bundle" ? (
          // Every non-theme bundle — today that is `kind:"comparison"` — draws
          // here, and it carries the same served `shared_question` the theme
          // branch above does. Missing it is what CERT-2291 blocked D1 on: the
          // sentence was on the wire and the card still printed "N markets".
          <GroupCard
            startOpen={open}
            items={(item.data as FeedBundleData).items}
            title={(item.data as FeedBundleData).title}
            sharedQuestion={(item.data as FeedBundleData).shared_question}
            imageUrl={(item.data as FeedBundleData).image_url}
            imagePresentation={(item.data as FeedBundleData).image_presentation}
            setId={(item.data as FeedBundleData).id}
            positionIndex={positionIndex}
            onDismiss={onDismiss}
          />
        ) : null} />}
      </div>
    </div>
  );
}
