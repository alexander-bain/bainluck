"""Fictional market and text fixtures for checked Search."""

from datetime import datetime, timezone
import gzip
import json
from hashlib import sha256

from fastapi import FastAPI
import pytest

from app.utils import search_wording as wording
from app.utils.search_checked_market import CheckedMarket
from app.utils.search_wording.normalize import compatible, normal


@pytest.fixture(autouse=True)
def fixed_year(monkeypatch):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2042, 6, 1, tzinfo=timezone.utc).astimezone(tz)

    monkeypatch.setattr(wording, "datetime", Clock)


def _sample(*, ambiguous=False, fragments=False):
    # Each sequence starts with the index of its calendar and quantity checks.
    # The first scope has neither. The other two name different calendar years.
    scopes = [
        ["", [], "", "", "", [], True],
        ["", [["", 2042, 0, 0, 0, ""]], "", "", "", [], True],
        ["", [["", 2043, 0, 0, 0, ""]], "", "", "", [], True],
    ]
    header = dict(
        format=1,
        aliases={"mlc": "moonleaf cup"},
        scopes=scopes,
        words=["moonleaf", "cup", "orchard", "win", "host"],
        postings=[[0, 1], [0, 1], [0], [0, 1], [0]],
    )
    first = [[1, 0, 1, 2, 3], [1, 0, 1, 4, 2]]
    if fragments:
        first = [[1, 0, 1], [1, 2, 3]]
    second = [[1, 0, 1], [1, 3]] if ambiguous else [[2, 0, 1, 3]]
    rows = [
        [11, "Orchard Moonleaf", 1, first, [[1, 2, 4, 0, 1]]],
        [12, "Moonleaf final", 1 if ambiguous else 2, second, []],
    ]
    return gzip.compress(b"\n".join(json.dumps(x).encode() for x in [header, *rows]))


def test_wording_dates_aliases_and_uncovered_words():
    lookup = wording.WordingIndex(_sample())
    assert lookup("mlc win this year") == lookup("mlc win 2042")
    assert lookup("mlc win 2042") == (CheckedMarket(11, "Orchard Moonleaf"),)
    assert lookup("moonleaf cup win 2043") == (CheckedMarket(12, "Moonleaf final"),)
    for q in ("moonleaf cup win 2044", "mlc win", "mlc festival", "will the", ""):
        assert lookup(q) == ()


def test_long_input_abstains_before_parsing_even_with_a_valid_prefix(monkeypatch):
    lookup = wording.WordingIndex(_sample())
    query = "moonleaf cup win 2042".ljust(256)
    assert lookup(query) == (CheckedMarket(11, "Orchard Moonleaf"),)
    monkeypatch.setattr(wording, "fold", lambda _: pytest.fail("parsed overlong text"))
    assert lookup(query + "x") == ()
    assert lookup("4" * 4096) == ()


def test_a_stronger_contrast_cannot_turn_an_ambiguous_word_into_a_winner():
    header, first, second = map(json.loads, gzip.decompress(_sample()).splitlines())
    # A single-word request is covered by both. Only the first has an
    # equally short conflicting meaning. Neither may lead.
    first[4] = [[1, 0]]
    data = gzip.compress("\n".join(map(json.dumps, [header, first, second])).encode())
    assert wording.WordingIndex(data)("moonleaf") == ()


def test_a_stronger_alternative_meaning_prevents_a_match():
    lookup = wording.WordingIndex(_sample())
    assert lookup("orchard host moonleaf cup 2042") == ()
    assert lookup("moonleaf cup host orchard 2042") == (
        CheckedMarket(11, "Orchard Moonleaf"),
    )


def test_fragments_can_veto_but_never_win():
    assert (
        wording.WordingIndex(_sample(fragments=True))("orchard moonleaf cup win 2042")
        == ()
    )
    assert wording.WordingIndex(_sample(ambiguous=True))("mlc win 2042") == ()


def test_independent_dates_quantities_and_periods():
    market = normal("over 32 points in 1 week by December 31 2042", 2042)
    assert market.valid and market.cuts and market.calendar and market.window
    assert compatible(market, market)
    for different in (
        "under 32 points in 1 week by December 31 2042",
        "over 31 points in 1 week by December 31 2042",
        "over 32 points in 1 day by December 31 2042",
        "over 32 points in 1 week by December 31 2043",
    ):
        assert not compatible(normal(different, 2042), market)


def test_file_integrity_and_reader(tmp_path, monkeypatch):
    path = tmp_path / "titles.gz"
    data = _sample()
    monkeypatch.setattr(wording, "_FILE", path)
    monkeypatch.setattr(wording, "_SHA256", sha256(data).hexdigest())
    path.write_bytes(data)
    assert wording.load_lookup()("mlc win 2042")[0].market_id == 11
    path.write_bytes(data[:-1])
    with pytest.raises(ValueError, match="checksum"):
        wording.load_lookup()


@pytest.mark.asyncio
async def test_startup_installs_then_clears_lookup_and_falls_back_on_failure(
    monkeypatch,
):
    from app import main
    from app.routes import events
    from app.services import onboarding_team_aliases
    from app.utils import request_cache, team_futures_shared_cache, web_memory_obs

    async def noop(*a, **kw):
        return None

    app = FastAPI()
    monkeypatch.setattr(main, "init_db", noop)
    monkeypatch.setattr(request_cache, "get_shared_async_redis", noop)
    monkeypatch.setattr(request_cache, "close_shared_async_redis", noop)
    monkeypatch.setattr(events, "startup_cache_warm_enabled", lambda: False)
    monkeypatch.setattr(
        onboarding_team_aliases, "refresh_onboarding_venue_aliases", noop
    )
    monkeypatch.setattr(team_futures_shared_cache, "warm_open_fk_index_l1", noop)
    monkeypatch.setattr(web_memory_obs, "web_memory_obs_enabled", lambda: False)
    lookup = wording.WordingIndex(_sample())
    monkeypatch.setattr(wording, "load_lookup", lambda: lookup)
    async with main.lifespan(app):
        assert app.state.checked_market_lookup is lookup
    assert app.state.checked_market_lookup is None

    def unavailable():
        raise OSError("missing optional asset")

    app.state.checked_market_lookup = lookup
    monkeypatch.setattr(wording, "load_lookup", unavailable)
    async with main.lifespan(app):
        assert app.state.checked_market_lookup is None
