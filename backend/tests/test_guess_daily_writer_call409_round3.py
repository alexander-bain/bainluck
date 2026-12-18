"""Regression tests for Call 409 / Call 413 round-3 supplied-fact grounding fixes."""

from __future__ import annotations

from datetime import datetime, timezone
from unittest.mock import patch

from app.utils import guess_daily_writer as gdw


def _make_side_market(mid: int, name: str, rules: str) -> dict:
    return {
        "id": mid,
        "name": name,
        "description": name,
        "rules": rules,
        "end_date": "2024-12-31T23:59:00+00:00",
        "resolution_date": "2024-12-31T23:59:00+00:00",
        "outcomes": [{"name": "Yes"}, {"name": "No"}],
    }


def _make_side_template(mid: int, prompt: str, context: str) -> dict:
    return {
        "kind": "side",
        "topic": "Sports",
        "emoji": "◆",
        "prompt": prompt,
        "short": prompt,
        "context": context,
        "roastHigh": "{n} picked {g}%.",
        "roastLow": "{n} picked {g}%.",
        "source": {"market_id": mid, "outcome_name": "Yes"},
    }


def test_round3_grounding_accepts_supported_facts_with_made_up_cards() -> None:
    ref = datetime(2024, 6, 1, 12, 0, tzinfo=timezone.utc)

    # 1. Alphanumeric craft/model designation (MK1) + negative refusal of invented MK9.
    mk_market = _make_side_market(
        9001,
        "Does Beacon Craft MK1 land on Titan before Horizon?",
        "If Beacon Craft MK1 lands on Titan before Horizon lands there before Dec 31, 2024, resolves Yes.",
    )
    gaps_mk1 = gdw._ungrounded_context_clauses(
        _make_side_template(
            9001,
            "Beacon Craft MK1 lands on Titan before Horizon",
            "Beacon Craft MK1 has to land before Horizon does.",
        ),
        market_details={9001: mk_market},
    )
    assert gaps_mk1 == []

    # 2. Hyphenated compound (LBA-approved), owner->ownership, and over 50% -> over half.
    owner_market = _make_side_market(
        9002,
        "Does Arden Vale become majority owner of a club?",
        "Arden Vale qualifies as majority owner if a completed deal approved by the LBA takes stake above 50%.",
    )
    reasons_owner: list[str] = []
    with patch.object(gdw, "resolve_card_from_markets", return_value=object()):
        ok_owner = gdw.validate_written_card(
            _make_side_template(
                9002,
                "Arden Vale becomes majority owner of a club before 2025",
                "Ownership takes a closed LBA-approved deal for over half the club's stake.",
            ),
            expected_step="easy",
            market_details={9002: owner_market},
            reference_time=ref,
            day_seed="2024-06-02",
            played_fps=set(),
            reasons_out=reasons_owner,
        )
    assert ok_owner, reasons_owner

    # 3. Resolution-source imperative ("Use ... first") when primary resolution source + "used".
    src_market = _make_side_market(
        9003,
        "Does Norr Harbor pass Kestrel Bay in weekend tickets?",
        "The primary resolution source is LedgerBox; final totals for the first weekend will be used.",
    )
    gaps_src = gdw._ungrounded_context_clauses(
        _make_side_template(
            9003,
            "Norr Harbor passes Kestrel Bay in weekend tickets",
            "Use LedgerBox first for the weekend totals.",
        ),
        market_details={9003: src_market},
    )
    assert gaps_src == []

    # 4. Single-winner negative tie exclusion when supplied rules state ties resolve No.
    tie_market = _make_side_market(
        9004,
        "Norr Chorus wins Best Choral Work",
        "If Norr Chorus has won Best Choral Work alone at the 2024 Civic Music Honors, resolves Yes. Ties resolve to No.",
    )
    reasons_tie: list[str] = []
    with patch.object(gdw, "resolve_card_from_markets", return_value=object()):
        ok_tie = gdw.validate_written_card(
            _make_side_template(
                9004,
                "Norr Chorus wins the 2024 Civic Music Honors choral prize outright",
                "Two winners sharing the prize would leave this pick short.",
            ),
            expected_step="easy",
            market_details={9004: tie_market},
            reference_time=ref,
            day_seed="2024-06-02",
            played_fps=set(),
            reasons_out=reasons_tie,
        )
    assert ok_tie, reasons_tie

    # 5. Two-market pair where one market names "return" grounds "return half" without percent/fraction.
    m_ret_a = _make_side_market(
        9005,
        "Does Crestwood ask Mara Quill to return before 2025?",
        "Resolves Yes if Crestwood invites Mara Quill to return in a formal role before Dec 31, 2024.",
    )
    m_ret_b = _make_side_market(
        9006,
        "Does Mara Quill join Crestwood before 2025?",
        "Resolves Yes if Mara Quill joins Crestwood before Dec 31, 2024.",
    )
    pair_tpl = {
        "kind": "versus",
        "topic": "Sports",
        "prompt": "Which is more likely?",
        "short": "Which is more likely?",
        "context": "She can turn down an offer and leave the return half of the story unfinished.",
        "options": [
            {
                "market_id": 9005,
                "outcome_name": "Yes",
                "label": "Crestwood invites Mara Quill to return before 2025",
                "short": "Crestwood invites Mara Quill to return",
            },
            {
                "market_id": 9006,
                "outcome_name": "Yes",
                "label": "Mara Quill joins Crestwood before 2025",
                "short": "Mara Quill joins Crestwood",
            },
        ],
    }
    gaps_ret = gdw._ungrounded_context_clauses(pair_tpl, market_details={9005: m_ret_a, 9006: m_ret_b})
    assert gaps_ret == []

    # 6. Generic "main" modifier in versus option labels does not trip partial-options check.
    versus_main = {
        "kind": "versus",
        "topic": "Sports",
        "prompt": "Which is more likely?",
        "short": "Which is more likely?",
        "context": "Compare the duration against the main soloist billing.",
        "options": [
            {
                "market_id": 9007,
                "outcome_name": "Over 90s",
                "label": "The 2024 festival anthem lasts over 90 seconds",
                "short": "Anthem lasts over 90 seconds",
            },
            {
                "market_id": 9008,
                "outcome_name": "Soli Ren",
                "label": "Soli Ren performs the main vocal part of the festival anthem",
                "short": "Soli Ren sings main vocal part",
            },
        ],
    }
    assert gdw._context_names_partial_options(versus_main, versus_main["context"]) is False


def test_round3_grounding_refuses_invented_variants_and_split_tie_leaks() -> None:
    # Invented MK9 must still fail even when MK1 is in rules.
    mk_market = _make_side_market(
        9011,
        "Does Beacon Craft MK1 land on Titan?",
        "If Beacon Craft MK1 lands on Titan before Dec 31, 2024, resolves Yes.",
    )
    assert gdw._ungrounded_context_clauses(
        _make_side_template(
            9011,
            "Beacon Craft MK1 lands on Titan",
            "Beacon Craft MK9 has to land before Horizon.",
        ),
        market_details={9011: mk_market},
    )

    # Invented hyphenated entity/modifier or Name-Place pair must fail when ungrounded or linking two names.
    owner_market = _make_side_market(
        9012,
        "Does Arden Vale become majority owner?",
        "A completed deal approved by the LBA above 50% in Titan qualifies.",
    )
    assert gdw._ungrounded_context_clauses(
        _make_side_template(
            9012,
            "Arden Vale becomes majority owner",
            "A Milo-approved deal qualifies.",
        ),
        market_details={9012: owner_market},
    )
    assert gdw._ungrounded_context_clauses(
        _make_side_template(
            9012,
            "Arden Vale becomes majority owner",
            "The Arden-Titan bond qualifies.",
        ),
        market_details={9012: owner_market},
    )

    # Affirmative tie ("can share") and silent-tie / split-tie market rules must still be refused.
    assert gdw._ungrounded_context_clauses(
        _make_side_template(
            9013,
            "Norr Chorus wins outright",
            "Two winners sharing the prize can share the payout.",
        ),
        market_details={9013: _make_side_market(9013, "Norr Chorus wins", "If Norr Chorus wins, resolves Yes. Ties resolve to No.")},
    )
    assert gdw._ungrounded_context_clauses(
        _make_side_template(
            9014,
            "Norr Chorus wins outright",
            "Two winners sharing the prize would leave this pick short.",
        ),
        market_details={
            9014: _make_side_market(
                9014,
                "Norr Chorus wins",
                "If Norr Chorus wins, resolves Yes.",
            )
        },
    )

    # Bare-return pair ("makes his return from injury") must still refuse invented "return half" lines.
    m_inj_a = _make_side_market(
        9018,
        "Does Mara Quill play in Game 1?",
        "Resolves Yes if Mara Quill makes his return from injury in Game 1 before Dec 31, 2024.",
    )
    m_inj_b = _make_side_market(
        9019,
        "Does Crestwood win Game 1?",
        "Resolves Yes if Crestwood takes the lead and wins Game 1 before Dec 31, 2024.",
    )
    inj_pair_tpl = {
        "kind": "versus",
        "topic": "Sports",
        "emoji": "◆",
        "prompt": "Which is more likely?",
        "short": "Which is more likely?",
        "context": "Crestwood holds the lead after the return half.",
        "options": [
            {"market_id": 9018, "outcome_name": "Yes", "label": "Mara Quill plays in Game 1", "short": "Mara Quill plays"},
            {"market_id": 9019, "outcome_name": "Yes", "label": "Crestwood wins Game 1", "short": "Crestwood wins"},
        ],
    }
    assert gdw._ungrounded_context_clauses(inj_pair_tpl, market_details={9018: m_inj_a, 9019: m_inj_b})

    # "Use" without resolution-source + "used" grounding stays refused.
    assert gdw._ungrounded_context_clauses(
        _make_side_template(
            9015,
            "Norr Harbor wins",
            "Use LedgerBox rankings for the final tally.",
        ),
        market_details={9015: _make_side_market(9015, "Norr Harbor wins", "Tally published on LedgerBox.")},
    )

    # "over half" without >50% support and "return half" without "return" in pair stay refused.
    assert gdw._ungrounded_context_clauses(
        _make_side_template(
            9016,
            "Arden Vale wins",
            "Requires over half the votes.",
        ),
        market_details={9016: _make_side_market(9016, "Arden Vale wins", "If Arden Vale wins the tally, resolves Yes.")},
    )
    assert gdw._ungrounded_context_clauses(
        _make_side_template(
            9017,
            "Arden Vale wins",
            "Leave the return half of the trip unbooked.",
        ),
        market_details={9017: _make_side_market(9017, "Arden Vale wins", "If Arden Vale wins, resolves Yes.")},
    )
