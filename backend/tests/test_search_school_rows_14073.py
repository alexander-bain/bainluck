"""#14073: Search lists a school once per sport people follow it in, and never its catch-all copy.

``teams`` holds one row per sport for a school, all under one name, and ingest adds a row under
the sport's catch-all key (``basketball_other``) when it cannot place a fixture, often with
``(W)`` after the name. A search for a school showed its football row and the catch-all copy.
It now shows football, men's basketball and women's basketball, and the copy is gone.

Invented schools throughout. The routes are exercised on real PostgreSQL in
``tests/integration/test_search_recall_contract.py`` (the cases at its end).
"""

import inspect
from types import SimpleNamespace

import pytest

from app.routes import events as events_route
from app.routes import search as search_route
from app.utils import team_search_dedupe as dedupe
from app.utils.search_completions import CompletionCandidate, rank_catalog_completions

FOOTBALL, MENS, WOMENS = dedupe.SCHOOL_SPORT_KEYS
GULLS = "Harbor State Gulls"


def row(team_id, name, sport_key, **more):
    fields = {
        "slug": f"{name.lower().replace(' ', '-')}-{team_id}",
        "abbreviation": "HSG",
        "logo_url": None,
        "logo_url_small": None,
        "current_record": None,
        "alternate_names": [],
    }
    return SimpleNamespace(id=team_id, name=name, sport_key=sport_key, **{**fields, **more})


def drop(rows):
    kept = dedupe.drop_generic_copies_of_college_rows(
        rows, get_name=lambda r: r.name, get_sport_key=lambda r: r.sport_key
    )
    return [r.id for r in kept]


# --- the catch-all copy ----------------------------------------------------------------------


@pytest.mark.parametrize("suffix", ["(W)", "(Women)", "(w)", " (W) "])
def test_a_womens_catch_all_copy_gives_way_to_the_womens_college_row(suffix):
    rows = [row(1, GULLS, WOMENS), row(2, f"{GULLS} {suffix}", "basketball_other")]
    assert drop(rows) == [1]


def test_a_catch_all_copy_under_the_same_name_gives_way_to_the_mens_college_row():
    assert drop([row(1, GULLS, MENS), row(2, GULLS, "basketball_other")]) == [1]


def test_it_goes_whether_or_not_it_has_a_logo():
    """#14218's rule kept a copy that had a logo. On Search the college row is the one to show."""
    rows = [row(1, GULLS, WOMENS), row(2, f"{GULLS} (W)", "basketball_other", logo_url_small="x")]
    assert drop(rows) == [1]


@pytest.mark.parametrize(
    "rows",
    [
        # the women's copy, and only a men's row to stand for it
        [row(1, GULLS, MENS), row(2, f"{GULLS} (W)", "basketball_other")],
        # an unmarked copy, and only a women's row to stand for it
        [row(1, GULLS, WOMENS), row(2, GULLS, "basketball_other")],
        # another sport's catch-all
        [row(1, GULLS, MENS), row(2, GULLS, "baseball_other")],
        # another school
        [row(1, GULLS, MENS), row(2, "Harbor Gulls", "basketball_other")],
        # no college row at all
        [row(1, f"{GULLS} (W)", "basketball_other"), row(2, GULLS, "basketball_other")],
    ],
    ids=["womens copy, mens row", "plain copy, womens row", "other sport", "other school", "alone"],
)
def test_a_catch_all_row_nothing_stands_for_keeps_its_place(rows):
    assert drop(rows) == [1, 2]


def test_a_club_outside_college_is_never_dropped_by_name():
    """A catch-all "Quay Rovers" beside a league "Quay Rovers" can be another country's club."""
    rows = [row(1, "Quay Rovers", "soccer_epl"), row(2, "Quay Rovers", "soccer_other")]
    assert drop(rows) == [1, 2]
    pro = [
        row(1, "Quay City Gulls", "basketball_wnba"),
        row(2, "Quay City Gulls (W)", "basketball_other"),
    ]
    assert drop(pro) == [1, 2], "the women's pro copy is #14218's rule, with its logo test"


def test_names_are_compared_whole_apart_from_accents_and_punctuation():
    rows = [row(1, "St. Marlow's Rams", MENS), row(2, "St Marlows Rams", "basketball_other")]
    assert drop(rows) == [1]


def test_every_other_row_keeps_its_order_and_a_list_without_a_school_is_returned_as_it_is():
    rows = [
        row(5, "Quay Rovers", "soccer_epl"),
        row(2, f"{GULLS} (W)", "basketball_other"),
        row(4, GULLS, "lacrosse_ncaa"),
        row(1, GULLS, WOMENS),
        row(3, "", "basketball_other"),
    ]
    assert drop(rows) == [5, 4, 1, 3]
    plain = [row(1, "Quay Rovers", "soccer_epl"), row(2, "Quay Rovers (W)", "soccer_other")]
    assert (
        dedupe.drop_generic_copies_of_college_rows(
            plain, get_name=lambda r: r.name, get_sport_key=lambda r: r.sport_key
        )
        == plain
    )


# --- the order of a school's rows --------------------------------------------------------------


def test_football_then_mens_then_womens_basketball_then_the_rest():
    ranks = [
        dedupe.school_sport_rank(k)
        for k in (FOOTBALL, MENS, WOMENS, "baseball_ncaa", "lacrosse_ncaa")
    ]
    assert ranks == [0, 1, 2, 3, 3]
    assert dedupe.SCHOOL_SPORT_KEYS == (
        "americanfootball_ncaaf",
        "basketball_ncaab",
        "basketball_wncaab",
    )


@pytest.mark.parametrize("key", ["basketball_nba", "soccer_epl", "basketball_other", "", None])
def test_a_row_that_is_not_a_colleges_is_never_reordered(key):
    assert dedupe.school_sport_rank(key) == 0


# --- was the school's name typed? ----------------------------------------------------------------


@pytest.mark.parametrize(
    "typed,name",
    [
        ("harbor state", GULLS),
        ("Harbor State Gulls", GULLS),
        ("harbor", GULLS),
        ("  HARBOR   state ", GULLS),
        ("st marlow's", "St. Marlow's Rams"),
        ("quay a&m", "Quay A&M Otters"),
    ],
)
def test_the_first_words_of_a_name_open_it(typed, name):
    assert dedupe.query_opens_name(typed, name)


@pytest.mark.parametrize(
    "typed,name",
    [
        ("gulls", GULLS),
        ("state gulls", GULLS),
        ("harb", GULLS),
        ("harbor state gulls basketball", GULLS),
        ("harbor city", GULLS),
        ("", GULLS),
        (None, GULLS),
        ("harbor", None),
    ],
)
def test_a_mascot_a_part_word_or_more_words_than_the_name_do_not(typed, name):
    assert not dedupe.query_opens_name(typed, name)


# --- the list the reader is shown ----------------------------------------------------------------

SCHOOL = [
    row(14, GULLS, "lacrosse_ncaa"),
    row(13, GULLS, "baseball_ncaa"),
    row(12, GULLS, WOMENS, current_record="9-2", logo_url_small="w.png"),
    row(11, GULLS, MENS, current_record="7-4", logo_url_small="m.png"),
    row(10, GULLS, FOOTBALL, current_record="8-5", logo_url_small="f.png"),
]


def card(r, **more):
    return {
        "id": r.id,
        "name": r.name,
        "slug": r.slug,
        "abbreviation": r.abbreviation,
        "logo": r.logo_url_small,
        "record": r.current_record,
        "sport_key": r.sport_key,
        "_aliases": ["Harbor State"],
        **more,
    }


def shown(cards, rows, typed, cap=5):
    return dedupe.school_sport_cards(
        cards,
        rows,
        typed,
        get_id=lambda r: r.id,
        get_name=lambda r: r.name,
        get_sport_key=lambda r: r.sport_key,
        card_fields=search_route._school_sport_card_fields,
        cap=cap,
    )


def test_a_school_typed_by_name_is_listed_once_per_sport_in_order():
    lead = card(SCHOOL[4])
    out = shown([lead], SCHOOL, "harbor state")
    assert [(c["id"], c["sport_key"]) for c in out] == [(10, FOOTBALL), (11, MENS), (12, WOMENS)]
    assert out[0] is lead, "the leading card is the one Search ranked, untouched"
    assert [(c["record"], c["logo"]) for c in out] == [
        ("8-5", "f.png"),
        ("7-4", "m.png"),
        ("9-2", "w.png"),
    ]
    assert [c["slug"] for c in out] == [SCHOOL[4].slug, SCHOOL[3].slug, SCHOOL[2].slug]


def test_an_added_card_carries_exactly_the_keys_of_the_card_search_built():
    """The route's own builder made the first card. The added ones must look the same to a client."""
    ((_key, built),) = events_route._team_card_keyed([SCHOOL[4]], "harbor state")
    out = shown([built], SCHOOL, "harbor state")
    assert len(out) == 3 and all(set(c) == set(built) for c in out)
    assert all(c["name"] == built["name"] and c["_aliases"] == built["_aliases"] for c in out)
    for added, r in zip(out[1:], (SCHOOL[3], SCHOOL[2])):
        ((_k, own),) = events_route._team_card_keyed([r], "harbor state")
        assert added == own, "the same card the builder makes for that row"


def test_the_name_as_shown_is_the_leading_cards():
    """`_unify_school_st_spelling` may have respelled the leader. Its rows are still found."""
    out = shown([card(SCHOOL[4], name="Harbor St. Gulls")], SCHOOL, "harbor state")
    assert [c["name"] for c in out] == ["Harbor St. Gulls"] * 3


def test_a_school_with_no_football_leads_with_basketball():
    rows = [r for r in SCHOOL if r.sport_key != FOOTBALL]
    out = shown([card(SCHOOL[3])], rows, "harbor state gulls")
    assert [c["sport_key"] for c in out] == [MENS, WOMENS]


def test_a_school_led_by_another_sport_keeps_that_row_first():
    rows = [SCHOOL[1], SCHOOL[2]]
    out = shown([card(SCHOOL[1])], rows, "harbor")
    assert [c["sport_key"] for c in out] == ["baseball_ncaa", WOMENS]


@pytest.mark.parametrize("typed", ["gulls", "state gulls", "harb", "harbor city", ""])
def test_a_search_that_does_not_open_the_schools_name_changes_nothing(typed):
    cards = [card(SCHOOL[4]), card(row(30, "Marlow Gulls", MENS))]
    assert shown(cards, [*SCHOOL, row(30, "Marlow Gulls", MENS)], typed) == cards


def test_only_the_leading_card_is_listed_by_sport():
    other = [row(20, "Harbor Tech Otters", FOOTBALL), row(21, "Harbor Tech Otters", MENS)]
    cards = [card(SCHOOL[4]), card(other[0])]
    out = shown(cards, [*SCHOOL, *other], "harbor")
    assert [c["id"] for c in out] == [10, 11, 12, 20]


@pytest.mark.parametrize(
    "lead",
    [
        row(40, "Harbor City Gulls", "basketball_nba"),
        row(41, "Harbor City Gulls", "basketball_other"),
        row(42, "Harbor City Gulls", "soccer_epl"),
    ],
    ids=["a pro club", "a catch-all row", "a soccer club"],
)
def test_a_leader_that_is_not_a_school_changes_nothing(lead):
    rows = [lead, row(43, "Harbor City Gulls", MENS), row(44, "Harbor City Gulls", WOMENS)]
    cards = [card(lead)]
    assert shown(cards, rows, "harbor city") == cards


def test_the_list_is_cut_at_five_and_the_cards_behind_keep_their_order():
    others = [row(50 + n, f"Harbor Point {n}", FOOTBALL) for n in range(4)]
    cards = [card(SCHOOL[4]), *(card(r) for r in others)]
    out = shown(cards, [*SCHOOL, *others], "harbor")
    assert [c["id"] for c in out] == [10, 11, 12, 50, 51]
    assert [c["id"] for c in shown(cards, [*SCHOOL, *others], "harbor", cap=2)] == [10, 11]


def test_a_row_already_on_the_list_is_not_listed_twice():
    cards = [card(SCHOOL[4]), card(SCHOOL[3])]
    out = shown(cards, SCHOOL, "harbor state")
    assert [c["id"] for c in out] == [10, 12, 11]


def test_another_schools_rows_and_a_womens_row_under_another_name_are_not_this_schools():
    rows = [
        SCHOOL[4],
        row(60, "Harbor Gulls", MENS),
        row(61, "Harbor State Lady Gulls", WOMENS),
        row(62, f"{GULLS} (W)", "basketball_other"),
    ]
    assert [c["id"] for c in shown([card(SCHOOL[4])], rows, "harbor state")] == [10]


def test_two_rows_of_one_sport_give_one_card():
    rows = [SCHOOL[4], SCHOOL[3], row(70, GULLS, MENS)]
    assert [c["id"] for c in shown([card(SCHOOL[4])], rows, "harbor state")] == [10, 11]


def test_a_second_row_of_the_leaders_own_sport_is_not_listed():
    rows = [SCHOOL[4], row(71, GULLS, FOOTBALL), SCHOOL[2]]
    assert [c["id"] for c in shown([card(SCHOOL[4])], rows, "harbor state")] == [10, 12]


def test_nothing_to_work_from_is_answered_as_it_came():
    lead = card(SCHOOL[4])
    assert shown([], SCHOOL, "harbor state") == []
    assert shown([lead], [], "harbor state") == [lead], "the leader's row is not in the window"
    assert shown([lead], SCHOOL, "harbor state", cap=0) == []
    cards = [lead]
    shown(cards, SCHOOL, "harbor state")
    assert cards == [lead], "the list handed in is not changed"


# --- through the route's own builder --------------------------------------------------------------


def names_of(rows, typed):
    return [(c["name"], c["sport_key"]) for _key, c in events_route._team_card_keyed(rows, typed)]


def test_the_card_builder_no_longer_cards_the_catch_all_copy():
    rows = [
        row(1, GULLS, FOOTBALL),
        row(2, GULLS, WOMENS),
        row(3, f"{GULLS} (W)", "basketball_other", logo_url_small="x.png"),
        row(4, GULLS, MENS),
        row(5, GULLS, "basketball_other"),
    ]
    assert names_of(rows, "harbor state") == [(GULLS, FOOTBALL)]


def test_the_card_builder_still_cards_a_catch_all_row_nothing_stands_for():
    rows = [row(1, "Pier Point Herons (W)", "basketball_other")]
    assert names_of(rows, "pier point") == [("Pier Point Herons (W)", "basketball_other")]


def test_the_route_lists_the_school_after_ranking_and_before_the_private_keys_are_removed():
    import inspect

    source = inspect.getsource(search_route.search_events)
    built = source.index("_team_card_keyed(_team_result_rows, _q_identity)")
    listed = source.index("matched_teams = school_sport_cards(")
    flagged = source.index('_t["query_names_team"] = _query_names_team_card(_t, q)')
    assert built < listed < flagged
    assert "cap=_SEARCH_TEAM_CARDS" in source[listed:flagged]
    assert search_route._SEARCH_TEAM_CARDS == 5
    assert inspect.signature(events_route._team_card_keyed).parameters["cap"].default == 5


def test_the_dropdown_and_the_completions_drop_the_copy_too():
    import inspect

    assert "drop_generic_copies_of_college_rows(\n            _ta_team_rows," in inspect.getsource(
        search_route.typeahead_search
    )
    completions = inspect.getsource(search_route.get_search_completions)
    assert "drop_generic_copies_of_college_rows(" in completions
    assert "Team.name,\n            # #14073" in completions and "Team.id," in completions


# --- completions: one title, the row people mean ---------------------------------------------------


def completion(sport_key, slug):
    return CompletionCandidate(text=GULLS, kind="team", sport_key=sport_key, team_slug=slug)


@pytest.mark.parametrize("order", [(0, 1, 2, 3), (3, 2, 1, 0), (2, 0, 3, 1)])
def test_a_title_several_rows_carry_completes_to_the_football_row(order):
    rows = [
        completion("lacrosse_ncaa", "lax"),
        completion(WOMENS, "wbb"),
        completion(MENS, "mbb"),
        completion(FOOTBALL, "fb"),
    ]
    out = rank_catalog_completions("harbor", [rows[i] for i in order])
    assert out == [{"text": GULLS, "type": "team", "sport_key": FOOTBALL, "team_slug": "fb"}]


def test_without_football_it_completes_to_mens_then_womens_basketball():
    rows = [completion("baseball_ncaa", "base"), completion(WOMENS, "wbb"), completion(MENS, "mbb")]
    assert rank_catalog_completions("harbor", rows)[0]["team_slug"] == "mbb"
    assert rank_catalog_completions("harbor", rows[:2])[0]["team_slug"] == "wbb"


def test_rows_that_are_not_a_colleges_still_complete_to_the_first_one_read():
    rows = [
        CompletionCandidate(
            text="Quay Rovers", kind="team", sport_key="soccer_fa_cup", team_slug="cup"
        ),
        CompletionCandidate(
            text="Quay Rovers", kind="team", sport_key="soccer_epl", team_slug="league"
        ),
    ]
    assert rank_catalog_completions("quay", rows)[0]["team_slug"] == "cup"
    assert rank_catalog_completions("quay", rows[::-1])[0]["team_slug"] == "league"


def test_the_order_of_different_titles_is_what_it_was():
    """The sport only decides between rows of ONE title: with every sport blanked the order
    of the titles is the same."""
    rows = [
        CompletionCandidate(
            text="Harbor Tech Otters", kind="team", sport_key=FOOTBALL, team_slug="o"
        ),
        completion("lacrosse_ncaa", "lax"),
        CompletionCandidate(text="Harbor Cup winner", kind="futures", market_id=4),
        CompletionCandidate(
            text="Harbor Isle", kind="team", sport_key="lacrosse_ncaa", team_slug="i"
        ),
    ]
    blank = [CompletionCandidate(text=r.text, kind=r.kind, market_id=r.market_id) for r in rows]
    titles = [c["text"] for c in rank_catalog_completions("harbor", rows)]
    assert titles == ["Harbor Isle", GULLS, "Harbor Tech Otters", "Harbor Cup winner"]
    assert titles == [c["text"] for c in rank_catalog_completions("harbor", blank)]


# --- what a school's card says its sport is --------------------------------------------------


@pytest.mark.parametrize(
    "sport_key, label",
    [
        ("americanfootball_ncaaf", "Football"),
        ("basketball_ncaab", "Men's Basketball"),
        ("basketball_wncaab", "Women's Basketball"),
        (" Basketball_NCAAB ", "Men's Basketball"),
        ("basketball_other", None),
        ("americanfootball_ncaaf_fcs", None),
        ("basketball_nba", None),
        ("baseball_ncaa", None),
        ("", None),
        (None, None),
    ],
)
def test_the_plain_name_of_a_schools_sport(sport_key, label):
    assert dedupe.school_sport_label(sport_key) == label


def test_the_three_labels_are_the_three_sports_a_school_is_listed_under():
    assert tuple(dedupe.SCHOOL_SPORT_LABELS) == dedupe.SCHOOL_SPORT_KEYS
    assert len(set(dedupe.SCHOOL_SPORT_LABELS.values())) == 3
    for label in dedupe.SCHOOL_SPORT_LABELS.values():
        assert "NCAA" not in label.upper(), "the words a fan says, never the league's initials"


def test_only_a_schools_cards_gain_a_label_and_the_list_is_otherwise_as_it_came():
    cards = [
        {"id": 1, "name": "Harbor State Gulls", "sport_key": "americanfootball_ncaaf"},
        {"id": 2, "name": "Harbor State Gulls", "sport_key": "basketball_wncaab"},
        {"id": 3, "name": "Quay Rovers", "sport_key": "soccer_harbor"},
        {"id": 4, "name": "Pier Point Herons (W)", "sport_key": "basketball_other"},
        {"id": 5, "name": "No Key", "sport_key": None},
    ]
    out = dedupe.label_school_cards(cards)
    assert out is cards and [c["id"] for c in out] == [1, 2, 3, 4, 5]
    assert [c.get("sport_label") for c in out] == [
        "Football",
        "Women's Basketball",
        None,
        None,
        None,
    ]
    assert all("sport_label" not in c for c in out[2:]), "no key at all, not a null one"


def test_the_route_labels_the_cards_it_serves():
    src = inspect.getsource(search_route.search_events)
    listed = src.index("matched_teams = school_sport_cards(")
    assert "matched_teams = label_school_cards(matched_teams)" in src[listed:]
