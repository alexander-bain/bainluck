"""Invented rank markets with leaders beyond the visible rows."""

from datetime import UTC, datetime
from itertools import permutations

import pytest

from app.routes import discover_comparisons as feed
from app.utils.discover_podium import build_podium_cards


def fields():
    columns = [
        [0.35, 0.20, 0.15, 0.12, 0.09, 0.06, 0.03],
        [0.05, 0.05, 0.05, 0.05, 0.05, 0.05, 0.70],
        [0.15, 0.12, 0.10, 0.09, 0.35, 0.10, 0.09],
    ]
    return [
        {
            "id": i,
            "name": f"Spotify US weekly song #{i}",
            "status": "open",
            "source": "mock",
            "category": "music",
            "market_type": "field",
            "mutually_exclusive": True,
            "resolution_date": datetime(2019, 5, 1, tzinfo=UTC),
            "outcomes": [
                {"id": 10 * i + j, "name": name, "current_probability": p}
                for j, (name, p) in enumerate(zip("ABCDEFG", prices, strict=True))
            ],
        }
        for i, prices in enumerate(columns, 1)
    ]


def matrix(rows):
    (card,) = build_podium_cards(rows, as_of=datetime(2019, 4, 1, tzinfo=UTC))["cards"]
    return card


@pytest.mark.parametrize("label", ["G", "Other", "Separate outcome"])
def test_top_six_do_not_define_the_field_highs(label):
    rows = fields()
    rows[1]["outcomes"][-1]["name"] = label
    for order in permutations(rows):
        card = matrix(order)
        assert [r["name"] for r in card["rows"]] == list("ABCDEF")
        assert card["field_highs"] == [0.35, 0.70, 0.35]
        assert max(r["probabilities"][1] for r in card["rows"]) == 0.05
        assert card["rows"][0]["outcome_ids"] == ["10", "20", "30"]


def test_expired_second_place_leg_cannot_lead():
    rows = fields()
    rows[1]["outcomes"][-1]["status"] = "closed"
    assert matrix(rows)["field_highs"] == [0.35, 0.05, 0.35]


def test_exact_agent_marks_stay_on_their_own_rows(monkeypatch):
    origin = "https://thumb.wikimedia.org/wikipedia/commons/thumb/"
    good = {"kind": "organization", "url": origin + "sample.png"}
    wrong = {"kind": "organization", "url": origin + "different.png"}
    entries = {
        "key:openai-inc": good,
        "openai": good,
        "key:anthropic-pbc": wrong,
        "anthropic": good,
    }
    monkeypatch.setattr(feed, "_load_verified_register", lambda: entries)
    rows = [{"name": name} for name in ("OpenAI", "OpenAI Labs", "Anthropic", "Other")]
    feed._agent_marks(rows)
    assert [r.get("logo_url") for r in rows] == [good["url"], None, None, None]
    for bad in [{"kind": "person"}, {"url": "https://example.org/logo.png"}]:
        row = {"name": "OpenAI"}
        entries["openai"] = entries["key:openai-inc"] = {**good, **bad}
        feed._agent_marks([row])
        assert "logo_url" not in row


@pytest.mark.parametrize("agent_chart", [True, False])
def test_feed_never_lends_an_agent_logo_to_a_song(monkeypatch, agent_chart):
    mark = {
        "kind": "organization",
        "url": "https://thumb.wikimedia.org/wikipedia/commons/thumb/example.png",
    }
    monkeypatch.setattr(
        feed,
        "_load_verified_register",
        lambda: {"key:openai-inc": mark, "openai": mark},
    )
    now = datetime(2019, 4, 1, tzinfo=UTC)
    quotes = []
    titles = (
        "Which company has the best AI agent",
        "Second-best AI agent lab",
        "Third-best AI agent lab",
    )
    for row, title in zip(fields(), titles, strict=True):
        if agent_chart:
            row.update(name=title + " end of April?", category="tech")
        outcomes = row.pop("outcomes")
        outcomes[0]["name"] = "OpenAI"
        for outcome in outcomes:
            quotes.append(
                dict(
                    row,
                    source="polymarket",
                    expiration_time=None,
                    is_winner=False,
                    resolution_source=None,
                    last_updated=now,
                    outcome_id=outcome["id"],
                    outcome_name=outcome["name"],
                    current_probability=outcome["current_probability"],
                    current_yes_bid=None,
                    current_yes_ask=None,
                )
            )
    (card,) = feed._cards(quotes, now)
    assert card["rows"][0]["name"] == "OpenAI"
    assert card["rows"][0].get("logo_url") == (mark["url"] if agent_chart else None)
