"""Search by the thing a market is about: what the helper promises (#14073, #13897).

The promises come from the reviews on #14073. A row the page already shows never moves
or disappears; a title match never falls behind an option-only match, blank or not;
the full competition and the main league come before their narrower cousins; a read
that runs past its bound costs only itself.

The statement itself is run by ``scripts/evals/entity_search_replay.py`` against a real
Postgres 17. Here its text is pinned to the index it needs.
"""

from __future__ import annotations

import asyncio
import itertools
import json
import random
import re
from types import SimpleNamespace

import pytest

from app.utils import cu_entity_search as search
from app.utils.cu_entity_search import (
    OPTION_ENTITY_MATCH,
    OPTION_WORD_MATCH,
    TITLE_ENTITY_MATCH,
    TITLE_MATCH,
    EntityHit,
    append_entity_rows,
    fill_page,
    fill_page_by_words,
    find_entity_markets,
    names_to_try,
    offer_rows,
    provenance_of,
    rank_hits,
)


def hit(market_id: int, title: str, provenance: str = OPTION_ENTITY_MATCH, **more) -> EntityHit:
    return EntityHit(market_id=market_id, title=title, entity_id=7, provenance=provenance, **more)


def ids(hits) -> list[int]:
    return [h.market_id for h in hits]


# --- which names are tried -------------------------------------------------------------


def tried(query: str) -> dict[str, tuple[str, ...]]:
    return {t.name: t.rest for t in names_to_try(query)}


def test_every_run_of_words_is_tried_longest_first_with_the_others_asked_of_the_title():
    tries = names_to_try("Avery Stone Harbor Cup")
    assert tries[0].name == "avery stone harbor cup" and tries[0].rest == ()
    sizes = [t.name.count(" ") + 1 for t in tries]
    assert sizes == sorted(sizes, reverse=True)
    assert tried("Avery Stone Harbor Cup")["avery stone"] == (r"\m(harbor)", r"\m(cup)")
    spans = {t.name: (t.starts, t.ends) for t in tries}
    assert spans["avery stone"] == (0, 1) and spans["harbor cup"] == (2, 3)
    assert "avery harbor" not in tried("Avery Stone Harbor Cup"), "only words that stand together"


@pytest.mark.parametrize(
    "typed",
    ["Peñarol", "penarol", "  PEÑAROL?! ", "'Peñarol'"],
    ids=["accent", "plain", "noise", "quoted"],
)
def test_a_name_is_keyed_the_way_the_registry_keys_it(typed):
    assert list(tried(typed)) == ["penarol"]


def test_filler_is_not_a_name_and_not_asked_of_the_title():
    names = tried("who will Avery Stone vs the odds")
    assert names["avery stone"] == ()
    assert not {"who", "will", "the", "vs", "odds", "who will"} & set(names)
    assert names_to_try("who will the") == ()


def test_filler_inside_a_name_stays_in_it():
    tries = {t.name: t for t in names_to_try("isle of the north")}
    assert tries["isle of the north"].shown == "Isle of the North"


def test_the_letter_a_possessive_leaves_is_not_asked_of_the_title():
    assert tried("Acme's merger")["acme"] == (r"\m(merger)",)


def test_a_topic_word_also_accepts_the_word_search_already_treats_as_the_same():
    (pattern,) = tried("avery champion")["avery"]
    assert pattern == r"\m(champion|winner)"


def test_a_sentence_is_not_looked_up():
    assert names_to_try("") == () and names_to_try("?!") == ()
    assert names_to_try(" ".join(f"word{i}" for i in range(search.MAX_QUERY_WORDS + 1))) == ()
    longest = names_to_try(" ".join(f"word{i}" for i in range(search.MAX_QUERY_WORDS)))
    assert longest and all(t.name.count(" ") < search.MAX_NAME_WORDS for t in longest)
    assert all(len(t.rest) <= search.MAX_OTHER_WORDS for t in longest)


def test_the_patterns_hold_nothing_a_reader_could_inject():
    for t in names_to_try(r"avery .* \m(x) %_ 'stone'; drop"):
        assert re.fullmatch(r"[a-z0-9 ]+", t.name)
        assert all(re.fullmatch(r"\\m\([a-z0-9 |]+\)", p) for p in t.rest)


# --- how a market was matched ----------------------------------------------------------


@pytest.mark.parametrize(
    "title,in_title,expected",
    [
        ("Will Ford cut prices?", True, TITLE_MATCH),
        ("Will FORD's sales rise?", False, TITLE_MATCH),
        ("Will Stafford retire?", False, OPTION_ENTITY_MATCH),
        ("Will the Dearborn carmaker cut prices?", True, TITLE_ENTITY_MATCH),
        ("Best-selling carmaker of 2027", False, OPTION_ENTITY_MATCH),
    ],
)
def test_provenance_is_read_on_whole_words(title, in_title, expected):
    assert provenance_of("ford", title, in_title=in_title) == expected


# --- the order of the new rows ---------------------------------------------------------

BLANK_TITLE = hit(1, "Will Avery Stone win above ___ games?", TITLE_MATCH, market_tier=5, volume=1)
OTHER_NAME = hit(2, "Will the Harbor captain retire?", TITLE_ENTITY_MATCH, market_tier=5, volume=2)
BUSY_OPTIONS = [
    hit(10 + i, f"Harbor Cup {2030 + i} winner", market_tier=1, volume=9e6 + i) for i in range(10)
]


def test_a_title_match_is_never_behind_an_option_match_even_with_a_blank_in_it():
    rows = [*BUSY_OPTIONS, OTHER_NAME, BLANK_TITLE]
    for seed in range(40):
        random.Random(seed).shuffle(rows)
        order = ids(rank_hits("avery stone", rows))
        assert order[:2] == [1, 2]
        assert len(order) == 12


def test_a_blank_goes_behind_a_clean_title_of_the_same_kind():
    clean = hit(3, "Will Avery Stone win the Harbor Cup?", TITLE_MATCH, market_tier=5, volume=0)
    assert ids(rank_hits("avery stone", [BLANK_TITLE, clean])) == [3, 1]


@pytest.mark.parametrize(
    "narrow", ["Eastern Conference winner", "Preseason winner", "Central Division winner"]
)
def test_the_whole_competition_comes_before_a_slice_nobody_asked_for(narrow):
    whole, part = hit(4, "Harbor League winner", volume=1), hit(
        5, f"Harbor League {narrow}", volume=9
    )
    assert ids(rank_hits("avery stone", [part, whole])) == [4, 5]
    asked = narrow.split()[0].lower() if "Pre" in narrow else narrow.lower().replace(" winner", "")
    assert ids(rank_hits(f"avery stone {asked}", [part, whole])) == [
        5,
        4,
    ], "asked for, so by volume"


@pytest.mark.parametrize(
    "cousin",
    [
        hit(6, "WNBA champion", volume=9),
        hit(6, "Women's Pro Basketball champion", volume=9),
        hit(6, "Champion", volume=9, external_id="KXWNBA-27"),
    ],
    ids=["league word", "venue's wording", "ticker"],
)
def test_the_main_league_comes_before_its_cousin_unless_the_cousin_was_named(cousin):
    main = hit(8, "NBA champion", volume=1, external_id="KXNBA-27")
    assert ids(rank_hits("avery stone", [cousin, main])) == [8, 6]
    assert ids(rank_hits("avery stone wnba", [cousin, main])) == [6, 8]


def test_the_order_is_the_same_whatever_order_the_rows_arrive_in():
    rows = [
        BLANK_TITLE,
        OTHER_NAME,
        hit(20, "Harbor Cup winner", market_tier=None, volume=5),
        hit(21, "Harbor Cup winner", market_tier=2, volume=5),
        hit(22, "Harbor Cup winner", market_tier=2, volume=5),
        hit(23, "Harbor Cup winner", market_tier=2, volume=6),
    ]
    orders = {tuple(ids(rank_hits("avery stone", p))) for p in itertools.permutations(rows)}
    assert orders == {(1, 2, 23, 21, 22, 20)}


def test_a_market_matched_twice_is_shown_once_in_its_best_role():
    twice = [hit(1, BLANK_TITLE.title), BLANK_TITLE, hit(30, "Harbor Cup winner", volume=99)]
    ranked = rank_hits("avery stone", twice)
    assert ids(ranked) == [1, 30] and ranked[0].provenance == TITLE_MATCH


# --- the page keeps what it had --------------------------------------------------------


def rows_for(*market_ids: int) -> list[SimpleNamespace]:
    return [SimpleNamespace(id=i) for i in market_ids]


def test_the_old_page_is_the_front_of_the_new_one_in_every_case():
    for seed in range(300):
        rnd = random.Random(seed)
        old = rnd.sample(range(1, 60), rnd.randint(0, 14))
        found = rnd.sample(range(1, 60), rnd.randint(0, 25))
        hits = [hit(i, "t") for i in found]
        page = append_entity_rows(rows_for(*old), rows_for(*reversed(found)), hits, page=10)
        shown = ids_of(page)
        assert shown[: len(old)] == old, "nothing shown today moves or drops out"
        assert len(shown) == len(set(shown)), "nothing is shown twice"
        assert len(shown) <= max(10, len(old)), "only free slots are filled"
        assert shown[len(old) :] == [i for i in found if i not in old][: max(0, 10 - len(old))]


def ids_of(rows) -> list[int]:
    return [r.id for r in rows]


def test_a_refused_row_gives_its_slot_to_the_next_and_a_full_page_asks_nothing():
    asked: list[int] = []

    def admit(row) -> bool:
        asked.append(row.id)
        return row.id != 11

    hits = [hit(i, "t") for i in (11, 12, 13)]
    page = append_entity_rows(rows_for(1, 2), rows_for(13, 12, 11), hits, page=3, admit=admit)
    assert ids_of(page) == [1, 2, 12]
    assert asked == [11, 12], "13 is not judged: the page was full"


def test_a_market_that_could_not_be_loaded_is_skipped():
    hits = [hit(11, "t"), hit(12, "t")]
    assert ids_of(append_entity_rows([], rows_for(12), hits, page=10)) == [12]


# --- the read --------------------------------------------------------------------------


class Cancelled(Exception):
    sqlstate = "57014"


class FakeSession:
    """Answers the three statements in turn and records what was done around them."""

    def __init__(self, rows=(), fails: BaseException | None = None, fails_on: int = 2):
        self.rows, self.fails, self.fails_on = list(rows), fails, fails_on
        self.calls: list[tuple[str, dict]] = []
        self.ended: list[str] = []

    async def begin_nested(self):
        self.ended.append("open")
        return SimpleNamespace(commit=self._end("commit"), rollback=self._end("rollback"))

    def _end(self, how):
        async def end():
            self.ended.append(how)

        return end

    async def execute(self, statement, params):
        self.calls.append((str(statement), params))
        if self.fails and len(self.calls) == self.fails_on:
            raise self.fails
        first = SimpleNamespace(bound="7s", jit="on")
        return SimpleNamespace(one=lambda: first, all=lambda: self.rows)


def db_row(market_id, name="Harbor Cup winner", *, in_title=False, volume=1, tier=2):
    return SimpleNamespace(
        entity_id=7,
        matched_name="avery stone",
        id=market_id,
        name=name,
        external_id="X",
        market_tier=tier,
        volume=volume,
        in_title=in_title,
    )


async def test_a_full_page_and_an_empty_query_read_nothing():
    session = FakeSession()
    assert (await find_entity_markets(session, "avery stone", room=0)).state == "no_room"
    assert (await find_entity_markets(session, "who will", room=5)).state == "nothing_to_look_up"
    assert session.calls == [] and session.ended == []


async def test_what_was_found_comes_back_best_first_and_the_settings_are_put_back():
    session = FakeSession(
        [db_row(5, volume=9), db_row(6, "Will Avery Stone retire?", in_title=True), db_row(7)]
    )
    found = await find_entity_markets(session, "Avery Stone", held=[9, 4, 9], room=3)
    assert found.state == "found" and found.market_ids == [6, 5, 7]
    assert [h.provenance for h in found.hits] == [TITLE_MATCH] + [OPTION_ENTITY_MATCH] * 2
    set_bound, read, put_back = session.calls
    assert set_bound[1] == {"budget": str(search.ENTITY_SEARCH_BUDGET_MS)}
    assert "set_config('jit', 'off', true)" in set_bound[0]
    assert put_back[1] == {"bound": "7s", "jit": "on"}
    assert read[1]["held"] == [4, 9]
    assert read[1]["per_entity"] == 3 + search.SPARE_ROWS
    assert json.loads(read[1]["wanted"])[0] == {
        "name": "avery stone",
        "shown": "Avery Stone",
        "starts": 0,
        "ends": 1,
        "rest": [],
    }
    assert session.ended == ["open", "commit"]


async def test_a_widely_listed_thing_brings_no_more_than_the_page_can_use():
    session = FakeSession([db_row(i) for i in range(1, 80)])
    found = await find_entity_markets(session, "avery stone", room=3)
    assert found.market_ids == list(range(1, 3 + search.SPARE_ROWS + 1))


@pytest.mark.parametrize(
    "rows,state", [([], "unknown_name"), ([db_row(None)], "no_open_market")], ids=["name", "market"]
)
async def test_an_empty_answer_says_which_kind_of_empty_it_is(rows, state):
    found = await find_entity_markets(FakeSession(rows), "avery stone", room=3)
    assert found.state == state and found.hits == ()


async def test_a_read_past_its_bound_costs_only_itself():
    session = FakeSession(fails=Cancelled())
    found = await find_entity_markets(session, "avery stone", room=3, budget_ms=0)
    assert found.state == "budget_exceeded" and found.hits == ()
    assert session.ended == ["open", "rollback"]
    assert session.calls[0][1] == {"budget": "1"}, "0 would mean no limit at all"


async def test_a_real_error_is_not_called_a_timeout_and_logs_no_search_text(caplog):
    session = FakeSession(fails=RuntimeError("bad column [parameters: avery stone]"))
    found = await find_entity_markets(session, "avery stone", room=3)
    assert found.state == "failed" and session.ended == ["open", "rollback"]
    assert "RuntimeError" in caplog.text and "avery" not in caplog.text


async def test_a_reader_who_leaves_is_not_turned_into_an_answer():
    session = FakeSession(fails=asyncio.CancelledError())
    with pytest.raises(asyncio.CancelledError):
        await find_entity_markets(session, "avery stone", room=3)


# --- the one call a route makes ----------------------------------------------------------


class PageSession(FakeSession):
    """The three statements of the read, then the page's own statement for the rows."""

    def __init__(self, rows, loaded, **more):
        super().__init__(rows, **more)
        self.loaded = loaded

    async def execute(self, statement, params=None):
        if params is not None:
            return await super().execute(statement, params)
        self.calls.append((statement, {}))
        if self.fails and len(self.calls) == self.fails_on:
            raise self.fails
        return SimpleNamespace(
            scalars=lambda: SimpleNamespace(unique=lambda: SimpleNamespace(all=lambda: self.loaded))
        )


async def fill(session, *, old=(1, 2), page=4, admit=lambda row: True):
    filled, found = await fill_page(
        session, "avery stone", rows_for(*old), page=page, rows_by_id=tuple, admit=admit
    )
    return ids_of(filled), found


async def test_the_route_makes_one_call_and_gets_its_page_back_longer():
    read = [db_row(5, volume=9), db_row(6, "Will Avery Stone retire?"), db_row(7)]
    session = PageSession(read, rows_for(7, 5, 6))
    assert (await fill(session, admit=lambda row: row.id != 5))[0] == [1, 2, 6, 7]
    assert session.calls[1][1]["held"] == [1, 2]
    assert session.calls[-1][0] == (6, 5, 7), "the page's own statement loads them, by id"
    assert session.ended == ["open", "commit"] * 2


async def test_a_full_page_comes_back_as_it_was_and_nothing_is_read():
    session = PageSession([], [])
    page, found = await fill(session, old=(3, 2, 1), page=3)
    assert page == [3, 2, 1] and found.state == "no_room" and session.calls == []


@pytest.mark.parametrize("fails_on", [2, 4], ids=["the read", "loading the rows"])
async def test_a_cut_off_on_either_statement_leaves_the_page_alone(fails_on):
    session = PageSession([db_row(5)], rows_for(5), fails=Cancelled(), fails_on=fails_on)
    page, found = await fill(session)
    assert page == [1, 2] and found.state == "budget_exceeded"
    assert session.ended[-1] == "rollback"


# --- markets a route found by words alone ----------------------------------------------

CUP = "Harbor Cup champion"


def worded(*market_ids: int) -> list[EntityHit]:
    return [hit(m, f"{CUP} {m}", OPTION_WORD_MATCH, volume=m) for m in market_ids]


async def fill_by_words(session, hits, *, old=(1, 2), page=4, admit=lambda row: True):
    filled = await fill_page_by_words(
        session, "avery stone", rows_for(*old), hits, page=page, rows_by_id=tuple, admit=admit
    )
    return ids_of(filled)


async def test_markets_found_by_words_fill_the_free_slots_best_first():
    session = PageSession([], rows_for(5, 6, 7))
    assert await fill_by_words(session, worded(5, 6, 7)) == [1, 2, 7, 6]
    assert session.calls == [((7, 6, 5), {})], "one statement, the page's own, best first"
    assert session.ended == ["open", "commit"]


async def test_a_refused_one_gives_its_slot_to_the_next_and_a_held_one_is_not_loaded():
    session = PageSession([], rows_for(5, 6, 7))
    got = await fill_by_words(session, worded(1, 5, 6, 7), admit=lambda row: row.id != 7)
    assert got == [1, 2, 6, 5] and session.calls[0][0] == (7, 6, 5)


async def test_no_more_are_loaded_than_the_page_can_use_and_refuse():
    many = worded(*range(10, 60))
    session = PageSession([], rows_for(*range(10, 60)))
    await fill_by_words(session, many)
    assert len(session.calls[0][0]) == 2 + search.SPARE_ROWS


@pytest.mark.parametrize(
    "old, hits", [((3, 2, 1, 0), worded(5)), ((1, 2), []), ((1, 2), worded(1, 2))]
)
async def test_a_full_page_or_nothing_new_sends_no_statement(old, hits):
    session = PageSession([], rows_for(5))
    assert await fill_by_words(session, hits, old=old) == list(old) and session.calls == []


async def test_a_loading_that_is_cut_off_leaves_the_page_alone():
    session = PageSession([], rows_for(5), fails=Cancelled(), fails_on=1)
    assert await fill_by_words(session, worded(5)) == [1, 2]
    assert session.ended == ["open", "rollback"]


def test_a_tied_market_comes_before_any_found_by_words():
    by_word = hit(1, CUP, OPTION_WORD_MATCH, market_tier=1, volume=1e9)
    tied = hit(2, "Harbor Cup: who is in the final?", OPTION_ENTITY_MATCH, market_tier=5)
    assert ids(rank_hits("avery stone harbor cup", [by_word, tied])) == [2, 1]


# --- a search that names a topic by its nickname -----------------------------------------

HOOPS = "Men's 2030 College Basketball Champion"
SEEDS = "NCAA Tournament 2030: top seeds"
FOUR = "NCAA Tournament 2030: Team to advance to the Final Four"
ACC = "College Basketball Men's ACC Championship Game Qualifiers"
WEEK = "College Basketball (M): Top 5 Ranked Teams on Jan 11 AP Poll"


def titles_for(query: str, *titles: str) -> list[str]:
    """Best first. The later a title is handed in, the more volume it has."""
    hits = [hit(n, t, volume=n) for n, t in enumerate(titles, 1)]
    return [h.title for h in rank_hits(query, hits)]


@pytest.mark.parametrize("nickname", ["march madness", "big dance", "ncaa tournament"])
def test_the_tournaments_own_boards_lead_the_rest_of_the_sport(nickname):
    got = titles_for(f"marlow {nickname}", HOOPS, FOUR, SEEDS, ACC, WEEK)
    assert got == [HOOPS, SEEDS, FOUR, ACC, WEEK]
    assert titles_for(f"{nickname} marlow", HOOPS, FOUR, SEEDS, ACC, WEEK) == got


def test_asked_for_the_final_four_its_board_leads():
    assert titles_for("marlow final four", HOOPS, SEEDS, FOUR, WEEK) == [FOUR, SEEDS, HOOPS, WEEK]


def test_championship_is_not_champion():
    assert titles_for("marlow march madness", HOOPS, ACC) == [HOOPS, ACC]


def test_one_days_slice_is_last_unless_its_month_was_typed():
    assert titles_for("marlow march madness", ACC, WEEK) == [ACC, WEEK]
    assert titles_for("marlow march madness jan", ACC, WEEK) == [WEEK, ACC]
    assert titles_for("january marlow march madness", ACC, WEEK) == [WEEK, ACC]
    # "Marlow" starts like a month and "march" is the nickname's own word.
    spring = WEEK.replace("Jan 11", "Mar 1")
    assert titles_for("marlow march madness", ACC, spring) == [ACC, spring]


@pytest.mark.parametrize("query", ["marlow", "marlow college basketball", "marlow champion"])
def test_a_search_with_no_nickname_is_ordered_as_it_was(query):
    """No topic rule applies: volume decides, the week's included."""
    assert titles_for(query, HOOPS, ACC, WEEK)[0] == WEEK


@pytest.mark.parametrize("nickname", sorted(" ".join(words) for words in search.TOPIC_LEADS))
@pytest.mark.parametrize("ending", ["?", ",", ".", "!", " ?", "?!"])
@pytest.mark.parametrize("matched", [OPTION_WORD_MATCH, OPTION_ENTITY_MATCH])
def test_the_same_search_with_punctuation_is_ordered_the_same(nickname, ending, matched):
    """A final question mark, comma or period put the week's slice over the board."""
    board = hit(1, HOOPS + ": Final Four", matched, volume=1)
    week = hit(2, WEEK, matched, volume=9)
    plain = ids(rank_hits(f"marlow {nickname}", [week, board]))
    assert plain == [1, 2]
    assert ids(rank_hits(f"marlow {nickname}{ending}", [week, board])) == plain
    assert ids(rank_hits(f"Marlow, {nickname.title()}{ending}", [week, board])) == plain


@pytest.mark.parametrize("typed", ["jan.", "jan,", "january?", "Jan. 11?"])
def test_a_month_typed_with_punctuation_is_still_asked_for(typed):
    assert titles_for(f"marlow march madness {typed}", ACC, WEEK) == [WEEK, ACC]
    assert titles_for(f"marlow march madness, {typed}", ACC, WEEK) == [WEEK, ACC]


# --- a slot the page takes back goes to the next row ---------------------------------------


async def seat(old, offered_ids, *, page=4, refuse=(), admit=lambda row: True, say=None):
    """Offer rows by id, best first; ``refuse`` is what the page's later say sends away."""
    asked: list[tuple[list[int], list[int]]] = []

    async def settle(so_far, offered):
        asked.append((ids_of(so_far), ids_of(offered)))
        return [row for row in offered if row.id not in refuse]

    hits = [hit(m, f"{CUP} {m}") for m in offered_ids]
    out = await offer_rows(
        rows_for(*old),
        rows_for(*reversed(offered_ids)),
        hits,
        page=page,
        admit=admit,
        settle=say if say is not None else settle,
    )
    return ids_of(out), asked


async def test_the_next_row_takes_the_slot_of_one_sent_away():
    assert await seat((1, 2, 3), (5, 6), refuse={5}) == (
        [1, 2, 3, 6],
        [([1, 2, 3], [5]), ([1, 2, 3], [6])],
    )


async def test_rows_are_offered_only_as_far_as_there_are_slots():
    got, asked = await seat((1, 2), (5, 6, 7, 8), refuse={6})
    assert got == [1, 2, 5, 7]
    assert asked == [([1, 2], [5, 6]), ([1, 2, 5], [7])], "8 is never offered: the page is full"


async def test_when_every_row_is_sent_away_the_page_is_what_it_was():
    got, asked = await seat((1, 2, 3), (5, 6, 7), refuse={5, 6, 7})
    assert got == [1, 2, 3] and [offered for _so_far, offered in asked] == [[5], [6], [7]]


async def test_a_row_the_page_will_not_admit_is_never_settled():
    got, asked = await seat((1, 2, 3), (5, 6), admit=lambda row: row.id != 5)
    assert got == [1, 2, 3, 6] and asked == [([1, 2, 3], [6])]


async def test_a_full_page_or_no_rows_settles_nothing():
    assert await seat((1, 2, 3, 4), (5,)) == ([1, 2, 3, 4], [])
    assert await seat((1, 2), ()) == ([1, 2], [])
    assert await seat((1, 2), (1, 2)) == ([1, 2], []), "a row already held is not offered"


class _Page:
    """A page whose rows 5 and 6 are a pair: beside either, the other is not admitted."""

    def __init__(self, refuse=(), also=lambda shown, row: True):
        self.shown: list[int] = []
        self.refuse = set(refuse)
        self.also = also
        self.asked: list[int] = []
        self.rounds: list[list[int]] = []

    def admit(self, row) -> bool:
        self.asked.append(row.id)
        pair = {5: 6, 6: 5}.get(row.id)
        if pair in self.shown or not self.also(self.shown, row):
            return False
        self.shown.append(row.id)
        return True

    async def settle(self, so_far, offered):
        self.rounds.append(ids_of(offered))
        cut = next((at for at, row in enumerate(offered) if row.id in self.refuse), len(offered))
        del self.shown[len(self.shown) - len(offered) + cut :]
        return offered[:cut]


async def seat_pair(old, offered_ids, *, page, **more):
    made = _Page(**more)
    hits = [hit(m, f"{CUP} {m}") for m in offered_ids]
    out = await offer_rows(
        rows_for(*old),
        rows_for(*reversed(offered_ids)),
        hits,
        page=page,
        admit=made.admit,
        settle=made.settle,
    )
    return ids_of(out), made


@pytest.mark.parametrize("free", [1, 2, 3])
async def test_the_counterpart_is_asked_again_once_its_pair_is_sent_away(free):
    old = (1, 2, 3)
    got, _made = await seat_pair(old, (5, 6), page=len(old) + free, refuse={5})
    assert got == [*old, 6]


@pytest.mark.parametrize("free, seated", [(1, [6]), (2, [6, 7]), (3, [6, 7])])
async def test_and_the_row_behind_the_pair_keeps_its_place_behind_it(free, seated):
    """Rank order: 6 before 7, though 7 was let in beside 5 and 6 was not."""
    old = (1, 2, 3)
    got, made = await seat_pair(old, (5, 6, 7), page=len(old) + free, refuse={5})
    assert got == [*old, *seated]
    if free > 1:
        assert made.rounds == [[5, 7], [6, 7][:free]], "7 is offered again, after 6"


async def test_a_row_let_in_beside_one_sent_away_is_judged_again_without_it():
    """7 may sit beside 5 and not beside 6. With 5 gone, 6 comes first and 7 gives way."""
    got, _made = await seat_pair(
        (1, 2),
        (5, 6, 7, 8),
        page=5,
        refuse={5},
        also=lambda shown, row: not (row.id == 7 and 6 in shown),
    )
    assert got == [1, 2, 6, 8]


async def test_the_rows_before_the_one_sent_away_are_not_asked_again():
    got, made = await seat_pair((1,), (4, 5, 6, 7), page=4, refuse={5})
    assert got == [1, 4, 6, 7]
    assert made.asked == [4, 5, 6, 7, 6, 7], "4 and 5 once; 6 and 7 again, without 5"
    assert made.rounds == [[4, 5, 7], [6, 7]]


async def test_a_row_turned_down_before_the_one_sent_away_is_not_asked_again():
    """4 was turned down before 7 was seated, so 7 leaving changes nothing for it."""
    got, made = await seat_pair((1,), (4, 7, 8), page=3, refuse={7}, also=lambda _s, r: r.id != 4)
    assert got == [1, 8] and made.asked == [4, 7, 8, 8]


async def test_a_row_turned_down_with_nothing_sent_away_is_not_asked_again():
    got, made = await seat_pair((1,), (5, 6, 7), page=4)
    assert got == [1, 5, 7] and made.asked == [5, 6, 7] and made.rounds == [[5, 7]]


async def test_a_later_say_that_keeps_a_row_behind_the_one_it_sends_away_seats_it_once():
    """The route keeps only the rows before; a `settle` that keeps more is still safe."""
    got, asked = await seat((1,), (5, 6, 7), page=4, refuse={5})
    assert got == [1, 6, 7]
    assert asked == [([1], [5, 6, 7])], "6 and 7 were kept, so neither is offered again"


async def test_a_market_listed_twice_is_offered_once():
    hits = [hit(5, f"{CUP} 5"), hit(5, f"{CUP} 5"), hit(7, f"{CUP} 7")]
    made = _Page()
    out = await offer_rows(
        rows_for(1), rows_for(5, 7), hits, page=4, admit=made.admit, settle=made.settle
    )
    assert ids_of(out) == [1, 5, 7] and made.asked == [5, 7]


async def test_with_no_later_say_the_rows_are_seated_as_before():
    hits = [hit(m, f"{CUP} {m}") for m in (5, 6, 7)]
    out = await offer_rows(rows_for(1, 2), rows_for(7, 6, 5), hits, page=4, admit=lambda r: True)
    assert ids_of(out) == [1, 2, 5, 6]


async def test_the_page_a_route_fills_passes_its_later_say_through():
    """`fill_page` and `fill_page_by_words` both: the route hands one `settle` to each."""

    async def settle(so_far, offered):
        return [row for row in offered if row.id != 5]

    session = PageSession([db_row(5, volume=9), db_row(6)], rows_for(5, 6))
    filled, found = await fill_page(
        session,
        "avery stone",
        rows_for(1, 2, 3),
        page=4,
        rows_by_id=tuple,
        admit=lambda row: True,
        settle=settle,
    )
    assert found.state == search.STATE_FOUND and ids_of(filled) == [1, 2, 3, 6]

    session = PageSession([], rows_for(5, 6))
    filled = await fill_page_by_words(
        session,
        "avery stone",
        rows_for(1, 2, 3),
        worded(5, 6),
        page=4,
        rows_by_id=tuple,
        admit=lambda row: True,
        settle=lambda so_far, offered: settle(so_far, [r for r in offered if r.id != 6]),
    )
    assert ids_of(filled) == [1, 2, 3], "6 is sent away first, then 5: both lookups refill"


def test_the_longest_nickname_at_a_place_is_the_one_read(monkeypatch):
    table = {("harbor",): (("bay",),), ("harbor", "cup"): (("bay", "trophy"),)}
    monkeypatch.setattr(search, "TOPIC_WORDINGS", table)
    assert search.topic_at(["harbor", "cup", "x"], 0) == (2, (("harbor", "cup"), ("bay", "trophy")))
    assert search.topic_at(["harbor", "x"], 0) == (1, (("harbor",), ("bay",)))
    assert search.topic_at(["x", "harbor"], 0) is None


# --- the statement and its index -------------------------------------------------------


def flat(sql: str) -> str:
    return " ".join(sql.split()).replace("m.", "")


def test_the_statement_and_the_index_read_the_ties_the_same_way():
    """That Postgres then uses it is checked in the Search recall gate, on a database."""
    ties = f"(market_metadata -> '{search.ENTITY_LINKS_METADATA_KEY}')"
    assert f"gin ({ties} jsonb_path_ops)" in search.ENTITY_LINKS_INDEX_SQL
    assert flat(search.ENTITY_MARKETS_SQL).count(ties) == 3
    assert "WHERE status = 'open'" in search.ENTITY_LINKS_INDEX_SQL
    assert "WHERE status = 'open'" in flat(search.ENTITY_MARKETS_SQL)
    assert "CONCURRENTLY IF NOT EXISTS" in search.ENTITY_LINKS_INDEX_SQL


def test_the_statement_reads_only_names_it_can_trust_and_markets_still_open():
    sql = flat(search.ENTITY_MARKETS_SQL)
    assert "a.alias_type = 'canonical' OR a.source LIKE :catalog_tag" in sql
    assert "e.external_ref IS NOT NULL" in sql
    assert "(resolution_date IS NULL OR resolution_date >= now())" in sql
    assert "id <> ALL (CAST(:held AS integer[]))" in sql
    assert "name ~* ALL (c.rest)" in sql
    assert not re.search(r"\b(insert|update|delete|create|drop)\b", sql.lower())
