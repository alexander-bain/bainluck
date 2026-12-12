from types import SimpleNamespace as NS

import pytest
from app.utils.search_market_scope import order_markets, scoped_markets


def market(mid, name, *options, category="", kind="", priced=True):
    return NS(
        id=mid,
        name=name,
        category=category,
        market_type=kind,
        outcomes=[NS(name=v) for v in options],
        priced=priced,
    )


def ids(query, rows):
    fits = scoped_markets(rows, query, [])
    return [m.id for m in order_markets(fits, query, lambda m: not m.priced)]


def test_exact_titles_keep_peers_and_real_option_evidence():
    rows = [
        market(1, "Blue Water song festival"),
        market(2, "Blue Water"),
        market(3, "BLUE WATER?"),
        market(4, "Song of the year", "Blue Water"),
    ]
    assert ids("Blue Water", rows) == [2, 3, 4]
    assert ids("Blue", rows) == [1, 2, 3, 4]


@pytest.mark.parametrize(
    "query,right,wrong",
    [
        ("Gala 2027 tropical", "Gala 2027 tropical album", "Gala 2027 rock album"),
        ("Bayport weather", "Bayport weather tomorrow", "Bayport home prices"),
        ("Gala Best Actor", "Gala Best Actor", "Gala Best Supporting Actor"),
        ("Hilltop temperature", "Hilltop temperature high", "Bayport temperature high"),
        ("Gala supporting actor", "Gala supporting actor winner", "Gala actor winner"),
        ("Bayport Metro", "Bayport Metro prices", "Hilltop Metro prices"),
        (
            "Bayport home prices",
            "Bayport Metro median home value",
            "Hilltop Metro median home value",
        ),
        ("Mira theme", "Mira theme singer", "Mira cast"),
        ("2029 Gala", "2029 Gala album", "Gala album"),
        ("Gala 2027 album", "Gala 2027 album", "Gala 2028 album"),
        ("Hilltop hockey", "Hilltop hockey season", "Hilltop election"),
        ("Hilltop mayor", "Hilltop mayor election", "Bayport mayor election"),
        ("Firefly Mars", "Firefly to Mars", "Firefly price in Mar"),
    ],
)
def test_requested_terms_are_owned_by_one_market(query, right, wrong):
    assert ids(query, [market(1, wrong), market(2, right)]) == [2]
    assert ids(query, [market(1, wrong)]) == []


def test_one_option_owns_the_name_and_cannot_supply_the_year():
    rows = [
        market(1, "Gala 2027", "Mara Hill", "Bea Quill"),
        market(2, "Gala 2027", "Mara Quill"),
        market(3, "Gala", "Mara Quill 2027"),
    ]
    assert ids("Gala 2027 Mara Quill", rows) == [2]


def test_line_and_missing_number_cannot_lead_a_topic():
    rows = [
        market(1, "Port City", priced=False),
        market(2, "Port City", kind="spread"),
        market(3, "Port City"),
    ]
    assert ids("Port", rows) == [3, 2, 1]
    assert ids("Port", rows[:2]) == [1]
    assert ids("Port", rows[1:2]) == []
    assert ids("Port City spread", [market(4, "Port City spread")]) == [4]


def test_alias_and_explicit_weather_category():
    assert ids(
        "Bayport forecast",
        [market(1, "Bayport wind", category="weather"), market(2, "Bayport house")],
    ) == [1]
    row = market(3, "Hilltop Champion")
    assert scoped_markets([row], "Hilltop winner", [("winner", "champion")]) == [row]
