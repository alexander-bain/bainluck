"""Offline smoke tests for the resumable research CLI. All providers are replaced."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.test_research_loop import (
    _FIXTURE_AS_OF,
    _build_fixture_catalog,
    CatalogClock,
    catalog_time,
)
from tools.research_loop import checkpoints, cli, gemini_adapter, semantics


@pytest.fixture(autouse=True)
def _catalog_clock(monkeypatch):
    from tools.research_loop import atomize, stage_batches

    monkeypatch.setattr(atomize, "datetime", catalog_time())
    monkeypatch.setattr(stage_batches, "datetime", CatalogClock)


@pytest.fixture
def prepared(tmp_path):
    catalog = _build_fixture_catalog(tmp_path / "catalog.sqlite")
    out = tmp_path / "warehouse"
    cli.prepare(catalog, out, as_of_iso=_FIXTURE_AS_OF)
    return catalog, out


def test_status_is_read_only_and_rejects_unsafe_paths(tmp_path):
    out = tmp_path / "absent"
    assert checkpoints.status(out) == {"status": "absent"}
    assert not out.exists()
    with pytest.raises(checkpoints.StageError):
        checkpoints.status(Path(__file__).parent)
    out.mkdir()
    side = out / (checkpoints.WAREHOUSE + "-wal")
    side.write_bytes(b"preserve")
    with pytest.raises(checkpoints.StageError), checkpoints.writer(out, create=True):
        pytest.fail("Orphan journal must never be overwritten")
    assert side.read_bytes() == b"preserve"


def test_prepare_preserves_previous_state_and_fails_on_changed_snapshot(
    prepared, capsys
):
    catalog, out = prepared
    with checkpoints.writer(out) as (db, conn):
        with pytest.raises(checkpoints.StageError), checkpoints.writer(out):
            pytest.fail("Concurrent writers must be refused")
        with conn:
            conn.execute(
                "INSERT INTO spend_ledger VALUES('keep', 'day', 'task', 'model', 1, 0, 'reserved', 'now')"
            )
            conn.execute("INSERT INTO run_metadata VALUES('other','{}','now')")
            conn.execute(
                "INSERT OR REPLACE INTO atom_semantics(atom_id,model_version,embedding_f32) SELECT atom_id,'fixture',? FROM market_atoms LIMIT 1",
                (b"fake",),
            )
    before = db.read_bytes()
    assert cli.main(["status", "--out-dir", str(out)]) == 0
    shown = json.loads(capsys.readouterr().out)
    assert shown["counts"]["atoms"] > 0 and shown["counts"]["standalone"] > 0
    assert shown["counts"]["embedding_rows"] == 1
    assert shown["counts"]["ledger"] == {"reserved": 1}
    assert db.read_bytes() == before
    result = cli.run_all(catalog, out, as_of_iso=_FIXTURE_AS_OF, resume=True)
    assert result["atomize"]["status"] == "existing"
    assert all(result[name]["status"] == "pending_grades" for name in cli._BENCHMARKS)
    assert result["staged_batches"]["status"] == "pending_benchmark"
    with pytest.raises(checkpoints.StageError):
        cli.prepare(catalog, out, as_of_iso="2026-06-16T00:00:00+00:00")
    with checkpoints.writer(out) as (_, conn):
        assert conn.execute("SELECT 1 FROM run_metadata WHERE key='other'").fetchone()
        assert (
            conn.execute(
                "SELECT embedding_f32 FROM atom_semantics WHERE model_version='fixture'"
            ).fetchone()[0]
            == b"fake"
        )
        assert (
            conn.execute(
                "SELECT status FROM spend_ledger WHERE call_id='keep'"
            ).fetchone()[0]
            == "reserved"
        )


def test_resume_checks_inputs_and_never_replays_an_interruption(prepared):
    _, out = prepared
    calls = []
    with checkpoints.writer(out) as (_, conn):

        def attempt():
            calls.append(1)
            if len(calls) == 1:
                raise ValueError("sensitive contents")
            return {"status": "ok", "n": len(calls)}

        def run():
            return checkpoints.stage(
                conn,
                "example",
                attempt,
                resume=True,
                resume_key=checkpoints.benchmark_signature(conn),
            )

        with pytest.raises(ValueError):
            run()
        assert checkpoints.receipt(conn, "example")["state"] == "interrupted"
        assert "sensitive" not in str(checkpoints.receipt(conn, "example"))
        assert run()["n"] == run()["n"] == 2
        with conn:
            conn.execute(
                "UPDATE market_atoms SET raw_title='changed' WHERE is_sealed_eval=0"
            )
        assert run()["n"] == 3


def test_provider_commands_require_explicit_consent_and_use_same_ledger(
    prepared, monkeypatch, capsys
):
    _, out = prepared
    seen = []
    monkeypatch.setattr(gemini_adapter, "GeminiAdapter", lambda ledger: ledger)

    async def extract(conn, adapter, **kwargs):
        assert not conn.in_transaction
        seen.append(
            (
                adapter.run_id,
                kwargs["resume"],
                kwargs["pilot_only"],
                kwargs["embeddings_only"],
            )
        )
        if not kwargs["resume"]:
            raise RuntimeError("sensitive details")
        return {"status": "pilot_complete", "private": "sensitive details"}

    monkeypatch.setattr(semantics, "extract_semantics", extract)
    args = [
        "extract-semantics",
        "--out-dir",
        str(out),
        "--run-id",
        "stable",
        "--pilot-only",
    ]
    assert cli.main(args) == 1
    with pytest.raises(SystemExit):
        cli.main([*args, "--pai"])
    assert (
        cli.main(
            ["verify-combos", "--out-dir", str(out), "--paid", "--run-id", "stable"]
        )
        == 1
    )
    assert seen == []
    assert cli.main([*args, "--paid"]) == 1
    assert cli.main([*args, "--paid", "--resume"]) == 0
    assert cli.main([*args[:-1], "--paid", "--resume", "--embeddings-only"]) == 0
    assert seen == [
        ("stable", False, True, False),
        ("stable", True, True, False),
        ("stable", True, False, True),
    ]
    assert checkpoints.status(out)["stages"]["pilot"]["attempts"] == 2
    assert "sensitive" not in str(capsys.readouterr())


def test_verify_shortlist_keeps_the_cap(prepared, monkeypatch):
    _, out = prepared
    calls = []
    monkeypatch.setattr(gemini_adapter, "GeminiAdapter", lambda ledger: ledger)
    monkeypatch.setattr(
        semantics, "semantic_status", lambda conn: {"status": "complete"}
    )

    async def verify(path, candidates, *, adapter, limit, resume):
        calls.append((path, candidates, adapter.run_id, limit, resume))
        return {"verified": 1}

    monkeypatch.setitem(
        sys.modules,
        "tools.research_loop.combo_verification",
        SimpleNamespace(verify_combinations=verify),
    )
    monkeypatch.setitem(
        sys.modules,
        "tools.research_loop.combo_engine",
        SimpleNamespace(semantic_shortlist=lambda path, limit: [limit]),
    )
    assert (
        cli.main(
            [
                "verify-combos",
                "--out-dir",
                str(out),
                "--paid",
                "--run-id",
                "stable",
                "--resume",
            ]
        )
        == 0
    )
    assert calls == [(out / checkpoints.WAREHOUSE, [300], "stable", 300, True)]


def test_freeze_evaluate_require_explicit_private_inputs(prepared, monkeypatch, capsys):
    _, out = prepared
    args = ["--out-dir", str(out), "--batch", "2"]
    calls = []

    def freeze(db, out_dir, *, batch, plan_path):
        calls.append((batch, plan_path))
        return {"private": "sensitive"}

    def evaluate(db, *, batch, grades_path):
        calls.append((batch, grades_path))
        return {"private": "sensitive"}

    monkeypatch.setitem(
        sys.modules,
        "tools.research_loop.prospective",
        SimpleNamespace(freeze_batch=freeze, evaluate_batch=evaluate),
    )
    with pytest.raises(SystemExit):
        cli.main(["evaluate", *args])
    plan = out / "plan"
    grades = out / "grades"
    assert cli.main(["freeze-batch", *args, "--plan", str(plan)]) == 1
    assert not calls
    plan.touch()
    grades.touch()
    assert cli.main(["freeze-batch", *args, "--plan", str(plan)]) == 0
    assert cli.main(["evaluate", *args, "--grades", str(grades)]) == 0
    assert calls == [(2, plan), (2, grades)]
    assert "sensitive" not in str(capsys.readouterr())


def test_sources_are_explicit_and_never_replace_grades(prepared, monkeypatch):
    catalog, out = prepared
    source = out / "source.json"
    source.write_text('{"rows":[]}')
    config = out / "sources.json"
    config.write_text(json.dumps({"answers_export": source.name}))
    calls = []

    def load(db, catalog, *, sources_config, founder_id):
        assert sources_config["answers_export"] == source
        assert all(
            path == source or not path.exists() for path in sources_config.values()
        )
        calls.append(db)
        return {}

    monkeypatch.setattr(cli, "reconcile_all_grades", load)
    result = cli.prepare(catalog, out, as_of_iso=_FIXTURE_AS_OF, sources=config)
    assert calls == [out / checkpoints.WAREHOUSE]
    assert result["reconcile"] == {"status": "pending_grades"}
    with checkpoints.writer(out) as (_, conn), conn:
        conn.execute(
            """INSERT INTO unified_judgments(judgment_uid,grader_id,is_founder,surface,slate_id,population_regime,
            judgment_type,target_kind,item_key,atom_ids_json,raw_grade,canonical_grade,story_cluster_id,source_file)
            VALUES('fixture','fixture',0,'label_claim','fixture','fixture','claim_truth_excluded',
            'claim','fixture','[]','false','false','fixture','fixture')"""
        )
    cli.prepare(catalog, out, as_of_iso=_FIXTURE_AS_OF, sources=config)
    assert calls == [out / checkpoints.WAREHOUSE] * 2
    assert checkpoints.status(out)["counts"]["unified_judgments"] == 1


def test_benchmark_resume_is_grader_specific_and_empty_pool_is_pending(
    prepared, monkeypatch, capsys
):
    from tools.research_loop import eval_harness, single_engine

    _, out = prepared
    grader_file = out / "grader"
    calls = []

    def load(conn, *, include_sealed, grader_id):
        assert not include_sealed
        assert grader_id == grader_file.read_text()
        return {"items": [object()]}

    def score(db, *, include_sealed, save_to_db, grader_id):
        assert save_to_db and not include_sealed
        calls.append(grader_id)
        return {"status": "ok"}

    monkeypatch.setattr(single_engine, "load_training_dataset", load)
    monkeypatch.setattr(eval_harness, "run_single_cv_benchmark", score)
    monkeypatch.setattr(
        eval_harness,
        "run_characterized_pool_cv_benchmark",
        lambda *a, **kw: {"status": "insufficient_data"},
    )
    args = [
        "evaluate",
        "--out-dir",
        str(out),
        "--grader-file",
        str(grader_file),
        "--resume",
        "--benchmark",
    ]
    for name in ("private-a", "private-a", "private-b"):
        grader_file.write_text(name)
        assert cli.main([*args, "single_cv"]) == 0
    assert calls == ["private-a", "private-b"]
    assert cli.main([*args, "characterized_pool_cv"]) == 0
    shown = capsys.readouterr().out
    assert "private-" not in shown and "pending_characterized_pool" in shown


def test_proposal_retains_verified_controls_after_rank_cut(prepared, monkeypatch):
    from tools.research_loop import combo_engine, combo_verification, stage_batches

    _, out = prepared
    candidates = [
        SimpleNamespace(generator="G1"),
        SimpleNamespace(generator="G2"),
        SimpleNamespace(generator="matched_random_control"),
    ]

    def propose(db, folder, **kwargs):
        assert kwargs["require_verified"]
        assert kwargs["control_combo_candidates"] == candidates[-1:]
        assert kwargs["combo_candidates"] == candidates[:1]
        return {"batch_1": {"count": 1}, "batch_2": {"count": 1}}

    monkeypatch.setattr(
        semantics, "semantic_status", lambda conn: {"status": "complete"}
    )
    monkeypatch.setattr(
        combo_engine, "semantic_shortlist", lambda db, limit: candidates
    )
    monkeypatch.setattr(
        combo_verification, "verified_combinations", lambda db, rows: rows
    )
    monkeypatch.setattr(stage_batches, "stage_batches_1_and_2", propose)
    monkeypatch.setattr(cli, "_rank", lambda conn, grader_id: {})
    with checkpoints.writer(out) as (db, conn):
        report = cli._propose(
            db, conn, top_k_combos=1, max_combo_candidates=300, grader_id=None
        )
    assert report["status"] == "partial_proposal"


def _grow_catalog(catalog, prefix, count, *, offset=0, group=None):
    """Distinct artificial story fixtures, with deliberately sortable venue keys."""
    import sqlite3
    from contextlib import closing

    def word(i):
        return "".join(chr(97 + (i // power) % 26) for power in (1, 26, 676))

    with closing(sqlite3.connect(catalog)) as conn, conn:
        for i in range(count):
            mid = 100 + i + offset
            conn.execute(
                """INSERT INTO markets VALUES(?, 'fixture', ?, ?, 'weather','weather','binary',?,
                   'true',0,'open','2027-07-15T00:00:00+00:00',?,100,?)""",
                (
                    mid,
                    f"{prefix}{i}",
                    f"Will plant {word(i)} bloom?",
                    group,
                    _FIXTURE_AS_OF,
                    _FIXTURE_AS_OF,
                ),
            )
            conn.executemany(
                "INSERT INTO outcomes VALUES(?,?,?,?,0.5,?,NULL,NULL)",
                [
                    (mid, 2 * mid + j, f"choice-{j}", label, _FIXTURE_AS_OF)
                    for j, label in enumerate(["yes", "no"])
                ],
            )


def _assignments(warehouse, prefix):
    import sqlite3
    from contextlib import closing

    with closing(sqlite3.connect(warehouse.as_uri() + "?mode=ro", uri=True)) as conn:
        rows = conn.execute(
            """SELECT external_id,story_cluster_id,cv_fold,is_sealed_eval FROM market_atoms
          WHERE source='fixture' AND external_id LIKE ?""",
            (prefix + "%",),
        )
        return {
            external_id[1:]: (cid, fold, sealed)
            for external_id, cid, fold, sealed in rows
        }


def test_thousand_earlier_twins_inherit_original_splits_and_paid_lock(
    tmp_path, monkeypatch
):
    from tools.research_loop.atomize import atomize_catalog

    first, second = tmp_path / "first", tmp_path / "second"
    catalog = _build_fixture_catalog(tmp_path / "first_catalog")
    _grow_catalog(catalog, "z", 1000)
    cli.prepare(catalog, first, as_of_iso=_FIXTURE_AS_OF)
    prior = first / checkpoints.WAREHOUSE
    before = _assignments(prior, "z")
    assert len({r[0] for r in before.values()}) == 1000
    assert {r[2] for r in before.values()} == {0, 1}
    # Original anchor-only splitting would silently move held-out stories.
    from tools.research_loop.atomize import _cluster_split
    from tools.research_loop.schema import sha256_text

    rerolled = {
        k: _cluster_split("cl_" + sha256_text("bin:fixture:a" + k)[:12]) for k in before
    }
    assert sum(old[2] == 1 and rerolled[k][1] == 0 for k, old in before.items()) == 125
    assert sum(old[2] == 0 and rerolled[k][1] == 1 for k, old in before.items()) == 145
    assert sum(old[1:] != rerolled[k] for k, old in before.items()) == 829
    unchanged = prior.read_bytes()
    nxt = _build_fixture_catalog(tmp_path / "next_catalog")
    _grow_catalog(nxt, "z", 1000)
    _grow_catalog(nxt, "a", 1000, offset=1000)
    assert (
        cli.main(
            [
                "prepare",
                "--out-dir",
                str(second),
                "--catalog",
                str(nxt),
                "--as-of",
                _FIXTURE_AS_OF,
                "--prior-warehouse",
                str(prior),
            ]
        )
        == 0
    )
    warehouse = second / checkpoints.WAREHOUSE
    assert _assignments(warehouse, "a") == _assignments(warehouse, "z") == before
    with pytest.raises(ValueError, match="Immutable inventory"):
        atomize_catalog(nxt, prior, as_of_iso=_FIXTURE_AS_OF)
    assert prior.read_bytes() == unchanged
    monkeypatch.setattr(
        gemini_adapter,
        "GeminiAdapter",
        lambda *a: pytest.fail("Must not reset spend via a new snapshot"),
    )
    assert (
        cli.main(
            [
                "extract-semantics",
                "--out-dir",
                str(second),
                "--paid",
                "--run-id",
                "child",
            ]
        )
        == 1
    )

    # Stories that disappear and return under a new venue key also keep their split.
    sparse = _build_fixture_catalog(tmp_path / "sparse_catalog")
    interim = tmp_path / "interim"
    atomize_catalog(
        sparse, interim, as_of_iso=_FIXTURE_AS_OF, prior_warehouse=warehouse
    )
    _grow_catalog(sparse, "b", 5)
    final = tmp_path / "final"
    atomize_catalog(sparse, final, as_of_iso=_FIXTURE_AS_OF, prior_warehouse=interim)
    assert _assignments(final, "b") == {str(i): before[str(i)] for i in range(5)}


@pytest.mark.parametrize("bridge_vault", [True, False])
def test_persistent_bridge_rejected_before_warehouse_writes(tmp_path, bridge_vault):
    import sqlite3
    from contextlib import closing

    from tools.research_loop.atomize import atomize_catalog

    catalog = _build_fixture_catalog(tmp_path / "root_catalog")
    _grow_catalog(catalog, "z", 60)
    prior = tmp_path / "prior"
    atomize_catalog(catalog, prior, as_of_iso=_FIXTURE_AS_OF)
    assignments = _assignments(prior, "z")
    left = next(k for k, (_, fold, _) in assignments.items() if fold == 0)
    right = next(
        k
        for k, (_, fold, _) in assignments.items()
        if fold == (None if bridge_vault else 1)
    )
    with closing(sqlite3.connect(catalog)) as conn, conn:
        conn.execute(
            "UPDATE markets SET group_id='bridge' WHERE market_external_id IN (?,?)",
            ("z" + left, "z" + right),
        )
    new = tmp_path / "child"
    with pytest.raises(ValueError, match="incompatible previous splits"):
        atomize_catalog(catalog, new, as_of_iso=_FIXTURE_AS_OF, prior_warehouse=prior)
    assert not new.exists()
    assert _assignments(prior, "z") == assignments


def test_cold_preview_uses_no_learned_fits_or_vault_ingredients(prepared, monkeypatch):
    from tools.research_loop import single_engine, stage_batches
    from tools.research_loop.split_guard import excluded_stories

    _, out = prepared

    def check(db, path, *, single_rankings, combo_candidates, fixed_baseline):
        assert set(single_rankings) == {"B0_Random", "B1_Discover_Incumbent"}
        assert not combo_candidates and fixed_baseline
        assert single_rankings["B0_Random"]
        assert all(
            row["story_cluster_id"] not in excluded
            for ranking in single_rankings.values()
            for row in ranking
        )
        return {"batch_1": {"count": 0, "status": "underfilled"}}

    with checkpoints.writer(out) as (_, conn):
        excluded = excluded_stories(conn)
    monkeypatch.setattr(
        single_engine,
        "load_training_dataset",
        lambda *a, **kw: pytest.fail("Cold preview must not fit on grades"),
    )
    monkeypatch.setattr(stage_batches, "stage_batches_1_and_2", check)
    assert cli.main(["propose-baseline", "--out-dir", str(out)]) == 0


def test_development_panel_never_routes_to_catalog_verifier(prepared, monkeypatch):
    from tools.research_loop import combo_engine, combo_verification

    _, out = prepared
    calls = []

    async def panel(conn, adapter, *, size, resume, **kwargs):
        calls.append(("extract", size, adapter.run_id))
        return {"status": "complete"}

    async def verify(path, candidates, *, adapter, limit, resume, development_panel):
        calls.append(("verify", limit, development_panel, adapter.run_id))
        return {"verified": len(candidates)}

    monkeypatch.setattr(gemini_adapter, "GeminiAdapter", lambda ledger: ledger)
    monkeypatch.setattr(semantics, "extract_development_panel", panel, raising=False)
    monkeypatch.setattr(
        combo_engine, "semantic_shortlist", lambda path, **kw: [kw["development_panel"]]
    )
    monkeypatch.setattr(combo_verification, "verify_combinations", verify)
    args = [
        "--out-dir",
        str(out),
        "--paid",
        "--resume",
        "--development-panel",
        "512",
        "--run-id",
        "panel",
    ]
    assert cli.main(["verify-combos", *args]) == 1
    assert cli.main(["extract-semantics", *args]) == 0
    assert cli.main(["verify-combos", *args[:-1], "wrong"]) == 1
    assert cli.main(["verify-combos", *args]) == 0
    assert calls == [("extract", 512, "panel"), ("verify", 100, 512, "panel")]
    states = checkpoints.status(out)["stages"]
    assert "verify-panel-512" in states and "verify-combos" not in states


def test_registry_covers_aliases_field_legs_and_canonical_wording(tmp_path):
    import sqlite3
    from contextlib import closing

    from tools.research_loop.atomize import atomize_catalog

    root = _build_fixture_catalog(tmp_path / "original")
    _grow_catalog(root, "a", 2)
    with closing(sqlite3.connect(root)) as conn, conn:
        conn.execute(
            "UPDATE markets SET market_title='Will prism/start?' WHERE market_external_id='a0'"
        )
        conn.execute(
            "UPDATE markets SET market_title='Can Taylor Swift return?' WHERE market_external_id='a1'"
        )
    prior = tmp_path / "prior"
    atomize_catalog(root, prior, as_of_iso=_FIXTURE_AS_OF)
    before = _assignments(prior, "a")
    with closing(sqlite3.connect(prior)) as conn:
        # A matching field leg also binds its parent and all sibling legs.
        assert conn.execute("""SELECT DISTINCT story_cluster_id FROM market_atoms
        WHERE market_id IN (12,15)""").fetchall() == [(before["1"][0],)]
    nxt = _build_fixture_catalog(tmp_path / "later")
    _grow_catalog(nxt, "b", 2)
    with closing(sqlite3.connect(nxt)) as conn, conn:
        conn.execute(
            "UPDATE markets SET market_title='Will prism start?' WHERE market_external_id='b0'"
        )
        conn.execute(
            "UPDATE markets SET market_title='Is Swift announcing a concert?' WHERE market_external_id='b1'"
        )
    child = tmp_path / "child"
    atomize_catalog(nxt, child, as_of_iso=_FIXTURE_AS_OF, prior_warehouse=prior)
    assert _assignments(child, "b") == before

    # Damaging even an absent ancestor receipt must block a new import.
    with closing(sqlite3.connect(child)) as conn, conn:
        conn.execute(
            "DELETE FROM story_membership WHERE identity_digest=(SELECT min(identity_digest) FROM story_membership)"
        )
    with pytest.raises(checkpoints.StageError, match="invalid predecessor"):
        atomize_catalog(
            nxt, tmp_path / "refused", as_of_iso=_FIXTURE_AS_OF, prior_warehouse=child
        )
