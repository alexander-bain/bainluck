"""Only recognized quarterly company revenue contracts get these marks."""

import time
from datetime import UTC, datetime, timedelta

import pytest

from app.routes import discover_comparisons as feed

ISSUERS = {
    "Amazon": ("AMZN", "quarterly-revenue-amzn", "Amazon_icon"),
    "Broadcom": ("AVGO", "quarterly-revenue-avgo", "Broadcom_logo_"),
    "Microsoft": ("MSFT", "quarterly-revenue-msft", "Microsoft_logo_"),
    "Meta": ("META", "quarterly-revenue-meta", "Meta_Platforms_logo"),
}


@pytest.fixture
def now(monkeypatch):
    stamp = datetime(2030, 4, 1, tzinfo=UTC).timestamp()
    monkeypatch.setattr(time, "time", lambda: stamp)
    return datetime.fromtimestamp(time.time(), UTC)


def quotes(now):
    for i, (name, (ticker, _, _)) in enumerate(ISSUERS.items(), 1):
        series = f"KX{ticker}REV-30Q1"
        for n, price in [(20, 0.91), (30, 0.62), (40, 0.21)]:
            yield dict(
                id=i,
                external_id=series,
                name=f"{name} revenue in Q1 2030",
                source="kalshi",
                category="economics",
                market_type="quantity",
                mutually_exclusive=False,
                status="open",
                resolution_date=now + timedelta(days=2),
                expiration_time=None,
                outcome_id=i * 100 + n,
                outcome_name=f"Above ${n}B",
                outcome_external_id=series + f"-{n}",
                current_probability=price,
                current_yes_bid=price - 0.01,
                current_yes_ask=price + 0.01,
                is_winner=False,
                resolution_source=None,
                last_updated=now - timedelta(hours=1),
            )


def test_logos_stay_with_issuers_and_add_no_title_aliases(now):
    register = feed._load_verified_register()
    rows = list(quotes(now))
    (card,) = feed._cards(rows[::-1], now)
    assert card["measure"] == "revenue"
    assert len(card["rows"]) == 4
    for row in card["rows"]:
        _, key, file = ISSUERS[row["name"]]
        record = register["key:" + key]
        assert record["url"] == row.pop("logo_url")
        assert file in record["url"]
        assert record["author"] and record["source_page"] and record["license"]
        assert [k for k, v in register.items() if v is record] == ["key:" + key]

    for r in rows:
        r["external_id"] += "X"
    assert feed._cards(rows, now) == [card]


@pytest.mark.parametrize(
    "change",
    [
        {"name": "Meta AI · revenue in Q1 2030"},
        {"name": "MetaX revenue in Q1 2030"},
        {"external_id": "KXAMZNREV-30Q1"},
        {"external_id": "KXMETAREV-30Q2"},
        {"external_id": "KXMETAREV-29Q1"},
        {"external_id": None},
    ],
)
def test_near_names_and_wrong_contracts_cannot_borrow_logo(change, now):
    rows = list(quotes(now))
    for r in rows:
        if r["id"] == 4:
            r.update(change)
    (card,) = feed._cards(rows, now)
    assert len(card["rows"]) == 4
    assert sum("logo_url" in r for r in card["rows"]) == 3
    assert all("logo_url" not in r for r in card["rows"] if r["market_id"] == "4")


def test_skip_another_venue_or_a_missing_or_untrusted_entry(monkeypatch, now):
    rows = list(quotes(now))
    (card,) = feed._cards(rows, now)
    for r in card["rows"]:
        r.pop("logo_url")
    card["source"] = "polymarket"
    feed._revenue_marks(card, rows[::3])
    assert not any("logo_url" in r for r in card["rows"])

    monkeypatch.setattr(
        feed,
        "_load_verified_register",
        lambda: {
            "key:quarterly-revenue-amzn": {
                "kind": "organization",
                "url": "https://thumb.wikimedia.org.example.com/amazon.png",
            },
        },
    )
    card["source"] = "kalshi"
    assert feed._cards(rows, now) == [card]
