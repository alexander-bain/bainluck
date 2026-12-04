"""Guard tests for #14624: refused stock photos are never served anywhere and sports queries ask for venue/equipment."""

from __future__ import annotations

import ast
import contextlib
import copy
from datetime import datetime, timezone
from pathlib import Path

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


@pytest.mark.asyncio
async def test_twelve_markets_in_one_sport_get_varied_and_deterministic_photos(
    monkeypatch,
) -> None:
    """12 markets in one sport spread across queries/photos and stay stable run-to-run."""
    monkeypatch.setattr(enrich_markets, "PEXELS_API_KEY", "test-key")
    asked_pages: list[int] = []

    def _photos_for_query(query: str) -> list[dict]:
        tag = abs(hash(query)) % 1000
        return [
            {
                "id": 900000 + tag * 100 + idx,
                "width": 1200 + idx * 10,
                "height": 800,
                "alt": f"{query} option {idx}",
                "url": f"https://www.pexels.com/photo/{900000 + tag * 100 + idx}/",
                "src": {
                    "large": (
                        f"https://images.pexels.com/photos/{900000 + tag * 100 + idx}/"
                        f"pexels-photo-{900000 + tag * 100 + idx}.jpeg?h=650&w=940"
                    ),
                    "medium": (
                        f"https://images.pexels.com/photos/{900000 + tag * 100 + idx}/"
                        f"pexels-photo-{900000 + tag * 100 + idx}.jpeg?h=350"
                    ),
                },
            }
            for idx in range(15)
        ]

    class _FakeResp:
        status_code = 200

        def __init__(self, query: str):
            self._query = query

        def json(self):
            return {"photos": _photos_for_query(self._query)}

    class _FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, _url, params=None, **_kw):
            asked_pages.append(int((params or {}).get("per_page") or 0))
            return _FakeResp(str((params or {}).get("query") or ""))

    monkeypatch.setattr(enrich_markets.httpx, "AsyncClient", _FakeClient)

    market_ids = [72081001 + i for i in range(12)]
    first_run: dict[int, tuple[str, str]] = {}
    second_run: dict[int, tuple[str, str]] = {}

    for mid in market_ids:
        (query,) = enrich_markets._image_query_candidates(
            f"Tennis Market {mid}", "tennis", market_id=mid
        )
        picked = await enrich_markets._fetch_pexels_image(query, market_id=mid)
        assert picked is not None
        first_run[mid] = (query, picked[0])

    for mid in market_ids:
        (query,) = enrich_markets._image_query_candidates(
            f"Tennis Market {mid}", "tennis", market_id=mid
        )
        picked = await enrich_markets._fetch_pexels_image(query, market_id=mid)
        assert picked is not None
        second_run[mid] = (query, picked[0])

    assert all(p == 15 for p in asked_pages)
    assert first_run == second_run
    distinct_urls = {url for (_q, url) in first_run.values()}
    distinct_queries = {q for (q, _u) in first_run.values()}
    assert len(distinct_queries) >= 2
    assert len(distinct_urls) >= 6


@pytest.mark.asyncio
async def test_enrich_market_images_replaces_stored_refused_photo_on_ordinary_run(
    monkeypatch,
) -> None:
    """Scheduled enrich_market_images treats stored refused photos as missing and replaces them."""
    engine = create_engine("sqlite:///:memory:")
    FuturesMarket.__table__.create(engine)
    SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)
    sync_db = SessionLocal()

    sync_db.add_all(
        [
            FuturesMarket(
                id=101,
                external_id="m-null",
                name="2027 French Open Winner",
                status="open",
                source="polymarket",
                llm_sport_category="tennis",
                volume_24h=9000.0,
                image_url=None,
            ),
            FuturesMarket(
                id=72081893,
                external_id="m-refused",
                name="2027 Women’s Australian Open Winner",
                status="open",
                source="polymarket",
                llm_sport_category="tennis",
                volume_24h=8500.0,
                image_url=REFUSED_SLAM_URL,
            ),
            FuturesMarket(
                id=72081895,
                external_id="m-safe",
                name="2027 Men's Australian Open Winner",
                status="open",
                source="polymarket",
                llm_sport_category="tennis",
                volume_24h=8000.0,
                image_url=SAFE_MENS_SLAM_URL,
            ),
        ]
    )
    sync_db.commit()

    monkeypatch.setattr(enrich_markets, "PEXELS_API_KEY", "test-key")

    async def _no_sleep(_seconds):
        return None

    monkeypatch.setattr(enrich_markets.asyncio, "sleep", _no_sleep)

    @contextlib.asynccontextmanager
    async def _task_session():
        yield _AsyncSessionAdapter(sync_db)

    monkeypatch.setattr(enrich_markets, "get_task_session", _task_session)
    monkeypatch.setattr(
        enrich_markets,
        "delivered_dimensions",
        lambda _url, w, h: (w, h),
    )

    replacement_by_id = {
        101: "https://images.pexels.com/photos/209977/pexels-photo-209977.jpeg?h=650&w=940",
        72081893: "https://images.pexels.com/photos/1432039/pexels-photo-1432039.jpeg?h=650&w=940",
    }

    async def _fake_fetch(_query, *, market_id=None, exclude_people=False):
        _ = exclude_people
        return replacement_by_id[int(market_id)], 940, 650

    monkeypatch.setattr(enrich_markets, "_fetch_pexels_image", _fake_fetch)

    try:
        stats = await enrich_markets.enrich_market_images(limit=10)
        assert stats["found"] == 2
        sync_db.expire_all()
        m_null = sync_db.get(FuturesMarket, 101)
        m_refused = sync_db.get(FuturesMarket, 72081893)
        m_safe = sync_db.get(FuturesMarket, 72081895)
        assert m_null is not None and m_null.image_url == replacement_by_id[101]
        assert m_refused is not None and m_refused.image_url == replacement_by_id[72081893]
        assert m_safe is not None and m_safe.image_url == SAFE_MENS_SLAM_URL
    finally:
        sync_db.close()


_RAW_MARKET_IMAGE_URL_ALLOWLIST: frozenset[str] = frozenset(
    {
        "backend/app/routes/admin.py",
        "backend/app/routes/admin_judgments.py",
        "backend/app/utils/discover_image_policy.py",
    }
)
_SAFE_IMAGE_FILTERS: frozenset[str] = frozenset(
    {
        "filter_refused_image_url",
        "resolve_discover_market_image",
        "is_blocked_pexels_photo",
        "bool",
    }
)


def _find_unfiltered_market_image_url_reads(source: str, rel_path: str) -> list[tuple[str, int]]:
    """Return ``[(rel_path, lineno), ...]`` for raw row ``.image_url`` reads lacking a filter."""
    if rel_path in _RAW_MARKET_IMAGE_URL_ALLOWLIST:
        return []
    tree = ast.parse(source, filename=rel_path)
    parents: dict[ast.AST, ast.AST] = {}
    for parent in ast.walk(tree):
        for child in ast.iter_child_nodes(parent):
            parents[child] = parent

    def _call_name(call: ast.Call) -> str | None:
        if isinstance(call.func, ast.Name):
            return call.func.id
        if isinstance(call.func, ast.Attribute):
            return call.func.attr
        return None

    def _is_filtered(node: ast.AST) -> bool:
        cur: ast.AST | None = node
        while cur is not None:
            parent = parents.get(cur)
            if isinstance(parent, ast.Call):
                cname = _call_name(parent)
                if cname in _SAFE_IMAGE_FILTERS:
                    return True
            if isinstance(parent, (ast.If, ast.IfExp)) and parent.test is cur:
                return True
            if isinstance(parent, ast.UnaryOp) and isinstance(parent.op, ast.Not) and parent.operand is cur:
                return True
            cur = parent
        return False

    violations: list[tuple[str, int]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and node.attr == "image_url":
            # Skip ORM column metadata like `FuturesMarket.image_url` / `defer(FuturesMarket.image_url)`.
            if isinstance(node.value, ast.Name) and node.value.id[:1].isupper():
                continue
            # Skip assignments to `.image_url` (writing a model field, not serving it).
            if isinstance(getattr(node, "ctx", None), ast.Store):
                continue
            if not _is_filtered(node):
                violations.append((rel_path, node.lineno))
    return violations


def test_no_raw_market_image_url_escapes_routes_or_utils_without_filter() -> None:
    """Structural guard (#14624): no route or util emits raw row `.image_url` unfiltered."""
    backend_root = Path(__file__).resolve().parents[1]
    repo_root = backend_root.parent
    violations: list[tuple[str, int]] = []
    for sub in ("app/routes", "app/utils"):
        for py_path in sorted((backend_root / sub).rglob("*.py")):
            rel_path = py_path.relative_to(repo_root).as_posix()
            violations.extend(
                _find_unfiltered_market_image_url_reads(
                    py_path.read_text(encoding="utf-8"), rel_path
                )
            )
    assert violations == [], f"Unfiltered `.image_url` reads found: {violations}"

    # Self-check: a synthetic 10th call site reading `market.image_url` raw fails this guard.
    assert _find_unfiltered_market_image_url_reads(
        'def serialize(market):\n    return {"image_url": market.image_url}\n',
        "backend/app/routes/example_tenth_route.py",
    ) == [("backend/app/routes/example_tenth_route.py", 2)]
    assert (
        _find_unfiltered_market_image_url_reads(
            'def serialize(market):\n    return {"image_url": filter_refused_image_url(market.image_url)}\n',
            "backend/app/routes/example_tenth_route.py",
        )
        == []
    )


@pytest.mark.asyncio
async def test_refused_row_with_low_volume_beats_200_higher_volume_null_rows(
    monkeypatch,
) -> None:
    """Refused rows sort ahead of NULL rows even when 200 NULL rows have higher volume."""
    engine = create_engine("sqlite:///:memory:")
    FuturesMarket.__table__.create(engine)
    SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)
    sync_db = SessionLocal()

    rows = [
        FuturesMarket(
            id=2000 + i,
            external_id=f"null-{i}",
            name=f"Unenriched Market {i}",
            status="open",
            source="polymarket",
            llm_sport_category="tennis",
            volume_24h=10000.0 + i,
            image_url=None,
        )
        for i in range(200)
    ]
    low_vol_refused = FuturesMarket(
        id=72081893,
        external_id="poly-72081893",
        name="2027 Women’s Australian Open Winner",
        status="open",
        source="polymarket",
        llm_sport_category="tennis",
        volume_24h=1.0,
        image_url=REFUSED_SLAM_URL,
    )
    sync_db.add_all([*rows, low_vol_refused])
    sync_db.commit()

    monkeypatch.setattr(enrich_markets, "PEXELS_API_KEY", "test-key")

    async def _no_sleep(_seconds):
        return None

    monkeypatch.setattr(enrich_markets.asyncio, "sleep", _no_sleep)

    @contextlib.asynccontextmanager
    async def _task_session():
        yield _AsyncSessionAdapter(sync_db)

    monkeypatch.setattr(enrich_markets, "get_task_session", _task_session)
    monkeypatch.setattr(enrich_markets, "delivered_dimensions", lambda _url, w, h: (w, h))

    replacement_url = (
        "https://images.pexels.com/photos/209977/"
        "pexels-photo-209977.jpeg?auto=compress&cs=tinysrgb&h=650&w=940"
    )

    async def _fake_fetch(_query, *, market_id=None, exclude_people=False):
        assert exclude_people is True
        return f"{replacement_url}&mid={market_id}", 940, 650

    monkeypatch.setattr(enrich_markets, "_fetch_pexels_image", _fake_fetch)

    try:
        stats = await enrich_markets.enrich_market_images(limit=200)
        assert stats["found"] == 200
        sync_db.expire_all()
        repaired = sync_db.get(FuturesMarket, 72081893)
        assert repaired is not None
        assert repaired.image_url is not None
        assert "41012782" not in repaired.image_url
        assert "209977" in repaired.image_url
    finally:
        sync_db.close()


@pytest.mark.asyncio
async def test_sport_queries_never_pick_pexels_photo_whose_alt_names_a_person(
    monkeypatch,
) -> None:
    """Sport photo selection excludes any candidate whose ``alt`` text describes people."""
    monkeypatch.setattr(enrich_markets, "PEXELS_API_KEY", "test-key")

    widest_people_alts = [
        (3000, "Female tennis player serving on court"),
        (2800, "Athlete holding boxing gloves after match"),
        (2600, "Two men playing basketball in arena"),
    ]
    equipment_candidates = [
        {
            "id": 880100 + i,
            "width": 1600 - i * 10,
            "height": 900,
            "alt": f"Empty green tennis court and ball {i}",
            "url": f"https://www.pexels.com/photo/{880100 + i}/",
            "src": {
                "large": f"https://images.pexels.com/photos/{880100 + i}/pexels-photo-{880100 + i}.jpeg?h=650&w=940",
                "medium": f"https://images.pexels.com/photos/{880100 + i}/pexels-photo-{880100 + i}.jpeg?h=350",
            },
        }
        for i in range(12)
    ]
    all_candidates = [
        {
            "id": 990000 + i,
            "width": w,
            "height": 1200,
            "alt": alt,
            "url": f"https://www.pexels.com/photo/{990000 + i}/",
            "src": {
                "large": f"https://images.pexels.com/photos/{990000 + i}/pexels-photo-{990000 + i}.jpeg?h=650&w=940",
                "medium": f"https://images.pexels.com/photos/{990000 + i}/pexels-photo-{990000 + i}.jpeg?h=350",
            },
        }
        for i, (w, alt) in enumerate(widest_people_alts)
    ] + equipment_candidates

    mode = {"all_people": False}

    class _FakeResp:
        status_code = 200

        def json(self):
            return {
                "photos": all_candidates[:3] if mode["all_people"] else all_candidates
            }

    class _FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, *_args, **_kw):
            return _FakeResp()

    monkeypatch.setattr(enrich_markets.httpx, "AsyncClient", _FakeClient)

    for mid in range(72081000, 72081050):
        picked = await enrich_markets._fetch_pexels_image(
            "tennis racket ball court", market_id=mid, exclude_people=True
        )
        assert picked is not None
        assert not any(f"/{990000 + i}/" in picked[0] for i in range(3))

    # If every returned candidate describes a person, skip setting a picture on that pass.
    mode["all_people"] = True
    assert (
        await enrich_markets._fetch_pexels_image(
            "tennis racket ball court", market_id=72081893, exclude_people=True
        )
        is None
    )
