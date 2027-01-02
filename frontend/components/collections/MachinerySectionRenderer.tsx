/* eslint-disable @next/next/no-img-element */
"use client";

import { useState } from "react";
import Link from "next/link";
import MachineryExplanation from "./MachineryExplanation";
import AwardCategoryPairedCard from "@/components/discover/forms/AwardCategoryPairedCard";
import EventCard183A, { buildUnifiedCardFromEvent } from "@/components/EventCard183A";
import {
  normalizeContainerHref,
  type CollectionMember,
  type MachineryOutcomeVisual,
  type MachinerySubjectArt,
  type MachineryVisualBlock,
} from "@/lib/collections";
import type { Event } from "@/lib/types";
import {
  describeMachineryOutcomeDisplay,
} from "@/lib/machineryOutcomeDisplay";
import { oneInNRows } from "@/lib/oneInN";
import { formatGroupedProbability } from "@/lib/probabilityDisplay";
import { renderedPercent } from "@/lib/renderedPercent";
import { withReaderZone } from "@/lib/readerClock";
import {
  admitDiscoverCollectionExplanation,
  mergeLiveItemsIntoExplanationRows,
  type FeedCollectionExplanation,
} from "@/lib/discover/collectionExplanation";

export function isMachinerySlice1Enabled(): boolean {
  return process.env.NEXT_PUBLIC_CONTAINER_MACHINERY_SLICE1 === "true";
}

export interface MachineryHistorySeriesPoint {
  t: string;
  pct: number;
}

export interface MachineryHistorySeries {
  outcome_id: number;
  name: string;
  current_pct: number;
  color: string;
  art?: MachinerySubjectArt;
  points: MachineryHistorySeriesPoint[];
}

export interface MachineryHistoryChartItem {
  market_id: number;
  title: string;
  href: string;
  scale_ordered?: boolean;
  start_iso: string;
  end_iso: string;
  y_min: number;
  y_max: number;
  series: MachineryHistorySeries[];
}

export interface MachineryCardContract {
  slug: string;
  form_id: string;
  /** The set's own look for its plain rows: "bars" unless it names another (#13551). */
  look?: string;
  kicker: string;
  title: string;
  subtitle: string;
  footer: string;
  scale_ordered?: boolean;
  section_count: number;
  item_count?: number | null;
  item_noun?: string | null;
  image_url?: string | null;
  image_alt?: string | null;
  destination_href: string;
  rows: Record<string, unknown>[];
  unpriced_outcomes?: Record<string, unknown>[];
  mini_chart?: MachineryHistoryChartItem | null;
  caption?: FeedCollectionExplanation | null;
  machinery_explanation?: unknown;
}

/**
 * #13234: Reader-facing CTA for opening a grouping set from its Discover card.
 * Avoids awkward "Open all 1 sections ›" when a set has a single section.
 */
export function machineryCardOpenLabel(
  card: Pick<MachineryCardContract, "section_count" | "item_count" | "item_noun">,
): string {
  if (card.section_count > 1) {
    return `Open all ${card.section_count} sections ›`;
  }
  const noun = typeof card.item_noun === "string" ? card.item_noun.trim() : "";
  if (typeof card.item_count === "number" && card.item_count > 1 && noun) {
    return `See all ${card.item_count} ${noun} ›`;
  }
  return "Open the full set ›";
}

const CHART_SERIES_FALLBACK_PALETTE = [
  "#0D9488",
  "#2563EB",
  "#D97706",
  "#7C3AED",
  "#DC2626",
  "#0891B2",
] as const;

export function resolveDistinctChartSeries(
  series: readonly MachineryHistorySeries[],
): MachineryHistorySeries[] {
  const used = new Set<string>();
  return series.map((s, idx) => {
    const raw = (s.color ?? "").trim();
    const norm = raw.toLowerCase();
    let chosen = raw;
    if (!chosen || used.has(norm)) {
      const nextUnused = CHART_SERIES_FALLBACK_PALETTE.find(
        (c) => !used.has(c.toLowerCase()),
      );
      chosen =
        nextUnused ??
        CHART_SERIES_FALLBACK_PALETTE[idx % CHART_SERIES_FALLBACK_PALETTE.length];
    }
    used.add(chosen.toLowerCase());
    return chosen === s.color ? s : { ...s, color: chosen };
  });
}

function initialsForSubject(label: string, provided?: string | null): string {
  const cleanProvided = (provided ?? "").trim();
  if (cleanProvided) return cleanProvided.slice(0, 3).toUpperCase();
  const tokens = label
    .replace(/[^A-Za-z0-9\s]+/g, " ")
    .trim()
    .split(/\s+/)
    .filter(Boolean);
  const nonYear = tokens.filter((t) => !/^(19|20)\d{2}$/.test(t));
  const picked = nonYear.length > 0 ? nonYear : tokens;
  if (picked.length === 0) return "?";
  if (picked.length === 1) return picked[0].slice(0, 2).toUpperCase();
  return `${picked[0][0] ?? ""}${picked[1][0] ?? ""}`.toUpperCase();
}

function SubjectAvatar({
  art,
  label,
  sizeClass = "h-9 w-9",
  poster = false,
  reserveSlotWhenMissing = false,
}: {
  art?: MachinerySubjectArt | null;
  label: string;
  sizeClass?: string;
  widthClass?: string;
  poster?: boolean;
  reserveSlotWhenMissing?: boolean;
}) {
  const url = art?.url;
  if (!url) {
    if (!reserveSlotWhenMissing) return null;
    const initials = initialsForSubject(label, art?.initials);
    return (
      <span
        aria-hidden="true"
        data-testid="machinery-avatar-initials"
        className={`inline-flex shrink-0 items-center justify-center rounded-full border border-surface-border bg-surface-elevated text-[10px] font-bold uppercase leading-none tracking-tight text-text-secondary select-none ${sizeClass}`}
      >
        {initials}
      </span>
    );
  }
  const kind = art?.kind ?? "person";
  const isLogo = kind === "team_logo";
  const shapeClass = poster ? "rounded-md" : "rounded-full";
  return (
    <span
      className={`inline-flex shrink-0 items-center justify-center overflow-hidden border border-surface-border bg-surface-elevated ${shapeClass} ${sizeClass}`}
    >
      <img
        src={url}
        alt={label}
        className={isLogo ? "h-4/5 w-4/5 object-contain" : "h-full w-full object-cover object-top"}
      />
    </span>
  );
}

function ShowAllButton({
  expanded,
  totalCount,
  visibleLimit,
  noun,
  onToggle,
}: {
  expanded: boolean;
  totalCount: number;
  visibleLimit: number;
  noun: string;
  onToggle: () => void;
}) {
  if (totalCount <= visibleLimit) return null;
  return (
    <button
      type="button"
      onClick={onToggle}
      data-testid="machinery-show-all-toggle"
      className="w-full rounded-lg border border-surface-border bg-surface-elevated/70 px-3 py-2 text-xs font-semibold text-accent-brand transition-colors hover:bg-surface-elevated"
    >
      {expanded
        ? `Show top ${visibleLimit}`
        : `Show all ${totalCount} ${noun} (+${totalCount - visibleLimit} more)`}
    </button>
  );
}

function formatShortKickoff(iso: string): string {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  return withReaderZone(d.toLocaleDateString("en-US", {
    weekday: "short",
    hour: "numeric",
    minute: "2-digit",
  }), d);
}

function formatShortSpanDate(iso: string): string {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  return d.toLocaleDateString("en-US", { month: "short", day: "numeric" });
}

function CoinFlipMatchupsBlock({
  items,
  limit = 3,
}: {
  items: Record<string, unknown>[];
  limit?: number;
}) {
  const [expanded, setExpanded] = useState(false);
  const shown = expanded ? items : items.slice(0, limit);
  const anyAwayArt = shown.some((r) =>
    Boolean((r.away_art as MachinerySubjectArt | undefined)?.url),
  );
  const anyHomeArt = shown.some((r) =>
    Boolean((r.home_art as MachinerySubjectArt | undefined)?.url),
  );
  return (
    <div className="space-y-2.5" data-machinery-form="coin_flip_matchups">
      <div className="grid grid-cols-1 gap-2.5">
        {shown.map((raw) => {
          const eid = Number(raw.event_id ?? 0);
          const awayShort = String(raw.away_short ?? raw.away_team ?? "");
          const homeShort = String(raw.home_short ?? raw.home_team ?? "");
          const awayPct = Number(raw.away_pct ?? 50);
          const homePct = Number(raw.home_pct ?? 50);
          const awayArt = raw.away_art as MachinerySubjectArt | undefined;
          const homeArt = raw.home_art as MachinerySubjectArt | undefined;
          const when = formatShortKickoff(String(raw.commence_time ?? ""));
          const showTossUpTag =
            raw.show_toss_up_tag !== false && raw.is_toss_up !== false;
          return (
            <Link
              key={eid}
              href={`/events/${eid}`}
              className="block rounded-card border border-surface-border bg-surface-card p-3 transition-colors hover:bg-surface-elevated"
            >
              <div className="mb-2 flex items-center justify-between text-xs text-text-muted">
                {showTossUpTag ? (
                  <span className="font-semibold uppercase tracking-wide text-accent-brand">
                    Toss-up
                  </span>
                ) : (
                  <span />
                )}
                <span>{when}</span>
              </div>
              <div className="flex items-center justify-between gap-2">
                <div className="flex min-w-0 items-center gap-2">
                  <SubjectAvatar
                    art={awayArt}
                    label={awayShort}
                    sizeClass="h-8 w-8"
                    widthClass="w-8 h-1"
                    reserveSlotWhenMissing={anyAwayArt}
                  />
                  <div className="min-w-0">
                    <div className="truncate text-sm font-semibold text-text-primary">{awayShort}</div>
                    <div className="text-xs font-bold tabular-nums text-text-secondary">{awayPct}%</div>
                  </div>
                </div>
                <span className="text-xs font-medium text-text-muted">at</span>
                <div className="flex min-w-0 items-center gap-2 text-right">
                  <div className="min-w-0">
                    <div className="truncate text-sm font-semibold text-text-primary">{homeShort}</div>
                    <div className="text-xs font-bold tabular-nums text-text-secondary">{homePct}%</div>
                  </div>
                  <SubjectAvatar
                    art={homeArt}
                    label={homeShort}
                    sizeClass="h-8 w-8"
                    widthClass="w-8 h-1"
                    reserveSlotWhenMissing={anyHomeArt}
                  />
                </div>
              </div>
              <div className="mt-2.5 flex h-2 w-full overflow-hidden rounded-full bg-surface-elevated">
                <div
                  className="h-full bg-accent-brand transition-all"
                  style={{
                    width: `${Math.max(8, Math.min(92, awayPct))}%`,
                    backgroundColor: awayArt?.accent_color || undefined,
                  }}
                />
                <div
                  className="h-full flex-1 bg-slate-400 transition-all"
                  style={{ backgroundColor: homeArt?.accent_color || undefined }}
                />
              </div>
            </Link>
          );
        })}
      </div>
      <ShowAllButton
        expanded={expanded}
        totalCount={items.length}
        visibleLimit={limit}
        noun="games"
        onToggle={() => setExpanded((v) => !v)}
      />
    </div>
  );
}

function MatchupSlateBlock({
  members,
  limit = 3,
}: {
  members: CollectionMember[];
  limit?: number;
}) {
  const [expanded, setExpanded] = useState(false);
  const eventMembers = members.filter((m) => m.type === "event");
  const shown = expanded ? eventMembers : eventMembers.slice(0, limit);
  return (
    <div className="space-y-2.5" data-machinery-form="matchup_slate">
      <div className="grid grid-cols-1 gap-3">
        {shown.map((m) => (
          <EventCard183A
            key={m.key}
            card={buildUnifiedCardFromEvent(m.item.data as unknown as Event)}
            surface="standard"
          />
        ))}
      </div>
      <ShowAllButton
        expanded={expanded}
        totalCount={eventMembers.length}
        visibleLimit={limit}
        noun="games"
        onToggle={() => setExpanded((v) => !v)}
      />
    </div>
  );
}

function DuelBarVisual({
  outcomes,
  compact = false,
}: {
  outcomes: readonly MachineryOutcomeVisual[];
  compact?: boolean;
}) {
  if (outcomes.length < 2) return null;
  const drawIdx =
    outcomes.length >= 3
      ? outcomes.findIndex((o) => /^(?:tie|draw)$/i.test(String(o.name ?? "").trim()))
      : -1;
  const nonDraw = drawIdx >= 0 ? outcomes.filter((_, i) => i !== drawIdx) : outcomes;
  if (nonDraw.length < 2) return null;
  const left = nonDraw[0];
  const right = nonDraw[1];
  const draw = drawIdx >= 0 ? outcomes[drawIdx] : undefined;
  const drawPct = draw ? Math.max(2, Math.min(40, draw.rendered_percent ?? 0)) : 0;
  const leftPct = draw
    ? Math.max(6, Math.min(92 - drawPct, left.rendered_percent ?? 0))
    : Math.max(6, Math.min(94, left.rendered_percent ?? 0));
  const anyDuelArt = Boolean(left.art?.url || right.art?.url);
  const avatarSize = compact ? "h-8 w-8" : "h-10 w-10";
  const pctClass = compact ? "text-base font-extrabold tabular-nums text-text-primary" : "text-xl font-extrabold tabular-nums text-text-primary";

  return (
    <>
      <div className="flex items-start justify-between gap-3">
        <div className="flex min-w-0 items-center gap-2.5">
          {anyDuelArt ? (
            <SubjectAvatar
              art={left.art}
              label={left.name}
              sizeClass={avatarSize}
              reserveSlotWhenMissing
            />
          ) : null}
          <div className="min-w-0">
            <div className="flex items-center gap-1.5 text-sm font-semibold text-text-primary">
              {!anyDuelArt && (
                <span
                  className="inline-block h-2.5 w-2.5 shrink-0 rounded-full bg-accent-brand"
                  style={{ backgroundColor: left.art?.accent_color || undefined }}
                />
              )}
              <span>{left.name}</span>
            </div>
            <div className={pctClass}>{formatGroupedProbability(left)}</div>
          </div>
        </div>
        <div className="flex min-w-0 items-center gap-2.5 text-right">
          <div className="min-w-0">
            <div className="flex items-center justify-end gap-1.5 text-sm font-semibold text-text-primary">
              <span>{right.name}</span>
              {!anyDuelArt && (
                <span
                  className="inline-block h-2.5 w-2.5 shrink-0 rounded-full bg-slate-400"
                  style={{ backgroundColor: right.art?.accent_color || undefined }}
                />
              )}
            </div>
            <div className={pctClass}>{formatGroupedProbability(right)}</div>
          </div>
          {anyDuelArt ? (
            <SubjectAvatar
              art={right.art}
              label={right.name}
              sizeClass={avatarSize}
              reserveSlotWhenMissing
            />
          ) : null}
        </div>
      </div>
      {draw ? (
        <div className="mt-2 flex items-center justify-center gap-1.5 text-xs font-medium text-text-secondary">
          <span
            className="inline-block h-2 w-2 shrink-0 rounded-full bg-slate-300"
            style={{ backgroundColor: draw.art?.accent_color || undefined }}
          />
          <span>{draw.name}</span>
          <span className="font-bold tabular-nums text-text-primary">
            {draw.rendered_percent}%
          </span>
        </div>
      ) : null}
      <div className="mt-3 flex h-3 w-full overflow-hidden rounded-full bg-surface-elevated">
        <div
          className="h-full bg-accent-brand"
          style={{
            width: `${leftPct}%`,
            backgroundColor: left.art?.accent_color || undefined,
          }}
        />
        {draw ? (
          <div
            className="h-full bg-slate-300"
            style={{
              width: `${drawPct}%`,
              backgroundColor: draw.art?.accent_color || undefined,
            }}
          />
        ) : null}
        <div
          className="h-full flex-1 bg-slate-400"
          style={{ backgroundColor: right.art?.accent_color || undefined }}
        />
      </div>
    </>
  );
}

function DuelBarBlock({ items }: { items: Record<string, unknown>[] }) {
  const lead = items[0];
  if (!lead) return null;
  const outcomes = (lead.outcomes as MachineryOutcomeVisual[] | undefined) ?? [];
  if (outcomes.length < 2) return null;
  const href = String(lead.href ?? "/discover");
  return (
    <Link
      href={href}
      data-machinery-form="duel_bar"
      className="block rounded-card border border-surface-border bg-surface-card p-4 transition-colors hover:bg-surface-elevated"
    >
      <DuelBarVisual outcomes={outcomes} />
    </Link>
  );
}

function ContenderSpotlightBlock({
  items,
  limit = 3,
}: {
  items: Record<string, unknown>[];
  limit?: number;
}) {
  const [expanded, setExpanded] = useState(false);
  const lead = items[0];
  if (!lead) return null;
  const outcomes = (lead.outcomes as MachineryOutcomeVisual[] | undefined) ?? [];
  const href = String(lead.href ?? "/discover");
  const scaleOrdered = Boolean(lead.scale_ordered);
  const leaderOutcomeId = Number(lead.leader_outcome_id ?? 0);

  // Direction 228 (#12885): numerical-scale markets run ascending by value with NO #1/#2/#3 podium badges.
  if (scaleOrdered) {
    const shownScale = expanded ? outcomes : outcomes.slice(0, limit);
    return (
      <div
        className="space-y-2.5"
        data-machinery-form="contender_spotlight"
        data-scale-ordered="true"
      >
        <div className="divide-y divide-surface-border rounded-card border border-surface-border bg-surface-card">
          {shownScale.map((o) => {
            const isFav = leaderOutcomeId > 0 && o.outcome_id === leaderOutcomeId;
            return (
              <Link
                key={o.outcome_id}
                href={href}
                className="flex items-center gap-3 px-3.5 py-2.5 transition-colors hover:bg-surface-elevated"
              >
                <div className="min-w-0 flex-1">
                  <div className="flex items-baseline justify-between gap-2">
                    <span
                      className={`break-words text-sm leading-snug ${
                        isFav ? "font-bold text-text-primary" : "font-medium text-text-secondary"
                      }`}
                    >
                      {o.name}
                    </span>
                    <span
                      className={`tabular-nums text-sm ${
                        isFav ? "font-extrabold text-text-primary" : "font-semibold text-text-secondary"
                      }`}
                    >
                      {formatGroupedProbability(o)}
                    </span>
                  </div>
                  <div className="mt-1.5 h-2 w-full overflow-hidden rounded-full bg-surface-elevated">
                    <div
                      className={`h-full rounded-full ${isFav ? "bg-accent-brand" : "bg-slate-400"}`}
                      style={{ width: `${Math.max(3, Math.min(100, o.rendered_percent ?? 0))}%` }}
                    />
                  </div>
                </div>
              </Link>
            );
          })}
        </div>
        <ShowAllButton
          expanded={expanded}
          totalCount={outcomes.length}
          visibleLimit={limit}
          noun="outcomes"
          onToggle={() => setExpanded((v) => !v)}
        />
      </div>
    );
  }

  const topThree = outcomes.slice(0, 3);
  const chasers = outcomes.slice(3);
  const podiumHasAnyArt = topThree.some((o) => Boolean(o.art?.url));
  const podiumAnyPoster = topThree.some((o) => o.art?.kind === "tmdb_poster");
  const chasersHaveAnyArt = chasers.some((o) => Boolean(o.art?.url));

  return (
    <div className="space-y-2.5" data-machinery-form="contender_spotlight">
      <div className="grid grid-cols-3 gap-2">
        {topThree.map((o, idx) => {
          const isPoster = o.art?.kind === "tmdb_poster";
          return (
            <Link
              key={o.outcome_id}
              href={href}
              className="flex flex-col items-center rounded-card border border-surface-border bg-surface-card p-2.5 text-center transition-colors hover:bg-surface-elevated"
            >
              <div className="mb-1.5 flex w-full items-center justify-between text-[10px] font-semibold uppercase tracking-wide text-text-muted">
                <span>#{idx + 1}</span>
                <span className="text-sm font-extrabold tabular-nums text-text-primary">
                  {formatGroupedProbability(o)}
                </span>
              </div>
              <SubjectAvatar
                art={o.art}
                label={o.name}
                sizeClass={isPoster ? "h-16 w-11" : "h-12 w-12"}
                widthClass={podiumAnyPoster ? "h-16 w-11" : "h-12 w-12"}
                poster={isPoster}
                reserveSlotWhenMissing={podiumHasAnyArt}
              />
              <div className="mt-2 break-words text-xs font-semibold leading-tight text-text-primary">
                {o.name}
              </div>
              {o.art?.detail && (
                <div className="mt-0.5 text-[10px] leading-tight text-text-muted">{o.art.detail}</div>
              )}
              <div className="mt-2 h-1.5 w-full overflow-hidden rounded-full bg-surface-elevated">
                <div
                  className="h-full rounded-full bg-accent-brand"
                  style={{
                    width: `${Math.max(6, Math.min(100, o.rendered_percent ?? 0))}%`,
                    backgroundColor: o.art?.accent_color || undefined,
                  }}
                />
              </div>
            </Link>
          );
        })}
      </div>

      {chasers.length > 0 && expanded && (
        <div className="divide-y divide-surface-border rounded-card border border-surface-border bg-surface-card">
          {chasers.map((o) => (
            <Link
              key={o.outcome_id}
              href={href}
              className="relative flex items-center justify-between gap-3 overflow-hidden px-3 py-2 transition-colors hover:bg-surface-elevated"
            >
              <div
                className="pointer-events-none absolute inset-y-0 left-0 bg-surface-elevated/80"
                style={{ width: `${Math.max(4, Math.min(100, o.rendered_percent ?? 0))}%` }}
              />
              <div className="relative flex min-w-0 items-center gap-2.5">
                {chasersHaveAnyArt && (
                  <SubjectAvatar
                    art={o.art}
                    label={o.name}
                    sizeClass="h-8 w-8"
                    widthClass="w-8 h-1"
                    reserveSlotWhenMissing
                  />
                )}
                <div className="min-w-0">
                  <div className="break-words text-sm font-medium leading-snug text-text-primary">{o.name}</div>
                  {o.art?.detail && (
                    <div className="break-words text-[11px] leading-snug text-text-muted">{o.art.detail}</div>
                  )}
                </div>
              </div>
              <span className="relative text-sm font-bold tabular-nums text-text-primary">
                {formatGroupedProbability(o)}
              </span>
            </Link>
          ))}
        </div>
      )}

      <ShowAllButton
        expanded={expanded}
        totalCount={outcomes.length}
        visibleLimit={3}
        noun="contenders"
        onToggle={() => setExpanded((v) => !v)}
      />
    </div>
  );
}

function SiblingFieldsGridBlock({
  items,
  limit = 3,
}: {
  items: Record<string, unknown>[];
  limit?: number;
}) {
  const [expanded, setExpanded] = useState(false);
  const shown = expanded ? items : items.slice(0, limit);
  return (
    <div className="space-y-2.5" data-machinery-form="sibling_fields_grid">
      <div className="grid grid-cols-1 gap-3">
        {shown.map((m) => {
          const mid = Number(m.market_id ?? 0);
          const title = String(m.title ?? "");
          const href = String(m.href ?? `/futures/${mid}`);
          const scaleOrdered = Boolean(m.scale_ordered);
          const leaderOid = Number(m.leader_outcome_id ?? 0);
          const outcomes = [
            ...((m.outcomes as MachineryOutcomeVisual[] | undefined) ?? []),
            ...((m.unpriced_outcomes as MachineryOutcomeVisual[] | undefined) ?? []),
          ].slice(0, 4);
          const marketHasAnyArt = !scaleOrdered && outcomes.some((o) => Boolean(o.art?.url));
          return (
            <Link
              key={mid}
              href={href}
              data-scale-ordered={scaleOrdered ? "true" : undefined}
              className="block rounded-card border border-surface-border bg-surface-card p-3.5 transition-colors hover:bg-surface-elevated"
            >
              <div className="mb-2.5 flex items-center justify-between gap-2">
                <h3 className="text-sm font-bold text-text-primary">{title}</h3>
                <span className="text-xs text-text-muted" aria-hidden="true">
                  ›
                </span>
              </div>
              <div className="space-y-2">
                {outcomes.map((o) => {
                  const isPoster = o.art?.kind === "tmdb_poster";
                  const display = describeMachineryOutcomeDisplay(o);
                  const isFav = !scaleOrdered
                    ? display.state === "live"
                    : (leaderOid > 0 && o.outcome_id === leaderOid);
                  const avatarTone =
                    display.state === "eliminated" || display.state === "no_recent_probability"
                      ? "shrink-0 opacity-45 grayscale"
                      : display.state === "sub_one_percent"
                        ? "shrink-0 opacity-75"
                        : "shrink-0";
                  return (
                    <div
                      key={`${o.outcome_id}:${o.name}`}
                      data-outcome-state={display.state}
                      className="flex items-center gap-2.5"
                    >
                      {marketHasAnyArt && (
                        <div className={avatarTone}>
                          <SubjectAvatar
                            art={o.art}
                            label={o.name}
                            sizeClass={isPoster ? "h-9 w-7" : "h-7 w-7"}
                            widthClass="w-7 h-1"
                            poster={isPoster}
                            reserveSlotWhenMissing
                          />
                        </div>
                      )}
                      <div className="min-w-0 flex-1">
                        <div className="flex items-baseline justify-between gap-2">
                          <span
                            className={`break-words text-xs leading-snug ${
                              display.muted
                                ? "font-medium text-text-secondary"
                                : isFav
                                  ? "font-semibold text-text-primary"
                                  : "font-medium text-text-secondary"
                            }`}
                          >
                            {o.name}
                          </span>
                          <span
                            className={`shrink-0 whitespace-nowrap text-xs tabular-nums ${
                              display.muted
                                ? "font-medium text-text-secondary"
                                : isFav
                                  ? "font-bold text-text-primary"
                                  : "font-semibold text-text-secondary"
                            }`}
                          >
                            {display.label}
                          </span>
                        </div>
                        <div className="mt-1 h-1.5 w-full overflow-hidden rounded-full bg-surface-elevated">
                          {display.barWidthPercent > 0 ? (
                            <div
                              className={`h-full rounded-full ${
                                display.state === "sub_one_percent"
                                  ? "bg-text-muted"
                                  : isFav
                                    ? "bg-accent-brand"
                                    : "bg-slate-400"
                              }`}
                              style={{
                                width: `${display.barWidthPercent}%`,
                                minWidth: display.state === "sub_one_percent" ? "4px" : undefined,
                                backgroundColor:
                                  display.state === "sub_one_percent"
                                    ? undefined
                                    : !scaleOrdered
                                      ? o.art?.accent_color || undefined
                                      : undefined,
                              }}
                            />
                          ) : null}
                        </div>
                      </div>
                    </div>
                  );
                })}
              </div>
            </Link>
          );
        })}
      </div>
      <ShowAllButton
        expanded={expanded}
        totalCount={items.length}
        visibleLimit={limit}
        noun="markets"
        onToggle={() => setExpanded((v) => !v)}
      />
    </div>
  );
}

function BenchmarkStripBlock({
  items,
  limit = 3,
  itemNoun,
}: {
  items: Record<string, unknown>[];
  limit?: number;
  itemNoun?: string | null;
}) {
  const [expanded, setExpanded] = useState(false);
  const shown = expanded ? items : items.slice(0, limit);
  const stripHasAnyArt = shown.some((m) =>
    Boolean(((m.outcomes as MachineryOutcomeVisual[] | undefined)?.[0])?.art?.url),
  );
  return (
    <div className="space-y-2" data-machinery-form="benchmark_strip">
      <div className="divide-y divide-surface-border rounded-card border border-surface-border bg-surface-card">
        {shown.map((m) => {
          const mid = Number(m.market_id ?? 0);
          const title = String(m.title ?? "");
          const href = String(m.href ?? `/futures/${mid}`);
          const outcomes = (m.outcomes as MachineryOutcomeVisual[] | undefined) ?? [];
          const yes = outcomes[0];
          if (!yes) return null;
          return (
            <Link
              key={mid}
              href={href}
              className="flex items-center justify-between gap-3 px-3.5 py-2.5 transition-colors hover:bg-surface-elevated"
            >
              <div className="flex min-w-0 items-center gap-2.5">
                {stripHasAnyArt && (
                  <SubjectAvatar
                    art={yes.art}
                    label={title}
                    sizeClass="h-7 w-7"
                    widthClass="w-7 h-1"
                    reserveSlotWhenMissing
                  />
                )}
                <span className="break-words text-xs font-medium leading-snug text-text-primary">{title}</span>
              </div>
              <span className="shrink-0 rounded-md bg-surface-elevated px-2 py-1 text-xs font-bold tabular-nums text-text-primary">
                {formatGroupedProbability(yes)}
              </span>
            </Link>
          );
        })}
      </div>
      <ShowAllButton
        expanded={expanded}
        totalCount={items.length}
        visibleLimit={limit}
        noun={itemNoun && itemNoun.trim() ? itemNoun.trim() : "benchmarks"}
        onToggle={() => setExpanded((v) => !v)}
      />
    </div>
  );
}

function SingleHistoryChartCard({
  chart,
  compact = false,
}: {
  chart: MachineryHistoryChartItem;
  compact?: boolean;
}) {
  const W = 520;
  const H = compact ? 88 : 124;
  const L = 34;
  const R = W - 10;
  const T = 10;
  const B = H - 14;
  const yMin = Number.isFinite(chart.y_min) ? chart.y_min : 0;
  const yMax = Number.isFinite(chart.y_max) && chart.y_max > yMin ? chart.y_max : 100;
  const ySpan = Math.max(1, yMax - yMin);
  const yMid = Math.round((yMin + yMax) / 2);
  const yOf = (pct: number) => B - ((Math.max(yMin, Math.min(yMax, pct)) - yMin) / ySpan) * (B - T);

  const series = resolveDistinctChartSeries((chart.series ?? []).slice(0, 3));
  const inner = (
    <>
      <div className="mb-2 flex items-start justify-between gap-2">
        <span className="break-words text-xs font-bold leading-snug text-text-primary">{chart.title}</span>
        <span className="shrink-0 text-[11px] text-text-muted">
          {formatShortSpanDate(chart.start_iso)}–{formatShortSpanDate(chart.end_iso)}
        </span>
      </div>
      <div className="mb-2 flex flex-wrap gap-x-3 gap-y-1">
        {series.slice(0, 3).map((s) => (
          <span key={s.outcome_id} className="inline-flex min-w-0 items-center gap-1.5 text-[11px]">
            <span
              className="inline-block h-2 w-2 shrink-0 rounded-full"
              style={{ backgroundColor: s.color }}
            />
            <span className="break-words font-medium leading-snug text-text-secondary">{s.name}</span>
            <span className="shrink-0 font-bold tabular-nums text-text-primary">{s.current_pct}%</span>
          </span>
        ))}
      </div>
      <svg
        viewBox={`0 0 ${W} ${H}`}
        className={compact ? "h-20 w-full" : "h-28 w-full"}
        role="img"
        aria-label={`Probability trend chart for ${chart.title}`}
      >
        {[yMin, yMid, yMax].map((tick) => (
          <g key={tick}>
            <line
              x1={L}
              x2={R}
              y1={yOf(tick)}
              y2={yOf(tick)}
              stroke="var(--surface-border)"
              strokeWidth={1}
            />
            <text
              x={0}
              y={yOf(tick) + 3}
              fontSize={10}
              fill="var(--text-muted)"
            >
              {tick}%
            </text>
          </g>
        ))}
        {series.slice(0, 3).map((s) => {
          const pts = s.points ?? [];
          if (!pts.length) return null;
          const d = pts
            .map((pt, idx) => {
              const x = L + (pts.length === 1 ? 0.5 : idx / (pts.length - 1)) * (R - L);
              const y = yOf(pt.pct);
              return `${idx === 0 ? "M" : "L"}${x.toFixed(1)},${y.toFixed(1)}`;
            })
            .join(" ");
          const lastY = yOf(pts[pts.length - 1].pct);
          return (
            <g key={s.outcome_id}>
              <path
                d={d}
                fill="none"
                stroke={s.color}
                strokeWidth={2.25}
                strokeLinecap="round"
                strokeLinejoin="round"
              />
              <circle cx={R} cy={lastY} r={3} fill={s.color} />
            </g>
          );
        })}
      </svg>
    </>
  );

  if (compact) {
    return (
      <div
        data-testid="machinery-card-mini-chart"
        className="mt-3 rounded-lg border border-surface-border bg-surface-elevated/40 p-2.5"
      >
        {inner}
      </div>
    );
  }

  return (
    <Link
      href={chart.href || `/futures/${chart.market_id}`}
      className="block rounded-card border border-surface-border bg-surface-card p-3.5 transition-colors hover:bg-surface-elevated"
    >
      {inner}
    </Link>
  );
}

function ProbabilityHistoryChartBlock({
  items,
  limit = 3,
}: {
  items: Record<string, unknown>[];
  limit?: number;
}) {
  const [expanded, setExpanded] = useState(false);
  const charts = items as unknown as MachineryHistoryChartItem[];
  const shown = expanded ? charts : charts.slice(0, limit);
  return (
    <div className="space-y-2.5" data-machinery-form="probability_history_chart">
      <div className="grid grid-cols-1 gap-3">
        {shown.map((chart) => (
          <SingleHistoryChartCard key={chart.market_id} chart={chart} />
        ))}
      </div>
      <ShowAllButton
        expanded={expanded}
        totalCount={charts.length}
        visibleLimit={limit}
        noun="charts"
        onToggle={() => setExpanded((v) => !v)}
      />
    </div>
  );
}

function LeaderBarsRows({
  rows,
  interactive,
}: {
  rows: Record<string, unknown>[];
  interactive: boolean;
}) {
  const anyHeadshot = rows.some((raw) => {
    const direct = typeof raw.headshot_url === "string" ? raw.headshot_url.trim() : "";
    const artUrl = (raw.art as MachinerySubjectArt | undefined)?.url ?? "";
    return Boolean(direct || artUrl.trim());
  });

  return (
    <div
      className={
        interactive
          ? "divide-y divide-surface-border rounded-card border border-surface-border bg-surface-card"
          : "mt-3 divide-y divide-surface-border"
      }
    >
      {rows.map((raw, idx) => {
        const name = String(raw.name ?? "");
        const playerKey = String(raw.player_key ?? raw.outcome_id ?? idx);
        const existingArt = raw.art as MachinerySubjectArt | undefined;
        const team = String(raw.team ?? existingArt?.detail ?? "");
        const directUrl =
          typeof raw.headshot_url === "string" && raw.headshot_url.trim()
            ? raw.headshot_url.trim()
            : existingArt?.url ?? null;
        const avatarArt: MachinerySubjectArt = existingArt ?? {
          url: directUrl,
          kind: "person",
          detail: team,
          accent_color: "",
          initials: initialsForSubject(name),
        };
        const rawProb = raw.probability == null ? NaN : Number(raw.probability);
        const pct =
          raw.rendered_percent != null
            ? Number(raw.rendered_percent)
            : renderedPercent(Number.isFinite(rawProb) ? rawProb : null) ?? 0;
        const clampedPct = Math.max(0, Math.min(100, Number.isFinite(pct) ? pct : 0));
        const rank = typeof raw.rank === "number" && raw.rank > 0 ? raw.rank : idx + 1;
        const tied = Boolean(raw.tied);
        const rankLabel = `#${rank}`;
        const eventId = Number(raw.event_id ?? 0);
        // #9878: a movers row says what its chance came from, "Up from 30% a week ago". The
        // largest move comes first, but it leads no race, so the row has no number.
        const move = typeof raw.delta_label === "string" ? raw.delta_label.trim() : "";
        const marketId = move ? Number(raw.market_id ?? 0) : 0;
        const href =
          eventId > 0 ? `/events/${eventId}` : marketId > 0 ? `/futures/${marketId}` : null;

        const content = (
          <>
            {move ? null : (
              <span
                data-testid="leader-bar-rank"
                className="w-7 shrink-0 text-xs font-bold tabular-nums text-text-secondary"
              >
                {rankLabel}
              </span>
            )}
            {anyHeadshot && (
              <SubjectAvatar
                art={avatarArt}
                label={name}
                sizeClass="h-8 w-8"
                reserveSlotWhenMissing
              />
            )}
            <div className="min-w-0 flex-1">
              <div className="flex flex-wrap items-baseline justify-between gap-x-2 gap-y-0.5">
                <div className="flex min-w-0 flex-wrap items-baseline gap-x-1.5">
                  <span className="break-words text-sm font-semibold leading-snug text-text-primary">
                    {name}
                  </span>
                  {team ? (
                    <span className="text-xs leading-snug text-text-secondary">
                      {team}
                    </span>
                  ) : null}
                  {tied ? (
                    <span className="rounded bg-surface-elevated px-1.5 py-0.5 text-xs font-semibold text-text-secondary">
                      Tied
                    </span>
                  ) : null}
                </div>
                <span className="shrink-0 whitespace-nowrap text-sm font-bold tabular-nums text-text-primary">
                  {formatGroupedProbability({ probability: rawProb, rendered_percent: clampedPct })}
                </span>
              </div>
              {move ? (
                <p className="mt-0.5 text-xs leading-snug text-text-secondary">{move}</p>
              ) : null}
              <div className="mt-1.5 h-1.5 w-full overflow-hidden rounded-full bg-surface-elevated">
                {clampedPct > 0 ? (
                  <div
                    className="h-full rounded-full bg-accent-brand"
                    style={{ width: `${Math.max(4, clampedPct)}%` }}
                  />
                ) : null}
              </div>
            </div>
          </>
        );

        const rowClass = interactive
          ? "flex items-center gap-2.5 px-3.5 py-2.5 transition-colors hover:bg-surface-elevated"
          : "flex items-center gap-2.5 py-2";

        if (interactive && href) {
          return (
            <Link
              key={`${playerKey}:${href}`}
              href={href}
              data-testid="leader-bar-row"
              className={rowClass}
            >
              {content}
            </Link>
          );
        }

        return (
          <div key={`${playerKey}:${idx}`} data-testid="leader-bar-row" className={rowClass}>
            {content}
          </div>
        );
      })}
    </div>
  );
}

function LeaderBarsBlock({
  items,
  limit = 5,
}: {
  items: Record<string, unknown>[];
  limit?: number;
}) {
  const shown = items.slice(0, limit);
  return (
    <div data-machinery-form="leader_bars">
      <LeaderBarsRows rows={shown} interactive />
    </div>
  );
}

export default function MachinerySectionRenderer({
  visualBlock,
  members,
}: {
  visualBlock: MachineryVisualBlock;
  members: CollectionMember[];
}) {
  const {
    form_id,
    initial_visible_limit,
    item_noun,
    hero_image_url,
    hero_image_alt,
    paired_metric_set,
    items = [],
  } = visualBlock;
  const limit = Math.min(3, Math.max(1, Number(initial_visible_limit ?? 3)));
  const heroFigure = hero_image_url ? (
    <div
      data-testid="machinery-section-hero-image"
      className="mb-3 overflow-hidden rounded-card border border-surface-border bg-surface-elevated"
    >
      <img
        src={hero_image_url}
        alt={hero_image_alt || "Set visual"}
        className="block aspect-[2/1] w-full object-cover"
      />
    </div>
  ) : null;
  if (form_id === "leader_bars") {
    // The server says how many: the five leaders of a week, or every mover of a collection.
    const leaderLimit = Math.max(1, Number(initial_visible_limit ?? 5));
    return (
      <div>
        {heroFigure}
        <LeaderBarsBlock items={items} limit={leaderLimit} />
      </div>
    );
  }
  if (form_id === "paired_stage_bars" && paired_metric_set) {
    return (
      <div data-machinery-form="paired_stage_bars">
        {heroFigure}
        <AwardCategoryPairedCard
          set={paired_metric_set}
          surface="collection"
          initialLimit={limit}
          showHeader={false}
        />
      </div>
    );
  }
  if (form_id === "probability_history_chart") {
    return (
      <div>
        {heroFigure}
        <ProbabilityHistoryChartBlock items={items} limit={limit} />
      </div>
    );
  }
  if (form_id === "coin_flip_matchups") {
    return (
      <div>
        {heroFigure}
        <CoinFlipMatchupsBlock items={items} limit={limit} />
      </div>
    );
  }
  if (form_id === "matchup_slate") {
    return (
      <div>
        {heroFigure}
        <MatchupSlateBlock members={members} limit={limit} />
      </div>
    );
  }
  if (form_id === "duel_bar") {
    return (
      <div>
        {heroFigure}
        <DuelBarBlock items={items} />
      </div>
    );
  }
  if (form_id === "contender_spotlight") {
    return (
      <div>
        {heroFigure}
        <ContenderSpotlightBlock items={items} limit={limit} />
      </div>
    );
  }
  if (form_id === "benchmark_strip") {
    return (
      <div>
        {heroFigure}
        <BenchmarkStripBlock items={items} limit={limit} itemNoun={item_noun} />
      </div>
    );
  }
  return (
    <div>
      {heroFigure}
      <SiblingFieldsGridBlock items={items} limit={limit} />
    </div>
  );
}

export function MachineryDiscoverCard({
  card,
  items,
}: {
  card: MachineryCardContract;
  items?: readonly unknown[];
}) {
  const isEventCard =
    card.form_id === "coin_flip_matchups" || card.form_id === "matchup_slate";
  const isLeaderBarsCard = card.form_id === "leader_bars";
  const cardOutcomeRows = isEventCard
    ? card.rows
    : isLeaderBarsCard
      ? card.rows.slice(0, 5)
      : [...card.rows, ...(card.unpriced_outcomes ?? [])].slice(0, 4);
  const maxPct = cardOutcomeRows.reduce(
    (acc, r) => Math.max(acc, Number(r.rendered_percent ?? 0)),
    0,
  );
  const anyCardAwayArt =
    isEventCard &&
    card.rows.some((r) => Boolean((r.away_art as MachinerySubjectArt | undefined)?.url));
  const anyCardHomeArt =
    isEventCard &&
    card.rows.some((r) => Boolean((r.home_art as MachinerySubjectArt | undefined)?.url));
  const anyCardOutcomeArt =
    !isEventCard &&
    !card.scale_ordered &&
    cardOutcomeRows.some((r) => Boolean((r.art as MachinerySubjectArt | undefined)?.url));
  const longChances =
    card.look === "one_in_n" && !isEventCard ? oneInNRows(cardOutcomeRows) : null;
  const explanation = admitDiscoverCollectionExplanation(
    card.caption,
    mergeLiveItemsIntoExplanationRows(card.rows, items),
  );

  return (
    <Link
      href={normalizeContainerHref(card.destination_href)}
      data-testid="machinery-discover-card"
      data-machinery-card-form={card.form_id}
      data-scale-ordered={card.scale_ordered ? "true" : undefined}
      className="block rounded-card border border-surface-border bg-surface-card p-4 transition-colors hover:bg-surface-elevated"
    >
      <div className="mb-1 text-[11px] font-bold uppercase tracking-wider text-accent-brand">
        {card.kicker}
      </div>
      <h3 className="text-base font-bold leading-snug text-text-primary">{card.title}</h3>
      {card.subtitle && (
        <p className="mt-0.5 text-xs text-text-secondary">{card.subtitle}</p>
      )}
      {card.machinery_explanation != null ? (
        <MachineryExplanation saved={card.machinery_explanation} slug={card.slug} items={items} visual={{ ...card }} />
      ) : explanation && (
        <p
          data-testid="machinery-collection-explanation"
          className="mt-2 rounded-xl border border-surface-border bg-surface-elevated/60 px-3 py-2 text-[13px] leading-[1.45] text-text-secondary-strong"
        >
          {explanation}
        </p>
      )}

      {card.image_url && (
        <div
          data-testid="machinery-card-hero-image"
          className="mt-2.5 overflow-hidden rounded-lg border border-surface-border bg-surface-elevated"
        >
          <img
            src={card.image_url}
            alt={card.image_alt || card.title}
            className="block aspect-[2/1] w-full object-cover"
          />
        </div>
      )}

      {!card.image_url && card.mini_chart && <SingleHistoryChartCard chart={card.mini_chart} compact />}

      {isLeaderBarsCard ? (
        <LeaderBarsRows rows={cardOutcomeRows} interactive={false} />
      ) : card.form_id === "duel_bar" && !isEventCard && card.rows.length >= 2 ? (
        <div
          data-testid="machinery-discover-duel-bar"
          className="mt-3 rounded-lg border border-surface-border bg-surface-elevated/40 p-3"
        >
          <DuelBarVisual
            outcomes={card.rows as unknown as MachineryOutcomeVisual[]}
            compact
          />
        </div>
      ) : card.form_id === "contender_spotlight" && !isEventCard && !card.scale_ordered && card.rows.length >= 2 ? (
        (() => {
          const topThree = card.rows.slice(0, 3);
          const podiumAnyPoster = topThree.some(
            (r) => (r.art as MachinerySubjectArt | undefined)?.kind === "tmdb_poster",
          );
          const podiumAnyArt = topThree.some((r) =>
            Boolean((r.art as MachinerySubjectArt | undefined)?.url),
          );
          return (
            <div className="mt-3 grid grid-cols-3 gap-2">
              {topThree.map((r, idx) => {
                const oid = Number(r.outcome_id ?? idx);
                const name = String(r.name ?? "");
                const probability = Number(r.probability ?? NaN);
                const pct = r.rendered_percent == null
                  ? (renderedPercent(probability) ?? 0)
                  : Number(r.rendered_percent);
                const art = r.art as MachinerySubjectArt | undefined;
                const isPoster = art?.kind === "tmdb_poster";
                return (
                  <div
                    key={oid}
                    data-testid="machinery-spotlight-tile"
                    className="flex flex-col items-center rounded-lg border border-surface-border bg-surface-elevated/40 p-2 text-center"
                  >
                    <div className="mb-1 flex w-full items-center justify-between text-[10px] font-semibold uppercase tracking-wide text-text-muted">
                      <span>#{idx + 1}</span>
                      <span className="text-xs font-extrabold tabular-nums text-text-primary">
                        {formatGroupedProbability(r)}
                      </span>
                    </div>
                    {podiumAnyArt && (
                      <SubjectAvatar
                        art={art}
                        label={name}
                        sizeClass={isPoster ? "h-12 w-8" : "h-10 w-10"}
                        widthClass={podiumAnyPoster ? "w-8 h-12" : "w-10 h-10"}
                        poster={isPoster}
                        reserveSlotWhenMissing
                      />
                    )}
                    <div className="mt-1.5 break-words text-[11px] font-semibold leading-tight text-text-primary">
                      {name}
                    </div>
                    <div className="mt-1.5 h-1.5 w-full overflow-hidden rounded-full bg-surface-elevated">
                      <div
                        className="h-full rounded-full bg-accent-brand"
                        style={{
                          width: `${Math.max(6, Math.min(100, pct))}%`,
                          backgroundColor: art?.accent_color || undefined,
                        }}
                      />
                    </div>
                  </div>
                );
              })}
            </div>
          );
        })()
      ) : longChances ? (
        <div className="mt-3 divide-y divide-surface-border">
          {cardOutcomeRows.map((r, idx) => {
            const name = String(r.name ?? "");
            return (
              <div
                key={`${String(r.outcome_id ?? idx)}:${name}`}
                data-testid="machinery-one-in-n-row"
                className="flex items-center gap-2.5 py-2.5"
              >
                {anyCardOutcomeArt && (
                  <SubjectAvatar
                    art={r.art as MachinerySubjectArt | undefined}
                    label={name}
                    sizeClass="h-8 w-8"
                    reserveSlotWhenMissing
                  />
                )}
                <span className="min-w-0 flex-1 break-words text-sm font-medium leading-snug text-text-primary">
                  {name}
                </span>
                <span className="shrink-0 whitespace-nowrap text-lg font-extrabold leading-none tabular-nums text-kit-accent">
                  {longChances[idx].odds}
                </span>
                <span className="w-8 shrink-0 text-right text-xs font-semibold tabular-nums text-kit-muted">
                  {longChances[idx].percent}
                </span>
              </div>
            );
          })}
        </div>
      ) : (
      <div className="mt-3 divide-y divide-surface-border">
        {isEventCard
          ? card.rows.map((r) => {
              const eid = Number(r.event_id ?? 0);
              const awayShort = String(r.away_short ?? "");
              const homeShort = String(r.home_short ?? "");
              const awayPct = Number(r.away_pct ?? 50);
              const homePct = Number(r.home_pct ?? 50);
              const awayArt = r.away_art as MachinerySubjectArt | undefined;
              const homeArt = r.home_art as MachinerySubjectArt | undefined;
              return (
                <div
                  key={eid}
                  data-testid="machinery-matchup-row"
                  className="flex flex-wrap items-center justify-between gap-x-2 gap-y-1 py-2"
                >
                  <div className="flex min-w-0 flex-wrap items-center gap-x-1.5 gap-y-1">
                    <span className="inline-flex items-center gap-1.5">
                      <SubjectAvatar
                        art={awayArt}
                        label={awayShort}
                        sizeClass="h-6 w-6"
                        widthClass="w-6 h-1"
                        reserveSlotWhenMissing={anyCardAwayArt}
                      />
                      <span className="text-xs font-semibold leading-snug text-text-primary">
                        {awayShort}
                      </span>
                    </span>
                    <span className="text-[11px] text-text-muted">at</span>
                    <span className="inline-flex items-center gap-1.5">
                      <SubjectAvatar
                        art={homeArt}
                        label={homeShort}
                        sizeClass="h-6 w-6"
                        widthClass="w-6 h-1"
                        reserveSlotWhenMissing={anyCardHomeArt}
                      />
                      <span className="text-xs font-semibold leading-snug text-text-primary">
                        {homeShort}
                      </span>
                    </span>
                  </div>
                  <span
                    data-testid="machinery-matchup-pcts"
                    className="ml-auto shrink-0 whitespace-nowrap text-xs font-bold tabular-nums text-text-primary"
                  >
                    {awayPct}%–{homePct}%
                  </span>
                </div>
              );
            })
          : cardOutcomeRows.map((r) => {
              const oid = Number(r.outcome_id ?? 0);
              const name = String(r.name ?? "");
              const probability = r.probability == null ? NaN : Number(r.probability);
              const allocation = r.rendered_percent == null ? null : Number(r.rendered_percent);
              const pct = allocation ?? renderedPercent(Number.isFinite(probability) ? probability : null) ?? 0;
              const art = r.art as MachinerySubjectArt | undefined;
              const display = describeMachineryOutcomeDisplay(r);
              const isFav = !card.scale_ordered ? display.state === "live" : pct === maxPct;
              const avatarTone =
                display.state === "eliminated" || display.state === "no_recent_probability"
                  ? "shrink-0 opacity-45 grayscale"
                  : display.state === "sub_one_percent"
                    ? "shrink-0 opacity-75"
                    : "shrink-0";
              return (
                <div
                  key={`${oid}:${name}`}
                  data-outcome-state={display.state}
                  className="flex items-center gap-2.5 py-2"
                >
                  {anyCardOutcomeArt && (
                    <div className={avatarTone}>
                      <SubjectAvatar
                        art={art}
                        label={name}
                        sizeClass="h-8 w-8"
                        widthClass="w-8 h-1"
                        reserveSlotWhenMissing
                      />
                    </div>
                  )}
                  <div className="min-w-0 flex-1">
                    <div className="flex items-baseline justify-between gap-2">
                      <span
                        className={`break-words text-sm leading-snug ${
                          display.muted
                            ? "font-medium text-text-secondary"
                            : isFav
                              ? "font-semibold text-text-primary"
                              : "font-medium text-text-secondary"
                        }`}
                      >
                        {name}
                      </span>
                      <span
                        className={`shrink-0 whitespace-nowrap text-sm tabular-nums ${
                          display.muted
                            ? "font-medium text-text-secondary"
                            : isFav
                              ? "font-bold text-text-primary"
                              : "font-semibold text-text-secondary"
                        }`}
                      >
                        {display.label}
                      </span>
                    </div>
                    <div className="mt-1 h-1.5 w-full overflow-hidden rounded-full bg-surface-elevated">
                      {display.barWidthPercent > 0 ? (
                        <div
                          className={`h-full rounded-full ${
                            display.state === "sub_one_percent"
                              ? "bg-text-muted"
                              : isFav
                                ? "bg-accent-brand"
                                : "bg-slate-400"
                          }`}
                          style={{
                            width: `${display.barWidthPercent}%`,
                            minWidth: display.state === "sub_one_percent" ? "4px" : undefined,
                            backgroundColor:
                              display.state === "sub_one_percent"
                                ? undefined
                                : !card.scale_ordered
                                  ? art?.accent_color || undefined
                                  : undefined,
                          }}
                        />
                      ) : null}
                    </div>
                  </div>
                </div>
              );
            })}
      </div>
      )}

      <div className="mt-3 flex flex-col gap-1 border-t border-surface-border pt-2.5 text-xs text-text-secondary">
        {card.footer ? <span>{card.footer}</span> : null}
        <span className="font-semibold text-accent-brand">
          {machineryCardOpenLabel(card)}
        </span>
      </div>
    </Link>
  );
}
