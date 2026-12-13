"""Guards for #14658: fold container_member single-date markets beside their
parent field ladder in /api/events/search, and expose parent_ladder on
GET /api/futures/{id} for single-date pages.
"""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.routes.events import (
    _search_ladder_member_folded_ids,
    _select_search_futures_page_with_ladder_fold,
)
from app.routes.futures import _container_member_parent_ladder


def _market(
    market_id: int,
    *,
    market_type: str = "field",
    group_id: str | None = "polymarket:22448",
    name: str = "Sample market",
) -> SimpleNamespace:
    return SimpleNamespace(
        id=market_id,
        market_type=market_type,
        group_id=group_id,
        name=name,
    )


class TestSearchLadderMemberFold14658:
    def test_folds_container_member_when_same_group_ladder_is_listed(self):
        ladder = _market(112868, market_type="field", group_id="polymarket:22448")
        dec_2026 = _market(13791150, market_type="container_member", group_id="polymarket:22448")
        dec_2027 = _market(73766265, market_type="container_member", group_id="polymarket:22448")
        other = _market(999, market_type="winner", group_id="polymarket:999")

        folded = _search_ladder_member_folded_ids([dec_2026, ladder, dec_2027, other])
        assert folded == {13791150, 73766265}

        page, pool_folded = _select_search_futures_page_with_ladder_fold(
            [dec_2026, ladder, dec_2027, other], page_size=10
        )
        assert [m.id for m in page] == [112868, 999]
        assert pool_folded == {13791150, 73766265}

    def test_keeps_container_member_when_parent_ladder_is_absent(self):
        dec_2027 = _market(73766265, market_type="container_member", group_id="polymarket:22448")
        unrelated_ladder = _market(222, market_type="field", group_id="polymarket:other")

        folded = _search_ladder_member_folded_ids([dec_2027, unrelated_ladder])
        assert folded == set()

        page, pool_folded = _select_search_futures_page_with_ladder_fold(
            [dec_2027, unrelated_ladder], page_size=10
        )
        assert [m.id for m in page] == [73766265, 222]
        assert pool_folded == set()

    def test_keeps_container_member_on_page_when_parent_ladder_overflows_page_size(self):
        fillers = [
            _market(100 + i, market_type="winner", group_id=f"polymarket:g{i}")
            for i in range(9)
        ]
        dec_2027 = _market(73766265, market_type="container_member", group_id="polymarket:22448")
        # 12th surviving row: even after folding dec_2027, rank 12 still sits outside top 10.
        extra = _market(300, market_type="winner", group_id="polymarket:extra")
        far_ladder = _market(112868, market_type="field", group_id="polymarket:22448")

        pool = [*fillers, dec_2027, extra, far_ladder]
        page, pool_folded = _select_search_futures_page_with_ladder_fold(pool, page_size=10)
        assert 73766265 in [m.id for m in page]
        assert pool_folded == {73766265}


class TestContainerMemberParentLadder14658:
    @pytest.mark.asyncio
    async def test_returns_parent_ladder_for_container_member(self):
        result = SimpleNamespace(first=lambda: (112868, "Taylor Swift pregnant by...?"))
        db = SimpleNamespace(execute=AsyncMock(return_value=result))
        market = _market(73766265, market_type="container_member", group_id="polymarket:22448")

        parent = await _container_member_parent_ladder(db, market)
        assert parent == {"id": 112868, "name": "Taylor Swift pregnant by...?"}
        db.execute.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_skips_db_for_non_container_member_or_missing_group(self):
        db = SimpleNamespace(execute=AsyncMock())
        field_market = _market(112868, market_type="field", group_id="polymarket:22448")
        groupless = _market(555, market_type="container_member", group_id=None)

        assert await _container_member_parent_ladder(db, field_market) is None
        assert await _container_member_parent_ladder(db, groupless) is None
        db.execute.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_returns_none_when_no_open_field_sibling_exists(self):
        result = SimpleNamespace(first=lambda: None)
        db = SimpleNamespace(execute=AsyncMock(return_value=result))
        market = _market(73766265, market_type="container_member", group_id="polymarket:22448")

        assert await _container_member_parent_ladder(db, market) is None
        db.execute.assert_awaited_once()
