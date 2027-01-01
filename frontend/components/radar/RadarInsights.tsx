import Link from "next/link";

import { openChance, type RadarEdge, type RadarPick } from "@/lib/probabilityRadar";

/**
 * The two parts of the Probability Radar card that are about one person only: what they
 * are good at and keep missing, and the open markets picked for them (#16662).
 *
 * Every claim is shown with the count behind it, and every number and sentence is the
 * server's, word for word.
 */

/** Strengths and blind spots side by side. The heading says which is which, not a color. */
export function RadarEdges({ strengths, blindSpots }: { strengths: RadarEdge[]; blindSpots: RadarEdge[] }) {
  if (strengths.length + blindSpots.length === 0) return null;
  // With only one kind to show, its pills use the whole width.
  const both = strengths.length > 0 && blindSpots.length > 0;
  return (
    <div className={both ? "grid grid-cols-2 gap-2.5" : ""} data-testid="radar-edges">
      <EdgeList title="Strengths" edges={strengths} dot="bg-accent-brand" testId="radar-strengths" />
      <EdgeList title="Blind spots" edges={blindSpots} dot="bg-accent-warning" testId="radar-blind-spots" />
    </div>
  );
}

/** A line too long for its pill breaks after the dot, never inside the count: "9 guesses". */
function withCountWhole(line: string): string {
  const dot = line.lastIndexOf(" · ");
  if (dot < 0) return line;
  return `${line.slice(0, dot)}\u00a0· ${line.slice(dot + 3).replace(/ /g, "\u00a0")}`;
}

function EdgeList({
  title,
  edges,
  dot,
  testId,
}: {
  title: string;
  edges: RadarEdge[];
  dot: string;
  testId: string;
}) {
  if (edges.length === 0) return null;
  return (
    <section data-testid={testId}>
      <h3 className="flex items-center gap-1.5 text-sm font-black text-text-primary">
        <span className={`h-2 w-2 rounded-full ${dot}`} aria-hidden="true" />
        {title}
      </h3>
      <ul className="mt-2 grid gap-1.5 md:gap-2">
        {edges.map((edge) => (
          <li
            key={edge.key}
            className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-0.5 rounded-xl bg-surface-elevated px-2.5 py-1.5 md:px-3 md:py-2"
            data-testid="radar-edge"
          >
            <p className="text-sm font-bold leading-tight text-text-primary">{edge.label}</p>
            <p className="text-xs leading-snug text-text-secondary-strong">{withCountWhole(edge.line)}</p>
          </li>
        ))}
      </ul>
    </section>
  );
}

const WHY = "Why it's on your radar";

/**
 * Open markets picked for this person. The whole row leads to the market. On a wide screen
 * the rows share the height of the column beside them.
 */
export function RadarPicks({ picks }: { picks: RadarPick[] }) {
  if (picks.length === 0) return null;
  return (
    <section
      className="md:flex md:h-full md:flex-col md:rounded-2xl md:border md:border-surface-border"
      data-testid="radar-picks"
    >
      <h3 className="text-lg font-black leading-tight text-text-primary md:border-b md:border-surface-border md:px-4 md:py-3">
        On your radar
      </h3>
      <ul className="mt-1 divide-y divide-surface-border md:mt-0 md:flex md:flex-1 md:flex-col">
        {picks.map((pick) => (
          <li key={pick.href} className="md:flex md:flex-1 md:[&:last-child>a]:rounded-b-2xl">
            <Link
              href={pick.href}
              className="flex min-h-[44px] w-full flex-col justify-center gap-2 py-3 transition-colors active:bg-surface-elevated md:px-4 md:hover:bg-surface-elevated"
              data-testid="radar-pick"
            >
              <span className="flex items-start gap-3">
                <span className="min-w-0 flex-1">
                  <span className="block text-base font-bold leading-snug text-text-primary">{pick.title}</span>
                  <span className="block text-sm leading-snug text-text-secondary-strong">
                    {pick.answer ?? "Chance of yes"}
                  </span>
                </span>
                <span className="flex shrink-0 items-center gap-2 text-2xl font-black leading-none tabular-nums text-text-primary lg:text-3xl lg:leading-none">
                  {openChance(pick.percent)}
                  <span aria-hidden="true" className="-mt-1 font-normal text-text-muted">
                    ›
                  </span>
                </span>
              </span>
              {pick.why && (
                <span className="block text-sm leading-snug text-text-primary" data-testid="radar-pick-why">
                  <span className="mr-1 text-xs font-bold text-kit-accent md:block">{WHY}</span> {pick.why}
                </span>
              )}
            </Link>
          </li>
        ))}
      </ul>
    </section>
  );
}
