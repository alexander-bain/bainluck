"""Unit tests for Ruling 480: A — Browse by category ranking helpers."""

from __future__ import annotations

from collections import Counter
from datetime import datetime
from types import SimpleNamespace

from app.utils.browse_ranking import (
    apply_browse_first_ten_cap,
    browse_template_key,
    is_browse_intraday_up_or_down,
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
        outcomes=[],
    )


def test_is_browse_intraday_up_or_down_catches_economics_15m_contracts():
    assert is_browse_intraday_up_or_down("USD/MXN Up or Down – 15 minutes") is True
    assert is_browse_intraday_up_or_down("EUR/USD Up or Down – 15 minutes") is True
    assert is_browse_intraday_up_or_down("Silver Up or Down - November 29, 7:15PM-7:30PM ET") is True
    assert is_browse_intraday_up_or_down("Gold Up or Down - November 29, 7:15PM-7:30PM ET") is True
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
        _market(6, "#1 on the Billboard Hot 100 chart for the Week of Dec 5, 2026?", category="entertainment")
    )
    k_bb_2 = browse_template_key(
        _market(7, "#2 on the Billboard 200 chart for the Week of Dec 5, 2026?", category="entertainment")
    )
    assert k_bb_1 == k_bb_2 == "tpl:billboard_chart"


def test_apply_browse_first_ten_cap_demotes_intraday_and_caps_templates():
    pool = [
        _market(1, "Silver Up or Down - November 29, 7:15PM-7:30PM ET"),
        _market(2, "USD/JPY Up or Down – 15 minutes"),
        _market(3, "Fed decision in December?"),
        _market(4, "Fed Decision in January?"),
        _market(5, "Fed decision in March?"),
        _market(6, "Fed decision in May?"),
        _market(7, "US recession in 2027?"),
        _market(8, "How high will inflation get in 2026?"),
        _market(9, "October 2026 CPI MoM?"),
        _market(10, "Core CPI YoY in November 2026?"),
        _market(11, "Q4 US GDP growth above 2.5%?"),
        _market(12, "November Unemployment Rate?"),
        _market(13, "December Nonfarm Payrolls above 150k?"),
        _market(14, "Tariffs on EU autos in 2026?"),
        _market(15, "Supreme Court tariff ruling?"),
        _market(16, "Debt ceiling raised before Q3?"),
        _market(17, "S&P 500 end of 2026 above 6500?"),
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
