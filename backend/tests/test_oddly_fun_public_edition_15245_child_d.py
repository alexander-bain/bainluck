"""Guard tests for #15245 Child D: public reminder edition builder, verifier, store, and route.

All entities, IDs, and claims in this file are invented test fixtures on static
``2024-06-*`` dates (no production names, live cards, or wall-clock dates).
"""

from __future__ import annotations

import json
import pathlib
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.services.database import get_db
from app.routes import guess as guess_routes
from app.services import oddly_fun_public_edition_store as edition_store
from app.utils.oddly_fun_public_edition import (
    FIXED_MARKET_TAILS,
    PUBLIC_EDITION_SCHEMA_VERSION,
    build_public_reminder_edition,
)

NOW_UTC = datetime(2024, 6, 15, 14, 0, 0, tzinfo=timezone.utc)  # 7:00 a.m. PT
DAY_PT = "2024-06-15"


def _iso(dt: datetime) -> str:
    return dt.isoformat()


def _market_item(
    market_id: int,
    name: str,
    outcomes: list[dict[str, Any]],
    *,
    observed_at: datetime | None = None,
    canonical_market_key: str | None = None,
    email_slots: dict[str, Any] | None = None,
    landing_check: dict[str, Any] | None = None,
    **extra: Any,
) -> dict[str, Any]:
    obs = observed_at if "observed_at_override" not in extra else extra.pop("observed_at_override")
    data: dict[str, Any] = {
        "id": market_id,
        "name": name,
        "status": extra.pop("status", "open"),
        "top_outcomes": outcomes,
        "canonical_market_key": canonical_market_key or f"story:mkt:{market_id}",
        "resolution_date": extra.pop("resolution_date", "2024-12-31T23:59:59+00:00"),
        "volume_24h": extra.pop("volume_24h", 60000.0),
    }
    if obs is not None:
        data["price_observed_at"] = _iso(obs)
    if email_slots is not None:
        data["email_slots"] = email_slots
    if landing_check is not None:
        data["landing_check"] = landing_check
    data.update(extra)
    return {"type": "futures", "data": data}


def _binary_item(
    market_id: int,
    claim_name: str,
    yes_prob: float,
    no_prob: float,
    *,
    observed_at: datetime | None = None,
    email_slots: dict[str, Any] | None = None,
    **extra: Any,
) -> dict[str, Any]:
    obs = NOW_UTC - timedelta(minutes=20) if observed_at is None and "allow_missing_obs" not in extra else observed_at
    extra.pop("allow_missing_obs", None)
    return _market_item(
        market_id,
        claim_name,
        [
            {"id": market_id * 10 + 1, "name": "Yes", "probability": yes_prob, "rank": 1},
            {"id": market_id * 10 + 2, "name": "No", "probability": no_prob, "rank": 2},
        ],
        observed_at=obs,
        email_slots=email_slots,
        **extra,
    )


def _valid_fallback_a(mid: int = 9001) -> dict[str, Any]:
    return _binary_item(
        mid,
        "Mapleton Civic Chorus wins the regional prize in 2024",
        0.64,
        0.36,
        observed_at=NOW_UTC - timedelta(minutes=15),
        email_slots={"template": "level", "claim": "of Mapleton Civic Chorus winning the regional prize"},
    )


def _valid_fallback_b(mid: int = 9002) -> dict[str, Any]:
    return _binary_item(
        mid,
        "Harbor Ferry Line adds a winter route in 2024",
        0.22,
        0.78,
        observed_at=NOW_UTC - timedelta(minutes=10),
        email_slots={"template": "side", "claim": "Harbor Ferry Line adding a winter route"},
    )


def _game_item(
    event_id: int,
    *,
    status: str = "upcoming",
    away_team: str = "Silver Creek Otters",
    home_team: str = "Oakridge Pines",
    hero_home: float = 0.62,
    hero_away: float = 0.38,
    observed_at: datetime | None = None,
    score_observed_at: datetime | None = None,
    away_score: int | None = None,
    home_score: int | None = None,
    commence_time: datetime | None = None,
    **extra: Any,
) -> dict[str, Any]:
    data: dict[str, Any] = {
        "id": event_id,
        "away_team": away_team,
        "home_team": home_team,
        "status": status,
        "hero_probability": hero_home,
        "hero_probability_away": hero_away,
        "canonical_market_key": f"story:game:{event_id}",
    }
    if commence_time is not None:
        data["commence_time"] = _iso(commence_time)
    elif status == "upcoming":
        data["commence_time"] = _iso(NOW_UTC + timedelta(hours=5))
    if observed_at is not None:
        data["hero_probability_observed_at"] = _iso(observed_at)
    if score_observed_at is not None:
        data["score_observed_at"] = _iso(score_observed_at)
    if away_score is not None:
        data["away_score"] = away_score
    if home_score is not None:
        data["home_score"] = home_score
    data.update(extra)
    return {"type": "event", "data": data}


def _feed(*items: dict[str, Any], as_of: datetime = NOW_UTC, edition: str = "ed-june-15") -> dict[str, Any]:
    return {"edition": edition, "as_of": _iso(as_of), "items": list(items)}


class TestFreshnessBounds:
    def test_market_6h_boundary_accepts_inside_and_rejects_outside(self):
        edge_ok = _binary_item(
            101,
            "Cedar Ridge Tram opens before October",
            0.58,
            0.42,
            observed_at=NOW_UTC - timedelta(hours=6),
            email_slots={"template": "level", "claim": "of Cedar Ridge Tram opening before October"},
        )
        ok_res = build_public_reminder_edition(
            _feed(edge_ok, _valid_fallback_a(), _valid_fallback_b()),
            now=NOW_UTC,
        )
        assert ok_res["status"] == "ready"
        assert [s["card_id"] for s in ok_res["slots"]] == [101, 9001]

        edge_old = _binary_item(
            102,
            "Cedar Ridge Tram opens before October",
            0.58,
            0.42,
            observed_at=NOW_UTC - timedelta(hours=6, seconds=1),
            email_slots={"template": "level", "claim": "of Cedar Ridge Tram opening before October"},
        )
        stale_res = build_public_reminder_edition(
            _feed(edge_old, _valid_fallback_a(), _valid_fallback_b()),
            now=NOW_UTC,
        )
        assert stale_res["status"] == "ready"
        assert [s["card_id"] for s in stale_res["slots"]] == [9001, 9002]
        assert any(r["card_id"] == 102 and r["reason"] == "stale_observation" for r in stale_res["skipped"])

    def test_pregame_2h_boundary_accepts_inside_and_rejects_outside(self):
        edge_ok = _game_item(
            201,
            status="upcoming",
            observed_at=NOW_UTC - timedelta(hours=2),
        )
        ok_res = build_public_reminder_edition(_feed(edge_ok, _valid_fallback_a()), now=NOW_UTC)
        assert ok_res["status"] == "ready"
        assert ok_res["slots"][0]["card_id"] == 201
        assert ok_res["slots"][0]["kind"] == "game"
        assert ok_res["slots"][0]["away"]["percent"] == 38
        assert ok_res["slots"][0]["home"]["percent"] == 62

        edge_old = _game_item(
            202,
            status="upcoming",
            observed_at=NOW_UTC - timedelta(hours=2, seconds=1),
        )
        stale_res = build_public_reminder_edition(
            _feed(edge_old, _valid_fallback_a(), _valid_fallback_b()),
            now=NOW_UTC,
        )
        assert [s["card_id"] for s in stale_res["slots"]] == [9001, 9002]
        assert any(r["card_id"] == 202 and r["reason"] == "stale_observation" for r in stale_res["skipped"])

    def test_live_score_and_live_chance_2m_boundaries(self):
        live_score_ok = _game_item(
            301,
            status="live",
            score_observed_at=NOW_UTC - timedelta(minutes=2),
            observed_at=NOW_UTC - timedelta(seconds=30),
            away_score=4,
            home_score=7,
        )
        live_chance_ok = _game_item(
            302,
            status="live",
            away_team="Bayview Gulls",
            home_team="Redwood Hawks",
            observed_at=NOW_UTC - timedelta(minutes=2),
        )
        ok_res = build_public_reminder_edition(_feed(live_score_ok, live_chance_ok), now=NOW_UTC)
        assert [s["card_id"] for s in ok_res["slots"]] == [301, 302]
        assert ok_res["slots"][0]["template"] == "score"
        assert ok_res["slots"][1]["template"] == "game_chance"

        live_score_old = _game_item(
            303,
            status="live",
            score_observed_at=NOW_UTC - timedelta(minutes=2, seconds=1),
            away_score=4,
            home_score=7,
        )
        live_chance_old = _game_item(
            304,
            status="live",
            observed_at=NOW_UTC - timedelta(minutes=2, seconds=1),
        )
        old_res = build_public_reminder_edition(
            _feed(live_score_old, live_chance_old, _valid_fallback_a(), _valid_fallback_b()),
            now=NOW_UTC,
        )
        assert [s["card_id"] for s in old_res["slots"]] == [9001, 9002]

    def test_fresh_cache_with_old_or_future_or_missing_observation_fails(self):
        fresh_cache_old_obs = _binary_item(
            401,
            "Millbrook Observatory discovers a comet in 2024",
            0.41,
            0.59,
            observed_at=NOW_UTC - timedelta(hours=7),
        )
        future_obs = _binary_item(
            402,
            "Northwind Harbor freezes in winter",
            0.35,
            0.65,
            observed_at=NOW_UTC + timedelta(seconds=1),
        )
        missing_obs = _binary_item(
            403,
            "Westvale Library opens on Sundays",
            0.70,
            0.30,
            observed_at=None,
            allow_missing_obs=True,
        )
        res = build_public_reminder_edition(
            _feed(
                fresh_cache_old_obs,
                future_obs,
                missing_obs,
                _valid_fallback_a(),
                _valid_fallback_b(),
                as_of=NOW_UTC - timedelta(seconds=5),
            ),
            now=NOW_UTC,
        )
        assert [s["card_id"] for s in res["slots"]] == [9001, 9002]
        reasons = {r["card_id"]: r["reason"] for r in res["skipped"]}
        assert reasons[401] == "stale_observation"
        assert reasons[402] == "future_timestamp"
        assert reasons[403] == "missing_observation_time"


class TestVisibilityParityAndSettledExclusion:
    def test_hidden_settled_partial_and_title_stale_cards_emit_zero_lines(self):
        hidden_card = _binary_item(501, "Pinecrest Cup happens", 0.52, 0.48, hidden=True)
        user_hidden = _binary_item(502, "Pinecrest Cup part two", 0.52, 0.48, user_hidden=True)
        settled_market = _market_item(
            503,
            "Alder Mayor election",
            [
                {"id": 5031, "name": "Dana Park", "probability": 0.99, "is_winner": True},
                {"id": 5032, "name": "Lee Chen", "probability": 0.01},
            ],
            status="settled",
            observed_at=NOW_UTC - timedelta(minutes=5),
        )
        title_stale = _binary_item(
            504,
            "Oakville Marathon finishes in May 2024",
            0.40,
            0.60,
            observed_at=NOW_UTC - timedelta(minutes=5),
        )
        partial_card = _binary_item(
            505,
            "Bluebell Festival draws crowds",
            0.55,
            0.45,
            partial_failure=True,
        )

        # Feed with ONLY settled / invalid cards plus 1 fallback (< 2) -> zero reminder links!
        zero_res = build_public_reminder_edition(
            _feed(hidden_card, user_hidden, settled_market, title_stale, partial_card, _valid_fallback_a()),
            now=NOW_UTC,
        )
        assert zero_res["status"] == "insufficient_stories"
        assert zero_res["slots"] == []

        # Adding second valid card accepts exact next-ranked valid cards [9001, 9002]
        ok_res = build_public_reminder_edition(
            _feed(hidden_card, settled_market, title_stale, partial_card, _valid_fallback_a(), _valid_fallback_b()),
            now=NOW_UTC,
        )
        assert [s["card_id"] for s in ok_res["slots"]] == [9001, 9002]

    def test_confirmed_new_result_and_unfinished_result_produce_zero_reminder_links(self):
        confirmed_new_game = _game_item(
            510,
            status="completed",
            observed_at=NOW_UTC - timedelta(minutes=5),
            score_observed_at=NOW_UTC - timedelta(minutes=5),
            away_score=3,
            home_score=2,
            completed_at=_iso(NOW_UTC - timedelta(minutes=10)),
        )
        unfinished_claimed = _game_item(
            511,
            status="live",
            observed_at=NOW_UTC - timedelta(seconds=20),
            score_observed_at=NOW_UTC - timedelta(seconds=20),
            away_score=1,
            home_score=0,
            claimed_result=True,
        )
        confirmed_market_result = _binary_item(
            512,
            "Willow Creek bridge opens",
            0.99,
            0.01,
            status="resolved",
            resolved=True,
            observed_at=NOW_UTC - timedelta(minutes=10),
        )

        res = build_public_reminder_edition(
            _feed(confirmed_new_game, unfinished_claimed, confirmed_market_result),
            now=NOW_UTC,
        )
        assert res["status"] == "insufficient_stories"
        assert res["slots"] == []
        reasons = {r["card_id"]: r["reason"] for r in res["skipped"]}
        assert reasons[510] == "settled_excluded"
        assert reasons[511] == "unfinished_result_excluded"
        assert reasons[512] == "settled_excluded"


class TestRankedListTiesPartialAndSides:
    def test_rounded_tie_rejected_as_sole_leader_while_true_tie_requires_visibility(self):
        rounded_tie = _market_item(
            601,
            "Silvervale Bakeoff winner",
            [
                {"id": 6011, "name": "Sora Kim", "probability": 0.384, "rank": 1},
                {"id": 6012, "name": "Devon Brooks", "probability": 0.376, "rank": 2},
                {"id": 6013, "name": "Toby Lin", "probability": 0.240, "rank": 3},
            ],
            observed_at=NOW_UTC - timedelta(minutes=10),
            email_slots={"template": "rank", "actor": "baker", "goal": "to win the Silvervale Bakeoff"},
        )
        true_tie = _market_item(
            602,
            "Briarwood Chess Open leader",
            [
                {"id": 6021, "name": "Nadia Okafor", "probability": 0.38, "rank": 1},
                {"id": 6022, "name": "Evan Patel", "probability": 0.38, "rank": 2},
                {"id": 6023, "name": "Samira Haddad", "probability": 0.24, "rank": 3},
            ],
            observed_at=NOW_UTC - timedelta(minutes=10),
            email_slots={"template": "tie", "actors": "players", "scope": "in the Briarwood Chess Open"},
            landing_check={"route": "/futures/602", "card_id": 602, "both_tie_names_visible": True},
        )
        res = build_public_reminder_edition(_feed(rounded_tie, true_tie, _valid_fallback_a()), now=NOW_UTC)
        assert [s["card_id"] for s in res["slots"]] == [602, 9001]
        assert any(r["card_id"] == 601 and r["reason"] == "rounded_tie_not_sole_leader" for r in res["skipped"])
        assert res["slots"][0]["template"] == "tie"
        assert "Nadia Okafor and Evan Patel (38% each)." == res["slots"][0]["dated_answer"]

    def test_partial_or_withheld_leader_field_fails_and_no_side_never_flips(self):
        partial_leader = _market_item(
            610,
            "Linden Film Prize winner",
            [
                {"id": 6101, "name": "Rowan Cole", "probability": 0.51, "rank": 1},
                {"id": 6102, "name": "Maya Ortiz", "probability": None, "withheld": True, "rank": 2},
            ],
            observed_at=NOW_UTC - timedelta(minutes=10),
            field_price_coverage_incomplete=True,
            email_slots={"template": "rank", "actor": "director", "goal": "to win the Linden Film Prize"},
        )
        no_favored = _binary_item(
            611,
            "Eastport harbor tunnel opening in 2024",
            0.14,
            0.86,
            observed_at=NOW_UTC - timedelta(minutes=10),
            email_slots={"template": "side", "claim": "Eastport harbor tunnel opening in 2024"},
        )
        shown_no = _binary_item(
            612,
            "Greenfield clock tower restoration finishing this year",
            0.09,
            0.91,
            observed_at=NOW_UTC - timedelta(minutes=10),
            email_slots={"template": "shown_no", "claim": "Greenfield clock tower restoration finishing this year"},
        )
        res = build_public_reminder_edition(_feed(partial_leader, no_favored, shown_no), now=NOW_UTC)
        assert [s["card_id"] for s in res["slots"]] == [611, 612]
        assert any(r["card_id"] == 610 for r in res["skipped"])
        assert res["slots"][0]["dated_answer"] == "No."
        assert res["slots"][0]["first_on_landing"] == "No, 86%."
        assert res["slots"][1]["dated_answer"] == "No, 91%."


class TestGroupsGamesLandingAndVoice:
    def test_group_with_lows_under_highs_fails_while_coherent_group_passes(self):
        bad_weather_group = {
            "type": "roundup",
            "data": {
                "id": "roundup:metro-highs",
                "title": "City daytime highs for June 15, 2024",
                "status": "open",
                "collection_ref": {"href": "/collections/metro-highs", "revision": 11},
                "roundup": {
                    "rows": [
                        {
                            "label": "Oakville high above 80",
                            "percent": 65,
                            "market_id": 701,
                            "outcome_id": 7011,
                            "measure": "high",
                            "observed_at": _iso(NOW_UTC - timedelta(minutes=15)),
                        },
                        {
                            "label": "Pinehurst overnight low below 50",
                            "percent": 40,
                            "market_id": 702,
                            "outcome_id": 7021,
                            "measure": "low",
                            "observed_at": _iso(NOW_UTC - timedelta(minutes=15)),
                        },
                    ]
                },
            },
        }
        good_group = {
            "type": "roundup",
            "data": {
                "id": "roundup:oakwood-playoffs",
                "title": "the Oakwood League playoff list",
                "status": "open",
                "all_candidates_covered": True,
                "collection_ref": {"href": "/collections/oakwood-playoffs", "revision": 42},
                "email_slots": {"template": "group_top", "goal": "to reach the Oakwood League playoffs"},
                "roundup": {
                    "rows": [
                        {
                            "label": "Northport Wolves",
                            "percent": 88,
                            "market_id": 710,
                            "outcome_id": 7101,
                            "unit": "playoff_berth",
                            "season": "2024",
                            "condition": "reach_playoffs",
                            "observed_at": _iso(NOW_UTC - timedelta(minutes=12)),
                        },
                        {
                            "label": "Harbor City Owls",
                            "percent": 74,
                            "market_id": 711,
                            "outcome_id": 7111,
                            "unit": "playoff_berth",
                            "season": "2024",
                            "condition": "reach_playoffs",
                            "observed_at": _iso(NOW_UTC - timedelta(minutes=12)),
                        },
                    ]
                },
            },
        }

        res = build_public_reminder_edition(_feed(bad_weather_group, good_group, _valid_fallback_a()), now=NOW_UTC)
        assert [s["card_id"] for s in res["slots"]] == ["roundup:oakwood-playoffs", 9001]
        assert any(
            r["card_id"] == "roundup:metro-highs" and r["reason"] == "incoherent_group_measure"
            for r in res["skipped"]
        )
        grp = res["slots"][0]
        assert grp["kind"] == "group"
        assert grp["collection_revision"] == 42
        assert [r["label"] for r in grp["rows"]] == ["Northport Wolves", "Harbor City Owls"]
        assert grp["dated_answer"] == "Northport Wolves (88%) / Harbor City Owls (74%)."

    def test_draw_sport_uses_three_way_percents_and_live_zero_score_works(self):
        soccer_pregame = _game_item(
            750,
            status="upcoming",
            sport_key="soccer_oak_cup",
            allows_draw=True,
            away_team="Crescent City FC",
            home_team="Riverbend United",
            hero_home=0.50,
            hero_away=0.25,
            draw_probability=0.25,
            observed_at=NOW_UTC - timedelta(minutes=30),
        )
        live_zero_tie = _game_item(
            751,
            status="live",
            away_team="Milltown Bears",
            home_team="Westbay Foxes",
            away_score=0,
            home_score=0,
            score_observed_at=NOW_UTC - timedelta(seconds=30),
            observed_at=NOW_UTC - timedelta(seconds=30),
        )
        res = build_public_reminder_edition(_feed(soccer_pregame, live_zero_tie), now=NOW_UTC)
        assert [s["card_id"] for s in res["slots"]] == [750, 751]
        assert res["slots"][0]["draw_percent"] == 25
        assert res["slots"][0]["home"]["percent"] == 50
        assert res["slots"][0]["away"]["percent"] == 25
        assert res["slots"][1]["template"] == "score_tie"
        assert res["slots"][1]["dated_answer"] == "Milltown Bears 0, Westbay Foxes 0."

    def test_landing_route_id_label_mismatch_and_excluded_story_skip_to_next(self):
        changed_route = _binary_item(801, "Beacon Hill tram expansion opens", 0.61, 0.39)
        wrong_id = _binary_item(802, "Seaview pier rebuild finishes", 0.59, 0.41)
        wrong_label = _market_item(
            803,
            "Oakwood symphony conductor search",
            [
                {"id": 8031, "name": "Claire Sato", "probability": 0.55, "rank": 1},
                {"id": 8032, "name": "Hugo Vance", "probability": 0.45, "rank": 2},
            ],
            observed_at=NOW_UTC - timedelta(minutes=10),
            email_slots={"template": "rank", "actor": "conductor", "goal": "to lead the Oakwood symphony"},
        )
        game_excluded = _binary_item(804, "Secret daily choir prize", 0.66, 0.34)
        bad_voice = _binary_item(
            805,
            "Kalshi trader index hits high",
            0.66,
            0.34,
            hook_description="Open now before everyone else finds out",
        )

        def resolver(cand: dict[str, Any]) -> dict[str, Any] | None:
            cid = cand["card_id"]
            if cid == 801:
                return {"route": "/futures/99999", "card_id": 801}
            if cid == 802:
                return {"route": "/futures/802", "card_id": 8888}
            if cid == 803:
                return {"route": "/futures/803", "card_id": 803, "visible_label": "Hugo Vance"}
            return {"route": cand["route"], "card_id": cid, "visible_label": cand["visible_label"]}

        res = build_public_reminder_edition(
            _feed(changed_route, wrong_id, wrong_label, game_excluded, bad_voice, _valid_fallback_a(), _valid_fallback_b()),
            now=NOW_UTC,
            excluded_market_ids={804},
            landing_resolver=resolver,
        )
        assert [s["card_id"] for s in res["slots"]] == [9001, 9002]
        reasons = {r["card_id"]: r["reason"] for r in res["skipped"]}
        assert reasons[801] == "landing_route_changed"
        assert reasons[802] == "landing_card_id_mismatch"
        assert reasons[803] == "landing_label_mismatch"
        assert reasons[804] == "excluded_by_game_day"
        assert reasons[805] == "banned_venue_name"


class TestStoreImmutabilityAndPublicRoute:
    @pytest.mark.asyncio
    async def test_second_read_hours_later_and_rewrite_return_identical_dated_answer(self, monkeypatch):
        memory_store: dict[str, Any] = {}

        async def fake_publish_cas(db, envelope, *, expected_generation):
            if expected_generation is None and envelope.identity in memory_store:
                return {"status": edition_store.STATUS_CAS_MISS, "identity": envelope.identity}
            memory_store[envelope.identity] = {
                "identity": envelope.identity,
                "schema_version": envelope.schema_version,
                "generation": envelope.generation,
                "generated_at": envelope.generated_at,
                "payload": envelope.payload,
                "checksum": envelope.checksum,
                "complete": envelope.complete,
                "source": envelope.source,
            }
            return {"status": "ok", "identity": envelope.identity}

        async def fake_read_snapshot(db, identity, *, expected_version=None, max_age_s=0, now=None):
            from app.utils.durable_state import decode_envelope

            raw = memory_store.get(identity)
            return decode_envelope(raw, tier="durable", expected_version=expected_version, max_age_s=max_age_s, now=now)

        monkeypatch.setattr(edition_store, "publish_cas_snapshot", fake_publish_cas)
        monkeypatch.setattr(edition_store, "read_snapshot", fake_read_snapshot)

        initial_ed = build_public_reminder_edition(
            _feed(_valid_fallback_a(101), _valid_fallback_b(102)),
            now=NOW_UTC,
        )
        saved1 = await edition_store.save_public_reminder_edition(None, initial_ed, now=NOW_UTC)
        assert saved1["status"] == "created"
        first_answer = saved1["edition"]["slots"][0]["dated_answer"]

        # Six hours later, live prices flip — attempting to overwrite must preserve original dated answer.
        later_utc = NOW_UTC + timedelta(hours=6)
        flipped_a = _binary_item(
            101,
            "Mapleton Civic Chorus wins the regional prize in 2024",
            0.25,
            0.75,
            observed_at=later_utc - timedelta(minutes=5),
            email_slots={"template": "level", "claim": "of Mapleton Civic Chorus winning the regional prize"},
        )
        flipped_b = _binary_item(
            102,
            "Harbor Ferry Line adds a winter route in 2024",
            0.22,
            0.78,
            observed_at=later_utc - timedelta(minutes=5),
            email_slots={"template": "side", "claim": "Harbor Ferry Line adding a winter route"},
        )
        flipped_ed = build_public_reminder_edition(
            _feed(flipped_a, flipped_b, as_of=later_utc),
            now=later_utc,
            day_pt=DAY_PT,
        )
        assert flipped_ed["status"] == "ready"
        saved2 = await edition_store.save_public_reminder_edition(None, flipped_ed, now=later_utc)
        assert saved2["status"] == "existing"
        assert saved2["edition"]["slots"][0]["dated_answer"] == first_answer

        re_read = await edition_store.read_public_reminder_edition(None, DAY_PT, now=later_utc)
        assert re_read is not None
        assert re_read["slots"][0]["dated_answer"] == first_answer

    def test_public_route_validates_day_slot_route_and_db_outage(self, monkeypatch):
        from sqlalchemy.exc import OperationalError

        from app.utils.durable_state import failed_read

        sample_ed = build_public_reminder_edition(
            _feed(_valid_fallback_a(101), _valid_fallback_b(102)),
            now=NOW_UTC,
        )

        async def fake_read(db, day_pt, *, now=None, raise_on_unavailable=False):
            return sample_ed if day_pt == DAY_PT else None

        monkeypatch.setattr(edition_store, "read_public_reminder_edition", fake_read)

        app = FastAPI()
        app.include_router(guess_routes.router)
        rolled_back: list[bool] = []

        class StubDB:
            async def rollback(self):
                rolled_back.append(True)

        app.dependency_overrides[get_db] = lambda: StubDB()
        client = TestClient(app)

        ok = client.get(f"/api/guess/reminder-edition/{DAY_PT}")
        assert ok.status_code == 200
        body = ok.json()
        assert body["day"] == DAY_PT
        assert [s["slot"] for s in body["slots"]] == ["of1", "of2"]
        parsed_qs = parse_qs(urlsplit(body["slots"][0]["href"]).query)
        assert parsed_qs == {"c": ["of1"], "day": [DAY_PT]}

        slot_ok = client.get(f"/api/guess/reminder-edition/{DAY_PT}", params={"slot": "of1", "path": "/futures/101"})
        assert slot_ok.status_code == 200
        assert slot_ok.json()["slot"]["card_id"] == 101

        assert client.get(f"/api/guess/reminder-edition/{DAY_PT}", params={"slot": "of9"}).status_code == 404
        assert client.get(f"/api/guess/reminder-edition/{DAY_PT}", params={"slot": "of3"}).status_code == 404
        assert client.get(f"/api/guess/reminder-edition/{DAY_PT}", params={"slot": "of1", "path": "/futures/999"}).status_code == 404
        assert client.get("/api/guess/reminder-edition/2024-06-16").status_code == 404
        assert client.get("/api/guess/reminder-edition/not-a-date").status_code == 404

        # Direct OperationalError -> 503 no-store (never masquerades as 404)
        async def failing_read(db, day_pt, *, now=None, raise_on_unavailable=False):
            raise OperationalError("stmt", {}, Exception("db down"))

        monkeypatch.setattr(edition_store, "read_public_reminder_edition", failing_read)
        outage_resp = client.get(f"/api/guess/reminder-edition/{DAY_PT}")
        assert outage_resp.status_code == 503
        assert outage_resp.headers.get("cache-control") == "no-store"
        assert len(rolled_back) == 1

        # Durable read_snapshot unavailable classification -> 503 no-store too
        monkeypatch.undo()

        async def unavailable_snapshot(db, identity, *, expected_version=None, max_age_s=0, now=None):
            return failed_read("durable", RuntimeError("conn lost"))

        monkeypatch.setattr(edition_store, "read_snapshot", unavailable_snapshot)
        outage_resp_2 = client.get(f"/api/guess/reminder-edition/{DAY_PT}")
        assert outage_resp_2.status_code == 503
        assert outage_resp_2.headers.get("cache-control") == "no-store"
        assert len(rolled_back) == 2


class TestVerbatimNamesFixedTailsCall261AndRealFeed:
    def test_unauthored_cards_keep_verbatim_market_names_with_fixed_tails_no_surgery(self):
        yes_no_two_sided = _binary_item(
            1201,
            "Will Harbor Gulls win the 2024 winter cup?",
            0.64,
            0.36,
            observed_at=NOW_UTC - timedelta(minutes=15),
        )
        list_market = _market_item(
            1202,
            "What colour will the new bridge be?",
            [
                {"id": 12021, "name": "Cobalt Blue", "probability": 0.48, "rank": 1},
                {"id": 12022, "name": "Copper Green", "probability": 0.32, "rank": 2},
                {"id": 12023, "name": "Granite Gray", "probability": 0.20, "rank": 3},
            ],
            observed_at=NOW_UTC - timedelta(minutes=15),
        )
        temp_ranges_list = _market_item(
            1203,
            "Oakville July average high range in 2024",
            [
                {"id": 12031, "name": "82-84F", "probability": 0.44, "rank": 1},
                {"id": 12032, "name": "85-87F", "probability": 0.36, "rank": 2},
                {"id": 12033, "name": "79-81F", "probability": 0.20, "rank": 3},
            ],
            observed_at=NOW_UTC - timedelta(minutes=15),
        )
        non_race_level = _market_item(
            1204,
            "Will Northgate Ferry carry 500k riders in December 2024?",
            [
                {"id": 12041, "name": "Yes", "probability": 0.61, "rank": 1},
                {"id": 12042, "name": "No", "probability": 0.39, "rank": 2},
            ],
            observed_at=NOW_UTC - timedelta(minutes=15),
            field_is_a_race=False,
            email_slots={"template": "level"},
        )
        tie_leader = _market_item(
            1205,
            "Cedar Valley Pie Contest Winner",
            [
                {"id": 12051, "name": "Apple Crumb", "probability": 0.35, "rank": 1},
                {"id": 12052, "name": "Cherry Lattice", "probability": 0.35, "rank": 2},
                {"id": 12053, "name": "Pecan", "probability": 0.30, "rank": 3},
            ],
            observed_at=NOW_UTC - timedelta(minutes=15),
        )

        res1 = build_public_reminder_edition(_feed(yes_no_two_sided, list_market), now=NOW_UTC)
        assert res1["slots"][0]["half_sentence"] == "Will Harbor Gulls win the 2024 winter cup? The more likely answer was…"
        assert res1["slots"][1]["half_sentence"] == "What colour will the new bridge be? The top answer was…"

        res2 = build_public_reminder_edition(_feed(temp_ranges_list, non_race_level), now=NOW_UTC)
        assert res2["slots"][0]["half_sentence"] == "Oakville July average high range in 2024. The top answer was…"
        assert res2["slots"][1]["half_sentence"] == "Will Northgate Ferry carry 500k riders in December 2024? The chance was…"

        res3 = build_public_reminder_edition(_feed(tie_leader, _valid_fallback_a()), now=NOW_UTC)
        assert res3["slots"][0]["half_sentence"] == "Cedar Valley Pie Contest Winner. The top two answers were…"

        for s in [*res1["slots"], *res2["slots"], res3["slots"][0]]:
            low = s["half_sentence"].lower()
            assert "contender" not in low
            assert "team" not in low

    def test_call_261_skips_disallowed_subjects_and_keeps_ordinary_cards_beside_them(self):
        war_card = _binary_item(
            1301,
            "Will a ceasefire between Eastland and Westland take effect before October 2024?",
            0.35,
            0.65,
        )
        election_card = _market_item(
            1302,
            "Alderville Mayoral Election Winner",
            [
                {"id": 13021, "name": "Alex Rivera", "probability": 0.54, "rank": 1},
                {"id": 13022, "name": "Pat Morgan", "probability": 0.46, "rank": 2},
            ],
            category="politics",
            observed_at=NOW_UTC - timedelta(minutes=15),
        )
        criminal_card = _binary_item(
            1303,
            "Will the Harbor Director be indicted on fraud charges in 2024?",
            0.40,
            0.60,
        )
        disaster_card = _binary_item(
            1304,
            "Will a magnitude 7 earthquake hit coastal Pines Bay in 2024?",
            0.12,
            0.88,
        )
        hurricanes_sports = _game_item(
            1305,
            status="upcoming",
            sport_key="icehockey_nhl",
            away_team="Carolina Hurricanes",
            home_team="Ottawa Senators",
            observed_at=NOW_UTC - timedelta(minutes=20),
        )
        star_wars_culture = _market_item(
            1306,
            "Star Wars box office winner in December 2024",
            [
                {"id": 13061, "name": "Over $200M", "probability": 0.62, "rank": 1},
                {"id": 13062, "name": "Under $200M", "probability": 0.38, "rank": 2},
            ],
            category="entertainment",
            observed_at=NOW_UTC - timedelta(minutes=15),
        )

        res = build_public_reminder_edition(
            _feed(war_card, election_card, criminal_card, disaster_card, hurricanes_sports, star_wars_culture),
            now=NOW_UTC,
        )
        assert res["status"] == "ready"
        assert [s["card_id"] for s in res["slots"]] == [1305, 1306]
        reasons = {r["card_id"]: r["reason"] for r in res["skipped"]}
        assert reasons[1301] == "excluded_subject_war"
        assert reasons[1302] == "excluded_subject_politics_or_war"
        assert reasons[1303] == "excluded_subject_criminal"
        assert reasons[1304] == "excluded_subject_death_illness_disaster"

        # False-positive regression guards: awards, warriors, software, and NHL Senators group child stay IN.
        awards_card = _binary_item(
            1307,
            "Harbor Film Prize Best Picture winner in 2024",
            0.55,
            0.45,
            category="awards",
            slug="oscars-award-winners",
        )
        warriors_card = _binary_item(
            1308,
            "Golden State Warriors reach playoffs in 2024",
            0.60,
            0.40,
            category="nba",
            slug="golden-state-warriors-title",
        )
        software_card = _binary_item(
            1309,
            "Cedar Cloud releases v4 upgrade in 2024",
            0.65,
            0.35,
            topic="software",
        )
        senators_group = {
            "type": "roundup",
            "data": {
                "id": "roundup:stanley-cup-2024",
                "title": "Stanley Cup roundups",
                "status": "open",
                "category": "hockey",
                "collection_ref": {"href": "/collections/stanley-cup-2024", "revision": 5},
                "items": [
                    {"type": "futures", "data": {"id": 13101, "name": "Maple Leafs"}},
                    {"type": "futures", "data": {"id": 13102, "name": "Senators"}},
                ],
                "roundup": {
                    "rows": [
                        {
                            "label": "Maple Leafs",
                            "percent": 62,
                            "market_id": 13101,
                            "outcome_id": 131011,
                            "observed_at": _iso(NOW_UTC - timedelta(minutes=10)),
                        },
                        {
                            "label": "Senators",
                            "percent": 38,
                            "market_id": 13102,
                            "outcome_id": 131021,
                            "observed_at": _iso(NOW_UTC - timedelta(minutes=10)),
                        },
                    ]
                },
            },
        }
        senate_political = _binary_item(
            1311,
            "Will Senator Jane Doe win the State Senate race in 2024?",
            0.52,
            0.48,
        )

        res_fp1 = build_public_reminder_edition(_feed(awards_card, warriors_card), now=NOW_UTC)
        assert [s["card_id"] for s in res_fp1["slots"]] == [1307, 1308]

        res_fp2 = build_public_reminder_edition(_feed(senate_political, software_card, senators_group), now=NOW_UTC)
        assert [s["card_id"] for s in res_fp2["slots"]] == [1309, "roundup:stanley-cup-2024"]
        reasons_fp2 = {r["card_id"]: r["reason"] for r in res_fp2["skipped"]}
        assert reasons_fp2[1311] == "excluded_subject_election_or_office"

        esports_writer_disallowed = _binary_item(
            1312,
            "CS2 Major Champion 2024",
            0.55,
            0.45,
            category="esports",
        )
        ten_senators = _binary_item(1313, "Will ten senators vote no in 2024?", 0.45, 0.55)
        res_writer = build_public_reminder_edition(
            _feed(esports_writer_disallowed, ten_senators, software_card, senators_group),
            now=NOW_UTC,
        )
        assert [s["card_id"] for s in res_writer["slots"]] == [1309, "roundup:stanley-cup-2024"]
        reasons_w = {r["card_id"]: r["reason"] for r in res_writer["skipped"]}
        assert reasons_w[1312] == "excluded_subject_daily_writer_disallowed"
        assert reasons_w[1313] == "excluded_subject_election_or_office"

    def test_real_feed_page_proof_walks_40_plus_cards_and_holds_fixed_forms(self):
        feed_path = pathlib.Path(__file__).resolve().parents[2] / "artifacts" / "d393-7872" / "feed-2315Z.json"
        assert feed_path.exists(), f"Saved real feed fixture not present: {feed_path}"

        feed_payload = json.loads(feed_path.read_text(encoding="utf-8"))
        items = feed_payload["items"]
        assert len(items) >= 40

        snap_now = datetime.fromtimestamp(float(feed_payload["cache"]["built_at"]), tz=timezone.utc)
        filler_card = _valid_fallback_a(99999999)
        filler_card["data"]["price_observed_at"] = snap_now.isoformat()
        filler_card["data"]["resolution_date"] = (snap_now + timedelta(days=30)).isoformat()

        written_slots: list[tuple[dict[str, Any], dict[str, Any]]] = []
        skipped_records: list[dict[str, Any]] = []
        for raw_item in items:
            res = build_public_reminder_edition(
                {
                    "edition": feed_payload["edition"],
                    "as_of": snap_now.isoformat(),
                    "items": [raw_item, filler_card],
                },
                now=snap_now,
            )
            first = res["slots"][0] if res["slots"] else None
            if first is not None and first["card_id"] != 99999999:
                written_slots.append((raw_item, first))
            else:
                for sk in res["skipped"]:
                    if sk["card_id"] != 99999999:
                        skipped_records.append(sk)

        assert len(written_slots) >= 20
        assert all(sk.get("reason") for sk in skipped_records)

        for raw_item, slot in written_slots:
            line = slot["half_sentence"]
            assert "contender" not in line.lower()
            if slot["kind"] in ("level", "leader", "group"):
                matched_tail = next((t for t in FIXED_MARKET_TAILS if line.endswith(t)), None)
                assert matched_tail is not None, f"Unexpected line form: {line!r}"
                assert "team" not in matched_tail.lower()
                target_data = raw_item.get("data") or {}
                if slot.get("parent_card_id") is not None:
                    for ch in target_data.get("items") or ():
                        cd = (ch.get("data") if isinstance(ch, dict) and isinstance(ch.get("data"), dict) else ch) or {}
                        if cd.get("id") == slot["card_id"]:
                            target_data = cd
                            break
                raw_name = " ".join(str(target_data.get("name") or target_data.get("title") or "").split()).strip()
                if raw_name:
                    assert line.startswith(raw_name), f"Market name was edited: {raw_name!r} vs {line!r}"
            else:
                assert slot["kind"] == "game"
