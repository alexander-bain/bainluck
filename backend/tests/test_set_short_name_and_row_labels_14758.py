"""#14758: Server short names for sets (`short_name`) and short row labels (`short_label`)."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from app.utils.roundup_containers import (
    CONTAINERS_DATA_DIR,
    RoundupMembers,
    build_roundup_producer_from_definition,
    compose_roundup_container,
    compose_roundup_feed_item,
    load_roundup_definition,
)
from app.utils.container_machinery import (
    discover_machinery_candidate_paths,
    load_machinery_definition,
)
from app.utils.sibling_family import produce_sibling_family
from tests.finished_cards import BY_DECEMBER_31_DEFINITION_PATH


NOW = datetime(2026, 10, 15, 18, 0, tzinfo=timezone.utc)


class _FrozenDatetime(datetime):
    @classmethod
    def now(cls, tz=None):
        return NOW.astimezone(tz) if tz is not None else NOW.replace(tzinfo=None)


@pytest.fixture(autouse=True)
def _freeze_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.utils.sibling_family.datetime", _FrozenDatetime)


def _binary_market(
    mid: int,
    name: str,
    yes_prob: float,
    *,
    group_id: str,
    res_iso: str = "2027-04-20T23:59:00+00:00",
) -> dict:
    obs = "2026-10-15T17:58:00+00:00"
    return {
        "id": mid,
        "name": name,
        "status": "open",
        "source": "polymarket",
        "group_id": group_id,
        "sport": "hockey",
        "sport_name": "Hockey",
        "category": "hockey",
        "llm_sport_category": "hockey",
        "market_tier": 2,
        "market_type": "yes_no",
        "mutually_exclusive": True,
        "resolution_date": res_iso,
        "updated_at": obs,
        "outcomes": [
            {
                "id": mid * 10 + 1,
                "name": "Yes",
                "probability": yes_prob,
                "last_updated": obs,
            },
            {
                "id": mid * 10 + 2,
                "name": "No",
                "probability": round(1.0 - yes_prob, 4),
                "last_updated": obs,
            },
        ],
    }


class _Scalars:
    def __init__(self, rows: list[dict]) -> None:
        self._rows = rows

    def all(self) -> list[dict]:
        return list(self._rows)


class _Result:
    def __init__(self, rows: list[dict]) -> None:
        self._rows = rows

    def scalars(self) -> _Scalars:
        return _Scalars(self._rows)


class _FakeDb:
    def __init__(self, rows: list[dict]) -> None:
        self._rows = rows

    async def execute(self, _stmt) -> _Result:
        return _Result(self._rows)


def test_single_comparison_definitions_emit_short_name_on_container_and_ref() -> None:
    oscars_def = load_roundup_definition(
        CONTAINERS_DATA_DIR / "roundup-oscars-best-picture.json"
    )
    assert oscars_def.get("short_name") == "Oscars Best Picture"
    oscars_prod = build_roundup_producer_from_definition(oscars_def)

    members = RoundupMembers(
        [
            {
                "type": "market",
                "id": 9001,
                "destination": {
                    "kind": "market",
                    "id": 9001,
                    "web": "/futures/9001",
                    "api": "/api/futures/9001",
                },
                "card": {
                    "id": 9001,
                    "name": "Oscars Best Picture Winner",
                    "status": "open",
                    "top_outcomes": [
                        {"id": 1, "name": "The Odyssey", "probability": 0.48}
                    ],
                },
                "event_id": None,
            }
        ],
        [{"market_id": 9001, "label": "The Odyssey", "probability": 0.48}],
        title="The Odyssey leads Best Picture with 48% chance",
        short_name=oscars_prod.short_name,
    )
    container_payload = compose_roundup_container(oscars_prod, members)
    feed_payload = compose_roundup_feed_item(oscars_prod, members)

    assert container_payload is not None
    assert feed_payload is not None
    assert container_payload["container"]["short_name"] == "Oscars Best Picture"
    assert (
        feed_payload["data"]["collection_ref"]["short_name"]
        == "Oscars Best Picture"
    )


def test_mixed_or_theme_sets_omit_short_name() -> None:
    mixed_def = load_roundup_definition(BY_DECEMBER_31_DEFINITION_PATH)
    assert "short_name" not in mixed_def
    mixed_prod = build_roundup_producer_from_definition(mixed_def)

    members = RoundupMembers(
        [
            {
                "id": 8801,
                "name": "Mixed Market One",
                "status": "open",
                "top_outcomes": [{"id": 1, "name": "Yes", "probability": 0.55}],
            }
        ],
        [{"market_id": 8801, "label": "Mixed Market One", "probability": 0.55}],
    )
    container_payload = compose_roundup_container(mixed_prod, members)
    feed_payload = compose_roundup_feed_item(mixed_prod, members)

    assert container_payload is not None
    assert feed_payload is not None
    assert "short_name" not in container_payload["container"]
    assert "short_name" not in feed_payload["data"]["collection_ref"]


def test_machinery_oscars_best_picture_preserves_short_name_over_dynamic_title() -> None:
    by_slug = {p.stem: p for p in discover_machinery_candidate_paths()}
    defn = load_machinery_definition(by_slug["machinery-oscars-best-picture"])
    prod = build_roundup_producer_from_definition(defn)
    assert prod.short_name == "Oscars Best Picture"

    members = RoundupMembers(
        [
            {
                "id": 9101,
                "name": "Oscars Best Picture Winner",
                "status": "open",
                "top_outcomes": [{"id": 1, "name": "The Odyssey", "probability": 0.48}],
            }
        ],
        [{"market_id": 9101, "label": "The Odyssey", "probability": 0.48}],
        title="The Odyssey leads Best Picture with 48% chance",
        short_name=defn.get("short_name"),
    )
    container_payload = compose_roundup_container(prod, members)
    feed_payload = compose_roundup_feed_item(prod, members)
    assert container_payload is not None
    assert feed_payload is not None
    assert container_payload["container"]["name"] == "The Odyssey leads Best Picture with 48% chance"
    assert container_payload["container"]["short_name"] == "Oscars Best Picture"
    assert feed_payload["data"]["collection_ref"]["short_name"] == "Oscars Best Picture"


@pytest.mark.asyncio
async def test_question_named_sibling_family_emits_row_short_labels_without_short_name() -> None:
    nhl_def = load_roundup_definition(CONTAINERS_DATA_DIR / "nhl-playoffs-2026-27.json")
    nhl_prod = build_roundup_producer_from_definition(nhl_def)
    db = _FakeDb(
        [
            _binary_market(
                101,
                "Will the Colorado Avalanche make the 2026-27 NHL Playoffs?",
                0.92,
                group_id="polymarket:1098839",
            ),
            _binary_market(
                102,
                "Will the Dallas Stars make the 2026-27 NHL Playoffs?",
                0.86,
                group_id="polymarket:1098839",
            ),
            _binary_market(
                103,
                "Will the Carolina Hurricanes make the 2026-27 NHL Playoffs?",
                0.84,
                group_id="polymarket:1098839",
            ),
            _binary_market(
                104,
                "Will the Edmonton Oilers make the 2026-27 NHL Playoffs?",
                0.81,
                group_id="polymarket:1098839",
            ),
        ]
    )

    members = await produce_sibling_family(db, nhl_def, now=NOW)
    assert isinstance(members, RoundupMembers)

    container_payload = compose_roundup_container(nhl_prod, members)
    feed_payload = compose_roundup_feed_item(nhl_prod, members)
    assert container_payload is not None
    assert feed_payload is not None
    assert "short_name" not in container_payload["container"]
    assert "short_name" not in feed_payload["data"]["collection_ref"]

    first_member = container_payload["sections"][0]["members"][0]
    assert first_member["short_label"] == "Colorado Avalanche"
    assert first_member["card"]["short_label"] == "Colorado Avalanche"
    assert (
        first_member["card"]["name"]
        == "Will the Colorado Avalanche make the 2026-27 NHL Playoffs?"
    )
    assert (
        feed_payload["data"]["items"][0]["data"]["short_label"]
        == "Colorado Avalanche"
    )
