"""#14358 — Auto-daily bank tests (557: A, step 1).

Verifies that when a PT calendar day has no entry in `daily_schedule.json`:
1. Requesting each day from Dec 5 to Dec 18 returns 15 cards from the bank,
   identical for every player on that day, with no card repeated inside 7 days.
2. When one chosen primary card's market closes, another bank card replaces it
   and the set still contains 15 valid playable cards.
3. An unscheduled day does NOT fall back to 503 `"reason": "unscheduled"` when
   the bank can fill 15 live cards.
4. When fewer than 15 cards resolve (or no valid 15-card set can be built),
   the route returns 503 `"reason": "unscheduled"` as today and emits a loud
   warning log stating how many cards resolved and why each remaining card was
   refused.
"""

from __future__ import annotations

import contextlib
import copy
import logging
from datetime import date, datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.main import app
from app.models.models import GuessDailyEdition, GuessGroupEntry
from app.routes import guess as guess_routes
from app.services.database import get_db_rw
from app.utils import guess_daily as gd_mod
from app.utils.guess_daily import (
    SCHEDULE_PATH,
    _template_fingerprint,
    load_daily_schedule,
    today_pt,
)


class _SyncAsyncSession:
    """Minimal async wrapper around sync SQLite Session matching guess route usage."""

    def __init__(self, session):
        self._session = session

    def add(self, instance):
        self._session.add(instance)

    async def flush(self):
        self._session.flush()

    async def commit(self):
        self._session.commit()

    async def rollback(self):
        self._session.rollback()

    @contextlib.asynccontextmanager
    async def begin_nested(self):
        nested = self._session.begin_nested()
        try:
            yield nested
            nested.commit()
        except Exception:
            nested.rollback()
            raise

    async def execute(self, statement, params=None):
        return self._session.execute(statement, params or {})

    async def scalar(self, statement):
        return self._session.scalar(statement)

    async def scalars(self, statement):
        return self._session.scalars(statement)


def _detail_for(
    market_id: int,
    outcomes: list[tuple[str, float]],
    *,
    stamp: str,
    status: str = "open",
) -> dict:
    return {
        "id": market_id,
        "name": f"Bank Market {market_id}",
        "status": status,
        "representation": "verified_title",
        "resolution_date": None,
        "llm_sport_category": None,
        "outcomes": [
            {
                "id": market_id * 100 + i,
                "name": name,
                "probability": prob,
                "status": "open" if status == "open" else "closed",
                "is_winner": False,
                "is_out": False,
                "kalshi_no_bid": False,
                "rendered_percent": None,
                "source_mark": {"state": "verified"},
                "last_updated": stamp,
            }
            for i, (name, prob) in enumerate(outcomes)
        ],
    }


def _build_full_bank_details(sched: dict, *, stamp: str) -> dict[int, dict]:
    """Populate playable market details for every card in the checked-in bank.

    Each ``(market_id, outcome_name)`` gets at most one outcome row whose
    probability satisfies every card across ``sched`` that references it.
    """
    probs_by_market: dict[int, dict[str, float]] = {}

    def _iter_templates():
        for day_key in sorted(sched["days"].keys()):
            day_obj = sched["days"][day_key]
            for grp in ("step_cards", "spares"):
                for step in ("easy", "medium", "hard"):
                    for tmpl in (day_obj.get(grp) or {}).get(step) or ():
                        yield day_key, grp, step, tmpl

    # Record which (market_id, outcome_name) pairs are used by `four` cards so
    # any shared `leader` option gets a slot-flexible probability in [31..69]%.
    four_keys: set[tuple[int, str]] = {
        (int(tmpl["source"]["market_id"]), str(tmpl["source"]["outcome_name"]))
        for _, _, _, tmpl in _iter_templates()
        if tmpl["kind"] == "four"
    }

    # Pass 1: leader cards (bounded <=1.0 sum when dependent, >=5pp top-2 lead gap;
    # all values <=0.38 so any shared `side` or `chance` card also clears mid-gap).
    leader_idx = 0
    for _, _, _, tmpl in _iter_templates():
        if tmpl["kind"] != "leader":
            continue
        mid = int(tmpl["market_id"])
        bucket = probs_by_market.setdefault(mid, {})
        opts = tmpl["options"]
        preferred_slots = [
            i for i, opt in enumerate(opts) if (mid, str(opt["outcome_name"])) in four_keys
        ]
        if preferred_slots:
            winner_slot = preferred_slots[0]
        else:
            existing_winners = [
                i for i, opt in enumerate(opts) if bucket.get(str(opt["outcome_name"])) == 0.38
            ]
            winner_slot = existing_winners[0] if existing_winners else (leader_idx % 4)
        leader_idx += 1

        secondary_probs = [0.24, 0.18, 0.12]
        sec_pos = 0
        for i, opt in enumerate(opts):
            oname = str(opt["outcome_name"])
            if i == winner_slot:
                bucket.setdefault(oname, 0.38)
            else:
                if (mid, oname) in four_keys and bucket.get(oname) is None:
                    bucket[oname] = 0.31
                else:
                    bucket.setdefault(oname, secondary_probs[sec_pos % len(secondary_probs)])
                sec_pos += 1

    # Pass 2: versus pairs (must keep >=8pp gap between the two named outcomes).
    versus_idx = 0
    for _, _, _, tmpl in _iter_templates():
        if tmpl["kind"] != "versus":
            continue
        opts = tmpl["options"]
        m0, n0 = int(opts[0]["market_id"]), str(opts[0]["outcome_name"])
        m1, n1 = int(opts[1]["market_id"]), str(opts[1]["outcome_name"])
        b0 = probs_by_market.setdefault(m0, {})
        b1 = probs_by_market.setdefault(m1, {})
        p0, p1 = b0.get(n0), b1.get(n1)
        if p0 is None and p1 is None:
            p0, p1 = (0.72, 0.24) if versus_idx % 2 == 0 else (0.24, 0.72)
        elif p0 is not None and p1 is None:
            p1 = 0.74 if p0 < 0.50 else 0.24
        elif p1 is not None and p0 is None:
            p0 = 0.74 if p1 < 0.50 else 0.24
        elif abs(p0 - p1) < 0.10:
            if (m1, n1) not in four_keys:
                p1 = 0.74 if p0 < 0.50 else 0.24
            else:
                p0 = 0.74 if p1 < 0.50 else 0.24
        b0[n0] = p0
        b1[n1] = p1
        versus_idx += 1

    # Pass 3: remaining side, four, and chance cards (ensure each Easy step keeps
    # at least one side <50 and one >50 even when an earlier card set one side).
    side_idx = 0
    chance_idx = 0
    for day_key in sorted(sched["days"].keys()):
        day_obj = sched["days"][day_key]
        for grp in ("step_cards", "spares"):
            for step in ("easy", "medium", "hard"):
                cards = list((day_obj.get(grp) or {}).get(step) or ())
                seen_low = False
                seen_high = False
                if grp == "step_cards" and step == "easy":
                    for tmpl in cards:
                        if tmpl["kind"] != "side":
                            continue
                        src = tmpl["source"]
                        existing = probs_by_market.get(int(src["market_id"]), {}).get(
                            str(src["outcome_name"])
                        )
                        if existing is not None:
                            if existing < 0.50:
                                seen_low = True
                            elif existing > 0.50:
                                seen_high = True
                for tmpl in cards:
                    kind = tmpl["kind"]
                    if kind == "side":
                        src = tmpl["source"]
                        mid, oname = int(src["market_id"]), str(src["outcome_name"])
                        bucket = probs_by_market.setdefault(mid, {})
                        if oname not in bucket:
                            if grp == "step_cards" and step == "easy":
                                if seen_low and not seen_high:
                                    prob = 0.74
                                elif seen_high and not seen_low:
                                    prob = 0.28
                                else:
                                    prob = 0.28 if side_idx % 2 == 0 else 0.74
                                if prob < 0.50:
                                    seen_low = True
                                else:
                                    seen_high = True
                            else:
                                prob = 0.28 if side_idx % 2 == 0 else 0.74
                            bucket[oname] = prob
                            side_idx += 1
                    elif kind == "four":
                        src = tmpl["source"]
                        probs_by_market.setdefault(int(src["market_id"]), {}).setdefault(
                            str(src["outcome_name"]), 0.37
                        )
                    elif kind == "chance":
                        src = tmpl["source"]
                        bucket = probs_by_market.setdefault(int(src["market_id"]), {})
                        if str(src["outcome_name"]) not in bucket:
                            bucket[str(src["outcome_name"])] = (
                                0.34 if chance_idx % 2 == 0 else 0.71
                            )
                            chance_idx += 1

    return {
        mid: _detail_for(mid, list(outcomes_map.items()), stamp=stamp)
        for mid, outcomes_map in probs_by_market.items()
    }


def _pack_template_fps(
    pack: dict,
    fp_by_bank_id: dict[str, str],
    fp_by_sched_key: dict[tuple[date, str], str] | None = None,
    target_day: date | None = None,
) -> set[str]:
    fps: set[str] = set()
    for c in pack["cards"]:
        cid = c["id"]
        if fp_by_sched_key is not None and target_day is not None and (target_day, cid) in fp_by_sched_key:
            fps.add(fp_by_sched_key[(target_day, cid)])
        else:
            fps.add(fp_by_bank_id[cid])
    return fps


@pytest.fixture
async def auto_bank_env(monkeypatch):
    engine = create_engine("sqlite:///:memory:")
    GuessDailyEdition.__table__.create(engine)
    GuessGroupEntry.__table__.create(engine)
    SessionLocal = sessionmaker(bind=engine)
    db_session = SessionLocal()
    async_db = _SyncAsyncSession(db_session)

    sched_store = copy.deepcopy(load_daily_schedule(SCHEDULE_PATH))
    clock = {"now": datetime(2026, 12, 5, 16, 0, tzinfo=timezone.utc)}
    details_override: dict[str, dict[int, dict]] = {}

    orig_freeze = gd_mod.get_or_freeze_daily_edition

    async def _frozen_get(
        db,
        requested_day=None,
        *,
        now_utc=None,
        schedule=None,
        market_details=None,
    ):
        cur_now = now_utc or clock["now"]
        active_details = (
            market_details
            if market_details is not None
            else details_override.get(
                "custom",
                _build_full_bank_details(
                    sched_store,
                    stamp=(cur_now - timedelta(hours=1)).isoformat(),
                ),
            )
        )
        return await orig_freeze(
            db,
            requested_day,
            now_utc=cur_now,
            schedule=schedule or sched_store,
            market_details=active_details,
        )

    monkeypatch.setattr(guess_routes, "get_or_freeze_daily_edition", _frozen_get)
    monkeypatch.setattr(
        guess_routes,
        "today_pt",
        lambda now=None: today_pt(now or clock["now"]),
    )
    monkeypatch.setattr(guess_routes.time, "time", lambda: clock["now"].timestamp())
    monkeypatch.setattr(guess_routes, "_get_async_rl_redis", lambda: None)

    async def _override_rw():
        yield async_db

    app.dependency_overrides[get_db_rw] = _override_rw

    with patch("app.main.init_db", new_callable=AsyncMock):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            yield client, clock, sched_store, details_override

    app.dependency_overrides.clear()
    db_session.close()
    engine.dispose()


@pytest.mark.asyncio
async def test_dec5_to_dec18_fill_15_cards_identically_with_no_7_day_repeats(
    auto_bank_env,
):
    client, clock, sched, _ = auto_bank_env

    # Map content fingerprints for both scheduled days (to check Dec 5 against Nov 29..Dec 4)
    # and synthesized bank cards (`b_e_<fp>`, etc.).
    fp_by_bank_id: dict[str, str] = {}
    fp_by_sched_key: dict[tuple[date, str], str] = {}
    scheduled_fps_by_day: dict[date, set[str]] = {}
    for dk, dv in sched["days"].items():
        d_obj = date.fromisoformat(dk)
        fps = set()
        for st in ("easy", "medium", "hard"):
            for bucket in ("step_cards", "spares"):
                for tmpl in (dv.get(bucket) or {}).get(st) or ():
                    fp = _template_fingerprint(tmpl)
                    fp_by_bank_id[f"b_{st[0]}_{fp}"] = fp
                    if bucket == "step_cards":
                        fps.add(fp)
                        fp_by_sched_key[(d_obj, str(tmpl["id"]))] = fp
        scheduled_fps_by_day[d_obj] = fps

    day_fps: dict[date, set[str]] = dict(scheduled_fps_by_day)

    for offset in range(14):
        target_day = date(2026, 12, 5) + timedelta(days=offset)
        clock["now"] = datetime(
            target_day.year, target_day.month, target_day.day, 16, 0, tzinfo=timezone.utc
        )

        first = await client.get("/api/guess/today")
        second = await client.get("/api/guess/today")

        # Must NEVER fall back to unscheduled 503 when the bank can fill it.
        assert first.status_code == 200, f"{target_day} returned {first.status_code}: {first.text}"
        assert second.status_code == 200
        body1 = first.json()
        body2 = second.json()
        assert body1["pack"] == body2["pack"]
        cards = body1["pack"]["cards"]
        assert len(cards) == 15
        assert [c["kind"] for c in cards[:5]].count("side") >= 2
        assert len({c["id"] for c in cards}) == 15

        fps = _pack_template_fps(
            body1["pack"],
            fp_by_bank_id,
            fp_by_sched_key=fp_by_sched_key,
            target_day=target_day,
        )
        for back in range(1, 7):
            prev = day_fps.get(target_day - timedelta(days=back), set())
            assert not (fps & prev), (
                f"Card repeated within 7-day window between {target_day} and "
                f"{target_day - timedelta(days=back)}: {fps & prev}"
            )
        day_fps[target_day] = fps


@pytest.mark.asyncio
async def test_closed_primary_market_is_replaced_from_bank(auto_bank_env):
    client, clock, sched, details_override = auto_bank_env
    target_day = date(2026, 12, 5)
    clock["now"] = datetime(2026, 12, 5, 16, 0, tzinfo=timezone.utc)

    synth = gd_mod.synthesize_daily_schedule_day(target_day, sched)
    assert synth is not None
    primary_easy = synth["step_cards"]["easy"][0]
    closed_market_id = int(
        primary_easy["source"]["market_id"]
        if "source" in primary_easy
        else primary_easy["options"][0]["market_id"]
    )

    details = _build_full_bank_details(
        sched, stamp=(clock["now"] - timedelta(hours=1)).isoformat()
    )
    details[closed_market_id]["status"] = "closed"
    details_override["custom"] = details

    res = await client.get("/api/guess/today")
    assert res.status_code == 200
    pack = res.json()["pack"]
    assert len(pack["cards"]) == 15
    assert all(c["id"] != primary_easy["id"] for c in pack["cards"])
    dec5_ids = {c["id"] for c in pack["cards"]}

    # Replacement spare chosen on Dec 5 must not repeat across Dec 6..Dec 11 either.
    for offset in range(1, 7):
        next_day = target_day + timedelta(days=offset)
        clock["now"] = datetime(
            next_day.year, next_day.month, next_day.day, 16, 0, tzinfo=timezone.utc
        )
        fresh = _build_full_bank_details(
            sched, stamp=(clock["now"] - timedelta(hours=1)).isoformat()
        )
        fresh[closed_market_id]["status"] = "closed"
        details_override["custom"] = fresh
        next_res = await client.get("/api/guess/today")
        assert next_res.status_code == 200
        next_ids = {c["id"] for c in next_res.json()["pack"]["cards"]}
        assert len(next_ids) == 15
        assert not (dec5_ids & next_ids), f"Repeated Dec 5 spare on {next_day}"


@pytest.mark.asyncio
async def test_unscheduled_day_uses_auto_bank_instead_of_built_in_fallback(auto_bank_env):
    client, clock, _sched, _ = auto_bank_env
    clock["now"] = datetime(2026, 12, 6, 17, 0, tzinfo=timezone.utc)
    res = await client.get("/api/guess/today")
    assert res.status_code == 200
    body = res.json()
    assert body["day"] == "2026-12-06"
    assert len(body["pack"]["cards"]) == 15


@pytest.mark.asyncio
async def test_insufficient_live_cards_falls_back_as_unscheduled_and_logs_loudly(
    auto_bank_env, caplog
):
    client, clock, sched, details_override = auto_bank_env
    first_unscheduled = max(date.fromisoformat(dk) for dk in sched["days"]) + timedelta(
        days=1
    )
    clock["now"] = datetime(
        first_unscheduled.year,
        first_unscheduled.month,
        first_unscheduled.day,
        16,
        0,
        tzinfo=timezone.utc,
    )

    # Leave only 10 open markets so the Hard step cannot fill 5 playable cards.
    details = _build_full_bank_details(
        sched, stamp=(clock["now"] - timedelta(hours=1)).isoformat()
    )
    hard_ids: set[int] = set()
    for dv in sched["days"].values():
        for bucket in ("step_cards", "spares"):
            for tmpl in (dv.get(bucket) or {}).get("hard") or ():
                hard_ids.add(int(tmpl["source"]["market_id"]))
    kept = sorted(hard_ids)[:2]
    for mid in hard_ids:
        if mid not in kept:
            details[mid]["status"] = "closed"
    details_override["custom"] = details

    with caplog.at_level(logging.WARNING, logger="app.utils.guess_daily"):
        res = await client.get("/api/guess/today")

    assert res.status_code == 503
    body = res.json()
    assert body["reason"] == "unscheduled"
    assert body["detail"] == "No new cards today. Here is the latest set."

    warnings = [r.getMessage() for r in caplog.records if r.levelno >= logging.WARNING]
    assert warnings, "Expected warning log explaining insufficient bank resolution"
    msg = "\n".join(warnings)
    assert "resolved=" in msg
    assert "market_not_playable:" in msg


def test_synthesize_day_before_scheduled_day_excludes_coming_day_cards_call183():
    """Call 183: auto-bank synthesis only draws from scheduled days strictly before day_pt."""
    import copy

    sched = gd_mod.load_daily_schedule()
    coming_days = tuple(
        dk for dk in sorted(sched["days"]) if date.fromisoformat(dk) > date(2026, 12, 6)
    )
    prior_fps = {
        _template_fingerprint(tmpl)
        for dk, dv in sched["days"].items()
        if date.fromisoformat(dk) < date(2026, 12, 6)
        for st in ("easy", "medium", "hard")
        for bucket in ("step_cards", "spares")
        for tmpl in (dv.get(bucket) or {}).get(st) or ()
    }
    coming_only_fps = {
        _template_fingerprint(tmpl)
        for dk in coming_days
        for st in ("easy", "medium", "hard")
        for bucket in ("step_cards", "spares")
        for tmpl in (sched["days"][dk].get(bucket) or {}).get(st) or ()
    } - prior_fps
    assert coming_only_fps, "Expected scheduled days after Dec 6 to add fresh cards"

    synth_dec6 = gd_mod.synthesize_daily_schedule_day(date(2026, 12, 6), sched)
    assert synth_dec6 is not None
    dec6_fps = {
        _template_fingerprint(tmpl)
        for st in ("easy", "medium", "hard")
        for bucket in ("step_cards", "spares")
        for tmpl in (synth_dec6.get(bucket) or {}).get(st) or ()
    }
    assert not (dec6_fps & coming_only_fps)

    # Sentinel card scheduled one day after the first unscheduled day must not enter synthesis on it.
    last_day = max(date.fromisoformat(dk) for dk in sched["days"])
    first_unscheduled = last_day + timedelta(days=1)
    sentinel_day = last_day + timedelta(days=2)
    after_sentinel = last_day + timedelta(days=3)

    custom = copy.deepcopy(sched)
    sentinel = copy.deepcopy(sched["days"][last_day.isoformat()])
    sentinel_card = sentinel["step_cards"]["hard"][0]
    sentinel_card["prompt"] = "Sentinel future card scheduled only after first unscheduled day"
    sentinel_card["context"] = "Unique future card context for Call 183."
    sentinel_fp = _template_fingerprint(sentinel_card)
    custom["days"][sentinel_day.isoformat()] = sentinel

    synth_unscheduled = gd_mod.synthesize_daily_schedule_day(first_unscheduled, custom)
    assert synth_unscheduled is not None
    unscheduled_fps = {
        _template_fingerprint(tmpl)
        for st in ("easy", "medium", "hard")
        for bucket in ("step_cards", "spares")
        for tmpl in (synth_unscheduled.get(bucket) or {}).get(st) or ()
    }
    assert sentinel_fp not in unscheduled_fps
    bank_after, _ = gd_mod._extract_schedule_bank(custom, before_day=after_sentinel)
    assert any(fp == sentinel_fp for fp, _ in bank_after["hard"])


@pytest.mark.asyncio
async def test_scheduled_day_losing_third_topic_card_without_spare_serves_bank_standin_call301(
    auto_bank_env, caplog
):
    """Call 301: scheduled day losing a third-topic card with no spare serves bank stand-in."""
    client, clock, sched, details_override = auto_bank_env
    last_day = next(
        date.fromisoformat(dk)
        for dk in sorted(sched["days"])
        if gd_mod.synthesize_daily_schedule_day(date.fromisoformat(dk), sched) is not None
    )
    clock["now"] = datetime(
        last_day.year, last_day.month, last_day.day, 17, 0, tzinfo=timezone.utc
    )

    day_entry = sched["days"][last_day.isoformat()]
    third_topic = day_entry["topics"][2]
    day_entry["spares"] = {"easy": [], "medium": [], "hard": []}

    details = _build_full_bank_details(
        sched, stamp=(clock["now"] - timedelta(hours=1)).isoformat()
    )
    closed_mid = 999_888_301
    details[closed_mid] = {
        "id": closed_mid,
        "status": "closed",
        "outcomes": [],
    }
    replaced = False
    for step in ("easy", "medium", "hard"):
        for card in day_entry["step_cards"][step]:
            if card.get("topic") == third_topic and isinstance(card.get("source"), dict):
                card["source"]["market_id"] = closed_mid
                replaced = True
                break
        if replaced:
            break
    assert replaced, f"Expected a single-source card for third topic {third_topic!r}"
    details_override["custom"] = details

    with caplog.at_level(logging.ERROR, logger="app.utils.guess_daily"):
        res = await client.get("/api/guess/today")

    assert res.status_code == 200
    body = res.json()
    assert body["day"] == last_day.isoformat()
    assert len(body["pack"]["cards"]) == 15

    error_logs = [
        r.getMessage() for r in caplog.records if r.levelno >= logging.ERROR
    ]
    assert error_logs, "Expected error log when scheduled day freeze falls back to bank"
    assert any(last_day.isoformat() in msg and "failed freeze" in msg for msg in error_logs)

    async for db in app.dependency_overrides[get_db_rw]():
        edition = (
            await db.execute(
                select(GuessDailyEdition).where(GuessDailyEdition.day_pt == last_day)
            )
        ).scalar_one()
        meta = [
            item
            for item in (edition.source_snapshot or [])
            if isinstance(item, dict) and item.get("_writer_meta")
        ]
        assert meta and meta[-1].get("fallback_used") is True
        assert str(meta[-1].get("fallback_reason") or "").startswith(
            "scheduled_freeze_failed:"
        )
        break


@pytest.mark.asyncio
async def test_contiguous_scheduled_day_freeze_failure_uses_stock_fallback(
    auto_bank_env, caplog
):
    """Contiguous scheduled day whose step loses playability still serves Call 116 stock fallback."""
    client, clock, sched, details_override = auto_bank_env
    all_days = sorted(date.fromisoformat(dk) for dk in sched["days"])
    day_set = set(all_days)
    target_day = next(
        d
        for d in reversed(all_days)
        if (d - timedelta(days=1)) in day_set
        and any(len(v) >= 5 for v in gd_mod._extract_schedule_bank(sched, before_day=d)[0].values())
    )
    assert gd_mod.synthesize_daily_schedule_day(target_day, sched) is None
    clock["now"] = datetime(
        target_day.year, target_day.month, target_day.day, 17, 0, tzinfo=timezone.utc
    )

    day_entry = sched["days"][target_day.isoformat()]
    day_entry["spares"] = {"easy": [], "medium": [], "hard": []}

    details = _build_full_bank_details(
        sched, stamp=(clock["now"] - timedelta(hours=1)).isoformat()
    )
    stale_mid = 999_888_404
    details[stale_mid] = {"id": stale_mid, "status": "closed", "outcomes": []}
    for card in day_entry["step_cards"]["medium"]:
        if isinstance(card.get("source"), dict):
            card["source"]["market_id"] = stale_mid
        elif "market_id" in card:
            card["market_id"] = stale_mid
        elif isinstance(card.get("options"), list):
            for opt in card["options"]:
                opt["market_id"] = stale_mid
    details_override["custom"] = details

    with caplog.at_level(logging.ERROR, logger="app.utils.guess_daily"):
        res = await client.get("/api/guess/today")

    assert res.status_code == 200
    body = res.json()
    assert body["day"] == target_day.isoformat()
    assert len(body["pack"]["cards"]) == 15
    assert all(str(c["id"]).startswith("b_") for c in body["pack"]["cards"])

    error_logs = [r.getMessage() for r in caplog.records if r.levelno >= logging.ERROR]
    assert any(
        target_day.isoformat() in msg and "serving Call 116 stock fallback" in msg
        for msg in error_logs
    )

    async for db in app.dependency_overrides[get_db_rw]():
        edition = (
            await db.execute(
                select(GuessDailyEdition).where(GuessDailyEdition.day_pt == target_day)
            )
        ).scalar_one()
        meta = [
            item
            for item in (edition.source_snapshot or [])
            if isinstance(item, dict) and item.get("_writer_meta")
        ]
        assert meta and meta[-1].get("fallback_used") is True
        assert str(meta[-1].get("fallback_reason") or "").startswith(
            "scheduled_freeze_failed:"
        )
        break


@pytest.mark.asyncio
async def test_scheduled_day_freeze_failure_tries_written_draft_before_bank_15579(
    auto_bank_env, caplog
):
    """#15579: scheduled day that cannot freeze serves evening written draft before stock bank."""
    import copy

    client, clock, sched, details_override = auto_bank_env
    target_day = next(
        date.fromisoformat(dk)
        for dk in sorted(sched["days"])
        if gd_mod.synthesize_daily_schedule_day(date.fromisoformat(dk), sched) is not None
    )
    clock["now"] = datetime(
        target_day.year, target_day.month, target_day.day, 17, 0, tzinfo=timezone.utc
    )

    draft_entry = copy.deepcopy(sched["days"][target_day.isoformat()])
    draft_entry["step_cards"]["easy"][0]["prompt"] = (
        "Evening written draft sentinel card for #15579"
    )

    # Break the scheduled day's third topic with no spares so it fails build_daily_pack.
    day_entry = sched["days"][target_day.isoformat()]
    third_topic = day_entry["topics"][2]
    day_entry["spares"] = {"easy": [], "medium": [], "hard": []}

    details = _build_full_bank_details(
        sched, stamp=(clock["now"] - timedelta(hours=1)).isoformat()
    )
    closed_mid = 999_888_579
    details[closed_mid] = {"id": closed_mid, "status": "closed", "outcomes": []}
    for step in ("easy", "medium", "hard"):
        replaced = False
        for card in day_entry["step_cards"][step]:
            if card.get("topic") == third_topic and isinstance(card.get("source"), dict):
                card["source"]["market_id"] = closed_mid
                replaced = True
                break
        if replaced:
            break
    details_override["custom"] = details

    async for db in app.dependency_overrides[get_db_rw]():
        db.add(
            GuessDailyEdition(
                day_pt=target_day,
                edition_code="drft",
                frozen_at=clock["now"] - timedelta(hours=1),
                pack_json={
                    "status": "draft",
                    "draft_day_entry": draft_entry,
                    "writer_metrics": {"cards_written": 15},
                },
                source_snapshot=[{"_writer_meta": True, "status": "draft"}],
            )
        )
        await db.commit()
        break

    with caplog.at_level(logging.ERROR, logger="app.utils.guess_daily"):
        res = await client.get("/api/guess/today")

    assert res.status_code == 200
    body = res.json()
    assert body["day"] == target_day.isoformat()
    assert body["pack"]["cards"][0]["prompt"] == "Evening written draft sentinel card for #15579"

    async for db in app.dependency_overrides[get_db_rw]():
        edition = (
            await db.execute(
                select(GuessDailyEdition).where(GuessDailyEdition.day_pt == target_day)
            )
        ).scalar_one()
        meta = [
            item
            for item in (edition.source_snapshot or [])
            if isinstance(item, dict) and item.get("_writer_meta")
        ]
        assert meta
        assert meta[-1].get("draft_used") is True
        assert meta[-1].get("fallback_used") is True
        assert str(meta[-1].get("fallback_reason") or "").startswith(
            "scheduled_freeze_failed:"
        )
        break


@pytest.mark.asyncio
async def test_scheduled_day_short_by_one_or_two_keeps_remaining_written_cards_and_fills_from_bank(
    auto_bank_env, monkeypatch
):
    """#15843 Fault 4: short scheduled steps fill only the missing slots from the Call 116 bank."""
    import copy

    client, clock, sched, details_override = auto_bank_env
    target_day = next(
        d
        for d in sorted(date.fromisoformat(dk) for dk in sched["days"])
        if any(len(v) >= 5 for v in gd_mod._extract_schedule_bank(sched, before_day=d)[0].values())
    )
    day_key = target_day.isoformat()
    orig_day_entry = copy.deepcopy(sched["days"][day_key])
    clock["now"] = datetime(
        target_day.year, target_day.month, target_day.day, 17, 0, tzinfo=timezone.utc
    )

    try:
        day_entry = sched["days"][day_key]
        day_entry["spares"] = {"easy": [], "medium": [], "hard": []}

        # Both historical leaders in this small bank repeat a subject in a
        # healthy slot. Supply a distinct prior leader for the two-slot repair.
        prior = sched["days"][min(sched["days"])]
        spare = {
            "id": "kite-race",
            "kind": "leader",
            "market_id": 999_888_402,
            "topic": day_entry["step_cards"]["medium"][1]["topic"],
            "prompt": "Which kite is most likely to win the race?",
            "short": "Kite race",
            "context": "The first kite across the line wins.",
            "emoji": "🪁",
            "options": [
                {"label": name, "outcome_name": name, "short": name, "emoji": "🪁"}
                for name in ("Darter", "Skylark", "Zephyr", "Swoop")
            ],
        }
        spares = prior.get("spares") or {}
        monkeypatch.setitem(prior, "spares", {**spares, "medium": [*spares.get("medium", []), spare]})

        details = _build_full_bank_details(
            sched, stamp=(clock["now"] - timedelta(hours=1)).isoformat()
        )
        dead_mid = 999_888_401
        details[dead_mid] = {"id": dead_mid, "status": "closed", "outcomes": []}

        # Break m2 and m4 (indices 1 and 3), keeping all other 13 written cards playable.
        def _set_card_market(obj, mid):
            if isinstance(obj, dict):
                if "market_id" in obj:
                    obj["market_id"] = mid
                for v in obj.values():
                    _set_card_market(v, mid)
            elif isinstance(obj, list):
                for v in obj:
                    _set_card_market(v, mid)

        kept_prompts_by_slot: dict[int, str] = {}
        for step_idx, step_key in enumerate(("easy", "medium", "hard")):
            for card_idx, card in enumerate(day_entry["step_cards"][step_key]):
                global_idx = step_idx * 5 + card_idx
                if step_key == "medium" and card_idx in (1, 3):
                    _set_card_market(card, dead_mid)
                else:
                    kept_prompts_by_slot[global_idx] = str(card["prompt"])

        details_override["custom"] = details
        res = await client.get("/api/guess/today")
        assert res.status_code == 200
        cards = res.json()["pack"]["cards"]
        assert len(cards) == 15

        # The 13 healthy written slots stay intact; only the 2 dead medium slots draw `b_m_*`.
        for idx, expected_prompt in kept_prompts_by_slot.items():
            assert cards[idx]["prompt"] == expected_prompt
            assert not str(cards[idx]["id"]).startswith("b_")
        assert str(cards[6]["id"]).startswith("b_m_")
        assert str(cards[8]["id"]).startswith("b_m_")

        async for db in app.dependency_overrides[get_db_rw]():
            edition = (
                await db.execute(
                    select(GuessDailyEdition).where(GuessDailyEdition.day_pt == target_day)
                )
            ).scalar_one()
            meta = [
                item
                for item in (edition.source_snapshot or [])
                if isinstance(item, dict) and item.get("_writer_meta")
            ]
            assert meta and meta[-1].get("fallback_used") is True
            assert str(meta[-1].get("fallback_reason") or "").startswith(
                "scheduled_freeze_failed:short_slot_bank_fill:"
            )

            # Exercise `market_details=None` incremental bank loading cleanly on the same day.
            from sqlalchemy import delete as sa_delete

            await db.execute(
                sa_delete(GuessDailyEdition).where(GuessDailyEdition.day_pt == target_day)
            )
            await db.commit()
            loaded_batches: list[list[int]] = []

            async def _fake_load_site_market_details(_db, mids):
                loaded_batches.append(list(mids))
                return {int(mid): details[int(mid)] for mid in mids if int(mid) in details}

            monkeypatch.setattr(gd_mod, "load_site_market_details", _fake_load_site_market_details)
            fresh_edition = await gd_mod.get_or_freeze_daily_edition(
                db,
                requested_day=target_day,
                now_utc=clock["now"],
                schedule=sched,
                market_details=None,
            )
            assert len(loaded_batches) == 2
            assert str(fresh_edition.pack_json["cards"][6]["id"]).startswith("b_m_")
            assert str(fresh_edition.pack_json["cards"][8]["id"]).startswith("b_m_")
            break
    finally:
        sched["days"][day_key] = orig_day_entry


async def test_unscheduled_insufficient_bank_log_has_no_hardcoded_zero_of_fifteen(
    auto_bank_env, monkeypatch, caplog
):
    """#15843 Fault 1 follow-up: unscheduled bank failure must not log fabricated 'resolved=0/15'."""
    client, clock, sched, _details_override = auto_bank_env
    last_day = max(date.fromisoformat(k) for k in sched["days"])
    unsched_day = last_day + timedelta(days=1)
    clock["now"] = datetime(
        unsched_day.year, unsched_day.month, unsched_day.day, 17, 0, tzinfo=timezone.utc
    )
    monkeypatch.setattr(gd_mod, "synthesize_daily_schedule_day", lambda *_a, **_k: None)

    with caplog.at_level(logging.WARNING, logger="app.utils.guess_daily"):
        res = await client.get("/api/guess/today")

    assert res.status_code == 503
    warnings = [r.getMessage() for r in caplog.records if r.levelno >= logging.WARNING]
    assert any(
        unsched_day.isoformat() in msg and "stock bank could not form 5 cards per step" in msg
        for msg in warnings
    )
    assert all("resolved=0/15" not in msg for msg in warnings)
