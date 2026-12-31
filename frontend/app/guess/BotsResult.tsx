"use client";

// After card 15, for ad visitors in the version with rivals and for anyone who keeps a record (#15273):
// the player's score beside the AI bots', why each bot answered as it did, and a record against them.

import { useEffect, useState } from "react";

import { preloadFirebaseAuth } from "@/lib/firebase";
import { trackGuessSignInGateShown, trackGuessSignInGateTap } from "@/lib/guess/analytics";
import type { GuessBotsRecord } from "@/lib/guess/api";
import { botsHeadline, botsRecordLine, keepBotsRecord, type BotGame } from "@/lib/guess/bots";
import { fullPoints, guessLabel, pointsFor } from "@/lib/guess/engine";
import type { GamePack } from "@/lib/guess/types";

import { PANEL } from "./playStyles";
import SignInProviderButtons from "./SignInProviderButtons";

interface Props {
  pack: GamePack;
  mine: number;
  bots: BotGame[];
  /** A signed-in player's days against the bots, once this game is in it. */
  record?: GuessBotsRecord | null;
  /** For someone who isn't signed in. */
  signIn?: { error: string | null; onApple: () => void; onGoogle: () => void } | null;
}

export function BotsResult({ pack, mine, bots, record = null, signIn = null }: Props) {
  const [open, setOpen] = useState<string | null>(null);
  const [asking, setAsking] = useState(false);
  const recordShown = bots.length > 0 && record !== null;
  useEffect(() => {
    if (recordShown) keepBotsRecord();
  }, [recordShown]);
  if (bots.length === 0) return null;
  const rows = [
    ...bots.map(({ key, name, points }) => ({ key, name, points })),
    { key: "you", name: "You", points: mine },
  ].sort((a, b) => b.points - a.points || (a.key === "you" ? -1 : b.key === "you" ? 1 : 0));
  const shown = bots.find((bot) => bot.key === open) ?? null;
  return (
    <section className={`${PANEL} space-y-3`} data-testid="bots-result">
      <div className="text-center">
        <h3 className="text-2xl font-black leading-tight text-text-primary" data-testid="bots-headline">
          {botsHeadline(mine, bots)}
        </h3>
        <p className="mt-1 text-sm text-text-secondary">They played the same {pack.cards.length} cards, with no internet.</p>
      </div>
      <ol className="space-y-1" aria-label="Your score beside the AI bots">
        {rows.map(({ key, name, points }) => (
          <li
            key={key}
            data-testid={`bots-row-${key}`}
            className={`flex items-center justify-between rounded-2xl px-3 py-2 text-base text-text-primary ${
              key === "you" ? "border-2 border-text-primary font-black" : "border-2 border-surface-border font-semibold"
            }`}
          >
            <span>{name}</span>
            <span>{points}</span>
          </li>
        ))}
      </ol>
      <div>
        <p className="text-sm font-black text-text-primary">See how they thought</p>
        <div className="mt-2 flex gap-2">
          {bots.map(({ key, name }) => (
            <button
              key={key}
              type="button"
              aria-expanded={open === key}
              onClick={() => setOpen(open === key ? null : key)}
              data-testid={`bots-open-${key}`}
              className={`min-h-[44px] flex-1 rounded-2xl border-2 px-2 text-sm font-black text-text-primary ${
                open === key ? "border-text-primary bg-surface-elevated" : "border-surface-border bg-surface-card"
              }`}
            >
              {name}
            </button>
          ))}
        </div>
        {shown && (
          <ol className="mt-3 space-y-3" data-testid="bots-reasons" aria-label={`${shown.name}'s answers`}>
            {pack.cards.map((card, i) => {
              const answer = shown.answers[i];
              const right = pointsFor(card, answer) === fullPoints(card);
              return (
                <li key={card.id} className="text-sm text-text-primary">
                  <span className="font-bold">
                    {card.short}: {guessLabel(card, answer)}
                    {right ? " ✓" : ""}
                  </span>
                  {right && <span className="sr-only"> Right</span>}
                  {shown.reasons[i] && <span className="block text-text-secondary">{shown.reasons[i]}</span>}
                </li>
              );
            })}
          </ol>
        )}
      </div>
      {record && (
        <p className="text-center text-base font-black text-text-primary" data-testid="bots-record">
          {botsRecordLine(record)}
        </p>
      )}
      {!record && signIn && (
        <div className="space-y-2" data-testid="bots-sign-in-ask">
          <p className="text-sm text-text-primary">
            Can you beat them day after day? Sign in and we&apos;ll keep your record. It&apos;s free.
          </p>
          {asking ? (
            <SignInProviderButtons
              testIdPrefix="bots-sign-in"
              errorText={signIn.error}
              onApple={() => {
                keepBotsRecord();
                trackGuessSignInGateTap({ game: "daily", action: "apple" });
                signIn.onApple();
              }}
              onGoogle={() => {
                keepBotsRecord();
                trackGuessSignInGateTap({ game: "daily", action: "google" });
                signIn.onGoogle();
              }}
            />
          ) : (
            <button
              type="button"
              className="min-h-[48px] w-full rounded-2xl border-2 border-text-primary bg-surface-card px-5 text-base font-black text-text-primary"
              data-testid="bots-sign-in-button"
              onClick={() => {
                void preloadFirebaseAuth().catch(() => {});
                setAsking(true);
                trackGuessSignInGateShown({ game: "daily" });
              }}
            >
              Keep my record
            </button>
          )}
        </div>
      )}
    </section>
  );
}
