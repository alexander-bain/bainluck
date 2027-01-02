"""Totals for each version of a screen an ad visitor can be shown (#15273)."""

from __future__ import annotations

from datetime import datetime, timezone
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from app.routes import guess_funnel, guess_versions
from app.services import get_db_rw
from app.services.durable_snapshots import STATUS_CAS_MISS
from app.utils.durable_state import EnvelopeRead

URL = "/api/guess/versions/step"
NOW = datetime(2025, 6, 15, 20, 0, tzinfo=timezone.utc)  # 1:00 PM PT
DAY = "guess-versions:2025-06-15"


class _Store:
    """The durable table in memory, with the generation check the real one makes."""

    def __init__(self):
        self.held = {}
        self.misses = 0
        self.read_status = None
        self.write_status = None

    async def read(self, _db, identity, **_kwargs):
        envelope = self.held.get(identity)
        status = self.read_status or ("ok" if envelope else "missing")
        return EnvelopeRead(status=status, tier="durable", envelope=envelope)

    async def publish(self, _db, envelope, *, expected_generation):
        if self.write_status is not None:
            return {"status": self.write_status}
        current = self.held.get(envelope.identity)
        if self.misses > 0 or (current.generation if current else None) != expected_generation:
            self.misses = max(0, self.misses - 1)
            return {"status": STATUS_CAS_MISS}
        self.held[envelope.identity] = envelope
        return {"status": "ok"}

    def rows(self):
        return self.held[DAY].payload["rows"] if DAY in self.held else {}


@pytest.fixture
def store():
    return _Store()


@pytest.fixture
def send(store):
    app = FastAPI()
    app.include_router(guess_versions.router)

    async def _db():
        yield object()

    app.dependency_overrides[get_db_rw] = _db
    client = TestClient(app)

    def _send(version="a", steps=("landing",), **extra):
        body = {
            "test": "card_one_1",
            "version": version,
            "steps": list(steps),
            "utm_source": "Meta",
            "utm_content": "ad_a",
            **extra,
        }
        with patch.object(guess_funnel, "_now_utc", return_value=NOW), \
             patch.object(guess_versions, "read_snapshot", side_effect=store.read), \
             patch.object(guess_versions, "publish_cas_snapshot", side_effect=store.publish):
            return client.post(URL, json=body)

    return _send


def test_each_version_and_ad_keeps_its_own_totals(store, send, caplog):
    with caplog.at_level("INFO", logger=guess_versions.logger.name):
        assert send("a").status_code == 202
        assert send("b", ["landing", "card_1", "card_1"]).status_code == 202
        assert send("b", ["card_2"]).status_code == 202
        assert send("b", utm_content="ad_b").status_code == 202
        assert send("b", test="after_five_1", steps=["five_card_result"]).status_code == 202
        assert send("b", test="tomorrow_1", steps=["five_card_result"]).status_code == 202
    assert store.rows() == {
        "card_one_1|a|meta|ad_a": {"landing": 1},
        "card_one_1|b|meta|ad_a": {"landing": 1, "card_1": 1, "card_2": 1},
        "card_one_1|b|meta|ad_b": {"landing": 1},
        "after_five_1|b|meta|ad_a": {"five_card_result": 1},
        "tomorrow_1|b|meta|ad_a": {"five_card_result": 1},
    }
    lines = [r.getMessage() for r in caplog.records if r.getMessage().startswith("guess_version_count ")]
    assert len(lines) == 6
    assert lines[2] == (
        "guess_version_count day_pt=2025-06-15 test=card_one_1 version=b utm_source=meta "
        "utm_content=ad_a landing=1 card_1=1 card_2=1 card_3=0 card_4=0 card_5=0 "
        "five_card_result=0 five_card_share=0 card_6=0 card_10=0 card_15_finish=0 "
        "surprise=0 question_share=0 rival_share=0 nudge_due=0 card_1_waited=0"
    )


def test_a_surprise_and_a_card_sent_from_it_are_counted(store, send):
    steps = ["landing", "surprise", "question_share"]
    assert send("b", test="share_2", steps=steps).status_code == 202
    assert send("b", test="share_3", steps=["rival_share"]).status_code == 202
    assert send("b", test="share_4", steps=steps[1:]).status_code == 202
    assert send("b", test="card_one_3", steps=["landing", "nudge_due", "card_1_waited"]).status_code == 202
    assert store.rows() == {
        "share_2|b|meta|ad_a": {step: 1 for step in steps},
        "share_3|b|meta|ad_a": {"rival_share": 1},
        "share_4|b|meta|ad_a": {"surprise": 1, "question_share": 1},
        "card_one_3|b|meta|ad_a": {"landing": 1, "nudge_due": 1, "card_1_waited": 1},
    }


@pytest.mark.parametrize(
    "extra",
    [
        {"user_id": 7},
        {"device_class": "mobile"},
        {"answer": 1},
        {"test": "card_one"},
        {"test": "someones_words_1"},
        {"version": "z"},
        {"steps": []},
        {"steps": ["card_1_tap"]},
    ],
)
def test_anything_else_is_refused(store, send, extra):
    assert send(**extra).status_code == 422
    assert store.held == {}


def test_a_refused_save_says_whether_anything_was_stored(store, send):
    store.misses = 2
    assert send().status_code == 202
    before = dict(store.rows())
    store.read_status = "unavailable"
    assert send().status_code == 409
    store.read_status, store.write_status = None, "error"
    assert send().status_code == 503
    assert store.rows() == before


def test_made_up_ads_cannot_grow_a_day_without_end():
    payload = None
    for i in range(guess_versions.MAX_ROWS_PER_DAY + 3):
        payload, key = guess_versions.add_steps(
            payload, key=("card_one_1", "b", "x", f"spam_{i}"), steps=["landing"]
        )
    assert key == "card_one_1|b|other|other"
    assert payload["rows"][key] == {"landing": 3}


def test_the_app_serves_the_route():
    from app.main import app

    assert any(getattr(route, "path", None) == URL for route in app.routes)
