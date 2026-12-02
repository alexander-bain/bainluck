"use client";

import Link from "next/link";
import useSWR from "swr";
import { fetchEvent, fetchEventHistory } from "@/lib/api";
import { usePageTracking, useScrollDepth, useEngagementTime } from "@/hooks";
import LoadingSpinner from "@/components/LoadingSpinner";
import ErrorMessage from "@/components/ErrorMessage";
import type { WinProbSourceMeta, ESPNHistoryPoint } from "@/lib/types";
import { sourceHex } from "@/lib/sourceColors";
import { isSettledStatus } from "@/lib/settledQuote";
import {
  formatSourceAge,
  formatSourceStamp,
  sourceIsStale,
} from "@/lib/sourceAge";
import { drawableChartSources } from "@/lib/event/chartDrawableSources";
import { isStoredOpeningChance } from "@/lib/probabilityEvidence";
import {
  EVENT_BOOT_HISTORY_HOURS,
  EVENT_BOOT_HISTORY_RANGE,
} from "@/lib/event/detailBoot";

/** Fallback source info for legacy events without win_prob_sources.
 *  Colors come from the one source-color registry (@/lib/sourceColors). */
const FALLBACK_SOURCES: Record<string, WinProbSourceMeta> = {
  betting: {
    display_name: "Betting Odds",
    type: "market",
    color: sourceHex("betting"),
    description:
      "Consensus win probability derived from sportsbook moneyline odds, aggregated across multiple sportsbooks.",
    methodology:
      "Moneyline odds from each sportsbook are converted to implied probabilities, then the vig (overround) is removed. The median probability across all reporting sportsbooks is used as the consensus.",
    attribution_url: "https://the-odds-api.com",
    attribution_name: "The Odds API",
    snapshot_count: 0,
  },
  espn: {
    display_name: "ESPN",
    type: "model",
    color: sourceHex("espn"),
    dash_pattern: "6 3",
    description:
      "ESPN's proprietary predictive model that updates on every play during live games.",
    methodology:
      "ESPN's internal win probability model, same data shown on ESPN.com game pages. Methodology is not publicly documented.",
    attribution_url: "https://www.espn.com",
    attribution_name: "ESPN",
    snapshot_count: 0,
  },
  stat_model: {
    display_name: "Bain Luck Model",
    type: "model",
    color: sourceHex("stat_model"),
    dash_pattern: "4 4",
    description:
      "An open win probability model inspired by nflfastR and Pro-Football-Reference. Uses current score, time remaining, and the pregame Vegas spread.",
    methodology:
      "Based on the methodology from Hal Stern's research and Wayne Winston's Mathletics. The final margin of victory is modeled as a normal distribution where: (1) the mean equals the current score differential plus the pregame spread scaled by remaining game fraction, and (2) the standard deviation equals a sport-specific base value (NFL: 13.45 points) multiplied by the square root of the remaining game fraction. Win probability is then P(final margin > 0) using the normal CDF.",
    attribution_url:
      "https://www.pro-football-reference.com/about/win_prob.htm",
    attribution_name: "nflfastR / PFR methodology",
    snapshot_count: 0,
  },
};

interface ModelsPageProps {
  params: { id: string };
}

export default function ModelsPage({ params }: ModelsPageProps) {
  const eventId = parseInt(params.id, 10);

  // Analytics hooks must be called before conditional returns
  usePageTracking({ pageType: 'models', pageTitle: 'Win Probability Models' });
  useScrollDepth({ pageType: 'models' });
  useEngagementTime({ pageType: 'models' });

  const { data: event, error: eventError } = useSWR(
    `/api/events/${eventId}`,
    () => fetchEvent(eventId)
  );

  const { data: historyData } = useSWR(
    event ? `/api/events/${eventId}/history` : null,
    () => fetchEventHistory(eventId)
  );

  /**
   * #8182: the SECOND read is the one that knows what the chart is drawing.
   *
   * Everything this page prints — the numbers, the counts, the legacy ESPN
   * card — comes from the untrimmed payload above and is left exactly as it
   * was. But "Shown as this line on the chart" is a claim about the CHART, and
   * the chart's first paint asks for a different payload: `hours=48` at
   * `range=since_start`, which drops the pre-kick-off half. Answering a
   * question about that plot from this page's whole-journey payload is what
   * put a green dashed swatch under Kalshi on a chart with no Kalshi line.
   *
   * Asked as a separate request rather than by moving the page onto the
   * chart's range, deliberately: that range also re-scopes `points` (604 -> 45
   * on the specimen) and can empty `espn_history`, which would silently
   * restate every count on the page and drop the legacy ESPN card — a second,
   * unmeasured change riding a footer fix. The constants are the shared ones,
   * so the URL this issues and the URL the chart issues are one expression.
   */
  const { data: chartRangeData } = useSWR(
    event
      ? `/api/events/${eventId}/history?hours=${EVENT_BOOT_HISTORY_HOURS}&range=${EVENT_BOOT_HISTORY_RANGE}`
      : null,
    () =>
      fetchEventHistory(
        eventId,
        EVENT_BOOT_HISTORY_HOURS,
        EVENT_BOOT_HISTORY_RANGE
      )
  );

  if (eventError) {
    return (
      <div className="max-w-5xl mx-auto px-4 py-8">
        <ErrorMessage message="Failed to load event" />
      </div>
    );
  }

  if (!event) {
    return (
      <div className="max-w-5xl mx-auto px-4 py-8">
        <LoadingSpinner />
      </div>
    );
  }

  // Build sources list from API data or fallbacks
  const apiSources = historyData?.win_prob_sources ?? {};
  const hasApiSources = Object.keys(apiSources).length > 0;

  /**
   * WHEN EACH SOURCE WAS LAST READ (#4970 / D132).
   *
   * This page is the one surface whose whole subject is the sources disagreeing
   * with each other, and until now it printed their numbers with no dates on
   * them. Measured on production 2026-09-11 20:14Z, `/events/15310077/models`
   * (Cubs–Pirates, live): ESPN 59.9% two cards below Kalshi 99.0%, a 39-point
   * disagreement, with ESPN's number 97 minutes old and Kalshi's 6 seconds old.
   * Nothing on the page separated them.
   *
   * The stamp comes from the hero contract, `win_probability_sources[key]
   * .updated_at`, which the API has always sent (live/034) — NOT from
   * `historyData.win_prob_sources`, which carries the descriptive metadata and
   * no time at all. So a source can legitimately have a card and no stamp
   * (the legacy ESPN fallback below is exactly that), and the render draws no
   * age rather than inventing one; see `sourceAge`'s header.
   */
  const stampFor = (key: string): string | null =>
    event.win_probability_sources?.[key]?.updated_at ?? null;

  /** #8182: the sources the chart actually strokes, read off the chart's range. */
  const drawable = drawableChartSources(chartRangeData);

  // Build the display list: always show betting, then any model sources
  const displaySources: Array<{
    key: string;
    meta: WinProbSourceMeta;
    currentValue: number | null;
    stamp: string | null;
  }> = [];

  // Betting odds (always available)
  const bettingMeta = apiSources.betting ?? FALLBACK_SOURCES.betting;
  displaySources.push({
    key: "betting",
    meta: {
      ...bettingMeta,
      snapshot_count: bettingMeta.snapshot_count ?? historyData?.points ?? 0,
    },
    currentValue: isStoredOpeningChance(event) ? null : event.current_odds?.home_probability ?? null,
    stamp: stampFor("betting"),
  });

  // Model sources from API
  if (hasApiSources) {
    for (const [key, meta] of Object.entries(apiSources)) {
      if (key === "betting") continue;
      const currentVal = event.win_probability_sources?.[key]?.value ?? null;
      displaySources.push({
        key,
        meta,
        currentValue: currentVal,
        stamp: stampFor(key),
      });
    }
  } else {
    // Legacy: check for ESPN data
    if (
      historyData?.espn_history &&
      (historyData.espn_history as ESPNHistoryPoint[]).length > 0
    ) {
      const espnFallback = FALLBACK_SOURCES.espn;
      displaySources.push({
        key: "espn",
        meta: {
          ...espnFallback,
          snapshot_count: (historyData.espn_history as ESPNHistoryPoint[])
            .length,
        },
        currentValue: event.espn?.win_probability ?? null,
        stamp: stampFor("espn"),
      });
    }
  }

  const isSettled = isSettledStatus(event.status);

  return (
    <div className="max-w-5xl mx-auto px-4 py-8 space-y-6">
      {/* Header */}
      <div>
        <Link
          href={`/events/${eventId}`}
          className="text-sm text-blue-600 hover:text-blue-800 mb-2 inline-block"
        >
          &larr; Back to {event.home_team} vs {event.away_team}
        </Link>
        <h1 className="text-xl font-bold text-text-primary">
          Win Probability Sources
        </h1>
        <p className="text-sm text-text-secondary mt-1">
          {event.home_team} vs {event.away_team} &mdash; How each source
          calculates who will win
        </p>
      </div>

      {/* Source cards */}
      {displaySources.map(({ key, meta, currentValue, stamp }) => {
        const age = formatSourceAge(stamp);
        const stale = sourceIsStale(stamp);
        const showLivePercentage = !isSettled && currentValue !== null;
        return (
        <div
          key={key}
          className="bg-surface-card rounded-lg shadow-card border border-surface-border overflow-hidden"
          data-testid="model-source-card"
          data-source={key}
          data-source-stale={!isSettled && stale ? "true" : "false"}
        >
          {/* Source header with color accent */}
          <div className="flex items-center gap-3 px-5 py-4 border-b border-surface-border">
            <div
              className="w-3 h-3 rounded-full shrink-0"
              style={{ backgroundColor: meta.color }}
            />
            <div className="flex-1 min-w-0">
              <div className="flex items-center gap-2">
                <h2 className="text-base font-semibold text-text-primary">
                  {meta.display_name}
                </h2>
                <span className="text-xs px-2 py-0.5 rounded-full bg-surface-elevated text-text-secondary">
                  {meta.type}
                </span>
              </div>
              {meta.attribution_name && meta.attribution_url && (
                <a
                  href={meta.attribution_url}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="text-xs text-blue-500 hover:text-blue-700"
                >
                  {meta.attribution_name} &rarr;
                </a>
              )}
            </div>
            {showLivePercentage && (
              <div className="text-right shrink-0" data-testid="model-source-live-pct">
                {/* A source that stopped updating half an hour ago must not be
                    set in the same ink as one that ticked six seconds ago. The
                    30-minute threshold and this muted treatment are the ones
                    the sportsbook table inside the Betting card has always
                    used — `SOURCE_STALE_AFTER_MS`, one definition, so the two
                    halves of the same page cannot disagree about "stale". */}
                <p
                  className={`text-lg font-bold ${
                    stale ? "text-text-muted" : "text-text-primary"
                  }`}
                >
                  {(currentValue * 100).toFixed(1)}%
                </p>
                <p className="text-xs text-text-muted">{event.home_team}</p>
                {/* No stamp ⇒ no line. An age is the one thing on this card a
                    reader would take on trust, so an unknown one is left blank
                    rather than guessed at (notice 34 puts the exact time in the
                    tooltip and keeps the body to the short form). */}
                {age && (
                  <p
                    className="text-xs text-text-muted tabular-nums"
                    data-testid="model-source-age"
                    data-source={key}
                    title={formatSourceStamp(stamp) ?? undefined}
                  >
                    {age}
                  </p>
                )}
              </div>
            )}
          </div>

          {/* Description + methodology */}
          <div className="px-5 py-4 space-y-3">
            {meta.description && (
              <p className="text-sm text-text-secondary">{meta.description}</p>
            )}
            {meta.methodology && (
              <div>
                <h3 className="text-xs font-semibold text-text-muted uppercase tracking-wide mb-1">
                  Methodology
                </h3>
                <p className="text-sm text-text-secondary">{meta.methodology}</p>
              </div>
            )}
            {meta.snapshot_count > 0 && (
              <p className="text-xs text-text-muted" data-testid="model-source-count">
                {/* #8182: the count is rendered, so it agrees with itself —
                    "1 data points" was printing on the specimen. */}
                {meta.snapshot_count} data point
                {meta.snapshot_count === 1 ? "" : "s"} captured for this event
              </p>
            )}
          </div>

          {/* Chart line preview — #8182: only for a source the chart draws.
              This strip is not decoration, it is an assertion: it names a line,
              gives its dash pattern, and sends the reader to the chart to find
              it. On the specimen it said that of Kalshi, whose series is one
              point in the range the chart shows and is therefore stroked as
              nothing at all. `drawableChartSources` answers off the chart's own
              payload; an unknown answer draws no strip, so the page under-claims
              rather than pointing at a line that is not there. */}
          {drawable.has(key) && (
          <div
            className="px-5 py-3 bg-surface-secondary border-t border-surface-border flex items-center gap-2"
            data-testid="model-source-chart-key"
            data-source={key}
          >
            <svg width="30" height="4" className="shrink-0">
              <line
                x1="0"
                y1="2"
                x2="30"
                y2="2"
                stroke={meta.color}
                strokeWidth="2.5"
                strokeDasharray={meta.dash_pattern ?? undefined}
              />
            </svg>
            <span className="text-xs text-text-muted">
              Shown as this line on the chart
            </span>
          </div>
          )}
        </div>
        );
      })}

      {/* Explanation footer */}
      <div className="bg-blue-50 rounded-lg p-4 text-sm text-blue-800">
        <p className="font-medium mb-1">Why show multiple sources?</p>
        <p className="text-blue-600">
          Market-implied probabilities (betting odds) reflect where real money
          is positioned. Model-based probabilities compute win chances from game
          state alone. When these diverge, it often means the market is pricing
          in information the model doesn&apos;t have (like injuries or momentum),
          or the model is reacting faster to score changes.
        </p>
      </div>
    </div>
  );
}
