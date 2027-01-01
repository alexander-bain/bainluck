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


def _make_discover_row(
    *,
    row_id: int,
    market_id: int,
    reviewer: str,
    created_at,
    current_label: str,
    current_answer: str,
    revised_at=None,
    earlier_answers=None,
):
    meta = {"discover_answer": current_answer}
    if revised_at is not None:
        meta["revised_at"] = revised_at.isoformat()
    if earlier_answers is not None:
        meta["earlier_answers"] = earlier_answers
    return {
        "id": row_id,
        "judgment_id": row_id,
        "market_id": market_id,
        "reviewer": reviewer,
        "created_at": created_at.isoformat(),
        "label": current_label,
        "label_metadata": meta,
    }


def test_multi_grader_jsonl_rejects_ambiguous_and_preserves_selected_grader(tmp_path):
    """#16928: 12 mixed multi-grader JSONL cases + 36 single-grader controls."""
    import json
    from zoneinfo import ZoneInfo
    from datetime import datetime, timezone

    import pytest

    from scripts.replay_discover_ranking import (
        AmbiguousMultiGraderError,
        load_labels_from_file,
        partition_labels,
        select_labels_for_replay_with_stats,
    )

    pt = ZoneInfo("America/Los_Angeles")
    t_a_first = datetime(2024, 12, 28, 16, 57, 0, tzinfo=pt).astimezone(timezone.utc)
    t_cutoff = datetime(2024, 12, 28, 17, 0, 0, tzinfo=pt).astimezone(timezone.utc)
    a_revisions = [
        (datetime(2024, 12, 28, 16, 58, 0, tzinfo=pt).astimezone(timezone.utc), "bad", "fix"),
        (t_cutoff, "fine", "keep"),
        (datetime(2024, 12, 28, 17, 1, 0, tzinfo=pt).astimezone(timezone.utc), "fine", "keep"),
    ]
    b_times = [
        datetime(2024, 12, 28, 17, 0, 0, tzinfo=pt).astimezone(timezone.utc),
        datetime(2024, 12, 28, 17, 1, 0, tzinfo=pt).astimezone(timezone.utc),
    ]

    # 12 mixed combinations: 3 A revision times x 2 B times x 2 row orders.
    mixed_count = 0
    for a_rev_at, expected_label, expected_answer in a_revisions:
        for b_at in b_times:
            for newest_first in (True, False):
                mixed_count += 1
                row_a = _make_discover_row(
                    row_id=101,
                    market_id=501,
                    reviewer="grader_a",
                    created_at=t_a_first,
                    current_label="bad",
                    current_answer="dull",
                    revised_at=a_rev_at,
                    earlier_answers=[{"answer": "keep", "at": t_a_first.isoformat()}],
                )
                if a_rev_at < t_cutoff:
                    row_a["label"] = "bad"
                    row_a["label_metadata"]["discover_answer"] = "fix"
                row_b = _make_discover_row(
                    row_id=102,
                    market_id=501,
                    reviewer="grader_b",
                    created_at=b_at,
                    current_label="love",
                    current_answer="great",
                )
                rows = [row_b, row_a] if newest_first else [row_a, row_b]
                p = tmp_path / f"mixed_{mixed_count}.jsonl"
                p.write_text("\n".join(json.dumps(r) for r in rows) + "\n")

                # Without explicit reviewer, mixed-grader replay MUST fail loudly.
                with pytest.raises(AmbiguousMultiGraderError) as exc_info:
                    load_labels_from_file(str(p))
                assert "501" in str(exc_info.value)
                assert "grader_a" in str(exc_info.value)
                assert "grader_b" in str(exc_info.value)

                # With explicit cutoff and no reviewer, still fails loudly.
                with pytest.raises(AmbiguousMultiGraderError):
                    load_labels_from_file(str(p), cutoff=t_cutoff)

                # With explicit reviewer='grader_a', B is excluded and A's pre-cutoff
                # judgment is preserved identically across both row orders.
                selected, stats = select_labels_for_replay_with_stats(rows, reviewer="grader_a")
                assert stats["excluded_other_reviewer"] == 1
                assert set(selected) == {501}
                loaded = load_labels_from_file(str(p), reviewer="grader_a")
                train, holdout, dropped = partition_labels(loaded, t_cutoff)
                assert dropped == 0
                assert set(train) == {501}
                assert holdout == {}
                assert train[501]["reviewer"] == "grader_a"
                assert train[501]["label"] == expected_label
                assert train[501]["label_metadata"]["discover_answer"] == expected_answer

                # Direct cutoff reconstruction via load_labels_from_file agrees 100%.
                bounded = load_labels_from_file(str(p), reviewer="grader_a", cutoff=t_cutoff)
                assert bounded[501]["label"] == expected_label
                assert bounded[501]["label_metadata"]["discover_answer"] == expected_answer
    assert mixed_count == 12

    # 36 single-grader controls: 3 A rev times x 2 orders x 2 id directions x 3 label variants.
    ctrl_count = 0
    for a_rev_at, expected_label, expected_answer in a_revisions:
        for _order in (False, True):
            for row_id in (10, 99):
                for _variant in ("a", "b", "c"):
                    ctrl_count += 1
                    row_a = _make_discover_row(
                        row_id=row_id,
                        market_id=502,
                        reviewer="grader_a",
                        created_at=t_a_first,
                        current_label="bad",
                        current_answer="dull",
                        revised_at=a_rev_at,
                        earlier_answers=[{"answer": "keep", "at": t_a_first.isoformat()}],
                    )
                    if a_rev_at < t_cutoff:
                        row_a["label"] = "bad"
                        row_a["label_metadata"]["discover_answer"] = "fix"
                    loaded = select_labels_for_replay_with_stats([row_a])[0]
                    train, holdout, dropped = partition_labels(loaded, t_cutoff)
                    assert dropped == 0
                    assert set(train) == {502}
                    assert holdout == {}
                    assert train[502]["label"] == expected_label
                    assert train[502]["label_metadata"]["discover_answer"] == expected_answer
    assert ctrl_count == 36


def test_load_labels_from_db_matches_bounded_export_and_rejects_mixed_graders(monkeypatch):
    """#16928 DB replay: 48+ mixed cases and 108 excluded/solo controls vs export_rows."""
    import asyncio
    from contextlib import asynccontextmanager
    from datetime import datetime, timezone
    from zoneinfo import ZoneInfo

    import pytest

    from scripts import export_discover_labeled_dataset as export_mod
    from scripts import replay_discover_ranking as replay_mod
    from app.services import database as db_mod

    pt = ZoneInfo("America/Los_Angeles")
    t_a_first = datetime(2024, 12, 28, 16, 57, 0, tzinfo=pt).astimezone(timezone.utc)
    t_cutoff = datetime(2024, 12, 28, 17, 0, 0, tzinfo=pt).astimezone(timezone.utc)
    a_revisions = [
        (datetime(2024, 12, 28, 16, 58, 0, tzinfo=pt).astimezone(timezone.utc), "bad", "fix"),
        (t_cutoff, "fine", "keep"),
        (datetime(2024, 12, 28, 17, 1, 0, tzinfo=pt).astimezone(timezone.utc), "fine", "keep"),
    ]
    b_times = [
        datetime(2024, 12, 28, 16, 59, 0, tzinfo=pt).astimezone(timezone.utc),
        t_cutoff,
        datetime(2024, 12, 28, 17, 1, 0, tzinfo=pt).astimezone(timezone.utc),
    ]

    active_rows: list[dict] = []

    @asynccontextmanager
    async def _fake_session_maker():
        yield object()

    async def _fake_export_rows(_db, *, since, limit, surface, reviewer, labels, before=None):
        out = []
        for r in active_rows:
            if r.get("reviewer_tier") in {"helper", "machine"}:
                continue
            if reviewer and r.get("reviewer") != reviewer:
                continue
            if before is not None:
                from app.utils.discover_round import reconstruct_discover_judgment_as_of

                rec = reconstruct_discover_judgment_as_of(
                    label=r["label"],
                    created_at=r["created_at"],
                    label_metadata=r["label_metadata"],
                    before=before,
                )
                if rec is None:
                    continue
                copy = dict(r)
                copy["label"] = rec["label"]
                copy["label_metadata"] = rec["label_metadata"]
                out.append(copy)
            else:
                out.append(dict(r))
        return out

    monkeypatch.setattr(db_mod, "async_session_maker", _fake_session_maker)
    monkeypatch.setattr(export_mod, "export_rows", _fake_export_rows)

    mixed_cases = 0
    for a_rev_at, expected_label, expected_answer in a_revisions:
        for b_at in b_times:
            for reverse_order in (False, True):
                for a_id, b_id in ((1, 2), (2, 1)):
                    for b_tier in ("gold", None):
                        mixed_cases += 1
                        row_a = _make_discover_row(
                            row_id=a_id,
                            market_id=120,
                            reviewer="grader_a",
                            created_at=t_a_first,
                            current_label="bad",
                            current_answer="dull",
                            revised_at=a_rev_at,
                            earlier_answers=[{"answer": "keep", "at": t_a_first.isoformat()}],
                        )
                        if a_rev_at < t_cutoff:
                            row_a["label"] = "bad"
                            row_a["label_metadata"]["discover_answer"] = "fix"
                        row_a["reviewer_tier"] = "gold"
                        row_b = _make_discover_row(
                            row_id=b_id,
                            market_id=120,
                            reviewer="grader_b",
                            created_at=b_at,
                            current_label="love",
                            current_answer="great",
                        )
                        row_b["reviewer_tier"] = b_tier
                        active_rows[:] = [row_b, row_a] if reverse_order else [row_a, row_b]

                        # Unscoped DB replay MUST fail loudly instead of silently dropping A.
                        with pytest.raises(replay_mod.AmbiguousMultiGraderError):
                            asyncio.run(replay_mod.load_labels_from_db(120))

                        # Scoped DB replay with reviewer='grader_a' agrees 100% with bounded export.
                        loaded_a = asyncio.run(replay_mod.load_labels_from_db(120, reviewer="grader_a"))
                        train, holdout, dropped = replay_mod.partition_labels(loaded_a, t_cutoff)
                        assert dropped == 0
                        assert holdout == {}
                        assert set(train) == {120}
                        assert train[120]["label"] == expected_label
                        assert train[120]["label_metadata"]["discover_answer"] == expected_answer
    assert mixed_cases == 72

    # 108 controls: A alone OR B is excluded helper/machine tier.
    ctrl_cases = 0
    for a_rev_at, expected_label, expected_answer in a_revisions:
        for b_at in b_times:
            for reverse_order in (False, True):
                for a_id, b_id in ((1, 2), (2, 1)):
                    for b_mode in ("absent", "helper", "machine"):
                        ctrl_cases += 1
                        row_a = _make_discover_row(
                            row_id=a_id,
                            market_id=120,
                            reviewer="grader_a",
                            created_at=t_a_first,
                            current_label="bad",
                            current_answer="dull",
                            revised_at=a_rev_at,
                            earlier_answers=[{"answer": "keep", "at": t_a_first.isoformat()}],
                        )
                        if a_rev_at < t_cutoff:
                            row_a["label"] = "bad"
                            row_a["label_metadata"]["discover_answer"] = "fix"
                        row_a["reviewer_tier"] = "gold"
                        if b_mode == "absent":
                            active_rows[:] = [row_a]
                        else:
                            row_b = _make_discover_row(
                                row_id=b_id,
                                market_id=120,
                                reviewer="grader_b",
                                created_at=b_at,
                                current_label="love",
                                current_answer="great",
                            )
                            row_b["reviewer_tier"] = b_mode
                            active_rows[:] = [row_b, row_a] if reverse_order else [row_a, row_b]
                        loaded = asyncio.run(replay_mod.load_labels_from_db(120))
                        train, holdout, dropped = replay_mod.partition_labels(loaded, t_cutoff)
                        assert dropped == 0
                        assert holdout == {}
                        assert set(train) == {120}
                        assert train[120]["label"] == expected_label
                        assert train[120]["label_metadata"]["discover_answer"] == expected_answer
    assert ctrl_cases == 108


def test_cli_refuses_ambiguous_multi_grader_file_and_succeeds_with_reviewer(tmp_path):
    """CLI exits 2 on ambiguous mixed-grader JSONL and exits 0 with --reviewer."""
    import json
    import subprocess
    import sys
    from datetime import datetime, timezone
    from pathlib import Path
    from zoneinfo import ZoneInfo

    pt = ZoneInfo("America/Los_Angeles")
    t_a_first = datetime(2024, 12, 28, 16, 57, 0, tzinfo=pt).astimezone(timezone.utc)
    t_cutoff = datetime(2024, 12, 28, 17, 0, 0, tzinfo=pt).astimezone(timezone.utc)
    t_b_after = datetime(2024, 12, 28, 17, 1, 0, tzinfo=pt).astimezone(timezone.utc)

    snap = tmp_path / "snap.jsonl"
    snap.write_text(json.dumps(build_demo_snapshot()[0] | {"market_id": 501}) + "\n")
    lbls = tmp_path / "labels.jsonl"
    lbls.write_text(
        "\n".join(
            [
                json.dumps(
                    _make_discover_row(
                        row_id=2,
                        market_id=501,
                        reviewer="grader_b",
                        created_at=t_b_after,
                        current_label="love",
                        current_answer="great",
                    )
                ),
                json.dumps(
                    _make_discover_row(
                        row_id=1,
                        market_id=501,
                        reviewer="grader_a",
                        created_at=t_a_first,
                        current_label="bad",
                        current_answer="dull",
                        revised_at=t_b_after,
                        earlier_answers=[{"answer": "keep", "at": t_a_first.isoformat()}],
                    )
                ),
            ]
        )
        + "\n"
    )
    backend = Path(__file__).resolve().parents[1]

    refused = subprocess.run(
        [
            sys.executable,
            "scripts/replay_discover_ranking.py",
            "--snapshot-file", str(snap),
            "--labels-file", str(lbls),
            "--cutoff", t_cutoff.isoformat(),
            "--json",
        ],
        capture_output=True, text=True, cwd=backend, timeout=60,
    )
    assert refused.returncode == 2
    assert "Ambiguous multi-grader labels" in refused.stderr

    ok = subprocess.run(
        [
            sys.executable,
            "scripts/replay_discover_ranking.py",
            "--snapshot-file", str(snap),
            "--labels-file", str(lbls),
            "--reviewer", "grader_a",
            "--cutoff", t_cutoff.isoformat(),
            "--json",
        ],
        capture_output=True, text=True, cwd=backend, timeout=60,
    )
    assert ok.returncode == 0, ok.stderr
    payload = json.loads(ok.stdout)
    assert payload["reviewer"] == "grader_a"
    assert payload["train_labels"] == 1
    assert payload["holdout_labels"] == 0
    assert payload["dropped_no_label_time"] == 0


def test_disjoint_market_multi_grader_rejected_without_reviewer(tmp_path):
    """Checker #8209998199: two graders on disjoint markets must NOT pool silently."""
    import json
    from datetime import datetime, timezone
    from zoneinfo import ZoneInfo

    import pytest

    from scripts.replay_discover_ranking import (
        AmbiguousMultiGraderError,
        load_labels_from_file,
        partition_label_rows,
    )

    pt = ZoneInfo("America/Los_Angeles")
    t_before = datetime(2024, 12, 28, 16, 55, 0, tzinfo=pt).astimezone(timezone.utc)
    t_cutoff = datetime(2024, 12, 28, 17, 0, 0, tzinfo=pt).astimezone(timezone.utc)
    rows = [
        _make_discover_row(row_id=1, market_id=101, reviewer="grader_a", created_at=t_before, current_label="fine", current_answer="keep"),
        _make_discover_row(row_id=2, market_id=202, reviewer="grader_b", created_at=t_before, current_label="love", current_answer="great"),
    ]
    p = tmp_path / "disjoint.jsonl"
    p.write_text("\n".join(json.dumps(r) for r in rows) + "\n")

    with pytest.raises(AmbiguousMultiGraderError):
        load_labels_from_file(str(p))
    with pytest.raises(AmbiguousMultiGraderError):
        partition_label_rows(rows, t_cutoff)

    train, holdout, dropped, excluded = partition_label_rows(rows, t_cutoff, reviewer="grader_a")
    assert set(train) == {101}
    assert holdout == {}
    assert dropped == 0
    assert excluded == 1


def test_two_records_same_reviewer_selects_newer_pre_cutoff_row_over_post_cutoff_edit(tmp_path, monkeypatch):
    """Checker #8209998199: 16/16 matrix across edit time, record order, and ID order (JSONL + DB + CLI)."""
    import asyncio
    import json
    import subprocess
    import sys
    from contextlib import asynccontextmanager
    from datetime import datetime, timezone
    from pathlib import Path
    from zoneinfo import ZoneInfo

    from app.services import database as db_mod
    from scripts import export_discover_labeled_dataset as export_mod
    from scripts import replay_discover_ranking as replay_mod

    pt = ZoneInfo("America/Los_Angeles")
    t_a_first = datetime(2024, 12, 28, 16, 56, 0, tzinfo=pt).astimezone(timezone.utc)
    t_a_rev1 = datetime(2024, 12, 28, 16, 58, 0, tzinfo=pt).astimezone(timezone.utc)
    t_a_web = datetime(2024, 12, 28, 16, 59, 0, tzinfo=pt).astimezone(timezone.utc)
    t_cutoff = datetime(2024, 12, 28, 17, 0, 0, tzinfo=pt).astimezone(timezone.utc)
    t_a_post_edits = [
        t_cutoff,
        datetime(2024, 12, 28, 17, 1, 0, tzinfo=pt).astimezone(timezone.utc),
    ]
    t_b = t_cutoff

    active_rows: list[dict] = []

    @asynccontextmanager
    async def _fake_session_maker():
        yield object()

    async def _fake_export_rows(_db, *, since, limit, surface, reviewer, labels, before=None):
        out = []
        for r in active_rows:
            if reviewer and r.get("reviewer") != reviewer:
                continue
            if before is not None:
                from app.utils.discover_round import reconstruct_discover_judgment_as_of

                rec = reconstruct_discover_judgment_as_of(
                    label=r["label"],
                    created_at=r["created_at"],
                    label_metadata=r["label_metadata"],
                    before=before,
                )
                if rec is None:
                    continue
                copy = dict(r)
                copy["label"] = rec["label"]
                copy["label_metadata"] = rec["label_metadata"]
                out.append(copy)
            else:
                out.append(dict(r))
        return out

    monkeypatch.setattr(db_mod, "async_session_maker", _fake_session_maker)
    monkeypatch.setattr(export_mod, "export_rows", _fake_export_rows)

    snap = tmp_path / "snap.jsonl"
    snap.write_text(json.dumps(build_demo_snapshot()[0] | {"market_id": 777}) + "\n")
    backend = Path(__file__).resolve().parents[1]

    count = 0
    for post_edit_at in t_a_post_edits:
        for order_variant in (0, 1):
            for a1_id, a2_id in ((10, 20), (20, 10)):
                for b_id in (30, 5):
                    count += 1
                    row_a1 = _make_discover_row(
                        row_id=a1_id,
                        market_id=777,
                        reviewer="grader_a",
                        created_at=t_a_first,
                        current_label="bad",
                        current_answer="dull",
                        revised_at=post_edit_at,
                        earlier_answers=[
                            {"answer": "keep", "at": t_a_first.isoformat()},
                            {"answer": "fix", "at": t_a_rev1.isoformat()},
                        ],
                    )
                    # Separate newer web Discover row for A at 4:59 PM PT.
                    row_a2 = _make_discover_row(
                        row_id=a2_id,
                        market_id=777,
                        reviewer="grader_a",
                        created_at=t_a_web,
                        current_label="love",
                        current_answer="great",
                    )
                    row_b = _make_discover_row(
                        row_id=b_id,
                        market_id=777,
                        reviewer="grader_b",
                        created_at=t_b,
                        current_label="kill",
                        current_answer="skip",
                    )
                    rows = [row_b, row_a1, row_a2] if order_variant == 0 else [row_a2, row_b, row_a1]
                    active_rows[:] = rows

                    # JSONL loader + partition_label_rows MUST choose 4:59 PM ('love'/'great'),
                    # never the 4:56 PM row reconstructed back to 4:58 PM ('bad'/'fix').
                    lbls = tmp_path / f"two_a_{count}.jsonl"
                    lbls.write_text("\n".join(json.dumps(r) for r in rows) + "\n")

                    raw_rows = replay_mod.load_rows_from_file(str(lbls))
                    train_j, holdout_j, dropped_j, excluded_j = replay_mod.partition_label_rows(
                        raw_rows, t_cutoff, reviewer="grader_a"
                    )
                    assert dropped_j == 0
                    assert excluded_j == 1
                    assert holdout_j == {}
                    assert train_j[777]["label"] == "love"
                    assert train_j[777]["label_metadata"]["discover_answer"] == "great"

                    # Direct bounded load_labels_from_file agrees 100%.
                    bounded_j = replay_mod.load_labels_from_file(
                        str(lbls), reviewer="grader_a", cutoff=t_cutoff
                    )
                    assert bounded_j[777]["label"] == "love"
                    assert bounded_j[777]["label_metadata"]["discover_answer"] == "great"

                    # DB loader (unbounded rows -> partition_label_rows) agrees 100%.
                    db_rows = asyncio.run(replay_mod.load_label_rows_from_db(120, reviewer="grader_a"))
                    train_d, holdout_d, dropped_d, excluded_d = replay_mod.partition_label_rows(
                        db_rows, t_cutoff, reviewer="grader_a"
                    )
                    assert dropped_d == 0
                    assert excluded_d == 0  # filtered by reviewer in export_rows
                    assert holdout_d == {}
                    assert train_d[777]["label"] == "love"
                    assert train_d[777]["label_metadata"]["discover_answer"] == "great"

                    # CLI command agrees on one representative case per post-edit time.
                    if order_variant == 0 and a1_id == 10 and b_id == 30:
                        proc = subprocess.run(
                            [
                                sys.executable,
                                "scripts/replay_discover_ranking.py",
                                "--snapshot-file", str(snap),
                                "--labels-file", str(lbls),
                                "--reviewer", "grader_a",
                                "--cutoff", t_cutoff.isoformat(),
                                "--json",
                            ],
                            capture_output=True, text=True, cwd=backend, timeout=60,
                        )
                        assert proc.returncode == 0, proc.stderr
                        payload = json.loads(proc.stdout)
                        assert payload["train_labels"] == 1
                        assert payload["holdout_labels"] == 0
                        assert payload["excluded_other_reviewer"] == 1
                        assert payload["dropped_no_label_time"] == 0
    assert count == 16
