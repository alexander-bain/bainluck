"""The question a paid ad asked, handed to the people who tapped it (#15273)."""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from app.routes import guess_ad_openers as route
from app.services import get_db
from app.utils import guess_ad_openers as openers
from app.utils import guess_daily_writer as writer
from app.utils.guess_daily import LONGEST_LINE, versus_prompt_is_valid

BOSTON, COSTCO = 52755546, 112833
READ_AT = datetime(2025, 3, 1, 18, 0, tzinfo=timezone.utc)


def _market(market_id: int, name: str, outcome: str, probability: float, closes: str) -> dict:
    return {
        "id": market_id,
        "name": name,
        "status": "open",
        "category": "championship",
        "resolution_date": closes,
        "representation": "source",
        "outcomes": [
            {
                "id": market_id * 10,
                "name": outcome,
                "probability": probability,
                "is_winner": False,
                "kalshi_no_bid": False,
                "last_updated": (READ_AT - timedelta(hours=1)).isoformat(),
            }
        ],
    }


def _markets() -> dict[int, dict]:
    return {
        BOSTON: _market(
            BOSTON,
            "Boston Sports: Championships before Jul 1, 2030",
            "1+ championships",
            0.5,
            "2030-07-01T03:59:00+00:00",
        ),
        COSTCO: _market(
            COSTCO,
            "Costco raises hot dog combo price?",
            "Before 2030",
            0.26,
            "2030-01-02T04:59:00+00:00",
        ),
    }


@pytest.fixture
def site(monkeypatch):
    """The site's live markets, and how often they were read."""
    held = {"markets": _markets(), "reads": 0, "clock": 1000.0}

    async def _load(_db, market_ids):
        held["reads"] += 1
        return {mid: held["markets"][mid] for mid in market_ids if mid in held["markets"]}

    class _Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return READ_AT

    monkeypatch.setattr(openers, "load_site_market_details", _load)
    monkeypatch.setattr(openers, "monotonic", lambda: held["clock"])
    monkeypatch.setattr(openers, "_kept", {})
    monkeypatch.setattr(route, "datetime", _Clock)
    return held


@pytest.fixture
def client(site):
    app = FastAPI()
    app.include_router(route.router)

    async def _db():
        yield None

    app.dependency_overrides[get_db] = _db
    return TestClient(app)


def test_the_boston_question_comes_back_at_live_prices(client):
    response = client.get("/api/guess/openers/boston")
    assert response.status_code == 200
    card = response.json()["card"]
    assert card["kind"] == "versus" and card["prompt"] == "Which is more likely?"
    assert [(option["emoji"], option["percent"]) for option in card["options"]] == [
        ("🏆", 50),
        ("🌭", 26),
    ]
    # The notes that only the checks read stay out of the answer.
    assert "event_dates" not in card and "market_id" not in card["options"][0]


def test_a_question_that_cannot_be_asked_is_a_404_and_is_tried_again_soon(client, site):
    site["markets"][BOSTON]["outcomes"][0]["is_winner"] = True
    assert client.get("/api/guess/openers/boston").status_code == 404
    site["markets"] = _markets()
    assert client.get("/api/guess/openers/boston").status_code == 404
    site["clock"] += openers.REFUSED_SECONDS + 1
    assert client.get("/api/guess/openers/boston").status_code == 200


def test_sides_that_drew_level_are_not_asked(client, site):
    site["markets"][COSTCO]["outcomes"][0]["probability"] = 0.47
    assert client.get("/api/guess/openers/boston").status_code == 404


def test_the_markets_are_read_once_in_ten_minutes(client, site):
    for _ in range(3):
        assert client.get("/api/guess/openers/boston").status_code == 200
    assert site["reads"] == 1
    site["clock"] += openers.PLAYABLE_SECONDS + 1
    assert client.get("/api/guess/openers/boston").status_code == 200
    assert site["reads"] == 2


@pytest.mark.parametrize(("name", "status"), [("nowhere", 404), ("Boston!", 422), ("b" * 25, 422)])
def test_a_name_that_is_no_ads_reads_nothing(client, site, name, status):
    assert client.get(f"/api/guess/openers/{name}").status_code == status
    assert site["reads"] == 0


def test_a_missing_or_broken_file_means_no_opener(tmp_path):
    path = tmp_path / "openers.json"
    assert openers.load_ad_openers(path) == {}
    for text in ("{", "[]", '{"openers": []}'):
        path.write_text(text, encoding="utf-8")
        assert openers.load_ad_openers(path) == {}


def test_every_checked_in_opener_is_a_playable_shape():
    checked_in = json.loads(openers.AD_OPENERS_PATH.read_text(encoding="utf-8"))["openers"]
    assert openers.load_ad_openers() == checked_in and checked_in
    for name, card in checked_in.items():
        assert name.isalnum() and name == name.lower() and len(name) <= 24
        assert card["kind"] == "versus" and versus_prompt_is_valid(card["prompt"])
        assert card["topic"] in writer.ALLOWED_TOPICS and card["emoji"] and card["context"]
        assert len(card["short"]) <= LONGEST_LINE
        assert not writer.has_banned_reader_language(f"{card['short']} {card['context']}")
        assert len(card["options"]) == 2
        for option in card["options"]:
            assert (
                option["outcome_name"] and option["label"] and option["short"] and option["emoji"]
            )
            assert not writer.has_banned_reader_language(f"{option['label']} {option['short']}")
        market_ids = {str(option["market_id"]) for option in card["options"]}
        assert len(market_ids) == 2
        for market_id, event_date in card["event_dates"].items():
            assert market_id in market_ids and date.fromisoformat(event_date)
