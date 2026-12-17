"""Unit and regression tests for Call 409 / Call 412 writer supplied-fact and option-coverage rules."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.utils.guess_daily_writer import (
    _context_names_partial_options,
    _text_grounds_target,
    is_disallowed_daily_subject,
    validate_written_card,
)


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


def _versus_card(
    mid_a: int,
    mid_b: int,
    *,
    label_a: str,
    label_b: str,
    context: str,
    prompt: str = "Which is more likely?",
    short: str = "Harbor vs Summit",
    outcome_a: str = "Yes",
    outcome_b: str = "Yes",
) -> dict:
    return {
        "kind": "versus",
        "topic": "Odd stuff",
        "emoji": "⚖️",
        "prompt": prompt,
        "short": short,
        "context": context,
        "options": [
            {"market_id": mid_a, "outcome_name": outcome_a, "label": label_a, "short": label_a, "emoji": "🔹"},
            {"market_id": mid_b, "outcome_name": outcome_b, "label": label_b, "short": label_b, "emoji": "🔸"},
        ],
    }


def test_v2_1_politics_category_keeps_849a_block_on_ungraded_markets():
    assert is_disallowed_daily_subject(
        "Federal Reserve cuts its target rate by 25 bps before July",
        category="Politics",
    )
    assert is_disallowed_daily_subject(
        "Who wins the 2028 presidential election?",
        category="Politics",
    )
    assert is_disallowed_daily_subject(
        "Top squad advances at Masters",
        category="esports",
    )


def test_v2_2_equivalent_outcome_aliases_and_accents_ground_target():
    assert _text_grounds_target(
        "Maren Solis finishes at Jose Plaza before winter",
        outcome_name="José Plaza",
        market_name="Which venue hosts the concert?",
    )
    assert _text_grounds_target(
        "US exports reach a fresh high",
        outcome_name="United States",
        market_name="Country leading volume",
    )
    assert _text_grounds_target(
        "Saint Jude Pavilion opens on time",
        outcome_name="St. Jude Pavilion",
        market_name="Primary venue",
    )
    assert _text_grounds_target(
        "Box office crosses $500 million worldwide",
        outcome_name="Over $500M",
        market_name="Opening weekend gross",
    )
    assert _text_grounds_target(
        "The opening film tops charts",
        outcome_name="Yes",
        market_name="Main award outcome",
        extra_market_text="Opening film box office performance",
    )
    assert not _text_grounds_target(
        "Unrelated summit clears a bill",
        outcome_name="United Kingdom",
        market_name="European tariff vote",
    )


def test_v2_13_tightening_keeps_ungrounded_entities_and_result_claims_blocked():
    now = _now()
    mid = 970101
    details = {
        mid: _detail(
            mid,
            "Does Alden Rail complete its bridge inspection outright in 2026?",
            rules="Resolves Yes if Alden Rail completes the sole Harbor Bridge inspection in 2026.",
        )
    }
    day_seed = (now.date() + timedelta(days=1)).isoformat()

    for bad_ctx in (
        "Alden Rail runs automated AI checks before opening.",
        "Alden Rail named a new CEO last fall.",
        "Alden Rail finished its World Series run early.",
        "Alden Rail counts only two bridges on this route.",
        "Alden Rail passed without ever closing a lane.",
        "Alden Rail has not won this grant before.",
        "Alden Rail beat the Northbay crew last fall.",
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


def test_v2_13_generalizes_accents_spans_units_acronyms_and_modal_verbs():
    now = _now()
    day_seed = (now.date() + timedelta(days=1)).isoformat()
    mid_base = 970200
    details = {
        mid_base + 1: _detail(
            mid_base + 1,
            "Does José Navarro win the 2024-25 Harbor Classic?",
            rules="Covers the 2024-25 season in Los Angeles. Top prize counts for a $500,000,000 purse. OpenAI Labs sponsor demo included; TDs tracked.",
            resolution_date="2025-06-30T00:00:00+00:00",
        ),
        mid_base + 2: _detail(
            mid_base + 2,
            "Does Kestrel Peak exceed 100 bps over 14 days at 60 minutes per session?",
            rules="Settled by the Federal Reserve majority threshold (>50%) across a 14-day window with 60-minute sessions and 100 bps threshold; current level was 75 bps on May 1, 2025; second half of the year counts.",
            resolution_date="2025-12-31T00:00:00+00:00",
        ),
        mid_base + 3: _detail(
            mid_base + 3,
            "Does Cinder Board keep the Harbor chair vacant?",
            rules="Resolves Yes if the Harbor chair remains vacant; an interim role does not fill it.",
            resolution_date="2025-12-31T00:00:00+00:00",
        ),
        mid_base + 4: _detail(
            mid_base + 4,
            "Does Northbay reach the top 3?",
            rules="Resolves Yes if Northbay places 1 to 3.",
            resolution_date="2025-12-31T00:00:00+00:00",
        ),
    }

    # Accents + season second year + LA abbr + $500M magnitude + CamelCase AI + plural acronym TD + modal result verb
    assert validate_written_card(
        _four_card(
            mid_base + 1,
            prompt="Jose Navarro wins the Harbor Classic in the 2024-25 season",
            short="Jose Navarro wins Harbor Classic",
            context="The 2025 finale in LA carries a $500M purse; AI notes a rival could beat the TD count.",
        ),
        expected_step="medium",
        market_details=details,
        reference_time=now,
        day_seed=day_seed,
        played_fps=set(),
    )

    # Restated units (100 bps <-> 1%, 14 days <-> 2 weeks, 60 min <-> 1 hour) + majority->over half + structural second half + a second half lookahead
    assert validate_written_card(
        _four_card(
            mid_base + 2,
            prompt="Kestrel Peak clears 100 bps over a 14-day span",
            short="Kestrel Peak clears 100 bps",
            context="The Fed reading was 75 bps on May 1, 2025 before a 1 percent cut over 2 weeks with 1 hour sessions; a second half clears over half the threshold.",
        ),
        expected_step="medium",
        market_details=details,
        reference_time=now,
        day_seed=day_seed,
        played_fps=set(),
    )

    # Unsupplied unit word ("decades", "touchdowns", "seat") without a number stays blocked.
    for bad_unit_ctx in (
        "An interim role alone leaves that seat open.",
        "This record stood for decades before this fall.",
    ):
        bad_unit_reasons: list[str] = []
        assert not validate_written_card(
            _four_card(
                mid_base + 3,
                prompt="Cinder Board keeps the Harbor chair open",
                short="Cinder Board keeps chair open",
                context=bad_unit_ctx,
            ),
            expected_step="medium",
            market_details=details,
            reference_time=now,
            day_seed=day_seed,
            played_fps=set(),
            reasons_out=bad_unit_reasons,
        )
        assert bad_unit_reasons == ["context_ungrounded_fact"]

    # Boundary ordinal hypothetical ("4th would miss") passes on a top 3 market.
    assert validate_written_card(
        _four_card(
            mid_base + 4,
            prompt="Northbay finishes top 3",
            short="Northbay finishes top 3",
            context="Finishing 4th would miss the top 3 cutoff.",
        ),
        expected_step="medium",
        market_details=details,
        reference_time=now,
        day_seed=day_seed,
        played_fps=set(),
    )


def test_v2_13_pair_without_gerund():
    now = _now()
    day_seed = (now.date() + timedelta(days=1)).isoformat()
    mid_a, mid_b = 970301, 970302
    details = {
        mid_a: _detail(
            mid_a,
            "Does Tarin Patel win best director at Harbor Awards?",
            rules="Individual director prize in Harbor Awards.",
            description="Individual category at Harbor Awards; two trophies are awarded overall.",
            outcomes=[("Yes", 0.72), ("No", 0.28)],
        ),
        mid_b: _detail(
            mid_b,
            "Does Silver Pine win best picture at Harbor Awards?",
            rules="Best picture prize in Harbor Awards.",
            description="Film category at Harbor Awards; two trophies are awarded overall.",
            outcomes=[("Yes", 0.28), ("No", 0.72)],
        ),
    }

    card = _versus_card(
        mid_a,
        mid_b,
        label_a="Tarin Patel wins best director at Harbor Awards",
        label_b="Silver Pine wins best picture at Harbor Awards",
        context="Tarin Patel can earn an individual prize without putting Silver Pine in best picture.",
        prompt="Which is more likely?",
        short="Patel vs Silver Pine at Harbor Awards",
    )
    reasons: list[str] = []
    assert validate_written_card(
        card,
        expected_step="easy",
        market_details=details,
        reference_time=now,
        day_seed=day_seed,
        played_fps=set(),
        reasons_out=reasons,
    ), reasons


def test_v2_17_partial_options_allows_paraphrased_second_side_and_blocks_lopsided_leak():
    mid_a, mid_b = 970401, 970402
    details = {
        mid_a: _detail(
            mid_a,
            "Does Beacon Studio announce an acquisition agreement?",
            rules="A signed merger agreement announced in public counts.",
            description="Studio acquisition path requires a formal signed merger agreement.",
        ),
        mid_b: _detail(
            mid_b,
            "Does Vega Relay launch commercial commuter flights?",
            rules="Revenue passenger service with paying riders counts; cargo tests are excluded.",
            description="Commercial flight rules require paying commuter riders.",
        ),
    }
    card = _versus_card(
        mid_a,
        mid_b,
        label_a="Beacon Studio announces an acquisition agreement",
        label_b="Vega Relay launches commercial commuter flights",
        context="Temp placeholder",
        prompt="Which milestone arrives first?",
        short="Beacon vs Vega",
    )

    assert not _context_names_partial_options(
        card,
        "Beacon Studio counts signed public terms. The other side needs paying commuter riders.",
        market_details=details,
    )
    assert not _context_names_partial_options(
        card,
        "A signed acquisition agreement requires formal terms. Paying commuter riders settle the cargo test exemption.",
        market_details=details,
    )
    # Regression guard: shared office/domain term in BOTH markets must not waive "The latter ..." check.
    shared_details = {
        mid_a: _detail(
            mid_a,
            "Does Beacon Studio win Harbor Council approval?",
            rules="Reviewed by the Harbor Oversight Panel for acquisition approval.",
        ),
        mid_b: _detail(
            mid_b,
            "Does Vega Relay win commuter route approval?",
            rules="Reviewed by the Harbor Oversight Panel for commuter route approval.",
        ),
    }
    assert _context_names_partial_options(
        card,
        "Beacon Studio awaits acquisition approval. The latter awaits the Oversight Panel.",
        market_details=shared_details,
    )
    assert _context_names_partial_options(
        card,
        "Beacon Studio counts signed terms for both sides.",
        market_details=details,
    )
    assert _context_names_partial_options(
        card,
        "Beacon Studio requires a formal merger agreement. An informal merger note from Beacon fails.",
        market_details=details,
    )
    assert _context_names_partial_options(
        card,
        "Beacon Studio settles on signed public merger terms. The cargo tests skip.",
        market_details=details,
    )
