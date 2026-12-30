"""#10529 — `linked_unsourced` accuses a writer only when it had a price to write.

## What was wrong, measured on production

On 2026-10-05 the matching-drift rail held `linked_unsourced` RED on ONE pair:
CS2 event 15323417 (XI Esport v struggletony, 19:00Z) with ONE open Kalshi market,
`KXCS2GAME-26OCT051500XISTR`. Both of its outcomes were stored with
`current_probability` NULL. The retained raw venue book read both legs active at
0.12/0.80 and 0.08/0.80 with a last trade of 0.00 — spreads the Kalshi
probability policy correctly declines — so there was no price to write and no
curve to draw. The alert was accusing the curve writer of skipping nothing.

## Why this gate is real PostgreSQL and not a session double

The fix is one SQL predicate — an `EXISTS` on a priced outcome inside the WHERE,
before `GROUP BY` and `LIMIT 200`. Every way it can be wrong is invisible to a
double that hands back precomputed rows:

* written as a `JOIN futures_outcomes`, the per-pair market count multiplies by
  the outcome count;
* placed after the `LIMIT` (or in a HAVING over the grouped rows), unpriced
  pairs with more markets still crowd a priced pair out of the 200;
* written as `> 0`, an honestly priced 0% outcome stops counting.

Since #10523 (Dec 23) the pair is RED only when one of its priced markets says who
wins the game, and the row names that market and why it is owed a line. A market
the writer cannot USE (outcome names matching no team), or whose series is not on
its list, is still a gap and stays RED; a spread, a total or a prop is a skip on
purpose and does not.

## Two more alarm queries live here (#12145, #12833)

The lost-link check's 48 hours and collection records, and the watchdog's "listed by
the sportsbooks", are also one SQL condition each that a double cannot prove. This
file already runs in the hosted database checks, and a new file would need a
workflow line of its own.

The check reads the whole table and compares against `NOW()`, so every row here
is seeded relative to the database clock and every assertion is scoped to this
file's own event ids — `search-recall` shares one database across its gates.
"""

import json
import os
from datetime import datetime, timedelta, timezone

import pytest

DB_URL = os.environ.get("SEARCH_TEST_DATABASE_URL")

pytestmark = [
    pytest.mark.skipif(
        not DB_URL,
        reason=(
            "set SEARCH_TEST_DATABASE_URL to run the real-Postgres #10529 "
            "linked_unsourced priced-precondition gate (CI job `search-recall` "
            "provides one)"
        ),
    ),
    pytest.mark.asyncio,
]

#: The only sport this file creates, deletes or asserts over.
SPORT_KEY = "esports_cs2_gate_10529"

#: The one collection the lost-link cases create (#12145).
CONTAINER_SLUG = "gate-10529-collection"

#: How every home team of the watchdog cases begins (#12833).
LISTED_HOME = "Gate 12833 Northside"

#: More unpriced pairs than the check's LIMIT, each carrying more markets than
#: the priced pair, so ordering by market count would put every one of them
#: ahead of it if the price test ran after the LIMIT.
CROWD = 201


def _closure(*roots):
    """The tables this query needs, and nothing else (see #5779's gate)."""
    seen: dict = {}
    pending = list(roots)
    while pending:
        table = pending.pop()
        if table.key in seen:
            continue
        seen[table.key] = table
        for fk in table.foreign_keys:
            pending.append(fk.column.table)
    return list(seen.values())


SEQUENCED = (
    "sports", "events", "futures_markets", "futures_outcomes", "win_prob_snapshots",
    "market_match_receipts", "containers", "odds_snapshots",
)


@pytest.fixture
async def pg_session():
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    import app.models.models  # noqa: F401 — registers every table on Base
    from app.models.models import (
        FuturesOutcome, MarketMatchReceipt, OddsSnapshot, WinProbSnapshot,
    )
    from app.services.database import Base

    tables = _closure(
        FuturesOutcome.__table__, WinProbSnapshot.__table__,
        MarketMatchReceipt.__table__, OddsSnapshot.__table__,
    )
    engine = create_async_engine(DB_URL)
    async with engine.begin() as conn:
        await conn.run_sync(
            lambda sync: Base.metadata.create_all(sync, tables=tables, checkfirst=True)
        )
        await _clear(conn)
        # Sibling gates seed explicit ids without advancing sequences; resync so
        # a sequence-assigned id here cannot collide with one of theirs.
        for table in SEQUENCED:
            await conn.execute(
                text(
                    "SELECT setval("
                    "  pg_get_serial_sequence(:t, 'id'),"
                    f"  COALESCE((SELECT MAX(id) FROM {table}), 0) + 1,"
                    "  false)"
                ),
                {"t": table},
            )

    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as session:
        yield session

    async with engine.begin() as conn:
        await _clear(conn)
    await engine.dispose()


async def _clear(conn):
    from sqlalchemy import text

    # The watchdog cases below sit under a real league's key, which another gate may
    # also use, so their games are told apart by name.
    await conn.execute(
        text(
            "DELETE FROM odds_snapshots WHERE event_id IN "
            "(SELECT id FROM events WHERE home_team_name LIKE :mine)"
        ),
        {"mine": f"{LISTED_HOME}%"},
    )
    await conn.execute(
        text("DELETE FROM events WHERE home_team_name LIKE :mine"),
        {"mine": f"{LISTED_HOME}%"},
    )

    mine = "SELECT e.id FROM events e JOIN sports s ON s.id = e.sport_id WHERE s.key = :k"
    await conn.execute(
        text(f"DELETE FROM win_prob_snapshots WHERE event_id IN ({mine})"),
        {"k": SPORT_KEY},
    )
    await conn.execute(
        text(
            "DELETE FROM futures_outcomes WHERE market_id IN "
            f"(SELECT id FROM futures_markets WHERE event_id IN ({mine}))"
        ),
        {"k": SPORT_KEY},
    )
    await conn.execute(
        text(f"DELETE FROM futures_markets WHERE event_id IN ({mine})"),
        {"k": SPORT_KEY},
    )
    await conn.execute(text("DELETE FROM containers WHERE slug = :s"), {"s": CONTAINER_SLUG})
    await conn.execute(text(f"DELETE FROM events WHERE id IN ({mine})"), {"k": SPORT_KEY})
    await conn.execute(text("DELETE FROM sports WHERE key = :k"), {"k": SPORT_KEY})


class _Seed:
    def __init__(self, session, sport_id: int, now: datetime):
        self.session = session
        self.sport_id = sport_id
        self.now = now
        self.n = 0

    async def event(self, *, offset_h: float = 1.0, status: str = "scheduled") -> int:
        from sqlalchemy import text

        self.n += 1
        return (
            await self.session.execute(
                text(
                    "INSERT INTO events "
                    "(sport_id, home_team_name, away_team_name, commence_time, status) "
                    "VALUES (:sid, :home, :away, :ct, :status) RETURNING id"
                ),
                {
                    "sid": self.sport_id,
                    "home": f"XI Esport {self.n}",
                    "away": f"struggletony {self.n}",
                    "ct": self.now + timedelta(hours=offset_h),
                    "status": status,
                },
            )
        ).scalar()

    async def market(
        self,
        event_id: int,
        *,
        prices,
        source: str = "kalshi",
        ticker: str | None = None,
        status: str = "open",
        age_min: float = 180,
        names=("XI Esport", "struggletony"),
        market_type: str | None = None,
        name: str = "XI Esport vs. struggletony",
        venue_type: str | None = None,
    ) -> int:
        """One market with one outcome per entry in ``prices`` (None = unpriced)."""
        from sqlalchemy import text

        self.n += 1
        ext = ticker or f"KXCS2GAME-26OCT05GATE{self.n}"
        market_id = (
            await self.session.execute(
                text(
                    "INSERT INTO futures_markets "
                    "(source, external_id, name, category, mutually_exclusive, "
                    " status, event_id, sport_id, created_at, updated_at, market_type, "
                    " market_metadata) "
                    "VALUES (:src, :ext, :name, 'game', TRUE, :status, :eid, :sid, "
                    "        :created, :created, :mtype, CAST(:meta AS jsonb)) RETURNING id"
                ),
                {
                    "src": source,
                    "ext": ext,
                    "name": name,
                    "status": status,
                    "eid": event_id,
                    "sid": self.sport_id,
                    "created": self.now - timedelta(minutes=age_min),
                    "mtype": market_type,
                    "meta": json.dumps(
                        {"content_understanding_v1": {
                            "v": 1, "semantic_type": "moneyline", "venue_type": venue_type,
                        }} if venue_type else {}
                    ),
                },
            )
        ).scalar()
        for i, price in enumerate(prices):
            await self.session.execute(
                text(
                    "INSERT INTO futures_outcomes "
                    "(market_id, external_id, name, current_probability) "
                    "VALUES (:mid, :ext, :name, :p)"
                ),
                {
                    "mid": market_id,
                    "ext": f"{ext}-{i}",
                    "name": names[i % len(names)],
                    "p": price,
                },
            )
        return market_id

    async def snapshot(self, event_id: int, source: str) -> None:
        from sqlalchemy import text

        await self.session.execute(
            text(
                "INSERT INTO win_prob_snapshots "
                "(event_id, source, home_win_probability, reading_count) "
                "VALUES (:eid, :src, 0.5, 1)"
            ),
            {"eid": event_id, "src": source},
        )


async def _seed(session) -> _Seed:
    from sqlalchemy import text

    now = (await session.execute(text("SELECT NOW()"))).scalar()
    sport_id = (
        await session.execute(
            text(
                "INSERT INTO sports (key, name, active) VALUES (:k, :k, TRUE) "
                "RETURNING id"
            ),
            {"k": SPORT_KEY},
        )
    ).scalar()
    return _Seed(session, sport_id, now)


async def _red_pairs(session) -> tuple[dict, dict]:
    import app.tasks.matching_reconciliation as mrec

    out = await mrec.check_linked_unsourced(session)
    pairs = {(r["event_id"], r["source"]): r for r in out["rows"]}
    return out, pairs


async def test_the_cs2_specimen_all_legs_unpriced_is_not_accused(pg_session):
    """15323417's shape: one open Kalshi market, both legs stored NULL."""
    seed = await _seed(pg_session)
    cs2 = await seed.event()
    await seed.market(cs2, prices=(None, None), ticker="KXCS2GAME-26OCT051500XISTR")
    control = await seed.event()
    await seed.market(control, prices=(0.6, 0.4))
    await pg_session.commit()

    _, pairs = await _red_pairs(pg_session)
    assert (control, "kalshi") in pairs  # the refusal below is not vacuous
    assert (cs2, "kalshi") not in pairs


async def test_a_genuinely_priced_pair_with_no_snapshot_stays_red(pg_session):
    seed = await _seed(pg_session)
    ev = await seed.event()
    await seed.market(ev, prices=(0.62, 0.38))
    await pg_session.commit()

    out, pairs = await _red_pairs(pg_session)
    assert out["red"] is True
    assert pairs[(ev, "kalshi")]["priced_linked_markets"] == 1


async def test_one_priced_market_among_unpriced_keeps_the_pair_and_counts_only_it(
    pg_session,
):
    """Mixed pair: eligible through its priced member. Two priced outcomes on
    that one market must still count ONE market — EXISTS, not a JOIN."""
    seed = await _seed(pg_session)
    ev = await seed.event()
    await seed.market(ev, prices=(None, None))
    await seed.market(ev, prices=(None, None))
    await seed.market(ev, prices=(0.55, 0.45))
    await pg_session.commit()

    _, pairs = await _red_pairs(pg_session)
    assert pairs[(ev, "kalshi")]["priced_linked_markets"] == 1


async def test_a_kind_of_market_the_writer_skips_is_not_accused(pg_session):
    """A map total is no game winner, whatever shape it is stored under. The same
    pair with one priced winner beside it is RED and names the winner (#10523)."""
    from app.tasks.matching_reconciliation import WRITER_ADMITS

    seed = await _seed(pg_session)
    total = dict(
        prices=(0.7, 0.3), ticker="KXCS2MAPTOTAL-26OCT051500XISTR-2",
        names=("Over 2.5 maps", "Under 2.5 maps"),
    )
    skipped = await seed.event()
    await seed.market(skipped, **total)
    both = await seed.event()
    await seed.market(both, **{**total, "ticker": "KXCS2MAPTOTAL-26OCT051500XISTR-3"})
    winner = await seed.market(both, prices=(0.6, 0.4), ticker="KXCS2GAME-26OCT051500XISTS")
    await pg_session.commit()

    _, pairs = await _red_pairs(pg_session)
    assert (skipped, "kalshi") not in pairs
    row = pairs[(both, "kalshi")]
    assert row["undrawn_markets"] == [{
        "market_id": winner, "venue_id": "KXCS2GAME-26OCT051500XISTS",
        "name": "XI Esport vs. struggletony", "why": WRITER_ADMITS,
    }]
    assert row["priced_linked_markets"] == 2 and row["markets_the_writer_skips"] == 1


async def test_a_winner_market_whose_names_match_no_team_stays_red(pg_session):
    """The writer cannot use it, and the page is short of a source: a real gap."""
    seed = await _seed(pg_session)
    ev = await seed.event()
    await seed.market(ev, prices=(0.7, 0.3), names=("Blue Side", "Red Side"))
    await pg_session.commit()

    _, pairs = await _red_pairs(pg_session)
    assert (ev, "kalshi") in pairs


async def test_polymarket_props_and_containers_are_not_accused(pg_session):
    """The three ways a Polymarket row says it is no game winner: its title, its
    outcomes, and the venue's own label read out of the stored JSONB."""
    seed = await _seed(pg_session)
    evs = {}
    for what, market in {
        "title": dict(name="XI Esport vs. struggletony - Exact Score"),
        "outcomes": dict(names=("XI Esport", "Spread -16.5")),
        "label": dict(name="CS2 Cup: Completed Match: XI Esport vs struggletony",
                      names=("Yes", "No"), venue_type="tennis_completed_match"),
    }.items():
        evs[what] = await seed.event()
        await seed.market(
            evs[what], prices=(0.6, 0.4), source="polymarket",
            ticker=f"0xgate10523{what}", **market,
        )
    control = await seed.event()
    await seed.market(
        control, prices=(0.6, 0.4), source="polymarket", ticker="0xgate10523control",
        venue_type="moneyline",
    )
    await pg_session.commit()

    out, pairs = await _red_pairs(pg_session)
    assert (control, "polymarket") in pairs
    for what, ev in evs.items():
        assert (ev, "polymarket") not in pairs, what
    assert "the writer skips on purpose" in out["detail"]


async def test_a_priced_winner_the_writers_rules_turn_away_stays_red(pg_session):
    """The writer's rules can be the fault (#10523 began as one). A series its list has
    never heard of and a match winner whose title our reader cannot read both ring, each
    with its reason; the venue's label is read out of the stored JSONB."""
    seed = await _seed(pg_session)
    unlisted, unread, silent = [await seed.event() for _ in range(3)]
    await seed.market(unlisted, prices=(0.6, 0.4), ticker="KXPEBBLEMATCH-20JAN05XISTR")
    title = "Pebble Cup, leg two: XI Esport & friends"
    await seed.market(
        unread, prices=(0.6, 0.4), source="polymarket", ticker="0xgate10523unread",
        name=title, venue_type="moneyline",
    )
    await seed.market(
        silent, prices=(0.6, 0.4), source="polymarket", ticker="0xgate10523silent", name=title,
    )
    await pg_session.commit()

    _, pairs = await _red_pairs(pg_session)
    why = {
        key: row["undrawn_markets"][0]["why"] for key, row in pairs.items()
        if key[0] in (unlisted, unread, silent)
    }
    assert why == {
        (unlisted, "kalshi"): "Kalshi series kxpebblematch is not on the chart writer's list",
        (unread, "polymarket"): "Polymarket calls it the match winner and the chart writer "
                                "cannot read its title",
    }


async def test_a_zero_probability_is_a_price(pg_session):
    seed = await _seed(pg_session)
    ev = await seed.event()
    await seed.market(ev, prices=(0.0, None))
    await pg_session.commit()

    _, pairs = await _red_pairs(pg_session)
    assert (ev, "kalshi") in pairs


async def test_a_snapshot_excludes_only_its_own_event_and_source(pg_session):
    seed = await _seed(pg_session)
    ev = await seed.event()
    other = await seed.event()
    await seed.market(ev, prices=(0.6, 0.4), source="kalshi")
    await seed.market(ev, prices=(0.6, 0.4), source="polymarket")
    await seed.market(other, prices=(0.6, 0.4), source="kalshi")
    await seed.snapshot(ev, "kalshi")
    await pg_session.commit()

    _, pairs = await _red_pairs(pg_session)
    assert (ev, "kalshi") not in pairs
    assert (ev, "polymarket") in pairs
    assert (other, "kalshi") in pairs


async def test_the_temporal_and_status_guards_still_hold_for_priced_markets(
    pg_session,
):
    seed = await _seed(pg_session)
    control = await seed.event()
    far = await seed.event(offset_h=30)
    done = await seed.event(status="completed")
    young = await seed.event()
    closed = await seed.event()
    await seed.market(control, prices=(0.6, 0.4))
    await seed.market(far, prices=(0.6, 0.4))
    await seed.market(done, prices=(0.6, 0.4))
    await seed.market(young, prices=(0.6, 0.4), age_min=5)
    await seed.market(closed, prices=(0.6, 0.4), status="closed")
    await pg_session.commit()

    _, pairs = await _red_pairs(pg_session)
    assert (control, "kalshi") in pairs  # the arms below are not vacuous
    for ev in (far, done, young, closed):
        assert (ev, "kalshi") not in pairs


async def test_unpriced_pairs_cannot_crowd_a_priced_pair_out_of_the_limit(
    pg_session,
):
    """201 unpriced pairs of two markets each would all outrank a one-market
    priced pair under `ORDER BY markets DESC LIMIT 200` if the price test ran
    after the cut. It must run before it."""
    seed = await _seed(pg_session)
    crowd = []
    for _ in range(CROWD):
        crowd_ev = await seed.event()
        crowd.append(crowd_ev)
        await seed.market(crowd_ev, prices=(None, None))
        await seed.market(crowd_ev, prices=(None, None))
    priced = await seed.event()
    await seed.market(priced, prices=(0.51, 0.49))
    await pg_session.commit()

    _, pairs = await _red_pairs(pg_session)
    assert (priced, "kalshi") in pairs
    # Scoped to this file's ids: the CI database is shared with other gates.
    assert not any((ev, "kalshi") in pairs for ev in crowd)


# #10523 (Nov 10): a numeric-threshold market is never a game winner.
#
# The RED pair at 14:27Z was Polymarket on event 15345718 (Rubini v Roncadelli),
# whose ONLY linked market was "Total Sets O/U 2.5", priced Over 0.145 / Under
# 0.855 and stored with ``market_type = 'quantity'``. No game-winner price
# existed for the writer to draw, so the alert accused it of skipping nothing.
# This exclusion keys on the stored SHAPE (``market_shape.SHAPE_QUANTITY``, a
# numeric threshold ladder) and runs in SQL; the writer's own gates, asked after it,
# cover the totals and props stored under any other shape (tests above).


async def test_the_rubini_specimen_a_lone_total_is_not_accused(pg_session):
    seed = await _seed(pg_session)
    rubini = await seed.event()
    await seed.market(
        rubini, prices=(0.145, 0.855), source="polymarket",
        ticker="0x358186a8gate10523", names=("Over", "Under"),
        market_type="quantity",
    )
    control = await seed.event()
    await seed.market(control, prices=(0.6, 0.4), source="polymarket", market_type="duel")
    await pg_session.commit()

    _, pairs = await _red_pairs(pg_session)
    assert (control, "polymarket") in pairs  # the refusal below is not vacuous
    assert (rubini, "polymarket") not in pairs


async def test_a_priced_duel_beside_a_total_stays_red_and_counts_only_the_duel(
    pg_session,
):
    seed = await _seed(pg_session)
    ev = await seed.event()
    await seed.market(ev, prices=(0.3, 0.7), source="polymarket", market_type="quantity")
    await seed.market(ev, prices=(0.55, 0.45), source="polymarket", market_type="duel")
    await pg_session.commit()

    _, pairs = await _red_pairs(pg_session)
    assert pairs[(ev, "polymarket")]["priced_linked_markets"] == 1


async def test_a_priced_total_does_not_rescue_an_unpriced_duel(pg_session):
    """The duel has no price, so there is nothing to write; the total's price
    must not make the pair look priced."""
    seed = await _seed(pg_session)
    ev = await seed.event()
    await seed.market(ev, prices=(None, None), source="polymarket", market_type="duel")
    await seed.market(ev, prices=(0.3, 0.7), source="polymarket", market_type="quantity")
    await pg_session.commit()

    _, pairs = await _red_pairs(pg_session)
    assert (ev, "polymarket") not in pairs


async def test_every_other_shape_still_counts(pg_session):
    seed = await _seed(pg_session)
    evs = {}
    for shape in ("duel", "field", "container_member", "claim", None):
        evs[shape] = await seed.event()
        await seed.market(evs[shape], prices=(0.6, 0.4), market_type=shape)
    await pg_session.commit()

    _, pairs = await _red_pairs(pg_session)
    for shape, ev in evs.items():
        assert (ev, "kalshi") in pairs, shape


# #12145: a lost link is a RECENT disagreement in a MATCHER record.
#
# All 25 rows the alarm listed on Dec 23 were last tried between Sep 3 and 13, and 7
# of them were collection records, which never claim a game at all.


async def _receipt(
    seed, market_id, *, says, hours_ago, container_id=None, lost=False,
) -> None:
    from sqlalchemy import text

    await seed.session.execute(
        text(
            "INSERT INTO market_match_receipts "
            "(market_id, source, phase, outcome, reject_reason, linked_event_id, "
            " first_attempted_at, last_attempted_at, attempt_count, container_id, detail) "
            "VALUES (:mid, 'kalshi', :phase, :outcome, :reason, :says, :at, :at, 1, :cid, "
            "        CAST(:detail AS jsonb))"
        ),
        {
            "mid": market_id,
            "phase": "container_assembly" if container_id else "pass2_general",
            "outcome": "rejected" if lost else "linked",
            "reason": "link_not_durable" if lost else None,
            "says": says,
            "at": seed.now - timedelta(hours=hours_ago),
            "cid": container_id,
            # What `verify_links_are_durable` keeps of a claim it takes back.
            "detail": json.dumps(
                {"claimed_outcome": "linked", "claimed_event_id": 4242, "observed_event_id": None}
                if lost else {}
            ),
        },
    )


async def _lost_links(session, *market_ids) -> tuple[dict, set[int]]:
    """The check, and which of THIS test's markets it lists (the database is shared)."""
    import app.tasks.matching_reconciliation as mrec

    out = await mrec.check_receipt_contradicts_link(session)
    return out, {r["market_id"] for r in out["rows"]} & set(market_ids)


async def test_a_lost_link_from_an_hour_ago_rings_and_a_september_one_does_not(pg_session):
    seed = await _seed(pg_session)
    ev, other = await seed.event(), await seed.event()
    fresh = await seed.market(other, prices=(0.6, 0.4))
    old = await seed.market(other, prices=(0.6, 0.4))
    agrees = await seed.market(other, prices=(0.6, 0.4))
    before, _ = await _lost_links(pg_session)
    await _receipt(seed, old, says=ev, hours_ago=24 * 100)
    await _receipt(seed, agrees, says=other, hours_ago=1)
    await pg_session.commit()

    out, mine = await _lost_links(pg_session, fresh, old, agrees)
    assert mine == set() and out["count"] == before["count"]

    await _receipt(seed, fresh, says=ev, hours_ago=1)
    await pg_session.commit()
    out, mine = await _lost_links(pg_session, fresh, old, agrees)
    assert out["red"] is True and mine == {fresh}
    assert out["count"] == before["count"] + 1


async def test_the_write_time_catches_have_the_same_time_limit(pg_session):
    seed = await _seed(pg_session)
    ev = await seed.event()
    old, fresh = [await seed.market(ev, prices=(0.6, 0.4)) for _ in range(2)]
    before, _ = await _lost_links(pg_session)
    await _receipt(seed, old, says=None, hours_ago=24 * 100, lost=True)
    await pg_session.commit()
    out, _ = await _lost_links(pg_session)
    assert out["count"] == before["count"]

    await _receipt(seed, fresh, says=None, hours_ago=1, lost=True)
    await pg_session.commit()
    out, mine = await _lost_links(pg_session, old, fresh)
    assert out["red"] is True and out["count"] == before["count"] + 1
    # The guard's catch is named with the game the matcher had claimed, not only counted.
    assert mine == {fresh}
    (row,) = [r for r in out["rows"] if r["market_id"] == fresh]
    assert row["matcher_claimed_event_id"] == 4242 and row["database_said_event_id"] is None


async def test_a_collection_record_never_counts_even_after_its_collection_is_gone(pg_session):
    """It says ``linked`` and names no game. Deleting the collection clears
    ``container_id`` (ON DELETE SET NULL), so the empty game id is read as well."""
    from sqlalchemy import text

    seed = await _seed(pg_session)
    ev = await seed.event()
    kept, orphaned = [await seed.market(ev, prices=(0.6, 0.4)) for _ in range(2)]
    container = (
        await pg_session.execute(
            text(
                "INSERT INTO containers (kind, name, slug, status, created_at, updated_at) "
                "VALUES ('tournament', 'Gate Cup', :slug, 'scheduled', NOW(), NOW()) "
                "RETURNING id"
            ),
            {"slug": CONTAINER_SLUG},
        )
    ).scalar()
    await _receipt(seed, kept, says=None, hours_ago=1, container_id=container)
    await _receipt(seed, orphaned, says=None, hours_ago=1)
    await pg_session.commit()

    _, mine = await _lost_links(pg_session, kept, orphaned)
    assert mine == set()


# #12833: the watchdog's "sparse sportsbook prices" counts only games a sportsbook lists.
#
# On Dec 23 one of 30 top-league games had no sportsbook price: a college game against
# a school outside Division I, known from ESPN's schedule alone. It rang.


async def test_only_a_game_the_sportsbooks_list_can_be_short_of_prices(pg_session):
    from sqlalchemy import text

    from app.tasks.data_quality_watchdog import CHECKS

    check = next(c for c in CHECKS if c["name"] == "odds_api_sparsity")
    now = (await pg_session.execute(text("SELECT NOW()"))).scalar()
    sport_ids = {}
    for league, label in (("basketball_ncaab", "College Basketball"), ("basketball_nba", "NBA")):
        sport_ids[league] = (
            await pg_session.execute(text("SELECT id FROM sports WHERE key = :k"), {"k": league})
        ).scalar() or (
            await pg_session.execute(
                text(
                    "INSERT INTO sports (key, name, active) VALUES (:k, :n, TRUE) RETURNING id"
                ),
                {"k": league, "n": label},
            )
        ).scalar()

    async def game(
        tag, *, feed_id, readings, hours_old=1, league="basketball_ncaab",
    ) -> int:
        event_id = (
            await pg_session.execute(
                text(
                    "INSERT INTO events (sport_id, external_id, home_team_name, "
                    " away_team_name, commence_time, status) "
                    "VALUES (:sid, :ext, :home, 'Harbor', :ct, 'scheduled') RETURNING id"
                ),
                {
                    "sid": sport_ids[league], "ext": feed_id, "home": f"{LISTED_HOME} {tag}",
                    "ct": now + timedelta(minutes=30),
                },
            )
        ).scalar()
        for i in range(readings):
            await pg_session.execute(
                text(
                    "INSERT INTO odds_snapshots "
                    "(event_id, bookmaker, captured_at, reading_count) "
                    "VALUES (:eid, 'gatebook', :at, 1)"
                ),
                {"eid": event_id, "at": now - timedelta(hours=hours_old, minutes=i)},
            )
        return event_id

    async def read() -> tuple[int, dict]:
        value = (await pg_session.execute(text(check["query"]))).scalar()
        rows = (await pg_session.execute(text(check["context_query"]))).mappings().all()
        return value, {r["event_id"]: r for r in rows}

    before, _ = await read()
    # Nobody's listing: no feed id and never a price. And a listed game well priced.
    unlisted = await game("espn only", feed_id=None, readings=0)
    healthy = await game("priced", feed_id="a" * 31 + "0", readings=12)
    await pg_session.commit()
    value, named = await read()
    assert value == before and not {unlisted, healthy} & set(named)

    # Listed and short of prices: by the feed's id, or by prices it once had.
    short = await game("short", feed_id="a" * 31 + "1", readings=3)
    silent = await game("silent", feed_id="a" * 31 + "2", readings=0)
    stopped = await game("stopped", feed_id=None, readings=12, hours_old=72)
    await pg_session.commit()
    value, named = await read()
    assert value == before + 3
    assert {short, silent, stopped} <= set(named) and unlisted not in named
    assert named[short]["readings_in_48h"] == 3
    assert named[short]["game"] == f"Harbor at {LISTED_HOME} short"

    # Sportsbooks list every NBA game: one the feed was never joined to is the fault itself.
    unjoined = await game("unjoined", feed_id=None, readings=0, league="basketball_nba")
    await pg_session.commit()
    value, named = await read()
    assert value == before + 4 and named[unjoined]["readings_in_48h"] == 0
