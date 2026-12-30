"""What the five-card score may say about tomorrow's first card (#15273)."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from app.routes import guess_tomorrow as route
from app.services import get_db
from app.utils import guess_daily_writer as writer
from app.utils import guess_tomorrow as tomorrow

NOW = datetime(2025, 3, 1, 18, 0, tzinfo=timezone.utc)  # 10:00 AM PT
TODAY, NEXT = date(2025, 3, 1), date(2025, 3, 2)
BOSTON, COSTCO = 52755546, 112833
URL = "/api/guess/tomorrow"
LINE = "A Boston team wins a title, or Costco's hot dog combo costs more"


def _card(short: str = LINE) -> dict:
    return {
        "kind": "versus",
        "topic": "Sports",
        "emoji": "🏆",
        "prompt": "Which is more likely?",
        "short": short,
        "context": "Boston has until June 30, 2030. Costco has until December 31, 2029.",
        "options": [
            {
                "market_id": BOSTON,
                "outcome_name": "1+ championships",
                "label": "A Boston team wins a championship before July 2030",
                "short": "Boston wins a title",
                "emoji": "🏆",
            },
            {
                "market_id": COSTCO,
                "outcome_name": "Before 2030",
                "label": "Costco's $1.50 hot dog combo costs more before 2030",
                "short": "Costco hot dog costs more",
                "emoji": "🌭",
            },
        ],
    }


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
                "last_updated": (NOW - timedelta(hours=1)).isoformat(),
            }
        ],
    }


def _draft(card, status="draft"):
    entry = {"step_cards": {"easy": [card]}} if card else None
    return SimpleNamespace(pack_json={"status": status, "draft_day_entry": entry, "cards": []})


@pytest.fixture
def site(monkeypatch):
    """The site as it stands: tomorrow's set, the picked cards, live prices and earlier days."""
    played = writer._PlayedFingerprints({"todays card": TODAY})
    held = {
        "now": NOW,
        "clock": 1000.0,
        "edition": None,
        "leads": {NEXT: {**_card(), "event_dates": {str(BOSTON): "2030-06-30", str(COSTCO): "2029-12-31"}}},
        "schedule": {"days": {}},
        "markets": {
            BOSTON: _market(
                BOSTON, "Boston Sports: Championships before Jul 1, 2030", "1+ championships", 0.5,
                "2030-07-01T03:59:00+00:00",
            ),
            COSTCO: _market(
                COSTCO, "Costco raises hot dog combo price?", "Before 2030", 0.26,
                "2030-01-02T04:59:00+00:00",
            ),
        },
        "played": played,
        "reads": 0,
        "histories": 0,
    }

    async def _load(_db, market_ids):
        held["reads"] += 1
        return {mid: held["markets"][mid] for mid in market_ids if mid in held["markets"]}

    async def _collect(_db, day):
        held["histories"] += 1
        return held["played"]

    class _Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return held["now"]

    monkeypatch.setattr(tomorrow, "load_site_market_details", _load)
    monkeypatch.setattr(tomorrow, "load_daily_lead_questions", lambda: held["leads"])
    monkeypatch.setattr(tomorrow, "load_daily_schedule", lambda: held["schedule"])
    monkeypatch.setattr(tomorrow, "monotonic", lambda: held["clock"])
    monkeypatch.setattr(tomorrow, "_kept", None)
    monkeypatch.setattr(tomorrow, "_played", None)
    monkeypatch.setattr(writer, "collect_all_played_fingerprints", _collect)
    monkeypatch.setattr(route, "datetime", _Clock)
    return held


@pytest.fixture
def ask(site):
    app = FastAPI()
    app.include_router(route.router)

    class _Db:
        async def scalar(self, _query):
            return site["edition"]

    async def _db():
        yield _Db()

    app.dependency_overrides[get_db] = _db
    client = TestClient(app)

    def _ask():
        response = client.get(URL)
        return response.json() if response.status_code == 200 else response.status_code

    return _ask


def test_before_the_set_is_written_it_is_the_picked_card(ask):
    # One line and the day: no percentage, and nothing about which side is ahead.
    assert ask() == {"day": "2025-03-02", "short": LINE}


def _another_pair() -> dict:
    card = _card("A pair nobody has seen yet")
    card["options"][0] = {**card["options"][0], "market_id": 7}
    return card


def test_once_the_set_is_written_it_still_has_to_lead(ask, site):
    site["edition"] = _draft(_card("Reworded by the writer"))
    # The words are the published ones, whatever the written set holds.
    assert ask() == {"day": "2025-03-02", "short": LINE}


@pytest.mark.parametrize(
    "edition",
    [
        _draft(_another_pair()),  # the picked card was passed over
        _draft(None),  # the writer failed, so the stock will fill the day
        _draft(_card(), status="frozen"),
    ],
)
def test_a_written_set_that_another_card_leads_says_nothing(ask, site, edition):
    site["edition"] = edition
    assert ask() == 404


def test_nothing_from_the_written_set_is_ever_given_out(ask, site):
    """The route is open to anyone, so without a published card it has nothing to say."""
    site["leads"] = {}
    site["edition"] = _draft(_another_pair())
    assert ask() == 404


def test_no_picked_card_or_a_scheduled_day_says_nothing(ask, site):
    site["schedule"] = {"days": {"2025-03-02": {}}}
    assert ask() == 404
    site["schedule"], site["leads"] = {"days": {}}, {}
    site["clock"] += tomorrow.KEPT_SECONDS
    assert ask() == 404


def test_a_story_from_the_last_week_is_skipped_as_the_writer_skips_it(ask, site):
    site["played"].recent_clusters = frozenset({f"market:{COSTCO}"})
    assert ask() == 404


def test_a_card_played_on_any_earlier_day_says_nothing(ask, site):
    site["played"][writer.card_claim_fingerprint(_card())] = date(2024, 11, 5)
    assert ask() == 404


def test_it_waits_until_todays_set_is_locked(ask, site):
    site["played"].clear()
    assert ask() == 404
    # That answer isn't kept for the day.
    site["played"]["todays card"] = TODAY
    site["clock"] += tomorrow.KEPT_SECONDS
    assert ask() != 404


@pytest.mark.parametrize("written", [False, True])
@pytest.mark.parametrize(("costco", "said"), [(0.38, True), (0.39, False), (0.42, False)])
def test_a_pair_close_to_being_dropped_says_nothing(ask, site, written, costco, said):
    if written:
        site["edition"] = _draft(_card())
    site["markets"][COSTCO]["outcomes"][0]["probability"] = costco
    assert (ask() != 404) is said


def test_a_settled_side_says_nothing(ask, site):
    site["markets"][BOSTON]["outcomes"][0]["is_winner"] = True
    assert ask() == 404


def test_it_is_read_once_in_five_minutes_and_earlier_days_once_a_day(ask, site):
    for _ in range(3):
        assert ask() != 404
    assert (site["reads"], site["histories"]) == (1, 1)
    site["clock"] += tomorrow.KEPT_SECONDS
    assert ask() != 404
    assert (site["reads"], site["histories"]) == (2, 1)


def test_the_day_turns_over_at_midnight_pacific(ask, site):
    site["now"] = datetime(2025, 3, 2, 7, 59, tzinfo=timezone.utc)
    assert ask()["day"] == "2025-03-02"
    # A minute later it is about March 3, which has no picked card. Nothing kept is handed on.
    site["now"] = datetime(2025, 3, 2, 8, 0, tzinfo=timezone.utc)
    assert ask() == 404


def test_the_app_serves_the_route():
    from app.main import app

    assert any(getattr(served, "path", None) == URL for served in app.routes)
