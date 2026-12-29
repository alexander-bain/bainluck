"""Unit tests for the offline Discover ranking replay runner (#142/RANK-2)."""

from app.utils.market_interestingness import DEFAULT_WEIGHTS, InterestingnessWeights
from scripts.replay_discover_ranking import (
    ReplayConfig,
    blend_rank,
    build_demo_labels,
    build_demo_snapshot,
    compare_configs,
    config_from_dict,
    dataset_split,
    default_configs,
    diff_vs_served,
    rerank,
)


def test_blend_rank_desaturated_direct_convex_blend():
    # #143/RANK-3: de-saturated ranking blend. Both operands are 0-100 and the
    # blend is a direct convex combination weighted by w — NO *100 double-scale
    # and NO +15 uplift cap, so w is the only bound on ordering influence.
    assert blend_rank(60.0, 50.0, 0.2) == 58.0  # 60*0.8 + 50*0.2
    assert blend_rank(60.0, 90.0, 0.2) == 66.0  # 60*0.8 + 90*0.2 (uplift > +15 allowed)
    assert blend_rank(60.0, 100.0, 0.5) == 80.0  # +20 uplift: NOT capped at +15
    # Kill switch / no cache => unchanged.
    assert blend_rank(60.0, 50.0, 0.0) == 60.0
    assert blend_rank(60.0, None, 0.2) == 60.0


def test_dataset_split_matches_admin_judgments_source():
    # Kept in sync by hand; assert the algorithm agrees with the route module.
    from app.routes.admin_judgments import _dataset_split

    for market_id in (1, 42, 101, 999, 123456):
        assert dataset_split(market_id) == _dataset_split(market_id, None)


def test_rerank_orders_by_replay_score_desc():
    rows = build_demo_snapshot()
    reranked = rerank(rows, default_configs()[0])
    scores = [r["replay_rank_score"] for r in reranked]
    assert scores == sorted(scores, reverse=True)
    assert reranked[0]["replay_rank"] == 1


def test_interestingness_weights_change_ordering_after_desaturation():
    # #143/RANK-3 Item 1: the fix. Two very different weight vectors now produce
    # DIFFERENT orderings — the +15 cap + double-scale that pinned ordering (the
    # RANK-2 finding, #142) are gone, so interestingness weights genuinely move
    # the top-K. Flipped from pinning-the-bug to pinning-the-fix.
    rows = build_demo_snapshot()
    baseline, movement_heavy, _base = default_configs()
    a = [r["market_id"] for r in rerank(rows, baseline)]
    b = [r["market_id"] for r in rerank(rows, movement_heavy)]
    assert a != b
    # movement_heavy weights movement 28 (vs 16): the high-movement crypto market
    # (107, movement 0.30) ranks strictly higher under it than under baseline.
    assert b.index(107) < a.index(107)


def test_blend_weight_zero_is_identical_ordering_kill_switch():
    # Kill switch: w=0 must reproduce the pre-blend (served) ordering exactly, so
    # a Redis kill of the blend is a true no-op on ranking.
    from scripts.replay_discover_ranking import ReplayConfig

    rows = build_demo_snapshot()
    off = ReplayConfig(name="off", blend_weight=0.0)
    reranked = rerank(rows, off)
    # pre_blend descends with served_rank in the demo, so w=0 == served order.
    assert [r["market_id"] for r in reranked] == [
        r["market_id"] for r in sorted(rows, key=lambda r: r["served_rank"])
    ]


def test_base_override_does_change_ordering():
    rows = build_demo_snapshot()
    base_reshuffle = default_configs()[2]
    reordered = [r["market_id"] for r in rerank(rows, base_reshuffle)]
    baseline_order = [r["market_id"] for r in rerank(rows, default_configs()[0])]
    assert reordered != baseline_order
    # sports market (105) gets boosted from 18.5 -> 60 and jumps to the top.
    assert reordered[0] == 105


def test_diff_vs_served_reports_overlap_and_delta():
    rows = build_demo_snapshot()
    reranked = rerank(rows, default_configs()[2])
    diff = diff_vs_served(reranked, top_k=5)
    assert diff["top_k"] == 5
    assert 0 <= diff["top_k_overlap"] <= 5
    assert diff["mean_abs_rank_delta"] >= 0


def test_compare_configs_full_shape_with_labels():
    rows = build_demo_snapshot()
    labels = build_demo_labels()
    comparison = compare_configs(rows, default_configs(), labels, top_k=6, split=None)
    assert comparison["candidate_count"] == 10
    assert len(comparison["configs"]) == 3
    for result in comparison["configs"]:
        assert result["gold_set"]["labeled_candidates"] == 7
        assert "tapworthy_at_k" in result["gold_set"]
        assert "duplicate_family_rate" in result["classifier"]


def test_config_from_dict_parses_weights_and_overrides():
    config = config_from_dict(
        {
            "name": "custom",
            "weights": {"movement": 30.0, "volume": 5.0},
            "blend_weight": 0.3,
            "base_overrides": {"Sports": 55},
        }
    )
    assert isinstance(config, ReplayConfig)
    assert config.weights.movement == 30.0
    assert config.blend_weight == 0.3
    assert config.base_overrides == {"sports": 55.0}


def test_warm_rail_rebuild_is_refused_without_capture_mixed():
    """#10290: the operator mode is a modifier of --capture-mixed only; it can
    never ride a verification, a futures replay or a demo run."""
    import subprocess
    import sys
    from pathlib import Path

    backend = Path(__file__).resolve().parents[1]
    proc = subprocess.run(
        [sys.executable, "scripts/replay_discover_ranking.py", "--demo", "--warm-rail-rebuild"],
        capture_output=True, text=True, cwd=backend, timeout=300,
    )
    assert proc.returncode == 2, proc.stderr[-2000:]
    assert "--warm-rail-rebuild requires --capture-mixed" in proc.stderr
    assert proc.stdout == ""


def test_capture_mixed_build_defaults_to_the_ordinary_mode():
    """The default stays the ordinary anonymous capture; the explicit mode is
    keyword-only and off unless asked for."""
    import inspect

    import scripts.replay_discover_ranking as runner

    param = inspect.signature(runner.capture_mixed_build).parameters["warm_rail_rebuild"]
    assert param.kind is inspect.Parameter.KEYWORD_ONLY
    assert param.default is False


def test_partition_labels_reconstructs_discover_revisions_as_of_cutoff():
    """#16314 / 905 A: replay --cutoff agrees with export --before on revised JSONL rows."""
    import json
    from datetime import datetime, timezone
    from zoneinfo import ZoneInfo

    from scripts.replay_discover_ranking import partition_labels

    pt = ZoneInfo("America/Los_Angeles")
    t_first = datetime(2024, 7, 10, 16, 59, 0, tzinfo=pt).astimezone(timezone.utc)
    t_before_edit = datetime(2024, 7, 10, 16, 59, 30, tzinfo=pt).astimezone(timezone.utc)
    t_cutoff = datetime(2024, 7, 10, 17, 0, 0, tzinfo=pt).astimezone(timezone.utc)
    t_after_1 = datetime(2024, 7, 10, 17, 0, 30, tzinfo=pt).astimezone(timezone.utc)
    t_after_2 = datetime(2024, 7, 10, 17, 1, 0, tzinfo=pt).astimezone(timezone.utc)

    labels = {
        # Edited after cutoff (JSON string metadata, like JSONL export).
        1: {
            "market_id": 1,
            "created_at": t_first.isoformat(),
            "label": "love",
            "label_metadata": json.dumps(
                {
                    "discover_answer": "great",
                    "revised_at": t_after_2.isoformat(),
                    "earlier_answers": [{"answer": "keep", "at": t_first.isoformat()}],
                }
            ),
        },
        # Edited strictly at cutoff (exact cutoff is holdout).
        2: {
            "market_id": 2,
            "created_at": t_first.isoformat(),
            "label": "bad",
            "label_metadata": {
                "discover_answer": "dull",
                "revised_at": t_cutoff.isoformat(),
                "earlier_answers": [{"answer": "fix", "at": t_first.isoformat()}],
            },
        },
        # Repeated edits before and after cutoff.
        3: {
            "market_id": 3,
            "created_at": t_first.isoformat(),
            "label": "love",
            "label_metadata": {
                "discover_answer": "great",
                "revised_at": t_after_2.isoformat(),
                "earlier_answers": [
                    {"answer": "keep", "at": t_first.isoformat()},
                    {"answer": "fix", "at": t_before_edit.isoformat()},
                    {"answer": "dull", "at": t_after_1.isoformat()},
                ],
            },
        },
        # Unchanged control before cutoff.
        4: {
            "market_id": 4,
            "created_at": t_first.isoformat(),
            "label": "fine",
            "label_metadata": {"discover_answer": "keep"},
        },
        # First saved strictly at cutoff -> holdout.
        5: {
            "market_id": 5,
            "created_at": t_cutoff.isoformat(),
            "label": "love",
            "label_metadata": {"discover_answer": "great"},
        },
    }

    train, holdout, dropped = partition_labels(labels, t_cutoff)
    assert dropped == 0
    assert set(train) == {1, 2, 3, 4}
    assert set(holdout) == {5}

    m1_meta = json.loads(train[1]["label_metadata"])
    assert train[1]["label"] == "fine"
    assert m1_meta == {"discover_answer": "keep"}

    assert train[2]["label"] == "bad"
    assert train[2]["label_metadata"] == {"discover_answer": "fix"}

    assert train[3]["label"] == "bad"
    assert train[3]["label_metadata"]["discover_answer"] == "fix"
    assert train[3]["label_metadata"]["revised_at"] == t_before_edit.isoformat()
    assert train[3]["label_metadata"]["earlier_answers"] == [
        {"answer": "keep", "at": t_first.isoformat()}
    ]

    assert train[4]["label"] == "fine"
    assert train[4]["label_metadata"] == {"discover_answer": "keep"}
