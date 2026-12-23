'use client';

import { formatDeclaredOrInstantDate, isDeclaredCalendarDay } from '@/lib/gameTimeLabel';

/**
 * Shared state wording and formatting helpers for the event-page and futures-page
 * atlas adoption (#883, #11974).
 *
 * Rulings built to:
 * - #11929: solid line through unobserved time, no gap call-outs.
 * - #11995 (decision 6-A): one-winner fields normalized server-side inside existing
 *   guards; the page prints the server's numbers and never normalizes on the client;
 *   independent sets are never normalized.
 * - #11990: whole numbers by default; one decimal where DNPL-fed and fast-moving.
 * - NOW #11852 decisions 10, 11, 12: "No recent probability" (ruling 10-C),
 *   step lines (11-A), keep all production features (12-A).
 */
export const ATLAS_STATE_COPY = {
  loading: 'Loading',
  updateInterrupted: 'Update interrupted',
  postponed: 'Postponed',
  voided: 'Void',
  noRecentPrice: 'No recent probability',
  won: 'Won',
  lost: 'Lost',
  wonWithCheck: '✓ Won',
  lostWithCross: '✗ Lost',
  resultUnavailable: 'Result unavailable',
  independentChancesLabel: 'Independent chances · do not add to 100',
} as const;

type AtlasSearchParams =
  | { get?: (key: string) => string | null }
  | URLSearchParams
  | string
  | null;

function readAtlasParam(searchParams?: AtlasSearchParams): string | null {
  if (!searchParams) return null;
  if (typeof searchParams === 'string') {
    const params = new URLSearchParams(
      searchParams.startsWith('?') ? searchParams.slice(1) : searchParams,
    );
    return params.get('atlas');
  }
  if (typeof searchParams.get === 'function') return searchParams.get('atlas');
  return null;
}

/** `?atlas=1`: this reader asked for the redesign. */
export function resolveAtlasOptIn(searchParams?: AtlasSearchParams): boolean {
  const val = readAtlasParam(searchParams);
  return val === '1' || val === 'true';
}

/** `?atlas=0`: this reader asked for the older page, where the redesign is the default. */
export function resolveAtlasOptOut(searchParams?: AtlasSearchParams): boolean {
  const val = readAtlasParam(searchParams);
  return val === '0' || val === 'false';
}

function parseIsoForPT(iso: string | null | undefined): Date | null {
  if (!iso || typeof iso !== 'string') return null;
  const trimmed = iso.trim();
  if (!trimmed) return null;
  // Bare YYYY-MM-DD dates are anchored at noon UTC so America/Los_Angeles
  // formatting never shifts them to the previous calendar day.
  const normalized = /^\d{4}-\d{2}-\d{2}$/.test(trimmed)
    ? `${trimmed}T12:00:00Z`
    : trimmed;
  const date = new Date(normalized);
  if (Number.isNaN(date.getTime())) return null;
  return date;
}

/**
 * Formats an ISO date or timestamp as a Pacific Time calendar date (e.g. "Nov 3, 2026").
 */
export function formatAtlasDatePT(iso: string | null | undefined): string | null {
  const date = parseIsoForPT(iso);
  if (!date) return null;
  const currentYear = new Date().getFullYear();
  const targetYear = Number(
    new Intl.DateTimeFormat('en-US', {
      timeZone: 'America/Los_Angeles',
      year: 'numeric',
    }).format(date),
  );
  return new Intl.DateTimeFormat('en-US', {
    timeZone: 'America/Los_Angeles',
    month: 'short',
    day: 'numeric',
    ...(targetYear !== currentYear ? { year: 'numeric' } : {}),
  }).format(date);
}

/**
 * Formats an ISO date or timestamp in Pacific Time with an explicit "PT" suffix.
 * When the input is a bare YYYY-MM-DD string, returns the calendar date in PT.
 */
/**
 * Formats an ISO date or timestamp in Pacific Time with an explicit "PT" suffix.
 * When the input is a bare YYYY-MM-DD string, returns the calendar date in PT.
 */
export function formatAtlasTimestampPT(
  iso: string | null | undefined,
  options?: { includeSeconds?: boolean },
): string | null {
  if (!iso || typeof iso !== 'string') return null;
  const trimmed = iso.trim();
  if (!trimmed) return null;
  if (/^\d{4}-\d{2}-\d{2}$/.test(trimmed)) {
    const dateOnly = parseIsoForPT(trimmed);
    if (!dateOnly) return null;
    const formattedDate = new Intl.DateTimeFormat('en-US', {
      timeZone: 'America/Los_Angeles',
      month: 'short',
      day: 'numeric',
      year: 'numeric',
    }).format(dateOnly);
    return `${formattedDate} PT`;
  }
  const date = parseIsoForPT(trimmed);
  if (!date) return null;
  const includeSeconds = options?.includeSeconds ?? false;
  const formatted = new Intl.DateTimeFormat('en-US', {
    timeZone: 'America/Los_Angeles',
    month: 'short',
    day: 'numeric',
    year: 'numeric',
    hour: 'numeric',
    minute: '2-digit',
    ...(includeSeconds ? { second: '2-digit' } : {}),
  }).format(date);
  return `${formatted} PT`;
}

/**
 * Format a market's resolution date for Atlas metadata and details sheets (#14700):
 * declared calendar days (bare YYYY-MM-DD or exact UTC midnight) render as their
 * preserved calendar day without shifting into Pacific 4 PM of the prior day;
 * non-midnight timestamps render as exact Pacific time with a "PT" suffix.
 */
export function formatAtlasScheduledResolutionPT(
  iso: string | null | undefined,
  options?: { includeSeconds?: boolean },
): string | null {
  if (!iso || typeof iso !== 'string') return null;
  const trimmed = iso.trim();
  if (!trimmed) return null;
  if (isDeclaredCalendarDay(trimmed)) {
    const formatted = formatDeclaredOrInstantDate(
      trimmed,
      { month: 'short', day: 'numeric', year: 'numeric' },
      'en-US',
    );
    return formatted || null;
  }
  return formatAtlasTimestampPT(trimmed, options);
}

/**
 * Formats an ISO date or timestamp in the reader's local timezone (or an explicit
 * IANA `timeZone`, used by tests) with its short timezone abbreviation so tapped
 * chart readings always match the chart's local x-axis clock (#12628).
 */
export function formatAtlasTimestampLocal(
  iso: string | null | undefined,
  options?: { includeSeconds?: boolean; timeZone?: string },
): string | null {
  if (!iso || typeof iso !== 'string') return null;
  const trimmed = iso.trim();
  if (!trimmed) return null;
  if (/^\d{4}-\d{2}-\d{2}$/.test(trimmed)) {
    const dateOnly = parseIsoForPT(trimmed);
    if (!dateOnly) return null;
    // Bare YYYY-MM-DD dates carry no clock and are anchored at noon UTC;
    // format in UTC so UTC+13 (e.g. Pacific/Auckland) never shifts the day.
    return new Intl.DateTimeFormat('en-US', {
      timeZone: 'UTC',
      month: 'short',
      day: 'numeric',
      year: 'numeric',
    }).format(dateOnly);
  }
  const date = parseIsoForPT(trimmed);
  if (!date) return null;
  const includeSeconds = options?.includeSeconds ?? false;
  const resolvedTz =
    options?.timeZone ?? Intl.DateTimeFormat().resolvedOptions().timeZone;
  const tzOpt = options?.timeZone ? { timeZone: options.timeZone } : {};
  if (resolvedTz === 'America/Los_Angeles') {
    const formatted = new Intl.DateTimeFormat('en-US', {
      timeZone: 'America/Los_Angeles',
      month: 'short',
      day: 'numeric',
      year: 'numeric',
      hour: 'numeric',
      minute: '2-digit',
      ...(includeSeconds ? { second: '2-digit' } : {}),
    }).format(date);
    return `${formatted} PT`;
  }
  return new Intl.DateTimeFormat('en-US', {
    ...tzOpt,
    month: 'short',
    day: 'numeric',
    year: 'numeric',
    hour: 'numeric',
    minute: '2-digit',
    ...(includeSeconds ? { second: '2-digit' } : {}),
    timeZoneName: 'short',
  }).format(date);
}

/**
 * Formats source attribution for the details sheet and footer without putting
 * venue names inside narrative sentences.
 */
export function formatAtlasAttribution(
  source: string | null | undefined,
  options?: {
    sourceCount?: number | null;
    sourceLabels?: string[];
  },
): string {
  const labels = (options?.sourceLabels ?? [])
    .map((label) => label.trim())
    .filter(Boolean);
  if (labels.length > 0) {
    return labels.join(' · ');
  }
  const count = options?.sourceCount ?? 0;
  if (count >= 2) {
    return `${count} sources`;
  }
  const normalized = (source || '').trim().toLowerCase();
  if (normalized === 'kalshi') return 'Kalshi';
  if (normalized === 'polymarket') return 'Polymarket';
  if (normalized === 'odds_api' || normalized === 'the_odds_api') {
    return 'Sportsbooks';
  }
  if (normalized === 'datagolf') return 'DataGolf';
  if (!normalized) return 'Published source';
  return source!.trim();
}

/**
 * Builds an external venue link for the details sheet when a single-venue or
 * primary source identifier is present on the market payload.
 */
export function resolveOriginalMarketUrl(params: {
  source?: string | null;
  externalId?: string | null;
}): { url: string; label: string; venueName: string } | null {
  const normalizedSource = (params.source || '').trim().toLowerCase();
  const externalId = (params.externalId || '').trim();
  if (!externalId) return null;

  if (normalizedSource === 'kalshi') {
    const seriesTicker = externalId.split('-')[0].trim();
    if (/^[A-Za-z][A-Za-z0-9_]*$/.test(seriesTicker)) {
      return {
        url: `https://kalshi.com/markets/${encodeURIComponent(seriesTicker.toLowerCase())}`,
        label: 'Original market',
        venueName: 'Kalshi',
      };
    }
    return null;
  }

  if (normalizedSource === 'polymarket') {
    if (/^[a-z0-9]+(?:-[a-z0-9]+)+$/i.test(externalId) && !/^\d+$/.test(externalId)) {
      return {
        url: `https://polymarket.com/event/${encodeURIComponent(externalId.toLowerCase())}`,
        label: 'Original market',
        venueName: 'Polymarket',
      };
    }
    return null;
  }

  return null;
}

/**
 * Formats the market name as a clean predicate heading (strips trailing question
 * mark when present, matching the atlas headline contract).
 */
export function formatAtlasMarketHeading(title: string | null | undefined): string {
  const cleaned = (title || '').trim();
  if (!cleaned) return '';
  return cleaned.replace(/\?+$/, '').trim();
}
