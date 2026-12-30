"use client";

import { useState } from "react";
import Link from "next/link";
import Image from "next/image";
import type { FeedItem, FeedBundleData, FeedEventData, FeedFuturesData, FeedTournamentData, FeedConceptData, GolfTournament } from "@/lib/types";
import { flattenFeedBundles } from "@/lib/feedSections";
import { formatProbability } from "@/lib/api";
import { servedDuelPercents } from "@/lib/servedDuelPercents";
import { formatMovementPoints, formatProbabilityPercent, isRenderedMove } from "@/lib/probabilityDisplay";
import { headlineEchoesReason } from "@/lib/headlineEcho";
// `servedDuelPercents` for the CURRENT line (LAT-P120: prefer the server's own
// rendered pair when it publishes one); `renderedDuelPercents` for the OPENING
// line, where there is no served value to prefer — the three `opening_odds`
// serializers publish two floats and no rendered percent, so the local contract
// fallback IS the decision there rather than a stand-in for one (UX-P166).
import { renderedDuelPercents, renderedCardPercents, cardSumReason, renderedLeaderPercent, renderedPercent, renderedThreeWayPercents } from "@/lib/renderedPercent";
import { cardSumExplanation } from "@/lib/cardSum";
import { eventPath } from "@/lib/eventKey";
import {
  cleanPersonOutcomeName,
  conceptCountdownHeadline,
  conceptDomainEmoji,
  conceptHeadlineBout,
  isPersonOutcomeName,
} from "@/lib/eventConceptDisplay";
import { leaderFirstSlice } from "@/lib/discover/leaderOrder";
import { numericalScaleOrderIndices, orderByNumericalScale } from "@/lib/numericalScaleOrder";
import { boardRowRanks, futuresBoardRemainderLabel, futuresDistributionBoard } from "@/lib/discover/futuresBoard";
import { heroOutcome } from "@/lib/discover/heroOutcome";
import { getSportLabel, getEmojiForLeague, getEmojiForCategory, getNameForCategory } from "@/lib/sportCategories";
import PersonalizedBadge from "./PersonalizedBadge";
import EntityImage from "./EntityImage";
import TournamentCard from "./TournamentCard";
import { PinButton } from "./PinButton";
import { FilmPosterThumb } from "./discover/FilmPosterThumb";
import { RowTeamLogo } from "./discover/RowTeamLogo";
import { verifiedFilmPosterUrl } from "@/lib/discover/filmPosterArt";
import { teamBarColor, teamLogoUrl } from "@/lib/discover/rankedRowArt";
import { isNonSportsCategory, isInternationalSport, flagUrl, espnTeamLogoByName } from "@/lib/images";
import { useAnalyticsContext } from "@/components/Analytics";
import { feedContextSnippet, feedItemHasRenderableContent, resolvesLabel, formatConceptMovement, conceptDomainLabel, stripCardTitleHead, stripResolutionWindowClause } from "@/components/discover/utils";
import {
  authoritySourceStoppageLabel,
  authorityStoppageLabel,
  formatFinishedGameLabel,
  formatLiveClockLabel,
  formatScheduledGameLabel,
  formatTbdStartLabel,
} from "@/lib/gameTimeLabel";
import {
  SUSPENDED_LABEL,
  isFinishedStatus,
  isSilentGameWithinLiveWindow,
  isSuspendedStatus,
  suspendedSummary,
  venueSettledSummary,
} from "@/lib/eventState";
import { PREMATCH_SAID, prematchReading } from "@/lib/prematchReading";
import { awayIsTheComplement, sportPricesADraw } from "@/lib/drawPricedWinner";
import { resolveWithheldAwayCellLabel250A } from "@/lib/headlineModel199";
import { probabilityBarPair, SEGMENT_OPACITY } from "@/lib/probabilityBarPair";
import { resolveMatchupTeamColors } from "@/lib/teamColors";
import { teamCrestInitials, teamShortNames } from "@/lib/teamShortName";
import TeamNameLink from "./TeamNameLink";
import ProjectedFinalLine from "./ProjectedFinalLine";
import { cardProjectedFinal, liveCardProjectedFinal, projectedFinalLabel } from "@/lib/projectedFinalPair";
import { finalForecastComparison, finalScorePeriod } from "@/lib/finalForecastComparison";
import EventCard183A, { buildUnifiedCardFromFeed } from "./EventCard183A";
import { isWebGameCard183AEnabled } from "@/lib/gameCard183AFlag";
import { isStoredOpeningChance } from "@/lib/probabilityEvidence";

export interface FeedCardPinBinding {
  pinned: boolean;
  onToggle: () => void;
  atMax: boolean;
  noun?: string;
}

interface FeedCardProps {
  item: FeedItem;
  onThumbsUp?: (category: string) => void;
  onThumbsDown?: (category: string) => void;
  category?: string;
  collectionCard?: boolean;
  hideSportLabel?: boolean;
  eventPinFor?: (eventId: number) => FeedCardPinBinding | undefined;
  futuresPinFor?: (futuresId: number) => FeedCardPinBinding | undefined;
}

export default function FeedCard({ item, onThumbsUp, onThumbsDown, category, collectionCard, hideSportLabel, eventPinFor, futuresPinFor }: FeedCardProps) {
  // L2-215 Item 1: fail-closed defense-in-depth (#1486). The Sports page filters
  // empty predictive envelopes at its section boundary; guard the leaf too so an
  // empty concept/futures/tournament can never render as a bare tile.
  if (!feedItemHasRenderableContent(item)) return null;

  if (item.type === "event") {
    const eventData = item.data as FeedEventData;
    return (
      <EventFeedCard
        item={item}
        data={eventData}
        onThumbsUp={onThumbsUp}
        onThumbsDown={onThumbsDown}
        category={category}
        hideSportLabel={hideSportLabel}
        pin={eventPinFor?.(eventData.id)}
      />
    );
  }

  if (item.type === "tournament") {
    const td = item.data as FeedTournamentData;
    // Adapt FeedTournamentData → GolfTournament shape for TournamentCard
    const tournament: GolfTournament = {
      key: td.key,
      name: td.name,
      slug: td.slug,
      is_major: td.is_major,
      tour: td.tour,
      tour_label: td.tour_label,
      commence_time: td.commence_time ?? null,
      resolution_date: td.resolution_date ?? null,
      start_date: td.start_date,
      end_date: td.end_date,
      venue: td.venue,
      location: td.location,
      schedule_status: td.schedule_status,
      market_ids: td.market_ids,
      champion: td.champion ?? null,
      golfers: td.golfers.map((g) => ({
        name: g.name,
        probability: g.probability,
        rank: g.rank,
        movement_24h: g.movement_24h,
        american_odds: null,
        opening_probability: null,
        sources: {},
      })),
    };
    const pinMarketId =
      td.market_ids?.find((id) => futuresPinFor?.(id)?.pinned) ?? td.market_ids?.[0];
    const tournamentPin = pinMarketId != null ? futuresPinFor?.(pinMarketId) : undefined;
    return <TournamentCard tournament={tournament} whatHit={td.marquee_whathit === true} pin={tournamentPin} />;
  }

  if (item.type === "concept") {
    return <ConceptFeedCard item={item} data={item.data as FeedConceptData} />;
  }

  // #2597 — the arm below is a DEFAULT, not a `futures` branch, so every type
  // this ladder does not name renders as a futures card. `bundle` reached it and
  // the futures card read `top_outcomes.length` off data that has none, which
  // took down `/categories/tennis`, `/categories/soccer` and `/categories/politics`
  // whole, behind an error boundary, during the US Open.
  //
  // `groupFeedIntoSections` now unfolds bundles before they get here, so on
  // `/categories/*` and `/sports` this branch is the backstop. `/my-stuff` calls
  // FeedCard directly on raw feed items and has no sectioner, so for that surface
  // it is the only fix. Both callers get the same answer: the members, as their
  // real cards. `flattenFeedBundles` is depth-capped, so the recursion below
  // cannot re-enter this branch.
  if (item.type === "bundle") {
    const bundle = item.data as FeedBundleData;
    const members = flattenFeedBundles([item]);
    if (members.length === 0) return null;
    return (
      <>
        {members.map((member, i) => (
          <FeedCard
            key={`bundle-${bundle.id}-${i}`}
            item={member}
            onThumbsUp={onThumbsUp}
            onThumbsDown={onThumbsDown}
            category={category}
            collectionCard={collectionCard}
            eventPinFor={eventPinFor}
            futuresPinFor={futuresPinFor}
          />
        ))}
      </>
    );
  }

  const futuresData = item.data as FeedFuturesData;
  return (
    <FuturesFeedCard
      item={item}
      data={futuresData}
      onThumbsUp={onThumbsUp}
      onThumbsDown={onThumbsDown}
      category={category}
      collectionCard={collectionCard}
      pin={futuresPinFor?.(futuresData.id)}
    />
  );
}

// ============================================================================
// Helpers
// ============================================================================

/**
 * Format a finished game's date for staleness context.
 *
 * UX-P045: the body moved to `@/lib/gameTimeLabel` unchanged. It used to live
 * here as a module-private function, which is precisely why the Discover card —
 * the default landing page, and the surface that needed it most — never got it.
 */
function formatFinishedDate(commenceTime: string): string {
  return formatFinishedGameLabel(commenceTime, Date.now(), "relative");
}

// ============================================================================
// Reason badge — styled pill with contextual icon (matches iOS EventCardView)
// ============================================================================

// #5749 — these patterns match the PHRASE a reason template emits, never a bare
// word that a name can supply. Every reason a card carries is a template from
// `feed_reasons.py` / `highlights.py` with a team or market name interpolated
// into it, so a classifier that reads the rendered sentence is reading the name
// too: `"kentucky wildcats leading after starting at 24%".includes("wild")` was
// true, and 27 of 5,592 distinct team names (16 on "wild", 11 on "even") styled
// their own cards. The Minnesota Wild claimed a lead change in every state it
// was ever in, and Benevento was always "virtually even".
//
// Word boundaries alone are not the fix: `\bwild\b` still matches "Minnesota
// Wild". The keyword has to be pinned to the words the template puts around it
// — "wild GAME", "close MATCHUP" — because that is the part a name cannot forge.
// Boundaries are enough for `upset`/`underdog`/`odds`/`shifted`, which measured
// 0 team names and are not name-shaped; they are used there so the family stays
// legible next to the two that needed phrases.
const REASON_STYLES: ReadonlyArray<{
  pattern: RegExp;
  icon: string;
  colorClass: string;
  bgClass: string;
}> = [
  // "Upset result" · "Won as 24% underdog" · "Upset brewing" · "Recent upset"
  { pattern: /\bupsets?\b|\bunderdogs?\b/, icon: "⚠", colorClass: "text-orange-500", bgClass: "bg-orange-500/10" },
  // "Virtually even" · "Tight game" · "Close matchup" · "Starting soon — close matchup"
  {
    pattern: /\bvirtually even\b|\btight game\b|\bclose (?:matchup|game)\b/,
    icon: "⚖",
    colorClass: "text-blue-500",
    bgClass: "bg-blue-500/10",
  },
  // "Big odds movement in X" · "X odds shifted 12% since open" · "Shifted since Tuesday" · "Line moving"
  { pattern: /\bline mov|\bshifted\b|\bodds\b/, icon: "↕", colorClass: "text-purple-500", bgClass: "bg-purple-500/10" },
  // "Starting soon"
  { pattern: /\bstarting soon\b/, icon: "🕐", colorClass: "text-green-500", bgClass: "bg-green-500/10" },
  // "Wild game" — the ONLY served reason this family has; "wild" alone was the hijack.
  { pattern: /\bwild game\b|\blead change|\bexciting\b/, icon: "⚡", colorClass: "text-yellow-500", bgClass: "bg-yellow-500/10" },
];

function reasonStyle(text: string): { icon: string | null; colorClass: string; bgClass: string } {
  const lower = text.toLowerCase();
  for (const style of REASON_STYLES) {
    if (style.pattern.test(lower)) {
      return { icon: style.icon, colorClass: style.colorClass, bgClass: style.bgClass };
    }
  }
  return { icon: null, colorClass: "text-text-secondary", bgClass: "" };
}

function ReasonBadge({ text, truncate }: { text: string; truncate?: boolean }) {
  const { icon, colorClass, bgClass } = reasonStyle(text);

  if (!bgClass) {
    // No special styling — render as plain text (backward compat)
    return <p className={`text-xs text-text-secondary ${truncate ? "truncate" : ""}`}>{text}</p>;
  }

  // #3075 — `min-w-0` is what makes the `truncate` below reachable, and without it this
  // badge pushed `Opened X/Y` on top of the thumbs.
  //
  // Measured on production `/sports` at 390px, one 290px footer group, the two branches
  // side by side: the plain-text branch above shrank to 206.3px and clipped; this one held
  // at 285.4px. A flex item's `min-width: auto` floors it at min-content, and only the
  // plain branch escapes that floor — it has `overflow:hidden` (via `truncate`), which
  // resolves the automatic minimum to 0. This branch's outer span has visible overflow, so
  // the floor applied, the badge never yielded, and the `flex-shrink-0` `Opened 76/24`
  // sibling was laid out at 318.5→393.3 while the thumb buttons begin at 323. The text was
  // inside a real button's hit rectangle by 20px, so a tap aimed at the pre-game context
  // fired a DOWNVOTE — a personalization signal, silently mistraining the feed for anyone
  // who taps the number they were reading.
  //
  // 🔴 Gated on `truncate`, and not added unconditionally. `min-w-0` lets the badge shrink
  // BELOW its content; that is only safe when the inner span is allowed to ellipsize. On a
  // finished card the call site passes `truncate={false}` deliberately, and an unconditional
  // `min-w-0` would shrink the box while the un-truncated text kept painting past it — the
  // same defect, arrived at from the other side. Shrinkable exactly when abbreviatable.
  return (
    <span className={`inline-flex items-center gap-1 text-[11px] font-medium px-1.5 py-0.5 rounded-full ${colorClass} ${bgClass} ${truncate ? "min-w-0" : ""}`}>
      {icon && <span className="text-[10px] flex-shrink-0">{icon}</span>}
      <span className={truncate ? "truncate" : ""}>{text}</span>
    </span>
  );
}

// ============================================================================
// Thumbs buttons — shared by both card types
// ============================================================================

function ThumbButtons({
  category,
  onThumbsUp,
  onThumbsDown,
}: {
  category?: string;
  onThumbsUp?: (category: string) => void;
  onThumbsDown?: (category: string) => void;
}) {
  if (!category || (!onThumbsUp && !onThumbsDown)) return null;

  // #4168 — each button is a 24×24 target (12px glyph + `p-1.5`) with 4px between them. They were
  // 20×20 and 2px apart on production `/sports` at 390px: two OPPOSITE personalization signals under
  // WCAG 2.5.8's 24px floor, so a thumb aimed at 👍 that landed 3px right sent 👎. `-my-0.5` keeps the
  // row the height it was — the 4px of extra target sits in the card's own padding, over no text.
  // The row gains 10px of width, which the footer's left group absorbs (`min-w-0 flex-1`, #3075).
  return (
    <div className="flex items-center gap-1 -my-0.5 ml-auto flex-shrink-0">
      <button
        onClick={(e) => {
          e.preventDefault();
          e.stopPropagation();
          onThumbsUp?.(category);
        }}
        className="p-1.5 text-text-muted/40 hover:text-accent-live transition-colors rounded"
        title="More like this"
        aria-label="More like this"
      >
        <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={2} strokeLinecap="round" strokeLinejoin="round">
          <path d="M7 10v12" />
          <path d="M15 5.88L14 10h5.83a2 2 0 011.92 2.56l-2.33 8A2 2 0 0117.5 22H4a2 2 0 01-2-2v-8a2 2 0 012-2h2.76a2 2 0 001.79-1.11L12 2a3.13 3.13 0 013 3.88z" />
        </svg>
      </button>
      <button
        onClick={(e) => {
          e.preventDefault();
          e.stopPropagation();
          onThumbsDown?.(category);
        }}
        className="p-1.5 text-text-muted/40 hover:text-accent-danger transition-colors rounded"
        title="Less like this"
        aria-label="Less like this"
      >
        <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={2} strokeLinecap="round" strokeLinejoin="round">
          <path d="M17 14V2" />
          <path d="M9 18.12L10 14H4.17a2 2 0 01-1.92-2.56l2.33-8A2 2 0 016.5 2H20a2 2 0 012 2v8a2 2 0 01-2 2h-2.76a2 2 0 00-1.79 1.11L12 22a3.13 3.13 0 01-3-3.88z" />
        </svg>
      </button>
    </div>
  );
}

// ============================================================================
// Team logo — small inline logo with fallback
// ============================================================================

function TeamLogo({
  url,
  name,
  color,
  isFlag,
  sport,
  abbreviation,
}: {
  url: string | null | undefined;
  name: string;
  color?: string | null;
  isFlag?: boolean;
  sport?: string | null;
  abbreviation?: string | null;
}) {
  const [imgError, setImgError] = useState(false);
  const resolvedUrl = url || (!isFlag ? espnTeamLogoByName(name, sport) : null);

  if (resolvedUrl && !imgError) {
    return (
      <Image
        src={resolvedUrl}
        alt={name}
        width={20}
        height={isFlag ? 15 : 20}
        className={`flex-shrink-0 ${isFlag ? "rounded-sm" : "rounded-sm"}`}
        unoptimized
        onError={() => setImgError(true)}
      />
    );
  }
  // #2882's neighbour: the same crest square as `EventCard`, and it had the
  // same inline initialism, so a doubles side rendered "S/" here too. One rule,
  // one place — see `teamCrestInitials`.
  const initials = teamCrestInitials(name, sport, abbreviation);
  return (
    <div
      className={`w-5 h-5 rounded-sm flex-shrink-0 flex items-center justify-center font-bold text-white/90 ${
        initials.length >= 4 ? "text-[7px] tracking-tighter" : "text-[9px]"
      }`}
      style={{ backgroundColor: color || "#6b7280" }}
    >
      {initials}
    </div>
  );
}

// ============================================================================
// Event Feed Card
// ============================================================================

function EventFeedCard({
  item,
  data,
  onThumbsUp,
  onThumbsDown,
  category,
  hideSportLabel,
  pin,
}: {
  item: FeedItem;
  data: FeedEventData;
  onThumbsUp?: (category: string) => void;
  onThumbsDown?: (category: string) => void;
  category?: string;
  hideSportLabel?: boolean;
  pin?: FeedCardPinBinding;
}) {
  const { track } = useAnalyticsContext();
  if (isWebGameCard183AEnabled()) {
    const unified = buildUnifiedCardFromFeed(item, data);
    return (
      <EventCard183A
        card={unified}
        surface="standard"
        hideSportLabel={hideSportLabel}
        isPinned={pin?.pinned ?? false}
        pinDisabled={Boolean(pin?.atMax && !pin?.pinned)}
        onPinToggle={pin?.onToggle}
        onCardClick={() =>
          track("event_card_click", {
            event_id: data.id,
            sport: data.sport || "unknown",
            league: data.sport || "unknown",
            league_tier: 1 as 1 | 2 | 3,
            home_team: data.home_team,
            away_team: data.away_team,
            status: data.status,
            home_probability: unified.home_prob,
            away_probability: unified.away_prob,
            is_close_game:
              unified.home_prob !== null &&
              unified.away_prob !== null &&
              Math.abs(unified.home_prob - unified.away_prob) < 0.1,
            is_live: data.status === "live",
            source_section: "feed" as const,
            position_index: 0,
            minutes_to_start: Math.round(
              (new Date(data.commence_time).getTime() - Date.now()) / 60000,
            ),
          })
        }
      />
    );
  }
  const calledOffStoppage = authorityStoppageLabel(data.espn?.period);
  const sourceStoppage = authoritySourceStoppageLabel(data.espn?.period);
  const silentWithinLive = isSilentGameWithinLiveWindow(
    data.status,
    data.commence_time,
    data.sport,
    undefined,
    {
      stoppage: calledOffStoppage,
      sourceStoppage,
      venueSettled: data.venue_settled,
      venueSettledResult: data.venue_settled_result,
      venueClosedNoWinner: data.venue_closed_no_winner,
      awayScore: data.away_score,
      homeScore: data.home_score,
    },
  );
  const isLive = data.status === "live" || silentWithinLive;
  const isFinished = isFinishedStatus(data.status);
  const isSuspended = !silentWithinLive && isSuspendedStatus(data.status);
  const isScheduled = data.status === "scheduled";
  // #2920 / #9483 — the projected final the league/search card and the event
  // headline print, admitted by the same rule (`cardProjectedFinal`). Before
  // play: a scheduled row whose kickoff has passed is no longer "before".
  // Live: only the producer's marked in-play pair, read against the score this
  // card prints (`liveCardProjectedFinal`) — never the bare pair, which can be
  // a pregame reading on a live row. Live means started too, as on the league
  // card and the page: a live row whose start is still ahead by this clock is
  // where the page prints its pregame pair. Never a second, card-local calculation.
  const projectedNames = teamShortNames(
    { name: data.home_team, abbreviation: data.home_team_data?.abbreviation },
    { name: data.away_team, abbreviation: data.away_team_data?.abbreviation },
    data.sport,
  );
  const feedChance = {
    home: data.current_odds?.home_probability ?? null,
    away: data.current_odds?.away_probability ?? null,
  };
  const projectedFinal =
    isScheduled && Date.parse(data.commence_time) > Date.now()
      ? cardProjectedFinal(data.current_odds, data.sport, feedChance)
      : isLive && Date.parse(data.commence_time) <= Date.now()
        ? liveCardProjectedFinal(
            data.current_odds,
            data.sport,
            data.commence_time,
            {
              home: data.home_score,
              away: data.away_score,
            },
            feedChance,
          )
        : null;
  // #11296 — on a final, the sportsbooks' last pair before the scheduled start,
  // by the same rule as the league card and the headline; empty while a row
  // carries no `pregame_projection`. Soccer reads the row's served period.
  const finalForecast = finalForecastComparison({
    sportKey: data.sport,
    status: data.status,
    homeScore: data.home_score,
    awayScore: data.away_score,
    actualPeriod: finalScorePeriod(data.sport, data.final_score_period),
    projection: data.pregame_projection,
  });
  // #8635: the server's last-resort highlight for a live game is the word
  // "Live", which repeats the green LIVE chip beside it. Drop only that echo; a
  // live label that says something new ("Odds moved", "Wild game") still shows.
  const rawHighlightLabel = data.highlight?.label?.trim() || "";
  const highlightLabel =
    isLive && rawHighlightLabel.toLowerCase() === "live" ? "" : rawHighlightLabel;
  const forecastOdds = isStoredOpeningChance(data) ? undefined : data.current_odds;
  const homeProb = forecastOdds?.home_probability ?? null;
  const awayProb = forecastOdds?.away_probability ?? null;
  const hasScore =
    !silentWithinLive &&
    (isLive || isFinished) &&
    data.home_score !== null &&
    data.away_score !== null;

  // Determine winner for finished events
  const homeWon = isFinished && data.home_score != null && data.away_score != null && data.home_score > data.away_score;
  const awayWon = isFinished && data.home_score != null && data.away_score != null && data.away_score > data.home_score;

  // For finished events, show opening odds (pre-game prediction context).
  // Fall back to current aggregate if opening odds aren't available.
  const openingHome = data.opening_odds?.home_probability ?? null;
  const openingAway = data.opening_odds?.away_probability ?? null;
  const displayHomeProb = isFinished ? (openingHome ?? homeProb) : homeProb;
  const displayAwayProb = isFinished ? (openingAway ?? awayProb) : awayProb;
  // ═══ #6238 — THE AWAY SLOT ON A SPORT THAT PRICES A DRAW ═══
  //
  // `lib/drawPricedWinner.ts` carries the argument and the measurements; the
  // hero and the chart readout already ask it. This card never did, and it is
  // the surface a reader meets FIRST: on 2026-09-16 `/sports` at 390px drew six
  // soccer cards summing to exactly 100, including Sevilla v Deportivo printed
  // **74% / 26% at half-time in a 0–0** — no room at all for the outcome the
  // match was actually in.
  //
  // The feed derives `away_probability` as `1 − home`, so what sits under the
  // away crest is "the home team does not win" — away win OR draw — wearing the
  // away team's name. It is withheld rather than corrected because there is no
  // away price to read (the payload carries none, and `draw_probability` is NULL
  // fleet-wide). The home number is KEPT: it is the one thing this card exists
  // to say, and #1011 repaired it at the source on 2026-09-16.
  //
  // THREE representations on this one card say it, so all three ask: the chips,
  // the `Opened X/Y` footer, and the two-colour bar — a bar split 74/26 is the
  // same claim in pixels. Doing one and not the others is how a card comes to
  // contradict itself in a single frame (#5696's lesson on the hero).
  // PER PAIR, not per sport. The chips and the `Opened` footer below read two
  // DIFFERENT pairs and legitimately answer differently: measured on production
  // 2026-09-16, all 13 live soccer cards carried a `current_odds` pair summing
  // to exactly 1.0000 while 11 of the 13 carried an `opening_odds` pair summing
  // to 0.68–0.94 — de-vigged across the whole board since #1011, with the draw
  // as the residual. That opening away figure is a REAL away price, and a
  // sport-keyed withhold deleted it. See `awayIsTheComplement`.
  const threeWayForecast = forecastOdds as
    | {
        draw_probability?: number | null;
        home_rendered_percent?: number | null;
        draw_rendered_percent?: number | null;
        away_rendered_percent?: number | null;
      }
    | undefined;
  const rawCurrentDraw = threeWayForecast?.draw_probability ?? null;
  const hasExplicitThreeWayCurrent =
    sportPricesADraw(data.sport) &&
    !isFinished &&
    !isSuspended &&
    displayHomeProb !== null &&
    displayAwayProb !== null &&
    rawCurrentDraw !== null &&
    Number.isFinite(rawCurrentDraw) &&
    rawCurrentDraw > 0 &&
    rawCurrentDraw < 1 &&
    displayHomeProb + displayAwayProb + rawCurrentDraw > 0.8 &&
    displayHomeProb + displayAwayProb + rawCurrentDraw < 1.25;
  const awayWithheld =
    !hasExplicitThreeWayCurrent &&
    awayIsTheComplement(displayAwayProb, displayHomeProb, data.sport);
  const isDrawFinal =
    isFinished &&
    data.home_score != null &&
    data.away_score != null &&
    data.home_score === data.away_score;
  const unavailableLabel250A = resolveWithheldAwayCellLabel250A(
    data,
    isLive ? "during" : "before",
    Date.now(),
  );
  // UX-P114 — the chips below print BOTH sides of one question, and the feed
  // derives away as `1 - home`, so rounding them independently printed 101
  // whenever the blend landed on a half-percent (34 of 414 live/upcoming events,
  // 2026-08-21). Same decision as the Discover card's strip.
  //
  // The served percents describe `current_odds`, and the chips only render when
  // `!isFinished` — i.e. exactly when `displayProb` IS `current_odds`. The
  // `opening_odds` branch above therefore never reaches them, which is why the
  // served values can be used directly rather than being matched to their source.
  //
  // #2279 — BOTH SERVED OR NEITHER. This site coalesced per side, so a payload
  // carrying one field and not the other printed a served value beside a derived
  // one — the same 101 from the other direction, on a cached response or a
  // partial rollout.
  const [awayPct, homePct] = servedDuelPercents(
    displayAwayProb,
    displayHomeProb,
    forecastOdds?.away_rendered_percent,
    forecastOdds?.home_rendered_percent,
  );
  let chipAwayPct = awayPct;
  let chipHomePct = homePct;
  let drawPct: number | null = null;
  if (hasExplicitThreeWayCurrent) {
    const sh = threeWayForecast?.home_rendered_percent;
    const sd = threeWayForecast?.draw_rendered_percent;
    const sa = threeWayForecast?.away_rendered_percent;
    if (
      typeof sh === "number" &&
      typeof sd === "number" &&
      typeof sa === "number" &&
      Number.isInteger(sh) &&
      Number.isInteger(sd) &&
      Number.isInteger(sa) &&
      sh + sd + sa === 100
    ) {
      chipHomePct = sh;
      drawPct = sd;
      chipAwayPct = sa;
    } else {
      [chipHomePct, drawPct, chipAwayPct] = renderedThreeWayPercents(
        displayHomeProb as number,
        rawCurrentDraw as number,
        displayAwayProb as number,
      );
    }
  }

  // Team colors for the probability bar and missing-logo badges. Decided as a
  // PAIR (#2962 + Ruling 197): when both teams share a hue family or are
  // near-identical, away switches to its secondary colour or slate grey.
  const homeColor = data.home_team_data?.primary_color ?? null;
  const awayColor = data.away_team_data?.primary_color ?? null;
  const awaySecondary = data.away_team_data?.secondary_color ?? null;
  const matchupBadgeColors = resolveMatchupTeamColors({
    homePrimary: homeColor,
    awayPrimary: awayColor,
    homeSecondary: data.home_team_data?.secondary_color,
    awaySecondary,
  });
  const barPair = probabilityBarPair(awayColor, homeColor, SEGMENT_OPACITY, awaySecondary);

  // International sport detection — show flags instead of team logos
  const showFlags = isInternationalSport(data.sport);
  const homeFlagImgUrl = showFlags ? flagUrl(data.home_team) : null;
  const awayFlagImgUrl = showFlags ? flagUrl(data.away_team) : null;

  // ux/1052 item 5 — a tennis card showed initials because the payload carried
  // no face. It does now (#2919), for one-on-one sports, pinned and verified
  // server-side. PRECEDENCE, and the order matters:
  //
  //   1. the served headshot — a picture of the person, the best answer;
  //   2. the served flag — what every draw sheet has printed for fifty years,
  //      and the right answer for the 20 registered players with no face;
  //   3. whatever the card already did — `flagUrl()` by country name for
  //      international team sports, then `espnTeamLogoByName()`, then initials.
  //
  // Served values never override an existing crest for a TEAM sport, because
  // the server only ever fills them for individual ones.
  const homeServedFace = data.home_image_url ?? null;
  const awayServedFace = data.away_image_url ?? null;
  const homeServedFlag = data.home_flag_url ?? null;
  const awayServedFlag = data.away_flag_url ?? null;
  const homeParticipantUrl = homeServedFace || homeServedFlag || homeFlagImgUrl;
  const awayParticipantUrl = awayServedFace || awayServedFlag || awayFlagImgUrl;
  // A flag is laid out 20x15; a headshot is square. So "is this a flag?" must
  // follow what we are ACTUALLY drawing, not what the sport usually gets — a
  // headshot squashed into 20x15 is the bug this flag would cause.
  const homeIsFlag = !homeServedFace && !!(homeServedFlag || homeFlagImgUrl);
  const awayIsFlag = !awayServedFace && !!(awayServedFlag || awayFlagImgUrl);

  // Sport emoji
  const sportEmoji = data.sport ? getEmojiForLeague(data.sport) : null;
  const leagueName = data.sport ? getSportLabel(data.sport, data.sport_name) : null;

  // Game time for scheduled events
  // #8954 — an unannounced start (#8841) prints its day and "TBD", never the
  // placeholder hour as a clock; the feed serves the same flag `/api/events` does.
  const gameTime = isScheduled
    ? data.start_is_tbd === true
      ? formatTbdStartLabel(data.commence_time)
      : formatScheduledGameLabel(data.commence_time)
    : null;

  // Date/time for finished events (staleness context)
  const finishedTime = isFinished ? formatFinishedDate(data.commence_time) : null;

  // #6361 — the same context for a card nobody reported a result on, which had
  // none at all. DATE-ONLY, and deliberately NOT `formatFinishedDate`: that one
  // is the "relative" style, which renders `Today 7:00 PM` for a same-day
  // fixture, and a time of day beside "No result reported" is exactly the
  // future-tense start time live/048 refused on this branch. "compact" is the
  // shared helper's date-only form and carries the same gotcha #14 guard, so an
  // impossible future `commence_time` yields "" — render no date — rather than
  // a lie.
  const unreportedDate = isSuspended
    ? formatFinishedGameLabel(data.commence_time, Date.now(), "compact")
    : null;

  // #5811 — THE CARD STOPS DENYING A RESULT ITS OWN PAYLOAD CARRIES, on the
  // feed card too. `/sports` printed "No result reported · Sep 29" over
  // Borando–Escuza (15320966) while `/events/15320966` read "Settled · Ian
  // Escuza wins". `EventCard`'s #7070 decision, word for word: computed BESIDE
  // `isSuspended`, never instead of it — the withheld chips and bar stay right
  // about a match nothing is reporting on; only the sentence was wrong.
  // `venueSettledSummary` is null on every row the venue has not graded and on
  // every cached payload without the keys, so those cards are untouched.
  const venueSettledSentence = isSuspended
    ? venueSettledSummary(data.venue_settled, data.venue_settled_result, data.venue_closed_no_winner)
    : null;

  // ═══ ux/1041 (#2752): THE LIVE SCORE READS IN THE CARD'S OWN ORDER ═══
  //
  // Everything else on this card counts AWAY first — the two team rows below
  // (away name above home name), the probability chips beside them, and the
  // card's own `aria-label` ("{away} at {home}"). The live score was the single
  // element that counted the other way, and it did so as a BARE ORDERED PAIR
  // with nothing beside it to say which number was whose, so a reader paired the
  // first number with the first name and got the leader backwards.
  //
  // Measured on production `6af4de00` (#2752): a card printing "3 - 2" above
  // "St. Louis Cardinals 17% / Los Angeles Dodgers 83%" while the DODGERS led
  // 3-2 — so the card showed the side it priced at 17% as the one ahead, and
  // contradicted itself in two numbers. A second specimen the same minute read
  // "6 - 8" with Detroit listed first at 94%, Detroit having scored the 8.
  //
  // ONE ORDERED LIST FEEDS BOTH THE VISIBLE PAIR AND THE SPOKEN SENTENCE, and
  // that is the fix rather than swapping two operands. A bare pair carries its
  // meaning in its position, so it can be re-inverted by any later edit and
  // still look deliberate — which is exactly how it reached production, and how
  // it then propagated into the suspended line below. Stating the order once
  // means the `aria-label` cannot drift from the digits, a screen reader gets
  // each number attached to its team, and a guard can assert the PAIRING
  // instead of a position.
  //
  // The finished card binds per row instead (the score sits in each team's own
  // row); folding this branch into that treatment is the better end state and is
  // named as a follow-up — it belongs on top of #2747/PR #2810, which is
  // token-granted and unmerged and moves the settled score into the right-hand
  // column. Nothing here touches a line that PR edits.
  const liveScoreLine =
    hasScore && !isFinished
      ? [
          { team: data.away_team, score: data.away_score },
          { team: data.home_team, score: data.home_score },
        ]
      : null;

  // Opening odds context for live games.
  //
  // UX-P166 — this prints BOTH sides of one question in fixed positions, so it is
  // a duel and not two numbers that happen to sit together. Rounding them
  // independently printed 101 whenever the opening line landed on a half-percent,
  // and the opening line lands there constantly: measured on production
  // 2026-08-29 over every event carrying one, ALL 24,117 are complement pairs and
  // 207 print 101 (115 completed, 91 closed, 1 live at the time of measurement).
  // Zero print 99 — the one-directional skew of the half-cent grid, same
  // signature as the `current_odds` strip UX-P114 fixed above.
  //
  // Not a served value: the three `opening_odds` serializers publish the two
  // floats and no rendered percent, so the local contract fallback IS the
  // decision here rather than a stand-in for one.
  const [openedAwayPct, openedHomePct] = renderedDuelPercents(
    data.opening_odds?.away_probability,
    data.opening_odds?.home_probability,
  );
  // ═══ ux/1036: LIVE ONLY. A SETTLED CARD GIVES EACH TEAM ITS OWN NUMBER ═══
  //
  // Alex, on /sports "Just Happened" at phone width: "How come none of these
  // show pre-event probability?" — reading a column of FINAL cards on which THIS
  // was the only pre-match figure. It is one grey string carrying two numbers,
  // and it never says which team is the 40. The live card three rows up gives
  // each team its own.
  //
  // So the settled card takes the per-team treatment below, and this footnote
  // stops running on it — "drop 'Opened x/y' once the per-team numbers exist".
  // A LIVE card keeps it unchanged: it is showing the CURRENT split per team, so
  // the opening is genuinely a second, comparative fact there rather than the
  // only one.
  // ═══ ux/1041 (#2689): AND THE OPENING PAIR READS THE SAME WAY ═══
  //
  // The same defect as the live score above, one line apart and on the same
  // card: `Opened {home}/{away}` printed under rows that start with the AWAY
  // team. #2689 measured 10 of 10 rows reversed — and because
  // `renderedDuelPercents` publishes an exact complement pair, the swap CROSSES
  // 50% on every match that did not open exactly even. It inverts the favourite
  // BY CONSTRUCTION, not as a property of one afternoon's slate, so the count
  // cannot decay. Worst measured case: a live US Open card listing Bu
  // Yunchaokete first and printing `Opened 89/11` when Bu opened at 11.2% —
  // 200px from a *correct* "leading as underdog" badge.
  //
  // ONLY THIS CARD MOVES. `components/EventCard.tsx` and the event page both
  // list HOME above AWAY and both label home-first, so they are right and are
  // the control; this card reused their label string without matching their row
  // order. Same shape as the suspended line below: the string was borrowed, the
  // order was not checked.
  //
  // Away-first, from ONE ordered list, and the teams are named in the accessible
  // sentence for the same reason as the score: a bare pair means whatever its
  // position means, and this card has now had two of them read the wrong way
  // round. `openedContext` stays a plain string because three call sites below
  // use it as a truthiness gate.
  // ═══ #6238 — THE OPENING PAIR IS THE SAME COMPLEMENT AT AN EARLIER INSTANT ═══
  //
  // `opening_odds` is derived the same way `current_odds` is, so withholding the
  // chips above and leaving this footer printing `Opened 71/29` would move the
  // false number three rows down the card rather than delete it — #5696's
  // lesson on the hero, and the reason native's card fixed both together.
  //
  // It is NOT dropped: the home opening figure is as legitimate as the home
  // current one, and this footer is the only pre-match context a live card
  // carries. It loses the PAIR, and with it the positional attribution that let
  // both numbers go unnamed — away-first, home-second, matching the rows above.
  // One number in that slot would inherit the away position and read as the away
  // team's. So it names its survivor, in native's words
  // (`EventCardView.footerRow`): `Opened LIV 71%`. Short names come from the
  // PAIR helper, never per side — #3430, because "Tigers" is not a name when
  // both sides shorten to it.
  const openedAwayWithheld = awayIsTheComplement(
    data.opening_odds?.away_probability,
    data.opening_odds?.home_probability,
    data.sport,
  );
  const openedLine =
    isLive && openedHomePct !== null && (openedAwayPct !== null || openedAwayWithheld)
      ? openedAwayWithheld
        ? [{ team: data.home_team, percent: openedHomePct }]
        : [
            { team: data.away_team, percent: openedAwayPct! },
            { team: data.home_team, percent: openedHomePct },
          ]
      : null;
  const openedContext = openedLine
    ? openedAwayWithheld
      ? `Opened ${teamShortNames({ name: data.home_team }, { name: data.away_team }, data.sport).home} ${openedHomePct}%`
      : `Opened ${openedLine.map((side) => side.percent).join("/")}`
    : null;
  const openedSaid = openedLine
    ? openedLine.map((side) => `${side.team} opened at ${side.percent}%`).join(", ")
    : undefined;

  // ═══ THE PER-TEAM PRE-MATCH READING (ux/1036 Tier A) ═══
  //
  // Server-resolved down Alex's ladder — Kalshi → Polymarket → books, ordered
  // and never merged — with the rung named so a books number can say it is one.
  // `lib/prematchReading.ts` owns the fallback for a cached payload predating
  // `prematch_odds`, and the reason only the books rung carries a label.
  const prematch = isFinished ? prematchReading(data) : null;
  const rawPrematchDraw = isFinished
    ? ((data.prematch_odds as { draw_probability?: number | null } | undefined)?.draw_probability ?? null)
    : null;
  const prematchDrawPct =
    rawPrematchDraw != null &&
    Number.isFinite(rawPrematchDraw) &&
    rawPrematchDraw > 0 &&
    rawPrematchDraw < 1
      ? renderedPercent(rawPrematchDraw)
      : null;
  // THE SPOKEN SENTENCE NAMES NO VENUE (D65). It used to fork on the rung, so a
  // books median was read out as "sportsbooks opened" — a repair for the older
  // bug where "the market gave" was said over a sportsbook median. Alex ruled
  // the fork away: "pre-match probability" is true of every rung, so there is no
  // venue claim left to get wrong. One phrase, owned by `prematchReading`.
  const prematchSaid = PREMATCH_SAID;

  // For the probability bar: finished events show opening odds, others show current
  const barHomeProb = isFinished
    ? (data.opening_odds?.home_probability ?? null)
    : displayHomeProb;
  const barAwayProb = isFinished
    ? (data.opening_odds?.away_probability ?? null)
    : displayAwayProb;

  return (
    <Link href={`/events/${data.id}`} aria-label={`${data.away_team} at ${data.home_team}${isLive ? " - Live" : isFinished ? "- Final" : isSuspended ? ` - ${venueSettledSentence ?? SUSPENDED_LABEL}` : ""}`} onClick={() => {
      track('event_card_click', {
        event_id: data.id,
        sport: data.sport || 'unknown',
        league: data.sport || 'unknown',
        league_tier: 1 as 1 | 2 | 3,
        home_team: data.home_team,
        away_team: data.away_team,
        status: data.status,
        home_probability: homeProb,
        away_probability: awayProb,
        is_close_game: homeProb !== null && awayProb !== null && Math.abs(homeProb - awayProb) < 0.1,
        is_live: isLive,
        source_section: 'feed' as const,
        position_index: 0,
        minutes_to_start: Math.round((new Date(data.commence_time).getTime() - Date.now()) / 60000),
      });
    }}>
      <div className={`
        rounded-card border border-surface-border bg-surface-card
        p-3 hover:bg-surface-elevated transition-all cursor-pointer
        ${isLive ? "ring-1 ring-accent-live/20" : ""}
      `}>
        {/* Top row: league + badges + game time/score */}
        <div className="flex items-center justify-between gap-2 mb-2">
          <div className="flex items-center flex-wrap gap-1.5 min-w-0">
            {isLive && (
              <span className="flex items-center gap-1 bg-accent-live/15 text-accent-live px-1.5 py-0.5 rounded text-[11px] font-semibold flex-shrink-0 max-w-[140px]">
                <span className="w-1.5 h-1.5 rounded-full bg-accent-live animate-pulse flex-shrink-0" />
                <span className="truncate">
                {/* UX-P051 (#1710): this site's character-count heuristic was the
                    only guard anywhere, and it was wrong in both directions — it
                    let the clock through alone ("0.0") when it rejected ESPN's
                    pre-game sentence, and it silently dropped real long labels
                    ("1st Quarter", "End of 1st Half", "End of Regulation"). The
                    shared rule reads the reported state, not the length. */}
                {silentWithinLive
                  ? "LIVE"
                  : sourceStoppage ||
                    formatLiveClockLabel(data.espn?.period, data.espn?.game_clock) ||
                    "LIVE"}
                </span>
              </span>
            )}
            {isFinished && (
              <span className="bg-surface-elevated text-text-muted px-1.5 py-0.5 rounded text-[11px] font-semibold flex-shrink-0">
                FINAL
              </span>
            )}
            {highlightLabel && (
              <span className={`px-2 py-0.5 rounded text-[11px] font-semibold flex-shrink-0 ${
                isFinished
                  ? "bg-accent-brand/15 text-accent-brand"
                  : "bg-accent-warning/15 text-accent-warning"
              }`}>
                {highlightLabel}
              </span>
            )}
            {item.headline && !isLive && !data.highlight?.label && (
              <span className="bg-accent-warning/15 text-accent-warning px-2 py-0.5 rounded text-[11px] font-semibold flex-shrink-0">
                {item.headline}
              </span>
            )}
            <PersonalizedBadge
              personalized={item.personalized}
              multiplier={item.multiplier}
              personalizationReasons={item.personalization_reasons}
            />
            {!hideSportLabel && leagueName && (
              <span
                data-testid="event-card-sport-label"
                className="text-[11px] text-text-muted tracking-wide truncate"
              >
                {sportEmoji && <span className="mr-0.5">{sportEmoji}</span>}
                {leagueName}
              </span>
            )}
          </div>

          {/* Right side: game time for scheduled, score for live/finished,
              and — live/048 — the suspended line, which is FIRST in the chain
              because every later arm would tell a lie about this row. */}
          {(() => {
            const stoppage = calledOffStoppage ?? sourceStoppage;
            const statusNode = isSuspended ? (
              <span
                className={`text-[11px] text-text-muted font-medium text-right leading-tight ${
                  pin ? "min-w-0" : "max-w-[46%]"
                }`}
                data-venue-settled={venueSettledSentence ? "true" : undefined}
              >
                {/* #2786 asked exactly the right question — "what order does this
                    card use for its own scores?" — and read the answer off the one
                    element that was wrong. It matched the live branch immediately
                    below, which printed `{home} - {away}` on an away-first card
                    (#2752), so the inversion propagated into this line too.
                    The RULE stands and its reference moves with it: this card is
                    away-first in its rows, its chips, its `aria-label` and now its
                    live score, so the suspended line is away-home. Both arms still
                    render into THIS SLOT and still agree, which is what #2786 was
                    for — and its guard is what makes them move together. */}
                {venueSettledSentence ??
                  suspendedSummary(
                    data.away_score,
                    data.home_score,
                    "away-home",
                    stoppage,
                  )}
                {/* #6361 — the date, after the words and in the same slot, so the
                    card reads "…no result reported · Sep 13" rather than going
                    undated while its FINISHED sibling below is dated. */}
                {unreportedDate && <> · {unreportedDate}</>}
              </span>
            ) : liveScoreLine ? (
              <span
                className="text-base font-mono font-bold flex-shrink-0 text-accent-live"
                data-testid="feed-card-live-score"
                aria-label={liveScoreLine
                  .map((side) => `${side.team} ${side.score}`)
                  .join(", ")}
              >
                {liveScoreLine.map((side) => side.score).join(" - ")}
              </span>
            ) : gameTime ? (
              <span className="text-[11px] text-text-secondary font-medium flex-shrink-0">
                {gameTime}
              </span>
            ) : finishedTime ? (
              <span className="text-[11px] text-text-muted font-medium flex-shrink-0">
                {finishedTime}
              </span>
            ) : null;

            if (!pin) return statusNode;
            return (
              <div
                className={`flex items-center justify-end gap-1.5 min-w-0 ${
                  isSuspended ? "max-w-[52%]" : "flex-shrink-0"
                }`}
              >
                {statusNode}
                <PinButton
                  variant="icon"
                  stopPropagation
                  pinned={pin.pinned}
                  onToggle={pin.onToggle}
                  atMax={pin.atMax}
                  noun={pin.noun ?? "game"}
                />
              </div>
            );
          })()}
        </div>

        {/* Main row: teams with logos + probability.

            ux/1036 — ON A FINAL CARD THE SCORE IS THE RIGHT-HAND COLUMN.
            Alex: "keep the live-card layout on FINAL cards — score bold in the
            right column AND the pre-match probability greyed beside each name."
            The score used to sit `ml-auto` INSIDE the names column, which is why
            there was nowhere for a per-team number to go and why the pre-match
            figure ended up as a footnote. Moving it into the column the live
            card uses for its probability chips is what makes the row read
            "Padres 40% ......... 5" — the same grammar the tennis hub's finished
            list has used since UX-P146. */}
        <div className="flex items-center justify-between gap-3">
          <div className="flex-1 min-w-0">
            {/* Away team */}
            <div className="flex items-center gap-1.5 mb-0.5">
              <TeamLogo url={awayParticipantUrl || data.away_team_data?.logo_small} name={data.away_team} color={matchupBadgeColors.away ?? data.away_team_data?.primary_color} isFlag={awayIsFlag} sport={data.sport} abbreviation={data.away_team_data?.abbreviation} />
              <TeamNameLink
                name={data.away_team}
                sportKey={data.sport}
                teamSlug={data.away_team_data?.slug}
                linkClassName="hover:underline"
                className={`text-sm truncate ${
                  isFinished
                    ? (awayWon ? "font-semibold text-text-primary" : "text-text-muted")
                    : `font-medium ${displayAwayProb !== null && displayAwayProb >= 0.5 ? "text-text-primary" : "text-text-secondary"}`
                }`}
              />
              {/* The prior, beside the name it is about. Grey on BOTH rows,
                  winner included: the bold treatment on this card means "this
                  is what happened", and the pre-match number is the opposite of
                  that — it is what was thought before anything had. */}
              {/* #6238 — the settled card's per-team prior is the SAME opening
                  complement the footer above withholds, so it is withheld on the
                  away side too. This one needs no dash and no naming: it sits
                  inside the away team's own row, after the crest and the name,
                  so the slot is already attributed and its absence costs the
                  surviving number nothing. That is native's rule for a
                  self-naming row (`EventCardView.probabilityWithMovement`) and
                  the reason the chips above had to do something different. */}
              {prematch &&
                prematch.awayPercent !== null &&
                !awayIsTheComplement(
                  prematch.awayProbability,
                  prematch.homeProbability,
                  data.sport,
                ) && (
                <span
                  className="flex-shrink-0 font-mono text-[11px] tabular-nums text-text-muted"
                  data-testid="feed-card-prematch-away"
                  data-prematch={prematch.awayProbability}
                  data-prematch-source={prematch.source}
                >
                  <span className="sr-only">
                    {prematchSaid} {data.away_team}{" "}
                  </span>
                  {prematch.awayPercent}%
                </span>
              )}
            </div>
            {/* Home team */}
            <div className="flex items-center gap-1.5">
              <TeamLogo url={homeParticipantUrl || data.home_team_data?.logo_small} name={data.home_team} color={matchupBadgeColors.home ?? data.home_team_data?.primary_color} isFlag={homeIsFlag} sport={data.sport} abbreviation={data.home_team_data?.abbreviation} />
              <TeamNameLink
                name={data.home_team}
                sportKey={data.sport}
                teamSlug={data.home_team_data?.slug}
                linkClassName="hover:underline"
                className={`text-sm truncate ${
                  isFinished
                    ? (homeWon ? "font-semibold text-text-primary" : "text-text-muted")
                    : `font-medium ${displayHomeProb !== null && displayHomeProb >= 0.5 ? "text-text-primary" : "text-text-secondary"}`
                }`}
              />
              {prematch && prematch.homePercent !== null && (
                <span
                  className="flex-shrink-0 font-mono text-[11px] tabular-nums text-text-muted"
                  data-testid="feed-card-prematch-home"
                  data-prematch={prematch.homeProbability}
                  data-prematch-source={prematch.source}
                >
                  <span className="sr-only">
                    {prematchSaid} {data.home_team}{" "}
                  </span>
                  {prematch.homePercent}%
                </span>
              )}
            </div>
            {hasExplicitThreeWayCurrent && (
              <div className="flex items-center gap-1.5 mt-0.5" data-testid="feed-card-draw-row">
                <span className="w-5 flex-shrink-0" aria-hidden="true" />
                <span className="text-xs font-medium text-text-muted">Draw</span>
              </div>
            )}
            {isFinished && sportPricesADraw(data.sport) && (prematchDrawPct !== null || isDrawFinal) && (
              <div className="flex items-center gap-1.5 mt-0.5" data-testid="feed-card-draw-row">
                <span className="w-5 flex-shrink-0" aria-hidden="true" />
                <span className={`text-xs ${isDrawFinal ? "font-semibold text-text-primary" : "text-text-muted"}`}>
                  Draw
                </span>
                {prematchDrawPct !== null && (
                  <span
                    className="flex-shrink-0 font-mono text-[11px] tabular-nums text-text-muted"
                    data-testid="feed-card-prematch-draw"
                    data-prematch={rawPrematchDraw ?? undefined}
                    data-prematch-source={prematch?.source}
                  >
                    <span className="sr-only">{prematchSaid} Draw </span>
                    {prematchDrawPct}%
                  </span>
                )}
              </div>
            )}
          </div>

          {/* Live/pregame probability chips — dropped on FINAL for the settled
              treatment (L2-112 Item 2: the score + bold winner tell the story),
              and dropped on SUSPENDED for the opposite reason (live/048): the
              numbers are the last live blend on a match nothing is reporting
              on, so printing them at full weight beside "no result reported"
              presents a stale line as a current read. This is the "live/pregame
              probability treatment" CERT-786 named. */}
          {/* #6238 — the gate keeps the HOME number and drops only the away one.
              Passing `displayAwayProb` through `printableAway` and stopping
              there would have rendered NOTHING on every soccer card, because
              this gate required both sides: the one-line change the helper
              invites deletes the correct number along with the false one. So
              the away side is satisfied either by a real value or by the
              withholding itself, and on a two-way sport `awayWithheld` is false
              and this reduces to exactly the condition it replaced.

              WHY THE SLOT SURVIVES. This column stacks away above home mirroring
              the rows to its left; #11344 prints plain-English availability
              ("No recent probability" / "No probability yet") in place of a
              bare dash when an outcome or the full live card has no reading. */}
          {!isFinished && !isSuspended && displayHomeProb !== null && (displayAwayProb !== null || awayWithheld) && (
            <div className="flex-shrink-0 text-right">
              {/* Away prob */}
              {awayWithheld ? (
                <div
                  className="font-mono text-sm font-bold mb-0.5 text-text-muted"
                  data-testid="feed-card-away-withheld"
                >
                  <span className="sr-only">No separate win probability for {data.away_team}. </span>
                  <span aria-hidden="true">&nbsp;</span>
                </div>
              ) : (
                <div className={`font-mono text-sm font-bold mb-0.5 ${displayAwayProb! >= 0.5 ? "text-text-primary" : "text-text-muted"}`}>
                  {formatProbability(displayAwayProb, { rendered: chipAwayPct })}
                </div>
              )}
              {/* Home prob */}
              <div className={`font-mono text-sm font-bold ${displayHomeProb >= 0.5 ? "text-text-primary" : "text-text-muted"}`}>
                {formatProbability(displayHomeProb, { rendered: chipHomePct })}
              </div>
              {hasExplicitThreeWayCurrent && (
                <div
                  className="font-mono text-sm font-bold mt-0.5 text-text-muted"
                  data-testid="feed-card-draw-prob"
                >
                  {formatProbability(rawCurrentDraw, { rendered: drawPct })}
                </div>
              )}
            </div>
          )}

          {/* The settled score, in the same column the live chips occupy. Bold
              on the winner, muted on the loser — unchanged from the treatment
              this card already had, moved. */}
          {isFinished && (data.away_score != null || data.home_score != null) && (
            <div className="flex-shrink-0 text-right" data-testid="feed-card-final-score">
              <div className={`font-mono text-sm mb-0.5 ${awayWon ? "font-bold text-text-primary" : "text-text-muted"}`}>
                {data.away_score ?? "—"}
              </div>
              <div className={`font-mono text-sm ${homeWon ? "font-bold text-text-primary" : "text-text-muted"}`}>
                {data.home_score ?? "—"}
              </div>
              {sportPricesADraw(data.sport) && (prematchDrawPct !== null || isDrawFinal) && (
                <div className="mt-0.5 text-xs" aria-hidden="true">
                  &nbsp;
                </div>
              )}
            </div>
          )}
        </div>

        {!isFinished && !isSuspended && displayHomeProb !== null && awayWithheld && (
          <p className="mt-1 text-[11px] text-text-muted" data-testid="feed-card-away-withheld-note">
            {unavailableLabel250A}
          </p>
        )}
        {!isFinished && !isSuspended && displayHomeProb === null && (
          <p className="mt-1.5 text-[11px] text-text-muted" data-testid="feed-card-prob-unavailable">
            {unavailableLabel250A}
          </p>
        )}


        {/* Probability bar — current odds for live/scheduled; dropped on FINAL
            (the settled card shows score + winner, not a live-style split) and
            on SUSPENDED, which drops it with the chips above: the bar is the
            same stale blend drawn wider, and a full-width split is the most
            confident thing on the card. On FINAL the pre-game context is also no
            longer the muted "Opened X/Y" text below: as of ux/1036 it is a
            number beside each team name, above. */}
        {/* #6238 — A BAR SPLIT 74/26 IS THE SAME CLAIM IN PIXELS.
            Withholding the away numeral and leaving a full-width two-colour
            split would keep the card's loudest statement saying exactly what
            the numeral was stopped from saying — and the bar is the element a
            reader parses without reading. So on a draw-priced sport it paints
            the HOME share only, against the neutral track, and the remainder is
            left unallocated rather than handed to the away team. The fill stays
            anchored to the right, which is the end home already grew from, so
            the bar keeps the orientation the two-colour version taught. */}
        {!isFinished && !isSuspended && barHomeProb !== null && (barAwayProb !== null || awayWithheld) && (
          <div
            className={`w-full h-1.5 rounded-full overflow-hidden mt-2 flex ${awayWithheld ? "bg-surface-elevated justify-end" : ""}`}
            data-testid="feed-card-prob-bar"
            data-away-withheld={awayWithheld ? "true" : undefined}
          >
            {/* #2962 — both segments are decided together, and at ONE opacity.
                This used to read `awayColor || "var(--color-text-muted)"` and
                `homeColor || "var(--color-accent-brand)"`; neither property has
                ever been defined, so both halves painted nothing and the bar
                was invisible on every card that lacked a team colour — which,
                since `/api/feed` never serializes `home_team_data`, is every
                card. `probabilityBarPair` guarantees two real, visible,
                distinguishable colours. Do NOT reintroduce a per-side opacity:
                the old 0.3 put the away default at 1.28:1 against the card,
                below the visibility floor the helper enforces. */}
            {!awayWithheld && (
              <div
                className="h-full transition-all rounded-l-full"
                style={{
                  width: `${hasExplicitThreeWayCurrent && chipAwayPct !== null ? chipAwayPct : Math.round(barAwayProb! * 100)}%`,
                  backgroundColor: barPair.away,
                  opacity: SEGMENT_OPACITY,
                }}
                data-bar-segment="away"
              />
            )}
            {hasExplicitThreeWayCurrent && drawPct !== null && (
              <div
                className="h-full transition-all bg-surface-border"
                style={{ width: `${drawPct}%` }}
                data-bar-segment="draw"
              />
            )}
            <div
              className={`h-full transition-all ${awayWithheld ? "rounded-full" : "rounded-r-full"}`}
              style={{
                width: `${hasExplicitThreeWayCurrent && chipHomePct !== null ? chipHomePct : Math.round(barHomeProb * 100)}%`,
                backgroundColor: barPair.home,
                opacity: SEGMENT_OPACITY,
              }}
              data-bar-segment="home"
            />
          </div>
        )}

        {/* #2920 / #9483 — the projected final, named per team, away first
            like this card's rows. Live, it sits under the score the rows
            print, which stays the card's first statement. */}
        {projectedFinal && (
          <ProjectedFinalLine
            label={projectedFinalLabel(data.sport)}
            first={{ name: projectedNames.away, score: projectedFinal.away }}
            second={{ name: projectedNames.home, score: projectedFinal.home }}
            order="away-home"
            variant="card"
            testId="feed-card-projected-final"
          />
        )}
        {finalForecast && (
          <ProjectedFinalLine
            label={finalForecast.label}
            first={{ name: projectedNames.away, score: finalForecast.forecast.away }}
            second={{ name: projectedNames.home, score: finalForecast.forecast.home }}
            order="away-home"
            variant="card"
            testId="feed-card-final-forecast"
          />
        )}

        {/* Bottom row: reason + context + thumbs.

            ux/1036 — the settled card's source label goes HERE, in the slot
            `Opened X/Y` vacated, and not on a line of its own. A caption under
            the team rows added a row to every FINAL card at phone width, which
            is the width Alex was reading; this keeps the card the height it
            already was. */}
        {(item.reason || openedContext || prematch?.label) && (
          <div className="flex items-center justify-between gap-2 mt-1.5">
            <div className="flex items-center gap-2 min-w-0 flex-1">
              {item.reason && (
                <ReasonBadge text={item.reason} truncate={!isFinished} />
              )}
              {openedContext && (
                <span
                  className="text-[11px] text-text-muted flex-shrink-0"
                  data-testid="feed-card-opened"
                  aria-label={openedSaid}
                >
                  {openedContext}
                </span>
              )}
              {/* Alex: "labelled when not a prediction market." One label for
                  the pair — both grey numbers always come off the same rung,
                  and saying it twice on one card is noise. */}
              {prematch?.label && (
                <span
                  className="text-[11px] text-text-muted flex-shrink-0"
                  data-testid="feed-card-prematch-label"
                  data-prematch-source={prematch.source}
                >
                  Pregame · {prematch.label}
                </span>
              )}
            </div>
            <ThumbButtons
              category={category}
              onThumbsUp={onThumbsUp}
              onThumbsDown={onThumbsDown}
            />
          </div>
        )}
        {/* Thumbs-only row when no reason or context */}
        {!item.reason && !openedContext && !prematch?.label && (
          <div className="flex items-center justify-end mt-1">
            <ThumbButtons
              category={category}
              onThumbsUp={onThumbsUp}
              onThumbsDown={onThumbsDown}
            />
          </div>
        )}
      </div>
    </Link>
  );
}

// ============================================================================
// Futures Feed Card
// ============================================================================

function FuturesFeedCard({
  item,
  data,
  onThumbsUp,
  onThumbsDown,
  category,
  collectionCard = false,
  pin,
}: {
  item: FeedItem;
  data: FeedFuturesData;
  onThumbsUp?: (category: string) => void;
  onThumbsDown?: (category: string) => void;
  category?: string;
  collectionCard?: boolean;
  pin?: FeedCardPinBinding;
}) {
  // UX-P238 — the headline answers the title's question. See
  // `lib/discover/heroOutcome.ts`; the measured near-miss recorded there is the
  // note 13 lines below, which audited `Will Neuralink's valuation hit (HIGH)
  // $47.5B` for its SUM and left the headline on the No side at 73%.
  const leader = heroOutcome(data.top_outcomes, data.name);
  const leaderProb = leader?.probability;

  // ── #2088 criterion 3: the card rule, on the surface a reader actually reads ──
  //
  // This list is where a two-outcome market prints BOTH of its numbers — the
  // Discover futures card shows only the hero leader, so the pair, and therefore
  // the sum, is visible here (`/categories/*`, `/sports`, `/my-stuff`) and not
  // there. Until now every row rounded independently: `Math.round(p * 100)`,
  // inline, which is the fourth copy of the rule #2060 exists to replace and the
  // one place it had never reached.
  //
  // MEASURED ON THE DEPLOYED FEED 2026-08-29 across every pair-printing surface:
  // 7 distinct two-outcome cards, of which SIX are wrong today — `Which party will
  // win the U.S. House?` (85 + 16) and `Will Neuralink's valuation hit (HIGH)
  // $47.5B` (73 + 28) print 101, and four more print an unexplained non-100
  // (83, 51, 41, 22). Only `Will Netanyahu visit New York City by...?` (52 + 48)
  // is already right, and it correctly gains nothing.
  //
  // The served reason WINS, including when it is null ("checked, and they do total
  // 100"). The fallback keys on the KEY BEING ABSENT rather than on the value being
  // falsy — `?? derive()` would re-derive on every correct card and make the
  // server's answer decorative. Same discipline as `LabelingCard`.
  const leaderCut = leaderFirstSlice(data.top_outcomes ?? [], 3);
  const isScaleOrdered =
    numericalScaleOrderIndices(data.top_outcomes ?? [], {
      marketType: (data as { market_type?: string | null }).market_type,
    }) !== null;
  const printedOutcomes = isScaleOrdered
    ? orderByNumericalScale(leaderCut, {
        marketType: (data as { market_type?: string | null }).market_type,
      })
    : leaderCut;
  const fallbackPercentsByCut = renderedCardPercents(
    leaderCut.map((o) => o.probability)
  );
  const fallbackPercents = printedOutcomes.map(
    (o) => fallbackPercentsByCut[leaderCut.indexOf(o)] ?? null
  );
  // ── #8025: THE FIELD THIS CARD USED TO THROW AWAY ────────────────────────────
  //
  // Everything above reads `top_outcomes`, which is three rows. The backend also
  // serves `discover_card.distribution_outcomes` — the whole priced board — and
  // this card contained no reference to it at all, while the Discover card drew
  // it. `2027 IPL Champion` is a ten-team field with eight priced outcomes: on
  // `/categories/cricket` it rendered as `Royal Challengers Bengaluru 22% ·
  // Mumbai Indians 11% · Chennai Super Kings 10%` — three teams totalling 43%,
  // with nothing saying seven more exist — and on `/discover` as a ranked board
  // of four over "Field and 6 more outcomes". Same question, two answers,
  // decided by which page the reader came in through.
  //
  // MEASURED, `GET /api/feed?limit=200` 2026-09-22 15:4xZ: 83 futures cards, of
  // which 44 clear the board's bar. So this is the majority of the futures cards
  // on `/sports` and `/categories/*`, not an edge case.
  //
  // The RULE is `lib/discover/futuresBoard.ts` — one module, both cards, so the
  // two surfaces cannot disagree about which rows exist again. The TEMPLATE below
  // stays this card's own: no rank digits (the name column is 180px here after
  // #4245 rebalanced it, and a 1.25rem rank track would take 15% of it back, on a
  // card that has never made the podium claim) and no per-row movement badge.
  // Those are the Discover podium's grammar; this ship is about the rows and the
  // remainder, and both are stated in the issue as the reader cost.
  const board = futuresDistributionBoard(data);
  const boardRemainder = board ? futuresBoardRemainderLabel(board) : null;
  // #8112 — empty when there is no board, which is the same guard `boardRemainder`
  // takes; the rows below only render inside `board &&`, so the index is always live
  // where it is read.
  const boardRanks = board ? boardRowRanks(board) : [];
  const sumExplanation = cardSumExplanation(
    "card_sum_reason" in data
      ? data.card_sum_reason
      : cardSumReason(printedOutcomes.map((o) => o.probability))
  );
  // The headline's own percent, looked up BY IDENTITY rather than by position:
  // `leader` is `top_outcomes[0]` (unsorted) while `printedOutcomes` is
  // leader-first, so the two indices are not the same list. `leaderFirst` returns
  // the original row objects, so `indexOf` is exact. Null when the headline is not
  // among the printed rows at all, which leaves `formatProbability` on its
  // pre-existing behaviour rather than inventing a number.
  //
  // UX-P162 lifted that dance into `renderedLeaderPercent` unchanged, because the
  // Discover hero needed the identical three decisions and a second hand-copy is
  // how the two surfaces would have drifted back apart. Same slice (leader-first,
  // 3) and therefore the same answer as the inline form it replaces.
  const heroPercent = renderedLeaderPercent(data.top_outcomes, leader);

  // Category emoji
  const catKey = data.llm_sport_category ?? "";
  const catEmoji = catKey ? getEmojiForCategory(catKey) : "📊";
  const catName = catKey ? getNameForCategory(catKey) : "Futures";

  // Entity image detection
  const isNonSports = isNonSportsCategory(catKey || null);

  // UX-P054 (#1719) — the SAME timing line the Discover futures card prints.
  //
  // This card ran its own ladder until now, and its last branch printed a
  // month-day with NO YEAR. On the live Sports tab that was 29 of the 41 dated
  // futures cards stating the wrong year by omission: "2030 FIFA World Cup
  // Champion" rendered "Resolves Jan 14" about January 2031. The authority's own
  // docstring names that exact string as the misreading it exists to prevent.
  //
  // Ninth instance of the #1620 shape on this lane, and the ninth time the answer
  // already lived in a sibling module. `resolvesLabel` is the futures/comparison
  // card's line, so the Sports tab and Discover now print the identical string
  // from the identical field rather than disagreeing by tab.
  const resolvesText = resolvesLabel(data.resolution_date);

  // #6560 — the caption beneath the heading is the CARD FAMILY's caption, not the
  // raw served `reason`.
  //
  // `reason` is built by `generate_futures_reason` to stand alone, so it ends in
  // the market name — and this card prints that name one line ABOVE it as the
  // heading. Measured on production `/sports` 2026-09-16 13:55Z: `data.name`
  // appears verbatim inside `reason` on 27 of 27 futures cards, across six
  // templates, while `headline`/`context_summary` restate it 0 of 27
  // ("English Premier League Champion" / "Arsenal (49%) leads English Premier
  // League Champion"). The `<p>` below is `line-clamp-2`, so those characters are
  // not free: on 2 of the 27 the caption overflowed a third line and the sentence
  // was cut mid-claim — "…1+ holes-in-one leads …", with the 48% the clause exists
  // to deliver falling off the end.
  //
  // `feedContextSnippet` is the chain Discover and iOS already resolve for a
  // futures card (`components/discover/utils.ts`, graded against
  // `fixtures/discover/caption-chain-record-2026-09-09.json`), and its comment is
  // this defect in almost these words. Calling the SAME function is what makes the
  // two surfaces agree under notice 35 — a second copy of the preference order is
  // how they would drift apart again. No new copy is minted here: every candidate
  // is a string the backend already served.
  //
  // #7872 — and it is handed `resolvesText`, the eyebrow this card renders two
  // rows above the caption, so the caption stops restating that same field as a
  // vaguer window ("Closes in 5h" over "…; resolves within a day"). The argument
  // is the string this component PRINTS, not the date it holds: the group/bundle
  // row shares this chain and shows no eyebrow, so it passes none and keeps the
  // clause as its only statement of when.
  const caption = feedContextSnippet(item, resolvesText);

  // #4403 — the header pill renders only when it is not a restatement of the
  // sentence beneath it. Both strings come out of the same backend branch, so on
  // today's page the pill is nearly always the echo; the test lives in one place
  // so a headline that genuinely says something new keeps its badge.
  //
  // #6560 re-points the first half of that test at the string the card now PRINTS
  // beneath the pill, which is the caption rather than `reason` — otherwise a
  // caption drawn from `context_summary` ("Rory McIlroy leads at 7%; resolves
  // within a week") would let its own near-twin headline ("Resolving soon: Rory
  // McIlroy leads at 7%") back into the row that #4403 cleared. The `reason` test
  // is KEPT beside it, so the pill can only lose ground, never gain it: a pill
  // suppressed on today's page cannot be brought back by this change.
  //
  // #6903 — and the test runs on the badge the card would PRINT, which no longer
  // leads with this card's own heading. `Ren Zhengfei public appearance odds up
  // 53.5 points` (badge) over `Ren Zhengfei public appearance?` (heading) is not an
  // echo of the CAPTION, so #4403 kept it — and `truncate` then rendered `Ren
  // Zhengfei public appearanc…`, spending the row on the heading and losing the
  // 53.5 points entirely. Stripped, it is `Odds up 53.5 points`: it fits, and it is
  // the only place on the card that says what moved. The seven `… resolves within a
  // month` badges measured beside it strip down to a sentence their own caption
  // already carries and are suppressed by the unchanged echo test.
  //
  // #7872 — and the pill loses the same clause the caption just lost, or the
  // change puts the duplicate BACK one row higher. MEASURED on the live payload
  // (`GET /api/feed?limit=200`, 2026-09-21 23:15Z): with the caption stripped and
  // the pill left alone, `Argentina Monthly Inflation - September` renders
  // "1.9 to 2.1% leads; resolves within a month" as a pill over a caption reading
  // "1.9 to 2.1% leads" — a pill #4403 had suppressed, re-admitted by the echo
  // test because the caption no longer carries the words the pill added. The
  // `item.reason` half of the test is the belt that holds this on most cards; on
  // that one card the reason never says "within a month", so it did not. Pills
  // rendered on the page: 1 before, 1 after — the property #6560's comment names
  // (the pill can only lose ground, never gain it) is preserved by measurement,
  // not by assertion.
  const headlinePill = stripResolutionWindowClause(
    stripCardTitleHead(item.headline, data.name),
    resolvesText,
  );
  const showHeadlinePill =
    Boolean(headlinePill) &&
    !headlineEchoesReason(headlinePill, caption) &&
    !headlineEchoesReason(headlinePill, item.reason);

  const { track } = useAnalyticsContext();

  return (
    <Link href={`/futures/${data.id}`} aria-label={`${data.name}`} onClick={() => {
      track('futures_card_click', {
        market_id: data.id,
        category: data.llm_sport_category || 'unknown',
        position_index: 0,
        source_section: 'feed',
      });
    }}>
      <div className="rounded-card border border-surface-border bg-surface-card p-3 hover:bg-surface-elevated transition-all cursor-pointer">
        {/* Top row */}
        <div className="flex items-center justify-between gap-2 mb-2">
          <div className="flex items-center gap-1.5 min-w-0">
            {data.resolved && (
              <span className="bg-surface-elevated text-text-muted px-1.5 py-0.5 rounded text-[11px] font-semibold flex-shrink-0">
                RESOLVED
              </span>
            )}
            {/* #4244 — the pill YIELDS; the date never does.
                This pill was `flex-shrink-0` inside a `min-w-0` group that does not
                clip, so a generated headline ("New favorite: Alexandre Pantoja (47%)")
                simply rendered PAST its group and painted on top of the "Resolves Dec
                31, 2026" caption to its right — 21 of 39 futures cards on production
                /sports at 390px, up to 77.6 shared pixel columns. Nothing was pushed
                off-screen; two strings shared the same pixels, which is why it read as
                glyph soup rather than as truncation.
                The covered string is the resolution date, i.e. the one that says whether
                "83%" is about next week or about December 2027 — so the priority is not
                a judgement call. The pill now shrinks and ellipsises (`min-w-0 truncate`
                — it is a flex item, so it blockifies and text-overflow applies to it),
                while the right-hand group keeps `flex-shrink-0`. The two remaining
                shrink-0 children of this group are fixed strings — the RESOLVED badge and
                the personalization badge — so no VARIABLE-length text in the row is
                unshrinkable any more, which is the property that makes the overlap
                unreachable rather than merely unlikely at one width. */}
            {/* #4403 — #4244 stopped the overlap but left the row over-subscribed:
                the pill and the chip shared ~150px and BOTH ellipsised past meaning
                (pill 43–56% gone, chip 41–59%; "New favorite: …" and "🥋 …", where
                the ellipsis is wider than the text it replaced). The row cannot be
                tuned into fitting — the pill alone wants ~257px — so something has
                to leave, and the pill is an ECHO of the reason line one row below on
                every one of the 23 pills measured on production /sports. Dropping a
                duplicate sentence costs the reader nothing and returns the whole
                left group to the chip. See lib/headlineEcho.ts. */}
            {showHeadlinePill && (
              <span
                data-testid="futures-card-headline-pill"
                className="bg-accent-futures/15 text-accent-futures px-2 py-0.5 rounded text-[11px] font-semibold min-w-0 truncate"
              >
                {headlinePill}
              </span>
            )}
            <PersonalizedBadge
              personalized={item.personalized}
              multiplier={item.multiplier}
              personalizationReasons={item.personalization_reasons}
            />
            {/* #4244 — `truncate` alone does not let a flex item shrink: min-width
                defaults to auto, so the item floors at its own min-content and pushes
                its siblings out of the group instead. The category chip was the string
                that landed on the date's first glyphs (14.3 shared columns on every
                affected card, alongside the pill's 19.6–77.6).
                #4403 — and when a pill DOES survive the echo test, the category NAME
                yields to it rather than both being cut: the emoji already carries the
                category, and on /sports the league chips at the top of the page have
                filtered by it anyway. Same priority order as #4244, one step down. */}
            <span className="text-[11px] text-text-muted tracking-wide min-w-0 truncate">
              <span className={showHeadlinePill ? undefined : "mr-0.5"}>{catEmoji}</span>
              {showHeadlinePill ? null : catName}
            </span>
          </div>

          <div className="flex items-center gap-1.5 flex-shrink-0">
            {resolvesText && (
              <span className="text-[11px] text-text-muted">
                {resolvesText}
              </span>
            )}
            {data.source_count > 1 && (
              <span className="text-[11px] bg-accent-futures/10 text-accent-futures px-1.5 py-0.5 rounded font-medium">
                {data.source_count} sources
              </span>
            )}
            {pin && (
              <PinButton
                variant="icon"
                stopPropagation
                pinned={pin.pinned}
                onToggle={pin.onToggle}
                atMax={pin.atMax}
                noun={pin.noun ?? "market"}
              />
            )}
          </div>
        </div>

        {/* Main row */}
        <div className="flex items-center justify-between gap-3">
          <div className="flex-1 min-w-0">
            <div className="text-sm font-medium text-text-primary line-clamp-2">
              {data.name}
            </div>
            <p
              data-testid="futures-card-caption"
              className="text-xs text-text-secondary mt-0.5 line-clamp-2"
            >
              {caption}
            </p>
            {data.resolved && data.winner && data.winner_opening_probability != null && (
              <p className="text-[11px] text-accent-live font-medium mt-0.5">
                {data.winner}: {Math.round(data.winner_opening_probability * 100)}% → Won
              </p>
            )}
            {data.matched_outcomes && data.matched_outcomes.length > 0 && (
              <div className="flex flex-wrap items-center gap-x-3 gap-y-0.5 mt-0.5">
                {data.matched_outcomes.slice(0, 3).map((mo, i) => (
                  <span key={i} className="text-xs text-text-secondary">
                    <span className="font-medium text-text-primary">{mo.name}</span>
                    {mo.probability !== null && (
                      <span className="ml-1 font-mono text-text-muted">
                        {mo.rank != null && `#${mo.rank} \u00B7 `}
                        {Math.round(mo.probability * 100)}%
                      </span>
                    )}
                  </span>
                ))}
              </div>
            )}
          </div>

          {leader && leaderProb !== null && (
            <div className="flex-shrink-0 text-right">
              {/* Queue 283's invariant, kept: ONE outcome never renders two
                  different numbers on one card. The row below now prints the
                  card-rule percent, so the headline must take the SAME integer
                  rather than rounding the probability again — otherwise a pair
                  summing to 0.99 shows 57% here and 58% one line down. Same
                  `{ rendered }` channel the event card already uses. */}
              <div className="font-mono text-sm font-bold text-text-primary">
                {formatProbability(leaderProb, { rendered: heroPercent })}
              </div>
              {/* #4245, second half — `truncate` was on this FLEX container, and that
                  never ellipsises. text-overflow applies to the box that owns the text;
                  here the name is a bare text node, so it lives in an ANONYMOUS flex item
                  whose own overflow is visible, and the container's overflow:hidden just
                  cuts it dead. With `justify-end` the cut lands on the LEFT edge, where an
                  ellipsis could not paint even if it applied — so the reader got
                  "xander Volkanovski" and "s Angeles Dodgers": a word fragment with no
                  signal that anything was removed. Measured on production /sports at
                  390px: 6 cards, 11.4–52.9 px of the name silently gone off the left.
                  (This is also why a scrollWidth-based probe reports zero here — start-edge
                  overflow does not count towards scrollWidth in LTR.)
                  The name now sits in its own span that carries the truncation, so the cut
                  happens at the END and prints an ellipsis; the cap rises 100 -> 130px so
                  the common case is not cut at all. The main row's other half is
                  `line-clamp-2`, so the 30px comes out of a title that reflows. */}
              <div className="flex items-center justify-end gap-1 text-[11px] text-text-muted min-w-0 max-w-[130px]">
                {collectionCard
                  ? leader && isPersonOutcomeName(leader.name) && (
                      <EntityImage
                        type="wikipedia"
                        name={cleanPersonOutcomeName(leader.name)}
                        size={14}
                        showFallback={false}
                      />
                    )
                  : isNonSports && leader && (
                      <EntityImage type="wikipedia" name={leader.name} size={14} />
                    )}
                <span className="truncate">{leader.name}</span>
              </div>
              {/* UX-P275: gate on whether the move PRINTS, not on the wire
                  fraction being nonzero — see `isRenderedMove`. */}
              {leader.movement !== null && leader.movement !== undefined && isRenderedMove(leader.movement) && (
                <div
                  data-testid="feedcard-leader-movement"
                  className={`text-[11px] font-medium ${
                  leader.movement > 0 ? "text-accent-live" : "text-accent-danger"
                }`}>
                  {leader.movement > 0 ? "+" : "-"}{formatMovementPoints(leader.movement)} points
                </div>
              )}
            </div>
          )}
        </div>

        {/* #8025 — the board wins when the payload earns one. The `top_outcomes`
            arm below is untouched and is still what every card that does not
            clear the board's bar renders, so a market with no distribution draws
            exactly what it draws today. */}
        {board ? (() => {
          const anyBoardRowHasPoster = board.rows.some((r) => Boolean(verifiedFilmPosterUrl(r.art)));
          const anyBoardRowHasLogo =
            !anyBoardRowHasPoster && board.rows.some((r) => Boolean(teamLogoUrl(r.art)));
          return (
          <div
            className="mt-2 pt-2 border-t border-surface-border/50 space-y-1.5"
            data-card-format="board"
          >
            {board.rows.map((row, i) => {
              // The same rounding contract the hero above takes and the same one
              // the Discover podium prints, so one outcome cannot read 87% in the
              // rail and 86% in the row beneath it. Verified across the 44
              // board-clearing cards on the live feed: 0 disagreements.
              //
              // #8033's pair repair rides on the same `board` object for the same
              // reason: it landed on the Discover card while that card privately
              // owned the board, and this card now draws the identical top two.
              // Without it `Brazil Presidential Election` would print 60% over 41%
              // here — 101% of a mutually exclusive race, refutable by adding two
              // numbers — while /discover printed 60/40. `rendered` overrides the
              // INTEGER, not the rule: UX-P046's boundary clamp still runs on the
              // probability, and a `null` is "no override", not a decision.
              const pct = formatProbabilityPercent(row.probability ?? 0, {
                rendered: board.rowPercents[i],
              });
              // #8112 — the crown comes off the shared board, not off `i`. This
              // card has no rank digit, so the weight and the bar colour are the
              // only two marks that say "favourite" here, and on a dead heat
              // (Colorado / Florida, both 0.1031, both printing 10%) they went to
              // whichever of two level rows the payload happened to list first.
              // Same derivation the Discover podium reads, for the same reason
              // #8025 moved the board itself: one board, one answer.
              const leads = boardRanks[i] === 1;
              return (
                <div key={`${row.label}-${i}`} className="flex items-center gap-2">
                  {anyBoardRowHasPoster && (
                    <FilmPosterThumb
                      art={row.art}
                      widthClass="w-6"
                      heightClass="h-9"
                      testId="feed-board-row-poster"
                      reserveSlot
                    />
                  )}
                  {anyBoardRowHasLogo && (
                    <RowTeamLogo
                      art={row.art}
                      name={row.label}
                      testId="feed-board-row-team-logo"
                      sizeClass="h-6 w-6"
                    />
                  )}
                  <span
                    title={row.label}
                    className={`text-[11px] flex-1 min-w-0 truncate ${leads ? "font-semibold text-text-primary" : "text-text-secondary"}`}
                  >
                    {row.label}
                  </span>
                  {/* #4245's column budget, unchanged: a fixed bar so every row
                      on every card is the same instrument, and the name takes
                      what is left. */}
                  <div
                    className="w-28 sm:w-44 shrink-0 h-1.5 rounded-full bg-surface-border overflow-hidden"
                    role="progressbar"
                    aria-valuenow={renderedPercent(row.probability) ?? undefined}
                    aria-valuemin={0}
                    aria-valuemax={100}
                    aria-label={`${row.label} probability`}
                  >
                    <div
                      className={`h-full rounded-full transition-all duration-500 ${leads ? "bg-accent-brand" : "bg-text-muted/30"}`}
                      style={{
                        width: `${(row.probability ?? 0) * 100}%`,
                        backgroundColor: teamBarColor(row.art),
                      }}
                    />
                  </div>
                  <span className="font-mono tabular-nums text-[11px] font-bold text-text-primary w-8 text-right">
                    {pct}
                  </span>
                </div>
              );
            })}
            {/* #6586's marker and #6586/#7844's sentence, both taken from the
                shared module — this row is what tells the reader the other 57%
                of the field exists at all, and it was the whole of #8025. */}
            {boardRemainder && (
              <div
                data-row="field-remainder"
                className="flex items-center text-[11px] text-text-muted"
              >
                <span className="truncate font-medium">{boardRemainder}</span>
              </div>
            )}
          </div>
          );
        })() : null}

        {/* Top outcomes with probability bars */}
        {/* #2597: the optional read is the point. `top_outcomes` is REQUIRED on
            `FeedFuturesData`, so TypeScript could not see that the dispatcher's
            default arm sends this card data of other shapes — and every other
            read on this card (`heroOutcome`, `leaderFirstSlice(... ?? [])`,
            `renderedLeaderPercent`) already tolerates a missing list. This was
            the one that did not, and it cost three whole browse surfaces. */}
        {!board && (data.top_outcomes?.length ?? 0) > 1 && (
          <div className="mt-2 pt-2 border-t border-surface-border/50 space-y-1.5">
            {/* #1526: leader-first before truncating — i === 0 is styled as
                THE favorite below, so an unsorted slice bolds an also-ran. */}
            {printedOutcomes.map((outcome, i) => {
              // #2060/#2088: the served percent wins; `fallbackPercents` is the
              // pre-#2088 payload's answer and is computed over the SAME
              // leader-first slice, so index i lines up either way.
              const isFavoriteRow = outcome === leaderCut[0];
              const pct =
                "rendered_percent" in outcome
                  ? outcome.rendered_percent
                  : fallbackPercents[i];
              return (
              <div key={outcome.id} className="flex items-center gap-2">
                <span
                  title={outcome.name}
                  className={`text-[11px] flex-1 min-w-0 truncate ${isFavoriteRow ? "font-semibold text-text-primary" : "text-text-secondary"}`}
                >
                  {outcome.name}
                </span>
                <div className="w-28 sm:w-44 shrink-0 h-1.5 rounded-full bg-surface-border overflow-hidden" role="progressbar" aria-valuenow={pct ?? undefined} aria-valuemin={0} aria-valuemax={100} aria-label={`${outcome.name} probability`}>
                  <div
                    className={`h-full rounded-full transition-all duration-500 ${isFavoriteRow ? "bg-accent-brand" : "bg-text-muted/30"}`}
                    style={{ width: `${(outcome.probability ?? 0) * 100}%` }}
                  />
                </div>
                {pct !== null && pct !== undefined && (
                  <span className="font-mono tabular-nums text-[11px] font-bold text-text-primary w-8 text-right">
                    {pct}%
                  </span>
                )}
              </div>
              );
            })}
            {sumExplanation && (
              <p
                className="text-[10px] text-text-muted leading-relaxed pt-0.5"
                data-testid="card-sum-explanation"
              >
                {sumExplanation}
              </p>
            )}
          </div>
        )}

        {/* Bottom row: thumbs */}
        <div className="flex items-center justify-end mt-1">
          <ThumbButtons
            category={category}
            onThumbsUp={onThumbsUp}
            onThumbsDown={onThumbsDown}
          />
        </div>
      </div>
    </Link>
  );
}

// ============================================================================
// Event Concept Feed Card (#999 B3 / L2-84) — a card/tournament teaser that
// links to /event/{key}. Marquee-badged for numbered cards; probability-free
// (the card is a hub, not a single market).
// ============================================================================

function ConceptFeedCard({ item, data }: { item: FeedItem; data: FeedConceptData }) {
  const { track } = useAnalyticsContext();
  // L2-159: a just-settled marquee concept (T+36h WHAT-HIT window, #235 flag)
  // leads with THE RESULT — settled-means-settled grammar ("cards show results").
  // The flag can only be true post-settlement, so it wins over any live framing.
  const whatHit = data.marquee_whathit === true;
  const isLive = !whatHit && data.status === "live";
  const winner = data.winner?.trim() || null;
  const resultSummary = data.result_summary?.trim() || null;
  // #1939 — guarded exactly as the admitting classifier guards it, never laxer.
  // ux/1070 item 2: a fight card's main event is a BOUT — two fighters, two
  // numbers, the date — and it takes precedence over the outright hero, which
  // on a fight card is the most lopsided fight of the night rather than the one
  // the card is named after. One shared resolver for both concept renderers.
  const bout = conceptHeadlineBout(data);
  const leader =
    !whatHit && !bout && data.leader && (data.leader.name ?? "").trim() &&
    typeof data.leader.probability === "number"
      ? data.leader
      : null;
  const movementLabel = formatConceptMovement(leader?.movement_24h);
  // #10161: the server counts "Today/Tomorrow" on UTC dates; the reader's calendar decides.
  const countdown = conceptCountdownHeadline(item.headline, data.start_date);
  return (
    <Link
      href={eventPath(data.key)}
      aria-label={whatHit ? `${data.name} — final result` : data.name}
      onClick={() =>
        track("concept_card_click", {
          market_id: 0,
          category: data.domain || "unknown",
          position_index: 0,
          source_section: "feed",
        })
      }
    >
      <div
        className={`rounded-card border border-surface-border bg-surface-card p-3 hover:bg-surface-elevated transition-all cursor-pointer ${
          isLive ? "ring-1 ring-accent-live/20" : ""
        }`}
      >
        <div className="flex items-center justify-between gap-2 mb-2">
          <div className="flex items-center gap-1.5 min-w-0">
            {whatHit && (
              <span className="flex items-center gap-1 bg-accent-brand/15 text-accent-brand px-2 py-0.5 rounded text-[11px] font-semibold flex-shrink-0">
                <span aria-hidden>🏁</span>
                FINAL
              </span>
            )}
            {isLive && (
              <span className="flex items-center gap-1 bg-accent-live/15 text-accent-live px-1.5 py-0.5 rounded text-[11px] font-semibold flex-shrink-0">
                <span className="w-1.5 h-1.5 rounded-full bg-accent-live animate-pulse" />
                LIVE
              </span>
            )}
            {data.is_major && (
              <span className="bg-accent-futures/15 text-accent-futures px-2 py-0.5 rounded text-[11px] font-semibold flex-shrink-0">
                Marquee
              </span>
            )}
            {/* WHAT-HIT suppresses the live/countdown headline — the result is the story. */}
            {countdown && !isLive && !whatHit && (
              <span
                data-testid="concept-countdown-pill"
                className="bg-accent-warning/15 text-accent-warning px-2 py-0.5 rounded text-[11px] font-semibold flex-shrink-0"
              >
                {countdown}
              </span>
            )}
            {/* UX-1052 item 1: the glyph follows the DOMAIN. It used to be a
                hardcoded 🥊, which printed "🥊 CYCLING" over the Vuelta on
                /sports Live Now. An unmapped domain renders its label alone —
                no glyph is better than the wrong sport. */}
            <span className="text-[11px] text-text-muted tracking-wide truncate">
              {conceptDomainEmoji(data.domain) && (
                <span className="mr-0.5" aria-hidden>
                  {conceptDomainEmoji(data.domain)}
                </span>
              )}
              {/* #5603: the SECOND concept renderer, and it printed the routing
                  token exactly as the Discover one did — so "Power Slap 23" wore
                  a `UFC` chip on the Sports tab too. Both call the one helper,
                  the same way both already call `formatConceptMovement`: a rule
                  fixed on one of these two surfaces is the drift this card's own
                  history (#1935, #1939, #1951) is made of. */}
              {conceptDomainLabel(data.sport_label, data.domain)}
            </span>
          </div>
        </div>

        <div className="text-sm font-semibold text-text-primary line-clamp-2">
          {data.name}
        </div>
        {whatHit ? (
          // Result-first: champion name + "won" chip where the payload provides it;
          // otherwise an honest settled line inviting the recap. Never fabricated.
          winner ? (
            <div className="flex items-center flex-wrap gap-1.5 mt-1">
              <span className="text-sm font-bold text-text-primary truncate">{winner}</span>
              <span className="bg-accent-brand/15 text-accent-brand px-1.5 py-0.5 rounded text-[10px] font-bold uppercase tracking-wide flex-shrink-0">
                Won
              </span>
              {resultSummary && (
                <span className="text-xs text-text-secondary truncate">{resultSummary}</span>
              )}
            </div>
          ) : (
            <p className="text-xs text-text-secondary mt-0.5">
              {resultSummary || "Final result — see the recap"}
            </p>
          )
        ) : bout ? (
          // ux/1070 item 2: THE GAME ARCHETYPE. Both fighters, both numbers,
          // the date — and the container line under it ("14 fights on the
          // card"), because the card is a fight night and the bout is its
          // headline, not its whole content. Tapping opens the card page, where
          // every bout on it is listed.
          <>
            <div className="flex items-center justify-between gap-2 mt-1.5">
              <span className="text-sm font-semibold text-text-primary truncate">
                {bout.sides[0].name}
              </span>
              <span className="text-sm font-bold text-text-primary font-mono tabular-nums flex-shrink-0">
                {bout.sides[0].percent}%
              </span>
            </div>
            <div className="flex items-center justify-between gap-2 mt-0.5">
              <span className="text-sm font-semibold text-text-secondary truncate">
                {bout.sides[1].name}
              </span>
              <span className="text-sm font-bold text-text-secondary font-mono tabular-nums flex-shrink-0">
                {bout.sides[1].percent}%
              </span>
            </div>
            <p className="text-[11px] text-text-muted mt-1">
              {[bout.dateLabel, item.reason].filter(Boolean).join(" · ")}
            </p>
          </>
        ) : leader ? (
          // #1939: the favourite. The Discover concept card gained this in the
          // same commit — this surface is admitted by the SAME predicate
          // (`feedItemSuppressionReason`), so if only one of the two renderers
          // learned to print a leader, the other would start showing the bare
          // tile that #1935 just removed. Two renderers, one gate: they change
          // together or the gate is wrong for one of them.
          <div className="flex items-center flex-wrap gap-1.5 mt-1">
            <span className="text-sm font-bold text-text-primary truncate">
              {leader.name}
            </span>
            <span className="bg-accent-brand/15 text-accent-brand px-1.5 py-0.5 rounded text-[10px] font-bold flex-shrink-0">
              {Math.round(leader.probability * 100)}%
            </span>
            {movementLabel && (
              <span className="text-[11px] font-bold text-text-secondary flex-shrink-0">
                {movementLabel}
              </span>
            )}
            {typeof leader.field_size === "number" && leader.field_size > 2 && (
              <span className="text-[11px] text-text-muted flex-shrink-0">
                of {leader.field_size}
              </span>
            )}
          </div>
        ) : (
          item.reason && (
            <p className="text-xs text-text-secondary mt-0.5">{item.reason}</p>
          )
        )}
      </div>
    </Link>
  );
}
