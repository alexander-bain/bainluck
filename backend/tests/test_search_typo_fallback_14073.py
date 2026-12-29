"""#14073 / #1206: an empty Search page for a name one or two letters off.

``stanfrd``, ``march madnes``, ``wembanyma`` and ``mahommes`` each answered with nothing.
The rules that propose the search that was meant are pure and are pinned here; the reads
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


# --- the reads --------------------------------------------------------------------------------------
#
# #16893: one statement used to ask the titles, the team names and the registry together.
# In production it was cancelled at its bound, and everything the look-up knew went with
# it. Four reads now, each failing alone.

TITLES, NAMES, ALIASES = typo.READ_TITLED, typo.READ_NAMES, typo.READ_ALIAS_NAMES
BY_LETTER = typo.READ_ALIAS_NAMES_BY_LETTER
ALL_READS = [TITLES, NAMES, BY_LETTER, ALIASES]


class _Rows:
    def __init__(self, rows):
        self._rows = rows

    def all(self):
        return self._rows


class _Row:
    def __init__(self, name=None, in_title=None):
        self.name, self.in_title = name, in_title


class _Savepoint:
    def __init__(self, log):
        self.log = log

    async def rollback(self):
        self.log.append("ROLLBACK TO SAVEPOINT")

    async def commit(self):
        self.log.append("RELEASE SAVEPOINT")


def _read_of(sql: str) -> str | None:
    """Which of the four reads a statement is, by the table only it asks."""
    if "FROM entity_aliases" in sql:
        return BY_LETTER if ":first" in sql else ALIASES
    if "FROM teams" in sql:
        return NAMES
    if "FROM futures_markets" in sql:
        return TITLES
    return None


class _DB:
    """What each read answers: rows, or the failure it raises."""

    def __init__(self, titled=False, names=(), by_letter=(), aliases=(), fail=None):
        self.answers = {
            TITLES: [_Row(in_title=titled)],
            NAMES: [_Row(name) for name in names],
            BY_LETTER: [_Row(name) for name in by_letter],
            ALIASES: [_Row(name) for name in aliases],
        }
        self.fail = dict(fail or {})
        self.log, self.params, self.asked = [], [], []

    async def execute(self, stmt, params=None):
        sql = str(stmt)
        self.log.append(" ".join(sql.split())[:60])
        read = _read_of(sql)
        if read is None:
            return _Rows([])
        self.asked.append(read)
        self.params.append(params)
        if read in self.fail:
            raise self.fail[read]
        return _Rows(self.answers[read])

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


class QueryCanceledError(Exception):
    pass


CUT_OFF = QueryCanceledError("canceling statement due to statement timeout")


async def test_four_bounded_reads_each_in_a_savepoint_that_is_always_rolled_back(bounds):
    db = _DB(
        titled=True,
        names=["stowe harbor gulls"],
        by_letter=["stowe"],
        aliases=["avery stone", "stone"],
    )
    read = await route._search_typo_names(db, "stnoe", time.monotonic() + 10)
    assert read == (["stowe harbor gulls", "stowe", "avery stone", "stone"], True, True)
    assert read.names and read.in_title is True and read.whole is True
    assert db.asked == ALL_READS, "the read with no index is asked last"
    per_read = [
        "SAVEPOINT",
        "SET LOCAL pg_trgm.word_similarity_threshold = 0.3",
        "SET LOCAL plan_cache_mode = force_custom_plan",
    ]
    starts = [at for at, line in enumerate(db.log) if line == "SAVEPOINT"]
    assert len(starts) == 4
    for at in starts:
        assert db.log[at : at + 3] == per_read, "each read sets its own floor and plan mode"
    assert db.log.count("ROLLBACK TO SAVEPOINT") == 4 and "RELEASE SAVEPOINT" not in db.log
    assert db.log[-1] == "ROLLBACK TO SAVEPOINT"
    assert bounds == [typo.LOOKUP_BOUND_MS, None] * 4, "its own bound, then the request's again"
    near = {"word": "stnoe", "limit": typo.CANDIDATES}
    assert db.params == [{"contains": "%stnoe%"}, near, {**near, "first": "s", "after": "t"}, near]
    assert typo.LOOKUP_BOUND_MS == 150


async def test_no_name_near_is_an_answer_of_its_own(bounds):
    assert await route._search_typo_names(_DB(), "zzqxv", None) == ([], False, True)
    assert await route._search_typo_names(_DB(titled=True), "winner", None) == ([], True, True)


async def test_a_name_two_reads_hold_is_listed_once(bounds):
    db = _DB(names=["avery stowe"], by_letter=["stowe", "avery stowe"], aliases=["stowe", "stone"])
    read = await route._search_typo_names(db, "stnoe", None)
    assert read.names == ["avery stowe", "stowe", "stone"]


async def test_the_registry_is_not_asked_for_a_word_the_names_so_far_hold_whole(bounds):
    """A known word is never changed, so nothing the registry holds could matter."""
    db = _DB(names=["stone harbor gulls"], by_letter=["stonne"], aliases=["avery stone"])
    read = await route._search_typo_names(db, "stone", None)
    assert db.asked == [TITLES, NAMES]
    assert read == (["stone harbor gulls"], False, True), "whole: every read that was asked"
    partly = _DB(names=["stonewall gulls"], by_letter=["stone"], aliases=["avery stone"])
    read = await route._search_typo_names(partly, "stone", None)
    assert partly.asked == [TITLES, NAMES, BY_LETTER], "a longer word that holds it is not it"
    assert read == (["stonewall gulls", "stone"], False, True)
    neither = _DB(names=["stonewall gulls"], by_letter=["stones"], aliases=["avery stone"])
    await route._search_typo_names(neither, "stone", None)
    assert neither.asked == ALL_READS


def test_the_names_of_one_letter_are_a_range_of_the_ordinary_index():
    assert typo.letter_range("gramys") == ("g", "h")
    assert typo.letter_range("avry") == ("a", "b")
    assert typo.letter_range("0x") == ("0", "1")
    assert typo.letter_range("9ers") == ("9", "a"), "after the digits come the letters"
    assert typo.letter_range("zeta") == ("z", "z" * 16), "letters only: how a database orders a sign varies"
    for word in ("gramys", "zeta", "9ers", "avry"):
        first, after = typo.letter_range(word)
        assert first <= word < after


async def test_with_no_time_left_nothing_is_read(bounds, caplog):
    db = _DB(names=["avery stone"])
    skipped: set[str] = set()
    assert await route._search_typo_names(db, "stnoe", time.monotonic() - 1, skipped) is None
    assert db.log == [] and bounds == []
    for read in ALL_READS:
        assert f"part={read} reason=shed" in caplog.text
    assert skipped == set(ALL_READS)


@pytest.mark.parametrize("cut", ALL_READS)
@pytest.mark.parametrize(
    "failure, reason",
    [(CUT_OFF, "budget_exceeded"), (ValueError("no such operator"), "error")],
    ids=["cut off", "failed"],
)
async def test_a_read_that_is_cut_off_or_fails_costs_only_itself(
    bounds, caplog, cut, failure, reason
):
    """THE fault of #16893. One statement was cut off in production, and the names the
    other tables held went with it."""
    db = _DB(
        titled=True,
        names=["stowe harbor gulls"],
        by_letter=["stowe"],
        aliases=["avery stone"],
        fail={cut: failure},
    )
    skipped: set[str] = set()
    read = await route._search_typo_names(db, "stnoe", time.monotonic() + 10, skipped)
    assert read is not None and read.whole is False
    assert read.in_title is (None if cut == TITLES else True), "no answer is not 'in no title'"
    held = ((NAMES, "stowe harbor gulls"), (BY_LETTER, "stowe"), (ALIASES, "avery stone"))
    assert read.names == [name for part, name in held if part != cut]
    assert db.asked == ALL_READS, "the reads after it are still asked"
    assert db.log.count("ROLLBACK TO SAVEPOINT") == 4 and db.log[-1] == "ROLLBACK TO SAVEPOINT"
    assert bounds == [typo.LOOKUP_BOUND_MS, None] * 4, "the request's own bound is put back"
    assert caplog.text.count("search_partial_part") == 1
    assert f"part={cut} reason={reason}" in caplog.text, "said under the read's own name"
    assert "stnoe" not in caplog.text, "never the search text"
    assert skipped == {cut}


async def test_when_no_read_answers_nothing_is_known_of_the_word(bounds):
    db = _DB(fail=dict.fromkeys(ALL_READS, CUT_OFF))
    assert await route._search_typo_names(db, "stnoe", None) is None


async def test_a_read_that_gave_no_answer_is_not_asked_again_in_the_same_search(bounds, caplog):
    """One read that cannot finish costs a search its bound once, not once a word."""
    db = _DB(names=["avery stone"], fail={ALIASES: CUT_OFF})
    health: dict = {}
    fixed = await route._search_typo_correction(db, "avry stnoe quillfeather", None, health=health)
    assert fixed == "avery stone quillfeather"
    assert db.asked.count(ALIASES) == 1 and db.asked.count(NAMES) == 3
    assert db.asked.count(BY_LETTER) == 3, "a read that answers is asked for every word"
    assert caplog.text.count(f"part={ALIASES}") == 1
    assert health == {"unverified": True}, "a look-up that lost a read is not known to be whole"


# --- what the reads are worth when one is missing -----------------------------------------------------


def _reads(answers: dict):
    """`_search_typo_names` answering from a table: word -> (names, in_title, whole) or None."""

    async def read(_db, word, _deadline, _skipped=None):
        answer = answers[word]
        return None if answer is None else route._TypoWord(*answer)

    return read


async def test_whole_reads_correct_the_word_and_say_nothing_of_health(monkeypatch):
    monkeypatch.setattr(route, "_search_typo_names", _reads({"avry": (["avery stone"], False, True)}))
    health: dict = {}
    assert await route._search_typo_correction(None, "avry", None, health=health) == "avery"
    assert health == {}


async def test_a_word_no_read_answered_no_longer_ends_the_look_up(monkeypatch):
    """`duke march madnes` the night #16893 was filed: the look-up of its first word was cut off, and
    the nickname, which needs no read, was not corrected either."""
    answers = {"avry": None, "stnoe": (["avery stone"], False, True)}
    monkeypatch.setattr(route, "_search_typo_names", _reads(answers))
    health: dict = {}
    fixed = await route._search_typo_correction(None, "avry march madnes", None, health=health)
    assert fixed == "avry march madness", "the nickname is put right, the unread word kept"
    assert health == {"unverified": True}
    assert await route._search_typo_correction(None, "avry stnoe", None) == "avry stone"
    assert await route._search_typo_correction(None, "avry", None) is None


async def test_the_names_that_were_read_correct_the_word_when_the_registry_was_cut_off(monkeypatch):
    answers = {"avry": (["avery stone"], False, False)}
    monkeypatch.setattr(route, "_search_typo_names", _reads(answers))
    health: dict = {}
    assert await route._search_typo_correction(None, "avry", None, health=health) == "avery"
    assert health == {"unverified": True}


async def test_a_word_whose_title_read_gave_no_answer_is_kept_as_typed(monkeypatch):
    """Not known to be in no title. A word an open market's title holds is never changed."""
    answers = {"avry": (["avery stone"], None, False), "stnoe": (["avery stone"], False, True)}
    monkeypatch.setattr(route, "_search_typo_names", _reads(answers))
    health: dict = {}
    assert await route._search_typo_correction(None, "avry", None, health=health) is None
    assert health == {"unverified": True}
    assert await route._search_typo_correction(None, "avry stnoe", None) == "avry stone"


async def test_a_word_the_read_found_in_an_open_markets_title_is_kept(monkeypatch):
    """The reads answer two things: the names near the word, and whether an open market's
    title holds the word as typed. The second one keeps the word."""
    answers = {
        "avry": (["avery stone"], False, True),
        "stnoe": (["avery stone"], True, True),
    }
    monkeypatch.setattr(route, "_search_typo_names", _reads(answers))
    assert await route._search_typo_correction(None, "stnoe", None) is None
    assert await route._search_typo_correction(None, "avry stnoe", None) == "avery stnoe"


async def test_a_one_word_nickname_is_put_right_when_no_name_read_answered(monkeypatch):
    """`oscrs` that same night. The nickname needs no name read: only the title read's no."""
    from app.utils.cu_entity_search import TOPIC_WORDINGS

    assert ("oscars",) in TOPIC_WORDINGS
    monkeypatch.setattr(route, "_search_typo_names", _reads({"oscrs": ([], False, False)}))
    health: dict = {}
    assert await route._search_typo_correction(None, "oscrs", None, health=health) == "oscars"
    assert health == {"unverified": True}
    monkeypatch.setattr(route, "_search_typo_names", _reads({"oscrs": ([], None, False)}))
    assert await route._search_typo_correction(None, "oscrs", None) is None, "title not known"
    monkeypatch.setattr(route, "_search_typo_names", _reads({"oscrs": None}))
    assert await route._search_typo_correction(None, "oscrs", None) is None, "nothing known"


async def test_a_nickname_alone_sends_no_statement(monkeypatch):
    async def never(*_a):
        raise AssertionError("a nickname needs no read")

    monkeypatch.setattr(route, "_search_typo_names", never)
    assert await route._search_typo_correction(None, "march madnes", None) == "march madness"


def test_holding_a_word_is_holding_it_whole():
    assert typo.holds_word("stone", ["Avery Stone", "stonewall gulls"])
    assert not typo.holds_word("stone", ["stonewall gulls", "avery stones"])
    assert not typo.holds_word("stone", [])


def test_each_statement_asks_names_on_the_left_and_never_takes_text_into_itself():
    titled, names, aliases = typo.TITLED_SQL, typo.NAMES_SQL, typo.ALIAS_NAMES_SQL
    by_letter = typo.ALIAS_NAMES_BY_LETTER_SQL
    assert "ILIKE :contains" in titled and "status = 'open'" in titled
    assert "SELECT EXISTS" in titled, "one row always, so no title is not no answer"
    assert names.count("name %> :word") == 2 and "LIMIT :limit" in names
    assert "FROM teams" in names and "FROM open_futures_outcomes" in names
    assert "entity_aliases" not in names + titled, "the read that may have no index is alone"
    assert "FROM futures_outcomes" not in names, "never every outcome there ever was"
    assert "alias_norm %> :word" in aliases and "LIMIT :limit" in aliases
    assert "teams" not in aliases and "futures_" not in aliases
    assert ":first" not in aliases, "the whole registry, which is why it may not finish"
    assert "alias_norm >= :first AND alias_norm < :after AND alias_norm %> :word" in by_letter
    assert "lower(" not in by_letter and "LIKE" not in by_letter, "a plain range of the index"
    for statement in (titled, names, by_letter, aliases):
        assert "%s" not in statement and "{" not in statement and "format(" not in statement
    assert typo.READ_SETTINGS_SQL == (
        "SET LOCAL pg_trgm.word_similarity_threshold = 0.3",
        "SET LOCAL plan_cache_mode = force_custom_plan",
    )
    assert ALL_READS == [
        "typo_titles",
        "typo_names",
        "typo_alias_names_by_letter",
        "typo_alias_names",
    ], "the names the log counts each read under"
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
