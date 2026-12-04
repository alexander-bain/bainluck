"""Guard tests for #14624: refused stock photos are never served anywhere and sports queries ask for venue/equipment."""

from __future__ import annotations

import copy
from datetime import datetime, timezone

import httpx
import pytest
from sqlalchemy import BigInteger, create_engine
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session, sessionmaker

from app.main import app
from app.models.models import FuturesMarket, FuturesOutcome
from app.services import get_db
from app.tasks import enrich_markets
from app.utils import roundup_containers
from app.utils.discover_image_policy import (
    BLOCKED_PEXELS_PHOTO_IDS,
    filter_refused_image_url,
    sanitize_discover_feed_item,
)


@compiles(JSONB, "sqlite")
def _compile_jsonb_sqlite(_type, compiler, **_kw):
    return "TEXT"


@compiles(BigInteger, "sqlite")
def _compile_bigint_sqlite(_type, compiler, **_kw):
    return "INTEGER"


class _AsyncSessionAdapter:
    def __init__(self, sync_session: Session):
        self._s = sync_session

    async def execute(self, statement, params=None):
        if params is not None:
            return self._s.execute(statement, params)
        return self._s.execute(statement)

    async def scalar(self, statement, params=None):
        if params is not None:
            return self._s.scalar(statement, params)
        return self._s.scalar(statement)

    def add(self, obj):
        self._s.add(obj)

    async def commit(self):
        self._s.commit()

    async def flush(self):
        self._s.flush()


REFUSED_SLAM_URL = (
    "https://images.pexels.com/photos/41012782/"
    "pexels-photo-41012782.jpeg?auto=compress&cs=tinysrgb&h=650&w=940"
)
SAFE_MENS_SLAM_URL = (
    "https://images.pexels.com/photos/5740520/"
    "pexels-photo-5740520.jpeg?auto=compress&cs=tinysrgb&h=650&w=940"
)


def test_every_blocked_pexels_id_is_refused_on_served_cards_and_grand_slam_falls_back() -> None:
    assert "41012782" in BLOCKED_PEXELS_PHOTO_IDS
    for blocked_id in BLOCKED_PEXELS_PHOTO_IDS:
        url = (
            f"https://images.pexels.com/photos/{blocked_id}/"
            f"pexels-photo-{blocked_id}.jpeg?auto=compress&cs=tinysrgb&h=650&w=940"
        )
        assert filter_refused_image_url(url) is None
        card = sanitize_discover_feed_item(
            {
                "type": "futures",
                "data": {
                    "id": 990001,
                    "name": "Example future card",
                    "llm_sport_category": "politics",
                    "image_url": url,
                    "image_presentation": "photo",
                    "top_outcomes": [{"name": "Yes", "probability": 0.6}],
                },
            }
        )
        assert card["data"].get("image_url") != url
        assert blocked_id not in str(card)

    bundle = {
        "type": "bundle",
        "data": {
            "title": "Grand Slam Tennis",
            "story_key": "story:grand_slam_tennis",
            "reason": "Who wins the Slam?",
            "image_url": REFUSED_SLAM_URL,
            "image_presentation": "photo",
            "items": [
                {
                    "type": "futures",
                    "data": {
                        "id": 72081893,
                        "name": "2027 Women’s Australian Open Winner",
                        "llm_sport_category": "tennis",
                        "image_url": REFUSED_SLAM_URL,
                        "image_presentation": "photo",
                        "top_outcomes": [{"name": "Aryna Sabalenka", "probability": 0.30}],
                    },
                },
                {
                    "type": "futures",
                    "data": {
                        "id": 72081895,
                        "name": "2027 Men's Australian Open Winner",
                        "llm_sport_category": "tennis",
                        "image_url": SAFE_MENS_SLAM_URL,
                        "image_presentation": "photo",
                        "top_outcomes": [{"name": "Jannik Sinner", "probability": 0.35}],
                    },
                },
            ],
        },
    }
    sanitized = sanitize_discover_feed_item(bundle)
    assert sanitized["data"]["image_url"] == SAFE_MENS_SLAM_URL
    assert sanitized["data"]["image_presentation"] == "photo"
    assert sanitized["data"]["items"][0]["data"]["image_url"] is None
    assert sanitized["data"]["items"][0]["data"]["image_monogram"] is not None
    assert "41012782" not in str(sanitized)

    # If the second member also had a refused photo, the bundle falls back cleanly without failing.
    no_photo_bundle = copy.deepcopy(bundle)
    no_photo_bundle["data"]["items"][1]["data"]["image_url"] = REFUSED_SLAM_URL
    sanitized_no_photo = sanitize_discover_feed_item(no_photo_bundle)
    assert "41012782" not in str(sanitized_no_photo)
    assert sanitized_no_photo["data"]["title"] == "Grand Slam Tennis"


@pytest.mark.asyncio
async def test_refused_photo_never_served_on_market_page_and_set_summary(
    monkeypatch,
) -> None:
    engine = create_engine("sqlite:///:memory:")
    for tbl in (FuturesMarket.__table__, FuturesOutcome.__table__):
        tbl.create(engine)
    SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)
    sync_db = SessionLocal()

    market = FuturesMarket(
        id=72081893,
        external_id="poly-72081893",
        name="2027 Women’s Australian Open Winner",
        status="open",
        source="polymarket",
        llm_sport_category="tennis",
        image_url=REFUSED_SLAM_URL,
        market_tags=["sport:tennis"],
        volume=125000.0,
        volume_24h=8500.0,
        created_at=datetime(2024, 1, 15, tzinfo=timezone.utc),
    )
    out_yes = FuturesOutcome(
        id=9001,
        market_id=72081893,
        external_id="aryna-sabalenka",
        name="Aryna Sabalenka",
        current_probability=0.30,
    )
    out_no = FuturesOutcome(
        id=9002,
        market_id=72081893,
        external_id="iga-swiatek",
        name="Iga Swiatek",
        current_probability=0.25,
    )
    sync_db.add_all([market, out_yes, out_no])
    sync_db.commit()

    async def _override_db():
        yield _AsyncSessionAdapter(sync_db)

    async def _no_source_breakdown(_db, _outcome_ids):
        return []

    monkeypatch.setattr("app.routes.futures._get_source_breakdown", _no_source_breakdown)
    app.dependency_overrides[get_db] = _override_db
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            r_detail = await client.get("/api/futures/72081893")
            assert r_detail.status_code == 200
            payload = r_detail.json()
            assert payload["image_url"] is None
            assert "41012782" not in str(payload)

        # Also prove sets/roundup summaries never emit a refused photo URL.
        producer = roundup_containers.RoundupProducer(
            slug="machinery-grand-slam-test",
            name="Grand Slam Tennis",
            kind="bundle",
            category="sports",
            section_title="Grand Slam Tennis",
            footer="",
            produce=lambda *_a, **_kw: None,
        )
        raw_set_item = {
            "type": "bundle",
            "score": 80.0,
            "data": {
                "title": "Grand Slam Tennis",
                "story_key": "story:grand_slam_tennis",
                "roundup": {"slug": "machinery-grand-slam-test", "kicker": "TENNIS", "rows": []},
                "image_url": REFUSED_SLAM_URL,
                "image_presentation": "photo",
                "items": [
                    {
                        "type": "futures",
                        "data": {
                            "id": 72081893,
                            "name": "2027 Women’s Australian Open Winner",
                            "llm_sport_category": "tennis",
                            "image_url": REFUSED_SLAM_URL,
                            "image_presentation": "photo",
                            "top_outcomes": [{"name": "Aryna Sabalenka", "probability": 0.30}],
                        },
                    },
                    {
                        "type": "futures",
                        "data": {
                            "id": 72081895,
                            "name": "2027 Men's Australian Open Winner",
                            "llm_sport_category": "tennis",
                            "image_url": SAFE_MENS_SLAM_URL,
                            "image_presentation": "photo",
                            "top_outcomes": [{"name": "Jannik Sinner", "probability": 0.35}],
                        },
                    },
                ],
            },
        }
        summary = roundup_containers._project_public_set_summary(
            raw_set_item, producer=producer
        )
        assert summary["image_url"] is None

        from app.utils.discover_image_policy import apply_discover_image_policy_in_place

        sanitized_set = copy.deepcopy(raw_set_item)
        apply_discover_image_policy_in_place(sanitized_set)
        summary_after_policy = roundup_containers._project_public_set_summary(
            sanitized_set, producer=producer
        )
        assert summary_after_policy["image_url"] == SAFE_MENS_SLAM_URL
        assert "41012782" not in str(summary_after_policy)
    finally:
        app.dependency_overrides.clear()
        sync_db.close()


@pytest.mark.asyncio
async def test_sports_pexels_queries_ask_place_or_equipment_and_skip_refused_photos(
    monkeypatch,
) -> None:
    queries = enrich_markets._image_query_candidates(
        "2027 Women’s Australian Open Winner", "tennis"
    )
    assert queries == ["tennis court ball"]
    assert all(w not in " ".join(queries).lower() for w in ("women", "match", "player"))

    monkeypatch.setattr(enrich_markets, "PEXELS_API_KEY", "test-key")

    class _FakeResp:
        status_code = 200

        def json(self):
            return {
                "photos": [
                    {
                        "width": 1600,
                        "height": 1000,
                        "alt": "Women sitting on tennis court",
                        "url": "https://www.pexels.com/photo/41012782/",
                        "src": {"large": REFUSED_SLAM_URL, "medium": REFUSED_SLAM_URL},
                    },
                    {
                        "width": 1200,
                        "height": 800,
                        "alt": "Empty tennis court and ball",
                        "url": "https://www.pexels.com/photo/209977/",
                        "src": {
                            "large": "https://images.pexels.com/photos/209977/pexels-photo-209977.jpeg?auto=compress&cs=tinysrgb&h=650&w=940",
                            "medium": "https://images.pexels.com/photos/209977/pexels-photo-209977.jpeg?h=350",
                        },
                    },
                ]
            }

    class _FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, *args, **kwargs):
            return _FakeResp()

    monkeypatch.setattr(enrich_markets.httpx, "AsyncClient", _FakeClient)
    picked = await enrich_markets._fetch_pexels_image("tennis court ball")
    assert picked is not None
    assert "41012782" not in picked[0]
    assert "209977" in picked[0]
