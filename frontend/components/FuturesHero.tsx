"use client";

import { formatProbabilityPercent, probabilityParts } from "@/lib/probabilityDisplay";
import { renderedPercent } from "@/lib/renderedPercent";
import { noResultLabel } from "@/lib/settledResultDisplay";
import {
  ATLAS_STATE_COPY,
  formatAtlasMarketHeading,
} from "@/components/atlas/atlasStateCopy";

interface FuturesHeroProps {
  name: string;
  probability: number | null;
  /**
   * #8482 — the integer the featured outcome's ROW prints, when the page has
   * already decided it (`renderedById` on a two-outcome market). The hero is the
   * same outcome as that row, so it prints the row's number rather than rounding
   * a second time. Absent ⇒ `renderedPercent(probability)`, the rule the row's
   * own fallback (`probabilityParts`) uses.
   */
  rendered?: number | null;
  outcomeName?: string;
  movement?: number | null;
  /**
   * UX-P233 (board item 11) — the window the `movement` figure covers, e.g.
   * "last move · Aug 28". The pill used to render a bare `↓ 71.5 pts` with no
   * baseline at all, directly above a caption reading "Amazon up 13.5 pts from
   * opening" — two true numbers about one outcome that read as a contradiction.
   * Built by `movementWindowLabel` in `lib/futuresDetailDisplay`, which is also
   * where the reason it may never say "24h" is written down.
   *
   * This prop already existed and was never passed by any caller.
   */
  movementLabel?: string;
  sourceCount?: number;
  /**
   * #10224 — the displayed outcome's ACTUAL contributors, already labelled
   * ("Sportsbooks", "Kalshi", "Polymarket"), on a verified title page. When
   * present it replaces `sourceCount`'s "Aggregated from N sources": one label
   * reads "From Kalshi" (never a fake aggregate), several read "Aggregated from …",
   * none prints no footer. Absent ⇒ the source-mode footer, unchanged.
   */
  sourceLabels?: string[];
  resolveDate?: string;
  categoryEmoji?: string;
  categoryLabel?: string;
  sparklinePoints?: number[];
  isMultiOutcome?: boolean;
  /** #883 L2-49: resolved (settled) market. Suppresses the live movement pill
   *  and labels the featured outcome as the final result, so a settled market
   *  never reads like an ongoing "58%". */
  resolved?: boolean;
  /** Whether the featured outcome won (for the resolved chip styling). */
  resolvedWon?: boolean;
  /** Whether the featured outcome explicitly lost on a 1-leg or 2-leg settled market. */
  resolvedLost?: boolean;
  /** #698 — the board is settled but no row states a result (e.g. a 50/50 last
   *  price on both legs). The lifecycle chip stays RESOLVED and one neutral
   *  "Result unknown" sits beside it; nobody is crowned and no live % returns. */
  resultUnknown?: boolean;
  /** #12656 (175: A) — with `resultUnknown`: the venue voided the market, so the
   *  words are "Voided · neither side won". */
  voided?: boolean;
  /** The market is closed and nobody is confirmed to have won it, so it says
   *  "Closed" where a settled one says "Resolved" or "Settled". */
  winnerUnconfirmed?: boolean;
  /** #883 Step F1 — opt into the Nov 3 futures atlas headline (`?atlas=1`). */
  atlas?: boolean;
  /** The outcomes disclosure may supply the missing-probability label. */
  showMissingProbability?: boolean;
  /** Opening probability of the featured outcome (withheld when multi-venue per #12043). */
  openingProbability?: number | null;
  /** Decided integer for `openingProbability` from `renderedById`. */
  renderedOpening?: number | null;
  /** Formatted PT scheduled resolution label (`Scheduled resolution <date PT>`). */
  scheduledResolutionLabel?: string | null;
  /** Formatted PT observation timestamp for the lead reading. */
  lastObservedLabel?: string | null;
  /** Opens the shared `AtlasDetailsSheet`. */
  onOpenDetails?: () => void;
}

export function FuturesHero({
  name,
  probability,
  rendered,
  outcomeName,
  movement,
  movementLabel,
  sourceCount,
  sourceLabels,
  resolveDate,
  categoryEmoji,
  categoryLabel,
  sparklinePoints,
  isMultiOutcome,
  resolved = false,
  resolvedWon,
  resolvedLost = false,
  resultUnknown = false,
  voided = false,
  winnerUnconfirmed = false,
  atlas = false,
  showMissingProbability = true,
  openingProbability = null,
  renderedOpening = null,
  scheduledResolutionLabel = null,
  lastObservedLabel = null,
  onOpenDetails,
}: FuturesHeroProps) {
  // #8482 — `Math.round(p * 100)` here printed 57 over a row printing 58 for a
  // wire 0.575 (`/futures/61318328`): the #3867 half-point case. The number is
  // the row's, and never exists without a probability behind it.
  const pct =
    probability == null
      ? null
      : rendered != null && Number.isFinite(rendered)
        ? rendered
        : renderedPercent(probability);
  // #9576 — the numeral printed `pct` bare, so a still-trading 0.995 read
  // `100%` in the hero while its own All Outcomes row and the /weather card that
  // links here both read `>99%` (`/futures/59699693`, Hurricane Polo). The row
  // integer is still the one printed; the boundary rule runs on the PROBABILITY
  // (`probabilityParts`, the rule the rows and the event hero use), and the
  // marker is its own span so the 64px numeral keeps its digits-only testid.
  const parts = probability == null ? null : probabilityParts(probability, { rendered: pct });
  const movementUp = movement != null && movement > 0;
  // Resolved markets show the final result, not a live movement pill.
  const movementStr =
    !resolved && movement != null && Math.abs(movement) >= 0.1
      ? `${movementUp ? "↑" : "↓"} ${Math.abs(movement).toFixed(1)} points`
      : null;
  const noWinnerChip = winnerUnconfirmed ? "Closed" : "Resolved";

  if (atlas) {
    const isMultiVenue =
      (sourceCount ?? 1) > 1 || (sourceLabels != null && sourceLabels.length > 1);
    const showSettledOpening =
      resolved &&
      !isMultiVenue &&
      openingProbability != null &&
      Number.isFinite(openingProbability);
    const cleanHeading = formatAtlasMarketHeading(name) || name;
    const resolutionText = !resolved ? scheduledResolutionLabel || resolveDate || null : null;

    return (
      <div className="mb-6" data-testid="atlas-futures-hero">
        <div className="mb-2 flex items-center justify-between gap-3">
          <div className="flex items-center gap-1.5 text-[12px] font-medium text-text-secondary">
            {categoryLabel && <span>{categoryLabel}</span>}
            {categoryLabel && <span aria-hidden="true">·</span>}
            <span>{!resolved ? "Recorded" : winnerUnconfirmed ? "Closed" : "Settled"}</span>
          </div>
          {onOpenDetails && (
            <button
              type="button"
              onClick={onOpenDetails}
              aria-label="Market details"
              data-testid="atlas-details-trigger"
              className="inline-flex items-center gap-1 rounded-full border border-surface-border bg-surface-card px-2.5 py-1 text-xs font-medium text-text-secondary transition-colors hover:text-text-primary"
            >
              <span aria-hidden="true">ⓘ</span>
              <span>Details</span>
            </button>
          )}
        </div>

        {resolved ? (
          <div
            data-testid="atlas-futures-headline-lead"
            className="flex flex-wrap items-baseline gap-x-2.5 gap-y-1"
          >
            <span
              data-testid="hero-resolved-chip"
              className={
                resolvedWon
                  ? "text-[24px] sm:text-[28px] font-bold tracking-tight leading-tight text-accent-live"
                  : resolvedLost
                    ? "text-[24px] sm:text-[28px] font-bold tracking-tight leading-tight text-text-secondary"
                    : "rounded bg-text-muted/15 px-2 py-0.5 text-xs font-semibold uppercase tracking-wide text-text-secondary"
              }
            >
              {resolvedWon
                ? ATLAS_STATE_COPY.wonWithCheck
                : resolvedLost
                  ? ATLAS_STATE_COPY.lostWithCross
                  : noWinnerChip}
            </span>
            {outcomeName && (
              <span
                data-testid="hero-resolved-name"
                className="text-[24px] sm:text-[28px] font-bold tracking-tight leading-tight text-text-primary break-words"
              >
                {outcomeName}
              </span>
            )}
            {resultUnknown && !resolvedWon && !resolvedLost && (
              <span
                data-testid="hero-result-unknown"
                className="text-[13px] text-text-secondary"
              >
                {noResultLabel(voided)}
              </span>
            )}
          </div>
        ) : (
          <div
            data-testid="atlas-futures-headline-lead"
            className="flex flex-wrap items-baseline gap-x-3 gap-y-1"
          >
            {pct != null && parts != null ? (
              <div className="flex items-baseline gap-[1px] font-bold tracking-[-0.03em] text-text-primary tabular-nums leading-none">
                {parts.marker && (
                  <span
                    data-testid="hero-percent-marker"
                    className="mr-0.5 text-[22px] sm:text-[26px]"
                  >
                    {parts.marker}
                  </span>
                )}
                <span
                  data-testid="hero-percent"
                  className="text-[38px] sm:text-[44px]"
                >
                  {parts.digits}
                </span>
                <span className="text-[22px] sm:text-[26px]">%</span>
              </div>
            ) : showMissingProbability && (
              <span
                data-testid="atlas-no-recent-price"
                className="text-[20px] sm:text-[22px] font-semibold tracking-tight text-text-secondary"
              >
                {ATLAS_STATE_COPY.noRecentPrice}
              </span>
            )}
            {outcomeName && (
              <span
                data-testid="hero-outcome-name"
                className="text-[21px] sm:text-[25px] font-semibold tracking-tight leading-tight text-text-primary break-words"
              >
                {outcomeName}
              </span>
            )}
          </div>
        )}

        <h1
          data-testid="atlas-headline-title"
          className="mt-1.5 max-w-2xl text-[16px] sm:text-[17px] font-medium leading-snug tracking-tight text-text-secondary"
        >
          {cleanHeading}
        </h1>

        <div
          data-testid="atlas-headline-context"
          className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1 text-[13px] text-text-secondary"
        >
          {showSettledOpening && (
            <span data-testid="atlas-opening-chance">
              Opening chance{" "}
              <strong className="font-semibold text-text-primary tabular-nums">
                {formatProbabilityPercent(openingProbability!, {
                  rendered: renderedOpening,
                })}
              </strong>
            </span>
          )}
          {!resolved && lastObservedLabel && (
            <span data-testid="atlas-recorded-at">
              Recorded {lastObservedLabel}
            </span>
          )}
          {!resolved && resolutionText && (
            <span data-testid="atlas-scheduled-resolution">
              {resolutionText}
            </span>
          )}
          {!resolved && movementStr && (
            <span
              data-testid="hero-movement"
              className={`inline-flex items-center rounded-full px-2 py-0.5 font-mono text-[12px] font-bold ${
                movementUp
                  ? "bg-accent-live/15 text-accent-live"
                  : "bg-accent-danger/15 text-accent-danger"
              }`}
            >
              {movementStr}
            </span>
          )}
          {!resolved && movementStr && movementLabel && (
            <span
              data-testid="hero-movement-window"
              className="text-[11px] text-text-muted"
            >
              {movementLabel}
            </span>
          )}
        </div>

        {sourceLabels && sourceLabels.length > 0 && (
          <div
            data-testid="hero-contributors"
            className="mt-3 flex items-center gap-2 border-t border-surface-border pt-3 text-[12px] text-text-secondary"
          >
            <span>
              {sourceLabels.length === 1 ? "From " : "Aggregated from "}
              <strong className="font-semibold text-text-primary">
                {sourceLabels.join(" · ")}
              </strong>
            </span>
          </div>
        )}
      </div>
    );
  }

  return (
    <div className="mb-6">
      {/* Category breadcrumb */}
      {categoryLabel && (
        <div className="flex items-center gap-2 mb-3 text-[11px] text-text-muted tracking-wide">
          {categoryEmoji && <span>{categoryEmoji}</span>}
          <span className="uppercase font-semibold tracking-[0.04em]">{categoryLabel}</span>
        </div>
      )}

      {/* Market title */}
      <h1 className="text-xl font-semibold leading-snug text-text-primary tracking-tight mb-4 max-w-2xl">
        {name}
      </h1>

      {/* Resolved hero (#883 L2-53, Alex ruling): the winner name + "Won" chip is
          the story — NO big percentage on a settled market (the last-traded price
          read as a bug). The price journey stays in the trend chart below. */}
      {resolved && (
        <div className="mb-3">
          <div className="flex items-center gap-2 flex-wrap">
            {/* #6301 — the settled hero's crowned name, addressable. The loser's
                name is legitimately printed in the results table three inches
                below, so a whole-page assertion cannot tell "the hero declined to
                crown anyone" from "the row is on the page somewhere" — the guard
                has to be able to ask THIS element. Same convention as
                `hero-movement` above. */}
            {outcomeName && (
              <span
                data-testid="hero-resolved-name"
                className="text-2xl font-semibold text-text-primary tracking-tight"
              >
                {outcomeName}
              </span>
            )}
            <span
              data-testid="hero-resolved-chip"
              className={`text-[11px] font-semibold uppercase tracking-wide px-1.5 py-0.5 rounded ${
                resolvedWon
                  ? "bg-accent-live/15 text-accent-live"
                  : "bg-text-muted/15 text-text-secondary"
              }`}
            >
              {resolvedWon ? "Won" : noWinnerChip}
            </span>
            {resultUnknown && !resolvedWon && (
              <span
                data-testid="hero-result-unknown"
                className="text-[13px] text-text-secondary"
              >
                {noResultLabel(voided)}
              </span>
            )}
          </div>
          {/* Upset note (pure copy, no new data): a low last price before winning. */}
          {resolvedWon && pct != null && pct < 25 && (
            <p className="text-[13px] text-text-secondary mt-1.5">Markets gave this just {formatProbabilityPercent(probability as number, { rendered: pct })}.</p>
          )}
        </div>
      )}

      {/* Live probability hero (big blended number) — unresolved markets only.
          Hero C (L2-161, the design's declared ships variant): when the hero
          outcome's recent history is available, the 7-day curve sits *behind*
          the 64px numeral as ambient texture (area fill + faint line), hinting
          at the trend chart below without competing with it. The number stays
          the loudest thing on the page. Falls back cleanly to a plain numeral
          when there's no usable series. Ambient uses accent-brand — the single
          blended line, never a per-source overlay (blend-only ruling). */}
      {!resolved && pct != null && (
        <>
          {sparklinePoints && sparklinePoints.length >= 3 ? (
            /* #6760 — THE NUMERAL AND THE OUTCOME NAME USED TO BE DRAWN ON TOP OF
               EACH OTHER, and neither could be read. The box held two independently
               `absolute` children — the numeral at `left-0` and a right-anchored
               column carrying the movement pill AND the outcome name — with no
               width constraint on either. An outcome name long enough to wrap runs
               the full width of the box, so on a live tennis market whose outcome
               name repeats the whole question the reader got `Sao Pa100%pen: Suzan
               Lamens…` (measured: 5,075px² of intersection at 390px, and Chromium's
               own hit test answers "name" at 16 of 24 points sampled INSIDE the
               numeral's box).

               Two changes, and the second is the one that closes the class:
               (a) the outcome name moves OUT of the absolute layer and into normal
                   flow below the box, which is exactly where the plain variant a few
                   lines down has always put it — the two renderings now agree, and a
                   name of any length simply wraps under a full-width line;
               (b) what remains in the box — the numeral and the short movement
                   column — is laid out as a FLEX ROW inside one absolutely
                   positioned strip. Two flex siblings cannot occupy the same pixels,
                   so this is not "the label is short enough today", it is a shape
                   that has no overlap state to regress into. */
            <>
              <div className={`relative h-[96px] ${outcomeName ? "mb-2" : "mb-3"}`}>
                <AmbientHistory points={sparklinePoints} />
                <div className="absolute inset-x-0 bottom-1 flex items-end justify-between gap-3">
                  <div className="shrink-0 flex items-baseline gap-[1px] font-mono font-bold tracking-[-0.045em] text-text-primary leading-none">
                    {parts?.marker && (
                      <span data-testid="hero-percent-marker" className="text-[28px] mr-0.5">
                        {parts.marker}
                      </span>
                    )}
                    <span data-testid="hero-percent" className="text-[64px]">{parts?.digits ?? pct}</span>
                    <span className="text-[28px]">%</span>
                  </div>
                  {movementStr && (
                    <span className="min-w-0 flex flex-col items-end gap-0.5 pb-1">
                      <span
                        data-testid="hero-movement"
                        className={`inline-flex items-center font-mono text-[13px] font-bold px-2 py-0.5 rounded-full ${
                          movementUp
                            ? "text-accent-live bg-accent-live/15"
                            : "text-accent-danger bg-accent-danger/15"
                        }`}
                      >
                        {movementStr}
                      </span>
                      {movementLabel && (
                        <span
                          data-testid="hero-movement-window"
                          className="text-[11px] text-text-muted"
                        >
                          {movementLabel}
                        </span>
                      )}
                    </span>
                  )}
                </div>
              </div>
              {outcomeName && (
                <div
                  data-testid="hero-outcome-name"
                  className="text-[13px] font-semibold text-text-primary mb-3"
                >
                  {outcomeName}
                </div>
              )}
            </>
          ) : (
            <div className="flex items-end justify-between mb-3">
              <div>
                <div className="flex items-baseline gap-[1px] font-mono font-bold tracking-[-0.045em] text-text-primary leading-none">
                  {parts?.marker && (
                    <span data-testid="hero-percent-marker" className="text-[28px] mr-0.5">
                      {parts.marker}
                    </span>
                  )}
                  <span data-testid="hero-percent" className="text-[64px]">{parts?.digits ?? pct}</span>
                  <span className="text-[28px]">%</span>
                </div>
                <div className="flex items-center gap-2 mt-2 flex-wrap">
                  {outcomeName && (
                    /* #6760: addressable in BOTH renderings. UX-P233's guard was
                       written against the plain variant only and a mutation battery
                       renaming the ambient one survived every assertion in the file
                       — when a state changes how a component renders, the testid
                       has to exist on each rendering or a guard can only reach one. */
                    <span
                      data-testid="hero-outcome-name"
                      className="text-[13px] font-semibold text-text-primary"
                    >
                      {outcomeName}
                    </span>
                  )}
                  {movementStr && (
                    <span
                      data-testid="hero-movement"
                      className={`inline-flex items-center font-mono text-[12px] font-bold px-2 py-0.5 rounded-full ${
                        movementUp
                          ? "text-accent-live bg-accent-live/15"
                          : "text-accent-danger bg-accent-danger/15"
                      }`}
                    >
                      {movementStr}
                    </span>
                  )}
                  {movementStr && movementLabel && (
                    <span
                      data-testid="hero-movement-window"
                      className="text-[11px] text-text-muted"
                    >
                      {movementLabel}
                    </span>
                  )}
                </div>
              </div>
            </div>
          )}
        </>
      )}

      {/* Yes/No probability bar — live only (a settled market shows no live bar) */}
      {!resolved && pct != null && !isMultiOutcome && (
        <div className="flex h-[9px] gap-0.5 mb-2">
          <div
            className="rounded-full bg-accent-brand shadow-inner"
            style={{ width: `${pct}%` }}
          />
          <div className="rounded-full bg-text-muted/30 flex-1" />
        </div>
      )}

      {/* #10224 — verified title: the shown outcome's own contributors. */}
      {sourceLabels && sourceLabels.length > 0 && (
        <div
          data-testid="hero-contributors"
          className="flex items-center gap-2 mt-4 pt-3.5 border-t border-surface-border"
        >
          <div className="flex gap-[2px]">
            {sourceLabels.slice(0, 5).map((label, i) => (
              <span
                key={label}
                className="w-[5px] h-[5px] rounded-full bg-accent-futures"
                style={{ opacity: 1 - i * 0.2 }}
              />
            ))}
          </div>
          <span className="text-[12px] text-text-secondary">
            {sourceLabels.length === 1 ? "From " : "Aggregated from "}
            <strong className="text-text-primary font-semibold">{sourceLabels.join(" · ")}</strong>
          </span>
        </div>
      )}

      {/* Source aggregation footer */}
      {!sourceLabels && sourceCount != null && sourceCount > 0 && (
        <div className="flex items-center gap-2 mt-4 pt-3.5 border-t border-surface-border">
          <div className="flex gap-[2px]">
            {Array.from({ length: Math.min(sourceCount, 5) }).map((_, i) => (
              <span
                key={i}
                className="w-[5px] h-[5px] rounded-full bg-accent-futures"
                style={{ opacity: 1 - i * 0.2 }}
              />
            ))}
          </div>
          <span className="text-[12px] text-text-secondary">
            Aggregated from <strong className="text-text-primary font-semibold">{sourceCount} sources</strong>
          </span>
        </div>
      )}

      {/* Resolution date */}
      {resolveDate && (
        <div className="text-[11px] text-text-muted mt-2">{resolveDate}</div>
      )}
    </div>
  );
}

/**
 * Ambient history layer (L2-161, Hero C). The hero outcome's recent probability
 * curve as quiet texture behind the numeral: a faint area fill + a 50%-opacity
 * line on a fixed 0–1 domain (no auto-scale — movement stays honestly
 * proportional, matching the trend chart's fixed-axis principle). accent-brand,
 * single blended line. Renders nothing below 3 points.
 */
function AmbientHistory({ points }: { points: number[] }) {
  if (points.length < 3) return null;
  const W = 392;
  const H = 96;
  const n = points.length;
  // Fixed 0–1 domain (top padding so the peak never clips the numeral baseline).
  const top = 8;
  const usable = H - top;
  const xy = points.map((p, i) => {
    const x = (i / (n - 1)) * W;
    const y = top + (1 - Math.min(1, Math.max(0, p))) * usable;
    return [x, y] as const;
  });
  const line = xy.map(([x, y], i) => `${i === 0 ? "M" : "L"}${x.toFixed(1)},${y.toFixed(1)}`).join(" ");
  const area = `${line} L${W},${H} L0,${H} Z`;
  return (
    <svg
      viewBox={`0 0 ${W} ${H}`}
      preserveAspectRatio="none"
      className="absolute inset-0 w-full h-full overflow-visible"
      aria-hidden
    >
      <path d={area} fill="var(--accent-brand)" fillOpacity={0.07} />
      <path
        d={line}
        fill="none"
        stroke="var(--accent-brand)"
        strokeOpacity={0.5}
        strokeWidth={1.5}
        strokeLinecap="round"
        strokeLinejoin="round"
        vectorEffect="non-scaling-stroke"
      />
    </svg>
  );
}
