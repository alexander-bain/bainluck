"""#14798 memory guard: worker-realtime tasks must not eagerly import all 58 web routes."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

BACKEND_ROOT = str(Path(__file__).resolve().parent.parent)


def _run_isolated(code: str) -> dict:
    raw = subprocess.check_output(
        [sys.executable, "-c", code],
        cwd=BACKEND_ROOT,
        text=True,
    )
    return json.loads(raw)


def test_routes_package_is_lazy_on_submodule_import():
    info = _run_isolated(
        """
import json, sys
import app.routes.title_feed_projection
print(json.dumps({
    "loaded_routes": sorted(m for m in sys.modules if m.startswith("app.routes.")),
}))
"""
    )
    loaded = set(info["loaded_routes"])
    assert "app.routes.title_feed_projection" in loaded
    for unrelated in ("app.routes.admin", "app.routes.events", "app.routes.feed", "app.routes.futures"):
        assert unrelated not in loaded, f"unexpected eager import of {unrelated}: {sorted(loaded)}"


def test_venue_poll_build_units_imports_zero_routes():
    info = _run_isolated(
        """
import json, sys
from app.tasks.venue_poll_30s import build_units
units = build_units(
    "polymarket",
    [
        (1, "100", 10, "0xabc", "LeBron James: Points O/U 24.5", True),
        (2, "200", 20, "0xdef", "Lakers vs. Celtics", True),
    ],
)
print(json.dumps({
    "loaded_routes": sorted(m for m in sys.modules if m == "app.routes" or m.startswith("app.routes.")),
    "unit_keys": [u.key for u in units],
    "kickoff_player_props": sorted(units[0].kickoff_player_props),
}))
"""
    )
    assert info["loaded_routes"] == []
    assert info["unit_keys"] == ["100"]
    assert info["kickoff_player_props"] == [1]


def test_routes_exports_and_reexports_remain_intact():
    import app.routes as routes
    from app.routes import events, feed, metrickit
    from app.utils import game_market_classification as gmc

    assert events._classify_game_market is gmc._classify_game_market
    assert events._PLAYER_PROP_RE is gmc._PLAYER_PROP_RE
    assert events._TICKER_PERIOD_MAP is gmc._TICKER_PERIOD_MAP
    assert hasattr(feed, "get_feed")
    assert "metrickit" in routes.__all__
    assert hasattr(metrickit, "ACCEPTED_KINDS")
