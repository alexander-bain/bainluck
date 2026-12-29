"""One row for each ad on the Daily funnel's admin read, and a filter by ad (#15273, ruling 916).

Every tag and count here is made up.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.routes import guess_funnel
from app.routes.admin_utils import admin_account_identity
from app.services import get_db, get_db_rw
from app.utils.durable_state import DurableEnvelope, EnvelopeRead

NOW = datetime(2026, 12, 31, 20, 0, tzinfo=timezone.utc)  # noon PT, Thu Dec 31
TODAY = date(2026, 12, 31)
ALL = guess_funnel.DAILY_FUNNEL_STEPS
PAID = guess_funnel.PAID_AD_SEQUENCE
URL = "/api/admin/analytics/daily-funnel"


def _key(
    content: str,
    device: str = "mobile",
    campaign: str = "winter_made_up",
    source: str = "meta",
) -> str:
    return f"{source}|paid|{campaign}|{content}|{device}"


def _steps(**counts: int) -> dict:
    """A row that measured every step, with the counts given and 0 for the rest."""
    return {step: counts.get(step, 0) for step in ALL}


def _client(days: dict[date, dict]) -> TestClient:
    store: dict[str, DurableEnvelope] = {}
    for day, rows in days.items():
        identity = guess_funnel.snapshot_identity_for_day(day)
        store[identity] = DurableEnvelope.build(
            identity=identity,
            schema_version=guess_funnel.DAILY_FUNNEL_SCHEMA_VERSION,
            payload={
                "day_pt": day.isoformat(),
                "distinct_keys": len(rows),
                "capped": False,
                "rows": rows,
            },
            generated_at=NOW,
            generation=10,
            complete=True,
            source="guess_funnel",
        )

    async def fake_read(
        _db, identity, *, expected_version=None, max_age_s=None, now=None
    ):
        env = store.get(identity)
        if env is None:
            return EnvelopeRead(status="missing", tier="durable")
        return EnvelopeRead(status="ok", tier="durable", envelope=env)

    app = FastAPI()
    app.include_router(guess_funnel.admin_router)

    async def _db():
        yield object()

    async def _admin():
        return SimpleNamespace(email="someone@example.test", access_level="owner")

    app.dependency_overrides[get_db] = _db
    app.dependency_overrides[get_db_rw] = _db
    app.dependency_overrides[admin_account_identity] = _admin
    for target, kwargs in (
        ("read_snapshot", {"side_effect": fake_read}),
        ("_check_admin_secret", {"return_value": None}),
    ):
        patcher = patch.object(guess_funnel, target, **kwargs)
        patcher.start()
        _PATCHERS.append(patcher)
    return TestClient(app)


_PATCHERS: list = []


@pytest.fixture(autouse=True)
def _the_clock_is_pinned(monkeypatch):
    """The read's "today" is noon PT on Dec 31, 2026, whatever the day the tests run."""
    monkeypatch.setattr(guess_funnel, "_now_utc", lambda now=NOW: now)


def teardown_function() -> None:
    while _PATCHERS:
        _PATCHERS.pop().stop()


def _pairs(row: dict) -> dict:
    return {(t["from_step"], t["to_step"]): t for t in row["transitions"]}


# --- one row for each ad ----------------------------------------------------------------------


def test_an_ad_is_one_row_across_devices_and_ads_stay_apart():
    client = _client(
        {
            TODAY: {
                _key("ad_a"): _steps(
                    landing=40,
                    card_1_tap=30,
                    card_1=30,
                    card_2=24,
                    card_3=22,
                    card_4=21,
                    card_5=20,
                    five_card_result=18,
                    five_card_share=3,
                ),
                _key("ad_a", "desktop"): _steps(
                    landing=10,
                    card_1_tap=6,
                    card_1=6,
                    card_2=6,
                    card_3=6,
                    card_4=6,
                    card_5=5,
                    five_card_result=5,
                    five_card_share=1,
                ),
                _key("ad_b"): _steps(
                    landing=60,
                    card_1_tap=24,
                    card_1=24,
                    card_2=12,
                    card_3=9,
                    card_4=9,
                    card_5=9,
                    five_card_result=9,
                    five_card_share=0,
                ),
                "direct|none|none|none|mobile": _steps(landing=7, card_1=2),
            }
        }
    )
    body = client.get(URL, params={"days": 1}).json()
    ads = body["creatives"]
    # Most landings first; the visit with no tags is a row of its own, and so is each ad.
    assert [(a["utm_source"], a["utm_campaign"], a["utm_content"]) for a in ads] == [
        ("meta", "winter_made_up", "ad_b"),
        ("meta", "winter_made_up", "ad_a"),
        ("direct", "none", "none"),
    ]
    ad_a = ads[1]
    assert ad_a["utm_medium"] == "paid"
    assert ad_a["counts"]["landing"] == 50 and ad_a["counts"]["card_5"] == 25
    assert ad_a["counts"]["five_card_share"] == 4
    assert set(ad_a["counts"]) == set(ALL)
    assert (
        ad_a["active_days"] == 1
        and ad_a["first_day"] == ad_a["last_day"] == TODAY.isoformat()
    )
    # The rows split by device are still there, untouched.
    assert len(body["rows"]) == 4
    assert body["paid_sequence"] == list(PAID)


def test_each_step_is_set_against_the_one_before_it():
    client = _client(
        {
            TODAY: {
                _key("ad_a"): _steps(
                    landing=50,
                    card_1_tap=40,
                    card_1=36,
                    card_2=27,
                    card_3=27,
                    card_4=18,
                    card_5=18,
                    five_card_result=9,
                    five_card_share=3,
                )
            }
        }
    )
    ad = client.get(URL, params={"days": 1}).json()["creatives"][0]
    assert [(t["from_step"], t["to_step"]) for t in ad["transitions"]] == list(
        zip(PAID, PAID[1:])
    )
    pairs = _pairs(ad)
    assert pairs[("landing", "card_1_tap")] == {
        "from_step": "landing",
        "to_step": "card_1_tap",
        "from_count": 50,
        "to_count": 40,
        "retain_pct": 80.0,
        "available": True,
        "measured_days": 1,
        "excluded_days": 0,
    }
    assert pairs[("card_1_tap", "card_1")]["retain_pct"] == 90.0
    assert pairs[("card_1", "card_2")]["retain_pct"] == 75.0
    assert pairs[("card_2", "card_3")]["retain_pct"] == 100.0
    assert pairs[("card_3", "card_4")]["retain_pct"] == 66.7
    assert pairs[("card_5", "five_card_result")]["retain_pct"] == 50.0
    assert pairs[("five_card_result", "five_card_share")]["retain_pct"] == 33.3


def test_a_pair_uses_only_the_days_that_measured_both_steps():
    """Before card 3 was counted, a day has no card 3: it is not a day with zero card 3."""
    early = TODAY - timedelta(days=1)
    old_row = {
        "landing": 100,
        "card_1_tap": 60,
        "card_1": 60,
        "card_2": 30,
        "card_5": 12,
    }
    client = _client(
        {
            early: {_key("ad_a"): old_row},
            TODAY: {
                _key("ad_a"): _steps(
                    landing=50,
                    card_1_tap=40,
                    card_1=40,
                    card_2=30,
                    card_3=24,
                    card_4=24,
                    card_5=24,
                    five_card_result=12,
                )
            },
        }
    )
    ad = client.get(URL, params={"days": 2}).json()["creatives"][0]
    pairs = _pairs(ad)
    # Both days measured these.
    assert (
        pairs[("landing", "card_1_tap")]["from_count"],
        pairs[("landing", "card_1_tap")]["to_count"],
    ) == (150, 100)
    assert pairs[("landing", "card_1_tap")]["measured_days"] == 2
    assert pairs[("card_1", "card_2")]["retain_pct"] == 60.0
    # Only today measured card 3: the earlier day's 30 card 2s are not set against it.
    two_to_three = pairs[("card_2", "card_3")]
    assert (two_to_three["from_count"], two_to_three["to_count"]) == (30, 24)
    assert two_to_three["retain_pct"] == 80.0
    assert two_to_three["measured_days"] == 1 and two_to_three["excluded_days"] == 1
    # Card 5 was counted on the earlier day, card 4 was not: its 12 are left out too.
    four_to_five = pairs[("card_4", "card_5")]
    assert (four_to_five["from_count"], four_to_five["to_count"]) == (24, 24)
    assert four_to_five["retain_pct"] == 100.0
    assert four_to_five["measured_days"] == 1 and four_to_five["excluded_days"] == 1
    # The totals still hold every day.
    assert ad["counts"]["card_2"] == 60 and ad["counts"]["card_5"] == 36
    assert ad["active_days"] == 2 and ad["first_day"] == early.isoformat()


def test_a_pair_that_no_day_measured_has_no_numbers():
    client = _client({TODAY: {_key("ad_a"): {"landing": 20, "card_1": 9, "card_5": 4}}})
    ad = client.get(URL, params={"days": 1}).json()["creatives"][0]
    pairs = _pairs(ad)
    assert pairs[("landing", "card_1_tap")] == {
        "from_step": "landing",
        "to_step": "card_1_tap",
        "from_count": 0,
        "to_count": 0,
        "retain_pct": None,
        "available": False,
        "measured_days": 0,
        "excluded_days": 1,
    }
    assert pairs[("five_card_result", "five_card_share")]["available"] is False
    assert pairs[("five_card_result", "five_card_share")]["excluded_days"] == 0


def test_a_measured_nothing_is_a_zero_and_nothing_before_it_is_no_rate():
    client = _client({TODAY: {_key("ad_a"): _steps(landing=12, card_1_tap=0)}})
    pairs = _pairs(client.get(URL, params={"days": 1}).json()["creatives"][0])
    assert pairs[("landing", "card_1_tap")]["retain_pct"] == 0.0
    assert pairs[("landing", "card_1_tap")]["available"] is True
    # Nothing reached card 1, so there is no share of it that reached card 2.
    assert pairs[("card_1", "card_2")]["retain_pct"] is None
    assert pairs[("card_1", "card_2")]["available"] is True
    assert pairs[("card_1", "card_2")]["measured_days"] == 0


def test_a_step_counts_as_measured_for_an_ad_only_where_all_its_rows_that_day_measured_it():
    client = _client(
        {
            TODAY: {
                _key("ad_a"): _steps(
                    landing=30, card_1_tap=20, card_1=20, card_2=10, card_3=8
                ),
                _key("ad_a", "desktop"): {
                    "landing": 10,
                    "card_1_tap": 5,
                    "card_1": 5,
                    "card_2": 5,
                },
            }
        }
    )
    ad = client.get(URL, params={"days": 1}).json()["creatives"][0]
    pairs = _pairs(ad)
    assert (
        pairs[("card_1", "card_2")]["from_count"] == 25
        and pairs[("card_1", "card_2")]["to_count"] == 15
    )
    assert pairs[("card_2", "card_3")]["available"] is False
    assert ad["counts"]["card_3"] == 8


# --- one ad at a time --------------------------------------------------------------------------


def _two_ads() -> TestClient:
    return _client(
        {
            TODAY: {
                _key("ad_a"): _steps(landing=40, card_1=30, card_5=20),
                _key("ad_a", "desktop"): _steps(landing=10, card_1=6, card_5=5),
                _key("ad_b"): _steps(landing=60, card_1=24, card_5=9),
                _key("ad_c", campaign="spring_made_up"): _steps(landing=5, card_1=1),
                _key("none"): _steps(landing=3),
                "reddit|paid|winter_made_up|ad_r|mobile": _steps(landing=8, card_1=2),
            }
        }
    )


def test_the_whole_read_can_be_narrowed_to_one_ad():
    client = _two_ads()
    body = client.get(URL, params={"days": 1, "utm_content": "ad_a"}).json()
    assert (
        body["summary_totals"]["landing"] == 50
        and body["summary_totals"]["card_5"] == 25
    )
    assert {r["utm_content"] for r in body["rows"]} == {"ad_a"}
    assert [a["utm_content"] for a in body["creatives"]] == ["ad_a"]
    assert body["by_day"][0]["counts"]["landing"] == 50
    assert body["conversion_rates"]["landing_to_card_1"] == 72.0
    # With the device too.
    body = client.get(
        URL, params={"days": 1, "utm_content": "ad_a", "device_class": "desktop"}
    ).json()
    assert body["summary_totals"]["landing"] == 10
    assert body["creatives"][0]["counts"]["landing"] == 10
    # Written loosely, it is the same ad.
    assert (
        client.get(URL, params={"days": 1, "utm_content": " AD_A "}).json()[
            "summary_totals"
        ]["landing"]
        == 50
    )
    # Visits with no ad named are a choice too.
    assert (
        client.get(URL, params={"days": 1, "utm_content": "none"}).json()[
            "summary_totals"
        ]["landing"]
        == 3
    )


def test_something_that_is_no_tag_matches_nothing_never_everything():
    client = _two_ads()
    for bad in ("ad a!", "%", "x" * 55, "<b>"):
        body = client.get(URL, params={"days": 1, "utm_content": bad}).json()
        assert body["summary_totals"]["landing"] == 0, bad
        assert body["rows"] == [] and body["creatives"] == []
    assert (
        client.get(URL, params={"days": 1, "utm_content": "x" * 61}).status_code == 422
    )
    # Left empty, it is no filter.
    assert (
        client.get(URL, params={"days": 1, "utm_content": ""}).json()["summary_totals"][
            "landing"
        ]
        == 126
    )


def test_the_ads_to_choose_from_are_those_of_the_source_and_campaign_chosen():
    client = _two_ads()
    assert client.get(URL, params={"days": 1}).json()["filters"]["utm_contents"] == [
        "ad_a",
        "ad_b",
        "ad_c",
        "ad_r",
    ]
    one = client.get(
        URL, params={"days": 1, "utm_campaign": "winter_made_up", "utm_source": "meta"}
    ).json()
    assert one["filters"]["utm_contents"] == ["ad_a", "ad_b"]
    assert client.get(URL, params={"days": 1, "utm_source": "reddit"}).json()[
        "filters"
    ]["utm_contents"] == ["ad_r"]
    # Choosing an ad, or a device, does not shorten the list it was chosen from.
    assert client.get(
        URL, params={"days": 1, "utm_content": "ad_b", "device_class": "desktop"}
    ).json()["filters"]["utm_contents"] == [
        "ad_a",
        "ad_b",
        "ad_c",
        "ad_r",
    ]
    # The other lists are as they were.
    assert one["filters"]["utm_sources"] == ["meta", "reddit"]
    assert one["filters"]["utm_campaigns"] == ["spring_made_up", "winter_made_up"]


# --- the flow as it is now ----------------------------------------------------------------------


def test_the_read_says_since_when_the_paid_flow_is_as_it_is_and_how_much_of_the_window_is_older():
    assert guess_funnel.PAID_FLOW_SINCE == date(2026, 12, 29)
    client = _client({})
    for days, older in ((1, 0), (3, 0), (4, 1), (7, 4), (14, 11)):
        body = client.get(URL, params={"days": days}).json()
        assert body["paid_flow_since"] == "2026-12-29"
        assert body["days_before_paid_flow"] == older, days
        assert body["creatives"] == []
    # A window that ended before the change is all older.
    assert (
        client.get(URL, params={"days": 3, "end_day": "2026-12-28"}).json()[
            "days_before_paid_flow"
        ]
        == 3
    )


def test_an_ad_row_says_how_many_of_its_days_are_from_the_older_flow():
    client = _client(
        {
            date(2026, 12, 27): {_key("ad_a"): _steps(landing=9)},
            date(2026, 12, 28): {
                _key("ad_a"): _steps(landing=9),
                _key("ad_b"): _steps(),
            },
            date(2026, 12, 29): {
                _key("ad_a"): _steps(landing=9),
                _key("ad_b"): _steps(landing=4),
            },
            TODAY: {_key("ad_b"): _steps(landing=4)},
        }
    )
    ads = {
        a["utm_content"]: a
        for a in client.get(URL, params={"days": 7}).json()["creatives"]
    }
    assert (ads["ad_a"]["active_days"], ads["ad_a"]["days_before_paid_flow"]) == (3, 2)
    assert (ads["ad_a"]["first_day"], ads["ad_a"]["last_day"]) == (
        "2026-12-27",
        "2026-12-29",
    )
    # A day stored with nothing counted is not a day the ad ran.
    assert (ads["ad_b"]["active_days"], ads["ad_b"]["days_before_paid_flow"]) == (2, 0)
    assert ads["ad_b"]["first_day"] == "2026-12-29"


def test_the_steps_of_a_paid_visit_are_all_stored_steps_in_the_order_they_happen():
    assert set(PAID) <= set(ALL)
    assert PAID[0] == "landing" and PAID[-2:] == ("five_card_result", "five_card_share")
    assert [ALL.index(step) for step in PAID] == sorted(
        ALL.index(step) for step in PAID
    )


def test_adjacent_pairs_alone():
    day = lambda d, counts, tracked: {
        "day_pt": d,
        "counts": counts,
        "tracked_steps": set(tracked),
    }
    seq = ("landing", "card_1", "card_2")
    out = guess_funnel._adjacent_transitions(
        [
            day("2026-12-29", {"landing": 10, "card_1": 5, "card_2": 5}, seq),
            day("2026-12-30", {"landing": 10, "card_1": 5}, ("landing", "card_1")),
            day("2026-12-31", {}, seq),
        ],
        seq,
    )
    assert [
        (
            t["from_count"],
            t["to_count"],
            t["retain_pct"],
            t["measured_days"],
            t["excluded_days"],
        )
        for t in out
    ] == [
        (20, 10, 50.0, 2, 0),
        (5, 5, 100.0, 1, 1),
    ]
    assert guess_funnel._adjacent_transitions([], seq) == [
        {
            "from_step": a,
            "to_step": b,
            "from_count": 0,
            "to_count": 0,
            "retain_pct": None,
            "available": False,
            "measured_days": 0,
            "excluded_days": 0,
        }
        for a, b in zip(seq, seq[1:])
    ]
