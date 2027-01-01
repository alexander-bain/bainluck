"""Guard tests for Call 319 (#15141) & Decision 789: fourth 'great' owner grade."""

from __future__ import annotations

import json
import re
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from sqlalchemy import create_engine
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker

from app.models.models import (
    Base,
    Event,
    FuturesMarket,
    FuturesOddsSnapshot,
    FuturesOutcome,
    GuessCardRating,
    GuessDailyEdition,
    GuessRodeoCard,
    Sport,
    Team,
)
from app.utils import guess_rodeo_bank as bank_mod
from app.utils import owner_card_ratings as ocr
from app.utils.guess_card_quality import Answer, CardScore, SetScore
from app.utils.guess_card_quality_reports import read_set_reports, score_log_lines, statement_hash
from app.utils.guess_quality import build_guess_quality_table
from app.utils.guess_ratings_digest import format_digest_markdown, summarize_guess_quality_ratings
from scripts.evals import guess_daily_eval_runner as eval_runner
from scripts.evals.guess_card_quality import render_score
from scripts.evals.guess_cards_report import render_dimensions, render_table
from scripts.evals.owner_card_ratings import (
    TASTE_REASONS,
    agreement_with_owner,
    load_owner_ratings,
    owner_good,
    owner_great,
    ratings_by_hash,
)


@compiles(JSONB, "sqlite")
def _compile_jsonb_sqlite(_type, compiler, **_kw):  # pragma: no cover - DDL shim
    return "JSON"


_RODEO_TABLES = [
    Sport.__table__,
    Event.__table__,
    Team.__table__,
    FuturesMarket.__table__,
    FuturesOutcome.__table__,
    FuturesOddsSnapshot.__table__,
    GuessDailyEdition.__table__,
    GuessRodeoCard.__table__,
    GuessCardRating.__table__,
]

NOW = datetime(2025, 1, 15, 18, 0, 0, tzinfo=timezone.utc)


class _SyncAsyncSession:
    def __init__(self, session):
        self._session = session

    def add(self, instance):
        self._session.add(instance)

    def add_all(self, instances):
        self._session.add_all(instances)

    def in_transaction(self):
        return self._session.in_transaction()

    async def commit(self):
        self._session.commit()

    async def rollback(self):
        self._session.rollback()

    async def execute(self, statement, params=None):
        return self._session.execute(statement, params or {})

    async def scalar(self, statement):
        return self._session.scalar(statement)

    async def scalars(self, statement):
        return self._session.scalars(statement)


def _setup_rodeo_db():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine, tables=_RODEO_TABLES)
    maker = sessionmaker(bind=engine, expire_on_commit=False)
    sync_db = maker()
    return engine, _SyncAsyncSession(sync_db), sync_db


def _statement(index: int) -> str:
    return f"Lantern Owls win the fictional trophy {index}"


def _rating_row(statement: str, *, verdict: str, src: str = "hand", topic: str = "Sports", why=()):
    return {
        "h": statement_hash(statement),
        "src": src,
        "topic": topic,
        "v": verdict,
        "why": list(why),
    }


def _make_set(count: int) -> SetScore:
    return SetScore(
        day=date(2024, 8, 2),
        rubric_version="guess-card-quality/v2",
        counted_questions=(),
        cards=tuple(
            CardScore(str(i), "easy", None, {}, None, card={"prompt": _statement(i)})
            for i in range(count)
        ),
        percent=None,
        pass_rates={"unique_subject": {"yes": count, "answered": count, "percent": 100}},
    )


def test_three_value_file_reads_unchanged(tmp_path):
    rows = [
        _rating_row(_statement(i), verdict=("good" if i < 7 else ("meh" if i < 9 else "bad")))
        for i in range(10)
    ]
    path = tmp_path / "three_value_ratings.json"
    path.write_text(json.dumps({"version": "owner-card-ratings/v1", "rows": rows}), encoding="utf-8")

    ocr.load_owner_card_ratings_map.cache_clear()
    try:
        server_map = ocr.load_owner_card_ratings_map(path)
    finally:
        ocr.load_owner_card_ratings_map.cache_clear()

    assert set(server_map.values()) == {"good", "meh", "bad"}
    eval_ratings = load_owner_ratings(path)
    score = _make_set(10)
    logs = list(score_log_lines("fictitious set", score, brief_revision="made-up"))
    reports = read_set_reports(logs)

    rendered_score = render_score(score, owner_ratings=eval_ratings)
    rendered_table = render_table(reports, owner_ratings=eval_ratings)
    rendered_dims = render_dimensions(reports, owner_ratings=eval_ratings)

    assert rendered_score.splitlines()[0] == "owner good 70.0% (7/10 rated good)"
    assert "owner great" not in rendered_score
    assert "owner great" not in rendered_table
    assert "owner great" not in rendered_dims
    assert rendered_table.splitlines()[4] == "| owner good | 70.0% (7/10 rated good) |"

    grades = ocr.summarize_owner_card_grades(rows)
    assert grades["has_great"] is False
    assert grades["overall"]["great"] == 0
    assert grades["overall"]["share_great"] == 0.0


@pytest.mark.asyncio
async def test_great_accepted_by_readers_evals_and_served_rodeo_bank(tmp_path, monkeypatch):
    p_great = "Lantern Owls claim the fictional crown"
    p_bad = "Silver Herons finish last in heat"
    rows = [
        _rating_row(p_great, verdict="great", src="rodeo_machine", topic="Sports"),
        _rating_row(p_bad, verdict="bad", src="rodeo_machine", topic="Sports", why=["boring"]),
        *(_rating_row(_statement(i), verdict="good", src="hand") for i in range(8)),
    ]
    # Duplicate hash checks strictness ordering: great beats nothing lower; good < great.
    dup_rows = [
        _rating_row(p_great, verdict="great", src="rodeo_machine", topic="Sports"),
        _rating_row(p_great, verdict="good", src="rodeo_machine", topic="Sports"),
    ]
    dup_path = tmp_path / "dup.json"
    dup_path.write_text(json.dumps({"version": "owner-card-ratings/v1", "rows": dup_rows}), encoding="utf-8")
    ocr.load_owner_card_ratings_map.cache_clear()
    try:
        assert ocr.load_owner_card_ratings_map(dup_path)[ocr.owner_statement_hash(p_great)] == "good"
    finally:
        ocr.load_owner_card_ratings_map.cache_clear()

    eval_ratings = ratings_by_hash(rows)
    hashes = [row["h"] for row in rows]
    good_res = owner_good(hashes, eval_ratings)
    great_res = owner_great(hashes, eval_ratings)
    assert good_res is not None and good_res.overall["yes"] == 9
    assert great_res is not None and great_res.overall["yes"] == 1
    assert eval_runner._owner_row_expected_labels(rows[0], tuple(TASTE_REASONS)) == {
        q: True for q in TASTE_REASONS
    }

    answers = {
        row["h"]: {k: Answer(row["v"] == "great" or row["v"] == "good", "Made-up") for k in TASTE_REASONS}
        for row in rows
    }
    agree = agreement_with_owner(answers, ratings=eval_ratings, joined=hashes)
    assert agree["worth_guessing"].owner_yes == 9

    engine, db, s = _setup_rodeo_db()
    res_date = NOW + timedelta(days=30)
    s.add(Sport(id=1, key="basketball_nba", name="NBA"))
    s.add(
        FuturesMarket(
            id=501,
            source="kalshi",
            external_id="KX-501",
            name="Lantern Owls Crown",
            status="open",
            market_tier=1,
            llm_sport_category="Sports",
            resolution_date=res_date,
            volume_24h=100.0,
            mutually_exclusive=True,
        )
    )
    s.add_all(
        [
            FuturesOutcome(id=5001, market_id=501, external_id="O-1", name="Yes", current_probability=0.4, last_updated=NOW),
            FuturesOutcome(id=5002, market_id=501, external_id="O-2", name="No", current_probability=0.6, last_updated=NOW),
        ]
    )
    s.add(
        GuessRodeoCard(
            id=10,
            market_id=501,
            outcome_id=5001,
            prompt=p_great,
            sub="Concludes next month.",
            topic="Sports",
            tags={"source": "machine", "proposer_version": 1},
            active=True,
            version=1,
            created_at=NOW,
            updated_at=NOW,
        )
    )
    s.commit()

    monkeypatch.setattr(ocr, "load_owner_card_ratings_map", lambda: {ocr.owner_statement_hash(p_great): "great"})
    monkeypatch.setattr(bank_mod, "RODEO_MACHINE_CARDS_CLEARED", False)
    assert bank_mod._is_owner_good_machine_row(s.get(GuessRodeoCard, 10)) is True
    served = await bank_mod.load_served_rodeo_cards(db, now_utc=NOW, limit=20)
    assert [c["prompt"] for c in served["cards"]] == [p_great]
    engine.dispose()


@pytest.mark.asyncio
async def test_great_outranks_good_in_writer_feedback_and_picker(tmp_path):
    assert bank_mod.OWNER_GREAT_WEIGHT > 1

    good_prompt = "Mapleton Owls win division alpha"
    great_prompt = "Ashport Foxes win division beta"
    mixed_good_prompt = "Cedar Wolves mix good"
    mixed_great_prompt = "Cedar Ravens mix great"

    cards = [
        SimpleNamespace(id=1, topic="Sports", prompt=good_prompt, tags={"archetype": "a_kind", "subtopic": "sub_good"}),
        SimpleNamespace(id=2, topic="Sports", prompt=great_prompt, tags={"archetype": "z_kind", "subtopic": "sub_great"}),
        SimpleNamespace(id=3, topic="Stars", prompt=mixed_good_prompt, tags={"archetype": "mix_good", "subtopic": "star_a"}),
        SimpleNamespace(id=4, topic="Stars", prompt=mixed_great_prompt, tags={"archetype": "mix_great", "subtopic": "star_b"}),
    ]
    owner_rows = [
        *({"h": ocr.owner_statement_hash(good_prompt), "topic": "Sports", "v": "good", "why": []} for _ in range(3)),
        *({"h": ocr.owner_statement_hash(great_prompt), "topic": "Sports", "v": "great", "why": []} for _ in range(3)),
        {"h": ocr.owner_statement_hash(mixed_good_prompt), "topic": "Stars", "v": "good", "why": []},
        {"h": ocr.owner_statement_hash(mixed_good_prompt), "topic": "Stars", "v": "meh", "why": ["boring"]},
        {"h": ocr.owner_statement_hash(mixed_good_prompt), "topic": "Stars", "v": "meh", "why": ["boring"]},
        {"h": ocr.owner_statement_hash(mixed_great_prompt), "topic": "Stars", "v": "great", "why": []},
        {"h": ocr.owner_statement_hash(mixed_great_prompt), "topic": "Stars", "v": "meh", "why": ["boring"]},
        {"h": ocr.owner_statement_hash(mixed_great_prompt), "topic": "Stars", "v": "meh", "why": ["boring"]},
    ]

    ctx = bank_mod.build_rodeo_feedback_context(cards, (), owner_rows)
    # 1 good vs 2 meh skips; 1 great (weight 2) balances 2 meh and stays in.
    assert ("stars", "mix_good") in ctx["skipped_kinds"]
    assert ("stars", "mix_great") not in ctx["skipped_kinds"]
    # z_kind / sub_great outrank a_kind / sub_good in writer prompt_list despite alphabetical z > a.
    summary = ctx["prompt_list"]
    assert summary.index("kind 'z_kind'") < summary.index("kind 'a_kind'")
    assert "great=3" in summary

    # In the picker, with higher volume on the 'good' candidate, the 'great' kind/subject still wins slot 1.
    engine, db, s = _setup_rodeo_db()
    owner_file = tmp_path / "owner_ratings.json"
    owner_file.write_text(json.dumps({"version": "owner-card-ratings/v1", "rows": owner_rows}), encoding="utf-8")

    res_date = NOW + timedelta(days=45)
    s.add(Sport(id=1, key="basketball_nba", name="NBA"))
    s.add_all(
        [
            FuturesMarket(
                id=101, source="kalshi", external_id="KX-101", name="Alpha Division",
                status="open", market_tier=1, llm_sport_category="Sports",
                resolution_date=res_date, volume_24h=100.0, mutually_exclusive=True,
                market_metadata={"discover_llm": {"schema_version": 1, "topic": "Sports", "subtopic": "sub_good", "archetype": "a_kind", "salience_score": 4, "entities": ["Alpha"]}},
            ),
            FuturesMarket(
                id=102, source="kalshi", external_id="KX-102", name="Beta Division",
                status="open", market_tier=1, llm_sport_category="Sports",
                resolution_date=res_date, volume_24h=100.0, mutually_exclusive=True,
                market_metadata={"discover_llm": {"schema_version": 1, "topic": "Sports", "subtopic": "sub_great", "archetype": "z_kind", "salience_score": 4, "entities": ["Beta"]}},
            ),
            FuturesMarket(
                id=201, source="kalshi", external_id="KX-201", name="New Good Subject Market",
                status="open", market_tier=1, llm_sport_category="Sports",
                resolution_date=res_date, volume_24h=9000.0, mutually_exclusive=True,
                market_metadata={"discover_llm": {"schema_version": 1, "topic": "Sports", "subtopic": "sub_good", "archetype": "a_kind", "salience_score": 4, "entities": ["Delta"]}},
            ),
            FuturesMarket(
                id=202, source="kalshi", external_id="KX-202", name="New Great Subject Market",
                status="open", market_tier=1, llm_sport_category="Sports",
                resolution_date=res_date, volume_24h=1000.0, mutually_exclusive=True,
                market_metadata={"discover_llm": {"schema_version": 1, "topic": "Sports", "subtopic": "sub_great", "archetype": "z_kind", "salience_score": 4, "entities": ["Epsilon"]}},
            ),
        ]
    )
    for mid, oid in ((101, 1001), (102, 1002), (201, 2001), (202, 2002)):
        s.add_all(
            [
                FuturesOutcome(id=oid, market_id=mid, external_id=f"OUT-{oid}-Y", name="Yes", current_probability=0.4, last_updated=NOW),
                FuturesOutcome(id=oid + 50, market_id=mid, external_id=f"OUT-{oid}-N", name="No", current_probability=0.6, last_updated=NOW),
            ]
        )
    s.add_all(
        [
            GuessRodeoCard(id=1, market_id=101, outcome_id=1001, prompt=good_prompt, sub="Sub.", topic="Sports", tags={"source": "machine", "archetype": "a_kind", "subtopic": "sub_good", "proposer_version": 1}, active=True, version=1, created_at=NOW, updated_at=NOW),
            GuessRodeoCard(id=2, market_id=102, outcome_id=1002, prompt=great_prompt, sub="Sub.", topic="Sports", tags={"source": "machine", "archetype": "z_kind", "subtopic": "sub_great", "proposer_version": 1}, active=True, version=1, created_at=NOW, updated_at=NOW),
        ]
    )
    s.commit()

    prompts_seen: list[str] = []

    def _fake_chat(_tag, _client, *, messages, **_kw):
        prompts_seen.append(messages[0]["content"])
        payload = json.dumps(
            {
                "prompt": "Epsilon Owls win the championship",
                "sub": "Settles next month.",
                "sub_sources": [{"sentence": 1, "input": "resolution_date"}],
            }
        )
        return SimpleNamespace(
            response=SimpleNamespace(
                choices=[SimpleNamespace(message=SimpleNamespace(content=payload))]
            )
        )

    ocr.load_owner_card_ratings_map.cache_clear()
    ocr.load_owner_card_ratings_rows.cache_clear()
    with (
        patch.object(bank_mod, "withheld_price_outcome_ids_for_markets", return_value={101: set(), 102: set(), 201: set(), 202: set()}),
        patch.object(bank_mod, "complete_chat_detailed", side_effect=_fake_chat),
    ):
        await bank_mod.refresh_guess_rodeo_cards_bank(
            db,
            now_utc=NOW,
            client=object(),
            max_new_cards=1,
            min_per_topic=1,
            min_live_cards=1,
            stock_cards=(),
            owner_ratings_path=owner_file,
        )
    assert len(prompts_seen) == 1
    assert "New Great Subject Market" in prompts_seen[0]
    new_rows = [r for r in s.query(GuessRodeoCard).all() if r.market_id in (201, 202)]
    assert [r.market_id for r in new_rows] == [202]
    engine.dispose()


def test_nightly_reading_prints_share_great_by_game_and_author():
    ref_today = date(2024, 8, 2)
    yesterday = ref_today - timedelta(days=1)
    grade_rows = [
        _rating_row(_statement(0), verdict="great", src="daily_machine"),
        _rating_row(_statement(1), verdict="good", src="daily_machine"),
        _rating_row(_statement(2), verdict="great", src="hand"),
        _rating_row(_statement(3), verdict="meh", src="hand", why=["boring"]),
        _rating_row(_statement(4), verdict="good", src="rodeo_machine"),
        _rating_row(_statement(5), verdict="bad", src="rodeo_hand", why=["hard"]),
    ]
    edition = SimpleNamespace(
        day_pt=yesterday,
        pack_json={
            "id": "p1",
            "code": "p1",
            "perRound": 1,
            "steps": [{"name": "Easy"}, {"name": "Medium"}, {"name": "Hard"}],
            "cards": [{"id": "w_e_1", "kind": "side", "topic": "Sports", "prompt": "Fictional club wins"}],
        },
        source_snapshot=[{"_writer_meta": True, "status": "frozen", "draft_used": True}],
    )
    table = build_guess_quality_table(
        [edition],
        [],
        end_day=ref_today,
        days=7,
        card_ratings=[{"day_pt": yesterday, "card_id": "w_e_1", "card_up": 19, "card_down": 1}],
        owner_card_ratings_rows=grade_rows,
    )
    og = table["summary"]["owner_grades"]
    assert og["has_great"] is True
    assert og["overall"]["share_great"] == round(2 / 6, 4)
    assert og["overall"]["share_good_or_better"] == round(4 / 6, 4)
    assert og["by_game"]["daily"]["share_great"] == 0.5
    assert og["by_game"]["rodeo"]["share_great"] == 0.0
    assert og["by_author"]["machine"]["share_great"] == round(1 / 3, 4)
    assert og["by_game_and_author"]["daily"]["machine"]["share_great"] == 0.5

    digest = summarize_guess_quality_ratings(table, as_of_day=ref_today)
    rendered = format_digest_markdown(digest)
    assert "**Owner grades (beside thumbs):** share great 33.3% (2/6), good or better 66.7% (4/6)" in rendered
    assert "- game `daily`: share great 50.0% (2/4)" in rendered
    assert "- game `rodeo`: share great 0.0% (0/2)" in rendered
    assert "- author `machine`: share great 33.3% (1/3)" in rendered
    assert "- `daily` / `machine`: share great 50.0% (1/2)" in rendered

    # Eval score & report printers also surface owner great when great exists.
    score_rows = [
        _rating_row(_statement(i), verdict=("great" if i < 2 else ("good" if i < 7 else "meh")))
        for i in range(10)
    ]
    eval_ratings = ratings_by_hash(score_rows)
    score = _make_set(10)
    logs = list(score_log_lines("fictitious great", score, brief_revision="made-up"))
    reports = read_set_reports(logs)
    assert "owner great 20.0% (2/10 rated great)" in render_score(score, owner_ratings=eval_ratings)
    assert "| owner great | 20.0% (2/10 rated great) |" in render_table(reports, owner_ratings=eval_ratings)
    assert "- owner great · 20.0% (2/10 rated great)" in render_dimensions(reports, owner_ratings=eval_ratings)


@pytest.mark.asyncio
async def test_three_value_file_preserves_exact_master_most_traded_picker_order(tmp_path, monkeypatch):
    """With no 'great', liked/unrated/mixed-below-skip kinds keep exact most-traded order."""
    monkeypatch.setenv("LIVE_TASTE_SCORING_ENABLED", "0")
    p_a = "Mapleton Falcons claim district banner"
    p_c = "Cedar Pines capture autumn trophy"
    owner_rows = [
        *({"h": ocr.owner_statement_hash(p_a), "topic": "Sports", "v": "good", "why": []} for _ in range(3)),
        {"h": ocr.owner_statement_hash(p_c), "topic": "Sports", "v": "good", "why": []},
        {"h": ocr.owner_statement_hash(p_c), "topic": "Sports", "v": "meh", "why": ["boring"]},
    ]
    owner_file = tmp_path / "owner_three_val.json"
    owner_file.write_text(json.dumps({"version": "owner-card-ratings/v1", "rows": owner_rows}), encoding="utf-8")

    engine, db, s = _setup_rodeo_db()
    res_date = NOW + timedelta(days=45)
    s.add(Sport(id=1, key="basketball_nba", name="NBA"))
    markets = [
        FuturesMarket(
            id=101, source="kalshi", external_id="KX-101", name="Existing Liked", status="open",
            market_tier=1, llm_sport_category="Sports", resolution_date=res_date, volume_24h=100.0,
            mutually_exclusive=True,
            market_metadata={"discover_llm": {"schema_version": 1, "topic": "Sports", "subtopic": "s_a", "archetype": "a_kind", "salience_score": 4, "entities": ["Falcons"]}},
        ),
        FuturesMarket(
            id=102, source="kalshi", external_id="KX-102", name="Existing Mixed", status="open",
            market_tier=1, llm_sport_category="Sports", resolution_date=res_date, volume_24h=90.0,
            mutually_exclusive=True,
            market_metadata={"discover_llm": {"schema_version": 1, "topic": "Sports", "subtopic": "s_c", "archetype": "c_kind", "salience_score": 4, "entities": ["Pines"]}},
        ),
    ]
    uncarded_spec = [
        (201, "b_kind", "s_b1", 9000.0),
        (202, "c_kind", "s_c2", 8000.0),
        (203, "a_kind", "s_a2", 7000.0),
        (204, "b_kind", "s_b2", 6000.0),
        (205, "c_kind", "s_c3", 5000.0),
        (206, "a_kind", "s_a3", 4000.0),
    ]
    for mid, arch, sub, vol in uncarded_spec:
        markets.append(
            FuturesMarket(
                id=mid, source="kalshi", external_id=f"KX-{mid}", name=f"Market {mid}", status="open",
                market_tier=1, llm_sport_category="Sports", resolution_date=res_date, volume_24h=vol,
                mutually_exclusive=True,
                market_metadata={"discover_llm": {"schema_version": 1, "topic": "Sports", "subtopic": sub, "archetype": arch, "salience_score": 4, "entities": [f"Team{mid}"]}},
            )
        )
    s.add_all(markets)
    for mid in (101, 102, *(m for m, *_ in uncarded_spec)):
        oid = mid * 10
        s.add_all(
            [
                FuturesOutcome(id=oid, market_id=mid, external_id=f"OUT-{oid}-Y", name="Yes", current_probability=0.4, last_updated=NOW),
                FuturesOutcome(id=oid + 1, market_id=mid, external_id=f"OUT-{oid}-N", name="No", current_probability=0.6, last_updated=NOW),
            ]
        )
    s.add_all(
        [
            GuessRodeoCard(id=1, market_id=101, outcome_id=1010, prompt=p_a, sub="Sub.", topic="Sports", tags={"source": "machine", "archetype": "a_kind", "subtopic": "s_a", "proposer_version": 1}, active=True, version=1, created_at=NOW, updated_at=NOW),
            GuessRodeoCard(id=2, market_id=102, outcome_id=1020, prompt=p_c, sub="Sub.", topic="Sports", tags={"source": "machine", "archetype": "c_kind", "subtopic": "s_c", "proposer_version": 1}, active=True, version=1, created_at=NOW, updated_at=NOW),
        ]
    )
    s.commit()

    picked_order: list[int] = []

    def _fake_chat(_tag, _client, *, messages, **_kw):
        m = re.search(r"Market (\d+)", messages[0]["content"])
        assert m is not None, messages[0]["content"]
        picked_order.append(int(m.group(1)))
        payload = json.dumps(
            {
                "prompt": f"Fictional club {len(picked_order)} wins division",
                "sub": "Settles next month.",
                "sub_sources": [{"sentence": 1, "input": "resolution_date"}],
            }
        )
        return SimpleNamespace(response=SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=payload))]))

    with (
        patch.object(bank_mod, "withheld_price_outcome_ids_for_markets", return_value={m: set() for m in (101, 102, *(mm for mm, *_ in uncarded_spec))}),
        patch.object(bank_mod, "complete_chat_detailed", side_effect=_fake_chat),
    ):
        await bank_mod.refresh_guess_rodeo_cards_bank(
            db,
            now_utc=NOW,
            client=object(),
            max_new_cards=6,
            min_per_topic=1,
            min_live_cards=1,
            stock_cards=(),
            owner_ratings_path=owner_file,
        )
    assert picked_order == [201, 202, 203, 204, 205, 206]
    engine.dispose()


@pytest.mark.asyncio
@pytest.mark.parametrize("taste", [False, True], ids=["volume", "default-on"])
async def test_great_promotion_is_bounded_to_half_the_run_so_more_traded_other_kind_gets_slots(
    tmp_path, monkeypatch, taste
):
    """Great can promote three of six cards. The other slots follow the underlying ranking."""
    if taste:
        monkeypatch.delenv("LIVE_TASTE_SCORING_ENABLED", raising=False)
        # All four other candidates outrank every Great before promotion.
        # Reorder both groups independently of the model's weights for numeric titles.
        scores = {304: 0.9, 302: 0.8, 303: 0.8, 301: 0.7, 406: 0.6, 402: 0.5, 403: 0.4}
        monkeypatch.setattr(bank_mod, "_rodeo_market_taste_rank_score", lambda m: scores.get(m.id, 0.1))
    else:
        monkeypatch.setenv("LIVE_TASTE_SCORING_ENABLED", "0")
    p_great = "Willowbrook Foxes win silver bracket"
    owner_rows = [
        *({"h": ocr.owner_statement_hash(p_great), "topic": "Sports", "v": "great", "why": []} for _ in range(3)),
    ]
    owner_file = tmp_path / "owner_with_great.json"
    owner_file.write_text(json.dumps({"version": "owner-card-ratings/v1", "rows": owner_rows}), encoding="utf-8")

    engine, db, s = _setup_rodeo_db()
    res_date = NOW + timedelta(days=45)
    s.add(Sport(id=1, key="basketball_nba", name="NBA"))
    markets = [
        FuturesMarket(
            id=101, source="kalshi", external_id="KX-101", name="Existing Great", status="open",
            market_tier=1, llm_sport_category="Sports", resolution_date=res_date, volume_24h=100.0,
            mutually_exclusive=True,
            market_metadata={"discover_llm": {"schema_version": 1, "topic": "Sports", "subtopic": "s_great", "archetype": "z_great", "salience_score": 4, "entities": ["Foxes"]}},
        ),
    ]
    uncarded_spec = [
        (301, "b_other", "s_o1", 9000.0),
        (302, "b_other", "s_o2", 8000.0),
        (303, "b_other", "s_o3", 7000.0),
        (304, "b_other", "s_o4", 6000.0),
        (401, "z_great", "s_great", 500.0),
        (402, "z_great", "s_great", 400.0),
        (403, "z_great", "s_great", 300.0),
        (404, "z_great", "s_great", 200.0),
        (405, "z_great", "s_great", 100.0),
        (406, "z_great", "s_great", 50.0),
    ]
    for mid, arch, sub, vol in uncarded_spec:
        markets.append(
            FuturesMarket(
                id=mid, source="kalshi", external_id=f"KX-{mid}", name=f"Market {mid}", status="open",
                market_tier=1, llm_sport_category="Sports", resolution_date=res_date, volume_24h=vol,
                mutually_exclusive=True,
                market_metadata={"discover_llm": {"schema_version": 1, "topic": "Sports", "subtopic": sub, "archetype": arch, "salience_score": 4, "entities": [f"Club{mid}"]}},
            )
        )
    s.add_all(markets)
    for mid in (101, *(m for m, *_ in uncarded_spec)):
        oid = mid * 10
        s.add_all(
            [
                FuturesOutcome(id=oid, market_id=mid, external_id=f"OUT-{oid}-Y", name="Yes", current_probability=0.4, last_updated=NOW),
                FuturesOutcome(id=oid + 1, market_id=mid, external_id=f"OUT-{oid}-N", name="No", current_probability=0.6, last_updated=NOW),
            ]
        )
    s.add(
        GuessRodeoCard(id=1, market_id=101, outcome_id=1010, prompt=p_great, sub="Sub.", topic="Sports", tags={"source": "machine", "archetype": "z_great", "subtopic": "s_great", "proposer_version": 1}, active=True, version=1, created_at=NOW, updated_at=NOW),
    )
    s.commit()

    picked_order: list[int] = []

    def _fake_chat(_tag, _client, *, messages, **_kw):
        m = re.search(r"Market (\d+)", messages[0]["content"])
        assert m is not None, messages[0]["content"]
        picked_order.append(int(m.group(1)))
        payload = json.dumps(
            {
                "prompt": f"Riverbend Club {len(picked_order)} takes cup",
                "sub": "Settles next month.",
                "sub_sources": [{"sentence": 1, "input": "resolution_date"}],
            }
        )
        return SimpleNamespace(response=SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=payload))]))

    with (
        patch.object(bank_mod, "withheld_price_outcome_ids_for_markets", return_value={m: set() for m in (101, *(mm for mm, *_ in uncarded_spec))}),
        patch.object(bank_mod, "complete_chat_detailed", side_effect=_fake_chat),
    ):
        await bank_mod.refresh_guess_rodeo_cards_bank(
            db,
            now_utc=NOW,
            client=object(),
            max_new_cards=6,
            min_per_topic=1,
            min_live_cards=1,
            stock_cards=(),
            owner_ratings_path=owner_file,
        )
    assert picked_order[:3] == ([406, 402, 403] if taste else [401, 402, 403])
    assert picked_order[3:] == ([304, 302, 303] if taste else [301, 302, 303])
    engine.dispose()
