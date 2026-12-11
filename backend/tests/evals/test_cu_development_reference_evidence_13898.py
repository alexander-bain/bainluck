from hashlib import sha256
import json

import pytest

from scripts.cu_reference_evidence_13898 import (
    classify_input_liveness,
    directional_cut,
    matching_input_liveness,
    reference_format_flags,
)


def test_mixed_direction_cuts_are_not_one_reference_ladder():
    assert reference_format_flags(["↓ $8", "↓ $10", "↑ $12", "↑ $15"]) == []
    assert reference_format_flags(["↑ $8", "↑ $10"]) == ["ladder"]
    assert reference_format_flags(["↓ $8", "Below $10"]) == ["ladder"]
    assert reference_format_flags(["2 votes or fewer", "At most 4 votes"]) == ["ladder"]
    assert reference_format_flags(["April 12", "May 3"]) == ["dated_bucket"]
    assert directional_cut("Category 3 or above")[0][-1] == "up"
    assert directional_cut("7+ songs")[0][-1] == "up"


@pytest.mark.parametrize(
    ("lines", "expected"),
    [
        ("- Yes: 28%\n- No: 72%", "active"),
        ("- Yes: 4%\n- No: 96%", "extreme"),
        ("- Yes: 1%\n- No: 99%", "dead"),
        ("- Yes: 5%\n- No: 95%", None),
        ("- Yes: 2%\n- No: 98%", None),
        ("- Yes: no price\n- No: no price", "unknown"),
        ("- Missing", None),
        ("- Choice: 1%\n" * 8, None),
        ("- Choice: 38%\n" * 8, "active"),
    ],
)
def test_matching_input_price_proof_handles_rounding_and_truncation(lines, expected):
    assert classify_input_liveness(lines) == expected


def test_only_matching_or_explicitly_confirmed_inputs_supply_a_reference():
    original_rows = [
        {"market_id": 101, "sample_position": 1, "outcomes": "- Yes: 32%"},
        {"market_id": 102, "sample_position": 2, "outcomes": "- Yes: 8%"},
        {"market_id": 103, "sample_position": 3, "outcomes": "- Yes: 92%"},
    ]
    raw = json.dumps({"profiles": original_rows}).encode()
    replay = {
        "source_sha256": sha256(raw).hexdigest(),
        "confirmed_no_price_positions": [3],
        "profiles": [
            {**original_rows[0], "new_profile": {"liveness": "dead"}},
            {**original_rows[1], "outcomes": "- Yes: 97%"},
            {**original_rows[2], "outcomes": "- Yes: no price"},
        ],
    }

    references, omitted = matching_input_liveness(replay, raw)
    assert references == {101: "active", 103: "unknown"}
    assert omitted == {"no verified input from the profile's snapshot": 1}
    references, omitted = matching_input_liveness(replay, None)
    assert references == {103: "unknown"}
    assert omitted == {"no verified input from the profile's snapshot": 2}
    with pytest.raises(ValueError, match="original pilot input hash"):
        matching_input_liveness(replay, b"{}")
