"""Guard tests for Call 309: Rodeo writer feedback list and picker skip rule."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import json
from types import SimpleNamespace
from unittest.mock import patch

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
    GuessCardRating,
    GuessDailyEdition,
    GuessRodeoCard,
    Sport,
    Team,
)
from app.utils import guess_rodeo_bank as bank_mod
from app.utils.owner_card_ratings import owner_statement_hash


@compiles(JSONB, "sqlite")
def _compile_jsonb_sqlite(_type, compiler, **_kw):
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


def _setup_dbs():
    sync_engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(sync_engine, tables=_RODEO_TABLES)
    maker = sessionmaker(bind=sync_engine, expire_on_commit=False)
    sync_db = maker()
    return sync_engine, _SyncAsyncSession(sync_db), sync_db


def test_build_rodeo_feedback_context_combines_player_and_owner_ratings():
    cards = [
        SimpleNamespace(
            id=1,
            topic="Sports",
            prompt="Curling wildcard card",
            tags={"archetype": "niche_prop", "subtopic": "curling"},
        ),
        SimpleNamespace(
            id=2,
            topic="Sports",
            prompt="Popular title card",
            tags={"archetype": "title_winner", "subtopic": "basketball"},
        ),
        SimpleNamespace(
            id=3,
            topic="Weather",
            prompt="Thin sample card",
            tags={"archetype": "rain_day", "subtopic": "seattle"},
        ),
        SimpleNamespace(
            id=4,
            topic="Stars",
            prompt="Single upvote card",
            tags={"archetype": "award_show", "subtopic": "music"},
        ),
    ]
    player_rows = [
        {
            "card_id": 1,
            "card_up": 0,
            "card_down": 2,
            "down_unknown_subject": 1,
            "down_too_hard": 1,
            "down_confusing": 0,
            "down_not_interesting": 0,
        },
        {
            "card_id": 2,
            "card_up": 4,
            "card_down": 1,
            "down_unknown_subject": 0,
            "down_too_hard": 0,
            "down_confusing": 0,
            "down_not_interesting": 1,
        },
        {
            "card_id": 3,
            "card_up": 0,
            "card_down": 2,
            "down_unknown_subject": 0,
            "down_too_hard": 0,
            "down_confusing": 1,
            "down_not_interesting": 1,
        },
        {
            "card_id": 4,
            "card_up": 1,
            "card_down": 0,
            "down_unknown_subject": 0,
            "down_too_hard": 0,
            "down_confusing": 0,
            "down_not_interesting": 0,
        },
    ]
    owner_rows = [
        {
            "h": owner_statement_hash("Curling wildcard card"),
            "src": "rodeo_machine",
            "topic": "Sports",
            "v": "bad",
            "why": ["boring", "subject"],
        },
        {
            "h": "deadbeef00000001",
            "src": "hand",
            "topic": "Stars",
            "v": "good",
            "why": [],
        },
    ]

    ctx = bank_mod.build_rodeo_feedback_context(cards, player_rows, owner_rows)

    # Sports niche_prop/curling has 2 player down + 1 owner bad = 3 down, 0 up -> skipped
    assert ("sports", "niche_prop") in ctx["skipped_kinds"]
    assert ("sports", "curling") in ctx["skipped_subjects"]
    # Liked kind (4 up, 1 down) stays unskipped
    assert ("sports", "title_winner") not in ctx["skipped_kinds"]
    # Fewer than 3 ratings (2 down, 0 up) is not passed over
    assert ("weather", "rain_day") not in ctx["skipped_kinds"]

    summary = ctx["prompt_list"]
    assert "Sports:" in summary
    assert "niche_prop" in summary
    assert "curling" in summary
    assert "title_winner" in summary
    assert "boring=" in summary
    assert "unknown=" in summary
    assert "too_hard=" in summary
    assert "liked=4/5" in summary
    # Fewer than 3 ratings never prints liked= even when all ratings are upvotes.
    assert "liked=1/1" not in summary
    assert "Curling wildcard card" not in summary
    assert any(
        b["topic"] == "Sports"
        and b["dimension"] == "kind"
        and b["label"] == "niche_prop"
        and b["down"] == 3
        and b["total"] == 3
        for b in ctx["skipped_buckets"]
    )


@pytest.mark.asyncio
async def test_picker_passes_over_disliked_kind_and_keeps_liked_kind_in_both_directions(tmp_path):
    engine, db, s = _setup_dbs()
    owner_file = tmp_path / "owner_ratings.json"
    owner_file.write_text(
        json.dumps(
            {
                "version": "owner-card-ratings/v1",
                "rows": [
                    {
                        "h": owner_statement_hash("Gamma Niche wins title"),
                        "src": "rodeo_machine",
                        "topic": "Sports",
                        "v": "bad",
                        "why": ["boring"],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    res_date = NOW + timedelta(days=45)
    s.add(Sport(id=1, key="basketball_nba", name="NBA"))

    # Existing rated cards establishing feedback history
    s.add_all(
        [
            FuturesMarket(
                id=101,
                source="kalshi",
                external_id="KX-101",
                name="Gamma Niche Wins Title",
                status="open",
                market_tier=1,
                llm_sport_category="Sports",
                resolution_date=res_date,
                volume_24h=100.0,
                mutually_exclusive=True,
                market_metadata={"payout_shape": "binary", "count_basis": "total", "date_basis": "publication", "discover_llm": {"schema_version": 1, "topic": "Sports", "subtopic": "curling", "archetype": "niche_prop", "audience_scope": "broad", "salience_score": 4, "entities": ["Gamma"], "junk_flags": []}},
            ),
            FuturesMarket(
                id=102,
                source="kalshi",
                external_id="KX-102",
                name="Beta Liked Wins Title",
                status="open",
                market_tier=1,
                llm_sport_category="Sports",
                resolution_date=res_date,
                volume_24h=100.0,
                mutually_exclusive=True,
                market_metadata={"payout_shape": "binary", "count_basis": "total", "date_basis": "publication", "discover_llm": {"schema_version": 1, "topic": "Sports", "subtopic": "basketball", "archetype": "title_winner", "audience_scope": "broad", "salience_score": 4, "entities": ["Beta"], "junk_flags": []}},
            ),
            # New candidates for writer to pick from:
            # 201 shares the disliked kind ("niche_prop") -> must be passed over!
            FuturesMarket(
                id=201,
                source="kalshi",
                external_id="KX-201",
                name="New Disliked Kind Market",
                status="open",
                market_tier=1,
                llm_sport_category="Sports",
                resolution_date=res_date,
                volume_24h=5000.0,
                mutually_exclusive=True,
                market_metadata={"payout_shape": "binary", "count_basis": "total", "date_basis": "publication", "discover_llm": {"schema_version": 1, "topic": "Sports", "subtopic": "basketball", "archetype": "niche_prop", "audience_scope": "broad", "salience_score": 4, "entities": ["Team X"], "junk_flags": []}},
            ),
            # 202 shares the disliked subject ("curling") with another kind -> must be passed over!
            FuturesMarket(
                id=202,
                source="kalshi",
                external_id="KX-202",
                name="New Disliked Subject Market",
                status="open",
                market_tier=1,
                llm_sport_category="Sports",
                resolution_date=res_date,
                volume_24h=4500.0,
                mutually_exclusive=True,
                market_metadata={"payout_shape": "binary", "count_basis": "total", "date_basis": "publication", "discover_llm": {"schema_version": 1, "topic": "Sports", "subtopic": "curling", "archetype": "title_winner", "audience_scope": "broad", "salience_score": 4, "entities": ["Team Y"], "junk_flags": []}},
            ),
            # 203 shares the liked kind & liked subject -> MUST be chosen and fed the feedback list!
            FuturesMarket(
                id=203,
                source="kalshi",
                external_id="KX-203",
                name="Mapleton Lions Win Championship",
                status="open",
                market_tier=1,
                llm_sport_category="Sports",
                resolution_date=res_date,
                volume_24h=4000.0,
                mutually_exclusive=True,
                market_metadata={"payout_shape": "binary", "count_basis": "total", "date_basis": "publication", "discover_llm": {"schema_version": 1, "topic": "Sports", "subtopic": "basketball", "archetype": "title_winner", "audience_scope": "broad", "salience_score": 4, "entities": ["Mapleton Lions"], "junk_flags": []}},
            ),
        ]
    )
    for mid, oid in ((101, 1001), (102, 1002), (201, 2001), (202, 2002), (203, 2003)):
        s.add_all(
            [
                FuturesOutcome(
                    id=oid,
                    market_id=mid,
                    external_id=f"OUT-{oid}-Y",
                    name="Yes",
                    current_probability=0.35,
                    current_yes_bid=0.34,
                    current_yes_ask=0.36,
                    last_updated=NOW,
                ),
                FuturesOutcome(
                    id=oid + 50,
                    market_id=mid,
                    external_id=f"OUT-{oid}-N",
                    name="No",
                    current_probability=0.65,
                    current_yes_bid=0.64,
                    current_yes_ask=0.66,
                    last_updated=NOW,
                ),
            ]
        )

    s.add_all(
        [
            GuessRodeoCard(
                id=1,
                market_id=101,
                outcome_id=1001,
                prompt="Gamma Niche wins title",
                sub="Concludes next month.",
                topic="Sports",
                tags={"source": "machine", "archetype": "niche_prop", "subtopic": "curling", "proposer_version": 1},
                active=True,
                version=1,
                created_at=NOW,
                updated_at=NOW,
            ),
            GuessRodeoCard(
                id=2,
                market_id=102,
                outcome_id=1002,
                prompt="Beta Liked wins title",
                sub="Concludes next month.",
                topic="Sports",
                tags={"source": "machine", "archetype": "title_winner", "subtopic": "basketball", "proposer_version": 1},
                active=True,
                version=1,
                created_at=NOW,
                updated_at=NOW,
            ),
            GuessCardRating(
                day_pt=date(2025, 1, 14),
                card_id="srv-1",
                card_up=0,
                card_down=2,
                down_unknown_subject=2,
            ),
            GuessCardRating(
                day_pt=date(2025, 1, 14),
                card_id="srv-2",
                card_up=4,
                card_down=1,
                down_confusing=1,
            ),
        ]
    )
    s.commit()

    prompts_seen: list[str] = []

    def _fake_chat(_tag, _client, *, messages, **_kw):
        prompts_seen.append(messages[0]["content"])
        payload = json.dumps(
            {
                "prompt": "Mapleton Lions win the championship",
                "sub": "Settles on March 1, 2025.",
                "sub_sources": [{"sentence": 1, "input": "resolution_date"}],
                "payout_shape": "binary",
                "count_basis": "total",
                "date_basis": "publication",
            }
        )
        return SimpleNamespace(
            response=SimpleNamespace(
                choices=[SimpleNamespace(message=SimpleNamespace(content=payload))]
            )
        )

    try:
        with patch.object(bank_mod, "complete_chat_detailed", side_effect=_fake_chat):
            res = await bank_mod.refresh_guess_rodeo_cards_bank(
                db,
                now_utc=NOW,
                client=object(),
                max_new_cards=10,
                min_per_topic=2,
                min_live_cards=2,
                stock_cards=(),
                owner_ratings_path=owner_file,
            )

        assert res["feedback_passed_over_count"] == 2
        assert res["feedback_passed_over_by_topic"]["Sports"] == 2
        assert res["feedback_taken_back_by_topic"]["Sports"] == 0
        assert any(
            b["label"] == "niche_prop" and b["candidates_passed_over"] == 1
            for b in res["feedback_skipped_buckets"]
        )
        assert res["llm_calls"] == 1
        assert len(prompts_seen) == 1
        assert "Recent player and owner feedback" in prompts_seen[0]
        assert "niche_prop" in prompts_seen[0]
        assert "curling" in prompts_seen[0]
        assert "title_winner" in prompts_seen[0]

        mids = {
            int(c.market_id)
            for c in s.scalars(select(GuessRodeoCard).where(GuessRodeoCard.active.is_(True))).all()
        }
        assert 201 not in mids
        assert 202 not in mids
        assert 203 in mids
    finally:
        s.close()
        engine.dispose()


@pytest.mark.asyncio
async def test_picker_fallback_keeps_topic_populated_when_all_candidates_disliked(tmp_path):
    engine, db, s = _setup_dbs()
    owner_file = tmp_path / "owner_ratings.json"
    owner_file.write_text(json.dumps({"version": "owner-card-ratings/v1", "rows": []}), encoding="utf-8")

    res_date = NOW + timedelta(days=45)
    s.add(Sport(id=1, key="basketball_nba", name="NBA"))
    s.add_all(
        [
            FuturesMarket(
                id=301,
                source="kalshi",
                external_id="KX-301",
                name="Mapleton Seed Wins Cup",
                status="open",
                market_tier=1,
                llm_sport_category="Sports",
                resolution_date=res_date,
                volume_24h=100.0,
                mutually_exclusive=True,
                market_metadata={"payout_shape": "binary", "count_basis": "total", "date_basis": "publication", "discover_llm": {"schema_version": 1, "topic": "Sports", "subtopic": "curling", "archetype": "niche_prop", "audience_scope": "broad", "salience_score": 4, "entities": ["Seed"], "junk_flags": []}},
            ),
            FuturesMarket(
                id=302,
                source="kalshi",
                external_id="KX-302",
                name="Mapleton Fresh Candidate Wins Cup",
                status="open",
                market_tier=1,
                llm_sport_category="Sports",
                resolution_date=res_date,
                volume_24h=3000.0,
                mutually_exclusive=True,
                market_metadata={"payout_shape": "binary", "count_basis": "total", "date_basis": "publication", "discover_llm": {"schema_version": 1, "topic": "Sports", "subtopic": "curling", "archetype": "niche_prop", "audience_scope": "broad", "salience_score": 4, "entities": ["Candidate"], "junk_flags": []}},
            ),
        ]
    )
    for mid, oid in ((301, 3001), (302, 3002)):
        s.add_all(
            [
                FuturesOutcome(
                    id=oid,
                    market_id=mid,
                    external_id=f"OUT-{oid}-Y",
                    name="Yes",
                    current_probability=0.35,
                    current_yes_bid=0.34,
                    current_yes_ask=0.36,
                    last_updated=NOW,
                ),
                FuturesOutcome(
                    id=oid + 50,
                    market_id=mid,
                    external_id=f"OUT-{oid}-N",
                    name="No",
                    current_probability=0.65,
                    current_yes_bid=0.64,
                    current_yes_ask=0.66,
                    last_updated=NOW,
                ),
            ]
        )
    # Historical inactive card that already got >=3 thumbs down for (Sports, curling/niche_prop),
    # leaving ZERO kept active cards in Sports when 302 is the only candidate.
    s.add_all(
        [
            GuessRodeoCard(
                id=9,
                market_id=301,
                outcome_id=3001,
                prompt="Mapleton Seed wins cup",
                sub="Concludes next month.",
                topic="Sports",
                tags={"source": "machine", "archetype": "niche_prop", "subtopic": "curling", "proposer_version": 1, "rejected_faults": ["bad"]},
                active=False,
                version=1,
                created_at=NOW,
                updated_at=NOW,
            ),
            GuessCardRating(
                day_pt=date(2025, 1, 14),
                card_id="srv-9",
                card_up=0,
                card_down=4,
                down_not_interesting=4,
            ),
        ]
    )
    s.commit()

    def _fake_chat(_tag, _client, **_kw):
        payload = json.dumps(
            {
                "prompt": "Mapleton Fresh Candidate wins the cup",
                "sub": "Settles on March 1, 2025.",
                "sub_sources": [{"sentence": 1, "input": "resolution_date"}],
                "payout_shape": "binary",
                "count_basis": "total",
                "date_basis": "publication",
            }
        )
        return SimpleNamespace(
            response=SimpleNamespace(
                choices=[SimpleNamespace(message=SimpleNamespace(content=payload))]
            )
        )

    try:
        with patch.object(bank_mod, "complete_chat_detailed", side_effect=_fake_chat):
            res = await bank_mod.refresh_guess_rodeo_cards_bank(
                db,
                now_utc=NOW,
                client=object(),
                max_new_cards=10,
                stock_cards=(),
                owner_ratings_path=owner_file,
            )

        # Fallback promotes 302 rather than leaving Sports completely empty.
        assert res["feedback_passed_over_count"] == 0
        assert res["feedback_passed_over_by_topic"]["Sports"] == 1
        assert res["feedback_taken_back_by_topic"]["Sports"] == 1
        assert res["llm_calls"] == 1
        active_mids = {
            int(c.market_id)
            for c in s.scalars(select(GuessRodeoCard).where(GuessRodeoCard.active.is_(True))).all()
        }
        assert active_mids == {302}
    finally:
        s.close()
        engine.dispose()


def _add_market_and_outcomes(
    s,
    *,
    mid: int,
    oid: int,
    topic: str,
    archetype: str,
    subtopic: str,
    volume_24h: float,
    res_date: datetime,
    label: str,
) -> None:
    cat_map = {
        "Sports": ("Sports", "nfl"),
        "Screen and music": ("Culture", "film"),
        "Space and tech": ("Tech", "ai"),
        "World and money": ("Politics", "macro"),
    }
    llm_cat, _ = cat_map.get(topic, ("Sports", subtopic))
    s.add(
        FuturesMarket(
            id=mid,
            source="kalshi",
            external_id=f"KX-{mid}",
            name=f"Mapleton {label} Market {mid}",
            status="open",
            market_tier=1,
            llm_sport_category=llm_cat,
            resolution_date=res_date,
            volume_24h=volume_24h,
            mutually_exclusive=True,
            market_metadata={
                "payout_shape": "binary",
                "count_basis": "total",
                "date_basis": "publication",
                "discover_llm": {
                    "schema_version": 1,
                    "topic": topic,
                    "subtopic": subtopic,
                    "archetype": archetype,
                    "audience_scope": "broad",
                    "salience_score": 4,
                    "entities": [f"Mapleton {label} {mid}"],
                    "junk_flags": [],
                }
            },
        )
    )
    s.add_all(
        [
            FuturesOutcome(
                id=oid,
                market_id=mid,
                external_id=f"OUT-{oid}-Y",
                name="Yes",
                current_probability=0.35,
                current_yes_bid=0.34,
                current_yes_ask=0.36,
                last_updated=NOW,
            ),
            FuturesOutcome(
                id=oid + 50,
                market_id=mid,
                external_id=f"OUT-{oid}-N",
                name="No",
                current_probability=0.65,
                current_yes_bid=0.64,
                current_yes_ask=0.66,
                last_updated=NOW,
            ),
        ]
    )


def _add_kept_proposer_card(
    s,
    *,
    card_id: int,
    mid: int,
    oid: int,
    topic: str,
    archetype: str,
    subtopic: str,
    res_date: datetime,
    label: str,
) -> None:
    _add_market_and_outcomes(
        s,
        mid=mid,
        oid=oid,
        topic=topic,
        archetype=archetype,
        subtopic=subtopic,
        volume_24h=100.0,
        res_date=res_date,
        label=label,
    )
    s.add(
        GuessRodeoCard(
            id=card_id,
            market_id=mid,
            outcome_id=oid,
            prompt=f"Mapleton {label} kept card {card_id}",
            sub="Settles next month.",
            topic=topic,
            tags={
                "source": "machine",
                "archetype": archetype,
                "subtopic": subtopic,
                "proposer_version": 1,
            },
            active=True,
            version=1,
            created_at=NOW,
            updated_at=NOW,
        )
    )


@pytest.mark.asyncio
async def test_picker_floor_tops_up_topic_from_four_to_ten_least_disliked_first(tmp_path):
    engine, db, s = _setup_dbs()
    owner_file = tmp_path / "owner_ratings.json"
    owner_file.write_text(
        json.dumps({"version": "owner-card-ratings/v1", "rows": []}),
        encoding="utf-8",
    )
    res_date = NOW + timedelta(days=45)
    s.add(Sport(id=1, key="basketball_nba", name="NBA"))

    # Seed 50 kept cards in the other 3 topics so once Sports reaches 10
    # (RODEO_MIN_PER_TOPIC), the deck hits 60 (RODEO_MIN_LIVE_CARDS).
    next_id = 1
    for topic, count in (
        ("Screen and music", 20),
        ("Space and tech", 15),
        ("World and money", 15),
    ):
        for i in range(count):
            cid = next_id
            next_id += 1
            _add_kept_proposer_card(
                s,
                card_id=cid,
                mid=1000 + cid,
                oid=10000 + cid * 100,
                topic=topic,
                archetype="solid_kind",
                subtopic="broad_sub",
                res_date=res_date,
                label=f"Other{cid}",
            )

    # Four kept active cards in Sports (4 < RODEO_MIN_PER_TOPIC=10).
    for i in range(4):
        cid = next_id + i
        _add_kept_proposer_card(
            s,
            card_id=cid,
            mid=2000 + i,
            oid=20000 + i * 100,
            topic="Sports",
            archetype="core_winner",
            subtopic="basketball",
            res_date=res_date,
            label=f"KeptSport{i}",
        )

    # Three historical disliked kinds in Sports (all >=3 ratings, down > up),
    # with distinct thumbs-down shares: 60% (3/5), 75% (3/4), 100% (4/4).
    disliked_specs = [
        (500, "mild_dislike", 2, 3),    # 60% down
        (501, "mid_dislike", 1, 3),     # 75% down
        (502, "worst_dislike", 0, 4),   # 100% down
    ]
    for offset, (hist_id, arch, up_cnt, down_cnt) in enumerate(disliked_specs):
        _add_market_and_outcomes(
            s,
            mid=3000 + offset,
            oid=30000 + offset * 100,
            topic="Sports",
            archetype=arch,
            subtopic="curling",
            volume_24h=50.0,
            res_date=res_date,
            label=f"Hist{offset}",
        )
        s.add_all(
            [
                GuessRodeoCard(
                    id=hist_id,
                    market_id=3000 + offset,
                    outcome_id=30000 + offset * 100,
                    prompt=f"Mapleton historical {arch}",
                    sub="Settles next month.",
                    topic="Sports",
                    tags={
                        "source": "machine",
                        "archetype": arch,
                        "subtopic": "common_sub",
                        "proposer_version": 1,
                        "rejected_faults": ["bad"],
                    },
                    active=False,
                    version=1,
                    created_at=NOW,
                    updated_at=NOW,
                ),
                GuessCardRating(
                    day_pt=date(2025, 1, 14),
                    card_id=f"srv-{hist_id}",
                    card_up=up_cnt,
                    card_down=down_cnt,
                    down_not_interesting=down_cnt,
                ),
            ]
        )

    # Eight fresh candidates in Sports: EVERY candidate is disliked.
    # Give the 100% (worst) candidates the HIGHEST volume so only share ordering
    # picks the 6 least-disliked (3 mild 60% + 3 mid 75%) and leaves both 100% out.
    cands = [
        (4001, "worst_dislike", 9000.0),
        (4002, "worst_dislike", 8900.0),
        (4003, "mid_dislike", 7000.0),
        (4004, "mid_dislike", 6900.0),
        (4005, "mid_dislike", 6800.0),
        (4006, "mild_dislike", 5000.0),
        (4007, "mild_dislike", 4900.0),
        (4008, "mild_dislike", 4800.0),
    ]
    for idx, (mid, arch, vol) in enumerate(cands):
        _add_market_and_outcomes(
            s,
            mid=mid,
            oid=40000 + idx * 100,
            topic="Sports",
            archetype=arch,
            subtopic=f"cand_sub_{idx}",
            volume_24h=vol,
            res_date=res_date,
            label=f"SportCand{mid}",
        )
    s.commit()

    written_mids: list[int] = []

    def _fake_chat(_tag, _client, *, messages, **_kw):
        idx = len(written_mids) + 1
        payload = json.dumps(
            {
                "prompt": f"Mapleton fresh pick {idx} wins title",
                "sub": "Settles on March 1, 2025.",
                "sub_sources": [{"sentence": 1, "input": "resolution_date"}],
                "payout_shape": "binary",
                "count_basis": "total",
                "date_basis": "publication",
            }
        )
        return SimpleNamespace(
            response=SimpleNamespace(
                choices=[SimpleNamespace(message=SimpleNamespace(content=payload))]
            )
        )

    try:
        with patch.object(bank_mod, "complete_chat_detailed", side_effect=_fake_chat):
            res = await bank_mod.refresh_guess_rodeo_cards_bank(
                db,
                now_utc=NOW,
                client=object(),
                max_new_cards=20,
                stock_cards=(),
                owner_ratings_path=owner_file,
            )

        assert res["by_topic"]["Sports"] == 10
        assert res["cards_active"] == 60
        assert res["feedback_passed_over_by_topic"]["Sports"] == 8
        assert res["feedback_taken_back_by_topic"]["Sports"] == 6
        assert res["feedback_passed_over_count"] == 2

        active_sports_mids = {
            int(c.market_id)
            for c in s.scalars(
                select(GuessRodeoCard).where(
                    GuessRodeoCard.active.is_(True),
                    GuessRodeoCard.topic == "Sports",
                )
            ).all()
        }
        assert {4003, 4004, 4005, 4006, 4007, 4008}.issubset(active_sports_mids)
        assert 4001 not in active_sports_mids
        assert 4002 not in active_sports_mids
    finally:
        s.close()
        engine.dispose()


@pytest.mark.asyncio
async def test_picker_floor_tops_up_deck_to_min_live_cards_least_disliked_first(tmp_path):
    engine, db, s = _setup_dbs()
    owner_file = tmp_path / "owner_ratings.json"
    owner_file.write_text(
        json.dumps({"version": "owner-card-ratings/v1", "rows": []}),
        encoding="utf-8",
    )
    res_date = NOW + timedelta(days=45)
    s.add(Sport(id=1, key="basketball_nba", name="NBA"))

    # Every topic already meets RODEO_MIN_PER_TOPIC (10 * 4 = 40 < 60 RODEO_MIN_LIVE_CARDS).
    next_id = 1
    for topic in ("Sports", "Screen and music", "Space and tech", "World and money"):
        for _ in range(10):
            cid = next_id
            next_id += 1
            _add_kept_proposer_card(
                s,
                card_id=cid,
                mid=1000 + cid,
                oid=10000 + cid * 100,
                topic=topic,
                archetype="solid_kind",
                subtopic="broad_sub",
                res_date=res_date,
                label=f"Kept{cid}",
            )

    # Seed two skipped kinds in Sports: mild (60% down) vs steep (90% down).
    for offset, (hist_id, arch, up_cnt, down_cnt) in enumerate(
        (
            (600, "deck_mild_dislike", 2, 3),   # 60% down
            (601, "deck_steep_dislike", 1, 9),  # 90% down
        )
    ):
        _add_market_and_outcomes(
            s,
            mid=3100 + offset,
            oid=31000 + offset * 100,
            topic="Sports",
            archetype=arch,
            subtopic="curling",
            volume_24h=50.0,
            res_date=res_date,
            label=f"DeckHist{offset}",
        )
        s.add_all(
            [
                GuessRodeoCard(
                    id=hist_id,
                    market_id=3100 + offset,
                    outcome_id=31000 + offset * 100,
                    prompt=f"Mapleton historical deck {arch}",
                    sub="Settles next month.",
                    topic="Sports",
                    tags={
                        "source": "machine",
                        "archetype": arch,
                        "subtopic": "common_sub",
                        "proposer_version": 1,
                        "rejected_faults": ["bad"],
                    },
                    active=False,
                    version=1,
                    created_at=NOW,
                    updated_at=NOW,
                ),
                GuessCardRating(
                    day_pt=date(2025, 1, 14),
                    card_id=f"srv-{hist_id}",
                    card_up=up_cnt,
                    card_down=down_cnt,
                    down_not_interesting=down_cnt,
                ),
            ]
        )

    # 5 steep (90% down, high volume) + 20 mild (60% down, lower volume).
    for idx in range(5):
        _add_market_and_outcomes(
            s,
            mid=5100 + idx,
            oid=51000 + idx * 100,
            topic="Sports",
            archetype="deck_steep_dislike",
            subtopic=f"steep_{idx}",
            volume_24h=9000.0 - idx,
            res_date=res_date,
            label=f"Steep{idx}",
        )
    for idx in range(20):
        _add_market_and_outcomes(
            s,
            mid=5200 + idx,
            oid=52000 + idx * 100,
            topic="Sports",
            archetype="deck_mild_dislike",
            subtopic=f"mild_{idx}",
            volume_24h=5000.0 - idx,
            res_date=res_date,
            label=f"Mild{idx}",
        )
    s.commit()

    def _fake_chat(_tag, _client, **_kw):
        _fake_chat.n += 1
        payload = json.dumps(
            {
                "prompt": f"Mapleton deck topup {_fake_chat.n} wins",
                "sub": "Settles on March 1, 2025.",
                "sub_sources": [{"sentence": 1, "input": "resolution_date"}],
                "payout_shape": "binary",
                "count_basis": "total",
                "date_basis": "publication",
            }
        )
        return SimpleNamespace(
            response=SimpleNamespace(
                choices=[SimpleNamespace(message=SimpleNamespace(content=payload))]
            )
        )

    _fake_chat.n = 0

    try:
        with patch.object(bank_mod, "complete_chat_detailed", side_effect=_fake_chat):
            res = await bank_mod.refresh_guess_rodeo_cards_bank(
                db,
                now_utc=NOW,
                client=object(),
                max_new_cards=30,
                stock_cards=(),
                owner_ratings_path=owner_file,
            )

        assert res["cards_active"] == 60
        assert res["feedback_passed_over_by_topic"]["Sports"] == 25
        assert res["feedback_taken_back_by_topic"]["Sports"] == 20
        assert res["feedback_passed_over_count"] == 5

        active_mids = {
            int(c.market_id)
            for c in s.scalars(
                select(GuessRodeoCard).where(GuessRodeoCard.active.is_(True))
            ).all()
        }
        assert all(5200 + i in active_mids for i in range(20))
        assert all(5100 + i not in active_mids for i in range(5))
    finally:
        s.close()
        engine.dispose()
