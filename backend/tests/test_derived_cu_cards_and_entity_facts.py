"""Tests for provenance-cited Entity-Fact graph, cross-world duels, and derived Rodeo cards."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from app.utils import guess_rodeo_bank as bank
from app.utils.derived_cu_review import rodeo_draft_id
from app.utils.entity_verified_facts import (
    CrossWorldCandidate,
    make_outcome_fact_resolver,
    propose_cross_world_shared_fact_duels,
    resolve_verified_entity_fact,
)
from app.utils.guess_rodeo_bank import (
    _compute_live_rodeo_card_answer,
    _is_owner_good_machine_row,
    load_served_rodeo_cards,
    refresh_guess_rodeo_cards_bank,
    sync_derived_rodeo_cards_for_markets,
)
from app.utils.guess_rodeo_card_kinds import (
    CardEligibilityError,
    compute_group_by_fact,
    propose_derived_market_rodeo_specs,
)


def _verified(fact_key: str, value: str, *, source: str = "wikidata", source_id: str = "Q123", property_id: str = "P27") -> dict:
    return {
        "verified_facts": {
            fact_key: {
                "value": value,
                "source": source,
                "source_id": source_id,
                "property_id": property_id,
            }
        }
    }


def _outcome(oid: int, name: str, prob: float, rp: int, *, kalshi_no_bid: bool = False) -> SimpleNamespace:
    return SimpleNamespace(
        id=oid,
        name=name,
        current_probability=prob,
        rendered_percent=rp,
        kalshi_no_bid=kalshi_no_bid,
        is_winner=None,
        resolution_source=None,
    )


def _award_market(outcomes: list[SimpleNamespace], *, name: str = "2028 Best Actor Award") -> SimpleNamespace:
    return SimpleNamespace(
        id=9001,
        name=name,
        status="open",
        mutually_exclusive=True,
        outcome_prices_are_independent=False,
        market_shape="one_winner_field",
        market_type="one_winner",
        description="Single winner field resolving to one nominee.",
        outcomes=outcomes,
    )


class TestVerifiedEntityFacts:
    def test_american_best_actor_group_by_fact_passes_and_refuses_unknown_mass(self):
        outcomes = [
            _outcome(1, "Jordan Mercer", 0.34, 34),
            _outcome(2, "Devon Halstead", 0.21, 21),
            _outcome(3, "Luca Bianchi", 0.28, 28),
            _outcome(4, "Henrik Lind", 0.16, 16),
            _outcome(5, "Kiran Patel", 0.01, 1),
        ]
        market = _award_market(outcomes)
        meta_ok = {
            1: _verified("country", "United States", source="wikidata", source_id="Q101"),
            2: _verified("country", "United States", source="wikidata", source_id="Q102"),
            3: _verified("country", "Italy", source="wikidata", source_id="Q103"),
            4: _verified("country", "Sweden", source="wikidata", source_id="Q104"),
            # 1% unknown stays within the <= 1% allowance
        }
        ans, matched, unknown = compute_group_by_fact(
            market,
            fact_key="country",
            target_value="United States",
            resolver=make_outcome_fact_resolver(meta_ok, for_full_field_sum=True),
        )
        assert ans == 55
        assert sorted(matched) == [1, 2]
        assert unknown == 1

        # Remove Henrik Lind (16% unknown > 1%) -> refused
        meta_missing = dict(meta_ok)
        meta_missing.pop(4)
        with pytest.raises(CardEligibilityError, match="unknown_share_exceeded"):
            compute_group_by_fact(
                market,
                fact_key="country",
                target_value="United States",
                resolver=make_outcome_fact_resolver(meta_missing, for_full_field_sum=True),
            )

    def test_rejects_model_inferred_missing_source_id_and_sensitive_facts(self):
        assert resolve_verified_entity_fact(
            _verified("country", "United States", source="model_inferred", source_id="m1"),
            "country",
            for_full_field_sum=True,
        ) is None
        assert resolve_verified_entity_fact(
            _verified("country", "United States", source="wikidata", source_id=""),
            "country",
            for_full_field_sum=True,
        ) is None
        assert resolve_verified_entity_fact(
            _verified("religion", "Example", source="wikidata", source_id="Q99"),
            "religion",
            for_full_field_sum=False,
        ) is None

    def test_tier2_handedness_blocked_from_full_field_sum_but_allowed_for_duels(self):
        meta = _verified("handedness", "left", source="espn", source_id="espn-77", property_id="throws")
        assert resolve_verified_entity_fact(meta, "handedness", for_full_field_sum=True) is None
        assert resolve_verified_entity_fact(meta, "handedness", for_full_field_sum=False) == "left"


class TestCrossWorldSharedFactDuels:
    def test_cincinnati_natives_and_lefty_duels_pair_across_domains(self):
        candidates = [
            CrossWorldCandidate(
                market_id=101,
                outcome_id=1001,
                entity_id=10,
                entity_name="Rowan Blake",
                topic="sports",
                prompt="Rowan Blake wins pro football MVP",
                percent=32,
                entity_metadata=_verified("birth_metro", "Cincinnati", source="espn", source_id="p-10", property_id="birthplace"),
            ),
            CrossWorldCandidate(
                market_id=102,
                outcome_id=1002,
                entity_id=20,
                entity_name="Maya Sterling",
                topic="entertainment",
                prompt="Maya Sterling wins Best Actress",
                percent=21,
                entity_metadata=_verified("birth_metro", "Cincinnati", source="wikidata", source_id="Q20", property_id="P19"),
            ),
            CrossWorldCandidate(
                market_id=201,
                outcome_id=2001,
                entity_id=30,
                entity_name="Samir Cole",
                topic="sports",
                prompt="Samir Cole throws 2 touchdowns",
                percent=44,
                entity_metadata=_verified("handedness", "left", source="espn", source_id="p-30", property_id="throws"),
            ),
            CrossWorldCandidate(
                market_id=202,
                outcome_id=2002,
                entity_id=40,
                entity_name="Elena Ward",
                topic="politics",
                prompt="Elena Ward wins the party nomination",
                percent=35,
                entity_metadata=_verified("handedness", "left", source="wikidata", source_id="Q40", property_id="P552"),
            ),
            # Same-domain peer (must NOT pair with Rowan Blake)
            CrossWorldCandidate(
                market_id=103,
                outcome_id=1003,
                entity_id=50,
                entity_name="Caleb Dunn",
                topic="sports",
                prompt="Caleb Dunn wins rushing title",
                percent=28,
                entity_metadata=_verified("birth_metro", "Cincinnati", source="espn", source_id="p-50", property_id="birthplace"),
            ),
            # Unverified source (must NOT pair)
            CrossWorldCandidate(
                market_id=104,
                outcome_id=1004,
                entity_id=60,
                entity_name="Nora Vance",
                topic="tech",
                prompt="Nora Vance wins CEO award",
                percent=29,
                entity_metadata=_verified("birth_metro", "Cincinnati", source="model_inferred", source_id="x-60"),
            ),
            # Lopsided gap > 25 pts (must NOT pair)
            CrossWorldCandidate(
                market_id=105,
                outcome_id=1005,
                entity_id=70,
                entity_name="Owen Park",
                topic="culture",
                prompt="Owen Park wins book prize",
                percent=75,
                entity_metadata=_verified("birth_metro", "Cincinnati", source="wikidata", source_id="Q70", property_id="P19"),
            ),
            # Near-tie gap < 3 pts (must NOT pair)
            CrossWorldCandidate(
                market_id=106,
                outcome_id=1006,
                entity_id=80,
                entity_name="Tessa Grant",
                topic="culture",
                prompt="Tessa Grant wins drama award",
                percent=31,
                entity_metadata=_verified("birth_metro", "Cincinnati", source="wikidata", source_id="Q80", property_id="P19"),
            ),
        ]
        duels = propose_cross_world_shared_fact_duels(candidates, min_gap_rp=3, max_gap_rp=25, limit=10)
        pair_ids = {frozenset((d.side_a.entity_id, d.side_b.entity_id)) for d in duels}
        assert frozenset((10, 20)) in pair_ids  # Rowan Blake (sports) vs Maya Sterling (entertainment)
        assert frozenset((30, 40)) in pair_ids  # Samir Cole (sports) vs Elena Ward (politics)
        # Disallowed pairs with Rowan Blake (entity 10):
        assert frozenset((10, 50)) not in pair_ids  # same-domain (sports vs sports)
        assert frozenset((10, 60)) not in pair_ids  # unverified model_inferred source
        assert frozenset((10, 70)) not in pair_ids  # lopsided gap (75 - 32 = 43 > 25)
        assert frozenset((10, 80)) not in pair_ids  # near-tie gap (32 - 31 = 1 < 3)

        cincy = next(d for d in duels if frozenset((d.side_a.entity_id, d.side_b.entity_id)) == frozenset((10, 20)))
        assert cincy.hook == "Both born in Cincinnati"
        assert cincy.higher_side == "a"
        assert cincy.gap_rp == 11

        lefty = next(d for d in duels if frozenset((d.side_a.entity_id, d.side_b.entity_id)) == frozenset((30, 40)))
        assert lefty.hook == "Both left-handed"
        assert lefty.higher_side == "a"
        assert lefty.gap_rp == 9


def _release_for_test(monkeypatch, cards) -> None:
    ids = frozenset(
        rodeo_draft_id(
            card_kind=card.card_kind,
            market_id=card.market_id,
            formula=card.formula,
            prompt=card.prompt,
            sub=card.sub,
        )
        for card in cards
    )
    monkeypatch.setattr(bank, "OWNER_RELEASED_DERIVED_IDS", ids)
    monkeypatch.setenv("RODEO_DERIVED_CU_LIVE_ENABLED", "1")


@pytest.mark.asyncio
@pytest.mark.parametrize("include_all", [False, True])
@pytest.mark.parametrize("switch_only", [False, True])
async def test_derived_serving_requires_both_switch_and_release(
    monkeypatch, include_all, switch_only
):
    card = SimpleNamespace(
        card_kind="one_of_two",
        tags={"source": "derived_cu"},
        market_id=1001,
        formula={"outcome_a_id": 1, "outcome_b_id": 2},
        prompt="Synthetic choice",
        sub="Two entries",
    )
    _release_for_test(monkeypatch, [card])
    if switch_only:
        monkeypatch.setattr(bank, "OWNER_RELEASED_DERIVED_IDS", frozenset())
    else:
        monkeypatch.delenv("RODEO_DERIVED_CU_LIVE_ENABLED")
    # Even a result that ignores the SQL restriction must not reach pricing.
    fake_rows = SimpleNamespace(all=lambda: [(card, None)])
    db = SimpleNamespace(execute=AsyncMock(return_value=fake_rows))
    with pytest.raises(bank.RodeoBankUnavailableError, match="no_live_rodeo_cards"):
        await load_served_rodeo_cards(db, include_all=include_all)
    db.execute.assert_awaited_once()
    query = db.execute.await_args.args[0]
    assert "guess_rodeo_cards.card_kind = 'single_outcome'" in str(
        query.compile(compile_kwargs={"literal_binds": True})
    )


class TestDerivedRodeoProposersAndLiveServing:
    def test_propose_derived_market_rodeo_specs_builds_all_four_kinds(self):
        outcomes = [
            _outcome(11, "Alpha", 0.42, 42),
            _outcome(12, "Bravo", 0.28, 28),
            _outcome(13, "Charlie", 0.18, 18),
            _outcome(14, "Delta", 0.12, 12),
        ]
        market = _award_market(outcomes, name="2028 Best Actor Award")
        meta = {
            11: _verified("country", "United States", source="wikidata", source_id="Q1"),
            12: _verified("country", "United States", source="wikidata", source_id="Q2"),
            13: _verified("country", "France", source="wikidata", source_id="Q3"),
            14: _verified("country", "France", source="wikidata", source_id="Q4"),
        }
        specs = propose_derived_market_rodeo_specs(
            market,
            fact_resolver=make_outcome_fact_resolver(meta, for_full_field_sum=True),
            verified_facts_snapshot=meta,
            group_fact_targets=[("country", "United States", "An American wins")],
        )
        by_kind = {s.card_kind: s for s in specs}
        assert set(by_kind.keys()) == {
            "everyone_but_favorite",
            "one_of_two",
            "sum_of_named_outcomes",
            "group_by_fact",
        }
        assert by_kind["everyone_but_favorite"].formula == {"favorite_outcome_id": 11}
        assert by_kind["everyone_but_favorite"].answer_rp == 58
        assert by_kind["one_of_two"].answer_rp == 60
        assert by_kind["sum_of_named_outcomes"].answer_rp == 58
        assert by_kind["group_by_fact"].answer_rp == 70
        assert "entity_metadata_by_outcome_id" in by_kind["group_by_fact"].formula

    def test_compute_live_rodeo_card_answer_withholds_when_constituent_withheld(self):
        outcomes = [
            _outcome(11, "Alpha", 0.40, 40),
            _outcome(12, "Bravo", 0.30, 30),
            _outcome(13, "Charlie", 0.20, 20),
            _outcome(14, "Delta", 0.10, 10),
        ]
        market = _award_market(outcomes)
        route_pcts = {11: 40, 12: 30, 13: 20, 14: 10}
        meta = {
            11: _verified("country", "United States", source="wikidata", source_id="Q1"),
            12: _verified("country", "United States", source="wikidata", source_id="Q2"),
            13: _verified("country", "Canada", source="wikidata", source_id="Q3"),
            14: _verified("country", "Canada", source="wikidata", source_id="Q4"),
        }

        ebf_card = SimpleNamespace(
            card_kind="everyone_but_favorite",
            outcome_id=None,
            formula={"favorite_outcome_id": 11},
        )
        ebf_no_id_card = SimpleNamespace(
            card_kind="everyone_but_favorite",
            outcome_id=None,
            formula={},
        )
        sum_card = SimpleNamespace(card_kind="sum_of_named_outcomes", outcome_id=None, formula={"outcome_ids": [12, 13]})
        oot_card = SimpleNamespace(card_kind="one_of_two", outcome_id=None, formula={"outcome_a_id": 11, "outcome_b_id": 12})
        grp_card = SimpleNamespace(
            card_kind="group_by_fact",
            outcome_id=None,
            formula={"fact_key": "country", "target_value": "United States"},
        )

        assert _compute_live_rodeo_card_answer(ebf_card, market, outcomes, route_pcts) == 60
        assert _compute_live_rodeo_card_answer(ebf_no_id_card, market, outcomes, route_pcts) is None
        assert _compute_live_rodeo_card_answer(sum_card, market, outcomes, route_pcts) == 50
        assert _compute_live_rodeo_card_answer(oot_card, market, outcomes, route_pcts) == 57
        assert _compute_live_rodeo_card_answer(
            grp_card, market, outcomes, route_pcts, entity_metadata_by_outcome_id=meta
        ) == 70

        # Live probability update re-prices immediately without changing stored card
        updated_outcomes = [
            _outcome(11, "Alpha", 0.50, 50),
            _outcome(12, "Bravo", 0.25, 25),
            _outcome(13, "Charlie", 0.15, 15),
            _outcome(14, "Delta", 0.10, 10),
        ]
        updated_pcts = {11: 50, 12: 25, 13: 15, 14: 10}
        assert _compute_live_rodeo_card_answer(ebf_card, market, updated_outcomes, updated_pcts) == 50
        assert _compute_live_rodeo_card_answer(
            grp_card, market, updated_outcomes, updated_pcts, entity_metadata_by_outcome_id=meta
        ) == 75

        # Withholding a constituent quote cleanly withholds affected derived cards
        assert _compute_live_rodeo_card_answer(
            sum_card, market, outcomes, route_pcts, withheld_outcome_ids={13}
        ) is None
        assert _compute_live_rodeo_card_answer(
            oot_card, market, outcomes, route_pcts, withheld_outcome_ids={12}
        ) is None
        assert _compute_live_rodeo_card_answer(
            ebf_card, market, outcomes, route_pcts, withheld_outcome_ids={11}
        ) is None
        assert _compute_live_rodeo_card_answer(
            grp_card, market, outcomes, route_pcts, withheld_outcome_ids={12}, entity_metadata_by_outcome_id=meta
        ) is None

        # Saved favorite_outcome_id mismatch (favorite flips 11 -> 12) must withhold the card.
        flipped_outcomes = [
            _outcome(11, "Alpha", 0.25, 25),
            _outcome(12, "Bravo", 0.50, 50),
            _outcome(13, "Charlie", 0.15, 15),
            _outcome(14, "Delta", 0.10, 10),
        ]
        flipped_pcts = {11: 25, 12: 50, 13: 15, 14: 10}
        assert _compute_live_rodeo_card_answer(ebf_card, market, flipped_outcomes, flipped_pcts) is None

        # Route-blended probabilities override raw outcome probabilities for one_of_two.
        raw_tied_outcomes = [
            _outcome(11, "Alpha", 0.40, 40),
            _outcome(12, "Bravo", 0.40, 40),
            _outcome(13, "Charlie", 0.10, 10),
            _outcome(14, "Delta", 0.10, 10),
        ]
        assert _compute_live_rodeo_card_answer(
            oot_card,
            market,
            raw_tied_outcomes,
            {11: 55, 12: 25, 13: 10, 14: 10},
            route_probabilities={11: 0.55, 12: 0.25, 13: 0.10, 14: 0.10},
        ) == 69

    @pytest.mark.asyncio
    async def test_load_served_rodeo_cards_serves_derived_kinds_and_withholds_stale_constituents(
        self, monkeypatch
    ):
        now = datetime(2024, 6, 15, 20, 0, tzinfo=timezone.utc)
        market = SimpleNamespace(
            id=7001,
            name="2028 Best Actor Award",
            status="open",
            mutually_exclusive=True,
            outcome_prices_are_independent=False,
            market_shape="one_winner_field",
            market_type="one_winner",
            event_id=None,
            resolution_date=now + timedelta(days=90),
            description="Single winner field.",
            volume_24h=50000.0,
            sport=None,
        )
        outcomes = [
            SimpleNamespace(id=11, market_id=7001, name="Alpha", current_probability=0.40, kalshi_no_bid=False, is_winner=None, resolution_source=None),
            SimpleNamespace(id=12, market_id=7001, name="Bravo", current_probability=0.30, kalshi_no_bid=False, is_winner=None, resolution_source=None),
            SimpleNamespace(id=13, market_id=7001, name="Charlie", current_probability=0.20, kalshi_no_bid=False, is_winner=None, resolution_source=None),
            SimpleNamespace(id=14, market_id=7001, name="Delta", current_probability=0.10, kalshi_no_bid=False, is_winner=None, resolution_source=None),
        ]
        meta = {
            11: _verified("country", "United States", source="wikidata", source_id="Q1"),
            12: _verified("country", "United States", source="wikidata", source_id="Q2"),
            13: _verified("country", "Canada", source="wikidata", source_id="Q3"),
            14: _verified("country", "Canada", source="wikidata", source_id="Q4"),
        }
        cards = [
            SimpleNamespace(
                id=1, card_kind="single_outcome", market_id=7001, outcome_id=11,
                formula={}, prompt="Alpha wins the 2028 Best Actor Award",
                sub="Lead contender for the acting award.", topic="Screen and music",
                tags={"source": "daily_stock"}, version=1, active=True,
            ),
            SimpleNamespace(
                id=2, card_kind="everyone_but_favorite", market_id=7001, outcome_id=None,
                formula={"favorite_outcome_id": 11}, prompt="Someone other than Alpha wins the 2028 Best Actor Award",
                sub="Every other contender in the field besides Alpha.", topic="Screen and music",
                tags={"source": "daily_stock"}, version=1, active=True,
            ),
            SimpleNamespace(
                id=3, card_kind="sum_of_named_outcomes", market_id=7001, outcome_id=None,
                formula={"outcome_ids": [12, 13]},
                prompt="Bravo or Charlie wins the 2028 Best Actor Award",
                sub="Any of the two named contenders.", topic="Screen and music",
                tags={"source": "daily_stock"}, version=1, active=True,
            ),
            SimpleNamespace(
                id=4, card_kind="one_of_two", market_id=7001, outcome_id=None,
                formula={"outcome_a_id": 11, "outcome_b_id": 12},
                prompt="Between Alpha and Bravo, Alpha finishes ahead",
                sub="Alpha against Bravo.", topic="Screen and music",
                tags={"source": "daily_stock"}, version=1, active=True,
            ),
            SimpleNamespace(
                id=5, card_kind="group_by_fact", market_id=7001, outcome_id=None,
                formula={"fact_key": "country", "target_value": "United States"},
                prompt="An American wins the 2028 Best Actor Award",
                sub="Contenders verified from the United States.", topic="Screen and music",
                tags={"source": "daily_stock"}, version=1, active=True,
            ),
        ]

        fake_result = SimpleNamespace(
            all=lambda: [(c, market) for c in cards],
            scalars=lambda: SimpleNamespace(all=lambda: outcomes),
        )
        db = SimpleNamespace(execute=AsyncMock(return_value=fake_result))

        async def _fake_scalars(_db, _stmt):
            return outcomes

        with (
            patch("app.utils.guess_rodeo_bank._blocked_daily_market_ids_today_and_ahead", AsyncMock(return_value=set())),
            patch("app.utils.guess_rodeo_bank._db_scalars_all", side_effect=_fake_scalars),
            patch("app.utils.guess_rodeo_bank._db_scalar", AsyncMock(return_value=None)),
            patch(
                "app.utils.guess_rodeo_bank.withheld_price_outcome_ids_for_markets",
                AsyncMock(return_value={7001: set()}),
            ),
            patch(
                "app.utils.guess_rodeo_bank._market_route_outcome_percents",
                return_value={11: 40, 12: 30, 13: 20, 14: 10},
            ),
            patch(
                "app.utils.guess_rodeo_bank._market_route_outcome_probabilities",
                return_value={11: 0.40, 12: 0.30, 13: 0.20, 14: 0.10},
            ),
            patch(
                "app.utils.guess_rodeo_bank.set_committed_value",
                side_effect=lambda obj, attr, val: setattr(obj, attr, val),
            ),
        ):
            # A released card, a pending control and an ordinary card share a market.
            _release_for_test(monkeypatch, cards[1:2])
            limited = await load_served_rodeo_cards(db, now_utc=now, include_all=True)
            assert [c["card_id"] for c in limited["cards"]] == [1, 2]
            for change in (
                {"prompt": "Rewritten"},
                {"sub": "Edited"},
                {"formula": {"favorite_outcome_id": 12}},
                {"formula": {}},
            ):
                with patch.multiple(cards[1], **change):
                    assert not bank._passes_derived_release(cards[1], bank.OWNER_RELEASED_DERIVED_IDS)
                    edited = await load_served_rodeo_cards(db, now_utc=now, include_all=True)
                    assert [c["card_id"] for c in edited["cards"]] == [1]

            _release_for_test(monkeypatch, cards[1:])
            res = await load_served_rodeo_cards(
                db,
                now_utc=now,
                include_all=True,
                entity_metadata_by_outcome_id=meta,
            )

        answers = {c["card_kind"]: c["answer"] for c in res["cards"]}
        assert answers == {
            "single_outcome": 40,
            "everyone_but_favorite": 60,
            "sum_of_named_outcomes": 50,
            "one_of_two": 57,
            "group_by_fact": 70,
        }

        # Withhold outcome 12 -> cards 2, 3, 4, 5 are withheld while single_outcome (outcome 11) stays live.
        with (
            patch("app.utils.guess_rodeo_bank._blocked_daily_market_ids_today_and_ahead", AsyncMock(return_value=set())),
            patch("app.utils.guess_rodeo_bank._db_scalars_all", side_effect=_fake_scalars),
            patch("app.utils.guess_rodeo_bank._db_scalar", AsyncMock(return_value=None)),
            patch(
                "app.utils.guess_rodeo_bank.withheld_price_outcome_ids_for_markets",
                AsyncMock(return_value={7001: {12}}),
            ),
            patch(
                "app.utils.guess_rodeo_bank._market_route_outcome_percents",
                return_value={11: 40, 13: 20, 14: 10},
            ),
            patch(
                "app.utils.guess_rodeo_bank._market_route_outcome_probabilities",
                return_value={11: 0.40, 13: 0.20, 14: 0.10},
            ),
            patch(
                "app.utils.guess_rodeo_bank.set_committed_value",
                side_effect=lambda obj, attr, val: setattr(obj, attr, val),
            ),
        ):
            res_withheld = await load_served_rodeo_cards(
                db,
                now_utc=now,
                include_all=True,
                entity_metadata_by_outcome_id=meta,
            )

        assert [c["card_kind"] for c in res_withheld["cards"]] == ["single_outcome"]

    @pytest.mark.asyncio
    async def test_favorite_flip_id_consistency_and_route_blended_one_of_two(self, monkeypatch):
        now = datetime(2024, 6, 15, 20, 0, tzinfo=timezone.utc)
        market = SimpleNamespace(
            id=7002,
            name="2028 Best Actor Award",
            status="open",
            mutually_exclusive=True,
            outcome_prices_are_independent=False,
            market_shape="one_winner_field",
            market_type="one_winner",
            event_id=None,
            resolution_date=now + timedelta(days=90),
            description="Single winner field.",
            volume_24h=50000.0,
            sport=None,
        )
        # Raw probabilities intentionally tie (0.40 vs 0.40) while route blend favors Alpha (0.55 vs 0.25).
        outcomes = [
            SimpleNamespace(id=21, market_id=7002, name="Alpha", current_probability=0.40, kalshi_no_bid=False, is_winner=None, resolution_source=None),
            SimpleNamespace(id=22, market_id=7002, name="Bravo", current_probability=0.40, kalshi_no_bid=False, is_winner=None, resolution_source=None),
            SimpleNamespace(id=23, market_id=7002, name="Charlie", current_probability=0.10, kalshi_no_bid=False, is_winner=None, resolution_source=None),
            SimpleNamespace(id=24, market_id=7002, name="Delta", current_probability=0.10, kalshi_no_bid=False, is_winner=None, resolution_source=None),
        ]
        cards = [
            SimpleNamespace(
                id=10, card_kind="everyone_but_favorite", market_id=7002, outcome_id=None,
                formula={"favorite_outcome_id": 21},
                prompt="Someone other than Alpha wins the 2028 Best Actor Award",
                sub="Every other contender in the field besides Alpha.", topic="Screen and music",
                tags={"source": "derived_cu"}, version=1, active=True,
            ),
            SimpleNamespace(
                id=11, card_kind="one_of_two", market_id=7002, outcome_id=None,
                formula={"outcome_a_id": 21, "outcome_b_id": 22},
                prompt="Between Alpha and Bravo, Alpha finishes ahead",
                sub="Alpha against Bravo.", topic="Screen and music",
                tags={"source": "derived_cu"}, version=1, active=True,
            ),
        ]
        _release_for_test(monkeypatch, cards)
        fake_result = SimpleNamespace(all=lambda: [(c, market) for c in cards])
        db = SimpleNamespace(execute=AsyncMock(return_value=fake_result))

        async def _fake_scalars(_db, _stmt):
            return outcomes

        # Same-ID control: Alpha stays #1 at 45% (route blend 0.55 vs 0.25 for one_of_two -> 69%).
        with (
            patch("app.utils.guess_rodeo_bank._blocked_daily_market_ids_today_and_ahead", AsyncMock(return_value=set())),
            patch("app.utils.guess_rodeo_bank._db_scalars_all", side_effect=_fake_scalars),
            patch("app.utils.guess_rodeo_bank._db_scalar", AsyncMock(return_value=None)),
            patch("app.utils.guess_rodeo_bank.withheld_price_outcome_ids_for_markets", AsyncMock(return_value={7002: set()})),
            patch("app.utils.guess_rodeo_bank._market_route_outcome_percents", return_value={21: 55, 22: 25, 23: 10, 24: 10}),
            patch("app.utils.guess_rodeo_bank._market_route_outcome_probabilities", return_value={21: 0.55, 22: 0.25, 23: 0.10, 24: 0.10}),
            patch("app.utils.guess_rodeo_bank.set_committed_value", side_effect=lambda obj, attr, val: setattr(obj, attr, val)),
        ):
            same_id_res = await load_served_rodeo_cards(db, now_utc=now, include_all=True)

        same_answers = {c["card_kind"]: c["answer"] for c in same_id_res["cards"]}
        assert same_answers == {
            "everyone_but_favorite": 45,
            "one_of_two": 69,  # Route-blended 0.55 / (0.55 + 0.25), NOT raw 0.40 / 0.80 = 50%
        }

        # Favorite flips: Bravo (22) overtakes Alpha (21) -> everyone_but_favorite withheld!
        with (
            patch("app.utils.guess_rodeo_bank._blocked_daily_market_ids_today_and_ahead", AsyncMock(return_value=set())),
            patch("app.utils.guess_rodeo_bank._db_scalars_all", side_effect=_fake_scalars),
            patch("app.utils.guess_rodeo_bank._db_scalar", AsyncMock(return_value=None)),
            patch("app.utils.guess_rodeo_bank.withheld_price_outcome_ids_for_markets", AsyncMock(return_value={7002: set()})),
            patch("app.utils.guess_rodeo_bank._market_route_outcome_percents", return_value={21: 25, 22: 55, 23: 10, 24: 10}),
            patch("app.utils.guess_rodeo_bank._market_route_outcome_probabilities", return_value={21: 0.25, 22: 0.55, 23: 0.10, 24: 0.10}),
            patch("app.utils.guess_rodeo_bank.set_committed_value", side_effect=lambda obj, attr, val: setattr(obj, attr, val)),
        ):
            flipped_res = await load_served_rodeo_cards(db, now_utc=now, include_all=True)

        flipped_answers = {c["card_kind"]: c["answer"] for c in flipped_res["cards"]}
        assert "everyone_but_favorite" not in flipped_answers
        assert flipped_answers == {"one_of_two": 31}

    @pytest.mark.asyncio
    async def test_sync_derived_cards_persists_embedded_facts_and_serves_without_read_side_meta(self, monkeypatch):
        now = datetime(2024, 6, 15, 20, 0, tzinfo=timezone.utc)
        market = SimpleNamespace(
            id=7003,
            name="2028 Best Actor Award",
            status="open",
            mutually_exclusive=True,
            outcome_prices_are_independent=False,
            market_shape="one_winner_field",
            market_type="one_winner",
            event_id=None,
            resolution_date=now + timedelta(days=90),
            description="Single winner field.",
            volume_24h=75000.0,
            market_metadata={"discover_llm_view": {"domain": "entertainment", "sub_category": "awards"}},
            sport=None,
        )
        outcomes = [
            SimpleNamespace(id=31, market_id=7003, name="Alpha", current_probability=0.42, kalshi_no_bid=False, is_winner=None, resolution_source=None),
            SimpleNamespace(id=32, market_id=7003, name="Bravo", current_probability=0.28, kalshi_no_bid=False, is_winner=None, resolution_source=None),
            SimpleNamespace(id=33, market_id=7003, name="Charlie", current_probability=0.18, kalshi_no_bid=False, is_winner=None, resolution_source=None),
            SimpleNamespace(id=34, market_id=7003, name="Delta", current_probability=0.12, kalshi_no_bid=False, is_winner=None, resolution_source=None),
        ]
        meta = {
            31: _verified("country", "United States", source="wikidata", source_id="Q1"),
            32: _verified("country", "United States", source="wikidata", source_id="Q2"),
            33: _verified("country", "France", source="wikidata", source_id="Q3"),
            34: _verified("country", "France", source="wikidata", source_id="Q4"),
        }
        added: list = []
        sync_db = SimpleNamespace(add=lambda obj: added.append(obj))
        existing_derived: dict = {}
        by_topic = {"Sports": 0, "Screen and music": 0, "Space and tech": 0, "World and money": 0}

        with (
            patch("app.utils.guess_rodeo_bank.get_discover_llm_view", return_value={"domain": "entertainment", "sub_category": "awards"}),
            patch("app.utils.guess_rodeo_bank.rodeo_topic", return_value="Screen and music"),
            patch("app.utils.guess_rodeo_bank._market_route_outcome_percents", return_value={31: 42, 32: 28, 33: 18, 34: 12}),
            patch("app.utils.guess_rodeo_bank._market_route_outcome_probabilities", return_value={31: 0.42, 32: 0.28, 33: 0.18, 34: 0.12}),
        ):
            synced = await sync_derived_rodeo_cards_for_markets(
                sync_db,
                markets=[market],
                outcomes_by_market={7003: outcomes},
                withheld_by_market={7003: set()},
                events_by_id={},
                existing_derived_by_key=existing_derived,
                by_topic=by_topic,
                max_per_topic=50,
                max_derived_per_run=6,
                now=now,
                entity_metadata_by_outcome_id=meta,
                group_fact_targets=[("country", "United States", "An American wins")],
            )

        assert synced == 4
        assert {c.card_kind for c in added} == {
            "everyone_but_favorite",
            "one_of_two",
            "sum_of_named_outcomes",
            "group_by_fact",
        }
        for idx, card in enumerate(added, start=100):
            card.id = idx
            assert card.outcome_id is None
            assert card.tags["source"] == "derived_cu"

        # Serve persisted cards WITHOUT passing entity_metadata_by_outcome_id on read!
        _release_for_test(monkeypatch, added)
        fake_result = SimpleNamespace(all=lambda: [(c, market) for c in added])
        read_db = SimpleNamespace(execute=AsyncMock(return_value=fake_result))

        async def _fake_scalars(_db, _stmt):
            return outcomes

        with (
            patch("app.utils.guess_rodeo_bank._blocked_daily_market_ids_today_and_ahead", AsyncMock(return_value=set())),
            patch("app.utils.guess_rodeo_bank._db_scalars_all", side_effect=_fake_scalars),
            patch("app.utils.guess_rodeo_bank._db_scalar", AsyncMock(return_value=None)),
            patch("app.utils.guess_rodeo_bank.withheld_price_outcome_ids_for_markets", AsyncMock(return_value={7003: set()})),
            patch("app.utils.guess_rodeo_bank._market_route_outcome_percents", return_value={31: 42, 32: 28, 33: 18, 34: 12}),
            patch("app.utils.guess_rodeo_bank._market_route_outcome_probabilities", return_value={31: 0.42, 32: 0.28, 33: 0.18, 34: 0.12}),
            patch("app.utils.guess_rodeo_bank.set_committed_value", side_effect=lambda obj, attr, val: setattr(obj, attr, val)),
        ):
            served = await load_served_rodeo_cards(read_db, now_utc=now, include_all=True)

        assert {c["card_kind"]: c["answer"] for c in served["cards"]} == {
            "everyone_but_favorite": 58,
            "one_of_two": 60,
            "sum_of_named_outcomes": 58,
            "group_by_fact": 70,
        }

        # Re-run sync after favorite flips (32 overtakes 31) -> old everyone_but_favorite deactivates!
        with (
            patch("app.utils.guess_rodeo_bank.get_discover_llm_view", return_value={"domain": "entertainment", "sub_category": "awards"}),
            patch("app.utils.guess_rodeo_bank.rodeo_topic", return_value="Screen and music"),
            patch("app.utils.guess_rodeo_bank._market_route_outcome_percents", return_value={31: 20, 32: 50, 33: 18, 34: 12}),
            patch("app.utils.guess_rodeo_bank._market_route_outcome_probabilities", return_value={31: 0.20, 32: 0.50, 33: 0.18, 34: 0.12}),
        ):
            await sync_derived_rodeo_cards_for_markets(
                sync_db,
                markets=[market],
                outcomes_by_market={7003: outcomes},
                withheld_by_market={7003: set()},
                events_by_id={},
                existing_derived_by_key=existing_derived,
                by_topic={"Sports": 0, "Screen and music": 0, "Space and tech": 0, "World and money": 0},
                max_per_topic=50,
                max_derived_per_run=0,
                now=now,
            )

        old_ebf = next(c for c in added if c.card_kind == "everyone_but_favorite")
        assert old_ebf.active is False

    @pytest.mark.asyncio
    async def test_refresh_bank_survives_owner_rated_derived_card_without_outcome_id(self):
        now = datetime(2024, 6, 15, 20, 0, tzinfo=timezone.utc)
        market = SimpleNamespace(
            id=7004,
            name="2028 Best Actor Award",
            status="open",
            mutually_exclusive=True,
            outcome_prices_are_independent=False,
            market_shape="one_winner_field",
            market_type="one_winner",
            event_id=None,
            group_id=None,
            canonical_market_key=None,
            resolution_date=now + timedelta(days=90),
            description="Single winner field.",
            volume_24h=75000.0,
            market_metadata={"discover_llm_view": {"domain": "entertainment", "sub_category": "awards"}},
            sport=None,
        )
        outcomes = [
            SimpleNamespace(id=41, market_id=7004, name="Alpha", current_probability=0.42, kalshi_no_bid=False, is_winner=None, resolution_source=None),
            SimpleNamespace(id=42, market_id=7004, name="Bravo", current_probability=0.28, kalshi_no_bid=False, is_winner=None, resolution_source=None),
            SimpleNamespace(id=43, market_id=7004, name="Charlie", current_probability=0.18, kalshi_no_bid=False, is_winner=None, resolution_source=None),
            SimpleNamespace(id=44, market_id=7004, name="Delta", current_probability=0.12, kalshi_no_bid=False, is_winner=None, resolution_source=None),
        ]
        derived_card = SimpleNamespace(
            id=200,
            card_kind="everyone_but_favorite",
            market_id=7004,
            outcome_id=None,
            event_id=None,
            formula={"favorite_outcome_id": 41},
            card_key="derived:ebf:7004:41",
            prompt="Someone other than Alpha wins the 2028 Best Actor Award",
            sub="Every other contender in the field besides Alpha.",
            topic="Screen and music",
            tags={"source": "derived_cu", "card_kind": "everyone_but_favorite"},
            active=True,
            version=1,
            updated_at=now,
        )

        # Even if the owner rates the derived card's prompt "good", it must not enter single-outcome owner_good_rows.
        with patch("app.utils.guess_rodeo_bank.owner_card_rating_for_statement", return_value="good"):
            assert _is_owner_good_machine_row(derived_card) is False

        call_seq = {"n": 0}

        async def _fake_scalars(_stmt):
            call_seq["n"] += 1
            if call_seq["n"] == 1:
                return SimpleNamespace(all=lambda: [derived_card])
            return SimpleNamespace(all=lambda: outcomes)

        db = SimpleNamespace(
            scalars=_fake_scalars,
            commit=AsyncMock(),
            add=lambda _obj: None,
        )

        with (
            patch("app.utils.guess_rodeo_bank.scan_rodeo_open_markets", AsyncMock(return_value=[market])),
            patch("app.utils.guess_rodeo_bank.withheld_price_outcome_ids_for_markets", AsyncMock(return_value={7004: set()})),
            patch("app.utils.guess_rodeo_bank._load_grade_block_entries", AsyncMock(return_value={})),
            patch("app.utils.guess_rodeo_bank._load_thumbs_down_retired_card_ids", AsyncMock(return_value=set())),
            patch("app.utils.guess_rodeo_bank._load_rodeo_player_rating_rows", AsyncMock(return_value=[])),
            patch("app.utils.guess_rodeo_bank.load_owner_card_ratings_rows", return_value=[]),
            patch("app.utils.guess_rodeo_bank.owner_card_rating_for_statement", return_value="good"),
            patch("app.utils.guess_rodeo_bank._market_route_outcome_percents", return_value={41: 42, 42: 28, 43: 18, 44: 12}),
            patch("app.utils.guess_rodeo_bank._market_route_outcome_probabilities", return_value={41: 0.42, 42: 0.28, 43: 0.18, 44: 0.12}),
            patch("app.utils.guess_rodeo_bank.set_committed_value", side_effect=lambda obj, attr, val: setattr(obj, attr, val)),
        ):
            summary = await refresh_guess_rodeo_cards_bank(
                db,
                now_utc=now,
                stock_cards=[],
                max_new_cards=0,
                max_derived_per_run=0,
            )

        assert summary["terminal"] == "complete"
        assert derived_card.active is True
