"use client";

import Link from "next/link";
import { useState } from "react";
import { PriceAgeMark } from "@/components/event/PriceAgeMark";
import { publicContainerSlug } from "@/lib/collections";
import AwardCategoryPairedCard from "@/components/discover/forms/AwardCategoryPairedCard";
import {
  MachineryDiscoverCard,
  isMachinerySlice1Enabled,
  machineryCardOpenLabel,
} from "@/components/collections/MachinerySectionRenderer";
import { buildRoundupCardModel, compactStripDateLabel } from "@/lib/discover/roundupCard";
import { verifiedFilmPosterUrl } from "@/lib/discover/filmPosterArt";
import type { FeedItem, FeedRoundupContract, FeedThemeCollectionRef } from "@/lib/types";
import { BundleActionBar } from "../BundleActionBar";
import {
  MachineryProposalFeedbackBar,
  ProposedGroupingBadge,
  type MachineryProposalSubmitHandler,
  type ProposalLabel,
} from "../MachineryProposalControls";
import {
  extractMemberMeta,
  isProposedMachineryGrouping,
} from "@/lib/machineryProposals";
import { admitCollectionRef, rememberThemeCollectionReturn } from "../shared";
import { RoundupHeader } from "./RoundupHeader";
import { RoundupRow } from "./RoundupRow";

/**
 * #10357 — the round-up card ("NFL division front-runners"), to Fable's R4
 * reference and Alex's Oct 6 rulings.
 *
 * - The WHOLE card is one target. A tap opens the container served for this
 *   card (`collection_ref`, proved by the server), which holds the same rows in
 *   the same order. Rows are not separate links.
 * - No container, no card: a round-up that cannot open what it shows is not
 *   drawn. Nor is one whose contract is unreadable (`buildRoundupCardModel`).
 * - Nothing inside the card but text and bars: no icons, images, chevrons or
 *   colored text. The product's existing card actions sit OUTSIDE it, below.
 * - Light only; product tokens throughout (R4's Colors table).
 */
export function RoundupCard({
  title,
  contract,
  collectionRef,
  items,
  bundleId,
  storyKey,
  positionIndex,
  nowMs,
  previewOnly = false,
  onDismiss,
  showProposalControls = false,
  proposalVerdict,
  onSubmitProposalVerdict,
  proposalSecret,
}: {
  title: string;
  contract: FeedRoundupContract | null | undefined;
  collectionRef: FeedThemeCollectionRef | null | undefined;
  items: FeedItem[];
  bundleId: string;
  storyKey?: string | null;
  positionIndex?: number;
  /** Fixed clock for guards; production passes nothing and reads it once. */
  nowMs?: number;
  /** When true (e.g. `/grade/groupings`), renders the card shell without requiring a live collection route or action bar. */
  previewOnly?: boolean;
  onDismiss?: () => void;
  /** Owner-only proposal mark + Keep/Kill/why bar (#14353). */
  showProposalControls?: boolean;
  proposalVerdict?: { label: ProposalLabel; why?: string | null } | null;
  onSubmitProposalVerdict?: MachineryProposalSubmitHandler;
  proposalSecret?: string;
}) {
  const [clock] = useState(() => nowMs ?? Date.now());
  const now = nowMs ?? clock;
  const destination = previewOnly ? null : admitCollectionRef(collectionRef);
  if (!previewOnly && !destination) return null;
  const canonicalSetId = contract?.machinery_card?.slug || collectionRef?.slug || bundleId;
  const isProposal = Boolean(showProposalControls) && isProposedMachineryGrouping(bundleId, contract);
  const { memberIds, memberNames } = extractMemberMeta(items);
  const renderProposalBadge = () =>
    isProposal ? (
      <div className="mb-1.5 flex items-center justify-between gap-2">
        <ProposedGroupingBadge />
      </div>
    ) : null;
  const renderProposalBar = () =>
    isProposal ? (
      <MachineryProposalFeedbackBar
        groupingId={bundleId}
        title={contract?.machinery_card?.title || title}
        memberIds={memberIds}
        memberNames={memberNames}
        verdict={proposalVerdict}
        secret={proposalSecret}
        onSubmit={onSubmitProposalVerdict}
      />
    ) : null;

  // #12577: Award category paired-metric card (Nominated % + Wins %, with TMDB posters & expander).
  // Checked before legacy `buildRoundupCardModel` because machinery groupings (#12288)
  // carry their own card contract and intentionally omit the legacy roundup `footer`.
  if (contract?.paired_metric_set) {
    const paired = contract.paired_metric_set;
    if (
      !paired.title?.trim() ||
      !Array.isArray(paired.entries) ||
      paired.entries.length === 0
    ) {
      return null;
    }
    return (
      <div data-testid="roundup-card-slot">
        {renderProposalBadge()}
        <AwardCategoryPairedCard
          set={paired}
          surface="discover"
        />
        {isMachinerySlice1Enabled() && destination && contract?.machinery_card && (() => {
          const normCopy = (v: string | null | undefined) =>
            String(v ?? "").replace(/\s+/g, " ").trim().toLowerCase();
          const destLabel = destination.name.trim();
          const showDestLabel =
            Boolean(destLabel) && normCopy(destLabel) !== normCopy(paired.title);
          return (
            <Link
              href={destination.href}
              data-testid="paired-card-machinery-link"
              className="mt-2 flex flex-wrap items-center justify-between gap-x-3 gap-y-1 rounded-card border border-surface-border bg-surface-card px-3.5 py-2 text-xs font-semibold text-accent-brand transition-colors hover:bg-surface-elevated"
            >
              {showDestLabel && (
                <span className="min-w-0 text-text-secondary">{destLabel}</span>
              )}
              <span className="ml-auto shrink-0 whitespace-nowrap">
                {machineryCardOpenLabel(contract.machinery_card)}
              </span>
            </Link>
          );
        })()}
        {renderProposalBar()}
        {!previewOnly && (
          <div className="mt-[10px]">
            <BundleActionBar
              items={items}
              title={destination?.shortName || destination?.name || paired.title || title}
              sharedQuestion={destination?.shortName || destination?.name || title}
              storyKey={storyKey ?? bundleId}
              setId={canonicalSetId}
              positionIndex={positionIndex}
              sharePath={destination?.href ?? null}
              shareContentType="collection"
              shareItemId={publicContainerSlug(collectionRef?.slug || canonicalSetId)}
              isSingleComparison={Boolean(destination?.shortName)}
              onDismiss={onDismiss}
            />
          </div>
        )}
      </div>
    );
  }

  // #12288 Direction 223 / Decision 224 & #15398 leader_bars: topic-free container machinery visual Discover card.
  // Checked before legacy `buildRoundupCardModel` so empty legacy `footer` never drops the card.
  if ((isMachinerySlice1Enabled() || contract?.machinery_card?.form_id === "leader_bars") && contract?.machinery_card) {
    return (
      <div data-testid="roundup-card-slot">
        {renderProposalBadge()}
        <MachineryDiscoverCard card={contract.machinery_card} items={items} />
        {renderProposalBar()}
        {!previewOnly && (
          <div className="mt-[10px]">
            <BundleActionBar
              items={items}
              title={destination?.shortName || destination?.name || contract.machinery_card.title || title}
              sharedQuestion={destination?.shortName || destination?.name || contract.machinery_card.title || title}
              storyKey={storyKey ?? bundleId}
              setId={canonicalSetId}
              positionIndex={positionIndex}
              sharePath={destination?.href ?? null}
              shareContentType="collection"
              shareItemId={publicContainerSlug(collectionRef?.slug || canonicalSetId)}
              isSingleComparison={Boolean(destination?.shortName)}
              onDismiss={onDismiss}
            />
          </div>
        )}
      </div>
    );
  }

  // Recheck explanation fact expiry against the current clock on every render,
  // not the mount-frozen clock used by PriceAgeMark (#16555).
  const explanationNowMs = nowMs ?? Date.now();
  const { model } = buildRoundupCardModel(title, contract, now, {
    explanationNowMs,
    liveItems: items,
  });
  if (!model) return null;

  const label = `${model.title}.${model.explanation ? ` ${model.explanation}` : ""} ${model.rows
    .map((r) => `${r.label}, ${r.marker === "<" ? "under " : r.marker === ">" ? "over " : ""}${r.digits}%`)
    .join("; ")}.${model.countLine ? ` ${model.countLine}.` : ""} ${model.footer}`;

  const innerContent = (
    <>
      <RoundupHeader
        kicker={model.kicker}
        tag={model.tag}
        title={model.title}
        subtitle={model.subtitle}
        longHeadline={model.longHeadline}
      />
      {model.explanation ? (
        <p
          data-testid="roundup-collection-explanation"
          className="-mt-[4px] rounded-xl border border-surface-border bg-surface-elevated/60 px-3 py-2 text-[13px] leading-[1.45] text-text-secondary-strong"
        >
          {model.explanation}
        </p>
      ) : null}
      {model.presentation === "strip" ? (
        <div className="roundup-strip-container">
          <div className="roundup-strip-grid -mx-2 grid grid-cols-3 gap-1" data-testid="roundup-rows" data-presentation="strip">
            {model.rows.map((row) => (
              <div
                key={row.marketId}
                className="roundup-strip-box flex min-w-0 flex-col justify-between rounded-xl border border-surface-border bg-surface-elevated/40 px-[3px] py-2.5"
                data-testid="roundup-row"
                data-market-id={row.marketId}
              >
                <div className="min-w-0" data-testid="roundup-row-label">
                  <div className="roundup-strip-opponent whitespace-normal break-words text-[13px] font-medium leading-[1.25] tracking-[-0.025em] text-text-primary">
                    {row.opponentLabel ?? row.label}
                  </div>
                  {row.dateLabel ? (
                    <div className="roundup-strip-date mt-0.5 whitespace-nowrap text-[11.5px] leading-[1.2] text-text-secondary">
                      {compactStripDateLabel(row.dateLabel)}
                    </div>
                  ) : null}
                </div>
                <div className="mt-2.5">
                  <div className="flex flex-wrap items-baseline justify-between gap-x-1 gap-y-0.5">
                    <span className="font-mono text-[18px] font-bold leading-[1.15] tracking-[-0.03em] text-text-primary tabular-nums">
                      {row.marker}
                      {row.digits}
                      <small className="ml-px text-[0.6em] font-medium tracking-normal text-text-secondary">%</small>
                    </span>
                    {row.rowMark ? (
                      <PriceAgeMark observedAt={row.observedAt} nowMs={now} cadence={row.cadence} scope="row" />
                    ) : null}
                  </div>
                  <span
                    className="mt-1.5 block h-[5px] overflow-hidden rounded-[3px] bg-surface-elevated"
                    aria-hidden="true"
                  >
                    <i
                      className="block h-full min-w-[3px] rounded-r-[3px] bg-[var(--series-1)]"
                      style={{ width: `${Math.max(0, Math.min(1, row.fill)) * 100}%` }}
                      data-testid="roundup-row-bar"
                    />
                  </span>
                </div>
              </div>
            ))}
          </div>
        </div>
      ) : (
        <div className="grid gap-[14px]" data-testid="roundup-rows">
          {(() => {
            const anyPoster = model.rows.some((r) => Boolean(verifiedFilmPosterUrl(r.posterArt)));
            return model.rows.map((row) => (
              <RoundupRow key={row.marketId} row={row} nowMs={now} reservePosterSlot={anyPoster} />
            ));
          })()}
        </div>
      )}
      {model.countLine ? (
        <div className="text-[12px] text-text-secondary" data-testid="roundup-count-line">
          {model.countLine}
        </div>
      ) : null}
      <div
        className="flex items-center justify-between gap-2 border-t border-surface-border pt-[10px] text-[11.5px] text-text-secondary"
        data-testid="roundup-footer"
      >
        <span>{model.footer}</span>
        {model.cardMarkObservedAt ? (
          <PriceAgeMark observedAt={model.cardMarkObservedAt} nowMs={now} cadence={model.cadence} scope="card" />
        ) : null}
      </div>
    </>
  );

  if (previewOnly) {
    return (
      <div data-testid="roundup-card-slot">
        <div
          aria-label={label}
          data-testid="roundup-card"
          data-bundle-id={bundleId}
          className="grid min-w-0 gap-[14px] rounded-2xl border border-surface-border bg-surface-card pb-[13px] pl-[18px] pr-[18px] pt-[18px] text-left"
        >
          {innerContent}
        </div>
      </div>
    );
  }

  return (
    <div data-testid="roundup-card-slot">
      <Link
        href={destination!.href}
        onClick={() => rememberThemeCollectionReturn(bundleId, false)}
        aria-label={label}
        data-testid="roundup-card"
        data-bundle-id={bundleId}
        className="grid min-w-0 gap-[14px] rounded-2xl border border-surface-border bg-surface-card pb-[13px] pl-[18px] pr-[18px] pt-[18px] text-left no-underline focus:outline-none focus-visible:ring-2 focus-visible:ring-[var(--series-1)]"
      >
        {innerContent}
      </Link>
      <div className="mt-[10px]">
        <BundleActionBar
          items={items}
          title={destination?.shortName || destination?.name || model.title}
          sharedQuestion={destination?.shortName || destination?.name || model.title}
          storyKey={storyKey ?? bundleId}
          setId={canonicalSetId}
          positionIndex={positionIndex}
          sharePath={destination?.href ?? null}
          shareContentType="collection"
          shareItemId={publicContainerSlug(collectionRef?.slug || canonicalSetId)}
          isSingleComparison={Boolean(destination?.shortName)}
          onDismiss={onDismiss}
        />
      </div>
    </div>
  );
}
