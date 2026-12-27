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
