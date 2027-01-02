"use client";

// The front of a card: its picture and the thing a player answers with.
//
// A TAP CARD (430: A) is answered with one tap, then locked in:
//
//   side      a picture of the subject, and two buttons: below 50%, above 50%
//   versus    two things, one above the other: tap the more likely
//   four      a picture of the subject, and four numbers: tap the world's
//   leader    four names: tap the favorite
//
// A SLIDER CARD (429: A) changes its picture from card to card, because
// playtesting asked for "more visual diversity between cards":
//
//   straight  a big picture of the subject
//   given     the number you are told, drawn as a bar, above the one you guess
//   rest      the three favorites crossed out, and "anyone else" lit up
//   count     a dot for every team, filling as you slide
//   duo       two sliders, one for each number

import { duoParts, isValidGuess, packDuo, startGuess } from "@/lib/guess/engine";
import type { ChanceCard, CountCard, DuoCard, FourCard, LeaderCard, PackCard, SideCard, VersusCard } from "@/lib/guess/types";

import { nudgeClass } from "./useCardOneNudge";
import { CloverPicks, type CloverPick } from "./useCloverFirst";

export interface TopicTint {
  panel: string;
  chip: string;
}

const TINTS: Record<string, TopicTint> = {
  Sports: { panel: "bg-emerald-50 border-emerald-200", chip: "bg-emerald-100 text-emerald-900" },
  "Screen and games": { panel: "bg-fuchsia-50 border-fuchsia-200", chip: "bg-fuchsia-100 text-fuchsia-900" },
  "Stars and sky": { panel: "bg-sky-50 border-sky-200", chip: "bg-sky-100 text-sky-900" },
  Stars: { panel: "bg-fuchsia-50 border-fuchsia-200", chip: "bg-fuchsia-100 text-fuchsia-900" },
  "Odd stuff": { panel: "bg-sky-50 border-sky-200", chip: "bg-sky-100 text-sky-900" },
};

export function tintFor(topic: string): TopicTint {
  return TINTS[topic] ?? { panel: "bg-surface-elevated border-surface-border", chip: "bg-surface-elevated text-text-primary" };
}

interface FaceProps {
  card: PackCard;
  /** The guess being made. `null` on a tap card until something is tapped. */
  value: number | null;
  onChange: (value: number) => void;
  /** Taller answers with bigger words, on a card with two answers. */
  big?: boolean;
  /** Each of two answers by its short name, with its full words small under it. */
  short?: boolean;
  /** Nothing tapped for a while on a card with two answers: they move a little, in turn. */
  nudged?: boolean;
  /** The clover picked first on a card with two answers. The nudge takes its place. */
  cloverPick?: CloverPick | null;
  /**
   * A slider opened by itself from a friend's link, with their words above it: no drawing on a short
   * phone, and a number that leaves the buttons beside it their room on a narrow one.
   */
  compact?: boolean;
}

// ---- tap cards --------------------------------------------------------------

const TAP_BASE = "w-full rounded-3xl border-2 px-3 py-2 text-left transition-transform active:scale-95";
const TAP_ON = "border-text-primary bg-text-primary text-white";
const TAP_OFF = "border-surface-border bg-surface-card text-text-primary";

/** One thing to tap. The one tapped turns solid; nothing is sent until Lock in. */
function Tap({
  place,
  value,
  onChange,
  label,
  children,
  center,
  tall,
  move = "",
}: {
  place: number;
  value: number | null;
  onChange: (value: number) => void;
  label: string;
  children: React.ReactNode;
  center?: boolean;
  tall?: boolean;
  move?: string;
}) {
  const on = value === place;
  return (
    <button
      type="button"
      aria-pressed={on}
      aria-label={label}
      onClick={() => onChange(place)}
      data-testid={`tap-${place}`}
      className={`${tall ? "min-h-[112px]" : "min-h-[64px]"} ${TAP_BASE} ${on ? TAP_ON : TAP_OFF} ${center ? "text-center" : ""}${move}`}
    >
      {children}
    </button>
  );
}

/** Beside the answers, not under them, where a short phone's privacy notice would cover it. */
function TapYourGuess() {
  return (
    <span className="relative z-10 rounded-full bg-text-primary px-4 py-1 text-sm font-black normal-case leading-5 tracking-normal text-white" data-testid="nudge-words">
      Tap your guess
    </span>
  );
}

/** As tall as the nudge, and in its place, so the answers never move. */
function BetweenAnswers({ nudged, cloverPick }: { nudged: boolean; cloverPick: CloverPick | null }) {
  if (nudged || !cloverPick) return <TapYourGuess />;
  return (
    <span className="relative z-10 inline-flex h-7 align-top items-center gap-1.5 rounded-full border-2 border-surface-border bg-surface-card px-3 text-sm font-black normal-case leading-5 tracking-normal text-text-primary">
      <CloverPicks pick={cloverPick} />
    </span>
  );
}

/** The subject, drawn large, as on a plain slider card. */
function SubjectPicture({ topic, emoji, extras }: { topic: string; emoji: string; extras: string[] }) {
  const tint = tintFor(topic);
  return (
    <div className={`relative flex h-20 items-center justify-center overflow-hidden rounded-3xl border-2 ${tint.panel}`} aria-hidden="true">
      <span className="absolute left-8 top-2 -rotate-12 text-3xl">{extras[0]}</span>
      <span className="text-5xl">{emoji}</span>
      <span className="absolute bottom-2 right-8 rotate-12 text-3xl">{extras[1]}</span>
    </div>
  );
}

function SideFace({
  card,
  value,
  onChange,
  big,
  nudged = false,
  cloverPick = null,
}: {
  card: SideCard;
  value: number | null;
  onChange: (value: number) => void;
  big?: boolean;
  nudged?: boolean;
  cloverPick?: CloverPick | null;
}) {
  return (
    <div className="space-y-2">
      <SubjectPicture topic={card.topic} emoji={card.emoji} extras={card.extras} />
      <div className="relative grid grid-cols-2 gap-2">
        {/* In the gap over the two answers: 28px, of which 14 on the picture's edge and 6 on theirs. */}
        {(nudged || cloverPick) && (
          <div className="absolute -top-[22px] left-1/2 z-10 flex -translate-x-1/2 whitespace-nowrap" aria-hidden="true">
            <BetweenAnswers nudged={nudged} cloverPick={cloverPick} />
          </div>
        )}
        <Tap place={0} value={value} onChange={onChange} label="Below 50 percent" center tall={big} move={nudgeClass(nudged, false)}>
          <span className="block text-2xl" aria-hidden="true">
            ⬇️
          </span>
          <span className={`block font-black ${big ? "text-xl" : "text-lg"}`}>Below 50%</span>
          <span className={`block text-sm font-semibold ${value === 0 ? "text-white" : "text-text-secondary"}`}>less likely than not</span>
        </Tap>
        <Tap place={1} value={value} onChange={onChange} label="Above 50 percent" center tall={big} move={nudgeClass(nudged, true)}>
          <span className="block text-2xl" aria-hidden="true">
            ⬆️
          </span>
          <span className={`block font-black ${big ? "text-xl" : "text-lg"}`}>Above 50%</span>
          <span className={`block text-sm font-semibold ${value === 1 ? "text-white" : "text-text-secondary"}`}>more likely than not</span>
        </Tap>
      </div>
    </div>
  );
}

function VersusFace({
  card,
  value,
  onChange,
  big,
  short,
  nudged = false,
  cloverPick = null,
}: {
  card: VersusCard;
  value: number | null;
  onChange: (value: number) => void;
  big?: boolean;
  short?: boolean;
  nudged?: boolean;
  cloverPick?: CloverPick | null;
}) {
  return (
    <div className="space-y-1.5">
      {card.options.map((option, i) => (
        <div key={option.label}>
          {i === 1 && (
            <div className="py-0.5 text-center text-sm font-black uppercase tracking-wide text-text-secondary" aria-hidden="true">
              {/* As tall as "or", so neither answer moves for it. */}
              {nudged || cloverPick ? <span className="-my-1 inline-block"><BetweenAnswers nudged={nudged} cloverPick={cloverPick} /></span> : "or"}
            </div>
          )}
          <Tap place={i} value={value} onChange={onChange} label={short ? `${option.short}. ${option.label}` : option.label} tall={big} move={nudgeClass(nudged, i === 1)}>
            <span className="flex items-center gap-3">
              <span className={big ? "text-5xl" : "text-4xl"} aria-hidden="true">
                {option.emoji}
              </span>
              <span className={`min-w-0 flex-1 font-black leading-snug ${big || short ? "text-xl" : "text-base"}`}>
                {short ? option.short : option.label}
                {short && (
                  <span className={`block text-sm font-semibold ${value === i ? "text-white" : "text-text-secondary"}`} data-testid="full-words">
                    {option.label}
                  </span>
                )}
              </span>
            </span>
          </Tap>
        </div>
      ))}
    </div>
  );
}

function FourFace({ card, value, onChange }: { card: FourCard; value: number | null; onChange: (value: number) => void }) {
  return (
    <div className="space-y-2">
      <SubjectPicture topic={card.topic} emoji={card.emoji} extras={card.extras} />
      <div className="grid grid-cols-4 gap-1.5" data-testid="four-numbers">
        {card.options.map((percent, i) => (
          <Tap key={percent} place={i} value={value} onChange={onChange} label={`${percent} percent`} center>
            <span className="block text-2xl font-black tabular-nums">{percent}%</span>
          </Tap>
        ))}
      </div>
      <p className="text-center text-sm font-semibold text-text-secondary">One of these four is what the world says.</p>
    </div>
  );
}

function LeaderFace({ card, value, onChange }: { card: LeaderCard; value: number | null; onChange: (value: number) => void }) {
  return (
    <div className="grid grid-cols-2 gap-2" data-testid="leader-options">
      {card.options.map((option, i) => (
        <Tap key={option.label} place={i} value={value} onChange={onChange} label={option.label} center>
          <span className="block text-3xl" aria-hidden="true">
            {option.emoji}
          </span>
          <span className="block text-sm font-black leading-tight">{option.label}</span>
        </Tap>
      ))}
    </div>
  );
}

// ---- slider cards -----------------------------------------------------------

/** As large as the four buttons beside it leave room for, which on most phones is as large as the others. */
const fittedNumber = (value: number) =>
  `${value > 99 ? "text-[min(3rem,calc((100vw-260px)/3.05))]" : "text-[min(3rem,calc((100vw-260px)/2.4))]"} flex h-11 items-center leading-none`;

/** A number, the buttons that nudge it, and the slider under it. */
function Dial({
  value,
  max,
  suffix,
  steps,
  label,
  testId,
  onChange,
  compact = false,
}: {
  value: number;
  max: number;
  suffix: string;
  steps: number[];
  label: string;
  testId: string;
  onChange: (value: number) => void;
  compact?: boolean;
}) {
  const set = (next: number) => onChange(Math.max(0, Math.min(max, next)));
  const step = (by: number) => (
    <button
      key={by}
      type="button"
      onClick={() => set(value + by)}
      aria-label={`${by > 0 ? "Up" : "Down"} ${Math.abs(by)}`}
      className="min-h-[44px] min-w-[44px] rounded-2xl border-2 border-surface-border bg-surface-card text-sm font-black text-text-primary active:scale-95"
    >
      {by > 0 ? `+${by}` : `−${Math.abs(by)}`}
    </button>
  );
  return (
    <div>
      <div className="flex items-center justify-between gap-1">
        <div className="flex gap-1">{steps.filter((s) => s < 0).map(step)}</div>
        <div className={`${compact ? fittedNumber(value) : "text-5xl"} font-black tabular-nums text-text-primary`} data-testid={testId}>
          {value}
          {suffix}
        </div>
        <div className="flex gap-1">{steps.filter((s) => s > 0).map(step)}</div>
      </div>
      <input
        type="range"
        min={0}
        max={max}
        step={1}
        value={value}
        onChange={(e) => set(Number(e.target.value))}
        aria-label={label}
        data-testid={`${testId}-slider`}
        className="h-10 w-full touch-none accent-accent-brand"
      />
    </div>
  );
}

function PercentScale() {
  return (
    <div className="flex justify-between text-sm font-semibold text-text-secondary">
      <span>0% never</span>
      <span>50% even chance</span>
      <span>100% certain</span>
    </div>
  );
}

/**
 * `compact`: a short phone has no room for a drawing. What the card tells people before they guess stays
 * on every phone, and on the shortest it is down to its words and its number.
 */
function ChancePicture({ card, compact }: { card: ChanceCard; compact: boolean }) {
  const tint = tintFor(card.topic);
  const extra = compact ? " [@media(max-height:599px)]:hidden" : "";

  if (card.given) {
    return (
      <div
        className={`rounded-3xl border-2 p-3 ${tint.panel}${compact ? " [@media(max-height:599px)]:flex [@media(max-height:599px)]:items-center [@media(max-height:599px)]:gap-2 [@media(max-height:599px)]:py-1.5" : ""}`}
        data-testid="given"
      >
        <div className="flex min-w-0 flex-1 items-center gap-3">
          <span className={`text-4xl${extra}`} aria-hidden="true">
            {card.emoji}
          </span>
          <div className="min-w-0 flex-1">
            <div className={`text-xs font-black uppercase tracking-wide text-text-secondary${extra}`}>A number to go on</div>
            <div className="text-sm font-bold leading-snug text-text-primary">{card.given.text}</div>
          </div>
        </div>
        <div className={`mt-2 flex items-center gap-2${compact ? " [@media(max-height:599px)]:mt-0" : ""}`}>
          <span className={`block h-3 flex-1 overflow-hidden rounded-full bg-surface-card${extra}`}>
            <span className="block h-full rounded-full bg-text-primary" style={{ width: `${card.given.percent}%` }} />
          </span>
          <span className="shrink-0 text-base font-black tabular-nums text-text-primary">{card.given.percent}%</span>
        </div>
      </div>
    );
  }

  if (card.parts) {
    const part = `flex min-h-[64px] flex-col items-center justify-center rounded-2xl${compact ? " [@media(max-height:599px)]:min-h-0" : ""}`;
    const name = compact ? "text-sm [@media(max-height:599px)]:text-xs" : "text-sm";
    return (
      <div className={`grid grid-cols-4 gap-1.5 rounded-3xl border-2 p-2 ${tint.panel}`} data-testid="favorites">
        {card.parts.map(({ label }) => (
          <div key={label} className={`${part} bg-surface-card px-1 text-center opacity-70`}>
            <span className={`text-lg${extra}`} aria-hidden="true">
              🚫
            </span>
            <span className={`${name} font-bold text-text-secondary line-through`}>{label}</span>
          </div>
        ))}
        <div className={`${part} border-2 border-text-primary bg-surface-card px-1 text-center`}>
          <span className={`text-2xl${extra}`} aria-hidden="true">
            {card.emoji}
          </span>
          <span className={`${name} font-black text-text-primary`}>Anyone else</span>
        </div>
      </div>
    );
  }

  return (
    <div
      className={`relative flex h-20 items-center justify-center overflow-hidden rounded-3xl border-2 ${tint.panel}${compact ? " [@media(max-width:767px)_and_(max-height:700px)]:hidden" : ""}`}
      aria-hidden="true"
    >
      <span className="absolute left-8 top-2 -rotate-12 text-3xl">{card.extras[0]}</span>
      <span className="text-5xl">{card.emoji}</span>
      <span className="absolute bottom-2 right-8 rotate-12 text-3xl">{card.extras[1]}</span>
    </div>
  );
}

function ChanceFace({ card, value, onChange, compact }: { card: ChanceCard; value: number; onChange: (value: number) => void; compact: boolean }) {
  return (
    <div className="space-y-2">
      <ChancePicture card={card} compact={compact} />
      <Dial
        value={value}
        max={100}
        suffix="%"
        steps={[-5, -1, 1, 5]}
        label="Your guess, from 0 to 100 percent"
        testId="guess-number"
        onChange={onChange}
        compact={compact}
      />
      <PercentScale />
    </div>
  );
}

function CountFace({ card, value, onChange }: { card: CountCard; value: number; onChange: (value: number) => void }) {
  const tint = tintFor(card.topic);
  const perRow = card.max > 20 ? Math.ceil(card.max / 2) : card.max;
  return (
    <div className="space-y-2">
      <div className={`rounded-3xl border-2 p-3 ${tint.panel}`}>
        <div className="grid gap-1" style={{ gridTemplateColumns: `repeat(${perRow}, minmax(0, 1fr))` }} aria-hidden="true" data-testid="count-dots">
          {Array.from({ length: card.max }, (_, i) => (
            <span
              key={i}
              className={`aspect-square rounded-full border-2 ${i < value ? "border-text-primary bg-text-primary" : "border-surface-border bg-surface-card"}`}
            />
          ))}
        </div>
        <div className="mt-2 flex items-center justify-center gap-2 text-sm font-bold text-text-primary">
          <span className="text-xl" aria-hidden="true">
            {card.emoji}
          </span>
          One dot for each of the {card.max} {card.noun}.
        </div>
      </div>
      <Dial
        value={value}
        max={card.max}
        suffix=""
        steps={[-1, 1]}
        label={`Your guess, from 0 to ${card.max} ${card.noun}`}
        testId="guess-number"
        onChange={onChange}
      />
      <div className="flex justify-between text-sm font-semibold text-text-secondary">
        <span>0 none</span>
        <span>{Math.round(card.max / 2)} half</span>
        <span>{card.max} all</span>
      </div>
    </div>
  );
}

function DuoFace({ card, value, onChange }: { card: DuoCard; value: number; onChange: (value: number) => void }) {
  const tint = tintFor(card.topic);
  const both = duoParts(value);
  const set = (which: number, next: number) => {
    const clean = Math.max(0, Math.min(100, next));
    onChange(which === 0 ? packDuo(clean, both[1]) : packDuo(both[0], clean));
  };
  const step = (which: number, by: number, subject: string) => (
    <button
      type="button"
      onClick={() => set(which, both[which] + by)}
      aria-label={`${by > 0 ? "Up" : "Down"} ${Math.abs(by)} for ${subject}`}
      className="min-h-[44px] min-w-[44px] shrink-0 rounded-2xl border-2 border-surface-border bg-surface-card text-sm font-black text-text-primary active:scale-95"
    >
      {by > 0 ? `+${by}` : `−${Math.abs(by)}`}
    </button>
  );
  // Two sliders have to fit one phone screen, so each keeps its number beside
  // its sentence and its nudge buttons at the ends of the slider.
  return (
    <div className="space-y-2">
      {card.parts.map((part, i) => (
        <div key={part.label} className={`rounded-3xl border-2 px-3 py-2 ${i === 0 ? tint.panel : "border-surface-border bg-surface-elevated"}`}>
          <div className="flex items-center gap-2">
            <span className="text-2xl" aria-hidden="true">
              {part.emoji}
            </span>
            <span className="min-w-0 flex-1 text-sm font-black leading-snug text-text-primary">{part.label}</span>
            <span className="shrink-0 text-3xl font-black tabular-nums text-text-primary" data-testid={`guess-number-${i + 1}`}>
              {both[i]}%
            </span>
          </div>
          <div className="mt-1 flex items-center gap-2">
            {step(i, -1, part.label)}
            <input
              type="range"
              min={0}
              max={100}
              step={1}
              value={both[i]}
              onChange={(e) => set(i, Number(e.target.value))}
              aria-label={`${part.label}: your guess, from 0 to 100 percent`}
              data-testid={`guess-number-${i + 1}-slider`}
              className="h-10 min-w-0 flex-1 touch-none accent-accent-brand"
            />
            {step(i, 1, part.label)}
          </div>
        </div>
      ))}
    </div>
  );
}

export default function CardFace({ card, value, onChange, big, short, nudged, cloverPick, compact = false }: FaceProps) {
  // A guess left over from another card never reaches this one.
  const safe = isValidGuess(card, value) ? value : startGuess(card);
  switch (card.kind) {
    case "side":
      return <SideFace card={card} value={safe} onChange={onChange} big={big} nudged={nudged} cloverPick={cloverPick} />;
    case "versus":
      return <VersusFace card={card} value={safe} onChange={onChange} big={big} short={short} nudged={nudged} cloverPick={cloverPick} />;
    case "four":
      return <FourFace card={card} value={safe} onChange={onChange} />;
    case "leader":
      return <LeaderFace card={card} value={safe} onChange={onChange} />;
    case "chance":
      return <ChanceFace card={card} value={safe ?? 50} onChange={onChange} compact={compact} />;
    case "count":
      return <CountFace card={card} value={safe ?? 0} onChange={onChange} />;
    case "duo":
      return <DuoFace card={card} value={safe ?? 0} onChange={onChange} />;
  }
}
