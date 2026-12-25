"use client";

import Link from "next/link";
import { useEffect, useRef, type ReactNode } from "react";

import SignInProviderButtons from "@/app/guess/SignInProviderButtons";
import { CloverSvg } from "@/components/grade/CloverCompanion";
import { AnswerTile, PlayCard, points } from "@/components/grade/RoundCards";
import RadarProgressStrip from "@/components/radar/RadarProgressStrip";
import { useFriendsRound, type FriendsRound as Round, type Step } from "@/hooks/useFriendsRound";
import { GUESS_FIRST_RESULT_EVENT } from "@/lib/analytics/consentBanner";
import { preloadFirebaseAuth } from "@/lib/firebase";
import type { RoundResult, Side, Verdict } from "@/lib/friendsRound";

/**
 * `/grade` for friends and family (#16556): play a pair, pick the fun one, six times.
 *
 * What a friend must never meet here: money, the labeling inbox, a draft's name, or
 * the admin frame. The owner and paid helpers keep those on `/grade/arena` and
 * `/grade?classic=1`.
 */
const SIDES: Side[] = ["a", "b"];

const VERDICTS: { value: Verdict; label: string }[] = [
  { value: "a_better", label: "A" },
  { value: "b_better", label: "B" },
  { value: "both_great", label: "Both" },
  { value: "both_dull", label: "Neither" },
];

const PRIMARY =
  "flex min-h-[52px] w-full items-center justify-center rounded-2xl bg-text-primary px-5 text-base font-bold text-text-inverse disabled:opacity-60";
const QUIET =
  "flex min-h-[52px] w-full items-center justify-center rounded-2xl border-2 border-surface-border bg-surface-card px-5 text-base font-bold text-text-primary disabled:opacity-60";

export default function FriendsRound() {
  const round = useFriendsRound();
  return (
    <div className="mx-auto w-full max-w-[27rem] pb-8 md:max-w-3xl md:pt-4">
      {/* First, so a paid helper reads it before spending any time here. */}
      {round.otherPage === "helper" && (
        <p className="mb-1 flex items-center justify-between gap-3 border-b border-surface-border text-sm text-text-secondary-strong">
          Signed in as a helper — your picks here count too.
          <OtherPageLink>Go to Taste Arena</OtherPageLink>
        </p>
      )}
      <CurrentScreen round={round} />
      {round.otherPage === "owner" && (
        <p className="mt-10 text-center text-sm">
          <OtherPageLink>Your own sets</OtherPageLink>
        </p>
      )}
    </div>
  );
}

function OtherPageLink({ children }: { children: string }) {
  return (
    <Link
      href="/grade/arena"
      className="inline-flex min-h-[44px] items-center font-semibold text-kit-accent underline underline-offset-4"
    >
      {children}
    </Link>
  );
}

function CurrentScreen({ round }: { round: Round }) {
  const { screen } = round;
  switch (screen.at) {
    case "loading":
      return <RoundLoading />;
    case "play":
      return (
        <>
          <Top step={screen.step} streak={round.streak} back={round.back} />
          <Heading key={screen.pair.id}>Tap your guess on each card</Heading>
          <div className="mt-3 grid gap-3 md:grid-cols-2 md:gap-4">
            {SIDES.map((side) => (
              <PlayCard
                key={`${screen.pair.id}-${side}`}
                side={side}
                card={screen.pair[side]}
                picked={round.picks[side]}
                disabled={round.busy}
                onGuess={(option) => round.guess(side, option)}
              />
            ))}
          </div>
          <Problem words={round.problem}>
            <button type="button" className={PRIMARY} disabled={round.busy} onClick={round.resend}>
              Try again
            </button>
          </Problem>
        </>
      );
    case "pick": {
      const { answers } = screen.pair;
      if (!answers) return null;
      return (
        <>
          <Top step={screen.step} streak={round.streak} back={round.back} />
          <div className="mt-4 grid grid-cols-2 gap-3 md:gap-4">
            {SIDES.map((side) => (
              <AnswerTile
                key={`${screen.pair.id}-${side}`}
                side={side}
                card={screen.pair[side]}
                answer={answers[side]}
              />
            ))}
          </div>
          <Heading key={screen.pair.id} className="mt-6 text-center" describedBy="round-answer-a round-answer-b">
            Which was more fun to play?
          </Heading>
          <div className="mx-auto mt-4 grid max-w-md grid-cols-2 gap-3">
            {VERDICTS.map(({ value, label }) => (
              <button
                key={value}
                type="button"
                className={`${QUIET} enabled:hover:border-text-primary`}
                aria-pressed={screen.pair.verdict === value}
                disabled={round.busy}
                onClick={() => round.pick(value)}
              >
                {label}
              </button>
            ))}
          </div>
          <Problem words={round.problem} />
        </>
      );
    }
    case "sign_in":
      return (
        <Message title="That is the whole game" face>
          <p>
            A round is up to six pairs, about two minutes. Sign in to save your picks and start a streak.
          </p>
          <SignIn round={round} />
        </Message>
      );
    case "done":
      return <Done result={screen.result} round={round} />;
    case "no_cards":
      return (
        <Message title={screen.why === "played" ? "You have played them all" : "Not enough cards right now"} face>
          <p>
            {screen.why === "played"
              ? "That was every good pair we have right now. "
              : "We do not have enough good ones for a round just now. "}
            New ones come in every day, so {screen.byLink ? "open your link again" : "come back"} tomorrow.
          </p>
          <Link href="/" className={PRIMARY}>
            See what the world thinks
          </Link>
        </Message>
      );
    case "no_link":
      return (
        <Message title={screen.why === "off" ? "This link does not work" : "This page opens with a link"}>
          <p>
            {screen.why === "off"
              ? "It may have been switched off. Ask whoever sent it for a new one."
              : "Ask the person who told you about it to send you one."}{" "}
            Already playing? Sign in to go on.
          </p>
          <SignIn round={round} />
        </Message>
      );
    case "trouble":
      return (
        <Message title="The cards did not load">
          <p>That is on us. Give it a moment and try again.</p>
          <button type="button" className={PRIMARY} onClick={round.retry}>
            Try again
          </button>
        </Message>
      );
  }
}

/** Where you are: the pair, a dot for each, and days in a row. */
function Top({ step, streak, back }: { step: Step; streak: number; back: (() => void) | null }) {
  return (
    <div>
      <div className="flex min-h-[44px] items-center gap-2">
        {back && (
          <button
            type="button"
            onClick={back}
            className="-ml-2 min-h-[44px] px-2 text-sm font-semibold text-text-secondary-strong"
          >
            <span aria-hidden="true">‹ </span>Back
          </button>
        )}
        <p className="text-sm font-bold text-text-primary">
          {step.warmUp ? "Warm-up" : `Pair ${step.index + 1} of ${step.total}`}
        </p>
        {step.warmUp ? (
          <p className="ml-auto text-xs text-text-secondary-strong">Just for practice, not saved</p>
        ) : (
          streak > 1 && (
            <p className="ml-auto text-sm font-bold text-text-primary">
              <span aria-hidden="true">🔥 {streak}</span>
              <span className="sr-only">{streak} days in a row</span>
            </p>
          )
        )}
      </div>
      {!step.warmUp && (
        <div aria-hidden="true" className="flex gap-1.5">
          {Array.from({ length: step.total }, (_, i) => (
            <span
              key={i}
              className={`h-1.5 flex-1 rounded-full ${i <= step.index ? "bg-kit-accent" : "bg-surface-border"}`}
            />
          ))}
        </div>
      )}
    </div>
  );
}

/** Each screen's heading takes focus as it appears, so a screen reader follows along. */
function Heading({
  children,
  className = "mt-4",
  describedBy,
}: {
  children: ReactNode;
  className?: string;
  describedBy?: string;
}) {
  const ref = useRef<HTMLHeadingElement>(null);
  useEffect(() => {
    ref.current?.focus({ preventScroll: true });
    window.scrollTo?.({ top: 0 });
  }, []);
  return (
    <h1
      ref={ref}
      tabIndex={-1}
      aria-describedby={describedBy}
      className={`text-xl font-bold text-text-primary outline-none ${className}`}
    >
      {children}
    </h1>
  );
}

function Problem({ words, children }: { words: string | null; children?: ReactNode }) {
  if (!words) return null;
  return (
    <div className="mx-auto mt-4 max-w-md space-y-3 text-center">
      <p role="alert" className="text-sm font-semibold text-text-primary">
        {words}
      </p>
      {children}
    </div>
  );
}

function Message({ title, face = false, children }: { title: string; face?: boolean; children: ReactNode }) {
  return (
    <div className="mx-auto mt-6 max-w-sm space-y-4 rounded-2xl bg-surface-card p-6 text-center text-base text-text-secondary-strong shadow-card">
      {face && <Clover />}
      <Heading key={title} className="">
        {title}
      </Heading>
      {children}
    </div>
  );
}

function Clover({ happy = true }: { happy?: boolean }) {
  return (
    <div aria-hidden="true" className="flex justify-center">
      <CloverSvg stage={3} mood={happy ? "delighted" : "curious"} />
    </div>
  );
}

function SignIn({ round }: { round: Round }) {
  // Loaded now, so the window opens at the tap. A browser blocks one that opens later.
  useEffect(() => {
    void preloadFirebaseAuth().catch(() => undefined);
  }, []);
  return (
    <div className="space-y-3">
      <fieldset disabled={round.busy} className="disabled:opacity-60">
        <legend className="sr-only">Sign in</legend>
        <SignInProviderButtons
          testIdPrefix="round-sign-in"
          onApple={() => round.signIn("apple")}
          onGoogle={() => round.signIn("google")}
        />
      </fieldset>
      {round.busy && <p role="status">Signing you in</p>}
      {round.problem && (
        <p role="alert" className="text-sm font-semibold text-text-primary">
          {round.problem}
        </p>
      )}
    </div>
  );
}

function Done({ result, round }: { result: RoundResult; round: Round }) {
  // The cookie notice has waited until now, as it does on the Daily.
  useEffect(() => {
    window.dispatchEvent(new Event(GUESS_FIRST_RESULT_EVENT));
  }, []);
  const facts: [string, string][] = [
    ["Pairs judged", String(result.pairs)],
    ["Guesses right", `${result.right} of ${result.guesses}`],
  ];
  if (result.closest_miss !== null) facts.push(["Closest miss", `${points(result.closest_miss)} off`]);
  facts.push(["Streak", result.streak === 1 ? "1 day" : `${result.streak} days`]);
  return (
    <Message title="Nice round" face>
      <dl data-testid="round-result" className="divide-y divide-surface-border text-left">
        {facts.map(([name, value]) => (
          <div key={name} className="flex items-baseline justify-between gap-4 py-2.5">
            <dt>{name}</dt>
            <dd className="text-lg font-bold tabular-nums text-text-primary">{value}</dd>
          </div>
        ))}
      </dl>
      <p className="font-semibold text-text-primary">{result.line}</p>
      {/* #16662: how far this round took the next edition of their radar. This screen
          is shown only once the last pick is saved, so one read on arrival is current. */}
      <RadarProgressStrip surface="grade" />
      <div className="space-y-3">
        <button type="button" className={PRIMARY} onClick={round.playAgain}>
          Play again
        </button>
        <Link href="/" className={QUIET}>
          Done
        </Link>
      </div>
    </Message>
  );
}

export function RoundLoading() {
  return (
    <div role="status" aria-label="Loading your cards" className="animate-pulse motion-reduce:animate-none">
      <div className="h-5 w-28 rounded bg-surface-border" />
      <div className="mt-6 grid gap-3 md:grid-cols-2 md:gap-4">
        {SIDES.map((side) => (
          <div key={side} className="h-56 rounded-2xl bg-surface-card shadow-card md:h-72" />
        ))}
      </div>
    </div>
  );
}
