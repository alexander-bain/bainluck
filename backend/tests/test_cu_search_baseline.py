from types import SimpleNamespace

import pytest

from scripts.cu_search_baseline import archive_control, summarize


def test_control_keeps_partial_title_after_exact_even_with_higher_volume():
    rows = [
        SimpleNamespace(mid=i, title=t, outcomes=(), volume=i)
        for i, t in enumerate(["Port City music", "Port City weather", "Lake winds"], 1)
    ]
    assert archive_control("Port City music", rows) == [1, 2]


def test_no_recording_is_never_a_correct_empty_reply():
    row = dict(
        query="Mara Quill",
        group="check",
        expected=[],
        control=[7],
        cu=[],
        production=None,
    )
    scores = summarize([row])["check"]
    assert scores["production"] is None
    assert scores["control"]["false_hits"] == scores["cu"]["first"] == 1
    with pytest.raises(ValueError):
        summarize([row, row])
