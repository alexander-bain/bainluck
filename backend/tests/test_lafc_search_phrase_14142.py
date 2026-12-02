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
