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
import logging
from datetime import date, datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import create_engine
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
    """Populate playable market details for every card in the checked-in bank."""
    outcomes_by_market: dict[int, list[tuple[str, float]]] = {}
    side_idx = 0
    versus_idx = 0
    leader_idx = 0
    chance_idx = 0

    for day_key in sorted(sched["days"].keys()):
        day_obj = sched["days"][day_key]
        for grp in ("step_cards", "spares"):
            for step in ("easy", "medium", "hard"):
                for tmpl in (day_obj.get(grp) or {}).get(step) or ():
                    kind = tmpl["kind"]
                    if kind == "side":
                        src = tmpl["source"]
                        prob = 0.28 if side_idx % 2 == 0 else 0.74
                        side_idx += 1
                        outcomes_by_market.setdefault(int(src["market_id"]), []).append(
                            (str(src["outcome_name"]), prob)
                        )
                    elif kind == "versus":
                        opts = tmpl["options"]
                        first_p, second_p = (
                            (0.72, 0.24) if versus_idx % 2 == 0 else (0.24, 0.72)
                        )
                        versus_idx += 1
                        outcomes_by_market.setdefault(int(opts[0]["market_id"]), []).append(
                            (str(opts[0]["outcome_name"]), first_p)
                        )
                        outcomes_by_market.setdefault(int(opts[1]["market_id"]), []).append(
                            (str(opts[1]["outcome_name"]), second_p)
                        )
                    elif kind == "four":
                        src = tmpl["source"]
                        outcomes_by_market.setdefault(int(src["market_id"]), []).append(
                            (str(src["outcome_name"]), 0.37)
                        )
                    elif kind == "leader":
                        mid = int(tmpl["market_id"])
                        base_probs = [0.24, 0.18, 0.14, 0.12]
                        winner_slot = leader_idx % 4
                        leader_idx += 1
                        probs = list(base_probs)
                        probs[winner_slot] = 0.44
                        bucket = outcomes_by_market.setdefault(mid, [])
                        existing_names = {n for n, _ in bucket}
                        for opt, prob in zip(tmpl["options"], probs):
                            oname = str(opt["outcome_name"])
                            if oname not in existing_names:
                                bucket.append((oname, prob))
                                existing_names.add(oname)
                    elif kind == "chance":
                        src = tmpl["source"]
                        prob = 0.34 if chance_idx % 2 == 0 else 0.71
                        chance_idx += 1
                        outcomes_by_market.setdefault(int(src["market_id"]), []).append(
                            (str(src["outcome_name"]), prob)
                        )

    return {
        mid: _detail_for(mid, outs, stamp=stamp)
        for mid, outs in outcomes_by_market.items()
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

    sched_store = load_daily_schedule(SCHEDULE_PATH)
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
