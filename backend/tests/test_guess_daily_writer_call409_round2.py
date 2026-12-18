"""Unit and regression tests for Call 409 / Call 412 writer supplied-fact grounding rules."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.utils.guess_daily_writer import validate_written_card


def _now() -> datetime:
    return datetime(2025, 6, 15, 14, 0, tzinfo=timezone.utc)


def _detail(
    mid: int,
    name: str,
    *,
    rules: str = "",
    description: str = "",
    outcomes: list[tuple[str, float]] | None = None,
    category: str = "Sports",
    resolution_date: str | None = None,
    subtitle: str = "",
) -> dict:
    now = _now()
    stamp = (now - timedelta(hours=1)).isoformat()
    res_iso = resolution_date or (now + timedelta(days=90)).isoformat()
    outs = outcomes or [("Yes", 0.54), ("No", 0.46)]
    out = {
        "id": mid,
        "status": "open",
        "representation": "verified_title",
        "name": name,
        "rules": rules,
        "description": description,
        "category": category,
        "llm_sport_category": category,
        "end_date": res_iso,
        "resolution_date": res_iso,
        "outcomes": [
            {
                "id": mid * 10 + idx + 1,
                "name": o_name,
                "probability": o_prob,
                "rendered_percent": round(o_prob * 100),
                "last_updated": stamp,
            }
            for idx, (o_name, o_prob) in enumerate(outs)
        ],
    }
    if subtitle:
        out["subtitle"] = subtitle
    return out


def _four_card(mid: int, *, prompt: str, short: str, context: str, outcome_name: str = "Yes") -> dict:
    return {
        "kind": "four",
        "topic": "Odd stuff",
        "emoji": "🎯",
        "extras": ["📌", "🧭"],
        "prompt": prompt,
        "short": short,
        "context": context,
        "source": {"market_id": mid, "outcome_name": outcome_name},
    }


def test_v2_13_tightening_blocks_ungrounded_leaks_and_pronoun_result_claims():
    now = _now()
    mid = 970101
    details = {
        mid: _detail(
            mid,
            "Does Alden Rail complete its bridge inspection outright in 2026?",
            rules=(
                "Resolves Yes if Alden Rail completes the sole Harbor Bridge championship "
                "inspection in 2026 after a return from injury pause with fresh legs. "
                "If ties occur, Automated Inspection steps do not apply."
            ),
        )
    }
    day_seed = (now.date() + timedelta(days=1)).isoformat()

    for bad_ctx in (
        # Arbitrary cap-sequence acronym must not be inferred from "Automated Inspection".
        "Alden Rail runs AI checks before opening.",
        # Negation word "not" in rules must not waive ungrounded "without".
        "Alden Rail finished without warning before dusk.",
        # Lowercase / pronoun subjects with past result claims must stay blocked.
        "They won the trophy last fall.",
        "They beat the rival crew earlier.",
        # Invented "for weeks" / "for a week" duration must stay blocked when rules only say "weekly".
        "Alden Rail paused inspections for weeks before reopening.",
        "Alden Rail paused inspections for a week before reopening.",
        # Invented "record of ..." claims must stay blocked when rules do not mention a record.
        "Alden Rail keeps a record of inspections at Harbor Bridge.",
        "Alden Rail holds a record of wins in Harbor Bridge.",
        "Alden Rail cited a record of delays in 2026.",
        # Invented "return half" when facts only mention bare "return" (e.g. return from injury) must stay blocked.
        "Alden Rail runs the Harbor Bridge inspection after the return half.",
        # Affirmative "shared" or ungrounded "title"/"two titles" must stay blocked even when rules say "ties"/"championship".
        "Two crews shared that award this cycle.",
        "Alden Rail counts two titles this cycle.",
        # Ungrounded external entity / claim / ranking words must stay blocked.
        "Alden Rail named a new CEO last fall.",
        "Alden Rail finished its World Series run early.",
        "Alden Rail counts only two bridges on this route.",
        "Alden Rail has not won this grant before.",
    ):
        reasons: list[str] = []
        ok = validate_written_card(
            _four_card(
                mid,
                prompt="Alden Rail finishes its Harbor Bridge inspection in 2026",
                short="Alden Rail finishes inspection in 2026",
                context=bad_ctx,
            ),
            expected_step="medium",
            market_details=details,
            reference_time=now,
            day_seed=day_seed,
            played_fps=set(),
            reasons_out=reasons,
        )
        assert not ok, bad_ctx
        assert reasons == ["context_ungrounded_fact"], (bad_ctx, reasons)


def test_v2_13_supplied_fact_folding_contractions_hypotheticals_and_frequency():
    now = _now()
    day_seed = (now.date() + timedelta(days=1)).isoformat()
    mid_base = 970200
    details = {
        mid_base + 1: _detail(
            mid_base + 1,
            "Does Jose Navarro win the 2025 Harbor Classic championship?",
            rules=(
                "Covers the 2025 season in the United States. Counts official wins; "
                "a draw or tie breaks to the lower seed."
            ),
            resolution_date="2025-06-30T00:00:00+00:00",
        ),
        mid_base + 2: _detail(
            mid_base + 2,
            "Does Northbay reach the top 3 in the two-leg tie?",
            rules="Resolves Yes if Northbay places 1 to 3 over the return leg; a tie goes to a playoff.",
            resolution_date="2025-12-31T00:00:00+00:00",
        ),
    }

    # US abbr + won't + modal could beat + trophies + They're
    reasons: list[str] = []
    assert validate_written_card(
        _four_card(
            mid_base + 1,
            prompt="Jose Navarro wins the Harbor Classic in 2025",
            short="Jose Navarro wins Harbor Classic",
            context=(
                "The 2025 race in the US grants official wins for trophies; "
                "They’re clear a draw won't count and a rival could beat the pace."
            ),
        ),
        expected_step="medium",
        market_details=details,
        reference_time=now,
        day_seed=day_seed,
        played_fps=set(),
        reasons_out=reasons,
    ), reasons

    # Boundary ordinal ("4th would miss") passes on top 3; clause-wide unrelated "would leave" / "on the outside" stays blocked.
    for bad_ord_ctx in (
        "Northbay placed 4th last fall, and rain would leave the track wet.",
        "Northbay took 4th while reserves waited on the outside.",
    ):
        bad_ord_reasons: list[str] = []
        assert not validate_written_card(
            _four_card(
                mid_base + 2,
                prompt="Northbay finishes top 3 in the return half",
                short="Northbay finishes top 3",
                context=bad_ord_ctx,
            ),
            expected_step="medium",
            market_details=details,
            reference_time=now,
            day_seed=day_seed,
            played_fps=set(),
            reasons_out=bad_ord_reasons,
        ), bad_ord_ctx
        assert bad_ord_reasons == ["context_ungrounded_fact"], (bad_ord_ctx, bad_ord_reasons)

    # Structural return half + boundary ordinal hypothetical (4th vs top 3) + tie-loss negative hypothetical + "second tie"
    reasons2: list[str] = []
    assert validate_written_card(
        _four_card(
            mid_base + 2,
            prompt="Northbay finishes top 3 in the return half",
            short="Northbay finishes top 3",
            context=(
                "The return half settles top 3; finishing 4th would miss and a shared finish would miss "
                "before a second tie check."
            ),
        ),
        expected_step="medium",
        market_details=details,
        reference_time=now,
        day_seed=day_seed,
        played_fps=set(),
        reasons_out=reasons2,
    ), reasons2
