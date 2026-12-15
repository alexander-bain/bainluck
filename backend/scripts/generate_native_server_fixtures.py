"""Generate synthetic server-built JSON fixtures for BainLuckTests (lesson 497).

Every payload is produced directly by the backend's own response builders from
100% synthetic, made-up markets, cards, names, and numbers — never live data or
production answers. Both this generator and ``tests/test_native_server_fixture_parity.py``
verify that what the server emits and what ``ios/`` decodes cannot drift apart.
"""

from __future__ import annotations

import asyncio
from datetime import date, datetime, timedelta, timezone
import json
from pathlib import Path
import sys
from types import SimpleNamespace
from typing import Any

BACKEND_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = BACKEND_DIR.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.routes.admin import admin_access_levels_me
from app.routes.admin_utils import (
    ACCOUNT_ACCESS_LEVEL_STATE_ATTR,
    ACCOUNT_USER_DISPLAY_NAME_STATE_ATTR,
    ACCOUNT_USER_EMAIL_STATE_ATTR,
    ACCOUNT_USER_ID_STATE_ATTR,
)
from app.utils import daily_label_set, guess_daily, unified_labeling

FIXTURE_DIR = (
    REPO_ROOT / "ios" / "Bain Luck" / "BainLuckTests" / "Fixtures" / "ServerBuilt"
)

FIXTURE_DAY = date(2025, 4, 15)
FIXTURE_FROZEN_AT = datetime(2025, 4, 15, 13, 0, tzinfo=timezone.utc)


def _synthetic_market_detail(
    market_id: int,
    outcomes: list[tuple[str, float]],
    *,
    stamp: str,
    name: str,
) -> dict[str, Any]:
    return {
        "id": market_id,
        "name": name,
        "status": "open",
        "representation": "verified_title",
        "outcomes": [
            {
                "id": market_id * 100 + idx,
                "name": outcome_name,
                "probability": prob,
                "rendered_percent": round(prob * 100),
                "last_updated": stamp,
            }
            for idx, (outcome_name, prob) in enumerate(outcomes, start=1)
        ],
    }


def _build_synthetic_daily_pack_and_snapshot() -> tuple[dict[str, Any], list[dict[str, Any]]]:
    stamp = (FIXTURE_FROZEN_AT - timedelta(hours=1)).isoformat()
    base = 990000
    details: dict[int, dict[str, Any]] = {
        base + 1: _synthetic_market_detail(base + 1, [("Yes", 0.22), ("No", 0.78)], stamp=stamp, name="Harbor Wind Market"),
        base + 2: _synthetic_market_detail(base + 2, [("Yes", 0.74), ("No", 0.26)], stamp=stamp, name="Rail Tunnel Market"),
        base + 3: _synthetic_market_detail(base + 3, [("Yes", 0.36), ("No", 0.64)], stamp=stamp, name="Museum Opening Market"),
        base + 4: _synthetic_market_detail(base + 4, [("Yes", 0.68), ("No", 0.32)], stamp=stamp, name="Comet Pass Market"),
        base + 5: _synthetic_market_detail(base + 5, [("Yes", 0.29), ("No", 0.71)], stamp=stamp, name="Deep Probe Market"),
        base + 6: _synthetic_market_detail(base + 6, [("Yes", 0.35), ("No", 0.65)], stamp=stamp, name="Solar Sail Market"),
        base + 7: _synthetic_market_detail(base + 7, [("Yes", 0.61), ("No", 0.39)], stamp=stamp, name="Bridge Coating Market"),
        base + 8: _synthetic_market_detail(base + 8, [("Yes", 0.22), ("No", 0.78)], stamp=stamp, name="Coastal Regatta Market"),
        base + 9: _synthetic_market_detail(base + 9, [("Yes", 0.41), ("No", 0.59)], stamp=stamp, name="Quiet Basin Market"),
        base + 10: _synthetic_market_detail(base + 10, [("Yes", 0.62), ("No", 0.38)], stamp=stamp, name="Pilot Battery Market"),
        base + 11: _synthetic_market_detail(base + 11, [("Yes", 0.83), ("No", 0.17)], stamp=stamp, name="Alpine Bowl Market"),
        base + 12: _synthetic_market_detail(
            base + 12,
            [("Oak", 0.44), ("Pine", 0.28), ("Birch", 0.17), ("Cedar", 0.11)],
            stamp=stamp,
            name="Fiction Imprint Market",
        ),
        base + 13: _synthetic_market_detail(base + 13, [("Yes", 0.72), ("No", 0.28)], stamp=stamp, name="Cup Lead Market"),
        base + 14: _synthetic_market_detail(base + 14, [("Yes", 0.28), ("No", 0.72)], stamp=stamp, name="Bike Trips Market"),
        base + 15: _synthetic_market_detail(base + 15, [("Yes", 0.67), ("No", 0.33)], stamp=stamp, name="Hall Sellout Market"),
        base + 16: _synthetic_market_detail(base + 16, [("Yes", 0.78), ("No", 0.22)], stamp=stamp, name="Coast Swell Market"),
        base + 17: _synthetic_market_detail(base + 17, [("Yes", 0.24), ("No", 0.76)], stamp=stamp, name="Kite Breeze Market"),
    }

    easy_cards = [
        {
            "id": "e1",
            "kind": "side",
            "topic": "Odd stuff",
            "emoji": "🌌",
            "extras": ["❄️", "🧭"],
            "prompt": "Green aurora spotted over synthetic Harbor Station",
            "short": "Harbor aurora",
            "context": "Synthetic forecast outlook.",
            "source": {"market_id": base + 1, "outcome_name": "Yes"},
        },
        {
            "id": "e2",
            "kind": "versus",
            "ours": True,
            "topic": "Sports",
            "emoji": "☄️",
            "prompt": "Which is more likely?",
            "short": "Comet vs Probe",
            "context": "Made-up viewing window comparison.",
            "options": [
                {"market_id": base + 4, "outcome_name": "Yes", "label": "Bright comet visible", "short": "Comet", "emoji": "🔭"},
                {"market_id": base + 5, "outcome_name": "Yes", "label": "Deep probe hits floor", "short": "Probe", "emoji": "🌊"},
            ],
        },
        {
            "id": "e3",
            "kind": "side",
            "topic": "Stars",
            "emoji": "🏛️",
            "extras": ["🖼️", "🎟️"],
            "prompt": "North tunnel line opens ahead of schedule",
            "short": "Tunnel line",
            "context": "Synthetic municipal schedule.",
            "source": {"market_id": base + 2, "outcome_name": "Yes"},
        },
        {
            "id": "e4",
            "kind": "versus",
            "ours": True,
            "topic": "Odd stuff",
            "emoji": "⛴️",
            "prompt": "Which is more likely?",
            "short": "Sail vs Coating",
            "context": "Synthetic engineering comparison.",
            "options": [
                {"market_id": base + 6, "outcome_name": "Yes", "label": "Solar sail test deploys", "short": "Sail", "emoji": "⚡"},
                {"market_id": base + 7, "outcome_name": "Yes", "label": "Bridge repaint wraps", "short": "Coating", "emoji": "🎨"},
            ],
        },
        {
            "id": "e5",
            "kind": "side",
            "topic": "Stars",
            "emoji": "🎭",
            "extras": ["🎻", "✨"],
            "prompt": "Civic art annex opens in October",
            "short": "Art annex",
            "context": "Synthetic venue schedule.",
            "source": {"market_id": base + 3, "outcome_name": "Yes"},
        },
    ]

    medium_cards = [
        {
            "id": "m1",
            "kind": "four",
            "topic": "Sports",
            "emoji": "⛵",
            "extras": ["💨", "🏁"],
            "prompt": "Chance synthetic coastal regatta finishes under four hours",
            "short": "Regatta speed",
            "context": "Made-up wind notes.",
            "source": {"market_id": base + 8, "outcome_name": "Yes"},
        },
        {
            "id": "m2",
            "kind": "four",
            "topic": "Odd stuff",
            "emoji": "🌋",
            "extras": ["🛰️", "🪨"],
            "prompt": "Synthetic basin stays quiet all week",
            "short": "Quiet basin",
            "context": "Made-up sensor log.",
            "source": {"market_id": base + 9, "outcome_name": "Yes"},
        },
        {
            "id": "m3",
            "kind": "leader",
            "topic": "Stars",
            "emoji": "📚",
            "prompt": "Which synthetic fiction imprint is most likely to lead autumn?",
            "short": "Fiction imprint",
            "context": "Made-up catalog order totals.",
            "market_id": base + 12,
            "options": [
                {"outcome_name": "Oak", "label": "Oak Press", "short": "Oak", "emoji": "🌳"},
                {"outcome_name": "Pine", "label": "Pine House", "short": "Pine", "emoji": "🌲"},
                {"outcome_name": "Birch", "label": "Birch Books", "short": "Birch", "emoji": "🍃"},
                {"outcome_name": "Cedar", "label": "Cedar Editions", "short": "Cedar", "emoji": "🪵"},
            ],
        },
        {
            "id": "m4",
            "kind": "four",
            "topic": "Odd stuff",
            "emoji": "🧪",
            "extras": ["🔬", "⚗️"],
            "prompt": "Pilot battery hits cycle benchmark",
            "short": "Cell test",
            "context": "Made-up bench trials.",
            "source": {"market_id": base + 10, "outcome_name": "Yes"},
        },
        {
            "id": "m5",
            "kind": "four",
            "topic": "Sports",
            "emoji": "⛷️",
            "extras": ["🏔️", "🌨️"],
            "prompt": "Alpine bowl opens next weekend",
            "short": "Alpine bowl",
            "context": "Made-up mountain report.",
            "source": {"market_id": base + 11, "outcome_name": "Yes"},
        },
    ]

    hard_Specs = [
        ("h1", "Sports", "🏹", ["🎯", "🥇"], "Top seed holds overall cup lead", "Seed lead", base + 13),
        ("h2", "Odd stuff", "🚲", ["🛣️", "🌱"], "Bike-share trips pass synthetic monthly mark", "Bike trips", base + 14),
        ("h3", "Stars", "🎻", ["🎼", "🏛️"], "Symphony hall sells out synthetic premiere", "Premiere sellout", base + 15),
        ("h4", "Sports", "🏄", ["🌊", "☀️"], "Synthetic swell reaches peak marker", "Coast swell", base + 16),
        ("h5", "Stars", "🪁", ["🌬️", "🏖️"], "Festival afternoon holds steady breeze", "Kite breeze", base + 17),
    ]
    hard_roasts = [
        ("{g}%? {n} {is} far past {w}% — missed by {d}.", "{n} {was} too cautious at {g}% against {w}%."),
        ("{n} {has} jumped to {g}% against {w}% (off by {d}).", "{n} stay{s} low at {g}% while {w}% leads."),
        ("{g}%?! {n} {has} gone all in ({d} high).", "{g}% is barely trying — {n} {is} way under {w}%."),
        ("{n} {is} riding {g}% above {w}%.", "{n} {was} {d} short at {g}%."),
        ("{n} aim{s} at {g}% over {w}%.", "{n} {has} picked {g}% when the world says {w}%."),
    ]
    hard_cards = [
        {
            "id": cid,
            "kind": "chance",
            "topic": topic,
            "emoji": emoji,
            "extras": extras,
            "prompt": prompt,
            "short": short,
            "context": "Synthetic daily card.",
            "source": {"market_id": mid, "outcome_name": "Yes"},
            "roastHigh": roast_high,
            "roastLow": roast_low,
        }
        for (cid, topic, emoji, extras, prompt, short, mid), (roast_high, roast_low) in zip(
            hard_Specs, hard_roasts, strict=True
        )
    ]

    schedule_day = {
        "steps": [
            {"name": "Easy", "how": "Above or below 50%? Which is more likely? One tap each."},
            {"name": "Medium", "how": "Pick one of four."},
            {"name": "Hard", "how": "Slide to the number. Closest wins."},
        ],
        "topics": ["Odd stuff", "Sports", "Stars"],
        "step_cards": {"easy": easy_cards, "medium": medium_cards, "hard": hard_cards},
        "spares": {"easy": [], "medium": [], "hard": []},
    }
    raw_pack, provenance = guess_daily.build_daily_pack(
        FIXTURE_DAY,
        schedule_day,
        details,
        FIXTURE_FROZEN_AT,
    )
    pack_with_targets = guess_daily.attach_follow_targets_to_pack(raw_pack, provenance)
    return pack_with_targets, provenance


def build_guess_today_payload() -> dict[str, Any]:
    """Build the exact `GET /api/guess/today` envelope from server builders."""
    pack, _ = _build_synthetic_daily_pack_and_snapshot()
    return {
        "day": FIXTURE_DAY.isoformat(),
        "today_day": FIXTURE_DAY.isoformat(),
        "is_today": True,
        "edition_code": pack["code"],
        "frozen_at": FIXTURE_FROZEN_AT.isoformat(),
        "pack": pack,
    }


def build_guess_group_board_payload_fixture(today_payload: dict[str, Any]) -> dict[str, Any]:
    """Build `GET /api/guess/groups/{code}` directly via `build_group_board_payload`."""
    pack = today_payload["pack"]

    class _FakeScalarResult:
        def __init__(self, rows: list[Any]) -> None:
            self._rows = rows

        def all(self) -> list[Any]:
            return list(self._rows)

    class _FakeDB:
        def __init__(self, rows: list[Any]) -> None:
            self._rows = rows

        async def scalars(self, stmt: Any) -> _FakeScalarResult:
            if "guess_user_games" in str(stmt):
                return _FakeScalarResult([])
            return _FakeScalarResult(self._rows)

    edition = SimpleNamespace(
        day_pt=FIXTURE_DAY,
        edition_code=today_payload["edition_code"],
        pack_json=pack,
    )
    entries = [
        SimpleNamespace(
            id=101,
            nickname="Quinn",
            answers=[0, 0, 1, 1, 0, 1, 3, 0, 0, 2, 55, 42, 65, 70, 50],
            step_times=[18, 24, 31],
        ),
        SimpleNamespace(
            id=102,
            nickname="Morgan",
            answers=[0, 1, 1, 0, 0, 0, 2, 1, 0, 1, 50, 35, 60, 62, 40],
            step_times=[22, 29, 34],
        ),
    ]
    return asyncio.run(guess_daily.build_group_board_payload(_FakeDB(entries), edition, "fixture-board"))


def build_access_levels_me_fixture() -> dict[str, Any]:
    """Build `GET /api/admin/access-levels/me` directly via `admin_access_levels_me`."""
    state = SimpleNamespace()
    setattr(state, ACCOUNT_ACCESS_LEVEL_STATE_ATTR, "labeler")
    setattr(state, ACCOUNT_USER_EMAIL_STATE_ATTR, "labeler@example.com")
    setattr(state, ACCOUNT_USER_DISPLAY_NAME_STATE_ATTR, "Casey")
    setattr(state, ACCOUNT_USER_ID_STATE_ATTR, 9001)
    request = SimpleNamespace(state=state, headers={}, cookies={}, query_params={})
    return asyncio.run(admin_access_levels_me(request))


def _build_synthetic_daily_label_spec() -> dict[str, Any]:
    candidates = []
    for idx in range(1, 17):
        candidates.append(
            {
                "item_key": f"futures:{88000 + idx}",
                "type": "futures",
                "title": f"Synthetic Contender {idx} wins the regional finals?",
                "category": "sports",
                "score": float(100 - idx),
                "card": {
                    "type": "futures",
                    "headline": f"Synthetic Contender {idx} stands at 61 percent right now",
                    "data": {
                        "id": 88000 + idx,
                        "name": f"Synthetic Contender {idx} wins the regional finals?",
                        "llm_sport_category": "sports",
                        "sport_name": "Sports",
                        "sources": ["kalshi", "polymarket"],
                        "resolution_date": "2025-07-01",
                        "top_outcomes": [
                            {"name": "Yes", "probability": 0.61, "rendered_percent": 61},
                            {"name": "No", "probability": 0.39, "rendered_percent": 39},
                        ],
                    },
                },
            }
        )
    # Reserve a separate sports card for practice. The default examples are
    # outside this reviewer's topics, and the native test decodes a full example.
    practice = daily_label_set.feed_candidate_to_triage_card(candidates.pop())
    assert practice is not None
    kept = [
        card
        for cand in candidates[-2:]
        if (card := daily_label_set.feed_candidate_to_triage_card(cand)) is not None
    ]
    spec = daily_label_set.build_daily_triage_spec(
        {"candidates": candidates, "served_order": [c["item_key"] for c in candidates]},
        day_str=FIXTURE_DAY.isoformat(),
        today_str=FIXTURE_DAY.isoformat(),
        grader="casey",
        allowed_categories=["sports"],
        owner_kept_cards=kept,
    )
    spec["examples"] = [
        {
            **practice,
            "correct_answer": "keep",
            "rule_tip": "Check the team and the percentage against the card.",
            "explanation": "The headline gives the same contender and chance as the card.",
        }
    ]
    return spec


def build_ranking_label_batches_fixture(daily_spec: dict[str, Any]) -> dict[str, Any]:
    """Build `GET /api/admin/ranking/label/batches` envelope via `list_batches_payload`."""
    return {
        "grader": "casey",
        "allowed_categories": ["sports"],
        "daily_streak": 2,
        "flagged_resolved_count": 0,
        "flagged_resolved_message": None,
        "daily_status_message": None,
        "batches": unified_labeling.list_batches_payload(
            daily_spec=daily_spec,
            allowed_categories=["sports"],
        ),
    }


def build_ranking_label_batch_fixture(daily_spec: dict[str, Any]) -> dict[str, Any]:
    """Build `GET /api/admin/ranking/label/batch/{id}` payload via `build_batch_payload`."""
    payload = unified_labeling.build_batch_payload(
        daily_spec["batch_id"],
        spec_override=daily_spec,
        allowed_categories=["sports"],
    )
    payload["check_score"] = {"checks_correct": 1, "checks_total": 1, "accuracy_pct": 100.0}
    payload["daily_streak"] = 2
    payload["flagged_resolved_count"] = 0
    payload["flagged_resolved_message"] = None
    return payload


def build_all_fixtures() -> dict[str, dict[str, Any]]:
    guess_today = build_guess_today_payload()
    guess_group_board = build_guess_group_board_payload_fixture(guess_today)
    access_levels_me = build_access_levels_me_fixture()
    daily_spec = _build_synthetic_daily_label_spec()
    ranking_label_batches = build_ranking_label_batches_fixture(daily_spec)
    ranking_label_batch = build_ranking_label_batch_fixture(daily_spec)
    return {
        "guess_today.json": guess_today,
        "guess_group_board.json": guess_group_board,
        "access_levels_me.json": access_levels_me,
        "ranking_label_batches.json": ranking_label_batches,
        "ranking_label_batch.json": ranking_label_batch,
    }


def main() -> None:
    FIXTURE_DIR.mkdir(parents=True, exist_ok=True)
    fixtures = build_all_fixtures()
    for filename, payload in fixtures.items():
        path = FIXTURE_DIR / filename
        path.write_text(
            json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        print(f"wrote {path.relative_to(REPO_ROOT)}")


if __name__ == "__main__":
    main()
