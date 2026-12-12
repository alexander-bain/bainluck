import pytest
from scripts.cu_teacher_sample import pick, blind_cases


def test_stable_and_blind():
    rows = [
        dict(
            market_id=i + 1,
            stratum=i % 2,
            as_of="2026-01-01",
            title="Port City cup",
            options=["Mara Quill"],
            complete=True,
            labels={"arc": "race"},
            profile="hidden",
        )
        for i in range(10)
    ]
    a = pick(rows, {0: 2, 1: 2}, set(), seed="a")
    assert a == pick(rows[::-1], {1: 2, 0: 2}, set(), seed="a")
    assert len(blind_cases(a)) == 4
    assert set(blind_cases(a)[0]) == {
        "market_id",
        "title",
        "options",
        "complete",
        "as_of",
        "linked_start",
    }
    for args in [
        (rows, {0: 6}, set()),
        (rows, {0: 1}, {2}),
        (rows + rows, {0: 1}, set()),
    ]:
        with pytest.raises(ValueError):
            pick(*args, seed="a")
