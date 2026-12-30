"""#16534: a tennis match two venues list the other way round counts both on one page.

One venue writes "Avery Stone v Blake Marsh", the other "Marsh v Stone". We hold
two rows, one keeps the page and the other is labelled its duplicate. A chance is
stored for the player its own row lists first, so the kept page left the reversed
row out, and that venue was on no page. The page now turns such a row round.

The rule these tests guard: a number the wrong way round is worse than a missing
one. A row is turned only when BOTH names are proven crossed; every doubt leaves
it out, as before.

Every player, id and price here is invented.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy.orm import Session

from app.models.models import Event, OddsSnapshot, WinProbSnapshot
from app.routes import event_publications
from app.routes.events import get_event_odds_history
from app.services import finished_event_history as feh
from app.services.anchor_channel import duplicate_tag
from app.utils.blend_preview import PREVIEW_SOURCES
from app.utils.folded_blend_preview import FoldedPreviewBase
from app.utils.proven_duplicates import (
    _OTHER_SIDE_COLUMN,
    TURNABLE_SOURCES,
    canonical_id_from_tags,
    folded_card_numbers_batch,
    folded_probability_sources_batch,
    folded_probability_sources_with_revision,
    folded_probability_state,
    folded_series_event_ids,
    read_orientation_agrees,
    read_sides_reversed,
    turned_series_event_ids,
    turned_series_rows,
    turned_sources,
)
from tests.test_espn_tennis_anchor import _competition
from tests.test_list_page_parity_13479 import (
    NOW,
    _call_list,
    _call_page,
    _event,
    _make_route_db,
    _snap,
)
from tests.test_proven_duplicates_swapped_score_espn_15604 import (
    _HistorySession,
    _Result,
)
from tests.test_series_fold_3810 import _engine, _SyncAsAsync
from tests.test_tennis_doubles_anchor_12450 import (
    ATP,
    KALSHI_ID,
    OTHER_TENNIS,
    POLY_ID,
    _board,
    _both,
    _kalshi_row,
    _poly_row,
    _run,
    _served,
    _unplayed,
)

STONE, MARSH = "Avery Stone", "Blake Marsh"
ATP_KEY = "tennis_atp"


# ═══════════════════════════ the proof ═══════════════════════════


REVERSED = [
    pytest.param((STONE, MARSH), (MARSH, STONE), id="full names"),
    pytest.param((STONE, MARSH), ("Marsh", "Stone"), id="surnames"),
    pytest.param(
        ("Stone", "Marsh"), (MARSH, STONE), id="the kept row is the short one"
    ),
    pytest.param(("Ana Jović", MARSH), ("Marsh", "Jovic"), id="an accent"),
    pytest.param(
        (STONE, "Bo Stone"), ("Bo Stone", STONE), id="one surname, full names"
    ),
]
NOT_PROVEN = [
    pytest.param((STONE, MARSH), (STONE, MARSH), id="the same order"),
    pytest.param((STONE, MARSH), ("Stone", "Marsh"), id="the same order, surnames"),
    pytest.param((STONE, MARSH), ("B. Marsh", STONE), id="only the first name proven"),
    pytest.param((STONE, MARSH), (MARSH, "A. Stone"), id="only the second name proven"),
    pytest.param((STONE, MARSH), ("Cora Finch", STONE), id="another opponent"),
    pytest.param((STONE, "Bo Stone"), ("Stone", "Stone"), id="one surname, twice"),
    pytest.param((STONE, "Bo Stone"), ("Bo Stone", "Stone"), id="one surname, once"),
    pytest.param((STONE, "Bo Stone"), ("Stone", STONE), id="one surname, once, first"),
    pytest.param((STONE, MARSH), ("", STONE), id="a missing name"),
    pytest.param((STONE, MARSH), (None, None), id="no names"),
    pytest.param(
        ("Stone / Finch", "Marsh / Reed"),
        ("Marsh / Reed", "Stone / Finch"),
        id="doubles keep a page of their own",
    ),
]


class TestTheProof:
    @pytest.mark.parametrize(("kept", "other"), REVERSED)
    def test_both_names_crossed_is_proof(self, kept, other):
        assert read_sides_reversed(*kept, *other, sport_key=ATP_KEY)
        assert not read_orientation_agrees(*kept, *other)

    @pytest.mark.parametrize(("kept", "other"), NOT_PROVEN)
    def test_every_doubt_is_no(self, kept, other):
        assert not read_sides_reversed(*kept, *other, sport_key=ATP_KEY)

    @pytest.mark.parametrize(
        "sport_key",
        [None, "", "soccer_epl", "basketball_nba", "table_tennis", "mma_ufc"],
    )
    def test_only_tennis_has_no_home_side(self, sport_key):
        """Elsewhere a reversed row can be another game: the return match."""
        assert not read_sides_reversed(STONE, MARSH, MARSH, STONE, sport_key=sport_key)

    @pytest.mark.parametrize(
        ("ids", "proven"),
        [
            ((1, 2, 2, 1), True),
            ((1, 2, 3, 4), True),  # two records of one player; the names decide
            ((1, 2, None, None), True),
            ((1, 2, 1, 2), False),
            ((1, 2, 1, None), False),
            ((None, 2, None, 2), False),
        ],
    )
    def test_a_player_id_in_the_same_place_speaks_against_it(self, ids, proven):
        kept_home, kept_away, other_home, other_away = ids
        assert proven is read_sides_reversed(
            STONE,
            MARSH,
            MARSH,
            STONE,
            sport_key=ATP_KEY,
            canonical_home_id=kept_home,
            canonical_away_id=kept_away,
            other_home_id=other_home,
            other_away_id=other_away,
        )


# ═══════════════════════════ one reading, turned ═══════════════════════════


class TestOneReading:
    def test_the_chance_is_turned_and_its_dates_stay(self):
        stored = {
            "polymarket": {
                "value": 0.4,
                "observed_value": 0.4,
                "updated_at": "2020-01-06T10:00:00+00:00",
            },
            "betting": 0.35,
            "betting_book_count": 4,
        }
        before = repr(stored)
        assert turned_sources(stored) == {
            "polymarket": {
                "value": 0.6,
                "observed_value": 0.6,
                "updated_at": "2020-01-06T10:00:00+00:00",
            },
            "betting": 0.65,
            "betting_book_count": 4,
        }
        assert repr(stored) == before, "the stored row is never changed"

    @pytest.mark.parametrize(
        "bag",
        [
            None,
            {},
            [],
            {"kalshi": None},
            {"kalshi": {"value": 1.4}},
            {"kalshi": {"value": 0.4, "a_new_field": 0.4}},
            # Filed by slot, not by name: nothing says whose number it is.
            {"espn": {"value": 0.4}, "stat_model": 0.4, "final_result": 1.0},
            {"statpal_plays": [1, 2]},
        ],
    )
    def test_what_cannot_be_turned_is_left_out(self, bag):
        assert turned_sources(bag) is None

    def test_one_bad_reading_does_not_take_the_good_one_with_it(self):
        bag = {
            "kalshi": {"value": "?"},
            "polymarket": {"value": 0.4},
            "statpal_plays": [],
        }
        assert turned_sources(bag) == {"polymarket": {"value": 0.6}}

    def test_every_stored_column_that_names_a_side_is_known(self):
        """A new ``home_*`` column must be added to the pairs, or it reads as missing."""
        for table in (OddsSnapshot.__table__, WinProbSnapshot.__table__):
            sided = {
                c.name for c in table.columns if "home" in c.name or "away" in c.name
            }
            assert sided - {"home_spread"} <= set(_OTHER_SIDE_COLUMN), table.name

    def test_a_chart_point_is_read_from_the_other_side(self):
        at = datetime(2020, 1, 7, tzinfo=UTC)
        book = OddsSnapshot(
            id=1,
            event_id=POLY_ID,
            bookmaker="book",
            captured_at=at,
            home_moneyline=150,
            away_moneyline=-170,
            home_spread=2.5,
            home_spread_odds=-105,
            away_spread_odds=-115,
            over_under=22.5,
            home_win_probability=0.4,
            away_win_probability=0.6,
            projected_home_score=10.0,
            projected_away_score=12.5,
        )
        price = WinProbSnapshot(
            id=2,
            event_id=POLY_ID,
            source="polymarket",
            captured_at=at,
            home_win_probability=0.4,
            away_win_probability=0.6,
            game_state={"market_id": 9, "home_score": 0, "away_score": 1, "home": "x"},
        )
        model = WinProbSnapshot(id=3, event_id=POLY_ID, source="espn", captured_at=at)
        own = WinProbSnapshot(id=4, event_id=KALSHI_ID, source="espn", captured_at=at)

        turned = turned_series_rows([book, price, model, own], {POLY_ID})

        assert len(turned) == 3 and turned[2] is own
        b, p, _ = turned
        assert (b.home_moneyline, b.away_moneyline) == (-170, 150)
        assert (b.home_spread, b.home_spread_odds, b.away_spread_odds) == (
            -2.5,
            -115,
            -105,
        )
        assert (b.home_win_probability, b.away_win_probability) == (0.6, 0.4)
        assert (b.projected_home_score, b.projected_away_score) == (12.5, 10.0)
        assert (b.over_under, b.bookmaker, b.captured_at) == (22.5, "book", at)
        assert (p.home_win_probability, p.away_win_probability) == (0.6, 0.4)
        assert p.game_state == {
            "market_id": 9,
            "away_score": 0,
            "home_score": 1,
            "home": "x",
        }
        assert p.home_something_new is None
        assert (book.home_win_probability, price.home_win_probability) == (0.4, 0.4)
        rows = [book, price]
        assert turned_series_rows(rows, frozenset()) is rows


# ═════════════ from the ESPN pass to the list and the page ═════════════


class TestOneMatchOnePage:
    """Kalshi says 62% for Avery Stone. The other venue says the same thing, 60%,
    whichever way round it writes the match."""

    @pytest.mark.parametrize(
        ("home", "away", "for_home"),
        [
            pytest.param("Stone", "Marsh", 0.60, id="same order"),
            pytest.param("Marsh", "Stone", 0.40, id="opposite order"),
            pytest.param(MARSH, STONE, 0.40, id="opposite order, full names"),
        ],
    )
    async def test_list_and_page_count_both(self, monkeypatch, home, away, for_home):
        kalshi = _kalshi_row(home=STONE, away=MARSH)
        poly = _poly_row(home=home, away=away)
        match = _unplayed("8001", [MARSH, STONE], build=_competition)
        _, tags = await _run(monkeypatch, _board(singles=[match]), _both(kalshi, poly))
        assert tags.written == [(POLY_ID, KALSHI_ID)]

        labels = [duplicate_tag(canonical) for _, canonical in tags.written]
        db = self._db(
            _served(KALSHI_ID, ATP, STONE, MARSH, "kalshi", 0.62, []),
            _served(POLY_ID, OTHER_TENNIS, home, away, "polymarket", for_home, labels),
        )
        cards = (await _call_list(db, sport_key=ATP_KEY))["events"]
        page = await _call_page(db, KALSHI_ID)

        assert [card["id"] for card in cards] == [KALSHI_ID]
        for reading in (cards[0], page):
            assert self._chances(reading) == {"kalshi": 0.62, "polymarket": 0.60}
        assert page["home_team"] == STONE
        assert page["hero_probability"] == pytest.approx(0.61)
        # Both rows are in the revision a reader's page compares.
        assert set(page["blend_fold_revision"] or {}) in (
            {str(KALSHI_ID), str(POLY_ID)},
            set(),
        )

    @pytest.mark.parametrize(("kept_names", "names"), NOT_PROVEN[2:8])
    async def test_a_row_that_is_not_proven_is_left_out_as_before(
        self, kept_names, names
    ):
        (kept_home, kept_away), (home, away) = kept_names, names
        db = self._db(
            _served(KALSHI_ID, ATP, kept_home, kept_away, "kalshi", 0.62, []),
            _served(
                POLY_ID,
                OTHER_TENNIS,
                home,
                away,
                "polymarket",
                0.40,
                [duplicate_tag(KALSHI_ID)],
            ),
        )
        card = (await _call_list(db, sport_key=ATP_KEY))["events"][0]
        page = await _call_page(db, KALSHI_ID)
        for reading in (card, page):
            assert self._chances(reading) == {"kalshi": 0.62}
        assert page["hero_probability"] == pytest.approx(0.62)

    async def test_the_reversed_rows_stored_books_never_reach_the_price_table(self):
        """The table reads stored rows as they stand, so it must not see these."""
        kept = _served(KALSHI_ID, ATP, STONE, MARSH, "kalshi", 0.62, [])
        other = _served(
            POLY_ID,
            OTHER_TENNIS,
            MARSH,
            STONE,
            "betting",
            0.40,
            [duplicate_tag(KALSHI_ID)],
        )
        own = _snap(1, KALSHI_ID, "draftkings", 0.63, 0.37, captured_at=NOW)
        theirs = _snap(2, POLY_ID, "betmgm", 0.40, 0.60, captured_at=NOW)
        db = self._db(kept, other, snapshots=[own, theirs])

        page = await _call_page(db, KALSHI_ID)

        assert [b["bookmaker"] for b in page["bookmaker_odds"]] == ["draftkings"]
        assert self._chances(page)["betting"] == 0.60

    @staticmethod
    def _chances(reading):
        return {
            name: value["value"] if isinstance(value, dict) else value
            for name, value in reading["win_probability_sources"].items()
        }

    @staticmethod
    def _db(*rows, snapshots=()):
        shown = [r for r in rows if canonical_id_from_tags(r.event_tags) is None]
        return _make_route_db(
            sports=[ATP, OTHER_TENNIS],
            page_events=shown,
            other_events=[],
            tagged_twins=[r for r in rows if r not in shown],
            snapshots=list(snapshots),
        )


# ═════════════ every reader of the fold gives one answer ═════════════


def _row(event_id, home, away, sources, *, tags=None, opening=(None, None)):
    return Event(
        id=event_id,
        sport_id=77,  # `_engine` stores it as tennis_atp
        home_team_name=home,
        away_team_name=away,
        commence_time=datetime(2020, 1, 7, tzinfo=UTC),
        status="scheduled",
        event_tags=tags,
        win_probability_sources=sources,
        opening_home_probability=opening[0],
        opening_away_probability=opening[1],
    )


KEPT, OTHER, THIRD = 501, 502, 503


def _stored(other_names, other_chance, *extra, **kw):
    label = [duplicate_tag(KEPT)]
    return _engine(
        _row(KEPT, STONE, MARSH, {"kalshi": {"value": 0.62}}),
        _row(
            OTHER,
            *other_names,
            {"polymarket": {"value": other_chance}},
            tags=label,
            **kw,
        ),
        *extra,
    )


def _ask(engine, read):
    with Session(engine) as session:
        event = session.get(Event, KEPT)
        assert event.sport.key == ATP_KEY  # loaded, as every page and list loads it
        return asyncio.run(read(_SyncAsAsync(session), event))


class TestEveryReaderAgrees:
    def test_page_list_and_card(self):
        engine = _stored(("Marsh", "Stone"), 0.40, opening=(0.45, 0.55))
        want = {"kalshi": {"value": 0.62}, "polymarket": {"value": 0.60}}

        page, _rev = _ask(engine, folded_probability_sources_with_revision)
        rail = _ask(engine, lambda db, e: folded_probability_sources_batch(db, [e]))[
            KEPT
        ]
        card = _ask(engine, lambda db, e: folded_card_numbers_batch(db, [e]))[KEPT]

        assert page == rail == card.win_probability_sources == want
        assert [float(x) for x in card.opening] == [0.55, 0.45]
        assert card.absorbed_ids == (), "its stored history stands the other way round"

    def test_the_kept_rows_own_reading_always_wins(self):
        engine = _engine(
            _row(KEPT, STONE, MARSH, {"kalshi": {"value": 0.62}}, opening=(0.7, 0.3)),
            _row(
                OTHER,
                MARSH,
                STONE,
                {"kalshi": {"value": 0.10}},
                tags=[duplicate_tag(KEPT)],
                opening=(0.9, 0.1),
            ),
        )
        card = _ask(engine, lambda db, e: folded_card_numbers_batch(db, [e]))[KEPT]
        assert card.win_probability_sources == {"kalshi": {"value": 0.62}}
        assert [float(x) for x in card.opening] == [0.7, 0.3]

    def test_a_third_row_in_the_same_order_still_joins_beside_it(self):
        third = _row(
            THIRD, "Stone", "Marsh", {"betting": 0.64}, tags=[duplicate_tag(KEPT)]
        )
        engine = _stored((MARSH, STONE), 0.40, third)
        card = _ask(engine, lambda db, e: folded_card_numbers_batch(db, [e]))[KEPT]
        assert card.win_probability_sources["betting"] == 0.64
        assert card.win_probability_sources["polymarket"] == {"value": 0.60}
        assert card.absorbed_ids == (THIRD,)
        assert _ask(engine, lambda db, e: folded_series_event_ids(db, e.id)) == [
            KEPT,
            THIRD,
        ]
        assert _ask(engine, turned_series_event_ids) == {OTHER}

    @pytest.mark.parametrize("names", [("Stone", "Marsh"), ("B. Marsh", STONE)])
    def test_only_a_proven_row_is_ever_offered_for_turning(self, names):
        assert _ask(_stored(names, 0.40), turned_series_event_ids) == frozenset()

    def test_without_a_known_league_nothing_is_turned(self):
        event = SimpleNamespace(
            id=KEPT,
            home_team_name=STONE,
            away_team_name=MARSH,
            win_probability_sources={"kalshi": {"value": 0.62}},
        )
        with Session(_stored((MARSH, STONE), 0.40)) as session:
            db = _SyncAsAsync(session)
            assert asyncio.run(folded_probability_sources_batch(db, [event]))[KEPT] == {
                "kalshi": {"value": 0.62}
            }
            assert asyncio.run(turned_series_event_ids(None, event)) == frozenset()


# ═════════════ a pushed price can never be laid on the wrong player ═════════════


class TestTheLivePreview:
    """A live preview writes its owner's pushed price onto the page as it comes."""

    def _owners(self, names):
        engine = _stored(names, 0.40)

        async def read(db, event):
            return await folded_probability_state(db, event)

        _sources, owners, _revision = _ask(engine, read)
        return owners

    def test_a_reversed_row_is_never_an_owner(self):
        assert self._owners(("Stone", "Marsh")) == {"kalshi": KEPT, "polymarket": OTHER}
        owners = self._owners(("Marsh", "Stone"))
        assert owners["kalshi"] == KEPT
        assert owners["polymarket"] not in (KEPT, OTHER)

    @pytest.mark.parametrize(
        ("names", "taken"), [(("Stone", "Marsh"), True), (("Marsh", "Stone"), False)]
    )
    def test_its_pushed_price_is_refused(self, names, taken):
        assert "polymarket" in PREVIEW_SOURCES
        base = FoldedPreviewBase(
            event_id=KEPT,
            sources={"kalshi": {"value": 0.62}, "polymarket": {"value": 0.60}},
            owners=self._owners(names),
            revision={str(KEPT): 1, str(OTHER): 1},
            context={"status": "live"},
            sport=ATP_KEY,
        )
        at = datetime.now(UTC).isoformat()
        entry = {
            "value": 0.39,
            "observed_value": 0.39,
            "updated_at": at,
            "observed_basis": {"kind": "book", "observed_at": at, "basis": "book"},
        }
        frame = {
            "event_id": OTHER,
            "source": "polymarket",
            "source_value": 0.39,
            "status": "live",
            "preview": {
                "kind": "blend",
                "epoch": 1,
                "seq": 1,
                "base_rev": 1,
                "ttl_ms": 1000,
                "pending": {"polymarket": 0.39},
                "pending_entries": {"polymarket": entry},
                "pending_entries_version": 1,
            },
        }
        owned = all(
            base.owners.get(name) == OTHER for name in frame["preview"]["pending"]
        )
        assert owned is taken
        if not taken:
            got = base.pending_entries(frame, members=[KEPT, OTHER], floors={})
            assert got is None


# ═══════════════════════════ the chart ═══════════════════════════


START = datetime(2020, 1, 7, 1, 0, tzinfo=UTC)


class _ChartSession(_HistorySession):
    """The #15604 rig, with sportsbook rows as well. It hands back only the rows a
    statement asked for, so a row the chart never asks for is never drawn here."""

    def __init__(self, *, odds=(), **kw):
        super().__init__(**kw)
        self.odds = list(odds)

    async def execute(self, stmt):
        sql = str(stmt)
        stored = {"odds_snapshots": self.odds, "win_prob_snapshots": self.wp_snapshots}
        for table, rows in stored.items():
            if f"FROM {table}" in sql:
                asked = self._asked(stmt)
                rows = [r for r in rows if r.event_id in asked]
                if table == "odds_snapshots":  # read in two halves; answer once
                    self.odds = [r for r in self.odds if r not in rows]
                return _Result(rows)
        return await super().execute(stmt)

    @staticmethod
    def _asked(stmt):
        ids = set()
        for key, value in stmt.compile().params.items():
            if key.startswith("event_id"):
                ids |= set(value) if isinstance(value, (list, tuple, set)) else {value}
        return ids


def _match(other_names, *, settled=True, sport_key=ATP_KEY, kept_names=(STONE, MARSH)):
    sport = SimpleNamespace(id=1, key=sport_key, group="Tennis", title="ATP")
    kept = SimpleNamespace(
        id=KEPT,
        sport_id=1,
        sport=sport,
        external_id=None,
        home_team=kept_names[0],
        away_team=kept_names[1],
        home_team_name=kept_names[0],
        away_team_name=kept_names[1],
        home_team_id=None,
        away_team_id=None,
        commence_time=START,
        completed_at=START + timedelta(hours=2) if settled else None,
        status="completed" if settled else "scheduled",
        home_score=2 if settled else None,
        away_score=0 if settled else None,
        opening_home_probability=None,
        opening_away_probability=None,
        opening_draw_probability=None,
        box_score_data=None,
        win_probability_sources={"kalshi": {"value": 0.62}},
    )
    other = SimpleNamespace(
        id=OTHER,
        sport_id=1,
        home_team_name=other_names[0],
        away_team_name=other_names[1],
        home_team_id=None,
        away_team_id=None,
        home_score=None,
        away_score=None,
        event_tags=[duplicate_tag(KEPT)],
        win_probability_sources={"polymarket": {"value": 0.40}},
    )
    return kept, other, sport


def _points(event_id, source, chances):
    return [
        SimpleNamespace(
            event_id=event_id,
            source=source,
            captured_at=START + timedelta(minutes=5 * i),
            home_win_probability=p,
            away_win_probability=round(1 - p, 4),
            draw_probability=None,
            game_state={"market_id": 9},
        )
        for i, p in enumerate(chances)
    ]


def _books(event_id, book, chances):
    return [
        OddsSnapshot(
            id=event_id * 10 + i,
            event_id=event_id,
            bookmaker=book,
            captured_at=START + timedelta(minutes=5 * i),
            home_win_probability=p,
            away_win_probability=round(1 - p, 4),
            home_moneyline=None,
            away_moneyline=None,
        )
        for i, p in enumerate(chances)
    ]


async def _chart(other_names, *, flipped, session_cls=_ChartSession, **kw):
    kept, other, sport = _match(other_names, **kw)
    venue, book = (
        ([0.40, 0.30], [0.42, 0.32]) if flipped else ([0.60, 0.70], [0.58, 0.68])
    )
    session = session_cls(
        event=kept,
        twin=other,
        sport=sport,
        score_snapshots=[],
        wp_snapshots=_points(KEPT, "kalshi", [0.62, 0.72])
        + _points(OTHER, "polymarket", venue)
        + _points(OTHER, "espn", [0.11, 0.12]),
        odds=_books(OTHER, "betmgm", book),
    )
    return await get_event_odds_history(
        event_id=KEPT, hours=24 * 365 * 40, response=MagicMock(headers={}), db=session
    )


def _line(payload, source):
    return [p["home_probability"] for p in payload["win_prob_history"].get(source, [])]


class TestTheChart:
    @pytest.mark.parametrize("settled", [True, False], ids=["finished", "open"])
    async def test_the_reversed_line_is_the_line_of_the_same_order(self, settled):
        """The strongest form: the whole chart is equal, point for point, whichever
        way round the second venue wrote the match."""
        turned = await _chart(("Marsh", "Stone"), flipped=True, settled=settled)
        straight = await _chart(("Stone", "Marsh"), flipped=False, settled=settled)

        for payload in (turned, straight):
            assert _line(payload, "kalshi")[:2] == [0.62, 0.72]
            assert _line(payload, "polymarket")[:2] == [0.60, 0.70]
            books = payload["bookmaker_history"]["betmgm"]
            assert [p["home_probability"] for p in books] == [0.58, 0.68]
            assert [p["away_probability"] for p in books] == [0.42, 0.32]
        assert "espn" not in turned["win_prob_history"]
        assert turned["history"] == straight["history"]
        assert (
            turned["win_prob_history"]["polymarket"]
            == straight["win_prob_history"]["polymarket"]
        )
        # (the same-order row may draw its ESPN line; a reversed one never does)
        assert [p["timestamp"] for p in turned["aggregate_line"]] == [
            p["timestamp"] for p in straight["aggregate_line"]
        ]

    async def test_a_finished_match_ends_on_its_winner_in_every_line(self):
        """Avery Stone won 2-0. The other row's own first player lost."""
        payload = await _chart((MARSH, STONE), flipped=True)
        for source in ("kalshi", "polymarket"):
            assert _line(payload, source)[-1] == 1.0, source
        assert payload["aggregate_line"][-1]["home_probability"] > 0.7

    @pytest.mark.parametrize(
        ("kept_names", "names", "sport_key"),
        [
            pytest.param(
                (STONE, MARSH), ("B. Marsh", STONE), ATP_KEY, id="one name proven"
            ),
            pytest.param(
                (STONE, "Bo Stone"), ("Stone", "Stone"), ATP_KEY, id="one surname"
            ),
            pytest.param(
                (STONE, MARSH), (MARSH, STONE), "soccer_epl", id="another sport"
            ),
        ],
    )
    async def test_a_row_that_is_not_proven_draws_nothing(
        self, kept_names, names, sport_key
    ):
        payload = await _chart(
            names, flipped=True, kept_names=kept_names, sport_key=sport_key
        )
        assert set(payload["win_prob_history"]) == {"kalshi"}
        assert payload["bookmaker_history"] == {}

    async def test_a_reversed_score_line_is_never_drawn(self):
        kept, other, sport = _match((MARSH, STONE))
        session = _ChartSession(
            event=kept,
            twin=other,
            sport=sport,
            wp_snapshots=_points(OTHER, "polymarket", [0.40]),
            score_snapshots=[
                SimpleNamespace(
                    event_id=OTHER, captured_at=START, home_score=0, away_score=2
                )
            ],
        )
        payload = await get_event_odds_history(
            event_id=KEPT, hours=24, response=MagicMock(headers={}), db=session
        )
        assert payload["score_history"] == []
        assert _line(payload, "polymarket")[0] == 0.60


STORED_TABLES = {"win_prob_snapshots": 4}


class TestTheStoredChart:
    """A finished match's chart is kept. One stored before this change holds one
    venue; it must be built again, by the page and by the job that fills the store."""

    def _install(self, monkeypatch, stored):
        written = []

        async def write(_db, _eid, *, payload, fingerprint, **_kw):
            written.append((payload, fingerprint))
            return {"status": "ok"}

        monkeypatch.setattr(feh, "durable_enabled", lambda: True)
        monkeypatch.setattr(feh, "session_supports_durable", lambda _db: True)
        monkeypatch.setattr(
            feh,
            "compute_small_tables_fingerprint",
            AsyncMock(return_value=STORED_TABLES),
        )
        monkeypatch.setattr(
            feh,
            "read_finished_event_history_with_status",
            AsyncMock(return_value=stored),
        )
        monkeypatch.setattr(feh, "write_finished_event_history", write)
        return written

    async def test_an_old_one_venue_chart_is_built_again(self, monkeypatch):
        kept, _other, _sport = _match((MARSH, STONE))
        old = {
            "fingerprint": feh.build_fingerprint(kept, [], [KEPT], STORED_TABLES),
            "payload": {"event_id": KEPT, "win_prob_history": {"kalshi": []}},
        }
        written = self._install(monkeypatch, ("hit", old))

        payload = await _chart((MARSH, STONE), flipped=True)

        assert _line(payload, "polymarket")[:2] == [0.60, 0.70]
        ((stored, key),) = written
        assert _line(stored, "polymarket")[:2] == [0.60, 0.70]
        assert key != old["fingerprint"]

        # And what was just written is served from the store the next time.
        marked = {"fingerprint": key, "payload": {**stored, "from_the_store": True}}
        self._install(monkeypatch, ("hit", marked))
        assert (await _chart((MARSH, STONE), flipped=True)).get(
            "from_the_store"
        ) is True

    async def test_the_job_and_the_page_write_the_same_key(self, monkeypatch):
        """Two keys would have the page and the job rebuild it in turn for ever."""
        written = self._install(monkeypatch, ("miss", None))
        await _chart((MARSH, STONE), flipped=True)
        kept, other, sport = _match((MARSH, STONE))

        class _Factory(_ChartSession):
            async def __aenter__(self):
                return self

            async def __aexit__(self, *_exc):
                return False

        def session():
            return _Factory(
                event=kept,
                twin=other,
                sport=sport,
                score_snapshots=[],
                wp_snapshots=_points(OTHER, "polymarket", [0.40]),
            )

        stats = await feh.materialize_finished_event_charts_async(
            session, event_ids=[KEPT]
        )

        assert stats["errors"] == 0, stats
        assert len(written) == 2, stats
        assert written[0][1] == written[1][1]
        assert written[1][1]["swapped_score_twins"] == [OTHER]


# ═══════════════════════════ two smaller readers ═══════════════════════════


class TestTheOthers:
    @pytest.mark.parametrize(
        ("names", "joined"), [((MARSH, STONE), True), (("B. Marsh", STONE), False)]
    )
    async def test_the_kept_rows_own_checkpoints_are_not_a_joined_pages_chart(
        self, monkeypatch, names, joined
    ):
        """`/publications` holds one row's numbers, so a page that counts two rows
        answers as it does for every other joined page."""
        kept, other, sport = _match(names)
        session = _ChartSession(
            event=kept, twin=other, sport=sport, wp_snapshots=[], score_snapshots=[]
        )
        seen = {}

        def body(event_id, rows, *, folded):
            seen["folded"] = folded
            return {"event_id": event_id, "truncated": False, "vertices": []}

        monkeypatch.setattr(event_publications, "publications_body", body)
        await event_publications._build_publications_payload(
            session, KEPT, use_incremental=False
        )
        assert seen == {"folded": joined}

    @pytest.mark.parametrize(
        ("home", "away", "chance", "ids"),
        [("Stone", "Marsh", 0.60, (POLY_ID,)), ("Marsh", "Stone", 0.40, ())],
    )
    async def test_a_price_card_never_reads_a_reversed_rows_stored_prices(
        self, home, away, chance, ids
    ):
        """The card takes its rows from the revision, which names this one too."""
        from app.utils.unified_game_read import load_unified_game_reads

        kept = _event(
            KALSHI_ID,
            sport=ATP,
            home=STONE,
            away=MARSH,
            sources={"kalshi": {"value": 0.62, "updated_at": NOW.isoformat()}},
        )
        other = _event(
            POLY_ID,
            sport=OTHER_TENNIS,
            home=home,
            away=away,
            sources={"polymarket": {"value": chance, "updated_at": NOW.isoformat()}},
            tags=[duplicate_tag(KALSHI_ID)],
        )
        kept.home_team_id = kept.away_team_id = None
        db = _make_route_db(
            sports=[ATP, OTHER_TENNIS],
            page_events=[kept],
            other_events=[],
            tagged_twins=[other],
            snapshots=[],
        )

        async def vector(fold_db, event, absorbed=()):
            sources, _ = await folded_probability_sources_with_revision(
                fold_db, event, absorbed
            )
            return sources, {str(KALSHI_ID): 1, str(POLY_ID): 1}

        read = (
            await load_unified_game_reads(
                db,
                [kept],
                collapse_in_page=False,
                include_odds=True,
                include_fold_revision=True,
                fold_revision_fn=vector,
            )
        ).by_id[KALSHI_ID]

        assert read.folded_sources["polymarket"]["value"] == 0.60
        assert tuple(read.absorbed_ids) == ids
        assert set(read.blend_fold_revision) == {str(KALSHI_ID), str(POLY_ID)}

    def test_the_three_venues_and_no_other(self):
        assert TURNABLE_SOURCES == {"betting", "kalshi", "polymarket"}
