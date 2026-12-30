"""League-scoped futures endpoint.

Returns all open futures markets for a specific league, grouped by section
(series, awards, props, season_stats, more_markets). Powers the league
page's below-the-grid sections.

Phase 3 generalizes the sectioned layout to all major sports (NBA, NHL, MLB, NFL)
with sport-aware keyword classification for awards, series, and props.
"""

import asyncio
import json
import logging
import re
from collections.abc import Callable, Sequence
from datetime import datetime, timedelta, timezone
from fastapi import APIRouter, Depends, Path
from sqlalchemy import select, and_, or_, case, exists, literal_column
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased, selectinload
from sqlalchemy.orm.attributes import set_committed_value

from app.config.league_configs import get_league_for_sport_key
from app.models import Event, FuturesMarket, Sport
from app.routes.events import (
    _build_team_lookup,
    _format_team_data,
    _normalize_futures_dedup_key,
    _team_for_event,
)
from app.routes.futures import (
    _board_has_a_verdict,
    _fleet_newest_observation,
    _withheld_price_outcome_ids,
)
from app.services import get_db
from app.services.anchor_channel import market_born_duplicates_on_page
from app.services.same_instant_refutation import same_instant_refuted_on_page
from app.utils.aggregation import compute_aggregate_probability_tiered
from app.utils.authority_tennis_names import is_doubles_name
from app.utils.draw_priced_winner import sport_prices_a_draw
from app.utils.outcome_display import (
    display_field_is_complete,
    encode_one_cent_kalshi_bounds,
    mark_kalshi_ask_ceilings,
    normalize_display_probs,
)
from app.utils.futures_market_snapshot import (
    normalized_field_comparisons,
    reader_change_24h,
)
from app.utils.futures_source_mark import (
    describe_field_normalization,
    futures_outcome_source_mark,
)
from app.utils.event_completion import served_commence_time
from app.utils.score_source_availability import score_source_unavailable_fields
from app.utils.event_rails import (
    commence_time_was_never_a_kickoff,
    live_first_order,
    settled_rail_condition,
    unreported_rail_condition,
    upcoming_rail_condition,
)
from app.utils.game_state import normalize_live_game_state
from app.utils.kalshi_expiration_start import (
    recover_kalshi_expiration_starts,
    still_upcoming_after_recovery,
)
from app.utils.kalshi_fabricated_loss import RETRACTION_SOURCE
from app.utils.resolution_authority import can_write_winner
from app.utils.market_label_normalization import rewrite_venue_league_vocabulary
from app.utils.matchup_sides import sided_yes_no_labels
from app.utils.lifecycle import event_is_playable, served_event_status
from app.utils.entity_page_tiers import (
    AVAILABILITY_DEGRADED,
    AVAILABILITY_EMPTY,
    AVAILABILITY_FRESH,
    AVAILABILITY_STALE,
    is_unpriced_card,
    resolve_entity_tier,
)
from app.utils.event_concept_cache import (
    ConceptCacheKeys,
    acquire_refresh_lock,
    cache_keys,
    release_refresh_lock,
)
from app.utils.event_tennis import is_tennis_feeder_circuit
from app.utils.event_twin_fold import fold_twin_events, twin_fold_key
from app.utils.proven_duplicates import (
    folded_card_numbers_batch,
    not_a_proven_duplicate,
)
from app.utils.rail_competition_share import equal_share_by_competition
from app.utils.source_mark import blended_source_marks
from app.utils.sport_keys import (
    SPORT_HIERARCHY,
    TOUR_LEAGUES_INCLUDING_TOURNAMENTS,
    league_identity,
    season_variant_rail_keys,
    tour_scope_sport_keys,
)

logger = logging.getLogger(__name__)

#: The league tier's Redis namespace. These are the keys that have been live since
#: #777, and `cache_keys()` reproduces them EXACTLY (`<prefix><sport_key>` and
#: `…:stale`) — so adopting the shared four-key layout here is a drop-in that adds
#: a `:refreshing` lock without moving or orphaning a single existing entry.
LEAGUE_CACHE_PREFIX = "bainluck:league:"

#: How fresh a *live* hit is. Unchanged from the value this route has always used;
#: the defect #1767 fixes was never this number (see `_schedule_league_refresh`).
LEAGUE_PRIMARY_TTL = 300

#: How long the mirror outlives an outage. Also unchanged, and deliberately so:
#: shortening it would have traded a 24-hour lie for a shorter one while leaving
#: the missing revalidation — the actual defect — in place.
LEAGUE_STALE_TTL = 86400

# Cache-only stamp for game rails built after #14198 added `prematch_odds` to rails.
_GAME_PRICE_POLICY = "prematch_odds_on_rails_v1"

#: How old a mirror carrying GAME ROWS may be and still be served (#3389).
#:
#: #1767 restored revalidation but left it entirely reader-driven, and the 24h
#: mirror is unbounded in the one dimension that matters for a game: a snapshot
#: describes a moving object. Measured on production `0247b0ed`, Sat 2026-09-05
#: 02:26Z, with eight MLS matches in play: the league payload had last been built
#: at ~00:36Z — 1h50m earlier — because nobody had opened the page since. It
#: served Charlotte–Houston as `live`, 0–0, ESPN clock `66'`; `GET
#: /api/events/15291063` said `completed` at 01:40Z, 0–0, FT. Same row, same
#: producer, two hours apart. It also carried Inter Miami's kickoff as 23:30Z
#: against the event row's 01:05Z, because the mirror predated the re-key.
#:
#: So a mirror with games on it gets an age bound and the reader waits for a real
#: build past it. A page with NO game rows — a futures-only league, an off-season
#: board — keeps the full 24h outage mirror, which is what that mirror is for.
#: The bound sits above `LEAGUE_PRIMARY_TTL` plus the measured revalidation
#: delivery latency (167s that night: the rebuild queues on `background` behind
#: the typeahead warmers), so a page under continuous traffic never trips it —
#: only a genuine quiet gap does, and then exactly one reader pays the build.
LEAGUE_GAMES_MIRROR_MAX_AGE = 600

#: Revalidate a games payload while its primary slot is STILL VALID (#3389).
#:
#: The rebuild is only *started* once the primary has expired, and delivery
#: measured 167s against a 300s TTL — so a continuously-read league page spends
#: roughly a third of its life serving the mirror. Timeline from the same night,
#: `soccer_usa_mls`, one read every ten seconds: `fresh` 02:35:52 → 02:40:49
#: (300s exactly), `stale` 02:41:00 → 02:43:39, `fresh` again 02:43:47.
#:
#: 120 leaves 180s of headroom against that measured 167s, which is the whole
#: constraint: a replacement dispatched with less headroom than the delivery takes
#: arrives after the slot it replaces has already expired, and the early dispatch
#: buys nothing at all. `test_the_headroom_covers_the_measured_delivery_latency`
#: pins it — an earlier draft of this said "half the TTL" and shipped 150, which
#: is 17s short of the number in the sentence justifying it.
#:
#: What it costs, stated plainly: the cycle is `LEAGUE_EARLY_REVALIDATE_AFTER +
#: delivery`, so a league whose rebuild is delivered promptly rebuilds every ~130s
#: rather than every ~300s — roughly 2.3x the builds, at ~4s of database each, and
#: only for leagues that BOTH carry games and are being read right now. A congested
#: queue converges back on the old rate (120 + 167 = 287s). That is the right side
#: to be wrong on for a page showing a match in progress, and the ceiling on how
#: far behind that page can be drops with it.
LEAGUE_EARLY_REVALIDATE_AFTER = 120

#: How old a game IN PLAY may be on a served league page (#13893).
#:
#: The two numbers above are about the whole page, and a page is slow: about 4 s
#: of database to build and up to 167 s to arrive. So a live game's chance sat 2
#: to 7 minutes behind its own page (70% here, 79% there). The games in play are
#: one small batch, so THEY are read again when the page is served and laid over
#: the stored copy (`with_rows_in_play`). One read serves every reader for this
#: long. A page with no game in play is served exactly as before.
LEAGUE_IN_PLAY_ROWS_TTL = 20

#: The longest a reader waits for that read. Past it, the stored page is served.
LEAGUE_IN_PLAY_READ_BUDGET_S = 3.0

router = APIRouter()

# Sport key → league name patterns for filtering (case-insensitive SQL ILIKE).
# Markets matching ANY pattern are included for that league.
LEAGUE_NAME_PATTERNS: dict[str, list[str]] = {
    "basketball_nba": ["NBA%", "%National Basketball%"],
    "basketball_wnba": ["WNBA%", "%Women_s National Basketball%"],
    "basketball_ncaab": ["%NCAA%Basketball%", "%March Madness%", "%College Basketball%"],
    "icehockey_nhl": ["NHL%", "%National Hockey%", "%Stanley Cup%"],
    "baseball_mlb": ["MLB%", "%Major League Baseball%", "%World Series%"],
    "americanfootball_nfl": ["NFL%", "%National Football%", "%Super Bowl%"],
    "americanfootball_ncaaf": ["%NCAA%Football%", "%College Football%", "%CFP%"],
    "soccer_epl": ["%Premier League%", "%EPL%"],
    "soccer_usa_mls": ["%MLS%", "%Major League Soccer%"],
    "soccer_spain_la_liga": ["%La Liga%", "%LaLiga%"],
    "soccer_germany_bundesliga": ["%Bundesliga%"],
    "soccer_uefa_champs_league": ["%Champions League%", "%UCL%"],
    "mma_mixed_martial_arts": ["%UFC%", "%Mixed Martial Arts%"],
    "tennis_atp": ["%ATP%", "%Roland Garros ATP%", "%Wimbledon%Men%", "%US Open%Men%", "%Australian Open%Men%"],
    "tennis_wta": ["%WTA%", "%Roland Garros WTA%", "%Wimbledon%Women%", "%US Open%Women%", "%Australian Open%Women%"],
    "boxing_boxing": ["%Boxing%", "%WBC%", "%WBA%", "%IBF%", "%WBO%"],
    "motorsport_f1": ["%Formula 1%", "%F1 %", "%Grand Prix%"],
    "motorsport_nascar": ["%NASCAR%"],
    "esports_lol": ["%League of Legends%", "%LoL %"],
    "esports_cs2": ["%Counter-Strike%", "%CS2%"],
    "esports_valorant": ["%Valorant%"],
}

#: Names a league's own patterns must NOT match, applied to the NAME arm only.
#:
#: 🔴 `ILIKE` HAS NO WORD BOUNDARY, so `%US Open%Men%` matches "US Open
#: **Wo·men's** Singles Winner" — the substring is there, spelled inside the very
#: word that was supposed to exclude it. Measured on production 2026-09-08, the
#: `tennis_atp` futures pool held THREE championship rows and one of them was the
#: WOMEN'S US Open winner, admitted by the men's pattern. It was invisible only
#: because the championship section was dropped before rendering (#2698); the
#: moment that section renders, the men's tour page shows the women's title
#: market. The same spelling accident is in `%Wimbledon%Men%` and
#: `%Australian Open%Men%`.
#:
#: Anti-patterns rather than tighter positive patterns because the positive form
#: cannot express it: `%Men's US Open%` matches "Wo·men's US Open" too, so every
#: word order a source might use re-opens the hole. One exclusion closes all of
#: them, including the ones no source has written yet.
#:
#: NAME ARM ONLY, deliberately. `LEAGUE_TICKER_PREFIXES` and `llm_league` are
#: id-anchored tour statements from the venue; the name is the guess. A
#: `KXATP…`-tickered market that happens to mention "women" is still an ATP
#: market and keeps its place (gotcha #32's shape: an id beats a string).
LEAGUE_NAME_ANTI_PATTERNS: dict[str, list[str]] = {
    "tennis_atp": ["%Women%", "%Ladies%"],
}

# Sport key → Kalshi external_id prefix for precise filtering
LEAGUE_TICKER_PREFIXES: dict[str, list[str]] = {
    "basketball_nba": ["KXNBA"],
    "basketball_wnba": ["KXWNBA"],
    "basketball_ncaab": ["KXNCAAB", "KXMM"],
    "icehockey_nhl": ["KXNHL"],
    "baseball_mlb": ["KXMLB"],
    "americanfootball_nfl": ["KXNFL"],
    "americanfootball_ncaaf": ["KXNCAAF", "KXCFP"],
    "soccer_epl": ["KXEPL"],
    "soccer_usa_mls": ["KXMLS"],
    "mma_mixed_martial_arts": ["KXUFC"],
    "tennis_atp": ["KXATP"],
    "tennis_wta": ["KXWTA"],
    "boxing_boxing": ["KXBOXING", "KXWBC"],
    "motorsport_f1": ["KXF1"],
    "motorsport_nascar": ["KXNASCAR"],
    "esports_lol": ["KXLOL"],
    "esports_cs2": ["KXCS2"],
    "esports_valorant": ["KXVALORANT", "KXVAL"],
}

# ---------------------------------------------------------------------------
# Section assignment: sport-aware classification
# ---------------------------------------------------------------------------
# Target sections (matching frontend expectations):
#   series       — Playoff series matchups (Team A vs Team B, total games O/U)
#   awards       — MVP, ROY, Cy Young, Vezina, Selke, etc.
#   props        — Team-level props (win totals, div winners, playoff quals,
#                  trades, no-hitters, draft, Madden cover, etc.)
#   season_stats — Player stat-based markets (scoring leader, HR leader, etc.)
#   more_markets — Everything else
# ---------------------------------------------------------------------------

# Sport-specific award name fragments (matched case-insensitively).
# Generic awards ("MVP", "Rookie of the Year") are caught by tier == 3.
_AWARD_KEYWORDS: list[str] = [
    # NBA
    "defensive player of the year", "sixth man", "most improved",
    "clutch player", "finals mvp",
    # NHL
    "vezina", "selke", "norris", "conn smythe", "hart", "calder",
    "richard trophy", "art ross", "jack adams", "lady byng",
    # MLB
    "cy young", "hank aaron", "gold glove", "silver slugger",
    "reliever of the year", "manager of the year", "rookie of the year",
    # NFL
    "comeback player", "offensive player of the year",
    "defensive player of the year", "walter payton",
    "offensive rookie", "defensive rookie", "coach of the year",
    # MMA / UFC
    "fight of the year", "fighter of the year", "knockout of the year",
    "performance of the night",
]

# Keywords that identify a market as a playoff series matchup.
_SERIES_KEYWORDS: list[str] = [
    "series", "total games o/u", "total games over",
]

# Keywords for team/season-level props (not player stats).
_PROPS_KEYWORDS: list[str] = [
    "win total", "win more than", "win 100", "win 90", "win 80",
    "division winner", "make playoff", "clinch",
    "postseason", "wild card",
    "traded", "be traded", "trade",
    "no-hitter", "perfect game",
    "draft", "lottery",
    "cover of madden", "madden nfl",
    "debut date", "free agent",
    "sweep", "game 7", "playoff win total", "elimination",
    "fired", "general manager", "head coach",
    # Soccer
    "relegation", "promotion", "golden boot", "top scorer",
    # MMA / UFC
    "method of", "distance", "total rounds", "finish",
]

# Sports where "vs" indicates an individual match/fight, not a playoff series.
# Markets in these sports should go to "matches" section, not "series".
_INDIVIDUAL_MATCH_SPORTS: frozenset[str] = frozenset({
    "tennis", "mma", "boxing", "esports",
})

# Categories surfaced as a single, futures-ONLY hub: no per-game league split and
# no per-tournament event grouping yet, so head-to-head matchup markets are pure
# noise. Esports has thousands of per-map "Team A vs Team B" rows that would bury
# the genuine tournament outrights (MSI/LCK/Worlds/EWC winners), and there is no
# championship GRID for these — so we match the whole category, drop matchups, and
# surface title/winner markets in a "futures" section rather than hiding them.
# (#159-era lesson: esports data is messy — build only what honestly stands.)
_CATEGORY_WIDE_FUTURES_ONLY: frozenset[str] = frozenset({"esports"})


def _league_has_championship_grid(sport_key: str) -> bool:
    """Does a championship GRID exist for this key? (#2698.)

    The championship section is skipped on the reasoning that "the grid IS the
    rendering of this family". That is true for the 14 leagues that HAVE one and
    false for the 15 that do not, and nothing in the route ever asked which it
    was — so a grid-less league counted its title markets as `shown` and served
    none of them. Measured on production 2026-09-08, `/api/leagues/tennis_atp`
    reported `championship: {total: 3, shown: 3}` over a `sections` dict holding
    only `matches` and `more_markets`, during the US Open, with the men's US Open
    winner among the three.

    Asks the grid's OWN registry rather than a hand-kept set: `/api/playoffs/
    {slug}` 404s exactly when `get_league_config` misses, and that resolver is
    reached from a sport key by `get_league_for_sport_key`. A hand-kept set is
    how `_CATEGORY_WIDE_FUTURES_ONLY` came to hold one string for one hub while
    fourteen other grid-less leagues went unnoticed for a year.
    """
    return get_league_for_sport_key(sport_key) is not None


#: A market whose subject is one numbered unit INSIDE a match — a map, a game, a
#: set. Written against the names the venues actually publish ("… - Map 1
#: Winner", "… - Game 4 Winner", "Set 1 Winner: …"), digit required, so a
#: tournament called "Game Awards" or a market about "the set of finalists" is
#: not caught by the word alone.
_WITHIN_MATCH_SCOPE = re.compile(r"\b(?:map|game|set)\s*\d", re.IGNORECASE)

#: A head-to-head that never says " vs " (#2698 follow-up
#: `2698-F1-FINISH-AHEAD-SCOPE`). "Will Carlos Sainz finish ahead of Fernando
#: Alonso in the 2026 Drivers' Championship?" is two drivers compared over a
#: whole season: no " vs ", no numbered map/game/set, so the `_is_outright`
#: shipped with #2698 called it a title. The relation is the subject, not the
#: trophy, and a section promising tournament WINNERS must not lead with it.
#:
#: `finish\w*\s+ahead` rather than "finish ahead of" because the venue writes
#: both prepositions for the same question — "Who will finish ahead AT the 2022
#: Australian Grand Prix: Max Verstappen or Charles Leclerc?" alongside "finish
#: ahead OF" — and the class is the comparison, not the preposition.
_HEAD_TO_HEAD = re.compile(
    r"finish\w*\s+ahead\b|\bhead[-\s]?to[-\s]?head\b", re.IGNORECASE
)


def _is_outright(market: FuturesMarket) -> bool:
    """Is this the tournament's TITLE, or a matchup wearing a tier-1 badge? (#2698.)

    🔴 "TIER 1/2/4" IS NOT "OUTRIGHT", and the difference is what stops this fix
    from becoming a worse bug than the one it repairs. `_assign_section` returns
    `championship` for every tier-1 row, and the tier-1 population of a grid-less
    league is mostly not titles. Measured on production 2026-09-08 over each
    league's real futures pool (the section loop's own rows — `event_id IS NULL`,
    which already withholds every matchup our matcher has linked):

        esports_cs2   44 rows — 41 `game_prop`, 42 named "… vs … - Map N Winner"
        esports_lol   13 rows — 10 `game_prop`, 12 matchup-named
        tennis_atp     3 rows —  0 of either
        boxing/f1/nascar/mma — 0 matchup-named

    So rendering the section unfiltered would put "Counter-Strike: Azuolas vs G2
    Ares - Map 1 Winner" under a heading that promises tournament winners, on the
    two pages where the promise is hardest to keep.

    🔴 **`category` IS NOT THE TEST, and measuring is the only reason this
    function is not built on it.** The first draft admitted
    `championship`/`award`/`mvp` and refused the rest, which reads sensible and
    is wrong in BOTH directions on the same scan:

      * `LoL: G2 NORD vs BIG (BO5) - Prime League 1st Division` is stored
        `category='championship'` and is a matchup.
      * The esports hub's futures section is LIVE today and 51 of its 80 rows
        are not `championship` — 49 `game_prop` rows reading "Will FaZe Clan make
        playoffs?" / "Will T1 be a 2027 VCT Pacific partner team?", plus two
        `other` rows that are outright winners ("Which Club will win the EWC Club
        Championship?"). A category allowlist would have deleted all 51 from a
        surface that serves them correctly right now.

    So the test is the market's SCOPE, read off the name the venue published: a
    head-to-head, or one numbered unit inside a match, is not an outright.
    Everything else in the title family is.

    Deliberately NOT relying on `event_id IS NULL` for this. Today that predicate
    happens to withhold most matchups, but it is a statement about how much our
    MATCHER has linked, not about what the market IS: an unlinked "Set 1 Winner"
    row reaches this loop the moment matching misses it, which is the ordinary
    condition of a new tournament and not a rare one.

    🔴 **THE " vs " TEST IS NOT THE WHOLE HEAD-TO-HEAD TEST** (follow-up
    `2698-F1-FINISH-AHEAD-SCOPE`, added 2026-09-08). A head-to-head can name both
    parties in prose and never write the word:

        F1: Will Carlos Sainz finish ahead of Fernando Alonso
            in the 2026 Drivers' Championship?     tier 1, open, dated 2026-12-06

    Hence `_HEAD_TO_HEAD`. Measured before it was written, over the section
    loop's REAL candidate pool on production — `status='open'`, `event_id IS
    NULL`, `resolution_date >= now()`, tier 1/2/4, **13,579 rows** — the phrase
    arm matches **exactly one row, the one above**. So this refuses one true
    head-to-head and zero outrights; there is no legitimate title market in the
    corpus phrased this way.

    🔴 **AND IT WAS NEVER ON THE PAGE, WHICH IS WHY THIS IS DEFENCE AND NOT A
    REPAIR.** The follow-up was raised as "it enters the new Tournament Winners
    section". It does not, and did not: swept on 2026-09-08 after deploy, all 22
    grid-less league payloads served **0** matchup-shaped rows in `futures`. This
    row is held out one layer earlier, by `_league_scope_filters`, whose F1 name
    arm is `%F1 %` — a space — while the name reads `F1:` with a colon. That is
    the same trap this file's own notes already name: *`_league_scope_filters` is
    not the pool*, and a predicate read in isolation cannot tell you what a page
    serves. The guard is still worth having, because the thing holding the row
    back is a typo-shaped pattern that anyone may widen, and on that day the
    refusal has to already exist.
    """
    name_lower = (market.name or "").lower()
    if " vs " in name_lower or " vs. " in name_lower:
        return False
    if _HEAD_TO_HEAD.search(name_lower):
        return False
    return not _WITHIN_MATCH_SCOPE.search(name_lower)


def _league_futures_admits(market: FuturesMarket) -> bool:
    """May this outright lead a LEAGUE page's Tournament Winners section? (#2698.)

    `_is_outright` asks what the market IS. This asks whether it is still a
    question, and it exists because the answer was about to be photographed:
    the section sorts by outcome count, so on 2026-09-08 the ATP page's brand-new
    section would have led with

        ATP 1000 Montreal: Winner    69 outcomes, resolution_date NULL,
                                     untouched since 2026-07-31 — 38 days,
                                     for a tournament that ended in August

    and put the US Open winner, the entire point of the ship, second. WTA had
    the same shape with Toronto (89 outcomes, 35 days). A dead tournament above
    the live one is a worse page than the empty section it replaces.

    THE TEST IS THE MISSING DATE, NOT THE AGE. `updated_at` looks like the
    obvious instrument and is the wrong one twice over: it cannot attribute a
    touch to the ingest path, and 78 of the esports hub's 80 rows are >7 days
    untouched on a surface that serves them correctly today — a staleness floor
    would have deleted a working section to fix two rows. What the two corpses
    have that the live rows do not is `resolution_date IS NULL`, which is also
    the only reason they cleared the pool's own date floor
    (`resolution_date IS NULL OR >= now`). A tournament winner market that
    cannot say when it is answered is not a question we can put at the top of a
    page.

    Measured over every league this branch newly serves: it removes exactly
    THREE rows — Montreal (38d), Toronto (35d) and `EWC 2026 CS2: Winner` (28d)
    — and all three are dead. Zero live rows lost across boxing (8), MMA (45),
    F1 (10) and NASCAR (8), which all carry dates.

    The honest bound: this is a 3-for-3 heuristic, not a proof. A genuinely live
    outright whose venue never published a resolution date is hidden by it —
    the same thing the section does to everything today, so the failure is a
    smaller version of the bug, not a new one. The real repair is the field
    itself (#2644), which is calibration's under D36.
    """
    return _is_outright(market) and market.resolution_date is not None

# Keywords for player-stat markets (season stats section).
_SEASON_STAT_KEYWORDS: list[str] = [
    "leader", "scoring title", "assists title", "rebounds title",
    "home run leader", "batting average", "era leader", "strikeout leader",
    "rushing leader", "passing leader", "receiving leader",
    "goal leader", "points leader", "save leader",
    "regular season record", "regular season wins",
    # Soccer
    "clean sheets", "assist leader", "top assists",
]


# ---------------------------------------------------------------------------
# UX-P062 (#1743, epic #1741): league identity, from the register
# ---------------------------------------------------------------------------

#: Every sport key that `SPORT_HIERARCHY` navigates to. This is what makes a
#: league a REAL entity for the tier resolver (spec §2): a registered league with
#: zero answers is a legitimate T0 page, while an unrecognised key is not a page at
#: all — that distinction is the generation gate, and it needs an identity source.
#: Derived from the register rather than re-listed, so adding a league to the nav
#: cannot leave a second list behind (the C23 constant-scatter lesson).
_REGISTERED_SPORT_KEYS: frozenset[str] = frozenset(
    key
    for sport in SPORT_HIERARCHY.values()
    for league in (sport.get("leagues") or [])
    for key in (league.get("sport_keys") or [])
)


#: How far back a settled game still counts as a RESULT worth showing. Long enough
#: that a league playing weekly still has receipts, short enough that "recent"
#: stays true.
RESULTS_LOOKBACK_DAYS = 14

#: Rail sizes. Both are counted caps (spec §4) — the payload carries the totals, so
#: a cap is never a silent truncation.
#:
#: `#14201` (Call 78): raised `UPCOMING_GAMES_LIMIT` from 8 to 24 (preserving
#: `UPCOMING_TWIN_FOLD_HEADROOM = UPCOMING_GAMES_LIMIT`) so full NBA/NHL nights
#: keep tomorrow's upcoming games in the rail without changing SQL query count
#: (measured real PostgreSQL `build_league`: 24.93ms vs 26.54ms NBA, 26.99ms vs
#: 24.70ms NHL; 24/25 SQL statements unchanged).
UPCOMING_GAMES_LIMIT = 24
RESULTS_LIMIT = 8

#: How many extra upcoming rows to fetch so the twin fold can collapse without
#: costing the reader a card (#5496, #4100's fourth surface).
#:
#: **Sized at the cap, and that is the only value that cannot under-fill for the
#: shape twins actually take.** A twin is a PAIR — 114 of them on production
#: 2026-09-12, every one two rows — so the worst case a paired defect can build
#: out of `UPCOMING_GAMES_LIMIT + n` rows is `n` survivors short of the cap only
#: when n < the cap. At `n = UPCOMING_GAMES_LIMIT` even an all-twin rail folds to
#: a full page. Measured need today is 2; this is 4× that and still bounded.
#:
#: It is NOT a guarantee against an unbounded pile-up: three rows for one fixture
#: would eat headroom faster than pairs do, and no finite over-fetch survives
#: that. Under-filling by a card is the correct failure — it is strictly better
#: than the duplicate it replaces, and the drain (#2693) is what ends the class.
#:
#: Deepening this rail is close to free: its ORDER BY leads with a CASE, so the
#: planner has already collected and sorted every candidate row (the no-fence
#: argument in `upcoming_games_query`), and a larger LIMIT only carries more of
#: that finished sort back. The feeder scan alongside it is 200.
UPCOMING_TWIN_FOLD_HEADROOM = UPCOMING_GAMES_LIMIT

#: The NO RESULT REPORTED rail's cap (#3211). Its OWN constant, not a share of
#: `RESULTS_LIMIT`: the rail exists precisely because one cap over two
#: populations of very different size starved the smaller one out of existence,
#: and two rails governed by one number can never be tuned apart again.
#:
#: Smaller than the other two on purpose. This is the page's least informative
#: content — every card says the same thing, which is that we do not know — so
#: it earns fewer slots than the games a reader can still watch or the results
#: they came for. The cap is DECLARED like the others, so the rest is a number
#: the payload states rather than a truncation it hides.
UNREPORTED_LIMIT = 6


#: Leagues whose LIVE & UPCOMING rail shares its slots between the competitions
#: in play, instead of letting the clock hand them all to one (#3872).
#:
#: Declared per league, following #3640's `_UNDERCARD_CLASSIFIERS` and for its
#: reasons. `equal_share_by_competition` is already inert wherever a venue names
#: one competition or none — which is MLB, the NFL, NCAAF and every soccer
#: league — so this table is not what protects them. What it decides is the
#: judgement the data cannot: whether a league's competitions are things a
#: reader distinguishes at all.
#:
#: MMA and boxing are absent DELIBERATELY, in #3640's words: a UFC prelim is on
#: the card the reader came for, so thinning it would be the same mistake
#: pointed the other way. Tennis is here because a Challenger at Phan Thiet and
#: a US Open semi-final are not the same errand, and the venue says so itself.
#: Signature: (external_id, name, competition) -> bool, and deliberately the
#: same one `hub._UNDERCARD_CLASSIFIERS` uses, reading the same three
#: venue-stated fields.
RAIL_COMPETITION_SHARE_LEAGUES: dict[
    str, Callable[[str | None, str | None, str | None], bool]
] = {
    "tennis_atp": is_tennis_feeder_circuit,
    "tennis_wta": is_tennis_feeder_circuit,
}

#: How far past the cap an opted-in rail looks for the competitions the share is
#: for.
#:
#: 🔴 **SIZED AGAINST THE RANK OF THE ROW THAT MUST APPEAR, NOT AGAINST THE
#: SIZE OF THE WALL IN FRONT OF IT.** The first guess here was 24, on the
#: reasoning that 12 live Challenger rows stood between the cap and the first US
#: Open row. That was wrong, and replaying the rule on production's own rows is
#: what caught it: the wall is not the LIVE rows, it is every Challenger match
#: scheduled before the Slam's first ball. Measured 2026-09-08, `tennis_atp`
#: candidate window, in the rail's own order:
#:
#:     107   candidate rows in the window
#:      81   rank of the first non-feeder row (Tiafoe-Michelsen, 17:00Z)
#:     103   rank of Shelton-Alcaraz, the semi-final the issue is about
#:
#: A scan of 33 rows reached none of them. So the depth covers the window with
#: room, and the rail is built behind a Redis slot rather than per request, so
#: the cost is paid on a build and not on a read.
#:
#: If a window ever runs deeper than this, the rule degrades to exactly today's
#: behaviour — the share simply has nothing past the wall to offer — which is a
#: silent no-op and not a new failure. That is the honest bound: the scan makes
#: the fix reachable, it does not guarantee it.
RAIL_COMPETITION_SCAN_DEPTH = 200


def _rail_league_scope(sport_key: str, also_sport_keys: Sequence[str]):
    """The `sports` predicate that scopes a games rail to one league.

    #3677. A tour page's own play can be spread across several registered sport
    keys — `tennis_atp` holds the tour, `tennis_atp_us_open` holds the Slam — and
    `sport_keys.tour_scope_sport_keys` decides which of those belong together.
    This turns that answer into the WHERE clause all three rails share, so they
    cannot drift about what "a tennis_atp game" means (the same reason
    `_league_scope_filters` exists for the futures side).

    🔴 **Renders `sports.key = :key` byte-for-byte when nothing is added.** Not a
    tidiness point: `recent_results_query`'s `OFFSET 0` fence and this file's
    no-fence decision on the upcoming rail are both claims about the exact
    statement they were measured on (LAT-P110's block table). `IN (:key)` is a
    different statement, and 27 of the 29 declared leagues add nothing, so they
    keep the plan those numbers were taken from and only an opted-in tour gets a
    statement that has to be re-measured.
    """
    scope = [sport_key, *also_sport_keys]
    if len(scope) == 1:
        return Sport.key == sport_key
    return Sport.key.in_(scope)


#: The one group every feeder-circuit match shares, whatever tournament it is.
#:
#: 🔴 THIS FOLD IS THE SHIP, and it is what replaying the rule on production's
#: own rows taught. Shared out per TOURNAMENT, the Challenger circuit does not
#: get thinned at all — it gets subdivided. On 2026-09-08 the ATP window held
#: five separate Challenger draws (Phan Thiet, Istanbul, Shanghai, Tulln,
#: Cassis) and the equal share handed each of them a slot of its own, filling
#: the rail eight-deep in Challengers before the scan ever reached rank 81. One
#: match from each of eight feeder tournaments is not an improvement on eight
#: from one; it is the same rail with more logos.
#:
#: The circuit is ONE errand to a reader, so it is one group, and
#: `is_tennis_feeder_circuit` is what says which matches belong to it — the same
#: venue-stated predicate `/hub/tennis` already sorts on (#3640), reading the
#: same three fields, inferring nothing.
RAIL_FEEDER_GROUP = "\x00feeder"


def _yields_to_singles(event: Event) -> bool:
    """A doubles match not yet on court gives way to singles — #11560.

    Within one competition only. A live match keeps its place at the top.
    """
    return event.status != "live" and (
        is_doubles_name(event.home_team_name)
        or is_doubles_name(event.away_team_name)
    )


async def _event_rail_groups(
    db: AsyncSession,
    event_ids: Sequence[int],
    *,
    is_feeder: Callable[[str | None, str | None, str | None], bool],
) -> dict:
    """Which group each of these events shares the rail as — #3872.

    `events` has no competition column. The string lives on the linked market,
    where Kalshi wrote it at ingest ("ATP Challenger Phan Thiet 3", "US Open Men
    Singles", "US Open Men Doubles"), so this reads the market and nothing else.
    Same venue-stated discipline as `is_tennis_feeder_circuit`, and the same
    three fields: read only, never infer. An event with no market, or one whose
    venue named nothing and does not read as a feeder match, is simply absent
    from the result — and `equal_share_by_competition` never holds those back.

    A match the venue names as a feeder-circuit match answers to
    `RAIL_FEEDER_GROUP` no matter which Challenger draw it is in; the constant
    carries why. That verdict is taken over ALL of an event's markets, because
    one venue naming the circuit is enough evidence and the other venue's
    silence is not counter-evidence.

    One bounded statement on an indexed `event_id` IN-list of at most
    `UPCOMING_GAMES_LIMIT + 1 + RAIL_COMPETITION_SCAN_DEPTH` ids, not the second
    ordered scan of the rail's own population a SQL-side answer would cost
    (#3677 measured that shape at 8,689 blocks for this league).

    `min()` rather than "the first row wins": an event carries several markets
    (a match, its exact-score prop, its handicaps) and a dict built from an
    unordered result would otherwise hand the same event a different competition
    between two reads, which is a rail that reshuffles for no reason.
    """
    if not event_ids:
        return {}
    rows = await asyncio.wait_for(
        db.execute(
            select(
                FuturesMarket.event_id,
                FuturesMarket.external_id,
                FuturesMarket.name,
                FuturesMarket.market_metadata["competition"].astext,
            ).where(FuturesMarket.event_id.in_(list(event_ids))),
        ),
        timeout=10,
    )
    named: dict = {}
    feeder: set = set()
    for event_id, external_id, name, competition in rows.all():
        if is_feeder(external_id, name, competition):
            feeder.add(event_id)
        if not competition:
            continue
        current = named.get(event_id)
        if current is None or competition < current:
            named[event_id] = competition
    out: dict = {e: RAIL_FEEDER_GROUP for e in feeder}
    for event_id, competition in named.items():
        out.setdefault(event_id, competition)
    return out


def upcoming_games_query(
    sport_key: str,
    now: datetime,
    *,
    also_sport_keys: Sequence[str] = (),
    scan_depth: int = 0,
    fold_headroom: int = 0,
):
    """The UPCOMING GAMES rail, scoped to one league.

    `events` has no `sport_key` column, so the league scope is a join through
    `sports` (memory: project_events_no_sport_key).

    🔴 **Deliberately NOT fenced** — see `recent_results_query`. This ORDER BY
    leads with a CASE expression, so no index can serve the ordering and the
    planner already has to collect every match and sort. There is no LIMIT
    pushdown to prevent, and adding the fence measured strictly WORSE:
    `basketball_ncaab` went 56 blocks to 5,130 when it was applied here.
    A fence is a claim about one plan, not a house style.

    🔴 The status × time filter is `utils.event_rails.upcoming_rail_condition`
    and is no longer written here (#3211). It was the same two lines on the team
    page, and the pair of rails is only correct as a PAIR — the third state to
    fall between them cost 171 US Open matches. The module carries the argument
    for `live` losing this rail's `now - 2h` floor.
    """
    return (
        select(Event)
        .join(Sport, Sport.id == Event.sport_id)
        # #5918 — THE JOIN DOES NOT POPULATE THE RELATIONSHIP. This rail has
        # joined `sports` since it was written, but a join in the FROM clause
        # only makes the table available to the WHERE; `Event.sport` stays
        # unloaded on every hydrated row. The soccer name-pair fold reads the
        # sport through `loaded_sport_key`, which answers `None` for an
        # unloaded relationship rather than emitting IO inside a stage wrapped
        # in a bare `except` — so without this option the fold's soccer pass
        # silently no-ops on exactly the league pages it was built for, and
        # Celta–Málaga renders twice. `selectinload` rather than
        # `contains_eager`: one extra keyed read of a tiny table, against
        # restructuring a SELECT whose plan this file measures in blocks.
        .options(selectinload(Event.sport))
        .where(
            _rail_league_scope(sport_key, also_sport_keys),
            upcoming_rail_condition(now),
            # #2263: THE rail that made this visible. Read on 2026-08-29, the MLB
            # page printed Dodgers–Tigers, Marlins–Nationals and Padres–Rays TWICE
            # each — 3 of its 8 slots spent on second copies of a game already
            # above them. A row the registry PROVED duplicates another does not
            # get a slot. The proof is written at
            # `event_registry._proven_duplicates`; this only declines to print.
            not_a_proven_duplicate(),
        )
        # Q438: live-AND-started, not the raw column. A row that is live a month
        # before kickoff held this rail's first slot for ten weeks. The comment
        # sits ABOVE the clause because `league_rails_fence_mutations:M4` pins
        # the ORDER BY block verbatim as its needle.
        .order_by(
            live_first_order(now),
            Event.commence_time.asc(),
        )
        # +1 so the cap can be DECLARED rather than silently applied. A full
        # COUNT would be a second round trip to say the same thing.
        #
        # `scan_depth` (#3872) is how far past the cap a league that shares its
        # rail between competitions may look. It is 0 for every other league, so
        # their statement is byte-for-byte the one LAT-P110's block table was
        # measured on — the same care `_rail_league_scope` takes, for the same
        # reason. Deepening it is close to free where it IS asked for: this
        # ORDER BY leads with a CASE, so the planner has already collected and
        # sorted every candidate row (that is the no-fence argument above), and
        # a larger LIMIT only carries more of that finished sort back.
        #
        # `fold_headroom` (#5496) is the twin fold's share of the same argument.
        # The fold collapses rows AFTER the database has returned them, so a
        # rail that fetched exactly its cap would spend a card slot on a row it
        # then drops: the MLB page, measured 05:0xZ 2026-09-12, held Tigers–
        # Rockies and Yankees–Mets twice each in its eight upcoming slots, so
        # folding without headroom would have served SIX games where eight were
        # available. Sized at the cap in `UPCOMING_TWIN_FOLD_HEADROOM`.
        .limit(UPCOMING_GAMES_LIMIT + 1 + max(0, scan_depth) + max(0, fold_headroom))
    )


def _folded_upcoming(events: list) -> list:
    """One fixture, one card — the league-page half of #4100 (#5496).

    WHY THIS RAIL NEEDED ITS OWN CALL, WITH A DUPLICATE FILTER ALREADY ON IT.
    `not_a_proven_duplicate` (#2263) sits on this very query and cannot reach
    these rows: it reads a `provenance:duplicate-of:` tag that only a prover
    writes, and the prover needs a shared provider id. Measured on production
    2026-09-12: of 114 MLB twin pairs, **zero share an anchor key** — the
    StatPal-born row carries `statpal:baseball_mlb:<id>`, the ESPN-born row
    carries `espn:`/`odds_api:`, and nothing records that the two are one game.
    So the id-keyed filter is structurally blind to them while the id-free fold
    is not. The two are belt and braces, not rivals; this adds the braces.

    What a reader saw at 05:0xZ on `GET /api/leagues/baseball_mlb`: Detroit–
    Colorado and NY Yankees–NY Mets each twice, **2 of the 8 upcoming slots**,
    both on the next day's slate.

    🔴 THE FOLD RUNS BEFORE THE CAP AND BEFORE THE COMPETITION SHARE, and both
    orderings are deliberate. Before the cap, because this rail is a fixed slot
    count with a `has_more` flag and NOT offset-paginated — the hazard that makes
    `list_events` fold after its limit (page two re-serving page one's rows)
    cannot arise here, and folding after the cap would silently spend a slot on
    a row it then drops. Before the share, because `equal_share_by_competition`
    apportions slots between competitions and must apportion real games: two
    copies of one fixture would otherwise consume two of a competition's share.

    `set_committed_value` delivers the unioned sources onto the hydrated row
    WITHOUT marking it dirty, so no later flush can persist a serve-time blend
    into `events` (gotcha #4's neighbourhood). A plain assignment would be a
    write waiting for a commit.

    Gotcha #42 applied to a whole stage: the fold improves the rail, it is never
    a precondition for having one. If it raises, the unfolded rail is served —
    today's bug — rather than no page at all.

    It takes NO `sport_key`, deliberately. It had one, purely to name the league
    in its log lines, and that interpolation was a medium-severity
    `py/log-injection` on a path parameter. A helper that cannot see the tainted
    value cannot leak it, which is a stronger guarantee than remembering not to.
    """
    try:
        fold = fold_twin_events(events)
        if fold.dropped_ids:
            for survivor_id, merged in fold.merged_sources.items():
                survivor = next(e for e in fold.events if e.id == survivor_id)
                set_committed_value(survivor, "win_probability_sources", merged)
            # 🔴 `sport_key` IS NOT LOGGED HERE EITHER, and the first push of
            # this branch is why the rule is written twice. It is a path
            # parameter, so CodeQL graded the interpolation
            # `py/log-injection`, MEDIUM security severity — a notice-32 refuse
            # — on a line four above an `except` whose comment already said not
            # to do it. Guarding the failure branch and not the success branch
            # is the whole mistake.
            #
            # Nothing is lost: `dropped_ids` are OUR event ids, they identify
            # the league more precisely than its key would, and they are the
            # thing a person reading this line actually needs.
            logger.info(
                "league page twin fold: collapsed %d duplicate event rows, "
                "%d rows gained a venue (dropped=%s)",
                fold.folded_count,
                len(fold.merged_sources),
                fold.dropped_ids[:20],
            )
        return fold.events
    except Exception:
        # The league is NOT interpolated into the message for the same reason
        # the competition-share fallback above does not interpolate it:
        # `sport_key` is a path parameter and a new log line carrying it is a
        # `py/log-injection` finding CodeQL grades medium-severity, which
        # notice 32 refuses. `logger.exception` prints the traceback.
        logger.exception("league page: twin fold failed; serving the unfolded rail")
        return events


def _twin_key_or_none(event) -> tuple | None:
    """`twin_fold_key`, but a row that raises costs only its own comparison.

    Gotcha #42, the same reason :func:`fold_twin_events` keys inside a per-row
    guard: this runs over rails that are already built, and a single row with a
    surprising `commence_time` type must not cost the page its fold. An
    unkeyable row is a row that cannot be proven anybody's twin, which is
    already the leave-it-alone branch — so `None` reads as "keep it".
    """
    try:
        return twin_fold_key(event)
    except Exception:  # noqa: BLE001 — see above; the fallback is inaction
        logger.warning(
            "league page: could not key event %s for the Final check; kept",
            getattr(event, "id", "?"),
            exc_info=True,
        )
        return None


def _folded_past_rails(
    results: list, unreported: list, upcoming: list, off_page_finals: Sequence = ()
):
    """One fixture, one card — across the past rails, and against a Final. #5746.

    `_folded_upcoming` above gave the upcoming rail the id-free braces to go
    with `not_a_proven_duplicate`'s id-keyed belt. The two past rails got
    neither brace, and they are the pair that actually needed them, because of
    how a twin is SPLIT rather than how it is keyed:

        15309733  St. Louis Cardinals 7-3 Chicago White Sox  completed  espn
        15304908  St.Louis Cardinals      Chicago White Sox  suspended  statpal

    One contest — both rows carry StatPal fixture `364953` — with one kickoff,
    `2026-09-12 00:15:00+00:00`, measured on production 20:5xZ 2026-09-12 on
    `GET /api/leagues/baseball_mlb`. The Final rode the results rail and the
    result-less StatPal pre-load rode the unreported rail, so a reader saw the
    game finished AND waiting for its score on one page.

    🔴 THE SPLIT IS STRUCTURAL, SO FOLDING EACH RAIL SEPARATELY FIXES NOTHING.
    `twin_fold_key` requires the same `commence_time` to the minute, so twins
    always share a kickoff and can never be separated by a rail's TIME bound.
    What separates these two rails is `settled_rail_condition` versus
    `unreported_rail_condition` — presence of a result — and having no result
    is the ghost's defining property. So the ghost is not merely likely to land
    on the other rail from its survivor; for a past MLB twin it is guaranteed.
    A per-rail fold sees one member of every such pair and folds nothing. Hence
    one call over the union.

    🔴 THE UPCOMING RAIL IS CONTEXT, WITH ONE EXCEPTION: A PRINTED FINAL. It is
    passed in so that a ghost down here whose survivor is up there still goes,
    and its own membership is returned untouched in every case but one, because
    by this point it has been through the competition share and the cap, and its
    headroom (`UPCOMING_TWIN_FOLD_HEADROOM`) was spent on `_folded_upcoming`.
    Dropping a row from it here would normally spend a card slot with nothing
    left to backfill it — the exact defect the headroom exists to prevent.

    THE EXCEPTION, AND WHY THE HEADROOM ARGUMENT DOES NOT REACH IT (#5532,
    measured on production 22:2xZ 2026-09-13, `GET /api/leagues/baseball_mlb`)::

        upcoming_games  15311614  Cardinals 3-1 White Sox  live       no ids
        recent_results  15311666  Cardinals 3-1 White Sox  completed  espn 401816926

    One contest, one kickoff `2026-09-13T18:15:00+00:00`, an exact
    `twin_fold_key` match, the SAME SCORE on both rows — and a reader told at
    390px that the game is in the Top 9th and that it finished, on one screen.
    The fold already elects correctly here (`twin_identity_rank` ranks the ESPN
    id above the lower row id, so the Final wins and the id-less row is the one
    dropped); the only reason the lie survived is that this function then handed
    the upcoming rail back whole.

    So the trade is reversed for exactly this shape, and for no other: an
    upcoming row goes when, and only when, its SURVIVOR IS A ROW THIS PAGE IS
    ALREADY PRINTING AS A FINISHED CARD — a member of `kept_r`. The headroom
    argument is about a fixture losing its only card; here the fixture keeps a
    card, the right one, with its score on it. What is spent is a duplicate.

    🔴 AND ON THE SPECIMEN IT SPENDS NOTHING AT ALL — the empty slot the old
    rule feared is mostly not real, which is the half of this trade that was
    never measured. `upcoming_games_query` fetches
    `UPCOMING_GAMES_LIMIT + 1 + scan_depth + fold_headroom` rows and the CAP IS
    NOT APPLIED UNTIL `_grows[:UPCOMING_GAMES_LIMIT]`, far below this call. So
    for a league with more fixtures than the cap the drop is backfilled by the
    next real game, automatically, and the rail still serves eight. The MLB
    payload above carried `upcoming_games_has_more: True` — measured, not
    assumed — so this exact fix costs that page zero cards.

    The old fear is live in one place only: the two keys in
    `RAIL_COMPETITION_SHARE_LEAGUES`, where `equal_share_by_competition` has
    already truncated to the cap before we get here, and a thin league with
    fewer fixtures than the cap. Even there an empty slot at the bottom of a
    rail is cheaper than a finished game claiming to be live, so the rule does
    not branch on it — but it is the honest statement of what it costs.

    Every other pairing keeps the old rule and is deliberately untouched: a
    survivor on the UNREPORTED rail never shortens the upcoming rail (a
    result-less card is not a Final, so the fixture would be left with nothing
    that says what happened), and an upcoming row twinned with another upcoming
    row is `_folded_upcoming`'s business, with the headroom to pay for it.

    The row is still wrong — 15311614 is the id-less twin of #5532's own title,
    unreachable by any poller, and repairing THAT is the matching lane's (notice
    14, #2693). This is the serve-time half: whatever the graph does, one
    fixture gets one card today.

    Gotcha #42, as on the rail above: the fold improves the page and is never a
    precondition for having one. If it raises, both rails are served unfolded.
    """
    try:
        # #5802 — the Finals this page is NOT printing, keyed the same way. See
        # `finals_behind_the_results_cap_query`: an old ghost's survivor is cut
        # by the results rail's ROW CAP, not by any time bound, so it is absent
        # from all three lists above and the fold below can never see the pair.
        _off_page_keys = {
            k for k in (_twin_key_or_none(e) for e in off_page_finals) if k is not None
        }
        fold = fold_twin_events([*upcoming, *results, *unreported])
        # The early return has to consider the off-page drop too: on the #5802
        # specimen the fold drops NOTHING — each ghost is the only member of its
        # pair on the page — so returning here on `dropped_ids` alone is exactly
        # how six false cards survived a fold written to remove them.
        if not fold.dropped_ids and not _off_page_keys:
            return results, unreported, upcoming
        survivors = {id(e) for e in fold.events}
        for survivor_id, merged in fold.merged_sources.items():
            survivor = next((e for e in fold.events if e.id == survivor_id), None)
            if survivor is not None:
                set_committed_value(survivor, "win_probability_sources", merged)
        kept_r = [e for e in results if id(e) in survivors]
        kept_u = [e for e in unreported if id(e) in survivors]
        # #5802 — "waiting for its score" is a claim about the fixture, not about
        # this page, so a Final we hold refutes it whether or not the results
        # rail had a slot for it. Only the UNREPORTED rail is shortened here: the
        # dropped card asserts something false, while the upcoming rail's
        # equivalent is governed by the headroom trade argued above and is left
        # to `_final_keys` below, which is keyed on Finals the page is printing.
        if _off_page_keys:
            kept_u = [
                e for e in kept_u if _twin_key_or_none(e) not in _off_page_keys
            ]
        # #5532 — the one shape that shortens the upcoming rail. Keyed off
        # `kept_r` and nothing else, so the drop can only ever be "this fixture
        # is already on the page as a finished card". A row the fold kept is
        # never removed here, and a row it cannot key cannot be proven anybody's
        # twin, so it stays too.
        _final_keys = {
            k for k in (_twin_key_or_none(e) for e in kept_r) if k is not None
        }
        kept_g = [
            e
            for e in upcoming
            if id(e) in survivors or _twin_key_or_none(e) not in _final_keys
        ]
        # `sport_key` is NOT interpolated, for the reason written twice above:
        # it is a path parameter and CodeQL grades it `py/log-injection` at
        # medium severity, which notice 32 refuses. The dropped ids name the
        # league more precisely than its key would.
        logger.info(
            "league page past-rail twin fold: results %d->%d, unreported %d->%d, "
            "upcoming %d->%d (dropped=%s)",
            len(results),
            len(kept_r),
            len(unreported),
            len(kept_u),
            len(upcoming),
            len(kept_g),
            fold.dropped_ids[:20],
        )
        return kept_r, kept_u, kept_g
    except Exception:
        logger.exception(
            "league page: past-rail twin fold failed; serving all rails unfolded"
        )
        return results, unreported, upcoming


async def _tag_folded_rows(db, events: list) -> dict:
    """What each rail row should PRINT once its suppressed twin is read. #5853.

    The third fold on this page, and the only id-keyed one. The other two are
    `_folded_upcoming` and `_folded_past_rails`, which group by name and minute
    and can therefore see pairs the tag cannot; this reads the
    `provenance:duplicate-of:` tag and can therefore see pairs the NAME cannot.
    The Bundesliga results rail on 2026-09-13 is the case that proves they are
    not redundant:

        15310934  Mainz          Eintracht Frankfurt  espn      0 speakers, no opening
        15297803  FSV Mainz 05   Eintracht Frankfurt  odds_api  3 speakers, opened 0.6937

    `_squash("Mainz")` is `mainz` and `_squash("FSV Mainz 05")` is `fsvmainz05`,
    so the name fold never groups them; the tag suppressed the richer row hours
    earlier, and the rail served eight cards with a percentage and one — that
    one — with none. Measured over all 191 tagged rows on production the same
    morning: 11 canonicals hold FEWER probability speakers than the row they
    suppress, 6 hold none at all, and 1 is missing the opening line the settled
    card actually prints. This closes all three counts on this page.

    🔴 IT RUNS AFTER THE OTHER TWO FOLDS, NOT BEFORE. Those two deliver their
    union onto the row with `set_committed_value`, so by the time this reads
    `event.win_probability_sources` it is already the name-fold's merged bag and
    the two compose into one answer. Reversed, the name fold would union a stale
    bag and the tag fold's work would be invisible on any row that was also a
    name twin.

    🔴 IT RETURNS A VIEW, NEVER A WRITE. `FoldedBlendView` cannot assign to the
    row (ruling 048 permits reading a suppressed row's content onto the page and
    does not permit `UPDATE events SET win_probability_sources`), which is also
    why this does not reuse `set_committed_value` like its two neighbours: those
    merge a bag the row could legitimately own, this one carries another row's
    opening line and must not be able to reach the database with it.

    DEGRADES TO TODAY'S RAIL, LOUDLY — the shared module's rule is that fold
    errors are not swallowed, and its reason is a page that "silently loses its
    prices" (gotcha #53). Neither half applies at this boundary: the fallback is
    each row's OWN numbers, so every card prints exactly what it prints today,
    and `logger.exception` is the opposite of silent. What a bare raise would
    cost is the whole games block of a league page — all three rails, sixteen
    games — for the sake of one card's percentage.
    """
    try:
        return await folded_card_numbers_batch(db, events)
    except Exception:
        # `sport_key` is not taken as an argument, let alone logged: it is a
        # path parameter and CodeQL grades the interpolation `py/log-injection`
        # at medium severity, which notice 32 refuses. The row count says as
        # much about which call failed as the key would.
        logger.exception(
            "league page: tag fold failed over %d rows; rails serve their own numbers",
            len(events),
        )
        return {}


def recent_results_query(
    sport_key: str, now: datetime, *, also_sport_keys: Sequence[str] = ()
):
    """The RECENT RESULTS rail, scoped to one league.

    🔴 **THE `OFFSET 0` IS AN OPTIMIZATION FENCE, NOT A PAGING CLAUSE.** Removing
    it re-opens a 4.9-second cold read. LAT-P110, #2260.

    The flat form — these same filters with `ORDER BY commence_time DESC
    LIMIT 9` applied directly — lets the planner satisfy the ordering from
    `ix_events_commence_time` and stop as soon as it has nine rows. That is the
    right plan for a league that played yesterday and a catastrophic one for a
    league that did not: the walk is bounded only by the 14-day window, so it
    reads EVERY event in that window looking for this league's own. Measured on
    production slug `67e2585c` with `EXPLAIN (ANALYZE, BUFFERS)` over the exact
    statement this function compiles — quoting BLOCKS, because wall time swings
    with the buffer cache while blocks do not:

        league                 flat blocks   fenced blocks   rows returned
        americanfootball_cfl        41,495             204               7
        basketball_ncaab            41,707             208               0
        baseball_ncaa               41,731             329               0
        soccer_epl                  41,731             219              11
        basketball_wncaab           41,731             205               0
        americanfootball_nfl        13,975             292              14
        baseball_mlb                 4,062             427              14
        tennis_atp                   3,824             429              14
        TOTAL                      230,256           2,313

    ~325 MB of buffer traffic per cold league open, and it is the QUIET leagues
    that pay most — precisely the ones whose 24h mirror has expired, so the
    person who opens the CFL tab is the person who waits. First cold read of
    `/api/leagues/americanfootball_cfl` on that slug: **4,649 ms**, of which the
    `EXPLAIN` attributes 4,923 ms to this statement alone on a cold buffer cache.

    `OFFSET 0` blocks subquery pull-up — PostgreSQL's `is_simple_subquery()`
    refuses any subquery carrying a limit or offset node, and the check is on
    the node's PRESENCE, not on its value — so the filter must run to completion
    before the sort. The planner then reaches for `ix_events_sport_id` and the
    ordering costs a sort over one league's own rows. Same rows, same order,
    same LIMIT: row counts were asserted identical between the two forms on all
    eight leagues above. Only the plan changes.

    Every measured league improves or holds; none regresses. The inner set is
    unbounded by design — bounding it would need an ORDER BY to be correct,
    which is the very pushdown this fence exists to prevent — and the 14-day
    window is the bound: the largest inner set across all 29 registered leagues
    is `tennis_atp` at 470 rows (measured, same slug).

    `literal_column("0")` rather than `.offset(0)`: a bind renders `OFFSET $1`,
    which fences just as well but makes the emitted statement differ from the
    one every number above was measured on.

    **The outer sort breaks kickoff ties by who finished LAST (#9060).** A
    college Saturday puts several games on one kickoff instant, and on
    `commence_time DESC` alone the eight-row cut picked among them arbitrarily:
    on 2026-09-27 Oregon @ USC (23:30Z, final 03:19Z) fell off the NCAAF page
    while LSU (final 03:06Z) and NC State (02:59Z), same kickoff, stayed on it.
    `completed_at DESC NULLS LAST` makes "most recent" mean the game that ended
    most recently among a tie, and `id` makes what is left deterministic. Both
    sit on the OUTER select, so the fence and its measured plan are untouched —
    the extra keys sort at most one league's 14-day set, which the plan already
    sorts.
    """
    inner = (
        select(Event)
        .join(Sport, Sport.id == Event.sport_id)
        .where(
            _rail_league_scope(sport_key, also_sport_keys),
            # #2263, as on the upcoming rail. Placed INSIDE the fence with the
            # other filters, which is where the fence's own measurement says the
            # filtering happens — it runs to completion before the sort either
            # way, so this adds a predicate to a scan that was already reading
            # these rows and does not change the plan shape the table above
            # measured. The largest inner set across all 29 leagues is 470 rows.
            #
            # It sits ABOVE `settled_rail_condition` rather than below it, and
            # that is deliberate: these are ANDed, so the order is semantically
            # free, but `scripts/evals/league_rails_fence_mutations.py` anchors
            # M1, M2 and M7 on `settled_rail_condition(...)` being the last line
            # before the fence's `)`. Splitting that pair drifts three needles at
            # once — three mutants that then score NOT-APPLIED and silently guard
            # nothing. Free ordering, so spend it on keeping the needles alive.
            not_a_proven_duplicate(),
            # 'closed' as well as 'completed' — #1204's lesson: a settled
            # doubleheader (and every source that closes rather than completes)
            # is orphaned from a recents rail that only looks for 'completed'.
            #
            # 🔴 AND `suspended` (live/056) AND a `scheduled` row past its own
            # kickoff (#3211) — the second and third states to fall between this
            # rail and the upcoming one and appear on this league's page
            # NOWHERE. Both arms now live in `utils.event_rails`, with this
            # rail's lookback passed in rather than assumed, because the pair is
            # only correct as a pair and it was written twice. A copy is how the
            # omission survived CERT-786's sweep of the feed and
            # `GET /api/events`, and then survived live/056's sweep of this file.
            #
            # 🔴 #3211 rows are NOT here — they are `unreported_games_query`
            # below, and the split is load-bearing rather than tidy. They are
            # stamped midnight of the current day, so on this rail's
            # `commence_time DESC LIMIT 8` they sort above every Final: all
            # eight slots, measured against production, with Sabalenka's result
            # pushed off the page. Widening this condition is the same
            # disappearance aimed at the other population.
            settled_rail_condition(now, lookback=timedelta(days=RESULTS_LOOKBACK_DAYS)),
        )
        .offset(literal_column("0"))
        .subquery()
    )
    fenced_event = aliased(Event, inner)
    return (
        select(fenced_event)
        # #5918, as on the upcoming rail — the fold's soccer pass cannot see an
        # unloaded `Event.sport`. Applied to the OUTER select over the aliased
        # entity, so the fence's own plan (the whole point of the subquery) is
        # untouched: `selectinload` is a second statement keyed on the ids this
        # one returns, never a change to this one.
        .options(selectinload(fenced_event.sport))
        .order_by(
            fenced_event.commence_time.desc(),
            fenced_event.completed_at.desc().nulls_last(),
            fenced_event.id.desc(),
        )
        .limit(RESULTS_LIMIT + 1)
    )


def unreported_games_query(
    sport_key: str, now: datetime, *, also_sport_keys: Sequence[str] = ()
):
    """The NO RESULT REPORTED rail, scoped to one league — #3211.

    Matches whose kickoff has passed while the row still says `scheduled`. They
    are on this page at all because of #3211 (171 US Open matches were on no
    rail whatsoever) and they are on a rail of their OWN because of the cap:
    `utils.event_rails.unreported_rail_condition` carries the measurement.

    Same shape as `recent_results_query` deliberately, down to the `OFFSET 0`
    fence, because it is the same shape of question — a status filter over one
    league inside a 14-day window, ordered by time and capped. The fence's
    measurement (LAT-P110) is a claim about that shape and about this table's
    indexes, so it transfers; what would NOT transfer is inheriting the sibling
    rail's *no-fence* decision, which was measured on an ORDER BY leading with a
    CASE and does not apply here.

    Its own cap constant rather than a share of `RESULTS_LIMIT`: two rails whose
    lengths are set by one number cannot be tuned independently, and the whole
    reason this rail exists is that one number over two populations starved one
    of them.
    """
    inner = (
        select(Event)
        .join(Sport, Sport.id == Event.sport_id)
        .where(
            _rail_league_scope(sport_key, also_sport_keys),
            # #2263 / #2878: THE rail the tennis ghosts actually live on, and the
            # one rail of this file's three that did not consume the proof.
            #
            # The omission is chronological, not a judgement: #2263 added the
            # predicate to the upcoming and results rails, and #3211 created THIS
            # rail afterwards to hold precisely the population #2263 was written
            # about — a `scheduled` row past its own kickoff. Measured on
            # production 2026-09-06, 99 of the 162 tennis twin ghosts are
            # `scheduled` and land here; the other 63 are `closed`/`suspended`
            # and land on the results rail, which already excluded them. So
            # tagging a ghost took its SECOND card off the page and left its
            # FIRST, and the sweep would have reported success having changed
            # nothing a user can see.
            not_a_proven_duplicate(),
            unreported_rail_condition(
                now, lookback=timedelta(days=RESULTS_LOOKBACK_DAYS)
            ),
        )
        .offset(literal_column("0"))
        .subquery()
    )
    fenced_event = aliased(Event, inner)
    return (
        select(fenced_event)
        # #5918 — same as the two rails above. This one matters even though its
        # own rows rarely twin: `_folded_results` folds upcoming + results +
        # unreported as ONE list, so a row here with an unloaded sport is a row
        # the soccer pass must skip, and a survivor it cannot elect.
        .options(selectinload(fenced_event.sport))
        .order_by(
            unreported_anchor_rank(fenced_event),
            fenced_event.commence_time.desc(),
        )
        .limit(UNREPORTED_LIMIT + 1)
    )


def unreported_anchor_rank(event=Event):
    """0 for a row a provider knows by id, 1 for a claim. #5602, league page.

    The unreported rail's cap decides which rows the twin fold ever sees, and
    `commence_time DESC` alone handed the cap to the claims. Production
    2026-09-30 09:4xZ, `/api/leagues/mma_mixed_martial_arts`: five bouts of the
    Sep 29 card are each two `suspended` rows, a Kalshi claim (no id, stamped
    ~3 h after the bout) and the Odds API row with its `external_id` and the
    bout's own slot. Newest-first, `LIMIT 7` admitted all five claims and only
    two anchored rows. The drain took the two claims whose markets had moved
    over; the other three (15319837 Escuza v Borando, 38, 39) printed "No
    result reported" while their anchored twins (15320966 — "Ian Escuza wins"
    — 65, 64) sat below the cap, so `_merge_combat_claim_bouts` (#7993), which
    folds exactly this pair, was handed one half of it.

    Same key and same fix as the feed's `suspended_anchor_rank` (#9760): the
    fold's own anchor test, `espn_id` OR `external_id`
    (`event_twin_fold._group_is_id_anchored`), leads the admission order, so a
    claim is admitted only after every anchored row in the window. It decides
    ADMISSION only — the route puts the rail back in kick-off order
    (`_kickoff_order`) before anything counts or caps, so a reader sees the
    same chronological rail with the right rows on it.

    On the OUTER select, like #9060's tie-breakers: the fence and its measured
    plan are untouched; the key sorts at most one league's 14-day set.
    """
    anchored = or_(event.espn_id.isnot(None), event.external_id.isnot(None))
    return case((anchored, 0), else_=1)


def _kickoff_order(rows: list) -> list:
    """The unreported rail back in `commence_time DESC` order. #5602.

    `unreported_anchor_rank` chose which rows were admitted; this restores the
    order the rail has always been read in. Stable, so rows sharing a kick-off
    keep the SQL's order. A row that cannot be compared leaves the list as the
    SQL returned it (gotcha #42 — the order is chrome, the rows are content).
    """
    try:
        return sorted(rows, key=lambda e: e.commence_time, reverse=True)
    except Exception:  # noqa: BLE001
        logger.exception("league page: unreported rail kick-off sort failed")
        return rows


# How many Finals may share one kickoff minute before we stop asking. MLB is the
# dense case that motivated this — 15 games a day, several at :10 past the hour —
# and eight per instant covers every league we serve with room over. It is a
# guard on a bounded query, not a product rule: a fixture whose Final is the
# ninth row at its own minute keeps its card and the reader sees the old defect,
# which is exactly the failure this query is allowed to have.
FINALS_PER_INSTANT_CEILING = 8


def finals_behind_the_results_cap_query(
    sport_key: str,
    now: datetime,
    instants: Sequence[datetime],
    *,
    also_sport_keys: Sequence[str] = (),
):
    """The Finals that share a kickoff with an unreported row but are off the page.

    #5802. `_folded_past_rails` can only fold a ghost against a survivor that is
    IN one of the three lists it is handed, and for an old ghost there is never
    one. Both past rails carry the same 14-day `RESULTS_LOOKBACK_DAYS`, so the
    fold's own argument — that twins share a kickoff to the minute and so "can
    never be separated by a rail's TIME bound" — is true and is not the bound
    that separates them. THE ROW CAP IS. Each rail is `ORDER BY commence_time
    DESC LIMIT n` over populations of wildly different density: measured on
    production 2026-09-14 17:5xZ, `GET /api/leagues/baseball_mlb` served eight
    Finals spanning about one day (MLB plays fifteen a day) and six unreported
    rows reaching back eight, to 2026-09-06. Every one of those six had a
    completed, ESPN-anchored twin holding the final score, and not one of those
    twins was inside the results rail's eight. So the ghost outlives its
    survivor in the payload, the fold sees one member of the pair, and the rail
    prints "No result reported" over a game we have the score for — six cards,
    eight days after the fact, for as long as the lookback holds them.

    This query is the missing half: the unreported rail's own kickoff instants,
    asked of the settled rail directly, unbounded by that rail's cap. At most
    `UNREPORTED_LIMIT + 1` instants go in, so it is one indexed IN over a handful
    of values — not a scan, and not a per-row query.

    The rows it returns are CONTEXT and are never served. They exist to answer
    one question about a row that IS being served: does this fixture already have
    a Final somewhere. So the league scope and the settled condition are the
    sibling rails' own, verbatim, and `not_a_proven_duplicate` is here for the
    same reason it is there — a row already tagged a duplicate is not the
    evidence we would suppress another row on.
    """
    return (
        select(Event)
        .join(Sport, Sport.id == Event.sport_id)
        .where(
            _rail_league_scope(sport_key, also_sport_keys),
            not_a_proven_duplicate(),
            settled_rail_condition(
                now, lookback=timedelta(days=RESULTS_LOOKBACK_DAYS)
            ),
            Event.commence_time.in_(list(instants)),
        )
        # `twin_fold_key`'s element 0 is `league_identity(loaded_sport_key(...))`
        # and a row whose `sport` never loaded keys as None — an unkeyable
        # context row silently suppresses nothing, which is the quiet failure
        # #5918 is about. Loaded here for the same reason all three rails load it.
        .options(selectinload(Event.sport))
        .limit(FINALS_PER_INSTANT_CEILING * (UNREPORTED_LIMIT + 1))
    )


# ── #7345: a Final a day away refutes a football card's "No result reported" ──
#
# The leagues whose same pairing never plays twice inside a few days, keyed by
# `league_identity` so `americanfootball_nfl_preseason` counts as the NFL (#2866).
# A football team plays once a week, and a rematch (a conference title game, a
# playoff) is weeks after the first meeting. MLB, the NBA, the NHL and soccer are
# deliberately absent: a baseball series plays the same pairing on consecutive
# days and a cup tie's second leg can be days after the first, so a clock bound
# there would put one game's Final on another game's card.
WEEKLY_FIXTURE_LEAGUES = frozenset({"football/nfl", "football/college-football"})

# How far apart the stored kickoffs of one football fixture may be. The specimens
# are 24h and 25h out: an Odds API listing stamped on the wrong day
# (`15300206` Texas Tech–Houston, stored 09-20 00:00Z against ESPN's Final at
# 09-19 00:00Z). Three days covers a day's error either side and time zones. It
# stays well under the six days between any two meetings of one pair.
WEEKLY_FIXTURE_FINAL_WINDOW = timedelta(hours=72)


def weekly_fixture_final_window(sport_key: str | None) -> timedelta | None:
    """The clock bound for #7345's refutation on this league page, or ``None``.

    ``None`` means the page is not a weekly league and nothing below runs, so the
    query is never issued and every other league's page is unchanged.
    """
    if league_identity(sport_key) in WEEKLY_FIXTURE_LEAGUES:
        return WEEKLY_FIXTURE_FINAL_WINDOW
    return None


def _is_id_less_and_scoreless(event) -> bool:
    """A row with nothing that says which game it is, or how it went.

    These are the only rows #7345 may take off the rail. A row with its own ESPN
    or StatPal id names a game, and if that game differs from the Final's, the
    two are different games whatever their clocks say. A row with a score is
    a result, and a result is never suppressed here.
    """
    return (
        not getattr(event, "espn_id", None)
        and not getattr(event, "statpal_fixture_id", None)
        and getattr(event, "home_score", None) is None
        and getattr(event, "away_score", None) is None
    )


def weekly_finals_near_unreported_query(
    sport_key: str,
    now: datetime,
    subjects: Sequence,
    window: timedelta,
    *,
    also_sport_keys: Sequence[str] = (),
):
    """ESPN-anchored Finals for the same pairing as an id-less unreported row, ±window.

    #7345. `finals_behind_the_results_cap_query` (#5802) asks for Finals at the
    unreported rows' exact kickoff instants, because the twin fold's key is
    exact-minute. An Odds API row stamped a day off its real kickoff is never
    at that instant, so its Final is never found and the card says
    "No result reported · Sep 19" for a game ESPN has as 28–26.

    It is a SEPARATE query, not a widened #5802 statement, for two reasons.
    First, the widening applies to football only, and every other league keeps
    the statement its plan was measured on. Second, a ±3-day window over a
    whole NCAAF slate is sixty-plus Finals per Saturday, which would overrun
    that query's per-instant ceiling. So this one is keyed on the subject's own
    two names as well as its clock, and returns at most a row or two per
    subject.

    Names are compared EXACTLY here, as a candidate filter only. The pair is
    re-checked in Python on the squashed `twin_fold_key` names. If two providers
    spell a school differently, the SQL misses the pair and the card keeps
    today's text. That is the safe direction for a query whose output removes a
    card.

    The Final must carry an ESPN id and both scores: the evidence arm #7594
    requires. A row that cannot say which game it is cannot refute another row.
    """
    pair_clauses = [
        and_(
            Event.home_team_name == s.home_team_name,
            Event.away_team_name == s.away_team_name,
            Event.commence_time.between(
                s.commence_time - window, s.commence_time + window
            ),
        )
        for s in subjects
    ]
    return (
        select(Event)
        .join(Sport, Sport.id == Event.sport_id)
        .where(
            _rail_league_scope(sport_key, also_sport_keys),
            not_a_proven_duplicate(),
            settled_rail_condition(
                now, lookback=timedelta(days=RESULTS_LOOKBACK_DAYS)
            ),
            Event.espn_id.isnot(None),
            Event.home_score.isnot(None),
            Event.away_score.isnot(None),
            or_(*pair_clauses),
        )
        # Loaded for `twin_fold_key`'s element 0, for #5802's reason: an
        # unloaded sport keys as `sport_id`, and the pair is then compared on a
        # different league element from the subject's.
        .options(selectinload(Event.sport))
        .limit(FINALS_PER_INSTANT_CEILING * (UNREPORTED_LIMIT + 1))
    )


def refuted_by_a_weekly_final(
    unreported: list, finals: Sequence, window: timedelta
) -> list:
    """The unreported rail without the football cards a nearby Final refutes. #7345.

    A card leaves the rail only when ALL of these hold:

    * it is id-less and scoreless (:func:`_is_id_less_and_scoreless`);
    * a Final carries an ESPN id and both scores;
    * the two share league, away side and home side under the squashed
      `twin_fold_key` names, in the same orientation;
    * their stored kickoffs are within ``window`` of each other.

    It suppresses and never folds. The subject has no score and no id, so there
    is nothing on it to carry to the Final's card. Its only claim is
    "nobody told us how this went", and the Final proves that claim false.

    The row itself is not touched. It stays in `events` for the matching lane
    (#2693, notice 14), which owns making it stop existing.

    Gotcha #42: this improves the page and is never a precondition for having
    one. If it raises, the rail is served unfiltered.
    """
    if not unreported or not finals:
        return unreported
    try:
        evidence: dict[tuple, list[datetime]] = {}
        for f in finals:
            if not getattr(f, "espn_id", None):
                continue
            if getattr(f, "home_score", None) is None or getattr(
                f, "away_score", None
            ) is None:
                continue
            key = _twin_key_or_none(f)
            if key is None:
                continue
            evidence.setdefault(key[:3], []).append(key[3])

        kept = []
        refuted = []
        for e in unreported:
            key = _twin_key_or_none(e) if _is_id_less_and_scoreless(e) else None
            if key is not None and any(
                abs(key[3] - when) <= window for when in evidence.get(key[:3], ())
            ):
                refuted.append(e.id)
                continue
            kept.append(e)
        if refuted:
            # `sport_key` is not interpolated, for the py/log-injection reason
            # written above `_folded_past_rails`. The ids name the league.
            logger.info(
                "league page weekly-final refutation: %d unreported row(s) "
                "suppressed (%s)",
                len(refuted),
                refuted[:20],
            )
        return kept
    except Exception:  # noqa: BLE001 — see the gotcha #42 note above
        logger.exception(
            "league page: weekly-final refutation failed; serving the rail unfiltered"
        )
        return unreported


def _event_probability(
    event: Event,
    *,
    source_inputs: list[tuple[str, float]] | None = None,
    source_method: list[str] | None = None,
) -> float | None:
    """The blended home win probability, or None when we never measured one.

    Calls the canonical blend — it does NOT roll its own mean over sources.
    Register E9 records a second blend algorithm living in
    `teams.py::_get_championship_path`; this is not a third.

    #1776: this used to read `win_probability_sources["aggregate"]["home"]`, and
    THAT KEY HAS NEVER EXISTED. The column's schema is
    `{source: {value, display_name, type, color}}` — there is no `aggregate`
    member, because the blend is COMPUTED (`compute_aggregate_probability`, the
    reader CLAUDE.md names for this JSONB) rather than stored. So the function
    returned None unconditionally, for every event, and every league rail rendered
    its fixtures with no number at all: measured 118 of 118 upcoming games across
    all 29 registered leagues, including a LIVE MLB game holding five sources.
    The docstring above was already right about the intent; only the read was wrong.

    `status` travels implicitly on the event, and that matters here: the same
    formatter serves the RECENT RESULTS rail, and the canonical blend deliberately
    drops Kalshi/Polymarket once a game is completed/closed (their prices go stale
    post-final). Re-deriving a status rule locally would be the second algorithm
    this docstring exists to refuse.

    The isinstance guard is KEPT from the pre-#1776 version rather than dropped as
    dead weight: `compute_aggregate_probability` does `wps.items()` on
    `win_probability_sources or {}`, so a truthy NON-dict in that JSONB column
    (a list, a bare string) raises AttributeError rather than returning None. This
    runs inside a per-item formatter, and a throw here does not blank one row — it
    empties the entire rail (gotcha #42). The upstream fragility is real and is
    reported on #1776; guarding at the call site is this queue's business, editing
    the shared blend every surface depends on is not.
    """
    if not isinstance(event.win_probability_sources, (dict, type(None))):
        return None
    probability, _ = compute_aggregate_probability_tiered(
        event, source_inputs=source_inputs, source_method=source_method
    )
    return probability


async def _attach_venue_settlement(
    db: AsyncSession, events: Sequence[Event], briefs: list[dict], now: datetime
) -> None:
    """Put the venue's own verdict on the rail cards that deny having one (#6739).

    Mutates the briefs in place and returns nothing: the keys are an ADDITION to
    the shared event card's contract (ruling 047 — extend the contract, never
    fork the card), placed under the names ``/api/events/{id}`` has served since
    #6381 so a second reader has nothing new to learn.

    🔴 THE BRIEFS ARE MATCHED TO THEIR ROWS BY ID, NEVER BY POSITION.
    ``_format_all`` drops a row it cannot format (gotcha #42), so the two lists
    are the same length only on a page where nothing went wrong — and the page
    where something went wrong is the one where a positional zip would put
    Schoolkate's result on Mikrut's card. There is no correct wrong answer here:
    a card that names the loser is worse than a card that names nobody.

    🔴 THE GATE IS THE DETAIL ROUTE'S GATE, ASKED OF THE BRIEF. A rail may not
    publish a sentence the event's own page would refuse to publish, so
    ``venue_settlement_is_askable`` reads the values THIS payload is about to
    carry — the ``served_event_status`` status, the scores as published — plus
    the one input a list brief does not carry, ``started_without_result``,
    computed from the same house predicate the detail route uses. A row
    holding a score of our own is refused by that gate and keeps it: our result
    outranks the venue's grade, and publishing both invites a page to choose.

    #7092 — THE BODY MOVED, THE DOOR DID NOT. ``/api/events`` draws the same
    card family (notice 35) and needs the identical answer, so the logic now
    lives in
    :func:`~app.utils.venue_settlement_reader.attach_venue_settlement` beside
    the query it issues, and both routes call that one function. This name,
    signature and behaviour are unchanged — it is the rail's door, and #6739's
    guards drive the rail through it.
    """
    from app.utils.venue_settlement_reader import attach_venue_settlement

    await attach_venue_settlement(db, events, briefs, now)


async def _attach_settled_prematch_odds(
    db: AsyncSession,
    events: Sequence[Event],
    briefs: list[dict],
    folded_card_map: dict,
    absorbed_ids: dict[int, list[int]],
) -> None:
    """Attach the settled pregame reading (with served ``*_rendered_percent``) to rail cards (#14198).

    Uses the shared :func:`attach_settled_prematch_odds` helper so finished and
    suspended cards on ``/api/leagues/{sport_key}`` serve the exact same ladder
    winner and rounded percentages as ``/api/events/{id}`` and ``/api/events``.
    """
    from app.utils.card_projected_pair import card_projection_read_timeout_ms
    from app.utils.settled_prematch_batch import attach_settled_prematch_odds

    await attach_settled_prematch_odds(
        db,
        list(events),
        briefs,
        folded_card_map,
        absorbed_ids=absorbed_ids,
        timeout_ms=card_projection_read_timeout_ms(None),
        surface="league page",
    )


async def _attach_card_projected_pairs(
    db: AsyncSession,
    events: Sequence[Event],
    briefs: list[dict],
    *,
    folded_sources_by_id: dict[int, dict] | None = None,
) -> None:
    """Add the detail page's sportsbook projected pair to the rail cards (#11295).

    Mutates ``briefs`` in place, matched to their rows BY ID (see
    `_attach_venue_settlement` for why never by position). Only a brief that
    already carries `current_odds` gains the keys; the calculation and the
    admission rules live in `app/utils/card_projected_pair.py`, shared with
    `/api/feed`.
    """
    from app.utils.card_projected_pair import (
        attach_card_projected_pair,
        card_projection_card,
        read_card_projected_pairs,
    )
    from app.utils.proven_duplicates import FoldedBlendView

    by_id = {int(e.id): e for e in events}
    cards: list[dict] = []
    for brief in briefs:
        event = by_id.get(brief.get("id"))
        if event is None or not isinstance(brief.get("current_odds"), dict):
            continue
        folded = (
            folded_sources_by_id.get(event.id)
            if folded_sources_by_id is not None
            else None
        )
        cards.append(
            card_projection_card(
                event,
                served_status=brief.get("status"),
                sport_key=brief.get("sport"),
                blend_view=(
                    FoldedBlendView(event, folded) if folded is not None else None
                ),
            )
        )
    if not cards:
        return
    pairs = await read_card_projected_pairs(db, cards)
    for brief in briefs:
        attach_card_projected_pair(brief.get("current_odds"), pairs.get(brief.get("id")))


def _withhold_sat_out_projections(
    events: Sequence[Event], briefs: list[dict], reads_by_id: dict
) -> None:
    """Clear the projected pair on a live card whose books sit out the blend (763: A)."""
    from app.utils.aggregation import sportsbooks_sitting_out_live_blend
    from app.utils.card_projected_pair import withhold_live_projected_score
    from app.utils.proven_duplicates import FoldedBlendView

    by_id = {int(e.id): e for e in events}
    for brief in briefs:
        event, read = by_id.get(brief.get("id")), reads_by_id.get(brief.get("id"))
        if (
            event is not None
            and read is not None
            and read.folded_sources is not None
            and sportsbooks_sitting_out_live_blend(
                FoldedBlendView(event, read.folded_sources), brief.get("status")
            )
        ):
            withhold_live_projected_score(brief.get("current_odds"))


async def _attach_pregame_projections(
    db: AsyncSession, events: Sequence[Event], briefs: list[dict]
) -> None:
    """Add the pregame projection to the results rail's finished cards (#11296).

    Matched BY ID and chosen by the status the brief prints, exactly as
    `_attach_card_projected_pairs` chooses the upcoming rail's current pair, so
    a card carries at most one of the two. The selection and its refusals live
    in `app/utils/pregame_projection.py`, shared with the event page, search and
    `/api/feed`.
    """
    from app.utils.pregame_projection import (
        attach_pregame_projection,
        read_pregame_projections,
    )

    by_id = {int(e.id): e for e in events}
    served = {
        brief["id"]: brief for brief in briefs if brief.get("id") in by_id
    }
    if not served:
        return
    answers = await read_pregame_projections(
        db,
        [by_id[event_id] for event_id in served],
        lambda e: served[int(e.id)].get("sport"),
        status_of=lambda e: served[int(e.id)].get("status"),
    )
    for event_id, brief in served.items():
        attach_pregame_projection(brief, answers.get(event_id))


def _order_upcoming_briefs(briefs: list[dict]) -> list[dict]:
    """Keep live cards in SQL `live_first_order`, sort non-live by served start (#13000)."""
    live = [g for g in briefs if g.get("status") == "live"]
    scheduled = [g for g in briefs if g.get("status") != "live"]

    def _start_ts(card: dict) -> float:
        raw = card.get("commence_time")
        if not isinstance(raw, str) or not raw:
            return float("inf")
        try:
            dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.timestamp()
        except ValueError:
            return float("inf")

    scheduled.sort(key=_start_ts)
    return live + scheduled


def _format_game_brief(
    event: Event,
    sport_key: str | None = None,
    team_lookup: dict | None = None,
    *,
    three_way_books: tuple[float, float] | None = None,
    unified_read: object | None = None,
) -> dict:
    """League-rail shape for one game — the SHARED event card's contract.

    Deliberately NOT the team page's `_format_event_brief`: that one takes a team
    and renders from that team's perspective ("we had them at 72%"). A league rail
    has no home side to speak from, so the probability is stated as the home team's
    and named as such rather than left ambiguous.

    ── UX-P074 (#1860), ruling 047 ──
    The rail now renders through the SAME event card as `/sports/[key]`, search and
    My Stuff, so this payload has to carry what that card draws: the league chip,
    both sides of the blend, team colours/logos, and the live clock. Ruling 047's
    scope clause is explicit that the answer to "the shared card needs a field this
    page does not send" is to EXTEND THE CONTRACT, not to fork the card — so these
    keys are added under the names `_format_event` already uses on every other
    surface, rather than under rail-local ones a second reader would have to learn.

    `sport_key` is passed in rather than read off `event.sport`: the rails' query
    joins Sport for the WHERE clause without eager-loading the relationship, and a
    lazy attribute access inside an async request is a MissingGreenlet, not a slow
    read. The route knows the key — it is the argument the whole payload is built
    for.

    `home_win_probability` is KEPT alongside the new `current_odds`. It is what the
    tier census reads (a game with no blend is a fixture, not an answer) and what
    the iOS decoder already types; dropping it to "clean up" would silently retier
    every league.
    """
    _now = datetime.now(timezone.utc)
    _served_status = served_event_status(event.status, event.commence_time, _now)
    # #13000 / #9634: a scheduled row held on StatPal's later-session start
    # (`upcoming_rail_condition` -> `statpal_later_session_rows`) must serve
    # StatPal's start here too, matching `/api/events/{id}` instead of printing
    # the stale venue stamp from an earlier day.
    _unified_chance = None
    if unified_read is not None:
        from app.utils.unified_game_read import resolve_unified_card_chance

        event = unified_read.blend_view
        _unified_chance = resolve_unified_card_chance(
            unified_read, sport_key=sport_key, served_status=_served_status
        )
        if three_way_books is None:
            three_way_books = unified_read.three_way_books

    _served_start = served_commence_time(
        _served_status,
        event.commence_time,
        getattr(event, "win_probability_sources", None),
        _now,
    )

    from app.utils.hero_probability import resolve_hero
    from app.utils.settled_hero import is_finished_status, settled_current_chance
    from app.utils.source_mark import headline_source_marks

    _is_finished = is_finished_status(_served_status)
    _finished_hero = None
    _finished_sc = None
    source_inputs: list[tuple[str, float]] = []
    source_method: list[str] = []
    home_prob = None
    away_prob = None
    if _unified_chance is not None:
        home_prob = _unified_chance.home_probability
    elif _is_finished:
        _finished_hero = resolve_hero(event)
        _finished_sc = settled_current_chance(_finished_hero, sport_key=sport_key)
        home_prob = _finished_sc.home_probability if _finished_sc.resolved else None
    else:
        home_prob = _event_probability(
            event, source_inputs=source_inputs, source_method=source_method
        )
        away_prob = round(1.0 - home_prob, 6) if home_prob is not None else None

    brief: dict = {
        "id": event.id,
        "external_id": getattr(event, "external_id", None),
        "sport": sport_key,
        "home_team": event.home_team_name,
        "away_team": event.away_team_name,
        "commence_time": _served_start.isoformat() if _served_start else None,
        # A FINAL card prefers this over commence_time for its date (gotcha #22
        # family): a Kalshi-sourced commence_time can be a close/resolution stamp.
        "completed_at": (
            event.completed_at.isoformat()
            if getattr(event, "completed_at", None)
            else None
        ),
        # Q438: through the lifecycle invariant, not raw. This is the SHARED
        # event card's status, so a raw read here puts a LIVE badge on every
        # surface that draws the card. Measured on production 2026-08-29:
        # `/api/leagues/americanfootball_nfl` served 15292756 (Colts vs Lions,
        # kickoff 17:00Z) and 15292757 (Titans vs Bears, 22:00Z) as `"live"`
        # hours before either kicked off, while `/api/events` — which already
        # routed through this helper — served the same two rows as `scheduled`.
        # One row, two answers, and the one the league page drew was the wrong
        # one. Admin/debug surfaces deliberately keep the raw value.
        "status": _served_status,
        "home_score": event.home_score,
        "away_score": event.away_score,
        **score_source_unavailable_fields(
            event, sport_key=sport_key, status=_served_status
        ),
        "home_win_probability": home_prob,
    }

    # THE ONE BLEND (or the resolved result on finished games, #13172 Option B).
    # `home_probability` here is the same number `home_win_probability` carries
    # because the shared card reads `current_odds` and the census reads the flat
    # key, and the two must never be able to differ.
    if _unified_chance is not None:
        _draw_priced = sport_prices_a_draw(sport_key)
        if _unified_chance.home_probability is not None:
            _co_u: dict = {
                "home_probability": _unified_chance.home_probability,
                "away_probability": _unified_chance.away_probability,
                "home_rendered_percent": _unified_chance.home_rendered_percent,
                "away_rendered_percent": _unified_chance.away_rendered_percent,
                "bookmaker_count": _unified_chance.bookmaker_count,
            }
            if _draw_priced:
                _co_u["draw_probability"] = _unified_chance.draw_probability
                _co_u["draw_rendered_percent"] = _unified_chance.draw_rendered_percent
            brief["current_odds"] = _co_u
        elif _unified_chance.bookmaker_count > 0:
            brief["current_odds"] = {
                "home_probability": None,
                "away_probability": None,
                "draw_probability": None,
                "home_rendered_percent": None,
                "away_rendered_percent": None,
                "draw_rendered_percent": None,
                "bookmaker_count": _unified_chance.bookmaker_count,
            }
        brief["source_mark"] = _unified_chance.source_mark
        brief["away_source_mark"] = _unified_chance.away_source_mark
    elif _is_finished:
        _draw_priced = sport_prices_a_draw(sport_key)
        if _finished_sc is not None and _finished_sc.resolved:
            _co: dict = {
                "home_probability": _finished_sc.home_probability,
                "away_probability": _finished_sc.away_probability,
                "home_rendered_percent": _finished_sc.home_rendered_percent,
                "away_rendered_percent": _finished_sc.away_rendered_percent,
            }
            if _draw_priced:
                _co["draw_probability"] = _finished_sc.draw_probability
                _co["draw_rendered_percent"] = _finished_sc.draw_rendered_percent
            brief["current_odds"] = _co
        brief["source_mark"], brief["away_source_mark"] = headline_source_marks(
            event, _finished_hero, []
        )
    elif home_prob is not None:
        from app.utils.draw_priced_winner import (
            rendered_three_way_percents,
            resolve_three_way_probabilities,
        )

        _draw_priced = sport_prices_a_draw(sport_key)
        _brief_3 = None
        if _draw_priced and _served_status in ("live", "scheduled"):
            if _served_status == "live":
                _bh, _ba = three_way_books if three_way_books is not None else (None, None)
            else:
                _oh = getattr(event, "opening_home_probability", None)
                _oa = getattr(event, "opening_away_probability", None)
                _bh = float(_oh) if _oh is not None else None
                _ba = float(_oa) if _oa is not None else None
            _brief_3 = resolve_three_way_probabilities(
                home_prob,
                books_home=_bh,
                books_away=_ba,
                sport_key=sport_key,
            )
        if _brief_3 is not None:
            _h3, _a3, _d3 = _brief_3
            _hp, _dp, _ap = rendered_three_way_percents(_h3, _d3, _a3)
            brief["home_win_probability"] = _h3
            brief["current_odds"] = {
                "home_probability": _h3,
                "away_probability": _a3,
                "draw_probability": _d3,
                "home_rendered_percent": _hp,
                "away_rendered_percent": _ap,
                "draw_rendered_percent": _dp,
            }
            brief["source_mark"], brief["away_source_mark"] = blended_source_marks(
                event,
                source_inputs,
                method=source_method[0] if source_method else None,
                away_available=True,
                three_way_probs=_brief_3,
                books_three_way=three_way_books,
            )
        elif _draw_priced:
            # #13131: a draw-priced list card must show all three numbers or
            # none — never two-way 1 - home with no draw, and never one orphan
            # home chance.
            from app.utils.source_mark import no_source_mark

            brief["home_win_probability"] = None
            brief["source_mark"] = no_source_mark("no_probability")
            brief["away_source_mark"] = no_source_mark("no_probability")
        else:
            brief["current_odds"] = {
                "home_probability": home_prob,
                "away_probability": away_prob,
            }
            brief["source_mark"], brief["away_source_mark"] = blended_source_marks(
                event,
                source_inputs,
                method=source_method[0] if source_method else None,
                away_available=True,
            )

    # Opening line — the card's live footer says "Opened 62/38" from this, and a
    # settled card falls back to it. Both columns are on the row already.
    opening_home = getattr(event, "opening_home_probability", None)
    if opening_home is not None:
        opening_away = getattr(event, "opening_away_probability", None)
        brief["opening_odds"] = {
            "home_probability": float(opening_home),
            "away_probability": (
                float(opening_away)
                if opening_away is not None
                else round(1.0 - float(opening_home), 6)
            ),
        }

    # `is not None`: a lookup whose keys were all dropped is falsy and still
    # carries the per-league map (#7262).
    if team_lookup is not None:
        # THROUGH THE RAIL'S OWN SPORT (#7262). This is the route that reported
        # the defect: on 2026-09-19 `/api/leagues/americanfootball_ncaaf` drew
        # Syracuse Orange from its `lacrosse_ncaa` row ("13-6", above three
        # football games, in week 4) and North Texas from its women's basketball
        # row ("19-13"). `sport_key` is the argument this whole payload is built
        # for, so the rail always knows which league it is rendering.
        home_team = _team_for_event(
            team_lookup,
            event.home_team_name,
            sport_key,
            team_id=getattr(event, "home_team_id", None),
        )
        away_team = _team_for_event(
            team_lookup,
            event.away_team_name,
            sport_key,
            team_id=getattr(event, "away_team_id", None),
        )
        if home_team and (home_team.primary_color or home_team.logo_url_small):
            brief["home_team_data"] = _format_team_data(home_team)
        if away_team and (away_team.primary_color or away_team.logo_url_small):
            brief["away_team_data"] = _format_team_data(away_team)

    # Live clock, normalised by the SAME helper the event route uses — the card
    # prints this string verbatim, and #1710's lesson was that an un-normalised
    # period field puts a pre-game sentence where "Q3" belongs.
    espn: dict = {}
    try:
        display_period, display_clock = normalize_live_game_state(
            sport_key,
            getattr(event, "period", None),
            getattr(event, "game_clock", None),
            status=getattr(event, "status", None),
        )
        if display_period:
            espn["period"] = display_period
        if display_clock:
            espn["game_clock"] = display_clock
        if getattr(event, "broadcast_info", None):
            espn["broadcast"] = event.broadcast_info
    except Exception:  # pragma: no cover - defensive, a rail must not die on chrome
        logger.exception("league page: espn chrome failed for event %s", event.id)
    if espn:
        brief["espn"] = espn

    return brief


def _assign_section(market: FuturesMarket, sport_key: str = "") -> str:
    """Assign a market to a display section.

    Uses sport-aware keyword matching to classify into one of six sections:
    series, matches, awards, props, season_stats, more_markets.

    Individual match/fight sports (tennis, MMA, boxing, esports) use "matches"
    instead of "series" for head-to-head markets.
    """
    name_lower = (market.name or "").lower()
    cat = (market.category or "").lower()
    tier = market.market_tier

    # Determine sport category for match vs series classification
    sport_cat = sport_key.split("_")[0] if sport_key else ""
    is_individual_sport = sport_cat in _INDIVIDUAL_MATCH_SPORTS

    # Championship / conference / division (tier 1-2, 4) — already on grid
    if tier in (1, 2):
        return "championship"
    if tier == 4:
        return "championship"

    # --- Series / Matches ---
    # "vs" in a tier-5 market is a matchup — "series" for team sports, "matches"
    # for individual sports (tennis, MMA, boxing, esports).
    matchup_section = "matches" if is_individual_sport else "series"

    if any(kw in name_lower for kw in _SERIES_KEYWORDS):
        # Exception: "World Series Winner" is a championship, not a series
        if "world series winner" in name_lower:
            return "championship"
        return matchup_section
    if " vs " in name_lower or " vs. " in name_lower:
        # Tier-5 matchup
        if tier == 5:
            return matchup_section

    # For individual match sports, game_prop category markets are matches too
    if is_individual_sport and cat == "game_prop":
        return "matches"

    # --- Awards ---
    # Tier 3 = award by definition. Also match known award name fragments.
    if tier == 3 or cat in ("award", "mvp"):
        return "awards"
    if any(kw in name_lower for kw in _AWARD_KEYWORDS):
        return "awards"

    # --- Season stats (player-level) ---
    # Check before props because "leader" could overlap with "win total" props.
    if cat == "season_stat" or any(kw in name_lower for kw in _SEASON_STAT_KEYWORDS):
        return "season_stats"

    # --- Props (team/season-level) ---
    if any(kw in name_lower for kw in _PROPS_KEYWORDS):
        return "props"

    return "more_markets"


def league_cache_keys(sport_key: str) -> ConceptCacheKeys:
    """Every Redis key one league owns. Shared by the route and the refresh task so
    the two can never disagree about where the mirror lives."""
    return cache_keys(sport_key, prefix=LEAGUE_CACHE_PREFIX)


def _redis_or_none():
    """The bounded shared client, or None. Never raises (gotcha #39)."""
    try:
        from app.tasks.redis_state import get_redis_client

        return get_redis_client()
    except Exception:
        return None


def _read_league_slot(rc, key: str) -> dict | None:
    """Read one league cache slot, or None.

    Pre-#12824 game rails could store the opening as current odds without a
    source tag. Require a pricing policy stamp before serving any cached games,
    including the outage fallback. Futures-only mirrors need no game price stamp.
    """
    if rc is None:
        return None
    try:
        raw = rc.get(key)
    except Exception:
        logger.warning("league cache: read failed for %s", key)
        return None
    if not raw:
        return None
    try:
        payload = json.loads(raw.decode() if isinstance(raw, bytes) else raw)
    except Exception:
        logger.warning("league cache: refusing undecodable payload for %s", key)
        return None
    if not isinstance(payload, dict):
        return None
    game_price_policy = payload.pop("_game_price_policy", None)
    if has_games(payload) and game_price_policy != _GAME_PRICE_POLICY:
        return None
    return payload


def _write_league_payload(rc, keys: ConceptCacheKeys, payload: dict) -> None:
    """Write both slots. Never raises."""
    if rc is None:
        return
    try:
        if has_games(payload):
            payload = {**payload, "_game_price_policy": _GAME_PRICE_POLICY}
        encoded = json.dumps(payload, default=str)
        rc.setex(keys.primary, LEAGUE_PRIMARY_TTL, encoded)
        rc.setex(keys.stale, LEAGUE_STALE_TTL, encoded)
    except Exception:
        logger.warning("league cache: write failed for %s", keys.primary)


def _schedule_league_refresh(rc, keys: ConceptCacheKeys, sport_key: str) -> None:
    """Kick exactly one background rebuild for `sport_key` and return immediately.

    #1767. This is the half that was missing, and its absence was not a slow cache
    — it was a 24-hour one. The stale branch returned the mirror and scheduled
    NOTHING, and the build path is reached only when BOTH slots miss, so a league
    rebuilt once per `LEAGUE_STALE_TTL` and served a stale copy for the other
    23h55m: ~99.6% of loads, measured in production an hour after the UX-P062
    deploy with every sampled league still pinned on a pre-deploy payload.

    Single-flight: a burst of readers arriving behind one TTL expiry produces one
    rebuild, not one per reader. The owner token travels WITH the dispatch because
    this request acquires the lock and the worker releases it (#1678 finding 1) —
    a producer that cannot name the token does not get to release.

    Best-effort throughout: the caller has already decided to serve the mirror, and
    nothing here may turn a served page into an error. If the dispatch itself fails
    the lock is released, so a dead broker costs the next reader a retry rather
    than wedging the key for `REFRESH_LOCK_TTL`.

    The guard wraps the ACQUIRE as well as the dispatch, so "never errors the
    page" is a property of this function rather than one inherited from
    `acquire_refresh_lock`'s internal hardening. A guarantee that holds only
    because a callee currently swallows its own exceptions is one refactor away
    from being false, and the caller has already committed to a 200 by the time it
    gets here.
    """
    token = None
    try:
        token = acquire_refresh_lock(rc, keys)
        if not token:
            return

        from app.tasks import celery_app

        celery_app.send_task(
            "app.tasks.refresh_league", args=[sport_key, token], queue="background"
        )
    except Exception:
        logger.warning("league: refresh dispatch failed for %s", sport_key, exc_info=True)
        if token:
            release_refresh_lock(rc, keys, token)


# #3245: the payload keys that carry games, in ONE place.
#
# Two decisions ask "does this league have anything on it": the mirror-write
# guard (`is_empty_league`) and the envelope's `availability`. #3211 added a
# third rail and only `availability` learned about it, so a league whose only
# content was unreported matches was judged EMPTY by the guard, never written
# to the primary slot, and served off the 24h mirror forever.
#
# Restating the rail list a third time would set the fourth rail up to repeat
# this exactly. Both decisions now derive from this tuple, and `availability`
# is computed by calling `is_empty_league` on the very payload it ships in —
# the two cannot disagree, whatever gets added next.
GAMES_RAIL_KEYS: tuple[str, ...] = (
    "upcoming_games",
    "recent_results",
    "unreported_games",
)


def is_empty_league(payload: dict) -> bool:
    """A league with no sections and no games on ANY rail has nothing on it."""
    return not (
        payload.get("sections")
        or any(payload.get(rail) for rail in GAMES_RAIL_KEYS)
    )


def has_games(payload: dict) -> bool:
    """Does this payload describe any GAMES?

    The age policy applies to games and only to games (#3389). A futures board is
    a standing answer and a 24-hour-old copy of it is very nearly right; a match
    has a clock, a score and a status that move under the snapshot. Derived from
    `GAMES_RAIL_KEYS` for the reason that tuple exists — the fourth rail must not
    have to teach a third call site about itself.
    """
    return any(payload.get(rail) for rail in GAMES_RAIL_KEYS)


def payload_age_seconds(payload: dict, now: datetime) -> float | None:
    """How long ago this payload was BUILT, or None if it cannot say.

    None is returned for a payload with no `built_at` and for one whose stamp
    does not parse. Both callers treat None as *too old* rather than as young
    (#3389): every mirror written before this stamp shipped is unstamped, and
    reading "no stamp" as "fresh" would pin those payloads in place for their
    full 24 hours — the exact failure being fixed, preserved by its own fix. Fail
    closed and the first reader after the deploy rebuilds.

    A stamp from the FUTURE (clock skew between web dynos) reads as age 0, not as
    a negative age: it is a reason to distrust the clock, never a licence to serve
    a payload for longer than the bound.
    """
    stamp = payload.get("built_at")
    if not isinstance(stamp, str):
        return None
    try:
        built = datetime.fromisoformat(stamp)
    except ValueError:
        return None
    if built.tzinfo is None:
        built = built.replace(tzinfo=timezone.utc)
    return max(0.0, (now - built).total_seconds())


def mirror_is_too_old(payload: dict, now: datetime) -> bool:
    """May this mirror still be served, or must the reader wait for a build?

    Keyed on the payload having GAMES, never on it having LIVE games. A mirror
    built before tonight's kickoffs has no live rows in it at all and is exactly
    the copy that prints "scheduled" over a match already in its second half —
    the symptom this queue was opened on. Its own contents cannot be the test of
    whether it is out of date.
    """
    if not has_games(payload):
        return False
    age = payload_age_seconds(payload, now)
    return age is None or age > LEAGUE_GAMES_MIRROR_MAX_AGE


#: What a fresh reading may take AWAY as well as change: a game that has lost its
#: price or its clock must not keep the stored one. Every other stored key (crests,
#: projected pair, opening line) stays when the fresh row does not carry it.
_IN_PLAY_KEYS = (
    "current_odds",
    "source_mark",
    "away_source_mark",
    "espn",
    "score_source_unavailable",
)


def rows_in_play(payload: dict, now: datetime) -> list[dict]:
    """The stored rows that are live, or were due to start since the page was built.

    The second half matters as much as the first: a page built before tonight's
    kickoffs holds no live row at all (`mirror_is_too_old` makes the same point).
    """
    rows = []
    for row in payload.get("upcoming_games") or ():
        if not isinstance(row, dict) or not isinstance(row.get("id"), int):
            continue
        if row.get("status") == "live":
            rows.append(row)
        elif row.get("status") == "scheduled":
            try:
                start = datetime.fromisoformat(row.get("commence_time") or "")
            except (TypeError, ValueError):
                continue
            if start.tzinfo is None:
                start = start.replace(tzinfo=timezone.utc)
            if start <= now:
                rows.append(row)
    return rows


async def _read_rows_in_play(sport_key: str, ids: list[int], db: AsyncSession) -> dict:
    """``{event id: row}`` for these games now, by the same reader the build uses.

    The same reader is the point: a second formula here would be a second answer
    to "what chance does this game have", which is what #13893 is about.
    """
    from app.utils.unified_game_read import load_unified_game_reads

    events = list(
        (
            await db.execute(
                select(Event).options(selectinload(Event.sport)).where(Event.id.in_(ids))
            )
        ).scalars().all()
    )
    reads = await load_unified_game_reads(
        db,
        events,
        sport_key=sport_key,
        collapse_in_page=False,
        include_same_league_external=True,
        include_odds=True,
        fold_card_fn=_tag_folded_rows,
        fault_tolerant_external=True,
        fault_tolerant_odds=True,
    )
    fresh: dict[int, dict] = {}
    for event in events:
        try:
            read = reads.by_id.get(int(event.id))
            fresh[int(event.id)] = _format_game_brief(
                event,
                sport_key,
                None,  # the stored row keeps its crests
                three_way_books=read.three_way_books if read is not None else None,
                unified_read=read,
            )
        except Exception:  # noqa: BLE001 - gotcha #42: one bad row costs only itself
            logger.exception("league page: in-play row %s kept its stored copy", event.id)
    _withhold_sat_out_projections(events, list(fresh.values()), reads.by_id)
    return fresh


def _lay_over(stored: dict, fresh: dict) -> dict:
    """One stored row with the fresh reading on top."""
    from app.utils.card_projected_pair import CARD_PROJECTION_KEYS

    row = {k: v for k, v in stored.items() if k not in _IN_PLAY_KEYS}
    row.update(fresh)
    was, odds = stored.get("current_odds"), row.get("current_odds")
    # The build adds the projected pair to `current_odds` (#11295) and this read does
    # not, so it carries over, unless the fresh row has just withheld it.
    if isinstance(was, dict) and isinstance(odds, dict) and "projected_home_score" not in odds:
        row["current_odds"] = {
            **{k: was[k] for k in CARD_PROJECTION_KEYS if k in was}, **odds
        }
    return row


async def with_rows_in_play(
    payload: dict, sport_key: str, db: AsyncSession, rc, keys: ConceptCacheKeys, now: datetime
) -> dict:
    """The stored page with its games in play as they are now (#13893).

    Never raises and never empties anything: a read that fails, or runs past
    `LEAGUE_IN_PLAY_READ_BUDGET_S`, serves the stored page as it is.
    """
    due = rows_in_play(payload, now)
    age = payload_age_seconds(payload, now)
    if not due or (age is not None and age < LEAGUE_IN_PLAY_ROWS_TTL):
        return payload
    ids = [row["id"] for row in due]
    slot = f"{keys.primary}:in-play"
    try:
        held = None
        raw = rc.get(slot)
        if raw:
            held = json.loads(raw.decode() if isinstance(raw, bytes) else raw)
        if not isinstance(held, dict) or not set(map(str, ids)) <= set(held.get("rows") or ()):
            fresh = await asyncio.wait_for(
                _read_rows_in_play(sport_key, ids, db), timeout=LEAGUE_IN_PLAY_READ_BUDGET_S
            )
            held = {
                "read_at": now.isoformat(),
                "rows": {str(i): fresh.get(i) for i in ids},
            }
            encoded = json.dumps(held, default=str)
            rc.setex(slot, LEAGUE_IN_PLAY_ROWS_TTL, encoded)
            held = json.loads(encoded)
        rows = held["rows"]
        return {
            **payload,
            "in_play_read_at": held["read_at"],
            "upcoming_games": [
                _lay_over(row, rows[str(row.get("id"))])
                if isinstance(row, dict) and rows.get(str(row.get("id")))
                else row
                for row in payload["upcoming_games"]
            ],
        }
    except Exception:  # noqa: BLE001 - see the docstring
        logger.exception("league page: in-play read failed; serving the stored page")
        return payload


async def build_and_cache_league(sport_key: str, db: AsyncSession, rc=None) -> dict:
    """Build one league, write both slots, return the payload.

    One implementation for the route's cold path and the background refresh, so the
    two cannot drift in what they store.

    **A degraded build is never mirrored.** `build_league` returns the `degraded`
    envelope when its market query times out, and caching that would pin an outage
    into the 24h mirror — the one payload that must never outlive its cause.

    **An empty build never overwrites a NON-EMPTY mirror**, the ordering
    `build_and_cache_hub` established: writing first would clobber the good
    snapshot with the blank page and then "rescue" by reading back the blank we
    just stored.

    This diverges from the hub's version in one deliberate way: the hub skips the
    write whenever *any* stale entry exists, and this skips only when the existing
    mirror still has content. An empty league whose mirror is also empty is the
    ordinary steady state for the 7 registered leagues that genuinely have nothing
    (`wncaab`, `cfl`, `ufl`, …), and skipping there would leave the primary slot
    permanently unset — so every request would fall to the stale branch and
    schedule another refresh, forever. Refusing to overwrite nothing with nothing
    protects no data and costs a rebuild per lock window.
    """
    payload = await build_league(sport_key, db)
    keys = league_cache_keys(sport_key)

    if payload.get("availability") == AVAILABILITY_DEGRADED:
        return payload

    if is_empty_league(payload):
        mirror = _read_league_slot(rc, keys.stale)
        if mirror is not None and not is_empty_league(mirror):
            return payload

    _write_league_payload(rc, keys, payload)
    return payload


@router.get("/{sport_key}")
async def get_league_futures(
    sport_key: str = Path(..., description="Sport key (e.g., basketball_nba, icehockey_nhl)"),
    db: AsyncSession = Depends(get_db),
):
    """Get all open futures markets for a league, grouped by section."""
    rc = _redis_or_none()
    keys = league_cache_keys(sport_key)
    now = datetime.now(timezone.utc)

    cached = _read_league_slot(rc, keys.primary)
    if cached is not None:
        # #3389: revalidate BEFORE the slot expires, not after. #1767 put the
        # rebuild behind the expiry, and the rebuild is delivered over the
        # `background` queue — 167s, measured, against a 300s TTL — so every
        # cycle ended in a stale window a third as long as the fresh one. The
        # dispatch is single-flight and idempotent, so an early one costs the
        # same single rebuild it always did, just soon enough to land in time.
        age = payload_age_seconds(cached, now)
        if has_games(cached) and (age is None or age >= LEAGUE_EARLY_REVALIDATE_AFTER):
            _schedule_league_refresh(rc, keys, sport_key)
        return await with_rows_in_play(cached, sport_key, db, rc, keys, now)

    stale = _read_league_slot(rc, keys.stale)
    if stale is not None and not mirror_is_too_old(stale, now):
        # UX-P062 (#1743), register E6: this served a 24h-old snapshot with no
        # declaration at all, so a substituted answer was indistinguishable from
        # a current one — ruling 025 clause 4, the named violation. The payload
        # was cached with `availability: fresh`; it is not fresh now.
        #
        # #1767: and the declaration is what made the REAL defect visible — the
        # mirror was being served almost always, because nothing ever rebuilt it.
        # Serve it (a fast answer beats a correct wait) and revalidate behind it.
        #
        # #3389: "a fast answer beats a correct wait" is true of a futures board
        # and false of a match in progress, and `mirror_is_too_old` is where the
        # two part company. Declaring the age as well as the substitution is the
        # rest of ruling 025 clause 4 — "stale" alone does not distinguish the
        # forty-second-old copy from the two-hour-old one, and on the night this
        # was found only the second was a lie.
        _schedule_league_refresh(rc, keys, sport_key)
        stale["availability"] = AVAILABILITY_STALE
        stale["stale_age_seconds"] = payload_age_seconds(stale, now)
        return await with_rows_in_play(stale, sport_key, db, rc, keys, now)

    built = await build_and_cache_league(sport_key, db, rc)

    # #3389. The age bound must cost the mirror's ORIGINAL job, which is outages.
    # A build that could not read the database returns the `degraded` envelope —
    # no games, no sections, `tier: None` — and preferring that to a ten-minute-old
    # page would be a worse answer than the one the bound was added to prevent.
    # The bound decides which of two REAL answers is better; it does not license
    # replacing an answer with an admission of failure. The mirror is still
    # declared stale, and now declares its age too, so nothing here is passed off
    # as current.
    if built.get("availability") == AVAILABILITY_DEGRADED and stale is not None:
        stale["availability"] = AVAILABILITY_STALE
        stale["stale_age_seconds"] = payload_age_seconds(stale, now)
        return stale

    return built


def _sport_category_for(sport_key: str) -> str:
    """`basketball_nba` → the `llm_sport_category` value ("basketball")."""
    sport_category = sport_key.split("_")[0]
    # Map common prefixes to their llm_sport_category values
    _SPORT_KEY_TO_LLM_CATEGORY: dict[str, str] = {
        "americanfootball": "football",
        "icehockey": "hockey",
        "motorsport": "motorsports",
    }
    return _SPORT_KEY_TO_LLM_CATEGORY.get(sport_category, sport_category)


def _league_scope_filters(
    sport_key: str,
    now: datetime,
    *,
    also_sport_keys: Sequence[str] = (),
) -> list:
    """Everything that scopes a market to THIS league, and nothing else.

    UX-P180 (#2167). Extracted so `build_league` and the hub's linked-matches rail
    (`build_linked_matches`) cannot drift about what "a tennis_atp market" means.

    Deliberately EXCLUDES the `event_id` predicate. That predicate is the one
    thing the two callers legitimately disagree about — a futures list wants the
    markets NOT tied to a game, a matches rail wants precisely the ones that ARE —
    and it was that single line, applied to both through one shared code path,
    that made `/hub/tennis` head a rail "MATCHES · 56" over zero matches. Keeping
    it out of the shared helper is what stops the next caller inheriting it by
    accident.

    ── UX-P182 (#3447): `also_sport_keys`, for a hub that spans two tours ──

    A LEAGUE is one tour; a HUB is a sport. `/hub/tennis` is the site's only
    tennis surface and it was declared `sport_key="tennis_atp"`, so the league OR
    below resolved to `KXATP%` + `%ATP%`/`%US Open%Men%`/… and the women's draw
    could not enter: measured on production 2026-09-06, the rail carried 126 cards
    — 80 of them men's Challenger matches — and zero `KXWTA*` rows, while the
    page's own starred MARQUEE card was the Women's US Open Winner.

    The extra keys widen the LEAGUE clause only. Everything else — status, the
    resolution-date floor, `llm_sport_category`, the `% at %` exclusion — is
    unchanged and still applies to every row, so this can add rows from a sibling
    tour and can never add a row the primary scope would have rejected for any
    other reason. Callers that pass nothing get byte-identical filters.

    Raises `ValueError` when an extra key belongs to a different sport category:
    `llm_sport_category` is a single-valued equality above, so a mismatched key
    would widen the OR while the AND above still rejected every row it added —
    a filter that reads wider and returns nothing. Loud beats silent (D55).
    """
    scope_keys = [sport_key, *also_sport_keys]
    primary_category = _sport_category_for(sport_key)
    mismatched = {
        k: _sport_category_for(k)
        for k in also_sport_keys
        if _sport_category_for(k) != primary_category
    }
    if mismatched:
        raise ValueError(
            f"also_sport_keys must share {sport_key}'s sport category "
            f"{primary_category!r}; got {mismatched!r}"
        )

    filters = [
        FuturesMarket.status == "open",
        or_(
            FuturesMarket.resolution_date.is_(None),
            FuturesMarket.resolution_date >= now,
        ),
        FuturesMarket.llm_sport_category == primary_category,
    ]

    if sport_key in _CATEGORY_WIDE_FUTURES_ONLY:
        # Whole category (already scoped by llm_sport_category above) — no per-game
        # league split. Drop head-to-head matchups; for esports these are the
        # thousands of per-map "Team A vs Team B" rows that would bury the real
        # tournament futures.
        filters.append(~FuturesMarket.name.ilike("% vs %"))
        filters.append(~FuturesMarket.name.ilike("% vs. %"))
    else:
        # League-level filtering: use ticker prefix (Kalshi) + name patterns
        league_conditions = []
        for key in scope_keys:
            for prefix in LEAGUE_TICKER_PREFIXES.get(key, []):
                league_conditions.append(FuturesMarket.external_id.ilike(f"{prefix}%"))

            # The NAME arm, qualified by this key's own anti-patterns
            # (`LEAGUE_NAME_ANTI_PATTERNS` — ILIKE has no word boundary). Scoped
            # PER KEY, never to the whole OR: `/hub/tennis` passes `tennis_atp`
            # plus `tennis_wta`, and a global "not women's" would empty the very
            # rail #3447 built. Each tour excludes what is not its own; a hub that
            # asks for both gets both back through the sibling's branch.
            name_conditions = [
                FuturesMarket.name.ilike(pattern)
                for pattern in LEAGUE_NAME_PATTERNS.get(key, [])
            ]
            if name_conditions:
                anti = LEAGUE_NAME_ANTI_PATTERNS.get(key, [])
                if anti:
                    league_conditions.append(
                        and_(
                            or_(*name_conditions),
                            *[~FuturesMarket.name.ilike(p) for p in anti],
                        )
                    )
                else:
                    league_conditions.extend(name_conditions)

            # Also match llm_league if set
            league_short = key.split("_", 1)[1] if "_" in key else key
            league_conditions.append(FuturesMarket.llm_league.ilike(league_short))

        if league_conditions:
            filters.append(or_(*league_conditions))

    # Exclude game-level matchup markets (vs patterns)
    filters.append(~FuturesMarket.name.ilike("% at %"))
    return filters


def _sorted_outcomes(market: FuturesMarket) -> list:
    """A market's outcomes, most probable first."""
    return sorted(
        market.outcomes,
        key=lambda o: float(o.current_probability) if o.current_probability else 0,
        reverse=True,
    )


def _effectively_resolved(sorted_outcomes: list) -> bool:
    """Has this market already answered itself? (leader ≥97% having opened ≥85%,
    or every outcome pinned below 3% / above 97%.)"""
    if not sorted_outcomes:
        return False
    leader = sorted_outcomes[0]
    leader_prob = float(leader.current_probability) if leader.current_probability else 0
    if leader_prob >= 0.97:
        leader_opening = (
            float(leader.opening_probability) if leader.opening_probability else None
        )
        if leader_opening is not None and leader_opening >= 0.85:
            return True
    # All-settled filter: skip if every outcome is <3% or >97% (post-season resolved)
    probs = [
        float(o.current_probability)
        for o in sorted_outcomes
        if o.current_probability is not None
    ]
    return len(probs) >= 2 and all(p < 0.03 or p > 0.97 for p in probs)


def _drawable_sections(sections: dict, *, now: datetime) -> tuple[dict, dict, dict]:
    """Keep only rows a client can turn into a card, and count what came off.

    Returns ``(served_sections, no_outcome_dropped, unpriced_dropped)`` — #3964
    defect 2 and #3980, which are the same rule reached one step apart.

    A row whose ``top_outcomes`` is empty draws NOTHING, anywhere: every card the
    league sections route to opens by returning null on an empty field
    (``PropGroupCard``, ``AwardCard``, ``SeriesCard``). It is not a card the
    reader might dislike; it is bytes that cannot become a card. Serving ten of
    them is what let ``/sport/boxing/boxing`` print ``UPCOMING MATCHES (10)`` over
    empty space, and the ten carried ``outcome_count: 0`` — the markets have no
    ``futures_outcomes`` rows at all, so this is a real absence and not a
    serialization artifact.

    #3980 — AND A CARD WHOSE EVERY OUTCOME IS PRICELESS DRAWS NAMES AND NO
    NUMBERS, which on a product whose whole promise is the number is the same
    absence wearing furniture. ``WBC Flyweight Title on January 1, 2027`` served
    nineteen fighters, ten returned, **every one of them ``probability: null``
    and ``opening_probability: null``** — never a price, so not a stale-price or
    settlement artifact — and the page drew six names, six em-dashes and
    ``+13 more``. ``is_unpriced_card`` is the predicate that already decides this
    for ``/api/hub/tennis``; calling it here is a WIRING fix, not a new rule. Its
    own docstring says why it is public: *a surface that RENDERS the sections must
    be able to drop exactly the rows this module COUNTS as dropped, and the only
    way those two can never disagree is for both to call one function.* This route
    counted them and served them anyway, which is how ``shown + dropped`` exceeded
    ``total`` in twelve sections across ten leagues.

    THE RETENTION DIRECTION IS THE HALF THAT COSTS SOMETHING, and it is deliberate
    in two places. **One priced leg is enough**: the WBC Cruiserweight card (Jai
    Opetaia 60%, five em-dashes under him) stays, because it answers its question
    and the unpriced legs beneath a real number are #3617(b) working as designed.
    And **settled is never unpriced** — ``is_unpriced_card`` tests that first, so a
    finished market keeps its receipts under the standing "settled means settled"
    ruling rather than being deleted for having no live price.

    The two counters stay SEPARATE and are returned separately. ``no_outcomes`` is
    a row with nothing under it at all — an ingest gap (#3412) — and ``unpriced``
    is a row we have and cannot price. Merging them would hide the first inside
    the second, and they have different owners.

    A section left with nothing is REMOVED rather than served empty, because an
    empty list is still a key and a key is what a client draws a heading from.

    THIS IS NOT THE CENSUS. The tier resolver keeps counting what the LEAGUE HAS;
    a page's chrome is a statement about the league, not about today's
    serialization. The caller must therefore take its census copy BEFORE calling
    this — ``test_the_census_is_taken_before_the_filter`` pins the order, because
    getting it backwards would silently re-tier every affected page.
    """
    served: dict = {}
    no_outcome_dropped: dict = {}
    unpriced_dropped: dict = {}
    for name, rows in sections.items():
        drawable: list = []
        for market in rows:
            # Emptiness is tested FIRST and keeps its own name even when the row
            # is settled, so #3964's counter means exactly what it meant before.
            if not market.get("top_outcomes"):
                no_outcome_dropped[name] = no_outcome_dropped.get(name, 0) + 1
                continue
            if is_unpriced_card(market, now=now):
                unpriced_dropped[name] = unpriced_dropped.get(name, 0) + 1
                continue
            drawable.append(market)
        if drawable:
            served[name] = drawable
    return served, no_outcome_dropped, unpriced_dropped


def _field_has_a_winner(outcomes: list) -> bool:
    """Did anybody WIN this market? (#3617.)

    Pass the market's WHOLE outcome list — `_sorted_outcomes(market)`, which is
    every row — never a truncated top-N. A window that happens to exclude the
    winner would report a coherent field as an incoherent one and turn every
    real result on the card back into a price.
    """
    return any(getattr(o, "is_winner", None) is True for o in outcomes)


#: A leg the book still prices as a live contender has not been eliminated.
#:
#: MEASURED, not chosen (production 2026-09-08 13:5xZ). On OPEN markets — the only
#: ones in scope, and the only ones still being polled — a genuine settled loser's
#: price has collapsed: over open fields carrying exactly one winner priced ≥0.90
#: (so the book agrees with its own crown), **92.3% of settled losers sit below
#: 0.20 and 75.5% below 0.02**, n=3,150. The mass above the floor is the frozen-
#: price tail of markets the venue has closed while our row still reads `open`
#: (gotcha #33), and it is exactly what the ceiling and the field test exclude.
_TERMINAL_LOSER_CEILING = 0.20

#: …and above this, refusing the grade would REBUILD #3868. A leg priced ≥0.97
#: rendered as a percentage is "a graded row dressed as an ordinary 100%", which
#: is the bug #3868 shipped to remove. 68 legs / 51 markets sit here; they are a
#: data defect (#3959), not something the renderer should paper over by promoting
#: them back to a near-certainty.
_AGREES_WITH_ITS_GRADE = 0.97


def _price_contradicts_a_loss(outcome) -> bool:
    """Does this leg's own live price refuse the loss it has been stamped with?

    ONE-DIRECTIONAL, and that is the whole design. A price may never CREATE a
    grade — `_outcome_is_settled`'s first paragraph, unchanged since #3868 — and
    this function is never asked whether something settled. It is asked only
    whether a stamp is contradicted, and it can answer no.

    NULL is not a contradiction. The column is populated forward, so absence of
    a price is absence of evidence (gotcha #53) and the grade stands.
    """
    price = getattr(outcome, "current_probability", None)
    if price is None:
        return False
    return _TERMINAL_LOSER_CEILING <= float(price) < _AGREES_WITH_ITS_GRADE


def _outcome_is_settled(
    outcome, market_status: str | None = None, field_has_winner: bool = True
) -> bool:
    """Has this contender's question already been answered? (#3868, CERT-2222.)

    A GRADE, never a probability. `current_probability == 1.0` is what a settled
    row happens to carry and is NOT the test: a live book can print 0.9995 for a
    day before it settles (measured on the Alcaraz leg), and reading certainty as
    settlement would stamp a result on a market that is still trading.

    🔴 A NON-EMPTY `resolution_source` IS NOT A GRADE. CERT-2222 blocked exactly
    that reading, and it was right: `ungradeable_result` is a RETRACTION — the
    state of a leg whose stored loss the venue never declared (CAL-P056, #1852).
    It asserts NO winner. Read as "settled, and `is_winner` is not True", it
    reached the card as **Lost**, which tells the reader a player was knocked out
    of a tournament we have explicitly declared unknowable. That is a worse lie
    than the stale price #3868 started on, because it looks like a result.

    So the test is the codebase's OWN status/source authority rule rather than a
    fourth private one — `can_write_winner` (#845): a winner may stand on a
    market that has actually settled, or on any market when an AUTHORITATIVE
    (tier-3) venue settlement says so. That preserves the ship's intended path
    exactly — the Alcaraz child is `status='open'` with `api_settlement`, which
    is tier 3 and self-justifying — while an open leg carrying a tier-1
    retraction, or a tier-0 guess, stays live and keeps its percentage.

    The retraction is refused FIRST and unconditionally, before status and before
    `is_winner`. `can_write_winner` would admit it on a `resolved` market, and a
    row that is both retracted and crowned is a contradiction; in both cases the
    honest render is the live one, because a retraction is precisely our
    statement that we do not know.

    Never `is_winner is False` on its own: the column is nullable with
    `default=False`, so FALSE cannot tell "lost" from "nobody has looked".

    🔴 AND A LOSS NEEDS BOTH A WINNER TO BE A LOSS AGAINST AND A PRICE THAT
    ADMITS IT (#3617). The clause above is the whole reason this one exists.
    Having established settlement from the SOURCE, the caller has nothing left to
    read but `is_winner`, whose default is exactly the FALSE this docstring has
    just said cannot mean "lost" — so every leg of a market the venue never
    actually graded arrives at the card as **Lost**. On 2026-09-08 that was
    `/sport/tennis/wta` telling a reader, during the quarter-finals, that
    Sabalenka (69.5% to reach the semi-final), Pegula (78.5%) and Rybakina
    (71.5%) had already failed to, while the 15% went to three players who were
    out of the tournament.

    TWO SIGNALS, BOTH REQUIRED, and the second one is CERT-2256's block. A field
    test alone is not evidence of fabrication: **an open outright can hold a
    truthful settled loser long before anyone is crowned** — a Slam ladder
    eliminates players round by round and nobody wins until the final. Suppress
    on "no winner" alone and Iga Swiatek, out of this tournament and priced 2%,
    stops reading `Lost` and goes back to offering odds on a question that has
    been answered, which is #3868's bug on the very card this is fixing.

    So the refusal needs the field to have crowned nobody AND the leg's own book
    to still be pricing it as a live contender:

        no winner anywhere in the field   -> the stamp has nothing to be a loss against
        AND 0.20 <= its own price < 0.97  -> and the book has not eliminated it

    A terminal authoritative loser fails the second test — its price has
    collapsed — and keeps its result. Sabalenka at 0.715 fails neither and gets
    her percentage back. Measured basis for the floor and ceiling:
    `_TERMINAL_LOSER_CEILING` / `_AGREES_WITH_ITS_GRADE` above.

    THE FIELD TEST IS NOT REDUNDANT, and dropping it was the first thing tried.
    A bare price band over-refuses **2,056 legs in fields that DO have a winner**
    — 530 of them priced ≥0.97, which would render as an ordinary "99%" for a leg
    the field's own crown contradicts. Requiring both leaves every coherent field
    byte-identical, including the correct half of the same ladder: the
    QUARTERFINALS QUALIFIERS card, where Pegula/Sabalenka/Navarro genuinely did
    win, does not move.

    THE PRICE STILL CANNOT CREATE A GRADE. It has exactly one power here, to
    refuse one, and only alongside a field that crowned nobody. Certainty is
    never read as settlement (the first paragraph) — `_price_contradicts_a_loss`
    is never consulted unless a stamp already exists.

    SCOPED to the branch where the grade rests on the SOURCE alone, and written
    as `not can_write_winner(market_status, None)` rather than as a second
    literal `{"resolved", "closed"}`: passing a null source asks that function
    the exact question — "would this market's STATUS license a winner by
    itself?" — so the scope cannot drift from the authority rule it belongs to.
    A genuinely `resolved`/`closed` field with no winner is a different animal (a
    void) and is left exactly as #3868 draws it.

    Defaults to `True` — the STATUS QUO — so a caller that does not pass it gets
    #3868's behaviour rather than a new one. Both production call sites compute
    it from the whole field; see `_field_has_a_winner`.
    """
    if getattr(outcome, "resolution_source", None) == RETRACTION_SOURCE:
        return False
    if getattr(outcome, "is_winner", None) is True:
        return True
    if (
        not field_has_winner
        and not can_write_winner(market_status, None)
        and _price_contradicts_a_loss(outcome)
    ):
        return False
    return can_write_winner(market_status, getattr(outcome, "resolution_source", None))


def _live_first(
    sorted_outcomes: list,
    market_status: str | None = None,
    withheld_ids: set[int] | None = None,
) -> list:
    """Open contenders first, settled ones behind them. (#3868, CERT-2215.)

    🔴 A SETTLED LEG MUST NOT TAKE A LIVE LEG'S SLOT. The card renders
    `top_outcomes[:6]` off a list this function feeds, ranked by probability —
    and a settled winner carries 1.0, which sorts above every live contender
    there is. So the moment #3868 taught the refresh rail to grade a
    round-by-round ladder, the eight already-through players would have filled
    every visible slot of "TO REACH QUARTERFINALS" and pushed out the five
    players actually still fighting for one. The reader would have lost the only
    live question on the card, which is worse than the stale prices that started
    this.

    Settled rows are kept rather than dropped — a result is worth reading, and
    Alex's standing ruling is that cards show results — but they queue behind the
    live ones and the component renders them as Won/Lost, never as a percentage.

    Winners before losers within the settled tail: "who got through" is the
    interesting half, and a tail of Losts would bury it.

    NOT folded into `_sorted_outcomes`, deliberately. That function feeds
    `_effectively_resolved`, which reads `[0]` as "the leader" — reordering under
    it would silently change which market the league page considers answered.
    This is a DISPLAY ordering and it lives in the display function.

    #3617 IS THE SECOND HALF OF THE SAME CARD, and this function is where the
    reader met it. A mis-stamped field does not merely mislabel a row, it
    INVERTS the card: on `/sport/boxing/boxing` the four legs promoted to the
    visible top of "WBC Bantamweight Title on January 1, 2027" were live only
    because nobody had stamped them, and carried no price at all, while the six
    legs demoted behind them were the ones with numbers. The reader got a title
    ladder topped by em-dashes. Deriving the field's coherence HERE, from this
    function's own argument, fixes the ordering and the labels together —
    there is one predicate and both halves read it.

    ── #7037: A WITHHELD PRICE MUST LOSE THE RANK IT WAS GIVEN BY THE PRICE ──

    #7016 taught this payload to refuse a price it cannot stand behind. It did
    not teach the ORDER to refuse it, so the refused leg kept the slot its raw
    number had won: `/hub/boxing` drew Tyson Fury `–` at the top of the WBC
    Heavyweight ladder, above Usyk's 93%. Deleting the number does not delete
    the assertion — on these cards ROW ORDER IS THE ONLY RANKING SIGNAL there
    is (`PropGroupCard` and `AwardCard` render the array as handed and neither
    re-sorts), so the top slot went on saying "favourite" about exactly the
    price we had just declined to publish. 13 cards across five hubs.

    THE PREDICATE IS THE HOUSE'S, NOT A NEW ONE. `routes/futures.py` already
    sorts `0 if o.id in withheld else <price>` in both its browse arm and
    `get_group`, and states the general rule there: "the sort key has to know
    about the withhold or a refused leg takes a slot it then renders empty."
    This module is the arm that never adopted it. Same rule, same direction,
    written in this function's bucket idiom rather than as a fourth copy of the
    lambda.

    APPLIED TO THE LIVE BUCKET ONLY, and that bound is the careful part. A
    settled row draws Won/Lost and never a percentage, so its blankness asserts
    no rank and demoting it would only push a winner below the losers — the
    exact inversion the paragraphs above exist to prevent. Withholding moves a
    row within the live group; it never moves a row across the live/settled
    line.

    STILL NOT FOLDED INTO `_sorted_outcomes`, for the reason already given: that
    function feeds `_effectively_resolved`, which reads `[0]` as the leader.
    Demoting a withheld leader there would change which markets the page
    considers answered and silently drop cards — a different ship, and one
    nobody has asked for. Whether a market whose leader is withheld should still
    count as effectively resolved is a real question and is left open here.
    """
    field_has_winner = _field_has_a_winner(sorted_outcomes)
    withheld = withheld_ids or ()
    live, live_withheld, won, lost = [], [], [], []
    for outcome in sorted_outcomes:
        if not _outcome_is_settled(outcome, market_status, field_has_winner):
            # #7037. Stable within each bucket, so the priced rows keep the
            # probability order `_sorted_outcomes` gave them and the withheld
            # rows keep theirs relative to each other — this demotes them as a
            # block, it does not reshuffle the field.
            if outcome.id in withheld:
                live_withheld.append(outcome)
            else:
                live.append(outcome)
        elif getattr(outcome, "is_winner", None) is True:
            won.append(outcome)
        else:
            lost.append(outcome)
    return live + live_withheld + won + lost


async def _page_withheld_outcome_ids(db: AsyncSession, market) -> set[int]:
    """The refusal a reader meets on this market's own page, not a subset of it (#8972).

    #7016 hung this module on `_withheld_price_outcome_ids`, and that helper is
    FIVE arms. `get_futures_market` unions two more terms outside it, because its
    formatter is sync and holds no session: `stale_observation_keys` on an open
    board (#7537) and `unobserved_board_keys` on an open or resolved board (#8011).
    #8102 found the same gap on `/entertainment`. This module still had it, and it
    feeds every `/api/leagues/*` page and every `/hub/*` futures and matches section.

    WHAT A READER SAW, 2026-09-26 23:35Z. `/hub/esports` printed "Will Team Secret
    be a 2027 VCT Pacific partner team? No 71% · Yes 29%", and Paper Rex "Yes 93%".
    Every leg had been written last on 2026-08-04, and `/api/futures/58112496`
    served both legs `null` with `prices_withheld: 2`. VARREL printed a lone
    "No 51%" beside "Yes –". That is the complement of an empty-book midpoint:
    the five arms refuse the Yes leg, which has the quote, and the No leg has
    nothing for them to test.

    SAME CALLS, SAME GATES, SAME ORDER as the detail route. Nothing here is a
    rule of its own. The helpers fail open themselves: with no fleet stamp,
    `unobserved_board_keys` withholds nothing, and `_fleet_newest_observation`
    skips its read for any board whose own stamp is recent (~92% of them), so the
    per-market cost on this list route stays the same.
    """
    from app.utils.market_staleness import (
        stale_observation_keys,
        board_touched_at,
        unobserved_board_keys,
    )

    from app.utils.futures_price_screen import dated_trade_points

    withheld = await _withheld_price_outcome_ids(db, market)
    trades = dated_trade_points(withheld)
    outcomes = getattr(market, "outcomes", None) or []
    # `getattr`, because a row that never loaded the stamp must read as "never
    # observed", which both rules take as "withhold nothing", and must not raise
    # and take the card down with it.
    observations = [
        (o.id, getattr(o, "last_updated", None)) for o in outcomes if o.id not in trades
    ]
    status = getattr(market, "status", None)
    if status == "open":
        withheld |= stale_observation_keys(observations)
    # Named, not inverted, for the reason `get_futures_market` gives: a new
    # status should come back through this line deliberately.
    if status in ("open", "resolved"):
        withheld |= unobserved_board_keys(
            observations,
            board_touched_at=board_touched_at(market),
            fleet_newest_observation=await _fleet_newest_observation(db, market),
            board_has_a_verdict=_board_has_a_verdict(outcomes),
        )
    return withheld


def _serialize_outcomes(
    sorted_outcomes: list, market=None, withheld_ids: set[int] | None = None
) -> list[dict]:
    """The top ten outcomes in the shape every league/hub card renders.

    ``market`` is what lets a bare "Yes" name its side (#3089): the side lives
    only in the market's NAME, and an outcome row cannot see it. Passing None
    keeps the raw venue labels — the pre-#3089 behaviour — so a caller that has
    no market in hand degrades to the status quo rather than guessing.

    #3868 (CERT-2215) added `settled`/`is_winner` and the live-first ordering.
    The payload carries the STATE and the component decides how to draw it; a
    settled leg that travelled as a bare `probability: 1.0` is exactly how a
    graded row reached `/sport/tennis/atp` dressed as an ordinary 100%.

    #3617 withholds `settled` from a field nobody won, which is the ONLY lever
    there is: `PropGroupCard` draws Won/Lost off `o.settled === true` and reads
    nothing else, so the false result is unmakeable from here and no component
    changes.
    """
    from app.utils.futures_price_screen import dated_trade_points, project_dated_trade_outcome

    trades = dated_trade_points(withheld_ids)
    if trades:
        sorted_outcomes = sorted(
            (project_dated_trade_outcome(o, withheld_ids) for o in sorted_outcomes),
            key=lambda o: float(o.current_probability or 0),
            reverse=True,
        )
    labels = (
        sided_yes_no_labels(
            getattr(market, "name", None),
            getattr(market, "llm_sport_category", None),
            [o.name for o in sorted_outcomes],
        )
        if market is not None
        else None
    )
    # #3868 (CERT-2222): the status half of the authority rule. `market=None` is
    # a real caller shape (see above), and it degrades to the fail-safe rather
    # than to a guess — `can_write_winner(None, …)` admits ONLY tier-3 venue
    # settlements, so an unknown-status caller can never publish a soft grade.
    market_status = getattr(market, "status", None)
    # #3617: derived from the WHOLE field, before the `[:10]` window below — a
    # winner sitting in position 11 is still a winner, and reading coherence off
    # the truncated payload would turn a coherent card's results back into
    # prices. `_live_first` derives the same flag from the same list.
    field_has_winner = _field_has_a_winner(sorted_outcomes)
    # #7037: the display ordering is told what the price guard refused, so a
    # withheld leg stops holding the rank its refused number won. Passed here
    # because this is the one place that knows both — the sort that ran before
    # `withheld_ids` was computed could not have.
    ordered = _live_first(sorted_outcomes, market_status, withheld_ids)
    rows = [
        {
            "id": o.id,
            # Renamed for READING only. The row keeps its id, so anything that
            # resolves, settles or charts this outcome still addresses it by id
            # and is untouched by the label.
            #
            # #7397: the venue's league word after the sided label, not before,
            # so a curated Yes/No label wins the naming and still gets the
            # vocabulary fixed if it carried it. Outcome names are a real
            # carrier here, not a hypothetical: the NFL page serves ten of
            # "Will Sam Darnold win the Pro Football Championship Game MVP?"
            # under `awards[].top_outcomes[].name`.
            "name": rewrite_venue_league_vocabulary(
                (labels or {}).get(o.name, o.name)
            ),
            "probability": (
                float(o.current_probability) if o.current_probability else None
            ),
            "opening_probability": (
                float(o.opening_probability)
                if o.opening_probability is not None
                else None
            ),
            "rank": o.rank,
            # #10248 D5: a DataGolf leg serves its dated day move, not a 90 s
            # poll delta; every other source keeps its stored value.
            "movement_24h": (
                float(chg)
                if (
                    chg := reader_change_24h(
                        market, o.id, o.current_probability, o.probability_change_24h
                    )
                )
                else None
            ),
            "team_id": o.team_id,
            # #3868: the STATE, so the card can draw a result instead of a
            # percentage. `is_winner` is passed through raw — including None,
            # which means "nobody has looked" and is not "lost".
            "settled": _outcome_is_settled(o, market_status, field_has_winner),
            "is_winner": o.is_winner,
        }
        for o in ordered
    ]

    # #7016. WITHHELD HERE, ABOVE THE NORMALIZE, AND THAT ORDER IS LOAD-BEARING
    # — the same sentence `routes/futures.py` writes over its own copy of these
    # two steps. `normalize_display_probs` reads a missing value as 0 and writes
    # back only truthy ones, so nulling FIRST takes the refused row out of the
    # divisor without touching a row that survives; nulling second would leave
    # every surviving price squeezed by a number we had already decided we may
    # not print.
    #
    # The key stays PRESENT and null, never omitted: the clients test
    # `!== null` and `undefined !== null` is true. Withheld, never rewritten
    # (gotcha #21) — the row keeps its name and its rank and prints the
    # no-price mark these cards already draw for a null.
    # #7103: counted while nulling, never re-derived from `withheld_ids`. That
    # set is computed over the whole market, so testing its truthiness would
    # gate the squeeze on ids that need not appear in `rows` at all. What the
    # gate has to describe is what THIS payload refused to print.
    refused: set[int] = set()
    for row in rows:
        if row["id"] in (withheld_ids or ()):
            row["probability"] = None
            refused.add(row["id"])
            # The 24h-change twin of the same refused number. This payload's
            # spelling of `probability_change_24h`, which is in the detail
            # route's `WITHHELD_PRICE_FIELDS` for the reason that applies
            # identically here: leaving the movement lets a reader reconstruct
            # the price the line above just refused. There is no `american_odds`
            # in this shape, so that field of the three has nothing to null.
            row["movement_24h"] = None

    # #7016 item 1. The exclusive-field squeeze the detail route applies and this
    # one never did: `/hub/boxing` printed a Middleweight field summing to 299%
    # against the detail's 100.3%. Asked of the function that does the scaling —
    # it reports whether the printed column actually moved — rather than
    # re-derived from its thresholds, which would be a second answer free to
    # drift from the first.
    #
    # OVER THE WHOLE FIELD, THEN SLICED, AND THAT IS THE WHOLE TRAP. This payload
    # serves the top ten and the detail serves all N, so normalizing the
    # truncated list would divide by a smaller sum, inflate all ten, and
    # manufacture a BRAND-NEW disagreement with the detail route on the exact
    # rows this issue exists to reconcile. `field_has_winner` above is derived
    # from the whole field for the same reason (#3617).
    #
    # #7103 — AND NOT AT ALL WHEN A LEG WAS WITHHELD, the detail route's gate
    # applied to this route's copy of the same two steps. `/hub/boxing` is where
    # that issue's reader stood: eleven withheld legs dropped the WBC Heavyweight
    # field into the squeeze band and Agit Kabayel's 87% printed as 77%. The two
    # surfaces have to gate together or the board they now agree on divides by
    # two different numbers again (#7016).
    #
    # #14071 — AND A ROW NOBODY BIDS ON IS NOT A HOLE IN THE FIELD. Ruling 418-A
    # refuses an open Kalshi outcome with a zero bid, so it is in `withheld_ids`,
    # and until now any refused row made this field "incomplete": a board with an
    # unbid tail arrived with raw prices and no whole percents, and each card
    # rounded for itself. Its own page printed 31, 26, 21, 14 and 5 where the
    # league page printed 31, 26, 21, 15 and 6. The market's page asks two more
    # things first, and these are its calls in its order: which rows carry a
    # recorded bid (`mark_kalshi_ask_ceilings`), and whether every refused row is
    # a fresh zero bid, which takes no share (`display_field_is_complete`). A row
    # refused for any other reason still leaves the field incomplete, as #7103
    # requires. A reading far behind the rest of its board is not fresh: the
    # page's own staleness rule, read off the rows already in memory.
    stale: set[int] = set()
    if market_status == "open":
        from app.utils.market_staleness import stale_observation_keys

        stale = stale_observation_keys(
            (o.id, getattr(o, "last_updated", None)) for o in ordered if o.id not in trades
        )
    sources = {o.id: o for o in ordered}
    mark_kalshi_ask_ceilings(market, rows, sources, stale_outcome_ids=stale)
    field_complete = not trades and display_field_is_complete(
        market, ordered, withheld_ids=refused, stale_outcome_ids=stale
    )
    comparisons = normalized_field_comparisons(
        market,
        rows,
        field_complete=field_complete,
    )
    scaled = normalize_display_probs(
        rows,
        mutually_exclusive=getattr(market, "mutually_exclusive", True),
        field_complete=field_complete,
        question=getattr(market, "name", None),
    )
    if comparisons is not None:
        for row in rows:
            row["opening_probability"] = comparisons[row["id"]]["opening_probability"]
            row["movement_24h"] = comparisons[row["id"]]["probability_change_24h"]
    elif scaled:
        # #5539, inherited with the squeeze rather than invented: once the
        # printed column has moved, a raw opening beside it is a movement the
        # reader can compute and we never observed. Withheld, not rescaled —
        # rescaling would invent an opening, and `calibration_probability`
        # coalesces to `opening_probability` (gotcha #144), so an invented one
        # becomes a forecast we are graded on.
        for row in rows:
            row["opening_probability"] = None
            row["movement_24h"] = None

    preview = rows[:10]
    for outcome, row in zip(ordered[:10], preview, strict=True):
        mark = futures_outcome_source_mark(
            market, outcome, row, served_settled=row["settled"]
        )
        describe_field_normalization(
            mark,
            input_probability=outcome.current_probability,
            displayed_probability=row["probability"],
        )
        row["source_mark"] = mark
    # The page's last step on these numbers, after its marks as here: an open
    # one-cent ask nobody bids under is a bound, not a 1% quote.
    encode_one_cent_kalshi_bounds(market, preview, sources)
    # The two markers were evidence for the allocation above. No card reads them.
    for row in rows:
        row.pop("kalshi_no_bid", None)
        row.pop("ask_ceiling", None)
    return preview


def _competition_echoes_name(competition: str, market_name: str | None) -> bool:
    """True when the competition says nothing the card's own name does not.

    MEASURED ON PRODUCTION, and the reason this function exists — outside
    tennis, Kalshi's competition IS the card's own name, or its prefix:

        card "MMA: Loud vs Natividad"              competition "MMA"
        card "331: Chikadze vs Brito"              competition "331"
        card "Canelo Alvarez vs Christian Mbilli"  competition "Alvarez vs Mbilli"

    Drawn literally, every MMA card on `/hub/mma` would wear a "MMA" eyebrow
    over a name already starting "MMA:", which is UX-P239 / #3491's bug — a card
    printing its own question back at itself — reintroduced on another surface.

    Token containment rather than a prefix or equality test, because the boxing
    case is neither: "Alvarez vs Mbilli" is the surnames of "Canelo Alvarez vs
    Christian Mbilli", scattered through it. If every word of the label is
    already on the card, the label is redundant BY DEFINITION, so this needs no
    per-sport denylist and no sport_key — and tennis passes it untouched
    ("US Open Women Doubles" shares no token with "Dart / Lumsden vs Bucsa /
    Melichar-Martinez").
    """
    tokens = set(re.findall(r"[a-z0-9]+", competition.lower()))
    if not tokens:
        return True
    return tokens <= set(re.findall(r"[a-z0-9]+", (market_name or "").lower()))


def _market_competition(market) -> str | None:
    """The tournament a match card belongs to, or None when nobody said.

    Read straight from what the venue stated at ingest — never derived here.
    A Kalshi tennis match market's name is only the two players ("Iannaccone vs
    Weis"), so without this the reader cannot tell a US Open match from a
    third-tier Challenger; both render as a bare "X vs Y" (#3508).

    None is a first-class answer, and it is the COMMON case rather than an error
    path. Polymarket rows carry no competition key — their own name already
    leads with the tournament ("US Open WTA: …"). Kalshi omits it on series with
    no tournament. And on every non-tennis hub measured, the value it does carry
    merely restates the card, so it is dropped by `_competition_echoes_name`.
    A card that cannot say something new says nothing.
    """
    metadata = getattr(market, "market_metadata", None)
    if not isinstance(metadata, dict):
        return None
    competition = metadata.get("competition")
    if not isinstance(competition, str):
        return None
    competition = competition.strip()
    if not competition:
        return None
    if _competition_echoes_name(competition, getattr(market, "name", None)):
        return None
    return competition


async def build_league(sport_key: str, db: AsyncSession) -> dict:
    """Build one league payload from the database. Does not touch the cache."""
    now = datetime.now(timezone.utc)

    filters = _league_scope_filters(sport_key, now)
    # A futures/awards list is the markets NOT tied to a game — a market linked to
    # an event belongs on that event's page. See `_league_scope_filters`.
    filters.append(FuturesMarket.event_id.is_(None))

    query = (
        select(FuturesMarket)
        .options(selectinload(FuturesMarket.outcomes))
        .where(*filters)
        .order_by(FuturesMarket.market_tier.asc().nulls_last())
        .limit(200)
    )

    try:
        result = await asyncio.wait_for(db.execute(query), timeout=25)
    except asyncio.TimeoutError:
        # UX-P062 (#1743), register E6: a statement timeout returned the SAME empty
        # shape as a league that genuinely has no markets, so an outage and an
        # off-season rendered identically. `degraded` is the whole distinction
        # (ruling 025 clause 4), and `tier: None` would tell the page to render a
        # confident T0 statement about data we failed to read.
        return {
            "sport_key": sport_key,
            "sections": {},
            "total_markets": 0,
            "error": "timeout",
            "tier": None,
            "availability": AVAILABILITY_DEGRADED,
            "pool_counts": {"answers": 0, "dropped": 0, "settled": 0},
            "section_counts": {},
        }
    markets = list(result.scalars().unique().all())

    # Group by section + deduplicate by canonical_market_key
    sections: dict[str, list[dict]] = {
        "futures": [],
        "series": [],
        "matches": [],
        "awards": [],
        "props": [],
        "season_stats": [],
        "more_markets": [],
    }

    # LAT-P086 (F1, Fable directive 2026-08-24 item 1). Keyed on the market's
    # NAME, via the one shared implementation in `app.routes.events` — never on
    # `canonical_market_key`. See the block at the bottom of this loop for what
    # the old key cost; the short version is that a category is not an identity.
    seen_dedup: dict[str, dict] = {}

    # UX-P062 (#1743), register E8 / ruling 025 clause 3. The two price-based skips
    # below used to be bare `continue`s, so a section that lost every row to them
    # simply disappeared and the page reported the remainder as if it were the
    # whole. A swallow that counts is detection; a swallow that doesn't is
    # concealment. This counts them PER SECTION so the envelope can say "showing 3
    # of 11" instead of quietly saying "3".
    #
    # It deliberately does NOT change WHICH markets are skipped. Spec §10 E8 records
    # that skipping on price alone is the C16 class and that whatever Alex rules for
    # Discover binds here identically — that ruling is not this queue's to make, and
    # counting the skip is what makes the eventual decision measurable.
    resolved_skipped: dict[str, int] = {}

    #: Championship/conference/division rows, kept for the CENSUS only — the grid
    #: renders them. See the amendment note at the skip site below.
    championship_census: list[dict] = []

    for market in markets:
        section = _assign_section(market, sport_key)

        # Skip championship/conference/division — already on the grid
        if section == "championship":
            if sport_key in _CATEGORY_WIDE_FUTURES_ONLY:
                # No championship grid exists for these hubs — surface the
                # title/winner markets in a dedicated "futures" section instead of
                # dropping them (they are the whole point of the esports hub).
                #
                # #2698 left this branch EXACTLY as it was, deliberately. The
                # esports hub is the live surface the new rule below was modelled
                # on, 80 rows of it, and a rule that can regress the thing it was
                # modelled on is a rule nobody can grade. Its matchups are already
                # dropped in SQL (`_league_scope_filters`), so it needs none of
                # the tests below.
                section = "futures"
            elif not _league_has_championship_grid(sport_key) and _league_futures_admits(
                market
            ):
                # #2698. "Already on the grid" is only true where a grid EXISTS.
                # For the 15 registered leagues with no `/api/playoffs/{slug}` —
                # tennis, boxing, MMA, F1, NASCAR, the esports leagues — the skip
                # was the only thing between the reader and the one market the
                # whole tournament is about. The old test was a hand-kept set
                # holding the single string "esports", so it fired for the esports
                # HUB and for nothing else, while fourteen grid-less leagues
                # counted their titles as `shown` and served none. This asks the
                # grid's own registry (`_league_has_championship_grid`), which
                # answers for all fifteen and keeps answering for the sixteenth.
                #
                # `_league_futures_admits` is what makes it safe: titles in,
                # matchups and answered-nowhere corpses out. Tier 1 is not a
                # synonym for outright.
                section = "futures"
            else:
                # UX-P062 (#1743) + Alex's 2026-08-11 amendment: the grid IS the
                # rendering of this family, and it is the league page's centerpiece
                # — so it must COUNT, even though it is not rendered as cards here.
                #
                # This was the census hole. Dropping the row entirely meant the
                # title-winner family was invisible to the tier resolver, which is
                # why MLB measured "awards + props" and nothing else, and why zero
                # of 29 leagues could reach T3. Counted, not rendered.
                championship_census.append(
                    {
                        "id": market.id,
                        "group_id": market.group_id,
                        "canonical_market_key": market.canonical_market_key,
                        "status": market.status,
                        "resolution_date": (
                            market.resolution_date.isoformat()
                            if market.resolution_date
                            else None
                        ),
                        "top_outcomes": [
                            {
                                "probability": (
                                    float(o.current_probability)
                                    if o.current_probability is not None
                                    else None
                                )
                            }
                            for o in market.outcomes
                        ],
                    }
                )
                continue

        sorted_outcomes = _sorted_outcomes(market)

        # Skip effectively resolved markets (leader ≥97% and opened ≥85%)
        if _effectively_resolved(sorted_outcomes):
            resolved_skipped[section] = resolved_skipped.get(section, 0) + 1
            continue

        # #7016. THE THIRD CALLER OF ONE HELPER, never a second spelling of it.
        # This module served `top_outcomes` straight off the stored column, so
        # `/api/hub/boxing` printed Tyson Fury at 0.97 while `/api/futures/2951423`
        # served that same leg `null` with `prices_withheld: 1`, and a
        # Featherweight ladder published nine legs at a flat 0.49 the detail route
        # withheld in full. #6993 had just hung the four arms on this one hook for
        # exactly that reason, so the hub asks it rather than re-deriving it —
        # adding a fifth arm there reaches this card for free.
        #
        # NOT this file's own "unreported rail" below: that withholds result-less
        # GAME ROWS and is not a price policy. Nothing here had ever asked whether
        # a published price was supported.
        #
        # COST, because this runs per market on a list route where the detail
        # route runs it once. Two of the four arms are pure passes over
        # `market.outcomes`, already in memory from `selectinload`, and they are
        # the two that catch both specimens above. The other two screen on those
        # same in-memory columns first and only reach the snapshot table for a
        # market holding a candidate leg. Placed BELOW the `_effectively_resolved`
        # skip so a market this loop drops never pays even that. If the page ever
        # does feel it, the answer is to batch the two queries across the page —
        # never to drop an arm and re-open the split.
        withheld_ids = await _page_withheld_outcome_ids(db, market)
        outcomes_data = _serialize_outcomes(sorted_outcomes, market, withheld_ids)

        market_data = {
            "id": market.id,
            # #7397: the venue's word for the league, renamed to ours, for
            # DISPLAY only. `market.name` itself is untouched, which matters:
            # `_competition_echoes_name` and `sided_yes_no_labels` both read the
            # stored attribute to decide things, and a display rewrite must not
            # move a decision.
            "name": rewrite_venue_league_vocabulary(market.name),
            "source": market.source,
            "external_id": market.external_id,
            "market_tier": market.market_tier,
            "category": market.category,
            "resolution_date": market.resolution_date.isoformat() if market.resolution_date else None,
            "outcome_count": len(market.outcomes),
            "top_outcomes": outcomes_data,
            "canonical_market_key": market.canonical_market_key,
            # UX-P061 (#1742, epic #1741): the entity tier resolver counts ANSWERS,
            # not rows, and it deduplicates by `group_id` + `canonical_market_key`
            # (spec §2). MEASURED before adding this: on the esports hub only 7 of
            # 190 rows carried a canonical key and `group_id` was not in the payload
            # at all, so 190 rows resolved to 187 "answers" — the flagship
            # answers-not-rows case the spec cites did not collapse ANYTHING.
            #
            # `group_id` is what makes ten Polymarket sub-markets about one question
            # count as one question. It is already on the model, already indexed,
            # and already the feed's dedup key; it was simply never serialized here.
            "group_id": market.group_id,
            "section": section,
        }

        # ── Deduplicate by NAME (keep the row with the most outcomes) ──
        #
        # LAT-P086 (F1). This used to key on `canonical_market_key`, which is
        # the second site of the defect ruled at `events.py:101-157` under
        # LAT-P038/#1769 — and the worse of the two, because search only
        # *ranked* by that key while this loop DELETES siblings by it.
        #
        # `compute_canonical_market_key` builds `{sport}:{league}:{category}:
        # {season}`. Nothing in that string names a market, so every market a
        # league runs in a season collides. Measured on production 2026-08-24
        # against this route's own 200-row pool query for `soccer_epl`,
        # counting only rows that reach this line (tier not in 1/2/4):
        #
        #     rows reaching the dedup ............. 168
        #     of those, carrying a canonical key ... 80
        #     distinct canonical keys among them .... 8
        #     rows DELETED ......................... 72
        #
        # `soccer:EPL:championship:2026-27` alone held 23 of them: the EPL
        # Playmaker Award, "EPL: Next Chelsea Manager?", the Egypt Premier
        # League runner-up, the Ukrainian Premier League 3rd-place finish, the
        # English Premier League top goalscorer. Twenty-two deleted so the
        # twenty-third could render — not duplicates, not even the same league.
        #
        # Two further consequences, both fixed here:
        #
        # 1. The removal filtered a whole section by the shared key, so it took
        #    every row carrying it rather than the one being replaced. That was
        #    invisible only because the dedup had already stopped the others
        #    from being appended. It now keys on the row's `id`.
        # 2. The key spans tiers, so the removal reached ACROSS sections — the
        #    tier-3 award above was appended to `awards` and then deleted by a
        #    tier-5 manager market. The name key carries `market_tier`, so
        #    cross-tier collisions cannot happen at all now.
        #
        # The deletions were also invisible to the envelope: `section_counts`
        # is derived from `sections` after this loop and `total` is
        # `shown + resolved_skipped`, so canonically-deleted rows were
        # subtracted before anything counted them (ruling 025 clause 3).
        dedup_key = _normalize_futures_dedup_key(market)
        existing = seen_dedup.get(dedup_key)
        if existing is not None:
            if len(outcomes_data) <= len(existing["top_outcomes"]):
                continue
            # Replace the thinner row — and remove THAT ROW, by id.
            old_section = existing["section"]
            sections[old_section] = [
                m for m in sections[old_section] if m["id"] != existing["id"]
            ]
        seen_dedup[dedup_key] = market_data

        sections[section].append(market_data)

    # Sort within each section by market importance
    for section_name, items in sections.items():
        items.sort(key=lambda m: (
            -(m.get("market_tier") or 99),
            -(m.get("outcome_count") or 0),
        ))

    # Remove empty sections
    sections = {k: v for k, v in sections.items() if v}

    # ── Alex's 2026-08-11 amendment: the games rails ──
    #
    # "League pages include an UPCOMING GAMES rail and a RECENT RESULTS rail — event
    # cards, the product's richest and freshest content. No new pipeline; events
    # already exist." They are served from THIS route rather than fetched separately
    # by the page, because the tier is declared here (ruling 021) and a census that
    # counts content the page sourced elsewhere can silently diverge from what the
    # reader actually sees.
    #
    # `events` has no sport_key column, so the league scope is a join through
    # `sports` (memory: project_events_no_sport_key). Guarded like every optional
    # section on the team page: a failure here degrades the rails, never the page.
    upcoming_games: list[dict] = []
    recent_results: list[dict] = []
    unreported_games: list[dict] = []
    more_games = False
    more_results = False
    more_unreported = False
    try:
        # #3677: a tour's own tournaments are registered as their OWN sport keys,
        # so `Sport.key == 'tennis_atp'` — correct as a predicate, and the reason
        # nobody looked at it — could not see the US Open. Measured 2026-09-06:
        # 245 US Open matches under `tennis_atp_us_open`/`tennis_wta_us_open` were
        # on neither tour page for the whole fortnight, while the two pages filled
        # instead with the midnight-stamped surname-only rows of #2878 (191 + 115
        # in 7 days), which DO carry the bare tour key. The page looked populated,
        # which is why three LOOK passes read it as fine.
        #
        # Resolved from the rows that exist, not from config: `sports` is ~101
        # rows and this runs once per league BUILD (cached), so it is one small
        # query, and a tournament key that has never been minted cannot widen the
        # scope. Opt-in is declared per league — see
        # `TOUR_LEAGUES_INCLUDING_TOURNAMENTS` for why a bare prefix rule would
        # have merged the women's Bundesliga into the men's page.
        #
        # 🔴 ONLY tournaments with rows in the rails' own window, and that clause
        # is load-bearing rather than tidy. Measured on production 2026-09-06
        # with `EXPLAIN (ANALYZE, BUFFERS)`, reading the ROOT node's block count
        # (every node's counter already includes its children — summing them
        # inflates the answer ~4x and invents a plan regression that is not
        # there):
        #
        #     upcoming rail, tennis_atp alone                 702 blocks   394 ms
        #     upcoming rail, tennis_atp_us_open alone       8,689          581 ms
        #     upcoming rail, both                           9,390          932 ms
        #
        # 702 + 8,689 = 9,391. The widened scope costs EXACTLY what reading the
        # US Open's own rows costs and not one block more — the plan does not
        # degrade, and a merge of two separate statements would pay the identical
        # total. That is the price of the content, so it is worth paying.
        #
        # What is NOT worth paying: `tennis_atp` has 20 registered tournament
        # keys and 19 of them are last season's. The scope is a nested loop over
        # the matching `sports` rows and the BitmapOr over `ix_events_status_
        # commence` (~409k index rows, ~584 blocks) is rebuilt on EVERY loop, so
        # each dead key costs its ~600 blocks to contribute nothing. Pruning to
        # the tournaments in play is what keeps this additive instead of linear
        # in the size of the tour's history.
        #
        # `startswith(autoescape=True)`: `_` is a single-character wildcard in
        # LIKE and every sport key is full of them (gotcha #45's shape). The SQL
        # prefix is only a cheap prefilter — `tour_scope_sport_keys` remains the
        # authority on membership, so the `<parent>_` boundary is decided in one
        # pure, unit-tested place rather than half here and half in SQL.
        _also_keys: list[str] = []
        if sport_key in TOUR_LEAGUES_INCLUDING_TOURNAMENTS:
            _in_play = await asyncio.wait_for(
                db.execute(
                    select(Sport.key).where(
                        Sport.key.startswith(f"{sport_key}_", autoescape=True),
                        exists().where(
                            and_(
                                Event.sport_id == Sport.id,
                                Event.commence_time
                                > now - timedelta(days=RESULTS_LOOKBACK_DAYS),
                            )
                        ),
                    )
                ),
                timeout=10,
            )
            _also_keys = tour_scope_sport_keys(sport_key, _in_play.scalars().all())[1:]
        # #8700: a league whose games are split across its SEASON-VARIANT key
        # (`icehockey_nhl_preseason`: the Odds API half, holding the sportsbook
        # price) reads that key too, so `_folded_upcoming`/`_folded_past_rails`
        # see both halves and elect the anchored row with the price unioned on.
        # Scoped to the parent key alone, 40 of 40 NHL preseason games served the
        # unpriced half. Same in-window pruning as the tour lookup above, so a
        # variant out of season adds nothing and the rails compile the measured
        # `sports.key = :key` statement; only a declared league pays the lookup.
        _variant_keys: list[str] = []
        _variant_candidates = season_variant_rail_keys(sport_key)
        if _variant_candidates:
            try:
                _v_in_play = await asyncio.wait_for(
                    db.execute(
                        select(Sport.key).where(
                            Sport.key.in_(_variant_candidates),
                            exists().where(
                                and_(
                                    Event.sport_id == Sport.id,
                                    Event.commence_time
                                    > now - timedelta(days=RESULTS_LOOKBACK_DAYS),
                                )
                            ),
                        )
                    ),
                    timeout=10,
                )
                _variant_keys = sorted(_v_in_play.scalars().all())
            except Exception:
                # The fold improves the rails; it is never a precondition for
                # having them. `sport_key` is a path parameter and is not logged
                # (notice 32, `py/log-injection`).
                logger.exception(
                    "league rails: season-variant lookup failed; "
                    "serving the parent key only"
                )
            _also_keys = [*_also_keys, *_variant_keys]
        # #3872: an opted-in rail looks past its cap so the share below has
        # something to share. Every other league passes 0 and compiles the exact
        # statement it compiled before.
        _is_feeder = RAIL_COMPETITION_SHARE_LEAGUES.get(sport_key)
        _games_q = upcoming_games_query(
            sport_key,
            now,
            also_sport_keys=_also_keys,
            scan_depth=RAIL_COMPETITION_SCAN_DEPTH if _is_feeder else 0,
            fold_headroom=UPCOMING_TWIN_FOLD_HEADROOM,
        )
        _results_q = recent_results_query(sport_key, now, also_sport_keys=_also_keys)
        if _variant_keys:
            # #8700: a variant-scoped results rail holds each game twice until
            # the fold, so it gets the headroom the upcoming rail has (#5496) —
            # without it eight slots fold down to four games. `.limit()` REPLACES
            # the outer LIMIT only; the fence's inner statement is untouched, and
            # every league without a variant in play keeps the measured statement
            # (and the builder's text, which `league_rails_fence_mutations` pins).
            _results_q = _results_q.limit(RESULTS_LIMIT + 1 + RESULTS_LIMIT)
        _unreported_q = unreported_games_query(sport_key, now, also_sport_keys=_also_keys)
        _g = await asyncio.wait_for(db.execute(_games_q), timeout=10)
        _g_events = list(_g.scalars().all())
        # ── #6568 acceptance 2: a fight already fought is not an upcoming one ──
        #
        # `upcoming_games_query` selects on `commence_time > now`, and on an
        # unanchored Kalshi-minted row that column holds the contract's
        # EXPIRATION instant rather than a start (gotcha #14). Measured on
        # production 2026-09-16: four of this page's eight upcoming boxing cards
        # were September 3 fights, advertised on September 17, because Kalshi
        # hangs a combat card's settlement backstop ~14 days out.
        #
        # Two steps and they are one thought. Correcting the row to the date the
        # venue's own ticker names is what makes the rail's own filter true
        # again; dropping the rows that correction moves into the past is that
        # filter being applied to the corrected value instead of the stored one.
        # Re-dating without dropping would print a September 3 card under
        # "Upcoming", which is a different lie rather than one fewer.
        #
        # Deliberately BEFORE `_folded_upcoming` and before the cap and the
        # competition share, for #5496's reason: everything below counts rows,
        # and a fixture that is not upcoming must not be counted as availability
        # the reader never gets — including by `_more_games`.
        #
        # ONLY rows this correction moved are dropped. The stamp is the test, not
        # "is it in the past": a row that is past for any other reason is some
        # other rule's business and this one leaves it exactly where it was.
        #
        # The rail does not empty — measured before building, because a rule that
        # removes rows owes that check: `/api/leagues/boxing_boxing` keeps its
        # four real September 19 fights and `upcoming_games_has_more`.
        try:
            if await recover_kalshi_expiration_starts(db, _g_events):
                _g_events = [
                    _e for _e in _g_events
                    if still_upcoming_after_recovery(_e, now)
                ]
        except Exception:  # noqa: BLE001 — see the gotcha #42 note below
            # The correction improves the rail and is never a precondition for
            # having one.
            #
            # NOTHING IS INTERPOLATED, and that is not caution — CodeQL caught
            # the first version of this line. `sport_key` is a path parameter,
            # so a log carrying it is `py/log-injection` at medium severity,
            # which notice 32 refuses. This file already declines to interpolate
            # it twice (the competition-share log and the market-born drain
            # below) and its sibling `except` logs a bare message for exactly
            # this reason. The traceback names the league anyway.
            logger.exception(
                "league upcoming: kalshi expiration recovery failed; "
                "serving the stored kick-offs"
            )
        # ── #5496: one fixture may not take two slots ──
        #
        # First, because everything below counts rows: `_more_games`, the
        # competition share and the cap all have to be counting GAMES. Folding
        # after any of them would let a duplicate be counted as availability the
        # reader never gets.
        _g_events = _folded_upcoming(_g_events)
        # ── #3872: one competition may not take the whole rail ──
        #
        # Measured on production 2026-09-08, mid-US-Open: twelve Challenger
        # matches at Phan Thiet and Shanghai were on court while the Slam's
        # semi-finals were still hours away, so live-first correctly handed the
        # ATP page all eight slots to the Challengers and the fifteen rows the
        # reader came for — Tiafoe–Michelsen, six US Open doubles,
        # Shelton–Alcaraz, Zverev, Khachanov — got none of them.
        #
        # `more_games` is taken from the FULL candidate list, before the share
        # picks from it: the question "are there more games?" is about the
        # league, not about which of them this rail elected to show.
        #
        # 🔴 Applied HERE and not inside `_format_all`, so the team lookup, the
        # formatter and every downstream reader still see at most the cap. The
        # deeper scan is a selection input and must not become a payload.
        _more_games = len(_g_events) > UPCOMING_GAMES_LIMIT
        if _is_feeder and len(_g_events) > 1:
            try:
                _groups = await _event_rail_groups(
                    db, [e.id for e in _g_events], is_feeder=_is_feeder
                )
                _g_events = equal_share_by_competition(
                    _g_events,
                    limit=UPCOMING_GAMES_LIMIT,
                    competition_of=lambda e: _groups.get(e.id),
                    yields=_yields_to_singles,
                )
            except Exception:
                # Chrome, not content (gotcha #42): a rail that cannot read its
                # competitions is still a rail. Fall back to the clock's order.
                #
                # 🔴 The league is NOT interpolated, and that is deliberate.
                # `sport_key` is a path parameter, so a new log line carrying it
                # is a `py/log-injection` finding (CodeQL called this one a
                # medium-severity security vulnerability on the first push, and
                # notice 32 refuses those). The neighbouring log calls do carry
                # it and are not flagged only because they are untouched lines;
                # inheriting a convention is not the same as it being safe.
                # `logger.exception` prints the traceback, and the branch is
                # reachable for exactly the two keys in
                # `RAIL_COMPETITION_SHARE_LEAGUES`, so the count identifies the
                # call as well as the key would.
                logger.exception(
                    "league page: competition share failed over %d candidates",
                    len(_g_events),
                )
                _g_events = _g_events[:UPCOMING_GAMES_LIMIT]
        _r = await asyncio.wait_for(db.execute(_results_q), timeout=10)
        _r_events = list(_r.scalars().all())
        _u = await asyncio.wait_for(db.execute(_unreported_q), timeout=10)
        # #5602: admitted anchored-first (`unreported_anchor_rank`), read in
        # kick-off order from here on.
        _u_events = list(_u.scalars().all())
        _u_events = _kickoff_order(_u_events)

        # ── #6346: a row whose kick-off was never a kick-off is not "late" ────
        #
        # The EPL page printed "Liverpool — Manchester United · No result
        # reported" for a match that has not been played, beside three more.
        # Four of the five are not fixtures at all: they were minted from
        # `KXEPLH2HFINISH-*` — "Who Will Finish Higher", a question about final
        # league-table position over the whole season, which has no kick-off
        # because there is no game.
        #
        # This rail admits a row whose kick-off passed with nothing reported. A
        # row stamped `commence_time = now` at creation satisfies that FOREVER,
        # and more strongly every day, so it can never age off on its own.
        # `commence_time_was_never_a_kickoff` carries the measurement and the
        # refusals that keep #3211's US Open population on the page.
        #
        # 🔴 FIRST, BEFORE ANY OTHER STAGE TOUCHES THESE ROWS, AND THAT
        # PLACEMENT IS THE WHOLE FIX. `kalshi_occurrence_start` recovers a
        # served kick-off by subtracting Kalshi's expected-expiration pad, in
        # place, via `set_committed_value`. On a fabricated stamp it does not
        # decline — it reads the fiction as an expiration and derives a kick-off
        # three hours before it, so by the time the rails are folded the row no
        # longer sits anywhere near its own `created_at` and this predicate
        # answers False on the very rows it was written for. Measured while
        # building this: placed after the fold it withheld 0 of 5; placed here,
        # 5 of 5. A serve-time repair that rebuilds the value a check reads is
        # invisible to that check.
        #
        # ONLY this rail. A row that is genuinely live or genuinely finished is
        # none of this function's business.
        #
        # Python rather than SQL, deliberately: the predicate compares two
        # columns of different tz-awareness and reads sub-minute precision,
        # neither of which survives the round trip through both dialects this
        # route is exercised on. The list is bounded by `UNREPORTED_LIMIT`, so
        # it is a handful of pure calls over columns the rows already hold.
        if _u_events:
            try:
                _invented = {
                    e.id for e in _u_events if commence_time_was_never_a_kickoff(e)
                }
                if _invented:
                    _u_events = [e for e in _u_events if e.id not in _invented]
                    # 🔴 The league is NOT interpolated, for the reason the
                    # competition-share log above records: `sport_key` is a path
                    # parameter, so a NEW log line carrying it is a
                    # `py/log-injection` finding and notice 32 refuses those.
                    # The withheld row ids are integers off the database and
                    # identify the page better than the key would.
                    logger.info(
                        "league page unreported rail: %d row(s) withheld, "
                        "commence_time is the poll clock (%s)",
                        len(_invented),
                        sorted(_invented)[:20],
                    )
            except Exception:  # noqa: BLE001 — see the gotcha #42 note above
                logger.exception(
                    "league page: invented-kickoff gate failed; serving the "
                    "unreported rail unfiltered"
                )

        # ── #5746: a finished game may not also be waiting for its score ──
        #
        # Folded ACROSS the two past rails in one call, with the upcoming rail
        # as read-only context. Placed here because it needs all three lists and
        # must run before `more_results`/`more_unreported` and the caps below
        # count rows — a duplicate must not be counted as availability the
        # reader never gets, which is `_folded_upcoming`'s ordering argument
        # applied to the rails that did not have it.
        # #5532: the upcoming rail is reassigned too. It is shortened by exactly
        # one shape — a row whose fixture `_r_events` is already printing as a
        # finished card — and the reassignment must land BEFORE `_team_names`,
        # `_tag_folded_rows` and the formatter below, which are the readers that
        # would otherwise put the dropped duplicate back on the page.
        # #5802: the Finals the results rail's row cap hides. Bounded by the
        # unreported rail's own kickoff instants (at most `UNREPORTED_LIMIT + 1`
        # of them) and skipped entirely when that rail is empty, which is the
        # common case for every league that reports its scores.
        _off_page_finals: list = []
        _instants = sorted({e.commence_time for e in _u_events if e.commence_time})
        if _instants:
            try:
                _f = await asyncio.wait_for(
                    db.execute(
                        finals_behind_the_results_cap_query(
                            sport_key, now, _instants, also_sport_keys=_also_keys
                        )
                    ),
                    timeout=10,
                )
                _off_page_finals = list(_f.scalars().all())
            except Exception:
                # Gotcha #42, and the same trade the fold itself makes: this
                # query improves the page and is never a precondition for
                # having one. Losing it restores the pre-#5802 behaviour.
                logger.exception(
                    "league page: off-page Final lookup failed over %d instants",
                    len(_instants),
                )
        _r_events, _u_events, _g_events = _folded_past_rails(
            _r_events, _u_events, _g_events, _off_page_finals
        )

        # ── #7345: on a football page, a Final a day away refutes the card ──
        #
        # The fold above is exact-minute, and an Odds API row stamped a day off
        # its real kickoff is never at its Final's minute. `/sport/football/ncaaf`
        # printed "No result reported · Sep 19" over Texas Tech–Houston, a game
        # ESPN has as 28–26. Football only (`weekly_fixture_final_window`), and
        # only id-less, scoreless rows, so nothing is issued on any other page
        # or on a rail without such a row.
        _weekly_window = weekly_fixture_final_window(sport_key)
        _weekly_subjects = (
            [e for e in _u_events if _is_id_less_and_scoreless(e) and e.commence_time]
            if _weekly_window is not None
            else []
        )
        if _weekly_subjects:
            try:
                _wf = await asyncio.wait_for(
                    db.execute(
                        weekly_finals_near_unreported_query(
                            sport_key,
                            now,
                            _weekly_subjects,
                            _weekly_window,
                            also_sport_keys=_also_keys,
                        )
                    ),
                    timeout=10,
                )
                _u_events = refuted_by_a_weekly_final(
                    _u_events, list(_wf.scalars().all()), _weekly_window
                )
            except Exception:
                # Gotcha #42: this improves the page and is never a
                # precondition for having one. Losing it restores today's rail.
                logger.exception(
                    "league page: weekly-final lookup failed over %d row(s)",
                    len(_weekly_subjects),
                )

        # ── #6345: the list may not advertise a row the detail route disowns ──
        #
        # LaLiga's "unreported games" printed `Celta Fortuna v Eibar` (event
        # 15308951). Tapping it landed the reader on a DIFFERENT event —
        # 15306978, `Celta Fortuna v SD Eibar` — because `/api/events/15308951`
        # has folded it since Q050. The list and the detail route disagreed
        # about whether the card was a fixture at all.
        #
        # This is #6231's complaint on an uncovered sibling surface, not a new
        # class: `market_born_duplicates_on_page` is the SET form, built for
        # exactly this, and `search_events` and the event page have both called
        # it since 2026-09-02. The league list never did.
        #
        # 🔴 The twin fold above cannot reach these rows and that is structural,
        # not a tuning gap: it needs BOTH rows on the page, and here the
        # canonical row is a Segunda fixture the LaLiga rails never select. The
        # verdict is id-keyed and needs neither.
        #
        # AFTER the fold, deliberately, and the opposite order from #6346's gate
        # above — which must run BEFORE it. The fold may recover a Kalshi row's
        # kick-off and elect a survivor; this removes what is left over, and
        # running it first would hand the fold a page it had not finished
        # reasoning about.
        #
        # It suppresses and does not fold, and refusal 5 is why that loses
        # nothing: a row qualifies only if it holds no markets, no score and no
        # `completed_at`. There is nothing on these rows to carry anywhere —
        # a card that could never be filled in is the reader's complaint.
        #
        # Costs nothing on the ordinary page: the candidate gate is pure and
        # excludes every scored, completed or schedule-timed row, so no query is
        # issued at all unless a market-born row is actually on a rail. All
        # three rails are bounded by their own SQL limits (at most
        # `UPCOMING_GAMES_LIMIT + 1 + scan depth + fold headroom`,
        # `RESULTS_LIMIT + 1` and `UNREPORTED_LIMIT + 1`), so the set handed over
        # is a few dozen ids at worst.
        _page_rows = [*_g_events, *_r_events, *_u_events]
        if _page_rows:
            try:
                _drained = await asyncio.wait_for(
                    market_born_duplicates_on_page(db, _page_rows), timeout=10
                )
                if _drained:
                    _g_events = [e for e in _g_events if e.id not in _drained]
                    _r_events = [e for e in _r_events if e.id not in _drained]
                    _u_events = [e for e in _u_events if e.id not in _drained]
                    # The league is NOT interpolated: `sport_key` is a path
                    # parameter and a new log line carrying it is a
                    # `py/log-injection` finding (see the competition-share log
                    # above). The ghost→canonical pairs identify the page.
                    logger.info(
                        "league page market-born drain: %d ghost row(s) "
                        "suppressed (%s)",
                        len(_drained),
                        list(_drained.items())[:20],
                    )
            except Exception:  # noqa: BLE001 — see the gotcha #42 note above
                logger.exception(
                    "league page: market-born drain failed; serving the "
                    "undrained page"
                )

        # #7345: "No result reported · Sep 12" for Arkansas State v South
        # Alabama, a listing both of whose teams hold an ESPN-linked final at
        # that kick-off against other opponents. Same set form, same belt.
        _page_rows = [*_g_events, *_r_events, *_u_events]
        if _page_rows:
            try:
                _refuted = await asyncio.wait_for(
                    same_instant_refuted_on_page(db, _page_rows), timeout=10
                )
                if _refuted:
                    _g_events = [e for e in _g_events if e.id not in _refuted]
                    _r_events = [e for e in _r_events if e.id not in _refuted]
                    _u_events = [e for e in _u_events if e.id not in _refuted]
                    logger.info(
                        "league page same-instant refutation: %d listing(s) "
                        "suppressed (%s)",
                        len(_refuted),
                        list(_refuted.items())[:20],
                    )
            except Exception:  # noqa: BLE001 — gotcha #42
                logger.exception(
                    "league page: same-instant refutation failed; serving "
                    "the page"
                )

        # UX-P074 (#1860): colours and logos for the SHARED event card, fetched
        # ONCE for both rails. `_build_team_lookup` is the same in-memory-cached
        # helper the events and feed routes use (a ~500-row table, 5-minute TTL),
        # so this is one small query at worst and zero at best — not N per game.
        # getattr, because this loop runs OUTSIDE the per-item guard below: a row
        # that cannot answer for its own team names would otherwise take both
        # rails down from here, one statement before the guard that exists to
        # stop exactly that (gotcha #42).
        _team_names: list[str] = []
        for _e in (*_g_events, *_r_events, *_u_events):
            for _n in (
                getattr(_e, "home_team_name", None),
                getattr(_e, "away_team_name", None),
            ):
                if _n:
                    _team_names.append(_n)
        _teams: dict = {}
        if _team_names:
            try:
                _teams = await asyncio.wait_for(
                    _build_team_lookup(db, _team_names), timeout=10
                )
            except Exception:
                # Chrome, not content: a game with no logo is still a game.
                logger.exception("league page: team lookup failed for %s", sport_key)

        # ── #5853: a card may not lose the number the row it suppressed held ──
        #
        # ONE lookup for all three rails, placed after both name folds so the
        # two compose (see `_tag_folded_rows` for why that order is the only one
        # that works) and before the formatter, which is the only reader.
        from app.utils.unified_game_read import load_unified_game_reads

        _all_rail_events = [*_g_events, *_r_events, *_u_events]
        _unified_rails = await load_unified_game_reads(
            db,
            _all_rail_events,
            sport_key=sport_key,
            collapse_in_page=False,
            include_same_league_external=True,
            include_odds=True,
            fold_card_fn=_tag_folded_rows,
            fault_tolerant_external=True,
            fault_tolerant_odds=True,
        )

        def _format_all(events: list) -> list[dict]:
            out: list[dict] = []
            for _e in events:
                try:
                    _read = _unified_rails.by_id.get(int(_e.id))
                    out.append(
                        _format_game_brief(
                            _e,
                            sport_key,
                            _teams,
                            three_way_books=_read.three_way_books if _read is not None else None,
                            unified_read=_read,
                        )
                    )
                except Exception:
                    logger.exception(
                        "league page: game %s failed to format for %s",
                        getattr(_e, "id", "?"),
                        sport_key,
                    )
            return out

        _grows = _format_all(_g_events)
        _grows = _order_upcoming_briefs(_grows)
        # `or _more_games` (#3872): the share hands back at most the cap, so the
        # +1 that used to declare "there are more" is gone by the time we get
        # here. The count taken from the full candidate list above still knows.
        more_games = len(_grows) > UPCOMING_GAMES_LIMIT or _more_games
        upcoming_games = _grows[:UPCOMING_GAMES_LIMIT]

        _rrows = _format_all(_r_events)
        more_results = len(_rrows) > RESULTS_LIMIT
        recent_results = _rrows[:RESULTS_LIMIT]

        _urows = _format_all(_u_events)
        more_unreported = len(_urows) > UNREPORTED_LIMIT
        unreported_games = _urows[:UNREPORTED_LIMIT]

        # ── #6739: the rail stops denying a result the venue already named ──
        #
        # ONE call for all three rails, after the caps, so the read is sized to
        # the cards that will actually be drawn rather than to the +1 candidate
        # lists. Measured through the routes themselves on production
        # 2026-09-18 23:5xZ: of the six `unreported_games` rows `tennis_atp`
        # served, SIX carried a venue winner on their own detail payload —
        # "Schoolkate wins", "Mikrut wins" — while the card on this page read
        # "No result reported · Sep 18". `tennis_wta` 5 of 6, `boxing_boxing`
        # 6 of 6, and three other leagues 0 of 6, which is the honest shape: the
        # sentence appears where the venue graded and nowhere else.
        #
        # ALL THREE RAILS, AND THE GATE — NOT THE RAIL — DECIDES. `suspended`
        # rows reach the results rail too (`RECENT_RAIL_STATUSES`), and they
        # print the same sentence there. Scoping this to `unreported_games`
        # because that is the rail the defect was photographed on would pin one
        # card and leave its sibling saying the opposite thing on the same page.
        #
        # Guarded and timed out like the drain and the team lookup above
        # (gotcha #42): the sentence is an addition to a card, so a failed read
        # must cost the reader that sentence and nothing else. The rails block's
        # own `except` would take all sixteen games with it.
        _settlement_rows = [*upcoming_games, *recent_results, *unreported_games]
        if _settlement_rows:
            try:
                await asyncio.wait_for(
                    _attach_venue_settlement(
                        db,
                        [*_g_events, *_r_events, *_u_events],
                        _settlement_rows,
                        now,
                    ),
                    timeout=10,
                )
            except Exception:  # noqa: BLE001 — see the gotcha #42 note above
                logger.exception(
                    "league page: venue-settlement attach failed; rails keep "
                    "their current sentence"
                )
            try:
                _prematch_absorbed_ids = {
                    eid: list(read.absorbed_ids)
                    for eid, read in _unified_rails.by_id.items()
                    if read.absorbed_ids
                }
                await asyncio.wait_for(
                    _attach_settled_prematch_odds(
                        db,
                        [*_g_events, *_r_events, *_u_events],
                        _settlement_rows,
                        _unified_rails.folded_card_map,
                        _prematch_absorbed_ids,
                    ),
                    timeout=10,
                )
            except Exception:  # noqa: BLE001 — gotcha #42: never fail the league page
                logger.exception(
                    "league page: settled prematch odds attach failed; cards fall back "
                    "to opening_odds"
                )

        # ── #11295: the projected final the game's own page already serves ──
        #
        # Upcoming rail only, after the cap, so the read is at most
        # UPCOMING_GAMES_LIMIT ids. Last DB read in this block on purpose: a
        # failed statement here can only cost the cards their pair. Same
        # guard and bound as the settlement attach above (gotcha #42).
        if upcoming_games:
            try:
                await asyncio.wait_for(
                    _attach_card_projected_pairs(db, _g_events, upcoming_games),
                    timeout=10,
                )
            except Exception:  # noqa: BLE001 — see the gotcha #42 note above
                logger.exception(
                    "league page: projected-pair attach failed; cards keep no pair"
                )
            _withhold_sat_out_projections(
                _g_events, upcoming_games, _unified_rails.by_id
            )

        # ── #11296: a finished card's pregame projection ──
        #
        # Results rail only, after the cap, so the read is at most
        # RESULTS_LIMIT ids. After #11295's attach, separately: each is an
        # addition to a card, and neither may cost the other. Same guard and
        # bound (gotcha #42).
        if recent_results:
            try:
                await asyncio.wait_for(
                    _attach_pregame_projections(db, _r_events, recent_results),
                    timeout=10,
                )
            except Exception:  # noqa: BLE001 — see the gotcha #42 note above
                logger.exception(
                    "league page: pregame-projection attach failed; cards keep none"
                )
    except Exception:
        logger.exception("league page: games rails failed for %s", sport_key)

    # ── UX-P062 (#1743, epic #1741): the entity envelope (spec §7) ──
    #
    # Spec §2 / ruling 021: the TIER is a typed backend field. The moment web and
    # SwiftUI each count arrays to pick a layout, the same league renders as a map
    # on one and an answer on the other, and the parity bug is unfindable because
    # both clients are "correct". Counts come from the SHARED resolver and are never
    # reimplemented here — a second count is a second policy, and the histogram
    # would then predict a tier the page does not render.
    # The census is a SUPERSET of the rendered card sections, because two kinds of
    # content are rendered by something other than a card list (Alex's amendment):
    #   `championship` — rendered as the GRID, the page's centerpiece
    #   `games`        — rendered as the upcoming-games rail
    # Both are real content a reader sees, so both earn their place in the count.
    #
    # RECENT RESULTS are deliberately NOT a census section: settled content feeds
    # the RECORD, never the answer count (doctrine A4, which the kernel encodes —
    # settled rows resolve to zero answers, so a results "section" could never be
    # populated without changing the resolver). They arrive as `record_n`, which is
    # what the receipts strip is for (spec §5.3). Stated here because it is the one
    # clause of the amendment that does not resolve mechanically.
    census_sections = dict(sections)
    if championship_census:
        census_sections["championship"] = championship_census
    if upcoming_games:
        census_sections["games"] = [
            {
                "id": f"game:{g['id']}",
                # A game with no blended number is not an answer — it is a fixture.
                # Shaping it this way lets the ONE resolver make that call, instead
                # of this route inventing a second rule about what counts.
                "top_outcomes": [{"probability": g["home_win_probability"]}],
            }
            for g in upcoming_games
        ]

    # #3964 (defect 2) — A MARKET WITH NO OUTCOMES IS NOT A CARD ANYWHERE.
    #
    # The census above counts what the LEAGUE HAS and must keep counting it: the
    # tier resolver's world does not change here, deliberately, because a page's
    # chrome is a statement about the league and not about today's serialization.
    # What follows decides what the PAYLOAD CARRIES, and those are different
    # questions — `census_sections` holds the original lists (the copy above is
    # shallow, and the rebuild below makes new ones), so the resolver sees
    # exactly what it saw before this clause existed.
    #
    # A row whose `top_outcomes` is empty draws nothing on any client. Every card
    # this section can route to opens by returning null on an empty field
    # (`PropGroupCard`, `AwardCard`, `SeriesCard`), so the row is not "a card the
    # reader might not like" — it is bytes that cannot become a card. Serving it
    # is what let `/sport/boxing/boxing` print `UPCOMING MATCHES (10)` over empty
    # space: ten of twelve `matches` rows carried `outcome_count: 0` and the
    # header counted what the section was HANDED.
    #
    # 533ff05d stopped the web header outliving its cards. This stops the rows
    # arriving, which is the half that reaches EVERY client — the iOS app decodes
    # the same `sections` off `/api/leagues/{key}` and never saw that fix.
    #
    # #3980 — AND NEITHER IS A CARD WHOSE EVERY OUTCOME IS PRICELESS. Same rule,
    # one step along: six fighters, six em-dashes and a `+13 more`, ranked `#1`..
    # `#6` by a basis the card never shows. `is_unpriced_card` is the predicate
    # `/api/hub/tennis` has always used for this; the league route counted its
    # rows as `unpriced` and served them anyway, which is why `shown + dropped`
    # exceeded `total` in twelve sections. Settled rows and any card with at least
    # one price are kept — see the helper for why both are deliberate.
    #
    # The drop is DECLARED, never silent (spec §4, and the same rule the price
    # skip already obeys): `no_outcomes` is its own counter with its own name, so
    # "we had nothing to draw" can never be read as "the league had nothing".
    sections, no_outcome_dropped, unpriced_dropped = _drawable_sections(
        sections, now=now
    )

    tiering = resolve_entity_tier(
        census_sections,
        now=now,
        # A league in SPORT_HIERARCHY is a real entity; an unrecognised key is not a
        # page at all. That is the generation gate, and it is an IDENTITY question,
        # not a density one.
        entity_is_real=sport_key in _REGISTERED_SPORT_KEYS,
        # Settled games are the league's receipts. This is what makes a registered
        # league with zero live answers a legitimate T0 PAGE (a statement with a
        # record on it) rather than a generation-gate 404.
        # #3211: `unreported_games` is deliberately NOT added in. A match nobody
        # reported is not a receipt — it is the absence of one — and counting it
        # would let a league with no results at all claim a record it does not
        # have. Same reasoning as the settled-only census clause above.
        record_n=len(recent_results),
        next_event_count=len(upcoming_games),
        season_known=False,
    )

    # Per-section total/shown/dropped. The key set is the UNION of what survived and
    # what was skipped on price: a section whose every row was skipped vanished from
    # `sections` entirely, and reporting nothing about it is precisely the silent
    # truncation clause 3 forbids.
    section_counts: dict[str, dict[str, int]] = {}
    for name in (
        set(tiering["per_section"])
        | set(resolved_skipped)
        | set(no_outcome_dropped)
        | set(unpriced_dropped)
    ):
        s = tiering["per_section"].get(
            name, {"total": 0, "answers": 0, "unpriced": 0, "settled": 0}
        )
        skipped = resolved_skipped.get(name, 0)
        no_outcomes = no_outcome_dropped.get(name, 0)
        unpriced_gone = unpriced_dropped.get(name, 0)
        section_counts[name] = {
            # `total` is what we HAD before the price skip, so "showing X of Y" is
            # true about the league rather than true about the leftovers.
            "total": s["total"] + skipped,
            # #3964: `shown` is what this section SERVES, so the rows that carry
            # no outcomes come off it. It read `s["total"]` — the census total,
            # every row the league has — which is how `matches` on
            # `/api/leagues/boxing_boxing` published `{total: 12, shown: 12,
            # dropped: 10}`: twelve rows called shown, ten of them undrawable,
            # and `shown + dropped` exceeding `total` by the size of the lie.
            #
            # #3980 takes the unpriced cards off it too, for the same reason and
            # by the same subtraction — they are now dropped from the payload, so
            # counting them as `shown` would re-open the hole one step along. With
            # both terms off, `shown + dropped == total` holds identically for
            # every section the payload SERVES. It cannot hold for the two
            # census-only sections (`championship` is rendered by the grid,
            # `games` is synthesized from fixtures); neither is in `sections` and
            # neither ever loses a row here, so both keep the counts they had.
            "shown": s["total"] - no_outcomes - unpriced_gone,
            "dropped": s["unpriced"] + skipped,
            "answers": s["answers"],
            # Named separately from `dropped` because the reasons are not
            # interchangeable: `unpriced` is a row we HAVE and cannot price,
            # `no_outcomes` is a row with nothing under it at all. Merging them
            # would hide an ingest gap inside a pricing statistic.
            "no_outcomes": no_outcomes,
        }

    total_skipped = sum(resolved_skipped.values())
    pool_counts = dict(tiering["pool_counts"])
    pool_counts["dropped"] = pool_counts["dropped"] + total_skipped

    response = {
        "sport_key": sport_key,
        "sections": sections,
        "total_markets": sum(len(v) for v in sections.values()),
        # Alex's amendment. The cap is DECLARED, not silent: `has_more` says there
        # is more behind it (spec §4 — an uncounted cap reads as coverage).
        "upcoming_games": upcoming_games,
        "upcoming_games_has_more": more_games,
        "recent_results": recent_results,
        "recent_results_has_more": more_results,
        # #3211 — its own key, its own declared cap. NOT folded into
        # `recent_results`: these rows sort above every Final and would have
        # taken all eight of its slots (see `unreported_games_query`).
        "unreported_games": unreported_games,
        "unreported_games_has_more": more_unreported,
        "record_n": len(recent_results),
        "tier": tiering["tier"],
        "pool_counts": pool_counts,
        "section_counts": section_counts,
        # #3389. `now` is the build's own logical clock — the instant every rail
        # above was read as of — so this dates the CONTENT, not the moment the
        # dict was assembled or the moment it was served. A banked payload that
        # stamps serve time answers a different question than the one the reader
        # is asking (memory: banked_pass_endpoint_stamps_serve_time), and the
        # question here is "how far behind the game is this copy".
        "built_at": now.isoformat(),
    }

    # Ruling 025's vocabulary, never live/stale_ok/unavailable (register E10).
    # A freshly built response with nothing AT ALL in it is EMPTY — a real
    # state, and a different one from the degraded reads stamped on the cache
    # and timeout paths, which is the whole point of declaring it. "Nothing"
    # has to include the games rails, or a league mid-season with a full
    # schedule and no futures would declare itself empty.
    #
    # #3211: `unreported_games` counts too. A league whose entire visible
    # fortnight is matches nobody reported has content — that is exactly
    # what the tennis pages were during the US Open — and calling that page
    # EMPTY would be the same claim of absence this issue exists to remove,
    # made one level up in the envelope.
    #
    # #3245: this asks the mirror-write guard's OWN predicate rather than
    # restating its rail list. When the two were written out separately they
    # drifted the moment #3211 landed; sharing the function is what stops it
    # happening again.
    response["availability"] = (
        AVAILABILITY_EMPTY if is_empty_league(response) else AVAILABILITY_FRESH
    )

    return response


# ---------------------------------------------------------------------------
# UX-P180 (#2167) — the hub's OWN matches source
# ---------------------------------------------------------------------------
#
# `build_hub` filled its `matches` section from `get_league_futures`, which
# filters `FuturesMarket.event_id.is_(None)`. That filter is correct for a
# futures/awards list and exactly wrong for a matches rail, because **a real
# match is precisely a market that HAS an event_id**. The rail could therefore
# only ever show the head-to-heads the matcher FAILED to link — the better
# matching got, the emptier it became.
#
# Measured on production 2026-09-05 (`GET /api/hub/tennis`, mid-US-Open): the
# rail was headed "MATCHES · 56" over 55 season-long ranking props, 7 doubles
# and one row reading "Ferrari vs Ferrari". Zero singles matches, while 204
# linked, correctly-classified, currently-playable US Open head-to-heads sat
# excluded.
#
# This is the disjoint second source. It does NOT relax the filter above.

#: How far back a linked match may have started and still be "on now".
#
# The event rows carry a `status`, but it is not trustworthy enough to be the
# only test: measured on production 2026-09-05, 18 head-to-heads dated Sep 2
# were still `scheduled` three days after they were played. The hub card renders
# a name and prices and NO date or status (`app/hub/[competition]/page.tsx`), so
# a finished first-round match is indistinguishable from tonight's quarter-final
# — which is the same lying-heading defect this ship exists to remove, one row
# down. A clock floor is the honest test; a tennis match runs to roughly five
# hours, so twelve gives a completed match room to be reported without admitting
# yesterday's card.
LINKED_MATCH_LOOKBACK = timedelta(hours=12)

#: Cap on the linked-matches rail. A Grand Slam main draw plus doubles and
#: juniors is legitimately large; this bounds the payload without pretending the
#: remainder does not exist (the count travels in `section_counts`).
LINKED_MATCH_LIMIT = 200

#: Cap on the market pool read before the event read narrows it.
#:
#: UX-P182 (#3447) re-sized this. It was 1500 for a per-LEAGUE scope — "measured
#: on production 2026-09-05 the whole `tennis_atp` pool was 725 rows mid-US-Open"
#: — and `also_sport_keys` makes the tennis hub's scope per-SPORT, which is a
#: different population: measured 2026-09-06, ATP side 686 rows, WTA side 418,
#: 1,104 together. That is 74% of the old cap, and the pool query carries no
#: ORDER BY, so the row that falls off the end is whichever one Postgres reached
#: last. A shared cap over two unequal populations does not degrade evenly — it
#: caps the smaller one out, and the smaller one here is the women's draw, which
#: is the entire defect this ship exists to remove.
#:
#: So the cap is sized for the widened scope AND truncation is made loud below:
#: the read asks for one row more than the cap and warns when it gets it. A
#: number chosen from today's maximum is refuted by next season's; a log line
#: that fires the first time it is wrong is not.
LINKED_MATCH_POOL_LIMIT = 4000

#: Tiers that can never produce a `matches` row — `_assign_section` sends 1, 2
#: and 4 straight to "championship". Pruned in SQL so the event read below has
#: fewer rows to resolve. Tier 3 and NULL are NOT pruned: they can still reach
#: "matches" through the series-keyword and game_prop branches.
_NON_MATCH_TIERS = (1, 2, 4)


def _is_submarket_bundle(market: FuturesMarket) -> bool:
    """Does this market's OUTCOME list hold its own sub-markets rather than sides?

    Polymarket serialises a match's nested sub-markets as outcomes of the group
    (gotcha #18): "US Open ATP: A vs B Set 2 Winner" and "… Total Sets: O/U 3.5"
    arrive as outcomes of "US Open ATP: A vs B". Under a MATCHES heading that
    card answers everything except who wins — measured on production
    2026-09-05, the Mensik–Tien card led with "Set 2 Winner >99%" and never
    named a player, and four such rows printed >99% on the same card.

    Detected by the prefix each sub-market name carries, because that is what
    the serialisation actually does — not by counting outcomes, which would
    also condemn a legitimate multi-way market. Majority rather than any, so a
    head-to-head that happens to repeat its own name in one outcome is safe.
    Measured over the whole 126-row tennis rail the split is unambiguous: the
    eight bundles ran 8/9 to 16/17 prefixed, and all 71 two-sided markets ran 0.
    """
    name = (market.name or "").strip().lower()
    if not name:
        return False
    outcomes = [(o.name or "").strip().lower() for o in (market.outcomes or [])]
    if not outcomes:
        return False
    prefixed = sum(1 for o in outcomes if o.startswith(name))
    return prefixed * 2 > len(outcomes)


def _venue_competition(market: FuturesMarket) -> str | None:
    """The competition string exactly as the venue wrote it, or None.

    Deliberately NOT `_market_competition`, which is the DISPLAY reader and
    suppresses a label that merely echoes the card's own name. A rail-ordering
    rule wants the raw fact — "did the venue say which draw this is" — and a
    label that echoes the name is still an answer to that question.
    """
    metadata = getattr(market, "market_metadata", None)
    if not isinstance(metadata, dict):
        return None
    competition = metadata.get("competition")
    return competition if isinstance(competition, str) and competition.strip() else None


def _rail_tier(
    market: FuturesMarket,
    is_undercard: Callable[[str | None, str | None, str | None], object] | None = None,
) -> int:
    """0 for the tournament the reader came for, 1 for a feeder-circuit match.

    #3640, the ordering half. See `build_linked_matches` for why this sorts
    INSIDE the live band rather than above it.
    """
    if is_undercard is None:
        return 0
    return (
        1
        if is_undercard(market.external_id, market.name, _venue_competition(market))
        else 0
    )


def _match_card_rank(
    market: FuturesMarket,
    is_prop: Callable[[str | None, str | None], object] | None = None,
) -> tuple[int, int, int]:
    """Which of two markets for ONE event should be the card? Higher wins.

    A real match outranks a prop, a head-to-head outranks a sub-market bundle,
    and only then does the old "most outcomes" rule apply. The order matters and
    is the whole point: the loser of each pair is always the one with MORE
    outcomes, so ranking by size alone picks the card that cannot name a winner
    and discards the one that can.

    ── #3640: the prop key, and why it is FIRST ──

    `is_prop` is the caller's own prop predicate — for a hub, the very
    `_PROP_CLASSIFIERS` entry that is about to move props OUT of the matches
    section. A card elected here that predicate then evicts does not move the
    event to another section: this function elects exactly ONE card per event,
    so the eviction takes the whole match off the rail.

    Measured on production 2026-09-06 19:20Z, replaying these functions over the
    34 playable in-scope tennis events: the elected card was a prop for NINE of
    them, and those nine were exactly the absent US Open singles —
    Alcaraz–Paul (LIVE), Medvedev–Tiafoe (LIVE), Michelsen, Kalinskaya,
    Jovic–Gauff, Gea, Osaka, Zverev, Khachanov. Each lost to a Kalshi
    "<A> vs <B>: Exact Match Score" row whose six outcomes ("Alcaraz wins 3-0",
    …) outnumbered the two-sided head-to-head's two. Notice 27, the Marquee
    Axiom: a Slam match that is on court is never absent because we picked the
    wrong one of its own markets.

    It is a RANK key and not a filter, so an event whose every market is a prop
    still gets a card rather than vanishing — the failure this repairs, inverted,
    is not a repair. `is_prop=None` (every non-hub caller) is byte-identical to
    the pre-#3640 ordering.
    """
    prop = bool(is_prop(market.external_id, market.name)) if is_prop else False
    return (
        0 if prop else 1,
        0 if _is_submarket_bundle(market) else 1,
        len(market.outcomes or []),
    )


async def build_linked_matches(
    sport_key: str,
    db: AsyncSession,
    *,
    now: datetime | None = None,
    also_sport_keys: Sequence[str] = (),
    is_prop: Callable[[str | None, str | None], object] | None = None,
    is_undercard: (
        Callable[[str | None, str | None, str | None], object] | None
    ) = None,
) -> list[dict]:
    """The head-to-head markets for this league's CURRENTLY PLAYABLE events.

    The mirror image of `build_league`'s pool: same league scope, opposite
    `event_id` predicate. Returns rows in the section shape every hub/league card
    already renders, ordered live-first then soonest-first, so a person opening
    the page during a tournament sees what is on now and next.

    `also_sport_keys` widens the LEAGUE clause to sibling tours of the same sport
    — UX-P182 (#3447), where `/hub/tennis` could show the men's draw and not the
    women's. See `_league_scope_filters`. It reaches this rail and NOT
    `build_league`, because `/api/leagues/tennis_atp` is a tour page and is
    correct as it stands: a hub is a sport, a league is a tour.

    `is_prop` is the caller's prop predicate, used ONLY to rank each event's
    candidates (`_match_card_rank`, #3640). A caller that will later move props
    out of this section must pass the same predicate it will move them with, or
    the one card this function elects per event can be a card that caller then
    deletes — which removes the match, not the prop.

    `is_undercard` is the caller's feeder-circuit predicate, used ONLY to order
    the rail (`_rail_tier`, #3640's ordering half): a match the venue itself
    labels a Challenger sorts below one it does not, INSIDE the live band. It
    ranks, never filters, so a rail of nothing but Challengers is unchanged.

    Only rows `_assign_section` calls `matches` survive: the same query also
    lands hundreds of markets ABOUT a match ("… : Total Sets O/U 3.5"), and a
    rail that showed those under "MATCHES" would have swapped one false heading
    for another.

    ── Why this is two reads and not one join ──

    Written first as a single joined query, measured on production, and rewritten
    — the join cost **5.2s** against `build_league`'s 729ms on the same scope,
    which is not a price a hub rebuild can pay. Two separate causes, both
    measured with EXPLAIN (ANALYZE, BUFFERS) on 2026-09-05:

    1. Spelling `event_id IS NOT NULL` in SQL made the planner AND in the whole
       588,398-row `ix_futures_markets_event_id` bitmap: **1.23s** to express a
       predicate that costs nothing in Python over rows already fetched.
    2. The join drove one `events_pkey` probe per MARKET (611 of them) where the
       distinct event count is 240 — and `events` is currently 437% dead tuples
       (1,015,682 dead against 231,980 live), so a single-row pkey lookup reads
       ~400 buffers instead of ~4. Deduplicating the event ids and reading them
       in one set-based statement removes 60% of the probes.

    The bloat is a production database problem, not this rail's, and it is filed
    as its own issue — but it is the reason this function is shaped defensively
    rather than as the obvious join. Net: ~1.4s, behind the hub's 180s cache and
    background refresh.
    """
    now = now or datetime.now(timezone.utc)

    filters = _league_scope_filters(sport_key, now, also_sport_keys=also_sport_keys)
    # NB: no `event_id IS NOT NULL` here — see the docstring. Filtered in Python.
    filters.append(
        or_(
            FuturesMarket.market_tier.is_(None),
            FuturesMarket.market_tier.notin_(_NON_MATCH_TIERS),
        )
    )

    query = (
        select(FuturesMarket)
        .options(selectinload(FuturesMarket.outcomes))
        .where(*filters)
        # One MORE than the cap, so the truncation test below can tell "exactly
        # full" from "overflowed" — see LINKED_MATCH_POOL_LIMIT.
        .limit(LINKED_MATCH_POOL_LIMIT + 1)
    )

    try:
        result = await asyncio.wait_for(db.execute(query), timeout=15)
    except asyncio.TimeoutError:
        # The hub is a composition: losing this rail must not cost the page its
        # futures sections. `build_hub` records the typed loss.
        logger.warning("linked matches timed out for %s", sport_key)
        raise

    pool = list(result.scalars().unique().all())
    if len(pool) > LINKED_MATCH_POOL_LIMIT:
        # The pool outgrew its cap. Which rows survive is undefined — the query
        # has no ORDER BY — so this can drop an entire tour from a hub that spans
        # two, without changing anything a reader could point at. Say so.
        logger.warning(
            "linked match pool truncated for %s (+%s): read %s rows at cap %s; "
            "rows beyond the cap are arbitrary and a whole league can vanish",
            sport_key,
            ",".join(also_sport_keys) or "-",
            len(pool),
            LINKED_MATCH_POOL_LIMIT,
        )
        pool = pool[:LINKED_MATCH_POOL_LIMIT]

    candidates = [
        m
        for m in pool
        if m.event_id is not None and _assign_section(m, sport_key) == "matches"
    ]
    if not candidates:
        return []

    # One set-based read of the distinct events, then the currency test in
    # Python. `status` alone is not enough (a stale `scheduled` row outlives the
    # match it describes), and the clock alone is not enough (a `completed`
    # event inside the window is still over), so both are applied.
    event_rows = await asyncio.wait_for(
        db.execute(
            select(Event.id, Event.commence_time, Event.status).where(
                Event.id.in_({m.event_id for m in candidates})
            )
        ),
        timeout=15,
    )
    playable: dict[int, tuple] = {}
    floor = now - LINKED_MATCH_LOOKBACK
    for event_id, commence_time, raw_status in event_rows.all():
        # Repairing CERT-1987. This was `raw_status != "completed"` — a DENYLIST,
        # which admitted every status nobody had thought of. `closed` is the
        # dominant terminal state on production (212,289 rows against 15,731
        # `completed`) and is what a definitive StatPal completion writes, so the
        # rail was rejecting the rare ending and admitting the common one. The
        # retirement markers `voided` and `merged` walked through too.
        #
        # `served_event_status` first, so a row claiming `live` before its own
        # start time is read as `scheduled` and has to clear the floor like any
        # other future match (the #1779 class this module exists for) instead of
        # bypassing it and leading the rail.
        status = served_event_status(raw_status, commence_time, now)
        if not event_is_playable(status):
            continue
        if status != "live" and (commence_time is None or commence_time < floor):
            continue
        playable[event_id] = (commence_time, status)

    if not playable:
        return []

    # Live first, then the tournament the reader came for, then soonest — the
    # order a person watching a tournament reads the rail in. In Python because
    # the currency test it sorts on is.
    #
    # ── #3640, the ordering half: why the middle key exists ──
    #
    # Measured on production 2026-09-06 at 19:45Z, mid-US-Open: eight of the
    # nineteen cards on `/hub/tennis` were ATP Challenger matches, and they held
    # rail positions 2 and 4–10 — above Swiatek–Zheng at 11, Osaka–Rybakina at
    # 12, Khachanov at 16 and Zverev at 17. Nothing had gone wrong: the
    # Challengers at Phan Thiet and Shanghai start at 06:00–07:10Z and the US
    # Open singles at 15:00Z, so pure soonest-first is doing exactly what it
    # says. It is the RULE that is wrong. A reader who opens the tennis page
    # during a Slam came for the Slam, and a clock is not a reason to bury it.
    #
    # ── and why it sorts INSIDE the live band, not above it ──
    #
    # The outer key is untouched, so a Challenger that is ON COURT still leads a
    # Slam match that has not started. That is the deliberate half of this
    # change: "what is on now" stays the rail's first promise, and the one case
    # it costs — a live Challenger above a Slam two hours out — is rarer, and
    # less wrong, than a not-yet-started match displacing a live one. On the
    # measured population it costs nothing at all: both live rows were US Open
    # doubles and every Challenger was scheduled.
    #
    # A rank key, never a filter: a rail of nothing BUT Challengers is still a
    # full rail in its own chronological order. `is_undercard=None` — every
    # non-hub caller, including `/api/leagues/tennis_atp`, which is a TOUR page
    # where a Challenger is on topic — is byte-identical to the prior ordering.
    candidates = [m for m in candidates if m.event_id in playable]
    candidates.sort(
        key=lambda m: (
            0 if playable[m.event_id][1] == "live" else 1,
            _rail_tier(m, is_undercard),
            playable[m.event_id][0],
        )
    )

    # ── UX-P181 (#2167): ONE card per event ──
    #
    # The name dedup below cannot see this pair, because the two venues do not
    # spell the match the same way: Kalshi's "Zverev vs Tabilo" and Polymarket's
    # "US Open ATP: Alexander Zverev vs Alejandro Tabilo" normalise differently.
    # But we are not being asked to GUESS that they are one match — the matcher
    # already decided it and wrote the answer down, and both rows carry
    # `event_id = 15304537`. Printing them as two cards contradicts an identity
    # this row already holds, and contradicts it visibly: measured on production
    # 2026-09-05 the rail showed Zverev at 97% and, one card later, at 96%. The
    # blend is the product — one number per question.
    #
    # This is deliberately NOT the open cross-source identity problem (#2166).
    # It resolves only pairs the database already calls one event; two markets
    # linked to two DIFFERENT event rows are a twin, which is matching's to fix
    # (#2693) and stays visible here rather than being papered over.
    #
    # #3640 adds the prop key to that rank. Same principle one step out: the
    # `event_id` already decides WHICH match this is, and electing a prop to
    # speak for it hands the row to the caller's prop split, which then removes
    # the match. Nine live-or-today US Open singles, Alcaraz among them, left
    # `/hub/tennis` this way on 2026-09-06.
    chosen: dict[int, FuturesMarket] = {}
    for market in candidates:
        current = chosen.get(market.event_id)
        if current is None or _match_card_rank(market, is_prop) > _match_card_rank(
            current, is_prop
        ):
            chosen[market.event_id] = market
    # Filtered rather than rebuilt from `chosen.values()`, so the live-first /
    # soonest-first order established above survives the dedup.
    candidates = [m for m in candidates if chosen[m.event_id] is m]

    rows: list[dict] = []
    # Same name-normalising dedup `build_league` applies, for the same reason and
    # by the same rule (keep the row with the most outcomes). Measured on
    # production 2026-09-05 the raw rail listed "US Open ATP: Ben Shelton vs
    # Stefanos Tsitsipas" twice and the live Bergs match three times.
    by_name: dict[str, dict] = {}
    for market in candidates:
        if len(rows) >= LINKED_MATCH_LIMIT:
            break
        sorted_outcomes = _sorted_outcomes(market)
        if _effectively_resolved(sorted_outcomes):
            continue
        dedup_key = _normalize_futures_dedup_key(market)
        prior = by_name.get(dedup_key)
        if prior is not None:
            if len(sorted_outcomes[:10]) <= len(prior["top_outcomes"]):
                continue
            rows = [r for r in rows if r["id"] != prior["id"]]
        # #7016. Below the dedup `continue`s on purpose: a card this loop is
        # about to discard never pays for the two short-circuiting queries.
        withheld_ids = await _page_withheld_outcome_ids(db, market)
        row = {
            "id": market.id,
            # #7397: the venue's word for the league, renamed to ours, for
            # DISPLAY only. `market.name` itself is untouched, which matters:
            # `_competition_echoes_name` and `sided_yes_no_labels` both read the
            # stored attribute to decide things, and a display rewrite must not
            # move a decision.
            "name": rewrite_venue_league_vocabulary(market.name),
            "source": market.source,
            "external_id": market.external_id,
            "market_tier": market.market_tier,
            "category": market.category,
            "resolution_date": (
                market.resolution_date.isoformat()
                if market.resolution_date
                else None
            ),
            "outcome_count": len(market.outcomes),
            "top_outcomes": _serialize_outcomes(
                sorted_outcomes, market, withheld_ids
            ),
            "canonical_market_key": market.canonical_market_key,
            "group_id": market.group_id,
            "section": "matches",
            "competition": _market_competition(market),
        }
        by_name[dedup_key] = row
        rows.append(row)
    return rows
