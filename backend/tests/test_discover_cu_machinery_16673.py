"""Invented, entity-linked books. No clock or network dependency."""

from copy import deepcopy
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, literal, select
from sqlalchemy.dialects import postgresql

from app.routes import discover_comparisons as route
from app.utils import discover_entity_art as art
from app.utils.cu_frame import sanitize_cu_frame
from app.utils.discover_cu_catalog import _shape_columns
from app.utils.discover_cu_machinery import build_cu_comparisons
from app.utils.discover_llm_view import DISCOVER_LLM_METADATA_KEY
from app.utils.futures_liveness import (
    BOOK_REFUSED_KEY,
    ENTITY_LINKS_METADATA_KEY,
    MARKET_SHAPE_METADATA_KEY,
)

NOW = datetime(2032, 1, 1, 12, tzinfo=UTC)
NAMES = ("Lakehaven", "Juniper Bay", "Eastmere", "Port Marlow", "Aster Vale")
ENTITIES = {
    i: dict(
        id=i,
        canonical_name=name,
        kind="team",
        source_team_id=i + 100,
        sport_key="fiction",
        slug=None,
        external_ref=None,
    )
    for i, name in enumerate(NAMES, 1)
}
TEAMS = {
    i + 100: dict(id=i + 100, logo_url_large=f"https://a.espncdn.com/invented/{i}.png")
    for i in ENTITIES
}


def market(mid, level, measure="wins", cmp="gte", options=False):
    unit = "wins" if measure == "wins" else None
    m = dict(
        id=mid,
        name=f"{measure} {level} 2032",
        group_id="fiction-" + measure,
        source="kalshi",
        market_type="field" if options else "claim",
        status="open",
        category="sports",
        resolution_date=NOW + timedelta(days=90),
        mutually_exclusive=options,
        external_id=f"arbitrary-{mid}",
        market_metadata={
            DISCOVER_LLM_METADATA_KEY: dict(
                schema_version=2,
                frame=dict(
                    measure=measure,
                    unit=unit,
                    comparator=cmp,
                    horizon_kind="annual",
                    window_date="2032",
                    value=level,
                ),
            ),
            ENTITY_LINKS_METADATA_KEY: dict(
                title=[] if options else [mid // 10],
                options=list(ENTITIES) if options else [],
                batch="example",
            ),
        },
        outcomes=[],
    )
    return m


def leg(m, i, p):
    m["outcomes"].append(
        dict(
            id=m["id"] * 100 + i,
            external_id=f"x-{m['id']}-{i}",
            market_id=m["id"],
            name=NAMES[i - 1],
            current_probability=p,
            current_yes_bid=p - 0.02,
            current_yes_ask=p + 0.02,
            last_updated=NOW,
        )
    )


def sample():
    rows = []
    for i, curve in enumerate(
        (
            (0.68, 0.44, 0.23),
            (0.77, 0.41, 0.15),
            (0.56, 0.48, 0.22),
            (0.64, 0.39, 0.27),
            (0.59, 0.43, 0.18),
        ),
        1,
    ):
        for j, p in enumerate(curve):
            m = market(i * 10 + j, 10 + j * 2)
            leg(m, i, p)
            rows.append(m)
    for rank, probs in enumerate(
        (
            (0.36, 0.24, 0.19, 0.12, 0.09),
            (0.18, 0.29, 0.20, 0.17, 0.16),
            (0.14, 0.15, 0.23, 0.26, 0.22),
        ),
        1,
    ):
        m = market(60 + rank, rank, "ranking", "eq", True)
        for i, p in enumerate(probs, 1):
            leg(m, i, p)
        m["outcomes"].reverse()
        rows.append(m)
    m = market(70, None, "award_result", None, True)
    m["name"] = "Harbor Cup winners · 2032"
    for i, p in enumerate((0.33, 0.26, 0.18, 0.14, 0.09), 1):
        leg(m, i, p)
    rows.append(m)
    return rows


def build(rows, reserved=(), teams=None):
    return build_cu_comparisons(
        rows, ENTITIES, TEAMS if teams is None else teams, as_of=NOW, reserved_market_ids=reserved
    )


def test_replay_from_cu_only_keeps_every_destination():
    items = sample()
    before = deepcopy(items)
    result = build(items)
    assert items == before
    assert result.cards == build(reversed(items)).cards
    assert len(result.cards) == result.candidates == 3
    assert {x["cu"] for x in result.cards} == {"podium", "field", "threshold"}
    assert result.artwork == {"team": 15}
    cells = {str(o["id"]): o for m in items for o in m["outcomes"]}
    for c in result.cards:
        for r in c["rows"]:
            for mid, oid, p in zip(
                r["cell_markets"], r["outcome_ids"], r["probabilities"], strict=True
            ):
                assert mid in c["market_ids"]
                assert (
                    str(cells[oid]["market_id"]),
                    cells[oid]["name"],
                    cells[oid]["current_probability"],
                ) == (mid, r["name"], p)
            r.pop("entity_art")
    assert result.cards == build(items, teams={}).cards
    assert not build(items, reserved=[str(m["id"]) for m in items]).cards


@pytest.mark.parametrize(
    "patch",
    [
        {"last_updated": NOW - timedelta(hours=12)},
        {"last_updated": NOW + timedelta(seconds=1)},
        {"current_yes_bid": None},
        {"current_yes_ask": None},
        {"current_yes_bid": 0.50},
        {"current_yes_bid": 0.70},
        {"current_probability": float("nan")},
        {"is_winner": True},
        {"resolution_source": "api_settlement"},
        {"market_id": 300},
        {"id": 1101},
        {"current_probability": 0.44, "current_yes_bid": 0.42, "current_yes_ask": 0.46},
        {"current_probability": 0.4, "current_yes_bid": 0.38, "current_yes_ask": 0.42},
    ],
)
def test_any_broken_rung_withholds_whole_matrix(patch):
    items = sample()[:15]
    items[0]["outcomes"][0].update(patch)
    assert not build(items).cards


def test_no_colliding_or_guessed_destinations():
    items = sample()[:15]
    assert not build(items, reserved=["11"]).cards
    assert not build(items[1:]).cards
    assert not build(items[:6]).cards
    items[0]["market_metadata"][BOOK_REFUSED_KEY] = "recorded"
    assert not build(items).cards
    items = sample()[15:18]
    items[0]["outcomes"][0]["name"] += " Jr"
    assert not build(items).cards
    items = sample()[15:18]
    items[0]["outcomes"][0]["team_id"] = 101
    assert not build(items).cards
    items = sample()[15:18]
    items[0]["group_id"] = "different"
    assert not build(items).cards


@pytest.mark.parametrize(
    "key,value",
    [
        ("value", 99),
        ("unit", "points"),
        ("measure", "unknown"),
        ("horizon_kind", None),
        ("window_date", "2031"),
        ("comparator", "ne"),
    ],
)
def test_frame_must_be_grounded(key, value):
    items = sample()[:15]
    items[0]["market_metadata"][DISCOVER_LLM_METADATA_KEY]["frame"][key] = value
    assert not build(items).cards


def test_direct_metadata_and_lower_threshold_direction():
    items = sample()[:15]
    for m in items:
        meta = m["market_metadata"]
        profile = meta["cu_profile"] = meta.pop(DISCOVER_LLM_METADATA_KEY)
        profile["frame"]["comparator"] = "lt"
        o = m["outcomes"][0]
        o.update(
            current_probability=1 - o["current_probability"],
            current_yes_bid=1 - o["current_yes_ask"],
            current_yes_ask=1 - o["current_yes_bid"],
        )
    assert build(items).cards[0]["columns"] == ["< 10 wins", "< 12 wins", "< 14 wins"]
    items[0]["market_metadata"][ENTITY_LINKS_METADATA_KEY]["title"] = [2, 3]
    assert not build(items).cards


def test_generic_art_requires_exact_entity_and_kind(monkeypatch):
    register = {
        "key:astrid": dict(kind="person", url="https://thumb.wikimedia.org/invented-a.png"),
        "key:X:7": dict(kind="organization", url="https://thumb.wikimedia.org/invented-b.png"),
        "key:film-2030": dict(kind="film", url="https://image.tmdb.org/t/p/w342/synthetic.jpg"),
    }
    monkeypatch.setattr(art, "_load_verified_register", lambda: register)
    monkeypatch.setattr(
        art,
        "_subject_index",
        lambda: {"ember": dict(kind="person", url="https://a.espncdn.com/invented/2.png")},
    )

    def resolve(kind, slug, ref=None):
        return art.resolve_entity_art(
            7, {7: dict(id=7, kind=kind, slug=slug, external_ref=ref)}, {}
        )

    assert resolve("person", "astrid")["kind"] == "portrait"
    assert resolve("person", "ember")["kind"] == "portrait"
    assert resolve("organisation", None, "X:7")["kind"] == "logo"
    assert resolve("creative_work", "film-2030")["kind"] == "poster"
    assert resolve("person", "astrid-jr") is None
    assert resolve("team", "astrid") is None
    assert resolve("person", "astrid", "X:7") is None
    assert resolve("person", "film-2030") is None
    assert (
        art.resolve_entity_art(
            1, ENTITIES, {101: dict(id=102, logo_url="https://a.espncdn.com/x.png")}
        )
        is None
    )


def _with_deadline(entries, literal):
    for m in entries:
        frame = m["market_metadata"][DISCOVER_LLM_METADATA_KEY]["frame"]
        frame.update(window_date="2032-03-14", horizon_kind="daily")
        subject = NAMES[m["id"] // 10 - 1]
        m["name"] = f"Will {subject} have at least {frame['value']} wins by {literal}?"


def test_offline_projection_preserves_classifier_boolean():
    shape = dict(exhaustive=True, expected_winners=1, outcome_relation="competitors", outcome_count=8)
    meta = literal({MARKET_SHAPE_METADATA_KEY: shape}, type_=postgresql.JSONB)
    with create_engine("sqlite://").connect() as db:
        row = db.execute(select(*_shape_columns(meta))).mappings().one()
    assert row["shape_exhaustive"] is True
    assert dict(row) == {"shape_" + k: v for k, v in shape.items()}


def _rank_books(source, ranks):
    rows = sample()[15 : 15 + len(ranks)]
    for m, quotes in zip(rows, ranks):
        m["source"] = source
        m["market_metadata"][MARKET_SHAPE_METADATA_KEY] = dict(
            exhaustive=True, expected_winners=1, outcome_relation="competitors", outcome_count=5
        )
        for o, (bid, ask) in zip(reversed(m["outcomes"]), quotes, strict=True):
            o.update(
                current_yes_bid=bid / 100,
                current_probability=(bid + ask) / 200,
                current_yes_ask=ask / 100,
            )
    return rows


@pytest.mark.parametrize("source", ["kalshi", "polymarket"])
@pytest.mark.parametrize("third", [False, True])
def test_podium_checks_shared_room_at_the_cent_boundary(monkeypatch, source, third):
    # The four other contenders can cover at most 50% of each rank.
    # With a third rank, reserve another 2% there and allow 51% here.
    rank = [(45, 55), (16, 19), (14, 17), (6, 9), (3, 6 if third else 5)]
    quotes = [rank, rank]
    if third:
        quotes.append([(2, 4), (23, 28), (23, 28), (18, 23), (18, 23)])
    rows = _rank_books(source, quotes)
    (valid,) = _shelf(monkeypatch, rows, ENTITIES, [], reserved="999")
    assert valid["market_ids"] == [str(m["id"]) for m in rows]
    # Reduce just one ask. Every column still clears 100% on its own.
    rows[1]["outcomes"][0]["current_yes_ask"] = 0.05 if third else 0.04
    for order in (rows, rows[::-1]):
        assert build(order).group_rejections == {"impossible_podium": 1}
        assert _shelf(monkeypatch, order, ENTITIES, [], reserved="999") == []
    # Without evidence of a complete field the missing share need not be filled.
    rows[1]["market_metadata"].pop(MARKET_SHAPE_METADATA_KEY)
    assert build(rows).cards


@pytest.mark.parametrize("source", ["kalshi", "polymarket"])
def test_three_ranks_cannot_require_two_contenders_to_fill_more_than_two_slots(source):
    # Each pair of ranks is feasible. Across all three the last three
    # contenders can cover just 99%, leaving 201% for the first two.
    rank = [(30, 40), (30, 40), (11, 13), (8, 10), (8, 10)]
    rows = _rank_books(source, [rank] * 3)
    assert build(rows[:2]).cards
    assert build(rows).group_rejections == {"impossible_podium": 1}
    rows[2]["outcomes"][0]["current_yes_ask"] = 0.11
    assert build(rows).cards


def _eight_way_field(side, shift=0):
    entities = deepcopy(ENTITIES)
    for i in (6, 7, 8):
        entities[i] = dict(entities[1], id=i, canonical_name=f"Club {i}", source_team_id=None)
    m = sample()[-1]
    meta = m["market_metadata"]
    meta[ENTITY_LINKS_METADATA_KEY]["options"] = list(entities)
    meta[MARKET_SHAPE_METADATA_KEY] = dict(
        exhaustive=True, expected_winners=1, outcome_relation="competitors", outcome_count=8
    )
    m["outcomes"] = []
    # Only the last, hidden option changes. The chosen side totals exactly 100 + shift cents.
    for i, cents in enumerate((20, 17, 15, 13, 12, 10, 8, 5 + shift), 1):
        bid = cents if side == "bid" else cents - 2
        m["outcomes"].append(
            dict(
                id=7000 + i,
                external_id=f"leg-{i}",
                market_id=m["id"],
                name=entities[i]["canonical_name"],
                current_yes_bid=bid / 100,
                current_probability=(bid + 1) / 100,
                current_yes_ask=(bid + 2) / 100,
                last_updated=NOW,
            )
        )
    return m, entities


@pytest.mark.parametrize("source", ["kalshi", "polymarket"])
@pytest.mark.parametrize("side,shift", [("bid", 1), ("ask", -1)])
def test_exhaustive_field_checks_hidden_quotes_before_slicing(monkeypatch, source, side, shift):
    valid, entities = _eight_way_field(side)
    invalid, _ = _eight_way_field(side, shift)
    valid["source"] = invalid["source"] = source
    invalid["outcomes"].reverse()
    (card,) = _shelf(monkeypatch, [valid], entities, [])
    assert card["market_ids"] == ["70"]
    assert [row["outcome_ids"] for row in card["rows"]] == [[str(i)] for i in range(7001, 7007)]
    assert "shape" not in card
    assert _shelf(monkeypatch, [invalid], entities, []) == []
    result = build_cu_comparisons(
        [invalid, *sample()[:15]], entities, {}, as_of=NOW, reserved_market_ids=()
    )
    assert result.group_rejections == {"impossible_field": 1}
    assert [c["cu"] for c in result.cards] == ["threshold"]


@pytest.mark.parametrize(
    "change",
    [
        {"exhaustive": False},
        {"expected_winners": 2},
        {"outcome_relation": "independent_participation"},
        {"outcome_relation": "cumulative_thresholds"},
        None,
    ],
)
def test_mutually_exclusive_default_cannot_prove_one_winner(change):
    m, entities = _eight_way_field("bid", 1)
    meta = m["market_metadata"]
    if change is None:
        del meta[MARKET_SHAPE_METADATA_KEY]
    else:
        meta[MARKET_SHAPE_METADATA_KEY].update(change)
    assert m["mutually_exclusive"]
    assert build_cu_comparisons([m], entities, {}, as_of=NOW, reserved_market_ids=()).cards


@pytest.mark.parametrize("change", [{"outcome_count": 6}, {"outcome_relation": ["competitors"]}])
def test_bad_field_evidence_does_not_break_other_tables(monkeypatch, change):
    m, entities = _eight_way_field("ask")
    m["market_metadata"][MARKET_SHAPE_METADATA_KEY].update(change)
    cards = _shelf(monkeypatch, [m, *sample()[:15]], entities, [])
    assert [c["cu"] for c in cards] == ["threshold"]


def _shelf(monkeypatch, entries, entities, omissions, *, reserved="61"):
    def db_result(rows):
        result = Mock()
        result.mappings.return_value = Mock(all=lambda: rows)
        result.mappings.return_value.__iter__ = Mock(return_value=iter(rows))
        return result

    def response(m):
        data = m.copy()
        meta = data.pop("market_metadata")
        data.pop("outcomes")
        return dict(
            data,
            profile=meta[DISCOVER_LLM_METADATA_KEY],
            alternate=None,
            links=meta[ENTITY_LINKS_METADATA_KEY],
            **{"shape_" + k: v for k, v in meta.get(MARKET_SHAPE_METADATA_KEY, {}).items()},
        )

    plain = db_result([])
    parents = db_result([response(m) for m in entries])
    legs = db_result([o for m in entries for o in m["outcomes"]])
    links = db_result([dict(e, team_id=None) for e in entities.values()])
    excluded = db_result(omissions)
    query = AsyncMock(side_effect=[plain] * 9 + [parents, legs, links, excluded])
    app = FastAPI()
    app.include_router(route.router)
    app.dependency_overrides[route.get_db] = lambda: Mock(execute=query)
    monkeypatch.setenv("NEXT_PUBLIC_DISCOVER_COMPARISONS", "1")
    clock = Mock(spec=datetime)
    clock.now.return_value = NOW
    monkeypatch.setattr(route, "datetime", clock)
    baseline = [{"market_ids": [reserved], "expires_at": (NOW + timedelta(hours=1)).isoformat()}]
    monkeypatch.setattr(route, "_cards", lambda *a, **kw: deepcopy(baseline))
    url = "/comparisons?kit=1&extended=1&awards=1&seasons=1&football=1&college=1&ranks=1&milestones=1&fields=1&balances=1"
    with TestClient(app) as client:
        assert client.get("/comparisons?cu=1").json() == {"cards": []}
        assert client.get(url).json()["cards"] == baseline
        assert query.await_count == 4
        incomplete = url.replace("football=1", "football=0") + "&cu=1"
        assert client.get(incomplete).json()["cards"] == baseline
        assert query.await_count == 5
        cards = client.get(url + "&cu=1").json()["cards"]
    assert query.await_count == 13
    assert cards[0] == baseline[0]
    assert all(reserved not in x["market_ids"] for x in cards[1:])
    parents_query = query.await_args_list[-4].args[0]
    assert {k for k in parents_query.selected_columns.keys() if k.startswith("shape_")} == {
        "shape_exhaustive",
        "shape_expected_winners",
        "shape_outcome_relation",
        "shape_outcome_count",
    }
    last = query.await_args_list[-1].args[0]
    assert set(last.selected_columns.keys()) == {"source", "group_id", "name", "status"}
    assert "market_metadata" not in str(last)
    for call in query.await_args_list[-4:]:
        assert str(call.args[0].compile(dialect=postgresql.dialect())).startswith("SELECT")
    return cards[1:]


@pytest.mark.parametrize("gap", ["none", "claim", "field", "overflow", "other_day", "same_day"])
def test_only_new_reader_opts_in_and_existing_market_ids_win(monkeypatch, gap):
    entries = sample()
    if gap in ("same_day", "other_day"):
        _with_deadline(entries[:15], "March 14, 2032")

    missing = dict(source="kalshi", status="open", name="wins 16 2032", group_id="different")
    if gap == "field":
        missing.update(name="Different question", group_id="fiction-award_result")
    if gap == "other_day":
        missing["name"] = "Will Lakehaven have at least 14 wins by March 18, 2032?"
    if gap == "same_day":
        missing["name"] = "Will Lakehaven have at least 16 wins by March 14, 2032?"
    omissions = [missing] * {"none": 0, "overflow": 32769}.get(gap, 1)
    cards = _shelf(monkeypatch, entries, ENTITIES, omissions)
    assert {x["cu"] for x in cards} == {
        "none": {"threshold", "field"},
        "claim": {"field"},
        "field": {"threshold"},
        "overflow": set(),
        "same_day": {"field"},
        "other_day": {"threshold", "field"},
    }[gap]
    if gap == "other_day":
        threshold = next(c for c in cards if c["cu"] == "threshold")
        assert set(threshold["market_ids"]) == {str(m["id"]) for m in entries[:15]}


def test_normalized_month_needs_exact_printed_precision():
    items = sample()[:15]
    for m in items:
        m["name"] = m["name"].replace("2032", "March 2032")
        m["market_metadata"][DISCOVER_LLM_METADATA_KEY]["frame"].update(
            horizon_kind="monthly", window_date="2032-03"
        )
    assert build(items).cards[0]["title"] == "Wins · 2032-03"
    items[0]["name"] = items[0]["name"].replace("March", "June")
    assert not build(items).cards


def test_no_implicit_conversions_between_directions_sports_or_venues():
    for field, value in [("source", "polymarket"), ("category", "other")]:
        items = sample()[:15]
        items[0][field] = value
        assert not build(items).cards
    items = sample()[:15]
    items[0]["market_metadata"][DISCOVER_LLM_METADATA_KEY]["frame"]["comparator"] = "gt"
    assert not build(items).cards
    items = sample()[:15]
    items[0]["market_metadata"][DISCOVER_LLM_METADATA_KEY]["subject_entity_id"] = 2
    assert not build(items).cards


def test_no_unordered_bid_or_ask_even_with_strict_chances():
    for side in ("current_yes_bid", "current_yes_ask"):
        items = sample()[:15]
        a, b = (m["outcomes"][0] for m in items[:2])
        a.update(current_yes_bid=0.47, current_probability=0.5, current_yes_ask=0.53)
        b.update(current_yes_bid=0.46, current_probability=0.49, current_yes_ask=0.52)
        assert build(items).cards
        b[side] = a[side]
        assert not build(items).cards


def test_a_shared_art_key_never_identifies_two_people(monkeypatch):
    portraits = {
        "key:shared": dict(kind="person", url="https://thumb.wikimedia.org/shared.png"),
        "key:solo": dict(kind="person", url="https://thumb.wikimedia.org/solo.png"),
    }
    monkeypatch.setattr(art, "_load_verified_register", lambda: portraits)
    people = {i: dict(id=i, kind="person") for i in range(1, 4)}
    people[1]["slug"] = people[2]["external_ref"] = "shared"
    people[3]["slug"] = people[3]["external_ref"] = "solo"
    for ordered in (people, dict(reversed(people.items()))):
        assert art.resolve_entity_art(1, ordered, {}) is None
        assert art.resolve_entity_art(2, ordered, {}) is None
        assert art.resolve_entity_art(3, ordered, {})["url"].endswith("/solo.png")


@pytest.mark.parametrize(
    "sport,tag,directory,keep",
    [
        ("golf", "football", "nfl", False),
        ("golf", None, "nba", False),
        ("basketball_nba", "football", "nba", False),
        ("basketball_nba", None, "wnba", False),
        ("basketball_nba_preseason", None, "nba", True),
        ("americanfootball_ncaaf", "football", "nfl", False),
        ("americanfootball_ncaaf", "football", "college-football", True),
        ("americanfootball_ncaaf_fcs", "football", "nfl", False),
        ("americanfootball_ncaaf_fcs", None, "college-football", True),
        ("americanfootball_ncaaf_fcs_preseason", None, "nfl", False),
        ("americanfootball_ncaaf_fcs_preseason", None, "college-football", True),
        ("americanfootball_unmapped", None, "nfl", False),
        ("americanfootball_nfl", "football", "nfl", True),
        ("icehockey_nhl", "hockey", "nhl", True),
        ("basketball", None, "nba", True),
        (None, "football", "nfl", True),
    ],
)
def test_sport_and_league_must_agree(monkeypatch, sport, tag, directory, keep):
    url = f"https://a.espncdn.com/i/headshots/{directory}/players/full/invented.png"
    asset = dict(kind="person", url=url, player_sport=tag)
    monkeypatch.setattr(art, "_load_verified_register", lambda: {"key:one": asset})
    monkeypatch.setattr(art, "_subject_index", lambda: {"one": dict(kind="person", url=url)})
    entity = dict(id=1, external_ref="one", kind="person", sport_key=sport)
    assert bool(art.resolve_entity_art(1, {1: entity}, {})) is keep


def test_ambiguous_or_wrong_portrait_keeps_the_shelf_and_all_destinations(monkeypatch):
    rows = sample()[:15]
    people = {
        i: dict(e, kind="person", source_team_id=None, sport_key="golf")
        for i, e in ENTITIES.items()
    }
    expected = _shelf(monkeypatch, rows, people, [])
    assert len(expected) == 1
    people[1]["slug"] = people[2]["external_ref"] = "shared"
    people[3]["slug"] = "wrong"
    people[4]["slug"] = "right"
    portraits = {
        "key:" + key: dict(
            kind="person", player_sport=sport, url=f"https://thumb.wikimedia.org/{key}.png"
        )
        for key, sport in (("shared", "golf"), ("wrong", "football"), ("right", "golf"))
    }
    monkeypatch.setattr(art, "_load_verified_register", lambda: portraits)
    (table,) = _shelf(monkeypatch, rows[::-1], people, [])
    assert [r["entity_id"] for r in table["rows"] if "entity_art" in r] == [4]
    for row in table["rows"]:
        row.pop("entity_art", None)
    assert [table] == expected


def test_team_id_takes_priority_over_a_shared_crest_key(monkeypatch):
    crest = dict(kind="team_logo", url="https://a.espncdn.com/i/teamlogos/nba/500/invented.png")
    monkeypatch.setattr(art, "_subject_index", lambda: {"shared": crest})
    teams = {i: dict(e, slug="shared", sport_key="basketball_nba") for i, e in ENTITIES.items()}
    assert art.resolve_entity_art(1, teams, TEAMS)["url"] == TEAMS[101]["logo_url_large"]
    assert art.resolve_entity_art(1, teams, {}) is None
    teams[1]["sport_key"] = "basketball_wnba"
    assert art.resolve_entity_art(1, {1: teams[1]}, {}) is None


def test_missing_art_and_fallback_to_smaller_crest():
    teams = {
        101: dict(
            id=101,
            logo_url_large="http://example.invalid",
            logo_url="https://a.espncdn.com/invented/tiny.png",
        )
    }
    assert art.resolve_entity_art(1, ENTITIES, teams)["url"] == teams[101]["logo_url"]
    assert art.resolve_entity_art(1, ENTITIES, {}) is None


def _binary_claims():
    entries = sample()[:15]
    for m in entries:
        m.update(market_type="container_member", source="polymarket", mutually_exclusive=True)
        yes = m["outcomes"][0]
        yes.update(name="Yes", team_id=m["id"] // 10 + 100)
        no = dict(
            yes,
            id=yes["id"] + 1,
            external_id=yes["external_id"] + "-n",
            name="No",
            current_probability=1 - yes["current_probability"],
            current_yes_bid=1 - yes["current_yes_ask"],
            current_yes_ask=1 - yes["current_yes_bid"],
        )
        m["outcomes"].insert(0, no)
    return entries


def test_linked_binary_containers_bind_yes_even_when_no_is_first():
    entries = _binary_claims()
    (card,) = build(entries).cards
    assert card["source"] == "polymarket"
    assert {oid for r in card["rows"] for oid in r["outcome_ids"]} == {
        str(m["outcomes"][1]["id"]) for m in entries
    }
    entries[0]["outcomes"][0]["current_yes_bid"] = None
    assert build(entries).group_rejections == {"missing_quote": 1}


@pytest.mark.parametrize("source", ["kalshi", "polymarket"])
@pytest.mark.parametrize("label", ["Yes", "Lakehaven", "NO", "Juniper Bay", "Lakehaven Jr"])
def test_claim_uses_only_the_linked_outcome(monkeypatch, source, label):
    entries = sample()
    for m in entries:
        m["source"] = source
    leg = entries[0]["outcomes"][0]
    leg.update(name=label, team_id=101)
    cards = _shelf(monkeypatch, entries, ENTITIES, [])
    assert {card["cu"] for card in cards} == (
        {"threshold", "field"} if label in ("Yes", "Lakehaven") else {"field"}
    )
    if label in ("Yes", "Lakehaven"):
        table = next(card for card in cards if card["cu"] == "threshold")
        row = next(r for r in table["rows"] if r["entity_id"] == 1)
        assert (row["cell_markets"][0], row["outcome_ids"][0]) == ("10", "1001")
    else:
        assert build(entries[:15]).group_rejections == {"ambiguous_leg": 1}


@pytest.mark.parametrize("column", ["current_probability", "current_yes_bid", "current_yes_ask"])
@pytest.mark.parametrize("reverse", [True, False])
def test_container_rejects_a_different_book_even_inside_the_spread(column, reverse):
    entries = _binary_claims()
    no, yes = entries[0]["outcomes"]
    if reverse:
        entries[0]["outcomes"].reverse()
    step = 0.000001 if column == "current_probability" else 0.0001
    no[column] += step
    assert no["current_yes_bid"] < no["current_probability"] < no["current_yes_ask"]
    assert build(entries).group_rejections == {"inconsistent_pair": 1}
    no[column] -= step
    (table,) = build(entries).cards
    assert any(str(yes["id"]) in row["outcome_ids"] for row in table["rows"])


@pytest.mark.parametrize("offset", [-1, 1])
@pytest.mark.parametrize("index", [0, 2])
def test_two_independent_quotes_must_admit_a_common_binary_price(offset, index):
    entries = _binary_claims()
    for m in entries:
        m["source"] = "kalshi"
        m["market_type"] = "claim"
    no, yes = entries[index]["outcomes"]
    for delta, expected in [(4, True), (5, False)]:
        center = 100 - round(yes["current_probability"] * 100) + delta * offset
        no.update(
            current_yes_bid=(center - 2) / 100,
            current_probability=center / 100,
            current_yes_ask=(center + 2) / 100,
        )
        assert bool(build(entries).cards) is expected


def test_claim_rejects_a_conflicting_team_link():
    entries = sample()[:15]
    entries[0]["outcomes"][0]["team_id"] = 102
    assert build(entries).group_rejections == {"option_team": 1}


def test_a_leader_outside_the_six_displayed_rows_keeps_its_column_neutral():
    entries = sample()[:15]
    entities = deepcopy(ENTITIES)
    for i, name in enumerate(("Wind Harbor", "Bayleaf"), 6):
        entities[i] = dict(ENTITIES[1], id=i, canonical_name=name, source_team_id=None)
        for j, p in enumerate((0.55, 0.51, 0.45) if i == 7 else (0.58, 0.35, 0.19)):
            m = market(i * 10 + j, 10 + j * 2)
            leg(m, 1, p)
            m["outcomes"][0]["name"] = name
            entries.append(m)
    (card,) = build_cu_comparisons(entries, entities, {}, as_of=NOW, reserved_market_ids=[]).cards
    assert card["field_highs"] == [0.77, None, None]
    assert len(card["rows"]) == 6
    assert len(card["market_ids"]) == 18
    assert {r["entity_id"] for r in card["rows"]} == set(range(1, 7))


@pytest.mark.parametrize(
    "period",
    [
        "2032-33",
        "2032–33",
        "2032 / 33",
        "2032 — 33",
        "2031/2032",
        "2031 through 2032",
        "March 2032",
        "2032-03-14",
    ],
)
def test_year_only_window_cannot_shorten_a_period_even_when_every_title_agrees(period):
    items = sample()
    for m in items:
        m["name"] = m["name"].replace("2032", period)
    for sequence in (items, reversed(items)):
        result = build(sequence)
        assert not result.cards and not result.candidates
        assert sum(result.market_rejections.values()) == len(items)


def test_shortened_season_cannot_displace_a_disjoint_calendar_year(monkeypatch):
    items = sample()
    for m in items[:15]:
        m["name"] = m["name"].replace("2032", "2032-33")
    expected = _shelf(monkeypatch, items[15:], ENTITIES, [])
    assert {card["cu"] for card in expected} == {"field"}
    for sequence in (items, items[::-1]):
        assert _shelf(monkeypatch, sequence, ENTITIES, []) == expected


@pytest.mark.parametrize("source", ["kalshi", "polymarket"])
@pytest.mark.parametrize(
    "wording,keep",
    [
        ("in 2032 — 15+ points?", True),
        ("in 2032: 15+ points?", True),
        ("in 2032 – 15 points?", True),
        ("in 2032 — at least 15 points?", True),
        ("in 2032 — 15 or more points?", True),
        ("in 2032: 15 or more points?", True),
        ("in 2032 — 15 or fewer points?", False),
        ("in 2032 — 15 or more rebounds and 10 points?", False),
        ("15+ points in the first quarter of 2032?", False),
        ("15+ points in the first half of 2032?", False),
        ("15+ points in the 2nd HALF of 2032?", False),
        ("15+ points in the last two quarters of 2032?", False),
        ("15+ points in the first six months of 2032?", False),
        ("15+ points in the first three months of 2032?", False),
        ("15+ points in March of 2032?", False),
        ("15+ points in the last 4 weeks of 2032?", False),
        ("15+ points in 2032 (Sept. only)?", False),
        ("15+ points on the final day of 2032?", False),
        ("15+ points in 2032 through ’33?", False),
        ("15+ points in 2032 through 33?", False),
        ("15+ points in ’31 through 2032?", False),
        ("15+ points in 31 through 2032?", False),
        ("in 2032: points 15?", True),
        ("in 2032 — 15 or more points by a quarterback?", True),
        ("15+ points in 2032 through 15?", False),
        ("15+ points in the full calendar year 2032?", True),
        ("score 15+ points in 2032?", True),
        ("score 15+ points during the entire calendar year 2032?", True),
        ("score 15+ points in the 2032 season opener?", False),
        ("score 15+ points in the first game of 2032?", False),
        ("score 15+ points in the first 3 games of 2032?", False),
        ("score 15+ points in the 2032 playoffs?", False),
        ("score 15+ points in the first 6 mos. of 2032?", False),
        ("in the 2032 exhibition score 15+ points?", False),
        ("in 2032 score 15+ points in a single contest?", False),
        ("in the final round score 15+ points in 2032?", False),
        ("15+ points in Q1 2032?", False),
        ("15+ points in 2032 (q4)?", False),
        ("15+ points in 1Q 2032?", False),
        ("15+ points in Q 1 2032?", False),
        ("15+ points in H2 2032?", False),
        ("15+ points in 2032‑33?", False),
        ("15+ points in 2032–’33?", False),
        ("15+ points in 2032 / '33?", False),
        ("15+ points in 2032 — 15?", False),
        ("15+ points in 2032 — 15 rebounds?", False),
        ("15+ points in 2032 — ’\u00a033?", False),
        ("15+ points in 2032 — 33 points?", False),
    ],
)
def test_annual_shelf_distinguishes_threshold_from_period(monkeypatch, source, wording, keep):
    entries, entities = [], {}
    for i, name in enumerate(NAMES[:4], 1):
        entities[i] = dict(ENTITIES[i], kind="person", source_team_id=None)
        m = market(i * 10, 15, measure="points")
        m["market_metadata"][DISCOVER_LLM_METADATA_KEY]["frame"]["unit"] = "points"
        m.update(source=source, name=f"Will {name} {wording}")
        leg(m, i, 0.8 - i * 0.1)
        entries.append(m)

    for order in (entries, entries[::-1]):
        cards = _shelf(monkeypatch, order, entities, [])
        if not keep:
            assert cards == []
            continue
        (card,) = cards
        expected = "Points by a quarterback" if "quarterback" in wording else "Points"
        assert card["title"] == f"{expected} · 2032"
        assert card["market_ids"] == [str(m["id"]) for m in entries]
        assert [(r["entity_id"], r["cell_markets"], r["outcome_ids"]) for r in card["rows"]] == [
            (i, [str(m["id"])], [str(m["outcomes"][0]["id"])])
            for i, m in enumerate(entries, 1)
        ]


def test_compact_annual_stat_keeps_its_scope_on_every_rung(monkeypatch):
    entries = sample()[:15]
    for m in entries:
        m["name"] = "Opening match " + m["name"]
    for order in (entries, entries[::-1]):
        (card,) = _shelf(monkeypatch, order, ENTITIES, [])
        assert card["title"] == "Opening match wins · 2032"
        assert set(card["market_ids"]) == {str(m["id"]) for m in entries}
    entries[-1]["name"] = entries[-1]["name"].replace("Opening", "Closing")
    assert _shelf(monkeypatch, entries, ENTITIES, []) == []


@pytest.mark.parametrize(
    "linked_name", ["Half Moon", "March Vale", "Summer Hill", "Class ’33", "March 2031"]
)
def test_annual_shelf_ignores_period_words_in_a_linked_name(monkeypatch, linked_name):
    entities = deepcopy(ENTITIES)
    entries = sample()[:15]
    entities[1]["canonical_name"] = linked_name
    for m in entries:
        name = entities[m["id"] // 10]["canonical_name"]
        m["name"] = f"{name} {m['name']}"
        m["outcomes"][0]["name"] = name

    (card,) = _shelf(monkeypatch, entries, entities, [])
    assert set(card["market_ids"]) == {str(m["id"]) for m in entries}
    assert {r["name"] for r in card["rows"]} == {e["canonical_name"] for e in entities.values()}


@pytest.mark.parametrize(
    "horizon,first,second,date",
    [
        ("quarterly", "Q1 2032", "Q2 2032", "2032"),
        ("monthly", "March 2032", "June 2032", "2032"),
        ("weekly", "week one 2032-03", "week two 2032-03", "2032-03"),
        ("daily", "first day 2032-03", "second day 2032-03", "2032-03"),
        ("intraday", "morning 2032-03-10", "evening 2032-03-10", "2032-03-10"),
        ("multi_year", "2030 through 2032", "2031 through 2032", "2032"),
        ("open_ended", "since 2032", "through 2032", "2032"),
    ],
)
def test_mixed_periods_cannot_form_a_curve_on_a_coarse_date(horizon, first, second, date):
    items = sample()[:15]
    for i, m in enumerate(items):
        m["name"] = m["name"].replace("2032", second if i % 3 == 1 else first)
        m["market_metadata"][DISCOVER_LLM_METADATA_KEY]["frame"].update(
            horizon_kind=horizon, window_date=date
        )
    for sequence in (items, reversed(items)):
        result = build(sequence)
        assert not result.cards and not result.candidates
        assert result.market_rejections == {"ambiguous_window": 15}


@pytest.mark.parametrize(
    "horizon, date", [("quarterly", "2032-03"), ("weekly", "2032-03-10"), ("daily", "2032-03-10")]
)
def test_complete_periods_stay_distinct_and_keep_their_links(horizon, date):
    first = sample()[:15]
    second = sample()[:15]
    for n, period in enumerate((first, second)):
        window = date.replace("-03", "-06") if n else date
        for m in period:
            m["name"] = m["name"].replace("2032", window)
            m["market_metadata"][DISCOVER_LLM_METADATA_KEY]["frame"].update(
                horizon_kind=horizon, window_date=window
            )
            if n:
                m["id"] += 100
                m["external_id"] += "-second"
                o = m["outcomes"][0]
                o["market_id"] = m["id"]
                o["id"] += 10000
                o["external_id"] += "-second"
    cards = build(reversed(first + second)).cards
    assert [set(c["market_ids"]) for c in cards] == [
        {str(m["id"]) for m in period} for period in (first, second)
    ]


@pytest.mark.parametrize("horizon", ["daily", "weekly"])
@pytest.mark.parametrize(
    "literal",
    [
        "March 5, 2032",
        "Mar 5, 2032",
        "Mar. 5th, 2032",
        "March 05 2032",
        "3/5/2032",
        "03/05/2032",
        "2032-03-05",
    ],
)
def test_writer_date_round_trip_preserves_exact_day_and_links(literal, horizon):
    items = sample()[:15]
    for m in items:
        m["name"] = m["name"].replace("2032", literal)
        p = m["market_metadata"][DISCOVER_LLM_METADATA_KEY]
        drops = {}
        p["frame"], reason = sanitize_cu_frame(
            dict(p["frame"], horizon_kind=horizon, window_date=literal),
            title=m["name"],
            slot_drops=drops,
        )
        assert not reason and not drops and p["frame"]["window_date"] == "2032-03-05"
    (card,) = build(items).cards
    assert card["title"] == "Wins · 2032-03-05"
    assert len(card["rows"]) == 5 and len(card["market_ids"]) == 15
    assert [card] == build(reversed(items)).cards
    for wrong in ("March 15, 2032", "March 5, 2031", "March 2032"):
        m = items[0]
        m["name"] = "wins 10 " + wrong
        rejected = build(items)
        assert not rejected.cards and rejected.market_rejections == {"missing_window": 1}


@pytest.mark.parametrize("gap", ["profile", "frame", "window", "links", "reserved"])
def test_extra_stale_rung_cannot_disappear_during_binding(gap):
    items = sample()[:15]
    other = market(13, 16)
    other["group_id"] = "separate-parent"
    leg(other, 1, 0.09)
    other["outcomes"][0]["last_updated"] -= timedelta(hours=13)
    assert build(items + [other]).group_rejections == {"quote_age": 1}
    meta = other["market_metadata"]
    if gap == "profile":
        del meta[DISCOVER_LLM_METADATA_KEY]
    elif gap == "frame":
        del meta[DISCOVER_LLM_METADATA_KEY]["frame"]
    elif gap == "window":
        del meta[DISCOVER_LLM_METADATA_KEY]["frame"]["window_date"]
    elif gap == "links":
        del meta[ENTITY_LINKS_METADATA_KEY]
    for rows in (items + [other], [other] + items[::-1]):
        result = build(rows, reserved=["13"] if gap == "reserved" else ())
        assert result.group_rejections == {"unbound_sibling": 1}
        assert not result.cards


@pytest.mark.parametrize(
    "change",
    [
        {"source": "polymarket"},
        {"name": "wins 16 2033"},
        {"name": "losses 16 2032"},
        {"status": "closed"},
        {"event_id": 9},
        {"name": "Juniper Bay wins 16 2032"},
    ],
)
def test_unbound_unrelated_parent_does_not_block_a_curve(change):
    rows = sample()[:15]
    extra = market(13, 16)
    extra["market_metadata"] = {}
    extra.update(change)
    assert build(rows + [extra]).cards == build(rows).cards


@pytest.mark.parametrize("source", ["kalshi", "polymarket"])
@pytest.mark.parametrize("shape", ["claim", "field", "podium"])
@pytest.mark.parametrize("change", ["batch", "category", "stale", "crossed"])
def test_split_curve_cannot_publish_a_partial_table(monkeypatch, source, shape, change):
    rows = sample()[:15] if shape == "claim" else sample()[15:18]
    control = sample()[-1]
    if shape == "field":
        for i, m in enumerate(rows):
            level = 10 + 2 * i
            m.update(name=f"wins {level} 2032", mutually_exclusive=False)
            m["market_metadata"][DISCOVER_LLM_METADATA_KEY]["frame"].update(
                measure="wins", unit="wins", comparator="gte", value=level
            )
            for j, leg in enumerate(m["outcomes"]):
                p = 0.8 - i * 0.2 - j * 0.04
                leg.update(
                    current_probability=p, current_yes_bid=p - 0.02, current_yes_ask=p + 0.02
                )
    for m in rows + [control]:
        m["source"] = source
    expected = {str(m["id"]) for m in rows}
    complete = _shelf(monkeypatch, rows, ENTITIES, [], reserved="999")
    assert [set(c["market_ids"]) for c in complete] == [expected]
    # Move the entire middle rung, or the third podium rank. Both outer
    # columns remain valid in isolation. No venue contract has disappeared.
    column = 2 if shape == "podium" else 1
    for m in rows[column::3]:
        if change == "category":
            m["category"] = "other"
        else:
            m["market_metadata"][ENTITY_LINKS_METADATA_KEY]["batch"] = "next"
        if change == "crossed":
            m["outcomes"][0].update(
                current_probability=0.94, current_yes_bid=0.92, current_yes_ask=0.96
            )
        if change == "stale":
            m["outcomes"][0]["last_updated"] -= timedelta(hours=12)
    for order in (rows, rows[::-1]):
        assert build(order).group_rejections == {"split_curve": 2}
        cards = _shelf(monkeypatch, order + [control], ENTITIES, [], reserved="999")
        assert [c["market_ids"] for c in cards] == [[str(control["id"])]]


def test_broken_partition_cannot_hide_a_sibling_or_block_an_unrelated_stat():
    rows = sample()[:15]
    for m in rows[1::3]:
        m["market_metadata"][ENTITY_LINKS_METADATA_KEY]["batch"] = "next"
        m["name"] = "home " + m["name"]
    # Same people, different statistic. Both complete comparisons survive.
    assert len(build(rows).cards) == 2
    # One contract now belongs to the original statistic. Its own partition
    # fails the wording check but the remaining two columns must also go.
    rows[4]["name"] = rows[4]["name"].removeprefix("home ")
    for order in (rows, rows[::-1]):
        assert build(order).group_rejections == {"split_curve": 2}


@pytest.mark.parametrize("source", ["kalshi", "polymarket"])
@pytest.mark.parametrize("stale", [False, True])
def test_a_rank_without_a_level_cannot_become_a_standalone_field(monkeypatch, source, stale):
    ranks = sample()[15:18]
    for m in ranks:
        m["source"] = source
    ranks[-1]["market_metadata"][DISCOVER_LLM_METADATA_KEY]["frame"].update(
        value=None, comparator=None
    )
    if stale:
        ranks[-1]["outcomes"][0]["last_updated"] -= timedelta(hours=12)
    for order in (ranks, ranks[::-1]):
        assert _shelf(monkeypatch, order, ENTITIES, [], reserved="999") == []
    # The field remains valid on its own.
    assert bool(build(ranks[-1:]).cards) is not stale


@pytest.mark.parametrize("source", ["kalshi", "polymarket"])
@pytest.mark.parametrize("plus", [True, False])
@pytest.mark.parametrize("change", ["wording", "sport"])
def test_rejected_plural_group_still_vetoes_a_linked_one(monkeypatch, source, plus, change):
    entities, rows, ones = _count_books(source, separate=False, plus=plus)
    rows[1]["outcomes"][0]["last_updated"] -= timedelta(hours=12)
    if change == "wording":
        rows[0]["name"] = rows[0]["name"].replace("wins", "home wins")
    else:
        rows[0]["llm_sport_category"] = "basketball"
    for order in (rows + ones, ones[::-1] + rows[::-1]):
        assert _shelf(monkeypatch, order, entities, []) == []
    # Different statistics must not be mistaken for split rungs.
    for m in rows:
        if "home wins" not in m["name"]:
            m["name"] = m["name"].replace("wins", "home wins")
    (card,) = _shelf(monkeypatch, rows + ones, entities, [])
    assert set(card["market_ids"]) == {str(m["id"]) for m in ones}


def test_incomplete_third_rank_cannot_shrink_to_two():
    ranks = sample()[15:18]
    assert build(ranks[:2]).cards
    ranks[-1]["market_metadata"] = {}
    assert build(ranks).group_rejections == {"unbound_sibling": 1}


def test_same_measure_cannot_hide_a_different_sport_or_statistic():
    rows = sample()[:15]
    for m in rows:
        actor = NAMES[m["id"] // 10 - 1]
        m.update(name=actor + " home " + m["name"], llm_sport_category="fiction")
    assert build(rows).cards
    for m in rows[:3]:
        m["llm_sport_category"] = "another"
    assert build(rows).group_rejections == {"mixed_sports": 1}
    for m in rows[:3]:
        m["llm_sport_category"] = "fiction"
        m["name"] = m["name"].replace("home", "away")
    for sequence in (rows, reversed(rows)):
        assert build(sequence).group_rejections == {"mixed_wording": 1}


def test_league_link_alone_does_not_identify_the_subject():
    leagues = {i: dict(e, kind="competition") for i, e in ENTITIES.items()}
    items = sample()[:15]
    result = build_cu_comparisons(items, leagues, {}, as_of=NOW, reserved_market_ids=[])
    assert not result.cards and result.market_rejections == {"ambiguous_subject": 15}
    for m in items:
        m["market_metadata"][DISCOVER_LLM_METADATA_KEY]["subject_entity_id"] = m["id"] // 10
    assert build_cu_comparisons(items, leagues, {}, as_of=NOW, reserved_market_ids=[]).cards


def test_a_longer_name_is_not_the_linked_subject():
    rows = sample()[:15]
    for m in rows:
        m["name"] = NAMES[m["id"] // 10 - 1] + "shire " + m["name"]
    assert build(rows).group_rejections == {"ambiguous_subject": 1}


@pytest.mark.parametrize("source", ["kalshi", "polymarket"])
@pytest.mark.parametrize(
    "literal", ["March 14, 2032", "Mar. 14th, 2032", "3/14/2032", "2032-03-14"]
)
def test_threshold_equal_to_day_preserves_the_deadline(source, literal):
    entries = sample()[:15]
    _with_deadline(entries, literal)
    for m in entries:
        m["source"] = source
    expected = build(entries).cards
    assert len(expected) == 1 and len(expected[0]["market_ids"]) == 15
    extra = market(13, 14)
    extra.update(source=source, group_id="other", market_metadata={})
    extra["name"] = entries[2]["name"].replace(literal, literal.replace("14", "18"))
    for sequence in (entries + [extra], [extra] + entries[::-1]):
        assert build(sequence).cards == expected

    extra["name"] = entries[2]["name"].replace("14 wins", "16 wins")
    for sequence in (entries + [extra], [extra] + entries[::-1]):
        assert build(sequence).group_rejections == {"unbound_sibling": 1}


def test_only_the_shared_quantity_slot_can_hide_a_sibling():
    rows = sample()[:15]
    entities = deepcopy(ENTITIES)
    for i, entity in entities.items():
        entity["canonical_name"] = f"Team {13+i}"
    for m in rows:
        actor = entities[m["id"] // 10]["canonical_name"]
        m["name"] = f"{actor} division 14 " + m["name"]

    def compare(items):
        return build_cu_comparisons(items, entities, {}, as_of=NOW, reserved_market_ids=[])

    assert compare(rows).group_rejections == {"ambiguous_leg": 1}
    for m in rows:
        m["outcomes"][0]["name"] = entities[m["id"] // 10]["canonical_name"]
    expected = compare(rows).cards
    assert len(expected) == 1
    extra = market(13, 14)
    extra["market_metadata"] = {}
    for label in ("Team 99 division 14 wins 14 2032", "Team 14 division 18 wins 14 2032"):
        extra["name"] = label
        assert compare(rows + [extra]).cards == expected
    extra["name"] = "Team 14 division 14 wins 16 2032"
    assert compare(rows + [extra]).group_rejections == {"unbound_sibling": 1}
    # Without the other two levels there is no evidence which 14 is the quantity.
    assert compare(rows[2::3]).group_rejections == {"ambiguous_rung": 1}


@pytest.mark.parametrize("source", ["kalshi", "polymarket"])
@pytest.mark.parametrize("measure", ["wins", "goals", "points", "touchdowns"])
def test_one_count_can_veto_but_never_supply_a_rung(source, measure):
    rows = sample()[:15]
    for m in rows:
        value = m["id"] % 10 + 2
        team = NAMES[m["id"] // 10 - 1]
        m.update(source=source, name=f"{team} at least {value} {measure} by March 14, 2032")
        m["market_metadata"][DISCOVER_LLM_METADATA_KEY]["frame"].update(
            measure=measure,
            unit=measure,
            value=value,
            window_date="2032-03-14",
            horizon_kind="daily",
        )
    (expected,) = build(rows).cards
    assert len(expected["market_ids"]) == 15
    extra = market(13, 1)
    singular = f"Lakehaven at least 1 {measure[:-1]} by March 14, 2032"
    extra.update(source=source, name=singular, market_metadata={}, group_id="other")
    for seq in (rows + [extra], [extra] + rows[::-1]):
        out = build(seq)
        assert not out.cards and out.group_rejections == {"unbound_sibling": 1}

    for name in (
        singular.replace("14,", "18,"),
        singular.replace("Lakehaven", "Lakehaven City"),
        singular.replace("1 ", "11 "),
        singular.replace(" by ", " margin by "),
        singular.replace(measure[:-1], "unit"),
    ):
        extra["name"] = name
        assert build(rows + [extra]).cards == [expected]


def test_a_linked_one_count_cannot_disappear_into_a_different_unit():
    rows = sample()[:15]
    ones = []
    for m in rows:
        actor = NAMES[m["id"] // 10 - 1]
        m["name"] = f"{actor} {m['id']%10+2}+ wins in 2032"
        m["market_metadata"][DISCOVER_LLM_METADATA_KEY]["frame"]["value"] = m["id"] % 10 + 2
    for i, actor in enumerate(NAMES, 1):
        m = market(i * 10 + 3, 1)
        m["name"] = f"{actor} 1+ win in 2032"
        m["market_metadata"][DISCOVER_LLM_METADATA_KEY]["frame"]["unit"] = "win"
        leg(m, i, 0.85)
        ones.append(m)
    assert build(ones).cards and build(rows).cards
    ones[0]["outcomes"][0]["last_updated"] -= timedelta(hours=13)
    assert build(rows + ones).group_rejections == {"split_unit": 2}
    assert not build(rows + [ones[0]]).cards
    ones[0]["outcomes"][0]["last_updated"] = NOW
    rows[0]["market_metadata"] = {}
    assert build(ones + [rows[0]]).group_rejections == {"unbound_sibling": 1}


def _count_books(source, *, separate, plus):
    entities = deepcopy(ENTITIES)
    for e in entities.values():
        e["sport_key"] = "basketball"
    rows = sample()[:15]
    ones = []
    for i, name in enumerate(NAMES, 1):
        eid = i + 10 if separate else i
        if separate:
            entities[eid] = dict(
                entities[i],
                id=eid,
                source_team_id=eid + 100,
                sport_key="baseball",
                canonical_name=name if i == 1 else f"New {name}",
            )
        one = market(eid * 10 + 3, 1)
        leg(one, i, 0.85)
        ones.append(one)
    for m in rows + ones:
        entity = entities[m["id"] // 10]
        n = 1 if m["id"] % 10 == 3 else m["id"] % 10 + 2
        unit = "win" if n == 1 else "wins"
        quantity = f"{n}+ {unit}" if plus else f"at least {n} {unit}"
        label = (
            f"by March 14, 2032 ({quantity})" if not separate else f"{quantity} by March 14, 2032"
        )
        m.update(
            source=source, group_id=entity["sport_key"], name=f"{entity['canonical_name']} {label}"
        )
        m["outcomes"][0].update(team_id=entity["source_team_id"], name=entity["canonical_name"])
        m["market_metadata"][DISCOVER_LLM_METADATA_KEY]["frame"].update(
            unit=unit, value=n, window_date="2032-03-14", horizon_kind="daily"
        )
    return entities, rows, ones


@pytest.mark.parametrize("source", ["kalshi", "polymarket"])
@pytest.mark.parametrize("plus", [True, False])
@pytest.mark.parametrize("case", ["missing", "stale", "different_day", "namesakes"])
def test_shelf_preserves_linked_identity_and_count_boundaries(monkeypatch, source, plus, case):
    entities, rows, ones = _count_books(source, separate=case == "namesakes", plus=plus)
    omissions = []
    expected = []
    if case == "namesakes":
        expected = [rows, ones]
        rows = rows + ones
    elif case == "stale":
        ones[0]["outcomes"][0]["last_updated"] -= timedelta(hours=13)
        rows = rows + ones
    else:
        extra = ones[0]
        if case == "different_day":
            extra["name"] = extra["name"].replace("14,", "18,")
            expected = [rows]
        omissions = [{k: extra[k] for k in ("source", "status", "group_id", "name")}]
    for order in (rows, rows[::-1]):
        cards = _shelf(monkeypatch, order, entities, omissions)
        assert sorted(sorted(c["market_ids"]) for c in cards) == sorted(
            sorted(str(m["id"]) for m in group) for group in expected
        )
        for card in cards:
            for row in card["rows"]:
                assert all(int(mid) // 10 == row["entity_id"] for mid in row["cell_markets"])
