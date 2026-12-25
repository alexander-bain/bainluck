"""#219E Item 3 (BAINLUCK-SZ): market_metadata must stay object-shaped.

The market-shape backfill concatenated a shape object onto existing metadata
with `COALESCE(market_metadata, '{}') || jsonb_build_object(...)`. COALESCE only
replaces SQL NULL — a jsonb value of `null` (JSON null) slips through, and
`'null'::jsonb || '{...}'::jsonb` evaluates to the ARRAY `[null, {...}]` (a
Postgres jsonb-concat quirk). ~369 rows ended up array-shaped, and `dict()` on
that raised "cannot convert dictionary update sequence element #0 to a
sequence", killing hook generation for the market.

Guard both ends: the writer must coalesce NON-OBJECTS (not just NULL) before the
concat, and the reader must tolerate/recover a malformed array.
"""

import inspect
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy.dialects import postgresql

from app.tasks.backfill_market_shapes import _backfill_market_shapes
from app.tasks.enrich_markets import _metadata_dict, _metadata_with
from tests.test_enrich_market_hooks_requires_evidence_5461 import (
    _OUTCOMES,
    _FakeMarket,
    _run_task,
)


def test_shape_writer_guards_against_non_object_metadata():
    """The `||` left operand must be forced to an object, not bare COALESCE."""
    src = inspect.getsource(_backfill_market_shapes)
    assert "jsonb_build_object('shape'" in src, "shape writer shape changed"
    # bare COALESCE(market_metadata, '{}') does NOT catch JSON null / arrays and
    # produces [null, {...}] — the corruption. The object-typed guard must exist.
    assert "jsonb_typeof(market_metadata) = 'object'" in src, (
        "shape writer must coalesce NON-OBJECT metadata (json null / array / "
        "scalar) to '{}' before the || concat, or it recreates the [null, {...}] "
        "array corruption (#219E / BAINLUCK-SZ)"
    )
    assert "COALESCE(market_metadata, '{}'::jsonb)\n" not in src, (
        "the bare COALESCE that caused the corruption must be gone"
    )


@pytest.mark.asyncio
async def test_a_market_with_array_metadata_still_gets_its_hook(monkeypatch):
    """The row that killed hook generation (#219E / BAINLUCK-SZ), through the real job."""
    kickoff = datetime.now(timezone.utc) + timedelta(days=2)
    market = _FakeMarket(
        id=2, name="Gulls vs Owls", resolution_date=kickoff, event_id=7,
        market_metadata=[None, {"shape": {"kind": "binary"}}],
    )

    stats, session, _client = await _run_task(
        monkeypatch, market, _OUTCOMES, event_row=(kickoff, "Owls", "Gulls")
    )

    assert (stats["generated"], stats["errors"]) == (1, 0)
    assert session.updates[0]["hook_description"] == "A sentence."


def test_the_merge_keeps_the_object_inside_an_array():
    """What the row keeps is decided in SQL; ``test_one_bad_market_does_not_end_the_run_11727``
    says which shapes, and the same rule in Python is the reader's."""
    assert _metadata_dict([None, {"shape": {"kind": "binary"}}]) == {"shape": {"kind": "binary"}}
    assert _metadata_dict([None, 3]) == _metadata_dict(None) == _metadata_dict("x") == {}
    sql = str(_metadata_with({"own": 1}).compile(dialect=postgresql.dialect()))
    assert "jsonb_path_query_first(futures_markets.market_metadata" in sql
