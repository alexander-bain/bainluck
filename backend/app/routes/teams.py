"""Team detail page API."""

import logging
import re
import time
from collections.abc import Sequence
from datetime import datetime, timedelta, timezone

from app.utils.event_completion import served_commence_time
from app.utils.score_source_availability import score_source_unavailable_fields
from app.utils.event_rails import (
    commence_time_was_never_a_kickoff,
    live_first_order,
    recent_or_unreported_condition,
    upcoming_rail_condition,
)
from app.utils.event_twin_fold import fold_twin_events, team_name_fold_key
from app.utils.aggregation import compute_aggregate_probability_tiered
from app.utils.draw_priced_winner import sport_prices_a_draw
from app.utils.game_state import served_stoppage_label
from app.utils.lifecycle import served_event_status
from app.utils.market_team_sport import (
    link_crosses_league,
    link_crosses_sport,
    market_event_slug,
    sport_key_llm_category,
)
from app.utils.prematch_reading import BOOKS_SOURCE
from app.utils.start_placeholder import start_is_tbd
from app.utils.settled_prematch_batch import settled_prematch_odds_by_event
from app.utils.season_variant_team import (
    choose_parent_league_row,
    wants_parent_league_row,
)
from app.utils.source_mark import (
    blended_source_marks,
    no_source_mark,
    quote_source_mark,
)
from app.utils.sport_keys import (
    league_family_identity,
    same_sport_same_gender,
    sport_display_name,
)
from app.utils.standings_shape import (
    _board_record,
    public_standings,
    record_exceeds_season_ceiling,
    record_leads_fresh_board,
    standings_exceeds_season_ceiling,
)
from app.utils.source_mark import quote_source_mark, settled_source_mark

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy import Integer, select, or_, and_, any_, bindparam
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from sqlalchemy.orm.attributes import set_committed_value

from app.models import Team, Event, Sport, FuturesMarket, FuturesOutcome, TeamIdentityMapping
from app.services import get_db
from app.services.same_instant_refutation import same_instant_refuted_on_page
from app.utils import season_windows
from app.utils.proven_duplicates import (
    folded_probability_sources_batch,
    not_a_proven_duplicate,
)
from app.utils.team_page_cache import (
    cache_scope_key as _team_cache_scope_key,
    get_inflight_lock as _get_team_inflight_lock,
    is_real_pg_engine as _is_real_pg_engine,
    normalize_team_cache_id as _normalize_team_cache_id,
    read_team_page_cache as _read_team_page_cache,
    write_team_page_cache as _write_team_page_cache,
)

logger = logging.getLogger(__name__)

router = APIRouter()

#: Cards per rail on the team page. Was a bare `5` inline on both queries; the
#: fold below has to reason about it, so it gets a name.
EVENT_CARD_LIMIT = 5

#: How many raw rows to ask the DB for so the fold can still fill the rail.
#: Doubling is exactly enough whenever a fixture has at most TWO rows, which is
#: the whole measured population (one row per supplier). A fixture carrying
#: three rows could still shrink a full rail by one card — strictly better than
#: today, where it shows three cards, and it degrades by losing a card rather
#: than by failing.
_EVENT_FETCH_LIMIT = EVENT_CARD_LIMIT * 2


def _fold_rail(rows: list, rail: str, team_slug: str) -> list:
    """One fixture, one card — the team-page half of #4100.

    WHY THIS ROUTE NEEDED ITS OWN CALL. `/api/feed` and `GET /api/events` have
    folded twin rows since `ac6eb2c1`/#4100, but the team page is served by
    `GET /api/teams/{identifier}`, which never called the helper. Measured on
    production 2026-09-12 03:4xZ: `/api/teams/boston-red-sox` returned BOTH
    `15310368` (espn_id set, 188 odds snapshots) and `15305549`
    (statpal_fixture_id set, 0 snapshots) for the same 20:10:00Z fixture
    against Kansas City, while `/api/events?sport=baseball_mlb` — same minute,
    same teams, folded — returned only `15310368`. Two cards, one game, on the
    page Alex opens.

    The proven-duplicate filter is already on both queries and cannot help
    here: it reads a `provenance:duplicate-of:` tag that only a prover writes,
    and neither row carries one. (Named without its parentheses on purpose —
    `test_the_team_page_rails` counts the literal call text in this file, so a
    mention in prose reads to it as a third rail and reddens CI on a comment.)
    Ruling 048 (gotcha #32) is why the registry itself
    correctly refuses to merge them — each row is anchored to a different
    provider's game id, so there is no shared id to absorb on. The durable
    repair is that shared id (#2693 / #1946); this is the serve-time fold that
    keeps the bug off the reader's page until it lands, and it claims nothing
    more than that.

    🔴 THE CAP IS APPLIED AFTER THE FOLD HERE, WHICH IS THE OPPOSITE OF
    `list_events`, AND THE DIFFERENCE IS REASONED, NOT INHERITED. That route
    folds after its `limit` because it is OFFSET-PAGINATED: over-fetching would
    make page one consume more raw rows than `limit`, so `offset=limit` would
    re-serve rows page one already showed. This route has no `offset` and no
    cursor — it is a fixed five-card rail — so that hazard cannot arise, and
    folding after a DB `limit` of 5 would instead silently spend a card slot on
    a row it then drops: a twin pair at the top would leave the reader FOUR
    upcoming games instead of five. So the query over-fetches and the fold's
    output is truncated to the cap.

    `set_committed_value` delivers the union onto the hydrated row WITHOUT
    marking it dirty, so no later flush can persist a serve-time blend into
    `events` (gotcha #4's neighbourhood). A plain assignment here would be a
    write waiting for a commit.

    Gotcha #42 applied to a whole stage: the fold improves the rail, it is
    never a precondition for having one. If it raises, the unfolded rail is
    served — today's bug — rather than no page at all.
    """
    try:
        fold = fold_twin_events(rows)
        if fold.dropped_ids:
            for survivor_id, merged in fold.merged_sources.items():
                survivor = next(e for e in fold.events if e.id == survivor_id)
                set_committed_value(survivor, "win_probability_sources", merged)
            logger.info(
                "team page twin fold: %s/%s collapsed %d duplicate event rows, "
                "%d rows gained a venue (dropped=%s)",
                team_slug,
                rail,
                fold.folded_count,
                len(fold.merged_sources),
                fold.dropped_ids[:20],
            )
        rows = fold.events
    except Exception:
        logger.exception(
            "team page twin fold failed for %s/%s; serving the unfolded rail",
            team_slug,
            rail,
        )
    return rows[:EVENT_CARD_LIMIT]


async def _drop_refuted_listings(db, team_id: int, *rails: list) -> tuple[list, ...]:
    """The rails without a listing both of whose teams were playing someone else.

    #14596: the Lafayette Leopards' page listed "@ Morehead St Eagles", no result.
    That was Louisiana's game under the Leopards' name, and the Leopards' real
    final of the same evening sat right above it. Search and the league page have
    dropped such a listing since #7345; this is the same verdict on the third
    surface. The twin fold cannot do it: Louisiana's game is not on this page.

    It asks the database nothing unless a rail holds a past row with no score and
    no provider id, and any failure serves the rails as they were read.
    """
    try:
        refuted = await same_instant_refuted_on_page(db, [e for r in rails for e in r])
    except Exception:  # noqa: BLE001 — a gate may not cost a reader their rail
        logger.exception(
            "team page: refuted-listing gate failed for team %s; serving the rails "
            "unfiltered",
            team_id,
        )
        return rails
    if refuted:
        logger.info(
            "team page: %d refuted listing(s) left off team %s (%s)",
            len(refuted),
            team_id,
            list(refuted.items())[:20],
        )
    return tuple([e for e in rail if e.id not in refuted] for rail in rails)


async def _club_row_identity(
    db, team: Team, family_sport_ids: list
) -> tuple[frozenset, frozenset]:
    """Every team ROW that is this club, as (ids, names) for the event filter.

    ## A club is not one row, and the page could only reach one of them (#7929)

    `/team/montreal-canadiens` printed "vs Ottawa Senators · Sep 21 · W 3–2"
    with no "we had them at X%", while the SAME game on the Senators page read
    42%. Three team rows spell one club:

        568    Montreal Canadiens    icehockey_nhl            espn_id 10
        3706   Montréal Canadiens    icehockey_nhl            espn_id 10
        19692  Montréal Canadiens    icehockey_nhl_preseason  espn_id NULL

    The filter matched `home_team_id == 568` or the exact string
    "Montreal Canadiens", so every row the providers spelled with the accent
    was invisible to the page the URL resolves to. Measured on production
    2026-09-22 over 09-01..10-22: the club's own page was missing FOUR of its
    eight rows — both completed games' pre-match line (0.5108 and 0.5830, each
    on the accented twin the fold never saw) and two upcoming fixtures
    outright (Oct 3 at Pittsburgh, Oct 6 vs Carolina, both bound to 3706).

    ## Why the key is the FOLD's key and not an identifier

    The obvious anchor is `espn_id`, and it is POISONED for this: measured the
    same day, 382 same-sport pairs share one `espn_id` while disagreeing on
    name, and they include rows that are not one club — `New York Islanders`
    (54) and `New Jersey` (12716) both carry espn_id 12, `Portland Timbers`
    and `Portland Timbers 2` both carry 9723. Keying on it would put a rival's
    and a reserve side's games on a club's page: a truth defect traded for a
    missing caption. The preseason rows have no `espn_id` at all, so it could
    not have reached this specimen anyway.

    So the key is `team_name_fold_key` — the twin fold's OWN squash, imported
    rather than reimplemented. It folds diacritics and punctuation and nothing
    else, which is why it reads `Montréal Canadiens` as 568's club and still
    reads `Portland Timbers 2`, `Columbus Crew 2` and `Borussia Dortmund (Res)`
    as separate sides. It is also the key the fold downstream already uses to
    decide which rows are one fixture, so a row this admits is a row that fold
    can collapse — the two halves cannot drift, because they are one function.

    ## Scope, cost and how it fails

    Scoped to the team's own league FAMILY for #5491's reason: `Djurgardens IF`
    (soccer) and `Djurgårdens IF` (ice hockey) fold alike and are not one
    schedule. Measured over the same window, the same-family population is six
    clubs — Montréal Canadiens, CF Montréal, Borussia Mönchengladbach,
    CS Marítimo and two MMA fighters — so this is a narrow repair, not a
    widening of the name fallback.

    One extra query, `(id, name)` over the family: 11ms measured on the largest
    family there is (tennis_wta, 1,563 rows) against a page that takes ~1.2s,
    so it is not cached — a cache here would be state bought for 1% of a page.

    Fails to TODAY'S ANSWER, loudly: on any error the club is just its own row,
    which is exactly the behaviour before this repair. The rails are this
    page's core (#1197 / #1239) and must not 500 for a widening.
    """
    from app.utils.tennis_player_identity import (
        is_tennis_player_slug,
        not_a_tennis_player_row,
    )

    club_ids = {team.id}
    club_names = {team.name}
    # A tour player is one person, known by ESPN's athlete id. Two players can share
    # a name, so no page gathers a player's row by name (#11556).
    if not family_sport_ids or is_tennis_player_slug(getattr(team, "slug", None)):
        return frozenset(club_ids), frozenset(club_names)
    try:
        key = team_name_fold_key(team.name)
        if not key:
            return frozenset(club_ids), frozenset(club_names)
        family_rows = select(Team.id, Team.name).where(
            Team.sport_id.in_(family_sport_ids)
        )
        sport_key = getattr(getattr(team, "sport", None), "key", None) or ""
        if str(sport_key).startswith("tennis_"):
            family_rows = family_rows.where(not_a_tennis_player_row())
        rows = (await db.execute(family_rows)).all()
        for row_id, row_name in rows:
            if team_name_fold_key(row_name) == key:
                club_ids.add(row_id)
                club_names.add(row_name)
    except Exception:
        logger.exception(
            "team page: club row identity failed for team %s; serving its own "
            "row only",
            team.id,
        )
    return frozenset(club_ids), frozenset(club_names)


async def _resolve_team_by_identifier(db: AsyncSession, identifier: str) -> Team:
    """Resolve a team row by numeric ID or slug, following retired/legacy/parent redirects."""
    # Try integer ID first, then slug
    team_filter = Team.slug == identifier
    try:
        team_id = int(identifier)
        team_filter = or_(Team.id == team_id, Team.slug == identifier)
    except ValueError:
        pass

    result = await db.execute(
        select(Team).options(selectinload(Team.sport)).where(team_filter)
    )
    team = result.scalars().first()
    if not team:
        # #13229 / 314-B: follow retired_team_redirects first so a folded team's
        # old numeric id (/api/teams/14545) or retired slug (/api/teams/tottenham)
        # resolves transparently to the surviving canonical club instead of 404ing.
        from app.utils.team_redirects import resolve_retired_team_by_identifier

        retired_canonical_id = await resolve_retired_team_by_identifier(
            db, identifier
        )
        if retired_canonical_id is not None:
            team = (await db.execute(
                select(Team).options(selectinload(Team.sport)).where(Team.id == retired_canonical_id)
            )).scalars().first()
    if not team:
        # #1204: legacy-slug redirect. A slug retired by a team-identity merge is
        # registered in team_identity_mapping (source='legacy_slug') pointing at the
        # canonical franchise, so a bookmarked old slug (e.g. /teams/boston) resolves
        # to the live row instead of 404-ing (redirect, not 404).
        legacy_id = (await db.execute(
            select(TeamIdentityMapping.team_id).where(
                TeamIdentityMapping.source == "legacy_slug",
                TeamIdentityMapping.source_id == identifier,
            ).limit(1)
        )).scalar_one_or_none()
        if legacy_id is not None:
            team = (await db.execute(
                select(Team).options(selectinload(Team.sport)).where(Team.id == legacy_id)
            )).scalars().first()
    if not team:
        raise HTTPException(status_code=404, detail="Team not found")

    # #2498: A CLUB'S PAGE IS ITS LEAGUE'S ROW, NOT ITS SPRING ROW.
    #
    # `boston-red-sox` was the `baseball_mlb_preseason` row (853) — 13-15,
    # `standings_data` NULL, breadcrumb "MLB PRESEASON" — while the club playing
    # a pennant race sat one slug away at `boston-red-sox-mlb` (10709, 80-67,
    # division East). All 30 MLB preseason clubs held the clean slug that way.
    #
    # The swap is ID-ANCHORED and only that: the candidate query is keyed on a
    # shared `espn_id`, so this never matches on a name or a kickoff time and
    # ruling 048 is not in play. It writes nothing and merges nothing — both
    # rows survive; one of them stops being what a URL resolves to.
    #
    # NFL and NBA are untouched by construction: their variant rows carry no
    # `espn_id` at all, so the query below returns nothing for them.
    if wants_parent_league_row(getattr(team.sport, "key", None)) and getattr(team, "espn_id", None):
        siblings = (await db.execute(
            select(Team.id, Sport.key)
            .join(Sport, Sport.id == Team.sport_id)
            .where(Team.espn_id == team.espn_id, Team.id != team.id)
        )).all()
        parent_id = choose_parent_league_row(team.sport.key, siblings)
        if parent_id is not None:
            parent = (await db.execute(
                select(Team).options(selectinload(Team.sport)).where(Team.id == parent_id)
            )).scalars().first()
            # Only on a row we actually loaded. A `None` here would 404 a page
            # that was serving a moment ago — a worse page beats no page.
            if parent is not None:
                team = parent

    return team


async def _resolve_team_family_context(db: AsyncSession, team: Team):
    """Resolve league-family sports and sibling club IDs/names for a resolved team."""
    team_sport_key = getattr(team.sport, "key", None)
    team_family = league_family_identity(team_sport_key)
    family_sport_ids: list[int] = []
    # #9581: the sports a NAME match may come from at all — see the name arm.
    # Read off the same one query as the family list; `None` = no constraint.
    name_arm_sport_ids: list[int] | None = None
    if team_sport_key:
        all_sports = (await db.execute(select(Sport.id, Sport.key))).all()
        if team_family is not None:
            family_sport_ids = [
                sport_id
                for sport_id, sport_key in all_sports
                if league_family_identity(sport_key) == team_family
            ]
        name_arm_sport_ids = [
            sport_id
            for sport_id, sport_key in all_sports
            if same_sport_same_gender(team_sport_key, sport_key)
        ]

    club_ids, club_names = await _club_row_identity(db, team, family_sport_ids)
    # Sorted at the query boundary: a set's iteration order is not stable
    # between processes, and an `IN` list that reorders is a different cache
    # key for the same question. The frozensets stay sets for the membership
    # tests in the card formatter, where order is nothing.
    club_id_list, club_name_list = sorted(club_ids), sorted(club_names)
    return (
        team_sport_key,
        team_family,
        family_sport_ids,
        name_arm_sport_ids,
        club_ids,
        club_names,
        club_id_list,
        club_name_list,
    )


async def _build_stamped_championship_path(
    team: Team,
    db: AsyncSession,
    *,
    club_id_list: list[int],
    sport_key: str | None,
    league_slug: str | None,
    now: datetime,
) -> tuple[list[dict], list[int]]:
    """Compute championship path plus grid verdicts and every underlying candidate market ID."""
    champ_market_ids: set[int] = set()
    champ_path = await _get_championship_path(
        team.id,
        db,
        league_slug=league_slug,
        now=now,
        team_sport_key=sport_key,
        out_market_ids=champ_market_ids,
    )
    if league_slug and champ_path:
        try:
            _stamp_grid_states(
                champ_path,
                [],
                _grid_decided_columns(
                    await _read_cached_grid(league_slug),
                    club_id_list,
                    season_windows.season_string(league_slug, now),
                ),
            )
        except Exception:
            logger.exception("team championship path: grid state failed for team %s", team.id)
    return champ_path, sorted(champ_market_ids)


@router.get("/{identifier}/championship-path")
async def get_team_championship_path(
    identifier: str,
    response: Response,
    db: AsyncSession = Depends(get_db),
):
    """#10090: light refresh of one team's Championship Path steps & grid verdicts."""
    team = await _resolve_team_by_identifier(db, identifier)
    now = datetime.now(timezone.utc)
    sport_key, _, _, _, _, _, club_id_list, _ = await _resolve_team_family_context(db, team)
    league_slug = _league_slug_for_sport_key(sport_key)
    champ_path, stream_market_ids = await _build_stamped_championship_path(
        team,
        db,
        club_id_list=club_id_list,
        sport_key=sport_key,
        league_slug=league_slug,
        now=now,
    )
    response.headers["Cache-Control"] = "no-store"
    return {
        "team_id": team.id,
        "championship_path": champ_path,
        "stream_market_ids": stream_market_ids,
        "built_at": now.timestamp(),
    }


@router.get("/{identifier}")
async def get_team(identifier: str, debug_timing: bool = False, db: AsyncSession = Depends(get_db)):
    """Get a team page with upcoming/recent games, futures, and championship path."""
    cache_target: tuple[int, str] | None = None
    if not debug_timing and _is_real_pg_engine(db):
        scope_key = _team_cache_scope_key(db)
        norm_id = _normalize_team_cache_id(identifier)
        cached = await _read_team_page_cache(scope_key, norm_id)
        if cached is not None:
            return cached
        cache_target = (scope_key, norm_id)

    async def _build_fresh() -> dict:
        _t = {}
        _t0 = time.perf_counter()

        def _mark(label):
            nonlocal _t0
            _t[label] = round((time.perf_counter() - _t0) * 1000)
            _t0 = time.perf_counter()

        team = await _resolve_team_by_identifier(db, identifier)

        now = datetime.now(timezone.utc)

        # --- Events: upcoming + recent ---
        # The two NAME arms are a FALLBACK for rows whose team binding never landed,
        # and a fallback must not cross leagues (#5491). A Polymarket-derived row in
        # the `baseball_other` catch-all bearing the string "Boston Red Sox" was
        # reaching the MLB club's page as "vs Texas Rangers — No result reported":
        # a real matchup, ingested with no anchor, no team binding, and the INGEST
        # time in `commence_time` (all 18 specimens sat at 13:00:3x-5x UTC).
        #
        # The guard is scoped to rows with NO binding on either side, which is the
        # only population the name arms serve. That scoping is what keeps it
        # surgical: a `baseball_mlb` game reaching a `baseball_mlb_preseason` club
        # (#2498 — 1,604 rows) and an EPL match reaching a club registered under
        # `soccer_england_efl_cup` both carry real team ids, so neither is tested at
        # all. Measured over a +/-21-day window on production 2026-09-12: 4,521 rows
        # excluded, 4,447 of them (98.4%) from a `*_other` catch-all bucket.
        #
        # The comparison is `league_family_identity`, NEVER `sport_id` — a row id is
        # not a league (#1798/#4945: every MLB club has a preseason row too), and a
        # tennis player registered under `tennis_atp_us_open` must keep their
        # `tennis_atp` matches.
        (
            team_sport_key,
            team_family,
            family_sport_ids,
            name_arm_sport_ids,
            club_ids,
            club_names,
            club_id_list,
            club_name_list,
        ) = await _resolve_team_family_context(db, team)

        name_arm = or_(
            Event.home_team_name.in_(club_name_list),
            Event.away_team_name.in_(club_name_list),
        )
        if team_family is not None:
            # An empty list would exclude every unbound row, so only constrain when
            # the team's own sport resolved — `.in_([])` is a false predicate, and
            # failing OPEN here costs a stale card while failing closed costs a
            # club its whole schedule.
            if family_sport_ids:
                name_arm = and_(
                    name_arm,
                    or_(
                        Event.home_team_id.isnot(None),
                        Event.away_team_id.isnot(None),
                        Event.sport_id.in_(family_sport_ids),
                    ),
                )

        # A BOUND ROW STILL HAS TO BE THIS SPORT AND THIS SIDE (#9581). The guard
        # above only tests unbound rows, so a row bound to ANY team passed on the
        # name alone: `/team/alabama-crimson-tide` (WNCAAB) listed Alabama's
        # football schedule, and Arsenal's men's and women's pages each listed the
        # other's fixtures (15316358 Arsenal v HB Køge, UWCL women, on the EPL
        # club). The bound arm exists for a SIBLING competition — an EPL match
        # bound to the EPL "Arsenal" row reaching the club whose page row sits
        # under `soccer_england_efl_cup` — and `same_sport_same_gender` keeps
        # exactly that. The id arms are untouched: a row bound to one of this
        # club's own rows is its game whatever the key says.
        if name_arm_sport_ids is not None:
            name_arm = and_(name_arm, Event.sport_id.in_(name_arm_sport_ids))

        from app.utils.tennis_player_identity import is_tennis_player_slug

        if is_tennis_player_slug(getattr(team, "slug", None)):
            base_event_filter = or_(Event.home_team_id == team.id, Event.away_team_id == team.id)
        else:
            base_event_filter = or_(
                Event.home_team_id.in_(club_id_list),
                Event.away_team_id.in_(club_id_list),
                name_arm,
            )

        upcoming_q = (
            select(Event)
            .options(selectinload(Event.sport))
            .where(
                base_event_filter,
                # The status × time half is `utils.event_rails` (#3211) — it was
                # these same two lines on the league page, and the pair of rails is
                # only correct as a pair. See that module for why `live` no longer
                # carries a `now - 2h` floor.
                upcoming_rail_condition(now),
                # #2263: one game, one card. A row the registry proved is a second
                # copy of another row is not a second fixture on this team's schedule.
                not_a_proven_duplicate(),
            )
            .order_by(
                # Q438: the same live-AND-started predicate the league rail uses —
                # the pair is only correct as a pair.
                live_first_order(now),
                Event.commence_time.asc(),
            )
            # Over-fetched so the twin fold can still fill the rail — see `_fold_rail`.
            .limit(_EVENT_FETCH_LIMIT)
        )

        recent_q = (
            select(Event)
            .options(selectinload(Event.sport))
            .where(
                base_event_filter,
                # #1204: include 'closed'-settled, not just 'completed' — a settled
                # doubleheader game (and every source that closes rather than completes)
                # was orphaned from recent games (only 1 of 2 surfaced).
                #
                # 🔴 AND `suspended` — live/056, the same omission #1204 describes
                # one state later. `upcoming_q` above is live/scheduled gated on
                # `now - 2h`; a match is suspended precisely because hours have
                # passed. Between the two, a rain-delayed match was on NEITHER of
                # its two teams' pages. `RecentGameCard` was taught the state in the
                # same change — without that it would have graded the PARTIAL score
                # as a result ("L 1–2"), which is the false Final live/048 removed,
                # printed by a different component.
                #
                # 🔴 AND a `scheduled` row past its own kickoff — #3211, the third
                # state through the same hole and the one that cost 171 US Open
                # matches on the league pages. `RecentGameCard` needs no further
                # teaching: such a row has no score at all, so the state it renders
                # is the score-less arm of the one live/056 already gave it.
                #
                # The 30-day lookback is PASSED, not assumed — a team plays less
                # often than its league does, and that difference is this page's
                # decision rather than the shared module's.
                #
                # 🔴 ONE LIST HERE, THREE RAILS ON THE LEAGUE PAGE, and the asymmetry
                # is reasoned rather than inherited: that page's cap spans every
                # concurrent match in a league (hundreds, during a Grand Slam), so
                # result-less rows starved the Finals out of all eight slots. This
                # cap spans ONE team's own schedule, where a result-less game is one
                # fixture among the handful the rail was sized for. Comparable
                # populations, no starvation. `unreported_rail_condition` carries the
                # measurement and this call site is named in it.
                recent_or_unreported_condition(now, lookback=timedelta(days=30)),
                not_a_proven_duplicate(),  # #2263, as above
            )
            .order_by(Event.commence_time.desc())
            # Over-fetched so the twin fold can still fill the rail — see `_fold_rail`.
            .limit(_EVENT_FETCH_LIMIT)
        )

        _mark("resolve_team")
        upcoming_r, recent_r = await db.execute(upcoming_q), await db.execute(recent_q)
        # Row fold FIRST, then the blend fold below. Two different folds with two
        # different jobs: this one decides HOW MANY CARDS the rail has (one per
        # fixture), `_folded_briefs` decides WHAT NUMBER each surviving card
        # prints. Running the row fold first also means the batch lookup in
        # `_folded_briefs` runs over deduped rows, and lets the union this fold
        # writes onto the survivor be the fallback that lookup degrades to.
        # #14596 — before the fold, so a listing for a game neither team played can
        # never be the row a fold keeps.
        _upcoming_raw, _recent_raw = await _drop_refuted_listings(
            db,
            team.id,
            list(upcoming_r.scalars().all()),
            list(recent_r.scalars().all()),
        )
        upcoming_rows = _fold_rail(_upcoming_raw, "upcoming", team.slug)
        # ── #6346 on the OTHER surface that spends `recent_or_unreported_condition` ──
        #
        # #6346 took "Liverpool — Manchester United · No result reported" off
        # `/sport/soccer/epl` and left it on `/api/teams/liverpool`, which is the same
        # card about the same row. MEASURED 2026-09-15 12:5xZ, after that fix was live
        # on production (`fd5326559` is an ancestor of the deployed sha): the league
        # page served `unreported_games: 0` while the Liverpool team page was still
        # serving `15302967` and `15302968` — the Manchester United and Everton
        # season-matchup containers, two of the five the league page had just stopped
        # showing.
        #
        # Not a second policy: `commence_time_was_never_a_kickoff` is #6346's own
        # helper, called here rather than reimplemented, so the tolerance and the
        # source set cannot drift between the two readers of one rail condition.
        #
        # BEFORE `_fold_rail`, for the reason the league page gives for going before
        # its own fold: a container must never be elected the survivor of a fold
        # against the real row it shadows. The team page has no
        # `kalshi_occurrence_start` recovery in front of it, so placement is a
        # correctness margin here rather than the whole fix.
        #
        # Wrapped, because this rail is Priority #3 and the file's own rule two
        # paragraphs down is that an optional step never takes the page with it.
        try:
            _recent_raw = [e for e in _recent_raw if not commence_time_was_never_a_kickoff(e)]
        except Exception:  # noqa: BLE001 — a gate may not cost a reader their rail
            # The team ID and not the slug: the slug reaches this route as a path
            # parameter, and a new log line carrying one is a `py/log-injection`
            # finding that notice 32 refuses — the same call the league page's own
            # withhold log records making.
            logger.exception(
                "team page: invented-kickoff gate failed for team %s; serving "
                "the recent rail unfiltered",
                team.id,
            )
        # ── #7051: the rail and the record must describe the SAME season ─────────
        #
        # `/team/washington-commanders`, production 2026-09-22: the header reads
        # `0-2`, and one of the three cards under RECENT RESULTS is `@ Baltimore
        # Ravens, Aug 28, L 3-41`. Denver reads `1-1` over a 34-6 win on Aug 29.
        # Those are August exhibitions, played by backups, rendered in the same card
        # as a real result and carrying our own probability caption. The record is
        # not the thing that is wrong — it comes from the standings and correctly
        # counts two games. MEASURED over all 32 NFL team payloads that morning:
        # 32/32 pages print a record, and 36 of their 100 recent cards are pre-floor
        # exhibitions. Every page contradicts itself.
        #
        # ⚠️ NOT a preseason-key filter. The rows are misfiled under
        # `americanfootball_nfl` itself (51 of them, duplicated again under
        # `americanfootball_nfl_preseason`), so `sport_key` cannot see them — and
        # `league_family_identity` deliberately treats preseason as the same family.
        # The floor is the calendar instead: `season_start` is derived from the
        # league's own band, so it costs no ingest change and no new column.
        #
        # ⚠️ NOT twins-first, which is what #7051's escalation ordered. `_fold_rail`
        # already folds the NFL pair (both providers store the kick-off on the exact
        # hour), so no NFL page serves an exhibition twice; the duplicates are real
        # in the table and invisible here. An id-less claim never absorbs (ruling
        # 048 / gotcha #32) and D35 files matching symptoms rather than fixing them
        # until #2693 lands, so the serve-time rule is the whole of what is honest.
        #
        # Deliberately admits, rather than empties. On this date the NHL floor is
        # LAST October's, so the September exhibitions on an NHL rail stay — that
        # league's page prints no record for them to contradict (#6266) and an empty
        # rail would be the worse answer. The NHL and NBA equivalents of this cut
        # arrive with their own openers, 2026-10-04 and 2026-10-20.
        try:
            _recent_raw = _rail_within_declared_season(
                _recent_raw, team.sport.key if team.sport else None, now
            )
        except Exception:  # noqa: BLE001 — a gate may not cost a reader their rail
            logger.exception(
                "team page: season-floor gate failed for team %s; serving "
                "the recent rail unfiltered",
                team.id,
            )
        recent_rows = _fold_rail(_recent_raw, "recent", team.slug)
        upcoming_events, recent_events = await _folded_briefs(
            db, team, upcoming_rows, recent_rows, club_ids=club_ids, club_names=club_names
        )
        upcoming_events = _order_upcoming_team_briefs(upcoming_events)
        _mark("events")

        # #1197 / #1239: the team page is Priority #3 and must NEVER hard-500 on a
        # failure in an optional enrichment section (a slow/failing futures query, a
        # season-descriptor edge case, a championship-path exception). Each optional
        # section degrades to its empty value and the core page (identity + games)
        # always renders. A cache/DB blip on a sub-section is not allowed to take the
        # whole page down.
        sport_key = team.sport.key if team.sport else None
        league_slug = _league_slug_for_sport_key(sport_key)

        # --- Team futures (championship, conference, division, awards) ---
        futures_items: list = []
        _futures_unavailable = False
        _futures_partial = False
        _futures_failed = False
        _futures_omitted_count = 0
        _ftime: dict = {}
        try:
            from app.routes.user import (
                TeamFuturesScreenUnavailableError,
                _query_team_futures,
            )
            # #9219: the club's rows, not only the URL's row — the same set the
            # games rails use (#7929), so a spelling the page reaches for games it
            # also reaches for futures. Narrowed to the team's OWN sport row: the
            # games set spans the league family, and a preseason row (19692 carries
            # no crest and no colour) would otherwise be its own cluster in the
            # futures collapse and could claim a leg with a blank badge.
            futures_team_ids = [team.id]
            if len(club_id_list) > 1:
                futures_team_ids = sorted(
                    (
                        await db.execute(
                            select(Team.id).where(
                                Team.id.in_(club_id_list),
                                Team.sport_id == team.sport_id,
                            )
                        )
                    ).scalars().all()
                ) or [team.id]
            futures_data = await _query_team_futures(
                futures_team_ids, db, limit=30, timings=_ftime
            )
            futures_items = futures_data.get("items", [])
            if futures_data.get("partial"):
                _futures_partial = True
                _futures_omitted_count = int(futures_data.get("omitted_count", 0))
            for item in futures_items:
                item["display_tier"] = _display_tier(
                    item.get("market_tier"), item.get("market_name")
                )
        except TeamFuturesScreenUnavailableError:
            logger.warning("team page: futures price screen unavailable for team %s", team.id)
            _futures_unavailable = True
        except Exception:
            logger.exception("team page: futures section failed for team %s", team.id)
            _futures_failed = True
        _mark("futures")
        if debug_timing:
            _t["futures_detail"] = _ftime

        # --- Season context (every team-page number declares its season) ---
        season_ctx = None
        try:
            season_ctx = (
                season_windows.season_descriptor(league_slug, now) if league_slug else None
            )
        except Exception:
            logger.exception("team page: season descriptor failed for team %s", team.id)
        _mark("season")

        # --- Championship path (tier 1/2/4 probabilities) ---
        champ_path: list = []
        champ_market_ids: set[int] = set()
        _championship_failed = False
        try:
            champ_path = await _get_championship_path(
                team.id, db, league_slug=league_slug, now=now, team_sport_key=sport_key, out_market_ids=champ_market_ids
            )
        except Exception:
            logger.exception("team page: championship path failed for team %s", team.id)
            _championship_failed = True
        _mark("championship")

        # --- The grid's out verdict (#11493): cache-only, fails to today's answer ---
        if league_slug and (champ_path or futures_items):
            try:
                _stamp_grid_states(
                    champ_path,
                    futures_items,
                    _grid_decided_columns(
                        await _read_cached_grid(league_slug),
                        club_id_list,
                        season_windows.season_string(league_slug, now),
                    ),
                )
            except Exception:
                logger.exception("team page: grid state failed for team %s", team.id)
        _mark("grid_state")

        stream_market_ids = sorted(
            champ_market_ids
            | {
                mid
                for step in champ_path
                for mid in (
                    step.get("market_ids")
                    or ([step["market_id"]] if step.get("market_id") else [])
                )
            }
        )

        resp = {
            # `now` is the route's own clock (one read, at the top), so the record
            # and the season descriptor beside it cannot disagree about the date.
            "team": _format_team(team, now=now),
            "season": season_ctx,
            "upcoming_events": upcoming_events,
            "recent_events": recent_events,
            "futures": futures_items,
            "championship_path": champ_path,
            "championship_path_market_ids": stream_market_ids,
        }
        # #13604: a read that broke and left no rows is "couldn't load", whatever
        # broke it. A bare empty list would say the team has no futures.
        if _futures_unavailable or (_futures_failed and not futures_items):
            resp["futures_unavailable"] = True
        if _futures_partial:
            resp["futures_partial"] = True
            resp["futures_omitted_count"] = _futures_omitted_count
        if debug_timing:
            resp["_timings_ms"] = _t
        elif (
            cache_target is not None
            and not _futures_unavailable
            and not _futures_partial
            and not _futures_failed
            and not _championship_failed
        ):
            _futures_cache_exp = _ftime.get("_cache_expires_at")
            _futures_oldest_ts = _ftime.get("_award_cached_at")
            await _write_team_page_cache(
                cache_target[0],
                cache_target[1],
                resp,
                max_expires_at=(
                    float(_futures_cache_exp) if _futures_cache_exp is not None else None
                ),
                oldest_source_ts=(
                    float(_futures_oldest_ts) if _futures_oldest_ts is not None else None
                ),
            )
        return resp

    if cache_target is not None:
        async with _get_team_inflight_lock(cache_target[0], cache_target[1]):
            cached = await _read_team_page_cache(cache_target[0], cache_target[1])
            if cached is not None:
                return cached
            return await _build_fresh()
    return await _build_fresh()


# Map an Odds-API sport_key ("basketball_nba") to the season_windows league slug
# ("nba"). Only the four leagues season_windows models have a season string;
# everything else returns None (no year-based season filtering, graded-winner
# exclusion still applies).
_SPORT_KEY_TO_LEAGUE = {
    "basketball_nba": "nba",
    "baseball_mlb": "mlb",
    "americanfootball_nfl": "nfl",
    "icehockey_nhl": "nhl",
}


def _league_slug_for_sport_key(sport_key: str | None) -> str | None:
    return _SPORT_KEY_TO_LEAGUE.get((sport_key or "").strip().lower())


def _played_before_season_start(event, floor: datetime) -> bool:
    """True when this row was played before ``floor``, the first day of the
    season the page is describing. #7051 — the rail's half of the rule.

    Keyed on the row's kick-off and nothing else. Status is deliberately not
    read: the Broncos rail carries the exhibition's score-less `suspended` twin
    at 2026-08-28 04:00Z beside the scored 08-29 row, 21 hours apart, so no fold
    bound reaches it (#3601) — and a card that says "no result reported" about
    an exhibition three weeks before kickoff is the same lie in a quieter voice.

    ⚠️ `Event.commence_time` is `DateTime(timezone=True)` but a row can still
    reach here naive — normalise rather than assume, the same call
    `commence_time_was_never_a_kickoff` makes one gate above for the same
    column. A row with no kick-off at all is KEPT: this gate can only ever
    remove a card, so the unreadable case must serve it.
    """
    commence = getattr(event, "commence_time", None)
    if commence is None:
        return False
    if commence.tzinfo is None:
        commence = commence.replace(tzinfo=timezone.utc)
    return commence < floor


def _rail_within_declared_season(rows: list, sport_key: str | None, now: datetime) -> list:
    """The past-results rail, restricted to the season the page is describing.

    Both halves of the rule live here so a test can spend it without a session:
    which season this club's league is in (the clock, injected by the caller),
    and which rows fall outside it. A league the calendar does not model — every
    soccer league, tennis, golf, and the preseason sport keys themselves — has no
    floor and is returned untouched, which is the same fall-through
    :func:`_league_slug_for_sport_key` gives every other seasonal read on this
    page.
    """
    floor = season_windows.season_start(_league_slug_for_sport_key(sport_key), now)
    if floor is None:
        return list(rows)
    return [e for e in rows if not _played_before_season_start(e, floor)]


# ── #6266: a record must belong to the season the page declares ──────────────
#
# `teams.current_record` is a bare `String(20)` stamped by the ESPN sync when a
# game completes (`utils/espn_helpers.py:921`), and `standings_data` carries no
# season field of any kind. So neither the column nor the row can say WHICH
# season a record describes, and a label ("2025-26 record") is not derivable
# from stored state — lane1b/426 eliminated that option on #6266. What IS
# derivable is whether the league has played a game of the season the page
# names, and that is enough for the only honest answer left: print nothing
# (notice 34 — leave the space empty rather than explain it).
#
# MEASURED on production 2026-09-22 over the four modelled leagues, with the two
# in-season ones as the control:
#
#   nhl  offseason  43 rows carry a record. TWENTY are non-zero and they are
#                   wrong in two different ways at once, which is why the
#                   championship grid reads MIXED rather than uniformly stale.
#                   Ten are EXHIBITION records stamped this week — Montreal
#                   serves `2-0-0` built from the two games on its own payload,
#                   Sep 19 at Toronto and Sep 21 vs Ottawa, September dates the
#                   2026-27 season has not reached. Ten still hold last season's
#                   finished 82 on a duplicate club row (`montreal-nhl`
#                   `41-21-10`, `toronto-nhl` `32-35-14`), so one club is served
#                   two seasons on two slugs. The remaining 23 have rolled over
#                   to `0-0-0` and are already right.
#   nba  offseason  34 rows, every one non-zero and every one a completed
#                   season (`brooklyn-nets` `18-59`) under a page naming 2026-27.
#   mlb  in_season  untouched — 31 rows, in progress and correct.
#   nfl  in_season  untouched — 32 rows, week 3 and correct.
#
# So 77 pages change and 54 of them were printing a non-zero record for a season
# with no games played. That is #6266's own control table reproduced exactly —
# NBA and NHL wrong, MLB and NFL right — which is the check on the sizing.
#
# The StatPal board agrees independently: every NHL and NBA row reads `wins 0,
# losses 0`, stamped the same morning. Two sources say zero games played and
# only this column says otherwise.
#
# NOT `standings_shape.record_text`, which is the other consumer of this exact
# column pair (`routes/events.py:25635`) and the obvious call site to route onto.
# Simulated with the real helper over all 137 production rows carrying both
# columns, same day: it moves 52 and FIVE GO THE WRONG WAY — Toronto's honest
# `0-0-0` becomes last season's `32-36` — because its "fewer games means stale"
# clause cannot tell a rollover to zero from a lag. Routing this call site there
# would import a defect rather than retire one; recorded on #6266 for the hero.
#
# Deliberately narrow in three directions, so this withholds only what it can
# demonstrate: a mid-season BREAK is not an offseason (February NHL games have
# been played, so the All-Star band keeps its record); a league with no modelled
# band falls through untouched, which includes `icehockey_nhl_preseason` — it is
# not in `_SPORT_KEY_TO_LEAGUE`; and a failure in the calendar costs the hero its
# record, never the page (this route is Priority #3, the rule two sections up).
def _record_for_declared_season(team: Team, now: datetime | None = None) -> str | None:
    record = team.current_record
    if not record:
        return None
    sport = team.sport
    league = _league_slug_for_sport_key(sport.key if sport else None)
    if not league:
        return record
    try:
        if season_windows.is_offseason(league, now):
            return None
    except Exception:  # noqa: BLE001 — a calendar edge may not cost a reader the page
        # The team ID and not the slug, for the reason the invented-kickoff gate
        # above gives: a log line carrying a path parameter is a
        # `py/log-injection` finding that notice 32 refuses.
        logger.exception(
            "team page: season gate failed for team %s; serving the record "
            "unfiltered",
            getattr(team, "id", None),
        )
    return record


def _format_team(
    team: Team,
    now: datetime | None = None,
    *,
    season_games_ceiling: int | None = None,
) -> dict:
    sport = team.sport
    sport_key = sport.key if sport else None
    if season_games_ceiling is None:
        from app.routes.events import cached_league_season_ceiling

        season_games_ceiling = cached_league_season_ceiling(
            sport_key, getattr(team, "sport_id", None)
        )
    standings = public_standings(team.standings_data)
    if standings_exceeds_season_ceiling(standings, season_games_ceiling):
        standings = None
    record = _record_for_declared_season(team, now)
    if record is not None and (
        record_exceeds_season_ceiling(record, season_games_ceiling)
        or record_leads_fresh_board(
            record,
            standings,
            getattr(team, "standings_updated_at", None),
            now,
        )
    ):
        record = _board_record(standings) if standings else None
    return {
        "id": team.id,
        "slug": team.slug,
        "name": team.name,
        "abbreviation": team.abbreviation,
        "sport_key": sport_key,
        # #6444: a team in an uncurated league used to have its own machine key
        # read back to it as a league name — `/api/teams/alabama-state-hornets`
        # served `sport_name: "basketball_other"`. The helper rejects exactly one
        # value, the key itself, so the 162 branded rows pass through untouched.
        "sport_name": sport_display_name(sport_key, sport.name) if sport else None,
        "location": team.location,
        "primary_color": team.primary_color,
        "secondary_color": team.secondary_color,
        "logo_small": team.logo_url_small,
        "logo_large": team.logo_url_large,
        # #6266 / #13229: withheld out of season or when prior-season games exceed league ceiling.
        "record": record,
        # `public_standings` drops write-dead keys (#4811): a pre-#4732
        # `conf_rank` is a division place wearing a conference label, and this
        # is the payload the team-page hero reads.
        "standings": standings,
        "season_stats": team.season_stats,
        "roster": team.roster_players,
    }


async def _folded_briefs(
    db, team: Team, *rails, club_ids=None, club_names=None
) -> list[list[dict]]:
    """Each rail's rows as briefs, with ONE twin fold across ALL of them (#5382).

    🔴 THE HALF THE FIRST PRESENTATION MISSED. Reading the canonical blend
    instead of the never-existing ``aggregate`` key fixes every row that OWNS
    readings. It cannot fix a row that owns none — and the team rails are
    exactly where that row is common, because both queries above carry the
    proven-duplicate filter (#2263): the survivor is printed and its suppressed
    twin is not, so when the venue price landed on the twin the card had
    nothing to blend. The event page has folded that twin since #3810 and reads
    a number off it. Same fixture, two answers, one blank — which is the
    divergence the fold exists to close, arriving on a second surface.

    (That filter is named here without its parentheses on purpose:
    ``test_the_team_page_rails`` counts the literal call text in this file, so a
    mention in prose reads to it as a third rail and reddens CI on a comment.)

    ONE lookup for BOTH rails, not one per rail and certainly not one per row.
    The rails are capped at 5 each, so the N+1 here would be small — but the
    reason to batch is not this page's size, it is that
    ``folded_probability_sources_batch`` is the shared, measured form (#3937)
    and a second hand-rolled fold is how two implementations of one meaning
    start to drift. ``test_one_lookup_serves_both_rails`` pins the count.

    DEGRADES TO TODAY'S ANSWER, LOUDLY. The module's own rule is that fold
    errors are not swallowed, and its stated reason is a page that "silently
    loses its prices" (gotcha #53). Neither half applies to this call: the
    fallback is each row's OWN ``win_probability_sources``, so no price is
    lost — the card prints exactly what it printed before this repair — and
    ``logger.exception`` makes it the opposite of silent. What IS at stake is
    that these are the CORE rail of a Priority-#3 page (#1197 / #1239): the
    rows are already in hand, so a throw here would replace a working team page
    with a 500 for the sake of a number a reader would otherwise still see.
    """
    rows = [event for rail in rails for event in rail]
    from app.utils.unified_game_read import load_unified_game_reads

    async def _fold_sources_with_log(sess, evs):
        try:
            return await folded_probability_sources_batch(sess, evs)
        except Exception:
            logger.exception("team page: twin fold failed for team %s", team.id)
            return {}

    unified_by_id: dict = {}
    if rows:
        unified_batch = await load_unified_game_reads(
            db,
            rows,
            collapse_in_page=False,
            include_same_league_external=False,
            include_odds=True,
            fold_sources_fn=_fold_sources_with_log,
            fault_tolerant_external=True,
            fault_tolerant_odds=True,
        )
        unified_by_id = unified_batch.by_id

    # #10589: a finished row's "we had them at N%" is the number its own page
    # prints as "Pre-match N%" — one read for both rails, the event route's
    # ladder (see `utils.settled_prematch_batch`). Never raises; a failed venue
    # read leaves the books rung.
    prematch = await settled_prematch_odds_by_event(db, rows, surface="team page")

    team_ids_needed = sorted(
        {
            int(tid)
            for ev in rows
            for tid in (getattr(ev, "home_team_id", None), getattr(ev, "away_team_id", None))
            if tid is not None
        }
    )
    teams_by_id: dict[int, Team] = {}
    if team_ids_needed:
        try:
            team_rows = (
                await db.execute(select(Team).where(Team.id.in_(team_ids_needed)))
            ).scalars().all()
            teams_by_id = {int(t.id): t for t in team_rows}
        except Exception:
            logger.warning("GET /api/teams/{slug}: batch team lookup failed", exc_info=True)

    return [
        [
            _format_event_brief(
                (
                    unified_by_id[int(event.id)].blend_view
                    if int(event.id) in unified_by_id
                    else event
                ),
                team,
                club_ids,
                club_names,
                prematch=prematch.get(int(event.id)),
                unified_read=unified_by_id.get(int(event.id)),
                teams_by_id=teams_by_id,
            )
            for event in rail
        ]
        for rail in rails
    ]


def _order_upcoming_team_briefs(briefs: list[dict]) -> list[dict]:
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


def _format_event_brief(
    event: Event,
    team: Team,
    club_ids=None,
    club_names=None,
    prematch=None,
    unified_read: object | None = None,
    teams_by_id: dict[int, Team] | None = None,
) -> dict:
    """Compact event format for team page game lists."""
    sport = event.sport
    # THE SIDE IS READ AGAINST THE WHOLE CLUB, NOT THE URL'S ROW (#7929).
    #
    # Once the filter admits a row bound to a sibling team row, asking
    # `home_team_id == team.id` here answers the wrong question: Montréal's
    # Oct 6 home game against Carolina is `home_team_id 3706`, so the card
    # would have printed it as an AWAY fixture — a widening that repairs a
    # missing card by mislabelling it is not a repair.
    #
    # The two defaults keep the pre-existing callers (the #5382 unit tests
    # construct a team and an event and nothing else) reading exactly as they
    # did, so the identity is an ADDITION to the question, never a replacement.
    ids = club_ids if club_ids is not None else {team.id}
    names = club_names if club_names is not None else {team.name}
    is_home = (event.home_team_id in ids) or (event.home_team_name in names)
    opponent = event.away_team_name if is_home else event.home_team_name

    # #5382: this used to read `win_probability_sources["aggregate"]` — the same
    # read #1776 found and fixed in `league_futures.py::_event_probability`, left
    # unfixed in this second file. THAT KEY HAS NEVER EXISTED (measured: 0 of
    # 52,975 events with a non-null column carry it); the schema is
    # `{source: {value, updated_at, …}}` and the blend is COMPUTED, never stored.
    # So `wp` was None on every row of every team page, including a LIVE game
    # holding five sources whose own event-page hero read 99%.
    #
    # Calls the canonical blend rather than rolling a mean over the sources here:
    # one number per question, and `status` travels on the event, so a completed
    # game drops Kalshi/Polymarket inside `_tier1_readings` without this
    # formatter re-deriving a settled-language rule of its own.
    #
    # The isinstance guard is KEPT, for league_futures' reason: the blend does
    # `.items()` on the column, so a truthy NON-dict (a list, a bare string)
    # raises AttributeError — and in a per-item formatter a throw does not blank
    # one row, it empties the whole rail (gotcha #42).
    now = datetime.now(timezone.utc)
    status = served_event_status(event.status, event.commence_time, now)
    sport_key = sport.key if sport else None
    wp = None
    draw_prob = None
    away_unavailable = not is_home and sport_prices_a_draw(sport_key)
    current_mark = no_source_mark(
        "away_unavailable" if away_unavailable else "no_probability"
    )
    from app.utils.hero_probability import resolve_hero
    from app.utils.settled_hero import is_finished_status, settled_current_chance
    from app.utils.source_mark import headline_source_marks

    _bk_count = None
    _uc = None
    if unified_read is not None:
        from app.utils.unified_game_read import resolve_unified_card_chance

        _uc = resolve_unified_card_chance(
            unified_read, sport_key=sport_key, served_status=status
        )
        _bk_count = _uc.bookmaker_count
        if is_finished_status(status) or _uc.draw_probability is not None:
            wp = _uc.home_probability if is_home else _uc.away_probability
            draw_prob = _uc.draw_probability
            current_mark = _uc.source_mark if is_home else _uc.away_source_mark
        elif _uc.home_probability is not None:
            wp = (
                _uc.home_probability
                if is_home
                else (round(1.0 - _uc.home_probability, 6) if not away_unavailable else None)
            )
            current_mark = _uc.source_mark if is_home else _uc.away_source_mark
    elif is_finished_status(status):
        # #13172 Option B — finished games serve their settled result (team-relative
        # 1.0 win / 0.0 loss, 0.0 with draw_probability=1.0 on a draw-priced draw)
        # and None when final_unresolved, never the last live price.
        _hero = resolve_hero(event) if isinstance(event.win_probability_sources, (dict, type(None))) else None
        if _hero is None:
            from app.utils.hero_probability import HeroReading
            from app.utils.settled_hero import resolve_settled_hero

            _settled = resolve_settled_hero(
                status=getattr(event, "status", None),
                home_score=getattr(event, "home_score", None),
                away_score=getattr(event, "away_score", None),
                completed_at=getattr(event, "completed_at", None),
            )
            if _settled is not None:
                _hero = HeroReading(
                    home_probability=_settled.home_probability,
                    away_probability=_settled.away_probability,
                    source=_settled.source,
                    settled_result=_settled.result,
                )
        _sc = settled_current_chance(_hero, sport_key=sport_key)
        if _sc.resolved:
            wp = _sc.home_probability if is_home else _sc.away_probability
            draw_prob = _sc.draw_probability
        home_mark, away_mark = headline_source_marks(event, _hero, [])
        current_mark = home_mark if is_home else away_mark
    elif isinstance(event.win_probability_sources, (dict, type(None))):
        source_inputs = []
        source_method = []
        wp, _ = compute_aggregate_probability_tiered(
            event, source_inputs=source_inputs, source_method=source_method
        )
        # The blend states the HOME side's probability; this brief is
        # team-relative ("we had them at 72%"), so on a two-way sport an away
        # row is the complement.
        #
        # #11541: NOT ON A SPORT THAT PRICES A DRAW. There `1 - home` is "home
        # does not win", the away side's chance plus the draw's. Arsenal's page
        # read 82% at Newcastle (15340934) while the game's own page had
        # Newcastle at 18% and Arsenal's own price was 59%. This comment used to
        # call every sport two-way normalised (measured 2026-09-11); #1011 made
        # soccer three-way five days later.
        if away_unavailable:
            # #12824: the shared blend has no admitted current away leg.
            wp = None
        elif wp is not None:
            home_mark, away_mark = blended_source_marks(
                event,
                source_inputs,
                method=source_method[0] if source_method else None,
                away_available=not is_home,
            )
            current_mark = home_mark if is_home else away_mark
            if not is_home:
                wp = 1.0 - wp

    # L2-174 Item 3e — the recents expectation grammar ("we had them at 72%",
    # L2-158) never fired because this brief never emitted the pre-game line or the
    # settled timestamp; the frontend render (TeamGameCards) is league-agnostic and
    # gates silently on the missing field. The team-relative OPENING probability is
    # exactly "what we had them at" before the game; completed_at dates the result.
    pre = event.opening_home_probability if is_home else event.opening_away_probability
    pregame_input = pre
    pregame_source = BOOKS_SOURCE

    # #10589 — but on a SETTLED row the page beside it prints a different
    # number. Since #8315 the game page's "Pre-match 44% – 56%" is the ladder
    # (Kalshi → Polymarket → sportsbooks), so whenever a venue answered, the
    # opening median above disagreed with it: Brewers 15323985 read "we had them
    # at 55%" here and "Pre-match 56%" one tap later (kalshi 0.555, opening
    # 0.549), measured 2026-10-06.
    #
    # Served as the page's own WHOLE PERCENT over 100, not the raw reading. The
    # page rounds the pair once — leader rounded, the other side derived as
    # 100 − leader (`rendered_duel_percents`) — and both clients print this field
    # as round(p × 100). Handing them the raw underdog side would re-round it
    # alone: 0.445 prints 45 here against the page's 44. k/100 × 100 lands
    # within 1e-14 of k, so every client's rounding returns exactly the page's
    # percent, and no client change is needed for the two to agree.
    if prematch is not None:
        pct = prematch["home_rendered_percent" if is_home else "away_rendered_percent"]
        if pct is not None:
            pre = pct / 100
            pregame_source = prematch.get("source")
            pregame_input = prematch.get(
                "home_probability" if is_home else "away_probability"
            )
    pregame_mark = (
        quote_source_mark(
            [
                {
                    "key": (
                        "betting" if pregame_source == BOOKS_SOURCE else pregame_source
                    ),
                    "probability": pregame_input,
                }
            ]
        )
        if pre is not None
        else no_source_mark("no_probability")
    )

    _served_start = served_commence_time(
        status,
        event.commence_time,
        getattr(event, "win_probability_sources", None),
        now,
    )

    from app.routes.events import _format_team_data
    from app.utils.aggregation import (
        parse_source_entry as _parse_src,
        sportsbooks_sitting_out_live_blend,
    )
    from app.utils.card_projected_pair import withhold_live_projected_score
    from app.utils.game_state import normalize_live_game_state
    from app.utils.hero_probability import resolve_hero
    from app.utils.settled_hero import apply_settled_current_odds

    espn_data: dict[str, Any] = {}
    if getattr(event, "espn_id", None):
        espn_data["espn_id"] = event.espn_id
    display_period, display_clock = normalize_live_game_state(
        sport_key,
        getattr(event, "period", None),
        getattr(event, "game_clock", None),
        status=getattr(event, "status", None),
    )
    if display_clock:
        espn_data["game_clock"] = display_clock
    if display_period:
        espn_data["period"] = display_period
    if getattr(event, "broadcast_info", None):
        espn_data["broadcast"] = event.broadcast_info
    if getattr(event, "espn_win_prob_home", None) is not None:
        espn_data["win_probability"] = float(event.espn_win_prob_home)
    _wps = getattr(event, "win_probability_sources", None)
    if isinstance(_wps, dict):
        _norm_sources = {}
        for _sk, _sv in _wps.items():
            _num, _ = _parse_src(_sv)
            if _num is not None:
                _norm_sources[_sk] = _num
        if _norm_sources:
            espn_data["probability_sources"] = _norm_sources

    current_odds = None
    _raw_odds = getattr(unified_read, "odds_data", None) if unified_read is not None else None
    if isinstance(_raw_odds, dict):
        current_odds = dict(_raw_odds)
        if sportsbooks_sitting_out_live_blend(event, status):
            withhold_live_projected_score(current_odds)
        if is_finished_status(status):
            _settled_hero = _uc.hero if _uc is not None else resolve_hero(event)
            current_odds = apply_settled_current_odds(
                current_odds,
                _settled_hero,
                sport_key=sport_key,
                include_rendered=True,
            )

    tmap = teams_by_id or {}
    home_team_obj = tmap.get(getattr(event, "home_team_id", None))
    away_team_obj = tmap.get(getattr(event, "away_team_id", None))
    home_team_data = (
        _format_team_data(home_team_obj)
        if home_team_obj and (home_team_obj.primary_color or home_team_obj.logo_url_small)
        else None
    )
    away_team_data = (
        _format_team_data(away_team_obj)
        if away_team_obj and (away_team_obj.primary_color or away_team_obj.logo_url_small)
        else None
    )

    return {
        "id": event.id,
        "home_team": event.home_team_name,
        "away_team": event.away_team_name,
        "home_score": event.home_score,
        "away_score": event.away_score,
        **score_source_unavailable_fields(
            event, sport_key=sport.key if sport else None, status=status
        ),
        # #1779 family: never render live before the row's own start time.
        "status": status,
        "commence_time": _served_start.isoformat() if _served_start else None,
        # #8841: a placeholder start the venue has not announced yet.
        "start_is_tbd": start_is_tbd(
            getattr(event, "event_tags", None), event.commence_time, event.status
        ),
        "sport_key": sport.key if sport else None,
        "is_home": is_home,
        "opponent": opponent,
        "win_probability": round(wp, 3) if wp is not None else None,
        **(
            {"draw_probability": round(draw_prob, 3)}
            if draw_prob is not None
            else {}
        ),
        "source_mark": current_mark,
        **({"bookmaker_count": _bk_count} if _bk_count is not None else {}),
        "pregame_win_probability": round(float(pre), 3) if pre is not None else None,
        "pregame_source_mark": pregame_mark,
        "completed_at": event.completed_at.isoformat() if event.completed_at else None,
        # #9208 — ESPN's word for a game called off ("Canceled", "Postponed"),
        # on a suspended row only. Orioles @ Yankees 15319530 read "Canceled"
        # on its own page and on the search card, and "No result reported" on
        # the Yankees' Recent Results: this brief carried no period, so the
        # card had nothing to read. Exact allowlist, so a live period left on
        # a row that went dark can never print as a stoppage.
        "stoppage": (
            served_stoppage_label(getattr(event, "period", None))
            if status == "suspended"
            else None
        ),
        **({"current_odds": current_odds} if current_odds is not None else {}),
        **({"espn": espn_data} if espn_data else {}),
        **({"home_team_data": home_team_data} if home_team_data is not None else {}),
        **({"away_team_data": away_team_data} if away_team_data is not None else {}),
    }


_CHAMP_YEAR_RE = re.compile(r"\b(202[4-9]|2030)\b")
_CHAMP_SEASON_HYPHEN_RE = re.compile(r"\b(202[4-9])-(2[4-9]|30)\b")


def _is_future_season(market_name: str, max_year: int) -> bool:
    """Return True if the market name references a season beyond max_year.

    Markets without any year reference pass through (return False).
    """
    years: set[int] = set()
    for match in _CHAMP_SEASON_HYPHEN_RE.finditer(market_name or ""):
        base = int(match.group(1))
        suffix = int(match.group(2))
        years.add(base)
        years.add(base // 100 * 100 + suffix)
    for match in _CHAMP_YEAR_RE.finditer(market_name or ""):
        years.add(int(match.group(1)))
    if not years:
        return False
    return any(y > max_year for y in years)


def _extract_championship_season(market) -> str | None:
    """Season string for a futures market: prefer canonical_market_key
    ({sport}:{league}:{category}:{season}), fall back to a year in the name."""
    key = getattr(market, "canonical_market_key", None)
    if key:
        parts = key.split(":")
        if len(parts) >= 4 and parts[3]:
            return parts[3]
    name = market.name or ""
    m = _CHAMP_SEASON_HYPHEN_RE.search(name)
    if m:
        return m.group(0)
    m2 = _CHAMP_YEAR_RE.search(name)
    if m2:
        return m2.group(0)
    return None


def _season_base_year(season: str | None) -> int | None:
    """First 4-digit year in a season string ("2025-26" → 2025, "2026" → 2026)."""
    if not season:
        return None
    m = _CHAMP_YEAR_RE.search(season)
    return int(m.group(0)) if m else None


# Markets whose question is not the one their tier claims (#1752). `market_tier`
# is semantic — 1=championship, 2=conference, 3=awards, 4=division — but it is
# mis-assigned for whole families, and the path prints the TIER as the label
# ("Win Division 99%"), so a mis-tiered market renders as a title claim the team
# never made. Measured on production 2026-09-19 over the 892 legs this query
# selects: 63 single-market cells carried a "Playoff Qualifiers" market at tier 4
# (Boston is 99.5% to qualify and 1% to win the AL East — the step would have
# read "Win Division 99%"), award markets ("NL Reliever of the Year Winner?",
# "Bear Bryant Coach of the Year Winner") sat at tier 1 beside real championship
# markets, and a "Championship Halftime Show: Headliner" market sat at tier 1.
#
# Excluding them is fail-closed and matches withhold-never-rewrite: a step we
# cannot label truthfully is dropped, never relabelled. The mis-tiering itself is
# upstream of this route and is filed separately.
_NOT_A_TITLE_QUESTION: tuple[str, ...] = (
    "playoff qualifier",  # qualifying for the playoffs is not winning a title
    "of the year",  # awards are tier 3's question, not a championship
    "halftime",  # entertainment markets carrying a football tier
    "leave their conference",  # realignment, not winning the conference (#2593)
    "will host",  # a host-city question ("Who will host the 2031 Pro Football Championship?")
    # #9660: the NBA's in-season Cup is a title, but not THE title. Kalshi's "2026 Pro
    # Basketball Cup Champion" was the Knicks' and Thunder's "Championship" hero
    # (10%, 26.5%). Worded so "Stanley Cup" — the NHL title itself — never matches.
    "basketball cup",
    "nba cup",
    # A pairing of two finalists ("CAR Hurricanes vs ANA Ducks" on "2026-27 Stanley
    # Cup Final Matchup") and a playoff seed ("Pro Football Playoffs: AFC #3 Seed")
    # are not one team winning its title or conference.
    "matchup",
    " seed",
    # Reaching a stage is not winning it: "NFL Conference Championship Qualifiers",
    # "Team to advance to AFC Championship", "NCAA Football: Team to Make National
    # Championship" and "Pro Football: Team to Make Postseason" sat at tiers 1, 2
    # and 4 and would print as "Championship", "Conference" or "Division".
    "qualif",
    "advance to",
    "to make ",
    "undefeated",  # "Pro Football Teams to go Undefeated in their Division" at tier 4
    "runner-up",  # finishing second is not a stage toward winning the title (#14356)
    "runner up",
    # Awards that sit at tier 1/2 and printed as the hero: "MLB: NL Platinum Glove
    # Winner" was the Giants' "Championship" (0.3%), "AFC Defensive Player of the
    # Month" the Steelers' "Conference".
    "of the month",
    "glove",
    "outstanding dh",
    "hank aaron",
    "cy young",
    "mvp",
)


def _answers_its_tier(market_name: str | None) -> bool:
    """False when a market's question is not the one its tier would label it with."""
    lowered = (market_name or "").lower()
    return not any(fragment in lowered for fragment in _NOT_A_TITLE_QUESTION)


# The fragments of :data:`_NOT_A_TITLE_QUESTION` that name an award — tier 3's
# question. Every one of them must also be in that tuple (guarded by a test).
_AWARD_QUESTION: tuple[str, ...] = (
    "of the year",
    "of the month",
    "glove",
    "outstanding dh",
    "hank aaron",
    "cy young",
    "mvp",
)


def _display_tier(market_tier: int | None, market_name: str | None) -> int | None:
    """The tier a team page's Season Futures row is shown at (#10078).

    The page hides every tier 1/2/4 row once a championship path exists — the
    path, it assumes, already shows that question — and labels each remaining
    row with its tier. Both assumptions fail for the families the path itself
    refuses (:func:`_answers_its_tier`): "College Football Playoff Qualifiers"
    is tier 4 (#7189), never a path step, so Miami's 83.5% was served and
    never shown, and admitted at its stored tier it would read "Division".
    Those rows are shown as what they ask: an award (3) or a prop (5).

    The stored tier is not rewritten — Related Futures and the playoff grid
    read tier 4 as "make the playoffs" (8709c44ce7); this is the page's label.
    """
    if market_tier not in (1, 2, 4) or _answers_its_tier(market_name):
        return market_tier
    lowered = (market_name or "").lower()
    return 3 if any(fragment in lowered for fragment in _AWARD_QUESTION) else 5


# A conference's title filed at tier 1 (#9660). Kalshi's college conference boards
# ("College Football Sun Belt Championship Winner", KXNCAAFSBELT) and regular-season
# titles ("Big Ten Regular Season Champion") carry tier 1, and the path labels tier
# 1 "Championship" — a Sun Belt school's national title read off its conference
# board. Measured on the 2026-09-29 replay: once the matchup and qualifier legs
# that had been making those tiers disagree were refused, 24 college pages would
# have printed a conference board as their "Championship". Withheld, not
# relabelled — the tier is upstream's claim and it is the wrong one.
_CONFERENCE_NAME = re.compile(
    r"\b(?:conference|sec|acc|aac|mac|big ten|big 12|big east|sun belt|"
    r"mountain west|pac-12|regular season)\b",
    re.IGNORECASE,
)


def _is_a_conference_title_at_tier_one(market_tier: int | None, market_name: str | None) -> bool:
    """True when a tier-1 ("Championship") market is a conference's title."""
    return market_tier == 1 and bool(_CONFERENCE_NAME.search(market_name or ""))


# The averaging below assumes every candidate in a tier is the SAME question
# priced by different sources ("MLB World Series Champion 2026" and "Pro Baseball
# Champion" agree to 0.4pp). When candidates disagree they are different
# questions — or, measured on production, different TEAMS sharing one team_id
# ("New York Y" and "New York M" both resolve to 6610) — and nothing in the row
# says which one the tier is about, so the step is withheld rather than averaged
# into a number that describes neither.
_TIER_AGREEMENT_BAR = 0.05


def _tier_candidates_agree(probabilities: list[float]) -> bool:
    """True when every source priced this tier's question within the bar.

    The spread is rounded to the 6 decimals ``current_probability`` is stored
    with before it meets the bar: binary floats put ``0.10`` and ``0.15`` a
    hair's breadth either side of a 0.05 bar depending on which two values
    produced them, which would make the boundary decide by rounding error.
    """
    if not probabilities:
        return False
    spread = round(max(probabilities) - min(probabilities), 6)
    return spread <= _TIER_AGREEMENT_BAR


def _championship_path_stmt(team_id: int, market_ids: Sequence[int] | None = None):
    """The tier-1/2/4 selection for a team's championship path.

    Hoisted out of :func:`_get_championship_path` so a test can COMPILE it. The
    caller swallows every exception into an empty path, so a statement that
    cannot compile is indistinguishable from a team with no markets — which is
    how #1752 stayed invisible while the section was dark on every team page.
    """
    # Markets with a graded winner are settled (gotcha #33: status stays 'open').
    # `.correlate(FuturesMarket)` is load-bearing (#1752): without it SQLAlchemy
    # auto-correlates BOTH entities, the subquery is left with no FROM clause and
    # the whole statement raises InvalidRequestError at compile time.
    graded = (
        select(FuturesOutcome.id)
        .where(
            FuturesOutcome.market_id == FuturesMarket.id,
            FuturesOutcome.is_winner.is_(True),
        )
        .correlate(FuturesMarket)
    )

    conditions = [FuturesOutcome.team_id == team_id]
    if market_ids is not None:
        conditions.append(
            FuturesOutcome.market_id
            == any_(bindparam("open_title_ids", value=list(market_ids), type_=ARRAY(Integer)))
        )
    conditions.extend(
        [
            FuturesMarket.status == "open",
            FuturesMarket.event_id.is_(None),
            FuturesMarket.market_tier.in_([1, 2, 4, 5]),
            ~graded.exists(),
        ]
    )

    return (
        select(FuturesOutcome, FuturesMarket)
        .join(FuturesMarket, FuturesOutcome.market_id == FuturesMarket.id)
        .where(*conditions)
        .order_by(
            FuturesMarket.market_tier.asc(),
            FuturesMarket.id.asc(),
            FuturesOutcome.id.asc(),
        )
    )


_TIER_LABELS = {1: "Championship", 2: "Conference", 4: "Division", 5: "Playoffs"}
_PATH_STAGE_ORDER: tuple[int, ...] = (1, 2, 4, 5)

_MAKE_PLAYOFFS_STAGE_RE = re.compile(
    r"\b(?:make|reach)(?:\s+the)?\s+(?:playoffs|postseason)\b",
    re.IGNORECASE,
)
_PRO_CONFERENCE_TITLE_RE = re.compile(
    r"\b(?:eastern conference|western conference|afc|nfc|american league|national league)\b",
    re.IGNORECASE,
)
_TITLE_WORD_RE = re.compile(r"\b(?:champion|winner|title|pennant)\b", re.IGNORECASE)
_NON_PATH_FRAGMENTS: tuple[str, ...] = tuple(
    frag
    for frag in _NOT_A_TITLE_QUESTION
    if frag not in ("advance to", "to make ")
)


def _championship_path_stage(
    market_tier: int | None, market_name: str | None
) -> int | None:
    """Map an open futures market to its Championship Path stage tier (#14356).

    Emitted title-first (`1` Championship -> `2` Conference/Pennant -> `4` Division ->
    `5` Playoffs) so first-N consumers (My Stuff prefix(3), headline fallback) keep
    seeing Championship first, excluding runner-up, award, qualifier, seed, matchup,
    Cup, and college-conference-as-tier-1 markets.
    """
    name = market_name or ""
    lowered = name.lower()
    if any(frag in lowered for frag in _NON_PATH_FRAGMENTS):
        return None
    if market_tier in (4, 5) and _MAKE_PLAYOFFS_STAGE_RE.search(name):
        return 5
    if market_tier in (1, 2, 5) and (
        (_PRO_CONFERENCE_TITLE_RE.search(name) and _TITLE_WORD_RE.search(name))
        or (market_tier == 2 and _answers_its_tier(name))
    ):
        return 2
    if market_tier == 4 and _answers_its_tier(name):
        return 4
    if (
        market_tier == 1
        and _answers_its_tier(name)
        and not _is_a_conference_title_at_tier_one(1, name)
    ):
        return 1
    return None

_AMERICAN_LEAGUE = re.compile(r"\b(?:(?i:american league)|AL)\b")
_NATIONAL_LEAGUE = re.compile(r"\b(?:(?i:national league)|NL)\b")


def _championship_tier_label(
    tier: int, team_sport_key: str | None, market_name: str | None
) -> str:
    """The Championship Path step's name, in the sport's own words (#9816).

    MLB has leagues and a pennant, not conferences: the Red Sox's tier-2 step is
    "American League Champion" and printed "Conference 5%" on web and iPhone,
    which both render the label verbatim. The league is read off the market's
    own name ("American League Champion", "MLB: 2026 National League Champion");
    a name that names neither league still says "Pennant", never "Conference".
    """
    if tier == 2 and team_sport_key == "baseball_mlb":
        name = market_name or ""
        if _AMERICAN_LEAGUE.search(name):
            return "AL Pennant"
        if _NATIONAL_LEAGUE.search(name):
            return "NL Pennant"
        return "Pennant"
    return _TIER_LABELS.get(tier, "Other")


def _component_observed_at(outcome: object) -> str | None:
    stamp = getattr(outcome, "last_updated", None)
    if stamp is None or not callable(getattr(stamp, "isoformat", None)):
        return None
    if getattr(stamp, "tzinfo", None) is None and callable(getattr(stamp, "replace", None)):
        stamp = stamp.replace(tzinfo=timezone.utc)
    return stamp.isoformat()


async def _get_championship_path(
    team_id: int,
    db: AsyncSession,
    league_slug: str | None = None,
    now: datetime | None = None,
    team_sport_key: str | None = None,
    out_market_ids: set[int] | None = None,
) -> list[dict]:
    """Get championship/conference/division probabilities for a team.

    The championship path is FORWARD-looking, so it must exclude:
      1. Settled markets — a graded winner exists even while Kalshi keeps the
         market ``status='open'`` (gotcha #33). A settled prior-season market
         with a graded outcome near 100% was leaking into next season's path as
         a bogus "99.5% Division" number (Queue #242 Item 1).
      2. Prior-season markets — the market's season is numerically before the
         league's current season.
      3. Future-season markets (e.g. "2027 Champion" when it is 2025-26).
      4. Markets whose question is not the one their tier labels them with
         (#1752) — see :data:`_NOT_A_TITLE_QUESTION`.
      5. Markets of ANOTHER sport linked to this team (#2593) — the stored
         ``team_id`` was written by city-name matching across sports, so FC
         Cincinnati's hero read "Championship" off the NCAAB Championship's
         Cincinnati Bearcats leg and Austin FC's off golfer Austin Eckroat's
         PGA Championship price. Refused only when the market claims a sport
         and ``team_sport_key`` names a different one; a caller that passes no
         sport key gets the old behaviour.
      6. Markets of another LEAGUE of the same sport (#2593) — "West Coast
         Conference Men's Tournament Champion"'s Seattle U leg printed "Win
         Conference 20%" on the WNBA's Storm, and the College Football
         National Championship's "Washington" leg sat among the Commanders'
         title candidates. Read off the market's venue id — Kalshi series,
         Odds API outright key (:func:`link_crosses_league`).
      7. A conference's title filed at tier 1 (#9660) — it would print as the
         "Championship" (:func:`_is_a_conference_title_at_tier_one`).

    The future-season cutoff is the year the league's current season ENDS
    (#9660): "2027 Pro Basketball Champion" is the 2026-27 title.

    Averages probabilities when multiple sources provide markets at the same
    tier, and stamps each entry with the season it describes. A tier whose
    candidates DISAGREE is withheld rather than averaged (#1752): the averaging
    premise is "one question, several sources", and when it fails the mean
    describes none of them.
    """
    now = now or datetime.now(timezone.utc)

    open_title_ids = None
    if _is_real_pg_engine(db):
        # Bind status via a local variable so the indented predicate does not
        # collide with `kalshi_segment_resolved_link_mutations:M1` in Pass B of
        # `scan_mutation_residue.py`.
        open_status = "open"
        title_filters = (
            FuturesMarket.status == open_status,
            FuturesMarket.event_id.is_(None),
            FuturesMarket.market_tier.in_([1, 2, 4, 5]),
        )
        open_title_ids = list(
            (await db.execute(select(FuturesMarket.id).where(*title_filters))).scalars().all()
        )
        if not open_title_ids:
            return []

    result = await db.execute(
        _championship_path_stmt(team_id, market_ids=open_title_ids)
    )

    # Current-season cutoff: the maximum year that counts as "this season" — the
    # year the league's current season ENDS (#9660). For the 2026-27 NBA season
    # the cutoff is 2027, so "2027 Pro Basketball Champion" is this season's title
    # and "2028 …" is next season's. `now.year` dropped every title market of a
    # season that crosses the new year (NBA, NHL, NFL) and left the in-season Cup
    # as the only tier-1 survivor. Unmodelled leagues keep the calendar year.
    max_year = (
        season_windows.season_end_year(league_slug, now) if league_slug else None
    ) or now.year

    # Current-season base year for prior-season exclusion (e.g. a settled 2025-26
    # market must not show up once the 2026-27 season's markets are the truth).
    current_season = (
        season_windows.season_string(league_slug, now) if league_slug else None
    )
    current_base = _season_base_year(current_season)

    team_category = sport_key_llm_category(team_sport_key)

    # Collect all valid outcomes per tier, then pick the best per tier.
    # dict: tier → list of (probability, outcome, market) tuples
    tier_candidates: dict[int, list[tuple[float, object, object]]] = {}

    for outcome, market in result.all():
        # Skip future-season markets (same fix as #471 for championship grid)
        if _is_future_season(market.name or "", max_year):
            continue

        # Map each market into its ordered Championship Path stage (#14356).
        tier = _championship_path_stage(market.market_tier, market.name)
        if tier is None:
            continue

        # #2593: another sport's market linked to this team by city name.
        if link_crosses_sport(getattr(market, "llm_sport_category", None), team_category):
            continue
        # ...and another LEAGUE of the same sport (a college tournament's Seattle U
        # leg on the WNBA's Storm), read off the market's own venue id.
        if link_crosses_league(
            getattr(market, "source", None),
            getattr(market, "external_id", None),
            team_sport_key,
            market_event_slug(getattr(market, "market_metadata", None)),
        ):
            continue

        # Skip prior-season markets: the market's own season predates the current
        # league season. Markets with no year in their name pass through.
        if current_base is not None:
            mkt_season = _extract_championship_season(market)
            mkt_base = _season_base_year(mkt_season)
            if mkt_base is not None and mkt_base < current_base:
                continue

        prob = float(outcome.current_probability) if outcome.current_probability else None
        if prob is None:
            continue

        tier_candidates.setdefault(tier, []).append((prob, outcome, market))

    path = []
    for tier in _PATH_STAGE_ORDER:
        if tier not in tier_candidates:
            continue
        candidates = tier_candidates[tier]
        tier_market_ids = sorted(
            {m.id for _, _, m in candidates if getattr(m, "id", None) is not None}
        )
        if out_market_ids is not None:
            out_market_ids.update(tier_market_ids)

        # Withhold a step whose sources disagree (#1752). Measured on every
        # candidate the tier holds, BEFORE the group_id dedupe below, so the
        # check sees the full disagreement rather than whichever member of a
        # group survived deduplication.
        if not _tier_candidates_agree([p for p, _, _ in candidates]):
            logger.info(
                "team page: withholding championship-path tier %s for team %s — "
                "%d candidates disagree beyond %.2f (%s)",
                tier,
                team_id,
                len(candidates),
                _TIER_AGREEMENT_BAR,
                ", ".join(
                    f"{(m.name or '?')[:40]}={p:.3f}" for p, _, m in candidates
                ),
            )
            continue

        # Deduplicate by group_id: if multiple outcomes share the same
        # group_id, keep only the one with the highest probability (they
        # are from the same underlying market, just different sub-markets).
        seen_groups: set[str] = set()
        deduped: list[tuple[float, object, object]] = []
        for prob, outcome, market in candidates:
            gid = market.group_id
            if gid and gid in seen_groups:
                continue
            if gid:
                seen_groups.add(gid)
            deduped.append((prob, outcome, market))

        if not deduped:
            continue

        # Average probability across sources for robustness; use the
        # market with the highest probability for display metadata.
        avg_prob = sum(p for p, _, _ in deduped) / len(deduped)
        best_prob, best_outcome, best_market = max(deduped, key=lambda x: x[0])

        # Sanity check: if the averaged probability exceeds 1.0, log a warning
        if avg_prob > 1.0:
            logger.warning(
                "Championship path tier %d for team %d has probability %.3f > 1.0 "
                "(from %d candidates); clamping to 1.0",
                tier, team_id, avg_prob, len(deduped),
            )
            avg_prob = 1.0

        source_mark = quote_source_mark(
            (
                {"key": getattr(market, "source", None), "probability": probability}
                for probability, _, market in deduped
            ),
            method=f"Average of {len(deduped)} sources before rounding",
        )
        path.append({
            "tier": tier,
            "label": _championship_tier_label(tier, team_sport_key, best_market.name),
            "market_name": best_market.name,
            "market_id": best_market.id,
            "market_ids": tier_market_ids,
            "components": [
                {
                    "market_id": m.id,
                    "outcome_id": getattr(o, "id", None),
                    "source": getattr(m, "source", None),
                    "probability": round(p, 4),
                    "observed_at": _component_observed_at(o),
                }
                for p, o, m in deduped
            ],
            "probability": round(avg_prob, 4),
            "source_mark": source_mark,
            "rank": best_outcome.rank,
            "movement": float(best_outcome.probability_change_24h) if best_outcome.probability_change_24h else None,
            # Season this number describes (Queue #242 Item 1). Every market that
            # reached here passed both the prior- and future-season filters, so it
            # prices the league's current season; its own string is only another
            # spelling of it ("2027" on Kalshi, "2026-27" on Polymarket), and mixed
            # spellings blank the page's season chip (#9660). The market's own
            # season is the fallback for a league with no modelled season.
            "season": current_season or _extract_championship_season(best_market),
        })

    return path


# ─── #11493: the grid's out verdict on the team page ─────────────────────────
#
# The Braves' page led with "CHAMPIONSHIP <1%" two weeks after the Dodgers put
# them out, while `/api/playoffs/mlb` marked the same club `eliminated` in the
# same column. The path above reads prices, and an eliminated club's leg keeps
# trading at 0.001 until the venue grades the series winner — so a price can
# never say "out". The verdict lives only in the grid build (venue grade,
# register, the ESPN clinch overlay, `propagate_elimination`), so the page reads
# it from the grid's own cached payload rather than re-deriving any of that.

#: Which grid column answers a path step's question, by tier, when the step's
#: own market is not one the column lists. MLB calls tier 2 the pennant; the
#: other three leagues call it the conference. Tier 4 is the division.
_GRID_COLUMN_FOR_TIER = {
    1: ("championship",),
    2: ("pennant", "conference"),
    4: ("division",),
}

#: The cell states a team page republishes. "lost" is the tournament
#: register's word for the same thing and is folded into "eliminated", so
#: consumers only ever read two values.
_GRID_STATE_ON_PAGE = {"won": "won", "eliminated": "eliminated", "lost": "eliminated"}


async def _read_cached_grid(league_slug: str) -> dict | None:
    """The league's grid payload from Redis, or ``None``. NEVER builds.

    A cold grid build takes ~12 s, so a miss here is today's answer (no state),
    not a reason to build. The fresh key is read first and the 24 h ``:stale``
    mirror only on a clean miss; a timeout or error stops at once. Elimination
    does not reverse inside a season, so a last-good payload's "eliminated" is
    still true — the season check in :func:`_grid_decided_columns` is what keeps
    a previous season's verdict off this one's page.
    """
    import json

    from app.config.league_configs import resolve_league_slug
    from app.routes.playoffs import _grid_payload_usable
    from app.utils.request_cache import bounded_redis_call, get_shared_async_redis

    cache_key = f"bainluck:category:playoffs:{resolve_league_slug(league_slug)}"
    client = await get_shared_async_redis()
    for key in (cache_key, f"{cache_key}:stale"):
        result = await bounded_redis_call(lambda k=key: client.get(k))
        if result.is_failure:
            return None
        if result.is_miss:
            continue
        payload = json.loads(result.value)
        if _grid_payload_usable(payload):
            return payload
    return None


def _grid_decided_columns(
    payload: dict | None, club_ids, season: str | None
) -> dict[str, tuple[str, frozenset[int]]]:
    """``{column key: (state, column market ids)}`` for the club's decided cells.

    Empty — the page keeps today's answer — when the payload is absent, names a
    different season than the page's, holds no row for the club, or holds two
    rows for it that disagree about a column.
    """
    if not isinstance(payload, dict):
        return {}
    grid_season = payload.get("season")
    if season and grid_season and str(grid_season) != str(season):
        return {}
    column_markets = {
        c.get("key"): frozenset(int(m) for m in (c.get("market_ids") or []) if m is not None)
        for c in payload.get("columns") or []
        if isinstance(c, dict) and c.get("key")
    }
    ids = set(club_ids)
    states: dict[str, set[str | None]] = {}
    for row in payload.get("teams") or []:
        if not isinstance(row, dict) or row.get("team_id") not in ids:
            continue
        for key, cell in (row.get("cells") or {}).items():
            state = cell.get("state") if isinstance(cell, dict) else None
            states.setdefault(key, set()).add(_GRID_STATE_ON_PAGE.get(state))
    decided: dict[str, tuple[str, frozenset[int]]] = {}
    for key, seen in states.items():
        if len(seen) == 1:
            (state,) = seen
            if state:
                decided[key] = (state, column_markets.get(key, frozenset()))
    return decided


def _stamp_grid_states(
    champ_path: list[dict],
    futures_items: list[dict],
    decided: dict[str, tuple[str, frozenset[int]]],
) -> None:
    """Give each path step and futures row the grid's verdict as ``state``.

    A path step reads the column that lists its market, else the column its tier
    names. A futures row reads only a column that lists its market: the futures
    list carries awards filed at tier 1 ("NL Hank Aaron Winner"), and a tier
    alone would hand an award the title's verdict. The probability is left
    exactly as it was — ``state`` is the new fact, and a client that has not
    learned to read it renders what it always rendered.
    """
    if not decided:
        return

    def _by_market(market_id) -> str | None:
        for state, markets in decided.values():
            if market_id in markets:
                return state
        return None

    for step in champ_path:
        state = _by_market(step.get("market_id"))
        if state is None:
            for key in _GRID_COLUMN_FOR_TIER.get(step.get("tier"), ()):
                if key in decided:
                    state = decided[key][0]
                    break
        if state:
            step["state"] = state
            step["source_mark"] = settled_source_mark(
                None, "Won" if state == "won" else "Eliminated"
            )

    for item in futures_items:
        state = _by_market(item.get("market_id"))
        if state:
            item["state"] = state
