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
    # Most landings first. The visit with no tags is not an ad: it is in the rows below only.
    assert [(a["utm_source"], a["utm_campaign"], a["utm_content"]) for a in ads] == [
        ("meta", "winter_made_up", "ad_b"),
        ("meta", "winter_made_up", "ad_a"),
    ]
    assert body["creatives_scope"] == "paid_links"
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
        "retain_pct": None,
        "available": True,
        "comparable": False,
        "measured_days": 1,
        "excluded_days": 0,
    }
    assert pairs[("card_1_tap", "card_1")]["retain_pct"] == 90.0
    assert pairs[("card_1", "card_2")]["retain_pct"] == 75.0
    assert pairs[("card_2", "card_3")]["retain_pct"] == 100.0
    assert pairs[("card_3", "card_4")]["retain_pct"] == 66.7
    # The score keeps its counts and is given no share (see the test of it below).
    score = pairs[("card_5", "five_card_result")]
    assert (score["from_count"], score["to_count"]) == (18, 9)
    assert score["retain_pct"] is None and score["comparable"] is False
    # The score stopped offering the friend link during this day, so it is given no share.
    assert pairs[("five_card_result", "five_card_share")] == {
        "from_step": "five_card_result",
        "to_step": "five_card_share",
        "from_count": 0,
        "to_count": 0,
        "retain_pct": None,
        "available": False,
        "comparable": True,
        "measured_days": 0,
        "excluded_days": 1,
        "ended_on": "2026-12-31",
    }
    assert ad["counts"]["five_card_share"] == 3


def test_the_friend_link_is_compared_only_on_the_days_it_was_offered(monkeypatch):
    """The score's friend link was taken out on Dec 31 PT (#17055). A day without it is not a day
    on which nobody wanted it, and its raw counts are still there."""
    later = datetime(2027, 1, 2, 20, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(guess_funnel, "_now_utc", lambda: later)
    score = dict(landing=60, card_5=48, five_card_result=40, five_card_continue=20)
    score.update(card_6=20, card_10=10)
    days = {
        date(2026, 12, 30): {_key("ad_a"): _steps(**score, five_card_share=10)},
        date(2026, 12, 31): {_key("ad_a"): _steps(**score, five_card_share=4)},
        date(2027, 1, 1): {_key("ad_a"): _steps(**score, question_share=10)},
    }
    client = _client(days)

    def read(**params) -> tuple[dict, dict, dict]:
        body = client.get(URL, params=params).json()
        ad = body["creatives"][0]
        pair = _pairs(ad)[("five_card_result", "five_card_share")]
        return body, ad, pair

    body, ad, pair = read(days=4)
    # A quarter sent it while it was offered. The two later days don't water that down.
    assert (pair["from_count"], pair["to_count"], pair["retain_pct"]) == (40, 10, 25.0)
    assert (pair["measured_days"], pair["excluded_days"]) == (1, 2)
    assert pair["ended_on"] == body["five_card_share_ended"] == "2026-12-31"
    bridge = body["checkpoint_bridge"]["stage_1_five_card"]
    assert bridge["five_card_share_rate"] == 25.0
    row_bridge = body["rows"][0]["checkpoint_bridge"]["stage_1_five_card"]
    assert row_bridge["five_card_share_rate"] == 25.0
    # Going on to card 6 is still compared on all three days.
    assert bridge["round_2_continuation_from_five_card_result"] == 50.0
    assert bridge["measured_days"] == 3
    # Every count that was stored is still in the totals.
    assert ad["counts"]["five_card_share"] == 14
    assert body["summary_totals"]["five_card_share"] == 14
    by_day = {row["day_pt"]: row for row in body["by_day"]}
    assert by_day["2026-12-31"]["counts"]["five_card_share"] == 4
    # Two days with visits are from before the flow as it is now, and both places say so.
    assert ad["days_before_paid_flow"] == 2
    assert body["days_before_paid_flow"] == 2

    # The new flow alone: no share at all, not 0%.
    body, ad, pair = read(days=2)
    assert pair["available"] is False and pair["retain_pct"] is None
    bridge = body["checkpoint_bridge"]["stage_1_five_card"]
    assert bridge["five_card_share_rate"] is None
    assert body["days_before_paid_flow"] == ad["days_before_paid_flow"] == 0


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
        "comparable": False,
        "measured_days": 0,
        "excluded_days": 1,
    }
    assert pairs[("five_card_result", "five_card_share")]["available"] is False
    assert pairs[("five_card_result", "five_card_share")]["excluded_days"] == 0


def test_a_measured_nothing_is_a_zero_and_nothing_before_it_is_no_rate():
    client = _client(
        {TODAY: {_key("ad_a"): _steps(landing=12, card_1_tap=6, card_1=0)}}
    )
    pairs = _pairs(client.get(URL, params={"days": 1}).json()["creatives"][0])
    # Six tapped card 1 and none locked it in: that is a measured nothing, not a gap.
    assert pairs[("card_1_tap", "card_1")]["retain_pct"] == 0.0
    assert pairs[("card_1_tap", "card_1")]["available"] is True
    # Nothing reached card 1, so there is no share of it that reached card 2.
    assert pairs[("card_1", "card_2")]["retain_pct"] is None
    assert pairs[("card_1", "card_2")]["available"] is True
    assert pairs[("card_1", "card_2")]["measured_days"] == 0
    # (The first tap has no share at all: see the test of it below.)
    assert pairs[("landing", "card_1_tap")]["retain_pct"] is None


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


def test_the_read_says_since_when_the_paid_flow_is_as_it_is_and_how_much_of_the_window_is_older(
    monkeypatch,
):
    assert guess_funnel.PAID_FLOW_SINCE == date(2027, 1, 1)
    later = datetime(2027, 1, 2, 20, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(guess_funnel, "_now_utc", lambda: later)
    client = _client({})
    for days, older in ((1, 0), (2, 0), (3, 1), (7, 5), (14, 12)):
        body = client.get(URL, params={"days": days}).json()
        assert body["paid_flow_since"] == "2027-01-01"
        assert body["days_before_paid_flow"] == older, days
        assert body["creatives"] == []
    # A window that ended before the change is all older.
    assert (
        client.get(URL, params={"days": 3, "end_day": "2026-12-31"}).json()[
            "days_before_paid_flow"
        ]
        == 3
    )


def test_an_ad_row_says_how_many_of_its_days_are_from_the_older_flow(monkeypatch):
    monkeypatch.setattr(guess_funnel, "PAID_FLOW_SINCE", date(2026, 12, 30))
    client = _client(
        {
            date(2026, 12, 27): {_key("ad_a"): _steps(landing=9)},
            date(2026, 12, 28): {
                _key("ad_a"): _steps(landing=9),
                _key("ad_b"): _steps(),
            },
            date(2026, 12, 29): {
                _key("ad_a"): _steps(landing=9),
                _key("ad_b"): _steps(),
            },
            date(2026, 12, 30): {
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
    assert (ads["ad_a"]["active_days"], ads["ad_a"]["days_before_paid_flow"]) == (4, 3)
    assert (ads["ad_a"]["first_day"], ads["ad_a"]["last_day"]) == (
        "2026-12-27",
        "2026-12-30",
    )
    # A day stored with nothing counted is not a day the ad ran.
    assert (ads["ad_b"]["active_days"], ads["ad_b"]["days_before_paid_flow"]) == (2, 0)
    assert ads["ad_b"]["first_day"] == "2026-12-30"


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
            "comparable": True,
            "measured_days": 0,
            "excluded_days": 0,
        }
        for a, b in zip(seq, seq[1:])
    ]


# --- paid links only, and what has no known share (review of #16897) ---------------------------


@pytest.mark.parametrize(
    "medium, paid",
    [
        ("paid", True),
        ("paid_social", True),
        ("paid-social", True),
        (" PAID ", True),
        ("Paid_Search", True),
        ("paidish", False),
        ("unpaid", False),
        ("social", False),
        ("none", False),
        ("", False),
    ],
)
def test_a_paid_link_is_told_the_way_the_page_tells_it(medium, paid):
    assert guess_funnel.is_paid_medium(medium) is paid


def test_traffic_that_is_not_from_a_paid_link_is_never_an_ad():
    """A direct visit and two social groups all reach card 5. None is shown the score."""
    through_five = dict(
        landing=30, card_1_tap=28, card_1=28, card_2=27, card_3=26, card_4=25, card_5=25
    )
    client = _client(
        {
            TODAY: {
                "direct|none|none|none|mobile": _steps(**through_five),
                "friend|social|none|none|mobile": _steps(**through_five),
                "meta|social|winter_made_up|post_made_up|mobile": _steps(
                    **through_five
                ),
                "meta|paid|winter_made_up|ad_a|mobile": _steps(
                    **through_five, five_card_result=25
                ),
                "meta|paid_social|winter_made_up|ad_s|mobile": _steps(
                    **through_five, five_card_result=24
                ),
            }
        }
    )
    body = client.get(URL, params={"days": 1}).json()
    assert sorted((a["utm_medium"], a["utm_content"]) for a in body["creatives"]) == [
        ("paid", "ad_a"),
        ("paid_social", "ad_s"),
    ]
    # Only paid ads can be chosen: a social post's tag is not one of them.
    assert body["filters"]["utm_contents"] == ["ad_a", "ad_s"]
    # The view of all traffic is as it was: every row, and every landing in the total.
    assert len(body["rows"]) == 5
    assert body["summary_totals"]["landing"] == 150


def test_the_same_tag_on_a_paid_link_and_a_social_post_is_two_things():
    """Ten paid landings and five social ones under one source, campaign and ad tag."""
    client = _client(
        {
            TODAY: {
                "meta|paid|winter_made_up|ad_a|mobile": _steps(landing=6, card_1=4),
                "meta|paid|winter_made_up|ad_a|desktop": _steps(landing=4, card_1=2),
                "meta|social|winter_made_up|ad_a|mobile": _steps(landing=5, card_1=5),
                "friend|social|none|friend_tag|mobile": _steps(landing=3, card_1=3),
            }
        }
    )
    everything = client.get(URL, params={"days": 1}).json()
    assert everything["summary_totals"]["landing"] == 18
    assert [
        (a["utm_medium"], a["counts"]["landing"]) for a in everything["creatives"]
    ] == [("paid", 10)]
    assert everything["filters"]["utm_contents"] == ["ad_a"]

    # The ad chosen is the paid ad: ten landings on two devices, not fifteen.
    chosen = client.get(
        URL,
        params={
            "days": 1,
            "utm_source": "meta",
            "utm_campaign": "winter_made_up",
            "utm_content": "ad_a",
        },
    ).json()
    assert chosen["summary_totals"]["landing"] == 10
    assert sorted((r["utm_medium"], r["device_class"]) for r in chosen["rows"]) == [
        ("paid", "desktop"),
        ("paid", "mobile"),
    ]
    assert chosen["creatives"][0]["counts"]["landing"] == 10

    # A tag that only a friend's link carries is no ad: choosing it shows nothing.
    friend = client.get(URL, params={"days": 1, "utm_content": "friend_tag"}).json()
    assert friend["summary_totals"]["landing"] == 0
    assert friend["rows"] == [] and friend["creatives"] == []

    # One device of the two-device ad.
    phone = client.get(
        URL, params={"days": 1, "utm_content": "ad_a", "device_class": "mobile"}
    ).json()
    assert phone["creatives"][0]["counts"]["landing"] == 6


def test_the_score_has_counts_and_no_share():
    """Card 5 under an ad also counts a game carried on that is never offered the score."""
    # The last day the score offered the friend link all day.
    day = date(2026, 12, 30)
    client = _client(
        {
            day: {
                # Two games finished card 5 under this ad; one of them began from Play.
                _key("ad_a"): _steps(
                    landing=2,
                    card_1_tap=1,
                    card_1=1,
                    card_2=1,
                    card_3=1,
                    card_4=1,
                    card_5=2,
                    five_card_result=1,
                    five_card_share=1,
                )
            }
        }
    )
    body = client.get(
        URL, params={"days": 1, "end_day": day.isoformat()}
    ).json()
    pairs = _pairs(body["creatives"][0])
    score = pairs[("card_5", "five_card_result")]
    assert score["available"] is True and score["comparable"] is False
    assert (score["from_count"], score["to_count"]) == (2, 1)
    assert score["retain_pct"] is None
    assert score["measured_days"] == 1
    # Everyone who saw the score could send the friend link: that share is known.
    share = pairs[("five_card_result", "five_card_share")]
    assert share["comparable"] is True and share["retain_pct"] == 100.0
    # Between cards every pair is compared; the first tap and the score are not.
    assert [k for k, t in pairs.items() if not t["comparable"]] == [
        ("landing", "card_1_tap"),
        ("card_5", "five_card_result"),
    ]
    assert body["pairs_without_a_known_share"] == [
        ["card_5", "five_card_result"],
        ["landing", "card_1_tap"],
    ]


def test_the_first_tap_has_counts_and_no_share():
    """A landing is also counted when a saved game is carried on, with no first tap left."""
    client = _client(
        {
            TODAY: {
                # Eight games carried on through this ad after one to four answers: each is
                # a landing, none has a first tap to make, and all go on through card 5.
                _key("ad_a"): _steps(landing=8, card_2=2, card_3=4, card_4=6, card_5=8),
                # A fresh visit to another ad, for comparison.
                _key("ad_b"): _steps(
                    landing=1,
                    card_1_tap=1,
                    card_1=1,
                    card_2=1,
                    card_3=1,
                    card_4=1,
                    card_5=1,
                    five_card_result=1,
                ),
            }
        }
    )
    ads = {
        a["utm_content"]: a
        for a in client.get(URL, params={"days": 1}).json()["creatives"]
    }
    for ad in ads.values():
        first = _pairs(ad)[("landing", "card_1_tap")]
        assert first["available"] is True and first["comparable"] is False
        assert first["retain_pct"] is None
    carried = _pairs(ads["ad_a"])
    # The raw counts are all there.
    assert (
        carried[("landing", "card_1_tap")]["from_count"],
        carried[("landing", "card_1_tap")]["to_count"],
    ) == (8, 0)
    assert (
        ads["ad_a"]["counts"]["landing"] == 8 and ads["ad_a"]["counts"]["card_5"] == 8
    )
    # Nobody was counted at the first tap or card 1, so no share of them is claimed either.
    assert carried[("card_1_tap", "card_1")]["retain_pct"] is None
    assert carried[("card_1", "card_2")]["retain_pct"] is None
    # Between cards a game carried on can only make a share read high, never as a loss.
    assert carried[("card_2", "card_3")]["retain_pct"] == 200.0
    assert carried[("card_4", "card_5")]["retain_pct"] == 133.3


# --- an answer says what it was made for (review of #16897, second round) ----------------------


def test_the_read_says_which_choices_it_was_made_for():
    client = _client(
        {
            TODAY: {
                "meta|paid|winter_made_up|ad_a|mobile": _steps(landing=6),
                "meta|paid|winter_made_up|ad_a|desktop": _steps(landing=4),
            }
        }
    )
    plain = client.get(URL, params={"days": 14}).json()
    assert plain["applied"] == {
        "days": 14,
        "utm_source": None,
        "utm_campaign": None,
        "utm_content": None,
        "device_class": None,
    }
    narrowed = client.get(
        URL,
        params={
            "days": 1,
            "utm_source": "Meta",
            "utm_campaign": "winter_made_up",
            "utm_content": " AD_A ",
            "device_class": "Mobile",
        },
    ).json()
    assert narrowed["applied"] == {
        "days": 1,
        "utm_source": "meta",
        "utm_campaign": "winter_made_up",
        "utm_content": "ad_a",
        "device_class": "mobile",
    }
    assert narrowed["summary_totals"]["landing"] == 6
    # A device that is not one of ours is ignored, and the answer says so by leaving it out.
    odd = client.get(URL, params={"days": 1, "device_class": "fridge"}).json()
    assert odd["applied"]["device_class"] is None
    assert odd["summary_totals"]["landing"] == 10
    # An ad tag that is no tag is in force (it matches nothing), so it is said back.
    no_tag = client.get(URL, params={"days": 1, "utm_content": "not a tag!"}).json()
    assert no_tag["applied"]["utm_content"] == "not a tag!"
    assert no_tag["summary_totals"]["landing"] == 0
