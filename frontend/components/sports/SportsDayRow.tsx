"use client";

/**
 * #14515 (584: B, 593) — THE SPORTS PAGE'S ROW OF DAYS, AND ANOTHER DAY'S GAMES.
 *
 * `children` is the page as it was: that is Today, and nothing about it changes.
 * On any other day the games of that day are drawn in its place, by league, with
 * the closing line and one row that opens Search. The rules and the words are
 * the iPhone's; they live in `lib/sports/dayRow.ts`.
 */

import {
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type MouseEvent,
  type ReactNode,
} from "react";
import dynamic from "next/dynamic";
import useSWR from "swr";
import FeedCard from "@/components/FeedCard";
import { FailedReadNotice } from "@/components/FailedReadNotice";
import { SkeletonGrid } from "@/components/SkeletonCard";
import { useAnalyticsContext } from "@/components/Analytics";
import { fetchSportsDay } from "@/lib/api";
import {
  SPORTS_DAY_OPEN_LEAGUES,
  SPORTS_DAY_SEARCH_ROW,
  sportsDayClosingLine,
  sportsDayLeagues,
  sportsDayPills,
  type SportsDayPill,
} from "@/lib/sports/dayRow";
import type { FeedEventData } from "@/lib/types";

const MobileSearchOverlay = dynamic(() => import("@/components/MobileSearchOverlay"), {
  ssr: false,
});

const useIsomorphicLayoutEffect = typeof window !== "undefined" ? useLayoutEffect : useEffect;

/** The chosen day is kept in the address, so Back from a game returns to it. */
const DAY_PARAM = "day";

/** The server keeps a coming day for five minutes, so asking sooner brings nothing new. */
const REFRESH_MS = 300_000;

/** The server draws this page on its own clock: these three are the same on any date. */
const FIRST_PAINT_PILLS = sportsDayPills(new Date(0)).slice(0, 3);

/** Leagues the reader opened or shut. Outlives the page, so Back finds them as they were. */
const leagueTaps = new Map<string, boolean>();

export default function SportsDayRow({
  leaguePills,
  children,
}: {
  /** Drawn under the days on every day. */
  leaguePills: ReactNode;
  children: ReactNode;
}) {
  // Null until the browser has taken over.
  const [now, setNow] = useState<Date | null>(null);
  const [chosen, setChosen] = useState<string | null>(null);
  const rowRef = useRef<HTMLDivElement>(null);

  useIsomorphicLayoutEffect(() => {
    setNow(new Date());
    setChosen(new URLSearchParams(window.location.search).get(DAY_PARAM));
  }, []);

  // A page left open starts the new day by itself: at midnight, and when the
  // reader comes back to it, because a phone stops the clock on a page out of sight.
  useEffect(() => {
    if (!now) return;
    const tick = () => setNow(new Date());
    const midnight = new Date(now.getFullYear(), now.getMonth(), now.getDate() + 1);
    const timer = setTimeout(tick, midnight.getTime() - now.getTime());
    document.addEventListener("visibilitychange", tick);
    return () => {
      clearTimeout(timer);
      document.removeEventListener("visibilitychange", tick);
    };
  }, [now]);

  // The reader chose a date, and it stays that date: Tomorrow on Saturday is
  // Today on Sunday and Yesterday on Monday. A date that is not in the row, or is
  // no longer in it, is Today.
  const pills = now ? sportsDayPills(now) : FIRST_PAINT_PILLS;
  const other = now
    ? pills.find((pill) => pill.day === chosen && pill.kind !== "today")
    : undefined;
  const selectedOffset = other?.offset ?? 0;

  // On a Sunday the row is nine days wide: bring the chosen one into it.
  useEffect(() => {
    const row = rowRef.current;
    const pill = row?.querySelector<HTMLElement>("[aria-pressed='true']");
    if (row && pill) row.scrollLeft = pill.offsetLeft - (row.clientWidth - pill.clientWidth) / 2;
  }, [selectedOffset]);

  const choose = (pill: SportsDayPill) => {
    const day = pill.kind === "today" ? null : pill.day;
    setChosen(day);
    const url = new URL(window.location.href);
    if (day) url.searchParams.set(DAY_PARAM, day);
    else url.searchParams.delete(DAY_PARAM);
    window.history.replaceState(window.history.state, "", url.toString());
  };

  return (
    <>
      <div>
        <div
          ref={rowRef}
          role="group"
          aria-label="Choose a day"
          data-testid="sports-day-row"
          className="relative -mx-1 -mt-2 mb-1 flex gap-2 overflow-x-auto px-1 scrollbar-hide"
        >
          {pills.map((pill) => {
            const selected = pill.offset === selectedOffset;
            return (
              <button
                key={pill.offset}
                type="button"
                aria-pressed={selected}
                aria-label={now ? pill.spokenLabel : undefined}
                onClick={() => choose(pill)}
                className="group flex min-h-[44px] shrink-0 items-center"
              >
                <span
                  className={`whitespace-nowrap rounded-full px-3 py-1.5 text-xs font-medium transition-colors ${
                    selected
                      ? "bg-text-primary text-surface-deep"
                      : "bg-surface-elevated text-text-secondary group-hover:bg-surface-border"
                  }`}
                >
                  {pill.label}
                </span>
              </button>
            );
          })}
        </div>
        {leaguePills}
      </div>
      {/* The key starts each day afresh. The site keeps the last answer up while the
          next one loads, and here that would draw Yesterday's games under Tomorrow. */}
      {other && <SportsDayGames key={other.day} pill={other} />}
      {/* Hidden, not taken away: Today keeps its place, its loaded pages and the
          scroll watcher that brings the next one. */}
      <div className="space-y-5" hidden={Boolean(other)}>
        {children}
      </div>
    </>
  );
}

function SportsDayGames({ pill }: { pill: SportsDayPill }) {
  const { data, error, isValidating, mutate } = useSWR(
    // One answer per date, so a slow one can only land under its own day. The kind
    // is in it because Sunday's games, kept since Saturday, are not Sunday's finals.
    `sports-day:${pill.kind}:${pill.day}`,
    () => fetchSportsDay(pill.day),
    { refreshInterval: REFRESH_MS },
  );

  if (!data) {
    // A read that failed says so. It is not a day without games.
    return error && !isValidating ? (
      <FailedReadNotice
        message="Couldn't load games"
        retryLabel="Retry"
        onRetry={() => void mutate()}
      />
    ) : (
      <div role="status" aria-label="Loading games">
        <SkeletonGrid count={6} />
      </div>
    );
  }

  const leagues = sportsDayLeagues(data.items);
  const count = leagues.reduce((sum, league) => sum + league.games.length, 0);
  const closingLine = sportsDayClosingLine(pill, count, data.truncated);

  return (
    <div className="space-y-5" data-testid="sports-day-games">
      {count > 0 && (
        <section>
          <div className="mb-1 flex items-center gap-2">
            <span className="text-sm">{pill.kind === "past" ? "🏁" : "📅"}</span>
            <h2 className="text-sm font-semibold text-text-secondary">
              {pill.kind === "past" ? "Finals" : pill.name}
            </h2>
            <span className="rounded-full bg-surface-elevated px-1.5 py-0.5 text-[11px] font-medium text-text-muted">
              {count}
            </span>
          </div>
          <div className="space-y-2">
            {leagues.map((league, index) => (
              <SportsDayLeagueBlock
                key={league.key}
                id={`sports-day-${index}`}
                leagueKey={league.key}
                title={league.title}
                openAtFirst={index < SPORTS_DAY_OPEN_LEAGUES}
                games={league.games}
              />
            ))}
          </div>
        </section>
      )}
      {closingLine && (
        <p className="text-center text-sm text-text-secondary" data-testid="sports-day-closing-line">
          {closingLine}
        </p>
      )}
      <SportsDaySearchRow />
    </div>
  );
}

/** One league: a heading over its games when open, one line when shut. The same button does both. */
function SportsDayLeagueBlock({
  id,
  leagueKey,
  title,
  games,
  openAtFirst,
}: {
  id: string;
  leagueKey: string;
  title: string;
  games: ReturnType<typeof sportsDayLeagues>[number]["games"];
  openAtFirst: boolean;
}) {
  const [open, setOpen] = useState(leagueTaps.get(leagueKey) ?? openAtFirst);
  return (
    <section>
      <h3>
        <button
          type="button"
          aria-expanded={open}
          aria-controls={open ? id : undefined}
          onClick={() => {
            leagueTaps.set(leagueKey, !open);
            setOpen(!open);
          }}
          className={`flex min-h-[44px] w-full items-center justify-between gap-3 text-left ${
            open
              ? ""
              : "rounded-xl border border-surface-border bg-surface-card px-4 transition-shadow hover:shadow-sm"
          }`}
        >
          <span className="min-w-0 text-sm font-semibold text-text-primary">
            {title}
            <span className="font-normal text-text-secondary">
              {` · ${games.length} ${games.length === 1 ? "game" : "games"}`}
            </span>
          </span>
          <Chevron className={open ? "" : "-rotate-90"} />
        </button>
      </h3>
      {open && (
        <div
          id={id}
          className="grid gap-3"
          style={{ gridTemplateColumns: "repeat(auto-fill, minmax(min(100%, 320px), 1fr))" }}
        >
          {games.map((item) => (
            <div key={(item.data as FeedEventData).id} data-testid="sports-card">
              <FeedCard item={item} />
            </div>
          ))}
        </div>
      )}
    </section>
  );
}

/** Opens Search with the cursor in it: the field in the header on a wide screen, the search page on a phone. */
function SportsDaySearchRow() {
  const [searching, setSearching] = useState(false);
  const { track } = useAnalyticsContext();

  const openSearch = (event: MouseEvent<HTMLButtonElement>) => {
    track("navigation_click", {
      click_type: "nav_tab",
      from_page: "/sports",
      to_page: "/search",
    });
    const field = event.currentTarget.ownerDocument.querySelector<HTMLInputElement>(
      "header input[role='combobox']",
    );
    // No box means it is hidden, which is every phone.
    if (field?.offsetParent) field.focus();
    else setSearching(true);
  };

  return (
    <>
      <button
        type="button"
        onClick={openSearch}
        className="flex min-h-[44px] w-full items-center gap-3 rounded-xl border border-surface-border bg-surface-card px-4 py-3 text-left transition-shadow hover:shadow-sm"
      >
        <svg
          aria-hidden="true"
          className="h-4 w-4 shrink-0 text-accent-brand"
          fill="none"
          viewBox="0 0 24 24"
          stroke="currentColor"
          strokeWidth={2}
          strokeLinecap="round"
        >
          <circle cx="11" cy="11" r="7" />
          <path d="M20 20l-4-4" />
        </svg>
        <span className="min-w-0 flex-1 text-sm font-medium text-text-primary">
          {SPORTS_DAY_SEARCH_ROW}
        </span>
        <Chevron className="-rotate-90" />
      </button>
      {searching && <MobileSearchOverlay isOpen onClose={() => setSearching(false)} />}
    </>
  );
}

function Chevron({ className }: { className: string }) {
  return (
    <svg
      aria-hidden="true"
      className={`h-4 w-4 shrink-0 text-text-secondary ${className}`}
      fill="none"
      viewBox="0 0 24 24"
      stroke="currentColor"
      strokeWidth={2}
      strokeLinecap="round"
      strokeLinejoin="round"
    >
      <path d="M19 9l-7 7-7-7" />
    </svg>
  );
}
