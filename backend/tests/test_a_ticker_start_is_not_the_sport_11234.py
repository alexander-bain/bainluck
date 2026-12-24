"""A Kalshi question is filed under its own sport (#11234).

Our ticker map answers by how a ticker STARTS. "KXVAL" was registered for
Valorant, so two council elections (Valladolid, Valencia) were filed under
esports. Naming those two series closed the two cases and left the next one open.

The venue's complete list of sports series (4,489 of them) was compared with our
answer when this was written. Of the 2,056 series that our map claims, 13 carry another
sport's tag at the venue. They are WRONG_BEFORE below, with the venue's own tag.
The names of teams and players here are made up.
"""

import pytest

import app.tasks.kalshi as kalshi_module
from app.tasks.kalshi import _categorize_kalshi_market, _resolve_series_tag_result
from app.utils.sport_keys import (
    KALSHI_FUTURES_TICKER_TO_SPORT_KEY,
    KALSHI_TICKER_TO_SPORT_KEY,
    get_sport_key_from_ticker,
    is_kalshi_game_level_ticker,
)

#: (series, a question of it, the venue's tag, our category, the wrong one before)
WRONG_BEFORE = [
    ("KXNCAABB", "College Baseball Champion", "Baseball", "baseball", "basketball"),
    (
        "KXNCAABBPLAYOFFS",
        "College Baseball Playoff Qualifiers",
        "Baseball",
        "baseball",
        "basketball",
    ),
    (
        "KXNCAABBFINAL",
        "College Baseball Final Qualifiers",
        "Baseball",
        "baseball",
        "basketball",
    ),
    (
        "KXNCAABBCONF",
        "College Baseball Conference Tournament",
        "Baseball",
        "baseball",
        "basketball",
    ),
    ("KXNCAABBREG", "Regional Winner", "Baseball", "baseball", "basketball"),
    ("KXNCAABBHR", "College Baseball Homeruns", "Baseball", "baseball", "basketball"),
    ("KXNCAAWSOCCER", "Rivertown vs Hillcrest", "Soccer", "soccer", "basketball"),
    # We have no volleyball category. "other" is what a later poll may improve.
    ("KXNCAAWV", "Women's Volleyball Champion", "Volleyball", "other", "basketball"),
    ("KXNCAAWVMATCH", "Rivertown vs Hillcrest", "Volleyball", "other", "basketball"),
    ("KXMLBBGAME", "Team Heron vs. Team Otter", "Esports", "esports", "baseball"),
    ("KXOWGRRANK", "Who will be in the top 10 of the OWGR?", "Golf", "golf", "esports"),
    (
        "KXWTABLETENNISMATCH",
        "Ana Brook vs Mia Stone",
        "Table Tennis",
        "other",
        "tennis",
    ),
    ("KXUCLACOACH", "UCLA Next Coach", "Football", "football", "soccer"),
]

#: Series that share the same first letters and were right. (series, sport key)
RIGHT_NEIGHBOURS = [
    ("KXNCAAB", "basketball_ncaab"),
    ("KXNCAABGAME", "basketball_ncaab"),
    ("KXNCAABACC", "basketball_ncaab"),
    ("KXNCAABBIG10", "basketball_ncaab"),
    ("KXNCAABBIGTEN", "basketball_ncaab"),
    ("KXNCAABBIGEAST", "basketball_ncaab"),
    ("KXNCAABBIGSKY", "basketball_ncaab"),  # not listed yet; the family is
    ("KXNCAAMBGAME", "basketball_ncaab"),
    ("KXNCAABBGAME", "baseball_ncaa"),
    ("KXNCAABBGS", "baseball_ncaa"),
    ("KXNCAAW", "basketball_wncaab"),
    ("KXNCAAWB", "basketball_wncaab"),
    ("KXNCAAWBGAME", "basketball_wncaab"),
    ("KXNCAAWBBIG12", "basketball_wncaab"),
    ("KXMLB", "baseball_mlb"),
    ("KXMLBBB", "baseball_mlb"),
    ("KXMLBBESTRECORD", "baseball_mlb"),
    ("KXMLBGAME", "baseball_mlb"),
    ("KXOW", "esports"),
    ("KXOWGAME", "esports"),
    ("KXOWTOTALMAPS", "esports"),
    ("KXVAL", "esports"),
    ("KXVALPL", "esports"),
    ("KXVALPLIND", "esports"),
    ("KXVALGCSEOUL", "esports"),
    ("KXVALORANTGAME", "esports"),
    ("KXVALORANTAWARD", "esports"),
    ("KXWTA", "tennis_wta"),
    ("KXWTAMATCH", "tennis_wta"),
    ("KXUCL", "soccer_uefa_champions_league"),
    ("KXUCLADVANCE", "soccer_uefa_champions_league"),
    ("KXUCLAST", "soccer_uefa_champions_league"),
]


class _Venue:
    """The venue's series read, answering with one tag."""

    def __init__(self, series, tag):
        self.answer = {"ticker": series, "tags": [tag], "category": "Sports"}

    async def get_series_metadata(self, series_ticker):
        assert series_ticker == self.answer["ticker"]
        return self.answer


@pytest.fixture
def _nothing_remembered(monkeypatch):
    for name in (
        "_SERIES_TAG_CACHE",
        "_SERIES_CATEGORY_CACHE",
        "_SERIES_TAG_FAILURE_UNTIL",
    ):
        monkeypatch.setattr(kalshi_module, name, {})


@pytest.mark.asyncio
@pytest.mark.parametrize("series, name, tag, right, wrong", WRONG_BEFORE)
async def test_a_series_is_filed_under_the_sport_the_venue_names(
    _nothing_remembered, series, name, tag, right, wrong
):
    """The two calls both writers make, in their order."""
    ticker = f"{series}-27X"
    evidence = await _resolve_series_tag_result(_Venue(series, tag), ticker)
    got = _categorize_kalshi_market(
        name,
        "Sports",
        event_ticker=ticker,
        series_tag=evidence.tag,
        series_category=evidence.category,
        series_evidence_unresolved=not evidence.resolved and not evidence.not_asked,
    )
    assert got == right
    assert got != wrong


@pytest.mark.parametrize("series, sport_key", RIGHT_NEIGHBOURS)
def test_the_neighbours_keep_their_sport(series, sport_key):
    assert get_sport_key_from_ticker(f"{series}-27X") == sport_key


@pytest.mark.parametrize(
    "series",
    [
        "KXVALUATION",
        "KXVALERO",
        "KXVALENTINE",
        "KXVALDEMOROCOUNCIL",
        "KXVALLADOLIDCOUNCIL",
        "KXVALENCIACOUNCIL",
        "KXNCAAWSOFTBALL",
        "KXNCAAWLAX",
    ],
)
def test_a_word_that_only_starts_the_same_is_not_claimed(series):
    ticker = f"{series}-27X"
    assert get_sport_key_from_ticker(ticker) is None
    # Several pages read the maps themselves, by prefix. None may reach it.
    for prefix in (*KALSHI_TICKER_TO_SPORT_KEY, *KALSHI_FUTURES_TICKER_TO_SPORT_KEY):
        assert not ticker.lower().startswith(prefix), prefix


@pytest.mark.parametrize("series, _name, _tag, _right, _wrong", WRONG_BEFORE)
def test_none_of_them_became_a_single_game(series, _name, _tag, _right, _wrong):
    """A season question that counts as a game could be put on a game's page."""
    assert not is_kalshi_game_level_ticker(f"{series}-27X")


class _Sweep:
    """Records the admin sweep's updates in the order it would run them."""

    def __init__(self):
        self.updates = []

    async def execute(self, statement, params=None):
        self.updates.append(dict(params or {}))
        return type("Result", (), {"rowcount": 0})()

    async def commit(self):
        pass


@pytest.mark.asyncio
async def test_the_bulk_sweep_ends_with_the_same_sport(monkeypatch):
    """The sweep runs one update per prefix, one after the other. The last one
    that reaches a row is what stays."""
    from app.routes import admin_matching

    monkeypatch.setattr(admin_matching, "_check_admin_secret", lambda *a, **k: None)
    sweep = _Sweep()
    await admin_matching.fix_sport_categories(request=None, secret="x", db=sweep)

    def left_behind(ticker):
        ticker, last = ticker.lower(), None
        for params in sweep.updates:
            refused = [v for k, v in params.items() if k.startswith("not_sport_")]
            if ticker.startswith(params["pattern"].rstrip("%")) and not any(
                ticker.startswith(r.rstrip("%")) for r in refused
            ):
                last = params["category"]
        return last

    for series, _name, _tag, right, _wrong in WRONG_BEFORE:
        assert left_behind(f"{series}-27X") in (right, None), series
    assert left_behind("KXNCAABB-27X") == "baseball"
    assert left_behind("KXNCAABBGAME-27X") == "baseball"
    assert left_behind("KXNCAABBIG10-27X") == "basketball"
    assert left_behind("KXMLBBESTRECORD-27X") == "baseball"
