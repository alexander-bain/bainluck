"""Regression tests for #14372: opening-weekend awards exclusion & round-up row labels."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from app.utils.field_leaders import (
    _extract_subject,
    opening_weekend,
    select_field_leaders,
)
from app.utils.roundup_containers import (
    ROUNDUP_PRODUCERS,
    RoundupMembers,
    RoundupRefusal,
    clean_roundup_row_label,
    compose_roundup_feed_item,
)

NOW_UTC = datetime(2025, 11, 5, 17, 0, tzinfo=timezone.utc)
RES_UTC = "2025-11-09T12:00:00Z"
OBS_UTC = "2025-11-05T16:50:00Z"


def _golden_globes_nomination_markets() -> list[dict]:
    return [
        {
            "id": 70869032,
            "name": 'Will "Mr. Irrelevant" be nominated for the award for Cinematic and Box Office Achievement at the 84th Golden Globes?',
            "status": "open",
            "source": "polymarket",
            "category": "entertainment",
            "llm_sport_category": "entertainment",
            "mutually_exclusive": True,
            "resolution_date": RES_UTC,
            "prices_updated_at": OBS_UTC,
            "outcomes": [
                {"id": 267411806, "name": "No", "probability": 0.965},
                {"id": 267411805, "name": "Yes", "probability": 0.035},
            ],
        },
        {
            "id": 70869023,
            "name": 'Will "The Odyssey" be nominated for the award for Cinematic and Box Office Achievement at the 84th Golden Globes?',
            "status": "open",
            "source": "polymarket",
            "category": "entertainment",
            "llm_sport_category": "entertainment",
            "mutually_exclusive": True,
            "resolution_date": RES_UTC,
            "prices_updated_at": OBS_UTC,
            "outcomes": [
                {"id": 267411786, "name": "Yes", "probability": 0.965},
                {"id": 267411787, "name": "No", "probability": 0.035},
            ],
        },
        {
            "id": 70869044,
            "name": 'Will "Violent Night 2" be nominated for the award for Cinematic and Box Office Achievement at the 84th Golden Globes?',
            "status": "open",
            "source": "polymarket",
            "category": "entertainment",
            "llm_sport_category": "entertainment",
            "mutually_exclusive": True,
            "resolution_date": RES_UTC,
            "prices_updated_at": OBS_UTC,
            "outcomes": [
                {"id": 267411899, "name": "No", "probability": 0.88},
                {"id": 267411900, "name": "Yes", "probability": 0.12},
            ],
        },
    ]


def _real_opening_weekend_markets() -> list[dict]:
    return [
        {
            "id": 72243292,
            "name": '"Violent Night 2" Opening Weekend Box Office',
            "status": "open",
            "source": "polymarket",
            "category": "entertainment",
            "llm_sport_category": "entertainment",
            "mutually_exclusive": True,
            "resolution_date": RES_UTC,
            "prices_updated_at": OBS_UTC,
            "outcomes": [
                {"id": 273667903, "name": "10m-12m", "probability": 0.36},
                {"id": 273667904, "name": "12m-15m", "probability": 0.28},
                {"id": 273667905, "name": "<10m", "probability": 0.24},
                {"id": 273667906, "name": "15m+", "probability": 0.12},
            ],
        },
        {
            "id": 201,
            "name": "Wicked: For Good opening weekend box office",
            "status": "open",
            "source": "kalshi",
            "category": "entertainment",
            "llm_sport_category": "entertainment",
            "mutually_exclusive": True,
            "resolution_date": RES_UTC,
            "prices_updated_at": OBS_UTC,
            "outcomes": [
                {"id": 2011, "name": "$90M–$110M", "probability": 0.52},
                {"id": 2012, "name": "$110M+", "probability": 0.48},
            ],
        },
        {
            "id": 203,
            "name": "Moana 2 opening weekend box office",
            "status": "open",
            "source": "kalshi",
            "category": "entertainment",
            "llm_sport_category": "entertainment",
            "mutually_exclusive": True,
            "resolution_date": RES_UTC,
            "prices_updated_at": OBS_UTC,
            "outcomes": [
                {"id": 2031, "name": "$120M–$140M", "probability": 0.64},
                {"id": 2032, "name": "$140M+", "probability": 0.36},
            ],
        },
    ]


@pytest.mark.asyncio
async def test_awards_markets_are_never_admitted_to_opening_weekend_roundup():
    # One real opening-weekend market + the three Golden Globes markets must refuse,
    # rather than backfilling rows 2 and 3 with award nominations.
    one_real_plus_awards = [_real_opening_weekend_markets()[0]] + _golden_globes_nomination_markets()
    refused = await opening_weekend(one_real_plus_awards, now=NOW_UTC)
    assert isinstance(refused, RoundupRefusal)

    # Three real opening-weekend markets + all three Golden Globes markets + extra
    # edge cases (awards range-bucket market, non-awards Yes/No Box Office market):
    # only the three real box-office opening markets are selected.
    awards_with_brackets = {
        "id": 70869099,
        "name": "Golden Globes Cinematic and Box Office Achievement winner bracket",
        "status": "open",
        "source": "polymarket",
        "category": "entertainment",
        "mutually_exclusive": True,
        "resolution_date": RES_UTC,
        "prices_updated_at": OBS_UTC,
        "outcomes": [
            {"id": 9901, "name": "$10M-$20M", "probability": 0.72},
            {"id": 9902, "name": "$20M+", "probability": 0.28},
        ],
    }
    binary_box_office_claim = {
        "id": 70869100,
        "name": "Will Violent Night 2 top the weekend box office?",
        "status": "open",
        "source": "polymarket",
        "category": "entertainment",
        "mutually_exclusive": True,
        "resolution_date": RES_UTC,
        "prices_updated_at": OBS_UTC,
        "outcomes": [
            {"id": 9903, "name": "Yes", "probability": 0.70},
            {"id": 9904, "name": "No", "probability": 0.30},
        ],
    }
    pool = (
        _golden_globes_nomination_markets()
        + [awards_with_brackets, binary_box_office_claim]
        + _real_opening_weekend_markets()
    )
    emitted = await opening_weekend(pool, now=NOW_UTC)
    assert isinstance(emitted, RoundupMembers)
    emitted_ids = {row["market_id"] for row in emitted.rows}
    assert emitted_ids == {72243292, 201, 203}
    assert not any("Golden Globes" in row["label"] or "nominated" in row["label"] for row in emitted.rows)
    assert [row["label"] for row in emitted.rows] == [
        "Moana 2 · $120M–$140M",
        "Wicked: For Good · $90M–$110M",
        '"Violent Night 2" · 10m-12m',
    ]


def test_roundup_row_labels_never_end_mid_phrase_and_preserve_clean_labels():
    # Cleaning helper strips dangling connectors/prepositions from the title segment
    # only, and never alters or drops outcome segments (e.g. Over/Under/Before).
    assert (
        clean_roundup_row_label(
            'Will "Mr. Irrelevant" be nominated for the award for Cinematic and · No'
        )
        == 'Will "Mr. Irrelevant" be nominated for the award for Cinematic · No'
    )
    assert (
        clean_roundup_row_label('Will "The Odyssey" be nominated for · Yes')
        == 'Will "The Odyssey" be nominated · Yes'
    )
    assert clean_roundup_row_label("Cinematic and") == "Cinematic"
    assert clean_roundup_row_label("Total points · Over") == "Total points · Over"
    assert (
        clean_roundup_row_label("Knicks at Bucks total 220.5 · Under")
        == "Knicks at Bucks total 220.5 · Under"
    )
    for outcome in ("Before", "After", "Between", "Within", "Without"):
        assert clean_roundup_row_label(f"Rate cut · {outcome}") == f"Rate cut · {outcome}"
    assert clean_roundup_row_label('"Violent Night 2" · 10m-12m') == '"Violent Night 2" · 10m-12m'
    assert clean_roundup_row_label("By August 15, 2025") == "By August 15, 2025"

    # Subject extractor for box_office_opening_weekend never ends on a dangling word.
    subj = _extract_subject(
        {"name": 'Will "Mr. Irrelevant" stay #1 at the box office this weekend?'},
        "box_office_opening_weekend",
    )
    assert not subj.lower().endswith((" the", " at", " for", " and", " in", " of"))

    # Central compose_roundup_feed_item sanitizes emitted rows even for arbitrary producers.
    producer = ROUNDUP_PRODUCERS["roundup-opening-weekend"]
    members = RoundupMembers(
        members=(
            {
                "type": "market",
                "id": 1,
                "card": {"id": 1, "name": "Test film", "top_outcomes": []},
            },
        ),
        rows=(
            {
                "market_id": 1,
                "outcome_id": 11,
                "label": 'Will "Mr. Irrelevant" lead for · No',
                "probability": 0.9,
                "rendered_percent": 90,
            },
            {
                "market_id": 2,
                "outcome_id": 21,
                "label": "Total points · Over",
                "probability": 0.55,
                "rendered_percent": 55,
            },
            {
                "market_id": 3,
                "outcome_id": 31,
                "label": "Knicks at Bucks total 220.5 · Under",
                "probability": 0.45,
                "rendered_percent": 45,
            },
        ),
    )
    item = compose_roundup_feed_item(producer, members)
    assert item is not None
    assert [r["label"] for r in item["data"]["roundup"]["rows"]] == [
        'Will "Mr. Irrelevant" lead · No',
        "Total points · Over",
        "Knicks at Bucks total 220.5 · Under",
    ]

    # select_field_leaders cleans any dangling trailing word in extracted subject labels.
    synthetic = _real_opening_weekend_markets()
    synthetic[0] = {
        **synthetic[0],
        "name": "Battle at the Box Office opening weekend gross",
    }
    res = select_field_leaders(
        synthetic,
        domain="box_office_opening_weekend",
        order="expected_box_office_desc",
        now=NOW_UTC,
    )
    assert isinstance(res, RoundupMembers)
    for row in res.rows:
        left = row["label"].split(" · ")[0]
        assert left.split()[-1].casefold() not in {"and", "the", "at", "for", "of", "in"}
