"use client";

import { useState } from "react";
import { trackEvent } from "@/lib/analytics";
import { getDiscoverItemAnalytics, recordDiscoverInteraction, sendDiscoverInteraction, type DiscoverItemAnalytics } from "@/lib/discoverInteractions";
import { useDiscoverFeedbackAttempt } from "@/lib/discoverFeedbackGate";
import { heroOutcome } from "@/lib/discover/heroOutcome";
import { SHAPE_UNSHAPED } from "@/lib/marketShape";
import { formatProbabilityPercent } from "@/lib/probabilityDisplay";
import { renderedLeaderPercent } from "@/lib/renderedPercent";
import {
  buildBundleShareText,
  buildOutgoingShareUrl,
  pickMarketShareOutcome,
  type BundleShareMember,
  type ShareContentType,
} from "@/lib/share";
import type { FeedItem, FeedFuturesData } from "@/lib/types";
import { ActionBar } from "./shared";

interface BundleActionBarProps {
  items: FeedItem[];
  /** The theme/category chip's text — the header's first line. */
  title: string;
  /** The header's second line: the question the members all answer (D1 clause c, #4066). */
  sharedQuestion?: string | null;
  /** Stable id for the fold, when the backend served one. Theme bundles have it; client-side groups do not. */
  storyKey?: string | null;
  /** Canonical set/bundle identifier recorded when the reader taps "Not for me" (#13644). */
  setId?: string | null;
  positionIndex?: number;
  /** B7: Representative observation timestamp for stale price-age disclosure (`PriceAgeMark`). */
  priceObservedAt?: string | null;
  priceStatus?: string;
  /** Optional canonical set path (e.g. `/collections/<slug>`) so shared set cards open the set page directly (#14758). */
  sharePath?: string | null;
  /** Outgoing share content_type for the action bar; defaults to `"collection"` when `sharePath` is provided. */
  shareContentType?: ShareContentType;
  /** Canonical item_id matching `sharePath` when `sharePath` is provided. */
  shareItemId?: string | null;
  /** True only when sharing a single comparison set with a server-supplied short name (`Decision 656: A`). */
  isSingleComparison?: boolean;
  /** Called after the #9643 feedback gate permits dismissing this grouped card (#13644). */
  onDismiss?: () => void;
}

/**
 * The action bar a BUNDLE never had — #4428.
 *
 * Alex, reading Discover on 2026-09-09: grouped cards "have no share". Measured
 * on production page one at 390px that morning: **0 of 5 bundles carried a Share
 * or a Like, against 13 of 14 single cards.** Collapsed, a bundle mounts no
 * member card at all — only `FuturesCompactRow` peek rows — so there was no
 * `ActionBar` anywhere in its subtree. Expanded, each member brought its own, so
 * a reader could share *a member* but never the group the header names, which is
 * the thing they are actually reading.
 *
 * ONE component, rendered by both bundle shapes, rather than a copy in each.
 * #4425 shipped three days of a dead row for exactly the opposite reason: four
 * sibling render branches, three wired and one not. `ThemeBundleCard` and
 * `GroupCard` are the same two-sibling hazard, and the guard pins both.
 *
 * WHAT IT SHARES (issue #4428 option A, the recommended one). A bundle has no
 * detail page, so the URL is `/discover` and the CONTENT is the text: the shared
 * question and how its members currently answer it. `GuessCard` already shares
 * `/discover` this way, so this is the established shape for a card with no
 * permalink, not a new one. Option B — a real `/discover/bundle/{id}` surface —
 * changes where this button POINTS, not whether the bundle has one; it would
 * reuse this component and swap the one `shareUrl` line.
 *
 * The percents are read through the SAME pair of helpers `FuturesCompactRow`
 * prints with (`heroOutcome` then `renderedLeaderPercent`), so a share cannot
 * quote a number the reader is unable to find on the row above it, and an
 * inverted binary is not shared as its No side (UX-P238).
 */
export function BundleActionBar({ items, title, sharedQuestion, storyKey, setId, positionIndex, priceObservedAt, priceStatus, sharePath, shareContentType, shareItemId, isSingleComparison, onDismiss }: BundleActionBarProps) {
  const [liked, setLiked] = useState(false);
  // #9643 — a bundle like or dismiss is preference feedback, same as a card's: a refused
  // attempt leaves the button unliked and the page opens the sign-in invitation.
  const feedbackAttempt = useDiscoverFeedbackAttempt();
  const primary = items[0];
  if (!primary) return null;

  const analytics = getDiscoverItemAnalytics(primary);
  // The header's own sentence, so the share says what the card says. Falls back to
  // the theme chip only on a payload built before the backend carried the question.
  const question = sharedQuestion || title;
  // No id of its own: the fold's story key when the backend served one, else the
  // primary member's, which is what every other rail already keys this fold on.
  const shareId = storyKey || analytics.item_id;
  const resolvedSetId =
    (typeof setId === "string" && setId.trim()) ||
    (typeof storyKey === "string" && storyKey.trim()) ||
    `bundle:${String(analytics.item_id)}`;
  const resolvedSharePath = sharePath?.trim() || "/discover";
  const resolvedShareContentType: ShareContentType = sharePath?.trim()
    ? (shareContentType ?? "collection")
    : "futures";
  const resolvedShareItemId = sharePath?.trim()
    ? (shareItemId?.trim() || shareId)
    : shareId;
  const shareUrl = buildOutgoingShareUrl({
    path: resolvedSharePath,
    surface: "card",
    contentType: resolvedShareContentType,
    itemId: resolvedShareItemId,
  });
  const shareText = buildBundleShareText(question, items.map(bundleShareMember), items.length, undefined, {
    isSingleComparison,
  });

  // `story_key` + `member_count` are what separate a BUNDLE's own like/share
  // from a member's: `FuturesCard` logs the same event name and never sends
  // either. They are not decoration and not a new param — both already survive
  // the sanitation boundary (`analytics/sanitize.ts`, `ALLOWED_PARAM_KEYS`),
  // which a `card_scope: "bundle"` of my own would NOT have: an unregistered key
  // is stripped there silently, which is how every My Stuff latency packet was
  // dropped for the life of the surface (L2-217).
  const track = (action: "like" | "like_undo" | "share") => {
    trackEvent("feed_card_action", {
      action,
      ...analytics,
      story_key: storyKey ?? undefined,
      member_count: items.length,
      position: positionIndex,
      surface: "discover",
    });
    recordDiscoverInteraction(analytics.category, action);
    sendDiscoverInteraction(analytics, action, positionIndex, "bundle");
  };

  // #13644 — Record "not for me" directly against the set (`item_type="bundle"`,
  // `item_id=resolvedSetId`) so both feed suppression and the scout (385: A) can read it.
  const handleDismissSet = () => {
    const mayRecord = feedbackAttempt ? feedbackAttempt("dismiss") : true;
    if (mayRecord) {
      const setAnalytics: DiscoverItemAnalytics = {
        ...analytics,
        content_type: "bundle",
        item_id: resolvedSetId,
        item_name: question,
        market_type: SHAPE_UNSHAPED,
      };
      trackEvent("feed_card_action", {
        action: "dismiss",
        ...setAnalytics,
        story_key: storyKey ?? resolvedSetId,
        member_count: items.length,
        position: positionIndex,
        surface: "discover",
      });
      recordDiscoverInteraction(analytics.category, "dismiss");
      sendDiscoverInteraction(setAnalytics, "dismiss", positionIndex, "bundle");
    }
    onDismiss?.();
  };

  return (
    <div className="px-4 pb-3" data-testid="bundle-action-bar">
      <ActionBar
        liked={liked}
        setLiked={(next) => {
          if (feedbackAttempt && !feedbackAttempt("like")) return;
          setLiked(next);
          track(next ? "like" : "like_undo");
        }}
        onDismiss={handleDismissSet}
        shareUrl={shareUrl}
        shareTitle={question}
        shareText={shareText}
        contentType={resolvedShareContentType}
        itemId={resolvedShareItemId}
        onShare={() => track("share")}
        priceObservedAt={priceObservedAt}
        priceStatus={priceStatus}
      />
    </div>
  );
}

/** A member reduced to what the share sentence can say about it. */
function bundleShareMember(member: FeedItem): BundleShareMember {
  if (member.type !== "futures") {
    return { name: member.headline || "Market", leaderLabel: null, percent: null };
  }
  const data = member.data as FeedFuturesData;
  const fallbackLead = heroOutcome(data.top_outcomes, data.name);
  const leader = pickMarketShareOutcome(data.top_outcomes, fallbackLead).outcome;
  const prob = leader?.probability;
  // `> 0` and not just non-null: the row itself renders an em dash for a zero
  // (FuturesCard.tsx, `FuturesCompactRow`), and an em dash is not a share sentence.
  if (!leader || prob == null || !(prob > 0)) {
    return { name: data.name, shortLabel: data.short_label ?? null, leaderLabel: null, percent: null };
  }
  return {
    name: data.name,
    shortLabel: data.short_label ?? null,
    leaderLabel: leader.name,
    percent: formatProbabilityPercent(prob, { rendered: renderedLeaderPercent(data.top_outcomes, leader) }),
  };
}
