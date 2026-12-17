"""Tests for #14919 Stage 2 Rodeo bank refresh task and GET /api/guess/rodeo/cards."""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from celery.exceptions import SoftTimeLimitExceeded
from httpx import ASGITransport, AsyncClient
from sqlalchemy import create_engine, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker

from app.main import app
from app.models.models import (
    Base,
    Event,
    FuturesMarket,
    FuturesOddsSnapshot,
    FuturesOutcome,
    GuessDailyEdition,
    GuessRodeoCard,
    Sport,
    Team,
)
from app.services.database import get_db
from app.services.llm_request import MemoryBudgetLedger, set_ledger
from app.utils import guess_rodeo_bank as bank_mod
from app.utils.guess_rodeo_bank import (
    RodeoBankUnavailableError,
    load_served_rodeo_cards,
    refresh_guess_rodeo_cards_bank,
)
from app.utils.task_verdict import COMPLETE, PARTIAL, verdict_for


@compiles(JSONB, "sqlite")
def _compile_jsonb_sqlite(_type, compiler, **_kw):  # pragma: no cover - DDL shim
    return "JSON"


class _SyncAsyncSession:
    def __init__(self, session):
        self._session = session
        self.commits = 0

    def add(self, instance):
        self._session.add(instance)

    def in_transaction(self):
        return self._session.in_transaction()

    async def commit(self):
        self._session.commit()
        self.commits += 1

    async def rollback(self):
        self._session.rollback()

    async def execute(self, statement, params=None):
        return self._session.execute(statement, params or {})

    async def scalar(self, statement):
        return self._session.scalar(statement)

    async def scalars(self, statement):
        return self._session.scalars(statement)


def _make_session():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(
        engine,
        tables=[
            Sport.__table__,
            Event.__table__,
            Team.__table__,
            FuturesMarket.__table__,
            FuturesOutcome.__table__,
            FuturesOddsSnapshot.__table__,
            GuessDailyEdition.__table__,
            GuessRodeoCard.__table__,
        ],
    )
    maker = sessionmaker(bind=engine, expire_on_commit=False)
    sync_db = maker()
    return _SyncAsyncSession(sync_db), sync_db


@pytest.fixture(autouse=True)
def _budget_ledger():
    ledger = MemoryBudgetLedger()
    set_ledger(ledger)
    yield ledger
    set_ledger(None)


def _profile(topic: str, *, scope: str = "broad", junk: list[str] | None = None) -> dict:
    return {
        "payout_shape": "binary",
        "count_basis": "total",
        "date_basis": "publication",
        "discover_llm": {
            "schema_version": 1,
            "topic": topic,
            "subtopic": "major",
            "archetype": "race",
            "audience_scope": scope,
            "salience_score": 4,
            "entities": ["specimen"],
            "junk_flags": junk or [],
        }
    }


def _seed_market(
    sync_db,
    *,
    market_id: int,
    name: str,
    probability: float,
    metadata: dict | None,
    status: str = "open",
    sport_cat: str | None = None,
    outcome_name: str = "Yes",
    no_probability: float | None = None,
    last_updated: datetime,
    volume: float = 1000.0,
    resolution_date: datetime | None = None,
    event_id: int | None = None,
    market_commence_time: datetime | None = None,
    group_type: str | None = None,
    group_id: str | None = None,
    canonical_market_key: str | None = None,
    source: str = "kalshi",
    external_id: str | None = None,
    yes_bid: float | None = None,
    yes_ask: float | None = None,
) -> FuturesOutcome:
    market = FuturesMarket(
        id=market_id,
        source=source,
        external_id=external_id or f"ext-{market_id}",
        name=name,
        status=status,
        llm_sport_category=sport_cat,
        volume_24h=volume,
        market_metadata=metadata,
        resolution_date=resolution_date,
        event_id=event_id,
        commence_time=market_commence_time,
        group_type=group_type,
        group_id=group_id,
        canonical_market_key=canonical_market_key,
        mutually_exclusive=True,
    )
    outcome = FuturesOutcome(
        id=market_id * 10 + 1,
        market_id=market_id,
        external_id=f"out-{market_id}",
        name=outcome_name,
        current_probability=probability,
        current_yes_bid=yes_bid,
        current_yes_ask=yes_ask,
        last_updated=last_updated,
    )
    sync_db.add(market)
    sync_db.add(outcome)
    comp_prob = (
        no_probability
        if no_probability is not None
        else (round(1.0 - float(probability), 6) if outcome_name.strip().lower() == "yes" else None)
    )
    if comp_prob is not None:
        sync_db.add(
            FuturesOutcome(
                id=market_id * 10 + 2,
                market_id=market_id,
                external_id=f"out-{market_id}-no",
                name="No",
                current_probability=comp_prob,
                last_updated=last_updated,
            )
        )
    sync_db.commit()
    return outcome


class _FakeCompletions:
    def __init__(self, responder, db):
        self._responder = responder
        self._db = db
        self.calls: list[dict] = []

    def create(self, **kwargs):
        # Prove no DB transaction was held open across the LLM call.
        assert self._db.commits >= 1
        assert not self._db._session.in_transaction()
        assert not self._db._session.new
        assert not self._db._session.dirty
        user_msg = kwargs["messages"][-1]["content"]
        self.calls.append({"messages": kwargs["messages"], "user": user_msg})
        payload = self._responder(user_msg)
        if isinstance(payload, dict) and not payload.get("skip"):
            payload = {"payout_shape": "binary", "count_basis": "total", "date_basis": "publication", **payload}
        return SimpleNamespace(
            content=[SimpleNamespace(type="text", text=json.dumps(payload))],
            usage=SimpleNamespace(input_tokens=80, output_tokens=20),
        )


def _fake_client(responder, db):
    return SimpleNamespace(messages=_FakeCompletions(responder, db))


@pytest.mark.asyncio
async def test_yes_no_picks_yes_side_even_below_50_and_never_flips_to_no():
    now = datetime(2026, 12, 6, 22, 0, 0, tzinfo=timezone.utc)
    db, sync_db = _make_session()
    try:
        # Yes is 22% (valid 5..95), No is 78% -> MUST deal Yes (22%), never No (78%).
        _seed_market(
            sync_db,
            market_id=1,
            name="Will Apple release a foldable phone in 2027?",
            probability=0.22,
            no_probability=0.78,
            metadata=_profile("tech"),
            last_updated=now - timedelta(minutes=15),
        )
        # Yes is 3% (outside 5..95), No is 97% (or even 90%) -> skipped, never flipped to No.
        _seed_market(
            sync_db,
            market_id=2,
            name="Will a dark horse win the title?",
            probability=0.03,
            no_probability=0.88,
            metadata=_profile("sports"),
            last_updated=now - timedelta(minutes=15),
        )

        client = _fake_client(
            lambda msg: {
                "prompt": "Apple releases a foldable phone in 2027",
                "sub": "Apple plans its upcoming hardware lineup.",
            },
            db,
        )
        summary = await refresh_guess_rodeo_cards_bank(db, now_utc=now, client=client)
        assert summary["cards_written_new"] == 1
        assert summary["llm_calls"] == 1
        stored = sync_db.scalars(select(GuessRodeoCard)).all()
        assert len(stored) == 1
        assert stored[0].market_id == 1
        assert stored[0].outcome_id == 11  # Yes outcome, NOT No (12)
        assert stored[0].topic == "Space and tech"
    finally:
        sync_db.close()


@pytest.mark.asyncio
async def test_per_topic_cap_and_no_fallback_when_llm_fails_or_client_absent():
    now = datetime(2026, 12, 6, 22, 0, 0, tzinfo=timezone.utc)
    db, sync_db = _make_session()
    try:
        # 4 Sports markets with highest volume, plus 2 Screen and music markets.
        for idx in range(1, 5):
            _seed_market(
                sync_db,
                market_id=idx,
                name=f"Sports market {idx} question?",
                probability=0.40,
                metadata=_profile("sports"),
                last_updated=now,
                volume=10_000 - idx,
            )
        for idx in (5, 6):
            _seed_market(
                sync_db,
                market_id=idx,
                name=f"Film award {idx} question?",
                probability=0.35,
                metadata=_profile("entertainment"),
                last_updated=now,
                volume=100 - idx,
            )

        valid_client = _fake_client(
            lambda msg: {
                "prompt": f"Story {msg.split('Market: ')[1].splitlines()[0].rstrip('?')} settles",
                "sub": "The season settles on official league standings.",
            },
            db,
        )
        summary_cap = await refresh_guess_rodeo_cards_bank(
            db,
            now_utc=now,
            client=valid_client,
            max_per_topic=2,
            max_new_cards=2,
        )
        assert summary_cap["cards_written_new"] == 2
        assert summary_cap["by_topic"]["Sports"] == 1
        assert summary_cap["by_topic"]["Screen and music"] == 1

        summary = await refresh_guess_rodeo_cards_bank(
            db,
            now_utc=now,
            client=valid_client,
            max_per_topic=2,
            max_new_cards=10,
        )
        assert summary["cards_active"] == 4
        assert summary["by_topic"]["Sports"] == 2
        assert summary["by_topic"]["Screen and music"] == 2
        assert summary["terminal"] == "complete"
        assert verdict_for("refresh_guess_rodeo_cards", summary).verdict == COMPLETE

        # Calling again with all 4 already active performs ZERO LLM calls and preserves wording.
        existing_cards = sync_db.scalars(select(GuessRodeoCard).order_by(GuessRodeoCard.id)).all()
        existing_cards[0].prompt = "Custom vetted Sports wording"
        sync_db.commit()
        client_spy = _fake_client(lambda _m: {"prompt": "Should not run", "sub": ""}, db)
        summary_noop = await refresh_guess_rodeo_cards_bank(
            db, now_utc=now + timedelta(minutes=5), client=client_spy, max_per_topic=2
        )
        assert summary_noop["llm_calls"] == 0
        sync_db.expire_all()
        assert sync_db.get(GuessRodeoCard, existing_cards[0].id).prompt == "Custom vetted Sports wording"

        # New market 7 whose LLM output violates statement_faults (leading Not:) is stored
        # inactive with rejected_faults so it costs 1 LLM call across 2 runs (never retried forever).
        _seed_market(
            sync_db,
            market_id=7,
            name="Will NASA delay launch?",
            probability=0.45,
            metadata=_profile("tech"),
            last_updated=now,
        )
        bad_client = _fake_client(lambda _m: {"prompt": "Not: NASA delays launch", "sub": ""}, db)
        summary_bad = await refresh_guess_rodeo_cards_bank(
            db, now_utc=now, client=bad_client, max_per_topic=2
        )
        assert summary_bad["llm_calls"] == 1
        assert summary_bad["llm_rejected"] == 1
        assert summary_bad["cards_written_new"] == 0
        rej_row = sync_db.scalar(select(GuessRodeoCard).where(GuessRodeoCard.market_id == 7))
        assert rej_row is not None
        assert rej_row.active is False
        assert "leading_not_colon" in rej_row.tags.get("rejected_faults", [])

        # Second run skips market 7 with ZERO LLM calls.
        summary_bad_again = await refresh_guess_rodeo_cards_bank(
            db, now_utc=now + timedelta(hours=2), client=bad_client, max_per_topic=2
        )
        assert summary_bad_again["llm_calls"] == 0
        assert summary_bad_again["llm_rejected"] == 0

        # New market 8 whose LLM call raises an exception does NOT persist an inactive row
        # and retries cleanly on the next run.
        _seed_market(
            sync_db,
            market_id=8,
            name="Will SpaceX land Starship on orbit?",
            probability=0.52,
            metadata=_profile("tech"),
            last_updated=now,
        )

        class _FlakyCompletions:
            def __init__(self):
                self.attempt = 0

            def create(self, **_kwargs):
                self.attempt += 1
                if self.attempt == 1:
                    raise RuntimeError("transient timeout")
                return SimpleNamespace(
                    content=[
                        SimpleNamespace(
                            type="text",
                            text=json.dumps(
                                {
                                    "prompt": "SpaceX lands Starship on orbit",
                                    "sub": "SpaceX tests Starship hardware toward orbital flight.",
                                    "payout_shape": "binary",
                                    "count_basis": "total",
                                    "date_basis": "publication",
                                }
                            ),
                        )
                    ],
                    usage=SimpleNamespace(input_tokens=60, output_tokens=15),
                )

        flaky_cli = SimpleNamespace(messages=_FlakyCompletions())
        summary_err = await refresh_guess_rodeo_cards_bank(
            db, now_utc=now, client=flaky_cli, max_per_topic=2
        )
        assert summary_err["llm_errors"] == 1
        assert sync_db.scalar(select(GuessRodeoCard).where(GuessRodeoCard.market_id == 8)) is None

        summary_retry = await refresh_guess_rodeo_cards_bank(
            db, now_utc=now + timedelta(hours=2), client=flaky_cli, max_per_topic=2
        )
        assert summary_retry["llm_calls"] == 1
        assert summary_retry["cards_written_new"] == 1
        retry_row = sync_db.scalar(select(GuessRodeoCard).where(GuessRodeoCard.market_id == 8))
        assert retry_row is not None and retry_row.active is True

        # Remove market 7/8 noise for the no-client check by seeding a clean market 9.
        _seed_market(
            sync_db,
            market_id=9,
            name="Will Mars rover sample return launch?",
            probability=0.33,
            metadata=_profile("world"),
            last_updated=now,
        )
        m1 = sync_db.get(FuturesMarket, 1)
        m1.status = "resolved"
        sync_db.commit()
        summary_no_cli = await refresh_guess_rodeo_cards_bank(
            db, now_utc=now, client=None, max_per_topic=2
        )
        assert summary_no_cli["cards_deactivated"] == 1
        assert summary_no_cli["cards_written_new"] == 0
        assert summary_no_cli["reason"] == "llm_client_unavailable"
        assert sync_db.scalar(select(GuessRodeoCard).where(GuessRodeoCard.market_id == 9)) is None

        # Call 372: an empty writer answer is recorded as llm_errors (not llm_rejected / <empty>),
        # leaves no parked row, and retries cleanly on the next run; a legacy <empty> row with
        # rejected_faults is also retried and overwritten.
        _seed_market(
            sync_db,
            market_id=10,
            name="Will Orion test splashdown?",
            probability=0.41,
            metadata=_profile("tech"),
            last_updated=now,
        )
        empty_then_good_attempt = {"n": 0}

        def _empty_then_good(_m):
            if "Orion" not in str(_m):
                return {
                    "prompt": "Existing market updated cleanly",
                    "sub": "Updated wording for pre-proposer card.",
                }
            empty_then_good_attempt["n"] += 1
            if empty_then_good_attempt["n"] == 1:
                return {}
            return {
                "prompt": "Orion completes test splashdown",
                "sub": "NASA tests Orion capsule splashdown recovery.",
            }

        # Give Space and tech room (max_per_topic=5) while market 9 also retries cleanly if reached.
        sync_db.get(FuturesMarket, 9).status = "resolved"
        sync_db.commit()
        summary_empty_write = await refresh_guess_rodeo_cards_bank(
            db,
            now_utc=now,
            client=_fake_client(_empty_then_good, db),
            max_per_topic=5,
        )
        assert summary_empty_write["llm_errors"] == 1
        assert summary_empty_write["llm_rejected"] == 0
        assert sync_db.scalar(select(GuessRodeoCard).where(GuessRodeoCard.market_id == 10)) is None

        summary_after_empty = await refresh_guess_rodeo_cards_bank(
            db,
            now_utc=now + timedelta(hours=2),
            client=_fake_client(_empty_then_good, db),
            max_per_topic=5,
        )
        assert summary_after_empty["cards_written_new"] == 1
        m10_row = sync_db.scalar(select(GuessRodeoCard).where(GuessRodeoCard.market_id == 10))
        assert m10_row is not None and m10_row.active is True
        assert m10_row.prompt == "Orion completes test splashdown"

        # Legacy <empty> row with rejected_faults is un-parked and overwritten on next run.
        _seed_market(
            sync_db,
            market_id=11,
            name="Will Europa Clipper orbit Mars?",
            probability=0.48,
            metadata=_profile("tech"),
            last_updated=now,
        )
        sync_db.commit()
        m11_out = sync_db.scalar(select(FuturesOutcome).where(FuturesOutcome.market_id == 11))
        sync_db.add(
            GuessRodeoCard(
                market_id=11,
                outcome_id=int(m11_out.id),
                card_kind="single_outcome",
                card_key="rodeo:legacy-empty-11",
                prompt="<empty>",
                sub="",
                topic="Space and tech",
                tags={"source": "machine", "rejected_faults": ["empty_prompt"], "proposer_version": 2},
                active=False,
            )
        )
        sync_db.commit()
        summary_legacy = await refresh_guess_rodeo_cards_bank(
            db,
            now_utc=now + timedelta(hours=3),
            client=_fake_client(
                lambda _m: {
                    "prompt": "Europa Clipper orbits Mars",
                    "sub": "Europa Clipper enters Mars orbit.",
                },
                db,
            ),
            max_per_topic=5,
        )
        assert summary_legacy["cards_written_new"] == 1
        sync_db.expire_all()
        m11_row = sync_db.scalar(select(GuessRodeoCard).where(GuessRodeoCard.market_id == 11))
        assert m11_row is not None and m11_row.active is True
        assert m11_row.prompt == "Europa Clipper orbits Mars"
        assert "rejected_faults" not in (m11_row.tags or {})
    finally:
        sync_db.close()


@pytest.mark.asyncio
async def test_route_reads_fresh_live_probability_enforces_band_and_503s_when_empty(monkeypatch):
    now = datetime(2026, 12, 6, 22, 0, 0, tzinfo=timezone.utc)

    class _FrozenDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return now.astimezone(tz) if tz is not None else now.replace(tzinfo=None)

    monkeypatch.setattr(bank_mod, "datetime", _FrozenDatetime)
    db, sync_db = _make_session()

    try:
        out1 = _seed_market(
            sync_db,
            market_id=11,
            name="Will NASA launch the Artemis crew mission?",
            probability=0.40,
            no_probability=0.60,
            metadata=_profile("tech"),
            last_updated=now - timedelta(minutes=10),
            volume=5000,
        )
        out2 = _seed_market(
            sync_db,
            market_id=12,
            name="Will the Fed cut rates next meeting?",
            probability=0.62,
            no_probability=0.38,
            metadata=_profile("economics"),
            last_updated=now - timedelta(minutes=10),
            volume=4000,
        )

        client = _fake_client(
            lambda msg: {
                "prompt": (
                    "NASA launches the Artemis crew mission"
                    if "Artemis" in msg
                    else "The Federal Reserve cuts rates at the next meeting"
                ),
                "sub": (
                    "NASA schedules the Artemis mission."
                    if "Artemis" in msg
                    else "The Federal Reserve reviews interest rates."
                ),
            },
            db,
        )
        await refresh_guess_rodeo_cards_bank(db, now_utc=now, client=client)

        def _forbid_builder(*_a, **_kw):  # pragma: no cover - assertion guard
            raise AssertionError("GET /api/guess/rodeo/cards must never run builder")

        monkeypatch.setattr(bank_mod, "refresh_guess_rodeo_cards_bank", _forbid_builder)

        # Move out1 pair live probability AFTER task ran; out2 moves out of 5..95 (0.97 -> 97%).
        out1.current_probability = 0.73
        out1_no = sync_db.get(FuturesOutcome, 112)
        out1_no.current_probability = 0.27
        out2.current_probability = 0.97
        out2_no = sync_db.get(FuturesOutcome, 122)
        out2_no.current_probability = 0.03
        sync_db.commit()

        async def _override_get_db():
            yield db

        app.dependency_overrides[get_db] = _override_get_db
        try:
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
                # Decision 782 / Call 308: cleared machine cards are served by default.
                resp_default = await http.get("/api/guess/rodeo/cards")
                assert resp_default.status_code == 200
                default_body = resp_default.json()
                assert default_body["count"] == 1
                assert default_body["cards"][0]["market_id"] == 11
                assert default_body["cards"][0]["answer"] == 73

                resp = await http.get("/api/guess/rodeo/cards?all=1")
                assert resp.status_code == 200
                assert "max-age=60" in resp.headers.get("cache-control", "")
                body = resp.json()
                assert body["min_percent"] == 5
                assert body["max_percent"] == 95
                assert body["read_at"]
                assert body["count"] == 1
                assert body["cards"][0]["market_id"] == 11
                assert body["cards"][0]["answer"] == 73
                assert body["cards"][0]["prompt"] == "NASA launches the Artemis crew mission"
                assert body["cards"][0]["topic"] == "Space and tech"

                # Close remaining market -> must return 503 with no-store, NEVER empty 200.
                m1 = sync_db.get(FuturesMarket, 11)
                m1.status = "resolved"
                sync_db.commit()
                resp_empty = await http.get("/api/guess/rodeo/cards")
                assert resp_empty.status_code == 503
                assert resp_empty.headers.get("cache-control") == "no-store"

                # DB operational error -> 503 with no-store.
                async def _boom(*_a, **_kw):
                    raise OperationalError("SELECT 1", {}, Exception("db down"))

                monkeypatch.setattr("app.routes.guess.load_served_rodeo_cards", _boom)
                resp_err = await http.get("/api/guess/rodeo/cards")
                assert resp_err.status_code == 503
                assert resp_err.headers.get("cache-control") == "no-store"
        finally:
            app.dependency_overrides.pop(get_db, None)

        with pytest.raises(RodeoBankUnavailableError):
            await load_served_rodeo_cards(db, now_utc=now)
    finally:
        sync_db.close()


@pytest.mark.asyncio
async def test_refresh_stops_at_wall_budget_preserving_saved_cards_as_partial():
    now = datetime(2026, 12, 6, 22, 0, 0, tzinfo=timezone.utc)
    db, sync_db = _make_session()
    try:
        topics = ("sports", "entertainment", "tech", "economics")
        for idx, topic in enumerate(topics, start=1):
            _seed_market(
                sync_db,
                market_id=idx,
                name=f"Will milestone {idx} occur cleanly?",
                probability=0.42,
                metadata=_profile(topic),
                last_updated=now - timedelta(minutes=5),
            )

        clock = {"now": 100.0}

        def _fake_mono():
            return clock["now"]

        call_idx = {"n": 0}

        def _distinct_slow_respond(_msg: str) -> dict:
            call_idx["n"] += 1
            clock["now"] += 46.0
            return {
                "prompt": f"Event outcome {call_idx['n']} finishes cleanly",
                "sub": "Settlement follows official event reporting.",
            }

        client = _fake_client(_distinct_slow_respond, db)
        summary = await refresh_guess_rodeo_cards_bank(
            db,
            now_utc=now,
            client=client,
            wall_budget_s=90.0,
            monotonic=_fake_mono,
        )
        assert summary["llm_calls"] == 2
        assert summary["cards_written_new"] == 2
        assert summary["llm_errors"] == 0
        assert summary["terminal"] == "partial"
        assert summary["reason"] == "wall_budget:90s"
        assert verdict_for("refresh_guess_rodeo_cards", summary).verdict == PARTIAL
        saved = sync_db.scalars(select(GuessRodeoCard)).all()
        assert len(saved) == 2 and all(row.active for row in saved)
    finally:
        sync_db.close()


@pytest.mark.asyncio
async def test_refresh_catches_soft_time_limit_outside_llm_errors_and_exits_partial():
    now = datetime(2026, 12, 6, 22, 0, 0, tzinfo=timezone.utc)
    db, sync_db = _make_session()
    try:
        for idx, topic in enumerate(("sports", "entertainment", "tech"), start=1):
            _seed_market(
                sync_db,
                market_id=idx,
                name=f"Will milestone {idx} resolve?",
                probability=0.48,
                metadata=_profile(topic),
                last_updated=now - timedelta(minutes=5),
            )

        class _SoftLimitCompletions:
            def __init__(self):
                self.calls = 0

            def create(self, **_kwargs):
                self.calls += 1
                if self.calls == 2:
                    raise SoftTimeLimitExceeded()
                return SimpleNamespace(
                    content=[
                        SimpleNamespace(
                            type="text",
                            text=json.dumps(
                                {
                                    "prompt": f"Outcome {self.calls} resolves cleanly",
                                    "sub": "Settlement follows official event reporting.",
                                    "payout_shape": "binary",
                                    "count_basis": "total",
                                    "date_basis": "publication",
                                }
                            ),
                        )
                    ],
                    usage=SimpleNamespace(input_tokens=60, output_tokens=15),
                )

        soft_cli = SimpleNamespace(messages=_SoftLimitCompletions())
        summary = await refresh_guess_rodeo_cards_bank(db, now_utc=now, client=soft_cli)
        assert summary["llm_calls"] == 2  # Never attempted 3rd card after SoftTimeLimitExceeded
        assert summary["cards_written_new"] == 1
        assert summary["llm_errors"] == 0
        assert summary["terminal"] == "partial"
        assert summary["reason"] == "soft_time_limit"
        assert verdict_for("refresh_guess_rodeo_cards", summary).verdict == PARTIAL
        saved = sync_db.scalars(select(GuessRodeoCard)).all()
        assert len(saved) == 1 and saved[0].active is True
    finally:
        sync_db.close()


@pytest.mark.asyncio
async def test_one_number_matches_market_route_two_outcome_half_scaled_field_and_lone_quote():
    now = datetime(2026, 3, 15, 22, 0, 0, tzinfo=timezone.utc)
    db, sync_db = _make_session()
    try:
        # 1. Two-outcome market at 0.065 / 0.935 -> market route prints Yes = 6 (NOT 7).
        _seed_market(
            sync_db,
            market_id=501,
            name="Mark Carney named Person of the Year in 2026?",
            probability=0.065,
            no_probability=0.935,
            metadata=_profile("world"),
            last_updated=now - timedelta(minutes=5),
            volume=9000,
        )

        # 2. Scaled field (raw sum > 1.0, e.g. 0.345 / 0.345 / 0.310? Look: 0.345 / (0.345+0.345+0.320) -> 34%).
        m2 = FuturesMarket(
            id=502,
            source="kalshi",
            external_id="ext-502",
            name="Person of the Year 2026 theme?",
            status="open",
            mutually_exclusive=True,
            volume_24h=8000,
            market_metadata=_profile("world"),
        )
        sync_db.add(m2)
        sync_db.add_all(
            [
                FuturesOutcome(id=5021, market_id=502, external_id="o1", name="Democrats", current_probability=0.345, last_updated=now),
                FuturesOutcome(id=5022, market_id=502, external_id="o2", name="Tech", current_probability=0.345, last_updated=now),
                FuturesOutcome(id=5023, market_id=502, external_id="o3", name="Athletes", current_probability=0.320, last_updated=now),
            ]
        )

        # 3. Lone quote on a 3+ outcome board (only 1 fresh priced leg, rest stale/unpriced) -> withheld, NOT served!
        m3 = FuturesMarket(
            id=503,
            source="kalshi",
            external_id="ext-503",
            name="Holiday Hot 100 rank on March 20, 2026?",
            status="open",
            mutually_exclusive=True,
            volume_24h=7000,
            market_metadata=_profile("entertainment"),
        )
        sync_db.add(m3)
        sync_db.add_all(
            [
                FuturesOutcome(id=5031, market_id=503, external_id="l1", name="Rank 1 to 2", current_probability=0.90, last_updated=now),
                FuturesOutcome(id=5032, market_id=503, external_id="l2", name="Rank 3 to 5", current_probability=0.05, last_updated=now - timedelta(days=5)),
                FuturesOutcome(id=5033, market_id=503, external_id="l3", name="Rank 6 to 10", current_probability=None, last_updated=now),
            ]
        )
        sync_db.commit()

        def _respond(msg: str) -> dict:
            if "Mark Carney" in msg:
                return {"prompt": "Mark Carney is named Person of the Year in 2026", "sub": "Time magazine announces its annual award."}
            return {"prompt": "Democrats represent the Person of the Year theme in 2026", "sub": "Time magazine announces its annual award."}

        summary = await refresh_guess_rodeo_cards_bank(db, now_utc=now, client=_fake_client(_respond, db))
        assert summary["cards_written_new"] == 2
        served = await load_served_rodeo_cards(db, now_utc=now, include_all=True)
        by_mid = {c["market_id"]: c for c in served["cards"]}
        assert set(by_mid.keys()) == {501, 502}
        assert by_mid[501]["answer"] == 6  # matches market route, NOT 7
        assert by_mid[502]["answer"] == 34  # matches scaled field market route, NOT 35
        assert 503 not in by_mid  # lone quote withheld
    finally:
        sync_db.close()


@pytest.mark.asyncio
async def test_refuses_started_game_from_event_clock_and_settling_before_next_run():
    now = datetime(2026, 3, 15, 22, 0, 0, tzinfo=timezone.utc)
    db, sync_db = _make_session()
    try:
        sync_db.add(Sport(id=1, key="americanfootball_nfl", name="NFL", group="Football"))
        # Event commenced 1h ago even though FuturesMarket.commence_time lags +3h (gotcha #14).
        sync_db.add(
            Event(
                id=701,
                sport_id=1,
                external_id="ev-701",
                home_team_name="Pittsburgh Steelers",
                away_team_name="Houston Texans",
                commence_time=now - timedelta(hours=1),
                status="live",
            )
        )
        _seed_market(
            sync_db,
            market_id=701,
            name="Houston vs Pittsburgh on March 15, 2026",
            probability=0.60,
            no_probability=0.40,
            metadata=_profile("sports"),
            last_updated=now,
            event_id=701,
            market_commence_time=now + timedelta(hours=3),
            group_type="game",
        )
        # Market settling in 90 minutes (< 2h next-run window)
        _seed_market(
            sync_db,
            market_id=702,
            name="Will it rain in Seattle on March 15, 2026?",
            probability=0.35,
            no_probability=0.65,
            metadata=_profile("weather"),
            last_updated=now,
            resolution_date=now + timedelta(minutes=90),
        )
        # Healthy future market settling in 10 days -> ONLY this one should build!
        _seed_market(
            sync_db,
            market_id=703,
            name="Will the Fed cut rates on March 25, 2026?",
            probability=0.42,
            no_probability=0.58,
            metadata=_profile("economics"),
            last_updated=now,
            resolution_date=now + timedelta(days=10),
        )
        sync_db.commit()

        client = _fake_client(
            lambda _m: {"prompt": "The Fed cuts rates on March 25, 2026", "sub": "The Federal Reserve meets on March 25, 2026."},
            db,
        )
        summary = await refresh_guess_rodeo_cards_bank(db, now_utc=now, client=client)
        assert summary["cards_written_new"] == 1
        assert summary["llm_calls"] == 1
        saved = sync_db.scalars(select(GuessRodeoCard)).all()
        assert len(saved) == 1 and saved[0].market_id == 703

        # Now expire market 703's resolution_date at serve time -> must stop serving immediately!
        m3 = sync_db.get(FuturesMarket, 703)
        m3.resolution_date = now - timedelta(minutes=1)
        sync_db.commit()
        with pytest.raises(RodeoBankUnavailableError):
            await load_served_rodeo_cards(db, now_utc=now)
    finally:
        sync_db.close()


@pytest.mark.asyncio
async def test_writer_prompt_carries_market_facts_and_post_writer_rejects_invented_year():
    now = datetime(2026, 3, 15, 22, 0, 0, tzinfo=timezone.utc)
    db, sync_db = _make_session()
    try:
        _seed_market(
            sync_db,
            market_id=801,
            name="Oscar Winner: Best Picture",
            probability=0.48,
            no_probability=0.52,
            metadata=_profile("entertainment"),
            last_updated=now,
            outcome_name="Yes",
            resolution_date=datetime(2027, 3, 14, tzinfo=timezone.utc),
        )

        captured_prompts: list[str] = []

        def _respond(msg: str) -> dict:
            captured_prompts.append(msg)
            return {
                "prompt": "The Odyssey wins the Oscar for Best Picture in 2024.",
                "sub": "Academy Awards",
            }

        client = _fake_client(_respond, db)
        summary = await refresh_guess_rodeo_cards_bank(db, now_utc=now, client=client)
        assert summary["llm_calls"] == 1
        assert summary["llm_rejected"] == 1
        assert summary["cards_written_new"] == 0
        assert len(captured_prompts) == 1
        assert "Today's date: March 15, 2026" in captured_prompts[0]
        assert "Resolution date: March 14, 2027" in captured_prompts[0]
        assert "Apple releases a foldable phone in 2027" not in captured_prompts[0]
        row = sync_db.scalar(select(GuessRodeoCard).where(GuessRodeoCard.market_id == 801))
        assert row is not None and row.active is False
        assert "invented_year" in row.tags.get("rejected_faults", [])
    finally:
        sync_db.close()


@pytest.mark.asyncio
async def test_empty_book_withheld_by_price_screen_refused_on_build_and_serve():
    now = datetime(2026, 3, 15, 22, 0, 0, tzinfo=timezone.utc)
    db, sync_db = _make_session()
    try:
        # 1. Empty book on both Yes and No -> withheld_price_outcome_ids_for_markets refuses both.
        _seed_market(
            sync_db,
            market_id=901,
            name="Will inflation finish above 3% in 2027?",
            probability=0.50,
            no_probability=0.50,
            metadata=_profile("economics"),
            last_updated=now,
            yes_bid=0.0,
            yes_ask=1.0,
            resolution_date=now + timedelta(days=30),
        )
        # 2. Mixed 3-outcome board: first leg is higher prob (0.50) but empty book (0.0/1.0);
        # second leg is clean (0.38 with 0.37/0.39) -> must skip the empty-book leg and pick clean leg.
        m2 = FuturesMarket(
            id=902,
            source="kalshi",
            external_id="ext-902",
            name="Who will direct the next Bond film?",
            status="open",
            volume_24h=900.0,
            market_metadata=_profile("entertainment"),
            resolution_date=now + timedelta(days=60),
            mutually_exclusive=True,
        )
        sync_db.add(m2)
        sync_db.add_all(
            [
                FuturesOutcome(
                    id=9021,
                    market_id=902,
                    external_id="out-902-1",
                    name="Director Alpha",
                    current_probability=0.50,
                    current_yes_bid=0.0,
                    current_yes_ask=1.0,
                    last_updated=now,
                ),
                FuturesOutcome(
                    id=9022,
                    market_id=902,
                    external_id="out-902-2",
                    name="Director Beta",
                    current_probability=0.38,
                    current_yes_bid=0.37,
                    current_yes_ask=0.39,
                    last_updated=now,
                ),
                FuturesOutcome(
                    id=9023,
                    market_id=902,
                    external_id="out-902-3",
                    name="Director Gamma",
                    current_probability=0.12,
                    current_yes_bid=0.11,
                    current_yes_ask=0.13,
                    last_updated=now,
                ),
            ]
        )
        sync_db.commit()

        client = _fake_client(
            lambda _m: {"prompt": "Director Beta directs the next Bond film", "sub": "Producers name the director for the next film."},
            db,
        )
        summary = await refresh_guess_rodeo_cards_bank(db, now_utc=now, client=client)
        assert summary["cards_written_new"] == 1
        saved = sync_db.scalars(select(GuessRodeoCard)).all()
        assert len(saved) == 1
        assert saved[0].market_id == 902
        assert saved[0].outcome_id == 9022

        # Seed a pre-existing active card pointing at the empty-book leg of 901 -> serve refuses it.
        sync_db.add(
            GuessRodeoCard(
                id=9901,
                market_id=901,
                outcome_id=9011,
                topic="World and money",
                prompt="Inflation finishes above 3% in 2027",
                sub="Economic forecast",
                tags={},
                active=True,
                version=1,
            )
        )
        sync_db.commit()

        payload = await load_served_rodeo_cards(db, now_utc=now, include_all=True)
        assert [c["market_id"] for c in payload["cards"]] == [902]

        # Deactivate 902 -> only 901 remains, so load_served_rodeo_cards must fail closed.
        sync_db.get(GuessRodeoCard, saved[0].id).active = False
        sync_db.commit()
        with pytest.raises(RodeoBankUnavailableError):
            await load_served_rodeo_cards(db, now_utc=now, include_all=True)
    finally:
        sync_db.close()


@pytest.mark.asyncio
async def test_unlinked_game_market_refused_even_with_future_market_commence_time():
    now = datetime(2026, 3, 15, 22, 0, 0, tzinfo=timezone.utc)
    db, sync_db = _make_session()
    try:
        # group_type="game" with event_id=None MUST fail closed even when
        # FuturesMarket.commence_time claims the game is 3 hours away (gotcha #14).
        _seed_market(
            sync_db,
            market_id=903,
            name="Chicago vs Detroit on March 15, 2026",
            probability=0.58,
            no_probability=0.42,
            metadata=_profile("sports"),
            last_updated=now,
            event_id=None,
            market_commence_time=now + timedelta(hours=3),
            resolution_date=now + timedelta(days=2),
            group_type="game",
        )
        client = _fake_client(
            lambda _m: {"prompt": "Chicago beats Detroit on March 15, 2026", "sub": "Pro basketball"},
            db,
        )
        summary = await refresh_guess_rodeo_cards_bank(db, now_utc=now, client=client)
        assert summary["cards_written_new"] == 0
        assert summary["llm_calls"] == 0

        sync_db.add(
            GuessRodeoCard(
                id=9903,
                market_id=903,
                outcome_id=9031,
                topic="Sports",
                prompt="Chicago beats Detroit on March 15, 2026",
                sub="Pro basketball",
                tags={},
                active=True,
                version=1,
            )
        )
        sync_db.commit()
        with pytest.raises(RodeoBankUnavailableError):
            await load_served_rodeo_cards(db, now_utc=now)
    finally:
        sync_db.close()


@pytest.mark.asyncio
async def test_door_drops_existing_cards_missing_order_word_or_bracketed_version():
    now = datetime(2026, 3, 15, 22, 0, 0, tzinfo=timezone.utc)
    db, sync_db = _make_session()
    try:
        # Bad card 1 (existing row from old writer): drops "first"
        _seed_market(
            sync_db,
            market_id=904,
            name="Which AI will be the first to hit 1550 on Text Arena?",
            probability=0.52,
            no_probability=0.48,
            metadata=_profile("tech"),
            last_updated=now,
            outcome_name="Gemini",
            resolution_date=now + timedelta(days=45),
        )
        # Bad card 2 (existing row from old writer): drops "Opus (5.6+)"
        _seed_market(
            sync_db,
            market_id=905,
            name="Next Claude Opus (5.6+) released by March 31, 2026?",
            probability=0.44,
            no_probability=0.56,
            metadata=_profile("tech"),
            last_updated=now,
            resolution_date=now + timedelta(days=16),
        )
        # Healthy card preserving both order word and bracketed/version specificity
        _seed_market(
            sync_db,
            market_id=906,
            name="Will Starship v3 (3+) launch first from Boca Chica on April 10, 2026?",
            probability=0.61,
            no_probability=0.39,
            metadata=_profile("tech"),
            last_updated=now,
            resolution_date=now + timedelta(days=26),
        )
        sync_db.add_all(
            [
                GuessRodeoCard(
                    id=9904,
                    market_id=904,
                    outcome_id=9041,
                    topic="Space and tech",
                    prompt="Gemini reaches a score of 1550 on Text Arena",
                    sub="AI benchmarks",
                    tags={},
                    active=True,
                    version=1,
                ),
                GuessRodeoCard(
                    id=9905,
                    market_id=905,
                    outcome_id=9051,
                    topic="Space and tech",
                    prompt="Claude AI releases its next major version by March 31, 2026",
                    sub="AI releases",
                    tags={},
                    active=True,
                    version=1,
                ),
                GuessRodeoCard(
                    id=9906,
                    market_id=906,
                    outcome_id=9061,
                    topic="Space and tech",
                    prompt="Starship v3 launches first from Boca Chica on April 10, 2026",
                    sub="Space flight",
                    tags={},
                    active=True,
                    version=1,
                ),
            ]
        )
        sync_db.commit()

        payload = await load_served_rodeo_cards(db, now_utc=now, include_all=True)
        assert [c["market_id"] for c in payload["cards"]] == [906]

        writer_prompt = bank_mod._build_writer_prompt(
            market=sync_db.get(FuturesMarket, 904),
            outcome_name="Gemini",
            topic="Space and tech",
            tags={"subtopic": "AI benchmarks"},
            now=now,
        )
        assert "Keep every word that narrows the claim" in writer_prompt
    finally:
        sync_db.close()


def test_14962_market_route_fallback_matches_format_probability_percent_table():
    """Pin fallback rounding and edge refusals against frontend/lib/probabilityDisplay.ts."""
    # Exact table mirroring formatProbabilityPercent(p) -> whole int or refused (None for <1% / >99%).
    parity_rows = [
        (0.145, 15, True),
        (0.205, 21, True),
        (0.875, 88, True),
        (0.985, 99, False),  # 99% rounds half-up cleanly, refused only by 5..95 dealable band
        (0.005, 1, False),   # 1% rounds half-up cleanly, refused only by 5..95 dealable band
        (0.004, None, False),  # <1% refused (never 0)
        (0.996, None, False),  # >99% refused (never 100)
    ]
    for idx, (prob, expected_whole, expected_dealable) in enumerate(parity_rows, start=1):
        row = {"id": idx, "probability": prob, "rendered_percent": None, "kalshi_no_bid": False}
        assert bank_mod._market_row_whole_percent(
            row, withheld_ids=set(), lone_id=None
        ) == expected_whole

        # Now run through _market_route_outcome_percents on a single-outcome open market
        # where normalize_display_probs omits rendered_percent.
        now = datetime(2026, 12, 6, 22, 0, tzinfo=timezone.utc)
        market = FuturesMarket(
            id=8000 + idx,
            source="kalshi",
            external_id=f"one-{idx}",
            name="Single-outcome market?",
            status="open",
            mutually_exclusive=True,
        )
        out = FuturesOutcome(
            id=80000 + idx,
            market_id=8000 + idx,
            external_id=f"out-{idx}",
            name="Yes",
            current_probability=prob,
            last_updated=now,
        )
        percents = bank_mod._market_route_outcome_percents(market, [out], now=now)
        if expected_dealable:
            assert percents == {int(out.id): expected_whole}
        else:
            assert percents == {}

    # Withheld, lone-quote-withheld, and kalshi_no_bid must still be refused even with valid probability.
    assert bank_mod._market_row_whole_percent(
        {"id": 10, "probability": 0.25, "rendered_percent": None, "kalshi_no_bid": False},
        withheld_ids={10},
        lone_id=None,
    ) is None
    assert bank_mod._market_row_whole_percent(
        {"id": 11, "probability": 0.25, "rendered_percent": None, "kalshi_no_bid": False},
        withheld_ids=set(),
        lone_id=11,
    ) is None
    assert bank_mod._market_row_whole_percent(
        {"id": 12, "probability": 0.25, "rendered_percent": None, "kalshi_no_bid": True},
        withheld_ids=set(),
        lone_id=None,
    ) is None


@pytest.mark.asyncio
async def test_daily_stock_cards_sync_without_llm_and_hide_on_pt_daily_edition():
    now = datetime(2026, 12, 6, 22, 0, tzinfo=timezone.utc)  # 2026-12-06 14:00 PT
    today_pt = now.astimezone(bank_mod.PT_TZ).date()
    yesterday_pt = today_pt - timedelta(days=1)
    tomorrow_pt = today_pt + timedelta(days=1)

    db, sync_db = _make_session()
    try:
        # 1. Eligible open single-outcome stock market with low volume (outside small
        #    market_scan_limit) where normalize_display_probs omits rendered_percent (#14962).
        sync_db.add_all(
            [
                FuturesMarket(
                    id=7101,
                    source="kalshi",
                    external_id="ext-7101",
                    name="Jake Paul runs for public office in 2026?",
                    status="open",
                    volume_24h=1.0,
                    resolution_date=now + timedelta(days=25),
                    mutually_exclusive=True,
                ),
                FuturesOutcome(
                    id=71011,
                    market_id=7101,
                    external_id="out-7101",
                    name="Yes",
                    current_probability=0.205,
                    last_updated=now,
                ),
            ]
        )
        # 2. Eligible open 2-sentence-sub stock market in Daily schedule
        _seed_market(
            sync_db,
            market_id=7102,
            name="Megan Thee Stallion releases a new album in 2026?",
            probability=0.145,
            no_probability=0.855,
            metadata=_profile("culture"),
            outcome_name="Megan Thee Stallion",
            last_updated=now,
            volume=500.0,
            resolution_date=now + timedelta(days=25),
        )
        # 3. Stock market rejected by door rule (decimal dollar amount in copy)
        _seed_market(
            sync_db,
            market_id=7103,
            name="New Jersey gas price?",
            probability=0.24,
            no_probability=0.76,
            metadata=None,
            outcome_name="Above 3.7000",
            last_updated=now,
            volume=500.0,
            resolution_date=now + timedelta(days=25),
        )
        # 4. Out-of-band stock market (1% < 5%)
        _seed_market(
            sync_db,
            market_id=7104,
            name="A person lands on the moon in 2026?",
            probability=0.005,
            no_probability=0.995,
            metadata=None,
            outcome_name="Yes",
            last_updated=now,
            volume=500.0,
            resolution_date=now + timedelta(days=25),
        )
        sync_db.commit()

        stock_templates = [
            {
                "market_id": 7101,
                "outcome_name": "Yes",
                "prompt": "Jake Paul announces a run for public office in 2026",
                "sub": "The year has about a month left.",
                "daily_topic": "Odd stuff",
            },
            {
                "market_id": 7102,
                "outcome_name": "Megan Thee Stallion",
                "prompt": "Megan Thee Stallion releases a new album in 2026",
                "sub": "Her last album came out in 2024. The year has about a month left.",
                "daily_topic": "Stars",
            },
            {
                "market_id": 7103,
                "outcome_name": "Above 3.7000",
                "prompt": "A gallon of gas in New Jersey costs more than $3.70 in 2026",
                "sub": "The year has about a month left.",
                "daily_topic": "Odd stuff",
            },
            {
                "market_id": 7104,
                "outcome_name": "Yes",
                "prompt": "A person lands on the moon in 2026",
                "sub": "The last people on the moon left in December 1972.",
                "daily_topic": "Odd stuff",
            },
        ]

        summary = await refresh_guess_rodeo_cards_bank(
            db,
            now_utc=now,
            client=None,
            market_scan_limit=1,
            stock_cards=stock_templates,
        )
        assert summary["stock_cards_synced"] == 2
        assert summary["llm_calls"] == 0

        synced = {
            int(c.market_id): c
            for c in sync_db.scalars(select(GuessRodeoCard)).all()
        }
        assert set(synced) == {7101, 7102}
        assert synced[7101].tags["source"] == bank_mod.DAILY_STOCK_TAG_SOURCE
        assert synced[7102].tags["source"] == bank_mod.DAILY_STOCK_TAG_SOURCE
        assert synced[7102].topic == "Screen and music"
        assert synced[7102].sub.endswith("The year has about a month left.")

        # Yesterday's edition and tomorrow's draft edition must NOT block today's stock cards.
        sync_db.add_all(
            [
                GuessDailyEdition(
                    day_pt=yesterday_pt,
                    edition_code="YST001",
                    frozen_at=now - timedelta(days=1),
                    pack_json={"cards": []},
                    source_snapshot=[{"market_id": 7101, "outcome_id": 71011}],
                ),
                GuessDailyEdition(
                    day_pt=tomorrow_pt,
                    edition_code="DRF002",
                    frozen_at=now,
                    pack_json={"status": "draft", "cards": []},
                    source_snapshot=[{"market_id": 7102, "outcome_id": 71021}],
                ),
            ]
        )
        sync_db.commit()

        served_before = await load_served_rodeo_cards(db, now_utc=now)
        assert {c["market_id"]: c["answer"] for c in served_before["cards"]} == {
            7101: 21,
            7102: 15,
        }
        assert all(c["source"] == bank_mod.DAILY_STOCK_TAG_SOURCE for c in served_before["cards"])

        # Add an active machine card on a Daily pair AND another open machine card:
        # 1) Machine card on (7101, 71011) must STILL be excluded when today's edition holds that pair.
        # 2) Default route/loader serves stock alone until cleared; include_all=True / ?all=1 serves both.
        _seed_market(
            sync_db,
            market_id=7105,
            name="Extra open market for machine clearance check?",
            probability=0.55,
            no_probability=0.45,
            metadata=_profile("tech"),
            last_updated=now,
            volume=9999.0,
            resolution_date=now + timedelta(days=25),
        )
        sync_db.add_all(
            [
                GuessDailyEdition(
                    day_pt=today_pt,
                    edition_code="TOD003",
                    frozen_at=now,
                    pack_json={"cards": []},
                    source_snapshot=[{"market_id": 7101, "outcome_id": 71011}],
                ),
                GuessRodeoCard(
                    id=79901,
                    market_id=7101,
                    outcome_id=71019,  # skipped; test exact pair below via 7103
                    topic="World and money",
                    prompt="Placeholder inactive check",
                    sub="Context",
                    tags={},
                    active=False,
                    version=1,
                ),
                GuessRodeoCard(
                    id=79905,
                    market_id=7105,
                    outcome_id=71051,
                    topic="Space and tech",
                    prompt="Extra tech milestone holds",
                    sub="Machine test card.",
                    tags={},
                    active=True,
                    version=1,
                ),
            ]
        )
        sync_db.commit()

        # Decision 782 / Call 308: default serves both stock 7102 and cleared machine card 7105.
        served_today = await load_served_rodeo_cards(db, now_utc=now)
        assert {c["market_id"]: c["source"] for c in served_today["cards"]} == {
            7102: "daily_stock",
            7105: "machine",
        }

        served_all = await load_served_rodeo_cards(db, now_utc=now, include_all=True)
        assert {c["market_id"]: c["source"] for c in served_all["cards"]} == {
            7102: "daily_stock",
            7105: "machine",
        }

        # Updating today's edition to hold machine card 7105 excludes it even under include_all=True.
        tod = sync_db.get(GuessDailyEdition, today_pt)
        tod.source_snapshot = [
            {"market_id": 7101, "outcome_id": 71011},
            {"market_id": 7105, "outcome_id": 71051},
        ]
        sync_db.commit()
        served_all_after = await load_served_rodeo_cards(db, now_utc=now, include_all=True)
        assert [c["market_id"] for c in served_all_after["cards"]] == [7102]

        # Rewording an existing stock card bumps its version (1 -> 2), while unchanged keeps 2.
        stock_templates[1] = {
            **stock_templates[1],
            "prompt": "Megan Thee Stallion puts out a new album in 2026",
            "sub": "Her last album came out in 2024.",
        }
        await refresh_guess_rodeo_cards_bank(
            db,
            now_utc=now,
            client=None,
            market_scan_limit=1,
            stock_cards=stock_templates,
        )
        assert sync_db.get(GuessRodeoCard, synced[7102].id).version == 2
        await refresh_guess_rodeo_cards_bank(
            db,
            now_utc=now,
            client=None,
            market_scan_limit=1,
            stock_cards=stock_templates,
        )
        assert sync_db.get(GuessRodeoCard, synced[7102].id).version == 2
    finally:
        sync_db.close()


@pytest.mark.asyncio
async def test_rodeo_route_default_stock_only_all_param_and_cleared_flag(monkeypatch):
    from app.main import app
    from app.services.database import get_db

    now = datetime(2026, 12, 6, 22, 0, tzinfo=timezone.utc)

    # The route reads the bank module's own clock and drops any outcome older
    # than MAX_OUTCOME_AGE (48 hours). These rows are stamped at the fixed
    # ``now`` above, so the route must be asked at that same moment, or the
    # test starts answering 503 forty-eight hours after that date (it did, at
    # 2026-12-08 22:00 UTC). Same freeze as the sibling route test above.
    class _FrozenDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return now.astimezone(tz) if tz is not None else now.replace(tzinfo=None)

    monkeypatch.setattr(bank_mod, "datetime", _FrozenDatetime)
    db, sync_db = _make_session()
    try:
        _seed_market(
            sync_db,
            market_id=7201,
            name="Stock cleared default test?",
            probability=0.35,
            no_probability=0.65,
            metadata=_profile("tech"),
            last_updated=now,
            volume=100.0,
            resolution_date=now + timedelta(days=20),
        )
        _seed_market(
            sync_db,
            market_id=7202,
            name="Machine cleared switch test?",
            probability=0.45,
            no_probability=0.55,
            metadata=_profile("tech"),
            last_updated=now,
            volume=9000.0,
            resolution_date=now + timedelta(days=20),
        )
        sync_db.add_all(
            [
                GuessRodeoCard(
                    id=72010,
                    market_id=7201,
                    outcome_id=72011,
                    topic="Space and tech",
                    prompt="Stock card shows up cleanly",
                    sub="Stock card context.",
                    tags={"source": bank_mod.DAILY_STOCK_TAG_SOURCE},
                    active=True,
                    version=1,
                ),
                GuessRodeoCard(
                    id=72020,
                    market_id=7202,
                    outcome_id=72021,
                    topic="Space and tech",
                    prompt="Machine card awaits clearance",
                    sub="Machine card context.",
                    tags={},
                    active=True,
                    version=1,
                ),
            ]
        )
        sync_db.commit()

        async def _override_get_db():
            yield db

        app.dependency_overrides[get_db] = _override_get_db
        try:
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
                r_default = await http.get("/api/guess/rodeo/cards")
                assert r_default.status_code == 200
                cards_default = r_default.json()["cards"]
                assert {c["market_id"]: c["source"] for c in cards_default} == {
                    7202: "machine",
                    7201: "daily_stock",
                }

                r_all = await http.get("/api/guess/rodeo/cards?all=1")
                assert r_all.status_code == 200
                cards_all = r_all.json()["cards"]
                assert {c["market_id"]: c["source"] for c in cards_all} == {
                    7202: "machine",
                    7201: "daily_stock",
                }

                monkeypatch.setattr(bank_mod, "RODEO_MACHINE_CARDS_CLEARED", False)
                r_un_cleared = await http.get("/api/guess/rodeo/cards")
                assert r_un_cleared.status_code == 200
                cards_un_cleared = r_un_cleared.json()["cards"]
                assert [c["market_id"] for c in cards_un_cleared] == [7201]
                assert cards_un_cleared[0]["source"] == "daily_stock"
        finally:
            app.dependency_overrides.pop(get_db, None)
    finally:
        sync_db.close()


def test_real_daily_schedule_chance_stock_loader():
    """Verify daily_schedule.json chance stock count dynamically across all scheduled days."""
    raw = json.loads(bank_mod.SCHEDULE_PATH.read_text(encoding="utf-8"))
    days = raw.get("days") or {}
    first_unscheduled = max(date.fromisoformat(dk) for dk in days) + timedelta(days=1)
    expected_keys = {
        (int(card["source"]["market_id"]), str(card["source"]["outcome_name"]).strip().lower())
        for day_key, day_obj in days.items()
        if date.fromisoformat(day_key) < first_unscheduled
        for bucket in ("step_cards", "spares")
        for step in ("easy", "medium", "hard")
        for card in (day_obj.get(bucket) or {}).get(step) or ()
        if card.get("kind") == "chance"
    }
    cards = bank_mod._load_daily_stock_chance_cards(today_pt=first_unscheduled)
    assert len(cards) == len(expected_keys) > 0
    assert all(len(c["prompt"]) <= 90 for c in cards)
    assert all(len(c["sub"]) <= 200 for c in cards)


@pytest.mark.asyncio
async def test_frozen_daily_blocks_entire_market_across_outcomes_and_returns_next_day_15001():
    """Frozen Daily blocks every outcome of its markets for stock & machine cards today (#15001)."""
    now = datetime(2026, 3, 15, 22, 0, 0, tzinfo=timezone.utc)
    today_pt = now.astimezone(bank_mod.PT_TZ).date()
    db, sync_db = _make_session()
    try:
        # Two-outcome binary market: Daily freezes "Yes" (73011), Rodeo holds stock card on "No" (73012).
        _seed_market(
            sync_db,
            market_id=7301,
            name="Will the Senate pass bill alpha in 2026?",
            probability=0.62,
            no_probability=0.38,
            metadata=_profile("politics"),
            last_updated=now,
            resolution_date=now + timedelta(days=30),
        )
        # Second binary market: Daily freezes "Yes" (73021), Rodeo holds machine card on "No" (73022).
        _seed_market(
            sync_db,
            market_id=7302,
            name="Will studio beta release sequel gamma in 2026?",
            probability=0.55,
            no_probability=0.45,
            metadata=_profile("entertainment"),
            last_updated=now,
            resolution_date=now + timedelta(days=30),
        )
        # Unrelated open stock control card so load_served_rodeo_cards still serves today.
        _seed_market(
            sync_db,
            market_id=7303,
            name="Will comet delta remain visible in 2026?",
            probability=0.44,
            no_probability=0.56,
            metadata=_profile("tech"),
            last_updated=now,
            resolution_date=now + timedelta(days=30),
        )
        sync_db.add_all(
            [
                GuessDailyEdition(
                    day_pt=today_pt,
                    edition_code="MKT150",
                    frozen_at=now,
                    pack_json={"cards": []},
                    source_snapshot=[
                        {"market_id": 7301, "outcome_id": 73011},
                        {"market_id": 7302, "outcome_id": 73021},
                    ],
                ),
                GuessRodeoCard(
                    id=73010,
                    market_id=7301,
                    outcome_id=73012,  # "No", NOT Daily's "Yes" outcome 73011
                    topic="World and money",
                    prompt="Bill alpha fails in the Senate in 2026",
                    sub="The Senate vote takes place this year.",
                    tags={"source": bank_mod.DAILY_STOCK_TAG_SOURCE},
                    active=True,
                    version=1,
                ),
                GuessRodeoCard(
                    id=73020,
                    market_id=7302,
                    outcome_id=73022,  # "No", NOT Daily's "Yes" outcome 73021
                    topic="Screen and music",
                    prompt="Studio beta skips sequel gamma in 2026",
                    sub="The release slate closes at year end.",
                    tags={},
                    active=True,
                    version=1,
                ),
                GuessRodeoCard(
                    id=73030,
                    market_id=7303,
                    outcome_id=73031,
                    topic="Space and tech",
                    prompt="Comet delta stays visible in 2026",
                    sub="Skywatchers track its orbit through the year.",
                    tags={"source": bank_mod.DAILY_STOCK_TAG_SOURCE},
                    active=True,
                    version=1,
                ),
            ]
        )
        sync_db.commit()

        served_today_all = await load_served_rodeo_cards(db, now_utc=now, include_all=True)
        assert [c["market_id"] for c in served_today_all["cards"]] == [7303]

        served_today_default = await load_served_rodeo_cards(db, now_utc=now)
        assert [c["market_id"] for c in served_today_default["cards"]] == [7303]

        # Next day (no frozen edition for tomorrow): both opposite-outcome cards return.
        next_day = now + timedelta(days=1)
        for out in sync_db.scalars(select(FuturesOutcome)).all():
            out.last_updated = next_day
        sync_db.commit()

        served_tomorrow = await load_served_rodeo_cards(db, now_utc=next_day, include_all=True)
        assert {c["market_id"]: c["outcome_id"] for c in served_tomorrow["cards"]} == {
            7301: 73012,
            7302: 73022,
            7303: 73031,
        }
    finally:
        sync_db.close()


@pytest.mark.asyncio
async def test_future_schedule_days_excluded_from_rodeo_stock_until_next_day_15001(tmp_path):
    """Future or same-day schedule days give the stock nothing until the day after (#15001)."""
    day_prev = datetime(2026, 3, 14, 20, 0, 0, tzinfo=timezone.utc)
    day_curr = datetime(2026, 3, 15, 20, 0, 0, tzinfo=timezone.utc)
    day_fut = datetime(2026, 3, 16, 20, 0, 0, tzinfo=timezone.utc)
    day_after = datetime(2026, 3, 17, 20, 0, 0, tzinfo=timezone.utc)

    schedule_file = tmp_path / "daily_schedule.json"
    schedule_file.write_text(
        json.dumps(
            {
                "days": {
                    day_prev.astimezone(bank_mod.PT_TZ).date().isoformat(): {
                        "step_cards": {
                            "easy": [
                                {
                                    "kind": "chance",
                                    "topic": "World",
                                    "prompt": "Past schedule market resolves in 2026",
                                    "context": "This market was already played yesterday.",
                                    "source": {"market_id": 7401, "outcome_name": "Yes"},
                                }
                            ]
                        }
                    },
                    day_fut.astimezone(bank_mod.PT_TZ).date().isoformat(): {
                        "step_cards": {
                            "medium": [
                                {
                                    "kind": "chance",
                                    "topic": "Stars",
                                    "prompt": "Future step market resolves in 2026",
                                    "context": "This card is scheduled for a future day.",
                                    "source": {"market_id": 7402, "outcome_name": "Yes"},
                                }
                            ]
                        },
                        "spares": {
                            "hard": [
                                {
                                    "kind": "chance",
                                    "topic": "Odd stuff",
                                    "prompt": "Future spare market resolves in 2026",
                                    "context": "This spare is scheduled for a future day.",
                                    "source": {"market_id": 7403, "outcome_name": "Yes"},
                                }
                            ]
                        },
                    },
                }
            }
        ),
        encoding="utf-8",
    )

    db, sync_db = _make_session()
    try:
        for mid, name, topic in (
            (7401, "Will past schedule market resolve in 2026?", "economics"),
            (7402, "Will future step market resolve in 2026?", "entertainment"),
            (7403, "Will future spare market resolve in 2026?", "economics"),
        ):
            _seed_market(
                sync_db,
                market_id=mid,
                name=name,
                probability=0.35,
                no_probability=0.65,
                metadata=_profile(topic),
                last_updated=day_curr,
                resolution_date=day_after + timedelta(days=30),
            )

        # Day before day_fut: only day_prev (7401) enters the bank and is served.
        summary_prev = await refresh_guess_rodeo_cards_bank(
            db, now_utc=day_curr, client=None, schedule_path=schedule_file
        )
        assert summary_prev["stock_cards_synced"] == 1
        assert [c.market_id for c in sync_db.scalars(select(GuessRodeoCard)).all()] == [7401]
        served_curr = await load_served_rodeo_cards(db, now_utc=day_curr)
        assert [c["market_id"] for c in served_curr["cards"]] == [7401]

        # On day_fut itself: day_fut's step_cards (7402) and spares (7403) STILL stay out of stock.
        for out in sync_db.scalars(select(FuturesOutcome)).all():
            out.last_updated = day_fut
        sync_db.commit()
        summary_same_day = await refresh_guess_rodeo_cards_bank(
            db, now_utc=day_fut, client=None, schedule_path=schedule_file
        )
        assert summary_same_day["stock_cards_synced"] == 1
        assert [c.market_id for c in sync_db.scalars(select(GuessRodeoCard)).all()] == [7401]
        served_same_day = await load_served_rodeo_cards(db, now_utc=day_fut)
        assert [c["market_id"] for c in served_same_day["cards"]] == [7401]

        # The day AFTER day_fut: day_fut's step_cards and spares join the stock cleanly.
        for out in sync_db.scalars(select(FuturesOutcome)).all():
            out.last_updated = day_after
        sync_db.commit()
        summary_after = await refresh_guess_rodeo_cards_bank(
            db, now_utc=day_after, client=None, schedule_path=schedule_file
        )
        assert summary_after["stock_cards_synced"] == 3
        served_after = await load_served_rodeo_cards(db, now_utc=day_after)
        assert {c["market_id"] for c in served_after["cards"]} == {7401, 7402, 7403}
    finally:
        sync_db.close()


@pytest.mark.asyncio
async def test_stock_keeps_distinct_markets_sharing_coarse_canonical_key_15008():
    """Call 181 (#15008): stock keeps distinct markets/groups sharing a coarse canonical key;

    same group_id is still deduped for stock and machine loop still enforces seen_canonical_keys.
    """
    now = datetime(2026, 3, 14, 20, 0, 0, tzinfo=timezone.utc)
    res_dt = now + timedelta(days=300)
    db, sync_db = _make_session()
    try:
        # Pair 1: distinct Grammy markets & group_ids sharing entertainment:AWARDS:championship:2027.
        _seed_market(
            sync_db,
            market_id=7501,
            name="Grammy Country Album 2027",
            probability=0.41,
            metadata=_profile("entertainment"),
            last_updated=now,
            resolution_date=res_dt,
            group_id="kalshi:KXGRAMMY-BCCA69",
            canonical_market_key="entertainment:AWARDS:championship:2027",
        )
        _seed_market(
            sync_db,
            market_id=7502,
            name="Grammy Pop Vocal Album 2027",
            probability=0.33,
            metadata=_profile("entertainment"),
            last_updated=now,
            resolution_date=res_dt,
            group_id="kalshi:KXGRAMMY-BPVA69",
            canonical_market_key="entertainment:AWARDS:championship:2027",
        )
        # Same group_id as 7501 must still be deduped in stock.
        _seed_market(
            sync_db,
            market_id=7503,
            name="Grammy Country Album Alt Market 2027",
            probability=0.52,
            metadata=_profile("entertainment"),
            last_updated=now,
            resolution_date=res_dt,
            group_id="kalshi:KXGRAMMY-BCCA69",
            canonical_market_key="entertainment:AWARDS:championship:2027",
        )
        # Pair 2: distinct Roblox markets & group_ids sharing economics::economics:2026.
        _seed_market(
            sync_db,
            market_id=7511,
            name="Roblox daily users fiscal 2026",
            probability=0.44,
            metadata=_profile("economics"),
            last_updated=now,
            resolution_date=res_dt,
            group_id="kalshi:KXRBLXA-27FEBDAU",
            canonical_market_key="economics::economics:2026",
        )
        _seed_market(
            sync_db,
            market_id=7512,
            name="Roblox hours engaged fiscal 2026",
            probability=0.29,
            metadata=_profile("economics"),
            last_updated=now,
            resolution_date=res_dt,
            group_id="kalshi:KXRBLXA-27FEBHOURS",
            canonical_market_key="economics::economics:2026",
        )
        # Non-stock machine candidates sharing one coarse key still dedup in machine loop.
        _seed_market(
            sync_db,
            market_id=7521,
            name="NBA Finals winner 2027",
            probability=0.25,
            metadata=_profile("sports"),
            last_updated=now,
            resolution_date=res_dt,
            volume=5000.0,
            group_id="kalshi:KXNBA-27-A",
            canonical_market_key="sports:NBA:championship:2027",
        )
        _seed_market(
            sync_db,
            market_id=7522,
            name="NBA Eastern Conference winner 2027",
            probability=0.38,
            metadata=_profile("sports"),
            last_updated=now,
            resolution_date=res_dt,
            volume=4000.0,
            group_id="kalshi:KXNBA-27-B",
            canonical_market_key="sports:NBA:championship:2027",
        )

        stock_cards = [
            {
                "market_id": 7501,
                "outcome_name": "Yes",
                "prompt": "Country album winner takes home the 2027 Grammy",
                "sub": "One of the music awards.",
                "daily_topic": "Stars",
            },
            {
                "market_id": 7502,
                "outcome_name": "Yes",
                "prompt": "Pop album winner takes home the 2027 Grammy",
                "sub": "Another music award.",
                "daily_topic": "Stars",
            },
            {
                "market_id": 7503,
                "outcome_name": "Yes",
                "prompt": "Duplicate group country album takes home the 2027 Grammy",
                "sub": "Same market group should be skipped.",
                "daily_topic": "Stars",
            },
            {
                "market_id": 7511,
                "outcome_name": "Yes",
                "prompt": "Roblox tops 135 million daily users for 2026",
                "sub": "Daily player count metric.",
                "daily_topic": "Odd stuff",
            },
            {
                "market_id": 7512,
                "outcome_name": "Yes",
                "prompt": "Roblox tops 125 billion hours engaged for 2026",
                "sub": "Total hours engaged metric.",
                "daily_topic": "Odd stuff",
            },
        ]

        def _respond(user_msg: str) -> dict:
            if "Eastern Conference" in user_msg:
                return {"prompt": "NBA East pick wins in 2027", "sub": "Conference market."}
            return {"prompt": "NBA Finals pick wins in 2027", "sub": "League title."}

        summary = await refresh_guess_rodeo_cards_bank(
            db,
            now_utc=now,
            client=_fake_client(_respond, db),
            stock_cards=stock_cards,
        )
        assert summary["stock_cards_synced"] == 4
        assert summary["cards_written_new"] == 1

        active_rows = sync_db.scalars(
            select(GuessRodeoCard).where(GuessRodeoCard.active.is_(True))
        ).all()
        assert {c.market_id for c in active_rows} == {7501, 7502, 7511, 7512, 7521}

        served = await load_served_rodeo_cards(db, now_utc=now)
        assert {c["market_id"] for c in served["cards"]} == {7501, 7502, 7511, 7512, 7521}
    finally:
        sync_db.close()


@pytest.mark.asyncio
async def test_load_served_rodeo_cards_passes_edition_year_and_refuses_ungrounded_year_14992():
    """Route door check passes verified odds_api edition_year while still refusing ungrounded years (#14992)."""
    now = datetime(2026, 3, 14, 20, 0, 0, tzinfo=timezone.utc)
    db, sync_db = _make_session()
    try:
        anchor_meta = {
            **_profile("sports"),
            "odds_api_current_event": {
                "scope": "current_quotes_only",
                "sport_key": "golf_the_open_championship_winner",
                "event_id": "evt-open-2027",
                "commence_time": "2027-07-15T06:00:00+00:00",
                "polled_at": now.isoformat(),
            },
        }
        _seed_market(
            sync_db,
            market_id=7601,
            source="odds_api",
            external_id="golf_the_open_championship_winner",
            name="The Open Winner",
            outcome_name="Rory McIlroy",
            probability=0.08,
            metadata=anchor_meta,
            last_updated=now,
            resolution_date=None,
        )
        bad_anchor_meta = {
            **_profile("sports"),
            "odds_api_current_event": {
                "scope": "current_quotes_only",
                "sport_key": "golf_the_open_championship_winner_other",
                "event_id": "evt-open-2027-other",
                "commence_time": "2027-07-15T06:00:00+00:00",
                "polled_at": now.isoformat(),
            },
        }
        bad_out = _seed_market(
            sync_db,
            market_id=7602,
            source="odds_api",
            external_id="golf_the_open_championship_winner_other",
            name="The Open Winner",
            outcome_name="Tommy Fleetwood",
            probability=0.06,
            metadata=bad_anchor_meta,
            last_updated=now,
            resolution_date=None,
        )

        stock_cards = [
            {
                "market_id": 7601,
                "outcome_name": "Rory McIlroy",
                "prompt": "Rory McIlroy wins the 2027 Open Championship",
                "sub": "The Open is played at St Andrews.",
                "daily_topic": "Sports",
            }
        ]
        summary = await refresh_guess_rodeo_cards_bank(
            db, now_utc=now, client=None, stock_cards=stock_cards
        )
        assert summary["stock_cards_synced"] == 1

        # Ungrounded year (2028 when market edition_year is 2027) directly active in DB must stay refused on serve.
        sync_db.add(
            GuessRodeoCard(
                market_id=7602,
                outcome_id=bad_out.id,
                prompt="Tommy Fleetwood wins the 2028 Open Championship",
                sub="The Open is played every summer.",
                topic="Sports",
                tags={"source": bank_mod.DAILY_STOCK_TAG_SOURCE},
                active=True,
                version=1,
                created_at=now,
                updated_at=now,
            )
        )
        sync_db.commit()

        served = await load_served_rodeo_cards(db, now_utc=now)
        assert [c["market_id"] for c in served["cards"]] == [7601]
        assert served["cards"][0]["answer"] == 8
    finally:
        sync_db.close()


@pytest.mark.asyncio
async def test_refresh_does_not_start_call_past_soft_limit_minus_call_timeout_and_passes_timeout():
    """Call 227 (#15160): no model call starts past soft_limit - call_timeout, and calls pass explicit timeout."""
    now = datetime(2026, 12, 8, 14, 0, 0, tzinfo=timezone.utc)
    soft_limit = getattr(bank_mod, "RODEO_REFRESH_SOFT_LIMIT_S", 120.0)
    call_timeout = getattr(bank_mod, "RODEO_WRITER_CALL_TIMEOUT_S", 45.0)
    save_reserve = getattr(bank_mod, "RODEO_REFRESH_SAVE_RESERVE_S", 10.0)
    latest_start = (
        bank_mod.rodeo_latest_call_start_s()
        if hasattr(bank_mod, "rodeo_latest_call_start_s")
        else min(90.0, soft_limit - call_timeout - save_reserve)
    )

    # Part A: clock sits at latest_start + 1 s when the writer loop begins -> no call starts.
    db, sync_db = _make_session()
    try:
        for idx, topic in enumerate(("sports", "tech"), start=1):
            _seed_market(
                sync_db,
                market_id=8100 + idx,
                name=f"Will milestone {idx} resolve before deadline?",
                probability=0.45,
                metadata=_profile(topic),
                last_updated=now - timedelta(minutes=5),
            )

        ticks = iter([100.0])
        past_gate = 100.0 + latest_start + 1.0

        def _late_mono() -> float:
            return next(ticks, past_gate)

        recorded_timeouts: list[object] = []

        class _RecordingCompletions:
            def __init__(self):
                self.calls = 0

            def create(self, **kwargs):
                self.calls += 1
                recorded_timeouts.append(kwargs.get("timeout"))
                return SimpleNamespace(
                    content=[
                        SimpleNamespace(
                            type="text",
                            text=json.dumps(
                                {
                                    "prompt": f"Outcome {self.calls} resolves cleanly",
                                    "sub": "Settlement follows official reporting.",
                                }
                            ),
                        )
                    ],
                    usage=SimpleNamespace(input_tokens=60, output_tokens=15),
                )

        late_cli = SimpleNamespace(messages=_RecordingCompletions())
        summary = await refresh_guess_rodeo_cards_bank(
            db,
            now_utc=now,
            client=late_cli,
            wall_budget_s=90.0,
            monotonic=_late_mono,
        )
        assert summary["llm_calls"] == 0
        assert late_cli.messages.calls == 0
        assert summary["terminal"] == "partial"
        assert summary["reason"] == "wall_budget:90s"
        assert verdict_for("refresh_guess_rodeo_cards", summary).verdict == PARTIAL
    finally:
        sync_db.close()

    # Part B: clock is under the gate -> model call runs and receives explicit timeout == call_timeout.
    db2, sync_db2 = _make_session()
    try:
        _seed_market(
            sync_db2,
            market_id=8110,
            name="Will milestone 10 resolve before deadline?",
            probability=0.52,
            metadata=_profile("sports"),
            last_updated=now - timedelta(minutes=5),
        )
        ok_cli = SimpleNamespace(messages=_RecordingCompletions())
        summary2 = await refresh_guess_rodeo_cards_bank(
            db2,
            now_utc=now,
            client=ok_cli,
            wall_budget_s=90.0,
            monotonic=lambda: 100.0,
        )
        assert summary2["llm_calls"] == 1
        assert bank_mod.RODEO_REFRESH_SOFT_LIMIT_S == 120.0
        assert bank_mod.RODEO_WRITER_CALL_TIMEOUT_S > 0
        assert recorded_timeouts == [bank_mod.RODEO_WRITER_CALL_TIMEOUT_S]
    finally:
        sync_db2.close()


@pytest.mark.asyncio
async def test_refresh_does_not_retry_connection_error_caused_by_soft_time_limit(monkeypatch):
    """Call 227 (#15160): connection error caused by SoftTimeLimitExceeded is never retried."""
    import anthropic
    import httpx
    from app.services import llm_request

    monkeypatch.setattr(llm_request, "_sleep", lambda _s: None)
    now = datetime(2026, 12, 8, 14, 0, 0, tzinfo=timezone.utc)
    db, sync_db = _make_session()
    try:
        for idx, topic in enumerate(("sports", "tech"), start=1):
            _seed_market(
                sync_db,
                market_id=8200 + idx,
                name=f"Will milestone {idx} beat soft limit?",
                probability=0.48,
                metadata=_profile(topic),
                last_updated=now - timedelta(minutes=5),
            )

        class _CausedBySoftLimitCompletions:
            def __init__(self):
                self.calls = 0

            def create(self, **_kwargs):
                self.calls += 1
                req = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
                raise anthropic.APIConnectionError(request=req) from SoftTimeLimitExceeded()

        soft_cli = SimpleNamespace(messages=_CausedBySoftLimitCompletions())
        summary = await refresh_guess_rodeo_cards_bank(db, now_utc=now, client=soft_cli)
        assert soft_cli.messages.calls == 1
        assert summary["llm_calls"] == 1
        assert summary["llm_errors"] == 0
        assert summary["terminal"] == "partial"
        assert summary["reason"] == "soft_time_limit"
        assert verdict_for("refresh_guess_rodeo_cards", summary).verdict == PARTIAL
    finally:
        sync_db.close()


@pytest.mark.asyncio
async def test_refresh_timeout_near_gate_never_retries_past_latest_start(monkeypatch):
    """Fable #15160 item 1: a timed-out call near the gate makes 1 attempt (max_retries=0) and never starts another past latest_start."""
    import anthropic
    import httpx
    from app.services import llm_request

    monkeypatch.setattr(llm_request, "_sleep", lambda _s: None)
    now = datetime(2026, 12, 8, 14, 0, 0, tzinfo=timezone.utc)
    db, sync_db = _make_session()
    try:
        for idx, topic in enumerate(("sports", "tech"), start=1):
            _seed_market(
                sync_db,
                market_id=8300 + idx,
                name=f"Will milestone {idx} hit timeout near gate?",
                probability=0.47,
                metadata=_profile(topic),
                last_updated=now - timedelta(minutes=5),
            )

        latest_start = (
            bank_mod.rodeo_latest_call_start_s()
            if hasattr(bank_mod, "rodeo_latest_call_start_s")
            else 65.0
        )
        call_timeout = getattr(bank_mod, "RODEO_WRITER_CALL_TIMEOUT_S", 45.0)
        clock = {"now": 100.0, "reads": 0}
        recorded_starts: list[float] = []

        def _probe_mono() -> float:
            clock["reads"] += 1
            if clock["reads"] == 2:
                clock["now"] = 100.0 + latest_start - 1.0
            return clock["now"]

        class _TimeoutOnceCompletions:
            def __init__(self):
                self.calls = 0

            def create(self, **_kwargs):
                self.calls += 1
                recorded_starts.append(clock["now"] - 100.0)
                clock["now"] += call_timeout
                req = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
                raise anthropic.APITimeoutError(request=req)

        cli = SimpleNamespace(messages=_TimeoutOnceCompletions())
        summary = await refresh_guess_rodeo_cards_bank(
            db,
            now_utc=now,
            client=cli,
            wall_budget_s=90.0,
            monotonic=_probe_mono,
        )
        assert cli.messages.calls == 1
        assert len(recorded_starts) == 1
        assert recorded_starts[0] < latest_start
        assert summary["llm_calls"] == 1
        assert summary["llm_errors"] == 1
        assert summary["terminal"] == "partial"
        assert summary["reason"] == "wall_budget:90s"
    finally:
        sync_db.close()


def test_rodeo_soft_limit_constant_matches_celery_task_and_fits_call_plus_reserve():
    """Fable #15160 items 2 & 3: constant matches task soft_time_limit and latest_start + timeout + reserve <= soft_time_limit."""
    from app.tasks import refresh_guess_rodeo_cards

    task_soft_limit = float(refresh_guess_rodeo_cards.soft_time_limit)
    assert bank_mod.RODEO_REFRESH_SOFT_LIMIT_S == task_soft_limit
    assert bank_mod.RODEO_REFRESH_SAVE_RESERVE_S >= 10.0
    latest_start = bank_mod.rodeo_latest_call_start_s()
    assert (
        latest_start
        + bank_mod.RODEO_WRITER_CALL_TIMEOUT_S
        + bank_mod.RODEO_REFRESH_SAVE_RESERVE_S
        <= task_soft_limit
    )


def test_every_test_here_that_asks_the_rodeo_route_freezes_the_bank_clock():
    """Class guard for the Dec 8 2026 red: rows stamped at a fixed date + a route on the real clock.

    Any test in this file that requests the Rodeo cards route must freeze
    ``bank_mod.datetime`` (the route's clock), or it passes only until its
    fixed date is 48 hours old and then fails on every branch at once.
    """
    import ast
    from pathlib import Path

    source = Path(__file__).read_text(encoding="utf-8")
    route = "/api/guess/" + "rodeo/cards"
    freeze = 'monkeypatch.setattr(bank_mod, "datetime"'
    unpinned = []
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        if not node.name.startswith("test_"):
            continue
        body = ast.get_source_segment(source, node) or ""
        if route in body and freeze not in body:
            unpinned.append(node.name)
    assert unpinned == []


@pytest.mark.asyncio
async def test_call378_item1_every_reader_surface_refuses_no_words_and_blanks_bad_sub(
    monkeypatch,
):
    """Call 378 #1 + Call 379 #1: Rodeo bank, link rounds, Daily pack, and examples refuse no-words."""
    from datetime import date, datetime, timezone
    from types import SimpleNamespace

    from app.utils import guess_daily, guess_examples

    now = datetime(2025, 1, 10, 18, 0, tzinfo=timezone.utc)
    bad_prompt = "~TBD~"
    bad_sub = "~TBD~"
    good_prompt = "Harbor Owls win the 2027 cup"

    good_market = SimpleNamespace(
        id=910001,
        name="Harbor Owls win 2027 cup",
        status="open",
        volume_24h=50000.0,
        sport=None,
        event_id=None,
        resolution_date=datetime(2027, 6, 1, 0, 0, tzinfo=timezone.utc),
    )
    good_outcome = SimpleNamespace(id=9100011, market_id=910001, name="Yes", current_probability=0.35)
    bad_card = SimpleNamespace(
        id=8101,
        market_id=910001,
        outcome_id=9100011,
        topic="Sports",
        prompt=bad_prompt,
        sub="Valid second line",
        active=True,
        tags={"source": "daily_stock"},
        version=1,
    )
    good_card_bad_sub = SimpleNamespace(
        id=8102,
        market_id=910001,
        outcome_id=9100011,
        topic="Sports",
        prompt=good_prompt,
        sub=bad_sub,
        active=True,
        tags={"source": "daily_stock"},
        version=1,
    )

    class _FakeDB:
        def __init__(self):
            self.step = 0

        async def execute(self, *_args, **_kwargs):
            self.step += 1
            return SimpleNamespace(all=lambda: [(bad_card, good_market), (good_card_bad_sub, good_market)])

        async def scalars(self, *_args, **_kwargs):
            self.step += 1
            if self.step == 2:
                return SimpleNamespace(all=lambda: [good_outcome])
            return SimpleNamespace(all=lambda: [])

        async def scalar(self, *_args, **_kwargs):
            return None

    async def _no_withheld(_db, _markets):
        return {910001: set()}

    monkeypatch.setattr(bank_mod, "set_committed_value", lambda obj, key, val: setattr(obj, key, val))
    monkeypatch.setattr(bank_mod, "withheld_price_outcome_ids_for_markets", _no_withheld)
    monkeypatch.setattr(bank_mod, "_market_route_outcome_percents", lambda *_a, **_kw: {9100011: 35})
    monkeypatch.setattr(bank_mod, "_blocked_daily_market_ids_today_and_ahead", lambda *_a, **_kw: _async_set())

    async def _async_set():
        return set()

    served = await bank_mod.load_served_rodeo_cards(_FakeDB(), now_utc=now, limit=20)
    assert [c["id"] for c in served["cards"]] == ["srv-8102"]
    assert served["cards"][0]["sub"] == ""

    # Daily pack card builder refuses a no-words prompt
    refusals: list[str] = []
    res_bad_daily = guess_daily.resolve_card_from_markets(
        {
            "id": "e1",
            "kind": "side",
            "topic": "Sports",
            "emoji": "🏆",
            "prompt": bad_prompt,
            "short": "Harbor Owls",
            "context": "Context line.",
            "extras": ["🏆", "🦉"],
            "source": {"market_id": 910001, "outcome_name": "Yes"},
        },
        {},
        now,
        day_seed="2025-01-10",
        refusal_reasons_out=refusals,
    )
    assert res_bad_daily is None
    assert "card_no_words:e1" in refusals

    # First-screen examples refuse a no-words clause and pick the next valid entry
    cfg = {
        "groups": [
            {
                "entries": [
                    {"market_id": 910001, "outcome": "Yes", "clause": bad_prompt},
                    {"market_id": 910001, "outcome": "Yes", "clause": "Owls win the cup"},
                ]
            },
            {"entries": [{"market_id": 910002, "outcome": "Yes", "clause": "Eagles win"}]},
            {"entries": [{"market_id": 910003, "outcome": "Yes", "clause": "Comets win"}]},
        ]
    }
    details = {
        910001: {
            "id": 910001,
            "status": "open",
            "outcomes": [{"id": 1, "name": "Yes", "probability": 0.35, "last_updated": now.isoformat()}],
        },
        910002: {
            "id": 910002,
            "status": "open",
            "outcomes": [{"id": 2, "name": "Yes", "probability": 0.45, "last_updated": now.isoformat()}],
        },
        910003: {
            "id": 910003,
            "status": "open",
            "outcomes": [{"id": 3, "name": "Yes", "probability": 0.55, "last_updated": now.isoformat()}],
        },
    }
    examples = await guess_examples.resolve_first_screen_examples(
        None,
        today_pt=date(2025, 1, 10),
        now=now,
        config=cfg,
        schedule={"days": {}},
        market_details=details,
    )
    assert len(examples) == 3
    assert examples[0]["clause"] == "Owls win the cup"


@pytest.mark.asyncio
async def test_call378_item11_rodeo_bank_excludes_today_and_scheduled_ahead_daily_markets(
    monkeypatch,
):
    """Call 378 #11: markets behind today's Daily or any scheduled day ahead are excluded; others stay."""
    from datetime import datetime, timezone
    from types import SimpleNamespace

    from app.utils import guess_daily

    now = datetime(2025, 1, 10, 18, 0, tzinfo=timezone.utc)
    fake_schedule = {
        "days": {
            "2025-01-10": {
                "step_cards": {
                    "easy": [
                        {
                            "id": "e1",
                            "kind": "versus",
                            "a": {"source": {"market_id": 920001, "outcome_name": "Yes"}},
                            "b": {"source": {"market_id": 920002, "outcome_name": "Yes"}},
                        }
                    ]
                }
            },
            "2025-01-12": {
                "spares": {
                    "hard": [
                        {
                            "id": "sh1",
                            "kind": "chance",
                            "source": {"market_id": 920003, "outcome_name": "Yes"},
                        }
                    ]
                }
            },
        }
    }
    monkeypatch.setattr(guess_daily, "load_daily_schedule", lambda *_a, **_kw: fake_schedule)

    m_today_leg_b = SimpleNamespace(
        id=920002, name="Leg B", status="open", volume_24h=1000.0, sport=None, event_id=None, resolution_date=None
    )
    m_ahead_spare = SimpleNamespace(
        id=920003, name="Ahead Spare", status="open", volume_24h=1000.0, sport=None, event_id=None, resolution_date=None
    )
    m_free = SimpleNamespace(
        id=920004,
        name="Harbor Owls win 2027 cup",
        status="open",
        volume_24h=1000.0,
        sport=None,
        event_id=None,
        resolution_date=datetime(2027, 6, 1, 0, 0, tzinfo=timezone.utc),
    )
    outcomes = [
        SimpleNamespace(id=9200021, market_id=920002, name="Yes", current_probability=0.4),
        SimpleNamespace(id=9200031, market_id=920003, name="Yes", current_probability=0.4),
        SimpleNamespace(id=9200041, market_id=920004, name="Yes", current_probability=0.4),
    ]
    c_leg_b = SimpleNamespace(
        id=8202, market_id=920002, outcome_id=9200021, topic="Sports", prompt="Harbor City wins game", sub="Sub", active=True, tags={"source": "daily_stock"}, version=1
    )
    c_ahead = SimpleNamespace(
        id=8203, market_id=920003, outcome_id=9200031, topic="Sports", prompt="Meadowlark FC wins cup", sub="Sub", active=True, tags={"source": "daily_stock"}, version=1
    )
    c_free = SimpleNamespace(
        id=8204, market_id=920004, outcome_id=9200041, topic="Sports", prompt="Harbor Owls win the 2027 cup", sub="Valid second line", active=True, tags={"source": "daily_stock"}, version=1
    )

    class _FakeDB:
        def __init__(self):
            self.scalar_calls = 0

        async def execute(self, *_args, **_kwargs):
            return SimpleNamespace(
                all=lambda: [(c_leg_b, m_today_leg_b), (c_ahead, m_ahead_spare), (c_free, m_free)],
                scalars=lambda: SimpleNamespace(all=lambda: []),
            )

        async def scalars(self, *_args, **_kwargs):
            self.scalar_calls += 1
            if self.scalar_calls == 1:
                return SimpleNamespace(all=lambda: outcomes)
            return SimpleNamespace(all=lambda: [])

        async def scalar(self, *_args, **_kwargs):
            return None

    async def _no_withheld(_db, _markets):
        return {920002: set(), 920003: set(), 920004: set()}

    monkeypatch.setattr(bank_mod, "set_committed_value", lambda obj, key, val: setattr(obj, key, val))
    monkeypatch.setattr(bank_mod, "withheld_price_outcome_ids_for_markets", _no_withheld)
    monkeypatch.setattr(bank_mod, "_market_route_outcome_percents", lambda *_a, **_kw: {9200021: 40, 9200031: 40, 9200041: 40})

    served = await bank_mod.load_served_rodeo_cards(_FakeDB(), now_utc=now, limit=20)
    assert [c["id"] for c in served["cards"]] == ["srv-8204"]
