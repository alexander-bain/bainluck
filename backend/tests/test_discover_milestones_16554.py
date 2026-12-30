"""Invented Kalshi contracts. No connection to a venue or production database."""

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from app.routes import discover_comparisons as feed
from app.utils.discover_milestones import build_milestones

NOW = datetime(2030, 1, 1, 16, tzinfo=UTC)


def field(mid, ticker, name, price):
    return dict(
        id=mid,
        external_id=ticker,
        name=name,
        source="kalshi",
        category="championship",
        status="open",
        market_type="field",
        mutually_exclusive=False,
        resolution_date=datetime(2030, 4, 11, tzinfo=UTC),
        outcomes=[
            dict(
                id=mid * 10 + i,
                market_id=mid,
                external_id=f"{ticker}-{club}",
                name=club,
                current_probability=price,
                current_yes_bid=price - 0.05,
                current_yes_ask=price + 0.05,
                last_updated=NOW - timedelta(minutes=3),
            )
            for i, club in enumerate(("FIR", "PINE", "ASH", "ELM"))
        ],
    )


def goals():
    return [
        field(i, f"KXNHLSEASONGOALS-30C{n}", f"NHL: {n}+ Goals Season", price)
        for i, (n, price) in enumerate(((40, 0.6), (50, 0.35)), 1)
    ]


def build(items):
    return build_milestones(items, as_of=NOW)


def test_complete_fields_preserve_exact_cell_identity():
    rows = goals()
    expected = build(rows)
    (card,) = expected
    assert card["columns"] == ["40+", "50+"]
    assert card["market_ids"] == ["1", "2"] and not card["by_subject"]
    assert card["rows"][0] == dict(
        name="ASH", outcome_ids=["12", "22"], probabilities=[0.6, 0.35]
    )
    assert card["expires_at"] == (NOW + timedelta(days=1, minutes=-3)).isoformat()
    rows[0]["outcomes"].reverse()
    assert build(reversed(rows)) == expected
    rows[1]["outcomes"][2]["close_time"] = NOW + timedelta(seconds=7)
    assert build(rows)[0]["expires_at"] == (NOW + timedelta(seconds=7)).isoformat()


@pytest.mark.parametrize(
    "change",
    [
        dict(name="ASH II"),
        dict(id=12),
        dict(market_id=1),
        dict(external_id="KXNHLSEASONGOALS-30C50-ASH2"),
        dict(external_id="KXNHLSEASONGOALS-30C40-ASH"),
        dict(is_winner=False),
        dict(resolution_source="closed"),
        dict(expiration_time=NOW),
        dict(last_updated=None),
        dict(last_updated=NOW + timedelta(seconds=1)),
        dict(last_updated=NOW - timedelta(days=1)),
        dict(current_probability=float("nan")),
        dict(current_yes_bid=None),
        dict(current_yes_ask=1),
        dict(current_yes_ask=0.405),
        dict(current_yes_bid=0.36),
        dict(current_yes_ask=0.29),
        dict(current_probability=0.63, current_yes_bid=0.59, current_yes_ask=0.64),
        dict(current_probability=0.59, current_yes_bid=0.56, current_yes_ask=0.62),
        dict(current_probability=0.59, current_yes_bid=0.56, current_yes_ask=0.655),
        dict(entity_id="different"),
    ],
)
def test_one_bad_leg_cannot_supply_a_fourth_row(change):
    items = goals()
    items[1]["outcomes"][2].update(change)
    assert not build(items)


@pytest.mark.parametrize(
    "change",
    [
        dict(name="NHL: 50+ Points Season"),
        dict(external_id="KXNHLSEASONGOALS-31C50"),
        dict(region="other"),
        dict(window="next season"),
        dict(category="politics"),
        dict(mutually_exclusive=True),
        dict(status="closed"),
        dict(source="polymarket"),
        dict(resolution_date=datetime(2030, 4, 12, tzinfo=UTC)),
        dict(expiration_time=NOW),
    ],
)
def test_cannot_combine_incompatible_parents(change):
    items = goals()
    items[1].update(change)
    assert not build(items)


def test_duplicate_or_settled_field_rejected_even_outside_display_rows():
    a, b = goals()
    assert not build([a, b, dict(b, id=33)])
    b["outcomes"].append(
        dict(
            b["outcomes"][0],
            name="OTHER",
            id=29,
            external_id=b["external_id"] + "-OTHER",
            resolution_source="closed",
        )
    )
    assert not build([a, b])


def awards():
    items = []
    for i in range(1, 5):
        ticker = f"KXGRAMMYCOUNT-07FEB30ART{i}"
        m = field(
            i,
            ticker,
            f"How many awards will Artist {i} win at the 72nd Grammy Awards?",
            0.5,
        )
        m.update(
            market_type="quantity",
            category="entertainment",
            resolution_date=datetime(2030, 2, 14, tzinfo=UTC),
        )
        for n, o in enumerate(m["outcomes"], 1):
            p = (9 - n) / 10 + i * 0.01
            o.update(
                name=f"At least {n}",
                external_id=f"{ticker}-{n}",
                current_probability=p,
                current_yes_bid=p - 0.02,
                current_yes_ask=p + 0.02,
            )
        items.append(m)
    return items


def test_counts_bind_parents_after_sort_and_never_estimate_an_unquoted_cell():
    items = awards()
    (card,) = build(items)
    assert card["market_ids"] == ["4", "3", "2", "1"] and card["by_subject"]
    assert card["rows"][0]["outcome_ids"] == ["41", "42", "43"]
    assert card["columns"] == ["2+", "3+", "4+"]
    assert not build_milestones(items, as_of=datetime(2030, 2, 7, tzinfo=UTC))
    last = items[1]["outcomes"][-1]
    last.update(current_probability=None, current_yes_bid=0)
    assert not build(items)


@pytest.mark.parametrize(
    "defect",
    ["cross", "stale", "gap", "edition", "ticker", "duplicate", "ceremony", "subject"],
)
def test_count_ladder_refusals(defect):
    items = awards()
    m = items[0]
    if defect == "cross":
        m["outcomes"][0].update(
            current_probability=0.3, current_yes_bid=0.29, current_yes_ask=0.31
        )
    if defect == "stale":
        m["outcomes"][1]["last_updated"] = NOW - timedelta(days=2)
    if defect == "gap":
        m["outcomes"].pop(0)
    if defect == "edition":
        m["name"] = m["name"].replace("72nd", "73rd")
    if defect == "ticker":
        m["outcomes"][2]["external_id"] = m["external_id"] + "-7"
    if defect == "duplicate":
        m["name"] = items[1]["name"]
    if defect == "ceremony":
        m["name"] = m["name"].replace("Grammy", "Critics Choice")
    if defect == "subject":
        m["subject_id"] = items[1]["subject_id"] = "same"
    assert not build(items)


def test_all_three_rounds_required_and_settlement_cannot_replace_season():
    items = []
    for i, (suffix, name) in enumerate(
        [("PLAYOFF", "Playoff"), ("SEMIFINAL", "Semifinals"), ("FINAL", "Finals")], 1
    ):
        m = field(
            i,
            "KXWNBA" + suffix + "-30",
            f"Women's Pro Basketball {name} Qualifiers",
            0.90 - 0.2 * i,
        )
        m["resolution_date"] = datetime(2030, 12, 1, tzinfo=UTC)
        items.append(m)
    assert build(items)[0]["columns"] == ["Playoffs", "Semis", "Finals"]
    assert not build(items[:2])
    for m in items:
        for o in m["outcomes"]:
            o["last_updated"] = datetime(2030, 8, 1, tzinfo=UTC)
    assert not build_milestones(items, as_of=datetime(2030, 8, 1, tzinfo=UTC))


def test_department_results_need_valid_mass_and_exact_candidate_title():
    items = []
    for i, (code, name) in enumerate(
        [("MLEP", "Le Pen"), ("JMEL", "Mélenchon"), ("DLIS", "Lisnard")], 1
    ):
        m = field(
            i,
            f"KXFRPRES1RDEPTS-30{code}-1",
            f"French presidential first round: which departments will {name} win?",
            0.32,
        )
        m.update(resolution_date=datetime(2031, 4, 18, tzinfo=UTC), category="politics")
        items.append(m)
    assert build(items)[0]["columns"] == ["Le Pen", "Mélenchon", "Lisnard"]
    leg = items[1]["outcomes"][0]
    leg["current_probability"] = 0.37
    assert not build(items)
    leg["current_probability"] = 0.32
    items[1]["name"] = items[2]["name"]
    assert not build(items)


def test_milestone_sql_and_route_opt_in(monkeypatch):
    with create_engine("sqlite://").connect() as conn:
        conn.exec_driver_sql(
            """CREATE TABLE futures_markets (
            id, name, market_type, source, category, status, mutually_exclusive,
            resolution_date, expiration_time, market_metadata, settled_at, event_id, external_id)"""
        )
        conn.exec_driver_sql("""CREATE TABLE futures_outcomes (
            market_id, id, name, current_probability, current_yes_bid, current_yes_ask,
            last_updated, is_winner, resolution_source, external_id)""")
        for m in goals():
            conn.exec_driver_sql(
                """INSERT INTO futures_markets VALUES
                (?,?, 'field','kalshi','championship','open',0,?,NULL,NULL,NULL,NULL,?)""",
                (
                    m["id"],
                    m["name"],
                    m["resolution_date"].isoformat(),
                    m["external_id"],
                ),
            )
            for o in m["outcomes"]:
                conn.exec_driver_sql(
                    """INSERT INTO futures_outcomes VALUES
                    (?,?,?,?,?,?,?,0,NULL,?)""",
                    (
                        m["id"],
                        o["id"],
                        o["name"],
                        o["current_probability"],
                        o["current_yes_bid"],
                        o["current_yes_ask"],
                        o["last_updated"].isoformat(" "),
                        o["external_id"],
                    ),
                )
        statement = feed._quotes(NOW, milestones_only=True)
        quotes = conn.execute(statement).mappings().all()
        assert len(quotes) == 8
        assert not feed._cards(
            [], NOW, milestone_quotes=[{}] * (feed._MAX_MILESTONES + 1)
        )
        assert not feed._cards(
            [],
            NOW,
            milestone_quotes=[
                *quotes[:-1],
                dict(quotes[-1], resolution_source="settled"),
            ],
        )
    monkeypatch.setenv("NEXT_PUBLIC_DISCOVER_COMPARISONS", "1")
    clock = Mock(spec=datetime)
    clock.now.return_value = NOW
    monkeypatch.setattr(feed, "datetime", clock)
    app = FastAPI()
    app.include_router(feed.router)
    plain, extra = Mock(), Mock()
    plain.mappings.return_value.all.return_value = []
    extra.mappings.return_value.all.return_value = quotes
    db = Mock(execute=AsyncMock(side_effect=[plain, plain, plain, plain, extra]))
    app.dependency_overrides[feed.get_db] = lambda: db
    path = (
        "/comparisons?kit=1&extended=1&awards=1&seasons=1&football=1&college=1&ranks=1"
    )
    with TestClient(app) as client:
        assert client.get("/comparisons?milestones=1").json() == {"cards": []}
        assert client.get(path).json() == {"cards": []}
        assert client.get(path + "&milestones=1").json() == {"cards": build(goals())}
        assert db.execute.await_count == 5


def test_different_round_deadlines_still_need_the_same_season_and_correct_months():
    items = []
    for i, (suffix, label) in enumerate(
        [("QUAR", "Quarterfinals"), ("SEMI", "Semifinals"), ("FINAL", "Final")], 1
    ):
        m = field(
            i,
            "KXUCLROUND-30" + suffix,
            f"Champions League {label} Qualifiers",
            0.90 - 0.2 * i,
        )
        m["resolution_date"] = datetime(2030, i + 2, 18, tzinfo=UTC)
        items.append(m)
    assert build(items)[0]["columns"] == ["Quarters", "Semis", "Final"]
    items[-1]["resolution_date"] = datetime(2030, 4, 18, tzinfo=UTC)
    assert not build(items)


def test_host_identity_and_empty_one_sided_tails():
    items = []
    for i, (suffix, label) in enumerate(
        [
            ("SAS", "San Antonio"),
            ("PHI", "Philadelphia"),
            ("OKC", "Oklahoma City"),
            ("LAL", "Los Angeles L"),
        ],
        1,
    ):
        m = field(
            i,
            "KXNBAPLAYOFFHOST-30" + suffix,
            f"{label}: Number of Home Playoff Games",
            0.4,
        )
        m["resolution_date"] = datetime(2030, 7, 31, tzinfo=UTC)
        m["outcomes"] = [
            dict(
                m["outcomes"][0],
                id=i * 100 + n,
                external_id=f"{m['external_id']}-{n}",
                name=f"{n}+ home playoff games",
            )
            for n in range(2, 15, 2)
        ]
        m["outcomes"][-1].update(
            current_probability=None, current_yes_bid=0, current_yes_ask=0.1
        )
        items.append(m)
    assert build(items)[0]["rows"][0]["name"] == "LA Lakers"
    items[-1]["name"] = "Los Angeles C: Number of Home Playoff Games"
    assert not build(items)


def test_all_star_selection_and_starter_fields_never_mix_years():
    roster = field(1, "KXNBAALLSTARS-31", "Pro Basketball All-Star Selections", 0.65)
    starter = field(
        2, "KXNBAASSTARTERS-31", "Pro Basketball All-Star Game Starter Selections", 0.4
    )
    roster["resolution_date"] = datetime(2031, 7, 1, tzinfo=UTC)
    starter["resolution_date"] = datetime(2031, 3, 1, tzinfo=UTC)
    assert build([roster, starter])[0]["columns"] == ["All-Star", "Starter"]
    starter["external_id"] = "KXNBAASSTARTERS-30"
    starter["resolution_date"] = datetime(2030, 3, 1, tzinfo=UTC)
    for o in starter["outcomes"]:
        o["external_id"] = o["external_id"].replace("-31-", "-30-")
    assert not build([roster, starter])


def test_never_highlight_runner_up_when_higher_quote_lacks_a_complete_row():
    a, b = goals()
    a["outcomes"].append(
        dict(
            a["outcomes"][0],
            id=89,
            name="LAKE",
            external_id=a["external_id"] + "-LAKE",
            current_probability=0.92,
            current_yes_bid=0.91,
            current_yes_ask=0.93,
        )
    )
    assert build([a, b])[0]["field_highs"] == [None, 0.35]
    items = awards()
    extra = field(
        5,
        "KXGRAMMYCOUNT-07FEB30ART5",
        "How many awards will Artist 5 win at the 72nd Grammy Awards?",
        0.5,
    )
    extra.update(
        market_type="quantity",
        category="entertainment",
        resolution_date=items[0]["resolution_date"],
    )
    for n, o in enumerate(extra["outcomes"], 1):
        o.update(
            name=f"At least {n}",
            external_id=f"{extra['external_id']}-{n}",
            current_probability=0.5 if n > 2 else 0.95,
            current_yes_bid=0.46 if n > 2 else 0.9,
            current_yes_ask=0.54 if n > 2 else 1,
        )
    assert build([*items, extra])[0]["field_highs"] == [None, 0.64, 0.54]
