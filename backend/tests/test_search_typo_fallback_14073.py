"""#14073 / #1206: an empty Search page for a name one or two letters off.

``stanfrd``, ``march madnes``, ``wembanyma`` and ``mahommes`` each answered with nothing.
The rules that propose the search that was meant are pure and are pinned here; the read
and the second answer run on real PostgreSQL at the end of
``tests/integration/test_search_recall_contract.py``. Invented names, apart from the four
searches the task names.
"""

import inspect
import time

import pytest

from app.routes import events as events_route
from app.routes import search as route
from app.utils import search_typo_fallback as typo

NICKNAMES = (("march", "madness"), ("final", "four"), ("super", "bowl"), ("nba", "finals"))


# --- how far apart two words are -------------------------------------------------------------


@pytest.mark.parametrize(
    "typed, meant, off",
    [
        ("stanfrd", "stanford", 1),  # a letter missing
        ("wembanyma", "wembanyama", 1),
        ("mahommes", "mahomes", 1),  # a letter extra
        ("madnes", "madness", 1),
        ("stome", "stone", 1),  # a letter wrong
        ("stnoe", "stone", 1),  # two neighbours swapped
        ("mrach", "march", 1),
        ("stone", "stone", 0),
        ("quillfeather", "quilfeathr", 2),
        ("avry", "every", 2),
    ],
)
def test_one_slip_counts_one(typed, meant, off):
    assert typo.letters_off(typed, meant, 2) == off
    assert typo.letters_off(meant, typed, 2) == off


def test_the_count_stops_above_its_cap():
    assert typo.letters_off("stone", "gulls", 1) == 2
    assert typo.letters_off("stone", "gulls", 2) == 3
    assert typo.letters_off("a", "abcdef", 2) == 3, "lengths too far apart are not compared"
    assert typo.letters_off("stnoe", "stone", 0) == 1


def test_one_letter_for_a_short_word_two_from_eight_letters():
    assert typo.TWO_LETTERS_FROM == 8 and typo.MIN_WORD == 4
    assert [typo.slips_allowed(w) for w in ("duke", "stanfrd", "mahommes", "wembanyma")] == [
        1,
        1,
        2,
        2,
    ]


# --- what counts as an empty page -------------------------------------------------------------

EMPTY = {
    "query": "x",
    "teams": [],
    "results": [],
    "futures": [],
    "futures_families": [],
    "event_concepts": [],
}


def test_a_page_with_nothing_on_it_is_blank():
    assert typo.is_blank_page(EMPTY) and typo.is_blank_page({"query": "x"})


@pytest.mark.parametrize(
    "key", ["teams", "results", "futures", "futures_families", "event_concepts"]
)
def test_any_one_thing_on_the_page_and_it_is_not(key):
    assert not typo.is_blank_page({**EMPTY, key: [{"id": 1}]})
    assert not typo.is_blank_but_for_a_correction({**EMPTY, key: [{"id": 1}], "did_you_mean": "Y"})


def test_a_page_that_shed_a_stage_is_not_known_to_be_empty():
    assert not typo.is_blank_page({**EMPTY, "degraded": ["futures"]})
    assert not typo.is_blank_but_for_a_correction(
        {**EMPTY, "degraded": ["futures"], "did_you_mean": "Y"}
    )


def test_the_older_rules_correction_above_nothing_is_its_own_case():
    banner = {**EMPTY, "did_you_mean": "Harbor State Gulls"}
    assert not typo.is_blank_page(banner)
    assert typo.is_blank_but_for_a_correction(banner)
    assert not typo.is_blank_but_for_a_correction(EMPTY)


# --- a competition's nickname ------------------------------------------------------------------


@pytest.mark.parametrize(
    "typed, out, settled",
    [
        ("march madnes", "march madness", {0, 1}),
        ("mrach madness", "march madness", {0, 1}),
        ("stanfrd march madnes", "stanfrd march madness", {1, 2}),
        ("march madness", "march madness", {0, 1}),  # typed right: settled, unchanged
        ("final fuor gulls", "final four gulls", {0, 1}),
        ("super bowel", "super bowl", {0, 1}),
        ("nba finls", "nba finals", {0, 1}),
        ("gulls", "gulls", set()),
        ("march", "march", set()),  # half a nickname is not one
        ("starch madness", "starch madness", set()),  # another first letter
        ("marching badness", "marching badness", set()),  # too far
    ],
)
def test_a_nickname_within_its_slips_is_put_right(typed, out, settled):
    words, places = typo.correct_nicknames(typed.split(), NICKNAMES)
    assert (" ".join(words), places) == (out, settled)


def test_the_longest_nickname_is_tried_first_and_a_place_is_settled_once():
    nicknames = (("ncaa", "tournament"), ("ncaa", "tournament", "bracket"))
    words, places = typo.correct_nicknames("ncaa tournamnt bracket".split(), nicknames)
    assert words == ["ncaa", "tournament", "bracket"] and places == {0, 1, 2}


def test_a_place_that_one_nickname_settled_is_not_touched_by_another():
    """ "final four nation": the first two words are a nickname typed right, so the last two
    are not read as a slip of another one."""
    nicknames = (("final", "four"), ("four", "nations"))
    words, places = typo.correct_nicknames("final four nation".split(), nicknames)
    assert words == ["final", "four", "nation"] and places == {0, 1}


def test_a_nickname_of_one_word_is_left_to_the_word_step():
    """There a known word is kept: "oscar" is a name, one letter from the nickname."""
    words, places = typo.correct_nicknames(["oscar"], (("oscars",),))
    assert (words, places) == (["oscar"], set())
    assert typo.correct_nicknames(["oscars"], (("oscars",),)) == (["oscars"], {0})


# --- one word against the names read for it ------------------------------------------------------


def test_a_word_a_name_carries_is_known_and_kept():
    assert typo.pick_word("stone", ["avery stone", "stone"]) == "stone"
    assert typo.pick_word("oneil", ["Shay O'Neil"]) == "oneil", "an apostrophe is closed up"


@pytest.mark.parametrize(
    "word, names, meant",
    [
        ("stanfrd", ["harbor stanford gulls", "sanford"], "stanford"),
        ("wembanyma", ["victor wembanyama"], "wembanyama"),
        ("mahommes", ["patrick mahomes"], "mahomes"),
        ("stnoe", ["avery stone"], "stone"),
        ("quilfeathr", ["dara quillfeather"], "quillfeather"),  # two letters, eight or more
    ],
)
def test_an_unknown_word_becomes_the_known_one_it_is_nearest(word, names, meant):
    assert typo.pick_word(word, names) == meant


@pytest.mark.parametrize(
    "word, names",
    [
        ("stanfrd", ["harbor state gulls"]),  # nothing near
        ("stnoe", ["avery stoneham"]),  # three letters off
        ("avry", ["every"]),  # two letters off a short word
        ("quilfeathr", ["squillfeather"]),  # three off
        ("quilfeathr", ["guillfeathr"]),  # two off, and another first letter
        ("gulls", []),
    ],
)
def test_nothing_near_enough_proposes_nothing(word, names):
    assert typo.pick_word(word, names) is None


def test_a_three_letter_word_is_never_looked_up_and_a_known_four_letter_one_is_kept():
    assert typo.words_to_look_up("nba mvp", nicknames=NICKNAMES) == []
    assert typo.words_to_look_up("jets", nicknames=NICKNAMES) == ["jets"]
    assert typo.pick_word("jets", ["harbor jets", "quay nets", "pier mets"]) == "jets"
    assert typo.pick_word("duek", ["duke blue gulls"]) == "duke"


def test_between_two_candidates_the_nearer_then_the_commoner_then_the_alphabet():
    assert typo.pick_word("quilfeathr", ["quillfeathr", "quillfeather"]) == "quillfeathr"
    common = ["bo jonsson", "cy johnson", "di johnson"]
    assert (
        typo.pick_word("jonson", common) == "johnson"
    ), "two names carry it, one carries the other"
    assert (
        typo.pick_word("jonson", ["bo jonsson", "cy johnson"]) == "johnson"
    ), "a tie: the alphabet"
    assert (
        typo.pick_word("jonson", ["cy johnson", "bo jonsson"]) == "johnson"
    ), "whatever order they came in"


def test_a_known_word_is_kept_however_short():
    assert typo.pick_word("nba", ["nba finals", "nbas"]) == "nba"


def test_a_short_word_is_never_what_a_word_becomes():
    assert typo.pick_word("stan", ["sta", "tan"]) is None


# --- which words are looked up --------------------------------------------------------------------


@pytest.mark.parametrize(
    "typed, words",
    [
        ("stanfrd", ["stanfrd"]),
        ("stanfrd march madnes", ["stanfrd"]),  # the nickname is settled without a read
        ("who will win stanfrd", ["stanfrd"]),
        ("mahommes mvp 2027 odds", ["mahommes"]),  # a short word, a number, a set-aside word
        ("stanfrd stanfrd", ["stanfrd"]),
        ("avry stnoe quilfeathr wembanyma", ["avry", "stnoe", "quilfeathr"]),  # three at most
        ("march madness", []),
        ("", []),
        ("one two three four five six seven", []),  # a sentence
    ],
)
def test_the_words_worth_a_look_up(typed, words):
    skip = {"who", "will", "odds"}
    assert typo.words_to_look_up(typed, nicknames=NICKNAMES, skip=skip) == words
    assert typo.MAX_LOOKUPS == 3 and typo.MAX_WORDS == 6


def test_the_route_sets_aside_its_own_scaffolding_words():
    assert {"who", "will", "odds", "price"} <= set(events_route._SEARCH_SCAFFOLDING)
    src = inspect.getsource(route._search_typo_correction)
    assert "skip=_SEARCH_SCAFFOLDING" in src and "nicknames = tuple(TOPIC_WORDINGS)" in src
    for nickname in (("march", "madness"), ("final", "four"), ("super", "bowl"), ("oscars",)):
        assert nickname in route.TOPIC_WORDINGS, nickname


def test_a_one_word_nickname_is_a_known_word():
    nicknames = (*NICKNAMES, ("oscars",))
    fixed = typo.corrected_search("oscrs", nicknames=nicknames, names_for={"oscrs": []})
    assert fixed == "oscars"
    assert typo.corrected_search("oscars", nicknames=nicknames, names_for={}) is None
    assert typo.words_to_look_up("oscars best picture", nicknames=nicknames) == ["best", "picture"]


# --- the search that is answered instead -----------------------------------------------------------


def fix(typed, names_for=None, in_a_title=()):
    return typo.corrected_search(
        typed, nicknames=NICKNAMES, names_for=names_for or {}, in_a_title=in_a_title
    )


def test_the_four_searches_the_task_names():
    assert fix("stanfrd", {"stanfrd": ["stanford cardinal"]}) == "stanford"
    assert fix("march madnes") == "march madness"
    assert fix("wembanyma", {"wembanyma": ["victor wembanyama"]}) == "wembanyama"
    assert fix("mahommes", {"mahommes": ["patrick mahomes"]}) == "mahomes"
    both = fix("stanfrd march madnes", {"stanfrd": ["stanford cardinal"]})
    assert both == "stanford march madness"


def test_nothing_to_correct_is_none_not_the_same_search_again():
    assert fix("stanford", {"stanford": ["stanford cardinal"]}) is None
    assert fix("march madness") is None
    assert fix("quillfeather", {"quillfeather": []}) is None
    assert fix("") is None and fix(None) is None


def test_a_word_an_open_markets_title_holds_is_never_changed():
    """ "winner" is in no team's or registry name, and one letter from "winter"."""
    names = {"winner": ["winter games"], "gulls": ["harbor state gulls"]}
    assert fix("gulls winner", names) == "gulls winter"
    assert fix("gulls winner", names, in_a_title={"winner"}) is None


def test_a_word_that_was_not_looked_up_is_kept_as_typed():
    assert fix("avry stnoe", {"avry": ["avery stone"]}) == "avery stnoe"


def test_a_sentence_is_left_alone():
    assert fix("one two three four five six stanfrd", {"stanfrd": ["stanford"]}) is None


def test_the_answer_is_written_in_plain_words():
    assert fix("  STANFRD   March  Madnes! ", {"stanfrd": ["stanford"]}) == "stanford march madness"


# --- the read ---------------------------------------------------------------------------------------


class _Rows:
    def __init__(self, rows):
        self._rows = rows

    def all(self):
        return self._rows


class _Row:
    def __init__(self, name, in_title):
        self.name, self.in_title = name, in_title


class _Savepoint:
    def __init__(self, log):
        self.log = log

    async def rollback(self):
        self.log.append("ROLLBACK TO SAVEPOINT")

    async def commit(self):
        self.log.append("RELEASE SAVEPOINT")


class _DB:
    def __init__(self, rows=(), fail=None):
        self.rows, self.fail, self.log, self.params = list(rows), fail, [], []

    async def execute(self, stmt, params=None):
        sql = str(stmt)
        self.log.append(" ".join(sql.split())[:60])
        if params:
            self.params.append(params)
        if self.fail is not None and "word_similarity(" in sql:
            raise self.fail
        return _Rows(self.rows)

    async def begin_nested(self):
        self.log.append("SAVEPOINT")
        return _Savepoint(self.log)


@pytest.fixture
def bounds(monkeypatch):
    seen: list = []

    async def bound(_db, deadline=None, bound_ms=None):
        seen.append(bound_ms)

    monkeypatch.setattr(route, "_apply_search_statement_timeout", bound)
    return seen


async def test_one_bounded_read_in_a_savepoint_that_is_always_rolled_back(bounds):
    db = _DB([_Row("avery stone", True), _Row("stone", True)])
    names, in_title = await route._search_typo_names(db, "stnoe", time.monotonic() + 10)
    assert (names, in_title) == (["avery stone", "stone"], True)
    assert db.log[0] == "SAVEPOINT" and db.log[1].startswith(
        "SET LOCAL pg_trgm.word_similarity_threshold"
    )
    assert db.log[-1] == "ROLLBACK TO SAVEPOINT" and "RELEASE SAVEPOINT" not in db.log
    assert bounds == [typo.LOOKUP_BOUND_MS, None], "its own bound, then the request's again"
    assert db.params == [{"word": "stnoe", "contains": "%stnoe%", "limit": typo.CANDIDATES}]
    assert typo.LOOKUP_BOUND_MS == 150


async def test_no_name_near_is_an_answer_of_its_own(bounds):
    assert await route._search_typo_names(_DB([_Row(None, False)]), "zzqxv", None) == ([], False)
    assert await route._search_typo_names(_DB([_Row(None, True)]), "winner", None) == ([], True)


async def test_with_no_time_left_nothing_is_read(bounds, caplog):
    db = _DB([_Row("avery stone", False)])
    assert await route._search_typo_names(db, "stnoe", time.monotonic() - 1) is None
    assert db.log == [] and bounds == []
    assert "part=typo_names reason=shed" in caplog.text


class QueryCanceledError(Exception):
    pass


@pytest.mark.parametrize(
    "failure, reason",
    [
        (QueryCanceledError("canceling statement due to statement timeout"), "budget_exceeded"),
        (ValueError("no such operator"), "error"),
    ],
)
async def test_a_read_that_is_cut_off_or_fails_costs_only_itself(bounds, caplog, failure, reason):
    db = _DB(fail=failure)
    assert await route._search_typo_names(db, "stnoe", time.monotonic() + 10) is None
    assert db.log[-1] == "ROLLBACK TO SAVEPOINT"
    assert bounds == [typo.LOOKUP_BOUND_MS, None], "the request's own bound is put back"
    assert f"part=typo_names reason={reason}" in caplog.text
    assert "stnoe" not in caplog.text, "never the search text"


async def test_a_read_that_gave_no_answer_proposes_nothing(monkeypatch):
    async def cut_off(_db, word, _deadline):
        return None if word == "stnoe" else (["avery stone"], False)

    monkeypatch.setattr(route, "_search_typo_names", cut_off)
    assert await route._search_typo_correction(None, "avry stnoe", None) is None
    assert await route._search_typo_correction(None, "avry stone", None) == "avery stone"


async def test_a_word_the_read_found_in_an_open_markets_title_is_kept(monkeypatch):
    """The read answers two things: the names near the word, and whether an open market's
    title holds the word as typed. The second one keeps the word."""

    async def read(_db, word, _deadline):
        return (["avery stone"], word == "stnoe")

    monkeypatch.setattr(route, "_search_typo_names", read)
    assert await route._search_typo_correction(None, "stnoe", None) is None
    assert await route._search_typo_correction(None, "avry stnoe", None) == "avery stnoe"


async def test_a_nickname_alone_sends_no_statement(monkeypatch):
    async def never(*_a):
        raise AssertionError("a nickname needs no read")

    monkeypatch.setattr(route, "_search_typo_names", never)
    assert await route._search_typo_correction(None, "march madnes", None) == "march madness"


def test_the_statement_asks_names_on_the_left_and_never_takes_text_into_itself():
    sql = typo.NAMES_SQL
    assert "alias_norm %> :word" in sql and "name %> :word" in sql
    assert "ILIKE :contains" in sql and "LIMIT :limit" in sql and "status = 'open'" in sql
    assert "LEFT JOIN LATERAL" in sql, "always one row, so no name is not no answer"
    assert typo.WORD_FLOOR_SQL == "SET LOCAL pg_trgm.word_similarity_threshold = 0.3"
    assert typo.like_contains("50%_a\\b") == "%50\\%\\_a\\\\b%"
    assert "CONCURRENTLY" in typo.NAMES_INDEX_SQL and "gin_trgm_ops" in typo.NAMES_INDEX_SQL


# --- where the route asks ------------------------------------------------------------------------------


def test_only_a_plain_first_page_that_came_out_empty_is_asked_again():
    src = inspect.getsource(route.search_events)
    start = src.index("# #14073/#1206: an empty page")
    block = src[start : src.index("# LAT-P090/#2211: publish the answer", start)]
    for guard in (
        "page == 1",
        "not sport",
        "not tags",
        "not debug_timing",
        "_number_intent is None",
        "not _event_nickname_arms",
        "not _event_club_phrase_arms",
        "not _resolved_teams",
        "_explicit_search is None",
        "not _search_typo_retry.get()",
        "< _TYPO_RETRY_WITHIN_S",
    ):
        assert guard in block, guard
    assert "search_typo_fallback.is_blank_page(_payload)" in block
    assert src.index("    _payload = {") < start, "after the answer is built"
    assert start < src.index("_get_rc().setex("), "and before it is kept"
    assert route._TYPO_RETRY_WITHIN_S == 3.0


async def test_the_second_answer_is_asked_quietly_once_and_takes_the_typed_name(monkeypatch):
    seen = {}

    async def second(**kwargs):
        seen.update(kwargs)
        seen["quiet"] = events_route._suppress_search_log.get()
        seen["retry"] = route._search_typo_retry.get()
        return {
            "query": "avery stone",
            "futures": [{"id": 1}],
            "collections": [{"slug": "c"}],
            "teams": [],
        }

    monkeypatch.setattr(route, "search_events", second)
    typed = {"query": "avry stone", "futures": []}
    out = await route._answer_corrected_search(
        "avery stone",
        typed,
        request="req",
        db="db",
        current_user=None,
        per_page=25,
        days_back=30,
        include_upcoming=True,
        deadline=None,
    )
    assert out == {
        "query": "avry stone",
        "did_you_mean": "avery stone",
        "futures": [{"id": 1}],
        "teams": [],
    }
    assert seen["quiet"] is True and seen["retry"] is True
    assert (seen["q"], seen["page"], seen["sport"], seen["tags"], seen["debug_timing"]) == (
        "avery stone",
        1,
        None,
        None,
        False,
    )
    assert (seen["per_page"], seen["days_back"], seen["include_upcoming"]) == (25, 30, True)
    assert seen["response"] is not None and seen["db"] == "db"
    assert (
        events_route._suppress_search_log.get() is False and route._search_typo_retry.get() is False
    )


@pytest.mark.parametrize("second", [{"query": "y", "futures": []}, None, RuntimeError("boom")])
async def test_an_empty_or_failed_second_answer_leaves_the_first(monkeypatch, second, caplog):
    recovered = []

    async def answer(**_kwargs):
        if isinstance(second, Exception):
            raise second
        return second

    async def recover(db, deadline=None):
        recovered.append(db)

    monkeypatch.setattr(route, "search_events", answer)
    monkeypatch.setattr(route, "_recover_search_session", recover)
    typed = {"query": "avry stone", "futures": []}
    out = await route._answer_corrected_search(
        "avery stone",
        typed,
        request=None,
        db="db",
        current_user=None,
        per_page=25,
        days_back=30,
        include_upcoming=True,
        deadline=None,
    )
    assert out is typed
    assert recovered == (["db"] if isinstance(second, Exception) else [])
    assert "avery" not in caplog.text and "avry" not in caplog.text
    assert (
        events_route._suppress_search_log.get() is False and route._search_typo_retry.get() is False
    )
