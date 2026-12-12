from datetime import date
import pytest
from scripts.cu_past_draft import blind, STEPS


def day(name):
    return {
        "step_cards": {
            step: [
                {
                    "kind": "side",
                    "prompt": name,
                    "context": "Fiction",
                    "source": {"market_id": 12},
                    "answer": 37,
                    "id": str(i),
                }
                for i in range(5)
            ]
            for step in STEPS
        }
    }


def test_private_mapping_and_replay():
    d = {"2025-01-01": (day("Port City"), day("Mara Quill"))}
    packet, key = blind(d, before=date(2025, 1, 2), seed=16)
    assert (packet, key) == blind(d, before=date(2025, 1, 2), seed=16)
    assert len(packet["cards"]) == 15 and len(packet["editions"]) == 1
    assert (
        "market_id" not in str(packet)
        and "answer" not in str(packet)
        and "draft" not in str(packet)
    )
    for c in packet["cards"] + packet["editions"]:
        chosen = c[key["pairs"][c["id"]]["draft"]]
        for item in chosen if isinstance(chosen, list) else [chosen]:
            assert item["prompt"] == "Mara Quill"


def test_protected_slot_withholds_both_sides_and_set():
    a = day("Port City")
    b = day("Mara Quill")
    a["step_cards"]["easy"][4] = {"held": True}
    b["step_cards"]["easy"][4]["prompt"] = "must not escape"
    packet, key = blind({"2025-01-01": (a, b)}, before=date(2025, 1, 2), seed=18)
    assert len(packet["cards"]) == 14 and not packet["editions"]
    assert "must not escape" not in str(packet)
    assert key["held"] == ["2025-01-01-easy-5"]


def test_closed_date():
    with pytest.raises(ValueError, match="past"):
        blind({"2025-01-01": (None, None)}, before=date(2025, 1, 1), seed=18)
