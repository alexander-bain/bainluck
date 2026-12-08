"""#12538 (676: A) — real-Postgres guard for Daily schedule-file override of writer/fallback editions.

Verifies against real PostgreSQL:
  1. When today's frozen edition came from the nightly writer (`draft_used=True`) and a
     scheduled day exists with zero `GuessGroupEntry` rows, `get_or_freeze_daily_edition`
     replaces `pack_json`, `source_snapshot`, and `frozen_at` under the day's advisory lock;
     a second read (even with an edited schedule) leaves it untouched.
  2. Same replacement when today's frozen edition came from bank fallback (`fallback_used=True`).
  3. When >= 1 `GuessGroupEntry` row already exists for today, `get_or_freeze_daily_edition`
     refuses the override, leaves the stored edition unchanged, and logs an ERROR naming
     `GuessGroupEntry`.
  4. An edition already built from the schedule (both `scheduled_precedence=True` and legacy
     schedule rows without `_writer_meta`) is left untouched when the schedule file changes,
     and a past day (`day < today`) is never overridden.
  5. Rodeo's served block list (`load_served_rodeo_cards`, #15006) follows the replaced
     edition's markets automatically (old writer-set markets unblock; new scheduled markets block).
"""

from __future__ import annotations

import copy
from datetime import date, datetime, timedelta, timezone
import logging
import os

import pytest
from sqlalchemy import delete, func, select, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.models.models import (
    Event,
    EventProviderAnchor,
    FuturesMarket,
    FuturesOddsSnapshot,
    FuturesOutcome,
    GuessDailyEdition,
    GuessGroupEntry,
    GuessRodeoCard,
    Sport,
    Team,
)
from app.services.database import Base
from app.utils import guess_daily as gd_mod
from app.utils.guess_daily import (
    extract_edition_writer_meta,
    get_or_freeze_daily_edition,
    load_daily_schedule,
    stage_written_daily_draft,
    today_pt,
)
from app.utils.guess_quality import build_guess_quality_table
from app.utils.guess_rodeo_bank import DAILY_STOCK_TAG_SOURCE, load_served_rodeo_cards

DB_URL = os.environ.get("SEARCH_TEST_DATABASE_URL")

needs_postgres = pytest.mark.skipif(
    not DB_URL,
    reason="set SEARCH_TEST_DATABASE_URL to run the #12538 (676: A) real Postgres guard",
)

_SET_A_BASE = 976100
_SET_B_BASE = 976200
_RODEO_CONTROL_MARKET_ID = 976301
_RODEO_CARD_IDS = (976901, 976902, 976903)
_ALL_TEST_MARKET_IDS = (
    list(range(_SET_A_BASE, _SET_A_BASE + 30))
    + list(range(_SET_B_BASE, _SET_B_BASE + 30))
    + [_RODEO_CONTROL_MARKET_ID]
)


def _clone_day_with_market_base(
    base_mid: int,
    *,
    prompt_tag: str,
) -> tuple[dict, dict[int, list[str]]]:
    """Clone the first checked-in schedule day step structure with remapped synthetic IDs."""
    days_map = load_daily_schedule()["days"]
    template = copy.deepcopy(days_map[sorted(days_map)[-1]])
    day_entry = {
        "steps": template["steps"],
        "topics": template["topics"],
        "step_cards": {"easy": [], "medium": [], "hard": []},
        "spares": {"easy": [], "medium": [], "hard": []},
    }
    needed_outcomes: dict[int, list[str]] = {}
    mid_counter = base_mid

    def _next_mid() -> int:
        nonlocal mid_counter
        mid_counter += 1
        return mid_counter

    for step in ("easy", "medium", "hard"):
        for raw_card in template["step_cards"][step]:
            card = copy.deepcopy(raw_card)
            card["id"] = f"{prompt_tag}_{card['id']}"
            if card.get("kind") != "versus":
                card["prompt"] = f"{prompt_tag}: {card['prompt']}"[:88]
            src = card.get("source")
            if isinstance(src, dict) and "market_id" in src:
                new_mid = _next_mid()
                src["market_id"] = new_mid
                needed_outcomes.setdefault(new_mid, []).append(str(src["outcome_name"]))
            elif "market_id" in card and card["market_id"] is not None:
                new_mid = _next_mid()
                card["market_id"] = new_mid
                bucket = needed_outcomes.setdefault(new_mid, [])
                for opt in card.get("options") or ():
                    if isinstance(opt, dict) and opt.get("outcome_name"):
                        bucket.append(str(opt["outcome_name"]))
            elif isinstance(card.get("options"), list):
                for opt in card["options"]:
                    if isinstance(opt, dict) and "market_id" in opt:
                        new_mid = _next_mid()
                        opt["market_id"] = new_mid
                        needed_outcomes.setdefault(new_mid, []).append(
                            str(opt["outcome_name"])
                        )
            day_entry["step_cards"][step].append(card)
    return day_entry, needed_outcomes


async def _seed_markets(
    session,
    needed_outcomes: dict[int, list[str]],
    *,
    now: datetime,
) -> dict[int, dict[str, int]]:
    """Seed real Postgres `FuturesMarket` + `FuturesOutcome` rows returning outcome_id map."""
    outcome_id_map: dict[int, dict[str, int]] = {}
    for mid, primary_names in sorted(needed_outcomes.items()):
        session.add(
            FuturesMarket(
                id=mid,
                source="kalshi",
                external_id=f"ext-{mid}",
                name=f"Daily override test market {mid}",
                status="open",
                mutually_exclusive=True,
                volume_24h=100_000.0,
                resolution_date=now + timedelta(days=45),
                market_metadata={
                    "discover_llm": {
                        "schema_version": 1,
                        "topic": "sports",
                        "subtopic": "major",
                        "archetype": "race",
                        "audience_scope": "broad",
                        "salience_score": 4,
                        "entities": ["specimen"],
                        "junk_flags": [],
                    }
                },
            )
        )
        unique_names = list(dict.fromkeys(primary_names))
        if len(unique_names) == 1:
            primary = unique_names[0]
            comp = "No" if primary.lower() != "no" else "Yes"
            p = 0.38 if (mid % 2 == 0) else 0.62
            outcomes_spec = [(primary, p), (comp, round(1.0 - p, 4))]
        else:
            probs = [0.46, 0.26, 0.15, 0.08, 0.03, 0.02]
            outcomes_spec = [
                (name, probs[idx] if idx < len(probs) else 0.01)
                for idx, name in enumerate(unique_names)
            ]

        mid_map: dict[str, int] = {}
        for idx, (oname, prob) in enumerate(outcomes_spec, start=1):
            oid = mid * 10 + idx
            mid_map[oname] = oid
            session.add(
                FuturesOutcome(
                    id=oid,
                    market_id=mid,
                    external_id=f"out-{oid}",
                    name=oname,
                    current_probability=prob,
                    current_yes_bid=max(0.01, prob - 0.01),
                    current_yes_ask=min(0.99, prob + 0.01),
                    last_updated=now,
                    is_winner=False,
                )
            )
        outcome_id_map[mid] = mid_map
    await session.commit()
    return outcome_id_map


@pytest.fixture
async def pg_engine():
    seen: dict = {}
    pending = [
        Sport.__table__,
        Event.__table__,
        EventProviderAnchor.__table__,
        Team.__table__,
        FuturesMarket.__table__,
        FuturesOutcome.__table__,
        FuturesOddsSnapshot.__table__,
        GuessDailyEdition.__table__,
        GuessGroupEntry.__table__,
        GuessRodeoCard.__table__,
    ]
    while pending:
        table = pending.pop()
        if table.key in seen:
            continue
        seen[table.key] = table
        pending.extend(fk.column.table for fk in table.foreign_keys)

    engine = create_async_engine(DB_URL)
    async with engine.begin() as conn:
        await conn.run_sync(
            lambda sync: Base.metadata.create_all(
                sync, tables=list(seen.values()), checkfirst=True
            )
        )
    yield engine
    await engine.dispose()


async def _cleanup(engine, days: list[date]) -> None:
    async with engine.begin() as conn:
        await conn.execute(
            delete(GuessRodeoCard).where(GuessRodeoCard.id.in_(list(_RODEO_CARD_IDS)))
        )
        if days:
            await conn.execute(
                delete(GuessGroupEntry).where(GuessGroupEntry.day_pt.in_(days))
            )
            await conn.execute(
                delete(GuessDailyEdition).where(GuessDailyEdition.day_pt.in_(days))
            )
        await conn.execute(
            delete(FuturesOutcome).where(
                FuturesOutcome.market_id.in_(_ALL_TEST_MARKET_IDS)
            )
        )
        await conn.execute(
            delete(FuturesMarket).where(FuturesMarket.id.in_(_ALL_TEST_MARKET_IDS))
        )


def _dummy_entry_row(day: date, group_code: str, nick: str) -> GuessGroupEntry:
    return GuessGroupEntry(
        day_pt=day,
        group_code=group_code,
        nickname=nick,
        nickname_lower=nick.lower(),
        answers=[{"card_id": f"c{i}", "step": "easy" if i < 5 else ("medium" if i < 10 else "hard")} for i in range(15)],
        step_times=[10, 10, 10],
    )


@needs_postgres
@pytest.mark.asyncio
async def test_pg_writer_frozen_edition_replaced_by_scheduled_day_and_idempotent_676(
    pg_engine,
):
    now = datetime.now(timezone.utc).replace(hour=18, minute=0, second=0, microsecond=0)
    today = today_pt(now)
    maker = async_sessionmaker(pg_engine, expire_on_commit=False)

    set_writer, outcomes_writer = _clone_day_with_market_base(_SET_A_BASE, prompt_tag="WriterA")
    set_sched, outcomes_sched = _clone_day_with_market_base(_SET_B_BASE, prompt_tag="SchedB")
    set_sched_edited, _ = _clone_day_with_market_base(_SET_B_BASE, prompt_tag="SchedBEdited")

    await _cleanup(pg_engine, [today])
    try:
        async with maker() as seed_db:
            await _seed_markets(seed_db, {**outcomes_writer, **outcomes_sched}, now=now)

        # 1. Stage nightly writer draft and freeze it with an empty schedule -> draft_used=True.
        async with maker() as s1:
            await stage_written_daily_draft(
                s1,
                today,
                set_writer,
                written_at=now - timedelta(hours=12),
                writer_metrics={"llm_calls": 4, "cards_written": 15},
            )
            writer_frozen = await get_or_freeze_daily_edition(
                s1, today, now_utc=now - timedelta(hours=2), schedule={"days": {}}
            )
            assert extract_edition_writer_meta(writer_frozen).get("draft_used") is True
            assert writer_frozen.pack_json["cards"][0]["prompt"].startswith("WriterA:")

        # 2. Schedule file now holds today and 0 GuessGroupEntry rows exist -> overrides cleanly.
        sched_now = {"days": {today.isoformat(): set_sched}}
        later = now + timedelta(minutes=15)
        async with maker() as s2:
            overridden = await get_or_freeze_daily_edition(
                s2, today, now_utc=later, schedule=sched_now
            )
            meta = extract_edition_writer_meta(overridden)
            assert overridden.pack_json["cards"][0]["prompt"].startswith("SchedB:")
            assert overridden.frozen_at == later
            assert meta.get("scheduled_precedence") is True
            assert meta.get("scheduled_override") is True
            assert meta.get("draft_used") is False
            assert meta.get("fallback_used") is False
            q = build_guess_quality_table(
                editions=[overridden],
                entries=[],
                end_day=today,
                days=1,
                card_ratings=[],
            )
            assert q["rows"][0]["source_kind"] == "scheduled"

        # 3. Second read (even if schedule entry changes) does nothing (no second freeze/loop).
        sched_edited = {"days": {today.isoformat(): set_sched_edited}}
        much_later = later + timedelta(minutes=30)
        async with maker() as s3:
            second = await get_or_freeze_daily_edition(
                s3, today, now_utc=much_later, schedule=sched_edited
            )
            assert second.pack_json["cards"][0]["prompt"].startswith("SchedB:")
            assert second.frozen_at == later
    finally:
        await _cleanup(pg_engine, [today])


@needs_postgres
@pytest.mark.asyncio
async def test_pg_fallback_frozen_edition_replaced_by_scheduled_day_and_idempotent_676(
    pg_engine,
):
    now = datetime.now(timezone.utc).replace(hour=18, minute=0, second=0, microsecond=0)
    today = today_pt(now)
    maker = async_sessionmaker(pg_engine, expire_on_commit=False)

    set_sched, outcomes_sched = _clone_day_with_market_base(_SET_B_BASE, prompt_tag="SchedB")
    set_writer, outcomes_writer = _clone_day_with_market_base(_SET_A_BASE, prompt_tag="FallbackA")

    await _cleanup(pg_engine, [today])
    try:
        async with maker() as seed_db:
            await _seed_markets(seed_db, {**outcomes_writer, **outcomes_sched}, now=now)
            # Store an already-frozen bank_fallback edition directly (fallback_used=True).
            fallback_snap = [
                {"card_id": "fb1", "market_id": _SET_A_BASE + 1, "outcome_id": (_SET_A_BASE + 1) * 10 + 1},
                {
                    "_writer_meta": True,
                    "status": "frozen",
                    "draft_used": False,
                    "fallback_used": True,
                    "fallback_reason": "no_written_draft",
                },
            ]
            seed_db.add(
                GuessDailyEdition(
                    day_pt=today,
                    edition_code=gd_mod.edition_code_for_day(today),
                    frozen_at=now - timedelta(hours=3),
                    pack_json={"day": today.isoformat(), "code": gd_mod.edition_code_for_day(today), "cards": [{"id": "fb1", "prompt": "FallbackA card"}]},
                    source_snapshot=fallback_snap,
                )
            )
            await seed_db.commit()

        sched_now = {"days": {today.isoformat(): set_sched}}
        later = now + timedelta(minutes=20)
        async with maker() as s1:
            overridden = await get_or_freeze_daily_edition(
                s1, today, now_utc=later, schedule=sched_now
            )
            meta = extract_edition_writer_meta(overridden)
            assert overridden.pack_json["cards"][0]["prompt"].startswith("SchedB:")
            assert overridden.frozen_at == later
            assert meta.get("scheduled_override") is True
            assert meta.get("fallback_used") is False
            assert meta.get("previous_fallback_used") is True
    finally:
        await _cleanup(pg_engine, [today])


@needs_postgres
@pytest.mark.asyncio
async def test_pg_existing_group_entry_refuses_schedule_override_and_logs_error_676(
    pg_engine, caplog
):
    now = datetime.now(timezone.utc).replace(hour=18, minute=0, second=0, microsecond=0)
    today = today_pt(now)
    maker = async_sessionmaker(pg_engine, expire_on_commit=False)

    set_writer, outcomes_writer = _clone_day_with_market_base(_SET_A_BASE, prompt_tag="WriterA")
    set_sched, outcomes_sched = _clone_day_with_market_base(_SET_B_BASE, prompt_tag="SchedB")

    await _cleanup(pg_engine, [today])
    try:
        async with maker() as seed_db:
            await _seed_markets(seed_db, {**outcomes_writer, **outcomes_sched}, now=now)

        async with maker() as s1:
            await stage_written_daily_draft(
                s1, today, set_writer, written_at=now - timedelta(hours=12)
            )
            frozen = await get_or_freeze_daily_edition(
                s1, today, now_utc=now - timedelta(hours=1), schedule={"days": {}}
            )
            orig_frozen_at = frozen.frozen_at
            s1.add(_dummy_entry_row(today, "ALPHA1", "PlayerOne"))
            await s1.commit()

        sched_now = {"days": {today.isoformat(): set_sched}}
        caplog.clear()
        with caplog.at_level(logging.ERROR):
            async with maker() as s2:
                kept = await get_or_freeze_daily_edition(
                    s2, today, now_utc=now + timedelta(minutes=10), schedule=sched_now
                )
            # Subsequent reads within 10 minutes reuse process cooldown without extra error logs.
            async with maker() as s3:
                kept_2 = await get_or_freeze_daily_edition(
                    s3, today, now_utc=now + timedelta(minutes=11), schedule=sched_now
                )
            async with maker() as s4:
                kept_3 = await get_or_freeze_daily_edition(
                    s4, today, now_utc=now + timedelta(minutes=12), schedule=sched_now
                )
        for edition in (kept, kept_2, kept_3):
            assert edition.pack_json["cards"][0]["prompt"].startswith("WriterA:")
            assert edition.frozen_at == orig_frozen_at
            assert extract_edition_writer_meta(edition).get("draft_used") is True
        err_logs = [
            rec
            for rec in caplog.records
            if rec.levelno >= logging.ERROR and "GuessGroupEntry" in rec.getMessage()
        ]
        assert len(err_logs) == 1
    finally:
        await _cleanup(pg_engine, [today])


@needs_postgres
@pytest.mark.asyncio
async def test_pg_scheduled_edition_and_past_day_never_overridden_when_schedule_edited_676(
    pg_engine,
):
    now = datetime.now(timezone.utc).replace(hour=18, minute=0, second=0, microsecond=0)
    today = today_pt(now)
    yesterday = today - timedelta(days=1)
    maker = async_sessionmaker(pg_engine, expire_on_commit=False)

    set_a, outcomes_a = _clone_day_with_market_base(_SET_A_BASE, prompt_tag="OrigSched")
    set_b, outcomes_b = _clone_day_with_market_base(_SET_B_BASE, prompt_tag="EditedSched")

    await _cleanup(pg_engine, [today, yesterday])
    try:
        async with maker() as seed_db:
            await _seed_markets(seed_db, {**outcomes_a, **outcomes_b}, now=now)
            # Yesterday was writer-frozen; editing schedule for yesterday must NEVER change it.
            seed_db.add(
                GuessDailyEdition(
                    day_pt=yesterday,
                    edition_code=gd_mod.edition_code_for_day(yesterday),
                    frozen_at=now - timedelta(days=1),
                    pack_json={"day": yesterday.isoformat(), "code": gd_mod.edition_code_for_day(yesterday), "cards": [{"id": "old1", "prompt": "Yesterday writer card"}]},
                    source_snapshot=[{"_writer_meta": True, "status": "frozen", "draft_used": True, "fallback_used": False}],
                )
            )
            await seed_db.commit()

        # Freeze today cleanly from schedule set_a (no draft -> empty _writer_meta).
        sched_orig = {"days": {today.isoformat(): set_a, yesterday.isoformat(): set_b}}
        async with maker() as s1:
            today_ed = await get_or_freeze_daily_edition(
                s1, today, now_utc=now, schedule=sched_orig
            )
            assert today_ed.pack_json["cards"][0]["prompt"].startswith("OrigSched:")
            orig_frozen_at = today_ed.frozen_at

        # Edit schedule for today to set_b -> today already came from schedule, so leave alone!
        sched_edited = {"days": {today.isoformat(): set_b, yesterday.isoformat(): set_b}}
        async with maker() as s2:
            today_after = await get_or_freeze_daily_edition(
                s2, today, now_utc=now + timedelta(minutes=25), schedule=sched_edited
            )
            past_after = await get_or_freeze_daily_edition(
                s2, yesterday, now_utc=now + timedelta(minutes=25), schedule=sched_edited
            )
        assert today_after.pack_json["cards"][0]["prompt"].startswith("OrigSched:")
        assert today_after.frozen_at == orig_frozen_at
        assert past_after.pack_json["cards"][0]["prompt"] == "Yesterday writer card"
        assert extract_edition_writer_meta(past_after).get("draft_used") is True
    finally:
        await _cleanup(pg_engine, [today, yesterday])


@needs_postgres
@pytest.mark.asyncio
async def test_pg_rodeo_block_list_follows_schedule_overridden_daily_edition_676(
    pg_engine,
):
    now = datetime.now(timezone.utc).replace(hour=18, minute=0, second=0, microsecond=0)
    today = today_pt(now)
    maker = async_sessionmaker(pg_engine, expire_on_commit=False)

    set_writer, outcomes_writer = _clone_day_with_market_base(_SET_A_BASE, prompt_tag="WriterA")
    set_sched, outcomes_sched = _clone_day_with_market_base(_SET_B_BASE, prompt_tag="SchedB")

    writer_mid = sorted(outcomes_writer)[0]
    sched_mid = sorted(outcomes_sched)[0]
    writer_outcome_name = outcomes_writer[writer_mid][0]
    sched_outcome_name = outcomes_sched[sched_mid][0]

    await _cleanup(pg_engine, [today])
    try:
        async with maker() as seed_db:
            oid_map = await _seed_markets(
                seed_db,
                {
                    **outcomes_writer,
                    **outcomes_sched,
                    _RODEO_CONTROL_MARKET_ID: ["Yes"],
                },
                now=now,
            )
            seed_db.add_all(
                [
                    GuessRodeoCard(
                        id=_RODEO_CARD_IDS[0],
                        market_id=writer_mid,
                        outcome_id=oid_map[writer_mid][writer_outcome_name],
                        topic="Sports",
                        prompt="Writer market resolves cleanly",
                        sub="Official results settle the market.",
                        tags={"source": DAILY_STOCK_TAG_SOURCE},
                        active=True,
                        version=1,
                    ),
                    GuessRodeoCard(
                        id=_RODEO_CARD_IDS[1],
                        market_id=sched_mid,
                        outcome_id=oid_map[sched_mid][sched_outcome_name],
                        topic="Sports",
                        prompt="Scheduled market resolves cleanly",
                        sub="Official results settle the market.",
                        tags={"source": DAILY_STOCK_TAG_SOURCE},
                        active=True,
                        version=1,
                    ),
                    GuessRodeoCard(
                        id=_RODEO_CARD_IDS[2],
                        market_id=_RODEO_CONTROL_MARKET_ID,
                        outcome_id=oid_map[_RODEO_CONTROL_MARKET_ID]["Yes"],
                        topic="Sports",
                        prompt="Control Rodeo market resolves cleanly",
                        sub="Official results settle the market.",
                        tags={"source": DAILY_STOCK_TAG_SOURCE},
                        active=True,
                        version=1,
                    ),
                ]
            )
            await seed_db.commit()

        # Before override: edition holds WriterA -> writer_mid blocked in Rodeo, sched_mid dealt.
        async with maker() as s1:
            await stage_written_daily_draft(
                s1, today, set_writer, written_at=now - timedelta(hours=12)
            )
            await get_or_freeze_daily_edition(
                s1, today, now_utc=now - timedelta(hours=1), schedule={"days": {}}
            )
            rodeo_before = await load_served_rodeo_cards(s1, now_utc=now)
            mids_before = {c["market_id"] for c in rodeo_before["cards"]}
            assert writer_mid not in mids_before
            assert sched_mid in mids_before
            assert _RODEO_CONTROL_MARKET_ID in mids_before

        # Override today's edition with SchedB -> sched_mid is now blocked in Rodeo, writer_mid dealt.
        async with maker() as s2:
            overridden = await get_or_freeze_daily_edition(
                s2,
                today,
                now_utc=now + timedelta(minutes=5),
                schedule={"days": {today.isoformat(): set_sched}},
            )
            assert overridden.pack_json["cards"][0]["prompt"].startswith("SchedB:")
            rodeo_after = await load_served_rodeo_cards(
                s2, now_utc=now + timedelta(minutes=5)
            )
            mids_after = {c["market_id"] for c in rodeo_after["cards"]}
            assert sched_mid not in mids_after
            assert writer_mid in mids_after
            assert _RODEO_CONTROL_MARKET_ID in mids_after
    finally:
        await _cleanup(pg_engine, [today])
