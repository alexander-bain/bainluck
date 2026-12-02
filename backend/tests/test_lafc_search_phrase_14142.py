"""Search and typeahead reach ESPN's LAFC row when a reader types 'Los Angeles FC' (#14142).

Production check (`#14142#issuecomment-7339149040` before fix):
- `?q=LAFC` and `?q=St.+Louis` both return ESPN-anchored `15355810`
  (`St. Louis CITY SC` vs `LAFC`, `espn_id='401933735'`).
- `?q=Los%20Angeles%20FC` returned ONLY `15355871` (`St. Louis CITY SC` vs
  `Los Angeles FC`, `espn_id=None`), because `expand_search_terms` expanded
  one-way `"lafc" -> "los angeles fc"`, leaving the three-token phrase unable
  to recall `15355810` for `fold_twin_events` to elect.
"""

from __future__ import annotations

import inspect
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.routes import events as ev
from app.routes.events import (
    _CLUB_PHRASE_EVENT_ALIASES,
    _club_phrase_event_admissions,
    _club_phrase_event_arms,
    _club_phrase_event_rewrites,
    _event_arm_expanded,
    _event_name_match,
    search_events,
    typeahead_search,
)
from app.utils.event_twin_fold import fold_twin_events
from app.utils.name_normalization import expand_search_terms
from app.utils.search_match_class import query_names_participant

_KICKOFF = (datetime.now(timezone.utc) + timedelta(hours=12)).replace(second=0, microsecond=0)


def _event(
    event_id: int,
    home: str,
    away: str,
    *,
    espn_id: str | None = None,
    external_id: str | None = None,
    sources: dict | None = None,
) -> SimpleNamespace:
    return SimpleNamespace(
        id=event_id,
        sport_id=40,
        sport=SimpleNamespace(key="soccer_usa_mls"),
        home_team_name=home,
        away_team_name=away,
        commence_time=_KICKOFF,
        commence_time_source="espn" if espn_id else "odds_api",
        espn_id=espn_id,
        external_id=external_id,
        win_probability_sources=sources or {},
        status="scheduled",
        home_score=None,
        away_score=None,
        opening_home_prob=None,
        opening_away_prob=None,
        home_team=None,
        away_team=None,
        home_team_id=None,
        away_team_id=None,
    )


def _bound_values(stmt) -> list[str]:
    try:
        params = stmt.compile().params
    except Exception:
        return []
    return [str(v).lower() for v in params.values() if isinstance(v, str)]


def _recording_db(seen: list[tuple[str, list[str]]]):
    db = AsyncMock()

    def empty():
        r = MagicMock()
        r.scalars.return_value.all.return_value = []
        r.fetchall.return_value = []
        r.all.return_value = []
        r.scalar.return_value = 0
        r.scalar_one_or_none.return_value = None
        r.first.return_value = None
        r.mappings.return_value.all.return_value = []
        return r

    async def execute(stmt, *a, **k):
        seen.append((str(stmt).lower(), _bound_values(stmt)))
        return empty()

    db.execute = AsyncMock(side_effect=execute)
    return db


def _matches_phrase_predicate(row: SimpleNamespace, terms: list[str]) -> bool:
    """Evaluate primary + club-phrase recall arms against an event row's team names."""
    haystacks = [(row.home_team_name or "").lower(), (row.away_team_name or "").lower()]

    def _matches_expanded(expanded: list[tuple[str, str | None]]) -> bool:
        for term, exp in expanded:
            needles = [term.lower()]
            if exp:
                needles.append(exp.lower())
            if not any(needle in h for h in haystacks for needle in needles):
                return False
        return True

    primary = _event_arm_expanded(ev._apply_search_synonyms(expand_search_terms(terms)))
    if _matches_expanded(primary):
        return True
    for _rewritten, expanded in _club_phrase_event_rewrites(terms):
        if _matches_expanded(expanded):
            return True
    return False


def test_club_phrase_rewrites_and_arms_for_los_angeles_fc() -> None:
    rewrites = _club_phrase_event_rewrites(["Los", "Angeles", "FC"])
    assert len(rewrites) == 1
    rewritten_terms, expanded = rewrites[0]
    assert rewritten_terms == ["LAFC"]
    assert expanded == [("LAFC", "los angeles fc")]

    arms = _club_phrase_event_arms(["los", "angeles", "fc"])
    assert len(arms) == 1
    params = [str(v).lower() for v in arms[0].compile().params.values() if isinstance(v, str)]
    assert any("lafc" in p for p in params)
    assert _club_phrase_event_admissions(["Los", "Angeles", "FC"]) == ["LAFC"]


def test_club_phrase_rewrites_keep_surrounding_terms() -> None:
    rewrites = _club_phrase_event_rewrites(["Los", "Angeles", "FC", "St.", "Louis"])
    assert len(rewrites) == 1
    assert rewrites[0][0] == ["LAFC", "St.", "Louis"]
    assert _club_phrase_event_admissions(["Los", "Angeles", "FC", "St.", "Louis"]) == [
        "LAFC St. Louis"
    ]


@pytest.mark.parametrize(
    "terms",
    [
        [],
        ["LAFC"],
        ["LA", "Galaxy"],
        ["Los", "Angeles", "Galaxy"],
        ["Los", "Angeles"],
        ["St.", "Louis"],
    ],
)
def test_club_phrase_rewrites_ignore_non_matching_and_rival_queries(terms: list[str]) -> None:
    assert _club_phrase_event_rewrites(terms) == []
    assert _club_phrase_event_arms(terms) == []
    assert _club_phrase_event_admissions(terms) == []


def test_los_angeles_fc_recalls_both_15355810_and_15355871_and_folds_to_15355810() -> None:
    espn_row = _event(
        15355810,
        "St. Louis CITY SC",
        "LAFC",
        espn_id="401933735",
    )
    odds_row = _event(
        15355871,
        "St. Louis CITY SC",
        "Los Angeles FC",
        external_id="3774e9d166bf244dff3b36a77d128780",
        sources={
            "betting": {"value": 0.358, "display_name": "Betting Odds", "type": "market"},
            "betting_book_count": {"value": 11.0, "type": "model"},
            "polymarket": {"value": 0.365, "display_name": "Polymarket", "type": "market"},
        },
    )
    galaxy_row = _event(15355899, "St. Louis CITY SC", "LA Galaxy", espn_id="401999999")
    reserve_row = _event(15355900, "St. Louis CITY SC", "LAFC II")

    recalled = [
        row
        for row in (espn_row, odds_row, galaxy_row, reserve_row)
        if _matches_phrase_predicate(row, ["Los", "Angeles", "FC"])
    ]
    assert [r.id for r in recalled] == [15355810, 15355871, 15355900]

    fold = fold_twin_events(recalled)
    assert [e.id for e in fold.events] == [15355810, 15355900]
    assert fold.dropped_ids == [15355871]
    assert set(fold.merged_sources[15355810]) >= {"betting", "polymarket"}


def test_non_vacuity_without_club_phrase_alias_los_angeles_fc_misses_15355810(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(ev, "_CLUB_PHRASE_EVENT_ALIASES", {})
    espn_row = _event(15355810, "St. Louis CITY SC", "LAFC", espn_id="401933735")
    odds_row = _event(15355871, "St. Louis CITY SC", "Los Angeles FC")

    recalled = [
        row
        for row in (espn_row, odds_row)
        if _matches_phrase_predicate(row, ["Los", "Angeles", "FC"])
    ]
    assert [r.id for r in recalled] == [15355871]


def test_typeahead_admission_accepts_lafc_and_rejects_la_galaxy() -> None:
    admissions = _club_phrase_event_admissions(["Los", "Angeles", "FC"])
    assert any(
        query_names_participant(rewritten, ("St. Louis CITY SC", "LAFC"))
        for rewritten in admissions
    )
    assert not any(
        query_names_participant(rewritten, ("St. Louis CITY SC", "LA Galaxy"))
        for rewritten in admissions
    )


@pytest.mark.asyncio
async def test_search_events_route_emits_lafc_union_arm_only_for_los_angeles_fc() -> None:
    async def run_search(q: str) -> list[tuple[str, list[str]]]:
        seen: list[tuple[str, list[str]]] = []
        rc = MagicMock()
        rc.get.return_value = None
        with (
            patch("app.tasks.redis_state.get_redis_client", return_value=rc),
            patch("app.routes.events._load_gei_percentiles", new=AsyncMock(return_value={})),
            patch("app.routes.events._build_team_lookup", new=AsyncMock(return_value={})),
            patch(
                "app.routes.events.folded_probability_sources_batch",
                new=AsyncMock(return_value={}),
            ),
            patch("app.routes.events._record_trending", new=MagicMock()),
        ):
            payload = await ev.search_events(
                request=MagicMock(),
                response=MagicMock(),
                q=q,
                db=_recording_db(seen),
                sport=None,
                tags=None,
                page=1,
                per_page=25,
                days_back=30,
                include_upcoming=True,
                debug_timing=False,
                current_user=None,
            )
            assert payload["query"] == q
        return seen

    lafc_seen = await run_search("Los Angeles FC")
    lafc_event_sqls = [
        (sql, values)
        for sql, values in lafc_seen
        if sql.lstrip().startswith("select events.id")
    ]
    assert lafc_event_sqls
    assert any("union" in sql and any("lafc" in v for v in values) for sql, values in lafc_event_sqls)

    galaxy_seen = await run_search("Los Angeles Galaxy")
    galaxy_event_sqls = [
        (sql, values)
        for sql, values in galaxy_seen
        if sql.lstrip().startswith("select events.id")
    ]
    assert galaxy_event_sqls
    assert not any("lafc" in v for _sql, values in galaxy_event_sqls for v in values)
    assert not any("union" in sql for sql, _values in galaxy_event_sqls)


def test_routes_wire_club_phrase_arms_and_admissions() -> None:
    assert ("los", "angeles", "fc") in _CLUB_PHRASE_EVENT_ALIASES
    search_src = inspect.getsource(search_events)
    assert "_club_phrase_event_arms(terms)" in search_src
    assert "_event_recall_arms.extend(_event_club_phrase_arms)" in search_src
    assert "and not _event_club_phrase_arms" in search_src

    ta_src = inspect.getsource(typeahead_search)
    assert "_club_phrase_event_arms(terms)" in ta_src
    assert "_ta_club_phrase_admissions = _club_phrase_event_admissions(terms)" in ta_src
    # Confirm _event_name_match still emits %lafc% for the alias.
    arm_params = [
        str(v).lower()
        for v in _event_name_match("LAFC", "los angeles fc").compile().params.values()
        if isinstance(v, str)
    ]
    assert any("%lafc%" in p for p in arm_params)


def _typeahead_route_db(
    *,
    upcoming_candidates: list[SimpleNamespace],
    fallback_candidates: list[SimpleNamespace] = (),
):
    """Session double filtering Event-table queries by bound SQL `%token%` patterns."""
    db = AsyncMock()
    db.begin_nested = AsyncMock(return_value=AsyncMock())

    def _result(rows=()):
        r = MagicMock()
        r.scalars.return_value.all.return_value = list(rows)
        r.scalars.return_value.unique.return_value.all.return_value = list(rows)
        r.fetchall.return_value = []
        r.all.return_value = list(rows)
        r.scalar.return_value = 0
        r.scalar_one_or_none.return_value = None
        r.first.return_value = None
        r.mappings.return_value.all.return_value = []
        return r

    def _matches_sql(row: SimpleNamespace, values: list[str]) -> bool:
        haystack = f"{row.home_team_name} {row.away_team_name}".lower()
        has_lafc = any("lafc" in v for v in values)
        has_phrase = all(w in " ".join(values) for w in ("los", "angeles", "fc"))
        if "lafc" in haystack and "los angeles fc" not in haystack:
            return has_lafc
        if "los angeles fc" in haystack:
            return has_phrase or has_lafc
        return False

    async def execute(stmt, *a, **k):
        sql = str(stmt).lower()
        if sql.lstrip().startswith("select events."):
            params = stmt.compile().params
            values = [str(v).lower() for v in params.values() if isinstance(v, str)]
            # Upcoming `event_query` allows `suspended` (3 statuses), while `_next_match_query`
            # checks `["live", "scheduled"]` and `_last_match_query` checks `["completed", "closed"]`.
            is_upcoming = any(v == "suspended" for v in params.values())
            pool = upcoming_candidates if is_upcoming else fallback_candidates
            matched = [row for row in pool if _matches_sql(row, values)]
            return _result(matched)
        return _result()

    db.execute = AsyncMock(side_effect=execute)
    return db


async def _run_typeahead_lafc(db) -> dict:
    rc = MagicMock()
    rc.get.return_value = None
    request = MagicMock()
    request.headers = {}
    with (
        patch("app.tasks.redis_state.get_redis_client", return_value=rc),
        patch("app.routes.events._record_trending", new=MagicMock()),
        patch("app.routes.events._apply_search_statement_timeout", new=AsyncMock()),
    ):
        return await ev.typeahead_search(
            q="Los Angeles FC",
            debug_evidence=False,
            debug_timing=False,
            db=db,
            request=request,
        )


@pytest.mark.asyncio
async def test_typeahead_route_los_angeles_fc_returns_15355810_from_upcoming_and_kills_recall_fault(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Follow-up guard owed on #14142: driving `typeahead_search` proves `_ta_club_phrase_arms`."""
    espn_row = _event(15355810, "St. Louis CITY SC", "LAFC", espn_id="401933735")
    odds_row = _event(15355871, "St. Louis CITY SC", "Los Angeles FC")

    payload = await _run_typeahead_lafc(
        _typeahead_route_db(upcoming_candidates=[odds_row, espn_row])
    )
    event_ids = [s["event_id"] for s in payload["suggestions"] if s.get("type") == "event"]
    assert event_ids == [15355810]

    # Unwiring `_ta_club_phrase_arms` makes the route miss 15355810 and return 15355871.
    monkeypatch.setattr(ev, "_club_phrase_event_arms", lambda terms: [])
    broken = await _run_typeahead_lafc(
        _typeahead_route_db(upcoming_candidates=[odds_row, espn_row])
    )
    broken_ids = [s["event_id"] for s in broken["suggestions"] if s.get("type") == "event"]
    assert broken_ids == [15355871]


@pytest.mark.asyncio
async def test_typeahead_route_los_angeles_fc_admits_15355810_from_next_match_and_kills_admission_fault(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Driving `typeahead_search` when the game sits in `_next_match_query` proves `_ta_club_phrase_admissions`."""
    espn_row = _event(15355810, "St. Louis CITY SC", "LAFC", espn_id="401933735")

    payload = await _run_typeahead_lafc(
        _typeahead_route_db(upcoming_candidates=[], fallback_candidates=[espn_row])
    )
    event_ids = [s["event_id"] for s in payload["suggestions"] if s.get("type") == "event"]
    assert event_ids == [15355810]

    # Unwiring `_ta_club_phrase_admissions` makes `_ta_names_participant` discard 15355810.
    monkeypatch.setattr(ev, "_club_phrase_event_admissions", lambda terms: [])
    broken = await _run_typeahead_lafc(
        _typeahead_route_db(upcoming_candidates=[], fallback_candidates=[espn_row])
    )
    broken_ids = [s["event_id"] for s in broken["suggestions"] if s.get("type") == "event"]
    assert broken_ids == []
