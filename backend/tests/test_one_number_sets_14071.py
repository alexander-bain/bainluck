"""One number everywhere (#14071): a set draws rows of its own, and each is held to its own answer.

A round-up on Discover, and a section of a set's page, can draw games side by side, two
stages of an award, a chart, or one answer of many markets, in place of their markets'
cards. The collector reads what is drawn. It takes each number to the answer that the
row names by id. A row that names none is counted as not checked, never matched by luck.
"""

import copy
from collections import Counter

import pytest

from app.utils.outcome_display import normalize_display_probs
from scripts import audit_served_surfaces as sr
from tests import test_one_number_surfaces_14071 as one_number

a_minute_after_ten = one_number.a_minute_after_ten  # its clock
a_site, reading_of, EARLIER = (
    one_number.a_site,
    one_number.reading_of,
    one_number.EARLIER,
)
GULLS, FOXES = "Harbor City Gulls", "Ashfern Foxes"
FILMS = {"Harbor Lights": 1, "Paper Kites": 2, "Low Tide": 3}


def game_page(n, away, home):
    return {
        "id": n,
        "status": "scheduled",
        "away_team": GULLS,
        "home_team": FOXES,
        "hero_probability_source": "blend",
        "hero_probability": home,
        "hero_probability_away": away,
        "hero_probability_observed_at": EARLIER,
    }


def market_page(n, chances, name=None):
    """A market's page; an answer's id is the market's id and its place. A pair shares 100."""
    outcomes = [
        {
            "id": n * 10 + place,
            "name": answer,
            "probability": chance,
            "price_changed_at": EARLIER,
        }
        for place, (answer, chance) in enumerate(chances.items(), 1)
    ]
    if list(chances) == ["Yes", "No"]:
        normalize_display_probs(outcomes, mutually_exclusive=True, field_complete=True)
    return {"id": n, "name": name or f"Market {n}", "outcomes": outcomes}


def round_up(**roundup):
    return {
        "type": "bundle",
        "data": {"kind": "roundup", "items": [], "roundup": roundup},
    }


def set_card(form, rows, **more):
    return {"form_id": form, "rows": rows, **more}


def answer_row(market, place, chance, name="A row's own words", **more):
    whole = sr.rendered_percent(chance)
    return {
        "market_id": market,
        "outcome_id": market * 10 + place,
        "name": name,
        "probability": chance,
        "rendered_percent": whole,
        "unfloored_percent": whole,
        **more,
    }


def why_not(number):
    return Counter((row["surface"], row["why"]) for row in number["not_checked"])


# ── games side by side ───────────────────────────────────────────────────────


def slate(away_says, home_says, away=0.4, home=0.6):
    """One game of "tonight's closest", with the row it was summed up in."""
    row = {
        "event_id": 9,
        "away_short": "Gulls",
        "home_short": "Foxes",
        "away_team": GULLS,
        "home_team": FOXES,
        "away_prob": away,
        "home_prob": home,
        "away_pct": away_says,
        "home_pct": home_says,
    }
    leads = max(away, home)
    summary = {
        "event_id": 9,
        "label": "Gulls at Foxes",
        "probability": leads,
        "rendered_percent": round(leads * 100),
    }
    return round_up(rows=[summary], machinery_card=set_card("matchup_slate", [row]))


@pytest.mark.parametrize("away, home", [(0.4, 0.6), (0.6, 0.4)])
def test_a_slate_reads_both_sides_whichever_team_leads(away, home, tmp_path):
    item = slate(round(away * 100), round(home * 100), away, home)
    number = reading_of(tmp_path, a_site([item], games={9: game_page(9, away, home)}))
    grouped = number["surfaces"]["grouped card"]
    assert (grouped["members"], grouped["numbers"], grouped["same"]) == (1, 2, 2)
    assert number["off"] == number["not_checked"] == []


@pytest.mark.parametrize(
    "says, side", [((41, 60), "away"), ((40, 61), "home")], ids=["away", "home"]
)
def test_one_wrong_side_of_a_slate_is_found_on_that_side(says, side, tmp_path):
    site = a_site([slate(*says)], games={9: game_page(9, 0.4, 0.6)})
    [off] = reading_of(tmp_path, site)["off"]
    assert (off["game"], off["answer"], off["verdict"]) == (
        9,
        side,
        "printed differently",
    )
    assert (off["says"], off["page_says"]) == {
        "away": ("41%", "40%"),
        "home": ("61%", "60%"),
    }[side]


@pytest.mark.parametrize("away, home", [(0.4, 0.6), (0.6, 0.4)])
def test_a_row_that_names_both_teams_says_neither(away, home, tmp_path):
    """Its chance is the leader's. Taken by its last word, it was always the home team's."""
    rows = slate(0, 0, away, home)["data"]["roundup"]["rows"]
    site = a_site([round_up(rows=rows)], games={9: game_page(9, away, home)})
    number = reading_of(tmp_path, site)
    assert number["off"] == []
    assert why_not(number) == {("grouped card", "no such answer on its page"): 1}


# ── two stages of an award ───────────────────────────────────────────────────

NOMINATED = dict(zip(FILMS, (0.885, 0.79, 0.74)))
WINS = dict(zip(FILMS, (0.42, 0.31, 0.27)))


def awards(**changed):
    """Three films, each with its chance to be nominated and to win."""
    entries = [
        {
            "subject": film,
            "stage_1_market_id": 21,
            "stage_1_outcome": film,
            "stage_1_probability": NOMINATED[film],
            "stage_1_rendered_percent": sr.rendered_percent(NOMINATED[film]),
            "stage_1_settled_state": None,
            "stage_2_market_id": 22,
            "stage_2_outcome": film,
            "stage_2_probability": WINS[film],
            "stage_2_rendered_percent": sr.rendered_percent(WINS[film]),
        }
        for film in FILMS
    ]
    for place, (key, value) in changed.values():
        entries[place][key] = value
    return {
        "stage_1_market": {"id": 21},
        "stage_2_market": {"id": 22},
        "entries": entries,
    }


def award_site(stages, **more):
    pages = {21: market_page(21, NOMINATED), 22: market_page(22, WINS)}
    summary = [
        {"market_id": 22, "label": film, "probability": WINS[film]} for film in FILMS
    ]
    return a_site([round_up(rows=summary, paired_metric_set=stages, **more)], pages)


def test_three_names_with_two_stages_are_six_checks(tmp_path):
    number = reading_of(tmp_path, award_site(awards()))
    grouped = number["surfaces"]["grouped card"]
    assert (grouped["members"], grouped["numbers"], grouped["same"]) == (2, 6, 6)


@pytest.mark.parametrize("place", range(3))
@pytest.mark.parametrize("stage, market", [("stage_1", 21), ("stage_2", 22)])
def test_a_wrong_stage_is_found_for_its_name_on_its_own_page(
    stage, market, place, tmp_path
):
    film = list(FILMS)[place]
    right = sr.rendered_percent((NOMINATED if market == 21 else WINS)[film])
    wrong = awards(one=(place, (f"{stage}_rendered_percent", right + 1)))
    [off] = reading_of(tmp_path, award_site(wrong))["off"]
    assert off == {
        "surface": "grouped card",
        "market": market,
        "answer": film,
        "says": f"{right + 1}%",
        "page_says": f"{right}%",
        "verdict": "printed differently",
    }


def test_a_stage_that_is_over_prints_words(tmp_path):
    """A tick keeps the second number. A cross ends that one too."""
    over = awards(
        yes=(0, ("stage_1_settled_state", "yes")),
        no=(1, ("stage_1_settled_state", "no")),
        unknown=(2, ("stage_1_probability", None)),
    )
    numbers = sr.on_a_feed_item(round_up(paired_metric_set=over), at=0.0)
    assert [(n.page[1], n.name) for n in numbers] == [
        (22, "Harbor Lights"),
        (22, "Low Tide"),
    ]


def test_a_stage_is_found_by_its_id_when_its_name_is_spelled_otherwise(tmp_path):
    renamed = awards(
        name=(0, ("stage_1_outcome", "Harbor Lights (film)")),
        id=(0, ("stage_1_outcome_id", 211)),
        other=(1, ("stage_1_outcome", "Paper Kites (film)")),
    )
    number = reading_of(tmp_path, award_site(renamed))
    assert number["off"] == []
    assert number["surfaces"]["grouped card"]["same"] == 5
    assert why_not(number) == {("grouped card", "no such answer on its page"): 1}


def test_an_entry_without_a_market_takes_the_sets(tmp_path):
    stages = awards()
    for entry in stages["entries"]:
        del entry["stage_1_market_id"], entry["stage_2_market_id"]
    assert (
        reading_of(tmp_path, award_site(stages))["surfaces"]["grouped card"]["same"]
        == 6
    )


@pytest.mark.parametrize("names_its_market", [True, False])
def test_the_second_bar_of_a_plain_row_is_a_number_too(names_its_market, tmp_path):
    """ "Nominated" beside "Wins": its own yes-or-no market, when the row says which."""
    rows = [
        {
            "market_id": 22,
            "outcome_id": 220 + place,
            "label": film,
            "probability": WINS[film],
            "secondary_probability": 0.795,
            "secondary_rendered_percent": 79 + (place == 2),
        }
        | ({"secondary_market_id": 30 + place} if names_its_market else {})
        for film, place in FILMS.items()
    ]
    pages = {22: market_page(22, WINS)}
    for place in FILMS.values():
        pages[30 + place] = market_page(30 + place, {"Yes": 0.795, "No": 0.205})
    number = reading_of(tmp_path, a_site([round_up(rows=rows)], pages))
    grouped = number["surfaces"]["grouped card"]
    assert grouped["numbers"] == 6
    if names_its_market:
        [off] = number["off"]
        assert (off["market"], off["says"], off["page_says"]) == (32, "80%", "79%")
        assert (grouped["members"], number["not_checked"]) == (4, [])
    else:
        assert number["off"] == [] and grouped["same"] == 3
        assert why_not(number) == {("grouped card", "it names no page"): 3}
        assert (grouped["members"], grouped["members_not_read"]) == (1, 0)


# ── rows, bars and charts of a set's own ─────────────────────────────────────


def test_a_sets_row_is_taken_to_the_answer_it_names_by_id(tmp_path):
    pages = {
        41: market_page(41, {"Yes": 0.795, "No": 0.205}),
        42: market_page(42, {"Avery Stone": 0.5, "Blake Rivers": 0.31, "Yes": 0.02}),
    }
    rows = [
        # "No bridge" at 21% is the market's No. Its words would have made it a Yes.
        answer_row(41, 2, 0.205, "No bridge in 2097"),
        answer_row(42, 2, 0.31, "Who opens it? · Blake Rivers"),
        # The page has no such id. Nothing else there is tried.
        answer_row(42, 7, 0.4, "Who opens it? · Casey Moor"),
    ]
    card = round_up(rows=[], machinery_card=set_card("sibling_fields_grid", rows))
    number = reading_of(tmp_path, a_site([card], pages))
    grouped = number["surfaces"]["grouped card"]
    assert (grouped["numbers"], grouped["same"]) == (3, 2) and number["off"] == []
    assert why_not(number) == {("grouped card", "no such answer on its page"): 1}


@pytest.mark.parametrize(
    "row, prints",
    [
        ({"probability": 0.996, "rendered_percent": 99, "unfloored_percent": 100}, ">99%"),
        ({"probability": 0.996, "rendered_percent": 99}, "99%"),
        ({"probability": 0.004, "rendered_percent": 1, "unfloored_percent": 0}, "<1%"),
        ({"probability": 0.795, "rendered_percent": 79}, "79%"),
        ({"probability": 0.795}, "80%"),
        ({"rendered_percent": 79}, "79%"),
        ({"probability": 0.31, "rendered_percent": 31, "settled_out": False}, "31%"),
        # A division race prints "<1%" for anything below one per cent.
        ({"probability": 0.006, "rendered_percent": 1, "settled_out": False}, "<1%"),
        ({"probability": 0.006, "rendered_percent": 1}, "1%"),
        # "Eliminated" and "No recent probability" are words.
        ({"probability": 0.31, "rendered_percent": 31, "settled_out": True}, None),
        ({"probability": None, "rendered_percent": None, "settled_out": False}, None),
        ({"probability": 0.0, "rendered_percent": 0, "settled_out": False}, None),
        ({"probability": None, "rendered_percent": None}, None),
    ],
)  # fmt: skip
def test_what_a_sets_row_prints(row, prints):
    row = {"market_id": 41, "outcome_id": 411, "name": "Ferry service", **row}
    card = round_up(machinery_card=set_card("sibling_fields_grid", [row]))
    assert [n.text for n in sr.on_a_feed_item(card, at=0.0)] == [prints] * bool(prints)


def test_players_are_counted_and_not_checked(tmp_path):
    """Their numbers come from lines on a game's page that the collector does not read."""
    rows = [
        {
            "player_key": f"p{n}",
            "name": name,
            "team": FOXES,
            "event_id": 9,
            "probability": 0.6,
            "rendered_percent": 60,
        }
        for n, name in enumerate(["Avery Stone", "Blake Rivers"])
    ]
    card = round_up(rows=[], machinery_card=set_card("leader_bars", rows))
    number = reading_of(tmp_path, a_site([card], games={9: game_page(9, 0.4, 0.6)}))
    assert number["off"] == []
    assert why_not(number) == {("grouped card", "no such answer on its page"): 2}


@pytest.mark.parametrize("picture", [None, "https://example.com/ferry.jpg"])
def test_a_small_chart_on_a_sets_card_is_read_unless_a_picture_takes_its_place(
    picture, tmp_path
):
    chances = {"Avery Stone": 0.5, "Blake Rivers": 0.31, "Casey Moor": 0.1}
    pages = {42: market_page(42, {**chances, "Dana Hill": 0.05})}
    lines = [
        {"outcome_id": 421, "name": "Avery Stone", "current_pct": 50},
        {"outcome_id": 422, "name": "Blake Rivers", "current_pct": 32},
        {"outcome_id": 423, "name": "Casey Moor", "current_pct": 10},
        # A chart draws three lines, so nobody sees this one.
        {"outcome_id": 424, "name": "Dana Hill", "current_pct": 99},
    ]
    chart = {"market_id": 42, "series": lines}
    rows = [answer_row(42, 1, 0.5)]
    card = set_card("sibling_fields_grid", rows, mini_chart=chart, image_url=picture)
    number = reading_of(tmp_path, a_site([round_up(machinery_card=card)], pages))
    grouped = number["surfaces"]["grouped card"]
    if picture:
        assert grouped["numbers"] == grouped["same"] == 1
    else:
        [off] = number["off"]
        assert (off["answer"], off["says"], off["page_says"]) == (
            "Blake Rivers",
            "32%",
            "31%",
        )
        assert grouped["numbers"] == 4


# ── a set's own page ─────────────────────────────────────────────────────────


def set_page(*sections, **more):
    return {"container": {"kind": "roundup"}, "sections": list(sections), **more}


def section(form=None, members=(), **block):
    drawn = {"visual_block": {"form_id": form, **block}} if form else {}
    return {"members": list(members), **drawn}


def member(page, wrong=0):
    """A market's own card, for the pages that draw cards; `wrong` puts it off."""
    row = page["outcomes"][0]
    whole = sr.rendered_percent(row["probability"]) + wrong
    top = {**row, "rendered_percent": whole}
    card = {
        "id": page["id"],
        "price_observed_at": one_number.SEEN,
        "top_outcomes": [top],
    }
    return {"type": "market", "id": page["id"], "card": card}


PAGES = {
    41: market_page(41, {"Yes": 0.795, "No": 0.205}),
    42: market_page(42, {"Avery Stone": 0.5, "Blake Rivers": 0.31, "Casey Moor": 0.1}),
}


def in_the_block(form):
    """One section's rows as its page draws them, each number right."""
    stone, rivers = (answer_row(42, n, p) for n, p in ((1, 0.5), (2, 0.31)))
    lines = [
        {"outcome_id": 421, "name": "Avery Stone", "current_pct": 50},
        {"outcome_id": 422, "name": "Blake Rivers", "current_pct": 31},
    ]
    game = slate(40, 60)["data"]["roundup"]["machinery_card"]["rows"][0]
    return {
        "sibling_fields_grid": [{"market_id": 42, "outcomes": [stone, rivers]}],
        "duel_bar": [{"market_id": 42, "outcomes": [stone, rivers]}],
        "probability_history_chart": [{"market_id": 42, "series": lines}],
        "coin_flip_matchups": [game],
    }[form]


@pytest.mark.parametrize(
    "form",
    [
        "sibling_fields_grid",
        "duel_bar",
        "probability_history_chart",
        "coin_flip_matchups",
    ],
)
def test_a_section_that_draws_its_own_rows_is_read_there(form, tmp_path):
    """Its members' cards are not on the page, so a wrong one there is nobody's number."""
    unseen = member(PAGES[41], wrong=5)
    page = set_page(section(form, [unseen], items=in_the_block(form)))
    items = [{"type": "collection", "data": {"slug": "ashfern"}}]
    site = a_site(items, PAGES, {"ashfern": page}, {9: game_page(9, 0.4, 0.6)})
    number = reading_of(tmp_path, site)
    drawn = number["surfaces"]["collection card"]
    assert (drawn["numbers"], drawn["same"], number["off"]) == (2, 2, [])


def test_a_sections_two_stages_are_read_like_a_cards(tmp_path):
    wrong = awards(one=(1, ("stage_1_rendered_percent", 80)))
    page = set_page(section("paired_stage_bars", paired_metric_set=wrong))
    items = [{"type": "collection", "data": {"slug": "ashfern"}}]
    pages = {21: market_page(21, NOMINATED), 22: market_page(22, WINS)}
    number = reading_of(tmp_path, a_site(items, pages, {"ashfern": page}))
    [off] = number["off"]
    assert (off["surface"], off["market"], off["answer"]) == (
        "collection card",
        21,
        "Paper Kites",
    )
    assert number["surfaces"]["collection card"]["numbers"] == 6


@pytest.mark.parametrize(
    "page",
    [
        # A slate's section draws its games' own cards, and a plain collection its members'.
        set_page(section("matchup_slate", [member(PAGES[41], wrong=1)], items=[])),
        set_page(section(None, [member(PAGES[41], wrong=1)])),
        {
            "container": {"kind": "theme"},
            "sections": [
                section("duel_bar", [member(PAGES[41], wrong=1)], items=[{"bad": 1}])
            ],
        },
    ],
    ids=["slate", "no block", "not a set"],
)
def test_a_section_without_rows_of_its_own_is_read_by_its_cards(page, tmp_path):
    items = [{"type": "collection", "data": {"slug": "ashfern"}}]
    [off] = reading_of(tmp_path, a_site(items, PAGES, {"ashfern": page}))["off"]
    assert (off["market"], off["says"], off["page_says"]) == (41, "81%", "79%")


def test_an_award_page_draws_its_stages_and_leaves_out_their_two_cards(tmp_path):
    pages = {21: market_page(21, NOMINATED), 22: market_page(22, WINS), **PAGES}
    cards = [member(pages[n], wrong=9) for n in (21, 22)] + [member(PAGES[42])]
    page = set_page(section(None, cards), paired_metric_set=awards())
    items = [{"type": "collection", "data": {"slug": "ashfern"}}]
    number = reading_of(tmp_path, a_site(items, pages, {"ashfern": page}))
    drawn = number["surfaces"]["collection card"]
    assert (drawn["numbers"], drawn["same"], number["off"]) == (7, 7, [])


def test_the_page_behind_a_grouped_card_is_opened_too(tmp_path):
    """Once, however many cards lead there."""
    card = round_up(machinery_card=set_card("duel_bar", in_the_block("duel_bar")[0]["outcomes"]))  # fmt: skip
    card["data"]["collection_ref"] = {"slug": "ashfern-cup"}
    theme = {"kind": "theme", "items": [], "collection_ref": {"slug": "ashfern-cup"}}
    wrong = copy.deepcopy(in_the_block("sibling_fields_grid"))
    wrong[0]["outcomes"][1].update(rendered_percent=32, unfloored_percent=32)
    page = set_page(section("sibling_fields_grid", items=wrong))
    asked = []
    site = a_site(
        [card, {"type": "bundle", "data": theme}], PAGES, {"ashfern-cup": page}
    )

    def read(url, **how):
        asked.append(url)
        return site(url, **how)

    number = reading_of(tmp_path, read)
    [off] = number["off"]
    assert (off["surface"], off["answer"], off["says"]) == (
        "collection card",
        "Blake Rivers",
        "32%",
    )
    assert sum("/api/containers/" in url for url in asked) == 1
