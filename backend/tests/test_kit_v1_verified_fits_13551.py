"""Invented grouped fields, venue-level duplicates and out-of-range scales."""

from datetime import UTC, datetime
from itertools import permutations

import pytest
from app.utils.kit_v1_set_builder import build_kit_card_for_real_set
from app.utils.kit_v1_spec import validate_kit_v1_card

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


def test_shared_scale_expands_beyond_old_ceiling_without_inventing_a_year():
    members = [
        {
            "type": "market",
            "card": {
                "name": f'"{name}" opening weekend box office',
                "top_outcomes": [
                    {"name": band, "probability": p}
                    for band, p in (
                        ("480M-530M", 0.55),
                        ("530M+", 0.3),
                        ("<480M", 0.15),
                    )
                ],
            },
        }
        for name in NAMES[:2]
    ]
    result = render(None, {"sections": [{"members": members}]})
    assert result["variant"] == "shared_scale"
    assert "2026" not in result["common_headline"]
    scale = result["kit_card"]["body"]["scale"]
    assert scale["max"] == scale["ticks"][-1]["x"] >= 530
