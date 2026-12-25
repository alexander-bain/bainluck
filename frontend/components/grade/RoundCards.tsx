"use client";

import { useState } from "react";

import { getCat } from "@/components/discover/constants";
import { resolvesLabel } from "@/components/discover/utils";
import { resolveDiscoverFuturesVisual } from "@/lib/discover/discoverEntityVisual";
import type { CardAnswer, RoundCard, Side } from "@/lib/friendsRound";

/** How Discover frames each kind of picture: marks and covers whole, faces from the top. */
function framing(presentation: string | null, url: string): string {
  if (presentation === "logo") return "object-contain p-3";
  if (presentation === "cover") return "object-contain py-2";
  if (presentation !== "portrait") return "object-cover object-center";
  return url.includes("espncdn.com/i/headshots/") ? "object-contain object-bottom" : "object-cover object-top";
}

/** The picture Discover would show for this market, or its stand-in when there is none. */
function CardArt({ card, className }: { card: RoundCard; className: string }) {
  const [broken, setBroken] = useState(false);
  const visual = resolveDiscoverFuturesVisual({
    name: card.title,
    llm_sport_category: card.llm_sport_category,
    top_outcomes: card.options.map((option) => ({ name: option.label })),
    image_url: card.image_url,
  });
  const { monogram } = visual;
  if (visual.imageUrl && !broken) {
    return (
      <div className={`overflow-hidden bg-surface-elevated ${className}`}>
        {/* eslint-disable-next-line @next/next/no-img-element */}
        <img
          src={visual.imageUrl}
          alt=""
          className={`h-full w-full ${framing(visual.presentation, visual.imageUrl)}`}
          onError={() => setBroken(true)}
        />
      </div>
    );
  }
  return (
    <div
      aria-hidden="true"
      className={`flex items-center justify-center text-3xl font-bold text-text-inverse ${className}`}
      style={{ background: `linear-gradient(135deg, ${monogram.bgHex}, ${monogram.accentHex})` }}
    >
      {visual.kind === "topic" ? getCat(card.llm_sport_category).emoji : monogram.initials}
    </div>
  );
}

function Letter({ side }: { side: Side }) {
  return (
    <span className="inline-flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-text-primary text-xs font-bold text-text-inverse">
      {side.toUpperCase()}
    </span>
  );
}

/** A card to guess on. The guess can change until both cards have one. */
export function PlayCard({
  side,
  card,
  picked,
  disabled,
  onGuess,
}: {
  side: Side;
  card: RoundCard;
  picked: string | undefined;
  disabled: boolean;
  onGuess: (option: string) => void;
}) {
  const titleId = `round-card-${side}`;
  const by = resolvesLabel(card.resolution_date);
  return (
    <section
      aria-labelledby={titleId}
      data-testid={`round-card-${side}`}
      className="flex flex-col overflow-hidden rounded-2xl bg-surface-card shadow-card"
    >
      {/* Short enough that both cards fit on a phone between Safari's bars. */}
      <CardArt
        card={card}
        className="h-16 md:h-32 [@media(min-height:740px)_and_(max-width:767px)]:h-24"
      />
      <div className="flex flex-1 flex-col p-4">
        <div className="flex items-start gap-2">
          <Letter side={side} />
          <h2 id={titleId} className="text-lg font-bold leading-snug text-text-primary">
            {card.title}
          </h2>
        </div>
        {by && <p className="mt-1 pl-8 text-xs text-text-secondary-strong">{by}</p>}
        <div role="group" aria-labelledby={titleId} className="mt-auto grid grid-cols-2 gap-2 pt-3">
          {card.options.map((option) => (
            <button
              key={option.id}
              type="button"
              aria-pressed={picked === option.id}
              disabled={disabled}
              onClick={() => onGuess(option.id)}
              className={`min-h-[48px] rounded-xl border-2 px-3 py-2 text-base font-bold leading-tight transition-colors ${
                picked === option.id
                  ? "border-text-primary bg-text-primary text-text-inverse"
                  : "border-surface-border bg-surface-card text-text-primary enabled:hover:border-text-primary"
              }`}
            >
              {option.label}
            </button>
          ))}
        </div>
      </div>
    </section>
  );
}

/** "1 point", "24 points" */
export const points = (count: number) => (count === 1 ? "1 point" : `${count} points`);

/** The answer to one card, next to the other one. */
export function AnswerTile({ side, card, answer }: { side: Side; card: RoundCard; answer: CardAnswer }) {
  const yes = answer.options.find((option) => option.id === "yes");
  return (
    <section
      id={`round-answer-${side}`}
      aria-label={`Card ${side.toUpperCase()}`}
      className="flex flex-col overflow-hidden rounded-2xl bg-surface-card shadow-card"
    >
      <CardArt card={card} className="h-14 md:h-24" />
      <div className="flex flex-1 flex-col p-3">
        <div className="flex items-start gap-2">
          <Letter side={side} />
          <p className="line-clamp-3 text-sm font-semibold leading-snug text-text-primary">{card.title}</p>
        </div>
        <p className="mt-auto pt-3 text-4xl font-bold tabular-nums leading-none text-text-primary">
          {card.kind === "yes_no" && yes ? yes.percent : answer.favorite_percent}%
        </p>
        <p className="mt-1 text-xs text-text-secondary-strong">
          {card.kind === "yes_no" ? "chance of Yes" : answer.favorite_label}
        </p>
        <p
          className={`mt-3 flex items-center gap-1.5 rounded-lg px-2 py-1.5 text-xs font-semibold ${
            answer.right ? "bg-kit-accent/10 text-kit-accent" : "bg-surface-elevated text-text-secondary-strong"
          }`}
        >
          <Mark right={answer.right} />
          <span className="min-w-0">
            You said {answer.picked_label}
            {answer.right ? "" : card.kind === "named" ? ` (${answer.picked_percent}%)` : ""}
          </span>
        </p>
      </div>
    </section>
  );
}

function Mark({ right }: { right: boolean }) {
  return (
    <svg
      viewBox="0 0 16 16"
      role="img"
      aria-label={right ? "Right" : "Not this time"}
      className="h-4 w-4 shrink-0"
      fill="none"
      stroke="currentColor"
      strokeWidth="2.5"
      strokeLinecap="round"
      strokeLinejoin="round"
    >
      <path d={right ? "M3 8.5l3.2 3.2L13 5" : "M4 4l8 8M12 4l-8 8"} />
    </svg>
  );
}
