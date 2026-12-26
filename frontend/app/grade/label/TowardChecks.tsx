"use client";

import Link from "next/link";
import useSWR from "swr";

import { fetchEvalsLadderGrades, fetchEvalsSearch } from "@/lib/api";
import {
  areasToward, GRADES_NEEDED, nearest, readCounts, readSearches, toGo, type Area, type OpenSet,
} from "./towardChecks";

interface Sources {
  /** The owner's searches set, which this page has already read. */
  searches: { graded: number; total: number; left: number } | null;
  /** Sets with cards left, in the order of the inbox. */
  sets: OpenSet[];
}

/** One read when the inbox opens. No timer, and no second try until somebody asks for it. */
const ONCE = { revalidateOnFocus: false, revalidateOnReconnect: false, shouldRetryOnError: false };

/** The counts /evals shows. The inbox knows which searches are graded, but not which of them can be scored. */
function useAreas({ searches, sets }: Sources) {
  const cards = useSWR("evals-ladder-grades", fetchEvalsLadderGrades, ONCE);
  // Before the first grade there is nothing to ask for.
  const begun = Boolean(searches?.graded);
  const search = useSWR(begun ? "evals-search" : null, fetchEvalsSearch, ONCE);

  const counts = readCounts(cards.data);
  const found = begun ? readSearches(search.data) : searches && { graded: 0, needed: searches.total, unscored: 0 };
  const missing = [
    ...(counts ? [] : [{ ...cards, name: "Daily and Rodeo counts" }]),
    ...(found || !begun ? [] : [{ ...search, name: "search count" }]),
  ];
  const loading = missing.some(({ isValidating }) => isValidating);
  return {
    loading,
    // Drawn together, so no row jumps down when another arrives.
    areas: loading ? [] : areasToward(counts, searches && found && { ...found, left: searches.left }, sets),
    failed: loading || !missing.length ? null : missing.length === 1 ? missing[0].name : "counts",
    again: () => missing.forEach(({ mutate }) => void mutate()),
  };
}

/** The one line for the top of the inbox. It names an area only when every count is in, or it could name the wrong one. */
export function NearestCheck(props: Sources) {
  const { areas, loading, failed } = useAreas(props);
  const area = loading || failed ? null : nearest(areas);
  const left = area ? toGo(area) : 0;
  return (
    <a
      href="#toward-checks"
      data-testid="label-nearest-check"
      // Two lines tall on a phone from the start, so the list does not move under a finger when the counts arrive.
      className="flex min-h-11 items-center text-sm font-semibold text-kit-accent underline-offset-4 hover:underline md:min-h-8"
    >
      {area
        ? `${left} more ${left === 1 ? area.one : area.many} until we can test automatic checks`
        : "How close we are to automatic checks"}
    </a>
  );
}

export default function TowardChecks({ open, busy, ...sources }: Sources & {
  open: (id: string) => void;
  busy: boolean;
}) {
  const { areas, failed, loading, again } = useAreas(sources);
  const mixed = areas.some(({ next }) => next && next !== "searches" && next.id === "label-game-cards-v1");
  return (
    <section
      id="toward-checks"
      aria-labelledby="toward-checks-title"
      data-testid="label-toward-checks"
      className="mb-4 scroll-mt-20 rounded-xl border border-surface-border bg-surface-card p-4 shadow-sm"
    >
      <h2 id="toward-checks-title" className="text-base font-semibold text-text-primary">
        How close we are to automatic checks
      </h2>
      <p className="mt-1 text-sm leading-relaxed text-text-secondary-strong">
        After {GRADES_NEEDED} of your grades in an area, we can test an automatic judge on it. The judge has to agree
        with you on 8 of 10 new ones.
      </p>
      <ul className="mt-2 divide-y divide-surface-border">
        {areas.map((area) => <AreaRow key={area.key} area={area} open={open} busy={busy} />)}
      </ul>
      {loading && <p role="status" className="py-3 text-sm text-text-secondary-strong">Loading your counts…</p>}
      {failed && (
        <div role="alert" data-testid="label-toward-checks-error" className="flex flex-wrap items-center justify-between gap-2 py-2 text-sm text-text-primary">
          <span>Couldn’t load your {failed}.</span>
          <button type="button" onClick={again} className="min-h-11 font-semibold text-kit-accent">
            Load counts again
          </button>
        </div>
      )}
      <p className="mt-2 text-xs leading-relaxed text-text-secondary-strong">
        {mixed && "Game cards mixes Daily and Rodeo cards. "}
        Each card counts once. Helpers’ grades do not count here. New grades can take a few minutes to show.
      </p>
      <Link
        href="/evals#ladder"
        className="inline-flex min-h-11 items-center text-sm font-semibold text-kit-accent underline-offset-4 hover:underline"
      >
        See all four steps
      </Link>
    </section>
  );
}

function AreaRow({ area, open, busy }: { area: Area; open: (id: string) => void; busy: boolean }) {
  const { many, graded, needed, next, note } = area;
  const left = toGo(area);
  const action = "inline-flex min-h-11 shrink-0 items-center font-semibold text-kit-accent disabled:opacity-50";
  return (
    <li data-testid={`label-toward-${area.key}`} className="pt-3 text-sm">
      <div className="flex items-baseline justify-between gap-3">
        <span className="font-semibold text-text-primary first-letter:uppercase">{many}</span>
        <span className="shrink-0 tabular-nums text-text-secondary-strong">
          <strong className="font-semibold text-text-primary">{graded.toLocaleString("en-US")}</strong> of {needed}
        </span>
      </div>
      <div
        role="progressbar"
        aria-label={`${many} graded`}
        aria-valuemin={0}
        aria-valuenow={Math.min(graded, needed)}
        aria-valuemax={needed}
        className="mt-1.5 h-1.5 overflow-hidden rounded-full bg-surface-border"
      >
        <div className="h-full rounded-full bg-kit-accent" style={{ width: `${Math.min(100, (100 * graded) / needed)}%` }} />
      </div>
      <div className="flex min-h-11 flex-wrap items-center justify-between gap-x-3">
        <span className="text-text-secondary-strong">
          {left ? `${left} more to go` : "Enough to test a judge"}
        </span>
        {!left ? null : next === "searches" ? (
          <Link href="/grade/search" className={action}>Grade searches</Link>
        ) : next ? (
          <button type="button" disabled={busy} onClick={() => open(next.id)} className={action}>
            Grade {next.title}
          </button>
        ) : (
          <span className="text-text-secondary-strong">Nothing waiting for this now</span>
        )}
      </div>
      {note && <p className="pb-3 text-xs leading-relaxed text-text-secondary-strong">{note}</p>}
    </li>
  );
}
