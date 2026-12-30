"""Invented prices and independent review envelopes only."""

import time
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from pathlib import Path
from runpy import run_path

import pytest
from app.utils.cu_frame import sanitize_cu_frame
from app.utils.discover_cu_targets import build_cu_targets

NOW = datetime(2026, 12, 25, 12, tzinfo=UTC)
HOUR = timedelta(hours=1)


@pytest.fixture(autouse=True)
def freeze_snapshot(monkeypatch):
    monkeypatch.setattr(time, "time", lambda: NOW.timestamp())


CASES = {
    "market_cap": (
        "Will {}'s market cap be at least $2T on June 30, 2027?",
        "org",
        "economics",
        "gte",
        "2T",
        "T",
    ),
    "nomination": (
        'Will "{}" be nominated for Best Picture at the 99th Academy Awards?',
        "work",
        "entertainment",
        "eq",
        None,
        None,
    ),
    "wins": (
        "Will the {} have more than 9.5 wins during the 2026 NFL season?",
        "team",
        "football",
        "gt",
        "9.5",
        "wins",
    ),
    "nba": (
        "Will {} win 50+ games in the 2026-27 NBA regular season?",
        "team",
        "basketball",
        "gte",
        "50",
        "games",
    ),
    "ranking": (
        "Will {} finish in the top 4 of the 2026-27 Bundesliga season?",
        "team",
        "soccer",
        "lte",
        "4",
        None,
    ),
    "touchdowns": (
        "Will {} have 10+ receiving touchdowns in the 2026-27 NFL regular season?",
        "person",
        "football",
        "gte",
        "10",
        "touchdowns",
    ),
    "points": (
        "Will {} record 80+ points in the 2026-27 regular season?",
        "person",
        "hockey",
        "gte",
        "80",
        "points",
    ),
    "goals": (
        "Will {} record 30+ goals in the 2026-27 regular season?",
        "person",
        "hockey",
        "gte",
        "30",
        "goals",
    ),
}


def example(case="goals", count=3):
    template, kind, category, cmp, value, unit = CASES[case]
    rows, reviews = [], []
    for i, name in enumerate(
        (
            "Cedar Cove",
            "Bay Lake",
            "Pine Park",
            "Ada Green",
            "Alex Winter",
            "Nova Hill",
            "Sky Cove",
        )[:count],
        1,
    ):
        title = template.format(name)
        contract = f"0x{i:064x}"
        legs = [
            dict(
                id=10 * i + j,
                market_id=i,
                external_id=contract + "_" + label.lower(),
                name=label,
                last_updated=NOW - HOUR,
                current_probability=p,
                current_yes_bid=p - 0.02,
                current_yes_ask=p + 0.02,
            )
            for j, (label, p) in enumerate([("No", 1 - i / 10), ("Yes", i / 10)])
        ]
        rows.append(
            dict(
                id=i,
                name=title,
                external_id=contract,
                group_id="polymarket:999",
                market_type="container_member",
                category="game_prop",
                source="polymarket",
                llm_sport_category=category,
                mutually_exclusive=True,
                status="open",
                outcomes=legs,
                resolution_date=datetime(2027, 7, 1, tzinfo=UTC),
                volume_24h=100,
            )
        )
        subject = dict(
            name=name.lower(),
            ref=f"entity:{i}",
            entity_id=i,
            entity_kind=kind,
            type=kind,
            match="registry_alias",
        )
        dated = case == "market_cap"
        reviews.append(
            dict(
                market_id=i,
                title=title,
                source="polymarket",
                external_id=contract,
                subject_name=subject["name"],
                subject_ref=subject["ref"],
                outcome_external_ids=[o["external_id"] for o in legs],
                verified=True,
                verified_at=NOW,
                profile=dict(
                    schema_version=2,
                    writer_rev=10,
                    generated_at=NOW - 2 * HOUR,
                    frame_slot_drops={},
                    frame_drop_reason=None,
                    junk_flags=[],
                    subject_resolved=True,
                    subject_entity_id=i,
                    subject_ref=subject["ref"],
                    subjects=[subject],
                    geography="us",
                    topic=category if kind in ("org", "work") else "sports",
                    frame=dict(
                        measure="wins" if case == "nba" else case,
                        value=value,
                        comparator=cmp,
                        unit=unit,
                        horizon_kind="annual" if dated else None,
                        window_date="2027-06-30" if dated else None,
                    ),
                ),
            )
        )
    return rows, reviews


def build(rows, reviews, reserved=()):
    return build_cu_targets(rows, reviews, as_of=NOW, reserved_market_ids=reserved)


@pytest.mark.parametrize("case", CASES)
def test_exact_link_and_direct_quote(case):
    rows, reviews = example(case, 7)
    (card,) = build(rows, reviews)
    assert card["expires_at"] == (NOW + 22 * HOUR).isoformat()
    assert card["oldest_quote"] == (NOW - HOUR).isoformat()
    assert card["source"] == "polymarket"
    assert card["measure"] == reviews[0]["profile"]["frame"]["measure"]
    assert card["rows"] == [
        dict(
            name=r["profile"]["subjects"][0]["name"].title(),
            market_id=str(i),
            outcome_id=str(i * 10 + 1),
            probability=i / 10,
        )
        for i, r in reversed(list(enumerate(reviews, 1))[1:])
    ]
    for row in rows:
        row["outcomes"].reverse()
    assert [card] == build(reversed(rows), reversed(reviews))
    assert build(rows, reviews, ["7"])[0]["rows"][0]["market_id"] == "6"
    assert not build(rows, reviews, range(1, 6))


@pytest.mark.parametrize("case", sorted(set(CASES) - {"market_cap", "nomination"}))
def test_the_season_the_writer_stores_is_the_season_of_the_title(case):
    rows, reviews = example(case)
    unread = build(rows, reviews)
    for row, review in zip(rows, reviews, strict=True):
        profile = review["profile"]
        profile["frame"], _ = sanitize_cu_frame(
            profile["frame"], title=row["name"], settles_on=row["resolution_date"]
        )
        assert profile["frame"]["window_date"] in ("2026", "2026-27")
        assert profile["frame"]["window_date"] in row["name"]
    assert unread and build(rows, reviews) == unread
    reviews[0]["profile"]["frame"]["window_date"] = "2027-28"
    assert not build(rows, reviews)


@pytest.mark.parametrize(
    "path,bad",
    [
        ("row.source", "kalshi"),
        ("row.resolved", True),
        ("row.status", "closed"),
        ("row.expiration_time", NOW),
        ("row.volume_24h", None),
        ("row.volume_24h", 0),
        ("row.group_id", "polymarket:998"),
        ("row.llm_sport_category", "soccer"),
        ("row.external_id", "other"),
        ("row.subject_ref", "entity:8"),
        ("row.mutually_exclusive", False),
        ("no.last_updated", NOW - 24 * HOUR),
        ("no.name", "Yes"),
        ("no.market_id", 2),
        ("no.current_yes_ask", 0.91),
        ("no.current_probability", 0.91),
        ("no.resolution_source", "venue"),
        ("yes.id", 21),
        ("yes.external_id", "other"),
        ("yes.current_yes_bid", 0.3),
        ("yes.current_yes_ask", 0.25),
        ("yes.current_probability", float("nan")),
        ("yes.is_winner", False),
        ("yes.last_updated", NOW + HOUR),
        ("review.verified", False),
        ("review.verified_at", NOW + HOUR),
        ("review.outcome_external_ids", []),
        ("review.subject_name", "near name"),
        ("review.subject_ref", "entity:5"),
        ("review.market_id", 2),
        ("profile.generated_at", NOW - 24 * HOUR),
        ("profile.subject_resolved", False),
        ("profile.geography", "gb"),
        ("profile.frame_slot_drops", {"value": "bad"}),
        ("profile.junk_flags", ["ladder"]),
        ("profile.writer_rev", 9),
        ("frame.measure", "points"),
        ("frame.comparator", "lte"),
        ("frame.unit", "points"),
        ("frame.value", "27"),
        ("frame.horizon_kind", "monthly"),
        ("frame.window_date", "2025"),
    ],
)
def test_refuse_broken_binding_or_book(path, bad):
    rows, reviews = example()
    row, review = rows[0], reviews[0]
    profile = review["profile"]
    no, yes = row["outcomes"]
    section, field = path.split(".")
    obj = dict(
        row=row, review=review, profile=profile, frame=profile["frame"], no=no, yes=yes
    )
    obj[section][field] = bad
    assert not build(rows, reviews)


@pytest.mark.parametrize(
    "case,original,other",
    [
        ("wins", "2026", "2025"),
        ("nomination", "Picture", "Costume Design"),
        ("touchdowns", "receiving", "rushing"),
        ("ranking", "Bundesliga", "Ligue 1"),
        ("market_cap", "June", "July"),
        ("goals", "Cedar Cove", "Cedar Cove Jr."),
        ("points", "2026-27", "2026-28"),
        ("ranking", "top 4", "exactly 4"),
    ],
)
def test_keep_literal_period_statistic_and_name_even_if_review_title_matches(
    case, original, other
):
    rows, reviews = example(case)
    rows[0]["name"] = reviews[0]["title"] = rows[0]["name"].replace(original, other)
    assert not build(rows, reviews)


def test_do_not_cherry_pick_across_missing_crossed_or_expired_siblings():
    rows, reviews = example()
    extra, check = deepcopy((rows[-1], reviews[-1]))
    extra["id"] = check["market_id"] = 9
    extra["name"] = check["title"] = extra["name"].replace("30+", "40+")
    check["profile"]["frame"]["value"] = "40"
    extra["external_id"] = check["external_id"] = f"0x{9:064x}"
    for o in extra["outcomes"]:
        o["id"] += 60
        o["market_id"] = 9
        o["external_id"] = extra["external_id"] + "_" + o["name"].lower()
    check["outcome_external_ids"] = [o["external_id"] for o in extra["outcomes"]]
    rows.append(extra)
    assert not build(rows, reviews)
    reviews.append(check)
    assert build(rows, reviews)
    original = deepcopy(extra["outcomes"])
    for leg, delta in zip(extra["outcomes"], [-0.1, 0.1], strict=True):
        for field in ("current_probability", "current_yes_bid", "current_yes_ask"):
            leg[field] += delta
    assert not build(rows, reviews)
    extra["outcomes"] = original
    assert build(rows, reviews)
    extra["expiration_time"] = NOW
    assert not build(rows, reviews)


def test_reject_duplicates_even_with_one_valid_copy():
    rows, reviews = example()
    assert not build(rows + rows[:1], reviews)
    assert not build(rows, reviews + reviews[:1])
    assert not build(rows, reviews[:-1])


def test_alias_cannot_duplicate_a_subject_or_hide_an_inversion():
    rows, reviews = example()
    second = reviews[1]
    subject = second["profile"]["subjects"][0]
    subject["entity_id"] = second["profile"]["subject_entity_id"] = 1
    subject["ref"] = second["profile"]["subject_ref"] = second["subject_ref"] = (
        "entity:1"
    )
    assert not build(rows, reviews)
    rows[1]["name"] = second["title"] = rows[1]["name"].replace("30+", "40+")
    second["profile"]["frame"]["value"] = "40"
    assert not build(rows, reviews)


def test_exact_parent_and_both_tokens_even_with_updated_review():
    rows, reviews = example()
    one = rows[0]["outcomes"][0]
    one["external_id"] = reviews[0]["outcome_external_ids"][0] = f"0x{99:064x}_no"
    assert not build(rows, reviews)


def test_replay_keeps_unreviewed_members_out_of_totals():
    compare = run_path(
        str(
            Path(__file__).parent
            / "fixtures/visual_comparisons_16554/cu_target_replay.py"
        )
    )["compare"]
    rows, reviews = example()
    result = compare(rows, reviews, NOW)
    assert result["cards"] == 1 and result["distinct_links"] == 3
    assert result["short_of_30"] == 29
    for review in reviews:
        review["verified"] = False
    report = compare(rows, reviews, NOW)
    assert report["cards"] == report["verified"] == report["distinct_links"] == 0
    assert report["coverage"]["goals"]["ceiling_without_cu"] == 1
    assert all(not review["verified"] for review in reviews)


def test_price_ceiling_rejects_bad_sibling_even_without_a_profile():
    coverage = run_path(
        str(
            Path(__file__).parent
            / "fixtures/visual_comparisons_16554/cu_target_replay.py"
        )
    )["coverage"]
    rows, reviews = example("points")
    before = coverage(rows, reviews[:-1], NOW)["points"]
    assert before["price_groups"] == before["ceiling_without_cu"] == 1
    assert before["ceiling_with_matching_frames"] == 0
    sibling = deepcopy(rows[-1])
    sibling.update(id=25, name=sibling["name"].replace("80+", "90+"), volume_24h=0)
    after = coverage(rows + [sibling], reviews, NOW)["points"]
    assert after["quoted_titles"] == 3
    assert after["ceiling_without_cu"] == 0
