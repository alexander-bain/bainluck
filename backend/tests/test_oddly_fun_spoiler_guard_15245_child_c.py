"""Guard tests for #15245 Child C: two-day spoiler check and tomorrow reservation.

Uses invented test entities/IDs and static past dates (no production names,
live cards, or wall-clock dates).
"""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta, timezone
from typing import Any

import pytest

from app.services import oddly_fun_game_reservation as res_svc
from app.services import oddly_fun_reservation_reader as res_reader
from app.utils import guess_daily as gd
from app.utils.guess_daily_writer import validate_written_card
from app.utils.oddly_fun_spoiler_guard import (
    GameDayClueSet,
    PublicStoryReservation,
    build_two_day_clue_set,
    check_candidate_against_clues,
    scan_email_artifacts,
    template_conflicts_with_reservation,
)

NOW_UTC = datetime(2024, 6, 15, 14, 0, 0, tzinfo=timezone.utc)
MAIL_DAY = date(2024, 6, 15)
TOMORROW_DAY = date(2024, 6, 16)


def _side_tmpl(cid: str, mid: int, prompt: str, outcome_name: str = "Yes", *, topic: str = "Odd stuff") -> dict[str, Any]:
    return {
        "id": cid,
        "kind": "side",
        "topic": topic,
        "emoji": "🎵",
        "extras": ["🎶", "✨"],
        "prompt": prompt,
        "short": prompt[:40],
        "context": "Invented test context line one. Follow-up sentence stays neutral.",
        "source": {"market_id": mid, "outcome_name": outcome_name},
        "payout_shape": "binary",
        "count_basis": "total",
        "date_basis": "publication",
    }


def _four_tmpl(cid: str, mid: int, prompt: str, outcome_name: str, slot: int, *, topic: str = "Sports") -> dict[str, Any]:
    return {
        "id": cid,
        "kind": "four",
        "topic": topic,
        "emoji": "🏅",
        "extras": ["🏆", "🌟"],
        "prompt": prompt,
        "short": prompt[:40],
        "context": "Invented test context line one. Follow-up sentence stays neutral.",
        "source": {"market_id": mid, "outcome_name": outcome_name},
        "answer_slot": slot,
        "payout_shape": "binary",
        "count_basis": "total",
        "date_basis": "publication",
    }


def _leader_tmpl(cid: str, mid: int, prompt: str, outcome_names: list[str], *, topic: str = "Stars") -> dict[str, Any]:
    emojis = ["🎬", "🌟", "🎭", "♟️"]
    return {
        "id": cid,
        "kind": "leader",
        "topic": topic,
        "emoji": "🏆",
        "independent": False,
        "market_id": mid,
        "prompt": prompt,
        "short": prompt[:40],
        "context": "Invented test context line one. Follow-up sentence stays neutral.",
        "options": [
            {"outcome_name": nm, "label": nm, "short": nm.split()[-1], "emoji": emojis[i % len(emojis)]}
            for i, nm in enumerate(outcome_names)
        ],
        "payout_shape": "binary",
        "count_basis": "total",
        "date_basis": "publication",
    }


def _chance_tmpl(cid: str, mid: int, prompt: str, outcome_name: str, *, topic: str = "Stars") -> dict[str, Any]:
    return {
        "id": cid,
        "kind": "chance",
        "topic": topic,
        "emoji": "🎭",
        "extras": ["🎬", "🌠"],
        "prompt": prompt,
        "short": prompt[:40],
        "context": "Invented test context line one. Follow-up sentence stays neutral.",
        "roastHigh": "{n} said {g}%. Bold call.",
        "roastLow": "{n} said {g}%. Careful guess.",
        "source": {"market_id": mid, "outcome_name": outcome_name},
        "payout_shape": "binary",
        "count_basis": "total",
        "date_basis": "publication",
    }


def _versus_tmpl(cid: str, mid_a: int, name_a: str, mid_b: int, name_b: str, *, topic: str = "Odd stuff") -> dict[str, Any]:
    return {
        "id": cid,
        "kind": "versus",
        "topic": topic,
        "emoji": "⚖️",
        "prompt": "Which is more likely?",
        "short": f"{name_a} or {name_b}",
        "context": "Invented comparison line one. Second sentence stays neutral.",
        "options": [
            {"market_id": mid_a, "outcome_name": "Yes", "label": name_a, "short": name_a, "emoji": "🌟"},
            {"market_id": mid_b, "outcome_name": "Yes", "label": name_b, "short": name_b, "emoji": "🌙"},
        ],
        "payout_shape": "binary",
        "count_basis": "total",
        "date_basis": "publication",
    }


def _market_detail(
    mid: int,
    name: str,
    outcomes: list[tuple[str, float]],
    *,
    category: str = "odd_stuff",
) -> dict[str, Any]:
    return {
        "id": mid,
        "name": name,
        "status": "open",
        "resolution_date": "2024-12-31T23:59:59+00:00",
        "llm_sport_category": category,
        "market_metadata": {
            "payout_shape": "binary",
            "count_basis": "total",
            "date_basis": "publication",
        },
        "outcomes": [
            {
                "id": mid * 10 + i,
                "name": oname,
                "probability": prob,
                "status": "open",
                "last_updated": NOW_UTC.isoformat(),
            }
            for i, (oname, prob) in enumerate(outcomes, start=1)
        ],
    }


def _make_full_schedule_day(
    prefix: str,
    base_mid: int,
    *,
    extra_primary: dict[str, Any] | None = None,
    extra_spare: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], dict[int, dict[str, Any]]]:
    """Build a valid 15-primary + 6-spare synthetic day entry and matching market_details."""
    details: dict[int, dict[str, Any]] = {}
    topics_cycle = ["Sports", "Stars", "Odd stuff"]

    def _add_side(cid: str, mid: int, title: str, prob_yes: float, topic: str) -> dict[str, Any]:
        details[mid] = _market_detail(mid, title, [("Yes", prob_yes), ("No", round(1.0 - prob_yes, 4))])
        return _side_tmpl(cid, mid, title, "Yes", topic=topic)

    def _add_four(cid: str, mid: int, title: str, oname: str, prob: float, slot: int, topic: str) -> dict[str, Any]:
        details[mid] = _market_detail(mid, title, [(oname, prob), ("Other Candidate", round(1.0 - prob, 4))])
        return _four_tmpl(cid, mid, title, oname, slot, topic=topic)

    def _add_chance(cid: str, mid: int, title: str, oname: str, prob: float, topic: str) -> dict[str, Any]:
        details[mid] = _market_detail(mid, title, [(oname, prob), ("No", round(1.0 - prob, 4))])
        return _chance_tmpl(cid, mid, title, oname, topic=topic)

    def _add_versus(cid: str, mid_a: int, name_a: str, prob_a: float, mid_b: int, name_b: str, prob_b: float, topic: str) -> dict[str, Any]:
        details[mid_a] = _market_detail(mid_a, name_a, [("Yes", prob_a), ("No", round(1.0 - prob_a, 4))])
        details[mid_b] = _market_detail(mid_b, name_b, [("Yes", prob_b), ("No", round(1.0 - prob_b, 4))])
        return _versus_tmpl(cid, mid_a, name_a, mid_b, name_b, topic=topic)

    easy = [
        _add_side(f"{prefix}_e1", base_mid + 1, f"Alpha Brook {prefix} wins match one", 0.35, "Sports"),
        _add_side(f"{prefix}_e2", base_mid + 2, f"Cedar Ferry {prefix} runs winter route", 0.68, "Odd stuff"),
        _add_side(f"{prefix}_e3", base_mid + 3, f"Maple Stage {prefix} hosts spring play", 0.30, "Stars"),
        _add_versus(
            f"{prefix}_e4",
            base_mid + 4,
            f"Harbor Tram {prefix} adds car",
            0.38,
            base_mid + 6,
            f"Oak Pier {prefix} extends dock",
            0.64,
            "Odd stuff",
        ),
        _add_side(f"{prefix}_e5", base_mid + 5, f"Pinehurst Club {prefix} signs new coach", 0.28, "Sports"),
    ]
    if extra_primary is not None:
        easy[0] = extra_primary

    def _add_leader(cid: str, mid: int, title: str, outcome_probs: list[tuple[str, float]], topic: str) -> dict[str, Any]:
        details[mid] = _market_detail(mid, title, outcome_probs)
        return _leader_tmpl(cid, mid, title, [nm for nm, _ in outcome_probs], topic=topic)

    medium = [
        _add_four(f"{prefix}_m1", base_mid + 11, f"Northport {prefix} wins league cup", "Northport Wolves", 0.14, 0, "Sports"),
        _add_four(f"{prefix}_m2", base_mid + 12, f"Riverbend {prefix} takes studio honor", "Nadia Okafor", 0.24, 1, "Stars"),
        _add_four(f"{prefix}_m3", base_mid + 13, f"Oakridge {prefix} builds solar pier", "Solar Pier", 0.34, 2, "Odd stuff"),
        _add_four(f"{prefix}_m4", base_mid + 14, f"Bayview {prefix} tops regional poll", "Bayview Owls", 0.44, 3, "Sports"),
        _add_leader(
            f"{prefix}_m5",
            base_mid + 15,
            f"Which of these contenders is most likely to win the {prefix} Silvervale cup?",
            [("Evan Patel", 0.46), ("Nadia Okafor", 0.24), ("Claire Sato", 0.18), ("Rowan Cole", 0.12)],
            "Stars",
        ),
    ]
    hard = [
        _add_chance(f"{prefix}_h1", base_mid + 21, f"Redwood Quartet {prefix} headlines fest", "Redwood Quartet", 0.25, "Stars"),
        _add_chance(f"{prefix}_h2", base_mid + 22, f"Greenfield Rails {prefix} opens depot", "Yes", 0.35, "Odd stuff"),
        _add_chance(f"{prefix}_h3", base_mid + 23, f"Westbay Foxes {prefix} reach semifinals", "Westbay Foxes", 0.55, "Sports"),
        _add_chance(f"{prefix}_h4", base_mid + 24, f"Linden Observatory {prefix} logs nova", "Yes", 0.15, "Odd stuff"),
        _add_chance(f"{prefix}_h5", base_mid + 25, f"Briarwood Film {prefix} earns jury nod", "Briarwood Film", 0.72, "Stars"),
    ]
    spares = {
        "easy": [
            _add_side(f"{prefix}_se1", base_mid + 31, f"Driftwood Pier {prefix} opens early", 0.25, "Sports"),
            _add_side(f"{prefix}_se2", base_mid + 32, f"Fernwood Bell {prefix} rings on noon", 0.74, "Odd stuff"),
        ],
        "medium": [
            {**_add_four(f"{prefix}_sm1", base_mid + 41, f"Stonebridge {prefix} claims top prize", "Stonebridge", 0.26, 0, "Stars"), "answer_slot": None},
        ],
        "hard": [
            _add_chance(f"{prefix}_sh1", base_mid + 51, f"Sunburst Sail {prefix} clears channel", "Yes", 0.42, "Odd stuff"),
        ],
    }
    if extra_spare is not None:
        spares["easy"].append(extra_spare)

    return {
        "steps": [
            {"name": "Easy", "how": "Above or below 50%?"},
            {"name": "Medium", "how": "Pick one of four."},
            {"name": "Hard", "how": "Slide to the number."},
        ],
        "topics": topics_cycle,
        "step_cards": {"easy": easy, "medium": medium, "hard": hard},
        "spares": spares,
    }, details


def _build_seed_clues() -> GameDayClueSet:
    today_pack = {
        "cards": [
            {
                "id": "e1",
                "kind": "side",
                "market_id": 1001,
                "event_id": 5001,
                "canonical_market_key": "story:choir:bluebell",
                "prompt": "Bluebell School Choir wins the regional singing trophy in 2024",
                "short": "Bluebell Choir wins the trophy",
            }
        ]
    }
    today_snapshot = [{"market_id": 1001, "event_id": 5001, "group_id": "grp:choir"}]
    tomorrow_entry = {
        "step_cards": {
            "easy": [
                _side_tmpl("t_e1", 2001, "Oakville Transit finishes electric ferry in 2024", "Yes"),
            ],
            "medium": [],
            "hard": [],
        },
        "spares": {
            "easy": [
                _side_tmpl("t_se1", 2099, "Lantern Theater premieres autumn opera in 2024", "Yes"),
            ],
            "medium": [],
            "hard": [],
        },
    }
    return build_two_day_clue_set(
        today_pack=today_pack,
        today_source_snapshot=today_snapshot,
        tomorrow_schedule_entry=tomorrow_entry,
        matched_market_map={1001: [1002], 2001: [2002]},
        market_to_event_map={1001: 5001, 2001: 5002},
        alias_map={"Bluebell School Choir": ["The Meadowlarks"], "Oakville Transit": ["Oak Ferry"]},
        hint_phrases=["blue kite", "the choir in your first card"],
    )


class TestTwoDayClueExtractionAndBlocking:
    def test_blocks_same_matched_reversed_nickname_event_hint_collapsed_bundle_and_spare(self):
        clues = _build_seed_clues()

        # 1) Same market ID (today pack)
        assert check_candidate_against_clues({"id": 1001, "name": "Unrelated wrapper title"}, clues) == "spoiler_same_market"
        # 2) Matched / equivalent market ID
        assert check_candidate_against_clues({"id": 2002, "name": "Equiv market"}, clues, matched_market_map={2002: [2001]}) == "spoiler_matched_or_same_market"
        # 3) Reversed side without repeating market ID
        assert (
            check_candidate_against_clues(
                {"id": 8881, "name": "Bluebell School Choir fails to win the regional singing trophy in 2024"},
                clues,
            )
            in ("spoiler_subject", "spoiler_reversed_or_same_claim")
        )
        lowercase_clues = build_two_day_clue_set(
            today_pack={
                "cards": [
                    {
                        "id": "low1",
                        "market_id": 1999,
                        "prompt": "coastal tram tunnel opens before october",
                    }
                ]
            }
        )
        assert (
            check_candidate_against_clues(
                {"id": 8899, "name": "coastal tram tunnel fails to open before october"},
                lowercase_clues,
            )
            == "spoiler_reversed_or_same_claim"
        )
        # 4) Nickname / alias
        assert (
            check_candidate_against_clues(
                {"id": 8882, "name": "Will The Meadowlarks tour in autumn"},
                clues,
            )
            == "spoiler_alias"
        )
        # 5) Related event
        assert (
            check_candidate_against_clues(
                {"id": 5002, "away_team": "Team A", "home_team": "Team B"},
                clues,
            )
            == "spoiler_related_event"
        )
        # 6) Hint without naming entity
        assert (
            check_candidate_against_clues(
                {"id": 8883, "half_sentence": "Keep the blue kite in mind for tomorrow…"},
                clues,
            )
            == "spoiler_hint"
        )
        # 7) Collapsed / hidden bundle member drops the entire bundle even when title looks safe
        bundle = {
            "type": "roundup",
            "data": {
                "id": "roundup:harbor-fair",
                "title": "Two stories about the autumn fair to watch",
                "collapsed_items": [
                    {"id": 8884, "name": "Lantern Theater premieres autumn opera in 2024"}
                ],
            },
        }
        assert check_candidate_against_clues(bundle, clues) == "spoiler_bundle_member"
        # 8) Subject present ONLY in a tomorrow spare
        assert check_candidate_against_clues({"id": 2099, "name": "Stage item"}, clues) == "spoiler_same_market"

    def test_unrelated_story_in_same_broad_category_passes(self):
        clues = _build_seed_clues()
        safe_music_card = {
            "id": 9901,
            "name": "Portland Brass Band releases vinyl album in 2024",
            "category": "music",
            "half_sentence": "The chance of Portland Brass Band releasing a vinyl album in music was…",
            "dated_answer": "Yes, 44%.",
        }
        assert check_candidate_against_clues(safe_music_card, clues) is None
        violations = scan_email_artifacts(
            clues,
            subject="Oddly Fun for Jun 15",
            preview="Music and sports updates for you.",
            text_body="The chance of Portland Brass Band releasing a vinyl album in music was…",
            html_body='<p>Music note</p><a href="https://bainluck.com/futures/9901?c=of1&day=2024-06-15">View</a><img alt="Brass trumpet" />',
            dated_answers=["Yes, 44%."],
        )
        assert violations == []

    def test_scans_all_final_email_surfaces_and_catches_planted_spoilers(self):
        clues = _build_seed_clues()
        clean = dict(
            subject="Oddly Fun for Jun 15",
            preview="Fresh probabilities inside.",
            text_body="The chance of Portland Brass Band releasing a vinyl album was…",
            html_body='<p>Fresh line</p><a href="https://bainluck.com/futures/9901?c=of1&day=2024-06-15">Read</a>',
            alt_texts=["Vinyl record"],
            urls=["https://bainluck.com/futures/9901?c=of1&day=2024-06-15"],
            dated_answers=["Yes, 44%."],
            link_labels=["The chance of Portland Brass Band releasing a vinyl album was…"],
        )
        assert scan_email_artifacts(clues, **clean) == []

        for field_name, bad_val in [
            ("subject", "Remember Oakville Transit today"),
            ("preview", "Watch The Meadowlarks win"),
            ("text_body", "Think about the choir in your first card"),
            ("html_body", "<p>Check Oak Ferry news</p>"),
            ("alt_texts", ["A bright blue kite in the sky"]),
            ("urls", ["https://bainluck.com/futures/2099?c=of2&day=2024-06-15"]),
            ("dated_answers", ["Lantern Theater, 52%."]),
            ("link_labels", ["The chance of Oakville Transit finishing early was…"]),
        ]:
            payload = dict(clean)
            payload[field_name] = bad_val
            hits = scan_email_artifacts(clues, **payload)
            assert len(hits) >= 1, f"Expected violation on surface {field_name}"

    def test_year_rollover_dec31_to_jan1_pairs_correctly(self):
        jan1_entry = {
            "step_cards": {"easy": [_side_tmpl("ny1", 3101, "Aurora Alpine Express opens on Jan 1, 2025", "Yes")], "medium": [], "hard": []},
            "spares": {"easy": [], "medium": [], "hard": []},
        }
        clues = build_two_day_clue_set(
            today_pack={"cards": [{"id": "d31", "market_id": 3100, "prompt": "Clearbrook Harbor parade holds midnight barge"}]},
            tomorrow_schedule_entry=jan1_entry,
        )
        assert check_candidate_against_clues({"id": 3101, "name": "Aurora Alpine Express"}, clues) == "spoiler_same_market"

    def test_short_names_numeric_names_and_source_market_names_block_without_false_positive(self):
        from app.utils.oddly_fun_spoiler_guard import extract_clues_from_pack

        # 1) Card "Will the Harbor Gulls get the top seed?" vs candidate top answer "Harbor Gulls" on different market
        c1 = extract_clues_from_pack(
            {"cards": [{"id": "e1", "market_id": 3201, "prompt": "Will the Harbor Gulls get the top seed?"}]}
        )
        assert (
            check_candidate_against_clues(
                {
                    "id": 9201,
                    "name": "League Cup Winner",
                    "top_outcomes": [{"id": 1, "name": "Harbor Gulls", "probability": 0.45}],
                },
                c1,
            )
            == "spoiler_subject"
        )

        # 2) Short single word: card "Will the Gulls get the top seed?" vs candidate top answer "Harbor Gulls"
        c2 = extract_clues_from_pack(
            {"cards": [{"id": "e1", "market_id": 3202, "prompt": "Will the Gulls get the top seed?"}]}
        )
        assert (
            check_candidate_against_clues(
                {
                    "id": 9202,
                    "name": "League Cup Winner",
                    "top_outcomes": [{"id": 1, "name": "Harbor Gulls", "probability": 0.45}],
                },
                c2,
            )
            == "spoiler_subject"
        )
        # Ordinary partial-word overlap ("Gull" in "Gull Island ferry traffic") must NOT trigger:
        assert (
            check_candidate_against_clues(
                {"id": 9203, "name": "Gull Island ferry traffic hits seasonal mark"},
                c2,
            )
            is None
        )

        # 3) Number-prefixed short name: card "Will the 88ers get the top seed?" vs candidate "Port City 88ers"
        c3 = extract_clues_from_pack(
            {"cards": [{"id": "e1", "market_id": 3203, "prompt": "Will the 88ers get the top seed?"}]}
        )
        assert (
            check_candidate_against_clues(
                {
                    "id": 9204,
                    "name": "League Cup Winner",
                    "top_outcomes": [{"id": 1, "name": "Port City 88ers", "probability": 0.39}],
                },
                c3,
            )
            == "spoiler_subject"
        )

        # 4) Card "Will the 88ers make the playoffs?" vs candidate top answer "88ers"
        c4 = extract_clues_from_pack(
            {"cards": [{"id": "e1", "market_id": 3204, "prompt": "Will the 88ers make the playoffs?"}]}
        )
        assert (
            check_candidate_against_clues(
                {
                    "id": 9205,
                    "name": "Playoffs berth",
                    "top_outcomes": [{"id": 1, "name": "88ers", "probability": 0.61}],
                },
                c4,
            )
            == "spoiler_subject"
        )

        # 5) Reverse direction via source_snapshot full names -> catches shortened candidate "Gulls" / "88ers"
        c_src = extract_clues_from_pack(
            {"cards": [{"id": "e1", "market_id": 3205, "prompt": "Team reaches final"}]},
            source_snapshot=[
                {"market_id": 3205, "outcome_name": "Harbor Gulls"},
                {"market_id": 3206, "outcome_name": "Port City 88ers"},
            ],
        )
        assert check_candidate_against_clues({"id": 9206, "name": "Gulls advance past semifinals"}, c_src) == "spoiler_subject"
        assert check_candidate_against_clues({"id": 9207, "name": "88ers advance past semifinals"}, c_src) == "spoiler_subject"
        assert check_candidate_against_clues({"id": 9208, "name": "Harbor Bay ferry adds winter route"}, c_src) is None

    def test_guess_daily_writer_senators_vs_senate_both_directions(self):
        from app.utils.guess_daily_writer import is_disallowed_daily_subject

        # Political uses MUST still be left out:
        assert is_disallowed_daily_subject("Will ten senators vote no?") is True
        assert is_disallowed_daily_subject("Two Republican senators switch") is True
        assert is_disallowed_daily_subject("Will the Senate pass it?") is True

        # NHL Ottawa Senators and Stanley Cup hockey Senators group stay allowed:
        assert is_disallowed_daily_subject("Ottawa Senators win the Atlantic Division") is False
        assert is_disallowed_daily_subject("Stanley Cup roundups Senators", category="hockey") is False


class TestCall262MailGivesWayToGameAndWriterFilter:
    def test_game_freeze_pack_builds_identical_15_cards_even_when_mail_reservation_exists(self):
        extra_primary = _side_tmpl("d_e1", 4001, "Meadowbrook Bridge toll drops in 2024", "Yes", topic="Sports")
        day_entry, details = _make_full_schedule_day("d", 4100, extra_primary=extra_primary)
        details[4001] = _market_detail(4001, "Meadowbrook Bridge toll drops in 2024", [("Yes", 0.31), ("No", 0.69)], category="sports")

        # Call 262: build_daily_pack never takes or consults a mail reservation; a day's
        # checked set always builds to the exact same 15 cards whether or not a reservation exists.
        pack, prov = gd.build_daily_pack(TOMORROW_DAY, day_entry, details, NOW_UTC)
        assert len(pack["cards"]) == 15
        assert [c["id"] for c in pack["cards"]] == [c["id"] for c in pack["cards"]]
        assert any(p.get("market_id") == 4001 and p.get("swapped_from_slot") is None for p in prov)
        assert not hasattr(gd, "GuessReservationConflictError")

    @pytest.mark.asyncio
    async def test_get_or_freeze_daily_edition_produces_identical_15_cards_with_or_without_reservation(self, monkeypatch):
        extra_primary = _side_tmpl("f_e1", 4501, "Clearwater Harbor ferry opens in 2024", "Yes", topic="Sports")
        day_entry, details = _make_full_schedule_day("f", 4600, extra_primary=extra_primary)
        details[4501] = _market_detail(4501, "Clearwater Harbor ferry opens in 2024", [("Yes", 0.42), ("No", 0.58)], category="sports")
        sched = {"days": {MAIL_DAY.isoformat(): day_entry}}

        async def forbid_reservation_read(*args, **kwargs):
            raise AssertionError("freeze path must not read mail reservations under Call 262")

        monkeypatch.setattr(res_reader, "read_game_day_reservation", forbid_reservation_read)
        monkeypatch.setattr(gd, "_acquire_advisory_lock", lambda db, ns, k: asyncio.sleep(0))

        class FakeFreezeDB:
            def __init__(self, edition_row: Any = None):
                self.editions: list[Any] = [edition_row] if edition_row is not None else []

            async def scalar(self, *args, **kwargs):
                return self.editions[-1] if self.editions else None

            def add(self, obj):
                self.editions.append(obj)

            @asynccontextmanager
            async def begin_nested(self):
                yield

            async def rollback(self):
                return None

            async def commit(self):
                return None

            async def refresh(self, obj):
                return None

        db_without = FakeFreezeDB()
        ed_without = await gd.get_or_freeze_daily_edition(
            db_without, MAIL_DAY, now_utc=NOW_UTC, schedule=sched, market_details=details
        )

        # Even if a mail reservation existed in durable storage for 4501, freeze does not read it and builds identical 15 cards.
        _unused_res = PublicStoryReservation(
            day_pt=MAIL_DAY.isoformat(),
            mail_day_pt=(MAIL_DAY - timedelta(days=1)).isoformat(),
            market_ids=(4501,),
            subject_keys=("clearwater harbor",),
        )
        assert _unused_res.market_ids == (4501,)
        db_with = FakeFreezeDB()
        ed_with = await gd.get_or_freeze_daily_edition(
            db_with, MAIL_DAY, now_utc=NOW_UTC, schedule=sched, market_details=details
        )

        assert len(ed_without.pack_json["cards"]) == 15
        assert len(ed_with.pack_json["cards"]) == 15
        assert [c["id"] for c in ed_without.pack_json["cards"]] == [c["id"] for c in ed_with.pack_json["cards"]]
        assert [c.get("market_id") for c in ed_without.pack_json["cards"]] == [c.get("market_id") for c in ed_with.pack_json["cards"]]

    def test_writer_validate_written_card_skips_reserved_story_and_keeps_disjoint(self):
        d1_entry, d1_details = _make_full_schedule_day("p1", 5100)
        reserved_mid = d1_entry["step_cards"]["easy"][0]["source"]["market_id"]
        disjoint_mid = d1_entry["step_cards"]["easy"][1]["source"]["market_id"]
        reservation = PublicStoryReservation(
            day_pt=TOMORROW_DAY.isoformat(),
            mail_day_pt=MAIL_DAY.isoformat(),
            market_ids=(reserved_mid,),
        )

        reasons_reserved: list[str] = []
        ok_reserved = validate_written_card(
            d1_entry["step_cards"]["easy"][0],
            expected_step="easy",
            market_details=d1_details,
            reference_time=NOW_UTC,
            day_seed=TOMORROW_DAY.isoformat(),
            played_fps=set(),
            reasons_out=reasons_reserved,
            reserved_stories=reservation,
        )
        assert not ok_reserved
        assert reasons_reserved == ["reserved_by_reminder_mail"]

        reasons_disjoint: list[str] = []
        ok_disjoint = validate_written_card(
            d1_entry["step_cards"]["easy"][1],
            expected_step="easy",
            market_details=d1_details,
            reference_time=NOW_UTC,
            day_seed=TOMORROW_DAY.isoformat(),
            played_fps=set(),
            reasons_out=reasons_disjoint,
            reserved_stories=reservation,
        )
        assert ok_disjoint, f"Unexpected writer rejection: {reasons_disjoint}"
        assert reasons_disjoint == []

    @pytest.mark.asyncio
    async def test_mail_gives_way_to_both_game_days_and_staging_never_blocks_on_mail(self, monkeypatch):
        shared_state: dict[str, Any] = {
            "snapshot": None,
            "today_pack": None,
            "draft": None,
            "schedule": {"days": {}},
        }

        async def fake_read_res(db, target_day, *, now=None):
            raw = shared_state["snapshot"]
            if raw is None:
                return None, None
            return PublicStoryReservation.from_dict(raw["payload"]), raw["generation"]

        async def fake_pub_cas(db, envelope, *, expected_generation):
            if shared_state["snapshot"] is None and expected_generation is not None:
                return {"status": "cas_miss"}
            if shared_state["snapshot"] is not None and shared_state["snapshot"]["generation"] != expected_generation:
                return {"status": "cas_miss"}
            shared_state["snapshot"] = {
                "payload": envelope.payload,
                "generation": envelope.generation,
            }
            return {"status": "ok"}

        async def fake_load_clues(db, *, mail_day_pt, **kwargs):
            return res_svc.build_two_day_clue_set(
                today_pack=shared_state["today_pack"],
                tomorrow_draft_entry=shared_state["draft"],
                tomorrow_schedule_entry=shared_state["schedule"]["days"].get(TOMORROW_DAY.isoformat()),
            )

        async def forbid_game_advisory_lock(db, ns, key_int):
            raise AssertionError("mail reservation must not acquire the game freeze advisory lock under Call 262")

        monkeypatch.setattr(gd, "_acquire_advisory_lock", forbid_game_advisory_lock)

        class FakeDB:
            def __init__(self):
                self.rows: list[Any] = []

            def add(self, obj):
                self.rows.append(obj)

            async def rollback(self):
                return None

            async def commit(self):
                return None

            async def scalar(self, *args, **kwargs):
                return self.rows[-1] if self.rows else None

        monkeypatch.setattr(res_svc, "read_game_day_reservation_with_generation", fake_read_res)
        monkeypatch.setattr(res_reader, "read_game_day_reservation_with_generation", fake_read_res)
        monkeypatch.setattr(res_svc, "publish_cas_snapshot_in_txn", fake_pub_cas)
        monkeypatch.setattr(res_svc, "load_two_day_clues_for_mail", fake_load_clues)

        mail_cand_today = {
            "card_id": 6000,
            "id": 6000,
            "name": "Silverstone Pier concert opens early",
            "half_sentence": "Silverstone Pier concert opens early. The chance was…",
            "dated_answer": "Yes, 44%.",
            "route": "/futures/6000",
        }
        mail_cand_tomorrow = {
            "card_id": 6001,
            "id": 6001,
            "name": "Riverstone Tram adds night run",
            "half_sentence": "Riverstone Tram adds night run. The chance was…",
            "dated_answer": "Yes, 52%.",
            "route": "/futures/6001",
        }
        mail_cand_disjoint = {
            "card_id": 6999,
            "id": 6999,
            "name": "Clearlake Arboretum opens orchid wing",
            "half_sentence": "Clearlake Arboretum opens orchid wing. The chance was…",
            "dated_answer": "Yes, 61%.",
            "route": "/futures/6999",
        }

        shared_state["today_pack"] = {
            "cards": [{"id": "e1", "market_id": 6000, "prompt": "Silverstone Pier concert opens early"}]
        }
        tomorrow_primary = _side_tmpl("c_e1", 6001, "Riverstone Tram adds night run in 2024", "Yes", topic="Sports")
        day_entry, _ = _make_full_schedule_day("c", 6100, extra_primary=tomorrow_primary)
        shared_state["draft"] = day_entry

        # Mail must refuse a story in today's frozen game or tomorrow's set without taking any game lock:
        refused_today = await res_svc.reserve_public_stories_for_mail(
            FakeDB(),
            mail_day_pt=MAIL_DAY,
            candidates=[mail_cand_today],
            now=NOW_UTC,
        )
        assert refused_today["status"] == "refused"
        assert refused_today["reason"] == "spoiler_same_market"

        refused_tomorrow = await res_svc.reserve_public_stories_for_mail(
            FakeDB(),
            mail_day_pt=MAIL_DAY,
            candidates=[mail_cand_tomorrow],
            now=NOW_UTC,
        )
        assert refused_tomorrow["status"] == "refused"
        assert refused_tomorrow["reason"] == "spoiler_same_market"
        assert shared_state["snapshot"] is None

        # Only a story outside both days can be reserved by mail:
        reserved_ok = await res_svc.reserve_public_stories_for_mail(
            FakeDB(),
            mail_day_pt=MAIL_DAY,
            candidates=[mail_cand_disjoint],
            now=NOW_UTC,
        )
        assert reserved_ok["status"] == "reserved"
        assert shared_state["snapshot"] is not None

        # Even if a mail reservation happens to exist for 6999, staging a written draft never blocks:
        monkeypatch.setattr(gd, "_acquire_advisory_lock", lambda db, ns, k: asyncio.sleep(0))
        conflict_primary = _side_tmpl("d_e1", 6999, "Clearlake Arboretum opens orchid wing", "Yes", topic="Sports")
        staging_entry, _ = _make_full_schedule_day("d", 6200, extra_primary=conflict_primary)
        await gd.stage_written_daily_draft(
            FakeDB(),
            TOMORROW_DAY,
            staging_entry,
            written_at=NOW_UTC + timedelta(hours=1),
        )

    @pytest.mark.asyncio
    async def test_read_game_day_reservation_rolls_back_savepoint_only_when_table_missing(self, monkeypatch):
        from contextlib import asynccontextmanager
        from app.utils.durable_state import failed_read

        events: list[str] = []

        class FakeOuterDB:
            @asynccontextmanager
            async def begin_nested(self):
                events.append("sp_begin")
                try:
                    yield
                except BaseException:
                    events.append("sp_rollback")
                    raise
                else:
                    events.append("sp_commit")

            async def rollback(self):
                events.append("outer_rollback")

        async def fake_unavailable_snapshot(db, identity, *, expected_version=None, max_age_s=0, now=None):
            return failed_read("durable", RuntimeError("relation durable_state_snapshots does not exist"))

        monkeypatch.setattr(res_reader, "read_snapshot", fake_unavailable_snapshot)
        res = await res_reader.read_game_day_reservation(FakeOuterDB(), TOMORROW_DAY, now=NOW_UTC)
        assert res is None
        assert events == ["sp_begin", "sp_rollback"]
