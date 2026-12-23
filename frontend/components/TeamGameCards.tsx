"use client";

import Link from "next/link";
import type { TeamGameBrief } from "@/lib/api";
import { cn } from "@/lib/utils";
import { sportPricesADraw } from "@/lib/drawPricedWinner";
import { suspendedSummary } from "@/lib/eventState";
import { isGameLive, teamResult } from "@/lib/teamGames";
import { teamShortNames } from "@/lib/teamShortName";
import { teamTextColor } from "@/lib/teamColors";
import {
  authoritySourceStoppageLabel,
  authorityStoppageLabel,
  formatScheduledGameLabel,
  formatTbdStartLabel,
} from "@/lib/gameTimeLabel";
import EventCard183A, { buildUnifiedCardFromTeamGame } from "./EventCard183A";
import { isWebGameCard183AEnabled } from "@/lib/gameCard183AFlag";
import { formatProbabilityPercent } from "@/lib/probabilityDisplay";

// ---------------------------------------------------------------------------
// Team-page game cards (L2-158). Extracted from the team page so the
// probability-first / result-first / chip-honesty logic is unit-testable via
// renderToStaticMarkup.
// ---------------------------------------------------------------------------

function GameNoChip({ n }: { n: number }) {
  return (
    <span className="text-[10px] font-semibold px-1 py-0.5 rounded bg-surface-elevated text-text-secondary">
      G{n}
    </span>
  );
}

/**
 * Probability-first card for scheduled/live games — the win-prob split is the
 * star (L2-158 Item 1). Chip honesty (L2-158 Item 2): a game is only LIVE once
 * it has actually started; a future commence_time renders "Starts <time>"
 * regardless of a premature backend 'live' status.
 */
export function UpcomingGameCard({
  game,
  teamName,
  teamColor,
  teamSecondaryColor,
  opponentColor,
  opponentSecondaryColor,
  teamLogo,
  opponentLogo,
  teamAbbrev,
  opponentAbbrev,
  gameNo,
}: {
  game: TeamGameBrief;
  teamName: string;
  teamColor: string | null;
  teamSecondaryColor?: string | null;
  opponentColor?: string | null;
  opponentSecondaryColor?: string | null;
  teamLogo?: string | null;
  opponentLogo?: string | null;
  teamAbbrev?: string | null;
  opponentAbbrev?: string | null;
  gameNo?: number;
}) {
  if (isWebGameCard183AEnabled()) {
    return (
      <EventCard183A
        card={buildUnifiedCardFromTeamGame(game, {
          teamColor,
          teamSecondaryColor,
          opponentColor,
          opponentSecondaryColor,
          teamLogo,
          opponentLogo,
          teamAbbrev,
          opponentAbbrev,
        })}
        surface="standard"
      />
    );
  }
  const opponent = game.opponent || (game.is_home ? game.away_team : game.home_team);
  const live = isGameLive(game);
  const wp = game.win_probability; // team-relative, 0-1
  const teamPct = wp !== null && wp !== undefined ? Math.round(wp * 100) : null;
  // #11541: on a sport that prices a draw, 100 − team% is the opponent's chance
  // PLUS the draw's: Arsenal's 67% against Dortmund printed "Dortmund 33%". We
  // serve no opponent price here, so the card prints none, and the bar draws only
  // the team's own share.
  const oppPct =
    teamPct !== null && !sportPricesADraw(game.sport_key) ? 100 - teamPct : null;
  // #5546: BOTH ENDS OF THE BAR ARE NAMED BY ONE RULE.
  //
  // This read `teamName.split(" ").pop()` on the left while the right printed
  // `opponent` untouched, so a bar comparing two clubs named them two different
  // ways: "Sox" against "Kansas City Royals" on
  // `/sport/baseball/mlb/team/boston-red-sox`. The backend is not involved — it
  // serves both names in full — so the asymmetry was entirely this line.
  //
  // `teamShortNames` is the pair helper (UX-1065 / #2936) that exists to
  // replace the raw `.pop()`, and taking the PAIR rather than shortening each
  // side alone is what buys the collision backstop: Boston Red Sox against
  // Chicago White Sox both shorten to "Sox", and the pair form falls both back
  // to their full names rather than drawing "Sox" against "Sox".
  //
  // ⚠️ **THIS DOES NOT MAKE "Sox" UNAMBIGUOUS, AND IS NOT MEANT TO.** The
  // helper deliberately keeps the last word for the American
  // `<place> <nickname>` convention, so Red Sox v Royals still renders "Sox"
  // against "Royals". That residual is #5546's second half and #5634's subject
  // (the last-word rule naming a city or a shared nickname); it needs a rule
  // change in `teamShortName`, not a call-site change here, and making it here
  // would put a third naming rule on the page.
  // #5634 — the sport opens the football whole-name rule: "Union Berlin" on
  // `/sport/soccer/.../team/union-berlin`, where this bar read "Berlin".
  const { home: teamShort, away: opponentShort } = teamShortNames(
    { name: teamName },
    { name: opponent },
    game.sport_key,
  );

  const teamScore = game.is_home ? game.home_score : game.away_score;
  const oppScore = game.is_home ? game.away_score : game.home_score;

  return (
    <Link
      href={`/events/${game.id}`}
      className="bg-surface-card border border-surface-border rounded-card p-4 hover:shadow-md transition-shadow block"
      style={
        teamColor
          ? { borderLeftWidth: 3, borderLeftColor: teamColor }
          : undefined
      }
    >
      {/* Top row: matchup + status */}
      <div className="flex items-center justify-between gap-2 mb-2">
        <div className="text-xs text-text-muted flex items-center gap-1.5 min-w-0">
          <span className="truncate">
            {game.is_home ? "vs" : "@"} {opponent}
          </span>
          {gameNo && <GameNoChip n={gameNo} />}
        </div>
        {live ? (
          <span className="flex items-center gap-1 text-accent-live font-semibold text-[11px] flex-shrink-0">
            <span className="w-1.5 h-1.5 rounded-full bg-accent-live animate-pulse" />
            LIVE
          </span>
        ) : (
          <span className="text-[11px] text-text-muted flex-shrink-0">
            {upcomingStartLabel(game)}
          </span>
        )}
      </div>

      {teamPct !== null ? (
        <>
          <div className="flex items-baseline justify-between">
            <span
              className="text-3xl font-mono font-bold"
              style={{ color: teamTextColor(teamColor) || undefined }}
            >
              {formatProbabilityPercent(wp ?? NaN, { rendered: teamPct })}
            </span>
            {live && teamScore !== null && oppScore !== null && (
              <span className="font-mono text-sm font-bold text-accent-live">
                {teamScore}–{oppScore}
              </span>
            )}
          </div>
          <div className="text-[11px] text-text-muted mb-2">win prob</div>
          {/* Split bar: team share vs opponent share */}
          <div className="h-2 rounded-full overflow-hidden flex bg-surface-elevated">
            <div
              className={teamColor ? "" : "bg-accent-brand"}
              style={{
                width: `${teamPct}%`,
                backgroundColor: teamColor || undefined,
              }}
            />
            {oppPct !== null && (
              <div className="bg-surface-border" style={{ width: `${oppPct}%` }} />
            )}
          </div>
          <div className="flex justify-between text-[11px] text-text-muted mt-1">
            <span className="truncate">{teamShort}</span>
            {oppPct !== null && (
              <span className="truncate ml-2">
                {opponentShort} {formatProbabilityPercent(1 - (wp ?? NaN), { rendered: oppPct })}
              </span>
            )}
          </div>
        </>
      ) : null}
    </Link>
  );
}

/**
 * Result-first card for settled games (L2-158 Item 1). The result is the star
 * ("settled means settled"). "we had them at X%" + the upset flag render only
 * when the backend supplies a pre-game/closing probability — a settled game's
 * CURRENT win_probability is the frozen outcome, not a pre-game expectation, so
 * we do not label it as one. Backend gap filed (teams.py _format_event_brief:
 * add pregame_win_probability + completed_at; include 'closed' status in
 * recent_events). Renders both 'completed' AND 'closed' games.
 */
export function RecentGameCard({
  game,
  teamColor = null,
  teamSecondaryColor,
  opponentColor,
  opponentSecondaryColor,
  teamLogo,
  opponentLogo,
  teamAbbrev,
  opponentAbbrev,
  gameNo,
}: {
  game: TeamGameBrief;
  teamColor?: string | null;
  teamSecondaryColor?: string | null;
  opponentColor?: string | null;
  opponentSecondaryColor?: string | null;
  teamLogo?: string | null;
  opponentLogo?: string | null;
  teamAbbrev?: string | null;
  opponentAbbrev?: string | null;
  gameNo?: number;
}) {
  if (isWebGameCard183AEnabled()) {
    return (
      <EventCard183A
        card={buildUnifiedCardFromTeamGame(game, {
          teamColor,
          teamSecondaryColor,
          opponentColor,
          opponentSecondaryColor,
          teamLogo,
          opponentLogo,
          teamAbbrev,
          opponentAbbrev,
        })}
        surface="standard"
      />
    );
  }
  const opponent = game.opponent || (game.is_home ? game.away_team : game.home_team);
  const result = teamResult(game);
  const dateStr = formatSettledDate(game.completed_at || game.commence_time);

  // 🔴 THE QUESTION IS "CAN WE STATE A RESULT", NOT "WHICH FLAVOUR OF UNKNOWN
  // IS THIS" (#3791). live/056 gave `suspended` its own branch and left a bare
  // `Final` as the else — so the card still claimed a Final for every OTHER way
  // of not knowing, and the commonest one is a `closed` row whose scores never
  // arrived. Measured on production 2026-09-07 07:5xZ: `/api/teams/new-york-jets`
  // served 15184679 (Jets v Vikings, Aug 15) `closed` with both scores null as
  // the fifth recent card, and it printed
  //
  //     vs Minnesota Vikings                                     Aug 15
  //     FINAL
  //     we had them at 40%
  //
  // one card below a `suspended` row on the Vikings page rendering the honest
  // sentence off exactly the same absent evidence. Same page family, two
  // answers, decided by which status the row happens to carry.
  //
  // So the branch keys on `teamResult` — the function that MINTS the verdict and
  // already refuses to mint one without two scores and a settled status. That
  // makes this an allowlist: a Final is printed only when there is a Final to
  // show, and every state nobody has thought of yet (a `voided` row, a status
  // added upstream) lands on the honest side instead of inheriting the claim.
  // It is the same shape as `event_is_playable`'s allowlist one layer down, and
  // the same rule #3780 applied to the league rail by removing the rows.
  // #9208 — ESPN's word for a called-off game outranks "No result reported", the way
  // the search card and the event page already read it (#8810). Orioles @ Yankees
  // 15319530 said "Canceled" on both and "No result reported" here, because the
  // brief carried no period until `stoppage`. `suspendedSummary` is the one sentence
  // every card prints for this state; the order argument keeps it team-first.
  const noResultSentence =
    result === null
      ? suspendedSummary(
          game.away_score,
          game.home_score,
          game.is_home ? "home-away" : "away-home",
          authorityStoppageLabel(game.stoppage) ?? authoritySourceStoppageLabel(game.stoppage),
        )
      : null;

  const pre = game.pregame_win_probability;
  const teamWon = result?.char === "W";
  const upset = pre !== null && pre !== undefined && teamWon && pre < 0.35;

  return (
    <Link
      href={`/events/${game.id}`}
      className="bg-surface-card border border-surface-border rounded-card p-4 hover:shadow-md transition-shadow block"
    >
      <div className="flex items-center justify-between gap-2 mb-1">
        <div className="text-xs text-text-muted flex items-center gap-1.5 min-w-0">
          <span className="truncate">
            {game.is_home ? "vs" : "@"} {opponent}
          </span>
          {gameNo && <GameNoChip n={gameNo} />}
        </div>
        {dateStr && (
          <span className="text-[11px] text-text-muted flex-shrink-0">{dateStr}</span>
        )}
      </div>

      <div className="flex items-baseline gap-2">
        {result ? (
          <>
            <span
              className={cn(
                "text-lg font-bold",
                result.char === "W"
                  ? "text-accent-live"
                  : result.char === "L"
                  ? "text-accent-danger"
                  : "text-text-secondary",
              )}
            >
              {result.char}
            </span>
            <span className="font-mono text-base font-semibold text-text-primary">
              {result.teamScore}–{result.oppScore}
            </span>
          </>
        ) : (
          // The badge says what is NOT known; the last score says what is, and
          // the pair is the whole honest statement (lib/eventState). Printed
          // team-relative because every other number on this card is — the
          // shared string takes its order from the surface (#2786), and this
          // surface speaks from the team's side. `suspendedSummary` prints a last
          // score only when BOTH sides are present, so a scoreless row prints the
          // badge alone rather than half a line.
          <span className="text-sm font-medium text-text-secondary">{noResultSentence}</span>
        )}
      </div>

      {/* "we had them at 72%" is the grade-our-call line, and a match with no
          reported result has no call to grade — the same reason the shared card
          drops its `Proj` footer (CERT-799). The pre-game number is still true;
          printed beside a non-result it reads as a verdict on one. Gated on
          `result` for the reason the block above is: `!suspended` let it print
          under the bare `Final`, which is how the Jets card came to say "we had
          them at 40%" about a game whose score we never received. */}
      {result && pre !== null && pre !== undefined && (
        <div className="text-xs mt-0.5">
          {upset ? (
            <span className="text-accent-brand font-medium">
              Upset — beat {Math.round((1 - pre) * 100)}% odds
            </span>
          ) : (
            <span className="text-text-muted">
              we had them at {Math.round(pre * 100)}%
            </span>
          )}
        </div>
      )}
    </Link>
  );
}

/**
 * The upcoming card's start line, printed ONCE, in the header. #8841: a start the
 * venue has not announced prints its day and "TBD" ("Sep 29 · TBD") and no clock and
 * no "Starts" — "Starts Sep 29 · TBD" promises the start the flag says we do not know.
 *
 * #5653: an unpriced card used to print this line a second time as its body ("Starts
 * Tue, Sep 15, 5:05 PM" over "Tue, Sep 15, 5:05 PM"); it now ends after the header. And
 * an announced start reads in the Discover card's words (`formatScheduledGameLabel`:
 * "Today 4:30 PM", "Tomorrow 10:40 AM", "Wed 7:05 PM", "Oct 14 7:05 PM"). The old
 * local clock dropped the date for anything inside 24 hours, so at 10:48 PM the
 * nearest fixture read "Starts 10:40 AM" — a time already past today — and a start
 * already behind us read "Starts Recently". A past start now prints nothing.
 */
function upcomingStartLabel(game: TeamGameBrief): string {
  if (!game.commence_time) return "TBD";
  if (game.start_is_tbd === true) {
    return formatTbdStartLabel(game.commence_time) || "TBD";
  }
  const time = formatScheduledGameLabel(game.commence_time);
  return time ? `Starts ${time}` : "";
}

// Settled-game date. Guards the impossible future-date-beside-Final state
// (gotcha #22/#46: completed/closed times can carry a stale/close timestamp).
function formatSettledDate(iso: string | null): string {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  const now = new Date();
  if (d.getTime() > now.getTime()) return "";
  return d.toLocaleDateString("en-US", {
    month: "short",
    day: "numeric",
    year: d.getFullYear() !== now.getFullYear() ? "numeric" : undefined,
  });
}
