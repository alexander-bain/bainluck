"""Offline, invented venue and CU data only."""

import time
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from pathlib import Path
from runpy import run_path

import pytest

from app.utils.cu_junk_flags import cu_junk_flags
from app.utils.discover_cu_ladders import build_cu_ladders
from app.utils.discover_ladders import build_ladder_cards

NOW = datetime(2026, 12, 23, 14, 45, tzinfo=UTC)
HOUR = timedelta(hours=1)
NAMES = (
    "Cedar Works",
    "Juniper Cloud",
    "Aster Systems",
    "Pine Street Labs",
    "Robin Audio",
    "Canal Press",
    "Bay Books",
)


@pytest.fixture(autouse=True)
def snapshot_clock(monkeypatch):
    monkeypatch.setattr(time, "time", lambda: NOW.timestamp())


def sample(count=3, *, views=False, quarter=4):
    rows, reviews = [], []
    artists = (
        "Ocean Drive Trio",
        "Pink Satellites",
        "Spring Atlas",
        "Starling Band",
        "Neon Compass",
        "Arcade Lane",
        "Night Windows",
    )
    names = artists if views else NAMES
    for i, name in enumerate(names[:count], 1):
        code = "DEMO" + chr(64 + i)
        if views:
            title = name + ": Highest daily view count (December 2026)"
            ticker = f"KXYTVIEWSHIGH-{code}27JAN"
            measure, horizon, date = "daily_views", "monthly", "2026-12"
        else:
            title = f"{name} revenue in Q{quarter} 2026"
            ticker = f"KX{code}REV-26Q{quarter}"
            measure, horizon, date = "revenue", "quarterly", "2026"
        mid = 100 * quarter + i
        legs = []
        for j, p in enumerate([0.9, 0.65, 0.35, 0.1]):
            x = 5 + i * 2 + j
            legs.append(
                dict(
                    id=mid * 10 + j,
                    name=f"Above {x}M" if views else f"Above ${x} billion",
                    external_id=ticker + (f"-{x}.0M" if views else f"-{1000*x}M"),
                    current_probability=p,
                    current_yes_bid=p - 0.01,
                    current_yes_ask=p + 0.01,
                    last_updated=NOW - j * HOUR,
                )
            )
        rows.append(
            dict(
                id=mid,
                name=title,
                source="kalshi",
                external_id=ticker,
                category="entertainment" if views else "economics",
                market_type="quantity",
                mutually_exclusive=False,
                status="open",
                volume_24h=55,
                resolution_date=NOW + 100 * HOUR,
                outcomes=legs,
            )
        )
        ref = f"entity:{i}"
        profile = dict(
            schema_version=2,
            writer_rev=10,
            generated_at=(NOW - 4 * HOUR).isoformat(),
            geography="us",
            junk_flags=cu_junk_flags([leg["name"] for leg in legs], []),
            frame_drop_reason=None,
            frame_slot_drops={},
            frame=dict(
                measure=measure,
                horizon_kind=horizon,
                window_date=date,
                value=None,
                comparator=None,
                unit=None,
            ),
            subject_resolved=True,
            subject_ref=ref,
            subject_entity_id=i,
            subjects=[
                dict(
                    name=name,
                    type="org",
                    entity_kind="org",
                    ref=ref,
                    entity_id=i,
                    match="registry_alias",
                )
            ],
        )
        reviews.append(
            dict(
                market_id=mid,
                source="kalshi",
                external_id=ticker,
                title=title,
                outcome_external_ids=[o["external_id"] for o in legs],
                verified=True,
                verified_at=NOW - HOUR,
                subject_name=name,
                subject_ref=ref,
                profile=profile,
            )
        )
    return rows, reviews


def build(rows, reviews, reserved=()):
    snapshot = datetime.fromtimestamp(time.time(), UTC)
    return build_cu_ladders(rows, reviews, as_of=snapshot, reserved_market_ids=reserved)


@pytest.mark.parametrize("views", [False, True])
def test_exact_prices_parity_and_incremental_links(views):
    rows, reviews = sample(7, views=views)
    assert all(r["profile"]["junk_flags"] == ["ladder"] for r in reviews)
    saved = deepcopy((rows, reviews))
    cards = build(rows, reviews)
    assert cards == build(reversed(rows), reversed(reviews))
    assert (rows, reviews) == saved
    assert [len(c["rows"]) for c in cards] == [4, 3]
    assert [r["market_id"] for c in cards for r in c["rows"]] == [
        str(r["id"]) for r in reversed(rows)
    ]
    assert cards[0]["measure"] == ("peak daily youtube views" if views else "revenue")
    assert cards[0]["period"] == ("december 2026" if views else "q4 2026")
    assert cards[0]["rows"][0]["median"] == pytest.approx(
        20.5 * (1e6 if views else 1000)
    )
    assert cards[0]["expires_at"] == (NOW + 20 * HOUR).isoformat()
    assert cards[0]["oldest_quote"] == (NOW - 3 * HOUR).isoformat()
    assert "entity:" not in repr(cards)
    # Independent control with the explicit delimiters the existing parser needs.
    control = deepcopy(rows)
    if not views:
        assert build_ladder_cards(rows, as_of=NOW) == []
        for row, name in zip(control, NAMES, strict=True):
            row["name"] = f'"{name}" revenue in Q4 2026'
    plain = build_ladder_cards(control, as_of=NOW)
    assert [
        {k: v for k, v in c.items() if k not in ("expires_at", "oldest_quote")}
        for c in cards
    ] == plain
    (only,) = build(rows, reviews, [401, "405", 406, 407])
    assert [r["market_id"] for r in only["rows"]] == ["404", "403", "402"]


@pytest.mark.parametrize(
    "path,bad",
    [
        ("review.verified", 1),
        ("review.title", "Another company"),
        ("review.market_id", 410),
        ("review.source", "polymarket"),
        ("review.external_id", "KXDEMOBREV-26Q4"),
        ("review.subject_ref", "entity:12"),
        ("review.subject_name", "Cedar Work"),
        ("review.verified_at", NOW + HOUR),
        ("review.verified_at", NOW - 5 * HOUR),
        ("cu.subject_resolved", False),
        ("cu.subject_entity_id", True),
        ("cu.subject_ref", "unresolved:__none__"),
        ("cu.subjects", []),
        ("subject.entity_kind", "person"),
        ("subject.match", "unresolved"),
        ("cu.frame_drop_reason", "absent"),
        ("cu.frame_slot_drops", {"window_date": "invalid_window_date"}),
        ("cu.frame.horizon_kind", "monthly"),
        ("cu.frame.window_date", "2025"),
        ("cu.frame.unit", "USD"),
        ("cu.frame.value", "4"),
        ("cu.frame.comparator", "gt"),
        ("cu.frame.measure", "vote_share"),
        ("cu.geography", "global"),
        ("cu.generated_at", NOW - 24 * HOUR),
        ("cu.junk_flags", ["junk"]),
        ("cu.schema_version", 1),
        ("cu.writer_rev", 9),
        ("row.id", "../wrong"),
        ("row.status", "closed"),
        ("row.mutually_exclusive", True),
        ("row.volume_24h", 0),
        ("row.volume_24h", float("nan")),
        ("row.expiration_time", NOW),
        ("row.resolution_date", None),
        ("row.region", "other"),
        ("row.subject_ref", "entity:114"),
        ("leg.market_id", 412),
        ("leg.current_yes_bid", None),
        ("leg.current_yes_bid", 0.95),
        ("leg.current_yes_ask", 0.99),
        ("leg.current_probability", float("nan")),
        ("leg.resolved", True),
        ("leg.last_updated", NOW - 24 * HOUR),
        ("leg.last_updated", NOW + HOUR),
        ("leg.close_time", NOW),
        ("leg.name", "Above $7 billion"),
        ("leg.name", "Above €8 billion"),
        ("leg.external_id", "KXDEMOAREV-26Q4-8050M"),
    ],
)
def test_one_bad_parent_or_leg_cannot_leave_a_card(path, bad):
    rows, reviews = sample()
    cu = reviews[0]["profile"]
    item = {
        "review": reviews[0],
        "cu": cu,
        "subject": cu["subjects"][0],
        "row": rows[0],
        "leg": rows[0]["outcomes"][1],
    }
    *steps, k = path.split(".")
    for step in steps:
        item = item[step]
    item[k] = bad
    assert build(rows, reviews) == []


def test_denies_duplicates_stale_reservations_and_self_attestation():
    rows, reviews = sample()
    assert not build(rows, reviews + [reviews[0]])
    assert not build(rows + [rows[1]], reviews)
    assert not build(rows, reviews, [401])
    for row, review in zip(rows, reviews, strict=True):
        row["profile"] = review["profile"]
        row["verified"] = True
    assert not build(rows, [])
    rows[0]["outcomes"][0]["id"] = rows[1]["outcomes"][1]["id"]
    assert not build(rows, reviews)


def test_quarters_cannot_cross_or_suppress_each_other():
    a, x = sample(quarter=1)
    b, y = sample(quarter=2)
    assert not build(a[:2] + b[2:], x + y)
    assert [card["period"] for card in build(a + b, x + y)] == ["q1 2026", "q2 2026"]


@pytest.mark.parametrize("views", [True, False])
def test_bad_rung_or_ticker_even_with_matching_review(views):
    rows, reviews = sample(views=views)
    leg = rows[0]["outcomes"][1]
    leg.update(current_probability=0.93, current_yes_bid=0.92, current_yes_ask=0.94)
    assert not build(rows, reviews)
    rows, reviews = sample(views=views)
    old = rows[0]["external_id"]
    new = old[:-3] + "FEB" if views else old[:-2] + "Q3"
    rows[0]["external_id"] = reviews[0]["external_id"] = new
    for leg in rows[0]["outcomes"]:
        leg["external_id"] = leg["external_id"].replace(old, new)
    reviews[0]["outcome_external_ids"] = [o["external_id"] for o in rows[0]["outcomes"]]
    assert not build(rows, reviews)


def test_no_interpolation_past_removed_or_reassigned_strike():
    rows, reviews = sample()
    first = rows[0]["outcomes"]
    first.reverse()
    assert len(build(rows, reviews)) == 1
    first.pop(1)
    assert not build(rows, reviews)
    rows, reviews = sample()
    rows[0]["outcomes"][1]["external_id"] = rows[0]["external_id"] + "-8100M"
    reviews[0]["outcome_external_ids"][1] = rows[0]["outcomes"][1]["external_id"]
    assert not build(rows, reviews)


def test_cutoff_from_one_child_and_ambiguous_subject():
    rows, reviews = sample()
    rows[1]["outcomes"][1]["close_time"] = NOW + HOUR
    assert build(rows, reviews)[0]["expires_at"] == (NOW + HOUR).isoformat()
    r = reviews[1]
    r["subject_ref"] = "entity:1"
    r["profile"].update(subject_ref="entity:1", subject_entity_id=1)
    r["profile"]["subjects"][0].update(ref="entity:1", entity_id=1)
    assert not build(rows, reviews)


def test_replay_counts_new_links_only_and_prints_no_subjects():
    script = Path(__file__).parent / "fixtures/visual_comparisons_16554/cu_replay.py"
    compare = run_path(str(script))["compare"]
    rows, reviews = sample(4)
    views, checked = sample(4, views=True, quarter=1)
    report = compare(rows + views, reviews + checked, NOW)
    assert report["reserved_ladder_markets"] == 4
    assert report["additional_cards"] == 1
    assert report["additional_links"] == 4
    assert report["by_measure"] == {"revenue": 1}
    assert NAMES[0] not in repr(report)
    assert compare(rows + views, [], NOW)["additional_cards"] == 0


def test_normalized_month_and_literal_unit_with_calendar_rollover():
    rows, reviews = sample(views=True)
    for review in reviews:
        review["profile"]["frame"]["unit"] = "view"
    assert len(build(rows, reviews)) == 1
    reviews[0]["profile"]["frame"]["window_date"] = "2027-01"
    assert not build(rows, reviews)


def test_near_name_rejected_even_if_profile_and_review_agree():
    rows, reviews = sample()
    reviews[0]["subject_name"] = "Cedar Work"
    reviews[0]["profile"]["subjects"][0]["name"] = "Cedar Work"
    assert not build(rows, reviews)


@pytest.mark.parametrize("views", [False, True])
def test_only_the_ladder_flag_can_accompany_verified_thresholds(views):
    rows, reviews = sample(views=views)
    profile = reviews[0]["profile"]
    labels = [leg["name"] for leg in rows[0]["outcomes"]]
    assert profile["junk_flags"] == ["ladder"]
    assert len(build(rows, reviews)) == 1
    profile["junk_flags"] = cu_junk_flags(labels, ["dated_bucket"])
    assert profile["junk_flags"] == ["dated_bucket", "ladder"]
    assert not build(rows, reviews)
    for flags in (
        ["dated_bucket"],
        ["ladder", "other"],
        ["ladder", "ladder"],
        None,
        "ladder",
    ):
        profile["junk_flags"] = flags
        assert not build(rows, reviews)
