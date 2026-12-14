"""Tests for #11949 Orders 2–4: ``field_leaders`` producer kind and new ``sibling_family`` definitions."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from app.utils import field_leaders
from app.utils.field_leaders import (
    OPENING_WEEKEND_SLUG,
    THIS_WEEKS_ECONOMIC_DATA_SLUG,
    TOMORROWS_HIGHS_SLUG,
    opening_weekend,
    select_field_leaders,
    this_weeks_economic_data,
    tomorrows_highs,
)
from app.utils.roundup_containers import (
    ROUNDUP_PRODUCERS,
    RoundupMembers,
    RoundupRefusal,
    evaluate_roundup_producer,
    serve_roundup,
)
from app.utils.sibling_family import (
    RT_SCORES_THIS_WEEK_SLUG,
    WHO_ANNOUNCES_BEFORE_2027_SLUG,
    rt_scores_this_week,
    who_announces_before_2027,
)

NOW_UTC = datetime(2026, 11, 5, 18, 0, 0, tzinfo=timezone.utc)


def _city_market(
    mid: int,
    city: str,
    buckets: list[tuple[str, float]],
    *,
    title_date: str = "Nov 6",
    res_iso: str = "2026-11-06T16:00:00Z",
    obs_iso: str = "2026-11-05T17:30:00Z",
    mutually_exclusive: bool = True,
) -> dict:
    return {
        "id": mid,
        "name": f"Highest temperature in {city} on {title_date}?",
        "subject": city,
        "status": "open",
        "source": "kalshi",
        "category": "weather",
        "mutually_exclusive": mutually_exclusive,
        "resolution_date": res_iso,
        "prices_updated_at": obs_iso,
        "outcomes": [
            {
                "id": mid * 100 + idx + 1,
                "name": label,
                "probability": prob,
                "observed_at": obs_iso,
            }
            for idx, (label, prob) in enumerate(buckets)
        ],
    }


def test_roundup_producers_registered():
    for slug in (
        TOMORROWS_HIGHS_SLUG,
        OPENING_WEEKEND_SLUG,
        THIS_WEEKS_ECONOMIC_DATA_SLUG,
        RT_SCORES_THIS_WEEK_SLUG,
        WHO_ANNOUNCES_BEFORE_2027_SLUG,
    ):
        assert slug in ROUNDUP_PRODUCERS


@pytest.mark.asyncio
async def test_tomorrows_highs_least_likely_leaders_and_verbatim_bucket_labels():
    markets = [
        _city_market(101, "New York", [("52°–53°", 0.25), ("54°–55°", 0.34), ("56°–57°", 0.41)]),
        _city_market(102, "Chicago", [("44°–45°", 0.38), ("46°–47°", 0.32), ("48°–49°", 0.30)]),
        _city_market(103, "Miami", [("80°–81°", 0.48), ("82°–83°", 0.32), ("84°–85°", 0.20)]),
        _city_market(104, "Phoenix", [("86°–87°", 0.72), ("88°–89°", 0.18), ("90°–91°", 0.10)]),
    ]
    res = await tomorrows_highs(markets, now=NOW_UTC)
    assert isinstance(res, RoundupMembers)
    # Phoenix (72%) is excluded because least_likely_leader picks Chicago (38%), New York (41%), Miami (48%);
    # rows are ordered highest-first for RoundupCard display.
    labels = [r["label"] for r in res.rows]
    assert labels == [
        "Miami · 80°–81°",
        "New York · 56°–57°",
        "Chicago · 44°–45°",
    ]
    assert [r["rendered_percent"] for r in res.rows] == [48, 41, 38]


@pytest.mark.asyncio
async def test_field_leader_marks_keep_the_raw_quote_in_the_container_and_roundup(monkeypatch):
    class FixtureClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return NOW_UTC.astimezone(tz) if tz is not None else NOW_UTC.replace(tzinfo=None)

    monkeypatch.setattr(field_leaders, "datetime", FixtureClock)
    scaled = _city_market(101, "New York", [
        ("50°–51°", 0.0), ("52°–53°", 0.27), ("54°–55°", 0.35), ("56°–57°", 0.43),
    ])
    for outcome in scaled["outcomes"]:
        outcome["last_updated"] = outcome.pop("observed_at")
    unsupported = _city_market(102, "Chicago", [("44°–45°", 0.39), ("46°–47°", 0.33), ("48°–49°", 0.32)])
    unsupported["source"] = "both"
    markets = [
        scaled,
        unsupported,
        _city_market(103, "Miami", [("80°–81°", 0.48), ("82°–83°", 0.32), ("84°–85°", 0.20)]),
        _city_market(104, "Phoenix", [("86°–87°", 0.72), ("88°–89°", 0.18), ("90°–91°", 0.10)]),
    ]
    payload = await serve_roundup(TOMORROWS_HIGHS_SLUG, markets, include_children=False, now=NOW_UTC)
    members = payload["sections"][0]["members"]
    assert [member["id"] for member in members] == [103, 101, 102]

    feed, _ = await evaluate_roundup_producer(ROUNDUP_PRODUCERS[TOMORROWS_HIGHS_SLUG], markets, now=NOW_UTC)
    rows = feed["data"]["roundup"]["rows"]
    assert [row["rendered_percent"] for row in rows] == [48, 41, 37]
    raw_prices = {outcome["id"]: outcome["probability"] for market in markets for outcome in market["outcomes"]}
    for member, row, feed_member in zip(members, rows, feed["data"]["items"], strict=True):
        outcomes = member["card"]["top_outcomes"]
        assert feed_member["data"]["top_outcomes"] == outcomes
        by_id = {outcome["id"]: outcome for outcome in outcomes}
        assert row["source_mark"] == by_id[row["outcome_id"]]["source_mark"]
        for outcome in outcomes:
            mark = outcome["source_mark"]
            if member["id"] == 102:
                assert mark == {"state": "none", "sources": [], "reason": "source_evidence_incomplete"}
                continue
            assert mark["state"] == "single"
            assert mark["sources"] == [{
                "key": "kalshi", "name": "Kalshi", "probability": raw_prices[outcome["id"]],
                "observed_at": None, "reason": "observation_unknown",
            }]
            if member["id"] == 101:
                assert outcome["probability"] == round(raw_prices[outcome["id"]] / 1.05, 8)
                assert mark["method"] == "Bain Luck field · scaled with the other outcomes to total 100%"
            else:
                assert outcome["probability"] == raw_prices[outcome["id"]]
                assert "method" not in mark


@pytest.mark.asyncio
async def test_tomorrows_highs_drops_tie_within_one_point_and_refuses_below_three():
    markets = [
        # Top two within 1 percentage point (40% vs 39.5%) -> dropped
        _city_market(101, "New York", [("52°–53°", 0.40), ("54°–55°", 0.395), ("56°–57°", 0.205)]),
        _city_market(102, "Chicago", [("44°–45°", 0.45), ("46°–47°", 0.35), ("48°–49°", 0.20)]),
        _city_market(103, "Miami", [("80°–81°", 0.50), ("82°–83°", 0.30), ("84°–85°", 0.20)]),
    ]
    res = await tomorrows_highs(markets, now=NOW_UTC)
    assert isinstance(res, RoundupRefusal)
    assert ("field_leaders", "too_few_coherent_members") in res.reasons


@pytest.mark.asyncio
async def test_tomorrows_highs_refuses_title_date_mismatch_and_stale_observation():
    mismatch_markets = [
        _city_market(101, "New York", [("52°–53°", 0.50), ("54°–55°", 0.50)], title_date="Nov 9"),
        _city_market(102, "Chicago", [("44°–45°", 0.55), ("46°–47°", 0.45)]),
        _city_market(103, "Miami", [("80°–81°", 0.60), ("82°–83°", 0.40)]),
    ]
    res_mismatch = await tomorrows_highs(mismatch_markets, now=NOW_UTC)
    assert isinstance(res_mismatch, RoundupRefusal)
    assert ("field_leaders", "title_date_mismatch:101") in res_mismatch.reasons

    stale_markets = [
        _city_market(
            101,
            "New York",
            [("52°–53°", 0.55), ("54°–55°", 0.45)],
            obs_iso="2026-11-05T08:00:00Z",  # 10 hours old > 6h limit
        ),
        _city_market(102, "Chicago", [("44°–45°", 0.55), ("46°–47°", 0.45)]),
        _city_market(103, "Miami", [("80°–81°", 0.60), ("82°–83°", 0.40)]),
    ]
    res_stale = await tomorrows_highs(stale_markets, now=NOW_UTC)
    assert isinstance(res_stale, RoundupRefusal)
    assert ("field_leaders", "stale_observation:101") in res_stale.reasons


@pytest.mark.asyncio
async def test_opening_weekend_withholds_under_three_and_emits_at_three():
    two_films = [
        {
            "id": 201,
            "name": "Wicked: For Good opening weekend box office",
            "status": "open",
            "source": "kalshi",
            "category": "entertainment",
            "mutually_exclusive": True,
            "resolution_date": "2026-11-09T12:00:00Z",
            "prices_updated_at": "2026-11-05T17:00:00Z",
            "outcomes": [
                {"id": 2011, "name": "$90M–$110M", "probability": 0.52},
                {"id": 2012, "name": "$110M+", "probability": 0.48},
            ],
        },
        {
            "id": 202,
            "name": "Gladiator II opening weekend box office",
            "status": "open",
            "source": "kalshi",
            "category": "entertainment",
            "mutually_exclusive": True,
            "resolution_date": "2026-11-09T12:00:00Z",
            "prices_updated_at": "2026-11-05T17:00:00Z",
            "outcomes": [
                {"id": 2021, "name": "$60M–$75M", "probability": 0.58},
                {"id": 2022, "name": "$75M+", "probability": 0.42},
            ],
        },
    ]
    refused = await opening_weekend(two_films, now=NOW_UTC)
    assert isinstance(refused, RoundupRefusal)

    three_films = two_films + [
        {
            "id": 203,
            "name": "Moana 2 opening weekend box office",
            "status": "open",
            "source": "kalshi",
            "category": "entertainment",
            "mutually_exclusive": True,
            "resolution_date": "2026-11-09T12:00:00Z",
            "prices_updated_at": "2026-11-05T17:00:00Z",
            "outcomes": [
                {"id": 2031, "name": "$120M–$140M", "probability": 0.64},
                {"id": 2032, "name": "$140M+", "probability": 0.36},
            ],
        }
    ]
    emitted = await opening_weekend(three_films, now=NOW_UTC)
    assert isinstance(emitted, RoundupMembers)
    # #12659: ordered by expected weekend gross descending ($120M–$140M > $90M–$110M > $60M–$75M),
    # not raw modal bracket probability (where Gladiator II's 58% previously beat Wicked's 52%).
    assert [r["label"] for r in emitted.rows] == [
        "Moana 2 · $120M–$140M",
        "Wicked: For Good · $90M–$110M",
        "Gladiator II · $60M–$75M",
    ]


@pytest.mark.asyncio
async def test_opening_weekend_ranks_wide_releases_above_sub_2_5m_indie_12659():
    from app.utils.field_leaders import OPENING_WEEKEND_PRODUCER

    assert OPENING_WEEKEND_PRODUCER.order == "sequence"

    films = [
        {
            "id": 69847039,
            "name": '"Victorian Psycho" Opening Weekend Box Office',
            "status": "open",
            "source": "polymarket",
            "category": "entertainment",
            "mutually_exclusive": True,
            "resolution_date": "2026-11-09T12:00:00Z",
            "prices_updated_at": "2026-11-05T17:00:00Z",
            "outcomes": [
                {"id": 11, "name": "<2.5m", "probability": 0.92},
                {"id": 12, "name": "2.5m-4m", "probability": 0.06},
                {"id": 13, "name": "4m+", "probability": 0.02},
            ],
        },
        {
            "id": 69847040,
            "name": '"How to Rob a Bank" Opening Weekend Box Office',
            "status": "open",
            "source": "polymarket",
            "category": "entertainment",
            "mutually_exclusive": True,
            "resolution_date": "2026-11-09T12:00:00Z",
            "prices_updated_at": "2026-11-05T17:00:00Z",
            "outcomes": [
                {"id": 21, "name": "<7m", "probability": 0.88},
                {"id": 22, "name": "7m-9m", "probability": 0.08},
                {"id": 23, "name": "9m+", "probability": 0.04},
            ],
        },
        {
            "id": 69847041,
            "name": '"Ebenezer" Opening Weekend Box Office',
            "status": "open",
            "source": "polymarket",
            "category": "entertainment",
            "mutually_exclusive": True,
            "resolution_date": "2026-11-09T12:00:00Z",
            "prices_updated_at": "2026-11-05T17:00:00Z",
            "outcomes": [
                {"id": 31, "name": "<16m", "probability": 0.20},
                {"id": 32, "name": "16m-19m", "probability": 0.25},
                {"id": 33, "name": "19m-22m", "probability": 0.38},
                {"id": 34, "name": "22m+", "probability": 0.17},
            ],
        },
        {
            "id": 69847099,
            "name": '"Toy Story 5" Opening Weekend Box Office',
            "status": "open",
            "source": "polymarket",
            "category": "entertainment",
            "mutually_exclusive": True,
            "resolution_date": "2026-11-09T12:00:00Z",
            "prices_updated_at": "2026-11-05T17:00:00Z",
            "outcomes": [
                {"id": 41, "name": "80m-100m", "probability": 0.34},
                {"id": 42, "name": "100m-120m", "probability": 0.44},
                {"id": 43, "name": "120m+", "probability": 0.22},
            ],
        },
    ]

    emitted = await opening_weekend(films, now=NOW_UTC)
    assert isinstance(emitted, RoundupMembers)
    # Top 3 by expected gross: Toy Story 5 (~$107.6M), Ebenezer (~$18.3M), How to Rob a Bank (~$4.0M).
    # Victorian Psycho (<2.5m · 92%, expected ~$1.4M) no longer sorts #1 or displaces wide releases.
    assert [r["label"] for r in emitted.rows] == [
        '"Toy Story 5" · 100m-120m',
        '"Ebenezer" · 19m-22m',
        '"How to Rob a Bank" · <7m',
    ]


@pytest.mark.asyncio
async def test_this_weeks_economic_data_refuses_missing_release_time_and_cumulative_ladders():
    missing_release = [
        {
            "id": 301,
            "name": "Core CPI MoM in October 2026",
            "status": "open",
            "source": "kalshi",
            "category": "economics",
            "mutually_exclusive": True,
            "prices_updated_at": "2026-11-05T17:00:00Z",
            "outcomes": [
                {"id": 3011, "name": "0.2%", "probability": 0.55},
                {"id": 3012, "name": "0.3%", "probability": 0.45},
            ],
        }
    ]
    res_missing = await this_weeks_economic_data(missing_release, now=NOW_UTC)
    assert isinstance(res_missing, RoundupRefusal)
    assert ("field_leaders", "missing_release_time:301") in res_missing.reasons

    cumulative_ladder = [
        {
            "id": 302,
            "name": "U.S. Payrolls in October 2026",
            "status": "open",
            "source": "kalshi",
            "category": "economics",
            "mutually_exclusive": True,
            "release_at": "2026-11-06T13:30:00Z",
            "prices_updated_at": "2026-11-05T17:00:00Z",
            "outcomes": [
                {"id": 3021, "name": "Above 100k", "probability": 0.72},
                {"id": 3022, "name": "Above 150k", "probability": 0.48},
                {"id": 3023, "name": "Above 200k", "probability": 0.21},
            ],
        }
    ]
    res_cum = await this_weeks_economic_data(cumulative_ladder, now=NOW_UTC)
    assert isinstance(res_cum, RoundupRefusal)
    assert ("field_leaders", "cumulative_ladder_not_allowed:302") in res_cum.reasons


@pytest.mark.asyncio
async def test_rt_scores_this_week_auto_shared_rung_and_refusals():
    # Three films with strict "Above X" rungs where "Above 70" has all 3 inside 5-95%
    valid_films = [
        {
            "id": 401,
            "name": "Predator: Badlands Rotten Tomatoes score?",
            "status": "open",
            "source": "kalshi",
            "category": "entertainment",
            "resolution_date": "2026-11-10T00:00:00Z",
            "prices_updated_at": "2026-11-05T17:00:00Z",
            "outcomes": [
                {"id": 4011, "name": "Above 60", "probability": 0.85},
                {"id": 4012, "name": "Above 70", "probability": 0.62},
                {"id": 4013, "name": "Above 80", "probability": 0.31},
            ],
        },
        {
            "id": 402,
            "name": "Die My Love Rotten Tomatoes score?",
            "status": "open",
            "source": "kalshi",
            "category": "entertainment",
            "resolution_date": "2026-11-10T00:00:00Z",
            "prices_updated_at": "2026-11-05T17:00:00Z",
            "outcomes": [
                {"id": 4021, "name": "Above 60", "probability": 0.78},
                {"id": 4022, "name": "Above 70", "probability": 0.54},
                {"id": 4023, "name": "Above 80", "probability": 0.22},
            ],
        },
        {
            "id": 403,
            "name": "Christy Rotten Tomatoes score?",
            "status": "open",
            "source": "kalshi",
            "category": "entertainment",
            "resolution_date": "2026-11-10T00:00:00Z",
            "prices_updated_at": "2026-11-05T17:00:00Z",
            "outcomes": [
                {"id": 4031, "name": "Above 60", "probability": 0.71},
                {"id": 4032, "name": "Above 70", "probability": 0.48},
                {"id": 4033, "name": "Above 80", "probability": 0.19},
            ],
        },
    ]
    emitted = await rt_scores_this_week(valid_films, now=NOW_UTC)
    assert isinstance(emitted, RoundupMembers)
    # Highest qualifying shared rung is Above 80 (all 3 are in [0.05, 0.95]: 31%, 22%, 19%)
    assert [r["rendered_percent"] for r in emitted.rows] == [31, 22, 19]

    # When 2 of 3 films are at 99.5% on the only shared rung -> refuses
    saturated_films = [
        {
            **valid_films[0],
            "outcomes": [{"id": 4011, "name": "Above 70", "probability": 0.995}],
        },
        {
            **valid_films[1],
            "outcomes": [{"id": 4021, "name": "Above 70", "probability": 0.995}],
        },
        {
            **valid_films[2],
            "outcomes": [{"id": 4031, "name": "Above 70", "probability": 0.715}],
        },
    ]
    refused_sat = await rt_scores_this_week(saturated_films, now=NOW_UTC)
    assert isinstance(refused_sat, RoundupRefusal)
    assert ("family", "no_shared_rung_in_band") in refused_sat.reasons

    # When a film has a non-strict "50 or more" rung -> refuses
    non_strict = [
        valid_films[0],
        valid_films[1],
        {
            **valid_films[2],
            "outcomes": [
                {"id": 4031, "name": "50 or more", "probability": 0.80},
                {"id": 4032, "name": "Above 70", "probability": 0.48},
            ],
        },
    ]
    refused_ns = await rt_scores_this_week(non_strict, now=NOW_UTC)
    assert isinstance(refused_ns, RoundupRefusal)
    assert ("family", "non_strict_rung:403") in refused_ns.reasons


@pytest.mark.asyncio
async def test_who_announces_before_2027_groups_capitalized_and_lowercase_presidential():
    candidates = [
        {
            "id": 501,
            "name": "Will Gavin Newsom announce a Presidential run before 2027?",
            "status": "open",
            "source": "kalshi",
            "category": "politics",
            "resolution_date": "2026-12-31T23:59:00Z",
            "prices_updated_at": "2026-11-05T17:00:00Z",
            "outcomes": [
                {"id": 5011, "name": "Yes", "probability": 0.25},
                {"id": 5012, "name": "No", "probability": 0.75},
            ],
        },
        {
            "id": 502,
            "name": "Will Pete Buttigieg announce a presidential run before 2027?",
            "status": "open",
            "source": "kalshi",
            "category": "politics",
            "resolution_date": "2026-12-31T23:59:00Z",
            "prices_updated_at": "2026-11-05T17:00:00Z",
            "outcomes": [
                {"id": 5021, "name": "Yes", "probability": 0.25},
                {"id": 5022, "name": "No", "probability": 0.75},
            ],
        },
        {
            "id": 503,
            "name": "Will Alexandria Ocasio-Cortez announce a presidential run before 2027?",
            "status": "open",
            "source": "kalshi",
            "category": "politics",
            "resolution_date": "2026-12-31T23:59:00Z",
            "prices_updated_at": "2026-11-05T17:00:00Z",
            "outcomes": [
                {"id": 5031, "name": "Yes", "probability": 0.22},
                {"id": 5032, "name": "No", "probability": 0.78},
            ],
        },
        {
            "id": 504,
            "name": "Will Josh Shapiro announce a presidential run before 2027?",
            "status": "open",
            "source": "kalshi",
            "category": "politics",
            "resolution_date": "2026-12-31T23:59:00Z",
            "prices_updated_at": "2026-11-05T17:00:00Z",
            "outcomes": [
                {"id": 5041, "name": "Yes", "probability": 0.16},
                {"id": 5042, "name": "No", "probability": 0.84},
            ],
        },
    ]
    res = await who_announces_before_2027(candidates, now=NOW_UTC)
    assert isinstance(res, RoundupMembers)
    labels = [r["label"] for r in res.rows]
    assert "Gavin Newsom" in labels
    assert "Pete Buttigieg" in labels
    assert len(res.rows) == 3
    assert len(res.members) == 4


@pytest.mark.asyncio
async def test_field_leaders_all_per_member_refusal_reasons_recorded():
    # 1. release_time_passed
    past_release = [
        {
            "id": 601,
            "name": "Core CPI MoM in October 2026",
            "status": "open",
            "source": "kalshi",
            "category": "economics",
            "mutually_exclusive": True,
            "release_at": "2026-11-05T13:30:00Z",  # before NOW_UTC (18:00Z)
            "prices_updated_at": "2026-11-05T17:00:00Z",
            "outcomes": [
                {"id": 6011, "name": "0.2%", "probability": 0.60},
                {"id": 6012, "name": "0.3%", "probability": 0.40},
            ],
        }
    ]
    res_past = await this_weeks_economic_data(past_release, now=NOW_UTC)
    assert isinstance(res_past, RoundupRefusal)
    assert ("field_leaders", "release_time_passed:601") in res_past.reasons

    # 2. missing_resolution_date on weather_daily_highs
    no_res_date = [
        {
            **_city_market(602, "New York", [("52°–53°", 0.60), ("54°–55°", 0.40)]),
            "resolution_date": None,
        }
    ]
    res_no_date = await tomorrows_highs(no_res_date, now=NOW_UTC)
    assert isinstance(res_no_date, RoundupRefusal)
    assert ("field_leaders", "missing_resolution_date:602") in res_no_date.reasons

    # 3. graded_outcome
    graded_city = [
        {
            **_city_market(603, "New York", [("52°–53°", 0.60), ("54°–55°", 0.40)]),
            "outcomes": [
                {
                    "id": 6031,
                    "name": "52°–53°",
                    "probability": 1.0,
                    "is_winner": True,
                    "resolution_source": "venue_settlement",
                    "observed_at": "2026-11-05T17:30:00Z",
                },
                {
                    "id": 6032,
                    "name": "54°–55°",
                    "probability": 0.0,
                    "observed_at": "2026-11-05T17:30:00Z",
                },
            ],
        }
    ]
    res_graded = await tomorrows_highs(graded_city, now=NOW_UTC)
    assert isinstance(res_graded, RoundupRefusal)
    assert ("field_leaders", "graded_outcome:603") in res_graded.reasons

    # 4. withheld_price
    withheld_city = _city_market(604, "New York", [("52°–53°", 0.60), ("54°–55°", 0.40)])
    res_withheld = select_field_leaders(
        [withheld_city],
        domain="weather_daily_highs",
        now=NOW_UTC,
        withheld_by_market={604: {60401}},
    )
    assert isinstance(res_withheld, RoundupRefusal)
    assert ("field_leaders", "withheld_price:604") in res_withheld.reasons

    # 5. invalid_probability (out of [0, 1])
    invalid_prob_city = [
        {
            **_city_market(605, "New York", [("52°–53°", 0.60), ("54°–55°", 0.40)]),
            "outcomes": [
                {"id": 6051, "name": "52°–53°", "probability": 1.25, "observed_at": "2026-11-05T17:30:00Z"},
                {"id": 6052, "name": "54°–55°", "probability": 0.40, "observed_at": "2026-11-05T17:30:00Z"},
            ],
        }
    ]
    res_inv = await tomorrows_highs(invalid_prob_city, now=NOW_UTC)
    assert isinstance(res_inv, RoundupRefusal)
    assert ("field_leaders", "invalid_probability:605") in res_inv.reasons

    # 6. guard_failed (mutually_exclusive=False, mutually_exclusive=None, and sum > 160%)
    non_exclusive_city = [
        _city_market(
            606,
            "New York",
            [("52°–53°", 0.60), ("54°–55°", 0.40)],
            mutually_exclusive=False,
        ),
        _city_market(
            607,
            "Chicago",
            [("44°–45°", 0.90), ("46°–47°", 0.85)],  # sum = 1.75 > 1.60 ceiling
        ),
        {
            **_city_market(
                608,
                "Miami",
                [("80°–81°", 0.60), ("82°–83°", 0.40)],
            ),
            "mutually_exclusive": None,
        },
    ]
    res_guard = await tomorrows_highs(non_exclusive_city, now=NOW_UTC)
    assert isinstance(res_guard, RoundupRefusal)
    assert ("field_leaders", "guard_failed:606") in res_guard.reasons
    assert ("field_leaders", "guard_failed:607") in res_guard.reasons
    assert ("field_leaders", "guard_failed:608") in res_guard.reasons

    # 7. partial_field (< 0.90 total bucket mass, e.g. 4-bucket field at 60% total)
    partial_field_city = [
        _city_market(
            609,
            "New York",
            [
                ("50°–51°", 0.25),
                ("52°–53°", 0.15),
                ("54°–55°", 0.12),
                ("56°–57°", 0.08),
            ],
        )
    ]
    res_partial = await tomorrows_highs(partial_field_city, now=NOW_UTC)
    assert isinstance(res_partial, RoundupRefusal)
    assert ("field_leaders", "partial_field:609") in res_partial.reasons

    # 8. empty_bucket_label (an unlabeled bucket refuses the member instead of silently dropping the leg)
    unlabeled_bucket_city = [
        {
            **_city_market(610, "New York", [("52°–53°", 0.60), ("54°–55°", 0.40)]),
            "outcomes": [
                {"id": 6101, "name": "52°–53°", "probability": 0.60, "observed_at": "2026-11-05T17:30:00Z"},
                {"id": 6102, "name": "   ", "probability": 0.40, "observed_at": "2026-11-05T17:30:00Z"},
            ],
        }
    ]
    res_unlabeled = await tomorrows_highs(unlabeled_bucket_city, now=NOW_UTC)
    assert isinstance(res_unlabeled, RoundupRefusal)
    assert ("field_leaders", "empty_bucket_label:610") in res_unlabeled.reasons


@pytest.mark.asyncio
async def test_field_leaders_mixed_pool_survives_bad_items_per_gotcha_42():
    # Weather mixed pool: 3 valid tomorrow cities + 1 stale city + 1 undated city
    weather_mixed = [
        _city_market(101, "New York", [("52°–53°", 0.25), ("54°–55°", 0.34), ("56°–57°", 0.41)]),
        _city_market(102, "Chicago", [("44°–45°", 0.38), ("46°–47°", 0.32), ("48°–49°", 0.30)]),
        _city_market(103, "Miami", [("80°–81°", 0.48), ("82°–83°", 0.32), ("84°–85°", 0.20)]),
        _city_market(
            104,
            "Seattle",
            [("50°–51°", 0.60), ("52°–53°", 0.40)],
            obs_iso="2026-11-05T01:00:00Z",  # stale (>6h old)
        ),
        {
            **_city_market(105, "Denver", [("48°–49°", 0.60), ("50°–51°", 0.40)]),
            "resolution_date": None,  # missing resolution_date
        },
    ]
    res_weather = await tomorrows_highs(weather_mixed, now=NOW_UTC)
    assert isinstance(res_weather, RoundupMembers)
    assert [r["label"] for r in res_weather.rows] == [
        "Miami · 80°–81°",
        "New York · 56°–57°",
        "Chicago · 44°–45°",
    ]

    # Economics mixed pool: 3 valid upcoming releases + 1 undated market + 1 out-of-window market
    econ_mixed = [
        {
            "id": 701,
            "name": "U.S. Unemployment Rate in October 2026",
            "status": "open",
            "source": "kalshi",
            "category": "economics",
            "mutually_exclusive": True,
            "release_at": "2026-11-06T13:30:00Z",
            "prices_updated_at": "2026-11-05T17:00:00Z",
            "outcomes": [
                {"id": 7011, "name": "4.1%", "probability": 0.54},
                {"id": 7012, "name": "4.2%", "probability": 0.46},
            ],
        },
        {
            "id": 702,
            "name": "Core CPI MoM in October 2026",
            "status": "open",
            "source": "kalshi",
            "category": "economics",
            "mutually_exclusive": True,
            "release_at": "2026-11-10T13:30:00Z",
            "prices_updated_at": "2026-11-05T17:00:00Z",
            "outcomes": [
                {"id": 7021, "name": "0.2%", "probability": 0.58},
                {"id": 7022, "name": "0.3%", "probability": 0.42},
            ],
        },
        {
            "id": 703,
            "name": "Initial Jobless Claims this week",
            "status": "open",
            "source": "kalshi",
            "category": "economics",
            "mutually_exclusive": True,
            "release_at": "2026-11-07T13:30:00Z",
            "prices_updated_at": "2026-11-05T17:00:00Z",
            "outcomes": [
                {"id": 7031, "name": "210k–220k", "probability": 0.62},
                {"id": 7032, "name": "220k–230k", "probability": 0.38},
            ],
        },
        {
            "id": 704,
            "name": "Undated GDP market in Q4 2026",
            "status": "open",
            "source": "kalshi",
            "category": "economics",
            "mutually_exclusive": True,
            "prices_updated_at": "2026-11-05T17:00:00Z",
            "outcomes": [
                {"id": 7041, "name": "2.0%–2.5%", "probability": 0.60},
                {"id": 7042, "name": "2.5%–3.0%", "probability": 0.40},
            ],
        },
        {
            "id": 705,
            "name": "December FOMC rate decision",
            "status": "open",
            "source": "kalshi",
            "category": "economics",
            "mutually_exclusive": True,
            "resolution_date": "2026-12-18T19:00:00Z",  # > 7 days out
            "prices_updated_at": "2026-11-05T17:00:00Z",
            "outcomes": [
                {"id": 7051, "name": "Hold", "probability": 0.65},
                {"id": 7052, "name": "Cut 25 bps", "probability": 0.35},
            ],
        },
    ]
    res_econ = await this_weeks_economic_data(econ_mixed, now=NOW_UTC)
    assert isinstance(res_econ, RoundupMembers)
    assert len(res_econ.rows) == 3


@pytest.mark.asyncio
async def test_field_leaders_and_sibling_family_db_loader_bounds_resolution_date_and_survives_120_stale_rows():
    # Build >100 stale past-date open weather markets (ids 1..120) plus 3 valid tomorrow markets (ids 201..203)
    stale_rows = [
        _city_market(
            i,
            f"City{i}",
            [("50°–51°", 0.60), ("52°–53°", 0.40)],
            res_iso="2026-09-01T16:00:00Z",
        )
        for i in range(1, 121)
    ]
    valid_rows = [
        _city_market(201, "New York", [("52°–53°", 0.25), ("54°–55°", 0.34), ("56°–57°", 0.41)]),
        _city_market(202, "Chicago", [("44°–45°", 0.38), ("46°–47°", 0.32), ("48°–49°", 0.30)]),
        _city_market(203, "Miami", [("80°–81°", 0.48), ("82°–83°", 0.32), ("84°–85°", 0.20)]),
    ]
    all_rows = stale_rows + valid_rows

    class _FakeScalars:
        def __init__(self, rows):
            self._rows = rows

        def all(self):
            return list(self._rows)

    class _FakeResult:
        def __init__(self, rows):
            self._rows = rows

        def scalars(self):
            return _FakeScalars(self._rows)

    class _FakeWeatherDB:
        def __init__(self, rows):
            self.rows = rows
            self.statements = []

        async def execute(self, stmt):
            self.statements.append(stmt)
            compiled = str(stmt.compile(compile_kwargs={"literal_binds": False}))
            assert "futures_markets.resolution_date >=" in compiled
            assert "futures_markets.resolution_date <=" in compiled
            assert "ORDER BY futures_markets.id DESC" in compiled
            # Simulate SQL resolution_date window + ORDER BY id DESC LIMIT 200
            filtered = [
                r
                for r in sorted(self.rows, key=lambda x: -x["id"])
                if r.get("resolution_date") and r["resolution_date"] >= "2026-11-04"
            ][:200]
            return _FakeResult(filtered)

    fake_db = _FakeWeatherDB(all_rows)
    res_db = await tomorrows_highs(fake_db, now=NOW_UTC)
    assert len(fake_db.statements) == 1
    assert isinstance(res_db, RoundupMembers)
    assert [r["label"] for r in res_db.rows] == [
        "Miami · 80°–81°",
        "New York · 56°–57°",
        "Chicago · 44°–45°",
    ]

    # Also verify box_office_opening_weekend drops undated markets with missing_resolution_date:<id>
    undated_bo = [
        {
            "id": 999,
            "name": "Wicked opening weekend box office",
            "status": "open",
            "source": "kalshi",
            "category": "entertainment",
            "mutually_exclusive": True,
            "resolution_date": None,
            "prices_updated_at": "2026-11-05T17:00:00Z",
            "outcomes": [
                {"id": 9991, "name": "$80M–$100M", "probability": 0.60},
                {"id": 9992, "name": "$100M–$120M", "probability": 0.40},
            ],
        }
    ]
    res_bo_undated = await opening_weekend(undated_bo, now=NOW_UTC)
    assert isinstance(res_bo_undated, RoundupRefusal)
    assert ("field_leaders", "missing_resolution_date:999") in res_bo_undated.reasons


@pytest.mark.asyncio
async def test_tomorrows_highs_refuses_lowest_temperature_markets_15605():
    """#15605: heading/footer promising tomorrow's highs must refuse low-temperature markets."""
    highs = [
        _city_market(201, "Chicago", [("44°–45°", 0.38), ("46°–47°", 0.32), ("48°–49°", 0.30)]),
        _city_market(202, "Miami", [("80°–81°", 0.48), ("82°–83°", 0.32), ("84°–85°", 0.20)]),
    ]
    lows = [
        {
            **_city_market(75925277, "London", [("40°–41°", 0.30), ("42°–43°", 0.45), ("44°–45°", 0.25)]),
            "name": "Lowest temperature in London on November 6?",
        },
        {
            **_city_market(75937284, "NYC", [("36°–37°", 0.35), ("38°–39°", 0.45), ("40°–41°", 0.20)]),
            "name": "Lowest temperature in NYC on November 6?",
        },
    ]

    res = await tomorrows_highs(highs + lows, now=NOW_UTC)
    assert isinstance(res, RoundupRefusal)
    assert ("field_leaders", "wrong_weather_extreme:75925277") in res.reasons
    assert ("field_leaders", "wrong_weather_extreme:75937284") in res.reasons

    third_high = _city_market(203, "Boston", [("50°–51°", 0.36), ("52°–53°", 0.34), ("54°–55°", 0.30)])
    coherent = await tomorrows_highs(highs + lows + [third_high], now=NOW_UTC)
    assert isinstance(coherent, RoundupMembers)
    assert {m["market_id"] for m in coherent.rows} == {201, 202, 203}


@pytest.mark.asyncio
async def test_load_field_leaders_from_db_keeps_high_temp_with_low_substring_15613():
    """Do not exclude high-temp markets whose names contain 'low' inside another word."""
    yellowknife = {
        **_city_market(
            301,
            "Yellowknife",
            [("0°–1°", 0.35), ("2°–3°", 0.45), ("4°–5°", 0.20)],
        ),
        "name": "Highest temperature in Yellowknife below 5° on November 6?",
    }
    rows = [
        yellowknife,
        _city_market(302, "Chicago", [("44°–45°", 0.38), ("46°–47°", 0.32), ("48°–49°", 0.30)]),
        _city_market(303, "Miami", [("80°–81°", 0.48), ("82°–83°", 0.32), ("84°–85°", 0.20)]),
        {
            **_city_market(304, "London", [("40°–41°", 0.30), ("42°–43°", 0.45), ("44°–45°", 0.25)]),
            "name": "Lowest temperature in London on November 6?",
        },
    ]

    class _FakeScalars:
        def __init__(self, items):
            self._items = items

        def all(self):
            return list(self._items)

    class _FakeResult:
        def __init__(self, items):
            self._items = items

        def scalars(self):
            return _FakeScalars(self._items)

    class _FakeWeatherDB:
        def __init__(self, items):
            self._items = items
            self.compiled_sql = []

        async def execute(self, stmt):
            compiled_obj = stmt.compile(compile_kwargs={"literal_binds": False})
            compiled = str(compiled_obj)
            self.compiled_sql.append(compiled)
            assert "not (" not in compiled.lower()
            assert all(
                "%low%" not in str(val).lower()
                for val in (compiled_obj.params or {}).values()
            )
            return _FakeResult(self._items)

    fake_db = _FakeWeatherDB(rows)
    res = await tomorrows_highs(fake_db, now=NOW_UTC)
    assert len(fake_db.compiled_sql) == 1
    assert isinstance(res, RoundupMembers)
    assert {m["market_id"] for m in res.rows} == {301, 302, 303}


@pytest.mark.asyncio
async def test_opening_weekend_refuses_subsequent_weekend_box_office_15605():
    """#15605: heading promising opening weekends must refuse 4th/subsequent weekend markets."""
    obs = "2025-11-20T11:30:00+00:00"
    res_dt = "2025-11-23T23:59:00+00:00"
    now = datetime(2025, 11, 20, 12, 0, tzinfo=timezone.utc)

    def _film(mid: int, name: str):
        return {
            "id": mid,
            "name": name,
            "category": "entertainment",
            "llm_sport_category": "entertainment",
            "mutually_exclusive": True,
            "status": "open",
            "source": "polymarket",
            "resolution_date": res_dt,
            "outcomes": [
                {"id": mid * 10 + 1, "name": "20m+", "probability": 0.45, "observed_at": obs},
                {"id": mid * 10 + 2, "name": "10m-20m", "probability": 0.35, "observed_at": obs},
                {"id": mid * 10 + 3, "name": "<10m", "probability": 0.20, "observed_at": obs},
            ],
        }

    openers = [
        _film(801, "Alpha Opening Weekend Box Office"),
        _film(802, "Beta Opening Weekend Box Office"),
    ]
    fourth_weekend = _film(
        75153931,
        '"The Hunger Games: Sunrise on the Reaping" 4th Weekend Box Office',
    )
    refused = await opening_weekend([*openers, fourth_weekend], now=now)
    assert isinstance(refused, RoundupRefusal)
    assert ("field_leaders", "not_box_office_opening_weekend:75153931") in refused.reasons

    coherent = await opening_weekend(
        [*openers, fourth_weekend, _film(803, "Gamma Opening Weekend Box Office")],
        now=now,
    )
    assert isinstance(coherent, RoundupMembers)
    assert {m["market_id"] for m in coherent.rows} == {801, 802, 803}


@pytest.mark.asyncio
async def test_load_field_leaders_from_db_postgres_filters_mutually_exclusive_and_release_keys(
    monkeypatch,
):
    from datetime import timedelta
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from sqlalchemy.dialects import postgresql
    from sqlalchemy.ext.asyncio import AsyncSession

    from app.routes import futures as futures_route

    class _FakeScalars:
        def all(self):
            return []

    class _FakeResult:
        def scalars(self):
            return _FakeScalars()

    captured_sql: list[str] = []

    class _FakePgSession(AsyncSession):
        def __init__(self):
            self._bind = SimpleNamespace(dialect=postgresql.dialect())

        def get_bind(self, *_a, **_kw):
            return self._bind

        async def execute(self, stmt, *a, **kw):
            captured_sql.append(
                str(
                    stmt.compile(
                        dialect=postgresql.dialect(),
                        compile_kwargs={"literal_binds": True},
                    )
                )
            )
            return _FakeResult()

    await field_leaders._load_field_leaders_from_db(
        _FakePgSession(),
        domain="economic_releases_week",
        now=NOW_UTC,
    )
    assert len(captured_sql) == 1
    sql = captured_sql[0]
    assert "futures_markets.mutually_exclusive IS true" in sql
    assert "jsonb_exists(futures_markets.market_metadata, 'release_at')" in sql
    assert "jsonb_exists(futures_markets.market_metadata, 'release_time')" in sql

    # Also prove pre-screening skips withheld_price_outcome_ids_for_markets for ineligible ORM rows.
    screened_ids: list[int] = []

    async def _fake_withheld(db, markets, **kw):
        screened_ids.extend(m.id for m in markets)
        return {}

    monkeypatch.setattr(futures_route, "withheld_price_outcome_ids_for_markets", _fake_withheld)

    def _orm(mid: int, *, mutually_exclusive: bool, release_at: str | None):
        return SimpleNamespace(
            id=mid,
            name=f"CPI {mid}",
            status="open",
            source="kalshi",
            category="economics",
            llm_sport_category="economics",
            market_tier=2,
            market_type="multi_outcome",
            mutually_exclusive=mutually_exclusive,
            resolution_date=(NOW_UTC + timedelta(days=2)).isoformat(),
            updated_at=NOW_UTC,
            prices_updated_at=NOW_UTC,
            market_metadata={"release_at": release_at} if release_at else {},
            has_dated_trade_prices=False,
            outcomes=[
                SimpleNamespace(id=mid * 10 + 1, name="A", current_probability=0.6),
                SimpleNamespace(id=mid * 10 + 2, name="B", current_probability=0.4),
            ],
        )

    rows = [
        _orm(1, mutually_exclusive=True, release_at=(NOW_UTC + timedelta(days=1)).isoformat()),
        _orm(2, mutually_exclusive=False, release_at=(NOW_UTC + timedelta(days=1)).isoformat()),
        _orm(3, mutually_exclusive=True, release_at=None),
        _orm(4, mutually_exclusive=True, release_at=(NOW_UTC + timedelta(days=14)).isoformat()),
    ]

    class _FakeRowPgSession(_FakePgSession):
        async def execute(self, stmt, *a, **kw):
            return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: rows))

    await field_leaders._load_field_leaders_from_db(
        _FakeRowPgSession(),
        domain="economic_releases_week",
        now=NOW_UTC,
    )
    assert screened_ids == [1]
    assert field_leaders._is_postgres_session(AsyncMock()) is False


