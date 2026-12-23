"use client";

import { useEffect, useMemo, useState } from "react";
import { fetchFuturesHistory } from "@/lib/api";
import type { ChampionshipPathEntry, TeamFutureItem } from "@/lib/api";
import type { FuturesOutcomeHistory } from "@/lib/types";
import { pickJourneyFuture } from "@/lib/teamSeasonJourney";
import { journeyRangeLabel } from "@/lib/teamSeason";
import { teamTextColor } from "@/lib/teamColors";
import { formatProbabilityPercent } from "@/lib/probabilityDisplay";
import { decidedHeadlineText } from "@/lib/teamHeadline";
import { FuturesChart } from "@/components/FuturesChart";
import { FailedReadNotice } from "@/components/FailedReadNotice";

// ---------------------------------------------------------------------------
// Season journey (L2-162). One line — the team's championship (or best
// available) probability from opening day → today — drawn by the consolidated
// FuturesChart: fixed 0–100% axis, no smoothing (straight segments), team color.
// The team's year as one picture. Renders nothing until it has ≥2 real points,
// so a team with no season-long history never shows an empty frame.
// ---------------------------------------------------------------------------

// ~6 months back covers opening day → today for the in-season leagues; the
// backend auto-extends further when the series is sparse.
const SEASON_HOURS = 24 * 180;

export function TeamSeasonJourney({
  futures,
  championshipPath,
  teamColor,
  season,
}: {
  futures: TeamFutureItem[];
  // The page's championship path — the journey charts the hero's own market
  // when it has one (#9569), so chart and headline answer one question.
  championshipPath?: ChampionshipPathEntry[] | null;
  teamColor: string | null;
  // Season string (e.g. "2026-27") from the team payload (#242) — prefixes the
  // header range label. Absent/null for leagues without a modeled season.
  season?: string | null;
}) {
  const pick = useMemo(
    () => pickJourneyFuture(futures, championshipPath),
    [futures, championshipPath],
  );
  const pickMarketId = pick?.marketId ?? null;
  const pickOutcomeId = pick?.outcomeId ?? null;
  const [outcome, setOutcome] = useState<FuturesOutcomeHistory | null>(null);
  const [loaded, setLoaded] = useState(false);
  const [loadError, setLoadError] = useState(false);
  const [retryKey, setRetryKey] = useState(0);

  useEffect(() => {
    if (pickMarketId === null || pickOutcomeId === null) {
      setOutcome(null);
      setLoadError(false);
      setLoaded(true);
      return;
    }
    const controller = new AbortController();
    setLoaded(false);
    setLoadError(false);
    fetchFuturesHistory(
      pickMarketId,
      SEASON_HOURS,
      pickOutcomeId,
      undefined,
      undefined,
      { signal: controller.signal, maxRetries: 0 },
    )
      .then((res) => {
        if (controller.signal.aborted) return;
        // The endpoint may return the whole field even with outcome_id set —
        // filter to the team's line so the chart draws exactly one series.
        const mine =
          res.outcomes.find((o) => o.outcome_id === pickOutcomeId) ??
          (res.outcomes.length === 1 ? res.outcomes[0] : null);
        setOutcome(mine ?? null);
      })
      .catch((err: unknown) => {
        if (!controller.signal.aborted) {
          setOutcome(null);
          // #14002 standing ruling 5: chart timeouts (HTTP 504) render nothing
          // rather than claiming a broken load state or sparse history.
          const status = (err as { status?: number } | null)?.status;
          setLoadError(status !== 504);
        }
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoaded(true);
      });
    return () => {
      controller.abort();
    };
  }, [pickMarketId, pickOutcomeId, retryKey]);

  const realPoints = outcome
    ? outcome.history.filter((p) => p.probability !== null).length
    : 0;

  if (pick && loaded && loadError) {
    return (
      <section className="mb-8">
        <h2 className="text-xs font-medium text-text-secondary uppercase tracking-wide mb-4">
          Season Journey
        </h2>
        <FailedReadNotice
          compact
          message="Couldn't load."
          onRetry={() => setRetryKey((n) => n + 1)}
        />
      </section>
    );
  }

  // Don't render an empty frame: need a pick, a loaded response, and ≥2 points.
  if (!pick || !loaded || !outcome || realPoints < 2) return null;

  const colorMap = teamColor
    ? new Map<number, string>([[outcome.outcome_id, teamColor]])
    : undefined;
  // #7710 — the journey's current number obeys the boundary rule too. It is the
  // SAME market as the page headline (the path's market and number when the page
  // has a path, #9569; `pickJourneyFuture`'s fallback when it does not), so a
  // bare round here would have printed `0%` a few hundred pixels under a
  // headline printing `<1%` for one probability. The chart's Y axis is a scale,
  // not a claim about an outcome, and is deliberately left alone.
  //
  // #11493 — and a decided line prints the hero's verdict ("Out"), not the
  // 0.001 its eliminated leg still trades at. The history above it is real and
  // stays drawn; only the "now" number was a claim.
  const currentPct = pick.state
    ? decidedHeadlineText(pick.state)
    : pick.probability !== null
      ? formatProbabilityPercent(pick.probability, { open: true })
      : null;

  return (
    <section className="mb-8">
      <h2 className="text-xs font-medium text-text-secondary uppercase tracking-wide mb-4">
        Season Journey
      </h2>
      <div className="bg-surface-card border border-surface-border rounded-card p-5">
        <div className="flex items-baseline gap-2 mb-3 flex-wrap">
          <span className="text-[15px] font-semibold text-text-primary">
            {pick.marketName}
          </span>
          <span className="text-xs text-text-muted">
            {journeyRangeLabel(season)}
          </span>
          {currentPct !== null && (
            <span
              className={`ml-auto ${pick.state ? "" : "font-mono "}font-bold text-lg tabular-nums${
                pick.state === "eliminated" ? " text-text-muted" : ""
              }`}
              style={
                pick.state === "eliminated"
                  ? undefined
                  : { color: teamTextColor(teamColor) || undefined }
              }
            >
              {currentPct}
            </span>
          )}
        </div>
        <FuturesChart
          historyData={[outcome]}
          selectedOutcomes={new Set([outcome.outcome_id])}
          outcomeColors={colorMap}
          fixedYAxis
          fieldCeiling
          allowZoom
          showLegend={false}
          height={220}
        />
      </div>
    </section>
  );
}
