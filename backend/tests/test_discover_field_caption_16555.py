"""The saved writer, cache reader and React card share one invented fixture."""

import json
from copy import deepcopy
from datetime import datetime, timedelta
from itertools import permutations
from pathlib import Path

import pytest

from app.utils import collection_explanation_cache as cache
from app.utils import grouping_captions as captions
from app.utils.roundup_containers import RoundupMembers, compose_roundup_feed_item
from scripts.discover_field_caption import write_field_caption
from scripts.write_comparison_captions import main
from tests.test_discover_collection_explanations_16555 import _producer

SOURCE = Path(__file__).resolve().parents[2] / "contracts/discover_field_caption.json"
SAVED = json.loads(SOURCE.read_text())
NOW = datetime.fromisoformat(SAVED["saved_at"])
SETS = SAVED["collections"]


@pytest.fixture
def film():
    return deepcopy(SETS[0])


def test_saved_job_requires_no_services_and_writes_the_exact_public_contract(
    tmp_path, monkeypatch
):
    out = tmp_path / "answer.json"
    main(["--discover-fields", "--source-file", str(SOURCE), "--out", str(out)])
    report = json.loads(out.read_text())
    assert report["with_caption"] == 3 and report["model_cost_usd"] == 0
    for item in SETS:
        answer = report["collections"][item["slug"]]
        monkeypatch.delenv(cache.DISCOVER_COLLECTION_EXPLANATIONS_ENV, raising=False)
        assert (
            captions.compose_container_caption(answer, members=item["rows"], now=NOW)
            is None
        )
        monkeypatch.setenv(cache.DISCOVER_COLLECTION_EXPLANATIONS_ENV, "true")
        for order in permutations(item["rows"]):
            assert write_field_caption(dict(item, rows=list(order)), now=NOW) == answer
            served = captions.compose_container_caption(answer, members=order, now=NOW)
            assert served == item["expected"]
            assert served["commentary"].count(".") == 2
        assert (
            captions.compose_container_caption(
                answer, members=item["rows"], now=NOW + timedelta(hours=5)
            )
            is None
        )


def test_feed_reads_only_the_bound_caption_and_preserves_the_card_on_refusal(
    film, monkeypatch
):
    class Frozen(datetime):
        @classmethod
        def now(cls, tz=None):
            return NOW

    monkeypatch.setattr(captions, "datetime", Frozen)
    monkeypatch.setenv(cache.DISCOVER_COLLECTION_EXPLANATIONS_ENV, "true")
    stored = write_field_caption(film, now=NOW)["caption"]
    monkeypatch.setattr(
        cache, "read_collection_explanation_cached_nowait", lambda _: stored
    )
    field = film["field"]
    members = RoundupMembers(
        members=[{"type": "market", "id": field["id"], "card": field}],
        rows=film["rows"],
    )

    def contract():
        return compose_roundup_feed_item(_producer(), members)["data"]["roundup"]

    assert contract()["caption"] == film["expected"]
    film["rows"][-1]["observed_at"] = None
    assert "caption" not in contract() and len(contract()["rows"]) == 3


@pytest.mark.parametrize(
    "patch",
    [
        {"observed_at": None},
        {"observed_at": "bad"},
        {"observed_at": NOW.date().isoformat()},
        {"observed_at": NOW.replace(tzinfo=None).isoformat()},
        {"observed_at": (NOW - timedelta(hours=6)).isoformat()},
        {"observed_at": (NOW + timedelta(seconds=1)).isoformat()},
        {"probability": None},
        {"probability": False},
        {"probability": 0},
        {"probability": float("nan")},
        {"probability": float("inf")},
        {"probability": 0.16},
        {"rendered_percent": 16},
        {"unfloored_percent": 16},
        {"settled": True},
        {"resolution_source": "settlement"},
        {"is_out": True},
        {"source_mark": {"state": "settled"}},
        {"source_mark": {"state": "none"}},
        {"source_mark": {"state": "single", "sources": [{"observed_at": None}]}},
        {"card": {"status": "closed"}},
        {"outcome_id": 1},
        {"market_id": 72},
        {"label": "Another entry"},
    ],
)
def test_tail_row_alone_can_withdraw_a_caption(film, patch, monkeypatch):
    monkeypatch.setenv(cache.DISCOVER_COLLECTION_EXPLANATIONS_ENV, "true")
    answer = write_field_caption(film, now=NOW)
    film["rows"][-1].update(patch)
    assert write_field_caption(film, now=NOW)["caption"] is None
    assert (
        captions.compose_container_caption(answer, members=film["rows"], now=NOW)
        is None
    )


@pytest.mark.parametrize(
    "patch",
    [
        {"status": "settled"},
        {"id": 72},
        {"outcome_count": 4},
        {"outcomes": []},
        {"market_metadata": {}, "mutually_exclusive": True},
        {"field_price_coverage_incomplete": True},
    ],
)
def test_no_guessing_a_single_winner_or_missing_members(film, patch):
    film["field"].update(patch)
    assert write_field_caption(film, now=NOW)["caption"] is None


def test_neither_market_order_nor_a_default_flag_is_proof(film):
    market = film["field"]
    market["outcomes"].reverse()
    assert write_field_caption(film, now=NOW)["caption"]
    market["outcomes"][0].pop("observed_at")
    assert write_field_caption(film, now=NOW)["caption"] is None


@pytest.mark.parametrize(
    "name", ["Kalshi", "Polymarket", "Other", "Spot. Extra", "Fake 12"]
)
def test_names_cannot_smuggle_venues_or_claims(film, name):
    film["rows"][0]["label"] = film["field"]["outcomes"][0]["name"] = name
    assert write_field_caption(film, now=NOW)["caption"] is None


@pytest.mark.parametrize(
    "chances",
    [
        (0.6, 0.4),
        (0.4, 0.4, 0.2),
        (0.52, 0.3, 0.18),
        (0.55, 0.11, 0.1),
        (0.409, 0.405, 0.186),
    ],
)
def test_withhold_thin_tied_close_and_distorted_sets(film, chances):
    film["rows"] = film["rows"][: len(chances)]
    field = film["field"]
    field["outcome_count"] = len(chances)
    field["outcomes"] = field["outcomes"][: len(chances)]
    for row, outcome, p in zip(film["rows"], field["outcomes"], chances):
        row["probability"] = outcome["probability"] = p
    assert write_field_caption(film, now=NOW)["caption"] is None


@pytest.mark.parametrize(
    "patch",
    [
        {"won": 21},
        {"won": 16},
        {"played": 0},
        {"league": "Highland"},
        {"as_of": None},
        {"as_of": (NOW - timedelta(days=2)).isoformat()},
        {"as_of": (NOW + timedelta(seconds=1)).isoformat()},
    ],
)
def test_every_teams_record_must_support_the_sentence(patch):
    sports = deepcopy(SETS[1])
    sports["records"]["24"].update(patch)
    assert write_field_caption(sports, now=NOW)["caption"] is None


def test_team_id_is_required_and_never_inferred_from_position():
    sports = deepcopy(SETS[1])
    sports["field"]["outcomes"].reverse()
    assert write_field_caption(sports, now=NOW)["caption"]
    sports["field"]["outcomes"][0]["team_id"] = 21
    assert write_field_caption(sports, now=NOW)["caption"] is None


def test_individual_lead_is_not_a_majority():
    field = deepcopy(SETS[1])
    del field["records"]
    text = write_field_caption(field, now=NOW)["caption"]["commentary"]
    assert "the others together have a better chance" in text
