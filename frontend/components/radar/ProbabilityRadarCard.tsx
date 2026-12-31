"use client";

import { useEffect, useId, useLayoutEffect, useState } from "react";

import ErrorBoundary from "@/components/ErrorBoundary";
import { useProbabilityRadarFor, type RadarAccount, type RadarState } from "@/hooks/useProbabilityRadar";
import {
  NO_EDITION_YET,
  RADAR_LOAD_FAILED,
  coinWords,
  countWords,
  edgesOf,
  lastRoom,
  leadOf,
  leanWords,
  picksOf,
  rememberRoom,
  roomOf,
  type ProbabilityRadar,
  type RadarBiasBucket,
  type RadarEdition,
  type RadarRoom,
  type RadarTasteTopic,
  type RadarTopicAccuracy,
} from "@/lib/probabilityRadar";

import { EditionProgress, NextStep, RADAR_PANEL, RADAR_QUIET, RadarMark, Takeaway } from "./RadarBits";
import { RadarEdges, RadarPicks } from "./RadarInsights";

/**
 * Your Probability Radar, the top card of My Stuff (#16662).
 *
 * Closed, it leads with the most specific thing it knows about this person, next to a
 * coin flip; then what they are good at and what they keep missing, each with its count;
 * then up to three open markets, each with why it is there; then how far the next edition
 * is and the one thing to do next. An account with little to go on gets the first and the
 * last of these. The person opens the rest themselves, so nothing below it moves unless
 * they ask, and while it loads it already takes about that room.
 *
 * Every number and sentence is the server's. A radar that could not be read says
 * so and offers another try; it is never drawn as an empty one.
 *
 * It is a guest on My Stuff: whatever goes wrong inside it, the page under it stands.
 * The page hands it the account it has already settled on, so the card can never
 * be about anybody else.
 */
export default function ProbabilityRadarCard({ account }: { account: RadarAccount }) {
  const [tries, setTries] = useState(0);
  const failed = (
    <ProbabilityRadarCardView
      state={{ status: "error", message: RADAR_LOAD_FAILED, retry: () => setTries((n) => n + 1) }}
    />
  );
  return (
    <ErrorBoundary fallback={failed} resetKey={tries}>
      <LiveCard account={account} />
    </ErrorBoundary>
  );
}

function LiveCard({ account }: { account: RadarAccount }) {
  return <ProbabilityRadarCardView state={useProbabilityRadarFor(account)} />;
}

/**
 * Loading or read, the closed card takes the same room, so nothing under it moves when it
 * arrives. A card with more to say is taller, so this browser remembers which room the last
 * one took, and the wait takes that one the next time.
 */
const CLOSED_HEIGHT: Record<RadarRoom, string> = {
  small: "min-h-[29.75rem] md:min-h-[19.25rem]",
  picks: "min-h-[59rem] md:min-h-[31.75rem]",
  full: "min-h-[70rem] md:min-h-[43rem]",
};

const useBeforePaint = typeof window === "undefined" ? useEffect : useLayoutEffect;

function useRoom(state: RadarState): RadarRoom {
  const [last, setLast] = useState<RadarRoom>("small");
  const room = state.status === "ready" ? roomOf(state.radar) : null;
  // Read after the first draw, so the server's page and the browser's first one agree.
  useBeforePaint(() => {
    if (room === null) setLast(lastRoom());
    else rememberRoom(room);
  }, [room]);
  return room ?? last;
}

export function ProbabilityRadarCardView({
  state,
  startOpen = false,
}: {
  state: RadarState;
  startOpen?: boolean;
}) {
  const room = useRoom(state);
  if (state.status === "signed_out") return null;
  return (
    <section
      id="probability-radar"
      className={`${RADAR_PANEL} ${state.status === "error" ? "" : CLOSED_HEIGHT[room]} flex scroll-mt-20 flex-col`}
      data-testid="probability-radar-card"
      data-radar-status={state.status}
      aria-labelledby="probability-radar-title"
    >
      {state.status === "loading" && <Loading room={room} />}
      {state.status === "error" && <Failed message={state.message} retry={state.retry} />}
      {state.status === "ready" && (
        <Ready radar={state.radar} unlockedNow={state.unlockedNow} startOpen={startOpen} />
      )}
    </section>
  );
}

function Title({ edition, fresh = false }: { edition: number | null; fresh?: boolean }) {
  return (
    <div className="flex min-h-[2.25rem] items-center gap-2.5">
      <RadarMark />
      <h2 id="probability-radar-title" className="min-w-0 flex-1 text-base font-black leading-tight text-text-primary">
        Your Probability Radar
      </h2>
      {edition !== null && (
        <span
          className="shrink-0 rounded-full bg-surface-elevated px-2.5 py-1 text-xs font-black text-text-primary"
          data-testid="radar-edition-badge"
        >
          {fresh ? "New edition" : `Edition ${edition}`}
        </span>
      )}
    </div>
  );
}

/**
 * The parts of the closed card. On a phone they read top to bottom in this order. On a wide
 * screen the picks stand beside the other two, or the next edition does when there are none.
 */
function Closed({ about, picks, next }: { about: React.ReactNode; picks: React.ReactNode; next: React.ReactNode }) {
  if (!picks) {
    return (
      <div className="flex flex-1 flex-col md:mt-3 md:grid md:grid-cols-2 md:gap-8">
        {/* A short takeaway sits in the middle of its room, so every card is one height. */}
        <div className="my-auto space-y-5 pb-4 pt-3 md:py-0">{about}</div>
        <div className="md:my-auto">{next}</div>
      </div>
    );
  }
  return (
    <div className="flex flex-1 flex-col pt-3 md:grid md:grid-cols-2 md:grid-rows-[1fr_auto] md:gap-x-8 md:gap-y-5">
      <div className="mb-auto space-y-5 pb-5 md:pb-0">{about}</div>
      <div className="pb-3 md:row-span-2 md:pb-0">{picks}</div>
      <div>{next}</div>
    </div>
  );
}

const BLANK = "animate-pulse rounded-md bg-surface-elevated motion-reduce:animate-none";
const BLANK_BOX = "animate-pulse rounded-2xl bg-surface-elevated motion-reduce:animate-none";

function Loading({ room }: { room: RadarRoom }) {
  return (
    <div role="status" aria-label="Loading your Probability Radar" className="flex flex-1 flex-col">
      <Title edition={null} />
      <Closed
        about={
          <>
            <div className="space-y-3">
              <div className={`${BLANK} h-7 w-11/12`} />
              <div className={`${BLANK} h-7 w-2/3`} />
              <div className={`${BLANK} h-5 w-full`} />
              <div className={`${BLANK} h-5 w-full`} />
              <div className={`${BLANK} h-4 w-1/2`} />
            </div>
            {room === "full" && <div className={`${BLANK_BOX} h-48 md:h-40`} />}
          </>
        }
        picks={room !== "small" && <div className={`${BLANK_BOX} h-96 md:h-full`} />}
        next={<div className={`${BLANK_BOX} h-44`} />}
      />
    </div>
  );
}

function Failed({ message, retry }: { message: string; retry: () => void }) {
  return (
    <div className="flex flex-1 flex-col">
      <Title edition={null} />
      <div className="mt-3 flex flex-col items-start gap-3" role="alert">
        <p className="text-base font-semibold text-text-primary">{message}</p>
        <button type="button" className={RADAR_QUIET} onClick={retry}>
          Try again
        </button>
      </div>
    </div>
  );
}

function Ready({
  radar,
  unlockedNow,
  startOpen,
}: {
  radar: ProbabilityRadar;
  unlockedNow: number | null;
  startOpen: boolean;
}) {
  const [open, setOpen] = useState(startOpen);
  const detailsId = useId();
  const { edition, progress } = radar;
  const picks = picksOf(radar);
  // Grading is only offered to somebody the grading page is open to, or who has used it.
  const grades = progress.steps.some((step) => step.kind === "grade") || (edition?.taste.pairs ?? 0) > 0;
  return (
    <>
      <Title edition={edition?.number ?? null} fresh={unlockedNow !== null} />
      <Closed
        about={
          <>
            <Takeaway takeaway={edition ? leadOf(edition) : NO_EDITION_YET} />
            {edition && <RadarEdges {...edgesOf(edition)} />}
          </>
        }
        picks={picks.length > 0 && <RadarPicks picks={picks} />}
        next={
          <div className="space-y-3 rounded-2xl bg-surface-elevated p-3 md:p-4">
            <EditionProgress progress={progress} />
            <NextStep steps={progress.steps} />
          </div>
        }
      />
      {edition && (
        <>
          <button
            type="button"
            className="-mb-2 mt-1 flex min-h-[48px] w-full items-center justify-center gap-1.5 text-sm font-black text-text-primary"
            aria-expanded={open}
            aria-controls={detailsId}
            onClick={() => setOpen((was) => !was)}
            data-testid="radar-open"
          >
            {open ? "Hide my numbers" : "See all my numbers"}
            <span aria-hidden="true" className={`text-lg leading-none transition-transform ${open ? "rotate-180" : ""}`}>
              ⌄
            </span>
          </button>
          <div id={detailsId} hidden={!open} data-testid="radar-details">
            {open && <Details edition={edition} grades={grades} />}
          </div>
        </>
      )}
    </>
  );
}

function Details({ edition, grades }: { edition: RadarEdition; grades: boolean }) {
  return (
    <div className="grid gap-6 pb-2 pt-3 md:grid-cols-2 md:gap-x-8">
      {edition.scout.written_by === "model" && (
        <p className="text-base leading-snug text-text-primary md:col-span-2" data-testid="radar-scout-report">
          {edition.scout.text}
        </p>
      )}
      {edition.delta_line && (
        <p
          className="rounded-2xl bg-surface-elevated px-3 py-2.5 text-sm font-semibold leading-snug text-text-primary md:col-span-2"
          data-testid="radar-delta"
        >
          {edition.delta_line}
        </p>
      )}

      <Block
        title="How often you're right"
        note="Right means you picked the likelier side. Cards with four answers don't count. The line on each bar is a coin flip, 50%."
        testId="radar-accuracy"
      >
        {edition.accuracy.topics.length > 0 ? (
          edition.accuracy.topics.map((topic) => <AccuracyRow key={topic.key} topic={topic} />)
        ) : (
          <Empty>Play any game and this fills in.</Empty>
        )}
      </Block>

      <Block
        title="Where you guess too high or too low"
        note="Your slider guesses next to Bain Luck's number. The line on each bar is spot on."
        testId="radar-bias"
      >
        {edition.bias.length > 0 ? (
          edition.bias.map((bucket) => <BiasRow key={bucket.key} bucket={bucket} />)
        ) : (
          <Empty>Guess a few chances on the slider and this fills in.</Empty>
        )}
      </Block>

      {grades && (
        <Block
          title="What you find fun"
          note="How many of each kind of card you called fun when you graded pairs."
          testId="radar-taste"
        >
          {edition.taste.topics.length > 0 ? (
            edition.taste.topics.map((topic) => <TasteRow key={topic.key} topic={topic} />)
          ) : (
            <Empty>Grade a round of pairs and this fills in.</Empty>
          )}
        </Block>
      )}
    </div>
  );
}

function Block({
  title,
  note,
  testId,
  children,
}: {
  title: string;
  note: string;
  testId: string;
  children: React.ReactNode;
}) {
  return (
    <section data-testid={testId}>
      <h3 className="text-base font-black text-text-primary">{title}</h3>
      <p className="text-sm leading-snug text-text-secondary-strong">{note}</p>
      <div className="mt-3 space-y-3">{children}</div>
    </section>
  );
}

function Empty({ children }: { children: string }) {
  return <p className="rounded-2xl bg-surface-elevated px-3 py-2.5 text-sm text-text-primary">{children}</p>;
}

function RowHead({ label, value, tone, words = false }: { label: string; value: string; tone: string; words?: boolean }) {
  return (
    <div className="flex items-baseline justify-between gap-3">
      <span className="min-w-0 text-sm font-bold text-text-primary">{label}</span>
      <span className={`shrink-0 font-black tabular-nums ${words ? "text-base" : "text-xl"} ${tone}`}>{value}</span>
    </div>
  );
}

function AccuracyRow({ topic }: { topic: RadarTopicAccuracy }) {
  const ahead = topic.percent >= 50;
  const fill = !topic.enough ? "bg-text-muted" : ahead ? "bg-accent-brand" : "bg-accent-warning";
  return (
    <div data-testid={`radar-accuracy-${topic.key}`}>
      <RowHead
        label={topic.label}
        value={`${topic.percent}%`}
        tone={topic.enough && ahead ? "text-kit-accent" : "text-text-primary"}
      />
      <div className="relative mt-1.5 h-2.5 rounded-full bg-kit-track" aria-hidden="true">
        <div className={`h-full rounded-full ${fill}`} style={{ width: `${Math.max(2, topic.percent)}%` }} />
        <div className="absolute -top-1 left-1/2 h-[1.125rem] w-0.5 -translate-x-1/2 rounded bg-text-primary" />
      </div>
      <p className="mt-1 text-xs text-text-secondary-strong">
        {topic.enough
          ? `${coinWords(topic.vs_luck)} · ${countWords(topic.picks, "guess", "guesses")}`
          : `Too early to say · ${countWords(topic.picks, "guess", "guesses")} so far`}
      </p>
    </div>
  );
}

/** How far a bar reaches for this many points. Thirty points or more fills its half. */
function reach(points: number): number {
  return Math.max(4, Math.min(50, (Math.abs(points) / 30) * 50));
}

function BiasRow({ bucket }: { bucket: RadarBiasBucket }) {
  const high = bucket.points > 0;
  const width = bucket.lean === "close" ? 0 : reach(bucket.points);
  const fill = bucket.enough ? "bg-text-primary" : "bg-text-muted";
  return (
    <div data-testid={`radar-bias-${bucket.key}`}>
      <RowHead label={bucket.label} value={bucket.enough ? leanWords(bucket) : "Too early to say"} tone="text-text-primary" words />
      <div className="relative mt-1.5 h-2.5 rounded-full bg-kit-track" aria-hidden="true">
        {width > 0 && (
          <div
            className={`absolute top-0 h-full rounded-full ${fill}`}
            style={high ? { left: "50%", width: `${width}%` } : { right: "50%", width: `${width}%` }}
          />
        )}
        <div className="absolute -top-1 left-1/2 h-[1.125rem] w-0.5 -translate-x-1/2 rounded bg-text-primary" />
      </div>
      <p className="mt-1 text-xs text-text-secondary-strong">
        {`Chance ${bucket.range} · ${countWords(bucket.picks, "guess", "guesses")}${bucket.enough ? "" : " so far"}`}
      </p>
    </div>
  );
}

function TasteRow({ topic }: { topic: RadarTasteTopic }) {
  return (
    <div data-testid={`radar-taste-${topic.key}`}>
      <RowHead
        label={topic.label}
        value={`${topic.percent}%`}
        tone={topic.enough ? "text-accent-futures" : "text-text-primary"}
      />
      <div className="mt-1.5 h-2.5 rounded-full bg-kit-track" aria-hidden="true">
        <div
          className={`h-full rounded-full ${topic.enough ? "bg-accent-futures" : "bg-text-muted"}`}
          style={{ width: `${Math.max(2, topic.percent)}%` }}
        />
      </div>
      <p className="mt-1 text-xs text-text-secondary-strong">
        {topic.enough
          ? `You called ${topic.fun} of ${topic.cards} fun`
          : `Too early to say · ${countWords(topic.cards, "card", "cards")} so far`}
      </p>
    </div>
  );
}
