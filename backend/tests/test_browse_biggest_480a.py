"""Unit tests for Ruling 480: A — Browse by category ranking helpers."""

from __future__ import annotations

import re
from collections import Counter
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy.dialects import postgresql

from app.models.models import FuturesMarket
from app.routes import futures as futures_route
from app.utils.browse_ranking import (
    BROWSE_REORDER_WINDOW,
    apply_browse_first_ten_cap,
    browse_intraday_sql_condition,
    browse_template_key,
    is_browse_intraday_up_or_down,
    reorder_browse_window,
)


def _market(
    mid: int,
    name: str,
    *,
    category: str = "economics",
    source: str = "kalshi",
    volume: int = 0,
    volume_24h: int = 0,
    liquidity: float = 0.0,
    resolution_date: datetime | None = None,
    group_id: str | None = None,
    canonical_market_key: str | None = None,
    market_tier: int | None = 2,
):
    return SimpleNamespace(
        id=mid,
        name=name,
        llm_sport_category=category,
        source=source,
        volume=volume,
        volume_24h=volume_24h,
        liquidity=liquidity,
        resolution_date=resolution_date,
        group_id=group_id,
        canonical_market_key=canonical_market_key,
        market_tier=market_tier,
        status="open",
        event_id=None,
        outcomes=[],
    )


def test_is_browse_intraday_up_or_down_catches_economics_15m_contracts():
    assert is_browse_intraday_up_or_down("USD/MXN Up or Down – 15 minutes") is True
    assert is_browse_intraday_up_or_down("EUR/USD Up or Down – 15 minutes") is True
    assert is_browse_intraday_up_or_down("Silver Up or Down - June 15, 7:15PM-7:30PM ET") is True
    assert is_browse_intraday_up_or_down("Gold Up or Down - June 15, 7:15PM-7:30PM ET") is True
    assert is_browse_intraday_up_or_down("Fed decision in December?") is False
    assert is_browse_intraday_up_or_down("US recession in 2027?") is False


def test_browse_template_key_groups_recurring_families():
    k_spain_1 = browse_template_key(_market(1, "Spain General Election Winner", category="politics"))
    k_spain_2 = browse_template_key(_market(2, "Spain General Election: Turnout", category="politics"))
    k_spain_3 = browse_template_key(_market(3, "Spain General Election: Vox wins a seat?", category="politics"))
    assert k_spain_2 == k_spain_3
    assert k_spain_1 != k_spain_2

    k_rt_1 = browse_template_key(_market(4, "Hexed · Rotten Tomatoes score", category="entertainment"))
    k_rt_2 = browse_template_key(_market(5, "Focker-In-Law · Rotten Tomatoes score", category="entertainment"))
    assert k_rt_1 == k_rt_2 == "tpl:rotten_tomatoes"

    k_bb_1 = browse_template_key(
        _market(6, "#1 on the Billboard Hot 100 chart for the Week of June 15, 2027?", category="entertainment")
    )
    k_bb_2 = browse_template_key(
        _market(7, "#2 on the Billboard 200 chart for the Week of June 15, 2027?", category="entertainment")
    )
    assert k_bb_1 == k_bb_2 == "tpl:billboard_chart"


def test_apply_browse_first_ten_cap_demotes_intraday_and_caps_templates():
    pool = [
        _market(1, "Silver Up or Down - June 15, 7:15PM-7:30PM ET"),
        _market(2, "USD/JPY Up or Down – 15 minutes"),
        _market(3, "Fed decision in December?"),
        _market(4, "Fed Decision in January?"),
        _market(5, "Fed decision in March?"),
        _market(6, "Fed decision in May?"),
        _market(7, "US recession in 2027?"),
        _market(8, "How high will inflation get in 2027?"),
        _market(9, "June 2027 CPI MoM?"),
        _market(10, "Core CPI YoY in July 2027?"),
        _market(11, "Q4 US GDP growth above 2.5%?"),
        _market(12, "June Unemployment Rate?"),
        _market(13, "July Nonfarm Payrolls above 150k?"),
        _market(14, "Tariffs on EU autos in 2027?"),
        _market(15, "Supreme Court tariff ruling?"),
        _market(16, "Debt ceiling raised before Q3?"),
        _market(17, "S&P 500 end of 2027 above 7500?"),
    ]
    picked = apply_browse_first_ten_cap(pool, limit=17, cap=2, head_size=10)
    assert len(picked) == 17
    first_ten = picked[:10]
    assert not any(is_browse_intraday_up_or_down(m.name) for m in first_ten)

    counts = Counter(browse_template_key(m) for m in first_ten)
    assert all(c <= 2 for c in counts.values()), counts
    assert [m.id for m in picked[-2:]] == [1, 2]


def test_apply_browse_first_ten_cap_never_drops_when_pool_is_homogeneous():
    homogeneous = [
        _market(i, f"Spain General Election: Seat {i}", category="politics")
        for i in range(1, 13)
    ]
    out = apply_browse_first_ten_cap(homogeneous, limit=12, cap=2, head_size=10)
    assert len(out) == 12


def test_browse_intraday_sql_condition_matches_python_helper_for_all_dashes():
    cond_sql = str(
        browse_intraday_sql_condition(FuturesMarket.name).compile(
            dialect=postgresql.dialect(),
            compile_kwargs={"literal_binds": True},
        )
    )
    assert "ilike" in cond_sql.lower()

    # Evaluate the exact compiled SQL ILIKE clauses against candidate market titles.
    ilike_literals = [
        lit.replace("%%", "%")
        for lit in re.findall(r"ILIKE '([^']+)'", cond_sql, flags=re.IGNORECASE)
    ]
    assert ilike_literals[0].lower() == "%up or down%"
    short_patterns = [
        re.compile(".*".join(re.escape(p) for p in lit.split("%")), re.IGNORECASE | re.DOTALL)
        for lit in ilike_literals[1:]
    ]

    samples = [
        ("Silver Up or Down - June 15, 7:15PM-7:30PM ET", True),
        ("Silver Up or Down - June 15, 7:15PM\u20137:30PM ET", True),
        ("Gold Up or Down - June 15, 7:15PM\u20147:30PM ET", True),
        ("USD/MXN Up or Down \u2013 15 minutes", True),
        ("EUR/USD Up or Down - 5 minutes", True),
        ("Bitcoin Up or Down Hourly", True),
        ("Spain General Election Winner", False),
        ("Fed decision in June 2027?", False),
    ]
    for title, expected in samples:
        sql_match = ("up or down" in title.lower()) and any(
            rx.search(title) for rx in short_patterns
        )
        py_match = is_browse_intraday_up_or_down(title)
        assert sql_match is expected, f"SQL predicate mismatch for {title!r}"
        assert py_match is expected, f"Python predicate mismatch for {title!r}"
        assert sql_match == py_match


def _sql_sort_key_biggest(market: SimpleNamespace, src_counts: dict[str, int]):
    intraday = 1 if is_browse_intraday_up_or_down(market.name) else 0
    best = max(market.volume or 0, market.volume_24h or 0, float(market.liquidity or 0))
    vol_band = 0.0
    for threshold, pts in (
        (10_000_000, 7.0),
        (1_000_000, 6.0),
        (100_000, 5.0),
        (10_000, 4.0),
        (1_000, 3.0),
        (100, 2.0),
        (1, 1.0),
    ):
        if best >= threshold:
            vol_band = pts
            break
    v24 = market.volume_24h or 0
    v24_band = 1.5 if v24 >= 100_000 else (1.0 if v24 >= 10_000 else (0.5 if v24 >= 1_000 else 0.0))
    src_cnt = src_counts.get(market.canonical_market_key, 1) if market.canonical_market_key else 1
    tier_bonus = 1.0 if market.market_tier == 1 else (0.5 if market.market_tier == 2 else 0.0)
    score = vol_band + v24_band + (src_cnt - 1) * 1.5 + tier_bonus
    return (intraday, -score, -v24, -(market.volume or 0), -(float(market.liquidity or 0)), market.id)


class _BrowseSqlSession:
    """In-memory DB double that executes browse_futures ORDER BY / LIMIT / OFFSET literally."""

    def __init__(self, rows: list[SimpleNamespace], sort_mode: str = "biggest"):
        self._sort_mode = sort_mode
        if sort_mode == "soonest":
            far_future = datetime(2099, 1, 1, tzinfo=timezone.utc)
            self._ordered = sorted(
                rows,
                key=lambda m: (m.resolution_date is None, m.resolution_date or far_future, m.id),
            )
        else:
            by_cmk: dict[str, set[str]] = {}
            for m in rows:
                if m.canonical_market_key:
                    by_cmk.setdefault(m.canonical_market_key, set()).add(m.source)
            src_counts = {k: len(v) for k, v in by_cmk.items()}
            self._ordered = sorted(rows, key=lambda m: _sql_sort_key_biggest(m, src_counts))
        self.calls: list[tuple[int, int]] = []

    async def execute(self, stmt):
        page = stmt
        if self._sort_mode == "biggest":
            page = stmt.get_final_froms()[0].right.element
        limit_val = int(page._limit_clause.value)
        offset_val = int(page._offset_clause.value)
        self.calls.append((limit_val, offset_val))
        total = len(self._ordered)
        sliced = self._ordered[offset_val : offset_val + limit_val]
        result = MagicMock()
        result.unique.return_value.all.return_value = [(m, total) for m in sliced]
        return result


async def _walk_all_pages(db: _BrowseSqlSession, *, limit: int = 20, sort: str | None = None):
    seen_ids: list[int] = []
    pages: list[dict] = []
    offset = 0
    with (
        patch.object(futures_route, "_withheld_price_outcome_ids", AsyncMock(return_value=set())),
        patch.object(futures_route, "load_unsupported_opening_ids", AsyncMock(return_value=set())),
    ):
        while True:
            page = await futures_route.browse_futures(
                category="politics", q=None, sort=sort, limit=limit, offset=offset, db=db
            )
            pages.append(page)
            seen_ids.extend(item["id"] for item in page["items"])
            if not page["has_more"]:
                break
            offset += limit
    return seen_ids, pages


@pytest.mark.asyncio
async def test_browse_pagination_exact_once_across_dominant_series_and_window_boundary():
    # 125 markets (> BROWSE_REORDER_WINDOW=100): top 24 belong to one series ("Spain General Election: Seat N"),
    # remaining 101 are distinct markets so the reorder changes positions inside [0, 100) AND paging crosses 100.
    spain_rows = [
        _market(
            i,
            f"Spain General Election: Seat {i}",
            category="politics",
            volume=10_000_000 - i * 100,
            volume_24h=500_000 - i * 10,
            market_tier=1,
        )
        for i in range(1, 25)
    ]
    distinct_rows = [
        _market(
            100 + j,
            f"Referendum Question {''.join(chr(97 + ((j // 26**k) % 26)) for k in range(3))}",
            category="politics",
            volume=500_000 - j * 100,
            volume_24h=50_000 - j * 10,
            market_tier=2,
        )
        for j in range(1, 102)
    ]
    all_rows = spain_rows + distinct_rows

    db = _BrowseSqlSession(all_rows, sort_mode="biggest")
    seen_ids, pages = await _walk_all_pages(db, limit=20, sort=None)

    assert len(pages[0]["items"]) == 20
    first_ten_spain = [
        item for item in pages[0]["items"][:10] if item["name"].startswith("Spain General Election:")
    ]
    assert len(first_ten_spain) <= 2
    assert len(seen_ids) == 125
    assert len(set(seen_ids)) == 125
    assert set(seen_ids) == {m.id for m in all_rows}

    # Verify a slice straddling BROWSE_REORDER_WINDOW (offset=90, limit=30) matches full traversal.
    db_straddle = _BrowseSqlSession(all_rows, sort_mode="biggest")
    with (
        patch.object(futures_route, "_withheld_price_outcome_ids", AsyncMock(return_value=set())),
        patch.object(futures_route, "load_unsupported_opening_ids", AsyncMock(return_value=set())),
    ):
        straddle_page = await futures_route.browse_futures(
            category="politics", q=None, sort=None, limit=30, offset=90, db=db_straddle
        )
    assert [item["id"] for item in straddle_page["items"]] == seen_ids[90:120]
    assert db_straddle.calls == [(max(BROWSE_REORDER_WINDOW, 120), 0)]


@pytest.mark.asyncio
async def test_browse_pagination_exact_once_with_endash_intraday_and_soonest():
    base = datetime(2027, 6, 15, tzinfo=timezone.utc)
    rows = [
        _market(
            1,
            "Silver Up or Down - June 15, 7:15PM\u20137:30PM ET",
            category="economics",
            volume=50_000_000,
            volume_24h=5_000_000,
            resolution_date=base + timedelta(days=1),
        )
    ] + [
        _market(
            i,
            f"Macro Indicator {i}",
            category="economics",
            volume=1_000_000 - i * 1000,
            volume_24h=20_000 - i * 10,
            resolution_date=base + timedelta(days=i),
        )
        for i in range(2, 46)
    ]

    db_biggest = _BrowseSqlSession(rows, sort_mode="biggest")
    seen_biggest, pages_biggest = await _walk_all_pages(db_biggest, limit=20, sort="biggest")
    assert 1 not in [item["id"] for item in pages_biggest[0]["items"][:10]]
    assert seen_biggest[-1] == 1
    assert len(seen_biggest) == 45
    assert len(set(seen_biggest)) == 45

    db_soonest = _BrowseSqlSession(rows, sort_mode="soonest")
    seen_soonest, _ = await _walk_all_pages(db_soonest, limit=20, sort="soonest")
    assert seen_soonest[0] == 1
    assert len(seen_soonest) == 45
    assert len(set(seen_soonest)) == 45


def test_reorder_browse_window_preserves_every_input_item():
    items = [_market(i, f"Spain General Election: Seat {i}") for i in range(1, 35)]
    reordered = reorder_browse_window(items, cap=2, head_size=10)
    assert [m.id for m in reordered] != [m.id for m in items] or len(reordered) == 34
    assert sorted(m.id for m in reordered) == list(range(1, 35))
