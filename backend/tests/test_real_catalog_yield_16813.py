"""Real-listing eligibility for derived cards (#16813). Every contest and entrant is invented."""

from __future__ import annotations

import itertools
import json
import random

import pytest

from app.utils import derived_cu_review as review
from app.utils.derived_cu_field import (
    allotted_percents,
    option_field_fault,
    price_scale,
    read_contest,
    series_key,
    served_percents,
)
from app.utils.graded_card import rendered_percent
from app.utils.outcome_display import normalize_display_probs
from scripts import stage_derived_cu_candidates as staging

# --- fixtures ----------------------------------------------------------------------


def entity(sid, name, domain, kind="team", **facts):
    prop = {"home_state": "venue_address_state", "country": "country", "handedness": "playing_hand"}
    return {
        "seed_id": sid,
        "name": name,
        "domain": domain,
        "kind": kind,
        "verified_facts": {
            key: {
                "value": value,
                "source": "espn" if key == "home_state" else "official_roster",
                "source_id": str(sid),
                "source_url": "https://github.com/fixture/teams",
                "property_id": prop[key],
                "verified_at": "2000-01-01",
            }
            for key, value in facts.items()
        },
    }


@pytest.fixture
def catalog(tmp_path):
    rows = [
        entity(1, "Tarn Foxes", "football", home_state="Utah"),
        entity(2, "Marlow Owls", "football", home_state="Utah"),
        entity(3, "Pell Badgers", "football", home_state="Ohio"),
        entity(4, "Elm Herons", "basketball", home_state="Utah"),
        entity(5, "Dover Larks", "basketball", home_state="Ohio"),
        entity(6, "Rowan Vale", "basketball", "person", country="Eastland"),
    ]
    path = tmp_path / "catalog.json"
    path.write_text(json.dumps({"schema_version": 1, "entities": rows}))
    return staging.load_catalog(path)


FOOTBALL = [("Tarn Foxes", 0.40), ("Marlow Owls", 0.25), ("Pell Badgers", 0.20), ("Ash Crows", 0.15)]
HOOPS = [("Elm Herons", 0.30), ("Dover Larks", 0.28), ("Kite Hares", 0.22), ("Oak Wrens", 0.20)]


def market(mid=1, name="Pro Football: 2031 Champion", rows=FOOTBALL, domain="football", **extra):
    """A field as the venues list it, with a healthy book on every option."""
    return {
        "id": mid,
        "name": name,
        "domain": domain,
        "status": "open",
        "mutually_exclusive": True,
        "raw_mass": round(sum(p for _, p in rows), 6),
        "unpriced_options": 0,
        "shared_win": None,
        "outcomes": [
            {
                "id": mid * 100 + i,
                "name": label,
                "probability": p,
                "bid": round(p - 0.01, 6),
                "ask": round(p + 0.01, 6),
                "quote_age_hours": 1,
            }
            for i, (label, p) in enumerate(rows)
        ],
        **extra,
    }


def run(catalog, *markets):
    return staging.stage(list(markets), catalog, include_rodeo=True)


def refusal(catalog, one):
    result = run(catalog, one)
    assert result["cards"] == []
    (reason,) = result["rejected_markets"]
    return reason


# --- the percentages ---------------------------------------------------------------


def printed(rows):
    """What a reader sees. A field the API did not scale is rounded a row at a time."""
    return [r.get("rendered_percent", rendered_percent(r["probability"])) for r in rows]


def served(probs, names="abcdefghij", *, books=False):
    rows = [
        {"id": i + 1, "name": names[i], "probability": p, **({"kalshi_no_bid": False} if books else {})}
        for i, p in enumerate(probs)
    ]
    normalize_display_probs(rows, question="Cup")
    return json.loads(json.dumps(rows))


@pytest.mark.parametrize(
    "probs, printed",
    [
        ((0.334, 0.333, 0.333), [34, 33, 33]),
        # Three equal remainders: dividing the rounded output again breaks the tie the other way.
        ((0.22, 0.40, 0.58), [19, 33, 48]),
        # Rounding leaves this one a hair over one.
        ((0.15, 0.39, 0.49), [14, 38, 48]),
        ((0.30, 0.30, 0.30), [34, 33, 33]),
    ],
)
def test_the_apis_own_percentages_are_reproduced_in_every_row_order(probs, printed):
    rows = served(probs)
    assert [r["rendered_percent"] for r in rows] == printed
    rng = random.Random(1)
    for _ in range(12):
        rng.shuffle(rows)
        assert served_percents(rows) == [r["rendered_percent"] for r in rows]


@pytest.mark.parametrize("books", [False, True])
def test_random_fields_have_the_apis_answer_and_no_other(books):
    """Cent and tenth-of-a-cent books, with none, one or several legs at the floor."""
    rng = random.Random(5)
    matched = floored = lonely = 0
    for n in range(4000):
        size = rng.randint(2, 8)
        cents = rng.randint(0, 3) if n % 2 else 0
        shares = [rng.randint(2, 90) for _ in range(size)]
        mass = rng.uniform(0.96, 1.5)
        raws = [round(s / sum(shares) * mass, rng.choice((2, 3, 4))) for s in shares] + [0.01] * cents
        rng.shuffle(raws)
        rows = served(raws, "abcdefghijk", books=books)
        if len(rows) != len(raws):
            continue
        shown = printed(rows)
        matched += 1
        floored += bool(0.01 in raws)
        assert served_percents(rows, raw_mass=round(sum(raws), 6)) == shown, raws
        # No allotment here is no whole percentage on the page: its rule for independent prices.
        alone = allotted_percents(rows, raw_mass=round(sum(raws), 6)) is None
        assert alone is not any("rendered_percent" in row for row in rows), raws
        lonely += alone
    assert matched > 3000 and floored > 1000 and (books or lonely > 50)


def test_a_misplaced_point_is_a_stale_quote_and_a_partial_field_is_checked_whole(catalog):
    rows = [("Tarn Foxes", 0.334), ("Marlow Owls", 0.333), ("Pell Badgers", 0.333)]
    good = market(rows=rows)
    for row, percent in zip(good["outcomes"], (33, 33, 34), strict=True):
        row["rendered_percent"] = percent
    # Equal remainders go by name: Marlow, then Pell. Tarn has the largest.
    assert refusal(catalog, good) == "stale_quote"
    for row, percent in zip(good["outcomes"], (34, 33, 33), strict=True):
        row["rendered_percent"] = percent
    assert run(catalog, good)["cards"]
    del good["outcomes"][1]["rendered_percent"]
    assert run(catalog, good)["cards"]
    good["outcomes"][0]["rendered_percent"] = 33
    assert refusal(catalog, good) == "stale_quote"


def test_a_floor_priced_option_prints_zero_and_the_rest_still_make_a_hundred():
    rows = served((0.01, 0.50, 0.51))
    shown = [r["rendered_percent"] for r in rows]
    assert shown[0] == 0 and sum(shown) == 100
    assert served_percents(rows, raw_mass=1.02) == shown
    # The served number alone does not say it was the floor, and another total denies it.
    assert served_percents(rows) != shown
    assert served_percents(rows, raw_mass=1.05) != shown


@pytest.mark.parametrize(
    "raws",
    [
        (0.334, 0.333, 0.323, 0.01),  # comes to one only with the cent: not scaled
        (0.104, 0.172, 0.15, 0.574, 0.01),  # 0.9999999999999999 before the cent: not scaled either
        (0.5, 0.3, 0.2, 0.01),  # exactly one before the cent: scaled by one
        (0.336, 0.336, 0.328, 0.01),
        # a blended price that is served at the floor's own value
        (0.0101, 0.249975, 0.249975, 0.249975, 0.249975),
        (0.345, 0.335, 0.31, 0.01, 0.01),
        (0.125, 0.125, 0.745, 0.01),
    ],
)
@pytest.mark.parametrize("books", [False, True])
def test_a_field_that_comes_to_one_is_read_as_the_api_reads_it(raws, books):
    rows = served(raws, books=books)
    for turned in (rows, rows[::-1]):
        assert served_percents(turned, raw_mass=round(sum(raws), 6)) == printed(turned)


def booked(probs, *, books, shown=True):
    """One field from raw cent prices through the display code, as the exporter would send it."""
    names = ["Ash Crows", "Marlow Owls", "Pell Badgers", "Tarn Foxes"]
    rows = served(probs, names, books=books)
    one = market(name="Harbour Cup", rows=[(r["name"], r["probability"]) for r in rows], raw_mass=round(sum(probs), 6))
    for row, raw, source in zip(one["outcomes"], probs, rows, strict=True):
        row.update(bid=round(raw - 0.005, 6), ask=round(raw + 0.005, 6))
        if books:
            row["kalshi_no_bid"] = False
        if shown:
            row["rendered_percent"] = printed([source])[0]
    return one, printed(rows)


def page_calls_independent(probs, *, books):
    """The market page's own rule: a field it gave no whole percentages has independent prices."""
    return not any("rendered_percent" in row for row in served(probs, books=books))


@pytest.mark.parametrize("books", [True, False])
@pytest.mark.parametrize(
    "probs, booked_answer, bare_answer",
    [
        ((0.40, 0.30, 0.29, 0.01), [40, 30, 29, 1], [40, 30, 29, 1]),
        ((0.334, 0.333, 0.333, 0.01), [33, 33, 33, 1], [34, 33, 33, 0]),
    ],
)
def test_one_book_has_one_answer_in_every_order(catalog, probs, booked_answer, bare_answer, books):
    """The Checker's case: the cent was read as a price or as the floor, whichever was asked for."""
    one, shown = booked(probs, books=books)
    bare, _ = booked(probs, books=books, shown=False)
    assert shown == (booked_answer if books else bare_answer)
    if page_calls_independent(probs, books=books):
        # A cent at the floor under a field that comes to less than one: the page allots nothing.
        assert not books and probs[0] == 0.40
        for order in itertools.permutations(range(4)):
            for given in (one, bare):
                assert refusal(catalog, {**given, "outcomes": [given["outcomes"][i] for i in order]}) == "independent_prices"
        return
    cards = run(catalog, one)["cards"]
    assert cards
    for order in itertools.permutations(range(4)):
        for given in (one, bare):
            turned = {**given, "outcomes": [given["outcomes"][i] for i in order]}
            field, _ = staging._field(turned, catalog)
            assert [r["rendered_percent"] for r in field["outcomes"]] == shown
            assert run(catalog, turned)["cards"] == cards
        for i, j in itertools.permutations(range(4), 2):
            wrong = json.loads(json.dumps({**one, "outcomes": [one["outcomes"][k] for k in order]}))
            by_id = {r["id"]: r for r in wrong["outcomes"]}
            by_id[one["outcomes"][i]["id"]]["rendered_percent"] += 1
            by_id[one["outcomes"][j]["id"]]["rendered_percent"] -= 1
            assert refusal(catalog, wrong) == "stale_quote"


@pytest.mark.parametrize(
    "probs, scale",
    [
        ((0.50, 0.28, 0.16, 0.01), 1.0),  # under one without the cent: left alone
        ((0.50, 0.30, 0.24, 0.01), 1.04),  # scaled, with the cent outside the divisor
        ((0.42, 0.30, 0.20, 0.12), 1.04),
        ((0.40, 0.30, 0.18, 0.08), 0.96),
    ],
)
def test_a_quote_is_compared_with_the_venues_own_price(catalog, probs, scale):
    """The Checker's case: a field the site never scaled was multiplied by its mass, off its own book."""
    one, _ = booked(probs, books=False)
    assert price_scale(one["outcomes"], one["raw_mass"]) == pytest.approx(scale)
    if page_calls_independent(probs, books=False):
        assert scale == 1.0 and refusal(catalog, one) == "independent_prices"
        return
    for i in range(3):
        for order in itertools.permutations(range(4)):
            near, off = (json.loads(json.dumps({**one, "outcomes": [one["outcomes"][k] for k in order]})) for _ in "ab")
            assert "price_outside_quote" not in run(catalog, near)["rejected_markets"]
            for row in off["outcomes"]:
                if row["id"] == one["outcomes"][i]["id"]:
                    row.update(bid=round(probs[i] - 0.03, 6), ask=round(probs[i] - 0.02, 6))
            assert refusal(catalog, off) == "price_outside_quote"


def test_a_field_served_as_the_venue_priced_it_is_left_at_that():
    rows = [{"probability": p} for p in (0.50, 0.30, 0.17)]
    assert price_scale(rows, 0.97) == 1.0


def beside_a_catchall(probs, names="abcdefghij"):
    """What the site prints for a booked field whose catch-all nobody bids on."""
    rows = [{"id": i + 1, "name": names[i], "probability": p, "kalshi_no_bid": False} for i, p in enumerate(probs)]
    rows.append({"id": 99, "name": "zz", "probability": 0.01, "kalshi_no_bid": True, "ask_ceiling": 0.01})
    normalize_display_probs(rows, question="Cup")
    return json.loads(json.dumps(rows[:-1]))


def test_a_field_beside_an_unpriced_catchall_gets_the_points_the_site_gives_it(catalog):
    """The Checker's case: 0.344/0.333/0.313 is 35/33/31 on the site, and a row at a time it is 34/33/31."""
    listed = [("Tarn Foxes", 0.344), ("Marlow Owls", 0.333), ("Pell Badgers", 0.313)]
    for order in itertools.permutations(listed):
        site = beside_a_catchall([p for _, p in order])
        assert sorted(printed(site), reverse=True) == [35, 33, 31]
        assert served_percents(site, raw_mass=0.99, unpriced_beside=True) == printed(site)
        assert served_percents(site, raw_mass=0.99) == [rendered_percent(p) for _, p in order]

        def field(points=None, **extra):
            one = market(rows=list(order), raw_mass=0.99, **extra)
            for row, shown in zip(one["outcomes"], points or [None] * 3):
                row["kalshi_no_bid"] = False
                if shown is not None:
                    row["rendered_percent"] = shown
            return one

        beside = {"unpriced_catchall": True, "outcome_prices_are_independent": False}
        bare = run(catalog, field(**beside))["cards"]
        assert bare and run(catalog, field(printed(site), **beside))["cards"] == bare
        assert refusal(catalog, field([rendered_percent(p) for _, p in order], **beside)) == "stale_quote"
        # The omitted row may have no book at all. Then the page allots nothing and says so,
        # and the same three rows are refused. Not saying which is refused too.
        assert refusal(catalog, field(unpriced_catchall=True, outcome_prices_are_independent=True)) == "independent_prices"
        assert refusal(catalog, field(unpriced_catchall=True)) == "missing_evidence"
        # With no such row the page scales a booked field to a hundred. Left under one, it is not the page's.
        assert refusal(catalog, field(printed(site))) == "independent_prices"
        assert refusal(catalog, field([rendered_percent(p) for _, p in order])) == "independent_prices"


def test_random_booked_fields_beside_a_catchall_match_the_site():
    rng = random.Random(16813)
    for _ in range(3000):
        size = rng.randint(2, 7)
        cuts = sorted(rng.sample(range(1, 990), size - 1))
        # Under a hundred the site allots what there is. Over it, it scales the field as ever.
        probs = [(b - a) / 1000 for a, b in zip([0, *cuts], [*cuts, rng.randint(max(cuts) + 1, 1080)])]
        rng.shuffle(probs)
        site = beside_a_catchall(probs)
        assert served_percents(site, raw_mass=round(sum(probs), 6), unpriced_beside=True) == printed(site), probs


def beside_an_unpriced_option(probs, names):
    """What the site prints for a field with no recorded books whose "Other" has no price."""
    rows = [{"id": i + 1, "name": n, "probability": p} for i, (n, p) in enumerate(zip(names, probs))]
    rows.append({"id": 99, "name": "Other", "probability": None})
    normalize_display_probs(rows, question="Cup")
    return json.loads(json.dumps(rows[:-1]))


def test_a_one_cent_option_beside_an_unpriced_other_prints_what_the_site_prints(catalog):
    """The Checker's case: the site divides by 1.01 and prints 40/26/34/0, so Utah's two teams are 66."""
    books = {"Tarn Foxes": (0.40, 0.41), "Marlow Owls": (0.25, 0.26), "Pell Badgers": (0.33, 0.35), "Ash Crows": (0.009, 0.011)}
    for order in itertools.permutations(books):
        mids = [round(sum(books[name]) / 2, 6) for name in order]
        site = beside_an_unpriced_option(mids, order)
        assert dict(zip(order, printed(site))) == {"Tarn Foxes": 40, "Marlow Owls": 26, "Pell Badgers": 34, "Ash Crows": 0}

        def field(points=None, served=site, **extra):
            one = market(rows=[(r["name"], r["probability"]) for r in served], raw_mass=1.01, **extra)
            for row, shown in zip(one["outcomes"], points or [None] * 4):
                row["bid"], row["ask"] = books[row["name"]]
                if shown is not None:
                    row["rendered_percent"] = shown
            return one

        beside = {"unpriced_catchall": True, "outcome_prices_are_independent": False}
        bare = run(catalog, field(**beside))["cards"]
        assert [c["answer_rp"] for c in bare if c["card_kind"] == "group_by_fact"] == [66]
        assert run(catalog, field(printed(site), **beside))["cards"] == bare
        alone = [rendered_percent(r["probability"]) for r in site]
        assert alone != printed(site) and refusal(catalog, field(alone, **beside)) == "stale_quote"
        # Without the Other row the site has a complete field, and its own numbers pass there too.
        whole = served(mids, order)
        assert run(catalog, field(printed(whole), served=whole))["cards"]


def test_an_omitted_option_with_no_book_is_told_apart_by_the_pages_own_word(catalog):
    """The Checker's case: one snapshot described two displays, a 67 group and independent prices."""
    books = {"Tarn Foxes": (0.34, 0.35), "Marlow Owls": (0.32, 0.33), "Pell Badgers": (0.31, 0.33)}
    for order in itertools.permutations(books):
        prices = [round(sum(books[name]) / 2, 6) for name in order]

        def page(other):
            rows = [{"id": i + 1, "name": n, "probability": p, "kalshi_no_bid": False} for i, (n, p) in enumerate(zip(order, prices))]
            rows.append({"id": 99, "name": "Other", **other})
            normalize_display_probs(rows, question="Cup")
            return json.loads(json.dumps(rows[:-1]))

        no_bid = page({"probability": 0.01, "kalshi_no_bid": True, "ask_ceiling": 0.01})
        no_book = page({"probability": None})
        assert dict(zip(order, printed(no_bid))) == {"Tarn Foxes": 35, "Marlow Owls": 32, "Pell Badgers": 32}
        # With no book on the omitted row the page allots nothing: the rows show 35/33/32 and
        # the detail route calls the prices independent.
        assert not any("rendered_percent" in row for row in no_book)
        assert dict(zip(order, printed(no_book))) == {"Tarn Foxes": 35, "Marlow Owls": 33, "Pell Badgers": 32}
        assert [r["probability"] for r in no_bid] == [r["probability"] for r in no_book] == prices

        def field(points=None, **extra):
            one = market(rows=list(zip(order, prices)), raw_mass=0.99, unpriced_catchall=True, **extra)
            for row, shown in zip(one["outcomes"], points or [None] * 3):
                row["bid"], row["ask"] = books[row["name"]]
                row["kalshi_no_bid"] = False
                if shown is not None:
                    row["rendered_percent"] = shown
            return one

        # The two displays are one snapshot until it carries the page's word.
        assert refusal(catalog, field()) == refusal(catalog, field(printed(no_bid))) == "missing_evidence"
        assert refusal(catalog, field(printed(no_book))) == "missing_evidence"
        for points in (None, printed(no_book)):
            assert refusal(catalog, field(points, outcome_prices_are_independent=True)) == "independent_prices"
        told = run(catalog, field(outcome_prices_are_independent=False))["cards"]
        assert [c["answer_rp"] for c in told if c["card_kind"] == "group_by_fact"] == [67]
        assert run(catalog, field(printed(no_bid), outcome_prices_are_independent=False))["cards"] == told
        assert refusal(catalog, field(printed(no_book), outcome_prices_are_independent=False)) == "stale_quote"


def test_a_field_the_page_left_unscaled_is_held_to_its_own_book(catalog):
    """Beside a catch-all nobody bids on the page allots 95 points and scales nothing."""
    rows = [("Tarn Foxes", 0.60), ("Marlow Owls", 0.20), ("Pell Badgers", 0.15)]
    one = market(rows=rows, raw_mass=0.95, unpriced_catchall=True, outcome_prices_are_independent=False)
    for row in one["outcomes"]:
        row["kalshi_no_bid"] = False
    assert price_scale(one["outcomes"], 0.95) == 1.0
    field, _ = staging._field(one, catalog)
    assert [r["rendered_percent"] for r in field["outcomes"]] == [60, 20, 15]
    assert run(catalog, one)["cards"]
    one["outcomes"][0].update(bid=0.565, ask=0.575)  # where the price would be if it had been scaled
    assert refusal(catalog, one) == "price_outside_quote"


@pytest.mark.parametrize("booked", [False, True])
def test_random_fields_beside_an_unpriced_option_match_the_site(booked):
    """Under, at and over a hundred, with and without one-cent options, and the price comes back."""
    rng = random.Random(16813)
    for _ in range(4000):
        size = rng.randint(2, 7)
        cuts = sorted(rng.sample(range(1, 990), size - 1))
        top = rng.choice([1000, rng.randint(max(cuts) + 1, 1090), rng.randint(max(cuts) + 1, 1090), 1700])
        probs = [(b - a) / 1000 for a, b in zip([0, *cuts], [*cuts, top])]
        if rng.random() < 0.5:
            probs[rng.randrange(size)] = 0.01
        probs = [p for p in probs if 0 < p <= 1]
        if len(probs) < 2:
            continue
        rng.shuffle(probs)
        raw = round(sum(probs), 6)
        site = beside_a_catchall(probs) if booked else beside_an_unpriced_option(probs, "abcdefgh")
        assert served_percents(site, raw_mass=raw, unpriced_beside=True) == printed(site), probs
        # The page's own rule for independent prices: it gave no row a whole percentage.
        allotted = allotted_percents(site, raw_mass=raw, unpriced_beside=True)
        assert (allotted is None) is not any("rendered_percent" in row for row in site), probs
        scale = price_scale(site, raw)
        for row, price in zip(site, probs):
            assert row["probability"] * scale == pytest.approx(price, abs=2e-4 if price == 0.01 else 2e-6)


def test_an_unpriced_option_with_no_books_leaves_a_field_under_a_hundred_as_it_is():
    """The site calls that field incomplete. It scales nothing and rounds each row alone."""
    rows = [{"id": i + 1, "name": n, "probability": p} for i, (n, p) in enumerate(zip("abc", (0.344, 0.333, 0.313)))]
    assert served_percents(rows, raw_mass=0.99, unpriced_beside=True) == served_percents(rows, raw_mass=0.99) == [34, 33, 31]
    assert price_scale(rows, 0.99) == 1.0
    # One recorded book is enough for the site, unless a row without one sits at the floor.
    for floor_row in (False, True):
        half = [{"id": i + 1, "name": n, "probability": p, **({"kalshi_no_bid": False} if i else {})}
                for i, (n, p) in enumerate(zip("abc", (0.01, 0.526, 0.456) if floor_row else (0.344, 0.333, 0.313)))]
        site = json.loads(json.dumps(half)) + [{"id": 99, "name": "zz", "probability": 0.01, "kalshi_no_bid": True}]
        normalize_display_probs(site, question="Cup")
        assert served_percents(half, raw_mass=0.99, unpriced_beside=True) == printed(site[:-1])
        assert printed(site[:-1]) == ([1, 53, 46] if floor_row else [35, 33, 31])


@pytest.mark.parametrize("lost", ["bid", "ask"])
def test_half_a_book_is_counted_as_no_book(lost):
    one = market()
    del one["outcomes"][2][lost]
    assert staging.evidence_gaps([one])["no_book"] == 1 and staging.evidence_gaps([market()])["no_book"] == 0


@pytest.mark.parametrize("league", ["NHL", "Pro Hockey", "MLS", "WNBA", "NBA", "Pro Basketball"])
@pytest.mark.parametrize("side", ["Eastern", "Western"])
def test_a_conference_belongs_to_its_own_league(catalog, league, side):
    """The Checker's case: every conference counted as basketball, so one league took two places."""
    names = [f"{league}: 2031 Champion", f"{league}: 2031 {side} Conference Champion"]
    names += [f"{w} Cup" for w in ("Ash", "Bay", "Cedar", "Dell", "Elm", "Fen", "Glen", "Hill")]
    markets = [market(mid=n, name=name, domain="sports") for n, name in enumerate(names, 1)]
    series = {m["id"]: series_key(m["name"]) for m in markets}
    assert series[1] == series[2] and len(set(series.values())) == 9
    batch = review.review_batch(run(catalog, *markets)["cards"], max_derived_per_run=30, synthetic=False, series_by_market=series)
    assert len(batch["drafts"]) == 9
    # With no league named, nobody can say whose conference it is.
    assert read_contest(f"2031 {side} Conference Championship Winner") is None


@pytest.mark.parametrize("wordings", [
    ("Who will win the 2031 British Open?", "2032 British Open Winner"),
    ("Who will win the 2031 Open Championship?", "2032 Men's Open Championship Winner"),
    ("Who will win the 2031 Masters?", "2032 Masters Winner"),
])
def test_one_event_asked_two_ways_has_one_place(catalog, tmp_path, monkeypatch, capsys, wordings):
    """The Checker's case: the budget's key kept the wording that the title reader had dropped."""
    names = [*wordings, *(f"{w} Cup" for w in ("Ash", "Bay", "Cedar", "Dell", "Elm", "Fen", "Glen", "Hill"))]
    markets = [market(mid=n, name=name, domain="golf") for n, name in enumerate(names, 1)]
    for row in markets[1]["outcomes"]:
        row["name"] = "New " + row["name"]
    assert read_contest(wordings[0]).series == series_key(wordings[0]) == series_key(wordings[1])
    monkeypatch.setattr(staging, "load_catalog", lambda: catalog)
    source, target = tmp_path / "in.json", tmp_path / "out.json"
    source.write_text(json.dumps({"markets": markets}))
    staging.main([str(source), "--review-batch", "--max-derived-per-run", "30", "--output", str(target)])
    assert json.loads(capsys.readouterr().out) == {"Rodeo": 9}


def test_every_readable_title_has_the_series_its_contest_has():
    for title in ("Who will win the 2031 Harbour Cup?", "2031 Women's US Open Winner", "NHL: 2031 Champion",
                  "Oscars 2031: Best Actor Winner", "Latvia: Supernova 2031 Winner", "Cedar Cup"):
        assert read_contest(title).series == series_key(title)


def test_a_ten_cent_spread_is_wide_at_every_price(catalog):
    """The Checker's case: 0.35 - 0.25 is a hair under 0.10 as floats, so half of them passed."""
    for spread, wide in ((9, False), (10, True), (11, True)):
        for bid in range(5, 85):
            price = (bid + spread / 2) / 100
            rest = 1 - price
            one = market(name="Harbour Cup", rows=[("Tarn Foxes", price), ("Marlow Owls", rest * 0.6), ("Pell Badgers", rest * 0.4)])
            one["outcomes"][0].update(bid=bid / 100, ask=(bid + spread) / 100)
            reasons = run(catalog, one)["rejected_markets"]
            assert ("wide_quote" in reasons) is wide, (bid, spread, reasons)


@pytest.mark.parametrize("off, kept", [(0.01, True), (0.011, False)])
def test_a_price_a_cent_outside_its_book_is_judged_the_same_everywhere(catalog, off, kept):
    for cents in range(20, 70):
        price = cents / 100
        rest = 1 - price
        for book in ((price + off, price + off + 0.02), (price - off - 0.02, price - off)):
            one = market(name="Harbour Cup", rows=[("Tarn Foxes", price), ("Marlow Owls", rest * 0.6), ("Pell Badgers", rest * 0.4)])
            one["outcomes"][0].update(bid=round(book[0], 6), ask=round(book[1], 6))
            assert ("price_outside_quote" not in run(catalog, one)["rejected_markets"]) is kept, (cents, book)


# --- the title ---------------------------------------------------------------------


@pytest.mark.parametrize(
    "title, phrase",
    [
        ("Pro Football: 2031 Champion", "the 2031 Pro Football title"),
        ("NCAA Football: 2031 National Champion", "the 2031 NCAA Football national title"),
        ("NBA: 2031 Western Conference Champion", "the 2031 NBA Western Conference title"),
        ("NBA: 2031-32 MVP", "the 2031-32 NBA MVP"),
        ("Pro Football: 2031-32 AP Coach of the Year Winner", "the 2031-32 Pro Football AP Coach of the Year"),
        ("Oscars 2031: Best Picture Winner", "Best Picture at the 2031 Oscars"),
        ("Latvia: Supernova 2031 Winner", "Latvia's Supernova 2031"),
        ("Netherlands: Eurovision 2031 Winner", "Netherlands' Eurovision 2031"),
        ("Eurovision Winner 2031", "Eurovision 2031"),
        ("The Harbour Cup 2031 Winner", "the 2031 Harbour Cup"),
        ("2031 Women\u2019s Harbour Open Winner", "the 2031 Women's Harbour Open"),
        ("Harbour Masters Winner 2031", "the 2031 Harbour Masters"),
        ("Who will win the 2031 Laurel Prize?", "the 2031 Laurel Prize"),
        ("Cedar Cup", "the Cedar Cup"),
        ("The Cedar Cup", "the Cedar Cup"),
    ],
)
def test_a_listed_title_keeps_its_own_words_and_year(title, phrase):
    contest = read_contest(title)
    assert contest is not None and contest.phrase == phrase


@pytest.mark.parametrize(
    "title",
    [
        # another event than winning the whole thing
        "Pro Football: 2031 Runner-Up", "NBA: 2031 #1 Seed", "Harbour Open 2031 First Round Winner",
        "2031 Harbour Open Final Winner", "Starfall 2031 Semi-Final Winner", "Harbour Cup Group Stage 2031 Winner",
        "Starfall Split 1 2031 Winner", "LaLiga: Most Assists 2031-32", "Pro Football: 2031-32 Rushing Yards Leader",
        "Fantasy Football: 2031-32 QB Points Leader", "Best Picture Nominee 2031 Winner",
        "Oscars 2031: Best Picture Nominees Winner", "Oscars 2031: Most Awards Winner",
        "Oscars 2031: Best Film or Series Winner", "Pro Football: Ash Marrow Next Team",
        # a holder on a date, a ranking, a chart, a count, a match
        "Who will be Harbour champion at the end of 2031?", "Best Widget Lab end of March 2031",
        "Second-best Widget Lab end of March 2031", "#1 Song this week?", "How many cups in 2031?",
        "Pell FC vs. Tarn FC", "Pell FC v Tarn FC Cup", "Highest grossing film in 2031",
        # votes
        "2031 Pell Senate Election Winner", "Pell Mayoral 2031 Winner", "Pell Leadership 2031 Winner",
        "Pell Republican Primary 2031 Winner",
        # an edition that is missing, impossible or supplied by nobody
        "Pro Football: Pell East Champion", "NBA: MVP", "NBA: 2031-33 MVP", "Oscars: Best Picture Winner",
        # a prefix nobody listed
        "Night Bus: Part Two 2031 Winner", "Sandlot League: 2031 Champion", "Pell: 2031 Champion",
        # not a contest noun, and nothing that says it was won
        "2031 Pell Weather", "Pell Awards Dinner", "Pell decisions (Oct-Jan)", "Next Pell Chair",
        # a thing about a contest, not the contest
        "Host of the 2031 Harbour Cup", "Loser of the 2031 Harbour Cup", "Sponsor of the Harbour Cup",
        "Attendance at the 2031 Harbour Cup", "Winner of the 2031 Harbour Cup", "Coach fired before the Harbour Cup",
        "Teams missing the Harbour Cup", "Coldest City during the Harbour Cup",
        # a seat, a district, a round, or a name nobody listed
        "Starfall 2031 Winner", "Pell District 5 2031 Winner", "Israel: Knesset 2031 Winner", "Pell Council 2031 Winner",
        "Pell Attorney General 2031 Winner", "Harbour Cup Game 3 2031 Winner", "Harbour Pool A Cup 2031 Winner",
        "Harbour Cup Match 7 2031 Winner",
        "Attendance At Harbour Cup", "Coach Fired Before Harbour Cup", "2031 Pell Sheriff Contest Winner",
        "Oscars 2031: Best Dressed Winner", "Oscars 2031: Longest Speech Winner",
        "Oscars 2031: Best Picture and Best Director Winner",
        # a day that will pass, news about a contest, a vote, an honour several people share
        "Saturday's Harbour Bowl", "This Year's Harbour Cup", "Attending Harbour Bowl", "Boycott Harbour Cup",
        "Misses Harbour Open", "Enter Harbour Open", "DJ Harbour Bowl", "Ad Harbour Bowl", "Harbour Airport Open",
        "Harbour Speakership Contest", "Odds-On Classic", "Harbour Lifetime Achievement Award",
        "Harbour Fellowship Prize", "Harbour Peace Prize", "Harbour League Conference Championship",
        "Who will win Harbour Awards?", "Harbour\nCup", "Harbour\tCup 2031 Winner",
        # letters that are not what they look like
        "H\u0430rbour Cup", "\uff28arbour Cup", "Harbour\u034f Cup", "\u041a\u0443\u0431\u043e\u043a Cup",
    ],
)
def test_a_title_outside_the_list_has_no_reading(title):
    assert read_contest(title) is None


def test_the_edition_is_never_changed():
    for title in ("NBA: 2031-32 MVP", "Oscars 2031: Best Picture Winner", "Eurovision 2031 Winner"):
        shifted = title.replace("2031-32", "2032-33").replace("2031", "2032")
        assert "2031" in read_contest(title).phrase
        assert "2031" not in read_contest(shifted).phrase and "2032" in read_contest(shifted).phrase


# --- the options -------------------------------------------------------------------


@pytest.mark.parametrize(
    "names, fault",
    [
        (["3 or fewer", "4", "5 or more"], "range_field"),
        (["$1m-$2m", "$2m\u2013$3m", "<$1m"], "range_field"),
        (["-2\u00b0C or below", "-1\u00b0C", "0\u00b0C or higher"], "range_field"),
        (["January", "February", "March"], "range_field"),
        (["Before March", "Before June", "Other"], "range_field"),
        (["By March 2031", "By June 2031", "Not by June 2031"], "range_field"),
        (["Before March", "Before June", "Before July"], "range_field"),
        (["Up", "No Change", "Down"], "range_field"),
        (["25 bps increase", "No change", "25 bps decrease"], "range_field"),
        (["Pause-Hike", "Hike-Hike", "Other"], "range_field"),
        (["19th or higher", "20th-21st", "22nd or lower"], "range_field"),
        (["Top 1", "Top 3", "Top 5"], "range_field"),
        (["Within 30 days", "Within 60 days", "Later"], "range_field"),
        (["Yes", "No"], "range_field"),
        (["April", "June", "Norvik"], None),
        (["1917", "Norvik", "Harl"], None),
        (["49ers", "76ers", "Norvik"], None),
        (["No Quiet Harbour", "Never Again Yesterday", "Harl"], None),
    ],
)
def test_ranges_are_named_and_names_are_not_ranges(names, fault):
    assert option_field_fault(names) == fault
    assert option_field_fault(names[::-1]) == fault


@pytest.mark.parametrize(
    "row",
    ["Other", "The Field", "Someone else", "Anyone else", "None of the above", "No winner", "No award",
     "Cancelled", "Tie", "Draw", "Not awarded", "Other / Unlisted", "Vacant", "Any other club", "Nobody",
     "Not listed", "Unlisted", "Rest of field", "Someone not listed", "Multiple winners", "Co-champions",
     "Season cancelled", "TBC", "To be determined", "Otro", "Autre", "Andere", "Niemand", "[Other]", "All remaining",
     "Undetermined", "Wild card", "First-time winner", "Any Pell player", "European team", "Cualquier otro",
     "None listed", "Yes", "The others", "Anyone but Tarn Foxes",
     "It is a tie", "Contest not held", "Award withheld", "N.A.", "\u1ecc" + "ther", "Tarn (withdrawn)", "Tarn Foxes or Pell Badgers",
     "Marlow Owls / Pell Badgers", '"Other"',
     # nobody wins it, or more than one does
     "Title vacant", "Two-way tie", "Tie for first", "The draw", "Dead-heat", "No Cup", "No recipient", "No Harbour Cup",
     "Unresolved", "Won't be held", "No-one", "Noone", "It ends in a tie", "Shared title", "Result voided", "Called off",
     "Season suspended", "Rained out", "Season not completed", "Event does not take place", "Doesn't happen",
     "Award not given", "Never held", "Inconclusive", "Washout", "Deadlock", "Hung", "Several", "Unawarded", "Forfeit",
     "Refund", "Push", "Lockout", "Strike", "Incomplete", "Null", "Ends early", "Two winners",
     # a kind of contender, or a result between two of them
     "Write-in", "Independent", "A rookie", "Player to be named", "Tarn Foxes over Marlow Owls",
     "Tarn Foxes vs Marlow Owls", "Pell Badgers x Tarn Foxes", "Marlow Owls beats Elm Moths"],
)
def test_a_row_for_nobody_in_particular_refuses_the_field(catalog, row):
    rows = [("Tarn Foxes", 0.40), ("Marlow Owls", 0.35), ("Pell Badgers", 0.24), (row, 0.01)]
    assert refusal(catalog, market(rows=rows)) == "catchall_option"


@pytest.mark.parametrize("row", ["Film A", "Team C", "Person 28", "Placeholder b - TBD Artist", "xxxxx", "Actress E", ".", "\u2014",
                                 "Winner of Semifinal A", "Qualifier 3", "Top seed", "Bye", "Driver 4", "Group B"])
def test_an_unfilled_slot_refuses_the_field(catalog, row):
    rows = [("Tarn Foxes", 0.50), ("Marlow Owls", 0.49), (row, 0.01)]
    assert refusal(catalog, market(rows=rows)) == "placeholder_option"


@pytest.mark.parametrize("row", ["3 or more", "Two to four", "Before June", "10-12", "Under 40", "After Q2", "By 2032", "2nd seed"])
def test_one_clear_range_among_names_refuses_the_field(catalog, row):
    rows = [("Tarn Foxes", 0.40), ("Marlow Owls", 0.35), (row, 0.25)]
    assert refusal(catalog, market(rows=rows)) == "range_field"


@pytest.mark.parametrize("name", [
    "Ash Crows (WD)", "Ash Crows (won)", "Ash Crows (leader)", "Ash Crows (fav)", "Ash Crows (likely)", "Ash Crows has won",
    "Ash Crows by KO", "Ash Crows ML", "Ash Crows longshot", "Champion Ash Crows", "Ash Crows *", "Ash Crows fav\u0131rite",
    "Ash Crows O.d.d.s", "Ash Crows DNF", "Ash Crows 2nd", "Ash Crows doubtful", "Ash Crows disqualified",
    "Ash Crows beats Elm Moths", "Ash Crows clinches", "Ash Crows questionable", "Ash Crows repeats", "Ash Crows seeded",
    "Ash Crows retiring", "Ash Crows x Elm Moths", "Ash Crows MC", "Ash Crows CUT", "Ash Crows T2", "Reigning Ash Crows",
    "Ash Crows withdrawn", "Ash Crows retired", "Ash Crows has withdrawn", "Ash Crows was eliminated", "Ash Crows eliminated",
    "Ash Crows - withdrawn", "Ash Crows injured", "Ash Crows dropped out",
    "Ash Crows withdrawn.", "Ash Crows eliminated from contention", "Ash Crows ruled out", "Ash Crows withdrew from the race",
    "Ash Crows out of the running", "Ash Crows knocked out in May", "Ash Crows, withdrawn!", "Ash Crows no longer running",
    "Ash Crows DNF.", "Ash Crows has won!", "Ash Crows 2nd.",
])
def test_a_note_on_how_a_contender_is_doing_refuses_the_field(catalog, name):
    rows = [("Tarn Foxes", 0.40), ("Marlow Owls", 0.30), (name, 0.30)]
    assert refusal(catalog, market(rows=rows)) == "unsafe_outcome"


@pytest.mark.parametrize("name", [
    "Knives Out", "No Way Out", "Sam Tie", "Drew Drawbridge", "Over the Hill Gang", "Before Midnight", "Seven", "April",
    "Lake City", "Hana Song", "Malcolm X", "Tarn Foxes FC", "After Hours", "Strike Force", "The Longest Tie Break",
    "Out of Africa", "No Longer Human", "FC Pell", "Withdrawn Hearts",
])
def test_a_name_that_only_looks_like_a_note_or_a_range_is_still_a_name(catalog, name):
    rows = [(name, 0.40), ("Marlow Owls", 0.30), ("Pell Badgers", 0.20), ("Ash Crows", 0.10)]
    prompts = [c["prompt"] for c in run(catalog, market(rows=rows))["cards"]]
    assert f"{name} will not win the 2031 Pro Football title" in prompts


@pytest.mark.parametrize("one, two", [
    ("J.J. Quill", "JJ Quill"), ("A. J. Quill", "A.J. Quill"), ("Ada Quill", "Ada Quill Jr."), ("Ada Quill Junior", "Ada Quill Jr"),
    ("Ada Quill-Stone", "Ada Quill Stone"), ("S\u00f8ren Quill", "Soren Quill"), ("Pawe\u0142 Quill", "Pawel Quill"),
    ("Lake Comets", "Lake Comets FC"), ("Zoe Quill", "Zo\u00eb Quill"), ("The Lake Comets", "Lake Comets"),
    ("Lakeside FC", "Lakeside F.C."), ("Lakeside FC", "FC Lakeside"), ("Lakeside F.C.", "FC Lakeside"), ("Lakeside", "F.C. Lakeside"),
    ("Ada Quill Sr.", "Ada Quill"),
])
@pytest.mark.parametrize("swap", [False, True])
def test_one_contender_who_may_be_listed_twice_refuses_the_field(catalog, one, two, swap):
    """Nobody is assumed to be one person. A card cannot tell, so there is no card."""
    pair = [two, one] if swap else [one, two]
    rows = [(pair[0], 0.42), (pair[1], 0.32), ("Cedar Wrens", 0.26)]
    assert refusal(catalog, market(rows=rows)) == "ambiguous_entity"


@pytest.mark.parametrize("one, two", [("Ada Quill", "Ava Quill"), ("J. Quill", "K. Quill"), ("Ada Quill", "Ada Stone"),
                                      ("Lake Comets", "Lake Comets United"), ("Junior Quill", "Quill"),
                                      ("Senior Stone", "Stone")])
def test_two_contenders_with_near_names_are_both_kept(catalog, one, two):
    rows = [(one, 0.42), (two, 0.32), ("Cedar Wrens", 0.26)]
    assert f"{one} will not win the 2031 Pro Football title" in [c["prompt"] for c in run(catalog, market(rows=rows))["cards"]]


# --- the sentences -----------------------------------------------------------------


def test_each_sentence_settles_as_its_market_does(catalog):
    cards = {c["card_kind"]: c for c in run(catalog, market())["cards"]}
    assert cards["everyone_but_favorite"]["prompt"] == "Tarn Foxes will not win the 2031 Pro Football title"
    assert cards["one_of_two"]["prompt"] == (
        "If Tarn Foxes or Marlow Owls wins the 2031 Pro Football title, it is Tarn Foxes"
    )
    assert cards["sum_of_named_outcomes"]["prompt"] == (
        "Marlow Owls, Pell Badgers, or Ash Crows will win the 2031 Pro Football title"
    )
    for card in cards.values():
        assert "Someone other than" not in card["prompt"] and "finishes ahead" not in card["prompt"]
        assert not any(ch in card["prompt"] + card["sub"] for ch in "%?$")


def test_a_tie_for_the_place_names_nobody(catalog):
    tied_top = market(rows=[("Tarn Foxes", 0.35), ("Marlow Owls", 0.35), ("Pell Badgers", 0.20), ("Ash Crows", 0.10)])
    assert {c["card_kind"] for c in run(catalog, tied_top)["cards"]} <= {"sum_of_named_outcomes", "group_by_fact"}
    tied_second = market(rows=[("Tarn Foxes", 0.40), ("Marlow Owls", 0.25), ("Pell Badgers", 0.25), ("Ash Crows", 0.10)])
    assert "one_of_two" not in {c["card_kind"] for c in run(catalog, tied_second)["cards"]}


@pytest.mark.parametrize("name", ["Storm: Part Two", "Ada J. Quill", "Quill vs. Stone", "Kite Season 2", "Cedar 05", "A.J. Marrow", "1. FC Pell"])
def test_a_contenders_own_punctuation_is_not_a_fault_of_the_card(catalog, name):
    rows = [(name, 0.40), ("Marlow Owls", 0.30), ("Pell Badgers", 0.20), ("Ash Crows", 0.10)]
    prompts = [c["prompt"] for c in run(catalog, market(rows=rows))["cards"]]
    assert f"{name} will not win the 2031 Pro Football title" in prompts


@pytest.mark.parametrize(
    "name",
    ["Marrow wins. Vale loses", "Harbour War", "Murder at Pell Hall", "The Killer Whale Affair killing", "Likely Story",
     "The Bookie", "Odds On Harry", "What Now?", "A Safe Bet", "Up 40%", "The Underdogs", "Best Bets", "Punters",
     "Pell (-110)", "Pell +150", "5 to 1 Pell", "Pell 7/2", "William Hill", "Betfred Pell", "Genocide", "Fentanyl",
     "Manslaughter", "Pell -3", "$5 Pell", "Sharp Money", "Crime Lord", "Betclic", "Stake", "Execution", "K\u0251" + "lshi", "\u1e30" + "alshi", "Pell \u066a", "What Now\u061f", "\uff2b\uff41\uff4c\uff53\uff48\uff49", "W\u0430r Pell", "What Now\uff1f"],
)
def test_a_name_that_leans_or_leaves_the_brand_refuses_the_field(catalog, name):
    rows = [("Tarn Foxes", 0.40), ("Marlow Owls", 0.30), (name, 0.30)]
    assert refusal(catalog, market(rows=rows)) == "unsafe_outcome"


def test_a_number_in_a_name_cannot_be_a_percentage_on_the_card(catalog):
    rows = [("Kite Season 30", 0.40), ("Marlow Owls", 0.30), ("Pell Badgers", 0.20), ("Ash Crows", 0.10)]
    assert not [c for c in run(catalog, market(rows=rows))["cards"] if "Kite Season 30" in c["prompt"]]


def test_a_name_with_or_or_a_comma_is_not_put_in_a_list(catalog):
    rows = [("Tarn Foxes", 0.40), ("Reed or Pell", 0.30), ("Ash, Crow & Co", 0.20), ("Elm Moths", 0.10)]
    assert [c["card_kind"] for c in run(catalog, market(rows=rows))["cards"]] == ["everyone_but_favorite"]


# --- the evidence ------------------------------------------------------------------


@pytest.mark.parametrize(
    "patch, reason",
    [
        ({"unpriced_options": 1}, "unpriced_option"),
        ({"unpriced_options": -1}, "invalid_evidence"),
        ({"unpriced_options": True}, "invalid_evidence"),
        ({"unpriced_catchall": "no"}, "invalid_evidence"),
        ({"raw_mass": 0.90}, "thin_field"),
        ({"raw_mass": 1.30}, "overround_field"),
        ({"raw_mass": None}, "invalid_evidence"),
        ({"raw_mass": float("nan")}, "invalid_evidence"),
        ({"mutually_exclusive": None}, "not_mutually_exclusive"),
        ({"status": "closed"}, "unsafe_market"),
        ({"outcome_prices_are_independent": True}, "independent_prices"),
        ({"unpriced_catchall": True}, "missing_evidence"),
        # No books, an unpriced option, and a field at or under a hundred: the page allots nothing.
        ({"unpriced_catchall": True, "outcome_prices_are_independent": False}, "independent_prices"),
        ({"note": "trust me"}, "unsafe_market"),
        ({"mutually_exclusive": 1}, "not_mutually_exclusive"),
        ({"outcome_prices_are_independent": 0}, "unsafe_market"),
        ({"outcome_prices_are_independent": None}, "unsafe_market"),
        ({"domain": ""}, "unsafe_market"),
        ({"outcomes": None}, "unsafe_market"),
        ({"name": "Pell Presidential Election 2031"}, "off_limits_subject"),
    ],
)
def test_what_the_market_says_about_itself_can_only_refuse(catalog, patch, reason):
    assert refusal(catalog, market(**patch)) == reason


def test_the_pages_word_refuses_a_practice_field_too(catalog):
    one = market(name="Cedar Cup", outcome_prices_are_independent=True)
    assert staging.stage([one], catalog, include_rodeo=True, practice=True) == {
        "cards": [], "rejected_markets": {"independent_prices": 1}}


@pytest.mark.parametrize(
    "patch, reason",
    [
        ({"bid": None}, "missing_bid"),
        ({"bid": 0}, "missing_bid"),
        ({"bid": 0.30, "ask": 0.45}, "wide_quote"),
        ({"bid": 0.45, "ask": 0.41}, "wide_quote"),
        ({"ask": None}, "wide_quote"),
        ({"bid": 0.60, "ask": 0.62}, "price_outside_quote"),
        ({"quote_age_hours": 25}, "old_quote"),
        ({"quote_age_hours": None}, "invalid_evidence"),
        ({"quote_age_hours": -1}, "invalid_evidence"),
        ({"bid": "0.39"}, "invalid_evidence"),
        ({"bid": True}, "invalid_evidence"),
        ({"kalshi_no_bid": True}, "unsafe_outcome"),
        ({"withheld": True}, "unsafe_outcome"),
        ({"is_winner": True}, "unsafe_outcome"),
        ({"kalshi_no_bid": None}, "unsafe_outcome"),
        ({"resolution_source": "final"}, "unsafe_outcome"),
        ({"hint": "a sure thing"}, "unsafe_outcome"),
        ({"probability": None}, "invalid_probability"),
        ({"probability": float("nan")}, "invalid_probability"),
        ({"probability": "0.40"}, "invalid_probability"),
    ],
)
def test_one_bad_quote_refuses_the_whole_field(catalog, patch, reason):
    one = market()
    one["outcomes"][0].update(patch)
    assert refusal(catalog, one) == reason


@pytest.mark.parametrize("lost", ["raw_mass", "unpriced_options", "shared_win", "bid", "ask", "quote_age_hours"])
def test_a_field_that_cannot_say_how_good_its_prices_are_is_refused(catalog, lost):
    """One silent row among healthy books hides a missing bid as well as a silent field does."""
    one = market(name="Cedar Cup")
    one.pop(lost, None)
    one["outcomes"][1].pop(lost, None)
    assert refusal(catalog, one) == "missing_evidence"
    assert staging.stage([one], catalog, include_rodeo=True, practice=True)["rejected_markets"] == {}


# --- a shared win (Ruling A) ---------------------------------------------------------

SHARED_WIN = "A shared win counts for the name that is first alphabetically."


def test_a_market_that_settles_a_shared_win_for_one_name_says_so_on_every_card(catalog):
    listed = [("Tarn Foxes", 0.40), ("Marlow Owls", 0.25), ("Pell Badgers", 0.20), ("Ash Crows", 0.15)]
    known = [("Tarn Foxes", 0.50), ("Marlow Owls", 0.30), ("Pell Badgers", 0.20)]
    plain = [c for rows in (listed, known) for c in run(catalog, market(rows=rows))["cards"]]
    ruled = [c for rows in (listed, known)
             for c in run(catalog, market(rows=rows, shared_win="first_alphabetically"))["cards"]]
    assert {c["card_kind"] for c in plain} == {
        "everyone_but_favorite", "one_of_two", "sum_of_named_outcomes", "group_by_fact"}
    assert len(ruled) == len(plain)
    assert all(line == "" or staging._safe(line) for line in staging.SHARED_WIN_LINES.values())
    for before, after in zip(plain, ruled, strict=True):
        assert SHARED_WIN not in before["sub"]
        assert after["sub"] == f"{before['sub']} {SHARED_WIN}"
        assert {k: v for k, v in after.items() if k != "sub"} == {k: v for k, v in before.items() if k != "sub"}


@pytest.mark.parametrize("rule, reason", [
    ("split_evenly", "unread_tie_rule"), ("First_Alphabetically", "unread_tie_rule"), ("first alphabetically", "unread_tie_rule"),
    ("", "invalid_evidence"), (" ", "invalid_evidence"), (True, "invalid_evidence"), (1, "invalid_evidence"),
    (["first_alphabetically"], "invalid_evidence"),
])
def test_a_tie_rule_no_card_can_describe_refuses_the_field(catalog, rule, reason):
    assert refusal(catalog, market(shared_win=rule)) == reason


@pytest.mark.parametrize("ruled, ending", [
    ((False, False), ""),
    ((True, False), " For the 2031 Pro Football title, a shared win counts for the name that is first alphabetically."),
    ((False, True), " For the 2031 NBA title, a shared win counts for the name that is first alphabetically."),
    ((True, True), " " + SHARED_WIN),
])
def test_a_duel_says_which_side_settles_a_shared_win(catalog, ruled, ending):
    rules = ["first_alphabetically" if on else None for on in ruled]
    found = duels(catalog, market(shared_win=rules[0]), hoops(shared_win=rules[1]))
    plain = duels(catalog, market(), hoops())
    assert found and len(found) == len(plain)
    for before, after in zip(plain, found, strict=True):
        assert after["hook"] == before["hook"] + ending
        assert {k: v for k, v in after.items() if k != "hook"} == {k: v for k, v in before.items() if k != "hook"}


def test_an_invented_practice_field_never_carries_the_line(catalog):
    one = market(name="Cedar Cup", shared_win="first_alphabetically")
    cards = staging.stage([one], catalog, include_rodeo=True, practice=True)["cards"]
    assert cards and not any("shared win" in json.dumps(card) for card in cards)


def test_a_token_bid_is_no_bid(catalog):
    one = market(rows=[("Tarn Foxes", 0.50), ("Marlow Owls", 0.47), ("Pell Badgers", 0.03)])
    one["outcomes"][2].update(bid=1e-9, ask=0.04)
    assert refusal(catalog, one) == "missing_bid"


@pytest.mark.parametrize("name", ["2031 Betclic Cup Winner", "2031 Harbour Poker Championship Winner", "2031 Fraud Award"])
def test_a_betting_or_crime_title_is_named_as_such(catalog, name):
    assert refusal(catalog, market(name=name)) == "off_limits_subject"


def test_a_cent_under_a_far_ask_is_no_bid(catalog):
    one = market(rows=[("Tarn Foxes", 0.50), ("Marlow Owls", 0.45), ("Pell Badgers", 0.05)])
    one["outcomes"][2].update(bid=0.001, ask=0.099)
    assert refusal(catalog, one) == "missing_bid"


@pytest.mark.parametrize("total, raw, kept", [(1.0, 1.05, True), (1.0, 1.0, True), (0.97, 0.97, False),
                                              (1.4, 1.0, False), (0.9, 1.0, False)])
def test_the_served_prices_have_to_come_from_the_mass_the_snapshot_states(catalog, total, raw, kept):
    one = market(rows=[(n, round(p * total, 6)) for n, p in FOOTBALL], raw_mass=raw)
    for row in one["outcomes"]:
        price = min(row["probability"] * raw, 0.98)
        row.update(bid=price - 0.01, ask=price + 0.01)
    result = run(catalog, one)
    assert bool(result["cards"]) is kept
    if total == 1.4:
        assert result["rejected_markets"] == {"invalid_evidence": 1}
    if total == 0.97:
        # The page scales a complete field up to a hundred. One left at 97 is not its field.
        assert result["rejected_markets"] == {"independent_prices": 1}


def test_a_no_bid_contender_is_not_a_match_in_a_fact_group(catalog):
    rows = [("Tarn Foxes", 0.50), ("Pell Badgers", 0.491), ("Marlow Owls", 0.009)]
    groups = lambda m: [c for c in run(catalog, m)["cards"] if c["card_kind"] == "group_by_fact"]  # noqa: E731
    one = market(rows=rows)
    one["outcomes"][2].update(bid=0.005, ask=0.013)
    assert groups(one)
    one["outcomes"][2]["bid"] = None
    assert run(catalog, one)["cards"] and not groups(one)


@pytest.mark.parametrize("label", ["politics", "US Elections", "geopolitics"])
def test_a_vote_is_refused_by_its_label_whatever_its_title(catalog, label):
    assert refusal(catalog, market(name="Cedar Cup", domain=label)) == "off_limits_subject"


def test_a_no_bid_tail_is_budgeted_and_never_named(catalog):
    rows = [("Tarn Foxes", 0.50), ("Marlow Owls", 0.49), ("Pell Badgers", 0.006), ("Ash Crows", 0.004)]
    one = market(rows=rows)
    for row in one["outcomes"][2:]:
        row["bid"] = None
    cards = run(catalog, one)["cards"]
    assert cards and not any("Badgers" in c["prompt"] or "Crows" in c["prompt"] for c in cards)
    one["outcomes"][2]["probability"], one["outcomes"][1]["probability"] = 0.007, 0.489
    assert refusal(catalog, one) == "missing_bid"


def test_scaling_to_a_hundred_cannot_hide_missing_mass_from_a_fact_group(catalog):
    rows = [("Tarn Foxes", 0.45), ("Marlow Owls", 0.30), ("Pell Badgers", 0.25)]
    groups = lambda m: [c for c in run(catalog, m)["cards"] if c["card_kind"] == "group_by_fact"]  # noqa: E731
    whole = market(rows=rows)
    assert [c["prompt"] for c in groups(whole)] == ["A contender from Utah wins the 2031 Pro Football title"]
    assert groups(market(rows=rows, raw_mass=0.992))
    assert not groups(market(rows=rows, raw_mass=0.976))


def test_rounding_dust_over_one_does_not_lose_a_group(catalog):
    rows = served((0.15, 0.39, 0.49), ["Tarn Foxes", "Marlow Owls", "Pell Badgers"])
    assert sum(r["probability"] for r in rows) > 1
    one = market(rows=[(r["name"], r["probability"]) for r in rows], raw_mass=1.03)
    for row in one["outcomes"]:
        raw = row["probability"] * 1.03
        row.update(bid=raw - 0.01, ask=raw + 0.01)
    kinds = [c["card_kind"] for c in run(catalog, one)["cards"]]
    assert "group_by_fact" in kinds
    one["outcomes"][0]["probability"] += 0.02
    assert "group_by_fact" not in [c["card_kind"] for c in run(catalog, one)["cards"]]


# --- the joins ---------------------------------------------------------------------


def duels(catalog, *markets):
    return [c for c in run(catalog, *markets)["cards"] if c["card_kind"] == review.DUEL]


def hoops(**kw):
    return market(**{"mid": 2, "name": "NBA: 2031 Champion", "rows": HOOPS, "domain": "basketball"} | kw)


def test_two_teams_of_one_state_meet_across_leagues(catalog):
    found = duels(catalog, market(), hoops())
    assert found
    for card in found:
        assert card["hook"] in ("Both from Utah.", "Both from Ohio.")
        assert card["side_a"]["citation"]["value"] == card["side_b"]["citation"]["value"]
        assert 3 <= card["gap_rp"] <= 25


@pytest.mark.parametrize(
    "patch",
    [
        {"name": "NCAA Football: 2031 National Champion"},  # a college side sharing a full name
        {"name": "WNBA: 2031 Champion"},
        {"name": "Harbour Cup"},  # no league named, so no team is looked up
        {"name": "NBA: 2031 Champion"},  # the label says another sport
        {"domain": "ncaaf"},
        {"domain": "awards"},
    ],
)
def test_a_teams_facts_stay_in_its_own_league(catalog, patch):
    cards = run(catalog, market(**patch), hoops())["cards"]
    assert not [c for c in cards if c["card_kind"] in (review.DUEL, "group_by_fact")]


@pytest.mark.parametrize("name", ["Foxes", "Tarn", "Tarn Foxes FC", "Foxes Tarn", "T\u00e4rn Foxes", "Tarn Foxes Jr."])
def test_a_near_name_joins_nothing(catalog, name):
    rows = [(name, 0.40), *FOOTBALL[1:]]
    prompts = [c for c in duels(catalog, market(rows=rows), hoops())]
    assert not any(name in side["prompt"] for c in prompts for side in (c["side_a"], c["side_b"]))
    assert not [c for c in run(catalog, market(rows=rows))["cards"] if c["card_kind"] == "group_by_fact"]


def test_spelling_marks_are_one_name_and_two_rows_for_it_are_refused(tmp_path):
    rows = [entity(1, "\u00c1ri O\u2019Vale", "tennis", "person", country="Eastland")]
    path = tmp_path / "c.json"
    path.write_text(json.dumps({"schema_version": 1, "entities": rows}))
    catalog = staging.load_catalog(path)
    composed = "A\u0301ri  O'Vale"
    assert staging._key("tennis", composed) in catalog
    assert staging._key("tennis", "Ari O'Vale") not in catalog
    plain = "\u00c1ri O'Vale"
    for second in (composed.replace("  ", " "), plain.upper()):
        twice = market(rows=[(plain, 0.55), (second, 0.45)], domain="tennis", name="Australian Open 2031 Winner")
        assert refusal(catalog, twice) == "ambiguous_entity"
    hidden = market(rows=[(plain, 0.55), (plain + "\ufe0f", 0.45)], domain="tennis", name="Australian Open 2031 Winner")
    assert refusal(catalog, hidden) == "unsafe_outcome"


@pytest.mark.parametrize("twin", ["The Tarn Foxes", "Tarn-Foxes", "TARN FOXES", '"Tarn Foxes"', "T\u00e4rn Foxes"])
def test_one_contender_listed_twice_refuses_the_field(catalog, twin):
    rows = [("Tarn Foxes", 0.40), (twin, 0.35), ("Pell Badgers", 0.25)]
    assert refusal(catalog, market(rows=rows)) == "ambiguous_entity"


def test_a_sharp_s_is_not_two_letters(tmp_path):
    path = tmp_path / "c.json"
    path.write_text(json.dumps({"schema_version": 1, "entities": [entity(1, "Ada Wessel", "tennis", "person", country="Eastland")]}))
    catalog = staging.load_catalog(path)
    contest = read_contest("Australian Open 2031 Winner")
    assert staging._look_up(catalog, "tennis", contest, "ADA Wessel")[1]
    assert staging._look_up(catalog, "tennis", contest, "Ada We\u00dfel")[1] is None


@pytest.mark.parametrize(
    "title, label, domain, kind, joins",
    [
        ("NBA: 2031-32 MVP", "nba", "basketball", "person", True),
        ("NBA: 2031-32 MVP", "awards", "basketball", "person", False),
        ("NBA: 2031-32 MVP", "nba", "basketball", "team", False),
        ("NBA: 2031 Champion", "nba", "basketball", "person", False),
        ("NBA: 2031-32 Rookie of the Year", "nba", "basketball", "person", False),
        ("NBA: 2031-32 Coach of the Year", "nba", "basketball", "person", False),
        ("2031 Harbour Open Winner", "atp", "tennis", "person", False),
        ("2031 Boys' Australian Open Winner", "tennis", "tennis", "person", False),
        ("2031 Mixed Australian Open Winner", "tennis", "tennis", "person", False),
        ("2031 Women's US Open Winner", "golf", "golf", "person", False),
        ("2031 US Open Winner", "golf", "golf", "person", True),
        ("2031 Disc Golf Harbour Championship Winner", "golf", "golf", "person", False),
        ("NBA: 2031 Champion", "nba", "football", "team", False),
        ("WNBA: 2031-32 MVP", "nba", "basketball", "person", False),
        ("2031 WNBA MVP Award Winner", "nba", "basketball", "person", False),
        ("2031 G League Trophy Winner", "nba", "basketball", "person", False),
        ("2031 Pell Trophy Winner", "basketball", "basketball", "person", False),
        ("Heisman Trophy Winner 2031", "football", "football", "person", False),
        ("2031 Australian Open Winner", "atp", "tennis", "person", True),
        ("2031 Women's Australian Open Winner", "wta", "tennis", "person", True),
        ("2031 Junior Australian Open Winner", "tennis", "tennis", "person", False),
        ("2031 Australian Open Winner", "lpga", "golf", "person", False),
        ("2031 Australian Open Winner", "golf", "tennis", "person", False),
        ("Oscars 2031: Best Actor Winner", "oscars", "awards", "person", True),
        ("Grammys 2031: Best New Artist Winner", "grammys", "awards", "person", True),
        ("Grammys 2031: Album of the Year Winner", "grammys", "awards", "person", False),
        ("Oscars 2031: Best Documentary Feature Film Winner", "oscars", "awards", "person", False),
        ("Oscars 2031: Best Actor Winner", "nba", "awards", "person", False),
        ("Cedar Cup", "awards", "awards", "person", False),
    ],
)
def test_a_name_is_looked_up_only_where_the_title_puts_it(title, label, domain, kind, joins):
    assert read_contest(title).looks_up(label, domain, kind) is joins


def test_one_person_under_two_worlds_is_refused_at_load(tmp_path):
    rows = [entity(i, "Ada Marrow", d, "person", country="Eastland") for i, d in ((1, "awards"), (2, "tennis"))]
    for row in rows:
        row["verified_facts"]["country"].update(
            source="wikidata", source_id="Q5", property_id="P27", source_url="https://www.wikidata.org/wiki/Q5#P27")
    path = tmp_path / "c.json"
    path.write_text(json.dumps({"schema_version": 1, "entities": rows}))
    with pytest.raises(ValueError, match="duplicate_source_identity"):
        staging.load_catalog(path)


# --- the budget --------------------------------------------------------------------


@pytest.mark.parametrize(
    "a, b",
    [
        ("Pro Football: 2031 Champion", "Pro Football: 2031-32 AP Coach of the Year Winner"),
        ("Pro Football: 2031 NFC Champion", "2031 Super Bowl Trophy"),
        ("Oscars 2031: Best Picture Winner", "Oscars 2032: Best Director Winner"),
        ("2031 Men's Harbour Open Winner", "2032 Women\u2019s Harbour Open Winner"),
        ("EPL: 2031 Champion", "English Premier League: 2031 Champion"),
        ("EPL: 2031 Champion", "Premier League Trophy"),
        ("Who will win the 2031 British Open?", "2032 British Open Winner"),
        ("Who will win the 2031 Open Championship?", "2032 British Open Winner"),
        ("Who will win the 2031 Masters Tournament?", "The Masters 2032 Winner"),
        ("2031 Men's British Open Winner", "2032 British Open Winner"),
        ("2031 Men's Masters Winner", "2032 Masters Winner"),
        ("Who will win the 2031 Women's Pell Open?", "2032 Pell Open Winner"),
        ("Who will win Cedar Cup 2031?", "Cedar Cup"),
        ("MLS: 2031 Champion", "2031 MLS Cup Winner"),
        ("UEFA Europa League: 2031 Champion", "2031 Europa League Trophy Winner"),
        ("UEFA Conference League: 2031 Champion", "2031 Conference League Trophy Winner"),
        ("World Juniors: 2031 Champion", "2031 World Junior Championship Winner"),
        ("NCAA Football: 2031 National Champion", "2031 Rose Bowl Winner"),
        ("SAG Awards 2031: Best Actor Winner", "Actor Awards 2031: Best Actress Winner"),
        ("Grammys 2031: Best New Artist Winner", "Grammy Awards 2031: Best Rap Song Winner"),
        ("LaLiga: 2031 Champion", "La Liga: 2032 Champion"),
        ("BAFTAs 2031: Best Film Winner", "BAFTA Film Awards 2031: Best Director Winner"),
        ("Latvia: Supernova 2031 Winner", "Eurovision Winner 2031"),
        ("2031 US Open Winner", "2031 U.S. Open Winner"),
    ],
)
def test_side_contests_share_a_series(a, b):
    assert series_key(a) == series_key(b)


def test_no_series_fills_more_than_its_share_of_a_batch(catalog):
    football = [market(mid=i, name=f"Pro Football: 20{30 + i} Champion") for i in range(1, 21)]
    others = [market(mid=50 + i, name=f"{town} Cup", domain="cups") for i, town in enumerate(
        ("Alder", "Birch", "Cedar", "Dell", "Elm", "Fern", "Grove", "Hazel", "Ivy", "Juniper"))]
    markets = football + others
    cards = run(catalog, *markets)["cards"]
    series = {m["id"]: series_key(m["name"]) for m in markets}
    batch = review.review_batch(cards, max_derived_per_run=30, synthetic=False, series_by_market=series)
    prompts = [d["card"]["prompt_text"] for d in batch["drafts"]]
    nfl = sum("Pro Football" in p for p in prompts)
    assert nfl <= max(1, int(len(prompts) * review.MAX_SERIES_SHARE)) and len(prompts) >= len(others)
    assert review.review_batch(cards, max_derived_per_run=30, synthetic=False)["drafts"] != batch["drafts"]


def test_both_sides_of_a_duel_spend_the_budget(catalog):
    markets = [market(mid=1), hoops(mid=2), market(mid=3, name="Pro Football: 2032 Champion")]
    cards = run(catalog, *markets)["cards"]
    pair = next(c for c in cards if c["card_kind"] == review.DUEL and c["side_a"]["market_id"] == 1)
    alone = next(c for c in cards if c.get("market_id") == 3)
    series = {1: "nfl", 2: "nba", 3: "nfl"}
    batch = review.review_batch([alone, pair], max_derived_per_run=2, synthetic=False, series_by_market=series)
    assert len(batch["drafts"]) == 1
    with pytest.raises(ValueError, match="missing_series"):
        review.review_batch([alone], max_derived_per_run=2, synthetic=False, series_by_market={1: "nfl"})


# --- the command -------------------------------------------------------------------


def test_the_command_enforces_the_budget_and_counts_what_it_was_not_told(tmp_path, monkeypatch, catalog, capsys):
    monkeypatch.setattr(staging, "load_catalog", lambda: catalog)
    whole = market(mid=11, name="Cedar Cup")
    slot = market(mid=13, name="Elm Cup", unpriced_catchall=True)
    bare = market(mid=9, name="Dell Cup")
    del bare["raw_mass"], bare["unpriced_options"], bare["shared_win"]
    for row in bare["outcomes"]:
        del row["bid"], row["ask"], row["quote_age_hours"]
    markets = [market(mid=i, name=f"Pro Football: 20{30 + i} Champion", shared_win="first_alphabetically")
               for i in range(1, 6)] + [
        whole, slot, bare, {"id": 12, "name": None}, market(mid=10, name="Pell range", rows=[("1-2", 0.5), ("3+", 0.5)])]
    source, target = tmp_path / "in.json", tmp_path / "out.json"
    source.write_text(json.dumps({"markets": markets}))
    staging.main([str(source), "--review-batch", "--output", str(target)])
    out = capsys.readouterr()
    assert json.loads(out.out) == {"Rodeo": 2}
    receipt = json.loads(out.err)
    assert receipt["refused"] == {"missing_evidence": 2, "range_field": 1, "unsafe_market": 1}
    assert receipt["evidence"] == {
        "markets": 10, "no_book": 2, "no_quote_age": 2, "no_raw_mass": 2, "no_unpriced_count": 2, "unpriced_catchall": 1,
        "catchall_without_the_pages_word": 1, "no_shared_win_rule": 2, "shared_win_rule": 5}
    assert "Tarn" not in out.err and "Football" not in out.err
    drafts = json.loads(target.read_text())["drafts"]
    assert sum("Pro Football" in d["card"]["prompt_text"] for d in drafts) == 1
    assert [d["card"]["sub_text"].endswith(SHARED_WIN) for d in drafts] == [
        "Pro Football" in d["card"]["prompt_text"] for d in drafts]
    assert all(set(d["card"]) == {"category", "source", "prompt_text", "sub_text"} for d in drafts)


def test_the_cited_home_states_load_and_stay_in_two_leagues():
    teams = [e for e in staging.load_catalog().values() if e["kind"] == "team"]
    assert {e["domain"] for e in teams} == {"football", "basketball"}
    assert len({(e["domain"], e["name"]) for e in teams}) == len(teams) >= 51
    for team in teams:
        fact = team["verified_facts"]["home_state"]
        assert fact["source"] == "espn" and fact["source_id"].isdigit()
