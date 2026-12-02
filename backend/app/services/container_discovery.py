"""Which published collections a reader can be offered, and the card each one is. #9653 (v3, #9217).

**SHIP: a reader finds the right NFL week or MLB postseason hub from Search,
Browse and Discover, and every entry opens the same hub.** (Pillar: MATCHING /
DISCOVER.)

This is the bounded PRODUCER those three entry points share. It answers one
question — "of these collections, which may a reader be offered, and what is
the card?" — and nothing else. It does not rank, does not reserve a slot, and
does not decide membership. Where a card goes, and whether it goes anywhere, is
the consuming route's existing ranking (the Discover placement is
relevance-based, never a mandatory slot: #9653's acceptance).

ONE IDENTITY, ONE DESTINATION. The card reuses #9636's edition identity
(``edition_for_slug`` — the adapters' own slug builders, round-tripped) and its
destination (``container_destination``), so an entry from Search and an entry
from Discover cannot name two different hubs, and the hub they open
(``GET /api/containers/{slug}``) describes the same revision the card was cut
from.

ELIGIBLE MEANS ALL OF THESE, AND FAILS CLOSED ON EACH:

* both switches are on — this producer's own ``CONTAINER_DISCOVERY_ENABLED``
  and the hub's ``CONTAINERS_READ_ENABLED``; a card whose hub serves 404 is a
  dead link, so the hub switch gates discovery too;
* #9651's publication schema is present (an un-migrated database offers
  nothing, and says why);
* ``publication_state = 'published'`` exactly — ``unpublished``, ``withdrawn``
  and any state this code has never heard of are not permission;
* a ROOT collection (no parent): an entry lands on the hub, never inside it;
* an edition the adapters would write byte for byte, inside the caller's
  league/season filter when one is given — anything else is ``wrong_edition``;
* at least one member whose row we still hold — an empty hub is not a
  destination (#2215: an empty page reads, from outside, as "nothing on").

The SQL applies these so ineligible rows cannot consume the bound, AND the pure
half (``collection_card``) re-applies every one to every returned row, so a
query that drifted can only ever offer fewer collections, never a wrong one.

BOUNDED. A schema probe and one aggregate read for existing consumers. A
query tries titles first, then the ordinary answer's matched member ids. Inputs
are capped (``MAX_EVENT_IDS``, ``MAX_SLUGS``,
``MAX_COLLECTIONS``) and truncation is reported, never silent.
"""

from __future__ import annotations

import logging
import os
import re
from dataclasses import dataclass, field
from typing import Iterable, Optional

from sqlalchemy import text

from app.utils.container_corrections import (
    PUBLICATION_COLUMN,
    READ_PUBLISHED,
    REVISION_COLUMN,
    _schema_for_published_read,
    correction_schema_present,
)
from app.utils.container_presentation import (
    EDITION_MLB_POSTSEASON,
    EDITION_NFL_WEEK,
    container_destination,
    edition_for_slug,
    nfl_week_title,
)

logger = logging.getLogger(__name__)
_ORIG_CORRECTION_SCHEMA_PRESENT = correction_schema_present

#: The card's ``type``. Search results and feed items both key on ``type``, so
#: a consumer that does not know this value skips it exactly as it skips any
#: other type it does not render — released clients are untouched.
CARD_TYPE = "collection"

#: The editions this ship offers. ``nfl_season`` has an identity but no hub a
#: reader was promised; it is ``wrong_edition`` here until a ship names it.
DISCOVERABLE_EDITIONS = frozenset({EDITION_NFL_WEEK, EDITION_MLB_POSTSEASON, "midterms"})

#: League filter → the slug prefix both SQL and the pure check agree on.
LEAGUE_SLUG_PREFIXES = {"nfl": "nfl-", "mlb": "mlb-"}

#: The only slug shapes the two discoverable adapters write — the week is an
#: int >= 1 formatted bare, so no leading zero (``week-09`` is not ours and, on
#: real Postgres, took the only LIMIT slot before this said so). A pre-filter so
#: a wrong-shaped slug cannot consume the LIMIT; ``edition_for_slug`` remains
#: the authority and re-checks every row.
DISCOVERABLE_SLUG_PATTERN = (
    r"^(nfl-[0-9]{4}-(preseason-|postseason-)?week-[1-9][0-9]?|mlb-[0-9]{4}-postseason)$"
)

MAX_COLLECTIONS = 20
MAX_EVENT_IDS = 500
MAX_SLUGS = 50

#: Why a row the read returned is not offered. Diagnostic only — never rendered.
EXCLUDED_NOT_PUBLISHED = "not_published"
EXCLUDED_NESTED = "nested_collection"
EXCLUDED_WRONG_EDITION = "wrong_edition"
EXCLUDED_EMPTY = "empty"
EXCLUDED_NOT_MATCHED = "no_matching_member"
EXCLUDED_SPORT = "no_matching_sport"

REASON_DISABLED = "discovery_disabled"
REASON_HUB_DISABLED = "hub_read_disabled"
REASON_SCHEMA_ABSENT = "publication_schema_absent"

_FINISHED_EVENT_STATUSES = frozenset({"completed", "closed", "final", "finished"})
_CANCELLED_EVENT_STATUSES = frozenset({"cancelled", "canceled"})
_TERMINAL_EVENT_STATUSES = _FINISHED_EVENT_STATUSES | _CANCELLED_EVENT_STATUSES


def nfl_week_status(
    game_statuses: Optional[Iterable[Optional[str]]],
    *,
    fallback: Optional[str] = "scheduled",
) -> Optional[str]:
    """Derive an NFL week's container status from its authority member games (#11906).

    A published NFL week's member ``event`` rows are the authority's contests
    for that week (#5341). A week whose games have all finished serves
    ``"final"`` and can never serve ``"scheduled"``; a week with any live game
    or with games played and games remaining serves ``"live"``; only a week
    with no played or live games serves ``"scheduled"``.
    """
    if game_statuses is None:
        return fallback
    cleaned = [
        str(s).strip().lower()
        for s in game_statuses
        if s is not None and str(s).strip()
    ]
    if not cleaned:
        return fallback
    if all(s in _CANCELLED_EVENT_STATUSES for s in cleaned):
        return "cancelled"
    if all(s in _TERMINAL_EVENT_STATUSES for s in cleaned):
        return "final"
    if any(s == "live" or s in _FINISHED_EVENT_STATUSES for s in cleaned):
        return "live"
    return "scheduled"


def container_discovery_enabled() -> bool:
    """Read at call time, like the hub's own switch, so it flips without a restart."""
    return os.getenv("CONTAINER_DISCOVERY_ENABLED", "false").lower() == "true"


def _hub_read_enabled() -> bool:
    # The hub's switch, read through the hub's own function so the two can
    # never name different env vars. Imported late: services must not pull a
    # router in at import time.
    from app.routes.containers import containers_read_enabled

    return containers_read_enabled()


@dataclass
class DiscoveryRead:
    """What one call produced. ``collections`` is the only field a reader sees."""

    collections: list = field(default_factory=list)
    #: Set when nothing could be offered for a reason other than "none matched".
    reason: Optional[str] = None
    excluded: dict = field(default_factory=dict)
    truncated: dict = field(default_factory=dict)


def _capped(values: Optional[Iterable], cap: int, name: str, truncated: dict, cast) -> Optional[list]:
    if values is None:
        return None
    cleaned = sorted({cast(v) for v in values if v is not None})
    if len(cleaned) > cap:
        truncated[name] = len(cleaned)
        cleaned = cleaned[:cap]
    return cleaned


def collection_card(
    row: dict,
    *,
    league: Optional[str] = None,
    season: Optional[int] = None,
    matched_required: bool = False,
    search: bool = False,
    sport_required: bool = False,
    include_counts: bool = True,
) -> tuple[Optional[dict], Optional[str]]:
    """``(card, None)`` for an eligible row, ``(None, excluded_reason)`` otherwise.

    Pure. ``row`` is one row of the aggregate read as a dict (the keys the SQL
    selects). Every eligibility rule is re-applied here; see the module
    docstring for why the SQL applying them too is not enough.
    """
    if row.get("publication_state") != READ_PUBLISHED:
        return None, EXCLUDED_NOT_PUBLISHED
    if row.get("parent_container_id") is not None:
        return None, EXCLUDED_NESTED

    slug = row.get("slug")
    edition = edition_for_slug(slug)
    if edition is None or (
        not search and edition.get("kind") not in DISCOVERABLE_EDITIONS
    ):
        return None, EXCLUDED_WRONG_EDITION
    if league is not None and edition.get("league") != league:
        return None, EXCLUDED_WRONG_EDITION
    if season is not None and edition.get("season") != season:
        return None, EXCLUDED_WRONG_EDITION

    game_count = int(row.get("game_count") or 0)
    question_count = int(row.get("question_count") or 0)
    if include_counts and game_count + question_count == 0:
        return None, EXCLUDED_EMPTY
    if not include_counts and row.get("has_member") is not True:
        return None, EXCLUDED_EMPTY

    matched = sorted(int(i) for i in (row.get("matched_event_ids") or ()))
    if matched_required and not matched:
        return None, EXCLUDED_NOT_MATCHED
    if sport_required and not row.get("sport_matches"):
        return None, EXCLUDED_SPORT

    window_start, window_end = row.get("window_start"), row.get("window_end")
    status = row.get("status")
    if edition.get("kind") == EDITION_NFL_WEEK and "game_statuses" in row:
        status = nfl_week_status(row.get("game_statuses"), fallback=status)
    name = nfl_week_title(
        row.get("name"), slug, (row.get("first_game_at"), row.get("last_game_at"))
    )
    card = {
        "type": CARD_TYPE,
        # ``text`` is the field every search result is labelled by.
        "text": name,
        "id": int(row["id"]),
        "slug": slug,
        "name": name,
        "state": READ_PUBLISHED,
        "revision": int(row["revision"]) if row.get("revision") is not None else None,
        "edition": edition,
        "status": status,
        "window_start": window_start.isoformat() if window_start is not None else None,
        "window_end": window_end.isoformat() if window_end is not None else None,
        # Members whose row we still hold. The hub can show fewer only by
        # withholding one it could not draw, and it then says so with a reason.
        "game_count": game_count,
        "question_count": question_count,
        # The caller's games this hub contains — the relevance evidence, read
        # off membership by id. Empty when the caller passed no games.
        "matched_event_ids": matched,
        "destination": container_destination(slug),
    }
    if not include_counts:
        for key in (
            "game_count", "question_count", "matched_event_ids", "status",
            "window_start", "window_end",
        ):
            card.pop(key)
        card["has_members"] = True
    return card, None


def collection_query_tokens(query: str) -> tuple[str, ...]:
    """Literal words/numbers shared by stored-set and computed-set search."""
    return tuple(re.findall(r"[^\W\d_]+|\d+", query.lower()))


_SCHEDULE_MONTH_ABBRS: tuple[str, ...] = (
    "jan",
    "feb",
    "mar",
    "apr",
    "may",
    "jun",
    "jul",
    "aug",
    "sep",
    "oct",
    "nov",
    "dec",
)


def _split_title_query_patterns(
    tokens: tuple[str, ...],
) -> tuple[list[str], list[str], bool]:
    """Split title regex patterns into ``(all_patterns, name_only_patterns, all_name_only)``.

    ``schedule_part``/``events`` only contributes 3-letter English month names
    (``Mon``) and numeric day/year tokens (``FMDD``, ``YYYY``). Any token that
    is neither decimal nor a prefix of a 3-letter month abbreviation can only
    match in ``c.name`` / ``c.slug`` (#13573).
    """
    all_patterns: list[str] = []
    name_only_patterns: list[str] = []
    for token in tokens:
        pat = ("(^|[^[:digit:]])" if token.isdecimal() else "(^|[^[:alpha:]])") + token
        all_patterns.append(pat)
        if not (
            token.isdecimal()
            or any(month.startswith(token) for month in _SCHEDULE_MONTH_ABBRS)
        ):
            name_only_patterns.append(pat)
    return (
        all_patterns,
        name_only_patterns,
        bool(all_patterns) and len(name_only_patterns) == len(all_patterns),
    )


def _discovery_sql(
    *,
    by_slug: bool,
    by_prefix: bool,
    by_season: bool,
    by_events: bool,
    by_query: bool = False,
    title_only: bool = False,
    by_sport: bool = False,
    by_markets: bool = False,
    brief: bool = False,
    has_name_only_patterns: bool = False,
    all_tokens_name_only: bool = False,
) -> str:
    """One aggregate statement. Filters are composed from fixed fragments only;
    every value is a bind parameter (gotcha #45)."""
    hub_filters = [
        f"c.{PUBLICATION_COLUMN} = 'published'",
        "c.parent_container_id IS NULL",
    ]
    if not by_query:
        hub_filters.append("c.slug ~ :slug_pattern")
    if title_only:
        if all_tokens_name_only:
            hub_filters.append(
                "concat_ws(' ', c.name, replace(c.slug, '-', ' ')) ~* ALL(:query_patterns)"
            )
        else:
            if has_name_only_patterns:
                hub_filters.append(
                    "concat_ws(' ', c.name, replace(c.slug, '-', ' ')) ~* ALL(:name_only_patterns)"
                )
            hub_filters.append(
                "(concat_ws(' ', c.name, replace(c.slug, '-', ' ')) ~* ALL(:query_patterns) "
                "OR EXISTS (SELECT 1 FROM containers schedule_part "
                "JOIN event_edges schedule_edge ON schedule_edge.parent_type = 'container' "
                "AND schedule_edge.parent_id = schedule_part.id AND schedule_edge.kind = 'contains' "
                "AND schedule_edge.child_type = 'event' "
                "LEFT JOIN events schedule_event ON schedule_event.id = schedule_edge.child_id "
                "WHERE (schedule_part.id = c.id OR schedule_part.parent_container_id = c.id) "
                f"AND schedule_part.{PUBLICATION_COLUMN} <> 'withdrawn' "
                "HAVING COUNT(DISTINCT schedule_edge.child_id) = "
                "COUNT(DISTINCT schedule_event.id) FILTER (WHERE schedule_event.commence_time IS NOT NULL) "
                "AND concat_ws(' ', c.name, replace(c.slug, '-', ' '), "
                "to_char(MIN(schedule_event.commence_time) AT TIME ZONE 'America/New_York', 'Mon FMDD YYYY'), "
                "to_char(MAX(schedule_event.commence_time) AT TIME ZONE 'America/New_York', 'Mon FMDD YYYY')) "
                "~* ALL(:query_patterns)))"
            )
    if (by_events or by_markets) and not title_only:
        member_arms = []
        if by_events:
            member_arms.append(
                "SELECT DISTINCT COALESCE(member_part.parent_container_id, member_part.id) "
                "FROM event_edges member_edge JOIN containers member_part ON member_part.id=member_edge.parent_id "
                "WHERE member_edge.parent_type='container' AND member_edge.kind='contains' "
                f"AND member_part.{PUBLICATION_COLUMN}<>'withdrawn' AND "
                "(member_edge.child_type = 'event' AND member_edge.child_id = ANY(:event_ids))"
            )
        if by_markets:
            member_arms.append(
                "SELECT DISTINCT COALESCE(member_part.parent_container_id, member_part.id) "
                "FROM event_edges member_edge JOIN containers member_part ON member_part.id=member_edge.parent_id "
                "WHERE member_edge.parent_type='container' AND member_edge.kind='contains' "
                f"AND member_part.{PUBLICATION_COLUMN}<>'withdrawn' AND "
                "(member_edge.child_type = 'market' AND member_edge.child_id = ANY(:market_ids))"
            )
        hub_filters.append(f"c.id = ANY(ARRAY({' UNION '.join(member_arms)}))")
    if by_slug:
        hub_filters.append("c.slug = ANY(:slugs)")
    if by_prefix:
        hub_filters.append("starts_with(c.slug, :slug_prefix)")
    if by_season:
        # Both discoverable slug shapes carry the season as their second token.
        hub_filters.append("split_part(c.slug, '-', 2) = :season_token")
    if brief and not by_sport:
        return _brief_title_sql(hub_filters)
    if by_query:
        return _search_count_sql(hub_filters, by_events, by_markets, by_sport)
    matched = (
        "COALESCE(array_agg(DISTINCT m.child_id) FILTER ("
        "  WHERE m.child_type = 'event' AND ev.id IS NOT NULL "
        "    AND m.child_id = ANY(:event_ids)), '{}')"
        if by_events
        else "'{}'::bigint[]"
    )
    having = [
        "COUNT(DISTINCT ev.id) + COUNT(DISTINCT fm.id) > 0",
    ]
    matching = []
    if by_events:
        matching.append(
            "bool_or(m.child_type = 'event' AND ev.id IS NOT NULL "
            "AND m.child_id = ANY(:event_ids))"
        )
    if by_markets:
        matching.append(
            "bool_or(m.child_type = 'market' AND fm.id IS NOT NULL "
            "AND m.child_id = ANY(:market_ids))"
        )
    if matching:
        having.append("(" + " OR ".join(matching) + ")")
    sport_match = (
        "bool_or(ev_sport.key = :sport_key OR fm_sport.key = :sport_key)"
        if by_sport
        else "TRUE"
    )
    if by_sport:
        having.append(sport_match)
    sport_joins = (
        "LEFT JOIN sports ev_sport ON ev_sport.id = ev.sport_id "
        "LEFT JOIN sports fm_sport ON fm_sport.id = fm.sport_id "
        if by_sport
        else ""
    )
    sport_column = ", sport_id" if by_sport else ""
    return (
        "WITH hub AS ("
        "  SELECT c.id, c.name, c.slug, c.status, c.window_start, c.window_end, "
        f"         c.parent_container_id, c.{PUBLICATION_COLUMN} AS publication_state, "
        f"         c.{REVISION_COLUMN} AS revision "
        "  FROM containers c "
        f"  WHERE {' AND '.join(hub_filters)}"
        "), parts AS ("
        "  SELECT hub.id AS part_id, hub.id AS hub_id FROM hub "
        "  UNION ALL "
        "  SELECT c.id, hub.id FROM containers c JOIN hub ON c.parent_container_id = hub.id "
        f"  WHERE c.{PUBLICATION_COLUMN} <> 'withdrawn'"
        "), m AS ("
        "  SELECT DISTINCT parts.hub_id, e.child_type, e.child_id "
        "  FROM parts JOIN event_edges e "
        "    ON e.kind = 'contains' AND e.parent_type = 'container' "
        "   AND e.parent_id = parts.part_id "
        "  WHERE e.child_type IN ('event', 'market')"
        "), member_events AS MATERIALIZED ("
        f"  SELECT id, status, commence_time{sport_column} FROM events "
        "  WHERE id = ANY(ARRAY(SELECT DISTINCT child_id FROM m WHERE child_type = 'event'))"
        "), member_markets AS MATERIALIZED ("
        f"  SELECT id{sport_column} FROM futures_markets "
        "  WHERE id = ANY(ARRAY(SELECT DISTINCT child_id FROM m WHERE child_type = 'market'))"
        ") "
        "SELECT hub.id, hub.name, hub.slug, "
        "       CASE "
        "         WHEN starts_with(hub.slug, 'nfl-') AND COUNT(DISTINCT ev.id) > 0 THEN "
        "           CASE "
        "             WHEN COUNT(DISTINCT ev.id) FILTER ( "
        "               WHERE ev.status IN ('cancelled', 'canceled') "
        "             ) = COUNT(DISTINCT ev.id) THEN 'cancelled' "
        "             WHEN COUNT(DISTINCT ev.id) FILTER ( "
        "               WHERE ev.status IN ('completed', 'closed', 'final', 'finished', 'cancelled', 'canceled') "
        "             ) = COUNT(DISTINCT ev.id) THEN 'final' "
        "             WHEN bool_or( "
        "               ev.status = 'live' "
        "               AND (ev.commence_time IS NULL OR ev.commence_time <= now()) "
        "             ) "
        "               OR COUNT(DISTINCT ev.id) FILTER ( "
        "                 WHERE ev.status IN ('completed', 'closed', 'final', 'finished') "
        "               ) > 0 THEN 'live' "
        "             ELSE 'scheduled' "
        "           END "
        "         ELSE hub.status "
        "       END AS status, "
        "       hub.window_start, hub.window_end, "
        "       hub.parent_container_id, hub.publication_state, hub.revision, "
        "       COUNT(DISTINCT ev.id) AS game_count, "
        "       COUNT(DISTINCT fm.id) AS question_count, "
        f"      {matched} AS matched_event_ids, "
        "       CASE WHEN COUNT(DISTINCT ev.id) = COUNT(DISTINCT ev.id) FILTER "
        "         (WHERE ev.commence_time IS NOT NULL) "
        "         AND COUNT(DISTINCT ev.id) = COUNT(DISTINCT m.child_id) FILTER "
        "         (WHERE m.child_type = 'event') THEN MIN(ev.commence_time) END AS first_game_at, "
        "       CASE WHEN COUNT(DISTINCT ev.id) = COUNT(DISTINCT ev.id) FILTER "
        "         (WHERE ev.commence_time IS NOT NULL) "
        "         AND COUNT(DISTINCT ev.id) = COUNT(DISTINCT m.child_id) FILTER "
        "         (WHERE m.child_type = 'event') THEN MAX(ev.commence_time) END AS last_game_at, "
        f"       {sport_match} AS sport_matches "
        "FROM hub "
        "LEFT JOIN m ON m.hub_id = hub.id "
        "LEFT JOIN member_events ev ON ev.id = CASE WHEN m.child_type = 'event' THEN m.child_id END "
        "LEFT JOIN member_markets fm ON fm.id = CASE WHEN m.child_type = 'market' THEN m.child_id END "
        f"{sport_joins}"
        "GROUP BY hub.id, hub.name, hub.slug, hub.status, hub.window_start, hub.window_end, "
        "         hub.parent_container_id, hub.publication_state, hub.revision "
        f"HAVING {' AND '.join(having)} "
        "ORDER BY cardinality("
        f"{matched}) DESC, hub.window_start DESC NULLS LAST, hub.id "
        "LIMIT :limit"
    )


_COLUMNS = (
    "id", "name", "slug", "status", "window_start", "window_end",
    "parent_container_id", "publication_state", "revision",
    "game_count", "question_count", "matched_event_ids",
    "first_game_at", "last_game_at",
    "sport_matches",
)

_BRIEF_COLUMNS = (
    "id", "name", "slug", "parent_container_id", "publication_state", "revision",
    "first_game_at", "last_game_at", "has_member",
)


def _search_count_sql(
    hub_filters: list[str], by_events: bool, by_markets: bool, by_sport: bool
) -> str:
    """Aggregate each member type before joining the one-row container summary."""
    matched_events = (
        "COALESCE(array_agg(ev.id) FILTER (WHERE ev.id = ANY(:event_ids)), '{}'::bigint[])"
        if by_events
        else "'{}'::bigint[]"
    )
    matched_markets = (
        "EXISTS (SELECT 1 FROM futures_markets fm "
        "WHERE fm.id = ANY(:market_ids) AND fm.id = ANY(members.market_ids))"
        if by_markets
        else "FALSE"
    )
    event_sport = "bool_or(es.key = :sport_key)" if by_sport else "TRUE"
    event_sport_join = "LEFT JOIN sports es ON es.id = ev.sport_id" if by_sport else ""
    market_sport = (
        "CASE WHEN COALESCE(games.sport_matches, FALSE) THEN TRUE "
        "ELSE EXISTS (SELECT 1 FROM futures_markets fm "
        "JOIN sports fs ON fs.id = fm.sport_id "
        "WHERE fs.key = :sport_key AND fm.id = ANY(members.market_ids)) END"
        if by_sport
        else "TRUE"
    )
    sport_match = (
        "(COALESCE(games.sport_matches, FALSE) OR market_check.sport_matches)"
        if by_sport
        else "TRUE"
    )
    title_match = (
        "concat_ws(' ', hub.name, replace(hub.slug, '-', ' '), "
        "to_char(games.first_game_at AT TIME ZONE 'America/New_York', 'Mon FMDD YYYY'), "
        "to_char(games.last_game_at AT TIME ZONE 'America/New_York', 'Mon FMDD YYYY')) "
        "~* ALL(:query_patterns)"
    )
    # Rank and limit hubs BEFORE computing COUNT(fm.id) on surviving hubs'
    # deduplicated market_ids: non-matching/dropped hubs run only cheap EXISTS
    # semi-joins, and <= :limit surviving hubs use PK index-only scans (#13573).
    return f"""
        WITH hub AS (
            SELECT c.id, c.name, c.slug, c.status, c.window_start, c.window_end,
                   c.parent_container_id, c.{PUBLICATION_COLUMN} AS publication_state,
                   c.{REVISION_COLUMN} AS revision
            FROM containers c
            WHERE {' AND '.join(hub_filters)}
        ), parts AS (
            SELECT id AS part_id, id AS hub_id FROM hub
            UNION ALL
            SELECT c.id, hub.id FROM containers c JOIN hub ON c.parent_container_id = hub.id
            WHERE c.{PUBLICATION_COLUMN} <> 'withdrawn'
        ), edges AS MATERIALIZED (
            SELECT parent_id, child_type, child_id FROM event_edges
            WHERE parent_type = 'container' AND kind = 'contains'
              AND child_type IN ('event', 'market')
              AND parent_id = ANY(ARRAY(SELECT part_id FROM parts))
        ), members AS MATERIALIZED (
            SELECT parts.hub_id,
                   array_agg(DISTINCT edges.child_id) FILTER (
                       WHERE edges.child_type = 'event'
                   ) AS event_ids,
                   array_agg(DISTINCT edges.child_id) FILTER (
                       WHERE edges.child_type = 'market'
                   ) AS market_ids
            FROM parts JOIN edges ON edges.parent_id = parts.part_id
            GROUP BY parts.hub_id
        ), ranked AS MATERIALIZED (
            SELECT hub.id, hub.name, hub.slug,
                   CASE WHEN starts_with(hub.slug, 'nfl-') AND games.game_count > 0 THEN
                       CASE WHEN games.cancelled_count = games.game_count THEN 'cancelled'
                            WHEN games.terminal_count = games.game_count THEN 'final'
                            WHEN games.has_started THEN 'live' ELSE 'scheduled' END
                       ELSE hub.status END AS status,
                   hub.window_start, hub.window_end, hub.parent_container_id,
                   hub.publication_state, hub.revision, games.game_count,
                   members.market_ids, games.matched_event_ids,
                   games.first_game_at, games.last_game_at,
                   games.latest_game_at, ({title_match}) AS title_matches,
                   {sport_match} AS sport_matches
            FROM hub JOIN members ON members.hub_id = hub.id
            LEFT JOIN LATERAL (
                SELECT COUNT(ev.id) AS game_count,
                       COUNT(ev.id) FILTER (
                           WHERE ev.status IN ('cancelled', 'canceled')
                       ) AS cancelled_count,
                       COUNT(ev.id) FILTER (WHERE ev.status IN (
                           'completed', 'closed', 'final', 'finished', 'cancelled', 'canceled'
                       )) AS terminal_count,
                       bool_or((ev.status = 'live' AND (
                           ev.commence_time IS NULL OR ev.commence_time <= now()
                       )) OR ev.status IN ('completed', 'closed', 'final', 'finished')) AS has_started,
                       {matched_events} AS matched_event_ids,
                       CASE WHEN cardinality(members.event_ids) = COUNT(ev.commence_time)
                            THEN MIN(ev.commence_time) END AS first_game_at,
                       CASE WHEN cardinality(members.event_ids) = COUNT(ev.commence_time)
                            THEN MAX(ev.commence_time) END AS last_game_at,
                       MAX(ev.commence_time) AS latest_game_at, {event_sport} AS sport_matches
                FROM events ev
                {event_sport_join}
                WHERE ev.id = ANY(members.event_ids)
            ) games ON TRUE
            LEFT JOIN LATERAL (
                SELECT {matched_markets} AS matched_market,
                       CASE WHEN games.game_count > 0 THEN FALSE
                            ELSE EXISTS (
                                SELECT 1 FROM futures_markets fm
                                WHERE fm.id = ANY(members.market_ids)
                            ) END AS has_market,
                       {market_sport} AS sport_matches
            ) market_check ON TRUE
            WHERE (games.game_count > 0 OR market_check.matched_market OR market_check.has_market)
              AND ({title_match} OR cardinality(games.matched_event_ids) > 0 OR market_check.matched_market)
              AND {sport_match}
            ORDER BY ({title_match}) DESC, cardinality(games.matched_event_ids) DESC,
                     games.latest_game_at DESC NULLS LAST, hub.window_start DESC NULLS LAST, hub.id
            LIMIT :limit
        )
        SELECT ranked.id, ranked.name, ranked.slug, ranked.status,
               ranked.window_start, ranked.window_end, ranked.parent_container_id,
               ranked.publication_state, ranked.revision, ranked.game_count,
               markets.question_count, ranked.matched_event_ids,
               ranked.first_game_at, ranked.last_game_at, ranked.sport_matches
        FROM ranked
        LEFT JOIN LATERAL (
            SELECT COUNT(fm.id) AS question_count
            FROM futures_markets fm
            WHERE fm.id = ANY(ranked.market_ids)
        ) markets ON TRUE
        ORDER BY ranked.title_matches DESC, cardinality(ranked.matched_event_ids) DESC,
                 ranked.latest_game_at DESC NULLS LAST, ranked.window_start DESC NULLS LAST,
                 ranked.id
    """.strip()


def _brief_title_sql(hub_filters: list[str]) -> str:
    """Typeahead needs a live destination and dates, without full member counts."""
    return (
        "WITH hub AS MATERIALIZED (SELECT c.id, c.name, c.slug, c.parent_container_id, c.window_start, "
        f"c.{PUBLICATION_COLUMN} AS publication_state, c.{REVISION_COLUMN} AS revision "
        "FROM containers c "
        f"WHERE {' AND '.join(hub_filters)}), "
        "parts AS MATERIALIZED ("
        "SELECT id AS part_id, id AS hub_id FROM hub "
        "UNION ALL "
        "SELECT c.id, hub.id FROM containers c JOIN hub ON c.parent_container_id = hub.id "
        f"WHERE c.{PUBLICATION_COLUMN} <> 'withdrawn'), "
        "has_live_member AS ("
        "SELECT parts.hub_id FROM parts "
        "WHERE EXISTS (SELECT 1 FROM event_edges edge "
        "WHERE edge.parent_type='container' AND edge.parent_id=parts.part_id AND edge.kind='contains' AND ("
        "(edge.child_type='event' AND EXISTS (SELECT 1 FROM events e WHERE e.id=edge.child_id)) "
        "OR (edge.child_type='market' AND EXISTS (SELECT 1 FROM futures_markets f WHERE f.id=edge.child_id)))) "
        "GROUP BY parts.hub_id) "
        "SELECT hub.id, hub.name, hub.slug, hub.parent_container_id, "
        "hub.publication_state, hub.revision, "
        "CASE WHEN schedule.complete THEN schedule.first_game_at END AS first_game_at, "
        "CASE WHEN schedule.complete THEN schedule.last_game_at END AS last_game_at, "
        "TRUE AS has_member "
        "FROM hub "
        "JOIN has_live_member ON has_live_member.hub_id = hub.id "
        "LEFT JOIN LATERAL ("
        "SELECT MIN(e.commence_time) AS first_game_at, MAX(e.commence_time) AS last_game_at, "
        "COUNT(DISTINCT edge.child_id) = COUNT(DISTINCT e.id) FILTER "
        "(WHERE e.commence_time IS NOT NULL) AS complete "
        "FROM parts JOIN event_edges edge "
        "ON edge.parent_type='container' AND edge.parent_id=parts.part_id "
        "AND edge.kind='contains' AND edge.child_type='event' "
        "LEFT JOIN events e ON e.id=edge.child_id "
        "WHERE parts.hub_id = hub.id) schedule ON TRUE "
        "ORDER BY schedule.last_game_at DESC NULLS LAST, "
        "hub.window_start DESC NULLS LAST, hub.id LIMIT :limit"
    )


async def discover_collections(
    session,
    *,
    event_ids: Optional[Iterable[int]] = None,
    market_ids: Optional[Iterable[int]] = None,
    slugs: Optional[Iterable[str]] = None,
    league: Optional[str] = None,
    season: Optional[int] = None,
    limit: int = MAX_COLLECTIONS,
    query: Optional[str] = None,
    sport_key: Optional[str] = None,
    titles_only: bool = False,
) -> DiscoveryRead:
    """The collections a reader may be offered, as cards.

    A query tries titles before looking up its matched member ids. Other callers retain
    their schema probe and one aggregate read.

    * ``event_ids`` — the games a consumer is already showing (a search
      page, a feed page). Only collections containing at least one of them are
      returned, most-matched first; ``matched_event_ids`` names which. This is
      how Search and Discover stay relevance-based: no games, no card.
    * ``market_ids`` — markets already matched by ordinary full search,
      including outcome and family matches. Membership is checked live.
    * ``slugs`` — exact collections (a Browse list, a deep link).
    * ``league`` (``"nfl"``/``"mlb"``) / ``season`` — Browse's filter.

    With none of them, the most recent eligible collections are returned
    (Browse's "all collections" list), still bounded by ``limit``.
    """
    read = DiscoveryRead()
    if not container_discovery_enabled():
        read.reason = REASON_DISABLED
        return read
    if not _hub_read_enabled():
        read.reason = REASON_HUB_DISABLED
        return read
    if league is not None and league not in LEAGUE_SLUG_PREFIXES:
        read.excluded[EXCLUDED_WRONG_EDITION] = 1
        return read

    limit = max(1, min(int(limit), MAX_COLLECTIONS))
    tokens = collection_query_tokens(query) if query else ()
    events = _capped(event_ids, MAX_EVENT_IDS, "event_ids", read.truncated, int)
    markets = _capped(market_ids, MAX_EVENT_IDS, "market_ids", read.truncated, int)
    if tokens and markets is None:
        markets = []
    if markets is not None and events is None:
        events = []
    slug_list = _capped(slugs, MAX_SLUGS, "slugs", read.truncated, str)
    # An explicit empty list is "nothing to look for", not "no filter".
    if (events is not None and not events and not markets and not tokens) or (
        slug_list is not None and not slug_list
    ):
        return read

    if correction_schema_present is _ORIG_CORRECTION_SCHEMA_PRESENT:
        schema = await _schema_for_published_read(session)
    else:
        schema = await correction_schema_present(session)
    if not schema.columns:
        read.reason = REASON_SCHEMA_ABSENT
        return read

    params: dict = {
        "slug_pattern": DISCOVERABLE_SLUG_PATTERN,
        "limit": MAX_COLLECTIONS if tokens else limit,
    }
    has_name_only_patterns = False
    all_tokens_name_only = False
    if tokens:
        all_patterns, name_only_patterns, all_tokens_name_only = (
            _split_title_query_patterns(tokens)
        )
        params["query_patterns"] = all_patterns
        has_name_only_patterns = bool(name_only_patterns)
        if has_name_only_patterns and not all_tokens_name_only:
            params["name_only_patterns"] = name_only_patterns
    if sport_key:
        params["sport_key"] = sport_key
    if slug_list is not None:
        params["slugs"] = slug_list
    if league is not None:
        params["slug_prefix"] = LEAGUE_SLUG_PREFIXES[league]
    if season is not None:
        params["season_token"] = str(int(season))
    if events is not None:
        params["event_ids"] = events
    if markets is not None:
        params["market_ids"] = markets
    filters = dict(
        by_slug=slug_list is not None,
        by_prefix=league is not None,
        by_season=season is not None,
        by_events=events is not None,
        by_query=bool(tokens),
        by_sport=bool(sport_key),
        by_markets=markets is not None,
    )
    brief = bool(tokens) and not sport_key
    rows = []
    if tokens:
        rows = (
            await session.execute(
                text(
                    _discovery_sql(
                        **filters,
                        title_only=True,
                        brief=brief,
                        has_name_only_patterns=has_name_only_patterns,
                        all_tokens_name_only=all_tokens_name_only,
                    )
                ),
                params,
            )
        ).fetchall()
    if brief:
        headings = []
        for raw in rows:
            row = dict(zip(_BRIEF_COLUMNS, raw))
            if row.get("slug") == "midterms-2026":
                from app.routes.containers import midterms_enabled

                if not midterms_enabled():
                    continue
            heading, excluded = collection_card(
                row, league=league, season=season, search=True, include_counts=False
            )
            if heading is None:
                read.excluded[excluded] = read.excluded.get(excluded, 0) + 1
                continue
            headings.append(heading)
            if len(headings) == limit:
                break
        if len(rows) == MAX_COLLECTIONS and len(headings) < limit:
            read.truncated["matching_collections"] = MAX_COLLECTIONS
        if titles_only:
            read.collections = headings
            return read
        rows = []
        if headings:
            # Count only the eligible destinations this answer can display.
            # The second read rechecks publication before returning full cards.
            rows = (
                await session.execute(
                    text(
                        _discovery_sql(
                            **{**filters, "by_slug": True},
                            title_only=True,
                            has_name_only_patterns=has_name_only_patterns,
                            all_tokens_name_only=all_tokens_name_only,
                        )
                    ),
                    {**params, "slugs": [heading["slug"] for heading in headings]},
                )
            ).fetchall()
    has_member_candidates = not tokens or bool(events or markets)
    if not rows and not titles_only and has_member_candidates:
        rows = (
            await session.execute(text(_discovery_sql(**filters)), params)
        ).fetchall()

    for raw in rows:
        row = dict(zip(_COLUMNS, raw))
        if tokens and row.get("slug") == "midterms-2026":
            from app.routes.containers import midterms_enabled

            if not midterms_enabled():
                continue
        card, excluded = collection_card(
            row,
            league=league,
            season=season,
            matched_required=events is not None and markets is None and not tokens,
            search=bool(tokens),
            sport_required=bool(sport_key),
        )
        if card is None:
            read.excluded[excluded] = read.excluded.get(excluded, 0) + 1
            logger.warning(
                "container discovery: SQL returned %s, which the pure check refused (%s)",
                row.get("slug"),
                excluded,
            )
            continue
        read.collections.append(card)
        if len(read.collections) == limit:
            break
    if tokens and len(rows) == MAX_COLLECTIONS and len(read.collections) < limit:
        read.truncated["matching_collections"] = MAX_COLLECTIONS
    return read
