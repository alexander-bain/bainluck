"""Tests for #14482 (Ruling 574: A) Part 1 — nightly writer, zero-repeat, guards, Call 116 fallback."""

from __future__ import annotations

import contextlib
import json
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.main import app
from app.models.models import GuessDailyEdition, GuessGroupEntry
from app.routes import guess as guess_routes
from app.services import llm_request
from app.services.database import get_db_rw
from app.services.llm_models import STRONGEST_MODEL, default_model_for_task
from app.services.llm_request import MemoryBudgetLedger, set_ledger
from app.tasks import guess_daily as guess_tasks
from app.utils import guess_daily as gd_mod
from app.utils.guess_daily_writer import (
    MAX_WRITER_CALLS_PER_NIGHT,
    _extract_json_cards,
    card_claim_fingerprint,
    collect_all_played_fingerprints,
    validate_written_card,
    write_guess_daily_day,
)
from app.utils.task_verdict import COMPLETE, FAILED, verdict_for


class _SyncAsyncSession:
    def __init__(self, session):
        self._session = session

    def add(self, instance):
        self._session.add(instance)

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
    name: str | None = None,
    resolution_date: str | None = None,
) -> dict:
    detail = {
        "id": market_id,
        "name": name or f"Test Market {market_id}",
        "status": status,
        "representation": "verified_title",
        "outcomes": [
            {
                "id": market_id * 100 + idx,
                "name": oname,
                "probability": prob,
                "rendered_percent": round(prob * 100),
                "last_updated": stamp,
            }
            for idx, (oname, prob) in enumerate(outcomes, start=1)
        ],
    }
    if resolution_date is not None:
        detail["resolution_date"] = resolution_date
    return detail


def _sample_written_cards(base_mid: int = 900000) -> list[dict]:
    """Return 15 valid cards (5 easy, 5 medium, 5 hard) balanced across the 3 topics."""
    cards: list[dict] = []
    # Easy: side (>50, <50, >50) + versus + versus
    cards.append(
        {
            "kind": "side",
            "topic": "Sports",
            "emoji": "🏀",
            "extras": ["🏆", "🔥"],
            "prompt": "Boston finishes top two in the East this season",
            "short": "Boston top two in the East",
            "context": "Two wins currently separate the top three teams in the East.",
            "source": {"market_id": base_mid + 1, "outcome_name": "Yes"},
        }
    )
    cards.append(
        {
            "kind": "versus",
            "topic": "Stars",
            "emoji": "🎬",
            "prompt": "Which is more likely?",
            "short": "Dune sweeps sound categories, or Severance wins drama",
            "context": "Both ceremonies open voting next month.",
            "options": [
                {
                    "market_id": base_mid + 2,
                    "outcome_name": "Yes",
                    "label": "Dune takes best sound at the Oscars",
                    "short": "Dune wins sound",
                    "emoji": "🏜️",
                },
                {
                    "market_id": base_mid + 3,
                    "outcome_name": "Yes",
                    "label": "Severance wins best drama series",
                    "short": "Severance wins drama",
                    "emoji": "📺",
                },
            ],
        }
    )
    cards.append(
        {
            "kind": "side",
            "topic": "Odd stuff",
            "emoji": "🚀",
            "extras": ["🌕", "🛰️"],
            "prompt": "Starship completes an orbital refuel test by May",
            "short": "Starship orbital refuel by May",
            "context": "Flight schedules list the transfer test for spring.",
            "source": {"market_id": base_mid + 4, "outcome_name": "Yes"},
        }
    )
    cards.append(
        {
            "kind": "versus",
            "topic": "Sports",
            "emoji": "🏒",
            "prompt": "Which is more likely?",
            "short": "Edmonton makes the West finals, or Florida defends the East",
            "context": "Both clubs sit near the top of their divisions.",
            "options": [
                {
                    "market_id": base_mid + 5,
                    "outcome_name": "Yes",
                    "label": "Edmonton reaches the Western Conference Final",
                    "short": "Edmonton in West final",
                    "emoji": "🍁",
                },
                {
                    "market_id": base_mid + 6,
                    "outcome_name": "Yes",
                    "label": "Florida wins the Eastern Conference again",
                    "short": "Florida wins East",
                    "emoji": "🐆",
                },
            ],
        }
    )
    cards.append(
        {
            "kind": "side",
            "topic": "Stars",
            "emoji": "🎤",
            "extras": ["🎶", "💿"],
            "prompt": "Taylor Swift announces a fall stadium residency",
            "short": "Taylor fall stadium shows",
            "context": "Rumored tour stops surfaced ahead of the summer festivals.",
            "source": {"market_id": base_mid + 7, "outcome_name": "Yes"},
        }
    )

    # Medium: 3 four + 2 leader (topics alternating so >=3 per topic overall)
    for idx, (topic, subj) in enumerate(
        [
            ("Odd stuff", "Nuclear fusion startup signs a utility deal by July"),
            ("Sports", "Denver finishes with at least twelve regular wins"),
            ("Stars", "Wicked finishes top two at the weekend box office"),
        ],
        start=1,
    ):
        cards.append(
            {
                "kind": "four",
                "topic": topic,
                "emoji": "🎯",
                "extras": ["📊", "⚡"],
                "prompt": subj,
                "short": subj[:45],
                "context": "Markets weigh the next milestone before mid-year.",
                "source": {"market_id": base_mid + 10 + idx, "outcome_name": "Yes"},
            }
        )

    cards.append(
        {
            "kind": "leader",
            "topic": "Odd stuff",
            "emoji": "🏛️",
            "prompt": "Which maker leads and has the best chance in next quarter's battery cost race?",
            "short": "Battery cost race leader",
            "context": "Cell makers post annual cost-per-kWh benchmarks in Q2.",
            "options": [
                {"outcome_name": "AlphaCell", "label": "AlphaCell", "short": "AlphaCell", "emoji": "🔋"},
                {"outcome_name": "BetaVolt", "label": "BetaVolt", "short": "BetaVolt", "emoji": "⚡"},
                {"outcome_name": "GammaGrid", "label": "GammaGrid", "short": "GammaGrid", "emoji": "🔌"},
                {"outcome_name": "DeltaIon", "label": "DeltaIon", "short": "DeltaIon", "emoji": "🧪"},
            ],
            "market_id": base_mid + 20,
        }
    )
    cards.append(
        {
            "kind": "leader",
            "topic": "Stars",
            "emoji": "🏆",
            "prompt": "Which of these films is most likely to win best picture?",
            "short": "Best picture frontrunner",
            "context": "Critics groups announce early festival picks this month.",
            "options": [
                {"outcome_name": "FilmOne", "label": "FilmOne", "short": "FilmOne", "emoji": "🎞️"},
                {"outcome_name": "FilmTwo", "label": "FilmTwo", "short": "FilmTwo", "emoji": "🎬"},
                {"outcome_name": "FilmThree", "label": "FilmThree", "short": "FilmThree", "emoji": "📽️"},
                {"outcome_name": "FilmFour", "label": "FilmFour", "short": "FilmFour", "emoji": "🌟"},
            ],
            "market_id": base_mid + 21,
        }
    )

    # Hard: 5 chance cards with subject-specific roasts never ending on "world says"
    hard_specs = [
        ("Sports", "Portland finishes above Seattle in the division standings", "Portland"),
        ("Stars", "The Bear wins another best comedy acting trophy", "Bear"),
        ("Odd stuff", "Robotaxi permits clear Austin city council vote by August", "Robotaxi"),
        ("Sports", "Kansas claims a top-four tournament seed on Selection Sunday", "Kansas"),
        ("Odd stuff", "High-speed rail clears Nevada environmental review in spring", "Nevada"),
    ]
    for idx, (topic, prompt, key_word) in enumerate(hard_specs, start=1):
        cards.append(
            {
                "kind": "chance",
                "topic": topic,
                "emoji": "🎲",
                "extras": ["📈", "⏱️"],
                "prompt": prompt,
                "short": prompt[:42],
                "context": "Current numbers lean strongly one way ahead of the deadline.",
                "source": {"market_id": base_mid + 30 + idx, "outcome_name": "Yes"},
                "roastHigh": f"{{n}} said {{g}}% on {key_word}. Way too confident on that ticker.",
                "roastLow": f"{{n}} said {{g}}% on {key_word}. Selling {key_word} short a bit early.",
            }
        )
    return cards


def _market_details_for_sample(now: datetime, base_mid: int = 900000) -> dict[int, dict]:
    stamp = (now - timedelta(hours=1)).isoformat()
    details: dict[int, dict] = {
        base_mid + 1: dict(
            _detail_for(
                base_mid + 1, [("Yes", 0.72), ("No", 0.28)], stamp=stamp, name="Will Boston finish top two in the East?"
            ),
            description="Two wins separate the top three teams in the East.",
        ),
        base_mid + 2: dict(
            _detail_for(
                base_mid + 2, [("Yes", 0.68), ("No", 0.32)], stamp=stamp, name="Will Dune sweep best sound?"
            ),
            description="Both ceremonies open voting next month.",
        ),
        base_mid + 3: _detail_for(
            base_mid + 3, [("Yes", 0.29), ("No", 0.71)], stamp=stamp, name="Will Severance win best drama series?"
        ),
        base_mid + 4: _detail_for(
            base_mid + 4,
            [("Yes", 0.28), ("No", 0.72)],
            stamp=stamp,
            name="Will Starship complete orbital refuel test by May?",
            resolution_date="2027-05-31T23:59:00+00:00",
        ),
        base_mid + 5: dict(
            _detail_for(
                base_mid + 5, [("Yes", 0.33), ("No", 0.67)], stamp=stamp, name="Will Edmonton reach West finals?"
            ),
            description="Clubs sit near the top of their divisions.",
        ),
        base_mid + 6: dict(
            _detail_for(
                base_mid + 6, [("Yes", 0.61), ("No", 0.39)], stamp=stamp, name="Will Florida win the East?"
            ),
            description="Clubs sit near the top of their divisions.",
        ),
        base_mid + 7: dict(
            _detail_for(
                base_mid + 7, [("Yes", 0.74), ("No", 0.26)], stamp=stamp, name="Will Taylor Swift announce stadium shows?"
            ),
            description="Tour stops come ahead of the summer festivals.",
        ),
        base_mid + 11: _detail_for(
            base_mid + 11,
            [("Yes", 0.36), ("No", 0.64)],
            stamp=stamp,
            name="Will nuclear fusion startup sign a utility deal by July?",
            resolution_date="2027-07-31T23:59:00+00:00",
        ),
        base_mid + 12: _detail_for(
            base_mid + 12, [("Yes", 0.63), ("No", 0.37)], stamp=stamp, name="Will Denver finish with twelve regular wins?"
        ),
        base_mid + 13: _detail_for(
            base_mid + 13, [("Yes", 0.44), ("No", 0.56)], stamp=stamp, name="Will Wicked finish top two at the weekend box office?"
        ),
        base_mid + 20: dict(
            _detail_for(
                base_mid + 20,
                [("AlphaCell", 0.44), ("BetaVolt", 0.24), ("GammaGrid", 0.16), ("DeltaIon", 0.10)],
                stamp=stamp,
                name="Battery cost race leader",
            ),
            description="Cell makers post annual cost-per-kWh benchmarks in Q2.",
        ),
        base_mid + 21: dict(
            _detail_for(
                base_mid + 21,
                [("FilmOne", 0.25), ("FilmTwo", 0.46), ("FilmThree", 0.15), ("FilmFour", 0.08)],
                stamp=stamp,
                name="Best picture frontrunner",
            ),
            description="Critics groups announce festival picks this month.",
        ),
    }
    hard_names = [
        ("Will Portland finish above Seattle?", None),
        ("Will The Bear win best comedy acting?", None),
        ("Will Austin robotaxi permits pass by August?", "2027-08-31T23:59:00+00:00"),
        ("Will Kansas claim a top-four seed?", None),
        ("Will Nevada high-speed rail clear review?", None),
    ]
    for idx, (mname, res_dt) in enumerate(hard_names, start=1):
        prob = 0.71 if idx % 2 else 0.34
        details[base_mid + 30 + idx] = _detail_for(
            base_mid + 30 + idx,
            [("Yes", prob), ("No", round(1.0 - prob, 2))],
            stamp=stamp,
            name=mname,
            resolution_date=res_dt,
        )
    return details


def _plan_from_cards(
    cards_payload: list[dict], candidates: list[dict] | tuple[dict, ...] = ()
) -> dict[str, list[dict]]:
    """Build a valid Stage-1 plan mapping scripted cards/candidates to their step slots."""
    plan: dict[str, list[dict]] = {"easy": [], "medium": [], "hard": []}
    cand_ids = {int(c["id"]) for c in candidates if c.get("id") is not None}
    used_mids: set[int] = set()
    for card in cards_payload:
        kind = str(card.get("kind") or "side")
        step = "easy" if kind in ("side", "versus") else ("medium" if kind in ("four", "leader") else "hard")
        if kind == "versus":
            mids = [
                int(o["market_id"])
                for o in (card.get("options") or ())
                if isinstance(o, dict) and o.get("market_id") is not None
            ]
            if mids and (not cand_ids or all(m in cand_ids for m in mids)) and not any(m in used_mids for m in mids):
                used_mids.update(mids)
                plan[step].append({"kind": kind, "market_ids": mids, "outcome_names": ["Yes", "Yes"], "reason": "test"})
        else:
            mid = None
            oname = "Yes"
            if isinstance(card.get("source"), dict) and card["source"].get("market_id") is not None:
                mid = int(card["source"]["market_id"])
                oname = str(card["source"].get("outcome_name") or "Yes")
            elif card.get("market_id") is not None:
                mid = int(card["market_id"])
            if mid is not None and (not cand_ids or mid in cand_ids) and mid not in used_mids:
                used_mids.add(mid)
                plan[step].append({"kind": kind, "market_id": mid, "outcome_name": oname, "reason": "test"})
    for cand in candidates:
        mid = cand.get("id")
        if mid is not None and int(mid) not in used_mids:
            if not plan["easy"]:
                used_mids.add(int(mid))
                plan["easy"].append({"kind": "side", "market_id": int(mid), "outcome_name": "Yes", "reason": "fallback"})
    return plan


def _fake_openai_client(cards_payload: list[dict], *, p_tok: int = 1200, c_tok: int = 1800):
    calls: list[dict] = []

    def _reply_text(kwargs: dict) -> str:
        user_msg = (kwargs.get("messages") or [{}])[-1].get("content") or "{}"
        try:
            payload = json.loads(user_msg)
        except Exception:
            payload = {}
        if isinstance(payload, dict) and payload.get("stage") == "choose":
            return json.dumps({"plan": _plan_from_cards(cards_payload, payload.get("candidates") or ())})
        return json.dumps({"cards": cards_payload})

    def _msg_create(**kwargs):
        calls.append(kwargs)
        return SimpleNamespace(
            content=[SimpleNamespace(text=_reply_text(kwargs))],
            usage=SimpleNamespace(input_tokens=p_tok, output_tokens=c_tok),
        )

    def _chat_create(**kwargs):
        calls.append(kwargs)
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=_reply_text(kwargs)))],
            usage=SimpleNamespace(prompt_tokens=p_tok, completion_tokens=c_tok),
        )

    client = SimpleNamespace(
        messages=SimpleNamespace(create=_msg_create),
        chat=SimpleNamespace(completions=SimpleNamespace(create=_chat_create)),
        calls=calls,
    )
    return client


@pytest.fixture(autouse=True)
def _memory_budget():
    set_ledger(MemoryBudgetLedger())
    yield
    set_ledger(None)


def test_validation_guards_hold_both_directions():
    now = datetime(2026, 12, 5, 3, 0, tzinfo=timezone.utc)
    details = _market_details_for_sample(now)
    cards = _sample_written_cards()
    side_card = cards[0]
    chance_card = cards[-1]

    # Good cards pass
    reasons: list[str] = []
    assert validate_written_card(
        side_card,
        expected_step="easy",
        market_details=details,
        reference_time=now,
        day_seed="2026-12-06",
        played_fps=set(),
        reasons_out=reasons,
    ), reasons
    assert validate_written_card(
        chance_card,
        expected_step="hard",
        market_details=details,
        reference_time=now,
        day_seed="2026-12-06",
        played_fps=set(),
        reasons_out=reasons,
    ), reasons

    # 1. Closed market refused
    closed_details = dict(details)
    closed_details[900001] = _detail_for(
        900001, [("Yes", 0.72), ("No", 0.28)], stamp=(now - timedelta(hours=1)).isoformat(), status="resolved"
    )
    r1: list[str] = []
    assert not validate_written_card(
        side_card, expected_step="easy", market_details=closed_details, reference_time=now, day_seed="2026-12-06", played_fps=set(), reasons_out=r1
    )
    assert r1

    # 2. Stale (>48h) market refused
    stale_details = dict(details)
    stale_details[900001] = _detail_for(
        900001, [("Yes", 0.72), ("No", 0.28)], stamp=(now - timedelta(hours=60)).isoformat(), status="open"
    )
    assert not validate_written_card(
        side_card, expected_step="easy", market_details=stale_details, reference_time=now, day_seed="2026-12-06", played_fps=set()
    )

    # 3. Banned reader-language terms refused
    jargon = dict(side_card, prompt="Kalshi implied probability on Boston finishing top two")
    r_lang: list[str] = []
    assert not validate_written_card(
        jargon, expected_step="easy", market_details=details, reference_time=now, day_seed="2026-12-06", played_fps=set(), reasons_out=r_lang
    )
    assert r_lang == ["banned_reader_language"]

    # 4. Roast ending on "what the world said" refused
    world_end = dict(chance_card, roastHigh="{n} said {g}% on Nevada against what the world said.")
    r_roast: list[str] = []
    assert not validate_written_card(
        world_end, expected_step="hard", market_details=details, reference_time=now, day_seed="2026-12-06", played_fps=set(), reasons_out=r_roast
    )
    assert r_roast == ["roast_ends_on_world_says"]

    # 5. Roast without keyword overlap now passes code door (specificity checked by second look); missing placeholder fails
    no_keyword_roast = dict(chance_card, roastLow="{n} said {g}%. Already engraved the trophy.")
    assert validate_written_card(
        no_keyword_roast, expected_step="hard", market_details=details, reference_time=now, day_seed="2026-12-06", played_fps=set(), reasons_out=[]
    )
    missing_ph_roast = dict(chance_card, roastLow="Way off the mark.")
    r_gen: list[str] = []
    assert not validate_written_card(
        missing_ph_roast, expected_step="hard", market_details=details, reference_time=now, day_seed="2026-12-06", played_fps=set(), reasons_out=r_gen
    )
    assert r_gen == ["roast_missing_placeholder"]


@pytest.mark.asyncio
async def test_zero_repeat_rejects_card_played_on_any_earlier_day():
    engine = create_engine("sqlite:///:memory:")
    GuessDailyEdition.__table__.create(engine)
    db_sess = sessionmaker(bind=engine)()
    async_db = _SyncAsyncSession(db_sess)
    try:
        # Record a frozen pack 25 days earlier (> 7-day old window) using market 900001 / Yes
        early_day = date(2026, 11, 10)
        db_sess.add(
            GuessDailyEdition(
                day_pt=early_day,
                edition_code="OLD025",
                frozen_at=datetime(2026, 11, 10, 16, 0, tzinfo=timezone.utc),
                pack_json={
                    "id": early_day.isoformat(),
                    "code": "OLD025",
                    "cards": [
                        {
                            "id": "old_e1",
                            "kind": "side",
                            "topic": "Sports",
                            "prompt": "Boston finishes top two in the East this season",
                            "short": "Boston top two in the East",
                        }
                    ],
                },
                source_snapshot=[{"card_id": "old_e1", "market_id": 900001, "outcome_name": "Yes"}],
            )
        )
        db_sess.commit()

        target_day = date(2026, 12, 5)
        played = await collect_all_played_fingerprints(async_db, target_day, schedule={"days": {}})
        now = datetime(2026, 12, 5, 3, 0, tzinfo=timezone.utc)
        details = _market_details_for_sample(now)
        cards = _sample_written_cards()

        # Re-phrased prompt on the exact same played (900001, Yes) is still refused
        repeated = dict(cards[0], prompt="Different wording: Celtics end in top two seeds")
        reasons: list[str] = []
        assert not validate_written_card(
            repeated,
            expected_step="easy",
            market_details=details,
            reference_time=now,
            day_seed="2026-12-05",
            played_fps=played,
            reasons_out=reasons,
        )
        assert reasons == ["already_played_card"]

        # Full writer run with only the 15 cards (1 repeated from 25 days earlier) fails to form 15
        client = _fake_openai_client(cards)
        entry, metrics = await write_guess_daily_day(
            target_day=target_day,
            candidates=[{"market_id": mid} for mid in details],
            market_details=details,
            played_fps=played,
            reference_time=now,
            client=client,
            second_look_enabled=False,
            today=date(2026, 12, 4),
        )
        assert entry is None
        assert metrics["rejections"].get("already_played_card", 0) >= 1
    finally:
        db_sess.close()
        engine.dispose()


@pytest.mark.asyncio
async def test_zero_repeat_rejects_future_scheduled_primary_spare_and_leader_781b():
    """Decision 781: B — writer for an unscheduled day must refuse claims on future scheduled days."""
    engine = create_engine("sqlite:///:memory:")
    GuessDailyEdition.__table__.create(engine)
    db_sess = sessionmaker(bind=engine)()
    async_db = _SyncAsyncSession(db_sess)
    try:
        future_sched = {
            "days": {
                "2026-12-18": {
                    "step_cards": {
                        "easy": [
                            {
                                "id": "e1",
                                "kind": "side",
                                "topic": "Sports",
                                "prompt": "Placeholder primary future claim",
                                "short": "Future primary",
                                "source": {"market_id": 900001, "outcome_name": "Yes"},
                            }
                        ],
                        "medium": [
                            {
                                "id": "m1",
                                "kind": "leader",
                                "topic": "Sports",
                                "market_id": 900003,
                                "prompt": "Which team wins the placeholder future cup?",
                                "short": "Future leader",
                                "options": [
                                    {"outcome_name": "Alpha", "label": "Alpha", "short": "Alpha", "emoji": "1"},
                                    {"outcome_name": "Beta", "label": "Beta", "short": "Beta", "emoji": "2"},
                                    {"outcome_name": "Gamma", "label": "Gamma", "short": "Gamma", "emoji": "3"},
                                    {"outcome_name": "Delta", "label": "Delta", "short": "Delta", "emoji": "4"},
                                ],
                            }
                        ],
                    },
                    "spares": {
                        "easy": [
                            {
                                "id": "se1",
                                "kind": "side",
                                "topic": "Sports",
                                "prompt": "Placeholder spare future claim",
                                "short": "Future spare",
                                "source": {"market_id": 900002, "outcome_name": "Yes"},
                            }
                        ]
                    },
                }
            }
        }
        target_day = date(2026, 12, 17)
        played = await collect_all_played_fingerprints(async_db, target_day, schedule=future_sched)
        now = datetime(2026, 12, 17, 3, 0, tzinfo=timezone.utc)
        details = _market_details_for_sample(now)
        cards = _sample_written_cards()

        # Future primary claim refused
        reasons_primary: list[str] = []
        assert not validate_written_card(
            dict(cards[0], prompt="Different wording for future primary claim"),
            expected_step="easy",
            market_details=details,
            reference_time=now,
            day_seed="2026-12-17",
            played_fps=played,
            reasons_out=reasons_primary,
        )
        assert reasons_primary == ["already_played_card"]

        # Future spare claim refused
        spare_cand = dict(
            cards[0],
            source={"market_id": 900002, "outcome_name": "Yes"},
            prompt="Different wording for future spare claim",
        )
        reasons_spare: list[str] = []
        assert not validate_written_card(
            spare_cand,
            expected_step="easy",
            market_details=details,
            reference_time=now,
            day_seed="2026-12-17",
            played_fps=played,
            reasons_out=reasons_spare,
        )
        assert reasons_spare == ["already_played_card"]

        # Individual outcome from a future leader card also refused
        leader_fp = card_claim_fingerprint({"source": {"market_id": 900003, "outcome_name": "Alpha"}})
        assert leader_fp in played
    finally:
        db_sess.close()
        engine.dispose()


@pytest.mark.asyncio
async def test_spend_ceiling_stops_before_exceeding_cap_and_records_metrics():
    now = datetime(2026, 12, 5, 3, 0, tzinfo=timezone.utc)
    details = _market_details_for_sample(now)
    # Return empty cards so writer would retry up to max_calls unless capped by tokens/calls
    client = _fake_openai_client([], p_tok=5000, c_tok=5000)
    entry, metrics = await write_guess_daily_day(
        target_day=date(2026, 12, 6),
        candidates=[{"market_id": 900001}],
        market_details=details,
        played_fps=set(),
        reference_time=now,
        client=client,
        second_look_enabled=False,
        max_calls=MAX_WRITER_CALLS_PER_NIGHT,
        max_tokens=9000,
        today=date(2026, 12, 5),
    )
    assert entry is None
    assert metrics["llm_calls"] == 1
    assert metrics["total_tokens"] == 10000
    assert metrics["stopped_reason"] == "token_ceiling_reached"
    assert isinstance(metrics["estimated_cost_usd"], float) and metrics["estimated_cost_usd"] > 0


@pytest.mark.asyncio
async def test_read_path_never_calls_llm_and_freezes_evening_draft_with_morning_numbers(monkeypatch):
    engine = create_engine("sqlite:///:memory:")
    GuessDailyEdition.__table__.create(engine)
    GuessGroupEntry.__table__.create(engine)
    db_sess = sessionmaker(bind=engine)()
    async_db = _SyncAsyncSession(db_sess)

    # Guard: ANY model call anywhere on read path immediately fails the test.
    def _forbid_llm(*args, **kwargs):
        raise AssertionError("Model call is forbidden on /guess read paths")

    monkeypatch.setattr(llm_request, "complete_chat_detailed", _forbid_llm)
    monkeypatch.setattr(llm_request, "complete_chat", _forbid_llm)

    evening_now = datetime(2026, 12, 5, 3, 0, tzinfo=timezone.utc)  # Dec 4 7:00 PM PT
    target_day = date(2026, 12, 5)
    cards = _sample_written_cards()
    details_eve = _market_details_for_sample(evening_now)

    # Restore complete_chat_detailed only for offline test writer setup BEFORE read test
    monkeypatch.undo()
    client = _fake_openai_client(cards)
    day_entry, metrics = await write_guess_daily_day(
        target_day=target_day,
        candidates=[{"market_id": mid} for mid in details_eve],
        market_details=details_eve,
        played_fps=set(),
        reference_time=evening_now,
        client=client,
        second_look_enabled=False,
        today=date(2026, 12, 4),
    )
    assert day_entry is not None
    assert metrics["plain_restatement_share"] < 1.0
    assert metrics["our_cards_count"] >= 4
    # Ranking may move the repriced single away from the opening slot.
    priced_id = next(
        card["id"] for card in day_entry["step_cards"]["easy"]
        if card.get("source", {}).get("market_id") == 900001
    )
    await gd_mod.stage_written_daily_draft(
        async_db, target_day, day_entry, written_at=evening_now, writer_metrics=metrics
    )

    # Re-install hard ban on model calls BEFORE testing GET /api/guess/today
    monkeypatch.setattr(llm_request, "complete_chat_detailed", _forbid_llm)
    monkeypatch.setattr(llm_request, "complete_chat", _forbid_llm)

    morning_now = datetime(2026, 12, 5, 16, 0, tzinfo=timezone.utc)  # Dec 5 8:00 AM PT
    morning_details = _market_details_for_sample(morning_now)
    # Shift one card's morning probability from 72% -> 81% to prove morning freeze uses fresh odds
    morning_details[900001] = _detail_for(
        900001, [("Yes", 0.81), ("No", 0.19)], stamp=(morning_now - timedelta(minutes=10)).isoformat()
    )

    orig_freeze = gd_mod.get_or_freeze_daily_edition
    monkeypatch.setattr(
        guess_routes,
        "get_or_freeze_daily_edition",
        lambda db, requested_day=None: orig_freeze(
            db,
            requested_day,
            now_utc=morning_now,
            schedule={"days": {}},
            market_details=morning_details,
        ),
    )
    monkeypatch.setattr(guess_routes, "today_pt", lambda now=None: target_day)
    monkeypatch.setattr(guess_routes, "_get_async_rl_redis", lambda: None)

    async def _override_rw():
        yield async_db

    app.dependency_overrides[get_db_rw] = _override_rw
    try:
        with patch("app.main.init_db", new_callable=AsyncMock):
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http_client:
                resp = await http_client.get("/api/guess/today")
        assert resp.status_code == 200
        body = resp.json()
        assert body["day"] == "2026-12-05"
        assert len(body["pack"]["cards"]) == 15
        assert next(card["answer"] for card in body["pack"]["cards"] if card["id"] == priced_id) == 81
        row = db_sess.scalar(select(GuessDailyEdition).where(GuessDailyEdition.day_pt == target_day))
        meta = gd_mod.extract_edition_writer_meta(row)
        assert meta.get("draft_used") is True
        assert meta.get("fallback_used") is False
    finally:
        app.dependency_overrides.clear()
        db_sess.close()
        engine.dispose()


@pytest.mark.asyncio
async def test_call_116_missing_draft_serves_15_bank_cards_and_reports_failed_verdict(monkeypatch):
    engine = create_engine("sqlite:///:memory:")
    GuessDailyEdition.__table__.create(engine)
    db_sess = sessionmaker(bind=engine)()
    async_db = _SyncAsyncSession(db_sess)

    class _Ctx:
        async def __aenter__(self):
            return async_db

        async def __aexit__(self, *args):
            return False

    monkeypatch.setattr(guess_tasks, "get_task_session", lambda: _Ctx())
    monkeypatch.setattr("app.utils.heartbeat.ping_heartbeat_async", AsyncMock())

    # Freeze unscheduled Dec 5 with NO evening draft staged -> Call 116 fallback
    from tests.test_guess_daily_auto_bank_14358 import _build_full_bank_details

    sched = gd_mod.load_daily_schedule()
    now = datetime(2026, 12, 5, 8, 5, tzinfo=timezone.utc)
    bank_details = _build_full_bank_details(sched, stamp=(now - timedelta(hours=1)).isoformat())
    orig_freeze = gd_mod.get_or_freeze_daily_edition
    monkeypatch.setattr(
        guess_tasks,
        "get_or_freeze_daily_edition",
        lambda db, req_day, now_utc=None: orig_freeze(
            db, req_day, now_utc=now_utc, schedule=sched, market_details=bank_details
        ),
    )

    try:
        summary = await guess_tasks.run_guess_daily_maintenance(now_utc=now)
        assert summary["edition_frozen"] is True
        assert summary["fallback_used"] is True
        assert summary["terminal"] == FAILED
        assert summary["fallback_reason"] == "no_written_draft"
        v = verdict_for("guess_daily_maintenance", summary)
        assert v.verdict == FAILED

        row = db_sess.scalar(select(GuessDailyEdition).where(GuessDailyEdition.day_pt == date(2026, 12, 5)))
        assert row is not None
        assert len(row.pack_json["cards"]) == 15
    finally:
        db_sess.close()
        engine.dispose()


def test_task_verdict_enforces_write_guess_daily_cards():
    assert verdict_for("write_guess_daily_cards", {"terminal": "complete"}).verdict == COMPLETE
    assert verdict_for("write_guess_daily_cards", {"terminal": "failed", "reason": "no_cards"}).verdict == FAILED


def test_truth_grounding_end_date_and_outcome_words_and_strongest_default():
    assert default_model_for_task("guess_daily_writer") == STRONGEST_MODEL
    now = datetime(2026, 12, 5, 3, 0, tzinfo=timezone.utc)
    details = _market_details_for_sample(now)
    details[900001] = _detail_for(
        900001,
        [("Boston Celtics", 0.72), ("Other", 0.28)],
        stamp=(now - timedelta(hours=1)).isoformat(),
        name="NBA Eastern Conference Winner",
        resolution_date="2027-11-15T00:00:00+00:00",
    )
    base_card = dict(_sample_written_cards()[0], source={"market_id": 900001, "outcome_name": "Boston Celtics"})

    # 1. Wrong month ("by March" vs November resolution_date) refused
    r_month: list[str] = []
    assert not validate_written_card(
        dict(base_card, prompt="Boston Celtics reach the finals by March"),
        expected_step="easy",
        market_details=details,
        reference_time=now,
        day_seed="2026-12-06",
        played_fps=set(),
        reasons_out=r_month,
    )
    assert r_month == ["deadline_mismatch_end_date"]

    # 2. Month mentioned with no end date on market refused
    no_end_details = dict(details)
    no_end_details[900001] = _detail_for(
        900001,
        [("Boston Celtics", 0.72), ("Other", 0.28)],
        stamp=(now - timedelta(hours=1)).isoformat(),
        name="NBA Eastern Conference Winner",
        resolution_date=None,
    )
    r_no_end: list[str] = []
    assert not validate_written_card(
        dict(base_card, prompt="Boston Celtics finish top two by March"),
        expected_step="easy",
        market_details=no_end_details,
        reference_time=now,
        day_seed="2026-12-06",
        played_fps=set(),
        reasons_out=r_no_end,
    )
    assert r_no_end == ["deadline_unverified_no_end_date"]

    # 3. Unrelated copy missing named outcome words refused
    r_ungrounded: list[str] = []
    assert not validate_written_card(
        dict(base_card, prompt="Miami takes the league crown", short="Miami league crown"),
        expected_step="easy",
        market_details=details,
        reference_time=now,
        day_seed="2026-12-06",
        played_fps=set(),
        reasons_out=r_ungrounded,
    )
    assert r_ungrounded == ["outcome_not_grounded"]


@pytest.mark.asyncio
async def test_call_117_scheduled_day_beats_draft_and_preserves_draft_for_reading():
    engine = create_engine("sqlite:///:memory:")
    GuessDailyEdition.__table__.create(engine)
    db_sess = sessionmaker(bind=engine)()
    async_db = _SyncAsyncSession(db_sess)
    try:
        from tests.test_guess_daily_auto_bank_14358 import _build_full_bank_details

        sched = gd_mod.load_daily_schedule()
        sched_day = date(2026, 12, 4)
        sched_entry = sched["days"][sched_day.isoformat()]
        now = datetime(2026, 12, 4, 16, 0, tzinfo=timezone.utc)
        details = _build_full_bank_details(sched, stamp=(now - timedelta(hours=1)).isoformat())
        draft_details = _market_details_for_sample(now)
        merged_details = {**draft_details, **details}

        cards = _sample_written_cards()
        draft_entry = {
            "steps": gd_mod.copy.deepcopy(sched_entry["steps"]),
            "topics": ["Sports", "Stars", "Odd stuff"],
            "step_cards": {
                "easy": cards[:5],
                "medium": cards[5:10],
                "hard": cards[10:15],
            },
            "spares": {"easy": [], "medium": [], "hard": []},
        }
        await gd_mod.stage_written_daily_draft(
            async_db,
            sched_day,
            draft_entry,
            written_at=now - timedelta(hours=12),
            writer_metrics={"llm_calls": 3},
        )

        edition = await gd_mod.get_or_freeze_daily_edition(
            async_db,
            sched_day,
            now_utc=now,
            schedule=sched,
            market_details=merged_details,
        )
        # Scheduled set wins (never overwritten by draft), while draft stays inspectable in snapshot
        assert edition.pack_json["cards"][0]["id"] == sched_entry["step_cards"]["easy"][0]["id"]
        meta = gd_mod.extract_edition_writer_meta(edition)
        assert meta.get("draft_used") is False
        assert meta.get("scheduled_precedence") is True
        assert meta.get("kept_draft_day_entry") is not None
        assert meta.get("writer_metrics") == {"llm_calls": 3}
    finally:
        db_sess.close()
        engine.dispose()


@pytest.mark.asyncio
async def test_truncated_json_salvage_step_calls_retry_feedback_and_no_idle_db_session(monkeypatch):
    # 1. Salvage complete cards from truncated JSON array
    first_card = _sample_written_cards()[0]
    second_card = _sample_written_cards()[1]
    truncated_reply = (
        '{"cards": ['
        + json.dumps(first_card)
        + ", "
        + json.dumps(second_card)
        + ', {"kind": "side", "prompt": "Cut off mid-card'
    )
    salvaged = _extract_json_cards(truncated_reply)
    assert len(salvaged) == 2

    # 2. Step-by-step calls pass step/count and retry carries accepted ids + rejection reasons
    now = datetime(2026, 12, 5, 3, 0, tzinfo=timezone.utc)
    details = _market_details_for_sample(now)
    cards = _sample_written_cards()
    calls: list[dict] = []
    # Return step-by-step with one intentional bad card on easy so retry receives feedback
    bad_card = dict(cards[4], prompt="Taylor Swift announces a tour by March", source={"market_id": 900007, "outcome_name": "Yes"})
    responses = [
        {"cards": [bad_card, *cards[:5]]},
        {"cards": cards[5:10]},
        {"cards": cards[10:15]},
    ]

    write_calls: list[dict] = []

    def _msg_create(**kwargs):
        calls.append(kwargs)
        user_payload = json.loads(kwargs["messages"][-1]["content"])
        if user_payload.get("stage") == "choose":
            return SimpleNamespace(
                content=[SimpleNamespace(text=json.dumps({"plan": _plan_from_cards(cards, user_payload.get("candidates") or ())}))],
                usage=SimpleNamespace(input_tokens=600, output_tokens=400),
            )
        idx = len(write_calls)
        write_calls.append(kwargs)
        payload = responses[idx] if idx < len(responses) else {"cards": []}
        return SimpleNamespace(
            content=[SimpleNamespace(text=json.dumps(payload))],
            usage=SimpleNamespace(input_tokens=600, output_tokens=900),
        )

    client = SimpleNamespace(messages=SimpleNamespace(create=_msg_create))
    day_entry, metrics = await write_guess_daily_day(
        target_day=date(2026, 12, 6),
        candidates=[{"id": mid, "t": "Sports" if i % 3 == 0 else ("Stars" if i % 3 == 1 else "Odd stuff"), "q": d["name"], "end": None, "o": [[o["name"], o["rendered_percent"]] for o in d["outcomes"]]} for i, (mid, d) in enumerate(details.items())],
        market_details=details,
        played_fps=set(),
        reference_time=now,
        client=client,
        second_look_enabled=False,
        today=date(2026, 12, 5),
    )
    assert day_entry is not None
    # Calls 1..3 write easy/medium/hard primaries (5 each across all 15 planned markets).
    assert metrics["write_calls"] == 3
    assert metrics["choose_calls"] == 1
    assert metrics["cards_written"] == 15
    assert sum(metrics["cards_per_topic"].values()) == 15
    assert sum(metrics["candidate_pool_per_topic"].values()) == len(details)
    assert metrics["rejections"].get("deadline_unverified_no_end_date") == 1
    second_user_payload = json.loads(write_calls[1]["messages"][-1]["content"])
    assert second_user_payload["step"] == "medium"
    assert second_user_payload["previous_rejection_reasons"]["deadline_unverified_no_end_date"] == 1
    assert 900001 in second_user_payload["already_accepted_market_ids"]

    # 3. Point 5: DB session is closed BEFORE write_guess_daily_day is invoked in run_write_guess_daily_cards
    session_states: list[str] = []

    class _TrackedDb:
        def __init__(self, label: str):
            self.label = label
            self.closed = False

        async def __aenter__(self):
            session_states.append(f"enter:{self.label}")
            return self

        async def __aexit__(self, *args):
            self.closed = True
            session_states.append(f"exit:{self.label}")
            return False

    sessions = iter([_TrackedDb("read"), _TrackedDb("write")])
    monkeypatch.setattr(guess_tasks, "get_task_session", lambda: next(sessions))
    monkeypatch.setattr(guess_tasks, "collect_all_played_fingerprints", AsyncMock(return_value={}))
    monkeypatch.setattr(
        guess_tasks,
        "load_candidate_markets_for_writer",
        AsyncMock(return_value=([{"id": 900001, "t": "Sports"}], details)),
    )

    async def _checked_write(**kwargs):
        assert session_states == ["enter:read", "exit:read"]
        session_states.append("llm_run")
        return ({"steps": gd_mod.copy.deepcopy(gd_mod.load_daily_schedule()["days"]["2026-12-04"]["steps"]), "topics": ["Sports", "Stars", "Odd stuff"], "step_cards": {"easy": cards[:5], "medium": cards[5:10], "hard": cards[10:15]}, "spares": {"easy": [], "medium": [], "hard": []}}, {"llm_calls": 3})

    monkeypatch.setattr(guess_tasks, "write_guess_daily_day", _checked_write)
    monkeypatch.setattr(guess_tasks, "stage_written_daily_draft", AsyncMock())

    res = await guess_tasks.run_write_guess_daily_cards(now_utc=now, target_day=date(2026, 12, 6), client=client)
    assert res["terminal"] == "complete"
    assert session_states == ["enter:read", "exit:read", "llm_run", "enter:write", "exit:write"]


@pytest.mark.asyncio
async def test_writer_logs_every_returned_card_and_passed_cards_on_failed_night_no_percent(caplog):
    now = datetime(2026, 12, 5, 3, 0, tzinfo=timezone.utc)
    details = _market_details_for_sample(now)
    cards = _sample_written_cards()
    # Emit 1 accepted easy card and 1 refused card (no % allowed), causing night to fail (<15 cards)
    bad_card = dict(cards[4], prompt="Taylor Swift announces a tour by March", source={"market_id": 900007, "outcome_name": "Yes"})
    client = _fake_openai_client([cards[0], bad_card])
    with caplog.at_level("INFO", logger="app.utils.guess_daily_writer"):
        day_entry, _metrics = await write_guess_daily_day(
            target_day=date(2026, 12, 6),
            candidates=[{"id": 900001, "t": "Sports", "q": "Boston", "end": None, "o": [["Yes", 72]]}],
            market_details=details,
            played_fps=set(),
            reference_time=now,
            client=client,
            second_look_enabled=False,
            max_calls=1,
            today=date(2026, 12, 5),
        )
    assert day_entry is None
    card_logs = [rec.getMessage() for rec in caplog.records if "guess_daily_writer_card" in rec.getMessage()]
    assert any("status=accepted" in line and "market_id=900001" in line and "Boston finishes top two" in line for line in card_logs)
    assert any("status=refused" in line and "reason=deadline_unverified_no_end_date" in line for line in card_logs)
    assert any("status=passed_on_failed_night" in line and "market_id=900001" in line for line in card_logs)
    assert all("%" not in line for line in card_logs)


@pytest.mark.asyncio
async def test_chance_roast_logging_emits_roast_high_low_without_percent(caplog):
    now = datetime(2026, 12, 5, 3, 0, tzinfo=timezone.utc)
    details = _market_details_for_sample(now)
    chance_card = next(c for c in _sample_written_cards() if c["kind"] == "chance")
    client = _fake_openai_client([chance_card])
    with caplog.at_level("INFO", logger="app.utils.guess_daily_writer"):
        day_entry, _metrics = await write_guess_daily_day(
            target_day=date(2026, 12, 6),
            candidates=[{"id": 900031, "t": "Sports", "q": "Portland", "end": None, "o": [["Yes", 71]]}],
            market_details=details,
            played_fps=set(),
            reference_time=now,
            client=client,
            second_look_enabled=False,
            max_calls=1,
            today=date(2026, 12, 5),
        )
    assert day_entry is None
    card_logs = [rec.getMessage() for rec in caplog.records if "guess_daily_writer_card" in rec.getMessage()]
    assert any(
        "kind=chance" in line
        and "status=accepted" in line
        and "roast_high=" in line
        and "roast_low=" in line
        and "{g}pct" in line
        for line in card_logs
    )
    assert any("kind=chance" in line and "status=passed_on_failed_night" in line and "roast_high=" in line for line in card_logs)
    assert all("%" not in line for line in card_logs)


@pytest.mark.asyncio
async def test_second_look_grounding_check_budget_and_error_handling(caplog, monkeypatch):
    assert default_model_for_task("guess_daily_second_look") == STRONGEST_MODEL
    now = datetime(2026, 12, 5, 3, 0, tzinfo=timezone.utc)
    details = _market_details_for_sample(now)
    cards = _sample_written_cards()

    # 1. Second look checks chance roasts + topic + rejects mismatched card, sends zero %, accounts tokens & USD
    chance_card = next(c for c in cards if c["kind"] == "chance")
    writer_client = _fake_openai_client([chance_card, cards[1]], p_tok=400, c_tok=600)
    sl_calls: list[dict] = []

    def _sl_ok_and_reject(**kwargs):
        sl_calls.append(kwargs)
        payload = {
            "verdicts": [
                {"idx": 0, "ok": True, "reason": "ok"},
                {"idx": 1, "ok": False, "reason": "contradicts outcome"},
            ]
        }
        return SimpleNamespace(
            content=[SimpleNamespace(type="text", text=json.dumps(payload))],
            usage=SimpleNamespace(input_tokens=200, output_tokens=50),
        )

    second_look_client = SimpleNamespace(
        messages=SimpleNamespace(create=_sl_ok_and_reject)
    )
    with caplog.at_level("INFO", logger="app.utils.guess_daily_writer"):
        day_entry, metrics = await write_guess_daily_day(
            target_day=date(2026, 12, 6),
            candidates=[{"id": 900001, "t": "Sports", "q": "Boston", "end": None, "o": [["Yes", 72]]}],
            market_details=details,
            played_fps=set(),
            reference_time=now,
            client=writer_client,
            second_look_client=second_look_client,
            max_calls=1,
            today=date(2026, 12, 5),
        )
    assert day_entry is None
    assert len(sl_calls) == 1
    assert sl_calls[0]["model"] == STRONGEST_MODEL
    serialized_messages = json.dumps({"system": sl_calls[0].get("system", ""), "messages": sl_calls[0]["messages"]})
    assert "%" not in serialized_messages
    assert "0.72" not in serialized_messages and "0.68" not in serialized_messages
    user_payload = json.loads(sl_calls[0]["messages"][-1]["content"])
    assert "market_question" not in serialized_messages
    assert "market_name" in user_payload["cards"][0]["target"]
    assert user_payload["cards"][0]["topic"] == chance_card["topic"]
    assert "roast_high" in user_payload["cards"][0] and "roast_low" in user_payload["cards"][0]
    assert "{g}pct" in user_payload["cards"][0]["roast_high"]
    assert metrics["second_look_calls"] == 1
    assert metrics["second_look_checked"] == 2
    assert metrics["second_look_refused"] == 1
    assert metrics["second_look_errors"] == 0
    assert metrics["rejections"].get("second_look_mismatch") == 1
    assert metrics["cards_written"] == 1
    assert metrics["total_tokens"] == 2 * (400 + 600) + 200 + 50
    card_logs = [rec.getMessage() for rec in caplog.records if "guess_daily_writer_card" in rec.getMessage()]
    assert any("market_id=900002" in line and "status=refused" in line and "reason=second_look_mismatch" in line for line in card_logs)

    # 2. Second look exception fails closed and logs guess_daily_second_look_error loudly
    caplog.clear()
    writer_client_err = _fake_openai_client([cards[0]], p_tok=400, c_tok=600)

    def _sl_boom(**kwargs):
        raise RuntimeError("anthropic upstream 503")

    failing_sl_client = SimpleNamespace(
        messages=SimpleNamespace(create=_sl_boom)
    )
    with caplog.at_level("ERROR", logger="app.utils.guess_daily_writer"):
        day_entry_err, metrics_err = await write_guess_daily_day(
            target_day=date(2026, 12, 6),
            candidates=[{"id": 900001, "t": "Sports", "q": "Boston", "end": None, "o": [["Yes", 72]]}],
            market_details=details,
            played_fps=set(),
            reference_time=now,
            client=writer_client_err,
            second_look_client=failing_sl_client,
            max_calls=1,
            today=date(2026, 12, 5),
        )
    assert day_entry_err is None
    assert metrics_err["second_look_calls"] == 1
    assert metrics_err["second_look_errors"] == 1
    assert metrics_err["second_look_refused"] == 1
    assert metrics_err["rejections"].get("second_look_unverified") == 1
    assert metrics_err["cards_written"] == 0
    assert any(rec.levelname == "ERROR" and "guess_daily_second_look_error" in rec.getMessage() for rec in caplog.records)

    # 3. Missing second_look_client fails closed and stages zero draft rows
    caplog.clear()
    stage_mock = AsyncMock()
    monkeypatch.setattr(guess_tasks, "stage_written_daily_draft", stage_mock)

    class _MemDb:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

    monkeypatch.setattr(guess_tasks, "get_task_session", lambda: _MemDb())
    monkeypatch.setattr(guess_tasks, "collect_all_played_fingerprints", AsyncMock(return_value={}))
    monkeypatch.setattr(
        guess_tasks,
        "load_candidate_markets_for_writer",
        AsyncMock(return_value=([{"id": 900001, "t": "Sports"}], details)),
    )
    monkeypatch.setattr("app.utils.guess_daily_writer.build_writer_anthropic_client", lambda: None)

    writer_client_full = _fake_openai_client(cards)
    with caplog.at_level("ERROR", logger="app.utils.guess_daily_writer"):
        res_unavail = await guess_tasks.run_write_guess_daily_cards(
            now_utc=now,
            target_day=date(2026, 12, 6),
            client=writer_client_full,
        )
    assert res_unavail["terminal"] == "failed"
    assert res_unavail["cards_written"] == 0
    assert res_unavail["reason"] == "second_look_unavailable"
    assert stage_mock.call_count == 0
    assert any(
        rec.levelname == "ERROR" and "second_look_unavailable" in rec.getMessage()
        for rec in caplog.records
    )

    # 4. run_write_guess_daily_cards builds & forwards second_look_client via build_scout_anthropic_client
    captured_kwargs: dict = {}

    class _DummyDb:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

    monkeypatch.setattr(guess_tasks, "get_task_session", lambda: _DummyDb())
    monkeypatch.setattr(guess_tasks, "collect_all_played_fingerprints", AsyncMock(return_value={}))
    monkeypatch.setattr(
        guess_tasks,
        "load_candidate_markets_for_writer",
        AsyncMock(return_value=([{"id": 900001, "t": "Sports"}], details)),
    )

    async def _capture_write(**kwargs):
        captured_kwargs.update(kwargs)
        return None, {"stopped_reason": "test_stop", "llm_calls": 0}

    monkeypatch.setattr(guess_tasks, "write_guess_daily_day", _capture_write)
    sentinel_sl_client = object()
    monkeypatch.setattr("app.utils.guess_daily_writer.build_writer_anthropic_client", lambda: sentinel_sl_client)

    res = await guess_tasks.run_write_guess_daily_cards(
        now_utc=now,
        target_day=date(2026, 12, 6),
        client=writer_client,
    )
    assert res["terminal"] == "failed"
    assert captured_kwargs.get("second_look_client") is sentinel_sl_client


@pytest.mark.asyncio
async def test_truncated_answer_reports_answer_cut_off_not_bad_cards(caplog, monkeypatch):
    now = datetime(2026, 12, 5, 3, 0, tzinfo=timezone.utc)
    details = _market_details_for_sample(now)
    # Truncated Anthropic response: partial card missing `context` and `emoji`
    truncated_card = {
        "kind": "chance",
        "topic": "Sports",
        "prompt": "Will Boston finish top two?",
        "short": "Boston finishes top two",
        "source": {"market_id": 900001, "outcome_name": "Yes"},
    }
    def _trunc_anth_create(**kwargs):
        up = json.loads(kwargs["messages"][-1]["content"])
        if up.get("stage") == "choose":
            return SimpleNamespace(
                stop_reason="end_turn",
                content=[SimpleNamespace(type="text", text=json.dumps({"plan": _plan_from_cards([], up.get("candidates") or ())}))],
                usage=SimpleNamespace(input_tokens=400, output_tokens=200),
            )
        return SimpleNamespace(
            stop_reason="max_tokens",
            content=[SimpleNamespace(type="text", text=json.dumps({"cards": [truncated_card]}))],
            usage=SimpleNamespace(input_tokens=2000, output_tokens=6000),
        )

    truncated_anthropic_client = SimpleNamespace(
        messages=SimpleNamespace(create=_trunc_anth_create)
    )
    with caplog.at_level("WARNING", logger="app.utils.guess_daily_writer"):
        day_entry, metrics = await write_guess_daily_day(
            target_day=date(2026, 12, 6),
            candidates=[{"id": 900001, "t": "Sports", "q": "Boston", "end": None, "o": [["Yes", 72]]}],
            market_details=details,
            played_fps=set(),
            reference_time=now,
            client=truncated_anthropic_client,
            max_calls=1,
            today=date(2026, 12, 5),
        )
    assert day_entry is None
    assert metrics["truncated_calls"] == 1
    assert metrics["stopped_reason"] == "cut off between cards"
    assert metrics["rejections"].get("cut off between cards") == 1
    assert "missing_copy_field" not in metrics["rejections"]
    assert "invalid_kind" not in metrics["rejections"]
    assert any("guess_daily_writer_answer_cut_off" in rec.getMessage() for rec in caplog.records)

    # Truncated OpenAI response with no salvageable complete card records "cut off before any card was written"
    monkeypatch.setenv("LLM_MODEL_GUESS_DAILY_WRITER", "gpt-4o-mini")
    def _trunc_oa_create(**kwargs):
        up = json.loads(kwargs["messages"][-1]["content"])
        if up.get("stage") == "choose":
            return SimpleNamespace(
                choices=[
                    SimpleNamespace(
                        finish_reason="stop",
                        message=SimpleNamespace(content=json.dumps({"plan": _plan_from_cards([], up.get("candidates") or ())})),
                    )
                ],
                usage=SimpleNamespace(prompt_tokens=400, completion_tokens=200),
            )
        return SimpleNamespace(
            choices=[
                SimpleNamespace(
                    finish_reason="length",
                    message=SimpleNamespace(content='{"cards":[{"kind":"side"'),
                )
            ],
            usage=SimpleNamespace(prompt_tokens=2000, completion_tokens=6000),
        )

    truncated_openai_client = SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=_trunc_oa_create))
    )
    caplog.clear()
    day_entry_oa, metrics_oa = await write_guess_daily_day(
        target_day=date(2026, 12, 6),
        candidates=[{"id": 900001, "t": "Sports", "q": "Boston", "end": None, "o": [["Yes", 72]]}],
        market_details=details,
        played_fps=set(),
        reference_time=now,
        client=truncated_openai_client,
        max_calls=1,
        today=date(2026, 12, 5),
    )
    assert day_entry_oa is None
    assert metrics_oa["truncated_calls"] == 1
    assert metrics_oa["stopped_reason"] == "cut off before any card was written"
    assert metrics_oa["rejections"].get("cut off before any card was written") == 1


def test_writer_prompt_names_all_required_schema_fields():
    from app.utils.guess_daily_writer import _build_writer_messages

    for step_key in ("easy", "medium", "hard"):
        msgs = _build_writer_messages(
            target_day=date(2026, 12, 6),
            target_step=step_key,
            needed_count=7,
            candidates=[{"id": 1, "t": "Sports", "q": "Sample market", "end": None, "o": [["Yes", 70]]}],
        )
        sys_txt = msgs[0]["content"]
        for req_key in ('"kind"', '"topic"', '"prompt"', '"short"', '"context"', '"emoji"'):
            assert req_key in sys_txt, f"missing {req_key} in {step_key} prompt"


def test_writer_token_ceiling_matches_ruling_610a_and_call_132():
    from app.utils.guess_daily_writer import (
        MAX_WRITER_CALLS_PER_NIGHT,
        MAX_WRITER_COST_USD_PER_NIGHT,
        MAX_WRITER_TOKENS_PER_NIGHT,
    )

    assert MAX_WRITER_TOKENS_PER_NIGHT == 400_000
    assert MAX_WRITER_COST_USD_PER_NIGHT == 12.00
    assert MAX_WRITER_CALLS_PER_NIGHT == 8


@pytest.mark.asyncio
async def test_pool_filter_blocks_dec3_eight_refusal_shapes_before_model():
    from app.utils.guess_daily_writer import filter_candidate_pool_for_day

    # Mirrors Thu Dec 3 10:00 PM PT (2026-12-04T06:00Z) writing Fri Dec 4 PT (2026-12-04)
    now = datetime(2026, 12, 4, 6, 0, tzinfo=timezone.utc)
    target_day = date(2026, 12, 4)
    stamp = (now - timedelta(hours=1)).isoformat()

    # Valid control market expiring safely after Dec 4 PT
    good_detail = _detail_for(
        900001,
        [("Yes", 0.72), ("No", 0.28)],
        stamp=stamp,
        name="Will Boston finish top two in the East?",
        resolution_date="2027-06-30T23:59:00+00:00",
    )

    # 1-4. Playability failures (closed/settled/commenced game prop/inactive/kalshi_no_bid)
    margin_closed = _detail_for(
        71257165,
        [("Exact Margin: Chiefs by 7-12", 0.19)],
        stamp=stamp,
        status="closed",
        name="Chiefs vs. Rams exact margin",
    )
    prop_game_day = _detail_for(
        71257170,
        [("Ace Bailey: Assists O/U 3.5", 0.54)],
        stamp=stamp,
        name="Ace Bailey: Assists O/U 3.5 in Jazz vs. Trail Blazers",
        resolution_date="2026-12-05T03:00:00+00:00",  # Dec 4 7:00 PM PT (ends ON target_day, not after)
    )
    prop_game_day["commence_time"] = "2026-12-05T02:00:00+00:00"
    pm_unsupported = _detail_for(
        113397,
        [("Benjamin Netanyahu", 0.41)],
        stamp=stamp,
        name="Next Prime Minister of Israel",
        resolution_date="2027-10-31T23:59:00+00:00",
    )
    pm_unsupported["outcomes"][0]["source_mark"] = {"state": "unsupported"}
    prop_settled = _detail_for(
        73919150,
        [("Yes", 0.65)],
        stamp=stamp,
        name="December 2 finished match outcome",
        resolution_date="2026-12-04T20:00:00+00:00",
    )

    # 5. Extreme probability (<1% / >99% -> extreme_percent)
    extreme_mkt = _detail_for(
        74074793,
        [("Extreme Underdog", 0.002), ("Extreme Favorite", 0.998)],
        stamp=stamp,
        name="Extreme percent market",
        resolution_date="2027-03-01T00:00:00+00:00",
    )
    extreme_mkt["outcomes"][0]["rendered_percent"] = "<1%"
    extreme_mkt["outcomes"][1]["rendered_percent"] = ">99%"

    # 6. Deadline expiring before/on target_day PT (ends Dec 4 11:00 PM PT = Dec 5 07:00 UTC)
    same_day_deadline = _detail_for(
        73256488,
        [("No", 0.92), ("Yes", 0.08)],
        stamp=stamp,
        name="Will anyone factor the RSA-2048 challenge number by Dec 4?",
        resolution_date="2026-12-05T07:00:00+00:00",
    )

    # 7. Valid Fed market whose canonical outcomes must be copied verbatim (rejects "25 bps increase")
    # Also includes a past listing `commence_time` alongside a post-target-day `resolution_date`
    # matching Polymarket/Kalshi futures where `commence_time` is listing/open time, not game kickoff.
    fed_detail = _detail_for(
        57574250,
        [("Raise 25 bps", 0.06), ("Hold steady", 0.72), ("Cut 25 bps", 0.18), ("Cut 50+ bps", 0.04)],
        stamp=stamp,
        name="Fed December decision",
        resolution_date="2026-12-20T20:00:00+00:00",
    )
    fed_detail["commence_time"] = "2026-11-28T16:35:30+00:00"

    details = {
        71257165: margin_closed,
        71257170: prop_game_day,
        113397: pm_unsupported,
        73919150: prop_settled,
        74074793: extreme_mkt,
        73256488: same_day_deadline,
        57574250: fed_detail,
        900001: good_detail,
    }
    raw_pool = [{"id": mid, "t": "Odd stuff", "q": d["name"], "end": None, "o": []} for mid, d in details.items()]

    # Only the 6 bad markets -> 0 survive and writer model receives ZERO calls
    bad_only_pool = [c for c in raw_pool if c["id"] not in (57574250, 900001)]
    bad_only_client = _fake_openai_client([])
    entry_bad, metrics_bad = await write_guess_daily_day(
        target_day=target_day,
        candidates=bad_only_pool,
        market_details=details,
        played_fps=set(),
        reference_time=now,
        client=bad_only_client,
        second_look_enabled=False,
        today=now.date(),
    )
    assert entry_bad is None
    assert metrics_bad["stopped_reason"] == "no_candidate_markets"
    assert metrics_bad["llm_calls"] == 0
    assert len(bad_only_client.calls) == 0

    # Mixed pool: only post-target-day playable markets (57574250, 900001) survive with exact canonical outcome names
    survived = filter_candidate_pool_for_day(
        raw_pool,
        market_details=details,
        target_day=target_day,
        reference_time=now,
    )
    assert [c["id"] for c in survived] == [57574250, 900001]
    fed_cand = next(c for c in survived if c["id"] == 57574250)
    assert [name for name, _pct in fed_cand["o"]] == ["Hold steady", "Cut 25 bps", "Raise 25 bps", "Cut 50+ bps"]
    assert fed_cand["end"] == "2026-12-20"

    # A card inventing "25 bps increase" is rejected before second look with outcome_not_found
    bad_outcome_card = {
        "kind": "leader",
        "topic": "Odd stuff",
        "emoji": "🏛️",
        "prompt": "Which Fed move is most likely at its December decision?",
        "short": "Fed December decision",
        "context": "Markets weigh odds ahead of December's policy meeting.",
        "market_id": 57574250,
        "options": [
            {"outcome_name": "25 bps increase", "label": "Raise 25 bps", "short": "Raise 25 bps", "emoji": "⬆️"},
            {"outcome_name": "Hold steady", "label": "Hold steady", "short": "Hold steady", "emoji": "⏸️"},
            {"outcome_name": "Cut 25 bps", "label": "Cut 25 bps", "short": "Cut 25 bps", "emoji": "⬇️"},
            {"outcome_name": "Cut 50+ bps", "label": "Cut 50+ bps", "short": "Cut 50+ bps", "emoji": "📉"},
        ],
    }
    mixed_client = _fake_openai_client([bad_outcome_card])
    _e2, metrics_mixed = await write_guess_daily_day(
        target_day=target_day,
        candidates=raw_pool,
        market_details=details,
        played_fps=set(),
        reference_time=now,
        client=mixed_client,
        second_look_enabled=False,
        max_calls=1,
        today=now.date(),
    )
    sent_payload = json.loads(mixed_client.calls[0]["messages"][-1]["content"])
    assert sorted(c["id"] for c in sent_payload["candidates"]) == [900001, 57574250]
    assert metrics_mixed["rejections"].get("outcome_not_found:57574250:25 bps increase") == 1


@pytest.mark.asyncio
async def test_writer_prompt_requests_five_plus_two_spares_and_records_tokens_apart(caplog):
    from app.utils.guess_daily_writer import _build_writer_messages

    for step_key in ("easy", "medium", "hard"):
        msgs = _build_writer_messages(
            target_day=date(2026, 12, 6),
            target_step=step_key,
            needed_count=7,
            candidates=[{"id": 1, "t": "Sports", "q": "Sample market", "end": None, "o": [["Yes", 70]]}],
        )
        assert "5 primary" in msgs[0]["content"] and "2 spares" in msgs[0]["content"]
        assert "EXACT verbatim outcome string" in msgs[0]["content"]
        payload = json.loads(msgs[-1]["content"])
        assert payload["count_requested"] == 7
        assert payload["primaries_needed"] == 5
        assert payload["spares_needed"] == 2

    now = datetime(2026, 12, 5, 3, 0, tzinfo=timezone.utc)
    details = _market_details_for_sample(now)
    cards = _sample_written_cards()
    writer_client = _fake_openai_client([cards[0]], p_tok=410, c_tok=615)

    def _sl_create(**kwargs):
        return SimpleNamespace(
            content=[SimpleNamespace(type="text", text=json.dumps({"verdicts": [{"idx": 0, "ok": True, "reason": "ok"}]}))],
            usage=SimpleNamespace(input_tokens=180, output_tokens=45),
        )

    sl_client = SimpleNamespace(messages=SimpleNamespace(create=_sl_create))
    with caplog.at_level("INFO", logger="app.utils.guess_daily_writer"):
        _entry, metrics = await write_guess_daily_day(
            target_day=date(2026, 12, 6),
            candidates=[{"id": 900001, "t": "Sports", "q": "Boston", "end": None, "o": [["Yes", 72]]}],
            market_details=details,
            played_fps=set(),
            reference_time=now,
            client=writer_client,
            second_look_client=sl_client,
            max_calls=1,
            today=date(2026, 12, 5),
        )
    assert metrics["writer_prompt_tokens"] == 820
    assert metrics["writer_completion_tokens"] == 1230
    assert metrics["writer_total_tokens"] == 2050
    assert metrics["second_look_prompt_tokens"] == 180
    assert metrics["second_look_completion_tokens"] == 45
    assert metrics["second_look_total_tokens"] == 225
    assert metrics["total_tokens"] == 2275
    assert isinstance(metrics["writer_cost_usd"], float) and metrics["writer_cost_usd"] > 0
    assert isinstance(metrics["second_look_cost_usd"], float) and metrics["second_look_cost_usd"] > 0
    assert abs((metrics["writer_cost_usd"] + metrics["second_look_cost_usd"]) - metrics["estimated_cost_usd"]) < 1e-5
    assert any("guess_daily_writer_tokens" in rec.getMessage() and "writer_total_tokens=2050" in rec.getMessage() and "second_look_total_tokens=225" in rec.getMessage() for rec in caplog.records)


def test_server_places_leader_and_versus_winner_regardless_of_written_order():
    now = datetime(2026, 12, 5, 3, 0, tzinfo=timezone.utc)
    stamp = (now - timedelta(hours=1)).isoformat()
    base = 920000
    details: dict[int, dict] = {
        base + 1: _detail_for(base + 1, [("Yes", 0.72), ("No", 0.28)], stamp=stamp, name="S1"),
        base + 2: _detail_for(base + 2, [("Yes", 0.26), ("No", 0.74)], stamp=stamp, name="S2"),
        base + 3: _detail_for(base + 3, [("Yes", 0.68), ("No", 0.32)], stamp=stamp, name="S3"),
        base + 4: _detail_for(base + 4, [("Yes", 0.74), ("No", 0.26)], stamp=stamp, name="V1a"),
        base + 5: _detail_for(base + 5, [("Yes", 0.28), ("No", 0.72)], stamp=stamp, name="V1b"),
        base + 6: _detail_for(base + 6, [("Yes", 0.78), ("No", 0.22)], stamp=stamp, name="V2a"),
        base + 7: _detail_for(base + 7, [("Yes", 0.31), ("No", 0.69)], stamp=stamp, name="V2b"),
    }
    easy_cards = [
        {"id": "e_s1", "kind": "side", "topic": "Sports", "emoji": "A", "extras": ["X", "Y"], "prompt": "S1", "short": "S1", "context": "C", "source": {"market_id": base + 1, "outcome_name": "Yes"}},
        {
            "id": "e_v1",
            "kind": "versus",
            "topic": "Stars",
            "emoji": "B",
            "prompt": "Which is more likely?",
            "short": "V1",
            "context": "C",
            "options": [
                {"market_id": base + 4, "outcome_name": "Yes", "label": "WinFirst", "short": "Win", "emoji": "W"},
                {"market_id": base + 5, "outcome_name": "Yes", "label": "LoseSecond", "short": "Lose", "emoji": "L"},
            ],
        },
        {"id": "e_s2", "kind": "side", "topic": "Odd stuff", "emoji": "C", "extras": ["X", "Y"], "prompt": "S2", "short": "S2", "context": "C", "source": {"market_id": base + 2, "outcome_name": "Yes"}},
        {
            "id": "e_v2",
            "kind": "versus",
            "topic": "Sports",
            "emoji": "D",
            "prompt": "Which is more likely?",
            "short": "V2",
            "context": "C",
            "options": [
                {"market_id": base + 6, "outcome_name": "Yes", "label": "WinFirst2", "short": "Win2", "emoji": "W"},
                {"market_id": base + 7, "outcome_name": "Yes", "label": "LoseSecond2", "short": "Lose2", "emoji": "L"},
            ],
        },
        {"id": "e_s3", "kind": "side", "topic": "Stars", "emoji": "E", "extras": ["X", "Y"], "prompt": "S3", "short": "S3", "context": "C", "source": {"market_id": base + 3, "outcome_name": "Yes"}},
    ]

    topics = ("Sports", "Stars", "Odd stuff")
    leader_cards = []
    for i in range(5):
        mid = base + 20 + i
        details[mid] = _detail_for(
            mid,
            [("Fav", 0.46), ("Runner", 0.24), ("Third", 0.16), ("Fourth", 0.08)],
            stamp=stamp,
            name=f"Leader {i}",
        )
        # Writer lists the highest outcome at index 0 in ALL five leader cards.
        leader_cards.append(
            {
                "id": f"m_l{i}",
                "kind": "leader",
                "topic": topics[i % 3],
                "emoji": "🏆",
                "prompt": f"Which option is most likely to win race {i}?",
                "short": f"Leader race {i}",
                "context": "Weekly snapshot.",
                "market_id": mid,
                "options": [
                    {"outcome_name": "Fav", "label": "Fav", "short": "Fav", "emoji": "1"},
                    {"outcome_name": "Runner", "label": "Runner", "short": "Runner", "emoji": "2"},
                    {"outcome_name": "Third", "label": "Third", "short": "Third", "emoji": "3"},
                    {"outcome_name": "Fourth", "label": "Fourth", "short": "Fourth", "emoji": "4"},
                ],
            }
        )

    hard_cards = []
    for i in range(5):
        mid = base + 40 + i
        details[mid] = _detail_for(mid, [("Yes", 0.70 if i % 2 else 0.30), ("No", 0.30 if i % 2 else 0.70)], stamp=stamp, name=f"H{i}")
        hard_cards.append(
            {
                "id": f"h{i}",
                "kind": "chance",
                "topic": topics[(i + 1) % 3],
                "emoji": "🎲",
                "extras": ["X", "Y"],
                "prompt": f"Hard {i}",
                "short": f"Hard {i}",
                "context": "Hard context.",
                "source": {"market_id": mid, "outcome_name": "Yes"},
                "roastHigh": "{n} said {g}% on race. High.",
                "roastLow": "{n} said {g}% on race. Low.",
            }
        )

    schedule_day = {
        "steps": [
            {"name": "Easy", "how": "Easy"},
            {"name": "Medium", "how": "Medium"},
            {"name": "Hard", "how": "Hard"},
        ],
        "topics": list(topics),
        "step_cards": {"easy": easy_cards, "medium": leader_cards, "hard": hard_cards},
        "spares": {"easy": [], "medium": [], "hard": []},
    }
    pack, provenance = gd_mod.build_daily_pack(date(2026, 12, 5), schedule_day, details, now)
    built_versus = [c for c in pack["cards"][:5] if c["kind"] == "versus"]
    assert {gd_mod.full_guess(c) for c in built_versus} == {0, 1}
    built_leaders = pack["cards"][5:10]
    leader_positions = [gd_mod.full_guess(c) for c in built_leaders]
    assert set(leader_positions[:4]) == {0, 1, 2, 3}
    assert any(pos != 0 for pos in leader_positions)
    for lcard in built_leaders:
        cid = lcard["id"]
        card_prov = [p for p in provenance if p["card_id"] == cid]
        assert [p["percent"] for p in card_prov] == [o["percent"] for o in lcard["options"]]


@pytest.mark.asyncio
async def test_writer_loop_tries_pack_builder_after_each_call_and_retries_named_step():
    now = datetime(2026, 12, 5, 3, 0, tzinfo=timezone.utc)
    stamp = (now - timedelta(hours=1)).isoformat()
    base = 930000
    details = _market_details_for_sample(now, base_mid=base)
    sample = _sample_written_cards(base_mid=base)
    # 5 low-percent `four` markets clustered <= 10% (only slot 0 fits each -> step 'medium' cannot build!)
    clustered_fours = []
    cands = []
    topics = ("Sports", "Stars", "Odd stuff")
    low_labels = ("Cobalt", "Helium", "Krypton", "Nickel", "Quartz")
    for idx, label in enumerate(low_labels):
        mid = base + 100 + idx
        details[mid] = _detail_for(mid, [("Yes", 0.06), ("No", 0.94)], stamp=stamp, name=f"Will {label} reach top four?")
        cands.append({"id": mid, "t": topics[idx % 3], "q": f"Will {label} reach top four?", "end": None, "o": [["Yes", 6], ["No", 94]]})
        clustered_fours.append(
            {
                "kind": "four",
                "topic": topics[idx % 3],
                "emoji": "🎯",
                "extras": ["📊", "⚡"],
                "prompt": f"{label} finishes top four this quarter",
                "short": f"{label} top four",
                "context": "Low chance milestone.",
                "source": {"market_id": mid, "outcome_name": "Yes"},
            }
        )
    for c in sample:
        for mid in (
            ([c["source"]["market_id"]] if isinstance(c.get("source"), dict) else [])
            + ([c["market_id"]] if "market_id" in c else [])
            + [o["market_id"] for o in (c.get("options") or []) if isinstance(o, dict) and "market_id" in o]
        ):
            d = details[mid]
            cands.append(
                {
                    "id": mid,
                    "t": topics[mid % 3],
                    "q": d["name"],
                    "end": None,
                    "o": [[o["name"], round(float(o["probability"]) * 100)] for o in d["outcomes"]],
                }
            )

    easy_batch = sample[:5]
    good_medium_batch = sample[5:10]
    hard_batch = sample[10:15]
    seen_payloads: list[dict] = []

    def _msg_create(**kwargs):
        payload = json.loads(kwargs["messages"][-1]["content"])
        if payload.get("stage") == "choose":
            return SimpleNamespace(
                content=[SimpleNamespace(text=json.dumps({"plan": _plan_from_cards(sample, payload.get("candidates") or ())}))],
                usage=SimpleNamespace(input_tokens=500, output_tokens=400),
            )
        seen_payloads.append(payload)
        step = payload["step"]
        if len(seen_payloads) == 2 and step == "medium":
            batch = clustered_fours
        elif step == "easy":
            batch = easy_batch
        elif step == "medium":
            batch = good_medium_batch
        else:
            batch = hard_batch
        return SimpleNamespace(
            content=[SimpleNamespace(text=json.dumps({"cards": batch}))],
            usage=SimpleNamespace(input_tokens=500, output_tokens=700),
        )

    writer_client = SimpleNamespace(messages=SimpleNamespace(create=_msg_create))
    day_entry, metrics = await write_guess_daily_day(
        target_day=date(2026, 12, 6),
        candidates=cands,
        market_details=details,
        played_fps=set(),
        reference_time=now,
        client=writer_client,
        second_look_enabled=False,
        max_calls=5,
        today=date(2026, 12, 5),
    )
    assert day_entry is not None
    # Call 1=easy, Call 2=medium (5 clustered fives fail pack invariants after Call 3=hard),
    # so Call 4 MUST be routed directly back to `medium` with the builder's plain reason!
    assert [p["step"] for p in seen_payloads[:4]] == ["easy", "medium", "hard", "medium"]
    retry_reasons = seen_payloads[3]["previous_rejection_reasons"]
    assert any("step 'medium'" in k and "spread 'four' card answers" in k for k in retry_reasons)

    # Also verify: once all steps have built a valid 5-card pack, hitting max_tokens on a spare call keeps the night BUILT.
    seen_cap_calls = 0

    def _cap_create(**kwargs):
        nonlocal seen_cap_calls
        payload = json.loads(kwargs["messages"][-1]["content"])
        if payload.get("stage") == "choose":
            return SimpleNamespace(
                content=[SimpleNamespace(text=json.dumps({"plan": _plan_from_cards(sample, payload.get("candidates") or ())}))],
                usage=SimpleNamespace(input_tokens=600, output_tokens=600),
            )
        seen_cap_calls += 1
        step = payload["step"]
        batch = easy_batch if step == "easy" else (good_medium_batch if step == "medium" else hard_batch)
        return SimpleNamespace(
            content=[SimpleNamespace(text=json.dumps({"cards": batch}))],
            usage=SimpleNamespace(input_tokens=600, output_tokens=600),
        )

    cap_client = SimpleNamespace(messages=SimpleNamespace(create=_cap_create))
    day_cap, metrics_cap = await write_guess_daily_day(
        target_day=date(2026, 12, 6),
        candidates=cands,
        market_details=details,
        played_fps=set(),
        reference_time=now,
        client=cap_client,
        second_look_enabled=False,
        max_calls=5,
        max_tokens=4800,  # 1 choose + 3 write calls * 1200 = 4800 -> packs built cleanly before spare call!
        today=date(2026, 12, 5),
    )
    assert day_cap is not None
    assert seen_cap_calls == 3
    assert metrics_cap["stopped_reason"] is None


@pytest.mark.asyncio
async def test_failed_night_reports_not_measured_instead_of_zero_and_one(monkeypatch):
    now = datetime(2026, 12, 5, 3, 0, tzinfo=timezone.utc)
    details = _market_details_for_sample(now)
    cards = _sample_written_cards()
    writer_client = _fake_openai_client([cards[0]], p_tok=100, c_tok=120)
    day_entry, metrics = await write_guess_daily_day(
        target_day=date(2026, 12, 6),
        candidates=[{"id": 900001, "t": "Sports", "q": "Boston", "end": None, "o": [["Yes", 72]]}],
        market_details=details,
        played_fps=set(),
        reference_time=now,
        client=writer_client,
        second_look_enabled=False,
        max_calls=1,
        today=date(2026, 12, 5),
    )
    assert day_entry is None
    assert metrics["our_cards_count"] == "not measured"
    assert metrics["plain_restatement_share"] == "not measured"

    class _DummyDb:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

    monkeypatch.setattr("app.services.llm_models.resolve_model", lambda *args, **kwargs: "gpt-4o-mini")
    monkeypatch.setattr("app.services.llm._get_client", lambda: None)
    monkeypatch.setattr(guess_tasks, "get_task_session", lambda: _DummyDb())
    task_res = await guess_tasks.run_write_guess_daily_cards(now_utc=now)
    assert task_res["terminal"] == "failed"
    assert task_res["our_cards_count"] == "not measured"
    assert task_res["plain_restatement_share"] == "not measured"


def test_writer_refuses_wrong_form_leader_and_versus_prompts_and_brief_teaches_714():
    """Ruling 714 (#15174): writer brief/prompt teach most-likely leader form and validator refuses wrong form."""
    from app.utils.guess_daily_writer import WRITER_BRIEF_PATH, _build_writer_messages

    now = datetime(2026, 12, 8, 15, 0, tzinfo=timezone.utc)
    stamp = (now - timedelta(hours=1)).isoformat()
    details = {
        990001: _detail_for(
            990001,
            [("Alpha FC", 0.42), ("Beta FC", 0.28), ("Gamma FC", 0.16), ("Delta FC", 0.14)],
            stamp=stamp,
            name="2027 Cup winner",
            resolution_date="2027-06-01T00:00:00+00:00",
        ),
        990002: _detail_for(
            990002,
            [("Yes", 0.61), ("No", 0.39)],
            stamp=stamp,
            name="Alpha event in 2027",
            resolution_date="2027-06-01T00:00:00+00:00",
        ),
        990003: _detail_for(
            990003,
            [("Yes", 0.44), ("No", 0.56)],
            stamp=stamp,
            name="Beta event in 2027",
            resolution_date="2027-06-01T00:00:00+00:00",
        ),
    }
    bad_leader = {
        "kind": "leader",
        "topic": "Sports",
        "emoji": "🏆",
        "prompt": "Which of these teams wins the 2027 cup?",
        "short": "2027 cup champion",
        "context": "Thirty-two clubs enter the 2027 tournament in May.",
        "market_id": 990001,
        "options": [
            {"outcome_name": "Alpha FC", "label": "Alpha FC", "short": "Alpha FC", "emoji": "🥇"},
            {"outcome_name": "Beta FC", "label": "Beta FC", "short": "Beta FC", "emoji": "🥈"},
            {"outcome_name": "Gamma FC", "label": "Gamma FC", "short": "Gamma FC", "emoji": "🥉"},
            {"outcome_name": "Delta FC", "label": "Delta FC", "short": "Delta FC", "emoji": "🏅"},
        ],
    }
    reasons_l: list[str] = []
    assert not validate_written_card(
        bad_leader,
        expected_step="medium",
        market_details=details,
        reference_time=now,
        day_seed="2026-12-09",
        played_fps=set(),
        reasons_out=reasons_l,
    )
    assert reasons_l == ["leader_prompt_wrong_form"]

    bad_versus = {
        "kind": "versus",
        "topic": "Sports",
        "emoji": "⚖️",
        "prompt": "Which one happens first?",
        "short": "Alpha vs Beta",
        "context": "Both 2027 milestones settle on official results in June.",
        "options": [
            {"market_id": 990002, "outcome_name": "Yes", "label": "Alpha event happens in 2027", "short": "Alpha 2027", "emoji": "🅰️"},
            {"market_id": 990003, "outcome_name": "Yes", "label": "Beta event happens in 2027", "short": "Beta 2027", "emoji": "🅱️"},
        ],
    }
    reasons_v: list[str] = []
    assert not validate_written_card(
        bad_versus,
        expected_step="easy",
        market_details=details,
        reference_time=now,
        day_seed="2026-12-09",
        played_fps=set(),
        reasons_out=reasons_v,
    )
    assert reasons_v == ["versus_prompt_wrong_form"]

    msgs = _build_writer_messages(
        target_day=date(2026, 12, 9),
        target_step="medium",
        needed_count=7,
        candidates=[],
    )
    sys_msg = msgs[0]["content"]
    assert "Which of these teams is most likely to win the 2027 cup?" in sys_msg
    brief_text = WRITER_BRIEF_PATH.read_text(encoding="utf-8")
    assert "Which of these teams is most likely to win the 2027 cup?" in brief_text
