"use client";

import { formatAtlasTimestampPT } from "@/components/atlas/atlasStateCopy";

import { useEffect, useId, useRef, useState } from "react";
import Link from "next/link";
import FeedCard from "@/components/FeedCard";
import ErrorBoundary from "@/components/ErrorBoundary";
import { PriceAgeMark } from "@/components/event/PriceAgeMark";
import { outcomeRowVerdict, type GradedRow } from "@/components/futures/OutcomeRow";
import { heroOutcome } from "@/lib/discover/heroOutcome";
import { formatProbabilityPercent } from "@/lib/probabilityDisplay";
import { renderedLeaderPercent } from "@/lib/renderedPercent";
import type { FeedFuturesData, FeedFuturesOutcome } from "@/lib/types";
import type { CollectionMember } from "@/lib/collections";
import MidtermsMarketCard from "./MidtermsMarketCard";
import { MIDTERMS_PARTY_COLOR, midtermsOutcomeParty } from "@/lib/midtermsParty";
import EntityImage from "@/components/EntityImage";
import { cleanPersonOutcomeName, isPersonOutcomeName } from "@/lib/eventConceptDisplay";

// #10089: Polymarket's mixed game listing (totals, spreads and a team-win leg)
// shown under its own game would print that game's winner a second time with a
// different number. In that related-to-this-game context only, it becomes a
// link to the full listing with no percentages. The relation is the served one
// (the hub passed this game, the market's event id is that game, the market is
// a Polymarket `field`); nothing is inferred from names.
export function isRelatedMixedListing(member: CollectionMember, relatedGame?: CollectionMember): boolean {
  if (member.type !== "market" || relatedGame?.type !== "event" || member.eventId !== relatedGame.id) return false;
  const market = member.item.data as FeedFuturesData;
  return market.market_type === "field" && market.source === "polymarket";
}

const SETTLED_SOURCE_LABELS: Record<string, string> = {
  kalshi: "Kalshi",
  polymarket: "Polymarket",
  espn: "ESPN",
  mlb: "MLB",
  datagolf: "DataGolf",
  betting: "Sportsbooks",
};

function settledSourceLabel(source: string | null | undefined): string {
  if (!source) return "Official source";
  const key = source.trim().toLowerCase();
  return SETTLED_SOURCE_LABELS[key] ?? source.trim();
}

function settledTimeLabel(at: string | null | undefined): string {
  return formatAtlasTimestampPT(at) ?? "Settlement time unavailable";
}

interface SourceMarkLine {
  name: string;
  value: string;
  strong?: boolean;
  note?: string;
}

export function CollectionMemberCard({ member, relatedGame, presentation }: { member: CollectionMember; relatedGame?: CollectionMember; presentation?: string }) {
  const [sheetOpen, setSheetOpen] = useState(false);
  const sheetTitleId = useId();
  const closeButtonRef = useRef<HTMLButtonElement | null>(null);
  const previousFocusRef = useRef<HTMLElement | null>(null);

  useEffect(() => {
    if (!sheetOpen) return;
    let previousOverflow: string | undefined;
    if (typeof document !== "undefined") {
      previousOverflow = document.body.style.overflow ?? "";
      document.body.style.overflow = "hidden";
      if (document.activeElement instanceof HTMLElement) {
        previousFocusRef.current = document.activeElement;
      }
    }
    closeButtonRef.current?.focus();

    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        setSheetOpen(false);
      }
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => {
      window.removeEventListener("keydown", handleKeyDown);
      if (typeof document !== "undefined" && previousOverflow !== undefined) {
        document.body.style.overflow = previousOverflow;
      }
      if (previousFocusRef.current && typeof previousFocusRef.current.focus === "function") {
        previousFocusRef.current.focus();
      }
    };
  }, [sheetOpen]);
  const market = member.type === "market" ? member.item.data as FeedFuturesData : null;
  if (market && isRelatedMixedListing(member, relatedGame)) {
    const count = market.outcome_count > 0 ? market.outcome_count : 0;
    return <Link href={member.href} data-related-listing-link className="flex items-center justify-between gap-3 rounded-card border border-surface-border bg-surface-card p-4 hover:bg-surface-elevated transition-colors focus-visible:outline focus-visible:outline-2 focus-visible:outline-accent-brand">
      <span className="min-w-0">
        <span className="block font-semibold text-text-primary">{market.name}</span>
        <span className="block text-sm text-text-secondary">{count ? `${count} ${count === 1 ? "market" : "markets"} on this game` : "More markets on this game"}</span>
      </span>
      <span aria-hidden className="shrink-0 text-text-secondary">›</span>
    </Link>;
  }
  const outcomes = market?.top_outcomes as (FeedFuturesOutcome & GradedRow)[] | undefined;
  const resolved = !!market && ["resolved", "closed", "settled", "finalized", "final"].includes(market.status);
  // #11872: an unpriced open outcome is absence, not nineteen separate errors.
  // Keep authoritative results even when they have no price; settled rows keep
  // their existing result vocabulary and order.
  const unpriced = resolved ? [] : (outcomes ?? []).filter(outcome => outcome.probability == null && outcomeRowVerdict(outcome, false) === null);
  const availableOutcomes = unpriced.length ? outcomes?.filter(outcome => outcome.probability != null || outcomeRowVerdict(outcome, false) !== null)
    .sort((a, b) => (b.probability ?? -1) - (a.probability ?? -1)) : outcomes;
  const hasVerdict = outcomes?.some((outcome) => outcomeRowVerdict(outcome, resolved) !== null) ?? false;
  const fieldPreview = presentation === "field" || (presentation === "auto" && (market?.outcome_count ?? 0) > 2);
  const shownOutcomes = fieldPreview && !resolved && !hasVerdict
    ? availableOutcomes?.slice(0, 5) : availableOutcomes;
  const moreCount = Math.max(unpriced.length, (market?.outcome_count ?? 0) - (shownOutcomes?.length ?? 0));
  const missingPrices = !!market && (!outcomes?.length || (presentation && outcomes.length < market.outcome_count) || outcomes.some((outcome) => outcome.probability == null));
  const winner = (market as (FeedFuturesData & { settled_winner?: string }) | null)?.settled_winner;
  const settledMark =
    resolved && market?.source_mark?.state === "settled" && market.source_mark.settled
      ? market.source_mark.settled
      : null;
  // #11920: an open card's mark explains the number the card leads with, from
  // the sources the server names on that outcome. No served sources, no mark.
  const drawnElsewhere = !!market && !resolved && !hasVerdict && !missingPrices;
  const isFeedCard = drawnElsewhere && !presentation;
  const leader = !market || resolved ? undefined : isFeedCard
    ? heroOutcome(outcomes, market.name)
    : (outcomes ?? []).filter((outcome) => outcome.probability != null).sort((a, b) => b.probability! - a.probability!)[0];
  const openMark =
    leader?.source_mark && ["single", "blend"].includes(leader.source_mark.state) && leader.source_mark.sources.length > 0
      ? leader.source_mark
      : null;
  const mark: { label: string; testId: string; lines: SourceMarkLine[] } | null = settledMark ? {
    label: "Where this result comes from", testId: "settled-source-mark",
    lines: [
      { name: "Official result", value: settledMark.result, strong: true },
      { name: "Source", value: settledSourceLabel(settledMark.source) },
      { name: "Recorded", value: settledTimeLabel(settledMark.at) },
    ],
  } : leader && openMark ? {
    label: "Where this number comes from", testId: "open-source-mark",
    lines: [
      {
        name: leader.name, strong: true, note: openMark.method,
        value: formatProbabilityPercent(leader.probability!, { rendered: renderedLeaderPercent(outcomes, leader) }),
      },
      ...openMark.sources.map((source) => {
        const at = formatAtlasTimestampPT(source.observed_at);
        return {
          name: source.count ? `${source.name} (${source.count})` : source.name,
          value: source.probability == null ? "" : formatProbabilityPercent(source.probability),
          note: at ? `As of ${at}` : undefined,
        };
      }),
    ],
  } : null;
  // The existing sports card owns game lifecycle and probabilities. A missing
  // price or served result uses the existing verdict/format rule, never nil -> 0%.
  const cardBody = market && drawnElsewhere && presentation ? (
    <MidtermsMarketCard market={market} presentation={fieldPreview ? "field" : presentation} cornerRoom={mark !== null} />
  ) : market && !drawnElsewhere ? (
    <Link href={member.href} className={`block rounded-card hover:bg-surface-elevated transition-colors focus-visible:outline focus-visible:outline-2 focus-visible:outline-accent-brand ${settledMark ? "p-4 pr-12" : "border border-surface-border bg-surface-card p-4"}`}>
      <h3 className={`font-semibold text-text-primary mb-3${mark && !settledMark ? " pr-8" : ""}`}>{market.name}</h3>
      {winner ? (
        <p className="flex items-center gap-2 font-semibold text-text-primary">
          {isPersonOutcomeName(winner) && (
            <EntityImage type="wikipedia" name={cleanPersonOutcomeName(winner)} imageTitle={outcomes?.find(outcome => outcome.name === winner)?.image_title} size={24} showFallback={false} />
          )}
          Settled - {winner}
        </p>
      ) : <div className="space-y-2 text-sm">
        {shownOutcomes?.map((outcome, index) => {
          const verdict = outcomeRowVerdict(outcome, resolved);
          const party = presentation && !resolved && !verdict ? midtermsOutcomeParty(market.id, outcome) : null;
          const label = verdict === "won" ? "Won" : verdict === "lost" ? "Lost" : resolved ? "Result unavailable" : outcome.probability == null ? "Probability unavailable" : formatProbabilityPercent(outcome.probability, { rendered: outcome.rendered_percent });
          const showRowHeadshot = (index === 0 || verdict === "won") && isPersonOutcomeName(outcome.name);
          return <div key={`${outcome.id ?? index}:${outcome.name}`} className="flex items-baseline justify-between gap-3">
            <span className="min-w-0 flex items-center gap-1.5 text-text-secondary">
              {showRowHeadshot && (
                <EntityImage type="wikipedia" name={cleanPersonOutcomeName(outcome.name)} imageTitle={outcome.image_title} size={20} showFallback={false} />
              )}
              <span>{outcome.name}</span>
            </span>
            <span className={`shrink-0 font-semibold ${verdict === "won" ? "text-accent-brand" : "text-text-primary"}`} style={party ? { color: MIDTERMS_PARTY_COLOR[party] } : undefined}>{label}</span>
          </div>;
        })}
        {!resolved && moreCount > 0 && <p data-unpriced-outcomes={unpriced.length} className="text-text-secondary">
          {shownOutcomes?.length ? `${moreCount} more` : `${moreCount} ${moreCount === 1 ? "outcome" : "outcomes"} without a probability yet`}
        </p>}
        {!outcomes?.length && <p className="text-text-secondary">{resolved ? "Result unavailable" : "Probabilities aren't available right now."}</p>}
      </div>}
    </Link>
  ) : <FeedCard item={member.item} collectionCard />;
  // The mark sits beside the card's link, never inside it. The settled card is
  // boxed here; an open card brings its own box and leaves the corner free.
  const card = mark && market ? (
    <div className={settledMark ? "relative rounded-card border border-surface-border bg-surface-card" : isFeedCard ? "relative [&>a>div>div:first-child]:pr-6" : "relative"}>
      {cardBody}
      <button
        type="button"
        aria-label={mark.label}
        aria-expanded={sheetOpen}
        onClick={() => setSheetOpen(true)}
        data-testid={`${mark.testId}-trigger`}
        className={`absolute ${isFeedCard ? "right-1 top-0.5" : "right-2 top-2"} flex h-9 w-9 items-center justify-center rounded-full text-text-secondary hover:bg-surface-elevated hover:text-text-primary focus-visible:outline focus-visible:outline-2 focus-visible:outline-accent-brand`}
      >
        <svg viewBox="0 0 20 20" fill="none" className="h-4 w-4" aria-hidden="true">
          <circle cx="10" cy="10" r="8" stroke="currentColor" strokeWidth="1.5" />
          <path d="M10 9v5" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
          <circle cx="10" cy="6.25" r="0.85" fill="currentColor" />
        </svg>
      </button>
      {sheetOpen && (
        // z-[110]: one layer above the first-visit consent banner, as ChartFullscreenDialog is.
        <div
          data-testid={`${mark.testId}-backdrop`}
          className="fixed inset-0 z-[110] flex items-end justify-center bg-text-primary/30 p-3 sm:items-center"
          onClick={(e) => { if (e.target === e.currentTarget) setSheetOpen(false); }}
        >
          <div
            role="dialog"
            aria-modal="true"
            aria-labelledby={sheetTitleId}
            className="w-full max-w-md rounded-2xl border border-surface-border bg-surface-card p-5 shadow-lg"
          >
            <div className="flex items-start justify-between gap-3">
              <div>
                <h4 id={sheetTitleId} className="text-base font-semibold text-text-primary">{mark.label}</h4>
                <p className="mt-1 text-sm text-text-secondary">{market.name}</p>
              </div>
              <button
                ref={closeButtonRef}
                type="button"
                aria-label="Close"
                onClick={() => setSheetOpen(false)}
                className="min-h-[36px] px-2 text-sm font-medium text-accent-brand focus-visible:outline focus-visible:outline-2 focus-visible:outline-accent-brand"
              >
                Close
              </button>
            </div>
            <div className="mt-4 space-y-2 rounded-xl border border-surface-border bg-surface-elevated p-3 text-sm">
              {mark.lines.map((line, index) => (
                <div key={`${index}:${line.name}`} data-source-mark-line>
                  <div className="flex items-baseline justify-between gap-3">
                    <span className="text-text-secondary">{line.name}</span>
                    <span className={`${line.strong ? "font-semibold" : "font-medium"} text-text-primary`}>{line.value}</span>
                  </div>
                  {line.note && <p className="text-xs text-text-secondary">{line.note}</p>}
                </div>
              ))}
            </div>
          </div>
        </div>
      )}
    </div>
  ) : cardBody;
  if (drawnElsewhere && presentation) return card;
  // #11040: the card a collection draws has no action bar, so its
  // existing age mark never shows. Say when an open market's number is old, with
  // the same mark and the same futures cadence (draws nothing when fresh).
  const hasDisplayedProbability =
    !!market &&
    !resolved &&
    !!outcomes?.some(
      (outcome) =>
        outcomeRowVerdict(outcome, resolved) === null &&
        typeof outcome.probability === "number" &&
        Number.isFinite(outcome.probability),
    );
  const age = hasDisplayedProbability
    ? <div data-collection-price-age className="flex justify-end px-1 pt-1"><PriceAgeMark observedAt={(market as FeedFuturesData & { prices_updated_at?: string | null }).prices_updated_at} scope="card" cadence={market.status === "live" ? "live" : "futures"} /></div>
    : null;
  return <ErrorBoundary resetKey={member.item.data} fallback={<p role="status" className="rounded-card border border-surface-border bg-surface-card p-4 text-text-secondary">{presentation ? "This market isn’t available right now." : "This game or market isn’t available right now."}</p>}>{card}{age}</ErrorBoundary>;
}
