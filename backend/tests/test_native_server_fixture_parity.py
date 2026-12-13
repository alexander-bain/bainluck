"""Parity check between backend response builders and checked-in ios/ fixtures (lesson 497).

Re-runs ``scripts/generate_native_server_fixtures.py`` and fails immediately if any
checked-in JSON fixture under ``ios/Bain Luck/BainLuckTests/Fixtures/ServerBuilt/``
differs from what the server's own builders emit.
"""

from __future__ import annotations

import json
from pathlib import Path
import sys

BACKEND_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = BACKEND_DIR.parent
SCRIPTS_DIR = BACKEND_DIR / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from generate_native_server_fixtures import FIXTURE_DIR, build_all_fixtures


def test_checked_in_native_server_fixtures_match_server_builders_exactly():
    expected_fixtures = build_all_fixtures()
    checked_in_files = sorted(p.name for p in FIXTURE_DIR.glob("*.json"))
    assert checked_in_files == sorted(expected_fixtures.keys()), (
        f"Checked-in fixture set drifted: {checked_in_files} != {sorted(expected_fixtures.keys())}"
    )

    for filename, expected_payload in expected_fixtures.items():
        fixture_path = FIXTURE_DIR / filename
        raw = fixture_path.read_text(encoding="utf-8")
        assert raw.strip(), f"{fixture_path} must not be empty"
        loaded = json.loads(raw)
        assert loaded == expected_payload, (
            f"Fixture {fixture_path.relative_to(REPO_ROOT)} drifted from its server builder. "
            "Run backend/scripts/generate_native_server_fixtures.py to regenerate."
        )
        expected_text = json.dumps(expected_payload, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
        assert raw == expected_text, (
            f"Fixture {fixture_path.relative_to(REPO_ROOT)} formatting drifted from generator output."
        )


def test_guess_today_fixture_carries_real_15_card_shape_and_nullable_cointaps():
    today_path = FIXTURE_DIR / "guess_today.json"
    today = json.loads(today_path.read_text(encoding="utf-8"))
    pack = today["pack"]
    assert len(pack["cards"]) == 15
    assert len(pack["coinTaps"]) == 15
    assert all(isinstance(v, int) and not isinstance(v, bool) for v in pack["coinTaps"][:10])
    assert all(v is None for v in pack["coinTaps"][10:])
    assert all("follow_targets" in card for card in pack["cards"])
