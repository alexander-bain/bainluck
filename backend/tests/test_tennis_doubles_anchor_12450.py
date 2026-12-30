"""#12450: a doubles match both venues list is one page, joined by ESPN's id.

Kalshi writes a team with full names on the tour's own key, Polymarket writes it
with surnames on ``tennis_other``. The five-minute ESPN pass read singles draws
only, so nothing ever joined the two rows. It now reads the doubles draws too:
one row takes ESPN's competition id and the other takes the reversible duplicate
label. Nothing is absorbed or deleted, and names alone never join anything
(ruling 048).

Every player, tournament and id here is invented.
"""

from __future__ import annotations

import copy

import pytest

from app.models import Sport
from app.services.anchor_channel import duplicate_tag
from app.services.espn_tennis import (
    DOUBLES_SLUGS,
    SINGLES_SLUGS,
    TBD_SHORT_DETAIL,
    competition_sides,
    scoreboard_competitions,
)
from app.utils.espn_tennis_anchor import (
    CONTEST_SETTLED_GHOST,
    authority_games_line,
    bucketless_competitions,
    pairing_anchors,
    pairing_matches,
    same_kind_competitions,
    side_agrees,
)
from app.utils.proven_duplicates import canonical_id_from_tags, folded_series_event_ids
from tests.test_espn_tennis_anchor import (
    _at,
    _competition,
    _Event,
    _lost,
    _payload,
    _won,
)
from tests.test_list_page_parity_13479 import (
    NOW,
    _call_list,
    _call_page,
    _event,
    _make_route_db,
)
from tests.test_tennis_tour_week_anchor_2774 import _install_generic, _TagRecorder

KEYS = ["tennis_atp", "tennis_atp_us_open", "tennis_other", "tennis_wta"]
TOUR_WEEK = "Harbour City International"

BAKER_DUNN = "Alan Baker / Carl Dunn"
ELLIS_FROST = "Evan Ellis / Finn Frost"
KALSHI_ID, POLY_ID = 501, 502

ATP = Sport(id=61, key="tennis_atp", name="ATP")
OTHER_TENNIS = Sport(id=62, key="tennis_other", name="Tennis")


def _doubles(comp_id, teams, **kwargs):
    """A doubles competition as ESPN publishes one: no ``athlete``, a roster."""
    competition = _competition(comp_id, teams, **kwargs)
    for index, competitor in enumerate(competition["competitors"], start=1):
        team = competitor.pop("athlete")["displayName"]
        competitor.update(
            id=f"{index}1-{index}2", type="team", roster={"displayName": team}
        )
    return competition


def _unplayed(comp_id, teams, build=_doubles):
    return build(
        comp_id, teams, date="2020-01-07T05:00Z", short_detail=TBD_SHORT_DETAIL
    )


def _board(*doubles, singles=(), event_name=TOUR_WEEK):
    return [
        _payload(list(singles), slug="mens-singles", event_name=event_name),
        _payload(list(doubles), slug="mens-doubles", event_name=event_name),
    ]


def _kalshi_row(home=BAKER_DUNN, away=ELLIS_FROST, **kwargs):
    return _Event(
        KALSHI_ID,
        home,
        away,
        kwargs.pop("status", "scheduled"),
        _at("2020-01-06T05:00Z"),
        commence_time_source="kalshi",
        **kwargs,
    )


def _poly_row(home="Baker/Dunn", away="Ellis/Frost", **kwargs):
    return _Event(
        POLY_ID,
        home,
        away,
        kwargs.pop("status", "scheduled"),
        _at("2020-01-07T01:00Z"),
        commence_time_source="polymarket_venue",
        **kwargs,
    )


def _served(event_id, sport, home, away, venue, chance, tags):
    """One stored row as the list and the page read it."""
    row = _event(
        event_id,
        sport=sport,
        home=home,
        away=away,
        sources={venue: {"value": chance, "updated_at": NOW.isoformat()}},
        tags=tags,
    )
    # Doubles teams have no team record.
    row.home_team_id = row.away_team_id = None
    return row


async def _run(monkeypatch, board, rows, *, tournament_events=None, tags=None):
    from app.tasks.espn_sync import _sync_tennis_from_espn

    tags = (tags or _TagRecorder()).install(monkeypatch)
    _install_generic(
        monkeypatch,
        payloads=board,
        sport_keys=KEYS,
        generic=rows,
        tournament_events=tournament_events,
    )
    return await _sync_tennis_from_espn(), tags


def _both(kalshi, poly):
    return [(kalshi, "tennis_atp"), (poly, "tennis_other")]


# ═══════════════════════════ the ship ═══════════════════════════


class TestOneMatchOnePage:
    async def test_full_names_and_surnames_meet_on_espns_id(self, monkeypatch):
        kalshi, poly = _kalshi_row(), _poly_row()

        stats, tags = await _run(
            monkeypatch,
            _board(_unplayed("9001", [ELLIS_FROST, BAKER_DUNN])),
            _both(kalshi, poly),
        )

        assert kalshi.espn_id == "9001"
        assert poly.espn_id is None, "the id goes on ONE row (merge-duplicate-events)"
        assert tags.written == [(POLY_ID, KALSHI_ID)]
        assert tags.backed_up == [(POLY_ID, KALSHI_ID)]
        assert stats["generic_contests_resolved"] == 1
        # Kalshi's start is only a day; the kept page wears the venue's hour.
        assert kalshi.commence_time == _at("2020-01-07T01:00Z")

    async def test_a_second_pass_writes_nothing(self, monkeypatch):
        kalshi, poly = _kalshi_row(), _poly_row()
        board = _board(_unplayed("9001", [BAKER_DUNN, ELLIS_FROST]))
        _, tags = await _run(monkeypatch, board, _both(kalshi, poly))
        poly.event_tags = [f"provenance:duplicate-of:{KALSHI_ID}"]
        before = copy.deepcopy((vars(kalshi), vars(poly)))

        stats, tags = await _run(monkeypatch, board, _both(kalshi, poly), tags=tags)

        assert (vars(kalshi), vars(poly)) == before
        assert tags.written == [(POLY_ID, KALSHI_ID)], "no label is written twice"
        assert (stats["anchored"], stats["already_anchored"]) == (0, 1)
        assert stats["ghost_tags_planned"] == 0
        assert stats["row_errors"] == 0

    async def test_a_tournament_with_its_own_singles_bucket_joins_doubles_too(
        self, monkeypatch
    ):
        """The Odds API's tournament buckets hold singles, so in a US Open week
        both venues' doubles rows are still on the generic keys."""
        kalshi, poly = _kalshi_row(), _poly_row()

        _, tags = await _run(
            monkeypatch,
            _board(_unplayed("9001", [BAKER_DUNN, ELLIS_FROST]), event_name="US Open"),
            _both(kalshi, poly),
            tournament_events=[],
        )

        assert kalshi.espn_id == "9001"
        assert tags.written == [(POLY_ID, KALSHI_ID)]

    async def test_a_doubles_final_writes_its_sets_to_the_right_side(self, monkeypatch):
        """ESPN lists the winners first and our row lists them second."""
        kalshi = _kalshi_row(home=ELLIS_FROST, away=BAKER_DUNN, status="live")
        final = _doubles(
            "9001",
            [BAKER_DUNN, ELLIS_FROST],
            state="post",
            date="2020-01-07T01:00Z",
            status_name="STATUS_FINAL",
            linescores=[_won(6, 7), _lost(3, 6)],
            winners=[True, False],
        )

        await _run(monkeypatch, _board(final), [(kalshi, "tennis_atp")])

        assert kalshi.espn_id == "9001"
        assert (kalshi.home_score, kalshi.away_score) == (0, 2)
        assert kalshi.status == "completed"
        assert kalshi.box_score_data["tennis"]["sets"] == [[3, 6], [6, 7]]
        assert kalshi.box_score_data["tennis"]["away_games"] == 13


# ═══════════════════════════ what must stay apart ═══════════════════════════


class TestWhatStaysApart:
    @pytest.mark.parametrize("opponents", ["Gale/Hart", "Ellis/Hart", "Frost/Gale"])
    async def test_the_same_team_against_other_opponents(self, monkeypatch, opponents):
        """Also when the other team shares one player with ESPN's."""
        kalshi, poly = _kalshi_row(), _poly_row(away=opponents)

        _, tags = await _run(
            monkeypatch,
            _board(_unplayed("9001", [BAKER_DUNN, ELLIS_FROST])),
            _both(kalshi, poly),
        )

        assert kalshi.espn_id == "9001"
        assert poly.espn_id is None
        assert tags.written == []

    async def test_a_doubles_row_never_takes_a_singles_match(self, monkeypatch):
        """``Alan Baker / Carl Dunn`` holds every word of ``Alan Baker``, so the
        old read gave this row the singles match of the first two players."""
        kalshi, poly = _kalshi_row(), _poly_row()
        singles = _unplayed("8001", ["Alan Baker", "Evan Ellis"], build=_competition)

        _, tags = await _run(
            monkeypatch, _board(singles=[singles]), _both(kalshi, poly)
        )

        assert kalshi.espn_id is None and poly.espn_id is None
        assert tags.written == []

    async def test_singles_and_doubles_of_the_same_people_each_keep_their_own(
        self, monkeypatch
    ):
        kalshi = _kalshi_row()
        singles_row = _Event(
            503, "Alan Baker", "Evan Ellis", "scheduled", _at("2020-01-07T01:00Z")
        )
        board = _board(
            _unplayed("9001", [BAKER_DUNN, ELLIS_FROST]),
            singles=[
                _unplayed("8001", ["Alan Baker", "Evan Ellis"], build=_competition)
            ],
        )

        _, tags = await _run(
            monkeypatch, board, [(kalshi, "tennis_atp"), (singles_row, "tennis_atp")]
        )

        assert (kalshi.espn_id, singles_row.espn_id) == ("9001", "8001")
        assert tags.written == []

    async def test_a_row_with_only_one_team_joins_nothing(self, monkeypatch):
        half = _poly_row(home="Baker/Dunn", away="Evan Ellis")
        board = _board(
            _unplayed("9001", [BAKER_DUNN, ELLIS_FROST]),
            singles=[
                _unplayed("8001", ["Alan Baker", "Evan Ellis"], build=_competition)
            ],
        )

        await _run(monkeypatch, board, [(half, "tennis_other")])

        assert half.espn_id is None

    async def test_a_labelled_row_with_a_score_is_refused(self, monkeypatch):
        kalshi, poly = _kalshi_row(), _poly_row(home_score=2, away_score=1)

        stats, tags = await _run(
            monkeypatch,
            _board(_unplayed("9001", [BAKER_DUNN, ELLIS_FROST])),
            _both(kalshi, poly),
        )

        assert stats["generic_contests_refused"] == {CONTEST_SETTLED_GHOST: 1}
        assert kalshi.espn_id is None and poly.espn_id is None
        assert tags.written == []

    async def test_two_matches_of_the_same_teams_are_ambiguous(self, monkeypatch):
        """A men's and a mixed draw, or two events in one week: never guess."""
        kalshi = _kalshi_row()
        board = _board(
            _unplayed("9001", [BAKER_DUNN, ELLIS_FROST]),
            _unplayed("9002", [ELLIS_FROST, BAKER_DUNN]),
        )

        stats, _ = await _run(monkeypatch, board, [(kalshi, "tennis_atp")])

        assert kalshi.espn_id is None
        assert stats["refused"] == {"ambiguous": 1}


# ═════════════════ what a reader is served after the pass ═════════════════


#: The pages a reader should find, and the chance each gives Baker/Dunn. Kalshi
#: says 58% and Polymarket 62%, whichever way round Polymarket lists the match.
TOGETHER = {KALSHI_ID: 0.60}
APART = {KALSHI_ID: 0.58, POLY_ID: 0.62}


class TestNoVenueDropsOffTheSite:
    @pytest.mark.parametrize(
        ("home", "away", "for_home", "pages"),
        [
            pytest.param("Baker/Dunn", "Ellis/Frost", 0.62, TOGETHER, id="same order"),
            pytest.param("Dunn/Baker", "Frost/Ellis", 0.62, TOGETHER, id="partners"),
            pytest.param("Ellis/Frost", "Baker/Dunn", 0.38, APART, id="teams"),
            pytest.param("Frost/Ellis", "Dunn/Baker", 0.38, APART, id="both"),
            # ESPN can read this spelling and the page cannot.
            pytest.param(
                "Baker A/Dunn C", "Ellis E/Frost F", 0.62, APART, id="initials"
            ),
        ],
    )
    async def test_list_and_page_after_the_pass(
        self, monkeypatch, home, away, for_home, pages
    ):
        """A row whose chance the kept page could not show, because it lists the two
        teams the other way round, keeps a page of its own."""
        kalshi, poly = _kalshi_row(), _poly_row(home=home, away=away)
        stats, tags = await _run(
            monkeypatch,
            _board(_unplayed("9001", [ELLIS_FROST, BAKER_DUNN])),
            _both(kalshi, poly),
        )
        assert kalshi.espn_id == "9001"
        assert tags.written == ([] if POLY_ID in pages else [(POLY_ID, KALSHI_ID)])
        assert stats["doubles_rows_kept_apart"] == len(pages) - 1

        labels = [duplicate_tag(canonical) for _, canonical in tags.written]
        rows = [
            _served(KALSHI_ID, ATP, BAKER_DUNN, ELLIS_FROST, "kalshi", 0.58, []),
            _served(POLY_ID, OTHER_TENNIS, home, away, "polymarket", for_home, labels),
        ]
        shown = [r for r in rows if canonical_id_from_tags(r.event_tags) is None]
        db = _make_route_db(
            sports=[ATP, OTHER_TENNIS],
            page_events=shown,
            other_events=[],
            tagged_twins=[r for r in rows if r not in shown],
        )
        cards = (await _call_list(db, sport_key="tennis_atp"))["events"]
        served = [await _call_page(db, card["id"]) for card in cards]

        # Each venue is in one place, on the list and on the page behind it.
        for reading in (cards, served):
            venues = [v for r in reading for v in r["win_probability_sources"]]
            assert sorted(venues) == ["kalshi", "polymarket"]
        for_baker = {
            page["id"]: (
                page["hero_probability"]
                if "Baker" in page["home_team"]
                else 1 - page["hero_probability"]
            )
            for page in served
        }
        assert for_baker == pytest.approx(pages)
        assert await folded_series_event_ids(db, KALSHI_ID) == (
            [KALSHI_ID] if POLY_ID in pages else [KALSHI_ID, POLY_ID]
        )

    async def test_the_rows_stay_apart_on_every_later_pass(self, monkeypatch):
        kalshi = _kalshi_row()
        poly = _poly_row(home="Frost/Ellis", away="Dunn/Baker")
        board = _board(_unplayed("9001", [BAKER_DUNN, ELLIS_FROST]))
        await _run(monkeypatch, board, _both(kalshi, poly))

        stats, tags = await _run(monkeypatch, board, _both(kalshi, poly))

        assert (stats["already_anchored"], stats["doubles_rows_kept_apart"]) == (1, 1)
        assert tags.written == [] and poly.espn_id is None
        assert poly.commence_time == _at("2020-01-07T01:00Z")

    async def test_a_row_in_the_same_order_still_folds_beside_a_reversed_one(
        self, monkeypatch
    ):
        kalshi, poly = _kalshi_row(), _poly_row()
        reversed_row = _poly_row(home="Ellis/Frost", away="Baker/Dunn")
        reversed_row.id = 503

        stats, tags = await _run(
            monkeypatch,
            _board(_unplayed("9001", [BAKER_DUNN, ELLIS_FROST])),
            [*_both(kalshi, poly), (reversed_row, "tennis_other")],
        )

        assert tags.written == [(POLY_ID, KALSHI_ID)]
        assert stats["doubles_rows_kept_apart"] == 1

    async def test_a_reversed_singles_row_is_labelled_as_before(self, monkeypatch):
        kalshi = _kalshi_row(home="Alan Baker", away="Evan Ellis")
        poly = _poly_row(home="Ellis", away="Baker")
        singles = _unplayed("8001", ["Alan Baker", "Evan Ellis"], build=_competition)

        stats, tags = await _run(
            monkeypatch, _board(singles=[singles]), _both(kalshi, poly)
        )

        assert tags.written == [(POLY_ID, KALSHI_ID)]
        assert stats["doubles_rows_kept_apart"] == 0


# ═══════════════════════════ the rules, one by one ═══════════════════════════


class TestTheTeamNameRule:
    @pytest.mark.parametrize(
        ("ours", "theirs", "same"),
        [
            ("Baker/Dunn", BAKER_DUNN, True),
            ("Dunn / Baker", BAKER_DUNN, True),
            ("Baker A/Dunn C", BAKER_DUNN, True),
            # A two-letter surname given alone still counts.
            ("Wu/Dunn", "Li Wu / Carl Dunn", True),
            ("Baker/Hart", BAKER_DUNN, False),
            # One player's two names are not two players.
            ("Martin/Thomas", "Thomas Martin / Andre Green", False),
            # A team is never one of its own players.
            (BAKER_DUNN, "Alan Baker", False),
            ("Alan Baker", "Baker/Dunn", False),
            # An unreadable half agrees with nobody.
            ("Baker/", BAKER_DUNN, False),
            ("Baker/-", BAKER_DUNN, False),
            ("Baker/Dunn/Hart", BAKER_DUNN, False),
            # Singles names keep the old rule.
            ("Baker", "Alan Baker", True),
            ("Alan Baker", "Evan Ellis", False),
        ],
    )
    def test_side_agrees(self, ours, theirs, same):
        assert side_agrees(ours, theirs) is same
        assert side_agrees(theirs, ours) is same

    def test_both_teams_must_agree_outright(self):
        ours = ["Baker/Dunn", "Ellis/Frost"]
        assert pairing_matches(ours, [ELLIS_FROST, BAKER_DUNN])
        assert not pairing_anchors(ours, [BAKER_DUNN, "Evan Ellis / Hal Hart"])
        # The singles rule for a respelled first name is unchanged.
        assert pairing_anchors(
            ["Caty Moore", "Fay Reed"], ["Catherine Moore", "Fay Reed"]
        )


class TestTheBoardRead:
    def _competitions(self, event_name=TOUR_WEEK):
        return scoreboard_competitions(
            _board(
                _unplayed("9001", [BAKER_DUNN, ELLIS_FROST]),
                singles=[
                    _unplayed("8001", ["Alan Baker", "Evan Ellis"], build=_competition)
                ],
                event_name=event_name,
            ),
            slugs=SINGLES_SLUGS + DOUBLES_SLUGS,
        )

    def test_a_pair_has_a_name_on_its_side(self):
        sides = competition_sides(_unplayed("9001", [BAKER_DUNN, ELLIS_FROST]))
        assert [side["name"] for side in sides] == [BAKER_DUNN, ELLIS_FROST]

    @pytest.mark.parametrize(
        ("ours", "expected"),
        [
            ([BAKER_DUNN, ELLIS_FROST], ["9001"]),
            (["Alan Baker", "Evan Ellis"], ["8001"]),
            (["Baker/Dunn", "Evan Ellis"], ["8001"]),
        ],
    )
    def test_a_row_reads_only_its_own_kind_of_draw(self, ours, expected):
        rows = same_kind_competitions(ours, self._competitions())
        assert [c["espn_competition_id"] for c in rows] == expected

    def test_a_named_tournament_keeps_its_singles_and_lends_its_doubles(self):
        rows = bucketless_competitions(KEYS, self._competitions("US Open"))
        assert [c["espn_competition_id"] for c in rows] == ["9001"]


class TestADeciderIsNotGames:
    def _line(self, draw, lines):
        competition = {
            "draw": draw,
            "state": "decided",
            "sides": [
                {"name": BAKER_DUNN, "winner": True, "sets_won": 2, "games": lines[0]},
                {
                    "name": ELLIS_FROST,
                    "winner": False,
                    "sets_won": len(lines[0]) - 2,
                    "games": lines[1],
                },
            ],
        }
        return authority_games_line([BAKER_DUNN, ELLIS_FROST], competition)

    def test_a_third_set_is_listed_and_never_added_up(self):
        line = self._line("mens-doubles", ([6, 3, 10], [4, 6, 7]))
        assert line["reason"] is None
        assert line["sets"] == [[6, 4], [3, 6], [10, 7]]
        assert (line["home_games"], line["away_games"]) == (None, None)

    def test_two_sets_and_every_singles_match_still_count(self):
        doubles = self._line("womens-doubles", ([6, 7], [4, 6]))
        assert (doubles["home_games"], doubles["away_games"]) == (13, 10)
        singles = self._line("mens-singles", ([6, 3, 6], [4, 6, 2]))
        assert (singles["home_games"], singles["away_games"]) == (15, 12)
