"""How many new players come back the next day, by first link and how far they got (#15273)."""

from __future__ import annotations

from datetime import datetime, timezone
from unittest.mock import patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.routes import guess_first_day, guess_funnel
from app.services import get_db_rw
from app.services.durable_snapshots import STATUS_CAS_MISS
from app.utils.durable_state import EnvelopeRead

URL = "/api/guess/funnel/first-day"
FIRST_DAY = "2025-06-15"
ON_FIRST_DAY = datetime(2025, 6, 15, 20, 0, tzinfo=timezone.utc)  # 1:00 PM PT
NEXT_DAY = datetime(2025, 6, 16, 20, 0, tzinfo=timezone.utc)
AD = {
    "utm_source": "Meta",
    "utm_medium": "paid_social",
    "utm_campaign": "made_up",
    "utm_content": "ad_a",
}


class _Store:
    """The durable table in memory, with the generation check the real one makes."""

    def __init__(self):
        self.held = {}
        self.misses = 0
        self.read_status = None

    async def read(self, _db, identity, **_kwargs):
        if self.read_status is not None:
            return EnvelopeRead(status=self.read_status, tier="durable", envelope=self.held.get(identity))
        envelope = self.held.get(identity)
        return EnvelopeRead(
            status="ok" if envelope else "missing", tier="durable", envelope=envelope
        )

    async def publish(self, _db, envelope, *, expected_generation):
        current = self.held.get(envelope.identity)
        if self.misses > 0 or (current.generation if current else None) != expected_generation:
            self.misses = max(0, self.misses - 1)
            return {"status": STATUS_CAS_MISS}
        self.held[envelope.identity] = envelope
        return {"status": "ok"}


@pytest.fixture
def store():
    return _Store()


@pytest.fixture
def send(store):
    app = FastAPI()
    app.include_router(guess_first_day.router)

    async def _db():
        yield object()

    app.dependency_overrides[get_db_rw] = _db
    client = TestClient(app)

    def _send(event, *, now=ON_FIRST_DAY, tags=AD, first_day=FIRST_DAY, **extra):
        with patch.object(guess_funnel, "_now_utc", return_value=now), \
             patch.object(guess_first_day, "read_snapshot", side_effect=store.read), \
             patch.object(guess_first_day, "publish_cas_snapshot", side_effect=store.publish):
            return client.post(URL, json={"event": event, "first_day": first_day, **tags, **extra})

    return _send


def _rows(store):
    return {key: envelope.payload["rows"] for key, envelope in store.held.items()}


def test_a_return_is_stored_with_the_first_day_and_first_link(store, send, caplog):
    with caplog.at_level("INFO", logger=guess_first_day.logger.name):
        for event in ("visit", "visit", "card_1", "card_5"):
            assert send(event).status_code == 202
        assert send("back_card_5", now=NEXT_DAY).status_code == 202

    assert _rows(store) == {
        "guess-first-day-group:2025-06-15": {
            "meta|paid_social|made_up|ad_a": {"visit": 2, "card_1": 1, "card_5": 1, "back_card_5": 1}
        }
    }
    lines = [
        r.getMessage() for r in caplog.records if r.getMessage().startswith("guess_first_day_group ")
    ]
    assert len(lines) == 5
    assert lines[-1] == (
        "guess_first_day_group first_day=2025-06-15 utm_source=meta utm_medium=paid_social "
        "utm_campaign=made_up utm_content=ad_a event=back_card_5 visit=2 card_1=1 card_5=1 "
        "finish=0 back_visit=0 back_card_1=0 back_card_5=1 back_finish=0"
    )


def test_links_keep_their_own_rows_and_unsafe_tags_are_dropped(store, send):
    send("visit")
    send("visit", tags={"utm_source": "share", "utm_content": "one_question"})
    send("visit", tags={"utm_source": "person@example.test", "utm_content": "<script>"})
    assert _rows(store)["guess-first-day-group:2025-06-15"] == {
        "meta|paid_social|made_up|ad_a": {"visit": 1},
        "share|none|none|one_question": {"visit": 1},
        "direct|none|none|none": {"visit": 1},
    }


@pytest.mark.parametrize(
    "extra",
    [
        {"user_id": 7},
        {"device_id": "abc"},
        {"device_class": "mobile"},
        {"answer": 1},
        {"event": "back"},
        {"first_day": "2025-06-12"},
        {"first_day": "2025-06-17"},
    ],
)
def test_anything_else_is_refused(store, send, extra):
    body = {"event": "visit", "first_day": FIRST_DAY, **extra}
    event = body.pop("event")
    first_day = body.pop("first_day")
    assert send(event, first_day=first_day, **body).status_code == 422
    assert store.held == {}


def test_a_lost_race_is_tried_again_and_an_unreadable_day_is_left_alone(store, send):
    send("visit")
    store.misses = 2
    assert send("visit").status_code == 202
    before = _rows(store)
    assert before["guess-first-day-group:2025-06-15"]["meta|paid_social|made_up|ad_a"] == {"visit": 2}

    for status in ("unavailable", "corrupt"):
        store.read_status = status
        assert send("visit").status_code == 503
    assert _rows(store) == before


def test_made_up_links_cannot_grow_a_day_without_end():
    payload = None
    for i in range(guess_first_day.MAX_LINKS_PER_DAY + 5):
        payload, key = guess_first_day.add_count(payload, key=f"x|none|none|spam_{i}", event="visit")
    assert key == "other|other|other|other"
    assert payload["rows"][key] == {"visit": 5}
    assert len(payload["rows"]) == guess_first_day.MAX_LINKS_PER_DAY + 1
    # A link that already has a row still counts on it.
    payload, key = guess_first_day.add_count(payload, key="x|none|none|spam_0", event="back_visit")
    assert payload["rows"][key] == {"visit": 1, "back_visit": 1}


def test_the_app_serves_the_route():
    from app.main import app

    assert any(getattr(route, "path", None) == URL for route in app.routes)
