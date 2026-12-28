"""CU Finding 4 (#16673 / #13897): date day, year, and season numbers are never thresholds."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from app.utils import cu_frame as cu_frame_mod
from app.utils import discover_cu_machinery as machinery
from app.utils.cu_frame import (
    DROP_VALUE_IS_DATE,
    DROP_VALUE_NOT_IN_TITLE,
    _title_without_dates,
    sanitize_cu_frame,
    value_appears_in_title,
)
from app.utils.discover_llm_view import DISCOVER_LLM_METADATA_KEY
from app.utils.futures_liveness import ENTITY_LINKS_METADATA_KEY

NOW = datetime(2026, 12, 25, 12, tzinfo=UTC)


@pytest.fixture(autouse=True)
def fixed_clock(monkeypatch):
    """Pin the module clock so wall-clock fixture guards stay deterministic (#12252)."""

    class Meta(type(datetime)):
        def __instancecheck__(cls, value):
            return isinstance(value, datetime)

    class Fixed(datetime, metaclass=Meta):
        @classmethod
        def now(cls, tz=None):
            return NOW.astimezone(tz) if tz else NOW.replace(tzinfo=None)

    monkeypatch.setattr(cu_frame_mod, "datetime", Fixed)


def _check(title: str, value: str, *, unit: str | None = None, window_date: str | None = None):
    raw = {
        "measure": "wins",
        "comparator": "gte",
        "value": value,
        "unit": unit,
        "horizon_kind": "monthly",
        "window_date": window_date,
    }
    return sanitize_cu_frame(raw, title=title)


@pytest.mark.parametrize(
    "title, date_number, real_threshold",
    [
        ("Will Lakehaven reach 10 wins by 5 March?", "5", "10"),
        ("Will Lakehaven reach 10 wins by 5 March 2032?", "5", "10"),
        ("Will Lakehaven reach 10 wins before 5 March 2032?", "5", "10"),
        ("Will Lakehaven reach 10 wins on 5 March?", "5", "10"),
        ("Will Lakehaven reach 10 wins through 31 Dec?", "31", "10"),
        ("Will Lakehaven reach 10 wins until 8 April 2032?", "8", "10"),
        ("Will Lakehaven reach 10 wins after 12 May 2032?", "12", "10"),
        ("Will Lakehaven reach 10 wins since 4 June 2032?", "4", "10"),
        ("Will Lakehaven reach 10 wins from 7 July 2032?", "7", "10"),
        ("Will Lakehaven reach 10 wins in month ending 5 March 2032?", "5", "10"),
        ("Will Lakehaven reach 10 wins as of 5 March 2032?", "5", "10"),
        ("Will Lakehaven reach 10 wins by the 5th of March?", "5", "10"),
        ("Will Lakehaven reach 10 wins 5th March 2032?", "5", "10"),
        ("Will Lakehaven reach 10 wins 5 of March 2032?", "5", "10"),
        ("Will Lakehaven reach 10 wins (5 March 2032)?", "5", "10"),
        ("5 March 2032: Will Lakehaven reach 10 wins?", "5", "10"),
        ("Will Lakehaven reach 10 wins, 5 March?", "5", "10"),
        ("Will Lakehaven reach 10 wins, 5 March 2032?", "5", "10"),
    ],
)
def test_day_first_date_number_is_rejected_and_threshold_is_kept(
    title, date_number, real_threshold
):
    frame, drop = _check(title, date_number)
    assert frame is None
    assert drop in {DROP_VALUE_IS_DATE, DROP_VALUE_NOT_IN_TITLE}
    assert not value_appears_in_title(date_number, _title_without_dates(title))

    good, good_drop = _check(title, real_threshold, unit="wins")
    assert good_drop is None
    assert good["value"] == real_threshold


@pytest.mark.parametrize(
    "title, rejected_tokens, real_threshold",
    [
        ("Will Lakehaven reach 10 wins during 1-30 March 2032?", ("1", "30", "2032"), "10"),
        ("Will Lakehaven reach 10 wins during 2–31 March 2032?", ("2", "31", "2032"), "10"),
        ("Will Lakehaven reach 10 wins March 1-30, 2032?", ("1", "30", "2032"), "10"),
        ("Will Lakehaven reach 10 wins March 2–31, 2032?", ("2", "31", "2032"), "10"),
        ("Will Lakehaven reach 10 wins March 1 - 30, 2032?", ("1", "30", "2032"), "10"),
        ("Will Lakehaven reach 10 wins March 1-30?", ("1", "30"), "10"),
        ("Will Lakehaven reach 10 wins from 2 to 31 March 2032?", ("2", "31", "2032"), "10"),
        ("Will Lakehaven reach 10 wins 1st-30th of March 2032?", ("1", "30", "2032"), "10"),
    ],
)
def test_compact_and_word_day_ranges_reject_endpoints_and_keep_threshold(
    title, rejected_tokens, real_threshold
):
    for token in rejected_tokens:
        frame, drop = _check(title, token)
        assert frame is None
        assert drop in {DROP_VALUE_IS_DATE, DROP_VALUE_NOT_IN_TITLE}, (title, token, drop)

    good, good_drop = _check(title, real_threshold, unit="wins")
    assert good_drop is None
    assert good["value"] == real_threshold


@pytest.mark.parametrize(
    "title, rejected_tokens, real_threshold",
    [
        ("Will Lakehaven record 10+ wins in the 2026-27 season?", ("2026", "27"), "10"),
        ("Will Lakehaven record 10+ wins in the 2026–27 season?", ("2026", "27"), "10"),
        ("Will Lakehaven record 10+ wins in the 2026—27 season?", ("2026", "27"), "10"),
        ("Will Lakehaven record 10+ wins in the 2026/27 season?", ("2026", "27"), "10"),
        ("Will Lakehaven record 10+ wins in the 2026 - 27 season?", ("2026", "27"), "10"),
        ("Will Lakehaven record 10+ wins in 2032–’33?", ("2032", "33"), "10"),
        ("Will Lakehaven record 10+ wins by 12/2032?", ("12", "2032"), "10"),
        ("Will Lakehaven record 10+ wins by 2032/03/05?", ("2032", "03", "05"), "10"),
        ("Will Lakehaven record 10+ wins by 03-05-2032?", ("03", "05", "2032"), "10"),
    ],
)
def test_season_and_numeric_date_tokens_are_rejected_and_threshold_is_kept(
    title, rejected_tokens, real_threshold
):
    for token in rejected_tokens:
        frame, drop = _check(title, token)
        assert frame is None
        assert drop in {DROP_VALUE_IS_DATE, DROP_VALUE_NOT_IN_TITLE}, (title, token, drop)

    good, good_drop = _check(title, real_threshold, unit="wins")
    assert good_drop is None
    assert good["value"] == real_threshold


def test_legitimate_non_date_numbers_are_preserved():
    # Count before a month name is NOT stripped.
    frame, drop = _check("Will Lakehaven win 10 March 2032 games?", "10")
    assert drop is None and frame["value"] == "10"

    # Normalized-month test wording keeps "10".
    frame, drop = _check("wins 10 March 2032", "10")
    assert drop is None and frame["value"] == "10"

    # Threshold after an em-dash year is NOT mistaken for a season.
    title = "Will Lakehaven finish in 2032 — 15+ points?"
    frame, drop = _check(title, "15")
    assert drop is None and frame["value"] == "15"
    year_frame, year_drop = _check(title, "2032")
    assert (year_frame, year_drop) == (None, DROP_VALUE_IS_DATE)
    assert machinery._standalone_year(
        "in 2032 — 15+ points?",
        {"window_date": "2032", "value": "15", "unit": "points", "comparator": "gte"},
    )

    # Even when the post-dash number equals (year + 1) % 100, a unit/plus preserves it.
    for qty_title in (
        "Will Lakehaven finish in 2032 — 33+ points?",
        "Will Lakehaven finish in 2032 - 33 wins?",
        "Will Lakehaven reach 33 points in 2032 - 33?",
    ):
        q_frame, q_drop = _check(qty_title, "33")
        assert q_drop is None and q_frame["value"] == "33"

    # Currency-prefixed year amount stays valid.
    amt_frame, amt_drop = _check("Will Lakehaven reach $2032 in revenue?", "2032", unit="$")
    assert amt_drop is None and amt_frame["value"] == "2032"

    # value_appears_in_title still preserves existing grounding expectations.
    assert value_appears_in_title("9", "Highest temperature in Lakehaven on Aug 9, 2032?") is True
    assert value_appears_in_title("27", "Will Lakehaven win in 2026-27?") is False
    assert value_appears_in_title("27", "Will Lakehaven win in 2026–27?") is False
    assert value_appears_in_title("2026", "Will Lakehaven win in 2026-27?") is True
    assert value_appears_in_title("16", "Between August 10, 2032 - August 16, 2032?") is True


def test_same_number_coexistence_and_rung_signature_composability():
    title = "Lakehaven 5 wins by 5 March 2032"
    assert _title_without_dates(title) == "Lakehaven 5 wins by  "

    # Real threshold 5 survives because the first 5 remains after stripping "5 March 2032".
    frame, drop = _check(title, "5", unit="wins", window_date="2032-03-05")
    assert drop is None and frame["value"] == "5"

    # _rung_signatures must bind ONLY the threshold 5 and never the date 5.
    sigs = set(machinery._rung_signatures({"source": "kalshi", "name": title}, 5))
    assert sigs == {("kalshi", "Lakehaven ", " wins by 5 March 2032")}


def test_build_cu_comparisons_rejects_date_day_threshold_and_accepts_real_ladder():
    team_names = ("Lakehaven", "Juniper Bay", "Eastmere", "Port Marlow", "Aster Vale")
    entities = {
        i: dict(
            id=i,
            canonical_name=name,
            kind="team",
            source_team_id=i + 100,
            sport_key="fiction",
            slug=None,
            external_ref=None,
        )
        for i, name in enumerate(team_names, 1)
    }
    as_of = datetime(2032, 2, 15, 12, tzinfo=UTC)
    res_dt = datetime(2032, 3, 5, 15, tzinfo=UTC)

    def _build_markets(values):
        out = []
        for i, probs in enumerate(
            (
                (0.68, 0.44, 0.23),
                (0.77, 0.41, 0.15),
                (0.56, 0.48, 0.22),
                (0.64, 0.39, 0.27),
                (0.59, 0.43, 0.18),
            ),
            1,
        ):
            for j, (level, p) in enumerate(zip(values, probs)):
                mid = i * 10 + j
                title = f"Will {team_names[i - 1]} record {level}+ wins by 5 March 2032?"
                out.append(
                    dict(
                        id=mid,
                        name=title,
                        group_id="fiction-wins",
                        source="kalshi",
                        market_type="claim",
                        status="open",
                        category="sports",
                        resolution_date=res_dt,
                        mutually_exclusive=False,
                        external_id=f"arb-{mid}",
                        market_metadata={
                            DISCOVER_LLM_METADATA_KEY: dict(
                                schema_version=2,
                                frame=dict(
                                    measure="wins",
                                    comparator="gte",
                                    value=level,
                                    unit="wins",
                                    horizon_kind="daily",
                                    window_date="2032-03-05",
                                ),
                            ),
                            ENTITY_LINKS_METADATA_KEY: dict(title=[i], options=[], batch="example"),
                        },
                        outcomes=[
                            dict(
                                id=mid * 100 + i,
                                external_id=f"x-{mid}-{i}",
                                market_id=mid,
                                name=team_names[i - 1],
                                current_probability=p,
                                current_yes_bid=p - 0.02,
                                current_yes_ask=p + 0.02,
                                last_updated=as_of - timedelta(minutes=5),
                            )
                        ],
                    )
                )
        return out

    # Real ladder ("10", "12", "14") builds cleanly.
    real_markets = _build_markets(("10", "12", "14"))
    real_report = machinery.build_cu_comparisons(
        real_markets, entities, {}, as_of=as_of, reserved_market_ids=set()
    )
    assert len(real_report.cards) == 1
    assert real_report.cards[0]["title"] == "Wins · 2032-03-05"

    # A bogus market whose frame value was copied from the date day ("5") must be rejected.
    bogus_markets = _build_markets(("10", "12", "14"))
    for m in bogus_markets:
        m["name"] = m["name"].replace("10+ wins", "20+ wins")
        if m["market_metadata"][DISCOVER_LLM_METADATA_KEY]["frame"]["value"] == "10":
            m["market_metadata"][DISCOVER_LLM_METADATA_KEY]["frame"]["value"] = "5"
    bogus_report = machinery.build_cu_comparisons(
        bogus_markets, entities, {}, as_of=as_of, reserved_market_ids=set()
    )
    assert bogus_report.cards == []


@pytest.mark.parametrize(
    "season_token, bogus_value, expected_drops, expected_window, expected_horizon",
    [
        ("2032/33", "33", {DROP_VALUE_IS_DATE}, "2032-33", "annual"),
        ("2032/2033", "2033", {DROP_VALUE_IS_DATE}, "2032-33", "annual"),
        ("2032—33", "33", {DROP_VALUE_IS_DATE, DROP_VALUE_NOT_IN_TITLE}, "2032-33", "annual"),
        ("2032 / 33", "33", {DROP_VALUE_IS_DATE}, None, None),
        ("2032 - 33", "33", {DROP_VALUE_IS_DATE}, None, None),
        ("2032 / 2033", "2033", {DROP_VALUE_IS_DATE}, None, None),
        ("2032 - 2033", "2033", {DROP_VALUE_IS_DATE}, None, None),
    ],
)
async def test_slash_season_before_unit_rejects_suffix_across_writers_and_reader(
    monkeypatch, season_token, bogus_value, expected_drops, expected_window, expected_horizon
):
    """#16795 Checker #8111890313: '2032/33 points total reach 75?' never accepts 33/2033."""
    import json
    from contextlib import asynccontextmanager
    from unittest.mock import AsyncMock

    from app.tasks import enrich_markets
    from app.tasks.enrich_markets import enrich_cu_v2_profiles
    from scripts import run_cu_repeatability_13899 as repeatability
    from scripts.cu_coverage import worker as coverage_worker
    from tests.test_cu_frame_grounding import (
        _install_writer_fakes,
        _llm_payload,
        _written_profile,
    )

    monkeypatch.setattr(enrich_markets, "datetime", fixed_clock_dt := type(
        "_Fixed",
        (datetime,),
        {"now": classmethod(lambda cls, tz=None: NOW.astimezone(tz) if tz else NOW.replace(tzinfo=None))},
    ))
    monkeypatch.setattr(coverage_worker, "fixture_leagues", lambda _row: {
        "linked_league": None, "home_team_league": None, "away_team_league": None
    })

    class _FakeBegin:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_exc):
            return False

    class _FakeCovDb:
        async def execute(self, *_a, **_kw):
            return None

        def begin(self):
            return _FakeBegin()

    @asynccontextmanager
    async def _fake_cov_session(engine=None):
        yield _FakeCovDb()

    monkeypatch.setattr(coverage_worker, "get_task_session", _fake_cov_session)
    monkeypatch.setattr(coverage_worker.writer, "_resolve_entity_refs", AsyncMock(return_value={}))

    res_dt = datetime(2033, 5, 31, 15, tzinfo=UTC)
    as_of = datetime(2033, 2, 15, 12, tzinfo=UTC)
    team_names = ("Lakehaven", "Juniper Bay", "Eastmere", "Port Marlow", "Aster Vale")
    title = f"Will Lakehaven's {season_token} points total reach 75?"

    for candidate, expect_drops in ((bogus_value, expected_drops), ("75", None)):
        raw_frame = {
            "measure": "points",
            "comparator": "gte",
            "value": candidate,
            "unit": "points",
            "horizon_kind": None,
            "window_date": None,
        }
        payload = _llm_payload(frame=raw_frame)

        sched_session = _install_writer_fakes(
            monkeypatch, payload=payload, market_name=title, resolution_date=res_dt
        )
        await enrich_cu_v2_profiles(limit=1)
        sched_profile = _written_profile(sched_session)

        cov_profile = await coverage_worker.build_profile(
            engine=object(),
            row={
                "name": title,
                "resolution_date": res_dt,
                "status": "open",
                "outcomes": [{"name": "Yes"}, {"name": "No"}],
            },
            content=json.dumps(payload),
            probabilities=[0.5, 0.5],
            model="test-model",
            source={"option_names": ["Yes", "No"]},
            event_facts={},
        )

        rep_profile = repeatability.apply_writer_postprocess(
            {
                "title": title,
                "status": "open",
                "resolution_date": res_dt.isoformat(),
                "outcomes": [{"name": "Yes", "prob": 0.5}, {"name": "No", "prob": 0.5}],
            },
            payload,
            model_name="test-model",
        )

        for label, profile in (
            ("scheduled", sched_profile),
            ("coverage", cov_profile),
            ("repeatability", rep_profile),
        ):
            if expect_drops is not None:
                assert profile["frame"] is None, label
                assert profile["frame_drop_reason"] in expect_drops, label
                # Reread of the same raw frame must also reject the false value.
                reread_frame, reread_drop = sanitize_cu_frame(raw_frame, title=title)
                assert reread_frame is None, label
                assert reread_drop in expect_drops, label
            else:
                assert profile["frame_drop_reason"] is None, label
                assert profile["frame"]["value"] == "75", label
                assert profile["frame"]["window_date"] == expected_window, label
                assert profile["frame"]["horizon_kind"] == expected_horizon, label

    # End-to-end build_cu_comparisons check in both input orders.
    entities = {
        i: dict(
            id=i,
            canonical_name=name,
            kind="team",
            source_team_id=i + 100,
            sport_key="fiction",
            slug=None,
            external_ref=None,
        )
        for i, name in enumerate(team_names, 1)
    }

    def _make_markets(val: str):
        out = []
        for i, name in enumerate(team_names, 1):
            m_title = f"Will {name}'s {season_token} points total reach 75?"
            p = 0.25 + i * 0.1
            out.append(
                dict(
                    id=900 + i,
                    name=m_title,
                    group_id="fiction-points",
                    source="kalshi",
                    market_type="claim",
                    status="open",
                    category="sports",
                    resolution_date=res_dt,
                    mutually_exclusive=False,
                    external_id=f"arb-{900 + i}",
                    market_metadata={
                        DISCOVER_LLM_METADATA_KEY: dict(
                            schema_version=2,
                            frame=dict(
                                measure="points",
                                comparator="gte",
                                value=val,
                                unit="points",
                                horizon_kind="annual",
                                window_date="2032-33",
                            ),
                        ),
                        ENTITY_LINKS_METADATA_KEY: dict(title=[i], options=[], batch="example"),
                    },
                    outcomes=[
                        dict(
                            id=9000 + i,
                            external_id=f"x-{900 + i}",
                            market_id=900 + i,
                            name=name,
                            current_probability=p,
                            current_yes_bid=p - 0.02,
                            current_yes_ask=p + 0.02,
                            last_updated=as_of - timedelta(minutes=5),
                        )
                    ],
                )
            )
        return out

    bogus_mkts = _make_markets(bogus_value)
    real_mkts = _make_markets("75")
    for ordered in (bogus_mkts, list(reversed(bogus_mkts))):
        assert machinery.build_cu_comparisons(
            ordered, entities, {}, as_of=as_of, reserved_market_ids=set()
        ).cards == []
    for ordered in (real_mkts, list(reversed(real_mkts))):
        cards = machinery.build_cu_comparisons(
            ordered, entities, {}, as_of=as_of, reserved_market_ids=set()
        ).cards
        if expected_window is None:
            assert cards == []
        else:
            assert len(cards) == 1
            assert cards[0]["columns"][0] == "≥ 75 points"


@pytest.mark.parametrize(
    "title, rejected_tokens, real_threshold",
    [
        (
            "Will Lakehaven reach 75 points between 5 March and 25 March 2033?",
            ("5", "25", "2033"),
            "75",
        ),
        (
            "Will Lakehaven reach 75 points between 5 March 2033 and 25 March 2033?",
            ("5", "25", "2033"),
            "75",
        ),
        (
            "Will Lakehaven reach 75 points between 5 March and 25 March?",
            ("5", "25"),
            "75",
        ),
        (
            "Will Lakehaven reach 75 points 5 March - 25 March 2033?",
            ("5", "25", "2033"),
            "75",
        ),
        (
            "Will Lakehaven reach 75 points during March 1 - 25 in league play?",
            ("1", "25"),
            "75",
        ),
        (
            "Will Lakehaven reach 75 points during March 1-25 in league play?",
            ("1", "25"),
            "75",
        ),
        (
            "Will Lakehaven reach 75 points between March 1 and 25 in league play?",
            ("1", "25"),
            "75",
        ),
        (
            "Will Lakehaven reach 75 points March 1 through 25 in league play?",
            ("1", "25"),
            "75",
        ),
        (
            "Will Lakehaven reach 75 points on 5 March and 25 March 2033?",
            ("5", "25", "2033"),
            "75",
        ),
        (
            "Will Lakehaven reach 75 points on 5 March or 25 March 2033?",
            ("5", "25", "2033"),
            "75",
        ),
        (
            "Will Lakehaven reach 75 points on 5 March, 15 March, and 25 March 2033?",
            ("5", "15", "25", "2033"),
            "75",
        ),
        (
            "Will Lakehaven reach 75 points on either 5 March or 25 March 2033?",
            ("5", "25", "2033"),
            "75",
        ),
        (
            "Will Lakehaven reach 75 points on both 5 March and 25 March 2033?",
            ("5", "25", "2033"),
            "75",
        ),
    ],
)
def test_paired_and_mid_sentence_day_ranges_reject_endpoints_and_keep_threshold(
    title, rejected_tokens, real_threshold
):
    for token in rejected_tokens:
        frame, drop = _check(title, token, unit="points")
        assert frame is None, (title, token, frame)
        assert drop in {DROP_VALUE_IS_DATE, DROP_VALUE_NOT_IN_TITLE}, (title, token, drop)
        assert not value_appears_in_title(token, _title_without_dates(title))

    good, good_drop = _check(title, real_threshold, unit="points")
    assert good_drop is None, (title, good_drop)
    assert good["value"] == real_threshold


@pytest.mark.parametrize(
    "title, kept_values, unit",
    [
        ("Will Lakehaven win 10 March 2032 games?", ("10",), None),
        ("Will Lakehaven win 5 March and 25 April games?", ("5", "25"), None),
        ("Will Lakehaven win 5 March games and 25 April games?", ("5", "25"), None),
        ("Will Lakehaven score on March 1 - 25 points?", ("25",), "points"),
        ("Will Lakehaven score on March 1 - 25+ points?", ("25",), "points"),
        ("Will Lakehaven record March 1 - 25 wins?", ("25",), "wins"),
        ("Will Lakehaven reach 75 points on 5 March and 25 April games?", ("25",), None),
        ("Will Lakehaven reach 75 points on 5 March and win 25 April games?", ("25",), None),
        ("Will Lakehaven reach 75 points on either 5 March or 25 April games?", ("25",), None),
        ("Will Lakehaven reach 75 points on both 5 March and 25 April games?", ("25",), None),
    ],
)
def test_counts_next_to_month_and_quantities_after_date_dash_are_preserved(
    title, kept_values, unit
):
    for value in kept_values:
        frame, drop = _check(title, value, unit=unit)
        assert drop is None, (title, value, drop)
        assert frame["value"] == value


@pytest.mark.parametrize(
    "title_template, bogus_values",
    [
        ("Will {name} reach 75 points between 5 March and 25 March 2033?", ("5", "25")),
        ("Will {name} reach 75 points during March 1 - 25 in league play?", ("1", "25")),
        ("Will {name} reach 75 points on 5 March and 25 March 2033?", ("5", "25")),
        ("Will {name} reach 75 points on either 5 March or 25 March 2033?", ("5", "25")),
        ("Will {name} reach 75 points on both 5 March and 25 March 2033?", ("5", "25")),
    ],
)
async def test_between_and_during_date_ranges_reject_days_across_writers_and_reader(
    monkeypatch, title_template, bogus_values
):
    """#16795 Coordinator CHANGES at 5f793c2063: reject calendar days across both
    writers, repeatability, reread, and comparison reader while keeping 75 points."""
    import json
    from contextlib import asynccontextmanager
    from unittest.mock import AsyncMock

    from app.tasks import enrich_markets
    from app.tasks.enrich_markets import enrich_cu_v2_profiles
    from scripts import run_cu_repeatability_13899 as repeatability
    from scripts.cu_coverage import worker as coverage_worker
    from tests.test_cu_frame_grounding import (
        _install_writer_fakes,
        _llm_payload,
        _written_profile,
    )

    monkeypatch.setattr(
        enrich_markets,
        "datetime",
        type(
            "_Fixed",
            (datetime,),
            {
                "now": classmethod(
                    lambda cls, tz=None: NOW.astimezone(tz)
                    if tz
                    else NOW.replace(tzinfo=None)
                )
            },
        ),
    )
    monkeypatch.setattr(
        coverage_worker,
        "fixture_leagues",
        lambda _row: {
            "linked_league": None,
            "home_team_league": None,
            "away_team_league": None,
        },
    )

    class _FakeBegin:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_exc):
            return False

    class _FakeCovDb:
        async def execute(self, *_a, **_kw):
            return None

        def begin(self):
            return _FakeBegin()

    @asynccontextmanager
    async def _fake_cov_session(engine=None):
        yield _FakeCovDb()

    monkeypatch.setattr(coverage_worker, "get_task_session", _fake_cov_session)
    monkeypatch.setattr(
        coverage_worker.writer, "_resolve_entity_refs", AsyncMock(return_value={})
    )

    res_dt = datetime(2033, 3, 25, 15, tzinfo=UTC)
    as_of = datetime(2033, 2, 15, 12, tzinfo=UTC)
    team_names = ("Lakehaven", "Juniper Bay", "Eastmere", "Port Marlow", "Aster Vale")
    title = title_template.format(name="Lakehaven")

    for candidate, should_drop in (
        *((v, True) for v in bogus_values),
        ("75", False),
    ):
        raw_frame = {
            "measure": "points",
            "comparator": "gte",
            "value": candidate,
            "unit": "points",
            "horizon_kind": None,
            "window_date": None,
        }
        payload = _llm_payload(frame=raw_frame)

        sched_session = _install_writer_fakes(
            monkeypatch, payload=payload, market_name=title, resolution_date=res_dt
        )
        await enrich_cu_v2_profiles(limit=1)
        sched_profile = _written_profile(sched_session)

        cov_profile = await coverage_worker.build_profile(
            engine=object(),
            row={
                "name": title,
                "resolution_date": res_dt,
                "status": "open",
                "outcomes": [{"name": "Yes"}, {"name": "No"}],
            },
            content=json.dumps(payload),
            probabilities=[0.5, 0.5],
            model="test-model",
            source={"option_names": ["Yes", "No"]},
            event_facts={},
        )

        rep_profile = repeatability.apply_writer_postprocess(
            {
                "title": title,
                "status": "open",
                "resolution_date": res_dt.isoformat(),
                "outcomes": [{"name": "Yes", "prob": 0.5}, {"name": "No", "prob": 0.5}],
            },
            payload,
            model_name="test-model",
        )

        for label, profile in (
            ("scheduled", sched_profile),
            ("coverage", cov_profile),
            ("repeatability", rep_profile),
        ):
            if should_drop:
                assert profile["frame"] is None, (title, candidate, label)
                assert profile["frame_drop_reason"] == DROP_VALUE_IS_DATE, (
                    title,
                    candidate,
                    label,
                    profile["frame_drop_reason"],
                )
                reread_frame, reread_drop = sanitize_cu_frame(raw_frame, title=title)
                assert reread_frame is None, (title, candidate, label)
                assert reread_drop == DROP_VALUE_IS_DATE, (title, candidate, label)
            else:
                assert profile["frame_drop_reason"] is None, (title, label)
                assert profile["frame"]["value"] == "75", (title, label)
                assert profile["frame"]["unit"] == "points", (title, label)
                reread_frame, reread_drop = sanitize_cu_frame(raw_frame, title=title)
                assert reread_drop is None, (title, label)
                assert reread_frame["value"] == "75", (title, label)

    # End-to-end comparison reader check: bogus day thresholds never build a card.
    entities = {
        i: dict(
            id=i,
            canonical_name=name,
            kind="team",
            source_team_id=i + 100,
            sport_key="fiction",
            slug=None,
            external_ref=None,
        )
        for i, name in enumerate(team_names, 1)
    }

    def _make_markets(val: str):
        out = []
        for i, name in enumerate(team_names, 1):
            m_title = title_template.format(name=name)
            p = 0.25 + i * 0.1
            out.append(
                dict(
                    id=1200 + i,
                    name=m_title,
                    group_id="fiction-points-range",
                    source="kalshi",
                    market_type="claim",
                    status="open",
                    category="sports",
                    resolution_date=res_dt,
                    mutually_exclusive=False,
                    external_id=f"arb-{1200 + i}",
                    market_metadata={
                        DISCOVER_LLM_METADATA_KEY: dict(
                            schema_version=2,
                            frame=dict(
                                measure="points",
                                comparator="gte",
                                value=val,
                                unit="points",
                                horizon_kind="daily",
                                window_date="2033-03-25",
                            ),
                        ),
                        ENTITY_LINKS_METADATA_KEY: dict(
                            title=[i], options=[], batch="example"
                        ),
                    },
                    outcomes=[
                        dict(
                            id=12000 + i,
                            external_id=f"x-{1200 + i}",
                            market_id=1200 + i,
                            name=name,
                            current_probability=p,
                            current_yes_bid=p - 0.02,
                            current_yes_ask=p + 0.02,
                            last_updated=as_of - timedelta(minutes=5),
                        )
                    ],
                )
            )
        return out

    for bogus_val in bogus_values:
        bogus_mkts = _make_markets(bogus_val)
        for ordered in (bogus_mkts, list(reversed(bogus_mkts))):
            assert (
                machinery.build_cu_comparisons(
                    ordered, entities, {}, as_of=as_of, reserved_market_ids=set()
                ).cards
                == []
            )
