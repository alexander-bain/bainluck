"""Canonical team identity resolution.

Single service for resolving team identities across all data sources.
Replaces ad-hoc team name matching scattered across espn_sync, statpal_sync,
prediction_market_matching, team_linking, and events.py.

Resolution priority:
1. Exact match on team_identity_mapping by (source, source_id, sport_key)
2. Exact match on team_identity_mapping by (source, source_name, sport_key)
3. Fuzzy name match on team_identity_mapping.source_name (any source)
4. Fuzzy name match on teams.name / teams.alternate_names
5. Return None

Auto-registration: when fuzzy matching succeeds, the mapping is registered
so subsequent lookups are O(1). That cache is why steps 3 and 4 refuse a tie
rather than break it: a guess written here is read back at step 2 as an exact
match.

Not forever (#12534): a stored link is asked, before it answers, whether another
club in the league carries exactly that name while its own club does not. If so it
is passed over, the search goes on without that club, and finding the right one
moves the stored link. So a wrong link corrects itself the next time it is used.

Both fuzzy steps score twice — first under ``_strict_name``, which keeps a
trailing initial, and only then under ``normalize_name``, which strips it as a
reserve-team suffix ("Los Angeles C" -> "los angeles"). Kalshi abbreviates a
club to city plus initial, so the strict pass is the one that can tell the
Chargers from the Rams; the loose pass stays behind it for the soccer reserve
sides it was written for.
"""

import logging
import re
import time
from collections.abc import Collection
from typing import Optional

from sqlalchemy import select, or_, func
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.models.models import Sport, Team, TeamIdentityMapping
from app.utils.name_normalization import (
    names_a_different_club,
    normalize_name,
    normalize_team_name,
)
from app.utils.sport_keys import SPORT_LEAGUE_MAP

logger = logging.getLogger(__name__)


# "St.Louis Cardinals" and "St. Louis Cardinals" name one club. `normalize_name`
# repairs the missing space; `normalize_team_name` does not, so the strict form
# below applies the same repair before it.
_PERIOD_WITHOUT_SPACE_RE = re.compile(r"\.([A-Za-z])")


def _strict_name(name: str) -> str:
    """Normalize for matching WITHOUT stripping a trailing single letter.

    ``normalize_name`` treats a trailing "C"/"B"/"W"/"II" as a reserve-team suffix
    — correct for "Barcelona B", ruinous for Kalshi's "Los Angeles C", where that
    letter is the only thing separating the Chargers from the Rams. This is the
    form that keeps it. Both sides of a comparison must use the same one.
    """
    if not name:
        return ""
    return normalize_team_name(_PERIOD_WITHOUT_SPACE_RE.sub(r". \1", name))


_SCORE_EXACT = 100
_SCORE_CANDIDATE_WITHIN_TARGET = 60
_SCORE_TARGET_WITHIN_CANDIDATE = 50
_SCORE_LAST_WORD = 40

# Below this a match is not trusted enough to resolve, let alone to register.
_MATCH_FLOOR = 40

# Name-only venue identities have no provider team ID to corroborate a fuzzy
# hit. The futures caller is another entrance for the same venue names.
_VENUE_NAME_SOURCES = frozenset({"kalshi", "polymarket", "futures"})
#: Every source whose stored link rests on a NAME alone (#12534). StatPal's and the
#: Odds API's links are no better proved than a venue's, so they answer to the same
#: "does another club in this league carry exactly this name?" check.
_NAME_ONLY_SOURCES = _VENUE_NAME_SOURCES | {"statpal", "odds_api"}
#: How long the answer to that check is kept, so that a feed that asks about the same
#: stored link every minute does not read the league's team list every minute.
_LINK_CHECK_TTL_S = 3600.0
_LINK_CHECK_LIMIT = 4096
_ESPN_SCHOOL_LOCATION_LEAGUES = frozenset({"baseball_ncaa", "lacrosse_ncaa"})
_NAME_WITNESS_LIMIT = 2048
_WOMENS_TEAM_SUFFIX = re.compile(r"\(\s*(?:w|women(?:['’]s)?)\s*\)\s*$", re.IGNORECASE)


def _venue_name_conflicts_with_league(
    source: str, sport_key: str, source_name: Optional[str]
) -> bool:
    if source not in _VENUE_NAME_SOURCES or not source_name:
        return False
    _, league = SPORT_LEAGUE_MAP.get(sport_key, ("", ""))
    if not league.startswith("mens-"):
        return False
    # The name normalizer drops parenthetical suffixes. Check the raw name
    # before a cache hit or an alias can erase this contradiction.
    if not _WOMENS_TEAM_SUFFIX.search(source_name):
        return False
    logger.warning(
        "Team identity refused (#12534): source=%r name=%r sport=%r: "
        "women's team name in a men's league",
        source,
        source_name,
        sport_key,
    )
    return True


def _fuzzy_score(candidate: str, target: str) -> int:
    """Score how well ``candidate`` matches ``target`` (both pre-normalized).

    Returns 0 for no match, higher is better.
    - Exact match: 100
    - Candidate contained in target: 60
    - Target contained in candidate: 50
    - Last-word match (mascot): 40
    - No match: 0

    The two containment directions score differently because they say different
    things about the candidate. "los angeles d" inside "los angeles dodgers"
    explains every character of the candidate; "los angeles" inside
    "los angeles d" leaves the one character that decides which Los Angeles club
    this is unaccounted for. Scored the same — as they were until #7188 — the
    Dodgers and the Angels (whose ``alternate_names`` carry the bare city) tied
    at 60 and the winner was whichever row the query returned first.
    """
    if not candidate or not target:
        return 0

    # Exact match
    if candidate == target:
        return _SCORE_EXACT

    # Containment — only if both long enough to avoid "LA" false positives
    if len(candidate) >= 4 and len(target) >= 4:
        if candidate in target:
            return _SCORE_CANDIDATE_WITHIN_TARGET
        if target in candidate:
            return _SCORE_TARGET_WITHIN_CANDIDATE

    # Last-word match (mascot): "Lakers" == last word of "Los Angeles Lakers"
    target_parts = target.split()
    candidate_parts = candidate.split()
    if len(target_parts) > 1 and len(candidate_parts) == 1:
        if candidate == target_parts[-1] and len(candidate) >= 4:
            return _SCORE_LAST_WORD
    if len(candidate_parts) > 1 and len(target_parts) == 1:
        if target == candidate_parts[-1] and len(target) >= 4:
            return _SCORE_LAST_WORD

    return 0


def _own_names(team: Team) -> list[str]:
    """A club's name and its aliases."""
    return [n for n in (team.name, *(team.alternate_names or [])) if isinstance(n, str)]


def _explains(names: list[str], source_name: str) -> bool:
    """Does one of these names account for the WHOLE of what the source said?

    "Wolves" is explained by "Wolves"; "Wynnum Wolves" is not.
    """
    wanted = _strict_name(source_name)
    return any(
        _fuzzy_score(wanted, _strict_name(name)) >= _SCORE_CANDIDATE_WITHIN_TARGET
        for name in names
    )


def _sole_best_team(
    scored: list[tuple[int, int]], floor: int = _MATCH_FLOOR
) -> tuple[Optional[int], bool]:
    """``(team_id, ambiguous)`` for the best score at or above ``floor``.

    ``scored`` is ``(team_id, score)`` in whatever order the query returned.
    Several entries naming the SAME team is agreement, not ambiguity — a club has
    many mapping rows and many alternate names. Two DISTINCT teams tied at the top
    is ambiguity, and the old ``score > best_score`` accumulator resolved it by
    heap order; ``resolve_team`` then wrote that guess into
    ``team_identity_mapping``, where it answered every later lookup for the name at
    score 100, before any fuzzy matching ran. A coin flip became a fact (#7188).

    Any tie between distinct teams refuses, an exact one included. Two rows
    carrying literally the same name are sometimes duplicates of one club
    ("New York R" beside "New York Rangers") and sometimes two real clubs sharing
    a city alias — the Cubs and the White Sox both answer to "Chicago" — and this
    function cannot tell them apart. Guessing is what it is here to stop; folding
    the duplicates is #2693's job.

    The second element distinguishes "nothing came close" from "several did".
    Callers must not fall back to a looser reading of an ambiguous name: the
    looser form is the one that threw away the distinguishing letter, so it turns
    a refusal into a confident wrong answer.
    """
    best_score = 0
    winners: set[int] = set()

    for team_id, score in scored:
        if score < floor:
            continue
        if score > best_score:
            best_score = score
            winners = {team_id}
        elif score == best_score:
            winners.add(team_id)

    if len(winners) == 1:
        return next(iter(winners)), False
    return None, bool(winners)


def _sole_literal_match(name: str, candidates: list[tuple[int, list[str]]]) -> Optional[int]:
    """The one team carrying ``name`` verbatim, ignoring case and outer space.

    This runs before any normalization because normalization is lossy in ways that
    matter here: ``_strict_name`` folds "St Louis Blues" and "St. Louis Blues" to
    one string, and those are two rows for one club, so the tie rule below would
    refuse a club asked for by its own exact name. A raw match is the strongest
    evidence available and only one row has it.
    """
    wanted = name.strip().casefold()
    if not wanted:
        return None
    holders = {
        team_id
        for team_id, raw_names in candidates
        if any(raw.strip().casefold() == wanted for raw in raw_names)
    }
    return next(iter(holders)) if len(holders) == 1 else None


def _resolve_scored(
    strict_scored: list[tuple[int, int]],
    loose_scored: list[tuple[int, int]],
    floor: int = _MATCH_FLOOR,
) -> Optional[int]:
    """Pick a team from the strict scores, falling back to the loose ones.

    The loose pass is a fallback for "the strict form found no purchase at all",
    never a tiebreak for "the strict form was inconclusive". ``normalize_name``
    strips the trailing initial, so for a fragment like "Los Angeles C" the loose
    form is strictly less informative than what the caller asked about: a lone
    cached row named "Los Angeles" scores 50 against the strict form and 100
    against the loose one. Consulting it whenever the strict pass fell short would
    convert exactly the ambiguity this module exists to refuse into a confident
    wrong club (CERT-3130).
    """
    best, ambiguous = _sole_best_team(strict_scored, floor)
    if best is not None:
        return best
    if ambiguous or any(score > 0 for _, score in strict_scored):
        return None

    best, _ambiguous = _sole_best_team(loose_scored, floor)
    return best


# =============================================================================
# TeamIdentityService
# =============================================================================

class TeamIdentityService:
    """Resolves team identities across external data sources."""

    def __init__(self) -> None:
        #: ``(team id, its name, source, sport, name asked) -> (when, another club?)``.
        #: Plain values only, never a Team row (gotcha #6).
        self._link_checks: dict[tuple, tuple[float, bool]] = {}

    async def resolve_team(
        self,
        session: AsyncSession,
        source: str,
        sport_key: str,
        *,
        source_id: Optional[str] = None,
        source_name: Optional[str] = None,
        source_abbreviation: Optional[str] = None,
    ) -> Optional[Team]:
        """Find our Team record for a team from any external source.

        Resolution priority:
        1. Exact match by (source, source_id, sport_key) in mapping table
        2. Exact match by (source, source_name, sport_key) in mapping table
        3. Fuzzy name match on mapping table source_name (any source)
        4. Fuzzy name match on teams.name / teams.alternate_names
        5. Return None

        When step 3 or 4 succeeds, auto-registers the mapping for future lookups.
        A stored link that names another club is passed over (#12534), and that
        club takes no further part in the search.
        """
        passed_over: set[int] = set()

        # Step 1: Exact source_id match
        if source_id:
            team = await self._lookup_by_source_id(session, source, source_id, sport_key)
            if team:
                return team

        if _venue_name_conflicts_with_league(source, sport_key, source_name):
            return None

        # Step 2: Exact source_name match
        if source_name:
            team = await self._lookup_by_source_name(session, source, source_name, sport_key)
            if team:
                if not await self._stored_link_names_another_club(
                    session, team, source, sport_key, source_name
                ):
                    return team
                passed_over.add(team.id)
                team = await self._sole_club_with_this_name(
                    session, sport_key, source_name, exclude=passed_over
                )
                if team and await self.register_team_identity(
                    session, team.id, source, sport_key,
                    source_id=source_id,
                    source_name=source_name,
                    source_abbreviation=source_abbreviation,
                ):
                    logger.info(
                        "Team link corrected (#12534): source=%r name=%r sport=%r "
                        "now team_id=%s", source, source_name, sport_key, team.id,
                    )
                    return team

        # StatPal lists reserve, youth and other-city sides our leagues do not
        # hold: "West Ham U21", "Wynnum Wolves", "HEBC Hamburg". A club whose name
        # is only PART of what StatPal said is not that side (#12534).
        whole_name = source == "statpal"

        # Step 3: Fuzzy match on mapping table (any source)
        name_to_match = source_name or source_abbreviation
        if name_to_match:
            team = await self._fuzzy_match_mappings(
                session, name_to_match, sport_key,
                exclude=passed_over, whole_name=whole_name,
            )
            if team:
                admitted = await self.register_team_identity(
                    session, team.id, source, sport_key,
                    source_id=source_id,
                    source_name=source_name,
                    source_abbreviation=source_abbreviation,
                )
                return team if admitted else None

        # Step 4: Fuzzy match on teams table
        if name_to_match:
            team = await self._fuzzy_match_teams(
                session, name_to_match, sport_key,
                exclude=passed_over, whole_name=whole_name,
            )
            if team:
                admitted = await self.register_team_identity(
                    session, team.id, source, sport_key,
                    source_id=source_id,
                    source_name=source_name,
                    source_abbreviation=source_abbreviation,
                )
                return team if admitted else None

        return None

    async def register_team_identity(
        self,
        session: AsyncSession,
        team_id: int,
        source: str,
        sport_key: str,
        *,
        source_id: Optional[str] = None,
        source_name: Optional[str] = None,
        source_abbreviation: Optional[str] = None,
    ) -> bool:
        """Admit and upsert an identity; False preserves a refused team binding.

        An abbreviation-only lookup has no mapping to write, but is still an
        admitted lookup. Callers must not return or cache a refused candidate.
        """
        if not source_id and not source_name:
            return True  # Nothing to register, and no identity was refused.

        if _venue_name_conflicts_with_league(source, sport_key, source_name):
            return False

        if await self._espn_mapping_names_another_club(
            session, team_id, source, source_id, source_name, sport_key=sport_key
        ):
            return False

        if await self._venue_mapping_names_another_club(
            session, team_id, source, sport_key, source_name
        ):
            return False

        # Build the values dict
        values = {
            "team_id": team_id,
            "source": source,
            "sport_key": sport_key,
            "source_id": source_id,
            "source_name": source_name,
            "source_abbreviation": source_abbreviation,
            "updated_at": func.now(),
        }

        # Use source_id-based upsert if we have source_id
        if source_id:
            stmt = pg_insert(TeamIdentityMapping).values(values)
            # ON CONFLICT on the partial unique index (source, source_id, sport_key)
            stmt = stmt.on_conflict_do_update(
                index_elements=["source", "source_id", "sport_key"],
                index_where=TeamIdentityMapping.source_id.isnot(None),
                set_={
                    "team_id": stmt.excluded.team_id,
                    "source_name": stmt.excluded.source_name,
                    "source_abbreviation": stmt.excluded.source_abbreviation,
                    "updated_at": func.now(),
                },
            )
            await session.execute(stmt)
        elif source_name:
            # Use source_name-based upsert
            stmt = pg_insert(TeamIdentityMapping).values(values)
            stmt = stmt.on_conflict_do_update(
                index_elements=["source", "source_name", "sport_key"],
                index_where=TeamIdentityMapping.source_name.isnot(None),
                set_={
                    "team_id": stmt.excluded.team_id,
                    "source_abbreviation": stmt.excluded.source_abbreviation,
                    "updated_at": func.now(),
                },
            )
            await session.execute(stmt)

        return True

    async def _stored_link_names_another_club(
        self,
        session: AsyncSession,
        team: Team,
        source: str,
        sport_key: str,
        source_name: str,
    ) -> bool:
        """The write guard below, asked of a link that is already stored (#12534).

        An ordinary link costs nothing: the club's own names explain it. Only an
        unexplained one reads the league's list, and that answer is kept an hour.
        """
        names = _own_names(team)
        if source not in _NAME_ONLY_SOURCES or not names or _explains(names, source_name):
            return False
        key = (team.id, team.name, source, sport_key, source_name)
        held, now = self._link_checks.get(key), time.monotonic()
        if held is not None and now - held[0] < _LINK_CHECK_TTL_S:
            return held[1]
        answer = await self._venue_mapping_names_another_club(
            session, team.id, source, sport_key, source_name
        )
        if len(self._link_checks) >= _LINK_CHECK_LIMIT:
            self._link_checks.clear()
        self._link_checks[key] = (now, answer)
        return answer

    async def _sole_club_with_this_name(
        self,
        session: AsyncSession,
        sport_key: str,
        source_name: str,
        *,
        exclude: Collection[int],
    ) -> Optional[Team]:
        """The one club in this LEAGUE that carries exactly this name, or None.

        Asked only once a stored link has been passed over. The fuzzy steps look
        across the whole sport, where a school's men's and women's sides carry one
        name and tie; the link is for one league, and there the name has one owner.
        """
        wanted = _strict_name(source_name)
        teams = (
            await session.execute(
                select(Team)
                .join(Sport, Sport.id == Team.sport_id)
                .where(Sport.key == sport_key)
                .limit(_NAME_WITNESS_LIMIT + 1)
            )
        ).scalars().all()
        if not wanted or len(teams) > _NAME_WITNESS_LIMIT:
            return None
        holders = [
            t for t in teams
            if t.id not in exclude and wanted in {_strict_name(n) for n in _own_names(t)}
        ]
        return holders[0] if len(holders) == 1 else None

    async def _venue_mapping_names_another_club(
        self,
        session: AsyncSession,
        team_id: int,
        source: str,
        sport_key: str,
        source_name: Optional[str],
    ) -> bool:
        """Refuse a venue name independently witnessed on another league team.

        #12534: a name mismatch alone cannot disprove an alias. Require both a
        contradiction with the target and an exact strict-normalized name/alias
        on a different club in the requested league. Existing mapping rows are
        never witnesses: those are the potentially poisoned cache being guarded.

        Ordinary names/aliases need only a target PK lookup (usually already in
        the session). Only unexplained names read a bounded, narrow league pool;
        never scan the whole sport family for each registration. "Hawks" in the
        NFL must not be contradicted by Monmouth's college-football nickname.
        Multiple exact name witnesses refuse without choosing a destination.
        For NCAA baseball and lacrosse, one ESPN-identified school's exact
        location can also corroborate a contradiction. This field names the
        school in these leagues. It never elects a replacement team.
        """
        if source not in _NAME_ONLY_SOURCES or not source_name or not sport_key:
            return False

        team = await session.get(Team, team_id)
        if team is None:
            logger.warning(
                "Team identity registration refused: missing team_id=%s", team_id
            )
            return True

        wanted = _strict_name(source_name)
        own_names = [team.name, *(team.alternate_names or [])]
        if not wanted or any(
            _fuzzy_score(wanted, _strict_name(name)) >= _SCORE_CANDIDATE_WITHIN_TARGET
            for name in own_names
        ):
            return False
        if not names_a_different_club(source_name, team.name):
            return False

        # The general name normalizer strips parenthetical qualifiers, which
        # can name different schools or squads. ESPN location evidence keeps
        # the exact school spelling apart from case and surrounding whitespace.
        school_name = (
            source_name.strip().casefold()
            if sport_key in _ESPN_SCHOOL_LOCATION_LEAGUES
            else ""
        )
        witness_query = select(Team.id, Team.name, Team.alternate_names, Team.espn_id)
        if school_name:
            witness_query = witness_query.add_columns(Team.location)
        rows = (
            await session.execute(
                witness_query.join(Sport, Sport.id == Team.sport_id)
                .where(Sport.key == sport_key)
                .order_by(Team.id)
                .limit(_NAME_WITNESS_LIMIT + 1)
            )
        ).all()
        if len(rows) > _NAME_WITNESS_LIMIT:
            logger.warning(
                "Team identity registration refused (#12534): witness limit "
                "exceeded for source=%r name=%r team_id=%s sport=%r",
                source,
                source_name,
                team_id,
                sport_key,
            )
            return True

        witnesses = []
        target_in_league = False
        location_matches = 0
        location_witness = None
        own_strict = {_strict_name(name) for name in own_names}
        for row in rows:
            other_id, other_name, other_aliases, other_espn_id = row[:4]
            exact_location = (
                bool(school_name)
                and bool((other_espn_id or "").strip())
                and (row.location or "").strip().casefold() == school_name
            )
            # Count every claim, including this club's own or a duplicate's.
            # Location alone must not decide a name that multiple rows claim.
            if exact_location:
                location_matches += 1
            if other_id == team_id:
                target_in_league = True
                continue
            other_names = [other_name, *(other_aliases or [])]
            other_strict = {_strict_name(name) for name in other_names}
            exact_name = wanted in other_strict
            if not exact_name and not exact_location:
                continue
            # A duplicate row for this club is not an independent contradiction.
            if team.espn_id and other_espn_id and team.espn_id == other_espn_id:
                continue
            if (
                _strict_name(other_name) in own_strict
                or _strict_name(team.name) in other_strict
            ):
                continue
            if not names_a_different_club(team.name, other_name):
                continue
            if exact_name:
                witnesses.append(other_id)
            else:
                location_witness = other_id

        if (
            not witnesses
            and target_in_league
            and location_matches == 1
            and location_witness is not None
        ):
            witnesses.append(location_witness)
        if not witnesses:
            return False
        logger.warning(
            "Team identity registration refused (#12534): source=%r name=%r "
            "does not name team_id=%s (%r); exact witnesses in sport=%r are %s",
            source,
            source_name,
            team_id,
            team.name,
            sport_key,
            witnesses,
        )
        return True

    async def _espn_mapping_names_another_club(
        self,
        session: AsyncSession,
        team_id: int,
        source: str,
        source_id: Optional[str],
        source_name: Optional[str],
        *,
        sport_key: str = "",
    ) -> bool:
        """Would this ESPN registration file one club's id under another club's row?

        #7441. THE AUTO-REGISTER IS WHY THIS DOOR NEEDS A GUARD AT ALL. A fuzzy
        hit at step 3 or 4 of :meth:`resolve_team` is written here, and step 2
        reads it back as an EXACT match forever after — so one wrong hit is not
        one wrong answer, it is a permanent one. #1918's repair rail says the
        same thing from the other side: *"these very rows are written by live
        traffic"*, which is why draining the table has never ended the defect.

        THE WITNESS IS ALREADY IN THE ROW WE ARE POINTING AT. Two clubs cannot
        share an ESPN id, so an ESPN ``source_id`` that disagrees with the target
        team's own ``espn_id`` means one of the two is wrong — the same axiom
        #7419 shipped in ``upsert_team``. Which one is wrong is decided by the
        NAMES, and only a positive answer refuses:

        * the payload names a DIFFERENT club than this row ⇒ the mapping is the
          lie. Refuse it.
        * the payload names THIS row's own club ⇒ the mapping is right and the
          row's stored ``espn_id`` is the wrong one. That is #7419's case,
          already corrected forward in ``upsert_team``, and refusing here would
          block the mapping that becomes correct the moment it lands.

        TWO WITNESSES, NEVER ONE. The id disagreeing is not enough (it is
        #7419's shape too) and the names disagreeing is not enough (a club
        legitimately has spellings a name matcher misses). Both, or nothing.

        ═══ MEASURED, PRODUCTION 2026-09-20 ═══
        1,251 ESPN mappings. 1,177 carry an id that agrees with the team row and
        never reach the name test; 29 point at a row with no stored id to
        disagree with. Of the 45 that contradict, this refuses **38** — every
        one a genuine cross-club claim (``Toronto Maple Leafs`` -> Montreal
        Canadiens, ``Coventry City``/``Hull City`` -> Manchester City,
        ``Manchester United`` -> Newcastle United, ``Real Betis`` -> Real
        Madrid, ``BYU Cougars`` -> Houston Cougars) — and admits **7**:
        ``Ohio State Buckeyes``/``Ohio State Buckeyes`` and ``Wisconsin
        Badgers``/``Wisconsin Badgers`` (#7419's two rows), plus the alias
        shapes ``Army Black Knights``/``Army Knights``, ``Hampton Lady
        Pirates``/``Hampton Pirates``, ``Mississippi State
        Bulldogs``/``Mississippi State``, ``St. John's Red Storm``/``St.
        John's`` and ``Richmond Spiders``/``Richmond Spiders``.

        A refusal writes nothing. The registration result also prevents the
        fuzzy resolver from returning the refused candidate (#12534).

        A target with NO stored id has no id to disagree with. If its own names
        do not explain the payload either, the witness is the club that does hold
        this id: another team in the same league, whose names do. That is how
        Paris Saint-Germain's 160 kept being filed under Paris FC (#12534).
        """
        if source != "espn" or not source_id:
            return False

        team = await session.get(Team, team_id)
        stored = (getattr(team, "espn_id", None) or "").strip() if team else ""
        if team is not None and not stored:
            return await self._espn_id_is_another_clubs(
                session, team, sport_key, str(source_id).strip(), source_name
            )
        if not stored or stored == str(source_id).strip():
            return False

        if not names_a_different_club(source_name, getattr(team, "name", None)):
            return False

        logger.warning(
            "ESPN identity registration refused (#7441): source_id=%r names %r, "
            "but team_id=%s is %r and holds espn_id=%r — two clubs cannot share "
            "one ESPN id, so this mapping would file one club under the other",
            source_id,
            source_name,
            team_id,
            getattr(team, "name", None),
            stored,
        )
        return True

    async def _espn_id_is_another_clubs(
        self,
        session: AsyncSession,
        team: Team,
        sport_key: str,
        espn_id: str,
        source_name: Optional[str],
    ) -> bool:
        """Does another club in this league hold ``espn_id`` AND answer to this name?

        Both, for the reason the caller gives: a row can wear a foreign id (#7419),
        and then its names do not explain the payload and nothing is refused.
        """
        if not source_name or not sport_key or _explains(_own_names(team), source_name):
            return False
        others = (
            await session.execute(
                select(Team)
                .join(Sport, Sport.id == Team.sport_id)
                .where(Sport.key == sport_key, Team.espn_id == espn_id, Team.id != team.id)
                .limit(5)
            )
        ).scalars().all()
        for other in others:
            if _explains(_own_names(other), source_name):
                logger.warning(
                    "ESPN identity registration refused (#12534): source_id=%r names "
                    "%r, which is team_id=%s (%r), not team_id=%s (%r)",
                    espn_id, source_name, other.id, other.name, team.id, team.name,
                )
                return True
        return False

    async def resolve_from_kalshi_ticker(
        self,
        session: AsyncSession,
        ticker: str,
    ) -> tuple[Optional[Team], Optional[Team]]:
        """Extract and resolve both teams from a Kalshi game ticker.

        Uses ``extract_teams_from_ticker()`` from prediction_market_matching.py
        to parse team name fragments, then resolves each via the mapping table.
        """
        from app.utils.prediction_market_matching import extract_teams_from_ticker
        from app.utils.sport_keys import get_sport_key_from_ticker

        result = extract_teams_from_ticker(ticker)
        if not result:
            return (None, None)

        team_a_name, team_b_name = result
        sport_key = get_sport_key_from_ticker(ticker) or ""

        team_a = await self.resolve_team(
            session, "kalshi", sport_key,
            source_name=team_a_name,
        )
        team_b = await self.resolve_team(
            session, "kalshi", sport_key,
            source_name=team_b_name,
        )
        return (team_a, team_b)

    async def find_teams_for_event(
        self,
        session: AsyncSession,
        home_team_name: str,
        away_team_name: str,
        sport_key: str,
    ) -> tuple[Optional[Team], Optional[Team]]:
        """Resolve home and away teams for an event."""
        home = await self.resolve_team(
            session, "odds_api", sport_key,
            source_name=home_team_name,
        )
        away = await self.resolve_team(
            session, "odds_api", sport_key,
            source_name=away_team_name,
        )
        return (home, away)

    async def get_mappings_for_team(
        self,
        session: AsyncSession,
        team_id: int,
    ) -> list[TeamIdentityMapping]:
        """Get all identity mappings for a team (admin/debug use)."""
        result = await session.execute(
            select(TeamIdentityMapping).where(
                TeamIdentityMapping.team_id == team_id,
            ).order_by(TeamIdentityMapping.source)
        )
        return list(result.scalars().all())

    async def get_unmapped_teams(
        self,
        session: AsyncSession,
        sport_key: Optional[str] = None,
    ) -> list[Team]:
        """Find teams with no identity mappings (need attention)."""
        subq = select(TeamIdentityMapping.team_id).distinct()
        query = select(Team).where(~Team.id.in_(subq))
        if sport_key:
            from app.models.models import Sport
            sport_subq = select(Sport.id).where(Sport.key == sport_key)
            query = query.where(Team.sport_id.in_(sport_subq))
        result = await session.execute(query.order_by(Team.name).limit(200))
        return list(result.scalars().all())

    # ── Private helpers ──────────────────────────────────────────────────────

    async def _lookup_by_source_id(
        self,
        session: AsyncSession,
        source: str,
        source_id: str,
        sport_key: str,
    ) -> Optional[Team]:
        """Step 1: exact match on (source, source_id, sport_key)."""
        result = await session.execute(
            select(Team).join(
                TeamIdentityMapping,
                TeamIdentityMapping.team_id == Team.id,
            ).where(
                TeamIdentityMapping.source == source,
                TeamIdentityMapping.source_id == source_id,
                or_(
                    TeamIdentityMapping.sport_key == sport_key,
                    TeamIdentityMapping.sport_key.is_(None),
                ),
            ).limit(1)
        )
        return result.scalar_one_or_none()

    async def _lookup_by_source_name(
        self,
        session: AsyncSession,
        source: str,
        source_name: str,
        sport_key: str,
    ) -> Optional[Team]:
        """Step 2: exact match on (source, source_name, sport_key)."""
        result = await session.execute(
            select(Team).join(
                TeamIdentityMapping,
                TeamIdentityMapping.team_id == Team.id,
            ).where(
                TeamIdentityMapping.source == source,
                TeamIdentityMapping.source_name == source_name,
                or_(
                    TeamIdentityMapping.sport_key == sport_key,
                    TeamIdentityMapping.sport_key.is_(None),
                ),
            ).limit(1)
        )
        return result.scalar_one_or_none()

    async def _fuzzy_match_mappings(
        self,
        session: AsyncSession,
        name: str,
        sport_key: str,
        *,
        exclude: Collection[int] = (),
        whole_name: bool = False,
    ) -> Optional[Team]:
        """Step 3: fuzzy match against mapping table source_name (any source).

        ``whole_name``: a match must account for every word of ``name``, squad mark
        included, so the loose form that drops one ("U21", "II") is not consulted.
        """
        name_strict = _strict_name(name)
        name_loose = "" if whole_name else normalize_name(name)
        if not name_strict and not name_loose:
            return None

        # Get sport key prefix for sport-scoped matching
        prefix = sport_key.split("_")[0] if sport_key and "_" in sport_key else sport_key

        # Query all mappings for this sport family
        result = await session.execute(
            select(TeamIdentityMapping).where(
                TeamIdentityMapping.source_name.isnot(None),
                or_(
                    TeamIdentityMapping.sport_key == sport_key,
                    TeamIdentityMapping.sport_key.like(f"{prefix}%") if prefix else True,
                    TeamIdentityMapping.sport_key.is_(None),
                ),
            )
        )
        mappings = result.scalars().all()

        strict_scored: list[tuple[int, int]] = []
        loose_scored: list[tuple[int, int]] = []
        literal: list[tuple[int, list[str]]] = []

        for mapping in mappings:
            if mapping.team_id is None or mapping.team_id in exclude:
                continue
            source_name = str(mapping.source_name)
            literal.append((mapping.team_id, [source_name]))
            strict_scored.append(
                (mapping.team_id, _fuzzy_score(name_strict, _strict_name(source_name)))
            )
            loose_scored.append(
                (mapping.team_id, _fuzzy_score(name_loose, normalize_name(source_name)))
            )

        # The cache only answers on a name that accounts for the whole fragment.
        # A row named "Los Angeles" is a fact about the city, not about
        # "Los Angeles D", and letting it answer at 50 preempts step 4 — where the
        # canonical teams table would have said Dodgers (CERT-3130).
        best_team_id = _sole_literal_match(name, literal) or _resolve_scored(
            strict_scored, loose_scored, floor=_SCORE_CANDIDATE_WITHIN_TARGET
        )

        if best_team_id is not None:
            team_result = await session.execute(
                select(Team).where(Team.id == best_team_id)
            )
            return team_result.scalar_one_or_none()
        return None

    async def _fuzzy_match_teams(
        self,
        session: AsyncSession,
        name: str,
        sport_key: str,
        *,
        exclude: Collection[int] = (),
        whole_name: bool = False,
    ) -> Optional[Team]:
        """Step 4: fuzzy match on teams.name / teams.alternate_names.

        ``whole_name`` as in step 3, and a club named by only part of ``name`` is
        not a match.
        """
        name_strict = _strict_name(name)
        name_loose = "" if whole_name else normalize_name(name)
        if not name_strict and not name_loose:
            return None

        # Get sport key prefix for sport-scoped matching
        prefix = sport_key.split("_")[0] if sport_key and "_" in sport_key else sport_key

        # Query teams for this sport family
        from app.models.models import Sport
        query = select(Team)
        if prefix:
            query = query.join(Sport, Sport.id == Team.sport_id).where(
                Sport.key.like(f"{prefix}%")
            )
        result = await session.execute(query)
        teams = result.scalars().all()

        strict_scored: list[tuple[int, int]] = []
        loose_scored: list[tuple[int, int]] = []
        literal: list[tuple[int, list[str]]] = []
        by_id: dict[int, Team] = {}

        for team in teams:
            if team.id in exclude:
                continue
            by_id[team.id] = team
            candidate_names = [team.name] + [str(alt) for alt in (team.alternate_names or [])]
            literal.append((team.id, candidate_names))
            strict_scored.append((
                team.id,
                max(_fuzzy_score(name_strict, _strict_name(n)) for n in candidate_names),
            ))
            loose_scored.append((
                team.id,
                max(_fuzzy_score(name_loose, normalize_name(n)) for n in candidate_names),
            ))

        best_team_id = _sole_literal_match(name, literal) or _resolve_scored(
            strict_scored, loose_scored,
            floor=_SCORE_CANDIDATE_WITHIN_TARGET if whole_name else _MATCH_FLOOR,
        )

        if best_team_id is not None:
            return by_id[best_team_id]
        return None


# Module-level singleton for convenience
team_identity_service = TeamIdentityService()
