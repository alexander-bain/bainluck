"use client";

import Link from "next/link";

import ErrorBoundary from "@/components/ErrorBoundary";
import { useProbabilityRadar, type RadarState } from "@/hooks/useProbabilityRadar";

import { EditionProgress, RADAR_PANEL, RadarMark } from "./RadarBits";

/**
 * The Probability Radar's progress, on the screen after a game and after a round of
 * pairs (#16662): how far the next edition is, and what earns it.
 *
 * It draws nothing for somebody who is signed out, and nothing while the first read
 * is on its way, so it never shows a bar it has not been told. Its height is the
 * same whether an edition was just unlocked or not, so nothing under it moves when
 * that changes.
 */
export default function RadarProgressStrip(props: StripProps) {
  // A guest on somebody else's finish screen: whatever goes wrong in it, that screen stands.
  return (
    <ErrorBoundary fallback={<></>}>
      <LiveStrip {...props} />
    </ErrorBoundary>
  );
}

interface StripProps {
  /** Where it is shown. Only used to tell the two places apart in tests. */
  surface: "game" | "grade";
  /** Change it when a game or a pair has just been saved, and the strip reads again. */
  refreshKey?: string | number | null;
}

function LiveStrip({ surface, refreshKey }: StripProps) {
  const state = useProbabilityRadar({ refreshKey });
  return <RadarProgressStripView state={state} surface={surface} />;
}

export function RadarProgressStripView({ state, surface }: { state: RadarState; surface: "game" | "grade" }) {
  if (state.status !== "ready") return null;
  const { radar, unlockedNow } = state;
  const unlocked = unlockedNow !== null;
  return (
    <section
      className={`${RADAR_PANEL} text-left`}
      data-testid={`radar-strip-${surface}`}
      aria-label="Your Probability Radar"
    >
      <div className="flex items-center gap-3">
        <RadarMark />
        <div className="min-w-0">
          <h2 className="text-base font-black leading-tight text-text-primary">
            {unlocked ? `Edition ${unlockedNow} unlocked` : "Your Probability Radar"}
          </h2>
          <p className="text-sm leading-snug text-text-secondary-strong" data-testid="radar-strip-status">
            {unlocked
              ? "Your scout report is ready."
              : radar.edition
                ? `You are on Edition ${radar.edition.number}.`
                : "Your scout report is still locked."}
          </p>
        </div>
      </div>
      <div className="mt-3">
        <EditionProgress progress={radar.progress} />
      </div>
      <Link
        href="/my-stuff#probability-radar"
        className="mt-2 inline-flex min-h-[44px] items-center text-sm font-black text-kit-accent underline underline-offset-4"
        data-testid="radar-strip-link"
      >
        {unlocked ? "Read your scout report" : radar.edition ? "See your radar" : "See what it will show"}
      </Link>
    </section>
  );
}
