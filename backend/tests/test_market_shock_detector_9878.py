"""The move detector behind "Moving now": what counts as a real move, what is
refused as noise, and how related moves become one storyline.
"""

from __future__ import annotations

import itertools
import math
import random
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from app.utils.graded_card import rendered_percent
from app.utils.market_shock_detector import (
    Link,
    MarketSeries,
    Reading,
    Refusal,
    Shock,
    Tag,
    belief_shift,
    binary_entropy,
    detect_shock,
    group_storylines,
    log_odds,
    move_payload,
    storyline_payload,
    whole_percent,
)

NOW = datetime(2026, 7, 1, 18, 0, tzinfo=UTC)
LONG_AGO = 3000.0  # minutes: before every span


def at(minutes_ago: float) -> datetime:
    return NOW - timedelta(minutes=minutes_ago)


def series(points: list[tuple[float, float]], **changes: Any) -> MarketSeries:
    """``points`` are (minutes ago, probability). The newest is seen until now."""
    seen = changes.pop("seen", NOW)
    readings = [
        Reading(at=at(m), probability=p) for m, p in sorted(points, reverse=True)
    ]
    newest = readings[-1]
    readings[-1] = Reading(at=newest.at, probability=newest.probability, last_seen=seen)
    fields: dict[str, Any] = {
        "outcome_id": 1,
        "market_id": 1,
        "market_title": "A market",
        "outcome_name": "Yes",
        "source": "kalshi",
        "shown_probability": newest.probability,
        "volume_24h": 50_000.0,
        "created_at": NOW - timedelta(days=60),
    }
    fields.update(changes)
    return MarketSeries(readings=readings, **fields)


def moved(
    before: float, now: float, minutes_ago: float = 120.0, **changes: Any
) -> Shock:
    verdict = detect_shock(
        series([(LONG_AGO, before), (minutes_ago, now)], **changes), NOW
    )
    assert verdict.shock is not None, verdict.refusals
    return verdict.shock


def refused(points: list[tuple[float, float]], **changes: Any) -> frozenset[Refusal]:
    verdict = detect_shock(series(points, **changes), NOW)
    assert verdict.shock is None
    return verdict.refusals


class TestTheMeasure:
    def test_openness_is_highest_at_even_and_zero_at_the_ends(self) -> None:
        assert binary_entropy(0.5) == pytest.approx(1.0)
        assert binary_entropy(0.0) == binary_entropy(1.0) == 0.0
        assert binary_entropy(0.2) == pytest.approx(binary_entropy(0.8))
        assert 0.0 < binary_entropy(0.99) < binary_entropy(0.9) < binary_entropy(0.6)

    @pytest.mark.parametrize(
        ("open_move", "settling_move"),
        [
            ((0.35, 0.55), (0.92, 0.99)),
            ((0.35, 0.55), (0.88, 0.99)),
            ((0.50, 0.70), (0.93, 0.99)),
            ((0.40, 0.60), (0.01, 0.03)),
            ((0.45, 0.30), (0.08, 0.01)),
        ],
    )
    def test_an_open_move_outranks_a_settling_one(
        self, open_move: tuple[float, float], settling_move: tuple[float, float]
    ) -> None:
        assert belief_shift(*open_move) > belief_shift(*settling_move)

    def test_the_measure_treats_both_sides_of_a_market_alike(self) -> None:
        for before, now in ((0.35, 0.55), (0.1, 0.4), (0.92, 0.99)):
            assert belief_shift(before, now) == pytest.approx(
                belief_shift(1 - before, 1 - now)
            )
            assert belief_shift(before, now) == pytest.approx(belief_shift(now, before))
        assert belief_shift(0.4, 0.4) == 0.0

    def test_the_last_point_cannot_dominate(self) -> None:
        assert belief_shift(0.97, 0.999999) < belief_shift(0.35, 0.55)
        assert math.isfinite(belief_shift(0.0, 1.0))

    def test_log_odds_stop_growing_past_two_percent_from_a_result(self) -> None:
        assert log_odds(0.98) == log_odds(0.999) == log_odds(1.0)
        assert log_odds(0.02) == log_odds(0.001) == log_odds(0.0)
        assert log_odds(0.98) == pytest.approx(-log_odds(0.02))
        assert log_odds(0.97) < log_odds(0.98)
        assert log_odds(0.5) == pytest.approx(0.0)

    def test_whole_percent_matches_what_the_surfaces_print(self) -> None:
        for step in range(2001):
            probability = step / 2000
            assert whole_percent(probability) == rendered_percent(probability)


class TestARealMove:
    def test_a_held_move_is_reported_with_its_two_printed_numbers(self) -> None:
        shock = moved(0.35, 0.55, minutes_ago=120)
        assert (shock.window.before_percent, shock.window.now_percent) == (35, 55)
        assert shock.window.points == 20
        assert shock.window.hours == 6
        assert shock.tag is Tag.SURGING
        assert shock.onset == at(120)

    @pytest.mark.parametrize(
        ("minutes_ago", "hours"), [(30, 1), (59, 1), (61, 6), (359, 6), (361, 24)]
    )
    def test_the_move_is_dated_to_the_shortest_span_that_holds_it(
        self, minutes_ago: float, hours: int
    ) -> None:
        assert moved(0.35, 0.55, minutes_ago=minutes_ago).window.hours == hours

    def test_a_move_in_two_steps_is_dated_to_the_span_that_holds_most_of_it(
        self,
    ) -> None:
        # Seven points in the last hour, twenty-two since this morning. The
        # card must not print the last hour's seven as the move.
        verdict = detect_shock(series([(LONG_AGO, 0.30), (300, 0.45), (30, 0.52)]), NOW)
        assert verdict.shock is not None
        window = verdict.shock.window
        assert (window.hours, window.before_percent, window.points) == (6, 30, 22)

    def test_a_last_step_that_holds_most_of_the_move_dates_it(self) -> None:
        verdict = detect_shock(series([(LONG_AGO, 0.30), (300, 0.33), (30, 0.52)]), NOW)
        assert verdict.shock is not None
        window = verdict.shock.window
        assert (window.hours, window.before_percent, window.points) == (1, 33, 19)

    def test_a_fall_is_plunging(self) -> None:
        shock = moved(0.60, 0.38)
        assert shock.tag is Tag.PLUNGING
        assert shock.window.points == -22

    def test_a_move_that_undoes_an_earlier_one_is_reversing(self) -> None:
        verdict = detect_shock(series([(LONG_AGO, 0.40), (300, 0.55), (30, 0.47)]), NOW)
        assert verdict.shock is not None
        assert verdict.shock.window.hours == 1
        assert verdict.shock.window.points == -8
        assert verdict.shock.tag is Tag.REVERSING

    def test_a_reversal_carries_the_number_it_is_turning_back_toward(self) -> None:
        # 40 this morning, 55 by midday, 47 now. "Reversing" is a claim about
        # the 40, so the move has to carry it for the card to print.
        verdict = detect_shock(series([(LONG_AGO, 0.40), (300, 0.55), (30, 0.47)]), NOW)
        assert verdict.shock is not None
        earlier = verdict.shock.earlier
        assert earlier is not None
        assert (earlier.hours, earlier.before_percent) == (6, 40)
        assert move_payload(verdict.shock) | {"title": "", "outcome": ""} == {
            "market_id": 1,
            "outcome_id": 1,
            "title": "",
            "outcome": "",
            "before_percent": 55,
            "now_percent": 47,
            "points": -8,
            "window_hours": 1,
            "tag": "Reversing",
            "earlier_percent": 40,
            "earlier_hours": 6,
        }

    def test_the_earlier_number_comes_from_the_nearest_span_that_shows_the_turn(
        self,
    ) -> None:
        # Level at 56 for the last ten hours, so six hours ago shows no rise to
        # give back. A day ago does.
        verdict = detect_shock(series([(LONG_AGO, 0.40), (600, 0.56), (30, 0.47)]), NOW)
        assert verdict.shock is not None
        assert verdict.shock.tag is Tag.REVERSING
        earlier = verdict.shock.earlier
        assert earlier is not None
        assert (earlier.hours, earlier.before_percent) == (24, 40)

    def test_a_rise_that_undoes_a_fall_is_reversing_with_the_higher_number(
        self,
    ) -> None:
        verdict = detect_shock(series([(LONG_AGO, 0.60), (300, 0.42), (30, 0.51)]), NOW)
        assert verdict.shock is not None
        assert verdict.shock.tag is Tag.REVERSING
        assert verdict.shock.window.points == 9
        earlier = verdict.shock.earlier
        assert earlier is not None
        assert (earlier.hours, earlier.before_percent) == (6, 60)

    def test_a_plain_rise_or_fall_has_no_earlier_number(self) -> None:
        for shock in (moved(0.35, 0.55), moved(0.60, 0.38)):
            assert shock.earlier is None
            payload = move_payload(shock)
            assert payload["earlier_percent"] is None
            assert payload["earlier_hours"] is None

    def test_an_earlier_step_too_small_to_call_a_turn_is_not_reported(self) -> None:
        # Up four, then down eight: the four is under the five-point line, so
        # this is a fall, and no earlier number is offered.
        verdict = detect_shock(series([(LONG_AGO, 0.51), (300, 0.55), (30, 0.47)]), NOW)
        assert verdict.shock is not None
        assert verdict.shock.tag is Tag.PLUNGING
        assert verdict.shock.earlier is None

    def test_a_jump_from_open_to_near_certain_is_a_move(self) -> None:
        assert moved(0.60, 0.98).window.points == 38

    def test_a_slow_climb_counts_once_it_is_big_enough(self) -> None:
        steps = [(LONG_AGO, 0.30)] + [
            (300 - i * 20, 0.30 + i * 0.01) for i in range(15)
        ]
        verdict = detect_shock(series(steps), NOW)
        assert verdict.shock is not None
        assert verdict.shock.window.points == 14
        assert verdict.shock.window.hours == 6

    def test_the_span_must_start_from_a_dated_reading(self) -> None:
        # The first reading is two hours old, so only the 1-hour span could be
        # dated, and nothing moved inside it.
        assert refused([(120, 0.35), (90, 0.55)]) == {
            Refusal.TOO_SMALL,
            Refusal.NO_DATED_START,
        }


class TestNoiseIsRefused:
    def test_one_reading_nobody_confirmed(self) -> None:
        assert refused([(LONG_AGO, 0.30), (2, 0.62)]) == {Refusal.UNCONFIRMED}

    def test_a_tick_that_came_straight_back(self) -> None:
        assert refused([(LONG_AGO, 0.30), (40, 0.62), (39, 0.30)]) == {
            Refusal.TOO_SMALL
        }
        assert refused([(LONG_AGO, 0.30), (40, 0.62), (39, 0.33)]) == {
            Refusal.TOO_SMALL
        }

    @pytest.mark.parametrize(("held", "ok"), [(9.9, False), (10.0, True), (45.0, True)])
    def test_a_new_level_must_hold_ten_minutes(self, held: float, ok: bool) -> None:
        verdict = detect_shock(series([(LONG_AGO, 0.30), (held, 0.62)]), NOW)
        assert (verdict.shock is not None) is ok
        if not ok:
            assert verdict.refusals == {Refusal.UNCONFIRMED}

    def test_a_level_held_ten_minutes_but_not_seen_since(self) -> None:
        # Seen for nine minutes, then nothing: still unconfirmed.
        assert refused([(LONG_AGO, 0.30), (30, 0.62)], seen=at(21)) == {
            Refusal.UNCONFIRMED
        }

    @pytest.mark.parametrize(
        ("age", "ok"), [(45.0, True), (45.1, False), (600.0, False)]
    )
    def test_the_newest_reading_must_be_recent(self, age: float, ok: bool) -> None:
        verdict = detect_shock(
            series([(LONG_AGO, 0.35), (700, 0.55)], seen=at(age)), NOW
        )
        assert (verdict.shock is not None) is ok
        if not ok:
            assert verdict.refusals == {Refusal.OLD_READING}

    @pytest.mark.parametrize(
        ("bid", "ask", "ok"),
        [
            (0.50, 0.60, True),
            (0.50, 0.6001, False),
            (0.20, 0.90, False),
            (None, 0.6, True),
        ],
    )
    def test_a_wide_book_is_not_a_number(
        self, bid: float | None, ask: float, ok: bool
    ) -> None:
        base = series([(LONG_AGO, 0.35), (120, 0.55)])
        newest = base.readings[-1]
        readings = [
            *base.readings[:-1],
            Reading(
                at=newest.at,
                probability=newest.probability,
                last_seen=newest.last_seen,
                bid=bid,
                ask=ask,
            ),
        ]
        verdict = detect_shock(
            MarketSeries(
                **{
                    **{f: getattr(base, f) for f in base.__dataclass_fields__},
                    "readings": readings,
                }
            ),
            NOW,
        )
        assert (verdict.shock is not None) is ok
        if not ok:
            assert verdict.refusals == {Refusal.WIDE_BOOK}

    def test_a_wide_reading_in_the_past_is_ignored(self) -> None:
        # The wide reading sits where the six-hour span starts. Used as that
        # start, it would turn one point into a forty-four point fall.
        base = series([(LONG_AGO, 0.35), (400, 0.80), (120, 0.36)])
        readings = list(base.readings)
        readings[1] = Reading(at=readings[1].at, probability=0.80, bid=0.05, ask=0.95)
        fields = {f: getattr(base, f) for f in base.__dataclass_fields__}
        verdict = detect_shock(MarketSeries(**{**fields, "readings": readings}), NOW)
        assert verdict.refusals == {Refusal.TOO_SMALL}

    @pytest.mark.parametrize(
        "volume", [None, 0, 0.0, -5, float("nan"), float("inf"), True]
    )
    def test_an_untraded_market(self, volume: Any) -> None:
        assert refused([(LONG_AGO, 0.35), (120, 0.55)], volume_24h=volume) == {
            Refusal.UNTRADED
        }

    def test_a_source_with_no_volume_is_not_refused_for_it(self) -> None:
        shock = moved(0.35, 0.55, volume_24h=None, reports_volume=False)
        assert shock.window.points == 20

    def test_a_source_that_went_silent_and_came_back_elsewhere(self) -> None:
        readings = [
            Reading(at=at(1800), probability=0.30, last_seen=at(1200)),
            Reading(at=at(50), probability=0.55, last_seen=NOW),
        ]
        base = series([(LONG_AGO, 0.30), (50, 0.55)])
        fields = {f: getattr(base, f) for f in base.__dataclass_fields__}
        verdict = detect_shock(MarketSeries(**{**fields, "readings": readings}), NOW)
        assert verdict.shock is None
        assert verdict.refusals == {Refusal.NO_DATED_START, Refusal.SILENT_GAP}

    def test_a_short_silence_is_not_a_gap(self) -> None:
        readings = [
            Reading(at=at(1800), probability=0.30, last_seen=at(125)),
            Reading(at=at(120), probability=0.55, last_seen=NOW),
        ]
        base = series([(LONG_AGO, 0.30), (120, 0.55)])
        fields = {f: getattr(base, f) for f in base.__dataclass_fields__}
        verdict = detect_shock(MarketSeries(**{**fields, "readings": readings}), NOW)
        assert verdict.shock is not None

    @pytest.mark.parametrize(
        ("before", "now"),
        [
            (0.93, 0.99),
            (0.99, 0.93),
            (0.90, 0.99),
            (0.07, 0.01),
            (0.01, 0.07),
            (0.10, 0.04),
        ],
    )
    def test_a_drift_between_two_near_certain_numbers(
        self, before: float, now: float
    ) -> None:
        assert refused([(LONG_AGO, before), (120, now)]) == {Refusal.NEAR_CERTAIN_DRIFT}

    @pytest.mark.parametrize(
        ("before", "now"), [(0.95, 0.99), (0.97, 1.0), (0.03, 0.0)]
    )
    def test_a_few_points_near_a_result(self, before: float, now: float) -> None:
        assert refused([(LONG_AGO, before), (120, now)]) == {Refusal.TOO_SMALL}

    @pytest.mark.parametrize(
        ("before", "now"), [(0.89, 0.99), (0.11, 0.01), (0.60, 0.98)]
    )
    def test_a_move_that_starts_open_and_ends_near_certain_counts(
        self, before: float, now: float
    ) -> None:
        assert moved(before, now).window.before_percent == whole_percent(before)

    @pytest.mark.parametrize(
        ("before", "now", "ok"),
        [
            (0.50, 0.54, False),
            (0.50, 0.55, True),
            (0.50, 0.46, False),
            (0.50, 0.45, True),
        ],
    )
    def test_five_printed_points_is_the_line(
        self, before: float, now: float, ok: bool
    ) -> None:
        verdict = detect_shock(series([(LONG_AGO, before), (120, now)]), NOW)
        assert (verdict.shock is not None) is ok
        if not ok:
            assert verdict.refusals == {Refusal.TOO_SMALL}

    @pytest.mark.parametrize("shown", [0.40, 0.58, None, float("nan")])
    def test_a_move_the_page_does_not_show(self, shown: Any) -> None:
        assert refused([(LONG_AGO, 0.35), (120, 0.55)], shown_probability=shown) == {
            Refusal.NOT_THE_SHOWN_NUMBER
        }

    def test_a_shown_number_within_two_points_is_the_same_number(self) -> None:
        assert moved(0.35, 0.55, shown_probability=0.57).window.now_percent == 55

    @pytest.mark.parametrize(
        ("days_old", "ok"), [(2.0, False), (3.2, False), (3.3, True)]
    )
    def test_a_market_must_be_older_than_its_opening(
        self, days_old: float, ok: bool
    ) -> None:
        verdict = detect_shock(
            series(
                [(LONG_AGO, 0.35), (120, 0.55)],
                created_at=NOW - timedelta(days=days_old),
            ),
            NOW,
        )
        assert (verdict.shock is not None) is ok
        if not ok:
            assert verdict.refusals == {Refusal.MARKET_TOO_NEW}


class TestADeadlineRunningOut:
    SOON = NOW + timedelta(days=10)

    def test_a_slow_fall_near_the_date_is_the_date_not_news(self) -> None:
        assert refused(
            [(LONG_AGO, 0.50), (700, 0.42)], is_binary=True, resolves_at=self.SOON
        ) == {Refusal.DEADLINE_RUNNING_OUT}
        assert refused(
            [(LONG_AGO, 0.50), (120, 0.40)], is_binary=True, resolves_at=self.SOON
        ) == {Refusal.DEADLINE_RUNNING_OUT}

    def test_a_sharp_fall_near_the_date_is_news(self) -> None:
        shock = moved(0.60, 0.30, is_binary=True, resolves_at=self.SOON)
        assert shock.tag is Tag.PLUNGING

    def test_a_big_fall_spread_over_the_day_is_still_the_date(self) -> None:
        # Twenty points, but dated to the day and not to the last six hours.
        assert refused(
            [(LONG_AGO, 0.60), (700, 0.40)], is_binary=True, resolves_at=self.SOON
        ) == {Refusal.DEADLINE_RUNNING_OUT}
        assert moved(0.60, 0.40, minutes_ago=300, is_binary=True, resolves_at=self.SOON)

    def test_a_fall_of_fifteen_inside_six_hours_is_the_line(self) -> None:
        assert moved(0.60, 0.45, is_binary=True, resolves_at=self.SOON)
        assert refused(
            [(LONG_AGO, 0.60), (120, 0.46)], is_binary=True, resolves_at=self.SOON
        ) == {Refusal.DEADLINE_RUNNING_OUT}

    def test_the_rule_is_only_for_falls_on_yes_or_no_markets_near_their_date(
        self,
    ) -> None:
        assert moved(0.50, 0.40, is_binary=False, resolves_at=self.SOON)
        assert moved(0.40, 0.50, is_binary=True, resolves_at=self.SOON)
        assert moved(0.50, 0.40, is_binary=True, resolves_at=NOW + timedelta(days=31))
        assert moved(0.50, 0.40, is_binary=True, resolves_at=None)


class TestBadInput:
    def test_nothing_usable(self) -> None:
        assert detect_shock(series([(LONG_AGO, 0.3)], shown_probability=0.3), NOW)
        empty = MarketSeries(
            outcome_id=1,
            market_id=1,
            market_title="t",
            outcome_name="Yes",
            source="kalshi",
            readings=[],
            shown_probability=0.5,
        )
        assert detect_shock(empty, NOW).refusals == {Refusal.NO_READINGS}

    def test_invalid_and_future_readings_are_dropped(self) -> None:
        base = series([(LONG_AGO, 0.35), (120, 0.55)])
        junk = [
            Reading(at=at(60), probability=float("nan")),
            Reading(at=at(50), probability=1.7),
            Reading(at=at(40), probability=-0.2),
            Reading(at=NOW + timedelta(minutes=5), probability=0.01),
            Reading(at=at(30), probability=True),  # type: ignore[arg-type]
        ]
        fields = {f: getattr(base, f) for f in base.__dataclass_fields__}
        shuffled = [*junk, *reversed(base.readings)]
        verdict = detect_shock(MarketSeries(**{**fields, "readings": shuffled}), NOW)
        assert verdict.shock is not None
        assert verdict.shock.window.points == 20

    def test_times_without_a_zone_are_read_as_utc(self) -> None:
        naive_now = NOW.replace(tzinfo=None)
        readings = [
            Reading(at=naive_now - timedelta(minutes=LONG_AGO), probability=0.35),
            Reading(
                at=naive_now - timedelta(minutes=120),
                probability=0.55,
                last_seen=naive_now,
            ),
        ]
        base = series([(LONG_AGO, 0.35), (120, 0.55)])
        fields = {f: getattr(base, f) for f in base.__dataclass_fields__}
        verdict = detect_shock(
            MarketSeries(**{**fields, "readings": readings}), naive_now
        )
        assert verdict.shock is not None

    def test_random_series_never_break_it_and_every_move_keeps_its_promises(
        self,
    ) -> None:
        rng = random.Random(16385)
        found = 0
        for _ in range(4000):
            count = rng.randint(0, 12)
            points = [
                (
                    rng.uniform(0, 2000),
                    rng.choice([rng.random(), rng.random(), 0.0, 1.0]),
                )
                for _ in range(count)
            ]
            readings = [
                Reading(
                    at=at(m),
                    probability=p,
                    last_seen=rng.choice([None, at(m * rng.random())]),
                    bid=rng.choice([None, p - 0.03]),
                    ask=rng.choice([None, p + rng.choice([0.03, 0.2])]),
                )
                for m, p in points
            ]
            candidate = MarketSeries(
                outcome_id=1,
                market_id=1,
                market_title="t",
                outcome_name="Yes",
                source="kalshi",
                readings=readings,
                shown_probability=rng.choice([None, rng.random()]),
                volume_24h=rng.choice([None, 0.0, 10.0, 1e6]),
                created_at=rng.choice([None, at(rng.uniform(0, 20000))]),
                is_binary=rng.random() < 0.5,
                resolves_at=rng.choice(
                    [None, NOW + timedelta(days=rng.uniform(-5, 90))]
                ),
            )
            verdict = detect_shock(candidate, NOW)
            if verdict.shock is None:
                assert verdict.refusals
                continue
            found += 1
            shock = verdict.shock
            assert not verdict.refusals
            assert abs(shock.window.points) >= 5
            assert shock.window.hours in (1, 6, 24)
            assert shock.score > 0 and math.isfinite(shock.score)
            assert shock.onset <= NOW
            direction = 1 if shock.window.points > 0 else -1
            if shock.tag is Tag.REVERSING:
                assert shock.earlier is not None
                assert shock.earlier.hours > shock.window.hours
                assert shock.earlier in shock.windows
                turn = shock.window.before_percent - shock.earlier.before_percent
                assert turn * direction <= -5
            else:
                assert shock.earlier is None
                assert shock.tag is (Tag.SURGING if direction > 0 else Tag.PLUNGING)
        assert found > 0

    def test_random_turns_are_called_reversals_exactly_when_they_are(self) -> None:
        # Three levels: where it stood, where it went, where it is now. The
        # middle step is one to five hours old, so both longer spans start
        # from the first level.
        rng = random.Random(9878)
        reversals = plain = 0
        for _ in range(3000):
            first, middle, last = (rng.uniform(0.12, 0.88) for _ in range(3))
            verdict = detect_shock(
                series(
                    [
                        (LONG_AGO, first),
                        (rng.uniform(70, 340), middle),
                        (rng.uniform(15, 55), last),
                    ]
                ),
                NOW,
            )
            if verdict.shock is None:
                continue
            shock = verdict.shock
            direction = 1 if shock.window.points > 0 else -1
            gave_back = (whole_percent(middle) - whole_percent(first)) * direction <= -5
            if shock.window.hours == 1 and gave_back:
                reversals += 1
                assert shock.tag is Tag.REVERSING
                assert shock.earlier is not None
                assert shock.earlier.hours == 6
                assert shock.earlier.before_percent == whole_percent(first)
                assert shock.window.before_percent == whole_percent(middle)
            else:
                plain += 1
                assert shock.tag is (Tag.SURGING if direction > 0 else Tag.PLUNGING)
                assert shock.earlier is None
        assert reversals > 100 and plain > 100


class TestPeersAndLiquidity:
    @staticmethod
    def _peer(before: float, now: float, minutes_ago: float = 110.0) -> list[Reading]:
        return [
            Reading(at=at(LONG_AGO), probability=before),
            Reading(at=at(minutes_ago), probability=now, last_seen=NOW),
        ]

    def test_a_second_source_moving_the_same_way_adds_weight(self) -> None:
        alone = moved(0.35, 0.55)
        one = moved(0.35, 0.55, peers=[self._peer(0.36, 0.52)])
        two = moved(0.35, 0.55, peers=[self._peer(0.36, 0.52), self._peer(0.30, 0.50)])
        many = moved(0.35, 0.55, peers=[self._peer(0.36, 0.52)] * 5)
        assert (alone.confirmations, one.confirmations, two.confirmations) == (0, 1, 2)
        assert one.score == pytest.approx(alone.score * 1.25)
        assert two.score == pytest.approx(alone.score * 1.5)
        assert many.score == pytest.approx(two.score)

    @pytest.mark.parametrize(
        "peer",
        [
            [(LONG_AGO, 0.36), (110, 0.30)],  # the other way
            [(LONG_AGO, 0.50), (110, 0.30)],  # the other way, and just as far
            [(LONG_AGO, 0.36), (110, 0.39)],  # barely moved
            [(LONG_AGO, 0.36)],  # did not move
            [],
        ],
    )
    def test_a_source_that_does_not_agree_adds_nothing(
        self, peer: list[tuple[float, float]]
    ) -> None:
        readings = [Reading(at=at(m), probability=p, last_seen=NOW) for m, p in peer]
        assert moved(0.35, 0.55, peers=[readings]).confirmations == 0

    def test_a_source_not_read_lately_adds_nothing(self) -> None:
        old = [
            Reading(at=at(LONG_AGO), probability=0.36),
            Reading(at=at(110), probability=0.52, last_seen=at(60)),
        ]
        assert moved(0.35, 0.55, peers=[old]).confirmations == 0

    def test_more_trading_never_lowers_the_score(self) -> None:
        volumes = [1, 10, 100, 1_000, 10_000, 100_000, 10_000_000]
        scores = [moved(0.35, 0.55, volume_24h=float(v)).score for v in volumes]
        assert scores == sorted(scores)
        assert scores[-1] == pytest.approx(moved(0.35, 0.55, volume_24h=1e12).score)
        assert scores[0] >= 0.5 * scores[-1]

    def test_thin_trading_weighs_about_half_of_deep_trading(self) -> None:
        thin = moved(0.35, 0.55, volume_24h=1.0).score
        middling = moved(0.35, 0.55, volume_24h=1_000.0).score
        deep = moved(0.35, 0.55, volume_24h=100_000.0).score
        assert thin < middling < deep
        assert thin == pytest.approx(
            deep * (0.5 + 0.5 * math.log10(2.0) / 5.0), rel=1e-4
        )
        assert middling == pytest.approx(
            deep * (0.5 + 0.5 * math.log10(1_001.0) / 5.0), rel=1e-4
        )

    def test_a_source_with_no_volume_weighs_three_quarters(self) -> None:
        deep = moved(0.35, 0.55, volume_24h=100_000.0).score
        unknown = moved(
            0.35, 0.55, source="datagolf", reports_volume=False, volume_24h=None
        ).score
        assert unknown == pytest.approx(0.75 * deep, rel=1e-4)


def team_move(outcome_id: int, before: float, now: float, **changes: Any) -> Shock:
    fields: dict[str, Any] = {
        "outcome_id": outcome_id,
        "market_id": outcome_id * 10,
        "market_title": f"Market {outcome_id}",
        "outcome_name": "Thunder",
    }
    fields.update(changes)
    return moved(before, now, **fields)


class TestStorylines:
    def test_one_piece_of_news_is_one_storyline(self) -> None:
        title = team_move(1, 0.30, 0.52, team_id=7, subject="Thunder", league="NBA")
        conference = team_move(
            2, 0.45, 0.60, team_id=7, subject="Thunder", league="NBA"
        )
        mvp = team_move(3, 0.20, 0.27, team_id=7, subject="Thunder", league="NBA")
        unrelated = team_move(4, 0.40, 0.60, minutes_ago=30, league="Politics")
        storylines = group_storylines([mvp, unrelated, conference, title])

        assert len(storylines) == 2
        by_lead = {s.lead.series.outcome_id: s for s in storylines}
        ripple = by_lead[1]
        assert [r.series.outcome_id for r in ripple.ripples] == [2, 3]
        assert ripple.link is Link.TEAM
        assert by_lead[4].ripples == ()
        assert by_lead[4].link is None

    def test_the_lead_is_the_biggest_shift_in_belief(self) -> None:
        small = team_move(1, 0.50, 0.56, team_id=7)
        big = team_move(2, 0.30, 0.60, team_id=7)
        (storyline,) = group_storylines([small, big])
        assert storyline.lead.series.outcome_id == 2

    @pytest.mark.parametrize(
        ("left", "right", "link"),
        [
            ({"event_id": 5}, {"event_id": 5}, Link.EVENT),
            ({"team_id": 5}, {"team_id": 5}, Link.TEAM),
            ({"subject": "Jordan  Rivers"}, {"subject": "jordan rivers"}, Link.SUBJECT),
            ({"event_id": 5, "team_id": 9}, {"event_id": 5, "team_id": 9}, Link.EVENT),
        ],
    )
    def test_what_two_moves_share(
        self, left: dict[str, Any], right: dict[str, Any], link: Link
    ) -> None:
        (storyline,) = group_storylines(
            [team_move(1, 0.3, 0.5, **left), team_move(2, 0.3, 0.45, **right)]
        )
        assert storyline.link is link
        assert len(storyline.ripples) == 1

    @pytest.mark.parametrize(
        ("left", "right"),
        [
            ({"event_id": 5}, {"event_id": 6}),
            ({"team_id": 5}, {"event_id": 5}),
            ({"subject": "Jordan Rivers"}, {"subject": "Jordan River"}),
            ({"subject": ""}, {"subject": "  "}),
            ({}, {}),
        ],
    )
    def test_moves_that_share_nothing_stay_apart(
        self, left: dict[str, Any], right: dict[str, Any]
    ) -> None:
        storylines = group_storylines(
            [team_move(1, 0.3, 0.5, **left), team_move(2, 0.3, 0.45, **right)]
        )
        assert len(storylines) == 2
        assert all(s.link is None and s.ripples == () for s in storylines)

    def test_a_market_counts_once(self) -> None:
        winner = team_move(1, 0.30, 0.55, market_id=77, team_id=1)
        loser = team_move(2, 0.50, 0.30, market_id=77, team_id=2)
        (storyline,) = group_storylines([loser, winner])
        assert storyline.lead.series.outcome_id == 1
        assert storyline.ripples == ()

    def test_a_ladder_of_markets_counts_once(self) -> None:
        rungs = [
            team_move(i, 0.30, 0.40 + i / 100, group_id="ladder", team_id=3)
            for i in range(1, 5)
        ]
        other = team_move(9, 0.30, 0.45, team_id=3)
        (storyline,) = group_storylines([*rungs, other])
        assert {storyline.lead.series.outcome_id} | {
            r.series.outcome_id for r in storyline.ripples
        } == {4, 9}

    @pytest.mark.parametrize(
        ("gap_minutes", "league", "together"),
        [(29, "NBA", True), (30, "NBA", True), (31, "NBA", False), (5, "NFL", False)],
    )
    def test_moves_that_began_together_in_one_league(
        self, gap_minutes: float, league: str, together: bool
    ) -> None:
        first = team_move(1, 0.30, 0.50, minutes_ago=200, league="NBA")
        second = team_move(2, 0.30, 0.45, minutes_ago=200 - gap_minutes, league=league)
        storylines = group_storylines([first, second])
        assert (len(storylines) == 1) is together
        if together:
            assert storylines[0].link is Link.LEAGUE

    def test_no_league_is_not_a_league(self) -> None:
        first = team_move(1, 0.30, 0.50, league=None)
        second = team_move(2, 0.30, 0.45, league="  ")
        assert len(group_storylines([first, second])) == 2

    def test_links_chain(self) -> None:
        a = team_move(1, 0.30, 0.60, team_id=1)
        b = team_move(2, 0.30, 0.50, team_id=1, subject="Jordan Rivers")
        c = team_move(3, 0.30, 0.45, subject="Jordan Rivers")
        (storyline,) = group_storylines([c, a, b])
        assert [r.series.outcome_id for r in storyline.ripples] == [2, 3]
        assert storyline.link is Link.TEAM

    def test_input_order_never_changes_the_answer(self) -> None:
        shocks = [
            team_move(1, 0.30, 0.52, team_id=7, league="NBA"),
            team_move(2, 0.45, 0.60, team_id=7, league="NBA"),
            team_move(3, 0.20, 0.27, subject="Jordan Rivers"),
            team_move(4, 0.40, 0.60, subject="Jordan Rivers"),
            team_move(5, 0.40, 0.60, minutes_ago=30),
            team_move(6, 0.40, 0.60, minutes_ago=30),
        ]
        expected = [storyline_payload(s) for s in group_storylines(shocks)]
        for order in itertools.permutations(shocks):
            assert [storyline_payload(s) for s in group_storylines(order)] == expected

    def test_the_strongest_storyline_comes_first_whatever_order_they_arrive_in(
        self,
    ) -> None:
        small = team_move(1, 0.40, 0.46, subject="Alder")
        middle = team_move(2, 0.40, 0.55, subject="Birch")
        large = team_move(3, 0.40, 0.70, subject="Cedar")
        for order in itertools.permutations([small, middle, large]):
            leads = [s.lead.series.outcome_id for s in group_storylines(order)]
            assert leads == [3, 2, 1]

    def test_a_league_link_is_named_for_the_league(self) -> None:
        first = team_move(1, 0.40, 0.60, league="Coastal League", outcome_name="Yes")
        second = team_move(2, 0.40, 0.55, league="Coastal League", outcome_name="Yes")
        (storyline,) = group_storylines([first, second])
        payload = storyline_payload(storyline)
        assert (payload["link"], payload["label"]) == ("league", "Coastal League")
        assert len(payload["ripples"]) == 1

    def test_limits(self) -> None:
        shocks = [team_move(i, 0.30, 0.40 + i / 100, team_id=1) for i in range(1, 9)]
        lone = [team_move(20 + i, 0.30, 0.45, minutes_ago=30 + i) for i in range(5)]
        (storyline, *_rest) = group_storylines([*shocks, *lone], limit=3, max_ripples=2)
        assert len(storyline.ripples) == 2
        assert len(group_storylines([*shocks, *lone], limit=3)) == 3
        assert group_storylines([*shocks, *lone], limit=0) == []
        assert group_storylines(shocks, max_ripples=0)[0].ripples == ()
        assert group_storylines([]) == []

    def test_what_the_reader_gets(self) -> None:
        lead = team_move(1, 0.30, 0.52, team_id=7, subject="Thunder", league="NBA")
        ripple = team_move(2, 0.45, 0.60, team_id=7, subject="Thunder", league="NBA")
        (storyline,) = group_storylines([ripple, lead])
        payload = storyline_payload(storyline)
        assert payload == {
            "key": storyline.key,
            "tag": "Surging",
            "link": "team",
            "label": "Thunder",
            "lead": {
                "market_id": 10,
                "outcome_id": 1,
                "title": "Market 1",
                "outcome": "Thunder",
                "before_percent": 30,
                "now_percent": 52,
                "points": 22,
                "window_hours": 6,
                "tag": "Surging",
                "earlier_percent": None,
                "earlier_hours": None,
            },
            "ripples": [
                {
                    "market_id": 20,
                    "outcome_id": 2,
                    "title": "Market 2",
                    "outcome": "Thunder",
                    "before_percent": 45,
                    "now_percent": 60,
                    "points": 15,
                    "window_hours": 6,
                    "tag": "Surging",
                    "earlier_percent": None,
                    "earlier_hours": None,
                }
            ],
        }
        assert len(storyline.key) == 12
