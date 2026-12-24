"""Invented grouped fields, venue-level duplicates and out-of-range scales."""

from copy import deepcopy
from datetime import UTC, datetime
from itertools import permutations

import pytest
from app.utils.kit_v1_set_builder import (
    build_kit_card_for_real_set,
    build_real_sets_audit_report,
)
from app.utils.kit_v1_spec import validate_kit_v1_card
from app.utils.roundup_containers import (
    RoundupMembers,
    RoundupProducer,
    compose_roundup_feed_item,
)

NOW = datetime(2001, 1, 1, tzinfo=UTC)
NAMES = ("Acorn Bay", "Moon Harbor", "Star Dunes")
DATES = ("Feb 5, 2001", "Mar 7, 2001", "Apr 9, 2001")


class Pictures:
    def resolve(self, label):
        if label not in NAMES:
            return {}
        return {
            "kind": "team_logo",
            "url": f"https://a.espncdn.com/i/teamlogos/test/{NAMES.index(label)}.png",
            "accent_color": "#ffffff",
        }


def grouped(dated=False):
    field = {
        "id": 1,
        "source": "test",
        "group_id": "cup",
        "market_type": "field",
        "name": "First lunar landing by...?" if dated else "Harbor Cup finalists",
        "mutually_exclusive": False,
        "status": "open",
        "resolution_date": "2001-06-01T12:00:00Z",
        "outcome_count": 3,
        "top_outcomes": [
            {"name": name, "probability": p}
            for name, p in zip(
                DATES if dated else NAMES, (0.13, 0.36, 0.61), strict=True
            )
        ],
    }
    member = dict(
        field,
        id=2,
        market_type="container_member",
        name="A single contract",
        mutually_exclusive=True,
        outcome_count=2,
        top_outcomes=[
            {"name": "No", "probability": 0.87},
            {"name": "Yes", "probability": 0.13},
        ],
    )
    return {
        "data": {
            "collection_ref": {"name": "Shared group", "slug": "cup"},
            "items": [{"type": "market", "data": m} for m in (field, member)],
        }
    }


def render(bundle, container=None, resolver=None):
    result = build_kit_card_for_real_set(
        bundle, container, now=NOW, resolver=resolver or Pictures()
    )
    if result["fits"]:
        for card in (result["kit_card"], dict(result["kit_card"], variant="unseen")):
            ok, errors = validate_kit_v1_card(card)
            assert ok, errors
    return result


@pytest.mark.parametrize("dated", [False, True])
def test_parent_stands_alone_independent_of_order(dated):
    b = grouped(dated)
    result = render(b)
    assert result["fits"]
    card = result["kit_card"]
    if dated:
        assert card["variant"] == "dated_tiles"
        assert "..." not in str(card)
        cells = card["body"]["rows"][0]["cells"]
        assert [cell["marks"][0]["center_label"] for cell in cells] == [
            "13%",
            "36%",
            "61%",
        ]
        assert "13%" in card["stat_caption"] and "61%" in card["stat_caption"]
    else:
        assert card["variant"] == "casting_sheet"
        assert card["common_headline"] == "Harbor Cup finalists"
        rows = card["body"]["items"]
        art = [m for row in rows for m in row["marks"] if m["mark"] == "picture"]
        assert [m["alt"] for m in art] == list(reversed(NAMES))
        assert len({m["url"] for m in art}) == 3
        assert "87%" not in str(card)
        bar = next(m for m in rows[0]["marks"] if m["mark"] == "bar")
        assert bar["fill_color"]["light"] != "#ffffff"
    items = b["data"]["items"]
    parent = items[0]["data"]
    items.reverse()
    for perm in permutations(parent["top_outcomes"]):
        parent["top_outcomes"] = list(perm)
        assert render(b)["kit_card"] == card


@pytest.mark.parametrize(
    "change",
    [
        {"name": "February 30, 2001"},
        {"name": "Mar 7"},
        {"name": DATES[0]},
        {"name": "Mar 7, 2002"},
        {"name": "Dec 7, 2000"},
        {"name": "Before Mar 7, 2001"},
        {"probability": 0.62},
        {"probability": None},
        {"probability": float("nan")},
        {"probability": float("inf")},
        {"probability": True},
        {"rendered_percent": 48},
        {"probability": -1},
    ],
)
def test_no_damaged_timeline_is_relabelled_as_contenders(change):
    b = grouped(True)
    b["data"]["items"][0]["data"]["top_outcomes"][1].update(change)
    assert not render(b)["fits"]


@pytest.mark.parametrize(
    "field,change",
    [
        (0, {"is_resolved": True}),
        (1, {"status": "settled"}),
        (0, {"outcome_count": 4}),
        (1, {"source": "unrelated"}),
        (1, {"group_id": "different"}),
        (1, {"id": 1}),
        (1, {"resolution_date": "2000-01-01T00:00:00Z"}),
        (1, {"market_type": "field"}),
        (0, {"name": "Top team ___?"}),
        (1, {"top_outcomes": []}),
    ],
)
def test_scope_and_status_must_match(field, change):
    b = grouped()
    b["data"]["items"][field]["data"].update(change)
    assert not render(b)["fits"]


@pytest.mark.parametrize(
    "wrong",
    [
        {},
        {"kind": "monogram"},
        {"url": "https://images.pexels.com/invalid"},
        {"kind": "person", "detail": "Someone Else portrait"},
        {"url": Pictures().resolve(NAMES[2])["url"]},
    ],
)
def test_no_art_substitution(wrong):
    class Broken(Pictures):
        def resolve(self, label):
            art = super().resolve(label)
            if label == NAMES[1]:
                return {**art, **wrong} if wrong else {}
            return art

    assert not render(grouped(), resolver=Broken())["fits"]


def test_repeated_binary_sides_are_not_contenders():
    b = grouped()
    items = b["data"]["items"]
    child = items[1]["data"]
    items.append(
        {
            "type": "market",
            "data": dict(
                child,
                id=3,
                name="Second contract",
                top_outcomes=child["top_outcomes"][::-1],
            ),
        }
    )
    c = {
        "sections": [
            {"members": [{"type": "market", "card": it["data"]} for it in items]}
        ]
    }
    assert render(b, c)["fits"]
    assert not render(None, c)["fits"]


class Posters:
    def resolve(self, label):
        if label not in NAMES:
            return {}
        return {
            "kind": "film_poster",
            "url": f"https://image.tmdb.org/t/p/w342/invented-{NAMES.index(label)}.jpg",
        }


def scale_members(bands, *, weather=False):
    return [
        {
            "type": "market",
            "card": {
                "status": "open",
                "name": (
                    f"Highest temperature in {name} on Monday"
                    if weather
                    else f'"{name}" opening weekend box office'
                ),
                "top_outcomes": [
                    {"name": band, "probability": p}
                    for band, p in zip(bands, (0.55, 0.30, 0.15), strict=True)
                ],
            },
        }
        for name in NAMES[:2]
    ]


def scale_view(members, resolver=None):
    return render(None, {"sections": [{"members": members}]}, resolver or Posters())


@pytest.mark.parametrize(
    "bands, weather, label, edge",
    [
        (("$500M+", "$430M–$500M", "<$430M"), False, "$500M+", "hi"),
        (("<80M", "80M-100M", "100M+"), False, "<$80M", "lo"),
        (("15°C or higher", "14°C", "13°C"), True, "15°C or higher", "hi"),
        (("-7°C or below", "-6°C", "-5°C"), True, "-7°C or below", "lo"),
    ],
)
def test_shared_scale_uses_the_actual_peak_in_every_order(bands, weather, label, edge):
    members = scale_members(bands, weather=weather)
    for order in permutations(members[0]["card"]["top_outcomes"]):
        members[0]["card"]["top_outcomes"] = list(order)
        result = scale_view(members)
        assert result["variant"] == "shared_scale"
        row = result["kit_card"]["body"]["series"][0]
        assert row["leading"][-2]["text"] == label
        assert row["leading"][-1]["value"] == 55
        (track,) = row["marks"]
        assert track["mark"] == "bar" and track["width"] == "flex"
        assert track[edge] == (1 if edge == "hi" else 0)
        assert f"{label}, 55%" in result["stat_caption"]


@pytest.mark.parametrize(
    "patch",
    [
        {"name": "100M-90M"},
        {"name": "Unknown band"},
        {"name": "95°C"},
        {"probability": 1.01},
        {"probability": -0.1},
        {"probability": float("nan")},
        {"probability": float("inf")},
        {"probability": None},
        {"probability": True},
        {"rendered_percent": 12},
        {"rendered_percent": False},
    ],
)
def test_shared_scale_refuses_invalid_evidence_instead_of_promoting_second(patch):
    members = scale_members(("100M+", "80M-100M", "<80M"))
    members[0]["card"]["top_outcomes"][0].update(patch)
    assert not scale_view(members)["fits"]


def test_shared_scale_falls_back_instead_of_widening_a_narrow_band():
    narrow = scale_view(scale_members(("10M-11M", "11M-15M", "15M+")))
    assert not narrow["fits"] and narrow["kit_card"]["fallback_today"]
    # The standard 460M axis admits a band of exactly 4% of its width.
    boundary = scale_view(scale_members(("0M-18.4M", "18.4M-30M", "30M+")))
    assert boundary["variant"] == "shared_scale"
    assert boundary["kit_card"]["body"]["series"][0]["marks"][0]["hi"] == 0.04


def test_raw_price_breaks_display_tie_without_widening_the_range():
    members = scale_members(("10M-30M", "30M-55M", "55M+"))
    for row, p in zip(
        members[0]["card"]["top_outcomes"], (0.426, 0.4255, 0.1485), strict=True
    ):
        row["probability"] = p
    body = scale_view(members)["kit_card"]["body"]
    bar = body["series"][0]["marks"][0]
    assert bar["lo"] == round(10 / body["scale"]["max"], 4)
    assert bar["hi"] == round(30 / body["scale"]["max"], 4)


@pytest.mark.parametrize("weather", [False, True])
def test_shared_scale_expires_at_the_first_displayed_deadline(weather):
    bands = ("3°C", "4°C", "5°C") if weather else ("100M+", "80M-100M", "<80M")
    members = scale_members(bands, weather=weather)
    first, second = [m["card"] for m in members]
    second["resolution_date"] = "2001-01-02T00:00:00Z"
    first["resolution_date"] = "2000-12-31T16:00:00.000001-08:00"
    assert scale_view(members)["variant"] == "shared_scale"
    for end in ("2000-12-31T16:00:00-08:00", "2000-12-31T23:59:59Z", "not a date"):
        first["resolution_date"] = end
        for ordered in (members, members[::-1]):
            result = scale_view(ordered)
            assert not result["fits"] and result["kit_card"]["fallback_today"]


@pytest.mark.parametrize(
    "change",
    [
        {"status": "closed"},
        {"is_resolved": True},
        {"settled_at": "2000-12-31T23:59:59Z"},
        {"resolution_date": "2000-12-31T23:59:59Z"},
    ],
)
def test_shared_scale_checks_the_member_and_all_copies(change):
    members = scale_members(("100M+", "80M-100M", "<80M"))
    members[0]["card"]["id"] = 1
    duplicate = {"type": "market", "card": {**members[0]["card"], **change}}
    assert not scale_view([{**members[0], **change}, members[1]])["fits"]
    assert not scale_view([*members, duplicate])["fits"]
    assert not scale_view([duplicate, *members])["fits"]
    container = {"sections": [{"members": members}]}
    bundle = {"data": {"items": [{"type": "market", "data": members[0]["card"]}]}}
    assert render(bundle, container, Posters())["variant"] == "shared_scale"
    bundle["data"]["items"][0]["data"] = {
        **duplicate["card"],
        "name": "Alternate label",
    }
    assert not render(bundle, container, Posters())["fits"]


def long_chances(probability, *, authored=False):
    bundle = grouped()
    parent = bundle["data"]["items"][0]["data"]
    for row, p in zip(parent["top_outcomes"], (0.18, 0.08, probability), strict=True):
        row.update(probability=p, art=Pictures().resolve(row["name"]))
    if authored:
        bundle["data"]["roundup"] = {
            "machinery_card": {"look": "one_in_n", "rows": parent["top_outcomes"]}
        }
    return bundle


@pytest.mark.parametrize("authored", [False, True])
@pytest.mark.parametrize("chance", [0.0051, 0.006, 0.0099])
def test_rounded_one_percent_cannot_qualify_for_reciprocal_odds(chance, authored):
    bundle = long_chances(chance, authored=authored)
    bundle["data"]["items"][0]["data"]["top_outcomes"][2]["rendered_percent"] = 1
    result = render(bundle)
    assert result["variant"] != "one_in_n"
    assert "1 in 100" not in str(result["kit_card"])


@pytest.mark.parametrize(
    "chance, printed, odds",
    [
        (0.01, 1, 100),
        ("0.010", 1, 100),
        (0.045, 4, 25),
        (0.045, 5, 20),
        (0.125, None, 8),
        (0.254, 25, 4),
    ],
)
def test_one_in_n_uses_the_served_percent_after_checking_raw_price(
    chance, printed, odds
):
    bundle = long_chances(chance, authored=True)
    if printed is not None:
        bundle["data"]["roundup"]["machinery_card"]["rows"][2]["rendered_percent"] = (
            printed
        )
    card = render(bundle)["kit_card"]
    assert card["variant"] == "one_in_n"
    marks = card["body"]["items"][2]["marks"]
    assert f"1 in {odds}" in {m.get("display") for m in marks}
    assert f"{printed or 13}%" in {m.get("display") for m in marks}


@pytest.mark.parametrize("chance", [None, False, "0.00", "unavailable"])
def test_rendered_percent_alone_cannot_supply_reciprocal_odds(chance):
    bundle = long_chances(chance, authored=True)
    bundle["data"]["roundup"]["machinery_card"]["rows"][2]["rendered_percent"] = 1
    assert render(bundle)["variant"] != "one_in_n"


@pytest.mark.parametrize("authored", [False, True])
@pytest.mark.parametrize("evidence", [{"settled_out": True}, {"is_resolved": True}])
def test_decided_outcomes_cannot_fall_through_to_another_layout(authored, evidence):
    bundle = long_chances(0.01, authored=authored)
    assert render(bundle)["variant"] == "one_in_n"
    bundle["data"]["items"][0]["data"]["top_outcomes"][2].update(evidence)
    result = render(bundle)
    assert not result["fits"] and result["kit_card"]["fallback_today"]


def test_one_in_n_follows_the_unfloored_allocation_when_supplied():
    bundle = long_chances(0.095, authored=True)
    row = bundle["data"]["roundup"]["machinery_card"]["rows"][2]
    row.update(rendered_percent=10, unfloored_percent=9)
    marks = render(bundle)["kit_card"]["body"]["items"][2]["marks"]
    assert {"9%", "1 in 11"} <= {m.get("display") for m in marks}


def serialized_roundup(members):
    producer = RoundupProducer(
        slug="cup",
        name="Shared group",
        kind="roundup",
        category="other",
        section_title="Markets",
        footer="",
        produce=lambda _: None,
    )
    bundle = compose_roundup_feed_item(producer, RoundupMembers(members=tuple(members)))
    assert bundle is not None
    return bundle


def project_markets(monkeypatch, markets, query, histories=None):
    """Use the producer's actual projection. Only the snapshot and art are invented."""
    import asyncio
    import json

    from app.utils import container_machinery as machinery

    class NoArtwork:
        def resolve(self, label, **kwargs):
            return {}

    async def snapshot(*args):
        return {
            "markets": markets,
            "events": [],
            "paired_sets": [],
            "market_histories": histories or {},
        }

    monkeypatch.setattr(machinery, "_load_snapshot_from_db", snapshot)
    monkeypatch.setattr(machinery, "_default_art_resolver", NoArtwork)
    rule = {"sections": [{"key": "cup", "title": "Local votes", "atom_query": query}]}
    definition = {
        "slug": "cup",
        "name": "Three ballots",
        "title": "Three ballots",
        "rule": rule,
    }
    members = asyncio.run(
        machinery.produce_container_machinery(None, definition, now=NOW)
    )
    producer = RoundupProducer(
        slug="cup",
        name="Three ballots",
        kicker="Votes",
        footer="",
        produce=lambda _: None,
    )
    feed = compose_roundup_feed_item(producer, members)
    container = {"sections": [{"members": members.members}]}
    return json.loads(json.dumps([feed, container]))


def produced_odds(monkeypatch, *, field, position, price, winner=None, fourth=False):
    markets = []
    titles = ["Sunset ballot", "Canopy ballot", "Peak ballot"]
    if fourth:
        titles.append("Orchard ballot")
    for i, title in enumerate(titles):
        p = price if i == position else (0.06, 0.08, 0.18, 0.04)[i]
        if field:
            # Keep two further printable choices below even a 0.51% leader.
            # Otherwise the producer switches this field to a benchmark strip.
            choices = [
                (("Copper", "Bamboo", "Juniper", "Cedar")[i], p),
                ("Fern", min(0.03, p - 0.00001)),
                ("Forest", min(0.02, p - 0.00002)),
            ]
        else:
            choices = [("Yes", p), ("No", 1 - p)]
        outcomes = [
            {
                "id": i * 100 + j + 11,
                "name": name,
                "probability": value,
                "is_winner": (i == position and j == winner) or (i == 3 and j == 0),
            }
            for j, (name, value) in enumerate(choices)
        ]
        markets.append(
            {
                "id": i + 1,
                "name": title,
                "status": "open",
                "top_outcomes": outcomes,
                "mutually_exclusive": not field,
                "outcome_count": len(outcomes),
                "resolution_date": "2001-06-01T12:00:00Z",
            }
        )

    query = {"kind": "markets", "max_outcomes": 3 if field else 1}
    return project_markets(monkeypatch, markets, query)


def history_roundup(
    monkeypatch, position, price, reverse, winner=False, kind="market_history", *, lost=None
):
    from datetime import timedelta

    histories = {}
    markets = []
    for i, title in enumerate(("Sunset ballot", "Canopy ballot", "Peak ballot")):
        p = price if i == position else (0.06, 0.08, 0.18)[i]
        outcomes = []
        for j, (name, prob, start) in enumerate(
            (("Yes", p, p + 0.2), ("No", 1 - p, 0.8 - p))
        ):
            oid = 100 * i + j + 11
            histories[oid] = [
                {
                    "timestamp": (NOW - timedelta(days=1)).isoformat(),
                    "probability": start,
                },
                {"timestamp": NOW.isoformat(), "probability": prob},
            ]
            outcomes.append(
                {
                    "id": oid,
                    "name": name,
                    "probability": prob,
                    "is_winner": winner and i == position and j == 0,
                }
            )
        if i == position and lost is not None:
            outcomes[lost].update(probability=0.0, resolution_source="api_settlement")
        markets.append(
            {
                "id": i + 1,
                "name": title,
                "status": "open",
                "mutually_exclusive": True,
                "top_outcomes": outcomes[::-1] if reverse else outcomes,
                "outcome_count": 2,
                "resolution_date": "2001-06-01T12:00:00Z",
            }
        )
    query = {
        "kind": kind,
        "shape": "any",
        "hours": 168,
        "order_by": "movement_desc",
        "min_items": 3,
        "max_items": 5,
        "max_outcomes": 3,
    }
    return project_markets(monkeypatch, markets, query, histories)


def dated_roundup(
    monkeypatch, prices, winner=None, *, dates=DATES, exclusive=False, first_price=None,
    formatted=False, verdict=None,
):
    markets = []
    for i, title in enumerate(("Sunset ballot", "Canopy ballot", "Peak ballot")):
        rows = [
            {
                "id": i * 100 + j + 11,
                "name": name,
                "probability": p,
                "is_winner": (i, j) == winner,
            }
            for j, (name, p) in enumerate(zip(dates, prices, strict=True))
        ]
        if verdict is not None and verdict[0] == i:
            _, day, source = verdict
            assert rows[day]["is_winner"] is False and rows[day]["probability"] > 0
            rows[day]["resolution_source"] = source
        if first_price is not None and first_price[0] == i:
            chance = first_price[1]
            rows[0].update(
                probability=chance,
                rendered_percent=max(1, round(100 * chance)) if chance else 0,
                unfloored_percent=round(100 * chance),
            )
            if not chance:
                rows[0]["resolution_source"] = "api_settlement"
        markets.append(
            {
                "id": i + 1,
                "name": title,
                "status": "open",
                "mutually_exclusive": exclusive,
                "top_outcomes": rows[::-1],
                "outcome_count": 3,
                "resolution_date": "2001-06-01T12:00:00Z",
            }
        )
    query = {"kind": "markets", "max_outcomes": 3}
    if formatted:
        markets = formatted_markets(monkeypatch, markets, query)
    return project_markets(monkeypatch, markets, query)


def first_report_card(bundle, container):
    slug = bundle["data"]["collection_ref"]["slug"]
    snapshot = {
        "bundles": [bundle],
        "containers": {slug: container} if container else {},
    }
    return build_real_sets_audit_report(snapshot, now=NOW, resolver=Pictures())[
        "top_10"
    ][0]


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("position", range(3))
@pytest.mark.parametrize("price", [0.0051, 0.006, 0.0099, 0.01, 0.0101])
def test_history_odds_require_source_price(monkeypatch, reverse, position, price):
    bundle, container = history_roundup(monkeypatch, position, price, reverse)
    display = bundle["data"]["roundup"]["machinery_card"]
    assert display["form_id"] == "probability_history_chart"
    row = next(row for row in display["rows"] if row["market_id"] == position + 1)
    assert row["rendered_percent"] == 1
    for extra in (None, container):
        result = first_report_card(bundle, extra)
        if price < 0.01:
            assert result["variant"] != "one_in_n"
            assert "1 in 100" not in str(result["kit_card"])
            assert "source price" in str(result["kit_card"])
        else:
            assert result["variant"] == "one_in_n"
            assert "1 in 100" in str(result["kit_card"])


@pytest.mark.parametrize(
    "prices", [(0.06, 0.08, 0.18), (0.78, 0.88, 0.94), (0.975, 0.986, 0.995)]
)
@pytest.mark.parametrize("field", range(3))
@pytest.mark.parametrize("outcome", range(3))
def test_dated_card_refuses_decided_tile(monkeypatch, prices, field, outcome):
    for winner in (None, (field, outcome)):
        bundle, container = dated_roundup(monkeypatch, prices, winner)
        for extra in (None, container):
            result = first_report_card(bundle, extra)
            if winner is None:
                assert result["variant"] == "dated_tiles"
            else:
                assert not result["fits"] and result["kit_card"]["fallback_today"]


@pytest.mark.parametrize("position", range(3))
@pytest.mark.parametrize("price", [0.01, 0.0101])
@pytest.mark.parametrize("reverse", [True, False])
def test_history_winner_still_refuses_odds(monkeypatch, position, price, reverse):
    bundle, container = history_roundup(
        monkeypatch, position, price, reverse, winner=True
    )
    for extra in (None, container):
        assert not first_report_card(bundle, extra)["fits"]


@pytest.mark.parametrize("fault", ["missing", "rounded", "price", "identity"])
def test_history_cannot_borrow_eligibility(monkeypatch, fault):
    bundle, container = history_roundup(monkeypatch, 0, 0.01, True)
    rows = bundle["data"]["roundup"]["machinery_card"]["rows"]
    row = next(r for r in rows if r["market_id"] == 1)
    if fault == "identity":
        del row["outcome_id"]
    else:
        # The feed still carries a good quote. The second copy cannot be ignored.
        members = container["sections"][0]["members"]
        card = next(m["card"] for m in members if m["id"] == 1)
        source = next(o for o in card["top_outcomes"] if o["id"] == row["outcome_id"])
        source["probability"] = {"missing": None, "rounded": 0.006, "price": "nan"}[
            fault
        ]
        assert first_report_card(bundle, None)["variant"] == "one_in_n"
    assert first_report_card(bundle, container)["variant"] != "one_in_n"


@pytest.mark.parametrize(
    "bank", ["top_outcomes", "outcomes", "threshold_points", "wrapper", "deadline"]
)
def test_dated_tiles_reconcile_decisions_across_copies(monkeypatch, bank):
    bundle, container = dated_roundup(monkeypatch, (0.06, 0.08, 0.18))
    member = container["sections"][0]["members"][0]
    card = member["card"]
    if bank == "wrapper":
        member["is_settled"] = True
    elif bank == "deadline":
        card["resolution_date"] = NOW.isoformat()
    elif bank == "threshold_points":
        card["discover_card"] = {
            "threshold_points": [
                {"unit": "date", "value": 20010307, "settled_out": True}
            ]
        }
    elif bank == "outcomes":
        row = card["top_outcomes"][1]
        card["outcomes"] = [{"outcome_id": row["id"], "is_winner": True}]
    else:
        card["top_outcomes"][1]["is_winner"] = True
    assert first_report_card(bundle, None)["variant"] == "dated_tiles"
    assert not first_report_card(bundle, container)["fits"]


def test_unrelated_field_result_keeps_the_open_dates(monkeypatch):
    bundle, container = dated_roundup(monkeypatch, (0.06, 0.08, 0.18))
    card = container["sections"][0]["members"][0]["card"]
    card["outcomes"] = [{"id": 999, "name": "May 12, 2001", "is_winner": True}]
    assert first_report_card(bundle, container)["variant"] == "dated_tiles"


@pytest.mark.parametrize("field", [False, True])
@pytest.mark.parametrize("position", range(3))
@pytest.mark.parametrize("price", [0.06, 0.08, 0.18])
def test_projected_winner_refuses_reciprocal_odds(monkeypatch, field, position, price):
    for winning_index in (None, 0, 1):
        bundle, container = produced_odds(
            monkeypatch,
            field=field,
            position=position,
            price=price,
            winner=winning_index,
        )
        data = bundle["data"]
        display = data["roundup"]["machinery_card"]
        assert display["form_id"] == (
            "sibling_fields_grid" if field else "benchmark_strip"
        )
        row = next(r for r in display["rows"] if r["market_id"] == position + 1)
        source = next(
            it["data"] for it in data["items"] if it["data"]["id"] == position + 1
        )
        assert row["outcome_id"] == source["top_outcomes"][0]["id"]
        assert not row.get("is_winner")
        for extra in (None, container):
            result = render(bundle, extra)
            if winning_index is None or (field and winning_index == 1):
                assert result["variant"] == "one_in_n"
            else:
                assert not result["fits"] and result["kit_card"]["fallback_today"]


@pytest.mark.parametrize("source", ["bundle", "container"])
@pytest.mark.parametrize("bank", ["top_outcomes", "outcomes"])
def test_duplicate_outcome_evidence_survives_projection(monkeypatch, source, bank):
    bundle, container = produced_odds(
        monkeypatch, field=True, position=1, price=0.08, winner=None
    )
    cards = (
        [i["data"] for i in bundle["data"]["items"]]
        if source == "bundle"
        else [m["card"] for m in container["sections"][0]["members"]]
    )
    card = next(c for c in cards if c["id"] == 2)
    card[bank] = deepcopy(card["top_outcomes"])[::-1]
    card[bank][-1]["settled_out"] = True
    assert not render(bundle, container)["fits"]


@pytest.mark.parametrize("field", [False, True])
@pytest.mark.parametrize("position", range(3))
def test_serialized_odds_check_the_unrounded_price(monkeypatch, field, position):
    for price in (0.0051, 0.006, 0.0099, 0.01, 0.0101):
        bundle, container = produced_odds(
            monkeypatch, field=field, position=position, price=price
        )
        display = bundle["data"]["roundup"]["machinery_card"]
        assert display["form_id"] == (
            "sibling_fields_grid" if field else "benchmark_strip"
        )
        rows = display["rows"]
        row = next(r for r in rows if r["market_id"] == position + 1)
        assert row["probability"] == price and row["rendered_percent"] == 1
        for extra in (None, container):
            result = render(bundle, extra)
            if price < 0.01:
                assert result["variant"] != "one_in_n"
            else:
                assert result["variant"] == "one_in_n"
                marks = result["kit_card"]["body"]["items"][rows.index(row)]["marks"]
                assert {"1%", "1 in 100"} <= {m.get("display") for m in marks}


@pytest.mark.parametrize("field", [False, True])
@pytest.mark.parametrize("position", range(3))
def test_winner_in_undisplayed_market_does_not_block_the_three_rows(
    monkeypatch, field, position
):
    for price in (0.06, 0.08, 0.18):
        bundle, container = produced_odds(
            monkeypatch,
            field=field,
            position=position,
            price=price,
            fourth=True,
        )
        data = bundle["data"]
        rows = data["roundup"]["machinery_card"]["rows"]
        assert {row["market_id"] for row in rows} == {1, 2, 3}
        fourth = next(it["data"] for it in data["items"] if it["data"]["id"] == 4)
        assert fourth["top_outcomes"][0]["is_winner"]
        for extra in (None, container):
            assert render(bundle, extra)["variant"] == "one_in_n"


def test_odds_cannot_borrow_a_matching_outcome_id_from_a_different_market(monkeypatch):
    bundle, _ = produced_odds(monkeypatch, field=True, position=1, price=0.08)
    rows = bundle["data"]["roundup"]["machinery_card"]["rows"]
    rows[0]["outcome_id"] = rows[1]["outcome_id"]
    assert not render(bundle)["fits"]


def odds_roundup(chance, *, decided=False, authored=False):
    """Keep three independent copies, as after the page payload crosses JSON."""
    parent, child = [item["data"] for item in grouped()["data"]["items"]]
    for row, price in zip(parent["top_outcomes"], (0.18, 0.12, chance), strict=True):
        row.update(
            art=Pictures().resolve(row["name"]),
            probability=price,
            rendered_percent=round(price * 100),
        )
    if decided:
        parent["top_outcomes"][-1]["settled_out"] = True
    members = [
        {"id": m["id"], "type": "market", "card": m, "destination": {}}
        for m in (parent, child)
    ]
    bundle = serialized_roundup(deepcopy(members))
    assert [it["type"] for it in bundle["data"]["items"]] == ["futures", "futures"]
    if authored:
        bundle["data"]["roundup"]["machinery_card"] = {
            "look": "one_in_n",
            "rows": deepcopy(parent["top_outcomes"]),
        }
    return bundle, {"sections": [{"members": members}]}


def test_serialized_odds_phone_reference():
    cases = [
        render(*odds_roundup(0.0099)),
        render(*odds_roundup(0.01)),
        render(*odds_roundup(0.01, decided=True)),
    ]
    assert [r["variant"] for r in cases] == ["casting_sheet", "one_in_n", None]
    assert "1 in 100" not in str(cases[0]["kit_card"])
    assert "1 in 100" in str(cases[1]["kit_card"])
    assert cases[2]["kit_card"]["fallback_today"]
    assert_phone_reference(
        cases,
        "kit_v1_odds_13551.png",
        "52931a1fdf546a614e63b32ed8357882df3f73c31fd3310d3c84e006a0679f90",
        "eeba03f59409dc1b8502c8e865fdcbdc51c646bd92a027fb19ef5d3b3795a9bf",
    )


@pytest.mark.parametrize("index", [0, 1, 2])
@pytest.mark.parametrize("copy", ["bundle", "container", "authored"])
def test_authored_group_cannot_hide_a_decided_outcome(copy, index):
    bundle, container = odds_roundup(0.01, authored=True)
    assert render(bundle, container)["variant"] == "one_in_n"
    data = bundle["data"]
    rows = {
        "bundle": data["items"][0]["data"]["top_outcomes"],
        "container": container["sections"][0]["members"][0]["card"]["top_outcomes"],
        "authored": data["roundup"]["machinery_card"]["rows"],
    }
    rows[copy][index]["settled_out"] = True
    assert not render(bundle, container)["fits"]


@pytest.mark.parametrize("target", ["parent", "member"])
@pytest.mark.parametrize("fault", ["resolved", "expired", "decided"])
def test_agreeing_authored_copies_do_not_override_a_result_or_deadline(target, fault):
    bundle, container = odds_roundup(0.01, authored=True)
    idx = 0 if target == "parent" else 1
    for card in (
        bundle["data"]["items"][idx]["data"],
        container["sections"][0]["members"][idx]["card"],
    ):
        if fault == "expired":
            card["resolution_date"] = NOW.isoformat()
        elif fault == "resolved":
            card["is_resolved"] = True
        else:
            card["top_outcomes"][0]["settled_out"] = True
    assert not render(bundle, container)["fits"]


@pytest.mark.parametrize("weather", [False, True])
@pytest.mark.parametrize("fault", ["open", "closed", "expired", "due", 0, 1, 2])
def test_shared_scale_checks_serialized_roundup_against_open_container(weather, fault):
    bands = ("3°C", "4°C", "5°C") if weather else ("100M+", "80M-100M", "<80M")
    members = scale_members(bands, weather=weather)
    for mid, member in enumerate(members, 1):
        member.update(id=mid, destination={})
        member["card"]["id"] = mid

    for index in range(2):
        feed = deepcopy(members)
        card = feed[index]["card"]
        if isinstance(fault, int):
            card["top_outcomes"][fault]["is_winner"] = True
        elif fault == "closed":
            card["status"] = "closed"
        elif fault in ("expired", "due"):
            card["resolution_date"] = (
                "2000-12-31T23:59:59Z" if fault == "expired" else NOW.isoformat()
            )

        for order in permutations(feed):
            bundle = serialized_roundup(order)
            assert all(item["type"] == "futures" for item in bundle["data"]["items"])
            for layout in permutations(members):
                container = {"sections": [{"members": list(layout)}]}
                report = build_real_sets_audit_report(
                    {"bundles": [bundle], "containers": {"cup": container}},
                    now=NOW,
                    resolver=Posters(),
                )
                assert report["total_sets"] == 1
                entry = report["top_10"][0]
                if fault == "open":
                    assert report["fitting_count"] == 1
                    assert entry["fits"] and entry["variant"] == "shared_scale"
                else:
                    assert report["kept_today_count"] == 1
                    assert not entry["fits"] and entry["kit_card"]["fallback_today"]


@pytest.mark.parametrize("dated", [False, True])
def test_serialized_roundup_checks_parent_and_binary_evidence(dated):
    members = [
        {
            "type": "market",
            "id": item["data"]["id"],
            "card": item["data"],
            "destination": {},
        }
        for item in grouped(dated)["data"]["items"]
    ]
    container = {"sections": [{"members": members}]}
    bundle = serialized_roundup(deepcopy(members))
    expected = "dated_tiles" if dated else "casting_sheet"
    assert render(bundle, container)["variant"] == expected
    bundle["data"]["items"][1]["data"]["status"] = "closed"
    assert not render(bundle, container)["fits"]


@pytest.mark.parametrize("position", [0, 1, 2])
@pytest.mark.parametrize(
    "terminal", [{"is_winner": True}, {"settled_at": "2000-12-31T23:59:59Z"}]
)
def test_shared_scale_checks_even_nonleading_outcomes(position, terminal):
    members = scale_members(("3°C", "4°C", "5°C"), weather=True)
    members[1]["card"]["top_outcomes"][position].update(terminal)
    result = scale_view(members)
    assert not result["fits"] and result["kit_card"]["fallback_today"]


def test_shared_scale_refuses_settled_field_and_missing_film_posters():
    members = scale_members(("100M+", "80M-100M", "<80M"))
    assert not scale_view(members, Pictures())["fits"]
    members[0]["card"]["status"] = "settled"
    assert not scale_view(members)["fits"]


@pytest.mark.parametrize(
    "other",
    [
        "Lowest temperature in Pine Harbor on Monday",
        "Highest temperature in Pine Harbor on Friday",
    ],
)
def test_shared_scale_does_not_turn_different_forecasts_into_same_day_highs(other):
    members = scale_members(("3°C", "4°C", "5°C"), weather=True)
    members[0]["card"]["name"] = other
    assert not scale_view(members)["fits"]


def test_city_names_do_not_borrow_film_posters():
    members = scale_members(("3°C", "4°C", "5°C"), weather=True)
    rows = scale_view(members, Posters())["kit_card"]["body"]["series"]
    assert all(m["mark"] != "picture" for row in rows for m in row["leading"])


def test_shared_scale_requires_distinct_posters_and_bands():
    class Reused(Posters):
        def resolve(self, label):
            return super().resolve(NAMES[0])

    members = scale_members(("100M+", "80M-100M", "<80M"))
    assert not scale_view(members, Reused())["fits"]
    members[0]["card"]["top_outcomes"][2]["name"] = "$100M+"
    assert not scale_view(members)["fits"]


def test_shared_scale_refuses_damaged_member_and_display_inversion():
    members = scale_members(("100M+", "80M-100M", "<80M"))
    outs = members[0]["card"]["top_outcomes"]
    outs[0].update(probability=0.426, rendered_percent=42)
    outs[1].update(probability=0.424, rendered_percent=43)
    assert not scale_view(members)["fits"]
    outs[0] = None
    assert not scale_view(members)["fits"]


def test_shared_scale_expands_beyond_old_ceiling_without_inventing_a_year():
    result = scale_view(scale_members(("480M-530M", "530M+", "<480M")))
    assert result["variant"] == "shared_scale"
    assert "2026" not in result["common_headline"]
    scale = result["kit_card"]["body"]["scale"]
    assert scale["max"] == scale["ticks"][-1]["x"] >= 530


@pytest.mark.parametrize("headline", [None, "Original headline"])
@pytest.mark.parametrize("dated", [True, False])
def test_today_is_independent_of_the_kit_proposal(headline, dated):
    from app.utils.kit_v1_set_builder import build_real_sets_audit_report

    bundle = grouped(dated)
    if headline:
        bundle["headline"] = headline
    container = {
        "sections": [
            {
                "members": [
                    {"type": "market", "card": it["data"]}
                    for it in bundle["data"]["items"]
                ]
            }
        ]
    }
    snapshot = {"bundles": [bundle], "containers": {"cup": container}}
    without, with_art = [
        build_real_sets_audit_report(snapshot, now=NOW, resolver=r)["top_10"][0]
        for r in (None, Pictures())
    ]
    assert without["fits"] is dated
    assert with_art["fits"]
    assert with_art["today"] == without["today"]
    assert with_art["today"]["headline"] == (headline or "Shared group")
    assert with_art["today"]["kicker"] == "SHARED GROUP"
    assert with_art["today"]["headline"] != with_art["common_headline"]


def test_invented_phone_reference_matches_the_four_preview_specs():
    """Refresh the 390px reference when the inputs to KitCardRenderer change."""

    class Missing(Pictures):
        def resolve(self, label):
            return {} if label == NAMES[1] else super().resolve(label)

    repeated = grouped()
    repeated["data"]["items"][0]["data"]["top_outcomes"][2]["name"] = NAMES[0]
    cases = [
        render(grouped(True)),
        render(grouped()),
        render(grouped(), resolver=Missing()),
        render(repeated),
    ]
    assert [r["variant"] for r in cases] == ["dated_tiles", "casting_sheet", None, None]
    assert_phone_reference(
        cases,
        "kit_v1_verified_fits_13551.png",
        "903dcd89a45af64e5b1b89c237e525397a6f6453fcc4b0caa430484553e8a5dd",
        "3adb607af3a60c2060e27ab2907831ee28f3bbf5a1fa607af9fea30eb931ca9c",
    )


def test_shared_scale_phone_reference():
    films = scale_members(("$500M+", "$430M–$500M", "<$430M"))
    weather = scale_members(("-7°C or below", "-6°C", "-5°C"), weather=True)
    for second, bands in [
        (films[1], ("<80M", "80M-100M", "100M+")),
        (weather[1], ("15°C or higher", "14°C", "13°C")),
    ]:
        for row, band in zip(second["card"]["top_outcomes"], bands, strict=True):
            row["name"] = band
    cases = [scale_view(films), scale_view(weather)]
    for members, result in zip([films, weather], cases, strict=True):
        assert result["variant"] == "shared_scale"
        for member in members:
            member["card"]["top_outcomes"].reverse()
        reordered = scale_view(members[::-1])
        before = result["kit_card"]["body"]
        after = reordered["kit_card"]["body"]
        assert before["scale"] == after["scale"]
        # The series ID denotes the slot. The art, peak and price follow the market.
        for left, right in zip(
            before["series"], reversed(after["series"]), strict=True
        ):
            assert left["leading"] == right["leading"]
            assert left["marks"] == right["marks"]
    films[0]["card"]["top_outcomes"][-1]["name"] = "ambiguous"
    cases.append(scale_view(films))
    assert not cases[-1]["fits"]
    image = assert_phone_reference(
        cases,
        "kit_v1_scale_13551.png",
        "9400810bec0b3ebb909a395d8f99a77be899375f2c05014a5e0ded027ed1012e",
        "3fe08fc4da66f1d9778ac1fb8c5f74e119caa45679c77b88e59cc44126c930ad",
    )
    assert_range_geometry(image, cases[0], tick_y=247, centers=(165, 229))
    assert_range_geometry(image, cases[1], tick_y=519, centers=(450, 501))


def assert_range_geometry(image, case, *, tick_y, centers):
    """Measure the actual green fills against the full rule above the tick labels."""
    from io import BytesIO

    from PIL import Image

    with Image.open(BytesIO(image)) as png:
        pixels = png.convert("RGB")
    mid = pixels.width // 2
    rule = pixels.getpixel((mid, tick_y))
    left = right = mid
    while left > 0 and pixels.getpixel((left - 1, tick_y)) == rule:
        left -= 1
    while right < pixels.width and pixels.getpixel((right, tick_y)) == rule:
        right += 1
    assert right - left == 328
    for row, y in zip(case["kit_card"]["body"]["series"], centers, strict=True):
        fill = []
        for x in range(left, right):
            red, green, blue = pixels.getpixel((x, y))
            if green > red + 18 and green > blue + 3:
                fill.append(x)
        assert fill
        bar = row["marks"][0]
        # Allow the track's one-pixel border and pixel snapping.
        for edge, x in (("lo", fill[0]), ("hi", fill[-1] + 1)):
            assert abs(x - (left + bar[edge] * (right - left))) <= 1.5


def assert_phone_reference(cases, filename, specs_sha, image_sha):
    import hashlib
    import json
    from pathlib import Path

    specs = json.dumps(
        [r["kit_card"] for r in cases], sort_keys=True, separators=(",", ":")
    ).encode()
    assert hashlib.sha256(specs).hexdigest() == specs_sha
    image = (Path(__file__).parent / "fixtures" / filename).read_bytes()
    assert int.from_bytes(image[16:20], "big") == 390
    assert hashlib.sha256(image).hexdigest() == image_sha
    return image


@pytest.mark.parametrize("dated", [False, True])
@pytest.mark.parametrize(
    "index, conflict",
    [
        (0, {"is_resolved": True}),
        (0, {"resolution_date": "2000-01-01T00:00:00Z"}),
        (0, {"outcome_count": 4}),
        (0, {"mutually_exclusive": True}),
        (0, {"name": "A different event"}),
        (0, {"top_outcomes": []}),
        (1, {"winner": "yes"}),
        (1, {"status": "closed"}),
        (1, {"settled_at": "2000-01-01T00:00:00Z"}),
        (1, {"group_id": "elsewhere"}),
        (1, {"id": 1}),
        (1, {"outcome_count": 3}),
    ],
)
def test_container_conflicts_cannot_fall_through_to_another_look(
    dated, index, conflict
):
    bundle = grouped(dated)
    members = [
        {"type": "market", "card": dict(it["data"])} for it in bundle["data"]["items"]
    ]
    container = {"sections": [{"members": members}]}
    assert render(bundle, container)["fits"]
    members[index]["card"].update(conflict)
    assert not render(bundle, container)["fits"]


def test_extra_derived_threshold_cannot_extend_a_grouped_ladder():
    b = grouped(True)
    reference = render(b)["kit_card"]
    b["data"]["items"][0]["data"]["discover_card"] = {
        "threshold_points": [
            {"unit": "date", "label": "May 9, 2001", "probability": 0.98},
        ]
    }
    assert render(b)["kit_card"] == reference


def test_resolved_member_metadata_blocks_even_if_the_parent_is_open():
    b = grouped(True)
    members = [{"type": "market", "card": it["data"]} for it in b["data"]["items"]]
    c = {"sections": [{"members": members}]}
    members[1]["status"] = "settled"
    assert not render(b, c)["fits"]
    members[1]["status"] = "open"
    assert render(b, c)["fits"]
    members[1]["card"]["top_outcomes"][0]["is_winner"] = True
    assert not render(b)["fits"]


def leaders_roundup(*, with_ids=False, exclusive=False):
    members = []
    for index, name in enumerate(NAMES):
        leaders = [
            {"name": name, "probability": 0.54},
            {"name": "Moonlit Cove", "probability": 0.46},
        ]
        if with_ids:
            for i, outcome in enumerate(leaders):
                outcome["id"] = 100 * (index + 1) + i
        card = {
            "id": index + 1,
            "name": f"League {index + 1}",
            "status": "open",
            "mutually_exclusive": exclusive,
            "top_outcomes": leaders,
            "resolution_date": "2001-06-01T12:00:00Z",
        }
        members.append(
            {"id": card["id"], "type": "market", "card": card, "destination": {}}
        )
    return serialized_roundup(deepcopy(members)), {"sections": [{"members": members}]}


@pytest.mark.parametrize("copy", ["feed", "container", "both"])
@pytest.mark.parametrize("index", range(3))
@pytest.mark.parametrize("fault", ["winner", "closed", "due", "wrapper"])
def test_casting_leader_checks_displayed_sources(copy, index, fault):
    bundle, container = leaders_roundup()
    assert render(bundle, container)["variant"] == "casting_sheet"
    for source, member in (
        ("feed", bundle["data"]["items"][index]),
        ("container", container["sections"][0]["members"][index]),
    ):
        if copy not in (source, "both"):
            continue
        card = member.get("data") or member["card"]
        if fault == "winner":
            card["top_outcomes"][0]["is_winner"] = True
        elif fault == "closed":
            card["status"] = "closed"
        elif fault == "due":
            card["resolution_date"] = NOW.isoformat()
        else:
            member["is_settled"] = True
    result = first_report_card(bundle, container)
    assert not result["fits"] and result["kit_card"]["fallback_today"]


@pytest.mark.parametrize("exclusive", [False, True])
@pytest.mark.parametrize("shown", [False, True])
def test_casting_leader_uses_identity_and_exclusivity(exclusive, shown):
    bundle, container = leaders_roundup(with_ids=True, exclusive=exclusive)
    card = bundle["data"]["items"][1]["data"]
    target = card["top_outcomes"][0 if shown else 1]
    card["outcomes"] = [{"outcome_id": str(target["id"]), "is_winner": True}]
    assert render(bundle, container)["fits"] == (not exclusive and not shown)


@pytest.mark.parametrize("winner", [None, 0, 1, 2])
def test_casting_spotlight_checks_projected_leaders(monkeypatch, winner):
    market = {
        "id": 1,
        "name": "Autumn Cup",
        "status": "open",
        "mutually_exclusive": True,
        "top_outcomes": [
            {"id": i + 11, "name": name, "probability": p, "is_winner": i == winner}
            for i, (name, p) in enumerate(zip(NAMES, (0.40, 0.35, 0.25), strict=True))
        ],
        "outcome_count": 3,
        "resolution_date": "2001-06-01T12:00:00Z",
    }
    query = {"kind": "markets", "max_items": 1, "min_items": 1, "max_outcomes": 3}
    bundle, container = project_markets(monkeypatch, [market], query)
    projection = bundle["data"]["roundup"]["machinery_card"]
    assert projection["form_id"] == "contender_spotlight"
    for row in projection["rows"]:
        row["art"] = Pictures().resolve(row["name"])
    for extra in (None, container):
        result = first_report_card(bundle, extra)
        if winner is None:
            assert result["variant"] == "casting_sheet"
        else:
            assert not result["fits"] and result["kit_card"]["fallback_today"]


@pytest.mark.parametrize("from_feed", [False, True])
@pytest.mark.parametrize("verified", [False, True])
def test_kit_does_not_claim_stored_leaders_without_checking_order(from_feed, verified):
    bundle, container = leaders_roundup()
    container["container"] = {"slug": "cup", "name": "Autumn Cup"}
    if not from_feed:
        bundle = None
    else:
        bundle["headline"] = ""
        bundle["data"].pop("shared_question", None)
    clean = render(bundle, container)
    assert clean["variant"] == "casting_sheet"
    container["caption"] = {
        "commentary": "Another team leads the Autumn Cup.",
        "no_number_verified": verified,
    }
    assert render(bundle, container) == clean


@pytest.mark.parametrize(
    "dates", [DATES, ("May 1, 2001", "May 2, 2001", "May 3, 2001")]
)
@pytest.mark.parametrize(
    "prices", [(0.20, 0.30, 0.50), (0.11, 0.32, 0.57), (0.15, 0.40, 0.45)]
)
@pytest.mark.parametrize("exclusive", [False, True])
def test_days_of_one_vote_are_not_cumulative(monkeypatch, dates, prices, exclusive):
    labels = dates if exclusive else tuple("By " + d for d in dates)
    bundle, container = dated_roundup(
        monkeypatch, prices, dates=labels, exclusive=exclusive
    )
    for extra in (None, container):
        result = first_report_card(bundle, extra)
        if exclusive:
            assert not result["fits"] and result["kit_card"]["fallback_today"]
            assert "deadline ladder" in result["refusal_reason"]
        else:
            assert result["variant"] == "dated_tiles"


@pytest.mark.parametrize("position", range(3))
@pytest.mark.parametrize("chance", [0.0, 0.002, 0.06])
def test_settled_no_is_not_a_small_open_chance(monkeypatch, position, chance):
    bundle, container = dated_roundup(
        monkeypatch,
        (0.06, 0.08, 0.18),
        dates=tuple("By " + d for d in DATES),
        first_price=(position, chance),
    )
    for extra in (None, container):
        result = first_report_card(bundle, extra)
        if chance == 0:
            assert not result["fits"] and result["kit_card"]["fallback_today"]
        else:
            assert result["variant"] == "dated_tiles"


@pytest.mark.parametrize("src", ["feed", "page"])
def test_settlement_evidence_overrides_a_stale_positive_price(monkeypatch, src):
    bundle, container = dated_roundup(monkeypatch, (0.06, 0.08, 0.18))
    if src == "feed":
        card = bundle["data"]["items"][0]["data"]
    else:
        card = container["sections"][0]["members"][0]["card"]
    card["top_outcomes"][0].update(resolution_source="api_settlement", is_winner=False)
    assert not first_report_card(bundle, container)["fits"]


@pytest.mark.parametrize("settled", [False, True])
def test_open_percentage_stack_survives_the_odds_floor(settled):
    bundle, container = leaders_roundup(with_ids=True)
    rows = []
    for i, chance in enumerate((0.998, 0.002, 0.34)):
        for market in (
            bundle["data"]["items"][i]["data"],
            container["sections"][0]["members"][i]["card"],
        ):
            top = market["top_outcomes"][0]
            top.update(probability=chance, rendered_percent=(99, 1, 34)[i])
            if settled and i == 1:
                top.update(is_winner=False, resolution_source="api_settlement")
        rows.append(
            {
                "market_id": market["id"],
                "outcome_id": top["id"],
                "name": top["name"],
                "art": Pictures().resolve(top["name"]),
                "probability": chance,
                "rendered_percent": top["rendered_percent"],
                "unfloored_percent": (100, 0, 34)[i],
            }
        )
    bundle["data"]["roundup"]["machinery_card"] = {
        "form_id": "benchmark_strip",
        "rows": rows,
    }
    result = first_report_card(bundle, container)
    if settled:
        assert not result["fits"]
    else:
        assert result["variant"] == "casting_sheet"


@pytest.mark.parametrize("kind", ["markets", "market_history"])
@pytest.mark.parametrize("copy", ["feed", "page"])
@pytest.mark.parametrize("bank", ["top_outcomes", "outcomes"])
@pytest.mark.parametrize("position", range(3))
def test_projected_binary_loss_closes_both_sides(monkeypatch, kind, copy, bank, position):
    bundle, container = history_roundup(monkeypatch, position, 0.08, True, kind=kind)
    assert first_report_card(bundle, container)["variant"] == "one_in_n"
    cards = (
        [it["data"] for it in bundle["data"]["items"]]
        if copy == "feed"
        else [m["card"] for m in container["sections"][0]["members"]]
    )
    card = next(c for c in cards if c["id"] == position + 1)
    card[bank] = deepcopy(card["top_outcomes"])
    other = next(o for o in card[bank] if o["name"] == "No")
    if bank == "outcomes":
        # This copy only knows the ID and result. The other copy has the labels.
        del card["top_outcomes"]
        card[bank] = [other]
        del other["name"]
    other.update(is_winner=False, resolution_source="api_settlement")
    # The quote can lag the result, then refresh to zero.
    assert not first_report_card(bundle, container)["fits"]
    other.update(probability=0.0, rendered_percent=0, unfloored_percent=0)
    assert not first_report_card(bundle, container)["fits"]


@pytest.mark.parametrize("exclusive", [False, True])
def test_one_field_loss_does_not_decide_the_remaining_contenders(monkeypatch, exclusive):
    bundle, container = produced_odds(monkeypatch, field=True, position=0, price=0.08)
    card = bundle["data"]["items"][0]["data"]
    card["mutually_exclusive"] = exclusive
    card["top_outcomes"][1].update(is_winner=False, resolution_source="api_settlement")
    assert first_report_card(bundle, container)["variant"] == "one_in_n"


@pytest.mark.parametrize("lost", [0, 1])
@pytest.mark.parametrize("kind", ["markets", "market_history"])
def test_producer_cannot_switch_to_other_side_after_binary_loss(monkeypatch, kind, lost):
    bundle, container = history_roundup(monkeypatch, 0, 0.08, False, kind=kind, lost=lost)
    for extra in (None, container):
        result = first_report_card(bundle, extra)
        assert not result["fits"] and result["kit_card"]["fallback_today"]


def formatted_markets(monkeypatch, markets, query):
    """Exercise the ordinary snapshot formatter with invented detail rows and no DB."""
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, MagicMock

    from app.routes import futures
    from app.utils.container_machinery import _load_snapshot_from_db

    fields = []
    for market in markets:
        outcomes = [
            SimpleNamespace(**o, current_probability=o["probability"])
            for o in market["top_outcomes"]
        ]
        fields.append(
            SimpleNamespace(
                **market,
                outcomes=outcomes,
                source="kalshi",
                volume=10,
                image_url=None,
                llm_sport_category="other",
            )
        )
    index, rows, history = MagicMock(), MagicMock(), MagicMock()
    index.all.return_value = [(f.id, f.name, f.volume) for f in fields]
    rows.unique.return_value.scalars.return_value.all.return_value = fields
    history.all.return_value = []
    db = SimpleNamespace(execute=AsyncMock(side_effect=[index, rows, history]))
    detail = MagicMock(side_effect=lambda fm, *a, **kw: {"outcomes": fm.top_outcomes})
    with monkeypatch.context() as patch:
        patch.setattr(futures, "_format_market_detail", detail)
        patch.setattr(futures, "_apply_verified_title_to_detail", lambda *a, **kw: None)
        for fn, result in (
            ("_resolve_verified_title", None),
            ("_fleet_newest_observation", None),
            ("out_legs_by_market", {}),
            ("withheld_price_outcome_ids_for_markets", {}),
        ):
            patch.setattr(futures, fn, AsyncMock(return_value=result))
        definition = {"rule": {"sections": [{"key": "votes", "atom_query": query}]}}
        snapshot = asyncio.run(_load_snapshot_from_db(db, definition, NOW))
    assert detail.call_count == len(fields) == len(snapshot["markets"])
    return snapshot["markets"]


@pytest.mark.parametrize("position", range(3))
@pytest.mark.parametrize("price", [0.0, 0.002, 0.06])
def test_real_snapshot_dates_keep_only_open_chances(monkeypatch, position, price):
    bundle, container = dated_roundup(
        monkeypatch,
        (0.06, 0.08, 0.18),
        dates=tuple("By " + d for d in DATES),
        first_price=(position, price),
        formatted=True,
    )
    for b, c in ((bundle, None), (bundle, container), (None, container)):
        result = render(b, c)
        if price:
            assert result["variant"] == "dated_tiles"
        else:
            assert not result["fits"]


def vote_roundup(monkeypatch, prices, *, reverse=True, winner=None, formatted=False):
    markets = []
    for i, price in enumerate(prices):
        name = ("Birch", "Spruce", "Ash", "Elm", "Maple")[i]
        rows = [
            {
                "id": 100 * i + j + 11,
                "name": side,
                "probability": p,
                "is_winner": winner == (i, j),
            }
            for j, (side, p) in enumerate((("Yes", price), ("No", 1 - price)))
        ]
        markets.append(
            {
                "id": i + 1,
                "name": f"Will the {name} vote pass?",
                "status": "open",
                "mutually_exclusive": True,
                "resolution_date": "2001-02-01T12:00:00Z",
                "top_outcomes": rows[::-1] if reverse else rows,
            }
        )
    query = {
        "kind": "markets",
        "shape": "any",
        "min_items": 3,
        "max_items": 5,
        "max_outcomes": 3,
        "order_by": "movement_desc",
    }
    if formatted:
        markets = formatted_markets(monkeypatch, markets, query)
    return project_markets(monkeypatch, markets, query)


@pytest.mark.parametrize("price", [0.0051, 0.006, 0.0099, 0.32])
@pytest.mark.parametrize("position", range(3))
@pytest.mark.parametrize("reverse", [True, False])
def test_countdown_quotes_the_event_in_both_orders(monkeypatch, price, position, reverse):
    prices = [0.06, 0.08, 0.18]
    prices[position] = price
    bundle, container = vote_roundup(monkeypatch, prices, reverse=reverse, formatted=True)
    for extra in (None, container):
        result = first_report_card(bundle, extra)
        assert result["variant"] == "countdown"
        shown = result["kit_card"]["body"]["items"]
        assert len(shown) == 3
        for name, p in zip(("Birch", "Spruce", "Ash"), prices, strict=True):
            marks = next(row["marks"] for row in shown if name in str(row["marks"]))
            assert marks[-1]["value"] == round(100 * p)


@pytest.mark.parametrize("price", [0.006, 0.0099])
@pytest.mark.parametrize("side", [0, 1])
def test_countdown_checks_beyond_the_three_projected_rows(monkeypatch, price, side):
    bundle, container = vote_roundup(
        monkeypatch, [price, 0.08, 0.18, 0.005], winner=(3, side), formatted=True
    )
    for extra in (None, container):
        assert not first_report_card(bundle, extra)["fits"]


@pytest.mark.parametrize("fault", ["wrapper", "deadline", "winner", "endpoint", "settled"])
def test_fourth_countdown_row_respects_the_collection_copy(monkeypatch, fault):
    bundle, container = vote_roundup(monkeypatch, [0.006, 0.08, 0.18, 0.005])
    feed = first_report_card(bundle, None)
    assert feed["variant"] == "countdown"
    fourth = feed["kit_card"]["body"]["items"][3]["marks"]
    assert "Elm" in str(fourth)
    assert fourth[-1]["value"] == 1
    member = next(m for m in container["sections"][0]["members"] if m["id"] == 4)
    card = member["card"]
    if fault == "wrapper":
        member["is_settled"] = True
    elif fault == "deadline":
        card["resolution_date"] = "2000-12-01T00:00:00Z"
    elif fault == "winner":
        card["top_outcomes"][0]["is_winner"] = True
    elif fault == "endpoint":
        card["top_outcomes"][1]["probability"] = 0.0
    else:
        card["outcomes"] = [{"id": 312, "resolution_source": "api_settlement"}]
    assert not first_report_card(bundle, container)["fits"]


@pytest.mark.parametrize("names", [("No",), ("No", "No"), ("Copper", "Bamboo")])
def test_countdown_will_not_guess_the_affirmative_side(monkeypatch, names):
    bundle, container = vote_roundup(monkeypatch, [0.006, 0.08, 0.18])
    market = bundle["data"]["items"][0]["data"]
    market["top_outcomes"] = [
        dict(row, name=name) for row, name in zip(market["top_outcomes"], names)
    ]
    assert not first_report_card(bundle, container)["fits"]


def test_undisplayed_fifth_binary_does_not_settle_the_countdown(monkeypatch):
    bundle, container = vote_roundup(
        monkeypatch, [0.006, 0.08, 0.18, 0.005, 0.003], winner=(4, 0)
    )
    result = first_report_card(bundle, container)
    assert result["variant"] == "countdown"
    assert "Maple" not in str(result["kit_card"])


@pytest.mark.parametrize("price", [0, 1])
def test_only_displayed_field_endpoints_block_the_card(monkeypatch, price):
    bundle, container = produced_odds(monkeypatch, field=True, position=1, price=0.08)
    card = bundle["data"]["items"][0]["data"]
    hidden = card["top_outcomes"][-1]
    hidden["probability"] = 0
    assert first_report_card(bundle, container)["variant"] == "one_in_n"
    card["top_outcomes"][0]["probability"] = price
    assert not first_report_card(bundle, container)["fits"]


@pytest.mark.parametrize("position", range(3))
@pytest.mark.parametrize("day", range(3))
@pytest.mark.parametrize(
    ("source", "decided"),
    [
        ("api_settlement", True),
        ("clob_authoritative", True),
        ("clean_resolution", True),
        ("ungradeable_result", False),
        (None, False),
    ],
)
def test_date_verdict_and_retraction_before_projection(monkeypatch, position, day, source, decided):
    # Keep the previous positive price. Only the result source distinguishes
    # this outcome from a still-open date or a retracted grade.
    bundle, container = dated_roundup(
        monkeypatch,
        (0.06, 0.08, 0.18),
        dates=tuple("By " + d for d in DATES),
        verdict=(position, day, source),
    )
    for b, c in ((bundle, None), (bundle, container), (None, container)):
        result = render(b, c)
        if decided:
            assert not result["fits"] and result["kit_card"]["fallback_today"]
        else:
            assert result["variant"] == "dated_tiles"


@pytest.mark.parametrize("dated", [False, True])
@pytest.mark.parametrize("preview", [False, True])
def test_preview_field_matches_raw_venue_half_point(dated, preview):
    bundle = grouped(dated)
    data = bundle["data"]
    quote = data["items"][0]["data"]["top_outcomes"][1]
    quote["probability"] = 0.565
    if preview:
        data["roundup"] = {"machinery_card": {"title": None, "subtitle": None}}
        quote.update(rendered_percent=57, unfloored_percent=57)
    original = deepcopy(bundle)
    card = render(bundle)["kit_card"]
    assert bundle == original
    assert card["variant"] == ("dated_tiles" if dated else "casting_sheet")
    assert "57%" in str(card["body"]) and "56%" not in str(card["body"])


@pytest.mark.parametrize("dated", [False, True])
@pytest.mark.parametrize("field", ["rendered_percent", "unfloored_percent"])
@pytest.mark.parametrize("bad", [56, 58, 57.0, True, None])
def test_preview_field_conflicting_percent_keeps_today(dated, field, bad):
    bundle = grouped(dated)
    data = bundle["data"]
    data["roundup"] = {"machinery_card": {"title": None, "subtitle": None}}
    quote = data["items"][0]["data"]["top_outcomes"][1]
    quote.update(probability=0.565, rendered_percent=57, unfloored_percent=57)
    quote[field] = bad
    assert not render(bundle)["fits"]


@pytest.mark.parametrize("authored", [{"title": "Finalists"}, {"subtitle": "Cup"}, {"rows": []}])
def test_preview_field_keeps_authored_presentation(authored):
    bundle = grouped()
    bundle["data"]["roundup"] = {"machinery_card": {"title": None, "subtitle": None, **authored}}
    assert not render(bundle)["fits"]


@pytest.mark.parametrize("fault", ["parent", "member", "winner", "zero", "one"])
def test_preview_field_placeholder_still_needs_open_quotes(fault):
    bundle = grouped()
    data = bundle["data"]
    data["roundup"] = {"machinery_card": {"title": None, "subtitle": None}}
    parent, member = (item["data"] for item in data["items"])
    quote = parent["top_outcomes"][1]
    if fault in ("parent", "member"):
        (parent if fault == "parent" else member)["status"] = "closed"
    elif fault == "winner":
        quote["is_winner"] = True
    else:
        quote["probability"] = 0 if fault == "zero" else 1
    assert not render(bundle)["fits"]


def test_sourced_portraits_require_the_full_name_and_keep_their_own_picture():
    import json

    from app.utils.container_machinery import (
        _VERIFIED_ART_PATH,
        SubjectArtResolver,
        art_subject_mismatch_reason,
    )

    entries = json.loads(_VERIFIED_ART_PATH.read_text(encoding="utf-8"))["entries"]
    portraits = [
        entry
        for entry in entries
        if entry.get("tmdb_person_id") and entry.get("source_page")
    ]
    assert len(portraits) >= 4
    resolver = SubjectArtResolver()
    for entry in portraits:
        assert entry["source_page"] == (
            f"https://www.themoviedb.org/person/{entry['tmdb_person_id']}"
        )
        assert entry["credit"] == "TMDB"
        assert entry["url"].startswith("https://image.tmdb.org/t/p/")
        for alias in entry["aliases"]:
            art = resolver.resolve(alias)
            assert art["url"] == entry["url"]
            assert art_subject_mismatch_reason([alias], art, resolver=resolver) is None
            surname = alias.split()[-1]
            for wrong in (surname, f"Inventedrelative {surname}"):
                assert resolver.resolve(wrong).get("url") != art["url"]
                assert art_subject_mismatch_reason([wrong], art, resolver=resolver)

    bundle = grouped()
    outcomes = bundle["data"]["items"][0]["data"]["top_outcomes"]
    for row, entry in zip(outcomes, portraits[:3], strict=True):
        row["name"] = entry["aliases"][0]
    card = render(bundle, resolver=resolver)["kit_card"]
    assert card["variant"] == "casting_sheet"
    pictures = [
        mark["url"]
        for item in card["body"]["items"]
        for mark in item["marks"]
        if mark["mark"] == "picture"
    ]
    assert pictures == [entry["url"] for entry in reversed(portraits[:3])]
    outcomes[0]["name"] = "Inventedrelative " + outcomes[0]["name"].split()[-1]
    assert not render(bundle, resolver=resolver)["fits"]
