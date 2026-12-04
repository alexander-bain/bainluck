"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import {
  fetchGolfData,
  fetchFuturesHistory,
  fetchProgression,
  formatProbability,
} from "@/lib/api";
import type {
  GolfResponse,
  GolfTournament,
  GolfGolfer,
  GolfCurrentEvent,
  GolfMover,
  FuturesOutcomeHistory,
  FuturesHistoryPoint,
  ProgressionResponse,
} from "@/lib/types";
import {
  MAJOR_TOURNAMENTS,
  TOURNAMENT_VENUES,
  TOURNAMENT_EMOJI,
} from "@/lib/golfData";
import {
  golfCardWinFingerprint,
  golfCardWinReceipt,
  shouldRebindGolfCard,
} from "@/lib/golfCardFingerprint";
import { FuturesChart } from "@/components/FuturesChart";
import { EvolutionViewWithFallback } from "@/components/golf/GolfWinnerEvolutionChart";
import TournamentProgressionTable from "@/components/TournamentProgressionTable";
import TournamentCard from "@/components/TournamentCard";
import { GolferRow, GolfOverflowRows } from "@/components/golf/GolferRow";
import UpcomingTournaments from "@/components/golf/UpcomingTournaments";
// UX-P274 (#2672): lifted out of this file so a render test can reach it.
import { MoversStrip } from "@/components/golf/MoversStrip";
import CurrentEventBanner from "@/components/golf/CurrentEventBanner";
import { usePageTracking, useScrollDepth, useEngagementTime } from "@/hooks";
import LoadingState from "@/components/LoadingState";
import ErrorState from "@/components/ErrorState";
import { FailedReadNotice } from "@/components/FailedReadNotice";

// Tour display order for per-tour sections
const TOUR_ORDER = ["major", "pga", "dp_world", "lpga", "liv", "korn_ferry", "sunshine", "asian", "tgl"];

// UX-P185: a tournament whose tour the backend cannot evidence now arrives with
// `tour: null` instead of a guessed "pga", and buckets under the "other" key above.
// Without a label that bucket renders its raw key as a heading — "⛳ other".
const TOUR_FALLBACK_LABEL: Record<string, string> = { other: "Other Tournaments" };

// ============================================================================
// Main Page
// ============================================================================

export default function GolfPage() {
  usePageTracking({ pageType: "golf", pageTitle: "Golf Odds & Futures" });
  useScrollDepth({ pageType: "golf" });
  useEngagementTime({ pageType: "golf" });

  const [data, setData] = useState<GolfResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [modalTournament, setModalTournament] =
    useState<GolfTournament | null>(null);
  const [historyByTournament, setHistoryByTournament] = useState<
    Record<string, FuturesOutcomeHistory[]>
  >({});
  const [modalHistoryErrorKey, setModalHistoryErrorKey] = useState<string | null>(null);
  const [modalHistoryRetryKey, setModalHistoryRetryKey] = useState(0);
  const [currentEventHistory, setCurrentEventHistory] = useState<
    FuturesOutcomeHistory[] | null
  >(null);
  const [currentEventHistoryError, setCurrentEventHistoryError] = useState(false);
  const [currentEventHistoryRetryKey, setCurrentEventHistoryRetryKey] = useState(0);
  const [progressionData, setProgressionData] = useState<ProgressionResponse | null>(null);
  const [progressionError, setProgressionError] = useState(false);
  const [progressionRetryKey, setProgressionRetryKey] = useState(0);

  // Phase 1: Fetch golf data
  useEffect(() => {
    let cancelled = false;
    async function load() {
      try {
        const result = await fetchGolfData();
        if (!cancelled) {
          setData(result);
          setLoading(false);
        }
      } catch (err) {
        if (!cancelled) {
          setError(
            err instanceof Error ? err.message : "Failed to load golf data"
          );
          setLoading(false);
        }
      }
    }
    load();

    const interval = setInterval(() => {
      fetchGolfData()
        .then((r) => { if (!cancelled) setData(r); })
        .catch(() => {});
    }, 120_000);

    return () => {
      cancelled = true;
      clearInterval(interval);
    };
  }, []);

  // Phase 2: Lazy-load chart history when modal opens
  useEffect(() => {
    if (!modalTournament) {
      setModalHistoryErrorKey(null);
      return;
    }
    const key = modalTournament.key;
    if (historyByTournament[key]) {
      setModalHistoryErrorKey(null);
      return;
    }
    const marketId = modalTournament.market_ids[0];
    if (!marketId) return;

    let cancelled = false;
    setModalHistoryErrorKey(null);
    fetchFuturesHistory(marketId, 168)
      .then((h) => {
        if (cancelled) return;
        if (h?.outcomes) {
          setHistoryByTournament((prev) => ({
            ...prev,
            [key]: h.outcomes,
          }));
        }
      })
      .catch(() => {
        if (!cancelled) setModalHistoryErrorKey(key);
      });
    return () => {
      cancelled = true;
    };
  }, [modalTournament, historyByTournament, modalHistoryRetryKey]);

  // Phase 2b: Lazy-load history for current event sparkline
  useEffect(() => {
    if (!data?.current_event?.market_ids?.length) return;
    if (currentEventHistory) {
      setCurrentEventHistoryError(false);
      return;
    }
    const marketId = data.current_event.market_ids[0];
    let cancelled = false;
    setCurrentEventHistoryError(false);
    fetchFuturesHistory(marketId, 168)
      .then((h) => {
        if (cancelled) return;
        if (h?.outcomes) setCurrentEventHistory(h.outcomes);
      })
      .catch(() => {
        if (!cancelled) setCurrentEventHistoryError(true);
      });
    return () => {
      cancelled = true;
    };
  }, [data?.current_event, currentEventHistory, currentEventHistoryRetryKey]);

  // The win numbers the CARD is currently publishing for the current tournament.
  //
  // UX-P270 (#2661 / CERT-740): the progression endpoint adopts these server-side,
  // so the table's Win column and the card print the same number. That agreement
  // is only visible if the two are read from the same round of polling — and they
  // are not read together. The card refetches every 120s (above) while the
  // progression fetch below used to be one-shot (`if (progressionData) return`),
  // so the first hourly precompute to land mid-session moved the card and left the
  // table quoting the PREVIOUS card. The backend fix would have been correct and
  // the screen would still have shown two numbers.
  //
  // Fingerprinting the adopted values rather than polling on a timer keeps that
  // honest without paying for it: the progression endpoint is uncached and runs
  // several ILIKE scans, and this string changes only when a number the table
  // actually displays has changed — roughly once an hour, not every 120s.
  // UX-P271 (#2661 / CERT-746): the fingerprint above is necessary and not
  // sufficient, and the reason is the whole of CERT-746. It is computed from the
  // card response ALONE, so it says nothing about which card the table read.
  // `/api/golf` is served `max-age=300, stale-while-revalidate=60` while the
  // progression request carries no `Cache-Control` at all, so this page can be
  // rendering a card up to 360s old against a table that read a newer one — and in
  // exactly that case the fingerprint is perfectly stable, because a stale card
  // hashes to the same string every time. A fingerprint over one of two clocks
  // cannot detect that they disagree.
  //
  // So the page names the card it is holding and the endpoint binds to that exact
  // snapshot. The receipt is server-issued and opaque here: deriving it in the
  // client would mean reimplementing the participant-name normalizer, which is the
  // drift UX-P270 already had to correct once.
  const currentMarketId = data?.current_event?.market_ids?.[0] ?? null;
  const cardWinFingerprint = useMemo(() => golfCardWinFingerprint(data), [data]);
  const cardWinReceipt = useMemo(() => golfCardWinReceipt(data), [data]);

  // Receipts we have already forced a cache-bypassing card re-read for. A
  // mismatch resolves by fetching a NEWER card, which produces a new receipt and
  // therefore a new key here, so this both prevents a request loop against an
  // unresolvable snapshot and still allows a later, genuinely different mismatch
  // to converge.
  const rebindAttempted = useRef<Set<string>>(new Set());

  // Phase 2c: Fetch progression table for current tournament
  useEffect(() => {
    if (!currentMarketId) return;
    let cancelled = false;
    setProgressionError(false);
    fetchProgression(currentMarketId, 40, cardWinReceipt)
      .then((p) => {
        if (cancelled || !(p?.stages?.length >= 2)) return;
        setProgressionData(p);
        setProgressionError(false);

        // The table bound to a different card than the one on screen — the
        // snapshot was evicted from Redis (a shared LRU), or this card predates
        // the deploy. Adopting it silently is the original defect, so converge on
        // the newer card instead of leaving two numbers up.
        const applied = p.golf_card_receipt;
        if (
          !cardWinReceipt ||
          !shouldRebindGolfCard(
            cardWinReceipt,
            applied,
            rebindAttempted.current
          )
        ) {
          return;
        }
        rebindAttempted.current.add(cardWinReceipt);
        fetchGolfData(applied)
          .then((fresh) => { if (!cancelled) setData(fresh); })
          .catch(() => {});
      })
      .catch(() => {
        if (!cancelled) setProgressionError(true);
      });
    return () => {
      cancelled = true;
    };
  }, [currentMarketId, cardWinFingerprint, cardWinReceipt, progressionRetryKey]);

  // Group tournaments by tour for per-tour sections
  const tourSections = useMemo(() => {
    if (!data) return [];
    const grouped: Record<string, GolfTournament[]> = {};
    for (const t of data.tournaments) {
      const tour = t.tour || "other";
      if (!grouped[tour]) grouped[tour] = [];
      grouped[tour].push(t);
    }
    const sections: { tour: string; label: string; tournaments: GolfTournament[] }[] = [];
    for (const tour of TOUR_ORDER) {
      if (grouped[tour]) {
        sections.push({
          tour,
          label: grouped[tour][0]?.tour_label || TOUR_FALLBACK_LABEL[tour] || tour,
          tournaments: grouped[tour],
        });
        delete grouped[tour];
      }
    }
    // Remaining tours not in predefined order
    for (const [tour, tournaments] of Object.entries(grouped)) {
      sections.push({
        tour,
        label: tournaments[0]?.tour_label || TOUR_FALLBACK_LABEL[tour] || tour,
        tournaments,
      });
    }
    return sections;
  }, [data]);

  // Next Major countdown. Prefer the authoritative DataGolf schedule start_date
  // (real tee-off) over commence_time: for Kalshi-sourced majors commence_time
  // is the market resolution/close date, not the first tee (The Open 2026:
  // start_date Jul 16 vs commence_time Jul 30), which would render a countdown
  // ~2 weeks too long during the tournament's own week. (L2-98; sibling of the
  // L2-97 stale-venue fix — same "trust the authoritative field for The Open".)
  const majors = data?.tournaments.filter((t) => t.is_major) ?? [];
  const nextMajor = majors.find((t) => {
    const teeOff = t.start_date || t.commence_time;
    return teeOff && new Date(teeOff) > new Date();
  });
  const nextMajorTeeOff = nextMajor
    ? nextMajor.start_date || nextMajor.commence_time
    : null;

  // Per-tour follow state (localStorage)
  const [followedTours, setFollowedTours] = useState<Set<string>>(new Set(["pga"]));
  useEffect(() => {
    try {
      const stored = localStorage.getItem("bainluck_golf_followed_tours");
      if (stored) setFollowedTours(new Set(JSON.parse(stored)));
    } catch {}
  }, []);
  const toggleFollow = (tour: string) => {
    setFollowedTours((prev) => {
      const next = new Set(prev);
      if (next.has(tour)) next.delete(tour);
      else next.add(tour);
      try { localStorage.setItem("bainluck_golf_followed_tours", JSON.stringify([...next])); } catch {}
      return next;
    });
  };

  return (
    <div className="min-h-screen">
      {/* Hero */}
      {/* #4219: the hero was a dark-green gradient left over from dark mode, and the
          title was cream (#FFF8E7) — 1.03:1 by the time the gradient had faded to
          white. The site is light mode only, so the hero is the light surface and the
          green survives as the radial wash below. */}
      <div className="relative overflow-hidden bg-surface-deep">
        <div className="absolute inset-0 bg-[radial-gradient(ellipse_at_center,_rgba(0,103,71,0.12)_0%,_transparent_70%)]" />
        <div className="relative max-w-6xl mx-auto px-4 pt-8 pb-6 text-center">
          <Link
            href="/"
            className="text-sm text-text-secondary hover:text-text-primary transition-colors mb-4 inline-block"
          >
            &larr; Back to feed
          </Link>
          <div className="text-4xl mb-3">&#x26F3;</div>
          <h1 className="text-3xl sm:text-4xl font-bold text-text-primary tracking-tight">
            Golf Odds &amp; Futures
          </h1>
          <p className="text-text-secondary mt-2 text-lg">
            Who wins each tournament, one number per golfer
          </p>

          {nextMajor && nextMajorTeeOff && (
            <div className="mt-4">
              <p className="text-xs text-[#006747] font-medium uppercase tracking-wider mb-1">
                Next Major: {nextMajor.name}
                {(nextMajor.venue || TOURNAMENT_VENUES[nextMajor.key]) && (
                  <span className="text-text-muted">
                    {" "}
                    &mdash; {nextMajor.venue || TOURNAMENT_VENUES[nextMajor.key]}
                  </span>
                )}
              </p>
              <Countdown targetDate={nextMajorTeeOff} />
            </div>
          )}

          {data && (
            <p className="text-xs text-text-muted mt-4">
              {data.total_tournaments} tournaments &middot;{" "}
              {data.total_golfers} golfers tracked
            </p>
          )}
        </div>
      </div>

      {/* Content */}
      <div className="max-w-6xl mx-auto px-4 py-6 space-y-10">
        {loading && (
          <LoadingState message="Loading golf data..." />
        )}

        {error && !loading && (
          <ErrorState
            message={error}
            onRetry={() => window.location.reload()}
          />
        )}

        {data && !loading && data.tournaments.length === 0 && (
          <div className="text-center py-16">
            <p className="text-lg text-text-secondary">
              No golf futures available right now.
            </p>
            <p className="text-sm text-text-muted mt-1">
              Markets typically appear a few weeks before tournaments.
            </p>
          </div>
        )}

        {data && !loading && data.tournaments.length > 0 && (
          <>
            {/* Current Event Banner */}
            {data.current_event && (
              <div className="space-y-3">
                <CurrentEventBanner
                  event={data.current_event}
                  historyData={currentEventHistory}
                />
                {currentEventHistoryError && !currentEventHistory && (
                  <FailedReadNotice
                    compact
                    heading="Odds trend"
                    message="Couldn't load."
                    onRetry={() => setCurrentEventHistoryRetryKey((n) => n + 1)}
                  />
                )}
              </div>
            )}

            {/* Evolution Chart for current tournament */}
            {(data.current_event?.market_ids?.length ?? 0) > 0 && (
              <section>
                <EvolutionViewWithFallback
                  marketIds={data.current_event!.market_ids!}
                  marketNames={data.current_event!.market_names}
                  marketName={`${data.current_event!.name} — Win Probability`}
                  defaultTopN={8}
                  hours={168}
                />
              </section>
            )}

            {/* Progression Table for current tournament */}
            {progressionData && progressionData.stages.length >= 2 ? (
              <section className="bg-surface-card rounded-card shadow-card p-6">
                <h2 className="text-title-3 font-semibold text-text-primary mb-4 flex items-center gap-2">
                  <span>📊</span>
                  Tournament Progression
                </h2>
                <TournamentProgressionTable data={progressionData} pageType="golf" />
              </section>
            ) : (
              progressionError && (
                <section className="bg-surface-card rounded-card shadow-card p-6">
                  <h2 className="text-title-3 font-semibold text-text-primary mb-4 flex items-center gap-2">
                    <span>📊</span>
                    Tournament Progression
                  </h2>
                  <FailedReadNotice
                    compact
                    message="Couldn't load."
                    onRetry={() => setProgressionRetryKey((n) => n + 1)}
                  />
                </section>
              )
            )}

            {/* Biggest Movers Strip */}
            {data.biggest_movers.length > 0 && (
              <MoversStrip movers={data.biggest_movers} />
            )}

            {/* Source Legend — shown before first section using source dots */}
            <SourceLegend />

            {/* Per-Tour Sections */}
            {tourSections.map((section) => (
              <TourSection
                key={section.tour}
                tour={section.tour}
                label={section.label}
                tournaments={section.tournaments}
                isFollowing={followedTours.has(section.tour)}
                onToggleFollow={() => toggleFollow(section.tour)}
              />
            ))}

            {/* Schedule — see components/golf/UpcomingTournaments.tsx */}
            <UpcomingTournaments events={data.upcoming_events} />
          </>
        )}
      </div>

      {/* Modal */}
      {modalTournament && (
        <TournamentModal
          tournament={modalTournament}
          historyData={historyByTournament[modalTournament.key]}
          historyError={modalHistoryErrorKey === modalTournament.key}
          onRetryHistory={() => setModalHistoryRetryKey((n) => n + 1)}
          onClose={() => setModalTournament(null)}
        />
      )}
    </div>
  );
}

// ============================================================================
// Trend Sparkline (SVG chart for current event)
// ============================================================================

const SPARKLINE_COLORS = [
  "#006747", // leader — dark green
  "#2d8659", // 2nd
  "#4a9e6e", // 3rd
  "#6bb585", // 4th
  "#8ecc9d", // 5th
];

function TrendSparkline({
  historyData,
  topGolfers,
}: {
  historyData: FuturesOutcomeHistory[];
  topGolfers: GolfGolfer[];
}) {
  // Match history outcomes to top golfers by name
  const topNames = new Set(topGolfers.map((g) => g.name.toLowerCase()));
  const matched = historyData
    .filter((o) => topNames.has(o.name.toLowerCase()))
    .slice(0, 5);

  if (matched.length === 0) return null;

  // Find global time and probability bounds
  const allPoints = matched.flatMap((o) => o.history.filter((p) => p.probability !== null));
  if (allPoints.length < 2) return null;

  const allTimes = allPoints.map((p) => new Date(p.timestamp).getTime());
  const allProbs = allPoints.map((p) => p.probability!);
  const minTime = Math.min(...allTimes);
  const maxTime = Math.max(...allTimes);
  const minProb = Math.max(0, Math.min(...allProbs) - 0.02);
  const maxProb = Math.min(1, Math.max(...allProbs) + 0.02);

  if (maxTime === minTime || maxProb === minProb) return null;

  const w = 320;
  const h = 80;
  const pad = { top: 4, right: 4, bottom: 4, left: 4 };
  const plotW = w - pad.left - pad.right;
  const plotH = h - pad.top - pad.bottom;

  function toX(t: number) {
    return pad.left + ((t - minTime) / (maxTime - minTime)) * plotW;
  }
  function toY(p: number) {
    return pad.top + plotH - ((p - minProb) / (maxProb - minProb)) * plotH;
  }

  // Build SVG paths for each golfer
  const lines = matched.map((outcome, idx) => {
    const golferIdx = topGolfers.findIndex(
      (g) => g.name.toLowerCase() === outcome.name.toLowerCase()
    );
    const color = SPARKLINE_COLORS[golferIdx >= 0 ? golferIdx : idx] || SPARKLINE_COLORS[4];

    const points = outcome.history
      .filter((p) => p.probability !== null)
      .sort((a, b) => new Date(a.timestamp).getTime() - new Date(b.timestamp).getTime());

    if (points.length < 2) return null;

    const d = points
      .map((p, i) => {
        const x = toX(new Date(p.timestamp).getTime());
        const y = toY(p.probability!);
        return `${i === 0 ? "M" : "L"}${x.toFixed(1)},${y.toFixed(1)}`;
      })
      .join(" ");

    return (
      <path
        key={outcome.outcome_id}
        d={d}
        fill="none"
        stroke={color}
        strokeWidth={golferIdx === 0 ? 2 : 1.5}
        strokeLinecap="round"
        strokeLinejoin="round"
        opacity={golferIdx === 0 ? 1 : 0.6}
      />
    );
  });

  // Time axis labels
  const timeSpan = maxTime - minTime;
  const daysAgo = Math.round(timeSpan / 86400000);
  const timeLabel = daysAgo <= 1 ? "24h" : `${daysAgo}d`;

  return (
    <div className="mb-3">
      <div className="flex items-center justify-between mb-1">
        <span className="text-[10px] text-text-muted uppercase tracking-wider">
          Odds trend ({timeLabel})
        </span>
        <div className="flex gap-2">
          {matched.slice(0, 3).map((o, i) => {
            const golferIdx = topGolfers.findIndex(
              (g) => g.name.toLowerCase() === o.name.toLowerCase()
            );
            const color = SPARKLINE_COLORS[golferIdx >= 0 ? golferIdx : i];
            const lastName = o.name.split(" ").pop() || o.name;
            return (
              <span key={o.outcome_id} className="flex items-center gap-1 text-[10px] text-text-muted">
                <span
                  className="w-2 h-0.5 rounded-full inline-block"
                  style={{ backgroundColor: color }}
                />
                {lastName}
              </span>
            );
          })}
        </div>
      </div>
      <svg
        viewBox={`0 0 ${w} ${h}`}
        className="w-full"
        style={{ maxHeight: "80px" }}
        preserveAspectRatio="none"
      >
        {lines}
      </svg>
    </div>
  );
}

// ============================================================================
// Countdown
// ============================================================================

function Countdown({ targetDate }: { targetDate: string }) {
  const [timeLeft, setTimeLeft] = useState<{
    days: number;
    hours: number;
    minutes: number;
  } | null>(null);

  useEffect(() => {
    const target = new Date(targetDate).getTime();

    function update() {
      const now = Date.now();
      const diff = target - now;
      if (diff <= 0) {
        setTimeLeft(null);
        return;
      }
      setTimeLeft({
        days: Math.floor(diff / (1000 * 60 * 60 * 24)),
        hours: Math.floor((diff / (1000 * 60 * 60)) % 24),
        minutes: Math.floor((diff / (1000 * 60)) % 60),
      });
    }

    update();
    const interval = setInterval(update, 60_000);
    return () => clearInterval(interval);
  }, [targetDate]);

  if (!timeLeft) return null;

  return (
    <div className="flex items-center justify-center gap-4 mt-2">
      {[
        { value: timeLeft.days, label: "days" },
        { value: timeLeft.hours, label: "hrs" },
        { value: timeLeft.minutes, label: "min" },
      ].map(({ value, label }) => (
        <div key={label} className="text-center">
          <div className="text-2xl sm:text-3xl font-mono font-bold text-[#006747]">
            {String(value).padStart(2, "0")}
          </div>
          <div className="text-xs text-text-muted uppercase tracking-wider">
            {label}
          </div>
        </div>
      ))}
    </div>
  );
}

// ============================================================================
// Source Legend
// ============================================================================

function SourceLegend() {
  return (
    <div className="flex items-center gap-4 text-xs text-text-muted flex-wrap">
      <span className="text-text-secondary font-medium">Sources:</span>
      <span className="flex items-center gap-1.5">
        <span className="w-2 h-2 rounded-full inline-block" style={{ backgroundColor: "#3b82f6" }} />
        Sportsbooks
      </span>
      <span className="flex items-center gap-1.5">
        <span className="w-2 h-2 rounded-full inline-block" style={{ backgroundColor: "#22c55e" }} />
        Kalshi
      </span>
      <span className="flex items-center gap-1.5">
        <span className="w-2 h-2 rounded-full inline-block" style={{ backgroundColor: "#8b5cf6" }} />
        Polymarket
      </span>
      <span className="flex items-center gap-1.5">
        <span className="w-2 h-2 rounded-full inline-block ring-1 ring-amber-400/50" style={{ backgroundColor: "#f59e0b" }} />
        DG Model
        <span className="text-amber-400/60 text-[9px]">(model)</span>
      </span>
    </div>
  );
}

// ============================================================================
// Tour Section — per-tour grouping with follow button
// ============================================================================

const TOUR_EMOJI: Record<string, string> = {
  major: "\u2B50",
  pga: "\uD83C\uDFCC\uFE0F",
  dp_world: "\uD83C\uDF0D",
  lpga: "\uD83C\uDFCC\uFE0F\u200D\u2640\uFE0F",
  liv: "\u26A1",
  korn_ferry: "\uD83C\uDF31",
  sunshine: "\u2600\uFE0F",
  asian: "\uD83C\uDF0F",
  tgl: "\uD83C\uDFAE",
};

function TourSection({
  tour,
  label,
  tournaments,
  isFollowing,
  onToggleFollow,
}: {
  tour: string;
  label: string;
  tournaments: GolfTournament[];
  isFollowing: boolean;
  onToggleFollow: () => void;
}) {
  const emoji = TOUR_EMOJI[tour] || "\u26F3";
  const isMajors = tour === "major";

  return (
    <section>
      {/* Tour header with follow button */}
      <div className="flex items-center justify-between mb-4">
        <h2 className="text-xl font-bold text-text-primary flex items-center gap-2">
          <span className="text-[#006747]">{emoji}</span>
          {isMajors ? "The Majors" : label}
        </h2>
        {!isMajors && (
          <button
            onClick={onToggleFollow}
            className={`text-xs font-medium px-3 py-1.5 rounded-full border transition-all ${
              isFollowing
                ? "text-[#006747] bg-[#006747]/10 border-[#006747]/30"
                : "text-text-muted bg-surface-card border-surface-border hover:border-[#006747]/30 hover:text-[#006747]"
            }`}
          >
            {isFollowing ? "\u2713 Following" : "+ Follow"}
          </button>
        )}
      </div>

      {/* Tournament cards — same Variant 3 card used in feed */}
      <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
        {tournaments.map((tournament) => (
          <TournamentCard
            key={tournament.key}
            tournament={tournament}
          />
        ))}
      </div>
    </section>
  );
}

// (Local TournamentCard removed — using shared @/components/TournamentCard)

// (ExpandableTournamentRow removed — using shared @/components/TournamentCard)

// ============================================================================
// Tournament Modal
// ============================================================================

function TournamentModal({
  tournament,
  historyData,
  historyError = false,
  onRetryHistory,
  onClose,
}: {
  tournament: GolfTournament;
  historyData?: FuturesOutcomeHistory[];
  historyError?: boolean;
  onRetryHistory?: () => void;
  onClose: () => void;
}) {
  const emoji = TOURNAMENT_EMOJI[tournament.key] || "\u26F3";

  useEffect(() => {
    function handleKeyDown(e: KeyboardEvent) {
      if (e.key === "Escape") onClose();
    }
    document.addEventListener("keydown", handleKeyDown);
    return () => document.removeEventListener("keydown", handleKeyDown);
  }, [onClose]);

  useEffect(() => {
    document.body.style.overflow = "hidden";
    return () => {
      document.body.style.overflow = "";
    };
  }, []);

  return (
    <div
      className="fixed inset-0 bg-black/70 backdrop-blur-sm z-50 flex items-start justify-center pt-8 sm:pt-16 px-4"
      onClick={onClose}
    >
      <div
        className="bg-surface-deep rounded-xl border border-surface-border w-full max-w-2xl max-h-[80vh] overflow-y-auto"
        onClick={(e) => e.stopPropagation()}
      >
        {/* Header */}
        <div className="sticky top-0 bg-surface-deep/95 backdrop-blur-md border-b border-surface-border px-5 py-4 flex items-center justify-between z-10">
          <div className="flex items-center gap-2">
            <span className="text-xl">{emoji}</span>
            <h2 className="text-lg font-bold text-text-primary">
              {tournament.name}
            </h2>
          </div>
          <button
            onClick={onClose}
            className="text-text-muted hover:text-text-primary text-lg"
          >
            &times;
          </button>
        </div>

        {/* Chart */}
        {historyData && historyData.length > 0 && (
          <div className="px-5 py-4 border-b border-surface-border">
            {/* #4259: the tournament modal draws the same golf field as the hub chart
                above it — same squash, same #2451 ladder. */}
            <FuturesChart
              historyData={historyData}
              greenTheme
              fieldCeiling
              height={240}
            />
          </div>
        )}
        {!historyData && historyError && (
          <div className="px-5 py-4 border-b border-surface-border">
            <FailedReadNotice
              compact
              heading="Win Probability"
              message="Couldn't load."
              onRetry={onRetryHistory}
            />
          </div>
        )}
        {!historyData && !historyError && (
          <div className="px-5 py-6 text-center text-sm text-text-muted border-b border-surface-border">
            Loading chart data...
          </div>
        )}

        {/* Full golfer list */}
        <div className="px-5 py-4 space-y-2">
          {tournament.golfers.map((golfer) => (
            <GolferRow
              key={golfer.name}
              golfer={golfer}
              tournamentKey={tournament.key}
              showSourceBreakdown
            />
          ))}
          <GolfOverflowRows outcomes={tournament.overflow_outcomes} />
        </div>

        {/* Footer */}
        <div className="px-5 py-3 border-t border-surface-border text-center">
          <p className="text-xs text-text-muted">
            {tournament.golfers.length} golfers &middot;{" "}
            {tournament.market_ids.length} market
            {tournament.market_ids.length !== 1 ? "s" : ""}
          </p>
        </div>
      </div>
    </div>
  );
}
