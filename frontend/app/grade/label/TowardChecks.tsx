"use client";

import Link from "next/link";

import {
  areasToward, GRADES_NEEDED, HELD_BACK_NEEDED, MIXED_SET, remainingLine, toGo, type Area, type OpenSet,
} from "./towardChecks";
import { type AreaCounts } from "./useAreaCounts";

interface Sources {
  counts: AreaCounts;
  /** The owner's searches set, which this page has already read. It cannot tell which of them can be scored. */
  searches: { graded: number; left: number } | null;
  /** A list on this page did not load, so an area may be missing. */
  unchecked: boolean;
  /** Sets with cards left, in the order of the inbox. */
  sets: OpenSet[];
}

function whatWeKnow({ counts: { cards, search }, searches, unchecked, sets }: Sources) {
  const begun = Boolean(searches?.graded);
  const found = begun ? search.value : searches && { graded: 0, heldBack: 0, unscored: 0 };
  const loading = cards.loading || (begun && search.loading);
  const missing = loading ? [] : [
    ...(cards.value ? [] : [{ ...cards, name: "the Daily and Rodeo counts" }]),
    ...(found || !begun ? [] : [{ ...search, name: "the search count" }]),
  ];
  return {
    loading,
    // Drawn together, so no row jumps down when another arrives.
    areas: loading ? [] : areasToward(cards.value, searches && found && { ...found, left: searches.left }, sets),
    failed: !missing.length ? null : missing.length === 1 ? missing[0].name : "the counts",
    whole: !loading && !missing.length && !unchecked,
    again: () => missing.forEach(({ again }) => again()),
  };
}

/** The one line for the top of the inbox. It gives numbers only when every area is in. */
export function RemainingLine(props: Sources) {
  const { areas, whole } = whatWeKnow(props);
  return (
    <a
      href="#toward-checks"
      data-testid="label-remaining-line"
      // Two lines tall from the start, so the list does not move under a finger when the counts arrive.
      className="flex min-h-11 items-center text-sm font-semibold text-kit-accent underline-offset-4 hover:underline"
    >
      {whole ? remainingLine(areas) : "How close we are to automatic checks"}
    </a>
  );
}

const action = "inline-flex min-h-11 shrink-0 items-center font-semibold text-kit-accent disabled:opacity-50";

export default function TowardChecks({ open, busy, ...sources }: Sources & {
  open: (id: string) => void;
  busy: boolean;
}) {
  const { areas, failed, loading, again } = whatWeKnow(sources);
  const mixed = sources.sets.find(({ id }) => id === MIXED_SET);
  return (
    <section
      id="toward-checks"
      aria-labelledby="toward-checks-title"
      data-testid="label-toward-checks"
      className="mb-4 scroll-mt-20 rounded-xl border border-surface-border bg-surface-card p-4 text-sm text-text-secondary-strong shadow-sm"
    >
      <h2 id="toward-checks-title" className="text-base font-semibold text-text-primary">
        How close we are to automatic checks
      </h2>
      <p className="mt-1 leading-relaxed">
        An automatic judge needs {GRADES_NEEDED} grades in an area, {HELD_BACK_NEEDED} of them held back to test it. It
        must match a person on 8 of 10.
      </p>
      <ul className="mt-2 divide-y divide-surface-border">
        {areas.map((area) => <AreaRow key={area.key} area={area} open={open} busy={busy} />)}
        {mixed && !loading && (
          <li data-testid="label-toward-mixed" className="flex min-h-11 items-center justify-between gap-x-3">
            <span>{mixed.left} left in {mixed.title}, Daily or Rodeo</span>
            <button type="button" disabled={busy} onClick={() => open(mixed.id)} aria-label={`Open ${mixed.title}`} className={action}>
              Open
            </button>
          </li>
        )}
      </ul>
      {loading && <p role="status" className="py-3">Loading the counts…</p>}
      {failed && (
        <div role="alert" data-testid="label-toward-checks-error" className="flex flex-wrap items-center justify-between gap-2 py-2 text-text-primary">
          <span>Couldn’t load {failed}.</span>
          <button type="button" onClick={again} className={action}>Load counts again</button>
        </div>
      )}
      <p className="mt-2 text-xs leading-relaxed">
        These are the counts on the evals page. Each card counts once, graded by you or another admin. Helpers’ grades
        do not count. The card counts do not show how many are held back. New grades can take a few minutes to show.
      </p>
      <Link href="/evals#ladder" className={`${action} underline-offset-4 hover:underline`}>
        See all four steps
      </Link>
    </section>
  );
}

function AreaRow({ area, open, busy }: { area: Area; open: (id: string) => void; busy: boolean }) {
  const { name, graded, next, note } = area;
  const left = toGo(area);
  return (
    <li data-testid={`label-toward-${area.key}`} className="pt-3">
      <div className="flex items-baseline justify-between gap-3">
        <span className="font-semibold text-text-primary">{name}</span>
        <span className="shrink-0 tabular-nums">
          <strong className="font-semibold text-text-primary">{graded.toLocaleString("en-US")}</strong>
          {/* An area keeps its grades past the bar, and "431 of 200" reads like a mistake. */}
          {left ? ` of ${GRADES_NEEDED}` : " graded"}
        </span>
      </div>
      <div
        role="progressbar"
        aria-label={`${name} graded`}
        aria-valuemin={0}
        aria-valuenow={Math.min(graded, GRADES_NEEDED)}
        aria-valuemax={GRADES_NEEDED}
        className="mt-1.5 h-1.5 overflow-hidden rounded-full bg-surface-border"
      >
        <div className="h-full rounded-full bg-kit-accent" style={{ width: `${Math.min(100, (100 * graded) / GRADES_NEEDED)}%` }} />
      </div>
      <div className="flex min-h-11 flex-wrap items-center justify-between gap-x-3">
        <span>{left ? `${left} more to go` : `Has its ${GRADES_NEEDED} grades`}</span>
        {!left || !next ? null : next === "searches" ? (
          <Link href="/grade/search" className={action}>Grade searches</Link>
        ) : (
          <button type="button" disabled={busy} onClick={() => open(next.id)} className={action}>Grade {next.title}</button>
        )}
      </div>
      {note && <p className="pb-3 text-xs leading-relaxed">{note}</p>}
    </li>
  );
}
