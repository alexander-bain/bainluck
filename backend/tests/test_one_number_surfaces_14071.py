"""One number everywhere (#14071): does the collector see every surface, and tell a wrong number from a late one?

Everything here is made up. A site is written out as the answers it would serve, a
difference is planted in it, and the collector has to find that difference where it is
and nothing anywhere else.
"""

import copy
import json
from collections import Counter
from datetime import date, timedelta
from pathlib import Path

import pytest

from app.utils.discover_bundles import assemble_swings_theme_bundles
from app.utils.discover_card_archetypes import classify_discover_card_archetype
from scripts import audit_served_surfaces as sr

CONTRACT = json.loads(
    (Path(__file__).parents[2] / "contracts" / "one_number_surfaces.json").read_text()
)
#: The card was seen at ten. A page that changed earlier disagrees with it; later, it moved.
SEEN = "2097-03-01T10:00:00+00:00"
EARLIER, LATER = "2097-03-01T09:00:00+00:00", "2097-03-01T10:05:00+00:00"


@pytest.fixture(autouse=True)
def a_minute_after_ten(monkeypatch):
    monkeypatch.setattr(sr.time, "time", lambda: sr.when(SEEN) + 60)


def named(cases):
    return pytest.mark.parametrize("case", cases, ids=[case["name"] for case in cases])


def said(numbers):
    """{answer: printed text}: by side for a game, by name for a market.

    A name that two markets share is told apart by its market, as in "Avery Stone in 2103".
    """
    names = Counter(n.name for n in numbers)
    return {
        (
            n.answer
            if n.page[0] == "game"
            else n.name if names[n.name] == 1 else f"{n.name} in {n.page[1]}"
        ): n.text
        for n in numbers
    }


# ── what each surface prints, against the table the website's own test draws ──


@named(CONTRACT["cards"])
def test_a_feed_card_is_read_as_it_is_drawn(case):
    numbers = sr.on_a_feed_item(case["item"], at=0.0)
    assert said(numbers) == case["prints"]
    assert set(case["draws"]) <= set(case["prints"])
    grouped = case["item"]["type"] == "bundle"
    assert {n.surface for n in numbers} == {"grouped card" if grouped else "card"}


@named(CONTRACT["pages"])
def test_a_market_page_is_read_as_it_is_drawn(case):
    page = case["page"]
    if "prints" in case:
        rows = {there.name: there.text for there in sr.on_a_market_page(page)}
        assert rows == case["prints"]
    ladder = said(sr.on_the_pages_ladder(page))
    assert ladder == (case["prints"] if page["market_type"] == "quantity" else {})
    title = sr.in_the_title(("market", page["id"]), page, case["title"], at=0.0)
    assert said(title) == case["title_prints"]


@named(CONTRACT["games"])
def test_a_game_page_is_read_as_it_is_drawn(case):
    page = case["page"]
    assert {t.answer: t.text for t in sr.on_a_game_page(page)} == case["prints"]
    title = sr.in_the_title(("game", page["id"]), page, case["title"], at=0.0)
    assert said(title) == case["title_prints"]


def test_a_number_still_in_doubt_never_prints_as_certain():
    assert [sr.printed(p) for p in (0.0, 0.004, 0.005, 0.565, 0.995, 1.0)] == [
        "0%",
        "<1%",
        "1%",
        "57%",
        ">99%",
        "100%",
    ]
    assert (
        sr.printed(0.795, 79),
        sr.printed(0.004, 0),
        sr.printed(0.997, 100),
    ) == ("79%", "<1%", ">99%")


# ── the eighteen planted differences that grouping hid (#16603) ───────────────

STARTS = (date(2097, 1, 6), date(2097, 4, 2), date(2097, 7, 18))
#: Six, eight and ten weekly dates. The card highlights the first date over even: 52%.
CHANCES = (0.08, 0.13, 0.18, 0.23, 0.28, 0.37, 0.52, 0.65, 0.78, 0.91)
LENGTHS = (6, 8, 10)
HIGHLIGHTED, IN_THE_TOP_THREE = 0.52, 0.65
CASES = [
    (start, length, planted)
    for start in STARTS
    for length in LENGTHS
    for planted in (HIGHLIGHTED, IN_THE_TOP_THREE)
]


def day(start, week):
    on = start + timedelta(weeks=week)
    return f"{on:%B} {on.day}, {on.year}"


def ladder_market(n, start, length):
    """A date ladder's Discover card, built by the server's own card builder, and its page."""
    chances = CHANCES[-length:]
    rows = [
        {
            "id": n * 100 + week,
            "name": day(start, week),
            "probability": chance,
            "probability_change_24h": 0.2,
            "rendered_percent": round(chance * 100),
        }
        for week, chance in enumerate(chances)
    ]
    name = f"When will Ashfern {n} premiere?"
    card = {
        "id": n,
        "name": name,
        "status": "open",
        "price_observed_at": SEEN,
        "outcome_count": length,
        "top_outcomes": sorted(rows, key=lambda row: -row["probability"])[:3],
        "discover_card": classify_discover_card_archetype(
            name=name,
            category="entertainment",
            outcomes=rows,
            outcome_count=length,
            source_count=1,
            sources=["kalshi"],
        ),
    }
    page = {
        "id": n,
        "name": name,
        "status": "open",
        "market_type": "field",
        "outcomes": [{**row, "price_changed_at": EARLIER} for row in rows],
    }
    item = {"type": "futures", "score": 50, "_sort_time": 0.0, "data": card}
    return item, page


def grouped_feed(changed):
    """Eighteen cards of two markets each; the first market's page says four points less for one date."""
    items, pages = [], {}
    for case, (start, length, planted) in enumerate(CASES):
        pair = [ladder_market(2 * case + n, start, length) for n in (1, 2)]
        row = next(
            row for row in pair[0][1]["outcomes"] if row["probability"] == planted
        )
        row.update(
            probability=round(planted - 0.04, 2),
            rendered_percent=round(planted * 100) - 4,
            price_changed_at=changed,
        )
        grouped = assemble_swings_theme_bundles([item for item, _ in pair])
        assert [item["type"] for item in grouped] == ["bundle"], "both share one card"
        items += grouped
        pages.update({page["id"]: page for _, page in pair})
    return items, pages


def a_site(items, pages=(), collections=(), games=(), lines=None, titles=None):
    """Answers like the site's, by address; a line and a title agree with their page unless given."""
    pages = dict(pages)
    games = dict(games)
    lines, titles = lines or {}, titles or {}

    def line(page):
        return {
            "outcomes": [
                {
                    "outcome_id": row["id"],
                    "history": [{"timestamp": SEEN, "probability": row["probability"]}],
                }
                for row in page["outcomes"]
                if row["probability"] is not None
            ]
        }

    def read(url, at_once=False, text=False):
        path = url.removeprefix(sr.SITE).split("?")[0]
        kind, _, rest = path.removeprefix("/api/").partition("/")
        if text:
            kind, n = path.removeprefix(sr.WEB).strip("/").split("/")
            of = ("market" if kind == "futures" else "game", int(n))
            said = titles.get(of) or agreeing_title(of, pages, games)
            return f"<html><head><title>{said} | Bain Luck</title></head></html>"
        if path == "/api/feed":
            # Round-ups are sent only to a client that asks for them, as the website does.
            asked = "machinery=1" in url
            return {
                "items": [
                    copy.deepcopy(item)
                    for item in items
                    if asked or item["data"].get("kind") != "roundup"
                ]
            }
        if kind == "containers":
            return dict(collections).get(rest)
        if path == "/api/events/live" or path == "/api/events":
            return {"events": []}
        n = int(rest.split("/")[0])
        if rest.endswith("/history"):
            of = ("market" if kind == "futures" else "game", n)
            if of in lines:
                return lines[of]
            if kind == "events":
                last = games[n]["hero_probability"]
                return {
                    "aggregate_line": [{"timestamp": SEEN, "home_probability": last}]
                }
            return line(pages[n])
        return (pages if kind == "futures" else games).get(n)

    return read


def agreeing_title(of, pages, games):
    kind, n = of
    if n not in (games if kind == "game" else pages):
        return "Not found"
    if kind == "game":
        game, sides = games[n], {t.answer: t.text for t in sr.on_a_game_page(games[n])}
        away, home = game["away_team"], game["home_team"]
        if not sides:
            return f"{away} vs {home}: Final"
        return f"{away} vs {home}: {away} {sides['away']}, {home} {sides['home']}"
    rows = sr.on_a_market_page(pages[n])
    leader = max(rows, key=lambda row: row.chance)
    if leader.name in ("Yes", "No"):
        yes = next(row for row in rows if row.name == "Yes")
        return f"{yes.text} chance: {pages[n]['name']}"
    return f"{leader.name} {leader.text} - {pages[n]['name']}"


def reading_of(folder, site, **how):
    sr.collect(folder, site, whole_lines=0, live_rounds=0, **how)
    return sr.judge(folder)["one_number"]


@pytest.mark.parametrize(
    "changed, verdict", [(EARLIER, "differs"), (LATER, "moved")], ids=["wrong", "late"]
)
def test_all_eighteen_planted_differences_are_found_inside_grouped_cards(
    changed, verdict, tmp_path
):
    items, pages = grouped_feed(changed)
    number = reading_of(tmp_path, a_site(items, pages))

    grouped = number["surfaces"]["grouped card"]
    assert (grouped["members"], grouped["members_not_read"]) == (36, 0)
    found = [row for row in number["off"] if row["surface"] == "grouped card"]
    assert len(CASES) == len(found) == grouped[verdict] == 18
    assert {row["verdict"] for row in found} == {verdict}
    assert Counter((row["says"], row["page_says"]) for row in found) == {
        ("52%", "48%"): 9,
        ("65%", "61%"): 9,
    }
    assert sorted(row["market"] for row in found) == list(
        range(1, 37, 2)
    ), "the first market of every card, never the clean one beside it"


@pytest.mark.parametrize(
    "habit, still_found",
    [("reads only ungrouped cards", 0), ("compares only the three highest", 9)],
)
def test_an_old_habit_put_back_hides_them_again(
    habit, still_found, tmp_path, monkeypatch
):
    items, pages = grouped_feed(EARLIER)
    if habit == "reads only ungrouped cards":
        real = sr.on_a_feed_item
        monkeypatch.setattr(
            sr,
            "on_a_feed_item",
            lambda item, at: real(item, at) if item["type"] == "futures" else [],
        )
    else:
        real = sr.on_a_market_card
        monkeypatch.setattr(
            sr,
            "on_a_market_card",
            lambda card, surface: real({**card, "discover_card": None}, surface),
        )
    number = reading_of(tmp_path, a_site(items, pages))
    found = [row for row in number["off"] if row["surface"] == "grouped card"]
    assert len(found) == still_found


# ── a printed difference is not a price difference ────────────────────────────


def one_card(on_card, on_page, changed=EARLIER):
    """The verdict on each answer of one card, both sides given as chances."""
    rows = [{"id": n, "name": f"Choice {n}"} for n in range(len(on_card))]
    card = {
        "id": 1,
        "price_observed_at": SEEN,
        "top_outcomes": [{**r, "probability": p} for r, p in zip(rows, on_card)],
    }
    page = {
        "id": 1,
        "outcomes": [
            {**r, "probability": p, "price_changed_at": changed}
            for r, p in zip(rows, on_page)
        ],
    }
    numbers = sr.on_a_market_card(card, "card")
    return [verdict for _, _, verdict in sr.compare(numbers, sr.on_a_market_page(page))]


@pytest.mark.parametrize(
    "on_card, on_page, changed, verdicts",
    [
        # Two hundredths of a point apart, and the reader sees 54% and 55%.
        ([0.5449, 0.2, 0.1], [0.5451, 0.2, 0.1], EARLIER, ["printed differently"]),
        # Twelve hundredths apart, and the reader sees 54% twice.
        ([0.5411, 0.2, 0.1], [0.5423, 0.2, 0.1], EARLIER, ["same"]),
        # One of three moved a little, later. The two that stayed do not make it a scale.
        ([0.5449, 0.2, 0.1], [0.5457, 0.2, 0.1], LATER, ["moved"]),
        ([0.5449, 0.2, 0.1], [0.5457, 0.2, 0.1], EARLIER, ["differs"]),
        # The same price printed two ways is never a late price.
        ([0.60, 0.2, 0.1], [0.60, 0.2, 0.1], LATER, ["same"]),
    ],
)
def test_the_verdict_is_about_what_is_printed(on_card, on_page, changed, verdicts):
    assert one_card(on_card, on_page, changed) == verdicts + ["same", "same"]


def test_the_same_price_printed_two_ways_is_a_display_fault_even_after_a_change():
    card = {
        "id": 1,
        "price_observed_at": SEEN,
        "top_outcomes": [{"id": 1, "name": "Yes", "probability": 0.795}],
    }
    row = {"id": 1, "name": "Yes", "probability": 0.795, "rendered_percent": 79}
    page = {"outcomes": [{**row, "price_changed_at": LATER}]}
    [(number, there, verdict)] = sr.compare(
        sr.on_a_market_card(card, "card"), sr.on_a_market_page(page)
    )
    assert (number.text, there.text, verdict) == ("80%", "79%", "printed differently")


def test_a_whole_field_off_by_one_factor_is_a_scale_and_not_a_move():
    scaled = [round(p / 1.04, 4) for p in (0.52, 0.31, 0.21)]
    assert one_card([0.52, 0.31, 0.21], scaled, LATER) == ["differs"] * 3


# ── one planted difference on each surface ────────────────────────────────────


def whole_site():
    """A small site that agrees with itself: one of everything the collector reads."""
    cards = {case["name"]: case["item"] for case in CONTRACT["cards"]}
    by_id = {case["page"]["id"]: case["page"] for case in CONTRACT["pages"]}
    yes_no, field = copy.deepcopy(by_id[2104]), copy.deepcopy(by_id[2103])
    item, dates = ladder_market(2205, STARTS[1], 6)
    deadline = {
        "market_id": 2104,
        "yes_outcome_id": 41,
        "yes_probability": 0.795,
        "yes_rendered_percent": 79,
        "price_observed_at": SEEN,
    }
    round_up = [
        {
            "market_id": 2104,
            "label": "Ashfern bridge opens",
            "probability": 0.795,
            "rendered_percent": 79,
        },
        {
            "event_id": 3101,
            "label": "vs Gulls · Mar 2",
            "opponent_label": "vs Gulls",
            "probability": 0.425,
            "rendered_percent": 42,
        },
    ]
    game = copy.deepcopy(CONTRACT["games"][0]["page"])
    field_card = next(c for name, c in cards.items() if "one winner" in name)["data"]
    collection = {
        "sections": [
            {
                "members": [
                    {"type": "market", "id": 2103, "card": copy.deepcopy(field_card)},
                    {
                        "type": "event",
                        "id": 3101,
                        "card": copy.deepcopy(cards["a game card"]["data"]),
                    },
                ]
            }
        ]
    }
    items = [
        copy.deepcopy(cards["a yes-or-no card"]),
        copy.deepcopy(cards["a game card"]),
        {"type": "bundle", "data": {"kind": "theme", "items": [item]}},
        {
            "type": "bundle",
            "data": {
                "kind": "roundup",
                "items": [],
                "roundup": {"rows": round_up},
            },
        },
        {
            "type": "bundle",
            "data": {
                "kind": "theme",
                "items": [copy.deepcopy(cards["a yes-or-no card"])],
                "deadline_family": {"members": [deadline]},
            },
        },
        {"type": "collection", "data": {"slug": "ashfern"}},
        {"type": "concept", "data": {"key": "ashfern-games"}},
    ]
    pages = {2104: yes_no, 2103: field, 2205: dates}
    for page in pages.values():
        for row in page["outcomes"]:
            row["price_changed_at"] = EARLIER
    return {
        "items": items,
        "pages": pages,
        "games": {3101: game},
        "collections": {"ashfern": collection},
        "lines": {},
        "titles": {},
    }


def test_a_site_that_agrees_with_itself_has_nothing_to_report(tmp_path):
    number = reading_of(tmp_path, a_site(**whole_site()))
    assert number["off"] == [] and number["not_checked"] == []
    counts = number["surfaces"]
    assert list(counts) == list(sr.SURFACES)
    assert {s for s, row in counts.items() if not row["numbers"]} == {"page ladder"}
    assert all(row["same"] == row["numbers"] for row in counts.values())
    assert number["cards_not_compared"] == {"concept": 1}, "said, not passed over"


def plant(site, surface):
    """Put one wrong number on one surface; return what the reader sees there and on the page."""
    items = site["items"]
    if surface == "card":
        items[0]["data"]["top_outcomes"][0].update(
            probability=0.835, rendered_percent=83
        )
        return "market", 2104, "Yes", "83%", "79%"
    if surface == "card: a game":
        items[1]["data"]["current_odds"].update(
            home_probability=0.465, away_probability=0.535,
            home_rendered_percent=46, away_rendered_percent=54,
        )  # fmt: skip
        return "game", 3101, "home", "46%", "42%"
    if surface == "grouped card: a rung":
        points = items[2]["data"]["items"][0]["data"]["discover_card"][
            "threshold_points"
        ]
        points[1]["probability"] = 0.41
        return "market", 2205, day(STARTS[1], 1), "41%", "37%"
    if surface == "grouped card: a round-up row":
        items[3]["data"]["roundup"]["rows"][0]["rendered_percent"] = 80
        return "market", 2104, "Yes", "80%", "79%"
    if surface == "grouped card: a round-up's game":
        items[3]["data"]["roundup"]["rows"][1]["rendered_percent"] = 43
        return "game", 3101, "home", "43%", "42%"
    if surface == "grouped card: a deadline":
        items[4]["data"]["deadline_family"]["members"][0]["yes_rendered_percent"] = 80
        return "market", 2104, "Yes", "80%", "79%"
    members = site["collections"]["ashfern"]["sections"][0]["members"]
    if surface == "collection card":
        members[0]["card"]["discover_card"]["distribution_outcomes"][3].update(
            probability=0.14, rendered_percent=14
        )
        return "market", 2103, "Dana Hill", "14%", "10%"
    if surface == "collection card: a game":
        members[1]["card"]["current_odds"].update(home_rendered_percent=43)
        return "game", 3101, "home", "43%", "42%"
    if surface == "chart":
        site["lines"][("market", 2103)] = {
            "outcomes": [
                {
                    "outcome_id": n,
                    "history": [
                        {"timestamp": EARLIER, "probability": 0.9},
                        {"timestamp": SEEN, "probability": p},
                    ],
                }
                for n, p in ((31, 0.505), (32, 0.29), (33, 0.148), (34, 0.1))
            ]
        }
        return "market", 2103, "Blake Rivers", "29%", "25%"
    if surface == "chart: a game":
        site["lines"][("game", 3101)] = {
            "aggregate_line": [{"timestamp": SEEN, "home_probability": 0.47}]
        }
        return "game", 3101, "home", "47%", "42%"
    if surface == "browser title":
        name = site["pages"][2104]["name"]
        site["titles"][("market", 2104)] = f"80% chance: {name}"
        return "market", 2104, "Yes", "80%", "79%"
    if surface == "browser title: a leader":
        site["titles"][("market", 2103)] = "Avery Stone 51% - Who wins the Ashfern Cup?"
        return "market", 2103, "Avery Stone", "51%", "50%"
    assert surface == "browser title: a game"
    away, home = "Harbor City Gulls", "Ashfern Foxes"
    site["titles"][("game", 3101)] = f"{away} vs {home}: {away} 58%, {home} 45%"
    return "game", 3101, "home", "45%", "42%"


PLANTS = {
    "card": "differs",
    "card: a game": "differs",
    "grouped card: a rung": "differs",
    "grouped card: a round-up row": "printed differently",
    "grouped card: a round-up's game": "printed differently",
    "grouped card: a deadline": "printed differently",
    "collection card": "differs",
    "collection card: a game": "printed differently",
    "chart": "differs",
    "chart: a game": "differs",
    "browser title": "printed differently",
    "browser title: a leader": "printed differently",
    "browser title: a game": "differs",
}


@pytest.mark.parametrize("surface, verdict", PLANTS.items())
def test_one_wrong_number_is_found_on_the_surface_that_shows_it(
    surface, verdict, tmp_path
):
    site = whole_site()
    kind, of, answer, says, page_says = plant(site, surface)
    number = reading_of(tmp_path, a_site(**site))
    # A game card's two sides move together; the side named in the plant is the one looked for.
    here = [row for row in number["off"] if row["answer"] == answer]
    assert here == [
        {
            "surface": surface.split(":")[0],
            kind: of,
            "answer": answer,
            "says": says,
            "page_says": page_says,
            "verdict": verdict,
        }
    ]
    assert all(row["surface"] == surface.split(":")[0] for row in number["off"])


def test_a_ladder_on_its_own_page_is_held_to_the_same_number(tmp_path):
    """The page's rungs wear the numbers at its top."""
    page = copy.deepcopy(CONTRACT["pages"][3]["page"])
    card = {
        "type": "futures",
        "data": {"id": 2101, "price_observed_at": SEEN, "top_outcomes": []},
    }
    card["data"]["top_outcomes"] = copy.deepcopy(page["outcomes"])
    number = reading_of(tmp_path, a_site([card], {2101: page}))
    rungs = number["surfaces"]["page ladder"]
    assert number["off"] == [] and (rungs["numbers"], rungs["same"]) == (3, 3)


# ── what could not be compared is counted, never passed over ──────────────────


def test_numbers_that_cannot_be_checked_are_counted_apart(tmp_path):
    site = whole_site()
    del site["pages"][2205]  # the page behind the grouped ladder does not answer
    rows = site["items"][3]["data"]["roundup"]["rows"]
    rows[0].update(market_id=2103, label="Somebody else wins")  # which answer is meant?
    site["games"][3101]["status"] = "completed"  # its page shows a result
    number = reading_of(tmp_path, a_site(**site))

    why = Counter((row["surface"], row["why"]) for row in number["not_checked"])
    assert why == {
        ("grouped card", "its page was not read"): 6,
        ("grouped card", "no such answer on its page"): 1,
        ("grouped card", "its page shows no chance"): 1,
        ("card", "its page shows no chance"): 2,
        ("collection card", "its page shows no chance"): 2,
    }
    grouped = number["surfaces"]["grouped card"]
    assert (grouped["members"], grouped["members_not_read"]) == (4, 1)
    assert grouped["not checked"] == 8 and number["off"] == []


def test_an_answer_that_left_its_own_page_is_a_difference_and_not_a_gap():
    """A card names the page's own answers, so one that is missing there is wrong."""
    card = {"id": 1, "price_observed_at": SEEN}
    card["top_outcomes"] = [{"id": 5, "name": "Avery Stone", "probability": 0.4}]
    page = {"outcomes": [{"id": 6, "name": "Blake Rivers", "probability": 0.4}]}
    [(_, there, verdict)] = sr.compare(
        sr.on_a_market_card(card, "card"), sr.on_a_market_page(page)
    )
    assert (there, verdict) == (None, "differs")


def test_reading_fewer_pages_says_how_many_members_were_left_out(tmp_path):
    items, pages = grouped_feed(EARLIER)
    number = reading_of(tmp_path, a_site(items, pages), cards=5)
    grouped = number["surfaces"]["grouped card"]
    assert (grouped["members"], grouped["members_not_read"]) == (36, 31)
    assert grouped["differs"] == 3, "markets 1, 3 and 5 were read"


def test_titles_can_be_left_unread(tmp_path):
    number = reading_of(tmp_path, a_site(**whole_site()), titles=0)
    assert number["surfaces"]["browser title"]["numbers"] == 0, "shown as none read"
    assert number["surfaces"]["chart"]["numbers"] > 0 and number["off"] == []


def test_a_collection_that_does_not_answer_is_said(tmp_path):
    number = reading_of(tmp_path, a_site(**{**whole_site(), "collections": {}}))
    assert number["cards_not_compared"] == {"concept": 1, "collection": 1}
    assert number["surfaces"]["collection card"]["numbers"] == 0


def test_a_rung_whose_price_has_moved_since_wears_no_served_percent():
    top = [{"id": 1, "name": "Above 10", "probability": 0.795, "rendered_percent": 79}]
    drawn = {"threshold_points": [{"label": "Above 10", "probability": 0.7}]}
    card = {"id": 5, "top_outcomes": top, "discover_card": drawn}
    assert [n.text for n in sr.on_a_market_card(card, "card")] == ["79%", "70%"]


def test_a_rung_below_the_three_highest_wears_the_share_on_its_own_board_row():
    top = [{"id": 1, "name": "$30", "probability": 0.12, "rendered_percent": 12}]
    rungs = [("$30", 0.12), ("$40", 0.12), ("$50", 0.12), ("$60", 0.045), ("$70", 0.5)]
    board = [("$30", 0.12, 13), ("$40", 0.12, 11), ("$60", 0.045, 4), ("$70", 0.6, 60)]
    card = {
        "id": 5,
        "top_outcomes": top,
        "discover_card": {
            "suggested_format": "threshold_heatmap",
            "field_is_a_race": True,
            "threshold_points": [{"label": n, "probability": p} for n, p in rungs],
            "distribution_outcomes": [
                {"label": n, "probability": p, "rendered_percent": w}
                for n, p, w in board
            ],
        },
    }
    assert {n.name: n.text for n in sr.on_a_market_card(card, "card")} == {
        "$30": "12%",  # its own among the three highest
        "$40": "11%",  # its own row, at the same price
        "$50": "12%",  # no row: a highest answer at its price
        "$60": "4%",  # its own row, where rounding says 5%
        "$70": "50%",  # its row came with another price
    }


def test_a_races_row_without_its_own_share_rounds_itself():
    """The website never gives a race's row the percent of another answer."""
    top = [
        {"id": 1, "name": "Avery Stone", "probability": 0.405, "rendered_percent": 40}
    ]
    row = {"label": "Avery Stone", "probability": 0.405}
    board = {"suggested_format": "outcome_distribution", "distribution_outcomes": [row]}
    for race, prints in [(True, ["40%", "41%"]), (False, ["40%"])]:
        card = {
            "id": 5,
            "top_outcomes": top,
            "discover_card": board | {"field_is_a_race": race},
        }
        assert [n.text for n in sr.on_a_market_card(card, "card")] == prints


@pytest.mark.parametrize(
    "words, side",
    [
        ("vs Gulls · Mar 2", None),
        ("vs Gulls", "home"),
        ("at Foxes", "away"),
        ("Gulls at Foxes: Foxes", "home"),
        ("Gulls at Foxes: Gulls", "away"),
        ("Harbor City Gulls", "away"),
        ("vs Harbor City", "home"),
        # Both teams, a team that is not playing, and a sentence name no side.
        ("Gulls at Foxes", None),
        ("Otters", None),
        ("Foxes win by ten", None),
    ],
)
def test_a_round_ups_game_row_names_its_side_in_words_of_its_own(words, side):
    page = sr.on_a_game_page(CONTRACT["games"][0]["page"])
    row = {"event_id": 3101, "label": words, "probability": 0.5}
    [number] = sr.on_a_round_up({"rows": [row]}, at=0.0)
    there = sr._find(number, page)
    assert (there and there.answer) == side


def test_a_team_is_not_found_inside_a_longer_word():
    away = sr.There("away", "Bay Hornets", 0.4, "40%", None)
    home = sr.There("home", "Vale Nets", 0.6, "60%", None)
    row = {"event_id": 1, "label": "Hornets at Nets: Nets", "probability": 0.6}
    [number] = sr.on_a_round_up({"rows": [row]}, at=0.0)
    assert sr._find(number, [away, home]) is home


def test_a_folder_from_before_grouped_cards_can_still_be_judged(tmp_path):
    item, page = ladder_market(7, STARTS[0], 6)
    page["outcomes"][2].update(probability=0.48, rendered_percent=48)
    sr._save(tmp_path, "market_7", {"at": 0.0, "card": item["data"], "page": page})
    reading = sr.judge(tmp_path)
    assert reading["cards"]["differs"] == [7]
    assert [row["says"] for row in reading["one_number"]["off"]] == ["52%"]
