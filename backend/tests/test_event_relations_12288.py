"""Offline checks for #13903 title/option identity and event edition boundaries."""

from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import create_engine

from app.utils.event_relations import enrich_event_relations, event_groups


def _ids(rows):
    return sorted([m["id"] for m in members] for _, _, members in event_groups(rows))


def _entity(eid, kind="event_concept", role="title"):
    return {"id": eid, "kind": kind, "canonical_name": "Winter Finals", "role": role}


async def test_actual_link_payload_and_canonical_game_clock_in_two_reads():
    engine = create_engine("sqlite://")
    with engine.connect() as con:
        con.exec_driver_sql(
            "CREATE TABLE entities (id INTEGER PRIMARY KEY, kind TEXT, canonical_name TEXT)"
        )
        con.exec_driver_sql(
            "INSERT INTO entities VALUES (10,'event_concept','Winter Finals'), (11,'team','Vale')"
        )
        con.exec_driver_sql(
            "CREATE TABLE events (id INTEGER PRIMARY KEY, status TEXT, commence_time DATETIME,"
            " away_team_name TEXT, home_team_name TEXT)"
        )
        con.exec_driver_sql(
            "INSERT INTO events VALUES (1,'scheduled','2022-07-10 16:00:00+00:00','Vale','Lake')"
        )
        session = SimpleNamespace(execute=AsyncMock(side_effect=con.execute))
        rows = [
            {
                "id": i,
                "event_id": 1 if i < 3 else None,
                "market_metadata": {
                    "cu_entity_links": {
                        "batch": "replay",
                        "title": [10],
                        "options": [11, 11, True, -2],
                    },
                    profile: {
                        "schema_version": 2,
                        "frame": {"measure": "result", "window_date": "2022"},
                    },
                },
            }
            for i, profile in enumerate(
                ("discover_llm", "cu_profile", "discover_llm"), 1
            )
        ]
        missing = {"event_id": 2}
        await enrich_event_relations(session, rows + [missing])
        assert session.execute.await_count == 2
        assert missing["event_status"] == "missing"
        assert rows[0]["event_start"] == "2022-07-10T16:00:00+00:00"
        assert rows[0]["event_status"] == "scheduled"
        assert rows[0]["event_title"] == "Vale vs Lake"
        assert rows[1]["frame"] == rows[0]["frame"]
        assert rows[0]["market_entities"] == [
            {"id": 11, "kind": "team", "canonical_name": "Vale", "role": "option"},
            _entity(10),
        ]
        assert _ids(rows) == [[1, 2, 3]]


async def test_no_links_no_reads_and_an_over_budget_pass_does_not_truncate():
    session = AsyncMock()
    await enrich_event_relations(session, [{"id": 1}])
    with pytest.raises(ValueError, match="budget"):
        await enrich_event_relations(
            session,
            [
                {
                    "market_metadata": {
                        "cu_entity_links": {
                            "batch": "x",
                            "title": list(range(1, 24002)),
                        }
                    }
                }
            ],
        )
    session.execute.assert_not_called()


def test_edition_boundaries_identity_over_label_and_option_only_is_not_a_subject():
    rows = [
        {
            "id": i,
            "market_entities": [_entity(10 if i <= 4 else 11)],
            "frame": {"window_date": "2022" if i <= 2 else "2023"},
        }
        for i in range(1, 7)
    ]
    rows.extend(
        [
            dict(rows[0], id=7, market_entities=[_entity(10, role="option")]),
            dict(rows[0], id=8, market_entities=[_entity(10), _entity(11)]),
            dict(rows[0], id=9, frame={"window_date": "--03-14"}),
            dict(rows[0], id=10, frame={"window_date": "2022-02-30"}),
        ]
    )
    before = deepcopy(rows)
    assert _ids(rows) == [[1, 2], [3, 4], [5, 6]]
    assert list(event_groups(rows)) == list(event_groups(reversed(rows)))
    assert rows == before


@pytest.mark.parametrize("invalid", ["2023-13", "2023-02-29", "0000"])
def test_invalid_windows_do_not_form_an_edition(invalid):
    rows = [
        {"id": i, "market_entities": [_entity(10)], "frame": {"window_date": window}}
        for i, window in enumerate([invalid, invalid, "2024-02-29", "2024-02-29"], 1)
    ]
    assert _ids(rows) == [[3, 4]]


def test_explicit_series_unites_multiple_games_but_each_game_alone_has_its_own_id():
    rows = [
        {
            "id": i,
            "event_id": i // 2,
            "event_title": "Vale vs Lake",
            "source": "test",
            "market_metadata": {
                "series_id": "ab",
                "series_title": "Finals",
                "season": season,
            },
        }
        for i, season in enumerate((2022, 2022, 2022, 2022, 2023, 2023), start=2)
    ]
    assert _ids(rows) == [[2, 3, 4, 5], [6, 7]]
    assert _ids([dict(r, market_metadata={}) for r in rows]) == [[2, 3], [4, 5], [6, 7]]


def test_competition_requires_same_series_measure_and_horizon():
    def market(mid, measure="wins", year="2022", product="TEST", horizon="annual"):
        return {
            "id": mid,
            "source": "kalshi",
            "external_id": f"{product}-{mid}",
            "market_entities": [_entity(10, "competition")],
            "frame": {"measure": measure, "horizon_kind": horizon, "window_date": year},
        }

    rows = [
        market(1),
        market(2),
        market(3, "points"),
        market(4, year="2023"),
        market(5, product="TESTTWO"),
        market(6, horizon="multi_year"),
        market(7, measure=None),
        market(8, measure=None),
    ]
    assert _ids(rows) == [[1, 2]]


def test_provider_group_conflicts_and_duplicate_ids_cannot_leak_into_membership():
    base = {
        "source": "polymarket",
        "group_id": "polymarket:10",
        "event_title": "Finals",
    }
    rows = [
        dict(base, id=1),
        dict(base, id=2, market_metadata={"polymarket_event_id": 10}),
        dict(base, id=3, market_metadata={"polymarket_event_id": 11}),
        dict(base, id=4),
        dict(base, id=4, event_title="Other"),
        dict(base, id=5, group_id="polymarket:20"),
    ]
    assert _ids(rows) == _ids(reversed(rows)) == [[1, 2]]
    assert _ids(rows + [dict(base, id=6, event_title="Other")]) == []


def test_one_provider_parent_labels_its_children_across_frame_measures():
    rows = [
        {
            "id": 1,
            "source": "polymarket",
            "group_id": "polymarket:12",
            "market_metadata": {
                "polymarket_event_id": "12",
                "event_title": "Winter Finals",
            },
        },
        {
            "id": 2,
            "source": "polymarket",
            "market_metadata": {"polymarket_event_id": 12},
            "market_entities": [_entity(10, "competition")],
            "frame": {
                "measure": "result",
                "window_date": "2022",
                "horizon_kind": "annual",
            },
        },
        {
            "id": 3,
            "source": "polymarket",
            "group_id": "polymarket:12",
            "market_metadata": {"kalshi_event_ticker": "12"},
        },
    ]
    assert _ids(rows) == [[1, 2]]
    rows[0]["market_metadata"].pop("event_title")
    assert _ids(rows) == []
