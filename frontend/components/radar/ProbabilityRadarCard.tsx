"use client";

import Link from "next/link";
import { useId, useState } from "react";

import ErrorBoundary from "@/components/ErrorBoundary";
import { useProbabilityRadarFor, type RadarAccount, type RadarState } from "@/hooks/useProbabilityRadar";
import {
  RADAR_LOAD_FAILED,
  countWords,
  leanWords,
  signedPoints,
  type ProbabilityRadar,
  type RadarBiasBucket,
  type RadarEdition,
  type RadarStep,
  type RadarTasteTopic,
  type RadarTopicAccuracy,
} from "@/lib/probabilityRadar";

import { EditionProgress, RADAR_PANEL, RADAR_PRIMARY, RADAR_QUIET, RadarMark } from "./RadarBits";

/**
 * Your Probability Radar & Taste Profile, the top card of My Stuff (#16662).
 *
 * Closed, it holds the scout report, three headline numbers and the bar toward
 * the next edition. The person opens the rest themselves, so nothing below it
 * moves unless they ask, and while it loads it already takes about that room.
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

const STEP_LABELS: Record<RadarStep["kind"], string> = {
  daily: "Today's Daily",
  grade: "Grade pairs",
  game: "Play the Rodeo",
};

/** While it loads, the card already takes about the room the closed card will. */
const WAITING_HEIGHT = "min-h-[34rem]";

export function ProbabilityRadarCardView({
  state,
  startOpen = false,
}: {
  state: RadarState;
  startOpen?: boolean;
}) {
  if (state.status === "signed_out") return null;
  return (
    <section
      id="probability-radar"
      className={`${RADAR_PANEL} ${state.status === "loading" ? WAITING_HEIGHT : ""} flex scroll-mt-20 flex-col`}
      data-testid="probability-radar-card"
      data-radar-status={state.status}
      aria-labelledby="probability-radar-title"
    >
      {state.status === "loading" && <Loading />}
      {state.status === "error" && <Failed message={state.message} retry={state.retry} />}
      {state.status === "ready" && (
        <Ready radar={state.radar} unlockedNow={state.unlockedNow} startOpen={startOpen} />
      )}
    </section>
  );
}

function Title({ edition, fresh = false }: { edition: number | null; fresh?: boolean }) {
  return (
    <div className="flex items-center gap-3">
      <RadarMark className="h-11 w-11" />
      <div className="min-w-0 flex-1">
        <h2 id="probability-radar-title" className="text-lg font-black leading-tight text-text-primary">
          Your Probability Radar
        </h2>
        <p className="mt-0.5 flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-text-secondary-strong">
          {edition !== null && (
            <span
              className="rounded-full bg-text-primary px-2.5 py-0.5 text-xs font-black text-text-inverse"
              data-testid="radar-edition-badge"
            >
              {fresh ? "New · " : ""}Edition {edition}
            </span>
          )}
          <span>Scout report and taste profile</span>
        </p>
      </div>
    </div>
  );
}

function Loading() {
  return (
    <div role="status" aria-label="Loading your Probability Radar" className="flex flex-1 flex-col">
      <Title edition={null} />
      <div className="mt-4 animate-pulse space-y-3 motion-reduce:animate-none">
        <div className="h-4 w-full rounded bg-surface-elevated" />
        <div className="h-4 w-11/12 rounded bg-surface-elevated" />
        <div className="h-4 w-3/4 rounded bg-surface-elevated" />
        <div className="grid grid-cols-3 gap-2 pt-2">
          <div className="h-20 rounded-2xl bg-surface-elevated" />
          <div className="h-20 rounded-2xl bg-surface-elevated" />
          <div className="h-20 rounded-2xl bg-surface-elevated" />
        </div>
        <div className="h-3 w-full rounded-full bg-surface-elevated" />
        <div className="h-4 w-full rounded bg-surface-elevated" />
        <div className="h-4 w-2/3 rounded bg-surface-elevated" />
        <div className="grid grid-cols-2 gap-2 pt-1">
          <div className="h-12 rounded-2xl bg-surface-elevated" />
          <div className="h-12 rounded-2xl bg-surface-elevated" />
        </div>
        <div className="h-12 rounded-2xl bg-surface-elevated" />
      </div>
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
  // Grading is only offered to somebody the grading page is open to, or who has used it.
  const grades = progress.steps.some((step) => step.kind === "grade") || (edition?.taste.pairs ?? 0) > 0;
  return (
    <>
      <Title edition={edition?.number ?? null} fresh={unlockedNow !== null} />

      {edition ? (
        <>
          <p
            className="mt-3 text-base leading-snug text-text-primary"
            data-testid="radar-scout-report"
          >
            {edition.scout.text}
          </p>
          <Headline edition={edition} grades={grades} />
        </>
      ) : (
        <Locked grades={grades} />
      )}

      <div className="mt-auto pt-4">
        <EditionProgress progress={progress}>
          {progress.steps.length > 0 && (
            <div
              className={`grid gap-2 pt-1 ${progress.steps.length > 1 ? "grid-cols-2" : "grid-cols-1"}`}
              data-testid="radar-steps"
            >
              {progress.steps.map((step, index) => (
                <Link key={step.kind} href={step.href} className={index === 0 ? RADAR_PRIMARY : RADAR_QUIET}>
                  {STEP_LABELS[step.kind]}
                </Link>
              ))}
            </div>
          )}
        </EditionProgress>
      </div>

      {edition && (
        <>
          <button
            type="button"
            className="mt-3 flex min-h-[48px] w-full items-center justify-between rounded-2xl bg-surface-elevated px-4 text-left text-base font-black text-text-primary"
            aria-expanded={open}
            aria-controls={detailsId}
            onClick={() => setOpen((was) => !was)}
            data-testid="radar-open"
          >
            {open ? "Close the full radar" : "Open the full radar"}
            <span aria-hidden="true" className={`text-lg transition-transform ${open ? "rotate-180" : ""}`}>
              ⌄
            </span>
          </button>
          <div id={detailsId} hidden={!open} data-testid="radar-details">
            {open && <Details edition={edition} radar={radar} grades={grades} />}
          </div>
        </>
      )}
    </>
  );
}

function Locked({ grades }: { grades: boolean }) {
  const inside = [
    ["Where you beat pure luck", "Topic by topic, against the 50% a random guess gets."],
    ["Which way you lean", "Whether you guess high or low, on long shots and on favorites."],
    ...(grades ? [["Your Taste Radar", "What you are most likely to find fun."]] : []),
  ];
  return (
    <div className="mt-3" data-testid="radar-locked">
      <p className="text-base leading-snug text-text-primary">
        A short scout report on how you read the world, written from your own picks.
      </p>
      <ul className="mt-3 space-y-2">
        {inside.map(([name, line]) => (
          <li key={name} className="flex gap-3 rounded-2xl bg-surface-elevated px-3 py-2.5">
            <span aria-hidden="true" className="mt-0.5 text-base">
              🔒
            </span>
            <span className="min-w-0">
              <span className="block text-sm font-black text-text-primary">{name}</span>
              <span className="block text-sm leading-snug text-text-secondary-strong">{line}</span>
            </span>
          </li>
        ))}
      </ul>
    </div>
  );
}

/** Three numbers worth saying out loud. A tile with nothing proven yet says when it will have one. */
function Headline({ edition, grades }: { edition: RadarEdition; grades: boolean }) {
  const { sharpest, lean, favorite } = edition.headline;
  const overall = edition.accuracy.overall;
  const measured = edition.bias.some((bucket) => bucket.enough);
  return (
    <dl className="mt-3 grid grid-cols-3 gap-2" data-testid="radar-headline">
      {sharpest ? (
        <Tile name="Sharpest" value={`${sharpest.percent}%`} note={sharpest.label} tone="text-kit-accent" />
      ) : overall ? (
        <Tile name="Right so far" value={`${overall.percent}%`} note={`of ${countWords(overall.picks, "call", "calls")}`} tone="text-kit-accent" />
      ) : (
        <Tile name="Sharpest" value="Soon" note="after your first picks" tone="text-text-primary" />
      )}
      {lean ? (
        <Tile name="Your lean" value={signedPoints(lean.points)} note={`on ${lean.label.toLowerCase()}`} tone="text-text-primary" />
      ) : measured ? (
        <Tile name="Your lean" value="Even" note="close to the world's number" tone="text-text-primary" />
      ) : (
        <Tile name="Your lean" value="Soon" note="after 5 slider picks" tone="text-text-primary" />
      )}
      {favorite ? (
        <Tile name="Most fun" value={`${favorite.percent}%`} note={favorite.label} tone="text-accent-futures" />
      ) : grades ? (
        <Tile name="Most fun" value="Soon" note="after a round of pairs" tone="text-text-primary" />
      ) : (
        <Tile
          name="Game picks"
          value={String(edition.counts.game_picks)}
          note="in your record"
          tone="text-text-primary"
        />
      )}
    </dl>
  );
}

function Tile({ name, value, note, tone }: { name: string; value: string; note: string; tone: string }) {
  return (
    <div className="flex min-h-[6.25rem] flex-col rounded-2xl bg-surface-elevated px-2.5 py-2">
      <dt className="text-[0.6875rem] font-black uppercase tracking-wide text-text-secondary-strong">{name}</dt>
      <dd className="mt-0.5">
        <span className={`block text-2xl font-black tabular-nums leading-tight ${tone}`}>{value}</span>
        <span className="block text-xs font-semibold leading-tight text-text-primary">{note}</span>
      </dd>
    </div>
  );
}

function Details({ edition, radar, grades }: { edition: RadarEdition; radar: ProbabilityRadar; grades: boolean }) {
  return (
    <div className="space-y-6 pt-5">
      {edition.delta_line && (
        <p
          className="rounded-2xl bg-surface-elevated px-3 py-2.5 text-sm font-semibold leading-snug text-text-primary"
          data-testid="radar-delta"
        >
          {edition.delta_line}
        </p>
      )}

      <Block
        title="Where you beat pure luck"
        note="How often your call was right. A random guess gets 50%, the line on each bar."
        testId="radar-accuracy"
      >
        {edition.accuracy.topics.length > 0 ? (
          edition.accuracy.topics.map((topic) => <AccuracyRow key={topic.key} topic={topic} />)
        ) : (
          <Empty>Play a Daily, the Rodeo or a Showdown and this fills in.</Empty>
        )}
      </Block>

      <Block
        title="Which way you lean"
        note="How far your guesses sit from the world's number, by how likely the thing was."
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
          title="Your Taste Radar"
          note="Of the cards you were shown in pairs, how likely you are to call one fun."
          testId="radar-taste"
        >
          {edition.taste.topics.length > 0 ? (
            edition.taste.topics.map((topic) => <TasteRow key={topic.key} topic={topic} />)
          ) : (
            <Empty>Grade a round of pairs and this fills in.</Empty>
          )}
        </Block>
      )}

      {radar.wheelhouse.length > 0 && (
        <Block title="In your wheelhouse right now" note="Live on Bain Luck, picked for your topics." testId="radar-wheelhouse">
          <ul className="space-y-2">
            {radar.wheelhouse.map((market) => (
              <li key={market.market_id}>
                <Link
                  href={market.href}
                  className="flex min-h-[64px] items-center gap-3 rounded-2xl border border-surface-border bg-surface-card px-3 py-2.5 transition-transform active:scale-[0.99]"
                >
                  <span className="min-w-0 flex-1">
                    <span className="block text-xs font-black uppercase tracking-wide text-text-secondary-strong">
                      {market.topic_label}
                    </span>
                    <span className="block text-sm font-bold leading-snug text-text-primary">{market.title}</span>
                    <span className="block text-sm leading-snug text-text-secondary-strong">
                      {market.answer ?? "Chance of yes"}
                    </span>
                  </span>
                  <span className="shrink-0 text-2xl font-black tabular-nums text-text-primary">{market.percent}%</span>
                </Link>
              </li>
            ))}
          </ul>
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

function RowHead({ label, value, tone }: { label: string; value: string; tone: string }) {
  return (
    <div className="flex items-baseline justify-between gap-3">
      <span className="min-w-0 text-sm font-bold text-text-primary">{label}</span>
      <span className={`shrink-0 text-xl font-black tabular-nums ${tone}`}>{value}</span>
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
          ? `${signedPoints(topic.vs_luck)} points against luck · ${countWords(topic.picks, "pick", "picks")}`
          : `Early read · ${countWords(topic.picks, "pick", "picks")} so far`}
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
      <RowHead label={`${bucket.label} (${bucket.range})`} value={signedPoints(bucket.points)} tone="text-text-primary" />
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
        {bucket.enough
          ? `${leanWords(bucket)} · ${countWords(bucket.picks, "pick", "picks")}`
          : `Early read · ${countWords(bucket.picks, "pick", "picks")} so far`}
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
          ? `${topic.percent}% likely to enjoy · you picked ${topic.fun} of ${topic.cards}`
          : `Early read · ${countWords(topic.cards, "card", "cards")} so far`}
      </p>
    </div>
  );
}
