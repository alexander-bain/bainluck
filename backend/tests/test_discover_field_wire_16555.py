"""Pass invented markets through the real feed, refresh and field-band serializers."""

import json
import os
import shutil
import subprocess
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from fastapi import Response
from fastapi.encoders import jsonable_encoder
from sqlalchemy.ext.asyncio import AsyncSession

from app.routes import feed, feed_prices, futures
from app.utils import field_band
from app.utils.futures_market_snapshot import from_plain, to_plain
from app.utils.futures_price_screen import MarketPriceScreen
from app.utils.generic_market_history import TRADE_EXECUTION_TIER, VenuePoint
from app.utils.personalization import PersonalizationContext
from app.utils.principal_independent_cache import (
    decode_shared_payload,
    encode_shared_payload,
)
from tests.test_discover_field_caption_16555 import NOW, SETS
from tests.test_feed_broaden_pass_reuse import _no_redis
from tests.test_feed_phantom_midpoint_suppression import _Market, _Outcome
from tests.test_feed_price_cards_9515 import result
from tests.test_futures_verified_title_9387 import _at

WEB = Path(__file__).resolve().parents[2] / "frontend"


async def serialize(entry, case, monkeypatch):
    mid = entry["field"]["id"]
    outcomes, trades = [], {}
    for i, row in enumerate(entry["field"]["outcomes"]):
        p = row["probability"]
        if case == "changed" and i < 2:
            p += 0.02 if i else -0.02
        outcome = _Outcome(row["id"], row["name"], p, bid=p - 0.01, ask=p + 0.01)
        outcome.is_winner = outcome.resolution_source = None
        outcomes.append(outcome)
        if case == "revision" and i == 0:
            continue
        when = datetime.fromisoformat(row["observed_at"])
        if case == "stale" and i == 0:
            when = NOW - timedelta(hours=6)
        trades[outcome.id] = VenuePoint(when, p, tier=TRADE_EXECUTION_TIER)
    market = _Market(mid, entry["title"], "entertainment", outcomes)
    market.market_type = "field"
    market.market_metadata = entry["field"]["market_metadata"]
    market.created_at = market.commence_time = NOW - timedelta(days=1)
    market.updated_at = NOW
    market.resolution_date = NOW + timedelta(days=60)
    db = AsyncMock(spec=AsyncSession)
    db.execute.return_value = result([market])
    screens = {mid: MarketPriceScreen(trades=trades)}
    for module in (feed, futures):
        monkeypatch.setattr(
            module,
            "withheld_price_outcome_ids_for_markets",
            AsyncMock(return_value=screens),
        )
    for name in (
        "_team_names_by_id",
        "out_legs_by_market",
        "graded_out_leg_ids_by_market",
        "_get_canonical_source_counts",
    ):
        monkeypatch.setattr(feed, name, AsyncMock(return_value={}))
    monkeypatch.setattr(
        "app.utils.held_final_dates.load_held_final_dates", AsyncMock(return_value={})
    )
    monkeypatch.setattr(
        feed, "_query_canonical_source_counts", AsyncMock(return_value=({}, {}))
    )

    with _at(NOW), _no_redis():
        monkeypatch.setattr(feed_prices, "datetime", futures.datetime)
        for outcome in outcomes:
            # Revisions pass the route's datetime type check on the same frozen clock.
            outcome.last_updated = feed_prices.datetime.fromisoformat(NOW.isoformat())
        plain = to_plain([market], withheld_by_market=screens)
        cached = from_plain(decode_shared_payload(encode_shared_payload(plain)))
        (initial,) = await feed._score_futures(
            db,
            NOW,
            None,
            PersonalizationContext(),
            preloaded_base={"markets": cached, "curator_ids": set()},
        )
        feed._publish_feed_item(initial)
        refresh = await feed_prices.get_price_cards(
            Response(), market_ids=str(mid), db=db
        )
        assert refresh["dispositions"] == {f"futures-{mid}": "updated"}
        mapped, withheld = await field_band._load_markets_from_db(db, [mid], [])
        board, error = field_band._extract_market_outcomes(
            mapped[mid],
            expected_source=market.source,
            withheld_ids=withheld[mid],
        )
        assert not error
        section = field_band._build_section_market_card(
            mapped[mid],
            market_id=mid,
            source=market.source,
            category=market.category,
            shown_outcomes=board,
            board_outcomes=board,
            total_outcome_count=len(board),
            mutually_exclusive=True,
        )
    return jsonable_encoder(
        {
            "initial": initial,
            "refresh": refresh,
            "section": {"type": "futures", "data": section},
        }
    )


@pytest.fixture
async def payloads(monkeypatch):
    return {
        case: [await serialize(entry, case, monkeypatch) for entry in SETS]
        for case in ("fresh", "revision", "stale", "changed")
    }


def test_serialized_observations(payloads):
    for case, group in payloads.items():
        for item, entry in zip(group, SETS, strict=True):
            for leaf in (item["initial"], item["refresh"]["items"][0], item["section"]):
                rows = leaf["data"]["top_outcomes"]
                count = len(entry["rows"])
                assert leaf["data"]["outcome_count"] == count
                assert len(rows) == (count if leaf is item["section"] else 3)
                for row in rows:
                    expected = next(
                        r["observed_at"]
                        for r in entry["rows"]
                        if r["outcome_id"] == row["id"]
                    )
                    if row["id"] == entry["rows"][0]["outcome_id"]:
                        if case == "revision":
                            expected = None
                        elif case == "stale":
                            expected = (
                                (NOW - timedelta(hours=6))
                                .isoformat()
                                .replace("+00:00", "Z")
                            )
                    assert row.get("observed_at") == expected
                    assert row["source_mark"]["sources"][0]["observed_at"] == expected

            revised = item["refresh"]["items"][0]["data"]["top_outcomes"][0]
            assert datetime.fromisoformat(revised["price_revision_at"]) == NOW
            if case == "revision":
                assert revised["price_observed_at"] == revised["price_revision_at"]
                assert revised.get("observed_at") is None


@pytest.mark.skipif(
    not shutil.which("node") or not (WEB / "node_modules/jest/bin/jest.js").is_file(),
    reason="the cross-runtime render requires the frontend dependencies",
)
def test_serialized_members_render_in_roundup_card(tmp_path, payloads):
    wire = tmp_path / "wire.json"
    wire.write_text(json.dumps(payloads))
    subprocess.run(
        [
            "node",
            "node_modules/jest/bin/jest.js",
            "--runInBand",
            "--runTestsByPath",
            "__tests__/discover/discoverFieldCaption16555.test.tsx",
        ],
        cwd=WEB,
        env={**os.environ, "DISCOVER_FIELD_WIRE_FILE": str(wire)},
        check=True,
    )


def test_trade_cache_only_dates_the_exact_screened_leg_and_preserves_microseconds():
    first = _Outcome(1, "Ash", 0.51)
    second = _Outcome(2, "Beech", 0.49)
    market = _Market(71, "Cup winner", "sports", [first, second])
    first.last_updated = second.last_updated = NOW
    observed = NOW - timedelta(microseconds=1)
    screen = MarketPriceScreen(
        trades={1: VenuePoint(observed, 0.51, tier=TRADE_EXECUTION_TIER)}
    )
    plain = to_plain([market], {71: screen})
    (snapshot,) = from_plain(decode_shared_payload(encode_shared_payload(plain)))
    assert snapshot.outcomes[0].dated_trade_observed_at == observed
    assert not hasattr(snapshot.outcomes[1], "dated_trade_observed_at")
    # A legacy snapshot identifies the pricing basis only.
    meta = next(
        v
        for v in plain["rows"][0][0]
        if isinstance(v, dict) and "_snapshot_dated_trade_prices" in v
    )
    meta["_snapshot_dated_trade_prices"] = True
    (older,) = from_plain(plain)
    assert older.has_dated_trade_prices
    assert all(not hasattr(o, "dated_trade_observed_at") for o in older.outcomes)


@pytest.mark.parametrize(
    "damage", ["none", "blend", "revision", "id", "venue", "price", "timestamp"]
)
def test_field_mapping_rejects_a_conflicting_source_even_with_fresh_row_time(damage):
    row = SETS[0]["field"]["outcomes"][0]
    source = {
        "key": "kalshi",
        "probability": row["probability"],
        "observed_at": row["observed_at"],
    }
    mark = {"state": "single", "sources": [source], "outcome_id": row["id"]}
    if damage == "blend":
        mark["state"] = "blend"
    elif damage == "revision":
        source["observed_at"] = None
        source["recorded_at"] = row["observed_at"]
    elif damage == "id":
        mark["outcome_id"] = 2
    elif damage == "venue":
        source["key"] = "polymarket"
    elif damage == "price":
        source["probability"] = 0.4
    elif damage == "timestamp":
        source["observed_at"] = NOW.isoformat()
    board, error = field_band._extract_market_outcomes(
        {
            "id": 71,
            "source": "kalshi",
            "status": "open",
            "outcomes": [{**row, "source_mark": mark}],
        },
        expected_source="kalshi",
    )
    assert not error
    assert board[0].source_mark["sources"][0]["observed_at"] == (
        row["observed_at"] if damage == "none" else None
    )
