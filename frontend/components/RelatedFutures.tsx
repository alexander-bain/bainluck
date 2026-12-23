"use client";

import { useState } from "react";
import Link from "next/link";
import useSWR from "swr";
import type { RelatedFuture, RelatedFuturesResponse, TeamProgressionResponse } from "@/lib/types";
import { fetchRelatedFutures, formatProbability } from "@/lib/api";
import { NO_READING, formatOpenPercent, formatProbabilityPercent } from "@/lib/probabilityDisplay";
import { disambiguateLabels } from "@/lib/labelDisambiguation";
import { teamScopedColumnLabel } from "@/lib/teamScopedColumnLabel";
import { teamShortName, teamShortNames } from "@/lib/teamShortName";
import { teamTextColor } from "@/lib/teamColors";
import { awardPriceIsStale } from "@/lib/awardPriceAge";
import { isEventOwnMoneylineMarket } from "@/lib/eventOwnMoneyline";
import { groupAwardsByPlayer, playerAwardKey, withoutOwnClubTag } from "@/lib/playerAwardRows";
import { withoutGamePropsDrawnAbove } from "@/lib/gamePropsDrawnAbove";
import { teamCardRecord } from "@/lib/teamCardRecord";
import EntityImage from "./EntityImage";
import { SettledMark, isSettledOutcome } from "@/components/SettledOutcomeMark";
import AdvancementPath from "@/components/event/AdvancementPath";
import { OpenRowsContext, useOpenRows } from "@/components/event/openRows";
import MarketBrowser from "./event/MarketBrowser";
import SeasonComparison from "./event/SeasonComparison";
import PlayerAwardsList from "@/components/event/PlayerAwardsList";

interface TeamStandings {
  wins?: number;
  losses?: number;
  draws?: number;
  ties?: number;
  conf_rank?: number;
  conference?: string;
  div_rank?: number;
  division?: string;
}

/**
 * The rank badge, named for the pool the rank was actually counted over.
 *
 * StatPal's standings board nests teams under `league[].division[]`, so the
 * `position` it serves is a DIVISION place. It used to be stored as
 * `conf_rank` and printed against the conference name, which put four NBA
 * teams at "#1 Eastern Conference" at the same time. Since #4732 the sync
 * writes `div_rank`; `conf_rank` is still preferred here for any source that
 * genuinely scopes to a conference.
 *
 * `StandingsCard` below renders both rows on their own and does not use this.
 */
function standingsSeed(s?: TeamStandings | null): string | null {
  if (!s) return null;
  if (s.conf_rank) return `#${s.conf_rank} ${s.conference || ""}`.trim();
  if (s.div_rank) return `#${s.div_rank} ${s.division || ""}`.trim();
  return null;
}

interface RelatedFuturesProps {
  compact?: boolean;
  eventId: number;
  homeTeam: string;
  awayTeam: string;
  homeTeamColor?: string;
  awayTeamColor?: string;
  homeTeamLogo?: string;
  awayTeamLogo?: string;
  sportKey?: string;
  eventStatus?: string;
  homeStandings?: TeamStandings;
  awayStandings?: TeamStandings;
  /** #10252: the served `team_data.record` — the string the hero prints. */
  homeRecord?: string | null;
  awayRecord?: string | null;
  /** When true, game-level stat props are already shown by TotalPointsSpectrum/PlayerPropsGrid above — suppress duplicate display here */
  hasGameMarkets?: boolean;
  /** #14022: the game-markets read has not answered, so `hasGameMarkets` is not yet known. */
  gameMarketsPending?: boolean;
  /**
   * #8596: market ids Additional Markets already draws above this section. A game
   * prop with one of these ids is not repeated here.
   */
  drawnGameMarketIds?: number[];
  /** Grid-based team progression data — always available for both teams in team sports */
  teamProgression?: TeamProgressionResponse;
}

/** Tier display config */
const TIER_CONFIG: Record<number, { label: string; icon: string }> = {
  1: { label: "Championship", icon: "🏆" },
  2: { label: "Conference", icon: "🏅" },
  3: { label: "Award", icon: "⭐" },
  4: { label: "Division", icon: "📊" },
  5: { label: "Market", icon: "📈" },
};

const DEFAULT_COLOR = "#6B7280";

/** Stat category config — emoji + display name */
const STAT_CATEGORIES: Record<string, { emoji: string; label: string }> = {
  points: { emoji: "🏀", label: "Points" },
  assists: { emoji: "🤝", label: "Assists" },
  rebounds: { emoji: "💪", label: "Rebounds" },
  steals: { emoji: "🖐️", label: "Steals" },
  blocks: { emoji: "🚫", label: "Blocks" },
  "three pointers": { emoji: "🎯", label: "3-Pointers" },
  "3-pointers": { emoji: "🎯", label: "3-Pointers" },
  threepointers: { emoji: "🎯", label: "3-Pointers" },
  turnovers: { emoji: "🔄", label: "Turnovers" },
  strikeouts: { emoji: "⚾", label: "Strikeouts" },
  hits: { emoji: "🏏", label: "Hits" },
  runs: { emoji: "🏃", label: "Runs" },
  "home runs": { emoji: "💣", label: "Home Runs" },
  goals: { emoji: "⚽", label: "Goals" },
  saves: { emoji: "🧤", label: "Saves" },
  sacks: { emoji: "🏈", label: "Sacks" },
  "passing yards": { emoji: "🎯", label: "Pass Yds" },
  "rushing yards": { emoji: "🏃", label: "Rush Yds" },
  "receiving yards": { emoji: "📡", label: "Rec Yds" },
  touchdowns: { emoji: "🏈", label: "TDs" },
  completions: { emoji: "✅", label: "Comp" },
  interceptions: { emoji: "🔴", label: "INTs" },
  aces: { emoji: "🎾", label: "Aces" },
  kills: { emoji: "⚡", label: "Kills" },
  "double doubles": { emoji: "✌️", label: "Double-Doubles" },
  "double double": { emoji: "✌️", label: "Double-Doubles" },
  doubledoubles: { emoji: "✌️", label: "Double-Doubles" },
  "triple doubles": { emoji: "🔥", label: "Triple-Doubles" },
  "triple double": { emoji: "🔥", label: "Triple-Doubles" },
  tripledoubles: { emoji: "🔥", label: "Triple-Doubles" },
};

/** Map backend display_category to tier number for rendering */
const CATEGORY_TO_TIER: Record<string, number> = {
  playoff_path: 1,
  conference: 2,
  award: 3,
  series: 3,          // series context (win series, exact score, total games)
  season_stat: 4,
  game_prop: 6,      // stat props get special display
  trade: 4,
  novelty: 4,
  other: 5,
};

/**
 * Determine the effective display tier for a future.
 * Uses backend display_category (always provided by the API).
 * Falls back to market_tier for any edge cases.
 *
 * Returns 1-5 for standard tiers, 6 for stat props (special display).
 */
function effectiveTier(f: RelatedFuture): number {
  if (f.display_category && CATEGORY_TO_TIER[f.display_category] !== undefined) {
    return CATEGORY_TO_TIER[f.display_category];
  }
  if (f.market_tier && f.market_tier >= 1 && f.market_tier <= 5) {
    return f.market_tier;
  }
  return 5;
}

/**
 * Extract stat category from a stat prop market name.
 * e.g. "Boston at Golden State: Three Pointers" → "three pointers"
 *
 * #8344: the other venue puts the subject FIRST, as a question — "Will there be
 * a run scored in the first inning?: Chicago White Sox vs. Kansas City Royals".
 * Read tail-first, that group was headed with the bare matchup, so a reader saw
 * a Yes/No question's legs under a heading that looked like the game itself. A
 * prefix that asks a question is the subject, and it is the heading.
 *
 * #7140: the same rule when the WHOLE name is the question and there is no
 * colon at all — "Will Montreal Canadiens advance to the Second Round of the
 * 2027 Stanley Cup Playoffs?". It fell to "other", so `/events/15315787` printed
 * `OTHER (2) · No 73% · Yes 28%` twice with the question nowhere on the page.
 * Every such question also shared the one "other" bucket, where the per-name
 * dedup below keeps a single "Yes" and a single "No" — two questions on one
 * side silently lost one question's legs.
 *
 * Only when the leg does NOT restate the question. A Kalshi binary serves the
 * question as its own outcome name, so its tile already prints the question,
 * and #2788 tells two such tiles apart inside the shared group; heading each one
 * with itself would print every question twice.
 */
function extractStatCategory(marketName: string, outcomeName = ""): string {
  const question = marketName.match(/^([^:]*\?)\s*:/);
  if (question) return question[1].trim().toLowerCase();
  const colonMatch = marketName.match(/:\s*(.+?)$/i);
  if (colonMatch) return colonMatch[1].trim().toLowerCase();
  const whole = marketName.trim();
  if (whole.endsWith("?") && outcomeName.trim() !== whole) return whole.toLowerCase();
  return "other";
}

/**
 * Look up emoji + display name for a stat category.
 */
function getStatConfig(category: string): { emoji: string; label: string } {
  // Try exact match first
  if (STAT_CATEGORIES[category]) return STAT_CATEGORIES[category];
  // #8344: a question is its own heading — the partial match below would head
  // any question that merely contains a stat word ("…score 10+ points?") with
  // that word alone ("Points").
  if (category.endsWith("?")) {
    return { emoji: "📊", label: category.charAt(0).toUpperCase() + category.slice(1) };
  }
  // Try partial match
  for (const [key, config] of Object.entries(STAT_CATEGORIES)) {
    if (category.includes(key) || key.includes(category)) return config;
  }
  return { emoji: "📊", label: category.charAt(0).toUpperCase() + category.slice(1) };
}

/**
 * Clean up market name for display — strip redundant suffixes and prefixes.
 */
function cleanMarketName(name: string): string {
  return name
    .replace(/\s*-\s*More Markets$/i, "")
    .replace(/\s*-\s*Moneyline$/i, "")
    .trim();
}


/** Normalize a name for deduplication: lowercase, trim, collapse whitespace */
function normalizeName(name: string): string {
  return name.toLowerCase().trim().replace(/\s+/g, " ");
}

/**
 * Match a stat prop player name to an ESPN box score entry.
 * Tries exact normalized match first, then last-name match for abbreviated names.
 */
function matchPlayerToBoxScore(
  playerName: string,
  boxScore: Record<string, Record<string, number>>
): Record<string, number> | null {
  const norm = normalizeName(playerName);
  // Exact match
  for (const [name, stats] of Object.entries(boxScore)) {
    if (normalizeName(name) === norm) return stats;
  }
  // Last name match (handles "C. Johnson" vs "Cameron Johnson")
  const lastName = norm.split(" ").pop() || "";
  if (lastName.length >= 4) {
    const matches = Object.entries(boxScore).filter(
      ([name]) => normalizeName(name).endsWith(lastName)
    );
    if (matches.length === 1) return matches[0][1];
  }
  return null;
}

/** Extract numeric threshold from line string: "12+" → 12, "O/U 3.5" → 3.5 */
function parseThreshold(line: string | null): number | null {
  if (!line) return null;
  const m = line.match(/([\d.]+)/);
  return m ? parseFloat(m[1]) : null;
}

/** Map stat category from market name to box score key */
const CATEGORY_TO_STAT: Record<string, string> = {
  points: "points", rebounds: "rebounds", assists: "assists",
  steals: "steals", blocks: "blocks", turnovers: "turnovers",
  "three pointers": "three pointers", "3-pointers": "three pointers",
  threepointers: "three pointers",
  "double doubles": "double doubles", "double double": "double doubles",
  doubledoubles: "double doubles",
  "triple doubles": "triple doubles", "triple double": "triple doubles",
  tripledoubles: "triple doubles",
  strikeouts: "strikeouts", hits: "hits", "home runs": "home runs",
  "passing yards": "passing yards", "rushing yards": "rushing yards",
  "receiving yards": "receiving yards", touchdowns: "touchdowns",
  goals: "goals", saves: "saves", sacks: "sacks",
};

/** Movement pill — colored badge with arrow */
function MovementPill({ change }: { change: number | null | undefined }) {
  if (change === null || change === undefined || !Number.isFinite(change)) return null;
  if (Math.abs(change) < 0.001) return null;

  const isUp = change > 0;
  const abs = Math.abs(change * 100);

  return (
    <span
      className={`inline-flex items-center gap-0.5 px-1.5 py-0.5 rounded-full text-[10px] font-semibold ${
        isUp
          ? "bg-emerald-500/15 text-emerald-500"
          : "bg-red-500/15 text-red-500"
      }`}
    >
      {isUp ? "↑" : "↓"} {abs.toFixed(1)}%
    </span>
  );
}

// L2-52: SourceBadge (single-source provider name) removed — blend-only, no
// source-name attribution on plain market rows.

/** Multi-source badge — shows when multiple sources agree on a market */
function MultiSourceBadge({ sources }: { sources: string[] }) {
  if (sources.length <= 1) return null;
  return (
    <span className="text-[9px] font-medium px-1.5 py-0.5 rounded bg-purple-500/10 text-purple-400">
      {sources.length} sources
    </span>
  );
}

/**
 * Player headshot component — uses direct headshot URL, ESPN ID, or Wikipedia fallback.
 * Priority: 1. Direct headshot URL  2. ESPN via espn_id  3. Wikipedia  4. Initials
 */
function PlayerHeadshot({
  name,
  matchedPlayer,
  sportKey,
  teamColor,
  size = 48,
}: {
  name: string;
  matchedPlayer?: RelatedFuture["matched_player"];
  sportKey?: string;
  teamColor: string;
  size?: number;
}) {
  // 1. Direct headshot URL from roster data (most reliable)
  if (matchedPlayer?.headshot) {
    return (
      <img
        src={matchedPlayer.headshot}
        alt={name}
        width={size}
        height={size}
        loading="eager"
        fetchPriority="high"
        className="rounded-full object-cover flex-shrink-0"
        style={{ width: size, height: size }}
        onError={(e) => {
          (e.target as HTMLImageElement).style.display = "none";
        }}
      />
    );
  }

  // 2. ESPN headshot via espn_id
  if (matchedPlayer?.espn_id) {
    return (
      <EntityImage
        type="player"
        name={name}
        espnId={matchedPlayer.espn_id}
        sport={sportKey}
        size={size}
        fallbackColor={teamColor}
      />
    );
  }

  // 3. Wikipedia fallback
  return (
    <EntityImage
      type="wikipedia"
      name={name}
      size={size}
      fallbackColor={teamColor}
    />
  );
}

// ─── HERO CARD: Championship / Conference / Division futures ───
function HeroFutureCard({
  future,
  teamColor,
}: {
  future: RelatedFuture;
  teamColor: string;
}) {
  const rowsOpen = useOpenRows();
  const tierNum = effectiveTier(future);
  const tier = TIER_CONFIG[tierNum] || TIER_CONFIG[4];

  return (
    <Link
      href={`/futures/${future.market_id}`}
      className="block group rounded-xl p-4 transition-all duration-200 hover:scale-[1.01]"
      style={{
        background: `linear-gradient(135deg, ${teamColor}18, ${teamColor}08)`,
        border: `1px solid ${teamColor}30`,
      }}
    >
      {/* Header: tier + market name + source */}
      <div className="flex items-start justify-between gap-3 mb-3">
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-1.5 mb-1">
            {tier && <span className="text-[10px]">{tier.icon}</span>}
            <span className="text-[10px] font-medium text-text-muted uppercase tracking-wider">
              {tier?.label || "Market"}
            </span>
          </div>
          <div className="text-xs text-text-secondary leading-snug">
            {future.clean_label || cleanMarketName(future.market_name)}
          </div>
        </div>
        {/* L2-52: single-source provider name removed (blend-only); the
            source-agnostic "N sources" count stays for multi-source markets. */}
        {future.all_sources && future.all_sources.length > 1 && (
          <MultiSourceBadge sources={future.all_sources} />
        )}
      </div>

      {/* Big probability + movement + odds */}
      <div className="flex items-end justify-between gap-3">
        <div>
          <div className="flex items-baseline gap-2">
            <span
              className="text-2xl font-bold tabular-nums tracking-tight"
              style={{ color: teamTextColor(teamColor) || "var(--text-primary)" }}
            >
              {formatProbability(future.probability, { open: rowsOpen })}
            </span>
            <MovementPill change={future.probability_change_24h} />
          </div>
          {/* L2-48: American moneyline removed — probability only (no-odds thesis). */}
        </div>
        {future.rank && (
          <div className="text-right">
            <div className="text-[10px] text-text-muted uppercase">Rank</div>
            <div className="text-lg font-bold text-text-secondary">
              #{future.rank}
            </div>
          </div>
        )}
      </div>

      {/* Subtle probability bar */}
      <div className="mt-3 h-1 rounded-full bg-surface-elevated overflow-hidden">
        <div
          className="h-full rounded-full transition-all duration-500"
          style={{
            width: `${Math.max(2, Math.min(100, (future.probability || 0) / 0.5 * 100))}%`,
            backgroundColor: teamColor,
            opacity: 0.7,
          }}
        />
      </div>
    </Link>
  );
}

/**
 * Extract a short award label from a market name.
 * Uses backend clean_label when available, falls back to regex extraction.
 * e.g., "NBA Most Valuable Player" → "MVP"
 * e.g., "NBA Rookie of the Year" → "Rookie of the Year"
 */
function shortAwardLabel(marketName: string, cleanLabel?: string): string {
  // Use backend clean_label if available — already normalized
  const raw = (cleanLabel && cleanLabel !== marketName) ? cleanLabel : cleanMarketName(marketName);
  // Strip verbose prefixes: "NBA Playoffs: Finals MVP" → "Finals MVP"
  const cleaned = raw
    .replace(/^(?:NBA|NFL|NHL|MLB)\s+(?:Playoffs?:?\s+)?/i, "")
    .replace(/^(?:Eastern|Western)\s+Conf(?:erence)?\s+/i, "")
    .trim();
  // Common abbreviations
  //
  // #6973 — THE MVP FAMILY IS SEVERAL DIFFERENT QUESTIONS AND MUST NOT COLLAPSE INTO ONE LABEL.
  //
  // These labels are not decoration: `deduplicateAwards` keys on them (`merge_group ||
  // shortAwardLabel(...)`), so two markets reduced to the same label are treated as one
  // question and the HIGHER probability wins. When the generic `\bmvp\b` arm below caught
  // everything, market 59164988 "MVP Finalists" and market 40532 "MVP Winner?" both keyed on
  // "mvp" — and a finalist price is structurally higher than a winner price, so the finalist
  // row won that collision every time. Measured on production 2026-09-18 15:47Z,
  // /events/14781131: Lamar Jackson drawn as `MVP 83%` when the MVP-winner market said 11%,
  // and Tyler Shough as `MVP 61%` against a served 1.5%. The winner rows were not merely
  // mislabelled, they were dropped.
  //
  // So the specific arms MUST precede the generic one. `finals mvp` was already written below
  // it and was therefore dead code — unreachable, and the same collision waiting for the NBA
  // finals. Order is the whole correctness argument here; keep the generic return last.
  if (/\bfinalists?\b/i.test(cleaned) && /\bmvp\b|most\s+valuable/i.test(cleaned)) return "MVP Finalist";
  if (/\bfinals\s+mvp\b/i.test(cleaned)) return "Finals MVP";
  // #9956 — A SERIES MVP IS ITS OWN QUESTION TOO. `ALCS MVP` matched none of the arms above and
  // fell through to the generic one, so /events/15321836 (2026-09-30 23:08Z) printed Yordan
  // Álvarez as `MVP 96% · MVP 2%` — market 216 "AL MVP Winner?" beside market 62952891 "ALCS MVP
  // Winner" — and Jose Altuve with two "MVP" chips. Above the championship arm on purpose: the
  // spelled-out "American League Championship Series MVP" would otherwise read "Championship MVP".
  if (/\bmvp\b|most\s+valuable/i.test(cleaned)) {
    const abbr = cleaned.match(/\b([AN]L(?:CS|DS))\b/i);
    if (abbr) return `${abbr[1].toUpperCase()} MVP`;
    const spelled = cleaned.match(/\b(American|National)\s+League\s+(Championship|Division)\s+Series\b/i);
    if (spelled) return `${spelled[1][0]}L${spelled[2][0]}S MVP`.toUpperCase();
  }
  if (/\b(?:championship|super\s*bowl|world\s+series|grand\s+final)\b[^.]*?\bmvp\b/i.test(cleaned)) return "Championship MVP";
  if (/\bmvp\b|most\s+valuable/i.test(cleaned)) return "MVP";
  if (/\brookie\s+of\s+the\s+year\b/i.test(cleaned)) return "Rookie of the Year";
  if (/\bdefensive\s+player/i.test(cleaned)) return "DPOY";
  if (/\bmost\s+improved/i.test(cleaned)) return "Most Improved";
  if (/\bsixth\s+man\b|\b6th\s+man\b/i.test(cleaned)) return "6th Man";
  if (/\bcy\s*young/i.test(cleaned)) return "Cy Young";
  if (/\bgolden\s+boot/i.test(cleaned)) return "Golden Boot";
  if (/\bgolden\s+glove/i.test(cleaned)) return "Golden Glove";
  if (/\bballon/i.test(cleaned)) return "Ballon d'Or";
  if (/\bheisman/i.test(cleaned)) return "Heisman";
  if (/\bcoach\s+of\s+the\s+year/i.test(cleaned)) return "Coach of the Year";
  if (/rebounds?\s*per\s*game\s*leader/i.test(cleaned)) return "Rebounds Leader";
  if (/assists?\s*per\s*game\s*leader/i.test(cleaned)) return "Assists Leader";
  if (/points?\s*per\s*game\s*leader/i.test(cleaned)) return "Scoring Leader";
  if (/\bscoring\s+(leader|title|champion)/i.test(cleaned)) return "Scoring Leader";
  if (/\bhome\s+run\s+(leader|king)/i.test(cleaned)) return "HR Leader";
  if (/\bcover\s+of\b.*\b2k\b/i.test(cleaned)) return "NBA 2K Cover";
  if (/\b2k\b.*\bcover\b/i.test(cleaned)) return "NBA 2K Cover";
  if (/\bper\s+game\s+leader/i.test(cleaned)) {
    const statMatch = cleaned.match(/(\w+)\s+per\s+game\s+leader/i);
    if (statMatch) return `${statMatch[1]} Leader`;
    return "Per Game Leader";
  }
  if (/\bleader\b/i.test(cleaned)) {
    const statMatch = cleaned.match(/(\w+)\s+leader/i);
    if (statMatch && !/nba|nfl|nhl|mlb|mls/i.test(statMatch[1])) {
      return `${statMatch[1]} Leader`;
    }
  }
  // Fallback: strip league prefix (e.g., "NBA" from "NBA MVP")
  return cleaned.replace(/^(NBA|NFL|NHL|MLB|MLS|WNBA|NCAAB|NCAAF)\s+/i, "");
}

// ─── AWARD CARD: MVP / individual awards ───
function AwardCard({
  future,
  teamColor,
  sportKey,
  sourceCount,
}: {
  future: RelatedFuture;
  teamColor: string;
  sportKey?: string;
  sourceCount?: number;
}) {
  const rowsOpen = useOpenRows();
  const awardLabel = shortAwardLabel(future.market_name, future.clean_label);

  return (
    <Link
      href={`/futures/${future.market_id}`}
      className="flex items-center gap-3 rounded-xl p-3 group transition-all duration-200 hover:scale-[1.005]"
      style={{
        background: `linear-gradient(135deg, ${teamColor}10, transparent)`,
        border: `1px solid ${teamColor}20`,
      }}
    >
      {/* Player headshot — 48px, tries headshot URL → ESPN → Wikipedia → initials */}
      <PlayerHeadshot
        name={future.outcome_name}
        matchedPlayer={future.matched_player}
        sportKey={sportKey}
        teamColor={teamColor}
        size={48}
      />

      <div className="min-w-0 flex-1">
        {/* Player name — primary, large */}
        <div className="text-[15px] font-bold text-text-primary leading-tight">
          {future.outcome_name}
        </div>
        {/* Award label + source info — secondary, NO truncation */}
        <div className="flex items-center gap-1.5 mt-0.5 flex-wrap">
          <span className="text-[10px]">⭐</span>
          <span className="text-[11px] text-text-muted font-medium leading-snug">
            {awardLabel}
          </span>
          {sourceCount && sourceCount > 1 && (
            <span className="text-[9px] text-purple-400/80 font-medium">
              ({sourceCount} sources)
            </span>
          )}
        </div>
      </div>

      <div className="text-right shrink-0">
        <div className="flex items-center gap-1.5 justify-end">
          <span
            className="text-xl font-bold tabular-nums"
            style={{ color: teamTextColor(teamColor) || "var(--text-primary)" }}
          >
            {formatProbability(future.probability, { open: rowsOpen })}
          </span>
          <MovementPill change={future.probability_change_24h} />
        </div>
        {/* L2-48: American moneyline removed — probability only (no-odds thesis). */}
      </div>
    </Link>
  );
}

/**
 * Extract opponent name from a game-level market name by stripping
 * the current team's name and common suffixes.
 * Handles: "Team A vs. Team B", "Team A – Team B", "Team A at Team B"
 */
function extractOpponent(marketName: string, teamName: string): string {
  const teamWords = teamName.split(" ");
  const shortName = teamWords[teamWords.length - 1] || teamName;

  // Escape regex special chars in team names
  const esc = (s: string) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");

  let result = marketName
    .replace(/ - More Markets$/i, "")
    .replace(/\s*-\s*Moneyline$/i, "");

  // Try all separator patterns: "vs.", "vs", "–", "at"
  for (const name of [teamName, shortName]) {
    const escaped = esc(name);
    // "Team vs. Opponent" or "Team vs Opponent"
    result = result.replace(new RegExp(`^${escaped}\\s+vs\\.?\\s+`, "i"), "");
    result = result.replace(new RegExp(`\\s+vs\\.?\\s+${escaped}$`, "i"), "");
    // "Team – Opponent" (en-dash)
    result = result.replace(new RegExp(`^${escaped}\\s+–\\s+`, "i"), "");
    result = result.replace(new RegExp(`\\s+–\\s+${escaped}$`, "i"), "");
    // "Team at Opponent"
    result = result.replace(new RegExp(`^${escaped}\\s+at\\s+`, "i"), "");
    result = result.replace(new RegExp(`\\s+at\\s+${escaped}$`, "i"), "");
  }

  return result.trim();
}

/**
 * Check if a resolution_date is in the past.
 */
function isPastDate(dateStr: string | null): boolean {
  if (!dateStr) return false;
  const d = new Date(dateStr);
  const now = new Date();
  // Set to start of today for day-level comparison
  now.setHours(0, 0, 0, 0);
  return d < now;
}

/**
 * #3775: the ONE liquidity test, shared by the section gate and the bodies.
 *
 * A resolved or untraded row draws no card. Both `StatPropsSection` and
 * `GameMarketsGrid` dropped these rows privately while the section gate above
 * counted the payload, so a page whose only related futures were settled got a
 * "Bigger Picture" header and a "N related futures" caption over zero cards.
 * The gate and the bodies now read the same predicate; a copy is a regression.
 */
function isMeaningfulProbability(f: RelatedFuture): boolean {
  const p = f.probability;
  if (p === null || p === undefined) return false;
  if (p <= 0.02 || p >= 0.98) return false; // effectively 0% or 100%
  return true;
}

/**
 * #3775: the stat-prop rows that will actually draw. See the note above —
 * the gate calls this for its count, `StatPropsSection` renders its result.
 */
function visibleStatProps(futures: RelatedFuture[]): RelatedFuture[] {
  return futures.filter(isMeaningfulProbability);
}

/**
 * #3775: the game-market rows that will actually draw, in draw order.
 *
 * Lifted out of `GameMarketsGrid` unchanged so the section gate can count
 * survivors rather than payload rows. This filter is far more aggressive than
 * the liquidity test alone — it also drops games already played and cross-sport
 * name leaks, and collapses duplicates by opponent — which is why counting the
 * raw array overstated the body by so much.
 */
function visibleGameMarkets(
  futures: RelatedFuture[],
  teamName: string,
): RelatedFuture[] {
  const teamShort = teamName.split(" ").pop()?.toLowerCase() || "";
  const teamFull = teamName.toLowerCase();

  // 1. Remove resolved/illiquid, past games, and cross-sport false positives
  const meaningful = futures.filter((f) => {
    if (!isMeaningfulProbability(f)) return false;
    // Filter out past games
    if (f.resolution_date && isPastDate(f.resolution_date)) return false;
    // Verify market name actually contains this team (catches cross-sport leaks)
    const mLower = (f.market_name || "").toLowerCase();
    if (teamShort.length >= 4 && !mLower.includes(teamShort) && !mLower.includes(teamFull)) {
      return false;
    }
    return true;
  });

  // 2. Deduplicate by opponent name — keep the one with highest relevance_score
  const opponentMap = new Map<string, RelatedFuture>();
  for (const f of meaningful) {
    const opponent = normalizeName(extractOpponent(f.market_name, teamName));
    // Skip entries where opponent extraction failed (opponent = full market name)
    if (opponent.length > 40) continue;
    const existing = opponentMap.get(opponent);
    if (
      !existing ||
      (f.relevance_score || 0) > (existing.relevance_score || 0)
    ) {
      opponentMap.set(opponent, f);
    }
  }
  const deduped = Array.from(opponentMap.values());

  // Sort: soonest games first (by resolution_date), then by probability
  return deduped.sort((a, b) => {
    if (a.resolution_date && b.resolution_date) {
      return new Date(a.resolution_date).getTime() - new Date(b.resolution_date).getTime();
    }
    if (a.resolution_date && !b.resolution_date) return -1;
    if (!a.resolution_date && b.resolution_date) return 1;
    return (b.probability || 0) - (a.probability || 0);
  });
}

// ─── GAME GRID: Dense 2-col cells for matchup markets ───
function GameMarketsGrid({
  futures,
  teamColor,
  teamName,
}: {
  futures: RelatedFuture[];
  teamColor: string;
  teamName: string;
}) {
  const rowsOpen = useOpenRows();
  const [expanded, setExpanded] = useState(false);
  if (futures.length === 0) return null;

  // #3775: filter + dedupe + sort now live in `visibleGameMarkets` so the
  // section gate counts exactly these rows.
  const sorted = visibleGameMarkets(futures, teamName);

  if (sorted.length === 0) return null;

  const COLLAPSED_COUNT = 6;
  const visible = expanded ? sorted : sorted.slice(0, COLLAPSED_COUNT);

  return (
    <div>
      <div className="flex items-center gap-1.5 mb-2">
        <span className="text-[10px]">📈</span>
        <span className="text-[11px] font-medium text-text-muted uppercase tracking-wider">
          Upcoming games
        </span>
        <span className="text-[10px] text-text-muted/50">
          ({sorted.length})
        </span>
      </div>

      <div className="grid grid-cols-2 gap-1.5">
        {visible.map((f) => {
          const opponent = extractOpponent(f.market_name, teamName);
          const prob = f.probability || 0;
          const favored = prob > 0.5;
          const barPct = Math.min(100, prob * 100);

          return (
            <Link
              key={f.outcome_id}
              href={`/futures/${f.market_id}`}
              className="relative rounded-lg px-2.5 py-2 group transition-colors overflow-hidden bg-surface-elevated/30 border border-surface-elevated/50 hover:bg-surface-elevated/60"
            >
              {/* Background probability fill */}
              <div
                className="absolute inset-0 pointer-events-none"
                style={{
                  width: `${barPct}%`,
                  backgroundColor: teamColor,
                  opacity: favored ? 0.08 : 0.03,
                }}
              />

              {/* Content */}
              <div className="relative">
                {/* Date first — context for the matchup */}
                {f.resolution_date && (
                  <div className="text-[9px] text-text-muted/70 font-medium mb-0.5">
                    {new Date(f.resolution_date).toLocaleDateString("en-US", {
                      weekday: "short",
                      month: "short",
                      day: "numeric",
                    })}
                  </div>
                )}
                <div className="flex items-center justify-between gap-1">
                  <span className="text-xs text-text-secondary truncate">
                    {opponent}
                  </span>
                  <div className="flex items-center gap-1 shrink-0">
                    <span
                      className="text-[13px] font-bold tabular-nums"
                      style={{
                        color: favored ? (teamTextColor(teamColor) || "var(--text-primary)") : "var(--text-muted)",
                      }}
                    >
                      {formatProbabilityPercent(prob, { open: rowsOpen })}
                    </span>
                    {/* UX-P048 (#1695) Item 2 — this was a JSX truthiness chain
                        over a NUMBER. When the field is exactly 0, `0 && …`
                        evaluates to the number 0 and React renders it, welding a
                        stray "0" onto the percentage ("65%0"). A null rendered
                        nothing, so zero and missing were distinguishable on
                        screen — accidentally, and in the one direction that is
                        wrong. Compared explicitly against null now, so both
                        render nothing. */}
                    {f.probability_change_24h != null &&
                      Math.abs(f.probability_change_24h) >= 0.005 && (
                        <span
                          className={`text-[9px] font-semibold ${
                            f.probability_change_24h > 0
                              ? "text-emerald-500"
                              : "text-red-500"
                          }`}
                        >
                          {f.probability_change_24h > 0 ? "↑" : "↓"}
                        </span>
                      )}
                  </div>
                </div>
              </div>
            </Link>
          );
        })}
      </div>

      {sorted.length > COLLAPSED_COUNT && (
        <button
          onClick={(e) => {
            e.preventDefault();
            setExpanded(!expanded);
          }}
          className="text-[11px] text-blue-500 hover:text-blue-400 font-medium mt-2 transition-colors"
        >
          {expanded
            ? "Show less"
            : `+${sorted.length - COLLAPSED_COUNT} more games`}
        </button>
      )}
    </div>
  );
}

/**
 * Parse a player stat outcome like "Derrick White: 12+" into parts.
 * Also handles "Over 218.5" / "Under 48.5" for team-level totals.
 *
 * #6253: THE DIRECTION WORD IS THE WHOLE ROW, SO IT IS CARRIED OUT OF HERE.
 * `/events/15312629` served an O/U corners pair whose outcomes were the bare
 * words `Over` and `Under` — no number, nothing else. This function matched
 * `/^(over|under)/` and then threw the matched word away, so the two rows left
 * the parser byte-identical and the tiles printed one constant, `Team`, twice
 * at 51% and 50%. Nothing downstream could recover the distinction, because it
 * had already been deleted here. `direction` is that word, kept.
 */
function parseStatOutcome(outcomeName: string): {
  playerName: string | null;
  line: string | null;
  isTeamTotal: boolean;
  direction: "Over" | "Under" | null;
} {
  const trimmed = outcomeName.trim();
  // Team-level: "Over 218.5" or "Under 48.5" — or, on the reported page, the
  // bare word with no line at all.
  const dirMatch = trimmed.match(/^(over|under)\b/i);
  if (dirMatch) {
    const lineMatch = trimmed.match(/([\d.]+\+?)/);
    const remainder = trimmed.replace(/^(over|under)\s*/i, "").trim();
    return {
      playerName: null,
      // `|| null` rather than the empty string the replace returns for a bare
      // "Over". No pixel moves — every render site already gates on falsiness
      // and `parseThreshold("")` was already null — but `line` now MEANS
      // "there is a line", so those gates are a fact rather than a coincidence.
      line: lineMatch ? lineMatch[1] : remainder || null,
      isTeamTotal: true,
      direction: dirMatch[1].toLowerCase() === "over" ? "Over" : "Under",
    };
  }
  // Player-level: "Derrick White: 12+" or "Jaylen Brown: 4+"
  const colonIdx = outcomeName.indexOf(":");
  if (colonIdx > 0) {
    return {
      playerName: outcomeName.slice(0, colonIdx).trim(),
      line: outcomeName.slice(colonIdx + 1).trim(),
      isTeamTotal: false,
      direction: null,
    };
  }
  // Fallback: a bare name ("Erling Haaland" on an anytime-scorer market) — or
  // a whole question restated, which is not a subject at all (#6372).
  return {
    playerName: outcomeNamesASubject(outcomeName) ? outcomeName : null,
    line: null,
    isTeamTotal: false,
    direction: null,
  };
}

/**
 * #6372: A DRAW IS NOT A PERSON, AND IT WAS GETTING A PERSON'S FACE.
 *
 * `/events/15312629` (Club Necaxa v CF América), Bigger Picture → `OTHER (1)`,
 * drew one tile: a circular player-headshot avatar with the initials **`D(`**
 * — the first two characters of `Draw (Club Necaxa vs. CF América)` — over the
 * outcome's own text. A reader met a footballer called "D(".
 *
 * The cause is the branch above: with no colon and no leading Over/Under it
 * returned `playerName: outcomeName`, so *every* unparsed string became a
 * person, and `PlayerHeadshot`'s last fallback renders initials for a name it
 * cannot resolve. Same principle as #6210 and #6253 — a prop row's subject is
 * READ from the outcome, never invented — applied to the third branch.
 *
 * `playerName` is the answer to "is there a person here", so it is the field
 * that must go null; the LABEL is unaffected, because every render site already
 * falls back to `outcomeName` (the tile text, its `title`, and the dedup key
 * all read `playerName || outcomeName`). Nothing a reader sees disappears
 * except the face, and with it the box-score lookup that could never have
 * matched.
 *
 * ═══ THE RULE IS NEGATIVE, AND ITS BLAST RADIUS WAS MEASURED, NOT GUESSED ═══
 *
 * Personhood cannot be proved from a string, so this does not try: it names
 * the shapes that CANNOT be a person. The question that matters is who NEWLY
 * loses a face, so the population was read on production (2026-09-16) — every
 * outcome on an event-attached market with no colon and no Over/Under, i.e.
 * exactly the branch above. The parenthesised part of it is three shapes and
 * **not one person**:
 *
 *   · `Draw (Athletic Club vs. Elche CF)`      — the filed defect
 *   · `CA Osasuna (-1.5)`, `AC Milan (-2.5)`   — a team plus a handicap
 *   · `St. Thomas (MN)`, `Miami (OH)`          — a team plus its state
 *
 * A real player's outcome on these markets is a bare name (`Erling Haaland`)
 * or the colon form handled above, and neither is touched.
 *
 * Deliberately NOT applied to the colon branch: its left-hand side is a name by
 * construction, and the measurement above does not cover it.
 */
function outcomeNamesASubject(outcomeName: string): boolean {
  const trimmed = outcomeName.trim();
  if (!trimmed) return false;
  // A qualifier in brackets — a handicap, a state, or the fixture a draw
  // belongs to. None of the three is a person.
  if (/[()]/.test(trimmed)) return false;
  // A fixture restated. `vs`, `vs.` and `v.` only; a bare `v` would take
  // "Trent Alexander-Arnold v" style truncations and, worse, any name with a
  // standalone initial.
  if (/\b(?:vs\.?|v\.)\s/i.test(trimmed)) return false;
  // The result itself, on a three-way market that lists it beside two teams.
  if (/^(draw|tie)$/i.test(trimmed)) return false;
  // #8344: the leg of a Yes/No question. Without this "Yes" drew a face reading "YE".
  if (/^(yes|no)$/i.test(trimmed)) return false;
  return true;
}

/** Parsed stat row for display */
interface StatRow {
  playerName: string | null;
  line: string | null;
  probability: number;
  marketId: number;
  outcomeName: string;
  isTeamTotal: boolean;
  /** "Over" / "Under" for a team total — the tile's subject (#6253). */
  direction: "Over" | "Under" | null;
  matchedPlayer?: RelatedFuture["matched_player"];
}

/**
 * Semi-circular gauge for stat prop probability.
 */
function StatGauge({
  probability,
  teamColor,
  size = 52,
}: {
  probability: number;
  teamColor: string;
  size?: number;
}) {
  const rowsOpen = useOpenRows();
  const pct = Math.round(probability * 100);
  const radius = (size - 6) / 2;
  const circumference = Math.PI * radius; // half circle
  const offset = circumference * (1 - probability);

  return (
    <div className="flex flex-col items-center" style={{ width: size, height: size * 0.65 }}>
      <svg
        width={size}
        height={size * 0.55}
        viewBox={`0 0 ${size} ${size * 0.55}`}
        className="overflow-visible"
      >
        {/* Background arc */}
        <path
          d={`M 3 ${size * 0.52} A ${radius} ${radius} 0 0 1 ${size - 3} ${size * 0.52}`}
          fill="none"
          stroke="currentColor"
          strokeWidth="4"
          className="text-surface-elevated"
          strokeLinecap="round"
        />
        {/* Colored arc */}
        <path
          d={`M 3 ${size * 0.52} A ${radius} ${radius} 0 0 1 ${size - 3} ${size * 0.52}`}
          fill="none"
          stroke={teamColor}
          strokeWidth="4"
          strokeLinecap="round"
          strokeDasharray={`${circumference}`}
          strokeDashoffset={`${offset}`}
          style={{ opacity: pct >= 50 ? 0.85 : 0.5, transition: "stroke-dashoffset 0.5s ease" }}
        />
      </svg>
      <span
        className="text-[13px] font-bold tabular-nums -mt-1.5"
        style={{ color: pct >= 50 ? (teamTextColor(teamColor) || "var(--text-primary)") : "var(--text-muted)" }}
      >
        {formatOpenPercent(pct, pct, rowsOpen)}
      </span>
    </div>
  );
}

// ─── STAT PROPS: Player stat cards with gauges (live/scheduled) or settled results (completed) ───
/**
 * The "Game props" eyebrow names the SECTION, not either side of it.
 *
 * #3417: this used to live inside `StatPropsSection`, which the rail renders
 * once per side — so every event carrying props on BOTH sides printed the whole
 * heading stack twice, with nothing between the two copies to tell a reader
 * which player each belonged to. Tennis makes it unmissable because the only
 * distinguishing mark is the two-letter initial inside the tiles
 * (`/events/15309061`, men's SF, 2026-09-10: two `GAME PROPS`, two
 * `EXACT MATCH SCORE (3)`, two `OTHER (1)`), but it fires on any sport whose two
 * sides both have props. Same grammar error as #4460 — a heading that names a
 * GROUP, emitted by the thing being grouped.
 *
 * Kept as a function rather than inlined at the new call site so the guard test
 * can pin all three strings without mounting the rail: the string IS the
 * behaviour, and the live/finished variants are the ones a render test at one
 * clock would silently miss.
 */
export function gamePropsHeading(opts: {
  isFinished?: boolean;
  isLive?: boolean;
  hasBoxScore?: boolean;
}): string {
  if (opts.isFinished && opts.hasBoxScore) return "Game props — results";
  if (opts.isLive && opts.hasBoxScore) return "Game props — live";
  return "Game props";
}

/** #14022: whether the box score grades this row, so its tile prints a result rather than a price. */
function hasBoxScoreResult(f: RelatedFuture, boxScore: Record<string, Record<string, number>>): boolean {
  const { playerName, line } = parseStatOutcome(f.outcome_name);
  if (!playerName || parseThreshold(line) === null) return false;
  const category = extractStatCategory(f.market_name, f.outcome_name);
  const actual = matchPlayerToBoxScore(playerName, boxScore)?.[CATEGORY_TO_STAT[category] || category];
  return typeof actual === "number" && Number.isFinite(actual);
}

function StatPropsSection({
  futures,
  teamColor,
  sportKey,
  isFinished,
  isLive,
  boxScore,
}: {
  futures: RelatedFuture[];
  teamColor: string;
  sportKey?: string;
  isFinished?: boolean;
  isLive?: boolean;
  boxScore?: Record<string, Record<string, number>> | null;
}) {
  const [expanded, setExpanded] = useState(false);
  if (futures.length === 0) return null;

  // Filter out resolved/illiquid — #3775: shared with the section gate.
  const meaningful = visibleStatProps(futures);

  if (meaningful.length === 0) return null;

  // Group by stat category, then build display rows
  const groups = new Map<string, StatRow[]>();
  for (const f of meaningful) {
    const cat = extractStatCategory(f.market_name, f.outcome_name);
    const parsed = parseStatOutcome(f.outcome_name);
    const row: StatRow = {
      playerName: parsed.playerName,
      line: parsed.line,
      probability: f.probability || 0,
      marketId: f.market_id,
      outcomeName: f.outcome_name,
      isTeamTotal: parsed.isTeamTotal,
      direction: parsed.direction,
      matchedPlayer: f.matched_player,
    };
    const existing = groups.get(cat) || [];
    existing.push(row);
    groups.set(cat, existing);
  }

  // Deduplicate within each group: per player, keep highest line
  // (e.g., "Pritchard: 2+" and "Pritchard: 1+" → keep "Pritchard: 2+" since it's the more interesting bet)
  const dedupedGroups = new Map<string, StatRow[]>();
  groups.forEach((rows, cat) => {
    const playerBest = new Map<string, StatRow>();
    for (const row of rows) {
      const playerKey = normalizeName(row.playerName || row.outcomeName);
      const existing = playerBest.get(playerKey);
      if (!existing) {
        playerBest.set(playerKey, row);
      } else {
        // Keep the row with the more interesting (lower probability) line
        // or the higher line number if probabilities are similar
        const existingLine = parseFloat(existing.line || "0");
        const newLine = parseFloat(row.line || "0");
        if (newLine > existingLine) {
          playerBest.set(playerKey, row);
        }
      }
    }
    dedupedGroups.set(cat, Array.from(playerBest.values()));
  });

  // Sort groups by size, rows within by probability descending
  const sortedGroups: Array<{
    category: string;
    config: { emoji: string; label: string };
    rows: StatRow[];
  }> = [];
  dedupedGroups.forEach((rows, cat) => {
    sortedGroups.push({
      category: cat,
      config: getStatConfig(cat),
      rows: rows.sort((a, b) => b.probability - a.probability),
    });
  });
  sortedGroups.sort((a, b) => b.rows.length - a.rows.length);

  const COLLAPSED_GROUPS = 3;
  const ROWS_PER_GROUP = 4;
  const visibleGroups = expanded
    ? sortedGroups
    : sortedGroups.slice(0, COLLAPSED_GROUPS);

  return (
    <div>
      <div className="space-y-4">
        {visibleGroups.map(({ category, config, rows }) => (
          <div key={category}>
            {/* Category header */}
            <div className="flex items-center gap-1.5 mb-2">
              <span className="text-sm">{config.emoji}</span>
              <span className="text-[11px] font-semibold text-text-secondary uppercase tracking-wider">
                {config.label}
              </span>
              <span className="text-[10px] text-text-muted/50">
                ({rows.length})
              </span>
            </div>

            {/* Player stat cards — horizontal scroll on mobile.
                #2788: the tile labels are disambiguated ACROSS THE GROUP before
                anything is rendered, because two of these are 110px wide and
                sat side by side printing the identical string `Will Carlos Al…`
                at 79% and 55%. Computed over the VISIBLE rows only — those are
                the ones the reader is comparing. */}
            {(() => {
            const visibleRows = rows.slice(0, ROWS_PER_GROUP);
            // #6253: a team total's subject is READ from the outcome — "Over"
            // or "Under" — never the invented word "Team", which on an O/U
            // corners line names a thing that does not exist and, applied to
            // both halves of the pair, said nothing about either.
            // #6372: `outcomeName` before the em-dash. `playerName` is now null
            // for a row whose outcome is a whole question rather than a person
            // ("Draw (Club Necaxa vs. CF América)"), and that row still has to
            // say what it is — a face is what it loses, not its name. Without
            // this the tile would read "—". The order is unchanged for every
            // other row, so no existing label moves.
            const tileLabels = disambiguateLabels(
              visibleRows.map((r) => r.playerName || r.direction || r.outcomeName || "—"),
            );
            return (
            <div className="flex gap-2 overflow-x-auto pb-1 -mx-1 px-1 scrollbar-hide">
              {visibleRows.map((row, rowIndex) => {
                // For completed events with box score: show settled card
                const statKey = CATEGORY_TO_STAT[category] || category;
                const playerStats = ((isFinished || isLive) && boxScore && row.playerName)
                  ? matchPlayerToBoxScore(row.playerName, boxScore)
                  : null;
                // A family the map does not name ("Receiving Yards (Protected)")
                // looks up a key the box score does not have, and `undefined`
                // passed `!== null`: live tiles printed `NaN%`, finished ones
                // `PUSH` (Bills @ Rams, `/events/14780558`, at the final). No
                // finite stat means no actual — the tile keeps its price.
                const rawActual = playerStats ? playerStats[statKey] : null;
                const actualValue =
                  typeof rawActual === "number" && Number.isFinite(rawActual) ? rawActual : null;
                const threshold = parseThreshold(row.line);
                const hasSettledData = isFinished && actualValue !== null && threshold !== null;
                const hasLiveData = isLive && actualValue !== null && threshold !== null;

                // Determine OVER/UNDER/PUSH result
                let result: "over" | "under" | "push" | null = null;
                if (hasSettledData) {
                  if (actualValue! > threshold!) result = "over";
                  else if (actualValue! < threshold!) result = "under";
                  else result = "push";
                }

                // Live progress toward the line
                const liveProgress = hasLiveData ? Math.min(1, (actualValue as number) / (threshold as number)) : 0;
                const livePacing = hasLiveData && (actualValue as number) >= (threshold as number);

                return (
                  <Link
                    key={`${row.marketId}-${row.outcomeName}`}
                    href={`/futures/${row.marketId}`}
                    className="flex-shrink-0 rounded-xl p-2.5 group transition-all duration-200 hover:scale-[1.02] text-center"
                    style={{
                      background: hasSettledData
                        ? result === "over"
                          ? `linear-gradient(135deg, #22c55e08, transparent)`
                          : result === "under"
                          ? `linear-gradient(135deg, #ef444408, transparent)`
                          : `linear-gradient(135deg, ${teamColor}08, transparent)`
                        : hasLiveData
                          ? `linear-gradient(135deg, ${teamColor}0a, transparent)`
                          : `linear-gradient(135deg, ${teamColor}08, transparent)`,
                      border: hasSettledData
                        ? result === "over"
                          ? `1px solid #22c55e25`
                          : result === "under"
                          ? `1px solid #ef444425`
                          : `1px solid ${teamColor}15`
                        : hasLiveData
                          ? `1px solid ${teamColor}25`
                          : `1px solid ${teamColor}15`,
                      // #2788 leftover: the tile grows into free space, but never
                      // past its own content and never below the width it has today.
                      //
                      // `width: 110` was a constant that ignored its container. A
                      // group holding one tile printed `Alexander Zv…` — clipped by
                      // 7px — in a row with 264px unused at 390px, and the SAME 7px
                      // in a row with 874px unused at 1024px. The name did not fit a
                      // width nothing was competing for.
                      //
                      // The floor is `minWidth`/`flexBasis`, both still 110, so the
                      // arm that overflows and scrolls (three or more tiles at phone
                      // width) is unchanged. The cap is `max-content`: the tile stops
                      // growing the moment its widest child fits, so a lone tile
                      // widens by the 7.5px its name needs (110 → 117.5, measured)
                      // instead of stretching into a banner across an empty row.
                      // No chosen pixel constant — whatever the name measures is
                      // the cap.
                      //
                      // ORDER MATTERS: for the score tiles max-content (~68px) is
                      // NARROWER than the floor, and a bare `maxWidth: max-content`
                      // would SHRINK them. CSS resolves min-width over max-width when
                      // they conflict, which is what keeps those tiles at 110.
                      flexGrow: 1,
                      flexBasis: 110,
                      minWidth: 110,
                      maxWidth: "max-content",
                    }}
                  >
                    {/* Player headshot — small */}
                    {row.playerName && (
                      <div className="flex justify-center mb-1.5">
                        <PlayerHeadshot
                          name={row.playerName}
                          matchedPlayer={row.matchedPlayer}
                          sportKey={sportKey}
                          teamColor={teamColor}
                          size={36}
                        />
                      </div>
                    )}

                    {/* Player name — or, when this group's rows are whole
                        questions, the part of the question that differs from
                        its neighbours (#2788). `title` carries the full text
                        either way, so nothing the tile drops is unrecoverable. */}
                    <div
                      className="text-[11px] font-semibold text-text-primary truncate leading-tight"
                      title={row.playerName || row.outcomeName || undefined}
                    >
                      {tileLabels[rowIndex]}
                    </div>

                    {hasSettledData ? (
                      <>
                        {/* Settled: line, actual value, result */}
                        <div className="text-[10px] text-text-muted mt-1">
                          Line: {row.line}
                        </div>
                        <div
                          className="text-xl font-black tabular-nums mt-0.5 leading-none"
                          style={{ color: teamTextColor(teamColor) || "var(--text-primary)" }}
                        >
                          {actualValue}
                        </div>
                        <div className={`text-[10px] font-bold mt-1 ${
                          result === "over"
                            ? "text-emerald-500"
                            : result === "under"
                            ? "text-red-400"
                            : "text-text-muted"
                        }`}>
                          {result === "over" ? "OVER" : result === "under" ? "UNDER" : "PUSH"}
                        </div>
                      </>
                    ) : hasLiveData ? (
                      <>
                        {/* Live: line + actual value + progress bar */}
                        <div className="text-[10px] text-text-muted mt-1">
                          Line: {row.line}
                        </div>
                        <div
                          className="text-xl font-black tabular-nums mt-0.5 leading-none"
                          style={{ color: teamTextColor(teamColor) || "var(--text-primary)" }}
                        >
                          {actualValue}
                        </div>
                        {/* Progress bar toward the line */}
                        <div className="mt-1.5 w-full h-1.5 rounded-full bg-graphite/10 overflow-hidden">
                          <div
                            className="h-full rounded-full transition-all duration-500"
                            style={{
                              width: `${Math.round(liveProgress * 100)}%`,
                              backgroundColor: livePacing ? "#22c55e" : teamColor,
                              opacity: livePacing ? 0.8 : 0.5,
                            }}
                          />
                        </div>
                        <div className="text-[9px] text-text-muted/50 mt-0.5">
                          {livePacing ? "On pace" : `${Math.round(liveProgress * 100)}%`}
                        </div>
                      </>
                    ) : (
                      <>
                        {/* Scheduled: stat line + gauge */}
                        {row.line && (
                          <div
                            className="text-lg font-black tabular-nums mt-0.5 leading-none"
                            style={{ color: teamTextColor(teamColor) || "var(--text-primary)" }}
                          >
                            {row.line}
                          </div>
                        )}
                        <div className="flex justify-center mt-1">
                          <StatGauge
                            probability={row.probability}
                            teamColor={teamColor}
                            size={48}
                          />
                        </div>
                      </>
                    )}
                  </Link>
                );
              })}
            </div>
            );
            })()}
            {rows.length > ROWS_PER_GROUP && (
              <span className="text-[10px] text-text-muted/50 mt-1 inline-block">
                +{rows.length - ROWS_PER_GROUP} more
              </span>
            )}
          </div>
        ))}
      </div>

      {sortedGroups.length > COLLAPSED_GROUPS && (
        <button
          onClick={(e) => {
            e.preventDefault();
            setExpanded(!expanded);
          }}
          className="text-[11px] text-blue-500 hover:text-blue-400 font-medium mt-2 transition-colors"
        >
          {expanded
            ? "Show less"
            : `+${sortedGroups.length - COLLAPSED_GROUPS} more stats`}
        </button>
      )}
    </div>
  );
}

// ─── TITLE ODDS COMPARISON BAR ───
function TitleComparison({
  homeChamp,
  awayChamp,
  homeTeam,
  awayTeam,
  homeTeamColor,
  awayTeamColor,
}: {
  homeChamp: RelatedFuture;
  awayChamp: RelatedFuture;
  homeTeam: string;
  awayTeam: string;
  homeTeamColor: string;
  awayTeamColor: string;
}) {
  const rowsOpen = useOpenRows();
  // UX-1065 (#2936): "Ipswich Town" is not "Town". Decide the pair together.
  const { home: homeShort, away: awayShort } = teamShortNames(
    { name: homeTeam },
    { name: awayTeam },
  );

  return (
    <div className="rounded-xl p-4 bg-surface-elevated/40 border border-surface-elevated mb-4">
      <div className="text-[10px] text-text-muted uppercase tracking-wider mb-3 text-center">
        🏆 Title Odds
      </div>
      <div className="flex items-center gap-4">
        {/* Home */}
        <div className="flex-1 text-right">
          <div className="text-[11px] text-text-muted mb-0.5">
            {homeShort}
          </div>
          <div className="flex items-center justify-end gap-2">
            <MovementPill change={homeChamp.probability_change_24h} />
            <span
              className="text-2xl font-bold tabular-nums"
              style={{ color: teamTextColor(homeTeamColor) || "var(--text-primary)" }}
            >
              {formatProbability(homeChamp.probability, { open: rowsOpen })}
            </span>
          </div>
          {/* L2-48: American moneyline removed — probability only (no-odds thesis). */}
        </div>

        {/* Divider */}
        <div className="w-px h-12 bg-surface-elevated" />

        {/* Away */}
        <div className="flex-1">
          <div className="text-[11px] text-text-muted mb-0.5">
            {awayShort}
          </div>
          <div className="flex items-center gap-2">
            <span
              className="text-2xl font-bold tabular-nums"
              style={{ color: teamTextColor(awayTeamColor) || "var(--text-primary)" }}
            >
              {formatProbability(awayChamp.probability, { open: rowsOpen })}
            </span>
            <MovementPill change={awayChamp.probability_change_24h} />
          </div>
          {/* L2-48: American moneyline removed — probability only (no-odds thesis). */}
        </div>
      </div>
    </div>
  );
}

/**
 * Deduplicate award futures by player name + award type combination.
 * Same player in the same award type from different sources → merged (keep highest probability).
 * Same player in different award types → kept separate.
 * Also filters out near-0% entries (< 1%) and near-100% entries.
 */
function deduplicateAwards(
  futures: RelatedFuture[],
  ownClub?: string | null,
): { future: RelatedFuture; sourceCount: number }[] {
  // First filter out noise: very low or very high probability
  const filtered = futures.filter((f) => {
    const p = f.probability;
    if (p === null || p === undefined) return false;
    if (p < 0.01 || p > 0.99) return false;
    // #3117: and a price the venue can no longer move is not an award
    // probability. Market 479 (Kalshi KXNFLSBMVP-26) put a 2026-02-04 price
    // under this week's crests on 9 of 40 sampled pages — 22 of the 81 rows
    // these cards render — eight of them at the untraded 0.500 midpoint, on a
    // field summing to 1,967%. The venue serves that event with zero markets.
    // Reasoning, measurements and the fail-open rule: lib/awardPriceAge.ts.
    if (awardPriceIsStale(f.last_updated)) return false;
    return true;
  });

  // Deduplicate by normalized player name + award label combo
  const dedupMap = new Map<string, { future: RelatedFuture; sources: Set<string> }>();
  for (const f of filtered) {
    // #10188: "Max Muncy (LAD)" on the Dodgers card is "Max Muncy".
    const playerKey = playerAwardKey(withoutOwnClubTag((f.outcome_name || "").trim(), ownClub));
    const awardKey = (f.merge_group || shortAwardLabel(f.market_name, f.clean_label)).toLowerCase();
    const key = `${playerKey}::${awardKey}`;
    const existing = dedupMap.get(key);
    if (!existing) {
      dedupMap.set(key, { future: f, sources: new Set([f.source || "unknown"]) });
    } else {
      existing.sources.add(f.source || "unknown");
      // Keep the one with higher probability
      if ((f.probability || 0) > (existing.future.probability || 0)) {
        existing.future = f;
      }
    }
  }

  return Array.from(dedupMap.values()).map(({ future, sources }) => ({
    future,
    sourceCount: sources.size,
  }));
}


// ─── V5 SECTION DIVIDER ───
function SectionDivider({ level, label, count }: { level: number; label: string; count?: number }) {
  return (
    <div className="flex items-center gap-2 mt-5 mb-3">
      <span className="text-[9px] font-bold text-white bg-text-muted px-1.5 py-0.5 rounded text-center min-w-[18px]">
        {level}
      </span>
      <span className="text-[10px] font-bold uppercase tracking-[0.08em] text-text-muted">
        {label}
      </span>
      <div className="flex-1 h-px bg-surface-border" />
      {count !== undefined && count > 0 && (
        <span className="text-[10px] text-text-muted/50 font-medium">{count} items</span>
      )}
    </div>
  );
}

// ─── V5 PLAYOFF PATH (side-by-side progression cards) ───
// Playoff stage classification is now computed server-side in
// market_label_normalization.py:compute_playoff_stage() and returned
// as playoff_stage, playoff_stage_type, and stage_order fields.
// No client-side regex classification needed.

interface PlayoffStage {
  name: string;
  probability: number;
  order: number;
  marketId: number;
  isDone: boolean;
}

function buildPlayoffStages(futures: RelatedFuture[]): PlayoffStage[] {
  const stages: PlayoffStage[] = [];
  for (const f of futures) {
    if (f.probability === null || f.probability === undefined) continue;
    // Use server-computed playoff stage fields
    const name = f.playoff_stage || f.clean_label || cleanMarketName(f.market_name);
    const order = f.stage_order ?? 3;
    stages.push({
      name,
      probability: f.probability,
      order,
      marketId: f.market_id,
      isDone: f.probability >= 0.99,
    });
  }
  stages.sort((a, b) => a.order - b.order);
  const deduped = new Map<string, PlayoffStage>();
  for (const s of stages) {
    const existing = deduped.get(s.name);
    if (!existing || s.probability > existing.probability) {
      deduped.set(s.name, s);
    }
  }
  return Array.from(deduped.values()).sort((a, b) => a.order - b.order);
}

function PlayoffPathPair({
  homeFutures,
  awayFutures,
  homeTeam,
  awayTeam,
  homeColor,
  awayColor,
  homeLogo,
  awayLogo,
}: {
  homeFutures: RelatedFuture[];
  awayFutures: RelatedFuture[];
  homeTeam: string;
  awayTeam: string;
  homeColor: string;
  awayColor: string;
  homeLogo?: string;
  awayLogo?: string;
}) {
  const rowsOpen = useOpenRows();
  const homeStages = buildPlayoffStages(homeFutures);
  const awayStages = buildPlayoffStages(awayFutures);

  if (homeStages.length === 0 && awayStages.length === 0) return null;

  function renderCard(stages: PlayoffStage[], shortName: string, color: string, logo?: string) {
    if (stages.length === 0) return <div />;
    return (
      <div
        className="rounded-xl border overflow-hidden bg-surface-card"
        style={{ borderLeftWidth: 3, borderLeftColor: color }}
      >
        <div className="flex items-center gap-2 px-3 py-2.5">
          {logo ? (
            <img src={logo} alt="" className="w-7 h-7 object-contain" />
          ) : (
            <div
              className="w-7 h-7 rounded-lg flex items-center justify-center text-white font-extrabold text-[10px]"
              style={{ backgroundColor: color }}
            >
              {shortName.slice(0, 3).toUpperCase()}
            </div>
          )}
          <span className="text-[13px] font-bold flex-1">{shortName}</span>
          <span className="text-[9px] font-semibold text-text-muted tracking-wide">PLAYOFFS</span>
        </div>
        <div className="px-3 pb-2.5">
          {stages.map((stage) => {
            const pct = Math.round(stage.probability * 100);
            return (
              <Link
                key={stage.name}
                href={`/futures/${stage.marketId}`}
                className="flex items-center gap-1.5 py-1 group"
              >
                <div className={`w-[7px] h-[7px] rounded-full shrink-0 ${
                  stage.isDone ? "bg-emerald-500" : pct >= 30 ? "bg-amber-500" : "bg-text-muted"
                }`} />
                <span className="text-[11px] text-text-secondary flex-1">{stage.name}</span>
                <span
                  className={`text-[11px] font-bold font-mono ${
                    stage.isDone ? "text-emerald-500" : ""
                  }`}
                  style={stage.isDone ? undefined : { color: pct >= 30 ? undefined : "var(--text-muted)" }}
                >
                  {stage.isDone ? "done" : formatOpenPercent(pct, pct, rowsOpen)}
                </span>
              </Link>
            );
          })}
        </div>
        {/* Source dots */}
        <div className="flex items-center gap-1 px-3 pb-2">
          <div className="w-1.5 h-1.5 rounded-full bg-emerald-500" />
          <div className="w-1.5 h-1.5 rounded-full bg-blue-500" />
          <div className="w-1.5 h-1.5 rounded-full bg-amber-500" />
          <span className="text-[8px] text-text-muted ml-0.5">3 sources</span>
        </div>
      </div>
    );
  }

  // UX-1065 (#2936): the club-type word is not the club's name.
  const { home: homeShort, away: awayShort } = teamShortNames(
    { name: homeTeam },
    { name: awayTeam },
  );

  return (
    <div className="grid grid-cols-2 gap-2">
      {renderCard(awayStages, awayShort, awayColor, awayLogo)}
      {renderCard(homeStages, homeShort, homeColor, homeLogo)}
    </div>
  );
}

/** Grid-based playoff path — always available for both teams from championship grid data */
/* UX-P152 — `GridPlayoffPathPair` was DELETED here (was ~105 lines).
 *
 * It was written to render `/api/events/{id}/team-progression`, the event page
 * fetches that endpoint and passes the response down as `teamProgression`, and
 * the component was NEVER MOUNTED. Nothing on any event page has ever rendered
 * it. What ships is the `CHAMPIONSHIP PATH` block inside each team card, fed by
 * the related-futures playoff markets — now `components/event/AdvancementPath`.
 *
 * Removed rather than wired up, because a second answer to "what does the event
 * page show for advancement" is exactly what made Alex's question hard to answer
 * from the code. `teamProgression` is still read below as `hasGridProgression`,
 * which is a real gate on other sections and is left alone.
 */

// ─── V5 SEASON STATS (compact side-by-side list) ───
function SeasonStatRow({ future, teamColor }: { future: RelatedFuture; teamColor: string }) {
  const rowsOpen = useOpenRows();
  const prob = future.probability || 0;
  const label = future.clean_label || cleanMarketName(future.market_name);
  return (
    <Link
      href={`/futures/${future.market_id}`}
      className="flex items-center gap-2 py-1.5 border-b border-surface-border/10 last:border-0 hover:bg-surface-elevated/30 transition-colors px-2 group"
    >
      <span className="text-[10px] text-text-secondary flex-1 truncate">{label}</span>
      <span
        className="text-[11px] font-bold font-mono shrink-0"
        style={{ color: prob >= 0.10 ? (teamTextColor(teamColor) || "var(--text-primary)") : "var(--text-muted)" }}
      >
        {formatProbability(future.probability, { open: rowsOpen })}
      </span>
      {future.rank && (
        <span className="text-[8px] text-text-muted font-medium shrink-0">#{future.rank}</span>
      )}
    </Link>
  );
}

// ── Games per season by sport ──
const SEASON_GAMES: Record<string, number> = {
  basketball_nba: 82,
  basketball_wnba: 40,
  basketball_ncaab: 33,
  americanfootball_nfl: 18,
  americanfootball_ncaaf: 14,
  baseball_mlb: 162,
  icehockey_nhl: 82,
  soccer_epl: 38,
  soccer_usa_mls: 34,
};

/** Parse threshold number from an outcome name like "Over 55.5" */
function parseWinTotalThreshold(outcomeName: string): number | null {
  const m = outcomeName.match(/(\d+(?:\.\d+)?)/);
  return m ? parseFloat(m[1]) : null;
}

interface WinTotalThreshold {
  value: number;
  probability: number;
  change24h: number | null;
  marketId: number;
}

// ─── V5 WIN TOTALS GAUGE ───
function WinTotalsGauge({
  teamName,
  shortName,
  teamColor,
  standings,
  thresholds,
  sportKey,
  logo,
}: {
  teamName: string;
  /**
   * UX-1065 (#2936): REQUIRED, not defaulted. The two gauges render side by
   * side, so the compact name is a decision about the PAIR and only the parent
   * can make it. A default here would let the next call site silently
   * re-acquire `.pop()` with every test still green.
   */
  shortName: string;
  teamColor: string;
  standings?: TeamStandings;
  thresholds: WinTotalThreshold[];
  sportKey?: string;
  logo?: string;
}) {
  const rowsOpen = useOpenRows();
  if (thresholds.length === 0) return null;

  const wins = standings?.wins;
  const losses = standings?.losses;
  const totalGames = sportKey ? SEASON_GAMES[sportKey] || 82 : 82;
  const gamesPlayed = wins != null && losses != null ? wins + losses : null;
  const gamesRemaining = gamesPlayed != null ? Math.max(0, totalGames - gamesPlayed) : null;

  // Sort thresholds
  const sorted = [...thresholds].sort((a, b) => a.value - b.value);

  // Find the "interesting line" — threshold closest to 50% probability
  const interestingLine = sorted.reduce((best, t) =>
    Math.abs(t.probability - 0.5) < Math.abs(best.probability - 0.5) ? t : best
  );

  // Gauge range
  const minThresh = sorted[0].value;
  const maxThresh = sorted[sorted.length - 1].value;
  const gaugeMin = Math.min(minThresh - 3, wins != null ? wins - 2 : minThresh - 3);
  const gaugeMax = maxThresh + 3;
  const gaugeRange = gaugeMax - gaugeMin;

  // Position helpers (0-100%)
  const pos = (val: number) => Math.max(0, Math.min(100, ((val - gaugeMin) / gaugeRange) * 100));

  const winsPos = wins != null ? pos(wins) : null;
  const interestingPos = pos(interestingLine.value);
  const interestingProb = Math.round(interestingLine.probability * 100);

  return (
    <div className="rounded-xl border border-surface-border bg-surface-card p-3 text-center">
      {/* Team name */}
      <div className="flex items-center justify-center gap-1.5 mb-2">
        {logo ? (
          <img src={logo} alt="" className="w-4 h-4 object-contain" />
        ) : (
          <div
            className="w-4 h-4 rounded flex items-center justify-center text-white text-[6px] font-extrabold"
            style={{ backgroundColor: teamColor }}
          >
            {shortName.slice(0, 3).toUpperCase()}
          </div>
        )}
        <span className="text-[10px] font-bold" style={{ color: teamTextColor(teamColor) || "var(--text-primary)" }}>
          {teamName}
        </span>
      </div>

      {/* Gauge */}
      <div className="relative h-11 mb-1">
        {/* Track */}
        <div className="absolute left-0 right-0 top-[18px] h-2 rounded bg-surface-elevated" />
        {/* Fill to current wins */}
        {winsPos !== null && (
          <div
            className="absolute top-[18px] left-0 h-2 rounded"
            style={{
              width: `${winsPos}%`,
              background: `linear-gradient(90deg, ${teamColor}, ${teamColor}40)`,
            }}
          />
        )}
        {/* Current wins marker */}
        {winsPos !== null && wins != null && (
          <div
            className="absolute top-[8px] w-0.5 h-7 rounded-full"
            style={{ left: `${winsPos}%`, backgroundColor: teamColor }}
          >
            <div
              className="absolute top-0 left-1/2 -translate-x-1/2 text-[8px] font-bold whitespace-nowrap"
              style={{ color: teamTextColor(teamColor) || "var(--text-primary)", top: "-12px" }}
            >
              {wins}W
            </div>
          </div>
        )}
        {/* Interesting line marker */}
        <div
          className="absolute top-[12px] w-px h-5"
          style={{ left: `${interestingPos}%`, backgroundColor: "#f97316" }}
        >
          <div className="absolute bottom-[-14px] left-1/2 -translate-x-1/2 text-[7px] font-medium text-text-muted whitespace-nowrap">
            {interestingLine.value}
          </div>
        </div>
      </div>

      {/* Interesting line callout */}
      <div className="text-[11px] font-extrabold mb-0.5" style={{ color: teamTextColor(teamColor) || "var(--text-primary)" }}>
        {interestingLine.value}+ wins: {formatOpenPercent(interestingProb, interestingProb, rowsOpen)}
      </div>
      <div className="text-[9px] text-text-secondary">The interesting line</div>

      {/* Current record */}
      {wins != null && losses != null && (
        <div className="text-[8px] text-text-muted mt-0.5">
          Currently {wins}-{losses}
          {gamesRemaining != null && gamesRemaining > 0 && ` · ${gamesRemaining} games left`}
        </div>
      )}

      {/* Threshold pills */}
      <div className="flex flex-wrap gap-1 mt-2 justify-center">
        {sorted.map((t) => {
          const isHot = t === interestingLine;
          return (
            <span
              key={t.value}
              className={`text-[7px] font-semibold font-mono px-1 py-0.5 rounded ${
                isHot
                  ? "bg-blue-100 text-blue-600 dark:bg-blue-900/30 dark:text-blue-400 font-bold"
                  : "bg-surface-elevated text-text-muted"
              }`}
            >
              {t.value}: {formatProbabilityPercent(t.probability, { open: rowsOpen })}
            </span>
          );
        })}
      </div>
    </div>
  );
}

/** Minimal standings card shown when no season stat futures exist for a team */
function StandingsCard({ name, color, logo, standings }: {
  name: string;
  color: string;
  logo?: string;
  standings: TeamStandings;
}) {
  const record = standings.wins != null && standings.losses != null
    ? `${standings.wins}-${standings.losses}${standings.ties ? `-${standings.ties}` : ""}`
    : null;
  return (
    <div className="rounded-xl border overflow-hidden bg-surface-card" style={{ borderLeftWidth: 3, borderLeftColor: color }}>
      <div className="flex items-center gap-1.5 px-2 py-1.5 border-b border-surface-border/30">
        {logo ? (
          <img src={logo} alt="" className="w-4 h-4 object-contain" />
        ) : (
          <div className="w-4 h-4 rounded flex items-center justify-center text-white text-[6px] font-extrabold" style={{ backgroundColor: color }}>
            {name.slice(0, 3).toUpperCase()}
          </div>
        )}
        <span className="text-[9px] font-bold">{name}</span>
      </div>
      <div className="px-3 py-2 space-y-1">
        {record && (
          <div className="flex items-center justify-between">
            <span className="text-[11px] text-text-secondary">Record</span>
            <span className="text-[11px] font-bold font-mono">{record}</span>
          </div>
        )}
        {standings.conference && standings.conf_rank != null && (
          <div className="flex items-center justify-between">
            <span className="text-[11px] text-text-secondary">{standings.conference}</span>
            <span className="text-[11px] font-bold font-mono">#{standings.conf_rank}</span>
          </div>
        )}
        {standings.division && standings.div_rank != null && (
          <div className="flex items-center justify-between">
            <span className="text-[11px] text-text-secondary">{standings.division}</span>
            <span className="text-[11px] font-bold font-mono">#{standings.div_rank}</span>
          </div>
        )}
      </div>
    </div>
  );
}

function WinTotalsPair({
  homeFutures,
  awayFutures,
  homeTeam,
  awayTeam,
  homeColor,
  awayColor,
  homeLogo,
  awayLogo,
  homeStandings,
  awayStandings,
  sportKey,
}: {
  homeFutures: RelatedFuture[];
  awayFutures: RelatedFuture[];
  homeTeam: string;
  awayTeam: string;
  homeColor: string;
  awayColor: string;
  homeLogo?: string;
  awayLogo?: string;
  homeStandings?: TeamStandings;
  awayStandings?: TeamStandings;
  sportKey?: string;
}) {
  if (homeFutures.length === 0 && awayFutures.length === 0 && !homeStandings && !awayStandings) return null;

  // UX-1065 (#2936): decided as a pair, so the two columns cannot both read "FC".
  const { home: homeShort, away: awayShort } = teamShortNames(
    { name: homeTeam },
    { name: awayTeam },
  );

  // Separate win total futures from other season stats
  function extractWinTotals(futures: RelatedFuture[]): { winTotals: WinTotalThreshold[]; other: RelatedFuture[] } {
    const winTotals: WinTotalThreshold[] = [];
    const other: RelatedFuture[] = [];
    for (const f of futures) {
      if (f.merge_group === "win_total") {
        const threshold = parseWinTotalThreshold(f.outcome_name);
        if (threshold != null && f.probability != null) {
          winTotals.push({
            value: threshold,
            probability: f.probability,
            change24h: f.probability_change_24h,
            marketId: f.market_id,
          });
        }
      } else {
        other.push(f);
      }
    }
    return { winTotals, other };
  }

  const homeExtracted = extractWinTotals(homeFutures);
  const awayExtracted = extractWinTotals(awayFutures);
  const hasGauge = homeExtracted.winTotals.length >= 2 || awayExtracted.winTotals.length >= 2;

  function renderListCol(futures: RelatedFuture[], shortName: string, color: string, logo?: string) {
    if (futures.length === 0) return <div />;
    const sorted = [...futures].sort((a, b) => (b.probability || 0) - (a.probability || 0));
    return (
      <div className="rounded-xl border overflow-hidden bg-surface-card" style={{ borderLeftWidth: 3, borderLeftColor: color }}>
        <div className="flex items-center gap-1.5 px-2 py-1.5 border-b border-surface-border/30">
          {logo ? (
            <img src={logo} alt="" className="w-4 h-4 object-contain" />
          ) : (
            <div className="w-4 h-4 rounded flex items-center justify-center text-white text-[6px] font-extrabold" style={{ backgroundColor: color }}>
              {shortName.slice(0, 3).toUpperCase()}
            </div>
          )}
          <span className="text-[9px] font-bold">{shortName}</span>
        </div>
        <div>
          {sorted.slice(0, 5).map((f) => (
            <SeasonStatRow key={f.outcome_id} future={f} teamColor={color} />
          ))}
        </div>
      </div>
    );
  }

  return (
    <>
      {/* Win Totals — v5 gauge cards */}
      {hasGauge && (
        <div className="grid grid-cols-2 gap-2 mb-2">
          {awayExtracted.winTotals.length >= 2 ? (
            <WinTotalsGauge
              teamName={awayTeam}
              shortName={awayShort}
              teamColor={awayColor}
              standings={awayStandings}
              thresholds={awayExtracted.winTotals}
              sportKey={sportKey}
              logo={awayLogo}
            />
          ) : <div />}
          {homeExtracted.winTotals.length >= 2 ? (
            <WinTotalsGauge
              teamName={homeTeam}
              shortName={homeShort}
              teamColor={homeColor}
              standings={homeStandings}
              thresholds={homeExtracted.winTotals}
              sportKey={sportKey}
              logo={homeLogo}
            />
          ) : <div />}
        </div>
      )}
      {/* Other season stats — list view with standings fallback for missing teams */}
      {(homeExtracted.other.length > 0 || awayExtracted.other.length > 0 || homeStandings || awayStandings) && (
        <div className="grid grid-cols-2 gap-2">
          {awayExtracted.other.length > 0
            ? renderListCol(awayExtracted.other, awayShort, awayColor, awayLogo)
            : awayStandings
              ? <StandingsCard name={awayShort} color={awayColor} logo={awayLogo} standings={awayStandings} />
              : <div />}
          {homeExtracted.other.length > 0
            ? renderListCol(homeExtracted.other, homeShort, homeColor, homeLogo)
            : homeStandings
              ? <StandingsCard name={homeShort} color={homeColor} logo={homeLogo} standings={homeStandings} />
              : <div />}
        </div>
      )}
    </>
  );
}

// ─── V5 MATCHUP GRID ───
/** Label lookup for matchup merge groups */
const MATCHUP_LABELS: Record<string, string> = {
  nba_finals_matchup: "NBA Finals Matchup",
  super_bowl_matchup: "Super Bowl Matchup",
  stanley_cup_matchup: "Stanley Cup Matchup",
  world_series_matchup: "World Series Matchup",
};

function MatchupGrid({
  futures,
  teamName,
  teamColor,
  logo,
}: {
  futures: RelatedFuture[];
  teamName: string;
  teamColor: string;
  logo?: string;
}) {
  const rowsOpen = useOpenRows();
  if (futures.length === 0) return null;

  // Group by merge_group to separate finals vs conference matchups
  const groups: Record<string, RelatedFuture[]> = {};
  for (const f of futures) {
    const key = f.merge_group || "other";
    if (!groups[key]) groups[key] = [];
    groups[key].push(f);
  }

  // UX-1065 (#2936): this component is currently UNREACHABLE — `MatchupGrid` is
  // declared here, never called and never exported, so this line ships no pixel
  // today. Routed through the helper anyway so the defective pattern is not
  // sitting in the file for the next reader to copy.
  const shortName = teamShortName(teamName);
  const abbrev = teamName.split(" ").map(w => w[0]).join("").slice(0, 3).toUpperCase();

  return (
    <>
      {Object.entries(groups).map(([groupKey, items]) => {
        const sorted = [...items].sort((a, b) => (b.probability || 0) - (a.probability || 0));
        const maxProb = sorted[0]?.probability || 0;

        // Determine label
        let label = MATCHUP_LABELS[groupKey];
        if (!label) {
          // Try to extract from merge_group (e.g., "eastern_conf_finals_matchup" → "East Conf Finals")
          const confMatch = groupKey.match(/^(eastern|western)_conf_finals_matchup$/);
          if (confMatch) {
            label = `${confMatch[1] === "eastern" ? "East" : "West"} Conf Finals`;
          } else {
            label = (sorted[0]?.clean_label || sorted[0]?.market_name || groupKey).replace(/\s*Matchup\s*$/i, "");
          }
        }

        // L2-52: source-name attribution removed from the group header (blend-only).
        return (
          <div key={groupKey} className="rounded-xl border border-surface-border bg-surface-card overflow-hidden mb-2">
            <div className="flex items-center justify-between px-4 py-2 border-b border-surface-border/30">
              <span className="text-[11px] font-bold uppercase tracking-[0.06em] text-text-secondary">
                {label}
              </span>
              <span className="text-[10px] text-text-muted">
                {sorted.length} matchups
              </span>
            </div>
            <div className="px-3 py-1.5">
              {/* Header: team logo + "Team vs ..." */}
              <div className="flex items-center gap-1.5 pb-1.5 border-b border-surface-border/30 mb-1">
                {logo ? (
                  <img src={logo} alt="" className="w-5 h-5 object-contain" />
                ) : (
                  <div
                    className="w-5 h-5 rounded flex items-center justify-center text-white text-[7px] font-extrabold"
                    style={{ backgroundColor: teamColor }}
                  >
                    {abbrev}
                  </div>
                )}
                <span className="text-[10px] font-semibold text-text-secondary">
                  {shortName} vs ...
                </span>
              </div>

              {/* Ranked rows */}
              {sorted.slice(0, 8).map((f, i) => {
                const prob = f.probability || 0;
                const barWidth = maxProb > 0 ? (prob / maxProb) * 100 : 0;
                const isTop = i === 0;
                const isFaded = prob < 0.05;

                return (
                  <Link
                    key={f.outcome_id}
                    href={`/futures/${f.market_id}`}
                    className={`flex items-center gap-1.5 py-1 group ${
                      isTop
                        ? "bg-amber-50 dark:bg-amber-900/10 rounded-md px-1 border border-amber-200 dark:border-amber-800/30 -mx-1"
                        : "border-b border-surface-border/10 last:border-0"
                    }`}
                    style={{ opacity: isFaded ? 0.5 : undefined }}
                  >
                    <span className="text-[8px] font-bold text-text-muted w-3 text-right shrink-0">
                      {i + 1}
                    </span>
                    {f.team_logo ? (
                      <img src={f.team_logo} alt="" className="w-[18px] h-[18px] object-contain shrink-0" />
                    ) : (
                      <div
                        className="w-[18px] h-[18px] rounded flex items-center justify-center text-white text-[6px] font-extrabold shrink-0"
                        style={{ backgroundColor: "#6B7280" }}
                      >
                        {(f.outcome_name || "").split(" ").map(w => w[0]).join("").slice(0, 3).toUpperCase()}
                      </div>
                    )}
                    <span className="text-[10px] font-semibold flex-1 truncate text-text-primary group-hover:text-text-primary/80">
                      {f.outcome_name}
                    </span>
                    <div className="w-[60px] h-[5px] rounded bg-surface-elevated overflow-hidden shrink-0">
                      <div
                        className="h-full rounded"
                        style={{
                          width: `${barWidth}%`,
                          background: isTop
                            ? `linear-gradient(90deg, #6B7280, ${teamColor})`
                            : prob >= 0.05 ? "#6B7280" : "#aaa",
                        }}
                      />
                    </div>
                    <span
                      className={`text-[10px] font-bold font-mono min-w-[28px] text-right shrink-0 ${
                        isTop ? "text-amber-600 dark:text-amber-400" : isFaded ? "text-text-muted" : ""
                      }`}
                    >
                      {f.probability == null ? NO_READING : formatProbabilityPercent(prob, { open: rowsOpen })}
                    </span>
                  </Link>
                );
              })}
            </div>
          </div>
        );
      })}
    </>
  );
}

// ─── V5 AWARD COMPACT ROW ───
function AwardCompactRow({
  future,
  teamColor,
  teamLabel,
  sportKey,
}: {
  future: RelatedFuture;
  teamColor: string;
  teamLabel: string;
  sportKey?: string;
}) {
  const rowsOpen = useOpenRows();
  const awardLabel = shortAwardLabel(future.market_name, future.clean_label);
  const prob = future.probability || 0;
  return (
    <Link
      href={`/futures/${future.market_id}`}
      className="flex items-center gap-2 py-1.5 border-b border-surface-border/20 last:border-0 group hover:bg-surface-elevated/30 transition-colors -mx-1 px-1 rounded"
    >
      <PlayerHeadshot
        name={future.outcome_name}
        matchedPlayer={future.matched_player}
        sportKey={sportKey}
        teamColor={teamColor}
        size={24}
      />
      <div className="flex-1 min-w-0">
        <div className="text-[10px] font-bold text-text-primary truncate leading-tight">
          {future.outcome_name}
        </div>
        <div className="text-[8px] text-text-muted font-medium">{awardLabel}</div>
      </div>
      <span
        className="text-[7px] font-bold px-1.5 py-0.5 rounded text-white shrink-0"
        style={{ backgroundColor: teamColor }}
      >
        {teamLabel}
      </span>
      <div className="flex items-center gap-1 shrink-0">
        <span
          className="text-[11px] font-extrabold font-mono"
          style={{ color: prob >= 0.10 ? undefined : "var(--text-muted)" }}
        >
          {formatProbability(future.probability, { open: rowsOpen })}
        </span>
        {/* UX-P048 (#1695) Item 2 — second instance of the stray-zero shape in
            this file; see the note at the sibling site above. */}
        {future.probability_change_24h != null && Math.abs(future.probability_change_24h) >= 0.005 && (
          <span className={`text-[8px] font-bold ${future.probability_change_24h > 0 ? "text-emerald-500" : "text-red-500"}`}>
            {future.probability_change_24h > 0 ? "+" : ""}{Math.round(future.probability_change_24h * 100)}%
          </span>
        )}
      </div>
    </Link>
  );
}

// ─── V5 TRADE WATCH (highest-prob destination per player) ───
function TradeWatchPair({
  homeTrades,
  awayTrades,
  homeTeam,
  awayTeam,
  homeColor,
  awayColor,
}: {
  homeTrades: RelatedFuture[];
  awayTrades: RelatedFuture[];
  homeTeam: string;
  awayTeam: string;
  homeColor: string;
  awayColor: string;
  homeLogo?: string;
  awayLogo?: string;
}) {
  const rowsOpen = useOpenRows();
  const allTrades = [...homeTrades, ...awayTrades];
  if (allTrades.length === 0) return null;

  // Group by player, keep only the highest-probability destination per player
  const byPlayer = new Map<string, RelatedFuture>();
  for (const f of allTrades) {
    const player = extractTradePlayer(f.market_name);
    const existing = byPlayer.get(player);
    if (!existing || (f.probability || 0) > (existing.probability || 0)) {
      byPlayer.set(player, f);
    }
  }

  // Sort by probability descending, take top 3
  const topTrades = [...byPlayer.entries()]
    .sort((a, b) => (b[1].probability || 0) - (a[1].probability || 0))
    .slice(0, 3);

  // UX-1065 (#2936): a trade destination is a team name, not its last word.
  const destShort = teamShortNames({ name: homeTeam }, { name: awayTeam });

  return (
    <div className="space-y-1">
      {topTrades.map(([playerName, f]) => {
        // Determine which team this trade destination is for
        const isHomeDest = homeTrades.includes(f);
        const destColor = isHomeDest ? homeColor : awayColor;
        const destTeam = isHomeDest ? destShort.home : destShort.away;
        return (
          <Link
            key={f.outcome_id}
            href={`/futures/${f.market_id}`}
            className="flex items-center gap-2 px-3 py-2 rounded-lg hover:bg-surface-elevated/50 transition-colors"
          >
            <PlayerHeadshot
              name={playerName}
              matchedPlayer={f.matched_player}
              teamColor={destColor}
              size={24}
            />
            <span className="text-[11px] font-semibold text-text-primary flex-1 truncate">
              {playerName}
            </span>
            <span className="text-[10px] text-text-secondary">
              to {destTeam}
            </span>
            <span
              className="text-[11px] font-bold font-mono ml-1"
              style={{ color: (f.probability || 0) >= 0.10 ? destColor : "var(--text-muted)" }}
            >
              {formatProbability(f.probability, { open: rowsOpen })}
            </span>
          </Link>
        );
      })}
      <p className="text-[9px] text-text-muted px-3 pt-1">
        Probabilities from prediction markets. Not betting advice.
      </p>
    </div>
  );
}

// ─── V5 NOVELTY SCROLL (horizontal gradient cards) ───
const NOVELTY_GRADIENTS = [
  "from-purple-600 to-pink-500",
  "from-sky-700 to-cyan-500",
  "from-red-600 to-orange-500",
  "from-emerald-600 to-emerald-400",
  "from-violet-700 to-purple-400",
  "from-amber-600 to-yellow-400",
];

function NoveltyScroll({ futures }: { futures: RelatedFuture[] }) {
  const rowsOpen = useOpenRows();
  if (futures.length === 0) return null;
  return (
    <div className="flex gap-3 overflow-x-auto pb-2 -mx-1 px-1 scrollbar-hide">
      {futures.slice(0, 8).map((f, i) => {
        const gradient = NOVELTY_GRADIENTS[i % NOVELTY_GRADIENTS.length];
        const pct = Math.round((f.probability || 0) * 100);
        // Use clean_label for display, fall back to market_name
        const label = f.clean_label || f.market_name;
        return (
          <Link
            key={f.outcome_id}
            href={`/futures/${f.market_id}`}
            className={`flex-shrink-0 rounded-xl overflow-hidden bg-gradient-to-br ${gradient} w-[180px]`}
          >
            <div className="p-3 flex flex-col gap-1.5 min-h-[100px] relative">
              <div className="text-[11px] font-bold text-white leading-snug" style={{ display: "-webkit-box", WebkitLineClamp: 3, WebkitBoxOrient: "vertical", overflow: "hidden" }}>
                {label}
              </div>
              <div className="text-white/70 text-[9px] truncate">
                {f.outcome_name}
              </div>
              <div className="flex items-end justify-between mt-auto">
                <div className="text-[15px] font-black font-mono text-white">
                  {f.probability == null ? NO_READING : formatOpenPercent(pct, pct, rowsOpen)}
                </div>
                {/* L2-52: source-name badge removed (blend-only). */}
              </div>
            </div>
          </Link>
        );
      })}
    </div>
  );
}

// ─── V5 GAME MARKETS PAIR (upcoming games side-by-side) ───
function GameMarketsPair({
  homeFutures,
  awayFutures,
  homeTeam,
  awayTeam,
  homeColor,
  awayColor,
}: {
  homeFutures: RelatedFuture[];
  awayFutures: RelatedFuture[];
  homeTeam: string;
  awayTeam: string;
  homeColor: string;
  awayColor: string;
}) {
  if (homeFutures.length === 0 && awayFutures.length === 0) return null;
  return (
    <div className="grid grid-cols-1 sm:grid-cols-2 gap-4 mb-3">
      {awayFutures.length > 0 && (
        <GameMarketsGrid futures={awayFutures} teamColor={awayColor} teamName={awayTeam} />
      )}
      {homeFutures.length > 0 && (
        <GameMarketsGrid futures={homeFutures} teamColor={homeColor} teamName={homeTeam} />
      )}
    </div>
  );
}

/**
 * Check if a game_prop market actually belongs to this event (filter out mismatches).
 *
 * #4646: it also drops the market that belongs to this event *too much* — the event's own
 * headline question. On `/events/15314525` (Zhao–Ma, WTA qualifying) the hero read
 * `Zhao 30% – Ma 70%` and "Bigger Picture" then printed two cards from the same Kalshi
 * market, `Carol Zhao 30%` and `Yexin Ma 74%`. 30 + 74 = 104%, and the rail's whole content
 * was the question the hero had already answered. This filter's original rule drops a
 * game_prop whose name names NEITHER side; it had no rule for the opposite case, a name that
 * is EXACTLY this fixture, and that is the hole the reader was looking at.
 *
 * The test is `isEventOwnMoneylineMarket`, shipped for #7064's half of the same disease on
 * THE DIVERGENCE and exported for this call site. Keying on the matchup rather than on a
 * venue's wording is what makes it hold across sports and across venues — see
 * `lib/eventOwnMoneyline.ts` for why, and for why a QUALIFIED name
 * ("Radisic vs. Morvayova: Match O/U 22.5") is deliberately kept: it is a real market about
 * the game, not the game's own question.
 *
 * Three things worth knowing before editing:
 *
 * - The decision is per MARKET, so every leg goes together. Soccer's "Draw" leg is not
 *   orphaned behind its two vanished siblings, which is what a per-row rule would do.
 *   (Measured: `Brighton vs Arsenal` arrives as Brighton / Arsenal / **Tie**.)
 * - It reads `market_name`, NOT `clean_label`. `clean_label` is the display string and is
 *   ellipsised at 55 characters — `Singapore Open, Qualification: Nika Radisic vs Viktoria
 *   Morvayova` is served as `…vs Viktoria…`. A truncated second side names no club, so a
 *   rung keyed on it would quietly stop firing on the longest fixture names. No venue
 *   serves a matchup name near that length today, so no test can tell the two apart; this
 *   sentence is the guard.
 * - On an event whose rail holds NOTHING BUT its own moneyline, `gameMarketCount` falls to 0
 *   and the section gate below returns null — no "Bigger Picture" header over an empty body.
 *   That is #3775's rule doing its job, not a regression.
 *
 * A VENUE-PREFIXED spelling of the same question
 * ("Singapore Open, Qualification: Nika Radisic vs Viktoria Morvayova") is NOT caught here,
 * and must not be "fixed" by stripping a leading qualifier: "Set 1 Winner: Nika Radisic vs
 * Viktoria Morvayova" is structurally identical and is a different question. That case is
 * ux/1170's backend arm — `_build_related_futures` excluding rows whose `event_id` IS this
 * event — which is still open on #4646 and reaches it for free.
 */
function isRelevantGameProp(f: RelatedFuture, homeTeam: string, awayTeam: string): boolean {
  if (f.display_category !== "game_prop") return true;
  if (isEventOwnMoneylineMarket(f.market_name, homeTeam, awayTeam)) return false;
  const name = f.market_name.toLowerCase();
  // Extract city/team tokens from both teams
  const homeTokens = homeTeam.toLowerCase().split(/\s+/);
  const awayTokens = awayTeam.toLowerCase().split(/\s+/);
  const allTokens = [...homeTokens, ...awayTokens];
  // If market name contains "at" or "vs" pattern, check the teams match
  const matchupMatch = name.match(/^(.+?)\s+(?:at|vs\.?)\s+(.+?)(?:\s*:|\s*$)/);
  if (matchupMatch) {
    const team1 = matchupMatch[1].trim();
    const team2 = matchupMatch[2].trim();
    const matchesTeam = (t: string) => allTokens.some((tok) => t.includes(tok) && tok.length > 2);
    // If neither team in the matchup matches our event teams, filter it out
    if (!matchesTeam(team1) && !matchesTeam(team2)) return false;
    // Specifically filter known college team false positives
    if (/miami\s*\(oh\)|smu\b|southern\s+methodist/i.test(name)) return false;
  }
  return true;
}

/** Extract player name from trade market (e.g. "Devin Booker's Next Team" → "Devin Booker") */
function extractTradePlayer(marketName: string): string {
  const m = marketName.match(/^(.+?)(?:'s?\s+Next\s+Team|'s?\s+next\s+destination)/i);
  return m ? m[1].trim() : marketName;
}

/** Categorize a list of related futures into display groups. */
function categorizeFutures(futures: RelatedFuture[], homeTeam: string = "", awayTeam: string = "") {
  const active = futures.filter((f) => {
    if (!isRelevantGameProp(f, homeTeam, awayTeam)) return false;
    return true;
  });
  return {
    championship: active.filter((f) => {
      if (f.display_category === "playoff_path") return true;
      // Also pull division/playoff items from season_stat
      if (f.display_category === "season_stat") {
        const name = (f.clean_label || f.market_name).toLowerCase();
        if (/division|playoff|play-?in|#1 seed|best record/i.test(name)) return true;
      }
      return false;
    }),
    conference: active.filter((f) => {
      if (f.display_category !== "conference") return false;
      // Exclude matchup items — they get their own section
      if (f.merge_group && /_matchup$/.test(f.merge_group)) return false;
      return true;
    }),
    matchups: active.filter((f) => {
      if (f.display_category !== "conference") return false;
      return !!(f.merge_group && /_matchup$/.test(f.merge_group));
    }),
    awards: active.filter((f) => f.display_category === "award"),
    seasonStats: active.filter((f) => {
      if (f.display_category === "season_stat") {
        // Pull division/playoff/seed items into playoff path instead
        const name = (f.clean_label || f.market_name).toLowerCase();
        if (/division|playoff|play[- ]?in|#1\s+seed|best\s+record|worst\s+record/i.test(name)) return false;
        return true;
      }
      return false;
    }),
    series: active.filter((f) => f.display_category === "series"),
    trades: active.filter((f) => f.display_category === "trade"),
    novelty: active.filter((f) => f.display_category === "novelty"),
    games: active.filter((f) => f.display_category === "other"),
    statProps: active.filter((f) => f.display_category === "game_prop"),
  };
}

/**
 * Related Futures — "Bigger Picture" section on event detail page.
 * V5 layout: cross-team sections instead of per-team columns.
 */
export default function RelatedFutures({
  compact = false,
  eventId,
  homeTeam,
  awayTeam,
  homeTeamColor,
  awayTeamColor,
  homeTeamLogo,
  awayTeamLogo,
  sportKey,
  homeStandings,
  awayStandings,
  homeRecord,
  awayRecord,
  hasGameMarkets = false,
  gameMarketsPending = false,
  drawnGameMarketIds,
  teamProgression,
  eventStatus,
}: RelatedFuturesProps) {
  const { data, error, isLoading } = useSWR<RelatedFuturesResponse>(
    ["related-futures", eventId],
    () => fetchRelatedFutures(eventId),
    {
      revalidateOnFocus: false,
      dedupingInterval: 300000,
    }
  );

  // If related-futures API fails but we have grid progression or standings,
  // still render those sections. Otherwise bail.
  const hasGridProgression = !!(teamProgression?.home_team || teamProgression?.away_team);
  const hasStandingsData = !!(homeStandings || awayStandings);
  const hasFallback = hasGridProgression || hasStandingsData;
  if (isLoading) return null;
  if ((error || !data) && !hasFallback) return null;
  // When API failed but we have fallback data, use an empty response
  // to prevent null reference errors downstream
  const safeData = data ?? {
    event_id: eventId,
    home_team: homeTeam,
    away_team: awayTeam,
    home_team_futures: [],
    away_team_futures: [],
    series_markets: [],
    total_count: 0,
    summary: null,
    event_status: eventStatus,
    box_score: null,
  };

  const home_team_futures = safeData.home_team_futures;
  const away_team_futures = safeData.away_team_futures;
  const event_status_from_futures = safeData.event_status;
  const isFinished = (event_status_from_futures ?? eventStatus) === "completed" || (event_status_from_futures ?? eventStatus) === "closed";
  const isLive = (event_status_from_futures ?? eventStatus) === "live";
  // #14703: once the game is over the server sends resolved markets here too.
  const rowsOpen = !isFinished;
  const boxScore = safeData.box_score ?? null;

  const hColor = homeTeamColor || DEFAULT_COLOR;
  const aColor = awayTeamColor || DEFAULT_COLOR;
  // UX-1065 (#2936): the Bigger Picture section on the reported event page.
  // This is the derivation that printed "Town" against "Liverpool".
  // #5634 — and "Lake" for Real Salt Lake: the sport keeps a club whole.
  const { home: homeShort, away: awayShort } = teamShortNames(
    { name: homeTeam },
    { name: awayTeam },
    sportKey,
  );

  // Categorize futures for each team (pass team names for mismatch filtering)
  const homeCats = categorizeFutures(home_team_futures, homeTeam, awayTeam);
  const awayCats = categorizeFutures(away_team_futures, homeTeam, awayTeam);
  // #8596: a game prop Additional Markets already prints is not printed again
  // under "Season context". Filtered here, before every count and render reads it.
  homeCats.statProps = withoutGamePropsDrawnAbove(homeCats.statProps, drawnGameMarketIds);
  awayCats.statProps = withoutGamePropsDrawnAbove(awayCats.statProps, drawnGameMarketIds);

  // Find championship futures for title comparison
  const CHAMP_RE = /\bchampionship\b|\bwin\s+(the\s+)?title\b|\btitle\s+winner\b|\bwin\s+it\s+all\b/i;
  function findBestChampionship(futures: RelatedFuture[]): RelatedFuture | undefined {
    const tier1 = futures.filter((f) => effectiveTier(f) === 1);
    const byMerge = tier1.find((f) =>
      f.merge_group === "nba_champion" || f.merge_group === "nfl_champion" ||
      f.merge_group === "mlb_champion" || f.merge_group === "nhl_champion"
    );
    if (byMerge) return byMerge;
    return tier1.find((f) => CHAMP_RE.test(f.market_name)) || tier1[0];
  }
  const homeChamp = findBestChampionship(home_team_futures);
  const awayChamp = findBestChampionship(away_team_futures);
  const showTitleComparison = !!(homeChamp && awayChamp);

  // Awards, per side — #3117.
  //
  // These two lists were built exactly like this, then concatenated into one
  // `mergedAwards`, and then split back apart by `teamColor` at the point of
  // render. The round trip could only ever return what went in, EXCEPT when
  // the two colours are equal: then both filters match every row and each
  // crest draws the other team's nominees as well as its own.
  //
  // That is not hypothetical and it is the shape Alex filed. `/events/15304746`
  // serves `#002a5c` as the primary colour of BOTH the Seattle Seahawks and the
  // Dallas Cowboys, so on 2026-09-18 that page still printed one identical
  // six-row list under each crest — Dak Prescott and CeeDee Lamb as Seahawks,
  // Sam Darnold as a Cowboy. Of 16 sampled pages that draw both award cards,
  // 1 collapses; over all 1,305 future events 586 (45%) have `hColor ===
  // aColor`, 577 of them because BOTH teams' colours are null and fall to
  // DEFAULT_COLOR together — most of those simply draw no awards.
  //
  // The payload already arrives partitioned by side, which is an identity the
  // renderer cannot get wrong. A colour is a paint value two teams may share;
  // it was never an identity. Keep the sides apart and sort within each.
  const byProbabilityDesc = (
    a: { future: RelatedFuture },
    b: { future: RelatedFuture },
  ) => (b.future.probability || 0) - (a.future.probability || 0);
  // #10188: each card's own club tag, so a venue's "(LAD)" namesake marker
  // folds on the Dodgers card and nowhere else.
  const homeClubTag = safeData.league_context?.home_team?.short_name;
  const awayClubTag = safeData.league_context?.away_team?.short_name;
  const homeAwards = deduplicateAwards(homeCats.awards, homeClubTag)
    .map((a) => ({ ...a, teamColor: hColor, teamLabel: homeShort }))
    .sort(byProbabilityDesc);
  const awayAwards = deduplicateAwards(awayCats.awards, awayClubTag)
    .map((a) => ({ ...a, teamColor: aColor, teamLabel: awayShort }))
    .sort(byProbabilityDesc);

  // `mergedNovelty` was DELETED here. It merged and sorted the novelty rows for
  // `NoveltyScroll`, which — like `MatchupGrid` — is declared in this file and
  // never called, so its only remaining reader was the section count it
  // inflated. `homeCats.novelty` is left computed, the way `matchups` is:
  // rebuild the aggregate in the same commit that mounts the component.

  // Playoff path: prefer LeagueContextService data (merged multi-source, volume-weighted)
  // over raw ILIKE-matched futures entries
  const leagueCtx = safeData.league_context;
  // #7206: a path row plus the GRID COLUMN it came from, where there is one.
  //
  // `ctxToFutures` used to throw `col.key` away and keep only `col.label`, so
  // `Relegated` reached `AdvancementPath` indistinguishable from `Top 4` — a
  // rung down the table wearing the same shape as a rung up it. That is why the
  // block could be headed CHAMPIONSHIP PATH over an 78.5% chance of going down.
  // The key travels beside the row rather than inside it: `RelatedFuture` is the
  // API's own type and these rows are synthetic, so widening the contract to
  // carry a field the backend never sends would be the wrong place to put it.
  type PathSource = { future: RelatedFuture; columnKey?: string };
  let homePlayoff: PathSource[];
  let awayPlayoff: PathSource[];

  if (leagueCtx && (leagueCtx.home_team || leagueCtx.away_team)) {
    // Convert league context cells to RelatedFuture entries for PlayoffPathPair
    const ctxToFutures = (
      teamCtx: { cells: Record<string, number>; changes_24h: Record<string, number>; conference?: string | null; sources_available?: string[] } | undefined,
      columns: { key: string; label: string }[],
    ): PathSource[] => {
      if (!teamCtx) return [];
      const sourceCount = teamCtx.sources_available?.length ?? 1;
      return columns
        .filter((col) => teamCtx.cells[col.key] != null)
        .map((col, i) => {
          // #9785: `AL / NL Champ` is the grid's header for both pennants; on
          // one team's card it narrows to that team's own league.
          const label = teamScopedColumnLabel(col.label, teamCtx.conference);
          return {
          columnKey: col.key,
          future: {
          market_id: 0,
          market_name: label,
          clean_label: label,
          display_category: "playoff_path",
          merge_group: null,
          playoff_stage: label,
          playoff_stage_type: "progression",
          stage_order: i + 1,
          market_tier: i === columns.length - 1 ? 1 : 4 - i,
          category: "championship",
          source: "merged",
          outcome_id: 0,
          outcome_name: label,
          probability: teamCtx.cells[col.key],
          american_odds: null,
          probability_change_24h: teamCtx.changes_24h[col.key] ?? null,
          opening_probability: null,
          rank: null,
          relevance_score: 100,
          relevance_reason: "league_context",
          last_updated: null,
          next_update_expected: "",
          resolution_date: null,
          bookmaker_count: sourceCount,
          all_sources: teamCtx.sources_available,
          },
          };
        });
    };
    homePlayoff = ctxToFutures(leagueCtx.home_team, leagueCtx.columns);
    awayPlayoff = ctxToFutures(leagueCtx.away_team, leagueCtx.columns);
  } else {
    // Fallback: use raw ILIKE-matched futures.
    //
    // These rows carry NO structured column key — they are whatever the ILIKE
    // matched, labelled by market name — so they reach `AdvancementPath` with
    // `columnKey` absent and the heading is left alone. That is deliberate: the
    // only way to call one of these a relegation rung would be to pattern-match
    // its name, which is the classifier this fix exists to avoid. #7206's
    // residual is written on the issue.
    const bare = (f: RelatedFuture): PathSource => ({ future: f });
    homePlayoff = [...homeCats.championship, ...homeCats.conference].map(bare);
    awayPlayoff = [...awayCats.championship, ...awayCats.conference].map(bare);
  }

  // Section counts — suppress stat props when game-markets components already show them.
  //
  // #3775: these count the rows that will DRAW, not the rows in the payload.
  // `StatPropsSection` and `GameMarketsGrid` each drop resolved/illiquid rows
  // (and games drops played games, cross-sport leaks and opponent duplicates),
  // so counting the raw arrays let the gate below pass on a page where every
  // body then returned null — the "Bigger Picture" header and its
  // "N related futures" caption over zero cards that Alex reported.
  const visibleHomeStatProps = visibleStatProps(homeCats.statProps);
  const visibleAwayStatProps = visibleStatProps(awayCats.statProps);
  const visibleHomeGames = visibleGameMarkets(homeCats.games, homeTeam);
  const visibleAwayGames = visibleGameMarkets(awayCats.games, awayTeam);

  const effectiveStatProps = hasGameMarkets
    ? 0
    : visibleHomeStatProps.length + visibleAwayStatProps.length;
  const gameMarketCount =
    effectiveStatProps +
    visibleHomeGames.length + visibleAwayGames.length;
  // #14022: "results" only when every drawn row is graded, never over an open price.
  const headingHasBoxScore = !!boxScore && (!isFinished ||
    [...visibleHomeStatProps, ...visibleAwayStatProps].every((f) => hasBoxScoreResult(f, boxScore)));
  // Series markets come as a dedicated top-level array from the API.
  // Fall back to the old home/away filter for backward compatibility.
  //
  // #9962 — A SERIES MARKET WITH NOTHING TO SAY ON ANY LEG IS NOT DRAWN. Since #9934 withholds
  // a Polymarket price its own book rules out, /events/15321782 (2026-09-30 23:20Z) drew a whole
  // card of `Phillies --- / Braves ---`. A leg with a price or a result keeps its card; when no
  // served market survives, the SERIES card is absent (notice 34) — and the legacy list is NOT
  // consulted, because it exists for payloads that carry no `series_markets` at all.
  const rawServedSeries = safeData.series_markets ?? [];
  const contextMarkets = safeData.series_context?.markets ?? [];
  const contextByMarketId = new Map(contextMarkets.map((m) => [m.market_id, m]));
  const servedSeries =
    rawServedSeries.length > 0
      ? rawServedSeries.map((sm) => contextByMarketId.get(sm.market_id) ?? sm)
      : contextMarkets;
  const seriesMarkets = servedSeries.filter((sm) =>
    sm.outcomes.some((o) => o.probability != null || isSettledOutcome(o)),
  );
  const legacySeries = servedSeries.length > 0 ? [] : [...homeCats.series, ...awayCats.series]
    .filter((f, i, arr) => arr.findIndex((x) => x.market_id === f.market_id && x.outcome_id === f.outcome_id) === i)
    .sort((a, b) => (b.probability || 0) - (a.probability || 0));
  const hasSeriesData = seriesMarkets.length > 0 || legacySeries.length > 0;

  // Build per-team championship path data for the new layout
  const buildPathEntries = (sources: PathSource[]) => {
    return sources.map(({ future: f, columnKey }) => {
      // #7687 — A PRICE IS NOT A CLINCH, AND THIS THRESHOLD COULD ONLY EVER
      // FIRE ON A RUNG THAT IS NOT ONE.
      //
      // This read `f.probability != null && f.probability >= 0.995`, and
      // `AdvancementPath` prints that flag as **✓ clinched** in accent-live
      // with the bar forced to full width. `TournamentExtensions`, the other
      // caller of the same component, already refuses to derive it this way and
      // states the assumption underneath the league path's version:
      //
      //     "The league path calls a stage clinched at >= 0.995 because a
      //      season's playoff market really does settle to 1.0 once the maths
      //      is done."
      //
      // Production falsifies exactly that sentence. A resolved rung does not
      // settle to 1.0 — it is DROPPED. Measured 2026-09-21, `/api/events/{id}/
      // related-futures` against `/api/playoffs/mlb` in the same minutes:
      //
      //   The Dodgers HAVE clinched; the grid serves make_playoffs and division
      //   as `state: "won"`. Their `league_context.cells` omits both keys
      //   entirely — `{pennant, championship}` is the whole object — so their
      //   page prints no ✓ clinched anywhere.
      //
      //   Boston have NOT clinched; the grid serves their make_playoffs cell as
      //   `state: "live"`. It is present, at 0.9972, so the threshold fired and
      //   their page printed **Make Playoffs ✓ clinched** — the site asserting a
      //   berth one click away from its own grid saying the race was live.
      //
      // So the payload's convention is that a settled rung is ABSENT, which
      // makes a present rung unresolved by construction: the only rows this
      // test can ever reach are the ones it must never fire on. It is not a
      // threshold that needs raising, it is a claim this payload cannot carry,
      // and the cells hold no state to source it from. False, for the same
      // reason and in the same words as the sibling caller, until something
      // authoritative — the grid's own `state` — is served here.
      const resolved = false;
      return {
        label: f.clean_label || f.market_name,
        // #8203: the wire's `null` travels, it is not spent here. `|| 0` turned
        // "nobody quoted this" into "quoted at nought", and on a *World Series
        // Champion* rung that reads as "this club cannot win" — a claim no
        // market made about the 2026 A's or Angels, both served `probability:
        // null` with a stale `opening_probability: 0.005`. Note it was never the
        // league-context path that could do this: `ctxToFutures` above already
        // drops a cell that is null, so only the raw-futures fallback — the
        // branch that takes rows exactly as the API sends them — carried it.
        // `AdvancementPath` decides what an absent price looks like.
        prob: f.probability ?? null,
        change: f.probability_change_24h ?? null,
        resolved,
        // #7206: WHAT this rung is, not what it is called. `AdvancementPath`
        // reads it to decide whether the block may call itself a championship
        // path. Undefined on the fallback rows above, by design.
        columnKey,
        // #1986: a row merged from two sources must report TWO, not the winner
        // row's own bookmaker_count. source_count is set by the backend blend
        // pass; fall back to the previous derivation when it is absent.
        sources: f.source_count ?? f.bookmaker_count ?? (f.all_sources?.length ?? 1),
      };
    });
  };
  const homePathEntries = buildPathEntries(homePlayoff);
  const awayPathEntries = buildPathEntries(awayPlayoff);

  // #3775 again, one level down. The old `seasonCount` was a SUM over both
  // teams gating a grid of TWO cards, so a game whose season context all
  // belongs to one side still drew the other side's card: a crest, a name and
  // an empty record line over nothing. Measured 2026-09-14 on 27 sampled
  // events whose section opens — 4 drew such a card, in both directions
  // (Porto–Partizan, Toulouse–Montpellier away; Örebro SK, Dundalk home).
  //
  // A card's whole body is AdvancementPath + PLAYER AWARDS, and its header
  // says something only when standings give it a record — so that is the
  // predicate, per side. Notice 34 forbids explaining the emptiness in prose,
  // so the card is not drawn at all rather than captioned.
  const homeCardDraws =
    homePathEntries.length > 0 || homeAwards.length > 0 || !!homeStandings;
  const awayCardDraws =
    awayPathEntries.length > 0 || awayAwards.length > 0 || !!awayStandings;

  // The section gate is now the OR of the blocks that actually render, not a
  // count of payload rows. `seasonCount` carried four terms no renderer reads:
  // `seasonStats` (filtered, counted, passed to nothing), `mergedNovelty`
  // (`NoveltyScroll` is declared in this file and never called — the
  // `MatchupGrid` case the note above already caught), the standings term it
  // bolted on, and `hasGridProgression`, whose only renderer was deleted in
  // UX-P152. That commit's note says `hasGridProgression` "is a real gate on
  // other sections"; grep says it gated exactly this return and the team-card
  // grid, and team-progression data can put no row in those cards. Each term
  // could open "Bigger Picture" over a header and a footer with nothing
  // between — the exact thing Alex reported. Restore any of them in the same
  // commit that renders it.
  const drawsGameMarkets = !hasGameMarkets && gameMarketCount > 0;
  const drawsSeries = seriesMarkets.length > 0 || legacySeries.length > 0;
  const drawsTeamCards = homeCardDraws || awayCardDraws;
  // Keep the complete served season collection reachable, including categories
  // with no bespoke visualization. Identity dedup removes only the same leg
  // appearing under both teams; semantic blending remains the server's job.
  const seasonRows = Array.from(new Map([
    ...safeData.home_team_futures, ...safeData.away_team_futures,
  ].filter(f => f.display_category !== "game_prop" && f.display_category !== "other")
    .map(f => [`${f.market_id}-${f.outcome_id}`, f] as const)).values());
  const categoryNames: Record<string, string> = {
    playoff_path: "Season outcomes", conference: "Conference", season_stat: "Season totals",
    award: "Awards", series: "Series", trade: "Next team", novelty: "Other",
  };
  const drawsTrades = homeCats.trades.length > 0 || awayCats.trades.length > 0;

  if (!drawsGameMarkets && !drawsSeries && !drawsTeamCards && !drawsTrades && !(compact && seasonRows.length)) return null;

  // #3801: the payload's row count rides a data-attribute, never the page —
  // it counted every raw row (1350 under two team cards on a Chiefs–Dolphins
  // page), and a coverage count is not reader prose (notice 34).
  return (
    <OpenRowsContext.Provider value={rowsOpen}>
    <div data-related-futures-total={safeData.total_count}>
      <div className="flex items-end justify-between mb-4">
        <div>
          <h3 className="text-lg font-semibold tracking-tight">Bigger Picture</h3>
          <p className="text-sm text-text-secondary mt-0.5">Season context</p>
        </div>
        {/* #8346: no "cross-source aggregated" caption here — pipeline
            vocabulary a reader gets nothing from (notice 34). */}
      </div>

      {/* Game Markets section — only show when PlayerPropsDashboard + SpecialEventMarkets
          are NOT already handling this above. Those components render from the game-markets
          API; this section renders from related-futures. Showing both is redundant. */}
      {!hasGameMarkets && gameMarketCount > 0 && (
        <>
          {/* #3775: gated on the DRAWING rows, so this spaced wrapper cannot
              render around two sections that both return null. */}
          {/* #14022: until game markets answer, these rows may be about to be replaced
              by the full props section above, so say so instead of drawing them. */}
          {(visibleHomeStatProps.length > 0 || visibleAwayStatProps.length > 0) && (gameMarketsPending ? (
            <p role="status" className="text-sm text-text-secondary mb-3">Loading game props…</p>
          ) : (
            <div className="space-y-4 mb-3">
              {/* #3417: ONE eyebrow for the pair. It sits on the same gate as the
                  wrapper, which is the #3775 gate — computed from the DRAWING
                  rows — so it still cannot head an empty section. */}
              <div className="flex items-center gap-1.5">
                <span className="text-[10px]">📊</span>
                <span className="text-[11px] font-medium text-text-muted uppercase tracking-wider">
                  {gamePropsHeading({ isFinished, isLive, hasBoxScore: headingHasBoxScore })}
                </span>
              </div>
              {visibleHomeStatProps.length > 0 && (
                <StatPropsSection
                  futures={homeCats.statProps}
                  teamColor={hColor}
                  sportKey={sportKey}
                  isFinished={isFinished}
                  isLive={isLive}
                  boxScore={boxScore}
                />
              )}
              {visibleAwayStatProps.length > 0 && (
                <StatPropsSection
                  futures={awayCats.statProps}
                  teamColor={aColor}
                  sportKey={sportKey}
                  isFinished={isFinished}
                  isLive={isLive}
                  boxScore={boxScore}
                />
              )}
            </div>
          ))}

          <GameMarketsPair
            homeFutures={homeCats.games}
            awayFutures={awayCats.games}
            homeTeam={homeTeam}
            awayTeam={awayTeam}
            homeColor={hColor}
            awayColor={aColor}
          />
        </>
      )}

      {/* === Series Context === */}
      {seriesMarkets.length > 0 ? (
        <div className="mb-4 bg-surface-card border border-surface-border rounded-xl shadow-sm p-4">
          <div className="flex items-center justify-between gap-2 mb-3">
            <div className="flex items-center gap-2 min-w-0">
              <div className="text-[10px] font-semibold uppercase tracking-wide text-text-muted">SERIES</div>
              {safeData.series_context?.series_score_summary && (
                <span className="text-xs text-text-secondary truncate">
                  {safeData.series_context.series_score_summary}
                </span>
              )}
            </div>
            {safeData.series_context?.series_hub_href && (
              <Link
                href={safeData.series_context.series_hub_href}
                className="text-xs font-medium text-accent-brand hover:underline shrink-0"
              >
                Series hub →
              </Link>
            )}
          </div>
          <div className="space-y-4">
            {seriesMarkets.map((sm) => (
              <div
                key={sm.market_id}
                data-series-family={sm.series_family}
                data-distribution-kind={sm.distribution_kind}
              >
                <div className="text-xs text-text-secondary mb-1.5 truncate">{sm.market_name}</div>
                {sm.distribution_kind === "independent_binary" && sm.sum_note && (
                  <div className="text-[11px] text-text-muted mb-1">{sm.sum_note}</div>
                )}
                <div className="space-y-1">
                  {sm.outcomes.map((o) => {
                    // Resolve "Yes"/"No" for series winner markets
                    let displayName = o.name;
                    if (displayName === "Yes" && sm.market_name) {
                      const vsMatch = sm.market_name.match(/[-–—]\s*(.+?)\s+vs\.?\s+(.+?)(?:\s*$|\s*[?])/i);
                      if (vsMatch) displayName = `${vsMatch[1].trim()} win series`;
                    } else if (displayName === "No" && sm.market_name) {
                      const vsMatch = sm.market_name.match(/[-–—]\s*(.+?)\s+vs\.?\s+(.+?)(?:\s*$|\s*[?])/i);
                      if (vsMatch) displayName = `${vsMatch[2].trim()} win series`;
                    }
                    const hasGameStartBaseline =
                      o.baseline_kind === "game_start" &&
                      o.movement_since_baseline != null &&
                      Math.abs(o.movement_since_baseline) >= 0.005;
                    return (
                      <div key={o.outcome_id} className="flex items-center justify-between py-1">
                        <div className="text-sm text-text-primary truncate flex-1 min-w-0">{displayName}</div>
                        <div className="flex items-center gap-2 shrink-0 ml-3">
                          {/* #9919: a leg already answered ("BOS wins 2-0" once NYY
                              took Game 1) is a result, in the one settled vocabulary.
                              #10762: only a GRADE prints a verdict. A resolved Polymarket
                              market can serve its legs `settled` with `is_winner: null`
                              (nobody graded them yet), and reading null as Lost put
                              "Brewers Lost" under Kalshi's "Milwaukee Won". Ungraded ⇒
                              the space stays empty (notice 34), never a guessed result. */}
                          {isSettledOutcome(o) ? (
                            o.is_winner == null ? null : <SettledMark won={o.is_winner} />
                          ) : (
                            <>
                              {hasGameStartBaseline ? (
                                <span
                                  data-baseline-kind="game_start"
                                  className={`text-xs font-mono tabular-nums ${
                                    (o.movement_since_baseline ?? 0) > 0
                                      ? "text-accent-brand"
                                      : "text-accent-danger"
                                  }`}
                                >
                                  {(o.movement_since_baseline ?? 0) > 0 ? "↑" : "↓"}{" "}
                                  {Math.round(Math.abs(o.movement_since_baseline ?? 0) * 100)}%{" "}
                                  <span className="font-sans text-[10px] text-text-muted">
                                    {o.baseline_label ?? "since game start"}
                                  </span>
                                </span>
                              ) : (
                                o.probability_change_24h != null && Math.abs(o.probability_change_24h) >= 0.005 && (
                                  <span className={`text-xs font-mono tabular-nums ${o.probability_change_24h > 0 ? "text-accent-brand" : "text-accent-danger"}`}>
                                    {o.probability_change_24h > 0 ? "↑" : "↓"} {Math.round(Math.abs(o.probability_change_24h) * 100)}%
                                  </span>
                                )
                              )}
                              {/* #10005: an unpriced, unanswered leg leaves its space empty
                                  (notice 34) — `---` beside a Lost read as three broken rows on
                                  CHC@SD. A price goes through the shared formatter, so 0.995 on an
                                  open series reads `>99%`, never `100%`. */}
                              {o.probability != null && (
                                <span className="font-mono tabular-nums text-sm font-bold">
                                  {formatProbabilityPercent(o.probability, { open: !o.settled })}
                                </span>
                              )}
                            </>
                          )}
                        </div>
                      </div>
                    );
                  })}
                </div>
                <div className="mt-1 text-[10px] text-text-muted text-right">{sm.source || "kalshi"}</div>
              </div>
            ))}
          </div>
        </div>
      ) : legacySeries.length > 0 ? (
        <div className="mb-4 bg-surface-card border border-surface-border rounded-xl shadow-sm p-4">
          <div className="text-[10px] font-semibold uppercase tracking-wide text-text-muted mb-3">SERIES</div>
          <div className="space-y-2">
            {legacySeries.map((f) => {
              const label = f.clean_label || f.market_name;
              const prob = f.probability;
              const change = f.probability_change_24h;
              let displayName = f.outcome_name;
              if (displayName === "Yes" && f.market_name) {
                const vsMatch = f.market_name.match(/[-–—]\s*(.+?)\s+vs\.?\s+(.+?)(?:\s*$|\s*[?])/i);
                if (vsMatch) displayName = `${vsMatch[1].trim()} win series`;
              } else if (displayName === "No" && f.market_name) {
                const vsMatch = f.market_name.match(/[-–—]\s*(.+?)\s+vs\.?\s+(.+?)(?:\s*$|\s*[?])/i);
                if (vsMatch) displayName = `${vsMatch[2].trim()} win series`;
              }
              return (
                <div key={`${f.market_id}-${f.outcome_id}`} className="flex items-center justify-between py-1.5">
                  <div className="flex-1 min-w-0">
                    <div className="text-sm text-text-primary truncate">{displayName}</div>
                    <div className="text-[11px] text-text-muted truncate">{label}</div>
                  </div>
                  <div className="flex items-center gap-2 shrink-0 ml-3">
                    {change != null && Math.abs(change) >= 0.005 && (
                      <span className={`text-xs font-mono tabular-nums ${change > 0 ? "text-accent-brand" : "text-accent-danger"}`}>
                        {change > 0 ? "↑" : "↓"} {(Math.abs(change) * 100).toFixed(1)}%
                      </span>
                    )}
                    {/* #10005: same rule as the served block above. */}
                    {prob != null && (
                      <span className="font-mono tabular-nums text-sm font-bold">
                        {formatProbabilityPercent(prob, { open: rowsOpen })}
                      </span>
                    )}
                  </div>
                </div>
              );
            })}
          </div>
          <div className="mt-2 text-[10px] text-text-muted text-right">
            {legacySeries[0]?.source || "kalshi"}
          </div>
        </div>
      ) : null}

      {compact && <SeasonComparison home={homePathEntries} away={awayPathEntries} homeName={homeShort} awayName={awayShort} />}

      {/* === Two-Column Team Cards === */}
      {drawsTeamCards && (
        <div className={compact ? "grid grid-cols-1 gap-4" : "grid grid-cols-1 md:grid-cols-2 gap-4"}>
          {/* Home Team Card */}
          {homeCardDraws && (!compact || homeAwards.length > 0 || !!homeStandings) && (() => {
            const standings = homeStandings;
            const record = teamCardRecord(homeRecord, standings);
            const seed = standingsSeed(standings);
            return (
              <div className="bg-surface-card border border-surface-border rounded-xl shadow-sm p-5" data-testid="home-team-card">
                <div className="flex items-center gap-3 mb-4">
                  {homeTeamLogo ? (
                    <img src={homeTeamLogo} alt={homeTeam} className="w-11 h-11 object-contain shrink-0" />
                  ) : (
                    <div className="w-11 h-11 rounded-lg grid place-items-center font-mono font-bold text-white shrink-0" style={{ background: hColor }}>
                      {homeShort.slice(0, 3).toUpperCase()}
                    </div>
                  )}
                  <div>
                    <div className="font-semibold text-lg leading-tight">{homeShort}</div>
                    <div className="text-xs text-text-muted font-mono tabular-nums">
                      {record}{seed ? ` · ${seed}` : ""}
                    </div>
                  </div>
                </div>

                {/* UX-P152: was an inline copy, here and on the other card.
                    One component now — see components/event/AdvancementPath. */}
                {!compact && <AdvancementPath stages={homePathEntries} testId="home-championship-path" />}

                {homeAwards.length > 0 && (() => {
                  // #8360: one row per person, however the venues spell them.
                  const sorted = groupAwardsByPlayer(
                    homeAwards.map(({ future: f }) => ({
                      name: f.outcome_name,
                      label: shortAwardLabel(f.market_name, f.clean_label),
                      prob: f.probability || 0,
                    })),
                    homeClubTag,
                  );
                  return (
                    <div className="mt-4">
                      <div className="text-[10px] font-semibold uppercase tracking-wide text-text-muted mb-2">PLAYER AWARDS</div>
                      <PlayerAwardsList rows={sorted} color={hColor} />
                    </div>
                  );
                })()}
              </div>
            );
          })()}

          {/* Away Team Card */}
          {awayCardDraws && (!compact || awayAwards.length > 0 || !!awayStandings) && (() => {
            const standings = awayStandings;
            const record = teamCardRecord(awayRecord, standings);
            const seed = standingsSeed(standings);
            return (
              <div className="bg-surface-card border border-surface-border rounded-xl shadow-sm p-5" data-testid="away-team-card">
                <div className="flex items-center gap-3 mb-4">
                  {awayTeamLogo ? (
                    <img src={awayTeamLogo} alt={awayTeam} className="w-11 h-11 object-contain shrink-0" />
                  ) : (
                    <div className="w-11 h-11 rounded-lg grid place-items-center font-mono font-bold text-white shrink-0" style={{ background: aColor }}>
                      {awayShort.slice(0, 3).toUpperCase()}
                    </div>
                  )}
                  <div>
                    <div className="font-semibold text-lg leading-tight">{awayShort}</div>
                    <div className="text-xs text-text-muted font-mono tabular-nums">
                      {record}{seed ? ` · ${seed}` : ""}
                    </div>
                  </div>
                </div>

                {/* UX-P152: was an inline copy, here and on the other card.
                    One component now — see components/event/AdvancementPath. */}
                {!compact && <AdvancementPath stages={awayPathEntries} testId="away-championship-path" />}

                {awayAwards.length > 0 && (() => {
                  // #8360: one row per person, however the venues spell them.
                  const sorted = groupAwardsByPlayer(
                    awayAwards.map(({ future: f }) => ({
                      name: f.outcome_name,
                      label: shortAwardLabel(f.market_name, f.clean_label),
                      prob: f.probability || 0,
                    })),
                    awayClubTag,
                  );
                  return (
                    <div className="mt-4">
                      <div className="text-[10px] font-semibold uppercase tracking-wide text-text-muted mb-2">PLAYER AWARDS</div>
                      <PlayerAwardsList rows={sorted} color={aColor} />
                    </div>
                  );
                })()}
              </div>
            );
          })()}
        </div>
      )}

      {/* Trade Watch — below team cards, only for rich-data events */}
      {(homeCats.trades.length > 0 || awayCats.trades.length > 0) && (
        <div className="mt-4">
          <div className="mb-2">
            <span className="text-[11px] font-bold uppercase tracking-wider text-text-muted">
              Trade Watch
            </span>
          </div>
          <TradeWatchPair
            homeTrades={homeCats.trades}
            awayTrades={awayCats.trades}
            homeTeam={homeTeam}
            awayTeam={awayTeam}
            homeColor={hColor}
            awayColor={aColor}
          />
        </div>
      )}
      {compact && seasonRows.length > 0 && <details className="mt-4 rounded-xl border border-surface-border bg-surface-card p-4">
        <summary className="cursor-pointer min-h-11 text-sm font-semibold">Browse related markets</summary>
        <MarketBrowser label="Related markets" items={[...seasonRows].sort((a, b) => Number(!a.display_category) - Number(!b.display_category)).map(future => ({
          key: `${future.market_id}-${future.outcome_id}`,
          group: categoryNames[future.display_category ?? ""] ?? "Other",
          search: `${future.market_name} ${future.clean_label ?? ""} ${future.outcome_name}`,
          content: <Link href={`/futures/${future.market_id}`} className="grid grid-cols-[minmax(0,1fr)_auto] items-center gap-4 py-3 border-b border-surface-border hover:bg-surface-elevated rounded-lg px-2">
            <div className="min-w-0"><div className="text-sm font-medium">{future.clean_label || future.market_name}</div><div className="text-xs text-text-secondary">{future.outcome_name}</div></div>
            {future.display_category && future.probability != null && <div className="w-16 text-right"><strong className="text-sm font-mono tabular-nums">{formatProbabilityPercent(future.probability, { open: rowsOpen })}</strong><div aria-hidden="true" className="h-1 mt-1 bg-surface-elevated rounded-full overflow-hidden"><div className="h-full bg-accent-futures" style={{ width: `${future.probability * 100}%` }} /></div></div>}
          </Link>,
        }))} />
      </details>}
    </div>
    </OpenRowsContext.Provider>
  );
}
