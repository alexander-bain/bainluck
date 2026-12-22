import json
import sys
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from tools.research_loop import full_geometry_ablation as m


def test_tossup_and_tail():
    assert m.uncertainty(0.5)[0] == 1
    assert m.uncertainty(0.15)[1] == pytest.approx(1)
    assert m.uncertainty(0.95)[1] == pytest.approx(-1)
    with pytest.raises(ValueError):
        m.uncertainty(float("nan"))


def test_layout_and_sealed():
    np = pytest.importorskip("numpy")
    idx = {
        "dtype": "<768e",
        "count": 2,
        "dims": 768,
        "bytes_per_vector": 1536,
        "offsets": {"a": 1, "b": 0},
    }
    raw = np.eye(2, 768, dtype="<f2").tobytes()
    x = m.vectors(idx, raw, set())
    assert x["a"][1] == x["b"][0] == 1
    for change, data, denied in (
        ({}, raw, {"a"}),
        ({"offsets": {"a": 1, "b": 1}}, raw, set()),
        ({}, raw[2:], set()),
        ({}, bytes(len(raw)), set()),
    ):
        with pytest.raises(ValueError):
            m.vectors(idx | change, data, denied)
    f = m.features([0.6, 0.4], [0.4, 0.6], list(x.values()), cross=True, bridge=True)
    assert f == m.features(
        [0.4, 0.6], [0.6, 0.4], list(x.values())[::-1], cross=True, bridge=True
    )
    assert f["intuition"][0] == pytest.approx(0.2)
    assert f["geometry"][2] == 1
    assert "intuition" not in m.features([0.4], [None], [None])


@pytest.mark.parametrize("change", ["order", "stamp", "slot", "digest", "clean"])
def test_feed(change):
    response = {
        "offset": 0,
        "items": [{"type": "futures", "data": {"id": i}} for i in range(2)],
    }
    digest = sha256(json.dumps(response, separators=(",", ":")).encode()).hexdigest()
    t = "2020-01-01T00:00:00Z"
    obs = {"fetched_at_utc": t, "raw_sha256": digest, "response": response}
    key = {
        "live_feed_obs_sha256": digest,
        "live_feed_fetched_at_utc": t,
        "entries": [{"market_id": 0, "live_feed_pos": 1, "in_live_discover_top": True}],
    }
    if change == "clean":
        assert m.bound_positions(obs, key, digest, t) == 1
        return
    if change == "order":
        response["items"].reverse()
    if change == "stamp":
        t = "2020-01-01T00:05:01Z"
    if change == "slot":
        key["entries"][0]["live_feed_pos"] = 2
    if change == "digest":
        digest = "0" * 64
    with pytest.raises(ValueError):
        m.bound_positions(obs, key, digest, t)


def test_held_labels_and_small_support():
    np = pytest.importorskip("numpy")
    X = np.column_stack((np.ones(10), np.arange(10) / 10))
    y = np.arange(10) % 2
    f = [{"geometry": np.array([1, i % 2])} for i in range(10)]

    def train():
        return m.residualize(X, y, f, list(range(8)), [8, 9], ["geometry"], True)

    saved = train()
    y[8:] = 1 - y[8:]
    assert np.allclose(train(), saved)
    cards = [SimpleNamespace(answer=g, wave="a") for g in ("great", "keep")]
    r = m.summarize(cards, [0, 1], [1, 2], {"baseline": [1, 0]}, [0, 1])
    assert r["baseline"]["auc"] is r["baseline"]["top20"] is None


def test_grade_coverage_is_exact_and_order_free():
    rows = [
        SimpleNamespace(ids=(i,), entry={"live_feed_pos": i, "rank": i + 1})
        for i in range(1, 21)
    ]
    r = m.page_coverage(rows, rows[::-1], "rank")
    assert (
        r["graded_page_slots"],
        r["graded_challenger_slots"],
        r["page_overlap"],
    ) == (20, 19, 19)
    assert not r["complete_lists"]
    rows[0].entry["rank"] = 3
    with pytest.raises(ValueError):
        m.page_coverage(rows, rows, "rank")


def test_missing_leg_is_distinct_from_a_zero_prior():
    for priors in ((0.0, None), (None, 0.4), (None, None)):
        assert "intuition" not in m.features((0.3, 0.5), priors, (None, None))
    assert m.features((0.3, 0.5), (0.0, 0.4), (None, None))["intuition"][
        :2
    ] == pytest.approx((0.2, 0.3))
