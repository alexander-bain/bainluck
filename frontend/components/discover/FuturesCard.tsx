"use client";

import { useState, useEffect } from "react";
import Link from "next/link";
import { BarChart3 } from "lucide-react";
import {
  buildLadderShareText,
  buildMarketShareSentence,
  buildOutgoingShareUrl,
  formatOpenShareProbability,
  pickMarketShareOutcome,
} from "@/lib/share";
import type { LadderKind } from "@/lib/share";
import { marketEventKey, eventPath } from "@/lib/eventKey";
import { printsAPercent } from "@/lib/discover/leaderOrder";
import { boardRowRanks, futuresBoardRemainderLabel, futuresDistributionBoard, futuresDistributionDatesByLabel, servedPercentFor } from "@/lib/discover/futuresBoard";
import { hasUnresolvedTitleDateLeg, heroOutcome, titleNamedDateLeg } from "@/lib/discover/heroOutcome";
import type { HeroCandidate } from "@/lib/discover/heroOutcome";
import { answerIsBareQuantity, answerIsNegative, captionIsAboutAnotherLeg, captionRepeatsAnswer, rowAnswerLabel } from "@/lib/discover/rowAnswerLabel";
import { titleNamedChoices } from "@/lib/discover/titleNamedChoices";
import { buildHeroSrcSet, HERO_IMAGE_SIZES } from "@/lib/discover/heroSrcSet";
import { resolveDiscoverFuturesVisual } from "@/lib/discover/discoverEntityVisual";
import { posterImageIdentityKey, verifiedFilmPosterUrl } from "@/lib/discover/filmPosterArt";
import { FilmPosterThumb } from "./FilmPosterThumb";
import { RowTeamLogo } from "./RowTeamLogo";
import { teamBarColor, teamLogoUrl } from "@/lib/discover/rankedRowArt";
import { formatProbabilityPercent, formatMovementPointsLikeSentence, movementPoints } from "@/lib/probabilityDisplay";
import { renderedLeaderPercent } from "@/lib/renderedPercent";
import { twoOutcomePair } from "@/lib/twoOutcomeDisplay";
import type { FeedItem, FeedFuturesData } from "@/lib/types";
import { CATEGORY_GRADIENTS, getCat } from "./constants";
import { compactOutcomeName, feedContextSnippet, feedExpandedContext, resolvesLabel } from "./utils";
// `AnimatedProbability` was imported here and never used — dead on master too,
// but CodeQL bills a pre-existing alert as NEW once you touch its line, so it
// surfaced on this diff. Dropped rather than carried (note-level, no security
// severity; it was never a merge blocker either way).
import { DismissBtn, TrendBadge, TemporalBadge, ActionBar, MovementBadge, ExpandableContextText, SignalBars, ForYouChip, dismissCornerPad } from "./shared";
import { QuietFillPercentBox } from "./QuietFillPercentBox";
import { forYouCue } from "@/lib/discover/forYouCue";
import QuantityGroup from "../QuantityGroup";
import type { ActionBarProps, CardActionCallbacks } from "./types";
import { HERO_PROBABILITY_HINT } from "@/lib/discoverFirstRun";
import { normalizeTier, probabilityAuthorityClass } from "@/lib/confidence";

function hasThresholdLadder(data: FeedFuturesData): boolean {
  const card = (
    data as FeedFuturesData & {
      discover_card?: { threshold_points?: unknown[] | null } | null;
    }
  ).discover_card;
  return (card?.threshold_points?.length ?? 0) >= 2;
}

// Deterministic exposure hash — the same char-fold the card has always used,
// factored out so the SSR/first-render seed and the post-mount session
// assignment share one implementation (L2-199).
function computeVariantB(id: number, session: string): boolean {
  const seed = `${session}_${id}`;
  const hash = Array.from(seed).reduce((h, c) => ((h << 5) - h + c.charCodeAt(0)) | 0, 0);
  return Math.abs(hash) % 2 === 0;
}

// Read the persisted Discover session id WITHOUT creating one — preserving the
// existing A/B allocation intent (anon users hash under "anon", exactly as the
// old render-time `localStorage.getItem` did). Guarded so blocked storage
// returns the stable fallback instead of throwing (L2-199).
function readSessionSeed(): string {
  if (typeof window === "undefined") return "anon";
  try {
    return localStorage.getItem("bainluck_session_id") || "anon";
  } catch {
    return "anon";
  }
}

/**
 * How big a 24h move must be, IN POINTS, before the hero slot shows it.
 *
 * UX-P048 (#1695): this is the pre-existing bar, unchanged in value — it was
 * spelled `>= 0.1` against a wire fraction, which is 10 points. It is named and
 * expressed in points here because the surrounding `toFixed(1)` made it read as
 * a tenth of a point, and that ambiguity is what let the scale bug live.
 *
 * Deliberately NOT reconciled with `MovementBadge`'s 2-point floor
 * (`shared.tsx`). Two surfaces may honestly want different bars, and the
 * measurement that would settle it is on #1695: at 10 points, 20 of 21 cards
 * carrying a real move show nothing. That is a design call, not this fix.
 */
const HERO_MIN_MOVEMENT_POINTS = 10;

/**
 * #11499 — the darkening layer over a hero PHOTO. The old layer faded to 4% by
 * 55% of the height, measured from the bottom, but the 38px number sits in the
 * bottom ~35–45%, so on a light photo it was nearly gone behind the digits.
 * The House card's white 91% over a pale wall read at ~1.4:1.
 *
 * The dense stops are in PIXELS from the bottom, so they follow the number
 * block, not the card's height (16:10 at 390px is ~224px tall; a four-column
 * desktop slot is ~187px). 88px covers padding + name line + hint line + the
 * digits. At 0.55 the darkest photo pixel behind the digits (pure white) reads
 * rgb(115), so white is 4.7:1 and the `opacity-80` moderate tier is 3.7:1.
 * Above the block the layer fades back to the old 4% by 150px, so the top of a
 * dark photo gets no darker than it was.
 */
export const HERO_NUMBER_BLOCK_PX = 88;
export const PHOTO_HERO_SCRIM =
  "linear-gradient(to top, rgba(0,0,0,0.65) 0px, rgba(0,0,0,0.55) 88px, rgba(0,0,0,0.04) 150px, rgba(0,0,0,0.04) 55%, rgba(0,0,0,0.22))";
/** No photo: the category gradient is already dark, so its layer is unchanged. */
export const PLAIN_HERO_SCRIM =
  "linear-gradient(to top, rgba(0,0,0,0.6), rgba(0,0,0,0.04) 55%, rgba(0,0,0,0.22))";

// A row of `discover_card.distribution_outcomes` is `FuturesBoardRow`, declared
// beside the rule that selects the rows (#8025) rather than twice, once per card.

interface FuturesCardProps extends CardActionCallbacks {
  item: FeedItem;
  data: FeedFuturesData;
  liked: boolean;
  setLiked: (v: boolean) => void;
  onDismiss?: () => void;
  trending: boolean;
  /**
   * Queue 309 Item 2 — label the hero percentage for a first-run reader who has
   * never been told what these numbers are. The page owns the cohort decision;
   * the card stays presentational and just renders what it is handed.
   */
  showProbabilityHint?: boolean;
  /**
   * UX-P234 (board item 16) — Alex: *"on the web Discover feed there is no
   * indication a card can be pinned at all."* It could not be: this card had no
   * pin of any kind, while the SAME market was pinnable from search, my-stuff and
   * preferences.
   *
   * 🔴 A PROP, NOT A HOOK, AND THE FIRST DRAFT GOT THIS WRONG. Calling
   * `usePinnedFutures()` in here reaches `useAuthContext`, which THROWS outside an
   * `AuthProvider` — it took down TEN existing suites that render this card in
   * isolation. It also contradicts the convention `DiscoverCard` states in its own
   * docblock: *"Cards stay presentational … never behind a storage read in here."*
   * The page owns the store and hands the binding down, exactly as
   * `components/FuturesCard.tsx` has always done with `isPinned` / `onPinToggle`.
   *
   * Optional: a caller that passes nothing renders no pin and is byte-identical.
   */
  pin?: ActionBarProps["pin"];
}

/** Assigned results only. Expired dates and extreme quotes are still forecasts. */
function assignedFuturesResult(data: FeedFuturesData): string | null {
  const winner = data.winner?.trim();
  const terminal = data.resolved === true || !!winner ||
    ["closed", "resolved", "settled", "finalized", "final"].includes((data.status ?? "").toLowerCase());
  return terminal ? winner || "Resolved" : null;
}

export function FuturesCard({ item, data, liked, setLiked, onDismiss, trending, showProbabilityHint, onDetailClick, onShare, onContextExpand, onContextCollapse, pin }: FuturesCardProps) {
  const [showContext, setShowContext] = useState(false);
  const [showHeatmapContext, setShowHeatmapContext] = useState(false);
  // A/B variant: exposure-level assignment — hash(session + market) so each
  // market serves both variants across sessions and each session sees both.
  //
  // Hydration-safe (L2-199): the session id lives in localStorage, which is
  // undefined during SSR and can THROW when browser storage is blocked. The old
  // code read it during render, so (a) the server hashed "ssr_<id>" while the
  // client hashed the real session — server and first-hydration markup could
  // pick structurally DIFFERENT card variants, causing a React hydration
  // mismatch / subtree replacement / flicker — and (b) a storage-access throw
  // took down the whole card subtree. We now seed a hydration-stable default
  // ("anon") for SSR AND the first client render (the useState initializer runs
  // identically on both), then resolve the real session-scoped assignment in a
  // post-mount effect. The SSR body stays non-personalized (edge-cache safe),
  // and the assignment is stable after mount and across rerenders. `data-card-
  // variant` records the assigned variant for exposure analytics. Anon users
  // (no session id) hash under "anon" both before and after mount → no flip,
  // preserving the existing allocation intent exactly.
  const [variantB, setVariantB] = useState(() => computeVariantB(data.id, "anon"));
  useEffect(() => {
    setVariantB(computeVariantB(data.id, readSessionSeed()));
  }, [data.id]);
  const catStyle = getCat(data.llm_sport_category);
  const category = data.sport_name || data.llm_sport_category || "Markets";
  // UX-P238 — the hero speaks for the question, not for whichever side is
  // winning. `top_outcomes[0]` is the No side on a market whose answer is
  // "probably not", and this hero prints a bare number with no outcome label
  // under the title, so `Will "Onslaught" score at least 80?` headlined 88%
  // when the answer was 12%. `heroOutcome` returns the served headline
  // unchanged for every card that is not an explicit negation pair.
  const leader = heroOutcome(data.top_outcomes, data.name);
  const prob = leader?.probability ?? null;
  const resolveText = resolvesLabel(data.resolution_date);
  // #7872 — the caption is told what this card's eyebrow already says, so it
  // stops restating it as a vaguer window. All four variants below that render
  // `contextSnippet` render `resolveText` beside it (the heatmap variant renders
  // the eyebrow alone), so one component-level label is the honest answer here.
  const contextSnippet = feedContextSnippet(item, resolveText);
  const expandedContext = feedExpandedContext(item);
  const [imgErrored, setImgErrored] = useState(false);
  useEffect(() => {
    setImgErrored(false);
  }, [data.image_url]);
  const visual = resolveDiscoverFuturesVisual(data);
  const effectiveImageUrl = imgErrored ? null : visual.imageUrl;
  const hasImage = !!effectiveImageUrl;
  // LAT-P191 (#1636, ruling on latency-022 = option b). Pure function of the
  // url and the measured raster width, so SSR and hydration agree; `null` means
  // "no safe ladder", and the hero then renders exactly as it did before.
  //
  // LAT-P195 (#2614): `image_width` is the photo's TRUE width when the backfill
  // has reached it and null until then. Passing it through is the whole ship —
  // with it the ladder is derived from the pixels the photo has, without it
  // from the conservative bound the url can prove, which is today's behaviour.
  const heroSrcSet = effectiveImageUrl
    ? buildHeroSrcSet(effectiveImageUrl, data.image_width)
    : null;
  const headerSubjectBadge = effectiveImageUrl ? (
    <div className="h-9 w-9 shrink-0 overflow-hidden rounded-lg border border-surface-border bg-surface-elevated" aria-hidden="true">
      <img
        src={effectiveImageUrl}
        alt=""
        aria-hidden="true"
        loading="lazy"
        decoding="async"
        onError={() => setImgErrored(true)}
        className={visual.presentation === "logo" ? "h-full w-full object-contain p-1" : "h-full w-full object-cover object-top"}
        data-testid="futures-subject-avatar"
      />
    </div>
  ) : visual.kind !== "topic" ? (
    <div
      className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg font-mono text-[11px] font-bold tracking-tight text-white shadow-sm select-none"
      style={{ background: `linear-gradient(135deg, ${visual.monogram.bgHex}, ${visual.monogram.accentHex})` }}
      aria-hidden="true"
      data-testid="futures-subject-monogram"
    >
      {visual.monogram.initials}
    </div>
  ) : null;
  const outcomesAreDate = data.top_outcomes?.some((o) => /^(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)\w*\s+\d{1,2}/i.test(o.name));
  // L2-65: a winner-field market that IS an event concept (e.g. a tennis
  // tournament winner) links into the richer /event/[key] surface; everything
  // else stays on the futures market page.
  const conceptKey = marketEventKey(data);
  const detailHref = conceptKey ? eventPath(conceptKey) : `/futures/${data.id}`;
  const cue = forYouCue(item);
  const result = assignedFuturesResult(data);
  if (result) {
    return (
      <article className="relative overflow-hidden rounded-[10px] border border-surface-border bg-surface-card p-4 shadow-md" aria-label={`${data.name} — resolved`} data-card-format="resolved">
        <DismissBtn onDismiss={onDismiss} />
        {cue && <div className="mb-2"><ForYouChip cue={cue} /></div>}
        <div className={`text-[10px] font-semibold uppercase tracking-[0.04em] text-text-muted ${dismissCornerPad(onDismiss)}`}>Resolved</div>
        <Link href={detailHref} onClick={onDetailClick} className="block group mt-2">
          <h3 className="text-[15px] font-semibold leading-snug text-text-primary group-hover:text-accent-brand transition-colors">{data.name}</h3>
        </Link>
        {data.winner?.trim() && <p className="mt-3 text-lg font-semibold text-text-primary" data-testid="futures-assigned-result">{result}</p>}
        <ActionBar liked={liked} setLiked={setLiked} shareUrl={buildOutgoingShareUrl({ path: detailHref, surface: "card", contentType: "futures", itemId: data.id })}
          shareTitle={data.name} shareText={buildMarketShareSentence({ name: data.name, resolved: true, winner: data.winner?.trim() ? result : null })}
          contentType="futures" itemId={data.id} onShare={onShare} pin={pin} priceObservedAt={null} priceStatus={data.status} />
      </article>
    );
  }
  const shareUrl = buildOutgoingShareUrl({ path: detailHref, surface: "card", contentType: "futures", itemId: data.id });
  const sharePick = pickMarketShareOutcome(data.top_outcomes, leader);
  const shareOutcome = sharePick.outcome;
  // #14071 — Share and Copy say the number this card shows for the answer they name. They
  // used to round the chance again, and sent 80% from a card that reads 79%.
  const shareTextAt = (
    rendered: number | null,
    probability: number | null | undefined = shareOutcome?.probability,
  ) =>
    buildMarketShareSentence({
      name: data.name,
      leaderName: shareOutcome?.name ?? null,
      percent: formatOpenShareProbability(probability, { rendered }),
      isBinaryYesNo: sharePick.isBinaryYesNo,
    });
  const shareText = shareTextAt(renderedLeaderPercent(data.top_outcomes, shareOutcome));
  const now = new Date();
  const heatmapCells = heatmapShownCells(data, now);
  // UX-P248 / CERT-678 repair — computed ONCE, above the variant fork, because
  // the fork is the defect. The first version of this ship read `forYouCue(item)`
  // inline at the single place it remembered to render, and this component has
  // FIVE `<article>` roots: assigned result, threshold heatmap, outcome-distribution leaderboard,
  // Variant B and Variant A. Three of them returned before the call site was
  // reached, so the same reader saw the cue or did not depending on which shape
  // the feed picked for the market. Hoisting it does not by itself fix that —
  // `forYouCueRenderPaths.test.tsx` does, by asserting every article root prints
  // it — but it removes the reason the omission was easy to make.
  // Queue 309 Item 4 — no dollar volume on a feed card. Standing rule,
  // docs/design-system.md: "Dollar volume as social proof is banned too"
  // (ruling 2026-07-30). Volume still does its job in ranking and gating; it
  // stops being printed as money. `SignalBars` remains the confidence signal.

  if (heatmapCells) {
    const shownCells = heatmapCells;
    const { betterThanEvenRung, leaderCell } = ladderMarks(shownCells, now);
    const lastAbove50Label = betterThanEvenRung?.label ?? null;
    // #7457 — whether the confidence glyph will actually DRAW, not whether the
    // payload carried a string. `SignalBars` returns null for a tier it doesn't
    // recognise, so a separator gated on the raw field prints a lone "·" beside
    // nothing on a card whose tier is a typo or a new backend value.
    const drawsConfidenceGlyph = normalizeTier(data.confidence_tier) != null;
    // #8836 — a ladder whose drawn rungs run past the served date says nothing
    // about when it resolves, rather than naming one rung's close as the card's.
    const heatmapResolveText = dateRungRunsPastResolution(shownCells, data.resolution_date) ? "" : resolveText;
    const leaderCellKey = leaderCell?.key ?? null;
    // UX-1052 item 4 — the share text gets the same treatment as the card.
    // Alex on the old one: "Before 2027 is at 15% in When will Apple…" — it
    // reads backwards, and it hands the reader the single number the card was
    // criticised for. One sentence, question first, and it says the ladder has
    // more than one rung.
    // CERT-867 — the rung noun follows the ladder's own axis. `shownCells` is
    // both the count and the kind, so the sentence can never describe rungs the
    // card did not draw.
    const ladderShareText =
      leaderCell && leaderCell.probability != null
        ? buildLadderShareText(
            data.name,
            leaderCell.label,
            leaderCell.probability,
            shownCells.length,
            ladderKind(shownCells),
            leaderCell.renderedPercent,
          )
        : shareText;

    return (
      <article className="relative overflow-hidden rounded-[10px] border border-surface-border bg-surface-card shadow-md hover:shadow-lg transition-shadow" aria-label={data.name} data-card-format="heatmap">
        <DismissBtn onDismiss={onDismiss} />

        <div className="p-4">
          {/* #3777: `dismissCornerPad` keeps the resolution date out from under
              the dismiss button. Measured before the fix: 7 of 7 heatmap cards
              on production had ~21% of "Resolves <date>" covered — the year.
              #4131: the 🔥 pill was the corner's second claimant and covered the
              date whole ("Resolves Se"). It is in the row now, so the row wraps
              at phone width instead of anything being painted over. */}
          <div className={`flex flex-wrap items-center gap-1.5 mb-1 ${dismissCornerPad(onDismiss)}`}>
            <span className="text-[10px] font-semibold uppercase tracking-[0.04em] text-text-muted">{catStyle.emoji} {category}</span>
            {trending && <TrendBadge inFlow />}
            {/* #7457 — the confidence glyph rides the header's right cluster,
                the way its leaderboard sibling does (L2-160), instead of the
                summary footer below. L2-183 put it in that footer, and the
                footer only exists when some rung is over 50%: a ladder whose
                rungs are all long shots is exactly the card that has no
                summary, so the glyph vanished on the subset — and whether a
                reader saw the how-well-sourced signal turned on a property of
                the market that has nothing to do with sourcing. Here it is
                unconditional, and the footer is free to be only the summary. */}
            <span className="ml-auto flex items-center gap-1.5 text-[11px] text-text-muted">
              {heatmapResolveText && <span>{heatmapResolveText}</span>}
              {drawsConfidenceGlyph && heatmapResolveText && <span>·</span>}
              <SignalBars tier={data.confidence_tier} />
            </span>
          </div>
          <div className={`flex items-start gap-2.5 ${cue ? "mb-1.5" : "mb-4"}`}>
            {headerSubjectBadge}
            <Link href={detailHref} onClick={onDetailClick} className="block group min-w-0 flex-1">
              <h3 className="text-[15px] font-semibold leading-snug text-text-primary group-hover:text-accent-brand transition-colors">{data.name}</h3>
            </Link>
          </div>

          {/* UX-P248 / Alex D-D — why this card is in front of THIS reader.
              CERT-678: this branch is a separate `<article>` from Variant A and
              returned before Variant A's chip was ever reached. The heading owns
              the gap when there is no cue, the chip's wrapper when there is, so
              the cue never changes the card's rhythm by appearing. */}
          {cue && <div className="mb-4"><ForYouChip cue={cue} /></div>}

          {/* #1102/L2-119: the "by WHEN" Quantity kernel. The old horizontal
              cell grid used equal flex-1 columns, so long date labels ("2029 or
              later") wrapped and broke alignment against the fixed-height cells.
              The vertical ladder (QuantityGroup, wide-label variant) never wraps
              its columns — one component covers "how MANY" and "by WHEN".
              L2-120: maxRungs is pinned to the sliced set so the `compact`
              default (4) doesn't silently crop the timeline. Date buckets tell
              their story in the TAIL (the modal/latest bucket is usually the
              highest-probability rung); with every bucket often below 50% there
              is no footer summary to carry a cropped rung, so a 5-bucket card
              must show all 5 — not just the first 4. */}
          {/* UX-1052 item 4 — "outcomes as ordered bars … with the leader
              marked and the mover marked" (Alex, on the iPhone-18 date-bucket
              card). Chronological order is `sort={false}` over the backend's
              already-ordered rungs; the leader is the highlighted rung; the
              mover prints its own chip. Nothing here re-derives a number — both
              marks read what the payload sent. */}
          <QuantityGroup
            bare
            compact
            wideLabels
            sort={false}
            maxRungs={shownCells.length}
            rungs={shownCells.map((row) => ({
              key: row.key,
              label: row.label,
              probability: row.probability,
              renderedPercent: row.renderedPercent,
              value: row.sortValue,
              movement: row.movement,
              highlighted: leaderCellKey != null && row.key === leaderCellKey,
            }))}
          />

          {/* Summary footer — orphan-free: "All below 50%" is dropped (it read as
              a context-less phrase). Queue 309 took the volume figure out; L2-183's
              confidence glyph moved to the header under #7457, so the summary is
              all that is left and the row is gated on the summary alone.
              #7457: it used to be gated on `lastAbove50Label || confidence_tier`,
              which was written when the glyph lived here and read as "render if
              anything is left". With the label gone the `||` still admitted the
              row on the tier, and the reader got a 60px top-bordered band holding
              one small glyph at the far right and nothing else — on production,
              between the ladder and the action bar of "Will Trump buy at least
              part of Greenland?" (4% / 11%), reading as a caption that failed to
              load. A ladder whose rungs are all long shots is exactly the ladder
              with no summary, so the two conditions coincided rather than being
              independent, and the `||` could only ever fire on the empty case. */}
          {lastAbove50Label && (
            <div className="flex items-center gap-1.5 mt-3.5 pt-3 border-t border-surface-border">
              {/* #4645 — the caption composes with the rung's own words instead
                  of prefixing them. "Above 50% through" was written for the DATE
                  ladder it shipped with, where the rung label is a date and the
                  sentence closes ("Above 50% through Before 2027"). On a
                  comparator ladder the label starts with the same word the
                  caption ends near, and production printed "Above 50% through
                  Above 67" — the reader sees "above" twice and two unrelated
                  quantities (50, 67) in six words. The thing worth saying is the
                  same for both ladders: this is the furthest rung the market
                  still calls better than even. */}
              {/* #7457 — the rung label is a LABEL, not a figure, so it is set
                  in the card's own face. The mono face reads right on the rung
                  labels it was chosen for ("Above 67", "$90K+") and wrong on
                  the ones that are a phrase: at 390px mono's wide advance broke
                  "Above 22 million short tons" over two lines and dragged the
                  caption onto two lines with it, on a card whose own ladder
                  sets that same label in `text-[12px] font-semibold` sans
                  (QuantityGroup, wideLabels). `shrink-0` keeps the caption
                  whole and `min-w-0` lets the label wrap under it rather than
                  push: the ladder gives the label a fixed 45% slot, the footer
                  gives it the rest of a line, and neither may cut it — the
                  same call #7427 makes one component over, for the same
                  reason (on these labels the tail is the load-bearing token). */}
              <span className="shrink-0 text-[12px] text-text-secondary">More likely than not:</span>
              <span className="min-w-0 font-semibold text-[13px] text-accent-brand">{lastAbove50Label}</span>
            </div>
          )}

          <ActionBar liked={liked} setLiked={setLiked} shareUrl={shareUrl} shareTitle={data.name} shareText={ladderShareText} contentType="futures" itemId={data.id} onShare={onShare} pin={pin} priceObservedAt={data.price_observed_at} priceStatus={data.status} />
        </div>
      </article>
    );
  }

  // #8025 — WHICH ROWS, HOW MANY, AND WHAT THE REMAINDER SAYS now live in one
  // module, `lib/discover/futuresBoard.ts`, because the browse card
  // (`components/FeedCard.tsx` → /sports, /categories/*, /my-stuff) never had
  // them at all: it read `top_outcomes` and drew three rows, so a ten-team field
  // read as a three-team race totalling 43% on one page and as a ranked board of
  // four over "Field and 6 more outcomes" on another.
  //
  // Everything that used to be computed here is computed there, unchanged and
  // line for line — #1526's sort-before-slice, #6505's price filter and its bend
  // of the minimum-row bar, CERT-2456 / #4610's refused ladder, #6586's count off
  // the unfiltered list, #7844 half two's `field_is_a_race`. The reason each bend
  // exists is in that module's docblock and on the lines themselves; this card
  // keeps its own ROW TEMPLATE (the podium, the rank digits, the bars) and stops
  // owning the rule privately.
  const board = futuresDistributionBoard(data);
  // #10374 — a board listed by date has no podium either: beside `Oct 12 · Oct 14`
  // the digits `1 2` read as ranks the rows do not hold.
  const drawsRankDigits =
    board != null && board.fieldIsARace && !board.chronological && !board.scaleOrdered;
  // The rank cell is a column, not a decoration: dropping its content would slide
  // every label one track left and misalign the remainder row against the rows
  // above it. So the template loses the track rather than the cell losing its
  // text, and the label gets the 1.25rem + gap back at phone width.
  const distributionRowGrid = !drawsRankDigits
    ? "grid-cols-[minmax(0,1fr)_2.75rem]"
    : "grid-cols-[1.25rem_minmax(0,1fr)_2.75rem]";
  if (board) {
    // Leader-first and capped by `futuresDistributionBoard` (#1526: sorting
    // before slicing is what decides WHICH four of the eight rows a reader is
    // shown), so this card's rank column — `index + 1`, titled "Rank N by
    // probability" — can trust its own index again.
    //
    // #8033's pair repair comes off the same module rather than being recomputed
    // here. It was written on this card while this card privately owned the
    // board; the rule it encodes ("the top two may not own more than the race")
    // is a statement about the BOARD, and the browse card now draws the same two
    // rows. Leaving it behind would have let one market print 60/41 on
    // /categories and 60/40 on /discover — the disagreement this ship exists to
    // end, reintroduced by the ship itself.
    const { rows: shownRows, remainingCount, rowPercents: racePairPercents } = board;
    // #14071 — a row's percent can be another than the one served with its answer.
    // #16896 — and so can its chance: a live price preview moves `top_outcomes` and
    // leaves these rows alone, so the message takes both from the row it names.
    const sharedRow = shownRows.findIndex((row) => row.label === shareOutcome?.name);
    const anyRowHasPoster = shownRows.some((r) => Boolean(verifiedFilmPosterUrl(r.art)));
    const rowPictureKeys = new Set(
      shownRows
        .map((r) => posterImageIdentityKey(verifiedFilmPosterUrl(r.art) ?? teamLogoUrl(r.art)))
        .filter((k): k is string => Boolean(k)),
    );
    const anyRowHasPicture = rowPictureKeys.size > 0;
    const effectiveHeaderKey = posterImageIdentityKey(effectiveImageUrl);
    const hideDuplicateHeaderBadge = Boolean(
      effectiveHeaderKey && rowPictureKeys.has(effectiveHeaderKey),
    );
    // #8112 — the podium is earned, not taken by index. Rows printing the same
    // percentage share a rank, so a dead heat gets two co-leaders rather than an
    // arbitrary winner; see `boardRowRanks` for why the tie test is the printed
    // string. `index` still decides the KEY and the `rendered` lookup — those are
    // positions in the list, not claims about it.
    const rowRanks = boardRowRanks(board);

    // `data-card-format` added by the CERT-678 repair: this was the only one of
    // the four `<article>` roots with no marker, so a render-path test could not
    // prove it had reached the leaderboard rather than falling through to
    // Variant A — the exact way a guard passes while the path it claims to
    // cover stays dark.
    return (
      <article className="relative overflow-hidden rounded-[10px] border border-surface-border bg-surface-card shadow-md hover:shadow-lg transition-shadow" aria-label={`${data.name}`} data-card-format="leaderboard">
        <DismissBtn onDismiss={onDismiss} />

        <div className="p-3 pb-2">
          {/* L2-160 — muted category header (no internal-taxonomy "Distribution"
              pill; ruling: no internal taxonomy pills). Matches the handoff's
              leaderboard header + the sibling ComparisonCard treatment. */}
          {/* #3777: `dismissCornerPad` keeps the confidence glyph out from under
              the dismiss button. Measured before the fix: 16 of 16 leaderboard
              cards on production had all three bars covered 100%, so the
              how-well-sourced signal was invisible at phone width.
              #4131: the 🔥 pill is the corner's second claimant and 36px never
              cleared its 91px, so it joins this row rather than floating over
              it. The row already wraps. */}
          <div className={`mb-1.5 flex flex-wrap items-center gap-1.5 ${dismissCornerPad(onDismiss)}`}>
            <span className="text-[10px] font-semibold uppercase tracking-[0.04em] text-text-muted">{catStyle.emoji} {category}</span>
            <TemporalBadge badge={data.temporal_badge} />
            {trending && <TrendBadge inFlow />}
            <span className="ml-auto flex items-center gap-1.5 text-[11px] text-text-muted">
              {resolveText && <span>{resolveText}</span>}
              {data.confidence_tier && resolveText && <span>·</span>}
              <SignalBars tier={data.confidence_tier} />
            </span>
          </div>
          {/* #4425: the leaderboard title is a LINK, like its three siblings
              (the ladder at ~231, variant B at ~548, variant A at ~666, and
              `FuturesCompactRow` at ~812 — which is why the collapsed peek is
              already clickable and only the expanded row was dead).
              L2-175 made the standalone Discover card tappable by wrapping it in
              `useSwipe(..., handleTap)`, and that whole-card tap hid this
              missing anchor for a year. `ThemeBundleCard`'s `ThemeBundleMember`
              renders `<FuturesCard>` raw — no `DiscoverCard`, no swipe wrapper,
              no tap handler — so inside a bundle the row had neither a link nor
              a tap and was completely inert: measured on production, expanding
              "Who wins in 2028?" took its anchor count from 2 to 0.
              Cannot double-navigate: `handleTap` returns early on a click that
              lands inside an `a` (`DiscoverCard.tsx:118`). */}
          <div className="flex items-start gap-2.5">
            {!hideDuplicateHeaderBadge && headerSubjectBadge}
            <Link href={detailHref} onClick={onDetailClick} className="block group min-w-0 flex-1">
              {/* #10059 — the title is the question and is never clipped, the same as
                  the heatmap, A and B titles above and below. Two lines cut
                  "Which company has #1 AI model end of November? (Style Control
                  On)" to its first half, which is word for word a different
                  market's question, and a trailing qualifier ("(Men's)",
                  "(9/28-10/4)") is where a title carries its scope. Feed titles
                  run to 65 characters, so the cost is at most a third line. */}
              <h3 className="text-base font-bold leading-tight text-text-primary break-words group-hover:text-accent-brand transition-colors">{data.name}</h3>
            </Link>
          </div>

          {/* UX-P248 / Alex D-D — why this card is in front of THIS reader.
              CERT-678: the leaderboard is its own `<article>` and was one of the
              four paths that stayed silent. No margin juggling here — this
              header block already spaces its children with `mt-*` on whatever
              follows the heading. */}
          {cue && <div className="mt-1.5"><ForYouChip cue={cue} /></div>}

          {contextSnippet && (
            <ExpandableContextText
              text={contextSnippet}
              expandedText={expandedContext}
              className="mt-2 text-xs leading-relaxed text-text-secondary"
              onExpand={onContextExpand}
              onCollapse={onContextCollapse}
            />
          )}
        </div>

        <div className="px-3 pb-3">
          {/* #3999: `border-t`, not `border-y`. `ActionBar` below carries its own
              unconditional `border-t`, so a bottom rule here drew a second
              hairline 12px above the first with nothing between them — measured
              on production at 390px: rows bottom edge y=291.5, ActionBar top
              edge y=303.5. The leaderboard is the only format whose row
              container ends in a rule, so it was the only one that stacked
              them; every other format closes on ActionBar alone and is
              untouched. The list still reads as closed because ActionBar's rule
              is always drawn directly beneath it. */}
          <div className="space-y-1.5 border-t border-surface-border py-2">
              {shownRows.map((row, index) => {
                const probability = row.probability ?? 0;
                // UX-P046: a nonzero probability must never print as "0%".
                // #8033: `rendered` overrides the INTEGER, not the rule — the
                // boundary clamp still runs on the probability, and a `null` here
                // is "no override" rather than a decision.
                const pct = formatProbabilityPercent(probability, {
                  rendered: racePairPercents[index],
                });
                // #1574 acceptance (c): the fill IS the printed number. This was
                // previously divided by the leader's probability, which renders
                // the top bar full regardless of its actual value — a 12% leader
                // looked like a certainty, and two rows printing the same
                // percentage drew different bars.
                const width = Math.max(2, Math.round(probability * 100));
                const displayName = compactOutcomeName(row.label);
                // #8112 — shared by the digit, the weight and the bar colour, so
                // the three marks that say "favourite" can never disagree with
                // each other or with the percentage beside them.
                const rank = rowRanks[index];
                const leads = rank === 1;
                return (
                  <div
                    key={`${row.label}-${index}`}
                    className={`grid min-h-8 ${distributionRowGrid} items-center gap-2 rounded-md px-1.5 py-1`}
                  >
                    {/* #7844 half two — the digit AND its two labels go together.
                        `title="Rank N by probability"` and `aria-label="Rank N"`
                        are the same podium claim spoken to a screen reader, and
                        leaving either behind would keep the false sentence for
                        exactly the reader least able to check it against the
                        board. The rows stay sorted by probability, which is an
                        ordering and not a ranking claim: on a coalition board
                        "most likely to be in the next government" is true. */}
                    {drawsRankDigits && (
                      <span className="font-mono text-xs font-semibold tabular-nums text-text-muted" title={`Rank ${rank} by probability`} aria-label={`Rank ${rank}`}>{rank}</span>
                    )}
                    {anyRowHasPicture ? (
                      <div className="flex min-w-0 items-center gap-2">
                        {anyRowHasPoster ? (
                          <FilmPosterThumb
                            art={row.art}
                            widthClass="w-7"
                            heightClass="h-[42px]"
                            testId="distribution-row-poster"
                            reserveSlot
                          />
                        ) : (
                          <RowTeamLogo art={row.art} name={row.label} testId="distribution-row-team-logo" />
                        )}
                        <div className="min-w-0 flex-1">
                          <div className="flex items-start gap-1.5">
                            <span className={`min-w-0 break-words text-xs leading-tight text-text-primary ${leads ? "font-bold" : "font-semibold"}`} title={row.label}>{displayName}</span>
                            <MovementBadge m={row.movement} prob={row.probability} />
                          </div>
                          <div className="mt-1 h-1.5 overflow-hidden rounded-full bg-surface-border">
                            <div
                              className={`h-full rounded-full transition-all duration-500 ${leads ? "bg-accent-brand" : "bg-text-muted/35"}`}
                              style={{ width: `${width}%`, backgroundColor: teamBarColor(row.art) }}
                            />
                          </div>
                        </div>
                      </div>
                    ) : (
                      <div className="min-w-0">
                        <div className="flex items-start gap-1.5">
                          {/* #13720: wrap long verbatim outcome labels cleanly inside the
                              row column instead of single-line CSS truncation (`truncate`).
                              Person-name compaction via `compactOutcomeName` still runs
                              above so #2561 behavior is preserved while music/party titles
                              remain completely legible at 390 px and 1280 px. */}
                          <span className={`min-w-0 break-words text-xs leading-tight text-text-primary ${leads ? "font-bold" : "font-semibold"}`} title={row.label}>{displayName}</span>
                          <MovementBadge m={row.movement} prob={row.probability} />
                        </div>
                        <div className="mt-1 h-1.5 overflow-hidden rounded-full bg-surface-border">
                          <div
                            className={`h-full rounded-full transition-all duration-500 ${leads ? "bg-accent-brand" : "bg-text-muted/35"}`}
                            style={{ width: `${width}%` }}
                          />
                        </div>
                      </div>
                    )}
                    {/* #6505 — the same predicate the row list is filtered by,
                        so this cell can no longer be reached with a dash. Kept
                        rather than deleted: it is the definition the filter
                        reads, and a card built from an unfiltered list (a future
                        caller, a test) must still fail closed on a number it
                        cannot print. */}
                    <span className="text-right font-mono text-xs font-bold tabular-nums text-text-primary">{printsAPercent(row.probability) ? pct : "—"}</span>
                  </div>
                );
              })}
              {remainingCount > 0 && (
                <div
                  className={`grid min-h-7 ${distributionRowGrid} items-center gap-2 rounded-md px-1.5 py-1 text-text-muted`}
                  // #6586 — a structural marker, for the same reason CERT-678 added
                  // `data-card-format`: three test files keyed this row's presence
                  // AND its absence on the literal copy "Field and remaining
                  // outcomes", so rewording it would have turned two `not.toContain`
                  // controls vacuous without reddening anything.
                  //
                  // #7844 half two reworded it AGAIN, for the non-exclusive arm
                  // only, and under notice 50 read those files first: all four
                  // now key on THIS marker and on the post-#6586 copy, and every
                  // one of their fixtures is a race (no `field_is_a_race` on the
                  // payload ⇒ the fail-to-today default), so they are byte-for-byte
                  // unmoved and remain the widening control for this change.
                  data-row="field-remainder"
                >
                  {/* #7844 half two — the remainder row's digit is the podium's
                      last rung, `shownRows.length + 1`, so it goes with the rest
                      of them. */}
                  {drawsRankDigits && (
                    <span className="font-mono text-xs font-semibold tabular-nums">{shownRows.length + 1}</span>
                  )}
                  {/* #6586 — the count says its own units, and the third column
                      stays empty. It used to render `+{remainingCount}` in the
                      percentage column, so a headcount sat directly under 29% /
                      14% / 10% / 7% with nothing marking the change of unit. On
                      the served NASCAR board that printed `+36` where the field's
                      real share is 39%; across the 44 leaderboard cards in one
                      `/api/feed?limit=200` pass, 19 counts landed within 10 points
                      of the share they would be mistaken for and 7 within 3.
                      The field's TRUE share is not offered instead: `1 - sum(shown)`
                      is negative on 6 of those 44 while #6583's over-round is
                      unresolved, so it is a number this row cannot honestly print. */}
                  {/* "more outcome(s)" is the house's existing phrasing for this
                      idea (`+N more outcome` / `+N more outcomes`, pinned by
                      #2645 against exactly the singular slip handled here).
                      Composed in JS, not as adjacent JSX children: the streaming
                      renderer separates sibling text nodes with `<!-- -->`, which
                      `renderToStaticMarkup` does not — so a JSX-interpolated
                      label reads as one string in a jest render and as three in
                      the HTML Next.js actually serves. */}
                  {/* #7844 half two — "Field and" is the exhaustiveness claim,
                      and it is the only part that comes off. On an exclusive
                      board it is true and load-bearing (the undrawn rows ARE the
                      residual share of one slot); on an independent set there is
                      no residual, so the row can only say how many more separate
                      questions this market holds. The count and its units are
                      #6586's contract and are unchanged in both arms. */}
                  {/* #8025 — the sentence itself is shared, so the browse card
                      cannot word this differently. Composed in the module and
                      interpolated as ONE string here, which is the property the
                      comment above is about. */}
                  <span className="truncate text-xs font-medium">
                    {futuresBoardRemainderLabel(board)}
                  </span>
                </div>
              )}
          </div>

          <ActionBar
            pin={pin}
            liked={liked}
            setLiked={setLiked}
            shareUrl={shareUrl}
            shareTitle={data.name}
            shareText={
              sharedRow < 0
                ? shareText
                : shareTextAt(racePairPercents[sharedRow], shownRows[sharedRow].probability)
            }
            contentType="futures"
            itemId={data.id}
            onShare={onShare}
            priceObservedAt={data.price_observed_at}
            priceStatus={data.status}
          />
        </div>
      </article>
    );
  }

  // UX-P162 — "one number per question", across surfaces and not just within a card.
  //
  // This hero rounded the leader's raw probability while `FeedCard` — the SAME
  // market, drawn by `/categories/*`, `/sports` and `/my-stuff` off the SAME
  // `GET /api/feed` payload — takes the card rule. The rule normalizes a
  // complement pair by its true total before rounding, so a pair summing to
  // 1.005 moves the leader by a point: the identical market reads 57% here and
  // 56% one tab over, which is the "blend is the product" thesis broken across
  // surfaces rather than within a card.
  //
  // LATENT TODAY, and deliberately reported as such: measured on the deployed
  // feed 2026-08-29 across all five feed surfaces, 114 unique futures cards, 7
  // two-outcome, and 0 currently disagree. The fix is here because the disagreement
  // is structural and silent — nothing would have told us the day a pair landed
  // off 1.00.
  //
  // `renderedLeaderPercent` is the shared decision (served-percent-wins,
  // leader-first anchoring, identity lookup) rather than a fourth hand-copy of
  // the three-line dance; `FeedCard` calls the same function, which is what makes
  // "they agree" a property of the code instead of a promise.
  const heroPercent = renderedLeaderPercent(data.top_outcomes, leader);
  // UX-P046's floor still runs on the PROBABILITY, not on the override, so a
  // served 0 over a live 0.003 prints `<1%` and not `0%`. That composition lives
  // in `formatProbabilityPercent`; passing `{ rendered }` does not opt out of it.
  const pctDisplay = prob != null ? formatProbabilityPercent(prob, { rendered: heroPercent }) : null;
  const twoPair = twoOutcomePair(data.top_outcomes, leader, {
    outcomeCount: data.outcome_count,
    isThresholdLadder: hasThresholdLadder(data),
  });
  // #9876 — "Will AOC announce a run for Senate or President …?" headlined
  // 48% over "Senate" and printed President nowhere. The other choice the
  // title offers rides the leader's name line with its own served number.
  const heroNameLine = leader ? withOtherChoices(leader.name, data, leader) : null;
  // #8151 — the caption stops saying the hero's number back to it.
  //
  // THIS LINE'S POSITION IS THE GATE. Only the two roots below (variant B at the
  // `if (variantB)` branch, variant A at the tail) render `pctDisplay`; the
  // heatmap and leaderboard roots have already returned by here, and they keep
  // the component-level `contextSnippet` verbatim because their caption is the
  // reader's ONLY statement of the number. Reading `pctDisplay` at the shared
  // computation near the top of this component would have subtracted it from
  // those two as well — the same trap `stripResolutionWindowClause` records for
  // `FuturesCompactRow`, which prints this caption and no eyebrow at all.
  const heroContextSnippet = feedContextSnippet(item, resolveText, pctDisplay);
  // UX-P052 (#1690) — the verbatim census finding names THIS number: rendered
  // "at full visual authority regardless of provenance", so a single 48h-old
  // print and a 3-source consensus look identical at the same 62%. Both hero
  // variants below take the coupling; the ladder rows do not, because the
  // finding (and the tier) is about the card's headline probability.
  const authorityClass = probabilityAuthorityClass(data.confidence_tier);
  const movementVal = leader?.movement;
  const movementUp = movementVal != null && movementVal > 0;
  // L2-160 — respect the 5% placeholder floor: suppress the hero movement delta
  // when the leader probability is a placeholder (illiquid ~5% floor), where the
  // "movement" is noise rather than a real 24h shift.
  const probIsPlaceholder = prob != null && prob <= 0.05;
  // UX-P048 (#1695) — `movement` is a WIRE FRACTION; the conversion to points
  // happens in exactly one place now (`formatMovementPoints`). This slot used to
  // print the raw fraction under a label reading "points", so a 64.0-point swing
  // to a new favourite rendered as `↑ 0.6` with a tooltip asserting "Up 0.6
  // points in the last 24h".
  //
  // The THRESHOLD is deliberately unchanged in value — only in unit. `>= 0.1` on
  // a fraction was always "≥ 10 points"; it is written that way now so the next
  // reader cannot mistake it for a tenth of a point, which is what the sibling
  // `toFixed(1)` made it look like. Whether 10 is the right bar is a live design
  // question with its measurement recorded on #1695 (it silences 20 of 21 cards
  // that carry a real move, including 7.0- and 5.0-point ones) — but changing it
  // here would have moved nine more cards in the same commit that fixed the
  // scale, and made this fix impossible to measure.
  const movementPts = movementPoints(movementVal);
  // #8365 — the sentence under this chip is `feed_reasons._points` ("Down 27
  // points today"), so the chip prints the same form: "↓ 27 pts", not "27.0".
  const movementDisplay = formatMovementPointsLikeSentence(movementVal);
  // #5659 — ` pts` on the VISIBLE string. `movementTitle` below has always said
  // "points"; the eye got "↑ 9.7" beside a 38px percentage, which is the same
  // aria-says-one-thing/eye-says-another split #4066 fixed one card over. Both
  // render sites (the hero and the photo-scrim variant) read this one string.
  const movementStr = movementPts != null && Math.abs(movementPts) >= HERO_MIN_MOVEMENT_POINTS && !probIsPlaceholder
    ? `${movementUp ? "↑" : "↓"} ${movementDisplay} ${movementDisplay === "1" || movementDisplay === "1.0" ? "point" : "points"}`
    : null;
  // L2-156 Item 3 — explain the arrow: it's a 24h probability move, not a rank change.
  const movementTitle = movementDisplay != null
    ? `${movementUp ? "Up" : "Down"} ${movementDisplay} points in the last 24h`
    : undefined;
  if (variantB) {
    // ── Variant B: data-pure (no image) ──
    return (
      <article className="relative overflow-hidden rounded-[10px] border border-surface-border bg-surface-card shadow-md hover:shadow-lg transition-shadow" aria-label={data.name} data-card-variant="B">
        <DismissBtn onDismiss={onDismiss} />
        {trending && <TrendBadge />}

        <div className="p-4">
          <div className="flex items-center gap-2.5 mb-3.5">
            {effectiveImageUrl ? (
              <div className="w-[38px] h-[38px] rounded-lg overflow-hidden border border-surface-border bg-surface-elevated flex items-center justify-center shrink-0" aria-hidden="true">
                <img
                  src={effectiveImageUrl}
                  alt=""
                  aria-hidden="true"
                  loading="lazy"
                  decoding="async"
                  onError={() => setImgErrored(true)}
                  className={visual.presentation === "logo" ? "h-full w-full object-contain p-1" : "h-full w-full object-cover object-top"}
                  data-testid="futures-variant-b-avatar"
                />
              </div>
            ) : visual.kind !== "topic" ? (
              <div
                className="w-[38px] h-[38px] rounded-lg flex items-center justify-center font-mono text-xs font-bold tracking-tight text-white shrink-0 select-none"
                style={{ background: `linear-gradient(135deg, ${visual.monogram.bgHex}, ${visual.monogram.accentHex})` }}
                aria-hidden="true"
                data-testid="futures-hero-monogram"
              >
                {visual.monogram.initials}
              </div>
            ) : (
              <div className="w-[38px] h-[38px] rounded-lg bg-surface-elevated flex items-center justify-center text-lg shrink-0">
                {catStyle.emoji}
              </div>
            )}
            <div className="leading-tight min-w-0">
              <div className="text-[10px] font-semibold uppercase tracking-[0.04em] text-text-muted">{category}</div>
              {resolveText && <div className="text-[11px] text-text-muted mt-0.5">{resolveText}</div>}
            </div>
          </div>

          {pctDisplay && (
            <div className="flex items-end gap-3 mb-3">
              <span
                className={`font-mono font-bold text-4xl tracking-tight leading-none text-text-primary tabular-nums ${authorityClass}`.trim()}
                data-testid="futures-hero-probability"
                data-authority-tier={data.confidence_tier ?? undefined}
              >{pctDisplay}</span>
              {showProbabilityHint && (
                <span className="pb-1 text-[11px] leading-none text-text-muted" data-testid="hero-probability-hint">
                  {HERO_PROBABILITY_HINT}
                </span>
              )}
              {movementStr && (
                <div className="pb-1">
                  <div className={`font-mono font-bold text-[15px] whitespace-nowrap ${movementUp ? "text-accent-live" : "text-accent-danger"}`} title={movementTitle}>{movementStr}</div>
                  <div className="text-[10px] font-semibold uppercase tracking-[0.04em] text-text-muted mt-0.5">24h</div>
                </div>
              )}
            </div>
          )}
          {/* #8526 — the number says WHOSE it is, as Variant A's scrim does.
              This root never printed `leader.name`, so "Which party will win
              the U.S. Senate?" headlined a bare 61% on the no-photo half of the
              A/B split and "61% · Democratic Party" on the other. Same string,
              same `heroOutcome` pick, so the two halves cannot disagree. */}
          {pctDisplay && leader && (
            <div className="-mt-1.5 mb-3 text-[12px] font-medium text-text-secondary line-clamp-1" data-testid="futures-hero-outcome">{heroNameLine}</div>
          )}

          {prob != null && (
            <div className="flex h-[7px] gap-0.5 mb-3.5">
              <div className="rounded-full bg-accent-brand shadow-inner" style={{ width: `${Math.round(prob * 100)}%` }} />
              <div className="rounded-full bg-text-muted/30 flex-1" />
            </div>
          )}
          {twoPair && (
            <div
              className="-mt-1.5 mb-3 flex flex-wrap items-baseline justify-between gap-x-3 gap-y-0.5 text-xs font-medium text-text-primary"
              data-testid="futures-two-outcome-pair"
            >
              <span>
                {twoPair[0].name}{" "}
                <span className="font-mono font-bold tabular-nums">{twoPair[0].percentText}</span>
              </span>
              <span>
                {twoPair[1].name}{" "}
                <span className="font-mono font-bold tabular-nums">{twoPair[1].percentText}</span>
              </span>
            </div>
          )}

          <Link href={detailHref} onClick={onDetailClick} className="block group">
            <h3 className="text-[15px] font-semibold leading-snug text-text-primary group-hover:text-accent-brand transition-colors mb-1.5">{data.name}</h3>
          </Link>

          {/* UX-P248 / Alex D-D — why this card is in front of THIS reader.
              CERT-678: Variant B is the no-image half of the A/B split, so which
              of the two a reader got was a coin flip on a hash of their session
              id and the market id — and only one of them said anything. */}
          <ForYouChip cue={cue} />

          {/* #8151 — `heroContextSnippet`, not `contextSnippet`: this root
              prints `pctDisplay` above, so it is one of the two that may
              subtract it. */}
          {heroContextSnippet && (
            <ExpandableContextText
              text={heroContextSnippet}
              expandedText={expandedContext}
              className="text-[13px] leading-relaxed text-text-secondary mb-2.5"
              onExpand={onContextExpand}
              onCollapse={onContextCollapse}
            />
          )}

          {/* Meta footer — L2-184: confidence glyph joins the same semantic
              footer as Variant A. SignalBars renders nothing when the tier is
              absent.
              Queue 309 Item 4: the dollar volume is gone. `resolveText` went
              with it here, and ONLY here, because this variant already prints
              it in its own header block above — it was rendered twice on every
              volume-bearing Variant B card, and dropping the volume would have
              made that duplication unconditional. Variant A, whose header does
              NOT carry it, keeps its footer copy. */}
          {data.confidence_tier && (
            <div className="flex items-center gap-1.5 text-[11px] text-text-muted">
              <SignalBars tier={data.confidence_tier} />
            </div>
          )}

          <ActionBar liked={liked} setLiked={setLiked} shareUrl={shareUrl} shareTitle={data.name} shareText={shareText} contentType="futures" itemId={data.id} onShare={onShare} pin={pin} priceObservedAt={data.price_observed_at} priceStatus={data.status} />
        </div>
      </article>
    );
  }

  // ── Variant A: image-led (refined current treatment) ──
  return (
    <article className="relative overflow-hidden rounded-[10px] border border-surface-border bg-surface-card shadow-md hover:shadow-lg transition-shadow" aria-label={data.name} data-card-variant="A">
      <DismissBtn onDismiss={onDismiss} />
      {trending && <TrendBadge />}

      {/* LAT-P179: the hero used to be a CSS `background: url(...)`, which the
          browser can neither lazy-load nor skip — every one of the ~20 cards a
          cold Discover load mounts fetched its photo immediately, at low
          priority, even the ~18 below the fold. That is what pushed the cold
          load's last-byte `finish` out past 10 s while `load` fired at 983 ms.
          A real <img> gives the browser back `loading="lazy"`, so an off-screen
          hero is not fetched at all until the card approaches the viewport.
          The gradient moves onto the container so it now serves as the
          placeholder behind a not-yet-loaded photo instead of a blank box. */}
      <div className={`relative ${hasImage ? "aspect-[16/10]" : "h-32"} flex flex-col justify-end overflow-hidden`} style={{
        background: CATEGORY_GRADIENTS[data.llm_sport_category?.toLowerCase() ?? ""] || "linear-gradient(135deg, #0f172a, #1e293b)",
      }}>
        {/* Decorative — the card's accessible name is on the <article>, and the
            CSS background this replaces carried no accessible name either. */}
        {/* LAT-P191 (#1636) — `srcset`/`sizes`, capped at the raster we already
            serve (Alex ruling on `alex-inbox/latency-022`, option (b)). Every
            rung is a SHRINK of `src`, and the top rung IS `src`, so the four-
            column desktop slot (300 CSS px) stops downloading a 525–940 px
            photo while no device gets a byte heavier than today. Sharpness on
            a retina phone would need rungs ABOVE 940 px and costs mobile bytes
            — deliberately not taken; the reasoning is in `heroSrcSet.ts`. */}
        {effectiveImageUrl && (
          <img
            src={effectiveImageUrl}
            {...(heroSrcSet ? { srcSet: heroSrcSet, sizes: HERO_IMAGE_SIZES } : {})}
            alt=""
            aria-hidden="true"
            loading="lazy"
            decoding="async"
            onError={() => setImgErrored(true)}
            className={
              visual.presentation === "logo"
                ? "absolute inset-x-0 top-3 bottom-14 mx-auto h-24 w-24 object-contain drop-shadow-md"
                : visual.presentation === "cover"
                ? "absolute right-3.5 top-3 h-28 w-28 rounded-lg object-contain shadow-xl ring-1 ring-white/20"
                : visual.presentation === "portrait" && effectiveImageUrl.includes("espncdn.com/i/headshots/")
                ? "absolute right-2 bottom-0 h-[88%] w-44 object-contain object-bottom drop-shadow-lg"
                : visual.presentation === "portrait"
                ? "absolute inset-0 h-full w-full object-cover object-top"
                : "absolute inset-0 h-full w-full object-cover object-center"
            }
            data-testid="futures-hero-image"
          />
        )}

        {/* Scrim gradient */}
        <div className="absolute inset-0" data-testid="futures-hero-scrim" style={{ background: hasImage ? PHOTO_HERO_SCRIM : PLAIN_HERO_SCRIM }} />

        {/* Category pill */}
        <div className="absolute top-2.5 left-2.5 flex items-center gap-1.5 text-[10px] font-semibold uppercase tracking-[0.04em] text-white bg-white/[0.18] backdrop-blur-sm px-2.5 py-1 rounded-full">
          {catStyle.emoji} {category}
        </div>

        {!hasImage && (
          visual.kind !== "topic" ? (
            <div
              className="absolute right-3.5 bottom-3 z-10 flex h-12 min-w-12 px-2 items-center justify-center rounded-xl font-mono text-xs font-bold tracking-tight text-white shadow-md ring-1 ring-white/25 select-none pointer-events-none"
              style={{ background: `linear-gradient(135deg, ${visual.monogram.bgHex}, ${visual.monogram.accentHex})` }}
              aria-hidden="true"
              data-testid="futures-hero-monogram"
            >
              {visual.monogram.initials}
            </div>
          ) : (
            <span className="absolute inset-0 flex items-center justify-center text-[80px] opacity-[0.08] select-none pointer-events-none">{catStyle.emoji}</span>
          )
        )}

        {/* Probability hero bottom-left */}
        {leader && (
          <div className="relative z-10 px-3.5 pb-2.5">
            <div className="flex items-end gap-2">
              <span
                className={`font-mono font-bold text-[38px] tracking-tight leading-none text-white tabular-nums [text-shadow:0_1px_3px_rgba(0,0,0,0.35)] ${authorityClass}`.trim()}
                data-testid="futures-hero-probability"
                data-authority-tier={data.confidence_tier ?? undefined}
              >{pctDisplay}</span>
              {movementStr && (
                <span className={`font-mono font-bold text-[13px] pb-1 whitespace-nowrap ${movementUp ? "text-emerald-400" : "text-red-400"}`} title={movementTitle} aria-label={movementTitle}>{movementStr}</span>
              )}
            </div>
            <div className="text-[12px] font-medium text-white/85 mt-0.5 line-clamp-1" data-testid="futures-hero-outcome">{heroNameLine}</div>
            {twoPair && (
              <div
                className="mt-1 flex flex-wrap items-baseline gap-x-3 gap-y-0.5 text-xs font-medium text-white"
                data-testid="futures-hero-second-outcome"
              >
                <span>
                  {twoPair[0].name}{" "}
                  <span className="font-mono font-bold tabular-nums">{twoPair[0].percentText}</span>
                </span>
                <span>
                  {twoPair[1].name}{" "}
                  <span className="font-mono font-bold tabular-nums">{twoPair[1].percentText}</span>
                </span>
              </div>
            )}
            {/* Queue 309 Item 2 — this hero sits on a photo scrim, so it uses the
                same white/opacity treatment as the leader name above rather than
                a surface token. */}
            {showProbabilityHint && (
              <div className="text-[11px] text-white/70 mt-0.5" data-testid="hero-probability-hint">
                {HERO_PROBABILITY_HINT}
              </div>
            )}
          </div>
        )}
      </div>

      <div className="px-3.5 py-3">
        <Link href={detailHref} onClick={onDetailClick} className="block group">
          <h3 className="text-[15px] font-semibold leading-snug text-text-primary group-hover:text-accent-brand transition-colors mb-1.5">{data.name}</h3>
        </Link>

        {/* UX-P248 / Alex D-D — why this card is in front of THIS reader. Below
            the question, not over the hero photo: the hero already carries the
            category pill, the probability and the movement delta. */}
        <ForYouChip cue={cue} />

        {/* #8151 — `heroContextSnippet`, not `contextSnippet`: this root prints
            `pctDisplay` above, so it is one of the two that may subtract it. */}
        {heroContextSnippet && (
          <ExpandableContextText
            text={heroContextSnippet}
            expandedText={expandedContext}
            className="text-[13px] leading-relaxed text-text-secondary mb-3"
            onExpand={onContextExpand}
            onCollapse={onContextCollapse}
          />
        )}

        {/* Queue 309 Item 4: volume removed; `resolveText` survives as the row's
            only text, so the separator now hangs off it alone. */}
        {(resolveText || data.confidence_tier) && (
          <div className="flex items-center gap-2 text-[11px] text-text-muted">
            {resolveText && <span className="whitespace-nowrap">{resolveText}</span>}
            {data.confidence_tier && resolveText && <span>·</span>}
            <SignalBars tier={data.confidence_tier} />
          </div>
        )}

        <ActionBar liked={liked} setLiked={setLiked} shareUrl={shareUrl} shareTitle={data.name} shareText={shareText} contentType="futures" itemId={data.id} onShare={onShare} pin={pin} priceObservedAt={data.price_observed_at} priceStatus={data.status} />
      </div>
    </article>
  );
}

type HeatmapRow = {
  key: string;
  label: string;
  probability: number | null;
  /** #14071 — the percent served with this answer, `null` outside the three highest. */
  renderedPercent: number | null;
  movement: number | null;
  sortValue: number;
  /**
   * The rung's provenance, straight off the wire (`"date_bucket"`, `"outcome"`,
   * `"market_name"`). Carried rather than dropped because it is the only thing
   * that says whether this ladder's axis is time or magnitude, and the share
   * sentence has to know — CERT-867. The row builder used to discard it, which
   * is why "N windows" reached a share-price ladder.
   */
  source: string | null;
  /** Resolved calendar deadline (`YYYY-MM-DD`) when the rung carries a date (#13722). */
  dateIso: string | null;
  /** The one date that the market's title asks for (#13422). */
  askedByTitle: boolean;
};

/**
 * Which axis this ladder runs on — CERT-867.
 *
 * `every`, not `some`: the backend returns date rungs whole and first
 * (`_date_bucket_points`), so a genuine date ladder is entirely date rungs. Any
 * mixture is therefore not a date ladder we recognise, and the neutral noun is
 * the safe answer. An empty list is not a date ladder either — the caller has
 * already gated on `length >= 2`, so this only defends the helper in isolation.
 */
function ladderKind(rows: HeatmapRow[]): LadderKind {
  return rows.length > 0 && rows.every((row) => row.source === "date_bucket")
    ? "date"
    : "threshold";
}

/**
 * #8836 — does a date ladder draw a rung that runs past the date the card
 * would print as "Resolves <date>"?
 *
 * Production, 390px, 2026-09-26 14:57Z: "Will the U.S. confirm that aliens
 * exist?" (futures 109435, Kalshi KXALIENS) headed its ladder "Resolves Jan 1,
 * 2027" over rungs running to "Before Jan 20, 2029 — 19%", the highlighted one.
 * Kalshi closes each rung on its own date; the served `resolution_date` is the
 * "Before 2027" rung's close, stored on the market row. The card said it
 * resolves two years before its own headline rung does.
 *
 * The payload carries no per-rung close, so the card cannot print the right
 * date — it can only stop printing the wrong one. A rung's date is read off
 * its `sortValue`, which for a date-bucket rung is YYYYMMDD (#7403,
 * `discover_card_archetypes._date_bucket_points`; month-only and year-only
 * rungs carry day 00, "Before 2028" is 20280100). A value outside that shape
 * is not read as a date and the card keeps its line. The two-day slack keeps
 * a rung whose venue closes it the evening before its label's date ("Before
 * 2028" closing Dec 31) from counting as later than itself.
 */
const LADDER_CLOSE_SLACK_MS = 2 * 24 * 36e5;

function dateRungRunsPastResolution(rows: HeatmapRow[], resolutionDate: string | null | undefined): boolean {
  if (!resolutionDate || ladderKind(rows) !== "date") return false;
  const resolves = new Date(resolutionDate).getTime();
  if (Number.isNaN(resolves)) return false;
  const latest = Math.max(...rows.map((row) => row.sortValue));
  if (!Number.isInteger(latest) || latest < 19000000 || latest > 29991231) return false;
  const year = Math.floor(latest / 10000);
  const month = Math.floor(latest / 100) % 100;
  const day = latest % 100;
  if (month > 12) return false;
  const rungDate = Date.UTC(year, Math.max(month, 1) - 1, Math.max(day, 1));
  return rungDate - resolves > LADDER_CLOSE_SLACK_MS;
}

/**
 * Is every drawn rung an at-least question ("Above 3.97", "Over 2.5",
 * "At least 15%", "6.8+", "50 or more")? — #8788.
 *
 * Read off the rung's own words, because that is what the reader reads. On
 * such a ladder each rung contains the next, chances fall as the rungs climb,
 * and `above50[last]` — the caption's rung — is the most specific answer.
 *
 * `every`, not `some`: ranges with an open end ("<14m … 26m+"), two-sided
 * pairs ("Below 15% / At least 15%") and "or below" ladders are not this axis,
 * and one such rung keeps today's mark.
 */
const AT_LEAST_RUNG_RE = /^(?:above|over|at least|more than|≥|>)\s*\S|\+$|\bor (?:more|higher|above)$/i;

function atLeastLadder(rows: HeatmapRow[]): boolean {
  return (
    rows.length >= 2 &&
    rows.every((row) => row.source !== "date_bucket" && AT_LEAST_RUNG_RE.test(row.label.trim()))
  );
}

function resolveRungDateIso(
  point: { label: string; value: number; unit?: string | null; source?: string | null },
  distDateIso: string | null | undefined,
  now: Date = new Date(),
): string | null {
  if (distDateIso && /^\d{4}-\d{2}-\d{2}$/.test(distDateIso)) {
    return distDateIso;
  }
  if (point.source !== "date_bucket" && point.unit !== "date") return null;
  const v = point.value;
  if (!Number.isInteger(v)) return null;
  const year = Math.floor(v / 10000);
  const month = Math.floor(v / 100) % 100;
  const day = v % 100;
  if (year >= 2001 && year <= 2999) {
    if (month === 0) {
      return /^before\b/i.test(point.label.trim()) ? `${year}-01-01` : `${year}-12-31`;
    }
    if (month < 1 || month > 12) return null;
    const resolvedDay =
      day === 0
        ? new Date(Date.UTC(year, month, 0)).getUTCDate()
        : day >= 1 && day <= 31
          ? day
          : null;
    if (resolvedDay == null) return null;
    return `${year}-${String(month).padStart(2, "0")}-${String(resolvedDay).padStart(2, "0")}`;
  }
  // Yearless `2000MMDD` sentinel used when date-bucket rungs carry month/day without a year.
  if (year === 2000 && month >= 1 && month <= 12 && day >= 1 && day <= 31) {
    const nowYear = now.getUTCFullYear();
    const nowMs = now.getTime();
    let bestYear = nowYear;
    let bestDiff = Infinity;
    for (const y of [nowYear - 1, nowYear, nowYear + 1]) {
      const diff = Math.abs(Date.UTC(y, month - 1, day) - nowMs);
      if (diff < bestDiff) {
        bestDiff = diff;
        bestYear = y;
      }
    }
    return `${bestYear}-${String(month).padStart(2, "0")}-${String(day).padStart(2, "0")}`;
  }
  return null;
}

function buildHeatmapRows(data: FeedFuturesData): HeatmapRow[] {
  const byLabel = new Map<string, HeatmapRow>();
  const outcomesByName = new Map(
    data.top_outcomes.map((outcome) => [outcome.name.toLowerCase(), outcome])
  );
  const distDateByLabel = futuresDistributionDatesByLabel(data);
  const now = new Date();

  for (const point of data.discover_card?.threshold_points ?? []) {
    const label = point.label.trim();
    if (!label) continue;
    const key = label.toLowerCase();
    const matchedOutcome = outcomesByName.get(key);
    const existing = byLabel.get(key);
    const probability = point.probability ?? matchedOutcome?.probability ?? null;
    // UX-1052 item 4: `top_outcomes` is the top THREE, so a ladder rung outside
    // it had no movement to show. Date-bucket rungs now carry their own.
    const movement = matchedOutcome?.movement ?? point.movement ?? null;
    const sortValue = existing
      ? Math.min(existing.sortValue, point.value)
      : point.value;
    const dateIso =
      existing?.dateIso ??
      resolveRungDateIso(
        point as { label: string; value: number; unit?: string | null; source?: string | null },
        distDateByLabel.get(key),
        now,
      );

    byLabel.set(key, {
      key,
      label,
      probability: existing?.probability ?? probability,
      renderedPercent: servedPercentFor(data, { label, probability: existing?.probability ?? probability }),
      movement: existing?.movement ?? movement,
      sortValue,
      // First writer wins, matching every other field's merge above, so a
      // duplicate label cannot quietly change the ladder's kind.
      source: existing?.source ?? point.source ?? null,
      dateIso,
      askedByTitle: existing?.askedByTitle || point.asked_by_title === true,
    });
  }

  return Array.from(byLabel.values()).sort((a, b) => a.sortValue - b.sortValue);
}

/**
 * The rungs the threshold-heatmap card draws, or `null` when the market takes
 * another shape. #9642 — lifted out of `FuturesCard` so `FuturesCompactRow`
 * reads the SAME ladder: a group row and the card it expands into must not
 * disagree about which rungs exist.
 */
function heatmapPricedCells(data: FeedFuturesData): HeatmapRow[] | null {
  // #6505 — A ROW THE CARD CANNOT PUT A NUMBER ON IS NOT A ROW.
  //
  // Measured on production `/api/feed?limit=200`, 2026-09-16 07:2xZ, over the 123
  // futures cards served: FIVE draw a board whose rows print `—` where the
  // percentage goes, and on two of them three of the four rows are dashes.
  // The worst is "Velo Point of Sale Growth in September" (market 59699855, idx
  // 49, DOM-read at 390px): a nine-rung threshold ladder where eight rungs have
  // `current_probability = NULL` in the row itself, so the reader gets
  //
  //     Above 175 — · Above 190 — · Above 200 — · Above 210 — · Above 220 —
  //     Above 230 — · Above 240 73% · Above 250 —
  //
  // — eight rows of blank, one number. The dash is not a disclosure a reader can
  // use (notice 34: if a number cannot be shown honestly, leave the space empty;
  // do not fill it and then explain it), and `leaderFirstSlice` already states
  // the half of this rule that was written down — "an unpriced row is never the
  // leader". It is never a ROW either.
  //
  // The cut is made here rather than in the payload deliberately: the serializer
  // keeps serving every outcome (`distribution_outcomes` and `threshold_points`
  // are read by `discover_bundles` for the bundle measure key, which is a feed
  // composition decision and not this card's to make). What changes is only what
  // is drawn.
  const allHeatmapRows = buildHeatmapRows(data);
  const heatmapRows = allHeatmapRows.filter((row) => printsAPercent(row.probability));
  // The `>= 2` bar below asks "is there a ladder here at all". It was written
  // against rungs that all carry prices, and applied to a ladder whose other
  // rungs are unpriced it deletes the field a second time — CERT-2456's argument
  // exactly, one branch over. The hero it falls to is measurably worse for THIS
  // shape: the composer refuses to name a threshold rung as a subject (#4640
  // `_no_leader_subject`), so the Velo card's served caption is "Resolves within
  // a month" and the hero prints a bare `73%` with nothing saying 73% of WHAT.
  //
  // So the bar bends ONLY where this ship's own drop is what took the card under
  // it: a market that simply has one rung is the shape the bar was written for
  // and keeps it. Stated as "it cleared the bar before the drop and not after",
  // not as "something was dropped", so no card that renders correctly today
  // changes shape.
  const heatmapMinRows =
    allHeatmapRows.length >= 2 && heatmapRows.length < 2 ? 1 : 2;
  if (data.discover_card?.suggested_format !== "threshold_heatmap" || heatmapRows.length < heatmapMinRows) {
    return null;
  }
  return heatmapRows;
}

const HEATMAP_MAX_RUNGS = 8;

/**
 * Rungs drawn on the full card (#8713): date ladders longer than 8 rungs
 * window around `betterThanEvenRung` (centered, clamped to bounds) so the
 * named rung always appears on the card. Non-date ladders keep the first 8.
 *
 * A title that names one of the dates ("by February 15, 2032?") is answered by
 * that date's own number. The server marks that rung, and it is drawn too, in the
 * place of the drawn rung farthest from the answer (#13422).
 */
export function heatmapShownCells(
  data: FeedFuturesData,
  now: Date = new Date(),
): HeatmapRow[] | null {
  const priced = heatmapPricedCells(data);
  if (!priced) return null;
  if (priced.length <= HEATMAP_MAX_RUNGS || ladderKind(priced) !== "date") {
    return priced.slice(0, HEATMAP_MAX_RUNGS);
  }
  const asked = priced.findIndex((row) => row.askedByTitle);
  const { betterThanEvenRung } = ladderMarks(priced, now);
  const anchor = betterThanEvenRung ? priced.indexOf(betterThanEvenRung) : asked;
  if (anchor < 0) {
    return priced.slice(0, HEATMAP_MAX_RUNGS);
  }
  const halfWindow = Math.floor(HEATMAP_MAX_RUNGS / 2);
  const start = Math.min(Math.max(0, anchor - halfWindow), priced.length - HEATMAP_MAX_RUNGS);
  const last = start + HEATMAP_MAX_RUNGS - 1;
  const farthest = anchor - start >= last - anchor ? start : last;
  const askedIsOutside = asked >= 0 && (asked < start || asked > last);
  return priced.filter((_, i) =>
    i === asked || (i >= start && i <= last && !(askedIsOutside && i === farthest)),
  );
}

/**
 * Which rung a drawn ladder names as its answer — the caption's rung and the
 * marked rung. `ruleRung` is the mark ONLY where the #8647/#8788 ladder rule
 * chose it (a date or at-least ladder with a rung over even); elsewhere it is
 * `null` and the mark is the plain highest rung.
 *
 * #9642 — shared with `FuturesCompactRow`. Production, 390px, 2026-09-30 ~13:00Z,
 * the IPOS group on page one: the collapsed row read "Anthropic IPO? · December
 * 31, 2026 · 83%" while the card it expands into marked "November 30, 2026 —
 * 60%" under "More likely than not: November 30, 2026", and so did the page
 * the row opens. The row took `heroOutcome`, the highest rung, which on a
 * cumulative ladder is the loosest question — the defect #8647 removed from the
 * card and never from its compact twin.
 */
function ladderMarks(
  shownCells: HeatmapRow[],
  now: Date = new Date(),
): {
  betterThanEvenRung: HeatmapRow | null;
  ruleRung: HeatmapRow | null;
  leaderCell: HeatmapRow | null;
} {
  const isDate = ladderKind(shownCells) === "date";
  let candidateCells = shownCells;
  if (isDate) {
    // Never highlight or caption a passed date rung while a today/future rung exists (#13422).
    const todayIso = now.toISOString().slice(0, 10);
    const upcoming = shownCells.filter((r) => !r.dateIso || r.dateIso >= todayIso);
    if (upcoming.length > 0) {
      candidateCells = upcoming;
    }
  }
  const above50 = candidateCells.filter((r) => (r.probability ?? 0) >= 0.5);
  // #8647 — the caption names the MOST SPECIFIC rung the market still calls
  // better than even, and which end of `above50` that is depends on the axis.
  // On a comparator ladder ("Above 52 / Above 58 / Above 64") chances fall as
  // the rungs climb, so it is the last one. On a date ladder the rungs are
  // cumulative "before this date" questions and chances RISE, so the last one
  // is the loosest — production printed "More likely than not: Before Feb 1,
  // 2027" on an Anthropic-IPO ladder reading 6% by Nov 1 and 56% by Dec 1, and
  // Feb 1 was only the last of the eight rungs the card draws. The earliest
  // rung over even is the answer. An exclusive date ladder ("Before 2027 /
  // 2027 / 2029 or later") has at most one rung over even, so it reads the same.
  const betterThanEvenRung =
    above50.length === 0 ? null
    : isDate ? above50[0]
    : above50[above50.length - 1];
  // UX-1052 item 4 — the leader is the highest-probability rung, marked in
  // place. On a date ladder the rows are chronological, so "the answer" is
  // not the top row and had nothing pointing at it.
  // #8647 — on a date ladder the highest rung is the latest date, the loosest
  // question, so the mark goes where the caption points.
  // #8788 — an at-least ladder ("Above 3.97 / Above 3.98 / …", "6.8+") is
  // the same axis turned round: every rung contains the next, so the tallest
  // bar is the loosest question. Production marked "Above 3.9850 — 91%" on
  // Tennessee gas prices while the caption named "Above 4.0100", two rows
  // called out for one answer. Where a rung clears even the mark goes where
  // the caption points, as #8647 does for dates. Where none does, the highest
  // rung stays the mark on every ladder: that is Alex's UX-1052 design
  // ("the leader marked"), not this fix's call to reverse.
  const ruleRung =
    (isDate || atLeastLadder(shownCells)) && betterThanEvenRung
      ? betterThanEvenRung
      : null;
  const leaderCell =
    ruleRung ??
    candidateCells.reduce<HeatmapRow | null>(
      (best, r) =>
        r.probability == null ? best
        : best == null || r.probability > (best.probability ?? -1) ? r
        : best,
      null,
    );
  return { betterThanEvenRung, ruleRung, leaderCell };
}

/**
 * Compact group-row rung pick (#13722): never headline a date rung whose date
 * has already passed when a later rung is priced; keep the passed rung only
 * when no rung dated today or later has a price (matching `EXPIRED_RUNG_MAX_PROBABILITY`).
 */
function compactLadderHeadlineRung(
  shownCells: HeatmapRow[],
  heroName: string | null | undefined,
  now: Date = new Date(),
): HeatmapRow | null {
  if (ladderKind(shownCells) !== "date") {
    return ladderMarks(shownCells).ruleRung;
  }
  const todayIso = now.toISOString().slice(0, 10);
  const upcoming = shownCells.filter((r) => !r.dateIso || r.dateIso >= todayIso);
  if (upcoming.length === 0) {
    return ladderMarks(shownCells).ruleRung;
  }
  const upcomingAbove50 = upcoming.filter((r) => (r.probability ?? 0) >= 0.5);
  if (upcomingAbove50.length > 0) {
    return upcomingAbove50[0];
  }
  const heroKey = (heroName ?? "").trim().toLowerCase();
  const pastControlsHeadline = shownCells.some(
    (r) =>
      r.dateIso != null &&
      r.dateIso < todayIso &&
      ((r.probability ?? 0) >= 0.5 || (heroKey !== "" && r.key === heroKey)),
  );
  if (pastControlsHeadline) {
    return upcoming.reduce<HeatmapRow | null>(
      (best, r) =>
        r.probability == null
          ? best
          : best == null || r.probability > (best.probability ?? -1)
            ? r
            : best,
      null,
    );
  }
  return null;
}

function formatComparisonTheme(theme: string | null | undefined): string {
  switch (theme) {
    case "ipo_valuation":
      return "Valuation";
    case "commodity_ranges":
      return "Commodity";
    case "rotten_tomatoes_scores":
      return "Score";
    case "macro_ranges":
      return "Macro";
    case "weather_distributions":
      return "Weather";
    case "sports_paths":
      return "Path";
    default:
      return "";
  }
}

/**
 * #9876 — the choices a title offers besides the hero, each with its own served
 * percent ("President 41%"), or `[]`. Read through `renderedLeaderPercent` so
 * the number is the one the market's own card and page print for that outcome.
 */
function otherChoiceTexts(
  data: FeedFuturesData,
  hero: HeroCandidate | null | undefined,
): string[] {
  return titleNamedChoices(data.name, data.top_outcomes, hero).map((o) => {
    // `titleNamedChoices` returns only priced choices, so the `?? 0` never runs.
    const pct = formatProbabilityPercent(o.probability ?? 0, {
      rendered: renderedLeaderPercent(data.top_outcomes, o),
    });
    return `${o.name} ${pct}`;
  });
}

/** `name`, followed by any other choice the title offers: "Senate · President 41%". */
function withOtherChoices(
  name: string,
  data: FeedFuturesData,
  hero: HeroCandidate | null | undefined,
): string {
  return [name, ...otherChoiceTexts(data, hero)].join(" · ");
}

// ── Compact row used by GroupCard ──

export function FuturesCompactRow({ item, data }: { item: FeedItem; data: FeedFuturesData }) {
  // UX-P238 — same headline decision as the full card. This row prints the
  // percent beside `data.name` with no outcome label at all, so an inverted
  // hero is even less recoverable here than on the card it expands into.
  // #9642 — except where the card is a ladder whose answer the #8647/#8788 rule
  // picks: the row then prints the card's marked rung, not the highest one. The
  // served outcome of that name is used when there is one, so its movement and
  // server-rendered percent come with it; a rung outside the top three is read
  // off the ladder, exactly as the card prints it. A pick `heroOutcome` made on
  // purpose — the leg the title names (#9401), the negated pair (UX-P238) — is
  // an answer to the question as asked and still wins; only its default, the
  // served first outcome, gives way.
  const now = new Date();
  const hero = heroOutcome(data.top_outcomes, data.name);
  const topOutcomeKeys = new Set(
    data.top_outcomes.map((o) => o.name.trim().toLowerCase()),
  );
  const extraDateLegs: Array<{ name: string; probability: number | null; rendered_percent: number | null; movement?: number | null }> = [];
  const discoverCardMeta = (
    data as FeedFuturesData & {
      discover_card?: {
        threshold_points?: Array<{ label?: string; value?: number | null; probability?: number | null; movement?: number | null; source?: string | null }> | null;
        duplicate_date_month_days?: string[] | null;
        threshold_points_truncated?: boolean | null;
      } | null;
    }
  ).discover_card;
  const thresholdPoints = discoverCardMeta?.threshold_points;
  let dateBucketCount = 0;
  for (const pt of thresholdPoints ?? []) {
    if (pt.source === "date_bucket") dateBucketCount += 1;
    const label = pt.label?.trim();
    if (!label) continue;
    const key = label.toLowerCase();
    if (topOutcomeKeys.has(key)) continue;
    topOutcomeKeys.add(key);
    const probability = pt.probability ?? null;
    extraDateLegs.push({
      name: label,
      probability,
      rendered_percent: servedPercentFor(data, { label, probability }),
      movement: pt.movement ?? null,
    });
  }
  const allDateLegs = [...data.top_outcomes, ...extraDateLegs];
  const titleDateMeta = {
    duplicateDateMonthDays: discoverCardMeta?.duplicate_date_month_days ?? null,
    thresholdPointsTruncated: discoverCardMeta?.threshold_points_truncated ?? null,
    outcomeCount: data.outcome_count ?? null,
    hasDateBucketLadder: dateBucketCount >= 2,
    thresholdPoints: thresholdPoints ?? null,
    discoverCard: discoverCardMeta ?? null,
  };
  const unresolvedDateLeg = hasUnresolvedTitleDateLeg(allDateLegs, data.name, titleDateMeta);
  const explicitDateLeg = unresolvedDateLeg ? undefined : titleNamedDateLeg(allDateLegs, data.name, titleDateMeta);
  const allHeatmapCells = heatmapPricedCells(data);
  const compactLadderCells =
    allHeatmapCells && ladderKind(allHeatmapCells) === "date"
      ? allHeatmapCells
      : heatmapShownCells(data, now);
  const ladderRung = compactLadderCells
    ? compactLadderHeadlineRung(compactLadderCells, hero?.name, now)
    : null;
  const leader = unresolvedDateLeg
    ? undefined
    : explicitDateLeg
      ? explicitDateLeg
      : ladderRung && hero === data.top_outcomes[0]
        ? data.top_outcomes.find((o) => o.name.trim().toLowerCase() === ladderRung.key) ?? {
            name: ladderRung.label,
            probability: ladderRung.probability,
            rendered_percent: ladderRung.renderedPercent,
            movement: ladderRung.movement,
          }
        : hero;
  // UX-P162 — the same market's headline, so a group row and the full card it
  // expands into cannot print two different numbers for one question. `GroupCard`
  // and `ThemeBundleCard` render this row for markets that ALSO appear as their
  // own `FuturesCard`, so leaving it on raw rounding would have moved the
  // disagreement one component sideways instead of removing it.
  const compactPercent = renderedLeaderPercent(data.top_outcomes, leader);
  const compactTwoPair = twoOutcomePair(data.top_outcomes, leader, {
    outcomeCount: data.outcome_count,
    isThresholdLadder: hasThresholdLadder(data),
  });
  const context = feedContextSnippet(item);
  // #4396 — and that "no outcome label at all" was still true a week later, on
  // 7 of the 22 rows page one served. `rowAnswerLabel` fills the CAPTION'S gap:
  // it returns a name only where the sentence below the question failed to say
  // which answer the percentage is for, so the 15 rows already reading "Hike
  // 25bps leads at 56%" do not print their outcome twice. The full
  // `FuturesCard` has printed `leader.name` under its hero all along; this row
  // is its small twin and now says the same thing. Measurement: the module.
  // #9876 — a title that offers a choice ("Senate or President") prints the
  // other choice beside the answer, with its own number. The answer is then
  // always named, so the reader can tell which choice the column's number is.
  const otherChoices = leader ? otherChoiceTexts(data, leader) : [];
  const answerLabel = !leader
    ? null
    : otherChoices.length > 0 && leader?.name?.trim()
      ? leader.name.trim()
      : rowAnswerLabel(leader, context, data.name, {
          titleStatesSingleAnswer: data.title_states_single_answer === true,
        });
  // #7331 — and the label #4396 added collapses when the answer is itself a
  // quantity: `Core CPI YoY - September 2026 · 2.4% · Resolves within a month`
  // with `41%` in this column printed two percentages and said which was which
  // for neither. The word goes on the number that is a probability, because that
  // is the one a reader cannot otherwise identify — the answer is already the
  // only other thing on the line. `answerIsBareQuantity` is the same digit-and-
  // no-letter predicate the backend door spends on the row above this one.
  const percentIsAmbiguous = answerIsBareQuantity(answerLabel);
  // #7855 — and the label #4396 added is unreadable when the caption beside it
  // is about a DIFFERENT leg: `December 31 · October 31 up 20 points today`
  // against one `94%` named two outcomes on one line and tied the number to
  // neither. The row draws one number, so the half that cannot be read is the
  // sentence about the leg it does not draw; the answer stays, because saying
  // which outcome the percentage is for is what this line is for.
  //
  // #9876 — and a caption that only repeats an answer the row now prints in
  // bold goes too. That covers a negative answer ("No IPO before January 2027
  // leads at 85%" under **No IPO before January 2027**) and a choice line
  // ("Senate leads at 48%…" under **Senate** · President 41%). The full card
  // this row opens still carries the caption.
  const captionRepeatsBoldAnswer =
    answerLabel != null &&
    (answerIsNegative(answerLabel) || otherChoices.length > 0) &&
    captionRepeatsAnswer(context, answerLabel);
  const rowCaption =
    captionRepeatsBoldAnswer || captionIsAboutAnotherLeg(context, answerLabel, data.top_outcomes) ? "" : context;
  const rowCue = forYouCue(item);
  // #10059 — the question line wraps instead of clamping, on both returns. A
  // group puts sibling markets one above the other, and the words that tell two
  // siblings apart are usually the LAST ones ("… end of November? (Style
  // Control On)" beside "… end of November?"), which a clamp drops first. The
  // caption below keeps its two-line limit: it is the why-now, not the question.
  const conceptKey = marketEventKey(data);
  const detailHref = conceptKey ? eventPath(conceptKey) : `/futures/${data.id}`;
  const result = assignedFuturesResult(data);
  if (result) {
    return (
      <Link href={detailHref} className="flex items-center gap-3 group" aria-label={`${data.name} — resolved`}>
        <div className="flex-1 min-w-0">
          <div className="text-sm font-semibold break-words group-hover:text-accent-brand transition-colors" data-testid="compact-row-title">{data.name}</div>
          <div className="text-xs text-text-secondary mt-0.5" data-testid="compact-row-assigned-result">
            {data.winner?.trim() ? `Resolved · ${result}` : "Resolved"}
          </div>
          {rowCue && <div className="mt-1"><ForYouChip cue={rowCue} /></div>}
        </div>
      </Link>
    );
  }
  return (
    <Link href={detailHref} className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1.5 group">
      <div className="flex-1 min-w-[min(100%,11rem)]">
        <div className="text-sm font-semibold break-words group-hover:text-accent-brand transition-colors" data-testid="compact-row-title">{data.name}</div>
        {/* UX-P248 / CERT-678 repair — a path the BLOCK did not name and this
            queue found anyway. `_public_member_item` (backend/app/utils/
            discover_bundles.py) strips only underscore-prefixed keys, so a
            bundle member keeps `personalized`, `multiplier` and
            `personalization_reasons` all the way to here. `ThemeBundleCard`
            renders its members as full `FuturesCard`s, which now carry the cue
            on all four variants; leaving this row silent would have put the
            same boosted market's explanation on or off depending on whether
            the feed grouped it as a theme bundle or a plain group. */}
        {/* #4396 — the answer leads the caption line rather than taking a line
            of its own: at 390px a bundle shows five of these rows, and a third
            line on each is the "grey prose" notice 34 rules out. The answer is
            first because it outranks the why-now — if a long outcome name
            clamps the caption away, the row still says what its number is. */}
        {(answerLabel || rowCaption) && (
          <div className="text-xs mt-0.5 line-clamp-2" data-testid="compact-row-caption">
            {answerLabel && <span className="font-semibold text-text-secondary" data-testid="compact-row-answer">{answerLabel}</span>}
            {answerLabel && otherChoices.map((choice) => (
              <span key={choice} className="text-text-secondary" data-testid="compact-row-other-choice">
                <span className="text-text-muted"> · </span>{choice}
              </span>
            ))}
            {answerLabel && rowCaption && <span className="text-text-muted"> · </span>}
            {rowCaption && <span className="text-text-muted">{rowCaption}</span>}
          </div>
        )}
        {rowCue && <div className="mt-1"><ForYouChip cue={rowCue} /></div>}
      </div>
      {leader && (
        <div className="flex items-center gap-2 shrink-0 ml-auto">
          <MovementBadge m={leader.movement} prob={leader.probability} />
          {/* 🔴 THE WORD SITS UNDER THE NUMBER, NOT BESIDE IT. Inline reads fine
              in isolation and breaks the thing a bundle is for: five rows with
              their percentages in one right-aligned column, scannable in a
              glance. Shot at 390px, the inline draft pushed this row's `41%`
              80px left of the `55%` and `41%` above it, so the one row carrying
              an extra word was also the one row out of column. Stacked, the
              column holds and the word reads as the unit label it is — and the
              row does not grow, because the left side is already two lines.

              The text carries its own leading space so the link's accessible
              name reads "41% chance": a margin is a gap the eye can see and the
              reader cannot. Never printed over a `—` — there is no percentage
              there to qualify. */}
          <span className="flex flex-col items-end leading-none">
            {/* #9642 — `text-base`, up from `text-sm`: in selected design A the
                right-hand column of numbers is what a reader scans down a group,
                so it is the largest type on the row.
                #12714 — quiet proportional fill behind grouped-card numbers. */}
            {leader.probability != null && leader.probability > 0 ? (
              compactTwoPair ? (
                <span className="flex flex-col items-end gap-0.5 leading-tight text-right" data-testid="compact-row-two-outcome">
                  <span className="inline-flex items-baseline gap-1.5 text-xs font-medium text-text-primary">
                    <span>{compactTwoPair[0].name}</span>
                    <span className="font-mono tabular-nums text-base font-bold" data-testid="compact-row-percent">
                      {compactTwoPair[0].percentText}
                    </span>
                  </span>
                  <span className="inline-flex items-baseline gap-1.5 text-xs font-medium text-text-primary">
                    <span>{compactTwoPair[1].name}</span>
                    <span className="font-mono tabular-nums text-sm font-bold" data-testid="compact-row-second-percent">
                      {compactTwoPair[1].percentText}
                    </span>
                  </span>
                </span>
              ) : (
                <QuietFillPercentBox
                  percent={compactPercent ?? Math.round(leader.probability * 100)}
                  tone="emerald"
                  widthClass="min-w-[3.5rem]"
                >
                  <span className="font-mono tabular-nums text-base font-bold" data-testid="compact-row-percent">
                    {formatProbabilityPercent(leader.probability, { rendered: compactPercent })}
                  </span>
                </QuietFillPercentBox>
              )
            ) : (
              <span className="font-mono tabular-nums text-base font-bold" data-testid="compact-row-percent">
                {"—"}
              </span>
            )}
            {percentIsAmbiguous && leader.probability != null && leader.probability > 0 && (
              <span className="mt-1 text-[10px] font-normal text-text-muted" data-testid="compact-row-chance">{" chance"}</span>
            )}
          </span>
        </div>
      )}
    </Link>
  );
}
