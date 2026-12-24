'use client';

import React, { useEffect, useMemo, useState } from 'react';
import Link from 'next/link';
import EntityImage from '@/components/EntityImage';
import { chartYTicks } from '@/lib/chartCeiling';
import { manyWayChartCeiling } from '@/lib/chartScaleRule201';
import { formatProbabilityPercent } from '@/lib/probabilityDisplay';
import AtlasDetailsSheet from './AtlasDetailsSheet';
import {
  ATLAS_STATE_COPY,
  formatAtlasMarketHeading,
  formatAtlasTimestampPT,
  resolveAtlasOptIn,
  resolveAtlasOptOut,
} from './atlasStateCopy';

/** The category pages' own phone breakpoint (`politics.module.css`). */
const PHONE_PAGE_QUERY = '(max-width: 720px)';

function useAtlasPageSearch(): string | undefined {
  const [search, setSearch] = useState<string | undefined>(() =>
    typeof window !== 'undefined' ? window.location.search : undefined,
  );
  useEffect(() => {
    if (typeof window !== 'undefined') {
      setSearch(window.location.search);
    }
  }, []);
  return search;
}

export function useAtlasPageOptIn(): boolean {
  return resolveAtlasOptIn(useAtlasPageSearch());
}

/** Read once, when the page opens: turning the phone never swaps the page under a reader. */
function usePhonePage(): boolean {
  const [phone] = useState(
    () =>
      typeof window !== 'undefined' &&
      typeof window.matchMedia === 'function' &&
      window.matchMedia(PHONE_PAGE_QUERY).matches,
  );
  return phone;
}

/**
 * #11949: a page whose redesign was accepted for phones shows it there by default.
 * `?atlas=1` shows it at any width and `?atlas=0` brings the older page back.
 */
export function useAtlasPageOnPhones(): boolean {
  const search = useAtlasPageSearch();
  const phone = usePhonePage();
  return resolveAtlasOptIn(search) || (phone && !resolveAtlasOptOut(search));
}

/**
 * Where a card opens. The redesigned market page is still a preview, so its flag
 * is passed on only to a reader who has it in their own address (#11949).
 */
function useMarketHref(marketId: number | null | undefined): string {
  const preview = useAtlasPageOptIn();
  return `/futures/${marketId}${preview ? '?atlas=1' : ''}`;
}

/** How many outcomes the market has, counting the ones this card was not sent. */
function outcomeTotal(shown: number, meta: AtlasMarketMeta): number {
  return shown + Math.max(0, meta.moreCount ?? 0);
}

/** "19 more ›": the way to the outcomes this card was not sent. */
function MoreOnMarketPage({ meta, href }: { meta: AtlasMarketMeta; href: string }) {
  const more = outcomeTotal(0, meta);
  if (more === 0 || !meta.marketId) return null;
  return (
    <Link
      href={href}
      className="mt-3 inline-block text-xs font-medium text-accent-brand hover:underline"
      data-testid="atlas-more-on-market-page"
    >
      {more} more ›
    </Link>
  );
}

/**
 * The label, track and number of a ladder or range row. The label column holds about
 * nine letters on a phone, so a card with a longer name gives every name its own line
 * there: "Before Jan 1…" does not say which date the number is for.
 */
function rowParts(outcomes: AtlasCategoryOutcome[]): { label: string; track: string; stack: boolean } {
  const stack = outcomes.some((o) => o.label.trim().length > 9);
  return {
    stack,
    label: stack ? 'min-w-0 break-words md:truncate' : 'truncate',
    track: stack ? 'order-last col-span-2 md:order-none md:col-span-1' : '',
  };
}

export function cleanAtlasOutcomes(
  outcomes: AtlasCategoryOutcome[] | undefined | null,
): AtlasCategoryOutcome[] {
  if (!Array.isArray(outcomes)) return [];
  return outcomes.filter(
    (o) => Boolean(o && typeof o.label === 'string' && o.label.trim().length > 0),
  );
}

export function cleanAtlasSource(source?: string | null): string | null {
  const s = (source || '').trim();
  return s.length > 0 ? s : null;
}

export interface AtlasCategoryOutcome {
  id?: number | string;
  label: string;
  /** Probability in [0, 1] or null when unpriced / withheld. */
  probability?: number | null;
  /** Server-supplied whole percent when available. */
  renderedPercent?: number | null;
  /** Opening probability in [0, 1] when single-venue opening is known. */
  openingProbability?: number | null;
  renderedOpening?: number | null;
  openingObservedAt?: string | null;
  observedAt?: string | null;
  party?: 'D' | 'R' | 'I' | string | null;
  imageUrl?: string | null;
  imageTitle?: string | null;
  isWinner?: boolean | null;
  isSettled?: boolean;
  settledResult?: 'won' | 'lost' | 'void' | 'unavailable' | null;
  notOffered?: boolean;
}

export interface AtlasJourneyPoint {
  observedAt: string;
  probability: number;
}

export interface AtlasJourneySeries {
  label: string;
  party?: string | null;
  points: AtlasJourneyPoint[];
}

export interface AtlasMarketMeta {
  marketId?: number | null;
  marketTitle: string;
  kicker?: string | null;
  subtitle?: string | null;
  source?: string | null;
  sourceCount?: number | null;
  sourceLabels?: string[];
  /** Outcomes the market has beyond the ones sent to this card. */
  moreCount?: number | null;
  externalId?: string | null;
  resolutionDate?: string | null;
  settledAt?: string | null;
  observedAt?: string | null;
  loading?: boolean;
  updateInterrupted?: boolean;
}

function normalizeProb01(
  prob: number | null | undefined,
  rendered?: number | null,
): number | null {
  if (typeof prob === 'number' && Number.isFinite(prob)) {
    if (prob > 1 && prob <= 100) return prob / 100;
    if (prob >= 0 && prob <= 1) return prob;
  }
  if (typeof rendered === 'number' && Number.isFinite(rendered)) {
    if (rendered >= 0 && rendered <= 100) return rendered / 100;
  }
  return null;
}

function formatOutcomePercent(o: AtlasCategoryOutcome): string | null {
  const p01 = normalizeProb01(o.probability, o.renderedPercent);
  if (p01 === null) return null;
  return formatProbabilityPercent(p01, {
    rendered:
      typeof o.renderedPercent === 'number' && Number.isFinite(o.renderedPercent)
        ? Math.round(o.renderedPercent)
        : undefined,
  });
}

function partyBadgeClass(party?: string | null): string | null {
  const p = (party || '').trim().toUpperCase();
  if (p === 'D' || p === 'DEM' || p === 'DEMOCRAT' || p === 'DEMOCRATIC') {
    return 'bg-surface-elevated text-text-primary border border-surface-border';
  }
  if (p === 'R' || p === 'REP' || p === 'REPUBLICAN' || p === 'GOP') {
    return 'bg-surface-elevated text-text-primary border border-surface-border';
  }
  if (p === 'I' || p === 'IND' || p === 'INDEPENDENT') {
    return 'bg-surface-elevated text-text-secondary border border-surface-border';
  }
  return null;
}

function partyLetter(party?: string | null): string | null {
  const p = (party || '').trim().toUpperCase();
  if (p.startsWith('D')) return 'D';
  if (p.startsWith('R') || p === 'GOP') return 'R';
  if (p.startsWith('I')) return 'I';
  return null;
}

function initialsFromName(name: string): string {
  const parts = name
    .replace(/\([^)]*\)/g, '')
    .trim()
    .split(/\s+/)
    .filter(Boolean);
  if (parts.length === 0) return '?';
  if (parts.length === 1) return parts[0].slice(0, 2).toUpperCase();
  return `${parts[0][0]}${parts[parts.length - 1][0]}`.toUpperCase();
}

/**
 * Timestamped step-line journey chart with tappable PT readings. Never invents points
 * (#11929). It draws a field of many, so its axis follows the site's one rule for those
 * (202-A): zero to a stepped top above the highest reading, with the top labelled.
 */
export function AtlasCategoryJourneyChart({
  series,
  isSettled = false,
}: {
  series: AtlasJourneySeries[];
  isSettled?: boolean;
}) {
  const [selected, setSelected] = useState<{
    label: string;
    probability: number;
    observedAt: string;
  } | null>(null);
  const phone = usePhonePage();

  const validSeries = useMemo(() => {
    return series
      .map((s) => ({
        ...s,
        points: s.points
          .filter((pt) => {
            const d = new Date(pt.observedAt);
            return (
              !Number.isNaN(d.getTime()) &&
              typeof pt.probability === 'number' &&
              Number.isFinite(pt.probability)
            );
          })
          .map((pt) => ({
            observedAt: pt.observedAt,
            t: new Date(pt.observedAt).getTime(),
            p: pt.probability > 1 ? pt.probability / 100 : pt.probability,
          }))
          .sort((a, b) => a.t - b.t),
      }))
      .filter((s) => s.points.length >= 2);
  }, [series]);

  if (validSeries.length === 0) return null;

  const allTimes = validSeries.flatMap((s) => s.points.map((pt) => pt.t));
  const minT = Math.min(...allTimes);
  const maxT = Math.max(...allTimes);
  const spanT = Math.max(1, maxT - minT);

  const ceiling = manyWayChartCeiling(
    Math.max(...validSeries.slice(0, 4).flatMap((s) => s.points.map((pt) => pt.p))),
  );
  const topLabel = `${Math.round(ceiling * 100)}%`;

  // Drawn at about the size of its frame, so the labels stay readable on a phone.
  const width = phone ? 300 : 560;
  const height = 148;
  const padL = 32;
  const padR = 14;
  const padT = 12;
  const padB = 22;
  const plotW = width - padL - padR;
  const plotH = height - padT - padB;

  const xOf = (t: number) => padL + ((t - minT) / spanT) * plotW;
  const yOf = (p: number) =>
    padT + (1 - Math.max(0, Math.min(ceiling, p)) / ceiling) * plotH;

  const strokes = [
    'var(--series-1, #2563eb)',
    'var(--text-primary, #111827)',
    'var(--text-secondary, #4b5563)',
    'var(--text-muted, #9ca3af)',
  ];

  return (
    <div
      className="mt-4 rounded-xl border border-surface-border bg-surface-elevated/40 p-3"
      data-testid="atlas-category-journey-chart"
    >
      <div className="mb-2 flex flex-wrap items-center justify-between gap-2 text-xs text-text-secondary">
        <div className="flex flex-wrap items-center gap-3">
          {validSeries.slice(0, 4).map((s, idx) => (
            <span key={s.label} className="inline-flex items-center gap-1.5 font-medium text-text-primary">
              <span
                className="inline-block h-2 w-2 rounded-full"
                style={{ backgroundColor: strokes[idx % strokes.length] }}
              />
              {s.label}
            </span>
          ))}
        </div>
        {selected ? (
          <span className="font-mono text-[11px] text-text-secondary" data-testid="atlas-journey-selected-reading">
            {selected.label} · {formatProbabilityPercent(selected.probability)} ·{' '}
            {formatAtlasTimestampPT(selected.observedAt) ?? selected.observedAt}
          </span>
        ) : (
          <span className="text-[11px] text-text-muted">
            {isSettled ? 'Completed journey' : 'Tap a reading for PT time'} · 0–{topLabel}
          </span>
        )}
      </div>

      <svg
        viewBox={`0 0 ${width} ${height}`}
        className="h-36 w-full overflow-visible"
        role="img"
        aria-label={`Probability journey on a 0 to ${Math.round(ceiling * 100)} percent scale`}
      >
        {chartYTicks(ceiling).map((tick) => {
          const y = yOf(tick.pct * ceiling);
          return (
            <g key={tick.label}>
              <line
                x1={padL}
                x2={width - padR}
                y1={y}
                y2={y}
                stroke="currentColor"
                className="text-surface-border"
                strokeDasharray={tick.pct > 0 && tick.pct < 1 ? '3 3' : undefined}
              />
              <text
                x={padL - 6}
                y={y + 3}
                textAnchor="end"
                className="fill-text-muted font-mono text-[9px]"
              >
                {tick.label}
              </text>
            </g>
          );
        })}

        {validSeries.slice(0, 4).map((s, idx) => {
          const color = strokes[idx % strokes.length];
          const dParts: string[] = [];
          s.points.forEach((pt, i) => {
            const x = xOf(pt.t);
            const y = yOf(pt.p);
            if (i === 0) {
              dParts.push(`M ${x.toFixed(1)} ${y.toFixed(1)}`);
            } else {
              const prevY = yOf(s.points[i - 1].p);
              // Step line (decision 11-A) through unobserved time (#11929)
              dParts.push(`L ${x.toFixed(1)} ${prevY.toFixed(1)} L ${x.toFixed(1)} ${y.toFixed(1)}`);
            }
          });
          const first = s.points[0];
          const last = s.points[s.points.length - 1];
          return (
            <g key={s.label}>
              <path
                d={dParts.join(' ')}
                fill="none"
                stroke={color}
                strokeWidth={1.75}
              />
              {/* Hollow opening mark */}
              <circle
                cx={xOf(first.t)}
                cy={yOf(first.p)}
                r={3.5}
                fill="var(--surface-card, #ffffff)"
                stroke={color}
                strokeWidth={1.5}
                className="cursor-pointer"
                onClick={() =>
                  setSelected({
                    label: s.label,
                    probability: first.p,
                    observedAt: first.observedAt,
                  })
                }
              />
              {/* Solid recorded reading marks */}
              {s.points.slice(1).map((pt, i) => (
                <circle
                  key={`${s.label}-${i}`}
                  cx={xOf(pt.t)}
                  cy={yOf(pt.p)}
                  r={i === s.points.length - 2 ? 3.5 : 2.5}
                  fill={color}
                  // Unseen, but a thumb can land on it.
                  stroke="transparent"
                  strokeWidth={12}
                  className="cursor-pointer"
                  onClick={() =>
                    setSelected({
                      label: s.label,
                      probability: pt.p,
                      observedAt: pt.observedAt,
                    })
                  }
                />
              ))}
              {isSettled && idx === 0 && (
                <text
                  x={Math.min(width - padR, xOf(last.t) + 6)}
                  y={yOf(last.p) + 3}
                  className="fill-text-primary font-mono text-[9px] font-semibold"
                >
                  {ATLAS_STATE_COPY.wonWithCheck}
                </text>
              )}
            </g>
          );
        })}
      </svg>
    </div>
  );
}

/**
 * 1. FIELD BOARD — One bar per contestant on 0–100 with a hollow opening mark,
 * optional journey chart for the leaders, and "N more" full-field expansion.
 */
export function FieldBoard({
  meta,
  outcomes,
  journeySeries = [],
  previewCount = 6,
  showPartyPills = false,
}: {
  meta: AtlasMarketMeta;
  outcomes: AtlasCategoryOutcome[];
  journeySeries?: AtlasJourneySeries[];
  previewCount?: number;
  showPartyPills?: boolean;
}) {
  const [sheetOpen, setSheetOpen] = useState(false);
  const [expanded, setExpanded] = useState(false);
  const marketHref = useMarketHref(meta.marketId);

  const validOutcomes = cleanAtlasOutcomes(outcomes);
  const heading = formatAtlasMarketHeading(meta.marketTitle);
  const isSettled = validOutcomes.some(
    (o) => o.isWinner === true || o.settledResult === 'won',
  );
  const shownOutcomes = expanded
    ? validOutcomes
    : validOutcomes.slice(0, previewCount);
  const hiddenCount = Math.max(0, validOutcomes.length - shownOutcomes.length);
  const lead = validOutcomes[0];
  const leadP01 = lead ? normalizeProb01(lead.probability, lead.renderedPercent) : null;
  const readingPT = formatAtlasTimestampPT(lead?.observedAt ?? meta.observedAt);
  const normalizedSource = cleanAtlasSource(meta.source);
  const total = outcomeTotal(validOutcomes.length, meta);
  const fieldNote = isSettled
    ? 'Settled field'
    : total > 2
      ? `${total} contenders · one winner`
      : null;

  return (
    <article
      className="rounded-2xl border border-surface-border bg-surface-card p-5"
      data-testid="atlas-field-board"
    >
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          {meta.kicker && (
            <div className="font-mono text-[11px] font-semibold uppercase tracking-wider text-text-muted">
              {meta.kicker}
            </div>
          )}
          <h3 className="mt-0.5 text-base font-semibold leading-snug text-text-primary">
            {meta.marketId ? (
              <Link href={marketHref} className="hover:underline">
                {heading}
              </Link>
            ) : (
              heading
            )}
          </h3>
          {meta.subtitle && (
            <p className="mt-0.5 text-xs text-text-secondary">{meta.subtitle}</p>
          )}
        </div>
        <button
          type="button"
          onClick={() => setSheetOpen(true)}
          aria-label={`Details for ${heading}`}
          data-testid="atlas-details-trigger"
          className="inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-full border border-surface-border text-xs font-semibold text-text-secondary hover:bg-surface-elevated hover:text-text-primary"
        >
          ⓘ
        </button>
      </div>

      {meta.updateInterrupted && (
        <div
          className="mt-2 rounded-lg border border-surface-border bg-surface-elevated px-3 py-1.5 text-xs text-text-secondary"
          data-testid="atlas-update-interrupted"
        >
          {ATLAS_STATE_COPY.updateInterrupted}
          {readingPT ? ` · last reading ${readingPT}` : ''}
        </div>
      )}

      <div className="mt-4 space-y-2.5">
        {validOutcomes.length === 0 && meta.loading && (
          <div className="py-4 text-xs text-text-muted">{ATLAS_STATE_COPY.loading}</div>
        )}
        {shownOutcomes.map((o, idx) => {
          const p01 = normalizeProb01(o.probability, o.renderedPercent);
          const pctLabel = formatOutcomePercent(o);
          const open01 = normalizeProb01(o.openingProbability, o.renderedOpening);
          const pLetter = showPartyPills ? partyLetter(o.party) : null;
          const pClass = showPartyPills ? partyBadgeClass(o.party) : null;
          const won = o.isWinner === true || o.settledResult === 'won';
          const unavailable = o.settledResult === 'unavailable';
          const lost =
            !won &&
            !unavailable &&
            (isSettled || o.isWinner === false || o.settledResult === 'lost');

          return (
            <div
              key={o.id ?? `${o.label}-${idx}`}
              className="space-y-1"
              data-testid="atlas-field-board-row"
            >
              <div className="flex items-baseline justify-between gap-2 text-sm">
                <div className="flex min-w-0 items-center gap-2">
                  {pLetter && pClass && (
                    <span
                      className={`inline-flex h-5 w-5 shrink-0 items-center justify-center rounded text-[11px] font-bold ${pClass}`}
                    >
                      {pLetter}
                    </span>
                  )}
                  <span className="truncate font-medium text-text-primary">{o.label}</span>
                </div>
                <span className="shrink-0 font-mono text-sm font-semibold tabular-nums text-text-primary">
                  {meta.loading ? (
                    <span className="text-xs font-normal text-text-muted">
                      {ATLAS_STATE_COPY.loading}
                    </span>
                  ) : unavailable ? (
                    <span className="font-sans text-xs font-normal text-text-secondary">
                      {ATLAS_STATE_COPY.resultUnavailable}
                    </span>
                  ) : won ? (
                    <span>{ATLAS_STATE_COPY.wonWithCheck}</span>
                  ) : lost ? (
                    <span className="text-text-secondary">{ATLAS_STATE_COPY.lostWithCross}</span>
                  ) : pctLabel !== null ? (
                    pctLabel
                  ) : (
                    <span className="font-sans text-xs font-normal text-text-muted">
                      {ATLAS_STATE_COPY.noRecentPrice}
                    </span>
                  )}
                </span>
              </div>
              <div className="relative h-2 w-full overflow-hidden rounded-full bg-surface-elevated">
                {!meta.loading && !won && !lost && !unavailable && p01 !== null && (
                  <div
                    className="h-full rounded-full bg-[var(--series-1,#2563eb)]"
                    style={{ width: `${Math.max(1, Math.min(100, p01 * 100))}%` }}
                  />
                )}
                {open01 !== null && (
                  <span
                    title="Opening probability"
                    aria-label="Opening mark"
                    className="absolute top-1/2 h-2.5 w-2.5 -translate-x-1/2 -translate-y-1/2 rounded-full border border-text-primary bg-surface-card"
                    style={{ left: `${Math.max(2, Math.min(98, open01 * 100))}%` }}
                  />
                )}
              </div>
            </div>
          );
        })}
      </div>

      {hiddenCount > 0 ? (
        <button
          type="button"
          onClick={() => setExpanded(true)}
          className="mt-3 text-xs font-medium text-accent-brand hover:underline"
          data-testid="atlas-field-board-more"
        >
          {hiddenCount} more ›
        </button>
      ) : (
        <MoreOnMarketPage meta={meta} href={marketHref} />
      )}

      {journeySeries.length > 0 && (
        <AtlasCategoryJourneyChart series={journeySeries} isSettled={isSettled} />
      )}

      {(fieldNote || readingPT) && (
        <div className="mt-3 flex flex-wrap items-center justify-between gap-2 border-t border-surface-border pt-2.5 text-[11px] text-text-muted">
          <span>{fieldNote}</span>
          {readingPT && <span className="font-mono">reading {readingPT}</span>}
        </div>
      )}

      <AtlasDetailsSheet
        open={sheetOpen}
        onClose={() => setSheetOpen(false)}
        subjectName={lead?.label ?? heading}
        marketTitle={heading}
        isSettled={isSettled}
        settledResult={
          lead?.isWinner === true || lead?.settledResult === 'won'
            ? 'won'
            : isSettled
              ? 'lost'
              : null
        }
        openingProbability={
          lead ? normalizeProb01(lead.openingProbability, lead.renderedOpening) : null
        }
        renderedOpening={lead?.renderedOpening ?? null}
        openingObservedAt={lead?.openingObservedAt ?? null}
        lastProbability={leadP01}
        renderedLast={lead?.renderedPercent ?? null}
        lastObservedAt={lead?.observedAt ?? meta.observedAt ?? null}
        resolutionDate={meta.resolutionDate ?? null}
        settledAt={meta.settledAt ?? null}
        source={normalizedSource}
        sourceCount={meta.sourceCount ?? null}
        sourceLabels={meta.sourceLabels}
        externalId={meta.externalId ?? null}
      />
    </article>
  );
}

/**
 * 2. BINARY ROW — One row per binary (ruling 047): name, whole %, a 0–100 track,
 * a hollow opening mark, result word when settled, no verdict pill.
 */
export function BinaryRow({
  meta,
  outcome,
}: {
  meta: AtlasMarketMeta;
  outcome: AtlasCategoryOutcome;
}) {
  const [sheetOpen, setSheetOpen] = useState(false);
  const marketHref = useMarketHref(meta?.marketId);
  const cleanLabel = (outcome?.label || '').trim();
  const cleanTitle = (meta?.marketTitle || '').trim();
  if (!cleanLabel && !cleanTitle) {
    return null;
  }
  const heading = formatAtlasMarketHeading(cleanTitle || cleanLabel);
  const normalizedSource = cleanAtlasSource(meta.source);
  const p01 = normalizeProb01(outcome.probability, outcome.renderedPercent);
  const pctLabel = formatOutcomePercent(outcome);
  const open01 = normalizeProb01(outcome.openingProbability, outcome.renderedOpening);
  const won = outcome.isWinner === true || outcome.settledResult === 'won';
  const lost = outcome.isWinner === false || outcome.settledResult === 'lost';
  const voided = outcome.settledResult === 'void';
  const unavailable = outcome.settledResult === 'unavailable';
  const isSettled =
    won || lost || voided || unavailable || outcome.isSettled === true;

  return (
    <div
      className="rounded-xl border border-surface-border bg-surface-card px-4 py-3"
      data-testid="atlas-binary-row"
    >
      <div className="flex items-baseline justify-between gap-3">
        <div className="min-w-0 flex-1">
          {meta.kicker && (
            <div className="font-mono text-[10px] font-semibold uppercase tracking-wider text-text-muted">
              {meta.kicker}
            </div>
          )}
          <div className="text-sm font-medium leading-snug text-text-primary">
            {meta.marketId ? (
              <Link href={marketHref} className="hover:underline">
                {heading}
              </Link>
            ) : (
              heading
            )}
          </div>
          {meta.subtitle && (
            <div className="mt-0.5 text-xs text-text-secondary">{meta.subtitle}</div>
          )}
        </div>

        <div className="flex shrink-0 items-center gap-2">
          <span className="font-mono text-sm font-semibold tabular-nums text-text-primary">
            {meta.loading ? (
              <span className="font-sans text-xs font-normal text-text-muted">
                {ATLAS_STATE_COPY.loading}
              </span>
            ) : voided ? (
              <span>{ATLAS_STATE_COPY.voided}</span>
            ) : unavailable ? (
              <span className="font-sans text-xs font-normal text-text-secondary">
                {ATLAS_STATE_COPY.resultUnavailable}
              </span>
            ) : won ? (
              <span>{ATLAS_STATE_COPY.wonWithCheck}</span>
            ) : lost ? (
              <span className="text-text-secondary">{ATLAS_STATE_COPY.lostWithCross}</span>
            ) : isSettled ? (
              <span className="font-sans text-xs font-normal text-text-secondary">
                {ATLAS_STATE_COPY.resultUnavailable}
              </span>
            ) : pctLabel !== null ? (
              pctLabel
            ) : (
              <span className="font-sans text-xs font-normal text-text-muted">
                {ATLAS_STATE_COPY.noRecentPrice}
              </span>
            )}
          </span>
          <button
            type="button"
            onClick={() => setSheetOpen(true)}
            aria-label={`Details for ${heading}`}
            data-testid="atlas-details-trigger"
            className="inline-flex h-6 w-6 items-center justify-center rounded-full border border-surface-border text-[11px] text-text-secondary hover:bg-surface-elevated hover:text-text-primary"
          >
            ⓘ
          </button>
        </div>
      </div>

      <div className="relative mt-2 h-2 w-full overflow-hidden rounded-full bg-surface-elevated">
        {!meta.loading && !isSettled && p01 !== null && (
          <div
            className="h-full rounded-full bg-[var(--series-1,#2563eb)]"
            style={{ width: `${Math.max(1, Math.min(100, p01 * 100))}%` }}
          />
        )}
        {open01 !== null && (
          <span
            title="Opening probability"
            aria-label="Opening mark"
            className="absolute top-1/2 h-2.5 w-2.5 -translate-x-1/2 -translate-y-1/2 rounded-full border border-text-primary bg-surface-card"
            style={{ left: `${Math.max(2, Math.min(98, open01 * 100))}%` }}
          />
        )}
      </div>

      <MoreOnMarketPage meta={meta} href={marketHref} />

      <AtlasDetailsSheet
        open={sheetOpen}
        onClose={() => setSheetOpen(false)}
        subjectName={cleanLabel || heading}
        marketTitle={heading}
        isSettled={isSettled}
        settledResult={won ? 'won' : lost ? 'lost' : null}
        openingProbability={open01}
        renderedOpening={outcome.renderedOpening ?? null}
        openingObservedAt={outcome.openingObservedAt ?? null}
        lastProbability={p01}
        renderedLast={outcome.renderedPercent ?? null}
        lastObservedAt={outcome.observedAt ?? meta.observedAt ?? null}
        resolutionDate={meta.resolutionDate ?? null}
        settledAt={meta.settledAt ?? null}
        source={normalizedSource}
        sourceCount={meta.sourceCount ?? null}
        sourceLabels={meta.sourceLabels}
        externalId={meta.externalId ?? null}
      />
    </div>
  );
}

/**
 * 3. THRESHOLD LADDER CARD — Rungs in threshold or date order, unconnected dots
 * on 0–100 + "Independent chances · do not add to 100". Never subtracts rungs.
 */
export function ThresholdLadderCard({
  meta,
  rungs,
  reportedActualLabel,
}: {
  meta: AtlasMarketMeta;
  rungs: AtlasCategoryOutcome[];
  reportedActualLabel?: string | null;
}) {
  const [sheetOpen, setSheetOpen] = useState(false);
  const marketHref = useMarketHref(meta.marketId);
  const validRungs = cleanAtlasOutcomes(rungs);
  const parts = rowParts(validRungs);
  const heading = formatAtlasMarketHeading(meta.marketTitle);
  const lead = validRungs[0];
  const readingPT = formatAtlasTimestampPT(lead?.observedAt ?? meta.observedAt);
  const normalizedSource = cleanAtlasSource(meta.source);

  return (
    <article
      className="rounded-2xl border border-surface-border bg-surface-card p-5"
      data-testid="atlas-threshold-ladder"
    >
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          {meta.kicker && (
            <div className="font-mono text-[11px] font-semibold uppercase tracking-wider text-text-muted">
              {meta.kicker}
            </div>
          )}
          <h3 className="mt-0.5 text-base font-semibold leading-snug text-text-primary">
            {meta.marketId ? (
              <Link href={marketHref} className="hover:underline">
                {heading}
              </Link>
            ) : (
              heading
            )}
          </h3>
          <p className="mt-0.5 text-xs text-text-secondary">
            {ATLAS_STATE_COPY.independentChancesLabel}
          </p>
        </div>
        <button
          type="button"
          onClick={() => setSheetOpen(true)}
          aria-label={`Details for ${heading}`}
          data-testid="atlas-details-trigger"
          className="inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-full border border-surface-border text-xs font-semibold text-text-secondary hover:bg-surface-elevated hover:text-text-primary"
        >
          ⓘ
        </button>
      </div>

      <div className="mt-4 space-y-2.5">
        {validRungs.map((r, idx) => {
          const p01 = normalizeProb01(r.probability, r.renderedPercent);
          const pctLabel = formatOutcomePercent(r);
          const won = r.isWinner === true || r.settledResult === 'won';
          const lost = r.isWinner === false || r.settledResult === 'lost';
          const unavailable =
            r.settledResult === 'unavailable' ||
            (r.isSettled === true && !won && !lost);

          return (
            <div
              key={r.id ?? `${r.label}-${idx}`}
              className={
                parts.stack
                  ? 'grid grid-cols-[minmax(0,1fr)_auto] items-center gap-x-3 gap-y-1.5 text-sm md:grid-cols-[minmax(0,1.2fr)_minmax(0,2fr)_4.5rem]'
                  : 'grid grid-cols-[minmax(0,1.2fr)_minmax(0,2fr)_4.5rem] items-center gap-3 text-sm'
              }
              data-testid="atlas-threshold-rung"
            >
              <span className={`${parts.label} font-mono text-xs font-medium text-text-primary`}>
                {r.label}
              </span>
              <div className={`${parts.track} relative h-2 w-full rounded-full bg-surface-elevated`}>
                {!meta.loading && !won && !lost && !unavailable && p01 !== null && (
                  <span
                    className="absolute top-1/2 h-3 w-3 -translate-x-1/2 -translate-y-1/2 rounded-full bg-[var(--series-1,#2563eb)]"
                    style={{ left: `${Math.max(3, Math.min(97, p01 * 100))}%` }}
                    data-testid="atlas-threshold-dot"
                  />
                )}
              </div>
              <span className="text-right font-mono text-xs font-semibold tabular-nums text-text-primary">
                {meta.loading ? (
                  <span className="font-sans font-normal text-text-muted">
                    {ATLAS_STATE_COPY.loading}
                  </span>
                ) : unavailable ? (
                  <span className="font-sans text-[11px] font-normal text-text-secondary">
                    {ATLAS_STATE_COPY.resultUnavailable}
                  </span>
                ) : won ? (
                  <span>{ATLAS_STATE_COPY.wonWithCheck}</span>
                ) : lost ? (
                  <span className="text-text-secondary">{ATLAS_STATE_COPY.lostWithCross}</span>
                ) : pctLabel !== null ? (
                  pctLabel
                ) : (
                  <span className="font-sans text-[11px] font-normal text-text-muted">
                    {ATLAS_STATE_COPY.noRecentPrice}
                  </span>
                )}
              </span>
            </div>
          );
        })}
      </div>

      <MoreOnMarketPage meta={meta} href={marketHref} />

      {reportedActualLabel && (
        <div
          className="mt-3 border-t border-surface-border pt-2.5 font-mono text-xs font-medium text-text-primary"
          data-testid="atlas-threshold-actual"
        >
          ┃ {reportedActualLabel}
        </div>
      )}

      {readingPT && (
        <div className="mt-3 border-t border-surface-border pt-2 text-right font-mono text-[11px] text-text-muted">
          reading {readingPT}
        </div>
      )}

      <AtlasDetailsSheet
        open={sheetOpen}
        onClose={() => setSheetOpen(false)}
        subjectName={lead?.label ?? heading}
        marketTitle={heading}
        lastProbability={
          lead ? normalizeProb01(lead.probability, lead.renderedPercent) : null
        }
        renderedLast={lead?.renderedPercent ?? null}
        lastObservedAt={lead?.observedAt ?? meta.observedAt ?? null}
        resolutionDate={meta.resolutionDate ?? null}
        settledAt={meta.settledAt ?? null}
        source={normalizedSource}
        sourceCount={meta.sourceCount ?? null}
        sourceLabels={meta.sourceLabels}
        externalId={meta.externalId ?? null}
      />
    </article>
  );
}

/**
 * 4. RACE CARD — A race shows one state everywhere (settled means settled).
 * Once settled, shows winner photo or initials, ✓ Won, opening chance, and settle time in PT.
 */
export function RaceCard({
  meta,
  contenders,
  settledWinner,
}: {
  meta: AtlasMarketMeta;
  contenders: AtlasCategoryOutcome[];
  settledWinner?: string | null;
}) {
  const [sheetOpen, setSheetOpen] = useState(false);
  const marketHref = useMarketHref(meta.marketId);
  const validContenders = cleanAtlasOutcomes(contenders);
  const cleanWinner = (settledWinner || '').trim() || null;
  const heading = formatAtlasMarketHeading(meta.marketTitle);
  const normalizedSource = cleanAtlasSource(meta.source);
  const winnerOutcome =
    validContenders.find((c) => c.isWinner === true || c.settledResult === 'won') ??
    (cleanWinner
      ? validContenders.find(
          (c) => c.label.trim().toLowerCase() === cleanWinner.toLowerCase(),
        ) ?? {
          label: cleanWinner,
          isWinner: true,
          settledResult: 'won' as const,
        }
      : null);
  const isSettled = Boolean(winnerOutcome);
  const lead = winnerOutcome ?? validContenders[0];
  const readingPT = formatAtlasTimestampPT(lead?.observedAt ?? meta.observedAt);
  const settledPT = formatAtlasTimestampPT(meta.settledAt);
  const hasAnyPrice = validContenders.some(
    (c) => normalizeProb01(c.probability, c.renderedPercent) !== null,
  );
  const more = outcomeTotal(0, meta);
  // The legend names only the marks this card draws.
  const marksNote = [
    validContenders.some(
      (c) => normalizeProb01(c.openingProbability, c.renderedOpening) !== null,
    ) && '○ opening',
    readingPT && `● reading ${readingPT}`,
  ]
    .filter(Boolean)
    .join(' · ');

  return (
    <article
      className="rounded-2xl border border-surface-border bg-surface-card p-4"
      data-testid="atlas-race-card"
    >
      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0">
          <div className="font-mono text-[10px] font-semibold uppercase tracking-wider text-text-muted">
            {meta.kicker ?? (isSettled ? 'RACE CARD · settled' : 'RACE CARD · open')}
          </div>
          <h4 className="mt-0.5 text-sm font-semibold text-text-primary">
            {meta.marketId ? (
              <Link href={marketHref} className="hover:underline">
                {heading}
              </Link>
            ) : (
              heading
            )}
          </h4>
        </div>
        <button
          type="button"
          onClick={() => setSheetOpen(true)}
          aria-label={`Details for ${heading}`}
          data-testid="atlas-details-trigger"
          className="inline-flex h-6 w-6 shrink-0 items-center justify-center rounded-full border border-surface-border text-[11px] text-text-secondary hover:bg-surface-elevated hover:text-text-primary"
        >
          ⓘ
        </button>
      </div>

      {isSettled && winnerOutcome ? (
        <div className="mt-3" data-testid="atlas-race-settled">
          <div className="flex items-center justify-between gap-3">
            <div className="flex min-w-0 items-center gap-2.5">
              {winnerOutcome.imageTitle ? (
                <EntityImage type="wikipedia" name={winnerOutcome.label} imageTitle={winnerOutcome.imageTitle} size={32} />
              ) : winnerOutcome.imageUrl ? (
                // eslint-disable-next-line @next/next/no-img-element
                <img
                  src={winnerOutcome.imageUrl}
                  alt={winnerOutcome.label}
                  className="h-8 w-8 shrink-0 rounded-full object-cover"
                />
              ) : (
                <span
                  className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-full border border-surface-border bg-surface-elevated font-mono text-xs font-semibold text-text-primary"
                  data-testid="atlas-race-initials"
                >
                  {initialsFromName(winnerOutcome.label)}
                </span>
              )}
              <span className="truncate text-sm font-semibold text-text-primary">
                {winnerOutcome.label}
              </span>
            </div>
            <span className="shrink-0 font-mono text-xs font-semibold text-text-primary">
              {ATLAS_STATE_COPY.wonWithCheck}
            </span>
          </div>
          <div className="mt-2 font-mono text-[11px] text-text-secondary">
            {heading}
            {normalizeProb01(
              winnerOutcome.openingProbability,
              winnerOutcome.renderedOpening,
            ) !== null
              ? ` · opening ${formatProbabilityPercent(
                  normalizeProb01(
                    winnerOutcome.openingProbability,
                    winnerOutcome.renderedOpening,
                  )!,
                )}`
              : ''}
            {settledPT ? ` · settled ${settledPT}` : ''}
          </div>
        </div>
      ) : !hasAnyPrice && !meta.loading ? (
        <div
          className="mt-3 text-xs text-text-muted"
          data-testid="atlas-race-no-recent-probability"
        >
          {ATLAS_STATE_COPY.noRecentPrice}
        </div>
      ) : (
        <div className="mt-3 space-y-2">
          {validContenders.map((c, idx) => {
            const p01 = normalizeProb01(c.probability, c.renderedPercent);
            const pctLabel = formatOutcomePercent(c);
            const open01 = normalizeProb01(c.openingProbability, c.renderedOpening);
            const pLetter = partyLetter(c.party ?? c.label);
            const pClass = partyBadgeClass(c.party ?? c.label);

            return (
              <div key={c.id ?? `${c.label}-${idx}`} className="space-y-1">
                <div className="flex items-baseline justify-between gap-2 text-xs">
                  <div className="flex min-w-0 items-center gap-1.5">
                    {idx === 0 && c.imageTitle && (
                      <EntityImage type="wikipedia" name={c.label} imageTitle={c.imageTitle} size={20} showFallback={false} />
                    )}
                    {pLetter && pClass && (
                      <span
                        className={`inline-flex h-4 w-4 shrink-0 items-center justify-center rounded text-[10px] font-bold ${pClass}`}
                      >
                        {pLetter}
                      </span>
                    )}
                    <span className="truncate font-medium text-text-primary">
                      {c.label}
                    </span>
                  </div>
                  <span className="shrink-0 font-mono text-xs font-semibold tabular-nums text-text-primary">
                    {meta.loading
                      ? ATLAS_STATE_COPY.loading
                      : pctLabel ?? ATLAS_STATE_COPY.noRecentPrice}
                  </span>
                </div>
                <div className="relative h-1.5 w-full overflow-hidden rounded-full bg-surface-elevated">
                  {!meta.loading && p01 !== null && (
                    <div
                      className="h-full rounded-full bg-[var(--series-1,#2563eb)]"
                      style={{ width: `${Math.max(1, Math.min(100, p01 * 100))}%` }}
                    />
                  )}
                  {open01 !== null && (
                    <span
                      className="absolute top-1/2 h-2 w-2 -translate-x-1/2 -translate-y-1/2 rounded-full border border-text-primary bg-surface-card"
                      style={{ left: `${Math.max(2, Math.min(98, open01 * 100))}%` }}
                    />
                  )}
                </div>
              </div>
            );
          })}
          <div className="flex items-center justify-between pt-1 font-mono text-[10px] text-text-muted">
            <span>{marksNote}</span>
            {meta.marketId && (
              <Link
                href={marketHref}
                className="text-text-secondary hover:text-text-primary"
              >
                {more > 0 ? `${more} more ›` : '›'}
              </Link>
            )}
          </div>
        </div>
      )}

      <AtlasDetailsSheet
        open={sheetOpen}
        onClose={() => setSheetOpen(false)}
        subjectName={lead?.label ?? heading}
        marketTitle={heading}
        isSettled={isSettled}
        settledResult={isSettled ? 'won' : null}
        openingProbability={
          lead ? normalizeProb01(lead.openingProbability, lead.renderedOpening) : null
        }
        renderedOpening={lead?.renderedOpening ?? null}
        openingObservedAt={lead?.openingObservedAt ?? null}
        lastProbability={
          lead ? normalizeProb01(lead.probability, lead.renderedPercent) : null
        }
        renderedLast={lead?.renderedPercent ?? null}
        lastObservedAt={lead?.observedAt ?? meta.observedAt ?? null}
        resolutionDate={meta.resolutionDate ?? null}
        settledAt={meta.settledAt ?? null}
        source={normalizedSource}
        sourceCount={meta.sourceCount ?? null}
        sourceLabels={meta.sourceLabels}
        externalId={meta.externalId ?? null}
      />
    </article>
  );
}

/**
 * 5. BUCKET DISTRIBUTION — Exclusive buckets in numeric order with the venue's
 * exact edges on 0–100. Headline is the leading bucket with its edges ("62–63°F
 * most likely · 34%"), never a derived temperature, midpoint, or "modal outcome".
 */
export function BucketDistribution({
  meta,
  buckets,
  guardFailed = false,
  stationContextLabel = null,
}: {
  meta: AtlasMarketMeta;
  buckets: AtlasCategoryOutcome[];
  guardFailed?: boolean;
  stationContextLabel?: string | null;
}) {
  const [sheetOpen, setSheetOpen] = useState(false);
  const [showAllRanges, setShowAllRanges] = useState(false);
  const marketHref = useMarketHref(meta.marketId);

  const validBuckets = useMemo(() => cleanAtlasOutcomes(buckets), [buckets]);
  const parts = rowParts(validBuckets);
  const heading = formatAtlasMarketHeading(meta.marketTitle);
  const normalizedSource = cleanAtlasSource(meta.source);
  const settledBucket = validBuckets.find(
    (b) => b.isWinner === true || b.settledResult === 'won',
  );
  const isSettled = Boolean(settledBucket);

  const peakBucket = useMemo(() => {
    if (guardFailed || isSettled) return null;
    let best: AtlasCategoryOutcome | null = null;
    let bestP = -1;
    for (const b of validBuckets) {
      const p = normalizeProb01(b.probability, b.renderedPercent);
      if (p !== null && p > bestP) {
        bestP = p;
        best = b;
      }
    }
    return best;
  }, [validBuckets, guardFailed, isSettled]);

  const peakPct = peakBucket ? formatOutcomePercent(peakBucket) : null;
  const headlineIsARange = !guardFailed && (isSettled || Boolean(peakBucket && peakPct));
  const readingPT = formatAtlasTimestampPT(
    peakBucket?.observedAt ?? settledBucket?.observedAt ?? meta.observedAt,
  );

  // Split low-probability tail buckets (< 2%) when there are > 7 buckets and not expanded.
  const canCollapseTail = !showAllRanges && !guardFailed && validBuckets.length > 7;
  const mainBuckets = canCollapseTail
    ? validBuckets.filter((b) => {
        const p = normalizeProb01(b.probability, b.renderedPercent);
        return (
          b === peakBucket ||
          b.isWinner === true ||
          (p !== null && p >= 0.02)
        );
      })
    : validBuckets;
  const tailBuckets = canCollapseTail
    ? validBuckets.filter((b) => !mainBuckets.includes(b))
    : [];

  return (
    <article
      className="rounded-2xl border border-surface-border bg-surface-card p-5"
      data-testid="atlas-bucket-distribution"
    >
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <div className="font-mono text-[10px] font-semibold uppercase tracking-wider text-text-muted">
            {meta.kicker ?? `BUCKET DISTRIBUTION · ${heading}`}
          </div>
          {/* "53 seats most likely" says nothing until the card says of what. */}
          {meta.kicker && headlineIsARange && (
            <p className="mt-0.5 text-sm font-semibold leading-snug text-text-primary">
              {meta.marketId ? (
                <Link href={marketHref} className="hover:underline">
                  {heading}
                </Link>
              ) : (
                heading
              )}
            </p>
          )}
          {!guardFailed && isSettled && settledBucket ? (
            <h3
              className="mt-1 font-mono text-lg font-semibold text-text-primary"
              data-testid="atlas-bucket-headline"
            >
              {settledBucket.label} · {ATLAS_STATE_COPY.wonWithCheck}
            </h3>
          ) : !guardFailed && peakBucket && peakPct ? (
            <h3
              className="mt-1 font-mono text-lg font-semibold text-text-primary"
              data-testid="atlas-bucket-headline"
            >
              {peakBucket.label} most likely · {peakPct}
            </h3>
          ) : (
            <h3 className="mt-1 text-base font-semibold text-text-primary">
              {heading}
            </h3>
          )}
        </div>
        <div className="flex shrink-0 items-center gap-2">
          {readingPT && (
            <span className="font-mono text-[11px] text-text-muted">
              reading {readingPT}
            </span>
          )}
          <button
            type="button"
            onClick={() => setSheetOpen(true)}
            aria-label={`Details for ${heading}`}
            data-testid="atlas-details-trigger"
            className="inline-flex h-7 w-7 items-center justify-center rounded-full border border-surface-border text-xs font-semibold text-text-secondary hover:bg-surface-elevated hover:text-text-primary"
          >
            ⓘ
          </button>
        </div>
      </div>

      <div className="mt-4 space-y-2">
        {(mainBuckets.length > 0 ? mainBuckets : validBuckets).map((b, idx) => {
          const p01 = normalizeProb01(b.probability, b.renderedPercent);
          const pctLabel = formatOutcomePercent(b);
          const won = b.isWinner === true || b.settledResult === 'won';
          const unavailable = b.settledResult === 'unavailable';

          return (
            <div
              key={b.id ?? `${b.label}-${idx}`}
              className={
                parts.stack
                  ? 'grid grid-cols-[minmax(0,1fr)_auto] items-center gap-x-3 gap-y-1.5 text-xs md:grid-cols-[minmax(0,1.1fr)_minmax(0,2fr)_3.5rem]'
                  : 'grid grid-cols-[minmax(0,1.1fr)_minmax(0,2fr)_3.5rem] items-center gap-3 text-xs'
              }
              data-testid="atlas-bucket-row"
            >
              <span className={`${parts.label} font-mono font-medium text-text-primary`}>
                {b.label}
              </span>
              <div className={`${parts.track} h-2 w-full overflow-hidden rounded-full bg-surface-elevated`}>
                {!meta.loading && !b.notOffered && !unavailable && !guardFailed && p01 !== null && (
                  <div
                    className="h-full rounded-full bg-[var(--series-1,#2563eb)]"
                    style={{ width: `${Math.max(1, Math.min(100, p01 * 100))}%` }}
                  />
                )}
              </div>
              <span className="text-right font-mono font-semibold tabular-nums text-text-primary">
                {meta.loading ? (
                  <span className="font-sans font-normal text-text-muted">
                    {ATLAS_STATE_COPY.loading}
                  </span>
                ) : b.notOffered ? (
                  <span className="font-sans font-normal text-text-muted">
                    not offered
                  </span>
                ) : unavailable ? (
                  <span className="font-sans text-[11px] font-normal text-text-secondary">
                    {ATLAS_STATE_COPY.resultUnavailable}
                  </span>
                ) : won ? (
                  <span>✓</span>
                ) : !guardFailed && pctLabel !== null ? (
                  pctLabel
                ) : guardFailed ? (
                  <span className="font-sans font-normal text-text-muted">—</span>
                ) : (
                  <span className="font-sans text-[11px] font-normal text-text-muted">
                    {ATLAS_STATE_COPY.noRecentPrice}
                  </span>
                )}
              </span>
            </div>
          );
        })}

        {tailBuckets.length > 0 && (
          <div
            className="flex flex-wrap items-baseline justify-between gap-2 pt-1 font-mono text-[11px] text-text-secondary"
            data-testid="atlas-bucket-tail-summary"
          >
            <span>{tailBuckets.map((b) => b.label).join(' · ')}</span>
            <span>
              {tailBuckets
                .map((b) => formatOutcomePercent(b) ?? '—')
                .join(' · ')}
            </span>
          </div>
        )}
      </div>

      {stationContextLabel && (
        <div className="mt-3 border-t border-surface-border pt-2 font-mono text-[11px] text-text-secondary">
          {stationContextLabel}
        </div>
      )}

      <div className="mt-3 flex items-center justify-between border-t border-surface-border pt-2.5 text-[11px] text-text-muted">
        <span>{outcomeTotal(validBuckets.length, meta)} ranges · exactly one settles</span>
        {tailBuckets.length > 0 ? (
          <button
            type="button"
            onClick={() => setShowAllRanges(true)}
            className="font-medium text-accent-brand hover:underline"
          >
            All ranges ›
          </button>
        ) : meta.marketId ? (
          <Link
            href={marketHref}
            className="font-medium text-accent-brand hover:underline"
          >
            All ranges ›
          </Link>
        ) : null}
      </div>

      <AtlasDetailsSheet
        open={sheetOpen}
        onClose={() => setSheetOpen(false)}
        subjectName={peakBucket?.label ?? settledBucket?.label ?? heading}
        marketTitle={heading}
        isSettled={isSettled}
        settledResult={isSettled ? 'won' : null}
        lastProbability={
          peakBucket
            ? normalizeProb01(peakBucket.probability, peakBucket.renderedPercent)
            : null
        }
        renderedLast={peakBucket?.renderedPercent ?? null}
        lastObservedAt={peakBucket?.observedAt ?? meta.observedAt ?? null}
        resolutionDate={meta.resolutionDate ?? null}
        settledAt={meta.settledAt ?? null}
        source={normalizedSource}
        sourceCount={meta.sourceCount ?? null}
        sourceLabels={meta.sourceLabels}
        externalId={meta.externalId ?? null}
      />
    </article>
  );
}

/**
 * 6. RELEASE CARD — Holds a bucket distribution or a threshold ladder matching
 * the venue's structure. Requires a stored release time in PT (`releaseAt`);
 * refuses to show when `releaseAt` is absent.
 */
export function ReleaseCard({
  meta,
  releaseAt,
  shape,
  outcomes,
  reportedActualLabel = null,
}: {
  meta: AtlasMarketMeta;
  releaseAt: string | null | undefined;
  shape: 'buckets' | 'ladder';
  outcomes: AtlasCategoryOutcome[];
  reportedActualLabel?: string | null;
}) {
  const releasePT = formatAtlasTimestampPT(releaseAt);
  if (!releasePT) {
    // Partial data contract: "No stored release time means the card refuses to show"
    return null;
  }

  const heading = formatAtlasMarketHeading(meta.marketTitle);

  return (
    <div className="space-y-2" data-testid="atlas-release-card">
      <div className="flex flex-wrap items-center justify-between gap-2 rounded-t-2xl border border-b-0 border-surface-border bg-surface-elevated/60 px-5 py-2.5 text-xs">
        <span className="font-mono font-semibold text-text-primary">
          RELEASE CARD · {heading}
        </span>
        <span className="font-mono text-text-secondary" data-testid="atlas-release-time-pt">
          Release {releasePT}
        </span>
      </div>
      {shape === 'ladder' ? (
        <ThresholdLadderCard
          meta={meta}
          rungs={outcomes}
          reportedActualLabel={reportedActualLabel}
        />
      ) : (
        <BucketDistribution
          meta={meta}
          buckets={outcomes}
          stationContextLabel={
            reportedActualLabel ? `Reported ${reportedActualLabel} ┃ ✓ on its bracket · official, PT` : null
          }
        />
      )}
    </div>
  );
}
