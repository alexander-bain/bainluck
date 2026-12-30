"use client";

// After card 15, for ad visitors in the version with rivals (#15273): the player's score beside the AI
// bots', and why each bot answered as it did.

import { useState } from "react";

import { botsHeadline, type BotGame } from "@/lib/guess/bots";
import { fullPoints, guessLabel, pointsFor } from "@/lib/guess/engine";
import type { GamePack } from "@/lib/guess/types";

import { PANEL } from "./playStyles";

export function BotsResult({ pack, mine, bots }: { pack: GamePack; mine: number; bots: BotGame[] }) {
  const [open, setOpen] = useState<string | null>(null);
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
    </section>
  );
}
