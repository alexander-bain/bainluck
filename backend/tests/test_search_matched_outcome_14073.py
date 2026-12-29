"""#14073 — a Search card says the number of the option the search names.

``stanford march madness`` reaches *Men's College Basketball Champion*, a board of some
seventy schools. Its card led with the favourite and the school typed was nowhere on it.
Search had the rule for a plain name (#8842); it did not apply here because no option
spells "march madness". These tests pin the two ways the rule is widened, the field
that states the result (``matched_outcome``), and the read of names behind the second.

Every name, id and price is invented.
"""

from __future__ import annotations

import asyncio
import logging
import time
from types import SimpleNamespace

import pytest

from app.routes import events as events_route
from app.routes import search as route
from app.routes.events import (
    _SEARCH_LADDER_LIMIT,
    _build_search_top_outcomes,
    _format_futures_for_search,
)
from app.utils import cu_entity_search, search_matched_outcome
from app.utils.cu_entity_search import NamedEntities, NamedEntity, named_entities
from app.utils.search_matched_outcome import (
    entity_of_option,
    matched_outcome,
    option_of_entity,
    tied_option_entities,
    topic_word_places,
)

HOOPS = "Men's 2030 College Basketball Champion"
SCHOOLS = ["Lakeside", "Hillside", "Eastmere", "Northgate", "Westbrook", "Southfield", "Marlow"]
PRICES = [0.30, 0.20, 0.15, 0.12, 0.08, 0.05, 0.02]


class _Outcome:
    def __init__(self, oid, name, prob, winner=None, resolution_source=None):
        self.id = oid
        self.name = name
        self.current_probability = prob
        self.current_yes_bid = None if prob is None else max(prob - 0.01, 0.0)
        self.current_yes_ask = None if prob is None else min(prob + 0.01, 1.0)
        self.current_american_odds = None
        self.rank = None
        self.probability_change_24h = None
        self.last_updated = None
        self.external_id = f"ext-{oid}"
        self.is_winner = winner
        self.resolution_source = resolution_source


class _Market:
    def __init__(self, mid, name, outcomes, *, tied=(), mutually_exclusive=True):
        self.id = mid
        self.name = name
        self.outcomes = outcomes
        self.sport = None
        self.category = "sports"
        self.llm_sport_category = "basketball_ncaab"
        self.market_tier = 1
        self.market_type = None
        self.status = "open"
        self.source = "kalshi"
        self.resolution_date = None
        self.updated_at = None
        self.mutually_exclusive = mutually_exclusive
        self.external_id = None
        self.market_metadata = {
            "cu_entity_links": {"batch": "t", "title": [], "options": list(tied)}
        }


def board(title=HOOPS, names=SCHOOLS, prices=PRICES, **more):
    return _Market(
        900, title, [_Outcome(i + 1, n, p) for i, (n, p) in enumerate(zip(names, prices))], **more
    )


def terms(query: str):
    return [(word, None) for word in query.split()]


def rows(market, query, **more):
    return _build_search_top_outcomes(
        market, limit=_SEARCH_LADDER_LIMIT, query_terms=terms(query), **more
    )


def card(market, query, *, withheld=None, named_entities=()):
    """The card as ``GET /search`` makes it."""
    return route._search_future_card(
        market,
        withheld,
        query_terms=terms(query) or None,
        verified=None,
        named_entities=named_entities,
    )


# --- a competition's nickname is the title's to answer --------------------------------------


@pytest.mark.parametrize(
    "title, typed, places",
    [
        (HOOPS, "marlow march madness", {1, 2}),
        (HOOPS, "march madness marlow", {0, 1}),
        ("NCAA Tournament 2030: top seeds", "marlow big dance", {1, 2}),
        (HOOPS, "marlow final four", {1, 2}),
        ("Pro Football: 2030 Champion", "marlow super bowl", {1, 2}),
        ("2030 Pro Baseball Champion", "marlow world series", {1, 2}),
        ("Best Actor at the 102nd Academy Awards", "dara vane oscars", {2}),
        # Half of a wording is not the wording, and neither is another sport's board.
        ("College Football Playoff 2030 winner", "marlow march madness", set()),
        ("ACC Regular Season Champion", "marlow march madness", set()),
        (HOOPS, "marlow", set()),
        (HOOPS, "marlow madness", set()),
    ],
)
def test_the_words_of_a_nickname_the_title_answers(title, typed, places):
    assert topic_word_places(title, typed.split()) == places


def test_no_title_answers_nothing():
    assert topic_word_places(None, ["marlow", "super", "bowl"]) == set()
    assert topic_word_places("", ["marlow", "super", "bowl"]) == set()


def test_a_word_must_start_a_word_of_the_title():
    typed = ["x", "march", "madness"]
    assert topic_word_places("Precollege Basketball Champion", typed) == set()
    assert topic_word_places("College Basketballs Champion", typed) == {1, 2}, "the start of a word"
    assert topic_word_places("Collegiate basketball champion", typed) == set()
    assert topic_word_places("COLLEGE BASKETBALL: champion", ["x", "March", "Madness"]) == {1, 2}


def test_precondition_the_school_is_below_the_cut_without_the_search():
    names = [r["name"] for r in rows(board(), "college basketball")]
    assert "Marlow" not in names and len(names) == 5


def test_the_school_leads_the_board_a_nickname_search_reaches():
    """The filed case. Before: the favourite first, and Marlow not on the card."""
    out = rows(board(), "marlow march madness")
    assert [r["name"] for r in out] == ["Marlow", "Lakeside", "Hillside", "Eastmere", "Northgate"]
    assert out[0]["query_match"] is True and out[0]["matched_rank"] == 7
    assert not any(r.get("query_match") for r in out[1:])
    assert len(out) == _SEARCH_LADDER_LIMIT


@pytest.mark.parametrize(
    "typed", ["marlow final four", "marlow big dance", "marlow ncaa tournament"]
)
def test_every_nickname_of_the_tournament_does_the_same(typed):
    assert rows(board(), typed)[0]["name"] == "Marlow"


def test_the_dropdown_leads_with_it_too():
    lean = _build_search_top_outcomes(
        board(), limit=3, lean=True, query_terms=terms("marlow march madness")
    )
    assert lean[0]["name"] == "Marlow"


def test_a_board_the_nickname_does_not_name_is_left_as_it_was():
    """Marlow is an option here, and the title answers neither "march" nor "madness"."""
    other = board("ACC Regular Season Champion")
    assert rows(other, "marlow march madness") == rows(other, "nothing typed here")


def test_a_nickname_alone_pins_nothing():
    plain = [r["name"] for r in rows(board(), "college basketball")]
    assert [r["name"] for r in rows(board(), "march madness")] == plain


def test_the_other_words_must_all_be_the_options():
    """ "marlow rovers march madness": no option is called that, so no option leads."""
    out = rows(board(), "marlow rovers march madness")
    assert not any(r.get("query_match") for r in out)


def test_a_plain_name_search_is_as_it_was():
    out = rows(board(), "marlow")
    assert out[0]["name"] == "Marlow" and out[0]["matched_rank"] == 7


# --- a name the registry knows ---------------------------------------------------------------

MARLOW = NamedEntity(9, "the reds", frozenset({"marlow", "marlow reds", "the reds"}))
ROVERS = NamedEntity(6, "rovers", frozenset({"riverton rovers", "rovers"}))


def test_an_option_under_another_of_its_names_is_the_one_meant():
    """ "the reds" is Marlow in the registry, and no option spells it."""
    market = board(tied=[9])
    assert not any(r.get("query_match") for r in rows(market, "reds march madness"))

    out = rows(market, "reds march madness", named_entities=(MARLOW,))

    assert out[0]["name"] == "Marlow" and out[0]["query_match"] is True
    assert out[0]["matched_rank"] == 7


def test_a_thing_not_tied_to_this_markets_options_names_none_of_them():
    assert not any(
        r.get("query_match")
        for r in rows(board(tied=[6]), "reds march madness", named_entities=(MARLOW,))
    )
    assert not any(
        r.get("query_match") for r in rows(board(), "reds march madness", named_entities=(MARLOW,))
    )


def test_a_word_outside_the_name_and_the_title_means_another_board():
    """ "reds football": the reader did not ask about a basketball board."""
    market = board(tied=[9])
    assert not any(
        r.get("query_match") for r in rows(market, "reds football", named_entities=(MARLOW,))
    )
    assert rows(market, "reds college", named_entities=(MARLOW,))[0]["name"] == "Marlow"


def test_the_words_are_asked_first_and_the_registry_only_after():
    """An option that spells the search is the answer even when the registry knows another."""
    market = board(names=[*SCHOOLS[:5], "The Reds", "Marlow"], tied=[9])
    out = rows(market, "reds march madness", named_entities=(MARLOW,))
    assert out[0]["name"] == "The Reds"


def test_of_two_named_things_the_first_priced_option_leads():
    market = board(names=[*SCHOOLS[:5], "Riverton Rovers", "Marlow"], tied=[9, 6])
    out = rows(market, "reds rovers", named_entities=(MARLOW, ROVERS))
    assert not any(r.get("query_match") for r in out), "each word belongs to only one of the names"
    assert rows(market, "rovers", named_entities=(MARLOW, ROVERS))[0]["name"] == "Riverton Rovers"


def test_an_option_with_no_price_or_a_refused_one_is_never_the_one_meant():
    unpriced = board(prices=[*PRICES[:6], None], tied=[9])
    assert not any(
        r.get("query_match") for r in rows(unpriced, "reds march madness", named_entities=(MARLOW,))
    )
    refused = board(tied=[9])
    out = rows(refused, "reds march madness", named_entities=(MARLOW,), withheld={7})
    assert not any(r.get("query_match") for r in out)


def test_the_ties_are_read_defensively():
    for stored in (
        None,
        {},
        {"cu_entity_links": None},
        {"cu_entity_links": {"options": "9"}},
        {"cu_entity_links": []},
    ):
        assert tied_option_entities(SimpleNamespace(market_metadata=stored)) == frozenset()
    assert tied_option_entities(SimpleNamespace()) == frozenset()
    mixed = {"cu_entity_links": {"options": [9, "6", True, 4.0, 2]}}
    assert tied_option_entities(SimpleNamespace(market_metadata=mixed)) == {9, 2}


def test_which_thing_an_option_is():
    market = board(tied=[9])
    assert entity_of_option(market, ("Marlow", None), (ROVERS, MARLOW)) == 9
    assert (
        entity_of_option(market, ("MARLOW  Reds",), (MARLOW,)) == 9
    ), "keyed as the registry keys names"
    assert entity_of_option(market, ("Lakeside",), (MARLOW,)) is None
    assert entity_of_option(board(tied=[6]), ("Marlow",), (MARLOW,)) is None, "not tied here"
    assert entity_of_option(market, ("Marlow",), ()) is None
    assert entity_of_option(market, (None, ""), (MARLOW,)) is None


def test_option_of_entity_reads_a_reader_name_too():
    market = board(names=[*SCHOOLS[:6], "MRL"], tied=[9])
    legs = market.outcomes
    assert option_of_entity(market, legs, (MARLOW,)) is None
    found = option_of_entity(
        market, legs, (MARLOW,), reader_name=lambda leg: "Marlow" if leg.name == "MRL" else None
    )
    assert found is legs[-1]


# --- the field -------------------------------------------------------------------------------


def test_the_card_states_the_option_the_search_names():
    made = card(board(tied=[9]), "marlow march madness", named_entities=(MARLOW,))
    first = made["top_outcomes"][0]
    assert made["matched_outcome"] == {
        "id": 7,
        "name": "Marlow",
        "probability": first["probability"],
        "rank": 7,
        "entity_id": 9,
    }
    assert first["id"] == 7 and first["query_match"] is True and first["matched_rank"] == 7
    assert made["top_outcomes"][1]["name"] == "Lakeside", "the board's leader follows it"


def test_the_number_is_the_rows_own():
    """#23 squeezes a board's prices to a whole; the field prints what the row prints."""
    made = card(board(), "marlow march madness")
    assert made["matched_outcome"]["probability"] == made["top_outcomes"][0]["probability"]
    assert made["matched_outcome"]["probability"] == pytest.approx(0.02 / sum(PRICES), abs=1e-8)


def test_matched_by_its_words_alone_it_names_no_thing():
    assert card(board(), "marlow march madness")["matched_outcome"]["entity_id"] is None
    assert card(board(tied=[9]), "marlow march madness")["matched_outcome"]["entity_id"] is None
    not_tied = card(board(tied=[6]), "marlow march madness", named_entities=(MARLOW,))
    assert not_tied["matched_outcome"]["entity_id"] is None


def test_matched_through_the_registry_it_says_which_thing():
    made = card(board(tied=[9]), "reds march madness", named_entities=(MARLOW,))
    assert made["matched_outcome"]["name"] == "Marlow" and made["matched_outcome"]["entity_id"] == 9


@pytest.mark.parametrize(
    "why, market, typed",
    [
        ("the search names no option", board(), "college basketball"),
        ("a nickname alone", board(), "march madness"),
        ("no search at all", board(), ""),
        ("the option named already leads", board(), "lakeside march madness"),
        (
            "the title answers every word",
            board("Marlow march madness odds", SCHOOLS, PRICES),
            "marlow",
        ),
        (
            "a ladder of thresholds",
            board(
                "Marlow wins this season",
                [f"{n}+ wins" for n in (10, 12, 14, 16, 18, 20, 22)],
                PRICES,
            ),
            "marlow march madness",
        ),
        ("its price is not printable", board(prices=[*PRICES[:6], None]), "marlow march madness"),
    ],
)
def test_the_field_is_null(why, market, typed):
    made = card(market, typed)
    assert "matched_outcome" in made and made["matched_outcome"] is None, why


def test_a_refused_price_is_null_too():
    made = card(board(), "marlow march madness", withheld={7})
    assert made["matched_outcome"] is None


def test_a_graded_option_keeps_its_row_and_the_field_is_null():
    """Settled means settled: the row says the result, and a result is not a price."""
    names = [*SCHOOLS[:6], "Marlow"]
    legs = [_Outcome(i + 1, n, p) for i, (n, p) in enumerate(zip(names, PRICES))]
    legs[-1] = _Outcome(7, "Marlow", 1.0, winner=True, resolution_source="kalshi")
    made = card(
        _Market(900, "College Basketball: teams to make the field", legs, mutually_exclusive=False),
        "marlow",
    )
    assert any(r["name"] == "Marlow" and r["is_winner"] is True for r in made["top_outcomes"])
    assert made["matched_outcome"] is None


def test_a_card_with_no_search_still_carries_the_key():
    """One shape for a client to read: null, never absent."""
    assert card(board(), "")["matched_outcome"] is None


def test_the_shared_formatter_adds_no_search_only_field():
    """It also makes the cards of a collection page, and their shape is pinned by a
    fixture the iPhone reads. The field is the Search route's to stamp."""
    made = _format_futures_for_search(board(), query_terms=terms("marlow march madness"))
    assert "matched_outcome" not in made
    assert made["top_outcomes"][0]["query_match"] is True, "the row still leads"
    stamped = card(board(), "marlow march madness")
    assert {k: v for k, v in stamped.items() if k != "matched_outcome"} == made


def test_a_number_search_card_has_the_key_and_it_is_null():
    import inspect

    source = inspect.getsource(events_route._run_number_search)
    made = source.index("card = _format_futures_for_search(")
    assert 'card["matched_outcome"] = None' in source[made : made + 500]


def test_matched_outcome_reads_only_the_marked_row():
    marked = {
        "id": 7,
        "name": "Marlow",
        "probability": 0.02,
        "american_odds": None,
        "query_match": True,
        "matched_rank": 7,
    }
    plain = {"id": 1, "name": "Lakeside", "probability": 0.3}
    assert matched_outcome(board(), [plain]) is None
    assert matched_outcome(board(), [plain, {**marked, "probability": None}]) is None
    assert matched_outcome(board(), [plain, marked])["rank"] == 7
    stated = matched_outcome(board(), [{**marked, "american_odds": 4900}])
    assert set(stated) == {"id", "name", "probability", "rank", "entity_id"}
    assert 4900 not in stated.values(), "a probability and nothing else: no betting price"


# --- the read of names -----------------------------------------------------------------------


class _Session:
    """Answers the three statements of the read; counts what it was asked."""

    def __init__(self, found=(), fails=None):
        self.found = list(found)
        self.fails = fails
        self.asked: list[tuple[str, dict]] = []
        self.ended: list[str] = []

    async def begin_nested(self):
        self.ended.append("open")
        return SimpleNamespace(rollback=self._end("rollback"), commit=self._end("commit"))

    def _end(self, how):
        async def end():
            self.ended.append(how)

        return end

    async def execute(self, statement, params=None):
        self.asked.append((str(statement), params or {}))
        if "set_config('statement_timeout', :budget" in str(statement):
            return SimpleNamespace(one=lambda: SimpleNamespace(bound="900ms", jit="on"))
        if "entity_aliases" in str(statement):
            if self.fails:
                raise self.fails
            return SimpleNamespace(all=lambda: self.found)
        return SimpleNamespace()


def named_row(entity_id, typed, canonical, names):
    return SimpleNamespace(
        entity_id=entity_id, typed=typed, canonical_name=canonical, names=list(names)
    )


async def test_nothing_tied_or_nothing_typed_asks_the_database_nothing():
    session = _Session()
    assert (
        await named_entities(session, "the reds march madness", ())
    ).state == "nothing_to_look_up"
    assert (await named_entities(session, "?", {9})).entities == ()
    assert session.asked == [] and session.ended == []


async def test_the_read_runs_under_its_own_bound_and_puts_the_settings_back():
    session = _Session([named_row(9, "the reds", "Marlow", ["marlow reds", "the reds"])])

    found = await named_entities(session, "the reds march madness", [9, 6, 9])

    assert found.state == "found" and found.entities == (
        NamedEntity(9, "the reds", frozenset({"marlow", "marlow reds", "the reds"})),
    )
    bound, read, back = session.asked
    assert bound[1] == {"budget": str(cu_entity_search.ENTITY_SEARCH_BUDGET_MS)}
    assert read[1]["among"] == [6, 9] and read[1]["catalog_tag"] == "cu13903:%"
    assert back[1] == {"bound": "900ms", "jit": "on"}
    assert session.ended == ["open", "commit"]


async def test_one_thing_named_twice_is_one_thing_and_its_longer_run_stands():
    session = _Session(
        [
            named_row(9, "marlow reds", "Marlow", ["marlow reds"]),
            named_row(9, "reds", "Marlow", ["reds"]),
        ]
    )
    found = await named_entities(session, "marlow reds", {9})
    assert [(e.entity_id, e.typed) for e in found.entities] == [(9, "marlow reds")]


async def test_a_name_the_registry_does_not_hold_is_an_empty_answer_not_an_error():
    found = await named_entities(_Session(), "the reds march madness", {9})
    assert found.state == "unknown_name" and found.entities == ()


async def test_cut_off_at_its_bound_it_costs_only_itself():
    class Cancelled(Exception):
        pgcode = "57014"

    session = _Session(fails=Cancelled("canceling statement due to statement timeout"))
    found = await named_entities(session, "the reds march madness", {9})
    assert found.state == "budget_exceeded" and found.entities == ()
    assert session.ended == ["open", "rollback"]


async def test_a_real_error_is_logged_by_its_kind_and_the_page_goes_on(caplog):
    session = _Session(fails=RuntimeError("the reds march madness"))
    with caplog.at_level(logging.ERROR):
        found = await named_entities(session, "the reds march madness", {9})
    assert found.state == "failed" and found.entities == ()
    assert "RuntimeError" in caplog.text and "reds" not in caplog.text


def test_the_statement_names_things_as_the_tie_read_does():
    """Same three steps, so the two reads cannot disagree on what a search names."""
    ties, names = cu_entity_search.ENTITY_MARKETS_SQL, cu_entity_search.NAMED_ENTITIES_SQL
    for clause in (
        "a.alias_type = 'canonical' OR a.source LIKE :catalog_tag",
        "e.entity_metadata ->> 'no_alias' = 'true'",
        "WHERE e.external_ref IS NOT NULL",
        "longer.ends - longer.starts > n.ends - n.starts",
    ):
        assert clause in ties and clause in names
    assert "futures_markets" not in names, "it reads no market, so it needs no index of the ties"


# --- the route's one call --------------------------------------------------------------------


async def read_for(
    monkeypatch, markets, *, typed="the reds march madness", deadline=5.0, answer=None
):
    asked: list[tuple[str, set]] = []

    async def read(_db, q, among):
        asked.append((q, set(among)))
        return answer or NamedEntities("found", (MARLOW,), 1.2)

    monkeypatch.setattr(route, "named_entities", read)
    got = await route._search_named_entities(
        None, typed, terms(typed), markets, time.monotonic() + deadline
    )
    return got, asked


async def test_the_route_asks_once_for_every_thing_tied_to_the_cards_that_need_it(monkeypatch):
    got, asked = await read_for(monkeypatch, [board(tied=[9, 6]), board(tied=[9, 4]), board()])
    assert got == (MARLOW,) and asked == [("the reds march madness", {4, 6, 9})]


@pytest.mark.parametrize(
    "why, typed",
    [
        ("an option spells the name typed", "marlow march madness"),
        ("the title answers the whole search", "march madness"),
        ("the title answers it in its own words", "college basketball champion"),
    ],
)
async def test_a_card_the_registry_cannot_change_costs_no_read(monkeypatch, why, typed):
    """The read is one more statement on every search it runs for, so it runs only where
    the words leave an option unnamed."""
    assert await read_for(monkeypatch, [board(tied=[9, 6])], typed=typed) == ((), []), why


async def test_only_the_cards_that_need_it_say_which_things_to_look_for(monkeypatch):
    spelled = board(tied=[4])  # "Marlow" is printed on it
    needs = _Market(
        901, HOOPS, [_Outcome(1, "Lakeside", 0.5), _Outcome(2, "Hillside", 0.3)], tied=[9]
    )
    _got, asked = await read_for(monkeypatch, [spelled, needs], typed="marlow march madness")
    assert asked == [("marlow march madness", {9})]


async def test_a_page_with_no_tied_option_or_no_time_left_asks_nothing(monkeypatch):
    assert await read_for(monkeypatch, [board(), board()]) == ((), [])
    assert await read_for(monkeypatch, [board(tied=[9])], deadline=-1.0) == ((), [])
    assert await read_for(monkeypatch, []) == ((), [])


def test_when_a_card_asks_the_registry():
    asks = events_route._search_card_asks_the_registry
    assert asks(board(), terms("reds march madness")) is True
    assert asks(board(), terms("marlow march madness")) is False
    assert asks(board(), terms("march madness")) is False
    assert asks(board(), None) is False and asks(board(), []) is False
    assert asks(_Market(1, HOOPS, []), terms("reds")) is True, "no option at all spells it"
    left = events_route._search_terms_left_to_an_option
    assert left(board(), terms("marlow march madness")) == [("marlow", None)]
    assert left(board("ACC Regular Season Champion"), terms("marlow march madness")) == terms(
        "marlow march madness"
    )


async def test_the_log_says_how_the_read_went_and_never_what_was_typed(monkeypatch, caplog):
    with caplog.at_level(logging.INFO, logger="app.routes.events"):
        await read_for(monkeypatch, [board(tied=[9, 6])])
    line = next(r.getMessage() for r in caplog.records if "named entities" in r.getMessage())
    assert line == "search named entities state=found elapsed_ms=1.2 tied=2 named=1"
    assert "reds" not in caplog.text


async def test_an_empty_answer_leaves_the_cards_to_their_words(monkeypatch):
    got, _asked = await read_for(
        monkeypatch, [board(tied=[9])], answer=NamedEntities("budget_exceeded")
    )
    assert got == ()
    assert (
        card(board(tied=[9]), "reds march madness", named_entities=got)["matched_outcome"] is None
    )


def test_the_route_reads_names_before_it_formats_and_hands_them_to_every_card():
    import inspect

    source = inspect.getsource(route.search_events)
    read = source.index("_named_entities = await _search_named_entities(")
    made = source.index("_formatted_by_id = {")
    assert read < made and "named_entities=_named_entities," in source[made : made + 400]
    assert "m.id: _search_future_card(" in source[made : made + 120]
    assert source.count("_search_named_entities(") == 1
    # The family rows are these same cards, not a second formatting of them.
    assert "lambda m: _formatted_by_id[m.id]," in source[made:]


def test_this_module_reads_no_database_and_calls_no_model():
    import inspect

    code = inspect.getsource(search_matched_outcome)
    for word in ("session", "execute", "await ", "anthropic", "openai", "llm"):
        assert word not in code.split('"""', 2)[2].lower(), word
    assert asyncio.iscoroutinefunction(named_entities)
    assert events_route.search_matched_outcome is search_matched_outcome
