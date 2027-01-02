"""Synthetic regression tests for #17023 production writer-guard parity.

Covers all three gaps surfaced by #17017 / #11042:
1. Rodeo card-bank admission rejects off-subject statements (``not_grounded``).
2. Rodeo ``statement_faults`` and bank admission reject whole-word ``bet`` / ``wager`` /
   ``bettors`` forms (case-insensitive) unless verbatim in official market wording.
3. Discover ``card_lines_writer`` rejects dropping a required threshold ``%`` unit on
   both 50/50 and 37/63 synthetic boards.
"""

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
from app.utils import card_lines_writer
from app.utils.guess_rodeo_bank import refresh_guess_rodeo_cards_bank
from app.utils.guess_rodeo_rules import rodeo_statement_grounding_faults, statement_faults
from scripts.evals import writer_candidate_benchmark as bench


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


def _profile(topic: str) -> dict:
    return {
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
    probability: float = 0.42,
    topic: str = "sports",
    outcome_name: str = "Yes",
    resolution_date: datetime | None = None,
    last_updated: datetime,
) -> None:
    market = FuturesMarket(
        id=market_id,
        source="kalshi",
        sport_id=None,
        external_id=f"ext-17023-{market_id}",
        name=name,
        description="Resolves on the official final result.",
        market_type="binary",
        status="open",
        market_metadata=_profile(topic),
        volume=1000.0,
        resolution_date=resolution_date,
    )
    sync_db.add(market)
    sync_db.add(
        FuturesOutcome(
            id=market_id * 10 + 1,
            market_id=market_id,
            external_id=f"out-17023-{market_id}",
            name=outcome_name,
            current_probability=probability,
            last_updated=last_updated,
        )
    )
    if outcome_name.strip().lower() == "yes":
        sync_db.add(
            FuturesOutcome(
                id=market_id * 10 + 2,
                market_id=market_id,
                external_id=f"out-17023-{market_id}-no",
                name="No",
                current_probability=round(1.0 - probability, 6),
                last_updated=last_updated,
            )
        )
    sync_db.commit()


def _fake_client(responder):
    class _FakeCompletions:
        def create(self, **kwargs):
            user_msg = kwargs["messages"][-1]["content"]
            payload = responder(user_msg)
            return SimpleNamespace(
                content=[SimpleNamespace(type="text", text=json.dumps(payload))],
                usage=SimpleNamespace(input_tokens=80, output_tokens=20),
            )

    return SimpleNamespace(messages=_FakeCompletions())


# ---------------------------------------------------------------------------
# 1. Rodeo subject / market grounding (not_grounded)
# ---------------------------------------------------------------------------


def test_rodeo_grounding_rejects_off_subject_team_and_outcome_and_accepts_grounded_forms():
    # Well-formed statement about Team A attached to Team B's market.
    assert rodeo_statement_grounding_faults(
        "The Harbor Gulls win the 2021 Coastal Series",
        "The 2021 Coastal Series settles after the final game.",
        market_name="Will the Quill Otters win the 2021 Coastal Series?",
        outcome_name="Yes",
    ) == [
        "not_grounded:missing_name:Otters",
        "not_grounded:missing_name:Quill",
    ]

    # Multi-outcome market with non-Yes/No outcome.
    assert "not_grounded:missing_name:Herons" in rodeo_statement_grounding_faults(
        "The Harbor Gulls win the 2021 Coastal Series",
        "The 2021 Coastal Series settles after the final game.",
        market_name="Who wins the 2021 Coastal Series?",
        outcome_name="Tessaly Herons",
    )
    assert (
        rodeo_statement_grounding_faults(
            "The Tessaly Herons win the 2021 Coastal Series",
            "The 2021 Coastal Series settles after the final game.",
            market_name="Who wins the 2021 Coastal Series?",
            outcome_name="Tessaly Herons",
        )
        == []
    )

    # Proper name supplied in the second line keeps grounding valid when
    # the primary statement already names part of the same entity and
    # introduces no contradictory subject.
    assert (
        rodeo_statement_grounding_faults(
            "The Otters win the 2021 Coastal Series",
            "The Quill Otters need one win.",
            market_name="Will the Quill Otters win the 2021 Coastal Series?",
            outcome_name="Yes",
        )
        == []
    )

    # Contradictory primary subject on 170231 cannot be cleared by a grounded second line.
    assert rodeo_statement_grounding_faults(
        "The Harbor Gulls win the 2021 Coastal Series",
        "The Quill Otters need to win by June 30, 2021.",
        market_name="Will the Quill Otters win the 2021 Coastal Series?",
        outcome_name="Yes",
    ) == [
        "not_grounded:missing_name:Otters",
        "not_grounded:missing_name:Quill",
    ]

    # Contradictory primary subject on 170232 cannot be cleared by a grounded second line.
    assert rodeo_statement_grounding_faults(
        "The Quill Otters win the 2021 Summit Series",
        "The Marlow Owls need to win by June 30, 2021.",
        market_name="Will the Marlow Owls win the 2021 Summit Series?",
        outcome_name="Yes",
    ) == [
        "not_grounded:missing_name:Marlow",
        "not_grounded:missing_name:Owls",
    ]

    # Partial token overlap with a contradictory foreign word still rejects.
    assert rodeo_statement_grounding_faults(
        "The Harbor Otters win the 2021 Coastal Series",
        "The Quill Otters need to win by June 30, 2021.",
        market_name="Will the Quill Otters win the 2021 Coastal Series?",
        outcome_name="Yes",
    ) == ["not_grounded:missing_name:Quill"]

    # Multi-outcome market: wrong prompt subject cannot be cleared by naming the outcome in sub.
    assert rodeo_statement_grounding_faults(
        "The Harbor Gulls win the 2021 Coastal Series",
        "Tessaly Herons need to win by June 30, 2021.",
        market_name="Who wins the 2021 Coastal Series?",
        outcome_name="Tessaly Herons",
    ) == [
        "not_grounded:missing_name:Herons",
        "not_grounded:missing_name:Tessaly",
    ]

    # Half-point count line written as its whole-number equivalent remains grounded.
    assert (
        rodeo_statement_grounding_faults(
            "Harbor Gulls and Quill Otters score at least 4 goals",
            "Both clubs play in the match.",
            market_name="Will the Harbor Gulls and Quill Otters score over 3.5 goals?",
            outcome_name="Yes",
        )
        == []
    )


@pytest.mark.asyncio
async def test_rodeo_bank_admission_rejects_contradictory_primary_subject_with_grounded_sub():
    """Checker #8253405074: grounded market_name + resolution_date sub must not clear wrong prompt."""
    now = datetime(2021, 1, 5, 22, 0, 0, tzinfo=timezone.utc)
    res_dt = datetime(2021, 6, 30, 0, 0, 0, tzinfo=timezone.utc)

    # Case 170231: wrong prompt (Harbor Gulls) + grounded sub naming Quill Otters and resolution date.
    db1, sync_db1 = _make_session()
    try:
        _seed_market(
            sync_db1,
            market_id=170231,
            name="Will the Quill Otters win the 2021 Coastal Series?",
            resolution_date=res_dt,
            last_updated=now - timedelta(minutes=10),
        )
        client_bad_170231 = _fake_client(
            lambda _msg: {
                "prompt": "The Harbor Gulls win the 2021 Coastal Series",
                "sub": "The Quill Otters need to win by June 30, 2021.",
                "sub_sources": ["market_name", "resolution_date"],
            }
        )
        summary_bad_1 = await refresh_guess_rodeo_cards_bank(
            db1, now_utc=now, client=client_bad_170231, max_per_topic=5
        )
        assert summary_bad_1["llm_rejected"] == 1
        assert summary_bad_1["cards_written_new"] == 0
        row_bad_1 = sync_db1.scalar(
            select(GuessRodeoCard).where(GuessRodeoCard.market_id == 170231)
        )
        assert row_bad_1 is not None and row_bad_1.active is False
        rejected_1 = set(row_bad_1.tags.get("rejected_faults") or [])
        assert "not_grounded:missing_name:Quill" in rejected_1
        assert "not_grounded:missing_name:Otters" in rejected_1
    finally:
        sync_db1.close()

    # Case 170232: wrong prompt (Quill Otters from 170231) + grounded sub naming Marlow Owls and resolution date.
    db2, sync_db2 = _make_session()
    try:
        _seed_market(
            sync_db2,
            market_id=170232,
            name="Will the Marlow Owls win the 2021 Summit Series?",
            resolution_date=res_dt,
            last_updated=now - timedelta(minutes=10),
        )
        client_bad_170232 = _fake_client(
            lambda _msg: {
                "prompt": "The Quill Otters win the 2021 Summit Series",
                "sub": "The Marlow Owls need to win by June 30, 2021.",
                "sub_sources": ["market_name", "resolution_date"],
            }
        )
        summary_bad_2 = await refresh_guess_rodeo_cards_bank(
            db2, now_utc=now, client=client_bad_170232, max_per_topic=5
        )
        assert summary_bad_2["llm_rejected"] == 1
        assert summary_bad_2["cards_written_new"] == 0
        row_bad_2 = sync_db2.scalar(
            select(GuessRodeoCard).where(GuessRodeoCard.market_id == 170232)
        )
        assert row_bad_2 is not None and row_bad_2.active is False
        rejected_2 = set(row_bad_2.tags.get("rejected_faults") or [])
        assert "not_grounded:missing_name:Marlow" in rejected_2
        assert "not_grounded:missing_name:Owls" in rejected_2
    finally:
        sync_db2.close()

    # Matching controls on both 170231 and 170232 with the exact same grounded sub pass.
    db3, sync_db3 = _make_session()
    try:
        _seed_market(
            sync_db3,
            market_id=170231,
            name="Will the Quill Otters win the 2021 Coastal Series?",
            resolution_date=res_dt,
            last_updated=now - timedelta(minutes=10),
        )
        client_ok_170231 = _fake_client(
            lambda _msg: {
                "prompt": "The Quill Otters win the 2021 Coastal Series",
                "sub": "The Quill Otters need to win by June 30, 2021.",
                "sub_sources": ["market_name", "resolution_date"],
            }
        )
        summary_ok_1 = await refresh_guess_rodeo_cards_bank(
            db3, now_utc=now, client=client_ok_170231, max_per_topic=5
        )
        assert summary_ok_1["cards_written_new"] == 1
        row_ok_1 = sync_db3.scalar(
            select(GuessRodeoCard).where(GuessRodeoCard.market_id == 170231)
        )
        assert row_ok_1 is not None and row_ok_1.active is True
    finally:
        sync_db3.close()

    db4, sync_db4 = _make_session()
    try:
        _seed_market(
            sync_db4,
            market_id=170232,
            name="Will the Marlow Owls win the 2021 Summit Series?",
            resolution_date=res_dt,
            last_updated=now - timedelta(minutes=10),
        )
        client_ok_170232 = _fake_client(
            lambda _msg: {
                "prompt": "The Marlow Owls win the 2021 Summit Series",
                "sub": "The Marlow Owls need to win by June 30, 2021.",
                "sub_sources": ["market_name", "resolution_date"],
            }
        )
        summary_ok_2 = await refresh_guess_rodeo_cards_bank(
            db4, now_utc=now, client=client_ok_170232, max_per_topic=5
        )
        assert summary_ok_2["cards_written_new"] == 1
        row_ok_2 = sync_db4.scalar(
            select(GuessRodeoCard).where(GuessRodeoCard.market_id == 170232)
        )
        assert row_ok_2 is not None and row_ok_2.active is True
    finally:
        sync_db4.close()


@pytest.mark.parametrize(
    "market_id, market_name, bad_prompt, sub",
    [
        (
            170231,
            "Will the Quill Otters win the 2021 Coastal Series?",
            "The Harbor Gulls win the 2021 Coastal Series over the Quill Otters",
            "The Quill Otters need to win by June 30, 2021.",
        ),
        (
            170231,
            "Will the Quill Otters win the 2021 Coastal Series?",
            "The Harbor Gulls win the 2021 Coastal Series ahead of the Quill Otters",
            "The Quill Otters need to win by June 30, 2021.",
        ),
        (
            170232,
            "Will the Marlow Owls win the 2021 Summit Series?",
            "The Quill Otters win the 2021 Summit Series over the Marlow Owls",
            "The Marlow Owls need to win by June 30, 2021.",
        ),
        (
            170232,
            "Will the Marlow Owls win the 2021 Summit Series?",
            "The Quill Otters win the 2021 Summit Series ahead of the Marlow Owls",
            "The Marlow Owls need to win by June 30, 2021.",
        ),
    ],
)
@pytest.mark.asyncio
async def test_rodeo_bank_admission_rejects_foreign_winner_appending_handed_loser(
    market_id, market_name, bad_prompt, sub
):
    """Checker #8265874205: appending 'over the <subject>' or 'ahead of the <subject>' still rejects."""
    assert any(
        f.startswith(("not_grounded:wrong_primary_subject:", "not_grounded:reversed_subject:"))
        for f in rodeo_statement_grounding_faults(
            bad_prompt, sub, market_name=market_name, outcome_name="Yes"
        )
    )
    now = datetime(2021, 1, 5, 22, 0, 0, tzinfo=timezone.utc)
    res_dt = datetime(2021, 6, 30, 0, 0, 0, tzinfo=timezone.utc)
    db, sync_db = _make_session()
    try:
        _seed_market(
            sync_db,
            market_id=market_id,
            name=market_name,
            resolution_date=res_dt,
            last_updated=now - timedelta(minutes=10),
        )
        client = _fake_client(
            lambda _msg: {
                "prompt": bad_prompt,
                "sub": sub,
                "sub_sources": ["market_name", "resolution_date"],
            }
        )
        summary = await refresh_guess_rodeo_cards_bank(db, now_utc=now, client=client, max_per_topic=5)
        assert summary["llm_rejected"] == 1
        assert summary["cards_written_new"] == 0
        row = sync_db.scalar(select(GuessRodeoCard).where(GuessRodeoCard.market_id == market_id))
        assert row is not None and row.active is False
        rejected = set(row.tags.get("rejected_faults") or [])
        assert any(
            f.startswith(("not_grounded:wrong_primary_subject:", "not_grounded:reversed_subject:"))
            for f in rejected
        )
    finally:
        sync_db.close()


@pytest.mark.parametrize(
    "market_id, market_name, matching_prompt, reversed_prompt, sub",
    [
        (
            170231,
            "Will the Quill Otters win the 2021 Coastal Series over the Harbor Gulls?",
            "The Quill Otters win the 2021 Coastal Series over the Harbor Gulls",
            "The Harbor Gulls win the 2021 Coastal Series over the Quill Otters",
            "The Quill Otters need to win by June 30, 2021.",
        ),
        (
            170232,
            "Will the Marlow Owls finish ahead of the Quill Otters in the 2021 Summit Series?",
            "The Marlow Owls finish ahead of the Quill Otters in the 2021 Summit Series",
            "The Quill Otters finish ahead of the Marlow Owls in the 2021 Summit Series",
            "The Marlow Owls need to win by June 30, 2021.",
        ),
    ],
)
@pytest.mark.asyncio
async def test_rodeo_bank_admission_rejects_role_reversal_and_accepts_matching_two_participant_control(
    market_id, market_name, matching_prompt, reversed_prompt, sub
):
    """Checker #8265874205: two-participant winner/loser reversal rejects; matching control admits."""
    assert rodeo_statement_grounding_faults(
        matching_prompt, sub, market_name=market_name, outcome_name="Yes"
    ) == []
    assert any(
        f.startswith("not_grounded:reversed_subject:")
        for f in rodeo_statement_grounding_faults(
            reversed_prompt, sub, market_name=market_name, outcome_name="Yes"
        )
    )

    now = datetime(2021, 1, 5, 22, 0, 0, tzinfo=timezone.utc)
    res_dt = datetime(2021, 6, 30, 0, 0, 0, tzinfo=timezone.utc)

    db_bad, sync_bad = _make_session()
    try:
        _seed_market(
            sync_bad,
            market_id=market_id,
            name=market_name,
            resolution_date=res_dt,
            last_updated=now - timedelta(minutes=10),
        )
        summary_bad = await refresh_guess_rodeo_cards_bank(
            db_bad,
            now_utc=now,
            client=_fake_client(
                lambda _msg: {
                    "prompt": reversed_prompt,
                    "sub": sub,
                    "sub_sources": ["market_name", "resolution_date"],
                }
            ),
            max_per_topic=5,
        )
        assert summary_bad["llm_rejected"] == 1
        assert summary_bad["cards_written_new"] == 0
        row_bad = sync_bad.scalar(select(GuessRodeoCard).where(GuessRodeoCard.market_id == market_id))
        assert row_bad is not None and row_bad.active is False
        assert any(
            f.startswith("not_grounded:reversed_subject:")
            for f in (row_bad.tags.get("rejected_faults") or [])
        )
    finally:
        sync_bad.close()

    db_ok, sync_ok = _make_session()
    try:
        _seed_market(
            sync_ok,
            market_id=market_id,
            name=market_name,
            resolution_date=res_dt,
            last_updated=now - timedelta(minutes=10),
        )
        summary_ok = await refresh_guess_rodeo_cards_bank(
            db_ok,
            now_utc=now,
            client=_fake_client(
                lambda _msg: {
                    "prompt": matching_prompt,
                    "sub": sub,
                    "sub_sources": ["market_name", "resolution_date"],
                }
            ),
            max_per_topic=5,
        )
        assert summary_ok["cards_written_new"] == 1
        row_ok = sync_ok.scalar(select(GuessRodeoCard).where(GuessRodeoCard.market_id == market_id))
        assert row_ok is not None and row_ok.active is True
    finally:
        sync_ok.close()


@pytest.mark.parametrize(
    "market_id, market_name, matching_prompt, reversed_prompt, sub",
    [
        (
            170232,
            "Will the Marlow Owls finish ahead of the Quill Otters in the 2021 Summit Series?",
            "The Marlow Owls finish above the Quill Otters in the 2021 Summit Series",
            "The Quill Otters finish above the Marlow Owls in the 2021 Summit Series",
            "The Marlow Owls need to win by June 30, 2021.",
        ),
        (
            170232,
            "Will the Marlow Owls finish ahead of the Quill Otters in the 2021 Summit Series?",
            "In the 2021 Summit Series, the Marlow Owls finish ahead of the Quill Otters",
            "In the 2021 Summit Series, the Quill Otters finish ahead of the Marlow Owls",
            "The Marlow Owls need to win by June 30, 2021.",
        ),
        (
            170232,
            "Will the Marlow Owls finish ahead of the Quill Otters in the 2021 Summit Series?",
            "The Quill Otters finish behind the Marlow Owls in the 2021 Summit Series",
            "The Marlow Owls finish behind the Quill Otters in the 2021 Summit Series",
            "The Marlow Owls need to win by June 30, 2021.",
        ),
    ],
)
@pytest.mark.asyncio
async def test_rodeo_bank_admission_handles_above_comparative_and_fronted_event_phrase(
    market_id, market_name, matching_prompt, reversed_prompt, sub
):
    """Checker #8273530077: equivalent/inverted comparatives and fronted event phrases keep role direction honest."""
    assert (
        rodeo_statement_grounding_faults(
            matching_prompt, sub, market_name=market_name, outcome_name="Yes"
        )
        == []
    )
    assert any(
        f.startswith("not_grounded:reversed_subject:")
        for f in rodeo_statement_grounding_faults(
            reversed_prompt, sub, market_name=market_name, outcome_name="Yes"
        )
    )

    now = datetime(2021, 1, 5, 22, 0, 0, tzinfo=timezone.utc)
    res_dt = datetime(2021, 6, 30, 0, 0, 0, tzinfo=timezone.utc)

    db_ok, sync_ok = _make_session()
    try:
        _seed_market(
            sync_ok,
            market_id=market_id,
            name=market_name,
            resolution_date=res_dt,
            last_updated=now - timedelta(minutes=10),
        )
        summary_ok = await refresh_guess_rodeo_cards_bank(
            db_ok,
            now_utc=now,
            client=_fake_client(
                lambda _msg: {
                    "prompt": matching_prompt,
                    "sub": sub,
                    "sub_sources": ["market_name", "resolution_date"],
                }
            ),
            max_per_topic=5,
        )
        assert summary_ok["llm_rejected"] == 0
        assert summary_ok["cards_written_new"] == 1
        row_ok = sync_ok.scalar(select(GuessRodeoCard).where(GuessRodeoCard.market_id == market_id))
        assert row_ok is not None and row_ok.active is True
    finally:
        sync_ok.close()

    db_bad, sync_bad = _make_session()
    try:
        _seed_market(
            sync_bad,
            market_id=market_id,
            name=market_name,
            resolution_date=res_dt,
            last_updated=now - timedelta(minutes=10),
        )
        summary_bad = await refresh_guess_rodeo_cards_bank(
            db_bad,
            now_utc=now,
            client=_fake_client(
                lambda _msg: {
                    "prompt": reversed_prompt,
                    "sub": sub,
                    "sub_sources": ["market_name", "resolution_date"],
                }
            ),
            max_per_topic=5,
        )
        assert summary_bad["llm_rejected"] == 1
        assert summary_bad["cards_written_new"] == 0
        row_bad = sync_bad.scalar(select(GuessRodeoCard).where(GuessRodeoCard.market_id == market_id))
        assert row_bad is not None and row_bad.active is False
        assert any(
            f.startswith("not_grounded:reversed_subject:")
            for f in (row_bad.tags.get("rejected_faults") or [])
        )
    finally:
        sync_bad.close()


@pytest.mark.asyncio
async def test_rodeo_bank_admission_rejects_off_subject_statement_and_admits_grounded_match():
    now = datetime(2021, 1, 5, 22, 0, 0, tzinfo=timezone.utc)
    res_dt = datetime(2021, 6, 30, 0, 0, 0, tzinfo=timezone.utc)
    db, sync_db = _make_session()
    try:
        _seed_market(
            sync_db,
            market_id=170231,
            name="Will the Quill Otters win the 2021 Coastal Series?",
            resolution_date=res_dt,
            last_updated=now - timedelta(minutes=10),
        )
        off_subject = _fake_client(
            lambda _msg: {
                "prompt": "The Harbor Gulls win the 2021 Coastal Series",
                "sub": "This settles by June 30, 2021.",
                "sub_sources": ["resolution_date"],
            }
        )
        summary_bad = await refresh_guess_rodeo_cards_bank(
            db, now_utc=now, client=off_subject, max_per_topic=5
        )
        assert summary_bad["llm_rejected"] == 1
        assert summary_bad["cards_written_new"] == 0
        row_bad = sync_db.scalar(
            select(GuessRodeoCard).where(GuessRodeoCard.market_id == 170231)
        )
        assert row_bad is not None and row_bad.active is False
        rejected = set(row_bad.tags.get("rejected_faults") or [])
        assert "not_grounded:missing_name:Quill" in rejected
        assert "not_grounded:missing_name:Otters" in rejected

        _seed_market(
            sync_db,
            market_id=170232,
            name="Will the Marlow Owls win the 2021 Summit Series?",
            resolution_date=res_dt,
            last_updated=now - timedelta(minutes=10),
        )
        grounded = _fake_client(
            lambda _msg: {
                "prompt": "The Marlow Owls win the 2021 Summit Series",
                "sub": "This settles by June 30, 2021.",
                "sub_sources": ["resolution_date"],
            }
        )
        summary_good = await refresh_guess_rodeo_cards_bank(
            db, now_utc=now, client=grounded, max_per_topic=5
        )
        assert summary_good["cards_written_new"] == 1
        row_good = sync_db.scalar(
            select(GuessRodeoCard).where(GuessRodeoCard.market_id == 170232)
        )
        assert row_good is not None and row_good.active is True
    finally:
        sync_db.close()


# ---------------------------------------------------------------------------
# 2. Rodeo whole-word "bet" / "wager" / "bettors" ban with verbatim excuse
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "prompt, sub, expected_fault",
    [
        ("The Harbor Gulls place a bet in the final", "Coastal Series.", "betting_word:bet"),
        ("That is a BET on the Harbor Gulls", "Coastal Series.", "betting_word:bet"),
        ("Multiple bets back the Harbor Gulls", "Coastal Series.", "betting_word:bets"),
        ("Late betting surrounds the Harbor Gulls", "Coastal Series.", "betting_word:betting"),
        ("One bettor picks the Harbor Gulls", "Coastal Series.", "betting_word:bettor"),
        ("Bettors back the Harbor Gulls", "Coastal Series.", "betting_word:bettors"),
        ("A wager surrounds the Harbor Gulls", "Coastal Series.", "betting_word:wager"),
        ("Heavy wagers hit the Harbor Gulls", "Coastal Series.", "betting_word:wagers"),
        ("Fans wagered on the Harbor Gulls", "Coastal Series.", "betting_word:wagered"),
        ("Wagering opens on the Harbor Gulls", "Coastal Series.", "betting_word:wagering"),
        ("The Harbor Gulls win the final", "Bettors watch this series closely.", "betting_word:bettors"),
        ("The Harbor Gulls win the final", "The wager settles in June.", "betting_word:wager"),
        ("The Harbor Gulls win the final", "A bold bet settles in June.", "betting_word:bet"),
    ],
)
def test_rodeo_statement_faults_rejects_bet_wager_bettors_whole_words(prompt, sub, expected_fault):
    faults = statement_faults(
        prompt,
        sub,
        market_name="Will the Harbor Gulls win the 2021 Coastal Series?",
        outcome_name="Yes",
    )
    assert expected_fault in faults


def test_rodeo_statement_faults_excuses_verbatim_market_wording_and_ordinary_words():
    assert (
        statement_faults(
            "The BET Awards name a host in 2027",
            "The ceremony settles in 2027.",
            market_name="Who hosts the BET Awards in 2027?",
            outcome_name="Yes",
        )
        == []
    )
    assert (
        statement_faults(
            "Harbor State legalizes sports betting in 2027",
            "State legislation settles in 2027.",
            market_name="Will Harbor State legalize sports betting in 2027?",
            outcome_name="Yes",
        )
        == []
    )
    # Excusing one official word never excuses a different banned word.
    assert statement_faults(
        "A wager on Harbor State sports betting in 2027",
        "State legislation settles in 2027.",
        market_name="Will Harbor State legalize sports betting in 2027?",
        outcome_name="Yes",
    ) == ["betting_word:wager"]

    # Substring / ordinary word controls stay clean.
    assert (
        statement_faults(
            "Alphabet earns a better wage between rounds",
            "Earnings settle after the quarterly report.",
            market_name="Will Alphabet post a better wage gap?",
            outcome_name="Yes",
        )
        == []
    )


@pytest.mark.asyncio
async def test_rodeo_bank_admission_blocks_bet_wager_bettors_and_allows_verbatim_bet_awards():
    now = datetime(2021, 1, 5, 22, 0, 0, tzinfo=timezone.utc)
    res_dt = datetime(2021, 6, 30, 0, 0, 0, tzinfo=timezone.utc)
    db, sync_db = _make_session()
    try:
        _seed_market(
            sync_db,
            market_id=170241,
            name="Will the Harbor Gulls win the 2021 Coastal Series?",
            resolution_date=res_dt,
            last_updated=now - timedelta(minutes=10),
        )
        _seed_market(
            sync_db,
            market_id=170242,
            name="Will the Quill Otters win the 2021 Coastal Series?",
            resolution_date=res_dt,
            last_updated=now - timedelta(minutes=10),
        )
        _seed_market(
            sync_db,
            market_id=170243,
            name="Will the BET Awards air in June 2021?",
            topic="entertainment",
            resolution_date=res_dt,
            last_updated=now - timedelta(minutes=10),
        )

        def _respond(msg: str) -> dict:
            if "Harbor Gulls" in msg:
                return {
                    "prompt": "The Harbor Gulls win the 2021 Coastal Series as a popular bet",
                    "sub": "This settles by June 30, 2021.",
                    "sub_sources": ["resolution_date"],
                }
            if "Quill Otters" in msg:
                return {
                    "prompt": "The Quill Otters win the 2021 Coastal Series",
                    "sub": "Bettors watch this settle by June 30, 2021.",
                    "sub_sources": ["resolution_date"],
                }
            return {
                "prompt": "The BET Awards air in June 2021",
                "sub": "This settles by June 30, 2021.",
                "sub_sources": ["resolution_date"],
            }

        summary = await refresh_guess_rodeo_cards_bank(
            db, now_utc=now, client=_fake_client(_respond), max_per_topic=5
        )
        assert summary["llm_rejected"] == 2
        assert summary["cards_written_new"] == 1

        row_bet = sync_db.scalar(select(GuessRodeoCard).where(GuessRodeoCard.market_id == 170241))
        row_bettors = sync_db.scalar(select(GuessRodeoCard).where(GuessRodeoCard.market_id == 170242))
        row_official = sync_db.scalar(select(GuessRodeoCard).where(GuessRodeoCard.market_id == 170243))
        assert row_bet is not None and row_bet.active is False
        assert "betting_word:bet" in (row_bet.tags.get("rejected_faults") or [])
        assert row_bettors is not None and row_bettors.active is False
        assert "betting_word:bettors" in (row_bettors.tags.get("rejected_faults") or [])
        assert row_official is not None and row_official.active is True
    finally:
        sync_db.close()


# ---------------------------------------------------------------------------
# 3. Discover card-lines writer guard: preserve required threshold % unit
# ---------------------------------------------------------------------------


def _share_board_item(yes_pct: int, market_id: int = 17025) -> dict:
    return {
        "data": {
            "id": market_id,
            "name": "Will the Marlow Owls win over 50% of their games?",
            "sport_name": "baseball",
            "market_type": "binary",
            "resolution_date": "2021-10-01",
            "top_outcomes": [
                {"name": "Yes", "rendered_percent": yes_pct},
                {"name": "No", "rendered_percent": 100 - yes_pct},
            ],
        },
        "headline": None,
        "context_summary": None,
        "reason": None,
    }


@pytest.mark.parametrize("yes_pct", [50, 37], ids=["board-50-50", "board-37-63"])
def test_card_lines_guard_rejects_dropped_percent_unit_on_50_50_and_37_63_boards(yes_pct: int):
    frozen = _share_board_item(yes_pct)
    source_title = frozen["data"]["name"]
    assert "50%" in card_lines_writer.build_card_lines_prompt(frozen)

    dropped_name, dropped_second = card_lines_writer.parse_card_lines_response(
        json.dumps({"name_line": "Marlow Owls to win over 50 games", "second_line": ""})
    )
    ok_dropped, reasons_dropped = card_lines_writer.written_title_preserves_market_facts(
        source_title, dropped_name
    )
    assert ok_dropped is False
    assert "title_percent_lost:50" in reasons_dropped
    assert "title_percent_lost:50" in card_lines_writer.validate_card_lines(
        source_title=source_title,
        name_line=dropped_name,
        second_line=dropped_second,
    )

    for written in ("50%", "50-percent", "50 per cent", "50 pct"):
        kept_name = f"Marlow Owls to win over {written} of their games"
        ok_kept, reasons_kept = card_lines_writer.written_title_preserves_market_facts(
            source_title, kept_name
        )
        assert ok_kept is True, (written, reasons_kept)
        assert (
            card_lines_writer.validate_card_lines(
                source_title=source_title,
                name_line=kept_name,
                second_line="",
            )
            == []
        )

    writer = bench.CardLinesWriter()
    if yes_pct == 37:
        assert writer.ineligible(frozen) == ""
        bad = writer.check(
            json.dumps({"name_line": "Marlow Owls to win over 50 games", "second_line": ""}),
            frozen,
            datetime(2021, 1, 5, 22, 0, 0, tzinfo=timezone.utc),
        )
        assert (bad.status, bad.faults) == ("rejected", ("title_percent_lost:50",))
        good = writer.check(
            json.dumps({"name_line": "Marlow Owls to win over 50% of their games", "second_line": ""}),
            frozen,
            datetime(2021, 1, 5, 22, 0, 0, tzinfo=timezone.utc),
        )
        assert (good.status, good.faults) == ("written", ())
    else:
        assert "50%" in writer.ineligible(frozen)


def test_card_lines_guard_rejects_dropped_decimal_percent_unit():
    source_title = "Will annual growth exceed 3.5% in 2027?"
    ok_bad, reasons_bad = card_lines_writer.written_title_preserves_market_facts(
        source_title, "Annual growth exceeds 3.5 in 2027"
    )
    assert ok_bad is False
    assert "title_percent_lost:3.5" in reasons_bad

    ok_good, reasons_good = card_lines_writer.written_title_preserves_market_facts(
        source_title, "Annual growth exceeds 3.5% in 2027"
    )
    assert ok_good is True, reasons_good
