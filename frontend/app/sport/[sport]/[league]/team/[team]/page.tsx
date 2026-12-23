"use client";

import { useEffect, useState } from "react";
import { useParams } from "next/navigation";
import Link from "next/link";
import { fetchTeamPage, fetchChampionshipGrid } from "@/lib/api";
import type { ChampionshipPathEntry, TeamFutureItem, TeamPageResponse } from "@/lib/api";
import type { ChampionshipGridResponse } from "@/lib/types";
import { usePageTracking, useScrollDepth, useEngagementTime } from "@/hooks";
import { useTeamPropRaces } from "@/hooks/useTeamPropRaces";
import { getSiteUrl } from "@/lib/siteUrl";
import LoadingState from "@/components/LoadingState";
import { teamLeagueLabel } from "@/lib/teamLeagueLabel";
import { describeTeamRoute } from "@/lib/teamRouteSport";
import { resolveTeamForRoute } from "@/lib/teamRouteResolve";
import { isGameLive, assignGameNumbers } from "@/lib/teamGames";
import { sportKeyToGridSlug } from "@/lib/gridSlug";
import {
  formatMovementPoints,
  formatProbabilityPercent,
  isRenderedMove,
} from "@/lib/probabilityDisplay";
import { buildDivisionRace } from "@/lib/teamDivisionRace";
import { teamTextColor } from "@/lib/teamColors";
import { decidedHeadlineText, teamHeadline } from "@/lib/teamHeadline";
import { UpcomingGameCard, RecentGameCard } from "@/components/TeamGameCards";
import { seasonFuturesRows } from "@/lib/teamSeasonFutures";
import { TeamChampionshipPath } from "@/components/TeamChampionshipPath";
import { TeamSeasonJourney } from "@/components/TeamSeasonJourney";
import { TeamDivisionRace } from "@/components/TeamDivisionRace";
import { TeamPropFamilies } from "@/components/TeamPropFamilies";
import { TeamFutureRow } from "@/components/TeamFutureRow";
import { useTeamOutcomeStream } from "@/hooks/useTeamOutcomeStream";
import { useTeamChampionshipStream } from "@/hooks/useTeamChampionshipStream";
import { FailedReadNotice } from "@/components/FailedReadNotice";

const NO_FUTURES: TeamFutureItem[] = [];
const NO_CHAMPIONSHIP_PATH: ChampionshipPathEntry[] = [];

// #11484: the last payload read for each team route, kept for this browser
// session so Back from a game paints the rows at once and the browser can put
// the reader back on the one they tapped. Only written from an effect, so the
// server render and a hard load always start empty.
const lastRead = new Map<string, { slug: string; data: TeamPageResponse }>();

export default function TeamPage() {
  const params = useParams();
  const sport = params.sport as string;
  const league = params.league as string;
  const teamSlug = params.team as string;
  const routeKey = `${sport}/${league}/${teamSlug}`;

  usePageTracking({ pageType: "team", pageTitle: `Team — ${teamSlug}` });
  useScrollDepth({ pageType: "team" });
  useEngagementTime({ pageType: "team" });

  const [data, setData] = useState<TeamPageResponse | null>(
    () => lastRead.get(routeKey)?.data ?? null,
  );
  const [grid, setGrid] = useState<ChampionshipGridResponse | null>(null);
  const [gridError, setGridError] = useState(false);
  const [gridRetryKey, setGridRetryKey] = useState(0);
  const [loading, setLoading] = useState(() => !lastRead.has(routeKey));
  const [error, setError] = useState<string | null>(null);
  // The slug the page ACTUALLY resolved to (#5852): the URL's, or its
  // league-qualified form when that is the team the route asked for. Every
  // follow-up fetch keyed on a team must use this, or it loads a second team's
  // data onto the first team's page.
  const [resolvedSlug, setResolvedSlug] = useState(
    () => lastRead.get(routeKey)?.slug ?? teamSlug,
  );

  // #5852 link half — `/api/teams/{slug}` is never told which sport the reader
  // is in, so a name-derived slug owned by another sport's row answers instead
  // (`clemson-tigers` is WNCAAB; the NCAAF row is `clemson-tigers-ncaaf`).
  // `resolveTeamForRoute` asks again for the league-qualified row before we
  // tell a reader we have no football page for a team whose football page we
  // have. Only fires on the already-failing branch; see that file's header.
  useEffect(() => {
    let cancelled = false;
    const cached = lastRead.get(routeKey);
    if (cached) setData(cached.data);
    setLoading(!cached);
    setError(null);
    setGrid(null);
    setGridError(false);
    setResolvedSlug(cached?.slug ?? teamSlug);
    resolveTeamForRoute(teamSlug, sport, league, fetchTeamPage)
      .then((result) => {
        if (!cancelled) {
          lastRead.set(routeKey, result);
          setResolvedSlug(result.slug);
          setData(result.data);
        }
      })
      .catch(() => {
        // A failed refresh leaves the rows already on screen.
        if (!cancelled && !cached) setError("Team not found");
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [teamSlug, sport, league, routeKey]);

  // Division-race data source: the league championship grid already carries every
  // rival's per-stage probability + division metadata. Supplementary + best-effort
  // — a failed/absent grid simply hides the Division Race section.
  useEffect(() => {
    const sportKey = data?.team?.sport_key;
    const gridSlug = sportKeyToGridSlug(sportKey);
    if (!gridSlug) {
      setGridError(false);
      return;
    }
    let cancelled = false;
    setGridError(false);
    fetchChampionshipGrid(gridSlug)
      .then((result) => {
        if (!cancelled) {
          setGrid(result);
          setGridError(false);
        }
      })
      .catch(() => {
        if (!cancelled) {
          setGrid(null);
          setGridError(true);
        }
      });
    return () => {
      cancelled = true;
    };
  }, [data?.team?.sport_key, gridRetryKey]);

  // Prop families (L2-167) plus the roster coverage they were found under
  // (#2311), keyed on the resolved slug; see the hook for the reset contract.
  const propRaces = useTeamPropRaces(resolvedSlug);

  // #10090: the season-futures rows re-price live by outcome id, and the
  // championship path re-prices live across all candidate markets.
  const patchFuture = useTeamOutcomeStream(data?.futures ?? NO_FUTURES);
  const championship_path = useTeamChampionshipStream(
    data?.team?.id,
    data?.championship_path ?? NO_CHAMPIONSHIP_PATH,
    data?.championship_path_market_ids,
  );

  // Document title
  useEffect(() => {
    if (data?.team) {
      document.title = `${data.team.name} — ${teamLeagueLabel(data.team, league)} | Bain Luck`;
    }
  }, [data, league]);

  if (loading) {
    return (
      <div className="max-w-7xl mx-auto px-4">
        <LoadingState message="Loading team..." />
      </div>
    );
  }

  if (error || !data) {
    return (
      <div className="max-w-7xl mx-auto px-4 py-12 text-center">
        <p className="text-text-secondary text-sm mb-3">
          {error || `No team found for "${teamSlug}"`}
        </p>
        <div className="flex items-center justify-center gap-4">
          <button
            onClick={() => window.location.reload()}
            className="text-sm text-accent-brand hover:underline transition-colors"
          >
            Try again
          </button>
          <Link
            href={`/sport/${sport}/${league}`}
            className="text-sm text-text-muted hover:text-text-primary transition-colors"
          >
            Back to {league.toUpperCase()}
          </Link>
        </div>
      </div>
    );
  }

  const { team, upcoming_events, recent_events, futures: servedFutures, season } =
    data;
  const futures = servedFutures.map(patchFuture);
  const leaguePath = `/sport/${sport}/${league}`;
  const leagueLabel = teamLeagueLabel(team, league);

  // #5852 — the slug resolved to a team in another sport. `/api/teams/{slug}`
  // matches on the slug alone, so a name-derived URL for a slugless team lands
  // on whoever owns that string: an NCAAF hero sent readers to the WNCAAB page
  // of the same university, HTTP 200, no football on it. Say so and point at
  // the page that does exist, rather than render a confident wrong team.
  const route = describeTeamRoute(team, sport);
  if (route.offRoute) {
    return (
      <div className="max-w-7xl mx-auto px-4 py-12 text-center">
        <p className="text-text-secondary text-sm mb-3">
          We don&apos;t have a {sport} page for {team.name}.
        </p>
        <div className="flex items-center justify-center gap-4">
          {route.canonicalPath && (
            <Link
              href={route.canonicalPath}
              className="text-sm text-accent-brand hover:underline transition-colors"
            >
              {team.name}
              {route.familyLabel ? ` — ${route.familyLabel}` : ""}
            </Link>
          )}
          <Link
            href={leaguePath}
            className="text-sm text-text-muted hover:text-text-primary transition-colors"
          >
            Back to {league.toUpperCase()}
          </Link>
        </div>
      </div>
    );
  }

  // G1/G2 chips, drawn only from the provider's own doubleheader metadata —
  // never inferred from a same-day opponent pair, which is indistinguishable
  // from a duplicate row and was laundering one (#2866). No payload carries
  // that metadata yet, so both maps are empty and no game shows a chip.
  const upcomingGameNos = assignGameNumbers(upcoming_events);
  const recentGameNos = assignGameNumbers(recent_events);

  // Hero headline number — the team's "price" is its championship probability
  // (the blend-is-the-product ruling: one number per question).
  //
  // The rule itself moved to `lib/teamHeadline.ts` unchanged: this page's
  // `opengraph-image.tsx` has to quote the SAME number, and a rule computed in
  // an async page component is reachable from neither that route nor a test.
  const headline = teamHeadline(championship_path, futures);

  // Division race (supplementary; null when it can't be shown honestly).
  const race = buildDivisionRace(grid, team.id, team.name);

  // Opponent metadata from the league championship grid (supplementary; falls back to
  // `lookupTeamColors` inside `buildUnifiedCardFromTeamGame` before the grid resolves).
  const gridTeamByName = new Map(
    (grid?.teams ?? []).map((gt) => [gt.name.trim().toLowerCase(), gt]),
  );
  const lookupOpponentGrid = (ev: { opponent?: string | null; is_home: boolean; home_team: string; away_team: string }) => {
    const oppName = ev.opponent || (ev.is_home ? ev.away_team : ev.home_team);
    return oppName ? gridTeamByName.get(oppName.trim().toLowerCase()) ?? null : null;
  };
  const pageTeamLogo = team.logo_small || team.logo_large || null;

  // Season futures: the championship path is surfaced as its own progression, so
  // the remaining list is props + awards + other markets (tiers outside 1/2/4).
  const propsAndAwards = seasonFuturesRows(futures, championship_path);

  const jsonLd = {
    "@context": "https://schema.org",
    "@type": "SportsTeam",
    name: team.name,
    sport: leagueLabel,
    ...(team.logo_large && { logo: team.logo_large }),
    ...(team.abbreviation && { alternateName: team.abbreviation }),
    memberOf: {
      "@type": "SportsOrganization",
      name: leagueLabel,
    },
    url: `${getSiteUrl()}/sport/${sport}/${league}/team/${teamSlug}`,
  };

  return (
    <div className="max-w-7xl mx-auto px-4 py-8">
      <script
        type="application/ld+json"
        dangerouslySetInnerHTML={{ __html: JSON.stringify(jsonLd) }}
      />
      {/* Breadcrumb */}
      <nav className="text-sm text-text-secondary mb-6 flex items-center gap-1.5">
        <Link href="/" className="hover:text-text-primary">
          Home
        </Link>
        <span>/</span>
        <Link href={leaguePath} className="hover:text-text-primary">
          {leagueLabel}
        </Link>
        <span>/</span>
        <span className="text-text-primary">{team.name}</span>
      </nav>

      {/* Hero */}
      <div
        className="bg-surface-card border border-surface-border rounded-card p-6 mb-8 flex items-center gap-6 flex-wrap"
        style={
          team.primary_color
            ? { borderLeftWidth: 4, borderLeftColor: team.primary_color }
            : undefined
        }
      >
        {team.logo_large || team.logo_small ? (
          <img
            src={team.logo_large || team.logo_small || ""}
            alt={team.name}
            className="w-20 h-20 object-contain flex-shrink-0"
          />
        ) : (
          <div
            className="w-20 h-20 rounded-lg flex items-center justify-center text-2xl font-bold text-white flex-shrink-0"
            style={{ backgroundColor: team.primary_color || "#6B7280" }}
          >
            {team.abbreviation || team.name.charAt(0)}
          </div>
        )}
        <div className="min-w-[180px]">
          <h1 className="text-title-1 text-text-primary">{team.name}</h1>
          {/* #9430: this row did not wrap, so at phone width flex shrank all
              three spans and each broke INSIDE itself — "2-" over "1" beside a
              two-line "American Football Conference". Items now wrap whole;
              the record and the rank are never split. */}
          <div className="flex flex-wrap items-center gap-x-3 gap-y-0.5 mt-1 text-sm text-text-secondary">
            {team.record && <span className="font-medium whitespace-nowrap">{team.record}</span>}
            {team.standings && (
              <>
                {(team.standings as Record<string, unknown>).conference && (
                  <span>
                    {String((team.standings as Record<string, unknown>).conference)}
                  </span>
                )}
                {/* The rank must name the pool it was counted over. StatPal's
                    board nests teams under league[].division[], so `position`
                    is a DIVISION place — served as `div_rank` since #4732.
                    Printing it as "in conference" put four NBA teams at
                    "#1 in conference" simultaneously. `conf_rank` stays first
                    for any source that genuinely scopes to a conference. */}
                {(team.standings as Record<string, unknown>).conf_rank ? (
                  <span className="whitespace-nowrap">
                    #{String((team.standings as Record<string, unknown>).conf_rank)} in conference
                  </span>
                ) : (team.standings as Record<string, unknown>).div_rank ? (
                  <span className="whitespace-nowrap">
                    #{String((team.standings as Record<string, unknown>).div_rank)}
                    {(team.standings as Record<string, unknown>).division
                      ? ` in ${String((team.standings as Record<string, unknown>).division)}`
                      : " in division"}
                  </span>
                ) : null}
              </>
            )}
          </div>
        </div>
        {/* Headline number — the team's championship "price" + 24h delta. */}
        {headline && (
          <div className="ml-auto flex flex-col items-end gap-0.5">
            <span className="text-[10px] font-semibold uppercase tracking-wide text-text-muted">
              {headline.label}
            </span>
            <span
              className={`${headline.state ? "" : "font-mono "}font-bold text-3xl leading-none tabular-nums${
                headline.state === "eliminated" ? " text-text-muted" : ""
              }`}
              style={
                headline.state === "eliminated"
                  ? undefined
                  : { color: teamTextColor(team.primary_color) || undefined }
              }
            >
              {/* #7710 — the loudest instance of the same defect. This 3xl
                  number is the page's signature, and Baltimore's read `0%` in
                  team orange over `↓ 0.1 pts today`, for a served `0.004`: the
                  page said the season was over for them and that the price of
                  it being over had moved. Boundary rule, same as every other
                  number on the page. */}
              {/* #11493 — a decided question prints the grid's verdict. The
                  Braves, out in the NLCS, read `<1%` here off a title leg still
                  trading at 0.001 while their own grid row read out. */}
              {headline.state
                ? decidedHeadlineText(headline.state)
                : formatProbabilityPercent(headline.probability)}
            </span>
            {/* UX-P275: ask the STRING, not the number. `!== 0` let a move that
                rounds to nothing through, so a 0.0034-point drift printed a
                coloured "↑ 0.0% today". `isRenderedMove` derives the gate from
                the same function that prints the magnitude, so the two cannot
                disagree at any `decimals`. */}
            {isRenderedMove(headline.movement) && (
              <span
                className={`font-mono text-xs font-semibold tabular-nums ${
                  headline.movement! > 0 ? "text-accent-live" : "text-accent-danger"
                }`}
              >
                {headline.movement! > 0 ? "↑" : "↓"} {formatMovementPoints(headline.movement)} points today
              </span>
            )}
          </div>
        )}
      </div>

      {/* Live & Upcoming Games */}
      {upcoming_events.length > 0 && (
        <section className="mb-8">
          <h2 className="text-xs font-medium text-text-secondary uppercase tracking-wide mb-4">
            {upcoming_events.some((e) => isGameLive(e))
              ? "Live & Upcoming"
              : "Upcoming Games"}
          </h2>
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-3">
            {upcoming_events.map((event) => {
              const oppGrid = lookupOpponentGrid(event);
              return (
                <UpcomingGameCard
                  key={event.id}
                  game={event}
                  teamName={team.name}
                  teamColor={team.primary_color}
                  teamSecondaryColor={team.secondary_color}
                  opponentColor={oppGrid?.primary_color ?? null}
                  opponentSecondaryColor={oppGrid?.secondary_color ?? null}
                  teamLogo={pageTeamLogo}
                  opponentLogo={oppGrid?.logo_url ?? null}
                  teamAbbrev={team.abbreviation}
                  gameNo={upcomingGameNos[event.id]}
                />
              );
            })}
          </div>
        </section>
      )}

      {/* Recent Results */}
      {recent_events.length > 0 && (
        <section className="mb-8">
          <h2 className="text-xs font-medium text-text-secondary uppercase tracking-wide mb-4">
            Recent Results
          </h2>
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-3">
            {recent_events.map((event) => {
              const oppGrid = lookupOpponentGrid(event);
              return (
                <RecentGameCard
                  key={event.id}
                  game={event}
                  teamColor={team.primary_color}
                  teamSecondaryColor={team.secondary_color}
                  opponentColor={oppGrid?.primary_color ?? null}
                  opponentSecondaryColor={oppGrid?.secondary_color ?? null}
                  teamLogo={pageTeamLogo}
                  opponentLogo={oppGrid?.logo_url ?? null}
                  teamAbbrev={team.abbreviation}
                  gameNo={recentGameNos[event.id]}
                />
              );
            })}
          </div>
        </section>
      )}

      {/* Season Journey — the team's championship prob over the season (one line). */}
      <TeamSeasonJourney
        futures={futures}
        championshipPath={championship_path}
        teamColor={team.primary_color}
        season={season?.season ?? null}
      />

      {/* Division Race — rivals × (Division / Playoffs / Champion), team highlighted. */}
      {race && <TeamDivisionRace race={race} teamColor={team.primary_color} />}
      {!race && gridError && (
        <section className="mb-8">
          <h2 className="text-xs font-medium text-text-secondary uppercase tracking-wide mb-4">
            Division Race
          </h2>
          <FailedReadNotice
            compact
            message="Couldn't load."
            onRetry={() => setGridRetryKey((n) => n + 1)}
          />
        </section>
      )}

      {/* Prop Races — cohort-compare cards (Next Team, awards, ladders). Renders
          nothing on sparse teams (component hides when no >=2-entity family),
          unless the roster search was capped: then it says so (#2311). */}
      <TeamPropFamilies
        families={propRaces.families}
        rosterCoverage={propRaces.coverage}
        teamColor={team.primary_color}
        teamName={team.name}
      />

      {/* Season Futures — championship-path progression + props/awards. */}
      {(championship_path.length > 0 || futures.length > 0) && (
        <section className="mb-8">
          <h2 className="text-xs font-medium text-text-secondary uppercase tracking-wide mb-4">
            Season Futures
          </h2>
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-3">
            {championship_path.length > 0 && (
              <TeamChampionshipPath
                entries={championship_path}
                color={team.primary_color}
              />
            )}
            {propsAndAwards.length > 0 && (
              <div className="flex flex-col gap-3">
                {propsAndAwards.map((item) => (
                  <TeamFutureRow key={`${item.market_id}-${item.outcome_id}`} item={item} />
                ))}
              </div>
            )}
          </div>
        </section>
      )}

      <div className="text-center text-[11px] text-text-muted mt-6">
        {team.name} · {futures.length} market{futures.length === 1 ? "" : "s"} tracked
      </div>
    </div>
  );
}

