"use client";

import Link from "next/link";

import ErrorBoundary from "@/components/ErrorBoundary";
import { useProbabilityRadar, type RadarState } from "@/hooks/useProbabilityRadar";
import { NO_EDITION_YET, takeawayOf } from "@/lib/probabilityRadar";

import { EditionProgress, RADAR_PANEL, RadarMark } from "./RadarBits";

/**
 * The Probability Radar's progress, on the screen after a game and after a round of
 * pairs (#16662): what this person is good at, and how far the next edition is.
 *
 * It draws nothing for somebody who is signed out, and nothing while the first read
 * is on its way, so it never shows a bar it has not been told. It keeps room for two
 * lines of takeaway, so nothing under it moves when a game just saved changes that.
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
  const { edition, progress } = radar;
  return (
    <section
      className={`${RADAR_PANEL} text-left`}
      data-testid={`radar-strip-${surface}`}
      aria-label="Your Probability Radar"
    >
      <div className="flex items-center gap-2.5">
        <RadarMark />
        <h2 className="min-w-0 text-sm font-black leading-tight text-text-secondary-strong">
          {unlockedNow !== null ? `New: Edition ${unlockedNow} of your Probability Radar` : "Your Probability Radar"}
        </h2>
      </div>
      <p
        className="mt-1 flex min-h-[3.125rem] items-center text-balance text-xl font-black leading-tight text-text-primary"
        data-testid="radar-strip-status"
      >
        {(edition ? takeawayOf(edition) : NO_EDITION_YET).title}
      </p>
      <div className="mt-2">
        <EditionProgress progress={progress} />
      </div>
      <Link
        href="/my-stuff#probability-radar"
        className="-mb-2 mt-1 inline-flex min-h-[44px] items-center text-sm font-black text-kit-accent underline underline-offset-4"
        data-testid="radar-strip-link"
      >
        {edition ? "See all my numbers" : "See your radar"}
      </Link>
    </section>
  );
}
