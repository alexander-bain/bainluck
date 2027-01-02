"use client";

// The back of a card: what the world thinks, with every player's guess beside
// it so the hits and misses can be seen at a glance.
//
// A tap card lists what could be tapped, marks the right one, and puts each
// player's initial on the one they tapped:
//
//   side      the world's number, then "above 50%" and "below 50%"
//   versus    the two things, each with its number as a bar
//   four      the world's number, then the four numbers that were offered
//   leader    the four names, strongest first, each with its number as a bar
//
// A slider card puts every guess on one line:
//
//   chance    the world's number on a 0-to-100 line
//   given     the same, plus the two numbers side by side as bars
//   rest      the same, plus the field split into the favorites and the rest
//   count     the world's count on a 0-to-max line, and the dots
//   duo       two lines, one for each number

import { duoParts, fullGuess } from "@/lib/guess/engine";
import type { ChanceCard, CountCard, DuoCard, FourCard, LeaderCard, PackCard, SideCard, VersusCard } from "@/lib/guess/types";
import PureLuckFace, { type PureLuckPose } from "./PureLuckFace";

/**
 * Call 247 / Call 249 (#15232): white check or cross inside a filled circle sized
 * in `em` so it scales with the surrounding heading/row typography.
 */
export function VerdictCircleMark({
  outcome,
  testId = "verdict-mark",
}: {
  outcome: "right" | "wrong";
  testId?: string;
}) {
  const isRight = outcome === "right";
  return (
    <span
      aria-hidden="true"
      data-testid={testId}
      className={`inline-flex h-[1.15em] w-[1.15em] shrink-0 items-center justify-center rounded-full text-white ${
        isRight ? "bg-accent-brand" : "bg-accent-danger"
      }`}
    >
      {isRight ? (
        <svg
          viewBox="0 0 16 16"
          className="h-[0.65em] w-[0.65em]"
          fill="none"
          stroke="currentColor"
          strokeWidth="2.75"
          strokeLinecap="round"
          strokeLinejoin="round"
          aria-hidden="true"
        >
          <path d="M3.5 8.5l3 3 6-7" />
        </svg>
      ) : (
        <svg
          viewBox="0 0 16 16"
          className="h-[0.62em] w-[0.62em]"
          fill="none"
          stroke="currentColor"
          strokeWidth="2.5"
          strokeLinecap="round"
          aria-hidden="true"
        >
          <path d="M4 4l8 8M12 4l-8 8" />
        </svg>
      )}
    </span>
  );
}

/**
 * Call 249 (#15232): first line of a card's reveal result, at title size, with
 * Call 247's filled mark and points (green on right, ordinary ink on not right).
 */
export function RevealVerdictBar({
  outcome,
  points,
  label,
}: {
  outcome: "right" | "wrong";
  points: number;
  label?: string;
}) {
  const isRight = outcome === "right";
  const tone = isRight ? "text-kit-accent" : "text-text-primary";
  return (
    <div
      className="flex flex-wrap items-center gap-2 text-2xl font-black leading-tight"
      data-testid="reveal-verdict"
      data-outcome={outcome}
    >
      <VerdictCircleMark outcome={outcome} testId="verdict-mark" />
      {label && (
        <span aria-hidden="true" data-testid="reveal-verdict-miss" className={tone}>
          {label}
        </span>
      )}
      <span
        aria-hidden="true"
        data-testid="reveal-verdict-points"
        className={`tabular-nums ${tone}`}
      >
        +{points}
      </span>
      <span className="sr-only">
        {label
          ? `${isRight ? "Right" : "Missed"}, ${label} +${points} points`
          : isRight
            ? `Right, +${points} points`
            : `Missed, +${points} points`}
      </span>
    </div>
  );
}

/** One player's answer on this card, with the color they wear everywhere on the page. */
export interface RevealSlot {
  name: string;
  guess: number;
  points: number;
  dot: string;
  house: boolean;
  pureLuckPose?: PureLuckPose;
}

interface Mark {
  name: string;
  value: number;
  dot: string;
  house?: boolean;
  pureLuckPose?: PureLuckPose;
}

function initial(name: string): string {
  return name.replace(/^The /, "").slice(0, 1).toUpperCase();
}

/** A line from 0 to `max` with the world's answer as a bar and each player as a dot. */
function Track({ answer, max, marks, ends }: { answer: number; max: number; marks: Mark[]; ends: [string, string, string] }) {
  const at = (value: number) => `${(Math.max(0, Math.min(max, value)) / max) * 100}%`;
  return (
    <div>
      <div className="relative mx-3 h-14" aria-hidden="true">
        <div className="absolute left-0 right-0 top-6 h-2 rounded-full bg-surface-elevated" />
        <div className="absolute top-2 h-10 w-1 -translate-x-1/2 rounded bg-text-primary" style={{ left: at(answer) }} />
        {marks.map((mark) =>
          mark.house ? (
            <div
              key={mark.name}
              className="absolute top-3.5 -translate-x-1/2"
              style={{ left: at(mark.value) }}
            >
              <PureLuckFace pose={mark.pureLuckPose ?? "idle"} size={24} />
            </div>
          ) : (
            <div
              key={mark.name}
              className={`absolute top-4 flex h-6 w-6 -translate-x-1/2 items-center justify-center rounded-full border-2 border-white text-xs font-black text-white ${mark.dot}`}
              style={{ left: at(mark.value) }}
            >
              {initial(mark.name)}
            </div>
          ),
        )}
      </div>
      <div className="mx-3 flex justify-between text-xs font-semibold text-text-secondary">
        <span>{ends[0]}</span>
        <span>{ends[1]}</span>
        <span>{ends[2]}</span>
      </div>
    </div>
  );
}

const PERCENT_ENDS: [string, string, string] = ["0%", "50%", "100%"];

function BarRow({ label, percent, strong }: { label: string; percent: number; strong: boolean }) {
  return (
    <div className="flex items-center gap-2">
      <span className={`w-28 shrink-0 text-sm leading-tight text-text-primary ${strong ? "font-black" : "font-semibold"}`}>{label}</span>
      <span className="block h-3 min-w-0 flex-1 overflow-hidden rounded-full bg-surface-elevated">
        <span className={`block h-full rounded-full ${strong ? "bg-accent-brand" : "bg-text-muted"}`} style={{ width: `${Math.max(2, percent)}%` }} />
      </span>
      <span className="w-10 shrink-0 text-right text-sm font-black tabular-nums text-text-primary">{percent}%</span>
    </div>
  );
}

function ChanceReveal({ card, slots, heading }: { card: ChanceCard; slots: RevealSlot[]; heading: boolean }) {
  return (
    <div className="space-y-2">
      <div className="text-center">
        {heading && <div className="text-sm font-bold uppercase tracking-wide text-text-secondary">The world says</div>}
        <div className="text-5xl font-black tabular-nums text-text-primary" data-testid="world-number">
          {card.answer}% chance
        </div>
      </div>
      <Track
        answer={card.answer}
        max={100}
        marks={slots.map((s) => ({
          name: s.name,
          value: s.guess,
          dot: s.dot,
          house: s.house,
          pureLuckPose: s.pureLuckPose,
        }))}
        ends={PERCENT_ENDS}
      />
      {card.given && (
        <div className="space-y-1.5 rounded-2xl border-2 border-surface-border bg-surface-card p-3" data-testid="given-bars">
          <BarRow label={card.given.label} percent={card.given.percent} strong={false} />
          <BarRow label={card.given.answerLabel} percent={card.answer} strong />
        </div>
      )}
      {card.parts && (
        <div className="space-y-1.5 rounded-2xl border-2 border-surface-border bg-surface-card p-3" data-testid="field-bars">
          {card.parts.map((part) => (
            <BarRow key={part.label} label={part.label} percent={part.percent} strong={false} />
          ))}
          <BarRow label="Anyone else" percent={card.answer} strong />
        </div>
      )}
    </div>
  );
}

function CountReveal({ card, slots }: { card: CountCard; slots: RevealSlot[] }) {
  const perRow = card.max > 20 ? Math.ceil(card.max / 2) : card.max;
  return (
    <div className="space-y-3">
      <div className="text-center">
        <div className="text-sm font-bold uppercase tracking-wide text-text-secondary">The world counts</div>
        <div className="text-5xl font-black tabular-nums text-text-primary" data-testid="world-number">
          {card.answer}
        </div>
        <div className="text-sm font-bold text-text-secondary">
          of {card.max} {card.noun}
        </div>
      </div>
      <div className="mx-3 grid gap-1" style={{ gridTemplateColumns: `repeat(${perRow}, minmax(0, 1fr))` }} aria-hidden="true">
        {Array.from({ length: card.max }, (_, i) => (
          <span
            key={i}
            className={`aspect-square rounded-full border-2 ${i < card.answer ? "border-accent-brand bg-accent-brand" : "border-surface-border bg-surface-card"}`}
          />
        ))}
      </div>
      <Track
        answer={card.answer}
        max={card.max}
        marks={slots.map((s) => ({
          name: s.name,
          value: s.guess,
          dot: s.dot,
          house: s.house,
          pureLuckPose: s.pureLuckPose,
        }))}
        ends={["0", String(Math.round(card.max / 2)), String(card.max)]}
      />
    </div>
  );
}

function DuoReveal({ card, slots }: { card: DuoCard; slots: RevealSlot[] }) {
  return (
    <div className="space-y-3">
      <div className="text-center text-sm font-bold uppercase tracking-wide text-text-secondary">The world says</div>
      {card.parts.map((part, i) => (
        <div key={part.label} className="rounded-2xl border-2 border-surface-border bg-surface-card px-1 pb-2 pt-3">
          <div className="flex flex-wrap items-center justify-between gap-x-2 gap-y-1 px-2">
            <div className="flex min-w-[140px] flex-1 items-center gap-2">
              <span className="text-2xl shrink-0" aria-hidden="true">
                {part.emoji}
              </span>
              <span className="min-w-0 flex-1 text-sm font-bold leading-snug text-text-primary">{part.label}</span>
            </div>
            <span className="max-w-full text-3xl font-black leading-tight tabular-nums text-text-primary" data-testid={`world-number-${i + 1}`}>
              {part.answer}% chance
            </span>
          </div>
          <Track
            answer={part.answer}
            max={100}
            marks={slots.map((s) => ({
              name: s.name,
              value: duoParts(s.guess)[i],
              dot: s.dot,
              house: s.house,
              pureLuckPose: s.pureLuckPose,
            }))}
            ends={PERCENT_ENDS}
          />
        </div>
      ))}
    </div>
  );
}

// ---- tap cards --------------------------------------------------------------

interface ChoiceRow {
  place: number;
  label: string;
  emoji?: string;
  /** The world's percent for this choice, or null when the choice is not a percent of its own. */
  percent: number | null;
}

/** What could be tapped, the right one marked, and who tapped what. Nothing here is tapped, so `compact` rows can be low. */
function ChoiceRows({ rows, right, slots, compact = false }: { rows: ChoiceRow[]; right: number; slots: RevealSlot[]; compact?: boolean }) {
  return (
    <ul className={compact ? "space-y-1" : "space-y-1.5"} data-testid="choices">
      {rows.map((row) => {
        const won = row.place === right;
        const who = slots.filter((s) => s.guess === row.place);
        return (
          <li
            key={row.place}
            data-right={won ? "yes" : undefined}
            className={`rounded-2xl border-2 bg-surface-card px-3 ${compact ? "py-1" : "py-2"} ${won ? "border-text-primary" : "border-surface-border"}`}
          >
            <div className="flex flex-wrap items-center justify-between gap-x-2 gap-y-1">
              <div className="flex min-w-[150px] flex-1 items-center gap-2">
                {row.emoji && (
                  <span className={`${compact ? "text-base" : "text-xl"} shrink-0`} aria-hidden="true">
                    {row.emoji}
                  </span>
                )}
                <span className={`min-w-0 flex-1 text-sm leading-snug text-text-primary ${won ? "font-black" : "font-semibold"}`}>
                  {row.label}
                  {won && (
                    <span className="ml-1.5 inline-flex items-center gap-1 whitespace-nowrap align-middle text-sm font-black text-text-primary">
                      <VerdictCircleMark outcome="right" testId="right-row-mark" />
                      <span className="sr-only">right</span>
                    </span>
                  )}
                </span>
              </div>
              {row.percent !== null && (
                <span className="max-w-full text-base font-black tabular-nums text-text-primary" data-testid="row-percent">
                  {row.percent}% chance
                </span>
              )}
            </div>
            {row.percent !== null && (
              <span className={`${compact ? "mt-0.5 h-1.5" : "mt-1 h-2"} block overflow-hidden rounded-full bg-surface-elevated`} aria-hidden="true">
                <span className={`block h-full rounded-full ${won ? "bg-accent-brand" : "bg-text-muted"}`} style={{ width: `${Math.max(2, row.percent)}%` }} />
              </span>
            )}
            {who.length > 0 && (
              <div className={`${compact ? "mt-1" : "mt-1.5"} flex flex-wrap gap-1`}>
                {who.map((s) => (
                  <span key={s.name} className="flex items-center gap-1 rounded-full bg-surface-elevated py-0.5 pl-1 pr-2 text-xs font-bold text-text-primary">
                    {s.house ? (
                      <PureLuckFace pose={won ? "right" : "wrong"} size={22} />
                    ) : (
                      <span className={`flex h-4 w-4 items-center justify-center rounded-full text-xs font-black text-white ${s.dot}`} aria-hidden="true">
                        {initial(s.name)}
                      </span>
                    )}
                    {s.name}
                  </span>
                ))}
              </div>
            )}
          </li>
        );
      })}
    </ul>
  );
}

function WorldNumber({ percent, heading }: { percent: number; heading: boolean }) {
  return (
    <div className="text-center">
      {heading && <div className="text-sm font-bold uppercase tracking-wide text-text-secondary">The world says</div>}
      <div className="text-5xl font-black tabular-nums text-text-primary" data-testid="world-number">
        {percent}% chance
      </div>
    </div>
  );
}

function SideReveal({ card, slots, heading }: { card: SideCard; slots: RevealSlot[]; heading: boolean }) {
  return (
    <div className="space-y-2">
      <WorldNumber percent={card.answer} heading={heading} />
      <ChoiceRows
        right={fullGuess(card)}
        slots={slots}
        rows={[
          { place: 1, label: "Above 50%", emoji: "⬆️", percent: null },
          { place: 0, label: "Below 50%", emoji: "⬇️", percent: null },
        ]}
      />
    </div>
  );
}

function VersusReveal({ card, slots, tight = false, heading }: { card: VersusCard; slots: RevealSlot[]; tight?: boolean; heading: boolean }) {
  return (
    <div className="space-y-2">
      {heading && (
        <div className={`text-center text-sm font-bold uppercase tracking-wide text-text-secondary${tight ? " [@media(max-width:767px)_and_(max-height:700px)]:hidden" : ""}`}>
          The world says
        </div>
      )}
      <ChoiceRows
        right={fullGuess(card)}
        slots={slots}
        rows={card.options.map((option, place) => ({ place, label: option.label, emoji: option.emoji, percent: option.percent }))}
      />
    </div>
  );
}

function FourReveal({ card, slots, heading }: { card: FourCard; slots: RevealSlot[]; heading: boolean }) {
  const right = fullGuess(card);
  return (
    <div className="space-y-2">
      <WorldNumber percent={card.answer} heading={heading} />
      <ul className="grid grid-cols-4 gap-1.5" data-testid="choices">
        {card.options.map((percent, place) => {
          const won = place === right;
          const who = slots.filter((s) => s.guess === place);
          return (
            <li
              key={percent}
              data-right={won ? "yes" : undefined}
              className={`flex min-h-[64px] flex-col items-center rounded-2xl border-2 px-1 py-1.5 ${
                won ? "border-text-primary bg-text-primary text-white" : "border-surface-border bg-surface-card text-text-primary"
              }`}
            >
              <span className="inline-flex items-center gap-1 text-lg font-black tabular-nums">
                {won && <VerdictCircleMark outcome="right" testId="right-row-mark" />}
                <span>{percent}%</span>
                {won && <span className="sr-only">right</span>}
              </span>
              <span className="mt-1 flex flex-wrap items-center justify-center gap-0.5">
                {who.map((s) =>
                  s.house ? (
                    <span
                      key={s.name}
                      title={s.name}
                      className="inline-flex items-center justify-center rounded-full bg-surface-card p-0.5"
                    >
                      <PureLuckFace pose={won ? "right" : "wrong"} size={22} />
                    </span>
                  ) : (
                    <span
                      key={s.name}
                      title={s.name}
                      className={`flex h-5 w-5 items-center justify-center rounded-full border border-white text-xs font-black text-white ${s.dot}`}
                    >
                      <span aria-hidden="true">{initial(s.name)}</span>
                      <span className="sr-only">{s.name}</span>
                    </span>
                  ),
                )}
              </span>
            </li>
          );
        })}
      </ul>
    </div>
  );
}

function LeaderReveal({ card, slots, heading, compact }: { card: LeaderCard; slots: RevealSlot[]; heading: boolean; compact: boolean }) {
  const rows = card.options
    .map((option, place) => ({ place, label: option.label, emoji: option.emoji, percent: option.percent }))
    .sort((a, b) => b.percent - a.percent);
  return (
    <div className="space-y-2">
      {heading && <div className="text-center text-sm font-bold uppercase tracking-wide text-text-secondary">The world says</div>}
      <ChoiceRows right={fullGuess(card)} slots={slots} rows={rows} compact={compact} />
      {card.independent && <p className="text-center text-sm font-semibold text-text-secondary">Each is its own chance. More than one can happen.</p>}
    </div>
  );
}

/**
 * `tight`: the answer to a pick made in an ad. On a short phone its two rows and the button come first (#15273).
 * `heading={false}` leaves out "The world says" on a friend's screen, where the three answers above it
 * already say whose number it is.
 * `compact`: a dare or a friend's result has more above and under the answer, and four rows of names are
 * the tallest answer there is. Lower rows keep the button under them on a short phone's screen.
 */
export default function CardReveal({
  card,
  slots,
  tight,
  heading = true,
  compact = false,
}: {
  card: PackCard;
  slots: RevealSlot[];
  tight?: boolean;
  heading?: boolean;
  compact?: boolean;
}) {
  switch (card.kind) {
    case "side":
      return <SideReveal card={card} slots={slots} heading={heading} />;
    case "versus":
      return <VersusReveal card={card} slots={slots} tight={tight} heading={heading} />;
    case "four":
      return <FourReveal card={card} slots={slots} heading={heading} />;
    case "leader":
      return <LeaderReveal card={card} slots={slots} heading={heading} compact={compact} />;
    case "chance":
      return <ChanceReveal card={card} slots={slots} heading={heading} />;
    case "count":
      return <CountReveal card={card} slots={slots} />;
    case "duo":
      return <DuoReveal card={card} slots={slots} />;
  }
}
