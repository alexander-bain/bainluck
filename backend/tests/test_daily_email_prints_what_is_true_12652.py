"""#12652: the morning email printed jumps that never happened as its "biggest movers",
15-minute price windows and betting lines as "resolving soon", and "+72.5pp" and
"↓ $690" as words. It now uses the rules the site's own pages use.

Real models and a real session on an in-memory database; nothing is sent.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

import app.tasks.daily_digest as digest
from app.models.models import Event, FuturesMarket, FuturesOutcome, Sport, Team
from app.utils.futures_market_snapshot import DATED_BASIS_METADATA_KEY


@compiles(JSONB, "sqlite")
def _compile_jsonb_for_sqlite(_type, _compiler, **_kw):
    return "JSON"


@compiles(ARRAY, "sqlite")
def _compile_array_for_sqlite(_type, _compiler, **_kw):
    return "JSON"


@pytest.fixture
async def db():
    engine = create_engine("sqlite://", poolclass=StaticPool)
    for model in (Sport, Team, Event, FuturesMarket, FuturesOutcome):
        model.__table__.create(bind=engine)
    async with AsyncSession(expire_on_commit=False) as session:
        session.sync_session.bind = engine
        session.info["engine"] = engine
        yield session
    engine.dispose()


def _store(db, *markets: FuturesMarket) -> None:
    with Session(db.info["engine"], expire_on_commit=False) as seed:
        seed.add_all(markets)
        seed.commit()


_ids = iter(range(1, 10_000))


def _moved(name, category, outcome, chance, *, stored, yesterday=None, source="kalshi"):
    """A made-up open market whose one price moved; `yesterday` is a dated reading."""
    number = next(_ids)
    stamp = (datetime.now(timezone.utc) - timedelta(hours=18)).isoformat()
    dated = {} if yesterday is None else {str(number): [yesterday, stamp]}
    return FuturesMarket(
        id=number,
        source=source,
        external_id=f"MADE-UP-{number}",
        name=name,
        llm_sport_category=category,
        status="open",
        max_movement_24h=abs(stored),
        market_metadata={DATED_BASIS_METADATA_KEY: dated},
        outcomes=[
            FuturesOutcome(
                id=number,
                name=outcome,
                external_id=f"o{number}",
                current_probability=chance,
                probability_change_24h=stored,
            )
        ],
    )


def _closing(name, category, *, minutes, volume, event_id=None):
    number = next(_ids)
    return FuturesMarket(
        id=number,
        source="polymarket",
        external_id=f"MADE-UP-{number}",
        name=name,
        llm_sport_category=category,
        status="open",
        volume_24h=volume,
        event_id=event_id,
        resolution_date=datetime.now(timezone.utc) + timedelta(minutes=minutes),
        outcomes=[
            FuturesOutcome(name="Yes", external_id="y"),
            FuturesOutcome(name="No", external_id="n"),
        ],
    )


async def test_a_move_is_printed_only_when_it_happened(db):
    _store(
        db,
        _moved(
            "Who wins the harbor pie contest?",
            "entertainment",
            "Mara Quill",
            0.62,
            stored=0.31,
            yesterday=0.31,
        ),
        # Yesterday was 0.10: the stored jump of 69 comes from an old trade.
        _moved(
            "Who opens the harbor bridge?",
            "politics",
            "Ellis Vale",
            0.79,
            stored=0.69,
            yesterday=0.70,
            source="polymarket",
        ),
        _moved(
            "Who paints the lighthouse?", "politics", "Pippa Ash", 0.71, stored=0.56
        ),
        _moved(
            "Who names the ferry?",
            "politics",
            "Orin Finch",
            0.71,
            stored=0.56,
            source="polymarket",
        ),
        _moved(
            "Who rings the bell?",
            "politics",
            "Nell Rowan",
            0.40,
            stored=0.5,
            yesterday=0.397,
        ),
        _moved(
            "Who keeps the key?",
            "politics",
            "Ivo Wren",
            0.97,
            stored=0.6,
            yesterday=0.37,
        ),
    )

    movers = (await digest.build_digest_content(db))["movers"]

    assert [(m["outcome"], round(m["change"], 2)) for m in movers] == [
        ("Mara Quill", 0.31),
        ("Ellis Vale", 0.09),
    ]


async def test_no_game_line_and_no_price_window_is_a_mover(db):
    _store(
        db,
        *(
            _moved(name, category, "Yes", 0.60, stored=0.4, yesterday=0.2)
            for name, category in LEFT_OUT
        ),
        _moved(
            "Who wins the harbor pie contest?",
            "entertainment",
            "Mara Quill",
            0.5,
            stored=0.1,
            yesterday=0.4,
        ),
    )

    movers = (await digest.build_digest_content(db))["movers"]

    assert [m["outcome"] for m in movers] == ["Mara Quill"]


LEFT_OUT = (
    ("Gold Up or Down, November 12, 8:00AM-8:15AM ET", None),
    ("Bitcoin Up or Down on November 12?", "crypto"),
    ("Spread: Harbor City (-2.5)", "soccer"),
    ("Spread: Harbor City (-2.5)", None),
    ("Harbor City vs. Bay Town: O/U 2.5", "soccer"),
    ("Harbor City vs. Bay Town", "soccer"),
    ("Highest temperature in Bay Town on November 12?", "weather"),
)


@pytest.mark.parametrize("name,category", LEFT_OUT)
async def test_a_mechanical_market_is_not_resolving_soon(db, name, category):
    _store(
        db,
        _closing(name, category, minutes=30, volume=9_000),
        _closing("Will the harbor bridge open?", "politics", minutes=60, volume=5),
    )

    resolving = (await digest.build_digest_content(db))["resolving"]

    assert [r["name"] for r in resolving] == ["Will the harbor bridge open?"]


async def test_the_most_traded_of_the_day_are_printed_in_the_order_they_close(db):
    day = [
        ("Will the harbor bridge open?", 600, 50),
        ("Who wins the pie contest?", 120, 40),
        ("Will the ferry strike end?", 900, 30),
        ("Is the lighthouse repainted?", 60, 20),
        ("Does the old mill sell?", 300, 10),
        ("Is a sixth thing decided?", 30, 1),
        # The day after tomorrow, and one on a game.
        ("Will the mayor resign?", 60 * 30, 90),
    ]
    _store(
        db,
        *(
            _closing(
                f"Gold Up or Down, November 12, {hour}:00AM-{hour}:15AM ET",
                None,
                minutes=5 + hour,
                volume=10_000,
            )
            for hour in range(1, 12)
        ),
        *(
            _closing(name, "politics", minutes=minutes, volume=volume)
            for name, minutes, volume in day
        ),
        _closing("Who scores first?", "soccer", minutes=90, volume=80, event_id=7),
    )

    resolving = (await digest.build_digest_content(db))["resolving"]

    assert [r["name"] for r in resolving] == [
        "Is the lighthouse repainted?",
        "Who wins the pie contest?",
        "Does the old mill sell?",
        "Will the harbor bridge open?",
        "Will the ferry strike end?",
    ]
    assert all(r["resolves"].endswith(" PT") for r in resolving)


async def test_one_series_takes_one_line(db):
    _store(
        db,
        *(
            _closing(
                f"Will the mayor say “{word}” tonight?",
                "politics",
                minutes=60,
                volume=100,
            )
            for word in ("bridge", "ferry", "pie")
        ),
        _closing("Who wins the pie contest?", "politics", minutes=90, volume=1),
    )

    resolving = (await digest.build_digest_content(db))["resolving"]

    assert len(resolving) == 2


async def test_the_words_are_plain(db):
    _store(
        db,
        _moved(
            "What will gold hit in November?",
            "economics",
            "↓ $690",
            0.40,
            stored=0.2,
            yesterday=0.198,
        ),
        _moved(
            "Who wins the pie contest?",
            "entertainment",
            "Mara Quill",
            0.30,
            stored=-0.01,
            yesterday=0.31,
        ),
    )

    html = digest.format_digest_html(await digest.build_digest_content(db))

    assert "Falls to $690" in html and "up 20 points" in html
    assert "down 1 point<" in html
    assert "pp<" not in html and "↓" not in html


async def test_the_date_on_top_is_the_reader_s_day(db, monkeypatch):
    class _Evening(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2020, 6, 2, 2, 0, tzinfo=timezone.utc)

    monkeypatch.setattr(digest, "datetime", _Evening)

    assert (await digest.build_digest_content(db))["date"] == "Monday, June 01"
