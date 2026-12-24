/**
 * Map an Odds-API-style `sport_key` (e.g. "baseball_mlb") to the championship
 * grid slug the `/api/playoffs/{slug}` endpoint expects (L2-162).
 *
 * Extracted from the league page's inline map so the team page (season-journey +
 * division-race) can resolve the same slug. Pure + side-effect-free so it is
 * unit-testable and SSR-safe. Grid slugs don't always match the sport-key
 * suffix (soccer/UCL), hence the explicit table with a sensible fallback.
 */
const GRID_SLUG_MAP: Record<string, string> = {
  soccer_usa_mls: "mls",
  soccer_epl: "epl",
  soccer_uefa_champs_league: "champions-league",
  soccer_spain_la_liga: "la-liga",
  soccer_germany_bundesliga: "bundesliga",
  americanfootball_nfl: "nfl",
  americanfootball_ncaaf: "ncaa-football",
  basketball_nba: "nba",
  basketball_ncaab: "ncaa-basketball",
  // #11492: the suffix fallback gave "wncaab", which the server only accepts as
  // an alias. The grid itself is served as `ncaa-women-basketball`, so without
  // this row the reverse lookup below had nothing to find it by.
  basketball_wncaab: "ncaa-women-basketball",
  basketball_wnba: "wnba",
  icehockey_nhl: "nhl",
  baseball_mlb: "mlb",
};

// The same table read the other way, so the two directions cannot drift.
const SPORT_KEY_BY_GRID_SLUG = new Map(
  Object.entries(GRID_SLUG_MAP).map(
    ([sportKey, gridSlug]): [string, string] => [gridSlug, sportKey],
  ),
);

// Season-phase suffixes a team's sport.key can carry (e.g.
// "baseball_mlb_preseason") that must be stripped before mapping — the grid is
// keyed on the canonical league, not the phase. This is the same stale-phase
// copy L2-158 Item 3 stripped for the breadcrumb label.
const SEASON_PHASE_SUFFIXES = [
  "_preseason",
  "_postseason",
  "_regular_season",
  "_regular",
  "_playoffs",
  "_spring_training",
];

function stripSeasonPhase(sportKey: string): string {
  for (const suffix of SEASON_PHASE_SUFFIXES) {
    if (sportKey.endsWith(suffix)) return sportKey.slice(0, -suffix.length);
  }
  return sportKey;
}

/** Resolve the championship-grid slug for a sport_key, or null when unknown. */
export function sportKeyToGridSlug(sportKey: string | null | undefined): string | null {
  if (!sportKey) return null;
  const canonical = stripSeasonPhase(sportKey);
  if (GRID_SLUG_MAP[canonical]) return GRID_SLUG_MAP[canonical];
  // A tennis tour has no grid on the server. Asking for one put "Division Race:
  // Couldn't load." under every player's page (#11556).
  if (canonical.startsWith("tennis_")) return null;
  // Fallback: strip the leading provider prefix ("baseball_mlb" → "mlb").
  const suffix = canonical.split("_").slice(1).join("_");
  return suffix || canonical;
}

/**
 * The sport key a championship grid is about, from the slug its payload
 * carries in `league` ("mlb" -> "baseball_mlb", "la-liga" ->
 * "soccer_spain_la_liga"), or null when there is none (#11492).
 *
 * A grid row links to its team page through `buildTeamPageUrl`, which is keyed
 * on SPORT KEYS. Both grid pages handed it something else (the slug on
 * `/playoffs/[sport]`, the grid's display name on `/sport/[sport]/[league]`),
 * so every team name on all 13 team grids rendered as plain text that
 * underlined like a link.
 *
 * Null is an answer, not a failure: golf's rows are golfers, who have no team
 * page, and an unknown slug must not be guessed at. `buildTeamPageUrl` builds
 * an address out of ANY key that has an underscore in it.
 */
export function gridSlugToSportKey(gridSlug: string | null | undefined): string | null {
  if (typeof gridSlug !== "string") return null;
  return SPORT_KEY_BY_GRID_SLUG.get(gridSlug.trim().toLowerCase()) ?? null;
}
