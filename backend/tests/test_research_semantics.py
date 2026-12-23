"""Tier 1 invariants using invented fixtures and offline transport only."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from tools.research_loop.gemini_adapter import (
    ORDINAL_0_4_FIELDS,
    GeminiAdapter,
    GeminiAdapterError,
    SpendCapExceeded,
    SpendLedger,
    UnconfirmedRequest,
    pack_embedding_f32,
    verify_repeatability_200,
)
from tools.research_loop.schema import init_warehouse
from tools.research_loop.semantics import extract_semantics, semantic_status


@pytest.fixture
def catalog(tmp_path):
    conn = init_warehouse(tmp_path / "warehouse.db")
    conn.execute(
        "INSERT INTO catalog_snapshots VALUES('test','midyear','fixture',210,210,NULL)"
    )
    for i in range(210):
        leg = i >= 206
        title = f"Fixture {i}"
        prop = f"{title} — Field" if leg and i != 209 else title
        conn.execute(
            """INSERT INTO market_atoms(
                atom_id,snapshot_id,source,external_id,atom_kind,raw_title,canonical_proposition,
                book_valid,taste_valid,story_cluster_id,entailment_group_id,twin_equivalence_id,
                is_sealed_eval,cv_fold,p_market,days_to_resolution,rules_text
            ) VALUES(?,'test',?,?,?,?,?,?,?,?,?,?,?,?,?,30,'NEVER SEND')""",
            (
                str(i),
                f"source{i % 2}",
                str(i),
                "field_outcome_leg"
                if leg
                else "field_market"
                if i % 3
                else "binary_market",
                title,
                prop,
                i != 204,
                i != 205,
                f"s{i}",
                f"e{i}",
                f"t{i}",
                i == 203,
                None if i == 203 else i % 5,
                0.001 if i == 208 else 0.3,
            ),
        )
    conn.commit()
    yield conn
    conn.close()


def test_gate_requires_both_metrics_and_full_coverage():
    baseline = [
        {
            "atom_id": i,
            "stakes_0_4": i % 5,
            "familiarity_0_4": 3,
            "unaided_prior_pct": i % 50,
        }
        for i in range(200)
    ]
    repeat = [{**r, "unaided_prior_pct": r["unaided_prior_pct"] + 50} for r in baseline]
    repeat[0]["stakes_0_4"] = None
    gate = verify_repeatability_200(baseline, repeat)
    assert not gate["admitted_fields"]
    assert gate["fields"]["unaided_prior_pct"]["spearman_rho"] == pytest.approx(1)
    assert gate["fields"]["unaided_prior_pct"]["qwk"] < 0.70
    assert gate["fields"]["stakes_0_4"]["n_pairs"] == 199
    with pytest.raises(ValueError):
        verify_repeatability_200(baseline, [repeat[1], *repeat[1:]])


def test_ledger_caps_persist_across_restarts_and_connections(tmp_path):
    path = tmp_path / "ledger.db"
    ledger = SpendLedger(path, run_id="persistent", per_run_cap_usd=0.0001)
    call = ledger.reserve("test", "fixture", 90)
    other = SpendLedger(path, run_id="persistent", per_run_cap_usd=0.0001)
    with pytest.raises(SpendCapExceeded, match="Run"):
        other.reserve("test", "fixture", 11)
    ledger.settle(call, 76)
    with pytest.raises(GeminiAdapterError):
        ledger.settle(call, 0)
    with pytest.raises(SpendCapExceeded, match="Daily"):
        SpendLedger(path, daily_cap_usd=0.00008).reserve("test", "fixture", 5)
    with pytest.raises(SpendCapExceeded, match="cumulative"):
        SpendLedger(path, cumulative_cap_usd=0.0001).reserve("test", "fixture", 24)
    assert other.cumulative_total_micros() == 76
    ledger.close()
    other.close()


def _decision_response(request):
    payload = json.loads(request.content)
    assert request.url.path.endswith("/decisions") and not request.url.query
    assert "NEVER SEND" not in payload["input"]
    answers = {}
    for key, question in payload["questions"].items():
        labels = list(question["criteria"])
        p = [0.9, 0.1] + [0.0] * (len(labels) - 2)
        answers[key] = {
            "type": "choice",
            "choice": labels[0],
            "confidence": p[0],
            "probabilities": dict(zip(labels, p)),
        }
    return httpx.Response(
        200,
        json={
            "answers": answers,
            "usage": {"total_input_tokens": 10, "total_output_tokens": 3},
        },
    )


@pytest.mark.asyncio
async def test_duplicate_paid_request_replays_across_restart(catalog):
    transport = httpx.MockTransport(_decision_response)
    adapter = GeminiAdapter(SpendLedger(catalog), api_key="fake", transport=transport)
    a = await adapter.extract_traits("Fixture")
    b = await GeminiAdapter(
        SpendLedger(catalog), api_key="", transport=transport
    ).extract_traits("Fixture")
    assert a == b
    assert a["curiosity_0_4"] == pytest.approx(0.1)
    assert a["unaided_prior_pct"] == pytest.approx(2.5)
    await adapter.extract_traits("Fixture", replica="b")
    assert catalog.execute("SELECT count(*) FROM spend_ledger").fetchone()[0] == 2


@pytest.mark.asyncio
async def test_ambiguous_transport_holds_reservation_and_never_retries(catalog):
    calls = []

    def failure(request):
        calls.append(1)
        raise httpx.ReadTimeout("test")

    adapter = GeminiAdapter(
        SpendLedger(catalog), api_key="fake", transport=httpx.MockTransport(failure)
    )
    with pytest.raises(GeminiAdapterError, match="held"):
        await adapter.extract_traits("Fixture")
    with pytest.raises(UnconfirmedRequest, match="Unconfirmed"):
        await adapter.extract_traits("Fixture")
    assert len(calls) == 1
    assert adapter.ledger.cumulative_total_micros() > 0


class _Offline:
    def __init__(self):
        self.requests = set()

    async def extract_traits(self, title, *, replica):
        assert (title, replica) not in self.requests
        self.requests.add((title, replica))
        i = int(title.split()[1])
        return {
            **{k: i % 5 for k in ORDINAL_0_4_FIELDS},
            "unaided_prior_pct": i % 101,
            "stakes_0_4": i % 5 if replica == "a" else 4 - i % 5,
        }

    async def embed_atoms_batch(self, titles):
        for t in titles:
            assert (t, "embed") not in self.requests
            self.requests.add((t, "embed"))
        return [pack_embedding_f32([1] * 768)] * len(titles)

    async def extract_slots(self, titles):
        assert len({int(t.split()[1]) % 5 for t in titles}) == 1
        return [
            {"life_domain": "science", "primary_entity": title, "polarity": 1}
            for title in titles
        ]


@pytest.mark.asyncio
async def test_resume_pilot_blind_extraction_and_atomic_publication(catalog):
    adapter = _Offline()
    assert semantic_status(catalog)["status"] == "not_started"
    gate = await extract_semantics(catalog, adapter, pilot_only=True)
    assert gate["n_shared"] == 200 and gate["status"] == "pilot_complete"
    assert gate["rejected_fields"] == ["stakes_0_4"]
    assert len(adapter.requests) == 400
    assert ("Fixture 203", "a") not in adapter.requests
    assert any("Field" in title for title, _ in adapter.requests)
    partial = await extract_semantics(catalog, adapter, resume=True, max_atoms=8)
    assert partial["status"] == "partial" and partial["embeddings_done"] == 8
    assert catalog.execute("SELECT count(*) FROM atom_semantics").fetchone()[0] == 0
    dense = await extract_semantics(catalog, adapter, resume=True, embeddings_only=True)
    assert dense["embeddings_complete"] and dense["status"] == "partial"
    assert catalog.execute(
        "SELECT count(*),count(curiosity_score) FROM atom_semantics"
    ).fetchone()[:] == (205, 0)
    final = await extract_semantics(catalog, adapter, resume=True)
    assert final["status"] == "complete"
    assert not any(t == "Fixture 203" for t, _ in adapter.requests)
    assert (
        catalog.execute("""SELECT count(*),count(stakes_score),count(curiosity_score),
                             count(embedding_f32),count(unaided_prior_p)
                             FROM atom_semantics WHERE model_version LIKE 'tier1:%'""").fetchone()[
            :
        ]
        == (205, 0, 205, 205, 205)
    )
    assert (
        catalog.execute(
            "SELECT unaided_prior_p FROM atom_semantics WHERE atom_id='42'"
        ).fetchone()[0]
        == 0.42
    )
    assert final == await extract_semantics(catalog, adapter, resume=True)
    assert (
        "gemini-3.1-flash-lite"
        in catalog.execute(
            "SELECT model_version FROM atom_semantics LIMIT 1"
        ).fetchone()[0]
    )
    catalog.execute(
        "UPDATE market_atoms SET canonical_proposition='Changed' WHERE atom_id='0'"
    )
    catalog.commit()
    with pytest.raises(ValueError, match="changed"):
        await extract_semantics(catalog, adapter, resume=True)


@pytest.mark.asyncio
async def test_split_violation_rejected_before_calls(catalog):
    catalog.execute("UPDATE market_atoms SET story_cluster_id='s0' WHERE atom_id='203'")
    catalog.commit()
    adapter = _Offline()
    with pytest.raises(ValueError, match="crosses split"):
        await extract_semantics(catalog, adapter)
    assert not adapter.requests


@pytest.mark.asyncio
async def test_tier2_abstains_without_grounding_and_skips_coincidences(catalog):
    adapter = GeminiAdapter(
        SpendLedger(catalog),
        api_key="fake",
        transport=httpx.MockTransport(_decision_response),
    )
    combo = {
        "titles": ["A", "B"],
        "combo_id": "NEVER SEND",
        "bridge_reason": "Common event",
    }
    missing, numerical, grounded = await adapter.verify_shortlist_combinations(
        [
            combo,
            dict(combo, generator="G5a_yardstick"),
            dict(combo, evidence=["A", "B"]),
        ]
    )
    assert [missing["status"], numerical["status"], grounded["status"]] == [
        "abstain",
        "coincidence",
        "verified",
    ]
    assert catalog.execute("SELECT count(*) FROM spend_ledger").fetchone()[0] == 1
    with pytest.raises(ValueError):
        await adapter.verify_shortlist_combinations([combo] * 301)


def test_concurrent_ledger_refreshes_local_and_external_totals(catalog):
    path = catalog.execute("PRAGMA database_list").fetchone()[2]
    first = SpendLedger(catalog, run_id="shared", per_run_cap_usd=0.0001)
    second = SpendLedger(catalog, run_id="shared", per_run_cap_usd=0.0001)
    external = SpendLedger(path, run_id="shared", per_run_cap_usd=0.0001)
    first.settle(first.reserve("tiny", "model", 20), 10)
    second.reserve("tiny", "model", 40)
    with pytest.raises(SpendCapExceeded, match="Run"):
        first.reserve("tiny", "model", 51)
    external.reserve("tiny", "model", 50)
    with pytest.raises(SpendCapExceeded, match="Run"):
        second.reserve("tiny", "model", 1)
    assert first.cumulative_total_micros() == 100
    external.close()


@pytest.mark.asyncio
async def test_rate_limit_retry_reserves_each_attempt_once(catalog, monkeypatch):
    from types import SimpleNamespace

    from tools.research_loop import gemini_adapter

    calls = []
    clock = [0.0]

    async def sleep(seconds):
        clock[0] += seconds

    monkeypatch.setattr(
        gemini_adapter, "time", SimpleNamespace(monotonic=lambda: clock[0])
    )
    monkeypatch.setattr(gemini_adapter, "asyncio", SimpleNamespace(sleep=sleep))

    def limited(request):
        calls.append(1)
        if len(calls) == 1:
            return httpx.Response(429, headers={"Retry-After": "2"})
        return _decision_response(request)

    adapter = GeminiAdapter(
        SpendLedger(catalog), api_key="fake", transport=httpx.MockTransport(limited)
    )
    await adapter.extract_traits("Fixture")
    assert len(calls) == 2
    assert clock[0] >= 2.0
    assert [
        row[0]
        for row in catalog.execute("SELECT status FROM spend_ledger ORDER BY rowid")
    ] == ["failed", "settled"]


@pytest.mark.asyncio
async def test_changed_resume_limit_cannot_split_an_uncertain_request(catalog):
    class Interrupted(_Offline):
        async def embed_atoms_batch(self, titles):
            raise GeminiAdapterError("Uncertain")

    adapter = Interrupted()
    with pytest.raises(GeminiAdapterError):
        await extract_semantics(catalog, adapter, max_atoms=8, concurrency=1)
    with pytest.raises(ValueError, match="frozen request"):
        await extract_semantics(
            catalog, adapter, resume=True, max_atoms=4, concurrency=1
        )


def test_new_snapshot_cannot_reset_cost_history(catalog):
    ledger = SpendLedger(catalog)
    catalog.execute(
        "INSERT INTO run_metadata VALUES('prior_snapshot_id','fixture','midyear')"
    )
    catalog.commit()
    with pytest.raises(SpendCapExceeded, match="read-only"):
        ledger.reserve("test", "model", 20)


@pytest.mark.asyncio
async def test_prior_ungrouped_pilot_archived_and_revalidated(catalog):
    adapter = _Offline()
    await extract_semantics(catalog, adapter, pilot_only=True)
    state = json.loads(
        catalog.execute(
            "SELECT value_json FROM run_metadata WHERE key='tier1'"
        ).fetchone()[0]
    )
    digest = state.pop("pilot_digest")
    title = min(t for t, _ in adapter.requests)
    catalog.execute(
        "UPDATE run_metadata SET value_json=? WHERE key='tier1'", (json.dumps(state),)
    )
    catalog.execute(
        "UPDATE market_atoms SET alias_subject_id='same' WHERE canonical_proposition=? OR is_sealed_eval=1",
        (title,),
    )
    catalog.commit()
    assert semantic_status(catalog)["status"] == "pilot_required"
    result = await extract_semantics(catalog, adapter, pilot_only=True, resume=True)
    assert result["n_shared"] == 200
    assert result["replicas_done"] == 201
    assert len(adapter.requests) == 402
    prior = json.loads(
        catalog.execute(
            "SELECT value_json FROM run_metadata WHERE key LIKE 'tier1_prior_%'"
        ).fetchone()[0]
    )
    assert state == prior
    current = json.loads(
        catalog.execute(
            "SELECT value_json FROM run_metadata WHERE key='tier1'"
        ).fetchone()[0]
    )
    assert current["catalog_hash"] == state["catalog_hash"]
    assert current["pilot_digest"] != digest


@pytest.mark.asyncio
async def test_slots_bind_by_index_and_reject_invented_grounding(catalog):
    def answer(request):
        payload = json.loads(request.content)
        assert request.url.path.endswith("gemini-3.1-flash-lite:generateContent")
        assert payload["generationConfig"]["thinkingConfig"] == {
            "thinkingLevel": "minimal"
        }
        assert "NEVER SEND" not in json.dumps(payload)
        schema = payload["generationConfig"]["responseSchema"]["items"]
        template = dict.fromkeys(schema["required"])
        data = [
            dict(
                template,
                index=1,
                primary_entity="Invented",
                geo_anchor="LA",
                polarity=1,
                life_domain="sports",
                predicate_family="match",
                salient_number=8,
                salient_unit="usd",
            ),
            dict(
                template,
                index=0,
                primary_entity="Object",
                polarity=1,
                life_domain="economy",
                predicate_family="price",
                salient_number=8,
                salient_unit="usd",
            ),
        ]
        return httpx.Response(
            200,
            json={
                "candidates": [
                    {
                        "finishReason": "STOP",
                        "content": {"parts": [{"text": json.dumps(data)}]},
                    }
                ]
            },
        )

    adapter = GeminiAdapter(
        SpendLedger(catalog), api_key="fake", transport=httpx.MockTransport(answer)
    )
    async with adapter.session():
        grounded, unsupported = await adapter.extract_slots(
            ["Object costs $8", "Player 18"]
        )
    assert grounded["salient_number"] == 8
    assert grounded["primary_entity"] == "Object"
    for key in ("primary_entity", "geo_anchor", "salient_number", "salient_unit"):
        assert unsupported[key] is None


@pytest.mark.asyncio
async def test_measure_matched_panel_without_publishing_partial_traits(catalog):
    from tools.research_loop.semantics import (
        development_rows,
        extract_development_panel,
    )

    for i in range(1000, 1640):
        catalog.execute(
            """INSERT INTO market_atoms(
               atom_id,snapshot_id,source,external_id,atom_kind,raw_title,canonical_proposition,
               book_valid,taste_valid,story_cluster_id,entailment_group_id,twin_equivalence_id,
               is_sealed_eval,cv_fold,p_market,days_to_resolution
            ) VALUES(?,'test','a',?,'binary_market',?,?,1,1,?,?,?,0,?,0.3,5)""",
            (
                str(i),
                str(i),
                f"Fixture {i}",
                f"Fixture {i}",
                f"s{i}",
                f"e{i}",
                f"t{i}",
                i % 5,
            ),
        )
    catalog.commit()
    adapter = _Offline()
    await extract_semantics(catalog, adapter, embeddings_only=True)
    with pytest.raises(ValueError, match="Revalidate"):
        development_rows(catalog)
    panel = await extract_development_panel(catalog, adapter)
    assert panel["matched_pairs"] == 256
    assert panel == await extract_development_panel(catalog, adapter, resume=True)
    assert (
        catalog.execute(
            "SELECT count(familiarity_score) FROM atom_semantics"
        ).fetchone()[0]
        == 0
    )
    rows = development_rows(catalog)
    assert len({r["story_cluster_id"] for r in rows}) == 512
    for a, b in zip(rows[::2], rows[1::2]):
        for key in ("source", "atom_kind", "category", "cv_fold", "panel_pair"):
            assert a[key] == b[key]
        for item in (a, b):
            assert not item["is_sealed_eval"]
            assert item["horizon_bucket"] in {"week", "month"}
            assert item["familiarity_score"] == int(item["atom_id"]) % 5
            assert item["stakes_score"] is None
            assert item["model_version"].startswith("tier1:development-")
    assert (await extract_semantics(catalog, adapter, resume=True))[
        "status"
    ] == "complete"
    catalog.execute(
        "UPDATE run_metadata SET value_json=? WHERE key='tier1_slot_model'",
        (json.dumps("prior-model"),),
    )
    catalog.commit()
    with pytest.raises(ValueError, match="inconsistent"):
        development_rows(catalog)
    with pytest.raises(ValueError, match="inconsistent"):
        await extract_semantics(catalog, adapter, resume=True)


@pytest.mark.asyncio
async def test_blocked_frame_split_preserves_order_and_cannot_rebill(catalog):
    calls = []

    def blocked(request):
        calls.append(1)
        return httpx.Response(200, json={"promptFeedback": {"blockReason": "SAFETY"}})

    adapter = GeminiAdapter(
        SpendLedger(catalog), api_key="fake", transport=httpx.MockTransport(blocked)
    )
    assert await adapter.extract_slots(["A", "B"]) == [{"_abstained": True}] * 2
    assert await adapter.extract_slots(["A", "B"]) == [{"_abstained": True}] * 2
    assert len(calls) == 3


@pytest.mark.asyncio
async def test_relation_specific_checks_leave_threshold_intact(catalog, monkeypatch):
    adapter = GeminiAdapter(SpendLedger(catalog), api_key="fake")
    confidence = iter([0.799, 0.8])

    async def decide(text, questions, *args):
        assert "threshold and unit" in questions["status"]["instructions"]
        assert (
            "only numerical coincidence"
            not in questions["status"]["criteria"]["abstain"]
        )
        return {"status": {"choice": "verified", "confidence": next(confidence)}}

    monkeypatch.setattr(adapter, "_decide", decide)
    row = dict(
        combo_id="sample",
        generator="G4_numeric_rhyme",
        titles=["A", "B"],
        bridge_reason="test",
        evidence=["A", "B"],
    )
    results = await adapter.verify_shortlist_combinations([row, row])
    assert [r["status"] for r in results] == ["abstain", "verified"]
    assert results[0]["decision_confidence"] == 0.799


@pytest.mark.asyncio
async def test_no_held_alias_or_game_sent_even_after_resuming(catalog):
    catalog.execute(
        "UPDATE market_atoms SET alias_subject_id='linked' WHERE atom_id IN ('1','203')"
    )
    catalog.execute("UPDATE market_atoms SET event_linked=1 WHERE atom_id='2'")
    catalog.commit()
    adapter = _Offline()
    await extract_semantics(catalog, adapter, pilot_only=True)
    result = await extract_semantics(catalog, adapter, resume=True)
    assert result["status"] == "complete" and result["scope_atoms"] == 203
    assert not {t for t, _ in adapter.requests}.intersection(
        {"Fixture 1", "Fixture 2", "Fixture 203"}
    )
    assert not catalog.execute(
        "SELECT 1 FROM atom_semantics WHERE atom_id IN ('1','2','203')"
    ).fetchone()


@pytest.mark.asyncio
async def test_unconfirmed_trait_holds_publication_but_other_titles_progress(catalog):
    class Held(_Offline):
        outstanding = None

        async def extract_traits(self, title, *, replica):
            if len(self.requests) >= 400 and self.outstanding in (None, title):
                self.outstanding = title
                raise UnconfirmedRequest("Held")
            return await super().extract_traits(title, replica=replica)

    adapter = Held()
    await extract_semantics(catalog, adapter, pilot_only=True)
    result = await extract_semantics(catalog, adapter, resume=True, concurrency=1)
    assert result["status"] == "partial" and result["unconfirmed_traits"] == 1
    assert result["traits_done"] == result["unique_titles"] - 1
    assert not catalog.execute(
        "SELECT count(curiosity_score) FROM atom_semantics"
    ).fetchone()[0]
    again = await extract_semantics(catalog, adapter, resume=True)
    assert again["unconfirmed_traits"] == 1
    assert again["traits_done"] == result["traits_done"]


@pytest.mark.asyncio
async def test_scope_coverage_never_counts_titles_from_earlier_splits(catalog):
    await extract_semantics(catalog, _Offline(), pilot_only=True)
    before = semantic_status(catalog, current_scope=True)
    catalog.execute(
        "INSERT INTO tier1_work(key,traits,frame,embedding) VALUES('unrelated','{}','{}',zeroblob(3072))"
    )
    after = semantic_status(catalog, current_scope=True)
    assert after["traits_done"] == before["traits_done"] + 1
    assert after["coverage"] == before["coverage"]
    assert after["coverage"]["traits"] == 200
    assert after["coverage"]["complete"] == 0


@pytest.mark.asyncio
async def test_development_denominator_independent_of_vector_availability(catalog):
    from tools.research_loop.retrieval_audit import study_supply

    adapter = _Offline()
    await extract_semantics(catalog, adapter, pilot_only=True)
    before = study_supply(catalog)
    await extract_semantics(catalog, adapter, resume=True, embeddings_only=True)
    after = study_supply(catalog)
    assert before["development"] == after["development"] == 70
    assert before["with_embedding"] == 0 and after["with_embedding"] == 70
    assert before["usable"] == after["usable"] == 0
