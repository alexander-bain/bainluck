"""Tests for Call 179 Rodeo Proposer (#14919) — subject pre-screen, skip persistence, label ban, and sentence grounding."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker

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
from app.services.llm_request import MemoryBudgetLedger, set_ledger
from app.utils import guess_rodeo_bank as bank_mod
from app.utils.guess_rodeo_bank import refresh_guess_rodeo_cards_bank
from app.utils.guess_rodeo_rules import (
    ground_rodeo_sub,
    is_disallowed_rodeo_subject,
    machine_sub_faults,
    rodeo_sub_label_faults,
    statement_faults,
)


@compiles(JSONB, "sqlite")
def _compile_jsonb_sqlite(_type, compiler, **_kw):  # pragma: no cover - DDL shim
    return "JSON"


class _SyncAsyncSession:
    def __init__(self, session):
        self._session = session
        self.commits = 0

    def add(self, instance):
        self._session.add(instance)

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


def _profile(topic: str) -> dict:
    return {
        "payout_shape": "binary",
        "count_basis": "total",
        "date_basis": "publication",
        "discover_llm": {
            "schema_version": 1,
            "topic": topic,
            "subtopic": "major",
            "archetype": "race",
            "audience_scope": "broad",
            "salience_score": 4,
            "entities": ["specimen"],
            "junk_flags": [],
        }
    }


def _seed_market(
    sync_db,
    *,
    market_id: int,
    name: str,
    description: str | None = None,
    topic: str = "sports",
    last_updated: datetime,
    resolution_date: datetime | None = None,
    extra_outcomes: int = 0,
):
    m = FuturesMarket(
        id=market_id,
        source="kalshi",
        external_id=f"ext-{market_id}",
        name=name,
        description=description,
        status="open",
        volume_24h=5000.0,
        market_metadata=_profile(topic),
        resolution_date=resolution_date,
        mutually_exclusive=True,
    )
    sync_db.add(m)
    sync_db.add(
        FuturesOutcome(
            id=market_id * 10 + 1,
            market_id=market_id,
            external_id=f"out-{market_id}",
            name="Yes",
            current_probability=0.38,
            last_updated=last_updated,
        )
    )
    sync_db.add(
        FuturesOutcome(
            id=market_id * 10 + 2,
            market_id=market_id,
            external_id=f"out-{market_id}-no",
            name="No",
            current_probability=0.62,
            last_updated=last_updated,
        )
    )
    for idx in range(extra_outcomes):
        sync_db.add(
            FuturesOutcome(
                id=market_id * 10 + 3 + idx,
                market_id=market_id,
                external_id=f"out-{market_id}-{idx}",
                name=f"Contender {idx}",
                current_probability=0.10,
                last_updated=last_updated,
            )
        )
    sync_db.commit()
    return m


def _fake_client(responder, db, call_counter: list[str] | None = None):
    def _create(**kwargs):
        assert db.commits >= 1
        assert not db._session.in_transaction()
        msg = kwargs["messages"][-1]["content"]
        if call_counter is not None:
            call_counter.append(msg)
        payload = responder(msg)
        if isinstance(payload, dict) and not payload.get("skip"):
            payload = {"payout_shape": "binary", "count_basis": "total", "date_basis": "publication", **payload}
        return SimpleNamespace(
            content=[
                SimpleNamespace(
                    type="text",
                    text=json.dumps(payload),
                )
            ],
            usage=SimpleNamespace(input_tokens=120, output_tokens=45),
        )

    return SimpleNamespace(messages=SimpleNamespace(create=_create))


def test_rodeo_sub_label_faults_and_subject_screen_call_179():
    for bad_label in (
        "Soccer market outcome",
        "Award outcome",
        "Reality TV competition",
        "Box office results",
        "Potential geopolitical conflict",
        "Oscar prediction",
    ):
        assert "sub_label" in rodeo_sub_label_faults(bad_label)
        assert "sub_label" in statement_faults("Taylor Swift wins Album of the Year", bad_label)

    # Full factual sentences are allowed even when clear of label patterns.
    good_sub = "Academy members vote across all categories in March."
    assert rodeo_sub_label_faults(good_sub) == []
    assert statement_faults("Dune wins Best Picture at the Oscars", good_sub) == []

    # Disallowed subjects screened before calling model (with sports-team exemption in both directions).
    assert is_disallowed_rodeo_subject("Next Presidential Election winner") is True
    assert is_disallowed_rodeo_subject("Senate race winner") is True
    assert is_disallowed_rodeo_subject("Senate race winner", category="NHL") is True
    assert is_disallowed_rodeo_subject("US Senator re-election") is True
    assert is_disallowed_rodeo_subject("Ottawa Senators win the Stanley Cup", category="NHL") is False
    assert is_disallowed_rodeo_subject("Will the Ottawa Senators beat Boston?", category="NHL") is False
    assert is_disallowed_rodeo_subject("Ottawa Senators win the Stanley Cup") is False
    assert is_disallowed_rodeo_subject("Russia military action against EU") is True
    assert is_disallowed_rodeo_subject("Middle East ceasefire agreement") is True
    assert is_disallowed_rodeo_subject("Severe earthquake strikes region") is True
    assert is_disallowed_rodeo_subject("Carolina Hurricanes win division", category="NHL hockey") is False
    assert is_disallowed_rodeo_subject("Rory McIlroy wins the Masters") is False


def test_ground_rodeo_sub_drops_ungrounded_sentence_and_keeps_grounded_facts():
    now = datetime.now(timezone.utc).replace(microsecond=0)
    res_dt = now + timedelta(days=120)
    future_year = str(res_dt.year)
    unhanded_past_year = str(now.year - 2)
    handed = {
        "market_name": f"Does Rory McIlroy win the {future_year} Masters?",
        "outcome_name": "Yes",
        "description": "Played at Augusta National over four rounds of stroke play.",
        "resolution_date": res_dt,
        "field_size": 32,
    }

    # Sentence 1 is grounded in description & field_size; sentence 2 claims an unhanded year.
    sub_mixed = (
        "Thirty-two contenders compete at Augusta National over 4 rounds. "
        f"McIlroy last won the tournament in {unhanded_past_year}."
    )
    kept = ground_rodeo_sub(
        f"32 contenders compete at Augusta National over four rounds. McIlroy won it in {unhanded_past_year}.",
        sub_sources=[
            {"sentence": 1, "inputs": ["description", "field_size"]},
            {"sentence": 2, "inputs": ["description"]},
        ],
        handed_inputs=handed,
    )
    assert kept == "32 contenders compete at Augusta National over four rounds."

    # Memory-sourced or missing-date sentence drops completely -> card goes out with empty sub.
    dropped_all = ground_rodeo_sub(
        f"McIlroy won it in {unhanded_past_year}.",
        sub_sources=[{"sentence": 1, "input": "memory"}],
        handed_inputs=handed,
    )
    assert dropped_all == ""


@pytest.mark.asyncio
async def test_proposer_pre_screens_persists_writer_skip_turns_away_labels_with_zero_extra_calls():
    set_ledger(MemoryBudgetLedger())
    now = datetime.now(timezone.utc).replace(microsecond=0)
    res_dt = now + timedelta(days=90)
    db, sync_db = _make_session()
    try:
        # 1. Disallowed election market: never sent to model at all.
        _seed_market(
            sync_db,
            market_id=8101,
            name="Presidential Election nominee",
            topic="politics",
            last_updated=now,
            resolution_date=res_dt,
        )
        # 2. Niche/unknown subject skipped by writer itself with skip=true -> stored inactive and never retried.
        _seed_market(
            sync_db,
            market_id=8102,
            name="P vs NP proof solved cleanly",
            description="Requires peer-reviewed Clay Institute verification across 12 months.",
            topic="tech",
            last_updated=now,
            resolution_date=res_dt,
        )
        # 3. Label sub returned by writer -> turned away at door and stored inactive with sub_label.
        _seed_market(
            sync_db,
            market_id=8103,
            name="Dune Messiah leads global box office",
            description="Tracks worldwide ticket totals from opening day.",
            topic="entertainment",
            last_updated=now,
            resolution_date=res_dt,
        )
        # 4. Good subject with 1 grounded sentence + 1 ungrounded sentence -> ungrounded dropped, grounded kept.
        _seed_market(
            sync_db,
            market_id=8104,
            name="Rory McIlroy wins the Masters",
            description="Settled on the official leaderboard after 72 holes at Augusta National.",
            topic="sports",
            last_updated=now,
            resolution_date=res_dt,
            extra_outcomes=6,
        )

        # Prompt check includes Description, Field size, and Call 179 rules + existing required line.
        built_prompt = bank_mod._build_writer_prompt(
            market=sync_db.get(FuturesMarket, 8104),
            outcome_name="Yes",
            topic="Sports",
            tags={"subtopic": "golf"},
            now=now,
            outcomes_count=8,
        )
        assert "Description: Settled on the official leaderboard after 72 holes" in built_prompt
        assert "Field size: 8 outcomes" in built_prompt
        assert "Keep every word that narrows the claim" in built_prompt
        assert "sub_sources" in built_prompt

        unhanded_past_year = str(now.year - 2)
        calls: list[str] = []

        def _respond(msg: str) -> dict:
            if "P vs NP" in msg:
                return {"skip": True, "skip_reason": "Casual fan would not know subject by name"}
            if "Dune Messiah" in msg:
                return {"prompt": "Dune Messiah leads global box office", "sub": "Box office results"}
            return {
                "prompt": "Rory McIlroy wins the Masters",
                "sub": f"Settled after 72 holes at Augusta National. McIlroy won it in {unhanded_past_year}.",
                "sub_sources": [
                    {"sentence": 1, "input": "description"},
                    {"sentence": 2, "input": "description"},
                ],
            }

        client = _fake_client(_respond, db, calls)
        first = await refresh_guess_rodeo_cards_bank(db, now_utc=now, client=client)

        # Exactly 1 LLM call per queued market (3 queued, 0 added check calls); election market never called.
        assert first["llm_calls"] == 3
        assert first["llm_skipped"] == 1
        assert first["llm_rejected"] == 1
        assert first["cards_written_new"] == 1
        assert all("Presidential Election" not in m for m in calls)

        rows = {
            int(r.market_id): r for r in sync_db.scalars(select(GuessRodeoCard)).all()
        }
        assert set(rows) == {8102, 8103, 8104}
        assert rows[8102].active is False
        assert "Casual fan" in rows[8102].tags["skip_reason"]
        assert rows[8103].active is False
        assert "sub_label" in rows[8103].tags["rejected_faults"]
        assert rows[8104].active is True
        assert rows[8104].sub == "Settled after 72 holes at Augusta National."

        # Second run NEVER re-asks skipped (8102), rejected (8103), or already-active (8104) rows.
        calls.clear()
        second = await refresh_guess_rodeo_cards_bank(db, now_utc=now + timedelta(hours=1), client=client)
        assert second["llm_calls"] == 0
        assert calls == []
    finally:
        set_ledger(None)
        sync_db.close()


def test_written_number_words_checked_and_machine_sub_sentence_rule():
    # Fix 4: written number words (zero..twenty) are grounded identically to digits.
    handed_bare = {"market_name": "NCAA championship", "outcome_name": "Yes"}
    assert ground_rodeo_sub("12 teams make the playoff.", handed_inputs=handed_bare) == ""
    assert ground_rodeo_sub("Twelve teams make the playoff.", handed_inputs=handed_bare) == ""

    handed_with_12 = {
        "market_name": "NCAA championship",
        "outcome_name": "Yes",
        "description": "12 teams qualify for the bracket.",
    }
    assert (
        ground_rodeo_sub("Twelve teams make the playoff.", handed_inputs=handed_with_12)
        == "Twelve teams make the playoff."
    )

    # Fix 2: machine_sub_faults requires at least one sentence ending in `.`, keeping sub_label rules.
    assert "sub_not_sentence" in machine_sub_faults("Season outlook")
    assert "sub_label" in machine_sub_faults("Box office results.")
    assert "empty_sub" in machine_sub_faults("")
    assert machine_sub_faults("Twelve teams make the playoff.") == []


@pytest.mark.asyncio
async def test_pre_proposer_reproposal_and_door_rejections_call_179_fixes():
    set_ledger(MemoryBudgetLedger())
    now = datetime.now(timezone.utc).replace(microsecond=0)
    res_dt = now + timedelta(days=90)
    unhanded_past_year = str(now.year - 2)
    db, sync_db = _make_session()
    try:
        # 1. Pre-proposer active machine row (no proposer_version) -> re-proposed in place.
        _seed_market(
            sync_db,
            market_id=8201,
            name="Rory McIlroy wins the Masters",
            description="Settled after 72 holes at Augusta National.",
            topic="sports",
            last_updated=now,
            resolution_date=res_dt,
        )
        # 2. Pre-proposer active machine row on niche market -> skipped in place.
        _seed_market(
            sync_db,
            market_id=8202,
            name="Obscure theorem solved cleanly",
            description="Verified after review.",
            topic="tech",
            last_updated=now,
            resolution_date=res_dt,
        )
        # 3. Already-proposed machine row -> NOT re-asked.
        _seed_market(
            sync_db,
            market_id=8203,
            name="Carlos Alcaraz wins Wimbledon",
            description="Played on grass courts in London.",
            topic="sports",
            last_updated=now,
            resolution_date=res_dt,
        )
        # 4. Brand-new market whose grounded sub strips to empty -> rejected at door with ungrounded_sub.
        _seed_market(
            sync_db,
            market_id=8204,
            name="SpaceX lands Starship",
            description="Launched from Boca Chica.",
            topic="tech",
            last_updated=now,
            resolution_date=res_dt,
        )
        # 5. Brand-new market whose machine sub omits trailing period -> rejected with sub_not_sentence.
        _seed_market(
            sync_db,
            market_id=8205,
            name="Jannik Sinner wins Italian Open",
            description="Played on clay courts in Rome.",
            topic="sports",
            last_updated=now,
            resolution_date=res_dt,
        )

        sync_db.add_all(
            [
                GuessRodeoCard(
                    id=9201,
                    market_id=8201,
                    outcome_id=82011,
                    topic="Sports",
                    prompt="Rory McIlroy wins the Masters",
                    sub="Golf major",
                    tags={"subtopic": "golf"},
                    active=True,
                    version=2,
                ),
                GuessRodeoCard(
                    id=9202,
                    market_id=8202,
                    outcome_id=82021,
                    topic="Space and tech",
                    prompt="Obscure theorem is solved",
                    sub="Math frontier",
                    tags={},
                    active=True,
                    version=1,
                ),
                GuessRodeoCard(
                    id=9203,
                    market_id=8203,
                    outcome_id=82031,
                    topic="Sports",
                    prompt="Carlos Alcaraz wins Wimbledon",
                    sub="Played on grass courts in London.",
                    tags={"proposer_version": bank_mod.PROPOSER_VERSION},
                    active=True,
                    version=1,
                ),
            ]
        )
        sync_db.commit()

        # When client is None, pre-proposer active rows are NOT deactivated prematurely.
        no_cli = await refresh_guess_rodeo_cards_bank(db, now_utc=now, client=None)
        assert no_cli["cards_active"] == 3
        assert sync_db.get(GuessRodeoCard, 9201).active is True

        calls: list[str] = []

        def _respond(msg: str) -> dict:
            if "McIlroy" in msg:
                return {
                    "prompt": "Rory McIlroy wins the Masters",
                    "sub": "Settled after 72 holes at Augusta National.",
                    "sub_sources": [{"sentence": 1, "input": "description"}],
                }
            if "Obscure theorem" in msg:
                return {"skip": True, "skip_reason": "Casual fan does not know theorem"}
            if "Starship" in msg:
                return {
                    "prompt": "SpaceX lands Starship",
                    "sub": f"SpaceX first flew the rocket in {unhanded_past_year}.",
                    "sub_sources": [{"sentence": 1, "input": "description"}],
                }
            return {
                "prompt": "Jannik Sinner wins the Italian Open",
                "sub": "Played on clay courts in Rome",
                "sub_sources": [{"sentence": 1, "input": "description"}],
            }

        cli = _fake_client(_respond, db, calls)
        res = await refresh_guess_rodeo_cards_bank(db, now_utc=now, client=cli)
        assert res["llm_calls"] == 4
        assert res["llm_skipped"] == 1
        assert res["llm_rejected"] == 2
        assert res["cards_written_new"] == 1
        assert all("Alcaraz" not in c for c in calls)

        sync_db.expire_all()
        row_9201 = sync_db.get(GuessRodeoCard, 9201)
        assert row_9201 is not None and row_9201.active is True
        assert row_9201.version == 3
        assert row_9201.sub == "Settled after 72 holes at Augusta National."
        assert row_9201.tags.get("proposer_version") == bank_mod.PROPOSER_VERSION

        row_9202 = sync_db.get(GuessRodeoCard, 9202)
        assert row_9202 is not None and row_9202.active is False
        assert row_9202.version == 2
        assert row_9202.tags.get("proposer_version") == bank_mod.PROPOSER_VERSION
        assert "skip_reason" in row_9202.tags

        row_8204 = sync_db.scalar(select(GuessRodeoCard).where(GuessRodeoCard.market_id == 8204))
        assert row_8204 is not None and row_8204.active is False
        assert "ungrounded_sub" in row_8204.tags.get("rejected_faults", [])

        row_8205 = sync_db.scalar(select(GuessRodeoCard).where(GuessRodeoCard.market_id == 8205))
        assert row_8205 is not None and row_8205.active is False
        assert "sub_not_sentence" in row_8205.tags.get("rejected_faults", [])

        # Subsequent run performs ZERO LLM calls (re-proposed, skipped, rejected all remembered).
        calls.clear()
        res_again = await refresh_guess_rodeo_cards_bank(db, now_utc=now + timedelta(hours=1), client=cli)
        assert res_again["llm_calls"] == 0
    finally:
        set_ledger(None)
        sync_db.close()


@pytest.mark.asyncio
async def test_rodeo_writer_uses_strongest_model_and_anthropic_client(monkeypatch):
    from contextlib import asynccontextmanager
    from unittest.mock import AsyncMock, patch

    from app.services.llm_models import MODELS, STRONGEST_MODEL, chat_request_kwargs, default_model_for_task
    from app.tasks import guess_daily as tasks_guess_daily
    from app.utils import guess_daily_writer

    assert default_model_for_task("guess_rodeo_writer") == STRONGEST_MODEL
    kwargs = chat_request_kwargs(
        "guess_rodeo_writer",
        max_output_tokens=bank_mod.RODEO_WRITER_MAX_OUTPUT_TOKENS,
        temperature=0.1,
    )
    assert kwargs["model"] == STRONGEST_MODEL
    assert kwargs["max_tokens"] == bank_mod.RODEO_WRITER_MAX_OUTPUT_TOKENS
    assert kwargs["output_config"] == {"effort": MODELS[STRONGEST_MODEL].effort}
    assert "temperature" not in kwargs

    marker_client = object()
    captured: dict[str, object] = {}

    @asynccontextmanager
    async def _fake_session():
        yield "fake-db"

    async def _fake_refresh(db, *, now_utc, client, max_per_topic, max_new_cards):
        captured["db"] = db
        captured["client"] = client
        return {"terminal": "complete", "reason": "ok"}

    monkeypatch.setattr(guess_daily_writer, "build_writer_anthropic_client", lambda: marker_client)
    monkeypatch.setattr(tasks_guess_daily, "get_task_session", _fake_session)
    with patch("app.utils.guess_rodeo_bank.refresh_guess_rodeo_cards_bank", side_effect=_fake_refresh):
        res = await tasks_guess_daily.run_refresh_guess_rodeo_cards(
            now_utc=datetime(2025, 11, 15, 22, 0, tzinfo=timezone.utc)
        )
    assert res == {"terminal": "complete", "reason": "ok"}
    assert captured["client"] is marker_client


@pytest.mark.asyncio
async def test_rodeo_writer_degrades_cleanly_when_anthropic_key_missing(monkeypatch, caplog):
    import logging
    from contextlib import asynccontextmanager
    from unittest.mock import patch

    from app.tasks import guess_daily as tasks_guess_daily
    from app.utils import guess_daily_writer

    captured: dict[str, object] = {}

    def _raise_missing_key():
        raise RuntimeError("missing ANTHROPIC_API_KEY")

    @asynccontextmanager
    async def _fake_session():
        yield "fake-db"

    async def _fake_refresh(db, *, now_utc, client, max_per_topic, max_new_cards):
        captured["db"] = db
        captured["client"] = client
        return {"terminal": "complete", "reason": "llm_client_unavailable"}

    monkeypatch.setattr(guess_daily_writer, "build_writer_anthropic_client", _raise_missing_key)
    monkeypatch.setattr(tasks_guess_daily, "get_task_session", _fake_session)
    with caplog.at_level(logging.WARNING, logger="app.tasks.guess_daily"):
        with patch("app.utils.guess_rodeo_bank.refresh_guess_rodeo_cards_bank", side_effect=_fake_refresh):
            res = await tasks_guess_daily.run_refresh_guess_rodeo_cards(
                now_utc=datetime(2025, 11, 15, 22, 0, tzinfo=timezone.utc)
            )

    assert res == {"terminal": "complete", "reason": "llm_client_unavailable"}
    assert captured["client"] is None
    assert "Rodeo card writer Anthropic client unavailable" in caplog.text


@pytest.mark.asyncio
async def test_rodeo_task_default_arguments_pass_rule_constants_to_bank(monkeypatch):
    from contextlib import asynccontextmanager
    from unittest.mock import patch

    from app.tasks import guess_daily as tasks_guess_daily
    from app.utils import guess_daily_writer
    from app.utils.guess_rodeo_rules import (
        RODEO_MAX_NEW_CARDS_PER_RUN,
        RODEO_MAX_PER_TOPIC,
    )

    captured: dict[str, object] = {}

    @asynccontextmanager
    async def _fake_session():
        yield "fake-db"

    async def _fake_refresh(db, *, now_utc, client, max_per_topic, max_new_cards):
        captured["max_per_topic"] = max_per_topic
        captured["max_new_cards"] = max_new_cards
        return {"terminal": "complete", "reason": "ok"}

    monkeypatch.setattr(guess_daily_writer, "build_writer_anthropic_client", lambda: object())
    monkeypatch.setattr(tasks_guess_daily, "get_task_session", _fake_session)
    with patch("app.utils.guess_rodeo_bank.refresh_guess_rodeo_cards_bank", side_effect=_fake_refresh):
        res = await tasks_guess_daily.run_refresh_guess_rodeo_cards()

    assert res == {"terminal": "complete", "reason": "ok"}
    assert captured["max_new_cards"] == RODEO_MAX_NEW_CARDS_PER_RUN == 6
    assert captured["max_per_topic"] == RODEO_MAX_PER_TOPIC


@pytest.mark.asyncio
async def test_keep_pass_preserves_fault_free_old_rows_despite_overflow_uncarded_and_deactivates_faulty():
    set_ledger(MemoryBudgetLedger())
    now = datetime.now(timezone.utc).replace(microsecond=0)
    res_dt = now + timedelta(days=90)
    db, sync_db = _make_session()
    try:
        # Three high-volume uncarded sports markets fill new_by_topic["Sports"] ahead
        # of the older rows when max_per_topic=2.
        for mid, title in (
            (8301, "Alpha Club wins League Cup"),
            (8302, "Bravo FC wins League Trophy"),
            (8303, "Charlie United wins Charity Shield"),
        ):
            m = _seed_market(
                sync_db,
                market_id=mid,
                name=title,
                description=f"Played at {title} stadium.",
                topic="sports",
                last_updated=now,
                resolution_date=res_dt,
            )
            m.volume_24h = 10000.0

        # Old pre-proposer fault-free active card scanned after overflow uncarded markets.
        m_good = _seed_market(
            sync_db,
            market_id=8304,
            name="Novak Djokovic wins Australian Open",
            description="Played on hard courts in Melbourne.",
            topic="sports",
            last_updated=now,
            resolution_date=res_dt,
        )
        m_good.volume_24h = 500.0

        # Old pre-proposer faulty active card scanned after overflow uncarded markets.
        m_faulty = _seed_market(
            sync_db,
            market_id=8305,
            name="Will Novak Djokovic win Wimbledon",
            description="Played on grass courts in London.",
            topic="sports",
            last_updated=now,
            resolution_date=res_dt,
        )
        m_faulty.volume_24h = 400.0
        sync_db.commit()

        assert not statement_faults(
            "Novak Djokovic wins Australian Open",
            "Played on hard courts in Melbourne.",
            market_name=m_good.name,
            outcome_name="Yes",
        )
        assert statement_faults(
            "Will Novak Djokovic win Wimbledon?",
            "Tennis.",
            market_name=m_faulty.name,
            outcome_name="Yes",
        )

        sync_db.add_all(
            [
                GuessRodeoCard(
                    id=9304,
                    market_id=8304,
                    outcome_id=83041,
                    topic="Sports",
                    prompt="Novak Djokovic wins Australian Open",
                    sub="Played on hard courts in Melbourne.",
                    tags={"subtopic": "tennis"},
                    active=True,
                    version=1,
                ),
                GuessRodeoCard(
                    id=9305,
                    market_id=8305,
                    outcome_id=83051,
                    topic="Sports",
                    prompt="Will Novak Djokovic win Wimbledon?",
                    sub="Tennis.",
                    tags={"subtopic": "tennis"},
                    active=True,
                    version=1,
                ),
            ]
        )
        sync_db.commit()

        calls: list[str] = []

        def _respond(msg: str) -> dict:
            for name in ("Alpha Club", "Bravo FC", "Charlie United"):
                if name in msg:
                    return {
                        "prompt": f"{name} wins title",
                        "sub": f"Played at {name} stadium.",
                        "sub_sources": [{"sentence": 1, "input": "description"}],
                    }
            return {
                "prompt": "Novak Djokovic wins the Australian Open",
                "sub": "Played on hard courts in Melbourne.",
                "sub_sources": [{"sentence": 1, "input": "description"}],
            }

        cli = _fake_client(_respond, db, calls)
        res = await refresh_guess_rodeo_cards_bank(
            db, now_utc=now, client=cli, max_per_topic=2, max_new_cards=1
        )

        sync_db.expire_all()
        row_good = sync_db.get(GuessRodeoCard, 9304)
        row_faulty = sync_db.get(GuessRodeoCard, 9305)
        assert row_good is not None and row_good.active is True
        assert row_faulty is not None and row_faulty.active is False
        assert res["cards_deactivated"] >= 1
        active_sports = sync_db.scalars(
            select(GuessRodeoCard).where(
                GuessRodeoCard.active.is_(True),
                GuessRodeoCard.topic == "Sports",
            )
        ).all()
        assert len(active_sports) <= 2
    finally:
        set_ledger(None)
        sync_db.close()


@pytest.mark.asyncio
async def test_keep_pass_reactivates_swept_fault_free_rows_and_keeps_rejected_inactive():
    set_ledger(MemoryBudgetLedger())
    now = datetime.now(timezone.utc).replace(microsecond=0)
    res_dt = now + timedelta(days=90)
    db, sync_db = _make_session()
    try:
        for mid, title, desc in (
            (8401, "Scottie Scheffler wins the Masters", "Played at Augusta National."),
            (8402, "Iga Swiatek wins French Open", "Played on clay courts in Paris."),
            (8403, "Rejected Market Alpha", "Settled by official rules."),
            (8404, "Skipped Niche Market", "Settled by official rules."),
        ):
            _seed_market(
                sync_db,
                market_id=mid,
                name=title,
                description=desc,
                topic="sports",
                last_updated=now,
                resolution_date=res_dt,
            )

        sync_db.add_all(
            [
                GuessRodeoCard(
                    id=9401,
                    market_id=8401,
                    outcome_id=84011,
                    topic="Sports",
                    prompt="Scottie Scheffler wins the Masters",
                    sub="Played at Augusta National.",
                    tags={"subtopic": "golf"},
                    active=False,
                    version=1,
                ),
                GuessRodeoCard(
                    id=9402,
                    market_id=8402,
                    outcome_id=84021,
                    topic="Sports",
                    prompt="Iga Swiatek wins French Open",
                    sub="Played on clay courts in Paris.",
                    tags={"proposer_version": bank_mod.PROPOSER_VERSION},
                    active=False,
                    version=1,
                ),
                GuessRodeoCard(
                    id=9403,
                    market_id=8403,
                    outcome_id=84031,
                    topic="Sports",
                    prompt="Rejected Market Alpha",
                    sub="Settled by official rules.",
                    tags={
                        "rejected_faults": ["sub_not_sentence"],
                        "proposer_version": bank_mod.PROPOSER_VERSION,
                    },
                    active=False,
                    version=1,
                ),
                GuessRodeoCard(
                    id=9404,
                    market_id=8404,
                    outcome_id=84041,
                    topic="Sports",
                    prompt="<skipped>",
                    sub="Niche market",
                    tags={
                        "skip_reason": "niche",
                        "proposer_version": bank_mod.PROPOSER_VERSION,
                    },
                    active=False,
                    version=1,
                ),
            ]
        )
        sync_db.commit()

        res = await refresh_guess_rodeo_cards_bank(db, now_utc=now, client=None)
        assert res["cards_reactivated"] == 2
        assert res["cards_active"] == 2

        sync_db.expire_all()
        assert sync_db.get(GuessRodeoCard, 9401).active is True
        assert sync_db.get(GuessRodeoCard, 9402).active is True
        assert sync_db.get(GuessRodeoCard, 9403).active is False
        assert sync_db.get(GuessRodeoCard, 9404).active is False

        # Re-running once active does not recount already-active rows as reactivated.
        res_again = await refresh_guess_rodeo_cards_bank(
            db, now_utc=now + timedelta(minutes=5), client=None
        )
        assert res_again["cards_reactivated"] == 0
        assert res_again["cards_active"] == 2
    finally:
        set_ledger(None)
        sync_db.close()


@pytest.mark.asyncio
async def test_owner_good_machine_cards_stay_untouched_and_reactivated_without_writer(
    monkeypatch, tmp_path
):
    from app.utils import owner_card_ratings

    good_inactive_prompt = "Scheffler wins the green jacket at Augusta"
    good_active_prompt = "Jon Rahm captures the PGA Championship"
    ratings_path = tmp_path / "owner_card_ratings.json"
    ratings_path.write_text(
        json.dumps(
            {
                "rows": [
                    {"h": owner_card_ratings.owner_statement_hash(good_inactive_prompt), "v": "good"},
                    {"h": owner_card_ratings.owner_statement_hash(good_active_prompt), "v": "good"},
                ]
            }
        ),
        encoding="utf-8",
    )
    owner_card_ratings.load_owner_card_ratings_map.cache_clear()
    ratings_map = owner_card_ratings.load_owner_card_ratings_map(ratings_path)
    monkeypatch.setattr(
        bank_mod,
        "owner_card_rating_for_statement",
        lambda prompt: owner_card_ratings.owner_card_rating_for_statement(
            prompt, ratings_map=ratings_map
        ),
    )

    set_ledger(MemoryBudgetLedger())
    now = datetime.now(timezone.utc).replace(microsecond=0)
    res_dt = now + timedelta(days=90)
    db, sync_db = _make_session()
    try:
        for mid, title, desc in (
            (8501, "Scottie Scheffler wins the Masters", "Played at Augusta National."),
            (8502, "Jon Rahm wins PGA Championship", "Played in May."),
            (8503, "Rory McIlroy wins US Open", "Settled after 72 holes at Oakmont."),
        ):
            _seed_market(
                sync_db,
                market_id=mid,
                name=title,
                description=desc,
                topic="sports",
                last_updated=now,
                resolution_date=res_dt,
            )

        sync_db.add_all(
            [
                GuessRodeoCard(
                    id=9501,
                    market_id=8501,
                    outcome_id=85011,
                    topic="Sports",
                    prompt=good_inactive_prompt,
                    sub="Original hand-approved copy.",
                    tags={"subtopic": "golf"},
                    active=False,
                    version=1,
                ),
                GuessRodeoCard(
                    id=9502,
                    market_id=8502,
                    outcome_id=85021,
                    topic="Sports",
                    prompt=good_active_prompt,
                    sub="Saved owner favorite line.",
                    tags={"subtopic": "golf"},
                    active=True,
                    version=2,
                ),
                GuessRodeoCard(
                    id=9503,
                    market_id=8503,
                    outcome_id=85031,
                    topic="Sports",
                    prompt="Rory McIlroy wins US Open",
                    sub="Golf major",
                    tags={"subtopic": "golf"},
                    active=True,
                    version=1,
                ),
            ]
        )
        sync_db.commit()

        calls: list[str] = []

        def _respond(msg: str) -> dict:
            assert "McIlroy" in msg
            return {
                "prompt": "Rory McIlroy wins the US Open",
                "sub": "Settled after 72 holes at Oakmont.",
                "sub_sources": [{"sentence": 1, "input": "description"}],
            }

        cli = _fake_client(_respond, db, calls)
        res = await refresh_guess_rodeo_cards_bank(
            db, now_utc=now, client=cli, max_new_cards=6
        )

        assert res["llm_calls"] == 1
        assert res["cards_reactivated"] == 1
        assert len(calls) == 1 and "McIlroy" in calls[0]
        assert all("Scheffler" not in c and "Rahm" not in c for c in calls)

        sync_db.expire_all()
        row_9501 = sync_db.get(GuessRodeoCard, 9501)
        row_9502 = sync_db.get(GuessRodeoCard, 9502)
        row_9503 = sync_db.get(GuessRodeoCard, 9503)

        assert row_9501 is not None
        assert row_9501.active is True
        assert row_9501.prompt == good_inactive_prompt
        assert row_9501.sub == "Original hand-approved copy."
        assert row_9501.tags == {"subtopic": "golf"}
        assert row_9501.version == 1

        assert row_9502 is not None
        assert row_9502.active is True
        assert row_9502.prompt == good_active_prompt
        assert row_9502.sub == "Saved owner favorite line."
        assert row_9502.tags == {"subtopic": "golf"}
        assert row_9502.version == 2

        assert row_9503 is not None
        assert row_9503.active is True
        assert row_9503.version == 2
        assert row_9503.tags.get("proposer_version") == bank_mod.PROPOSER_VERSION
    finally:
        owner_card_ratings.load_owner_card_ratings_map.cache_clear()
        set_ledger(None)
        sync_db.close()


def _patch_temp_owner_ratings(monkeypatch, tmp_path, prompts: list[str]):
    from app.utils import owner_card_ratings

    ratings_path = tmp_path / "owner_card_ratings.json"
    ratings_path.write_text(
        json.dumps(
            {
                "rows": [
                    {"h": owner_card_ratings.owner_statement_hash(p), "v": "good"}
                    for p in prompts
                ]
            }
        ),
        encoding="utf-8",
    )
    owner_card_ratings.load_owner_card_ratings_map.cache_clear()
    ratings_map = owner_card_ratings.load_owner_card_ratings_map(ratings_path)
    monkeypatch.setattr(
        bank_mod,
        "owner_card_rating_for_statement",
        lambda prompt: owner_card_ratings.owner_card_rating_for_statement(
            prompt, ratings_map=ratings_map
        ),
    )
    return owner_card_ratings


@pytest.mark.asyncio
async def test_owner_good_survives_sibling_group_and_canonical_key_without_writer(
    monkeypatch, tmp_path
):
    good_group_prompt = "Scheffler claims another green jacket"
    good_ckey_prompt = "Alcaraz defends Wimbledon title"
    owner_card_ratings = _patch_temp_owner_ratings(
        monkeypatch, tmp_path, [good_group_prompt, good_ckey_prompt]
    )

    set_ledger(MemoryBudgetLedger())
    now = datetime.now(timezone.utc).replace(microsecond=0)
    res_dt = now + timedelta(days=90)
    db, sync_db = _make_session()
    try:
        m_sib_group = _seed_market(
            sync_db,
            market_id=8601,
            name="High-volume uncarded group sibling",
            description="Official tour rules.",
            topic="sports",
            last_updated=now,
            resolution_date=res_dt,
        )
        m_sib_group.volume_24h = 10000.0
        m_sib_group.group_id = "grp-alpha"

        m_good_group = _seed_market(
            sync_db,
            market_id=8602,
            name="Scottie Scheffler wins the Masters",
            description="Played at Augusta National.",
            topic="sports",
            last_updated=now,
            resolution_date=res_dt,
        )
        m_good_group.volume_24h = 100.0
        m_good_group.group_id = "grp-alpha"

        m_sib_ckey = _seed_market(
            sync_db,
            market_id=8603,
            name="High-volume uncarded canonical sibling",
            description="Official tournament rules.",
            topic="sports",
            last_updated=now,
            resolution_date=res_dt,
        )
        m_sib_ckey.volume_24h = 9000.0
        m_sib_ckey.canonical_market_key = "ckey-beta"

        m_good_ckey = _seed_market(
            sync_db,
            market_id=8604,
            name="Carlos Alcaraz wins Wimbledon",
            description="Played in London.",
            topic="sports",
            last_updated=now,
            resolution_date=res_dt,
        )
        m_good_ckey.volume_24h = 100.0
        m_good_ckey.canonical_market_key = "ckey-beta"

        sync_db.add_all(
            [
                GuessRodeoCard(
                    id=9602,
                    market_id=8602,
                    outcome_id=86021,
                    topic="Sports",
                    prompt=good_group_prompt,
                    sub="Played at Augusta National.",
                    tags={"proposer_version": bank_mod.PROPOSER_VERSION},
                    active=True,
                    version=1,
                ),
                GuessRodeoCard(
                    id=9604,
                    market_id=8604,
                    outcome_id=86041,
                    topic="Sports",
                    prompt=good_ckey_prompt,
                    sub="Played in London.",
                    tags={"proposer_version": bank_mod.PROPOSER_VERSION},
                    active=True,
                    version=1,
                ),
            ]
        )
        sync_db.commit()

        calls: list[str] = []
        cli = _fake_client(
            lambda msg: {
                "prompt": "Unexpected sibling write",
                "sub": "Should never reach writer.",
                "sub_sources": [{"sentence": 1, "input": "description"}],
            },
            db,
            calls,
        )
        res = await refresh_guess_rodeo_cards_bank(
            db, now_utc=now, client=cli, max_new_cards=6
        )

        assert res["llm_calls"] == 0
        assert res["owner_good_kept"] == 2
        assert calls == []
        sync_db.expire_all()
        assert sync_db.get(GuessRodeoCard, 9602).active is True
        assert sync_db.get(GuessRodeoCard, 9604).active is True
    finally:
        owner_card_ratings.load_owner_card_ratings_map.cache_clear()
        set_ledger(None)
        sync_db.close()


@pytest.mark.asyncio
async def test_owner_good_survives_scan_edge_and_deactivates_only_when_market_not_open(
    monkeypatch, tmp_path
):
    p_open_active = "Lando Norris captures championship crown"
    p_open_off = "Oscar Piastri finishes season on top"
    p_settled = "Retired event owner good card"
    owner_card_ratings = _patch_temp_owner_ratings(
        monkeypatch, tmp_path, [p_open_active, p_open_off, p_settled]
    )

    set_ledger(MemoryBudgetLedger())
    now = datetime.now(timezone.utc).replace(microsecond=0)
    res_dt = now + timedelta(days=90)
    db, sync_db = _make_session()
    try:
        for mid, title in ((8701, "Alpha Head Market"), (8702, "Bravo Head Market")):
            m = _seed_market(
                sync_db,
                market_id=mid,
                name=title,
                description="High-volume head market.",
                topic="sports",
                last_updated=now,
                resolution_date=res_dt,
            )
            m.volume_24h = 10000.0

        for mid, title, vol in (
            (8703, "Lando Norris wins F1 title", 50.0),
            (8704, "Oscar Piastri wins F1 title", 40.0),
        ):
            m = _seed_market(
                sync_db,
                market_id=mid,
                name=title,
                description="Formula 1 championship.",
                topic="sports",
                last_updated=now,
                resolution_date=res_dt,
            )
            m.volume_24h = vol

        m_settled = _seed_market(
            sync_db,
            market_id=8705,
            name="Settled Race Event",
            description="Already finished.",
            topic="sports",
            last_updated=now,
            resolution_date=res_dt,
        )
        m_settled.status = "settled"

        sync_db.add_all(
            [
                GuessRodeoCard(
                    id=9703,
                    market_id=8703,
                    outcome_id=87031,
                    topic="Sports",
                    prompt=p_open_active,
                    sub="Formula 1 championship.",
                    tags={},
                    active=True,
                    version=1,
                ),
                GuessRodeoCard(
                    id=9704,
                    market_id=8704,
                    outcome_id=87041,
                    topic="Sports",
                    prompt=p_open_off,
                    sub="Formula 1 championship.",
                    tags={},
                    active=False,
                    version=1,
                ),
                GuessRodeoCard(
                    id=9705,
                    market_id=8705,
                    outcome_id=87051,
                    topic="Sports",
                    prompt=p_settled,
                    sub="Already finished.",
                    tags={},
                    active=True,
                    version=1,
                ),
            ]
        )
        sync_db.commit()

        res = await refresh_guess_rodeo_cards_bank(
            db, now_utc=now, client=None, market_scan_limit=2
        )

        assert res["owner_good_kept"] == 2
        assert res["owner_good_reactivated"] == 1
        assert res["cards_reactivated"] == 1
        assert res["cards_deactivated_by_reason"]["market_not_open"] == 1
        assert sum(res["cards_deactivated_by_reason"].values()) == res["cards_deactivated"]

        sync_db.expire_all()
        assert sync_db.get(GuessRodeoCard, 9703).active is True
        assert sync_db.get(GuessRodeoCard, 9704).active is True
        assert sync_db.get(GuessRodeoCard, 9705).active is False
    finally:
        owner_card_ratings.load_owner_card_ratings_map.cache_clear()
        set_ledger(None)
        sync_db.close()


@pytest.mark.asyncio
async def test_owner_good_survives_full_topic_and_out_of_range_percent_while_route_hides_it(
    monkeypatch, tmp_path
):
    p_good_in_range = "Tiger Woods makes the Masters cut"
    p_good_out_range = "Longshot rookie wears the green jacket"
    owner_card_ratings = _patch_temp_owner_ratings(
        monkeypatch, tmp_path, [p_good_in_range, p_good_out_range]
    )

    set_ledger(MemoryBudgetLedger())
    now = datetime.now(timezone.utc).replace(microsecond=0)
    res_dt = now + timedelta(days=90)
    db, sync_db = _make_session()
    try:
        m_unrated = _seed_market(
            sync_db,
            market_id=8801,
            name="Unrated Sports Event",
            description="Official match rules.",
            topic="sports",
            last_updated=now,
            resolution_date=res_dt,
        )
        m_unrated.volume_24h = 5000.0

        m_in = _seed_market(
            sync_db,
            market_id=8802,
            name="Tiger Woods makes Masters cut",
            description="Played at Augusta National.",
            topic="sports",
            last_updated=now,
            resolution_date=res_dt,
        )
        m_in.volume_24h = 100.0

        m_out = _seed_market(
            sync_db,
            market_id=8803,
            name="Longshot rookie wins Masters",
            description="Played at Augusta National.",
            topic="sports",
            last_updated=now,
            resolution_date=res_dt,
        )
        m_out.volume_24h = 100.0
        for out in sync_db.scalars(
            select(FuturesOutcome).where(FuturesOutcome.market_id == 8803)
        ).all():
            out.current_probability = 0.02 if out.name == "Yes" else 0.98

        sync_db.add_all(
            [
                GuessRodeoCard(
                    id=9801,
                    market_id=8801,
                    outcome_id=88011,
                    topic="Sports",
                    prompt="Unrated Sports Event occurs",
                    sub="Official match rules.",
                    tags={"proposer_version": bank_mod.PROPOSER_VERSION},
                    active=True,
                    version=1,
                ),
                GuessRodeoCard(
                    id=9802,
                    market_id=8802,
                    outcome_id=88021,
                    topic="Sports",
                    prompt=p_good_in_range,
                    sub="Played at Augusta National.",
                    tags={},
                    active=True,
                    version=1,
                ),
                GuessRodeoCard(
                    id=9803,
                    market_id=8803,
                    outcome_id=88031,
                    topic="Sports",
                    prompt=p_good_out_range,
                    sub="Played at Augusta National.",
                    tags={},
                    active=True,
                    version=1,
                ),
            ]
        )
        sync_db.commit()

        res = await refresh_guess_rodeo_cards_bank(
            db, now_utc=now, client=None, max_per_topic=1
        )

        assert res["owner_good_kept"] == 2
        assert res["cards_deactivated_by_reason"]["topic_full"] == 1
        assert res["cards_deactivated"] == 1

        sync_db.expire_all()
        assert sync_db.get(GuessRodeoCard, 9802).active is True
        assert sync_db.get(GuessRodeoCard, 9803).active is True
        assert sync_db.get(GuessRodeoCard, 9801).active is False

        served = await bank_mod.load_served_rodeo_cards(
            db, now_utc=now, include_all=False
        )
        served_ids = {int(c["card_id"]) for c in served["cards"]}
        assert 9802 in served_ids
        assert 9803 not in served_ids
    finally:
        owner_card_ratings.load_owner_card_ratings_map.cache_clear()
        set_ledger(None)
        sync_db.close()


@pytest.mark.asyncio
async def test_existing_unrated_fault_free_card_holds_group_ahead_of_uncarded_sibling():
    set_ledger(MemoryBudgetLedger())
    now = datetime.now(timezone.utc).replace(microsecond=0)
    res_dt = now + timedelta(days=90)
    db, sync_db = _make_session()
    try:
        m_sib_group = _seed_market(
            sync_db,
            market_id=8901,
            name="Higher-volume uncarded group rival",
            description="Official league rules.",
            topic="sports",
            last_updated=now,
            resolution_date=res_dt,
        )
        m_sib_group.volume_24h = 10000.0
        m_sib_group.group_id = "grp-unrated"

        m_old_group = _seed_market(
            sync_db,
            market_id=8903,
            name="Boston Bruins win Stanley Cup Finals",
            description="Official league rules.",
            topic="sports",
            last_updated=now,
            resolution_date=res_dt,
        )
        m_old_group.volume_24h = 100.0
        m_old_group.group_id = "grp-unrated"

        m_sib_ckey = _seed_market(
            sync_db,
            market_id=8902,
            name="Higher-volume uncarded canonical rival",
            description="Official tour rules.",
            topic="sports",
            last_updated=now,
            resolution_date=res_dt,
        )
        m_sib_ckey.volume_24h = 9000.0
        m_sib_ckey.canonical_market_key = "ckey-unrated"

        m_old_ckey = _seed_market(
            sync_db,
            market_id=8904,
            name="Iga Swiatek reaches the quarterfinals",
            description="Official tour rules.",
            topic="sports",
            last_updated=now,
            resolution_date=res_dt,
        )
        m_old_ckey.volume_24h = 100.0
        m_old_ckey.canonical_market_key = "ckey-unrated"

        sync_db.add_all(
            [
                GuessRodeoCard(
                    id=9903,
                    market_id=8903,
                    outcome_id=89031,
                    topic="Sports",
                    prompt="Boston Bruins win the Stanley Cup Finals",
                    sub="Official league rules.",
                    tags={"proposer_version": bank_mod.PROPOSER_VERSION},
                    active=True,
                    version=1,
                ),
                GuessRodeoCard(
                    id=9904,
                    market_id=8904,
                    outcome_id=89041,
                    topic="Sports",
                    prompt="Iga Swiatek reaches the quarterfinals",
                    sub="Official tour rules.",
                    tags={"proposer_version": bank_mod.PROPOSER_VERSION},
                    active=True,
                    version=1,
                ),
            ]
        )
        sync_db.commit()
        assert not statement_faults(
            "Boston Bruins win the Stanley Cup Finals",
            "Official league rules.",
            market_name=m_old_group.name,
            outcome_name="Yes",
        )
        assert not bank_mod.statement_market_faults(
            "Boston Bruins win the Stanley Cup Finals",
            market_name=m_old_group.name,
            outcome_name="Yes",
        )

        calls: list[str] = []
        cli = _fake_client(
            lambda msg: {
                "prompt": "Unexpected rival card",
                "sub": "Should never reach writer.",
                "sub_sources": [{"sentence": 1, "input": "description"}],
            },
            db,
            calls,
        )
        res = await refresh_guess_rodeo_cards_bank(
            db, now_utc=now, client=cli, max_new_cards=6
        )

        assert res["llm_calls"] == 0
        assert calls == []
        sync_db.expire_all()
        assert sync_db.get(GuessRodeoCard, 9903).active is True
        assert sync_db.get(GuessRodeoCard, 9904).active is True
    finally:
        set_ledger(None)
        sync_db.close()


@pytest.mark.asyncio
async def test_deactivation_reasons_breakdown_covers_all_six_buckets():
    set_ledger(MemoryBudgetLedger())
    now = datetime.now(timezone.utc).replace(microsecond=0)
    res_dt = now + timedelta(days=90)
    db, sync_db = _make_session()
    try:
        # Winner that takes the 1 Sports slot AND group "grp-dupe".
        m_keep = _seed_market(
            sync_db,
            market_id=8950,
            name="Winner takes topic and group",
            description="Official league rules.",
            topic="sports",
            last_updated=now,
            resolution_date=res_dt,
        )
        m_keep.volume_24h = 5000.0
        m_keep.group_id = "grp-dupe"

        # 1. fault (statement fault in existing marked card)
        m_fault = _seed_market(
            sync_db,
            market_id=8951,
            name="Faulty sports card",
            description="Official rules.",
            topic="sports",
            last_updated=now,
            resolution_date=res_dt,
        )
        m_fault.volume_24h = 4000.0

        # 2. group_or_key_taken (loses grp-dupe to higher-volume m_keep)
        m_grp = _seed_market(
            sync_db,
            market_id=8952,
            name="Lower-volume dupe group card",
            description="Official league rules.",
            topic="sports",
            last_updated=now,
            resolution_date=res_dt,
        )
        m_grp.volume_24h = 3000.0
        m_grp.group_id = "grp-dupe"

        # 3. no_dealable_outcome (Yes/No outside dealable range 0.02/0.98)
        m_no_deal = _seed_market(
            sync_db,
            market_id=8953,
            name="Extreme odds open market",
            description="Official rules.",
            topic="sports",
            last_updated=now,
            resolution_date=res_dt,
        )
        m_no_deal.volume_24h = 2000.0
        for out in sync_db.scalars(
            select(FuturesOutcome).where(FuturesOutcome.market_id == 8953)
        ).all():
            out.current_probability = 0.02 if out.name == "Yes" else 0.98

        # 4. topic_full (Sports already filled by m_keep when max_per_topic=1)
        m_full = _seed_market(
            sync_db,
            market_id=8954,
            name="Topic full clean card",
            description="Official rules.",
            topic="sports",
            last_updated=now,
            resolution_date=res_dt,
        )
        m_full.volume_24h = 1000.0

        # 5. not_scanned (open market beyond market_scan_limit=5)
        m_unscanned = _seed_market(
            sync_db,
            market_id=8955,
            name="Unscanned open market",
            description="Official rules.",
            topic="sports",
            last_updated=now,
            resolution_date=res_dt,
        )
        m_unscanned.volume_24h = 10.0

        # 6. market_not_open (settled market)
        m_closed = _seed_market(
            sync_db,
            market_id=8956,
            name="Settled market card",
            description="Already settled.",
            topic="sports",
            last_updated=now,
            resolution_date=res_dt,
        )
        m_closed.status = "settled"

        # 7. live_or_settling_soon in market loop (resolving inside RODEO_NEXT_RUN_WINDOW)
        m_soon = _seed_market(
            sync_db,
            market_id=8957,
            name="Match starting very soon",
            description="Official rules.",
            topic="sports",
            last_updated=now,
            resolution_date=now + timedelta(minutes=30),
        )
        m_soon.volume_24h = 500.0

        sync_db.add_all(
            [
                GuessRodeoCard(
                    id=9950,
                    market_id=8950,
                    outcome_id=89501,
                    topic="Sports",
                    prompt="Real Madrid wins Champions League",
                    sub="Official league rules.",
                    tags={"proposer_version": bank_mod.PROPOSER_VERSION},
                    active=True,
                    version=1,
                ),
                GuessRodeoCard(
                    id=9951,
                    market_id=8951,
                    outcome_id=89511,
                    topic="Sports",
                    prompt="Will Bayern win?",
                    sub="Short.",
                    tags={"proposer_version": bank_mod.PROPOSER_VERSION},
                    active=True,
                    version=1,
                ),
                GuessRodeoCard(
                    id=9952,
                    market_id=8952,
                    outcome_id=89521,
                    topic="Sports",
                    prompt="Arsenal wins the Premier League",
                    sub="Official league rules.",
                    tags={"proposer_version": bank_mod.PROPOSER_VERSION},
                    active=True,
                    version=1,
                ),
                GuessRodeoCard(
                    id=9953,
                    market_id=8953,
                    outcome_id=89531,
                    topic="Sports",
                    prompt="Extreme longshot pulls an upset",
                    sub="Official rules.",
                    tags={"proposer_version": bank_mod.PROPOSER_VERSION},
                    active=True,
                    version=1,
                ),
                GuessRodeoCard(
                    id=9954,
                    market_id=8954,
                    outcome_id=89541,
                    topic="Sports",
                    prompt="Inter Milan wins Serie A",
                    sub="Official rules.",
                    tags={"proposer_version": bank_mod.PROPOSER_VERSION},
                    active=True,
                    version=1,
                ),
                GuessRodeoCard(
                    id=9955,
                    market_id=8955,
                    outcome_id=89551,
                    topic="Sports",
                    prompt="Unscanned team wins cup",
                    sub="Official rules.",
                    tags={"proposer_version": bank_mod.PROPOSER_VERSION},
                    active=True,
                    version=1,
                ),
                GuessRodeoCard(
                    id=9956,
                    market_id=8956,
                    outcome_id=89561,
                    topic="Sports",
                    prompt="Settled match winner",
                    sub="Already settled.",
                    tags={"proposer_version": bank_mod.PROPOSER_VERSION},
                    active=True,
                    version=1,
                ),
                GuessRodeoCard(
                    id=9957,
                    market_id=8957,
                    outcome_id=89571,
                    topic="Sports",
                    prompt="Match starts inside next run window",
                    sub="Official rules.",
                    tags={"proposer_version": bank_mod.PROPOSER_VERSION},
                    active=True,
                    version=1,
                ),
            ]
        )
        sync_db.commit()

        res = await refresh_guess_rodeo_cards_bank(
            db,
            now_utc=now,
            client=None,
            max_per_topic=1,
            market_scan_limit=6,
        )

        assert res["cards_deactivated"] == 7
        assert res["cards_deactivated_by_reason"] == {
            "fault": 1,
            "group_or_key_taken": 1,
            "not_scanned": 1,
            "no_dealable_outcome": 1,
            "live_or_settling_soon": 1,
            "topic_full": 1,
            "market_not_open": 1,
            "thumbs_down_outnumber_up": 0,
        }
    finally:
        set_ledger(None)
        sync_db.close()


@pytest.mark.asyncio
async def test_owner_good_switches_off_when_live_or_settling_soon_and_returns_when_window_clears(
    monkeypatch, tmp_path
):
    p_good = "Max Verstappen wins the Monaco Grand Prix"
    owner_card_ratings = _patch_temp_owner_ratings(monkeypatch, tmp_path, [p_good])

    set_ledger(MemoryBudgetLedger())
    now = datetime.now(timezone.utc).replace(microsecond=0)
    db, sync_db = _make_session()
    try:
        m_good = _seed_market(
            sync_db,
            market_id=8961,
            name="Max Verstappen wins Monaco GP",
            description="Official race rules.",
            topic="sports",
            last_updated=now,
            resolution_date=now + timedelta(minutes=30),
        )
        m_good.volume_24h = 200.0

        sync_db.add(Sport(id=1, key="soccer_epl", name="EPL", group="Soccer"))
        ev_soon = Event(
            id=89620,
            sport_id=1,
            external_id="ev-89620",
            home_team_name="Home FC",
            away_team_name="Away FC",
            commence_time=now + timedelta(minutes=15),
            status="upcoming",
        )
        sync_db.add(ev_soon)
        m_unrated_live = _seed_market(
            sync_db,
            market_id=8962,
            name="Home FC wins EPL title",
            description="Official league rules.",
            topic="sports",
            last_updated=now,
            resolution_date=now + timedelta(days=90),
        )
        m_unrated_live.event_id = ev_soon.id
        m_unrated_live.volume_24h = 100.0

        sync_db.add_all(
            [
                GuessRodeoCard(
                    id=9961,
                    market_id=8961,
                    outcome_id=89611,
                    topic="Sports",
                    prompt=p_good,
                    sub="Official race rules.",
                    tags={"subtopic": "f1"},
                    active=True,
                    version=3,
                ),
                GuessRodeoCard(
                    id=9962,
                    market_id=8962,
                    outcome_id=89621,
                    topic="Sports",
                    prompt="Home FC wins EPL title",
                    sub="Official league rules.",
                    tags={"proposer_version": bank_mod.PROPOSER_VERSION},
                    active=True,
                    version=1,
                ),
            ]
        )
        sync_db.commit()

        calls: list[str] = []
        cli = _fake_client(
            lambda msg: {
                "prompt": "Should not run",
                "sub": "Should not run.",
                "sub_sources": [{"sentence": 1, "input": "description"}],
            },
            db,
            calls,
        )
        res_off = await refresh_guess_rodeo_cards_bank(
            db, now_utc=now, client=cli, max_new_cards=6
        )
        assert res_off["llm_calls"] == 0
        assert calls == []
        assert res_off["owner_good_kept"] == 0
        assert res_off["cards_deactivated"] == 2
        assert res_off["cards_deactivated_by_reason"]["live_or_settling_soon"] == 2

        sync_db.expire_all()
        row_9961 = sync_db.get(GuessRodeoCard, 9961)
        assert row_9961 is not None
        assert row_9961.active is False
        assert row_9961.prompt == p_good
        assert row_9961.sub == "Official race rules."
        assert row_9961.tags == {"subtopic": "f1"}
        assert row_9961.version == 3
        assert sync_db.get(GuessRodeoCard, 9962).active is False

        # Once the market leaves RODEO_NEXT_RUN_WINDOW, the owner-good card comes back on untouched.
        m_good_reloaded = sync_db.get(FuturesMarket, 8961)
        m_good_reloaded.resolution_date = now + timedelta(days=30)
        sync_db.commit()

        res_back = await refresh_guess_rodeo_cards_bank(
            db, now_utc=now, client=cli, max_new_cards=6
        )
        assert res_back["llm_calls"] == 0
        assert calls == []
        assert res_back["owner_good_kept"] == 1
        assert res_back["owner_good_reactivated"] == 1
        assert res_back["cards_reactivated"] == 1

        sync_db.expire_all()
        row_9961_back = sync_db.get(GuessRodeoCard, 9961)
        assert row_9961_back is not None
        assert row_9961_back.active is True
        assert row_9961_back.prompt == p_good
        assert row_9961_back.sub == "Official race rules."
        assert row_9961_back.tags == {"subtopic": "f1"}
        assert row_9961_back.version == 3
    finally:
        owner_card_ratings.load_owner_card_ratings_map.cache_clear()
        set_ledger(None)
        sync_db.close()
