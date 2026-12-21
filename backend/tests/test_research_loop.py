"""Unit & invariant tests for ``tools/research_loop`` discovery and combination engine.

No network access, no paid API calls, no private founder grades. Uses only
invented fixtures with the simulated catalog clock fixed at capture.
"""

from __future__ import annotations

import asyncio
import datetime
from types import SimpleNamespace
import json
import re
import sqlite3
import sys
from pathlib import Path

import httpx
import pytest

_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from tools.research_loop.atomize import atomize_catalog
from tools.research_loop.combo_engine import (
    audit_historical_combos_redundancy,
    compile_combo_card,
    compute_w1_forecast,
    forbidden_pair,
    generate_and_rank_combinations,
)
from tools.research_loop.eval_harness import (
    exact_discordant_permutation_test,
    hajek_ipw_estimate,
)
from tools.research_loop.frame_extractor import populate_atom_semantics
from tools.research_loop.gemini_adapter import (
    GeminiAdapter,
    SpendCapExceeded,
    SpendLedger,
    pack_embedding_f32,
    unpack_embedding_f32,
    verify_repeatability_200,
)
from tools.research_loop.reconcile import decode_grade
from tools.research_loop.gemini_adapter import SLOT_MODEL
from tools.research_loop.semantics import _VERSION
from tools.research_loop.schema import init_warehouse
from tools.research_loop.single_engine import (
    E1_SingleStack,
    MarketItem,
    PairwisePair,
    select_diverse_topk,
)

_FIXTURE_AS_OF = "2026-06-15T12:00:00+00:00"
_FIXTURE_FUTURE = "2027-06-30T00:00:00+00:00"

class CatalogClock(datetime.datetime):
    @classmethod
    def now(cls, tz=None):
        instant = cls.fromisoformat(_FIXTURE_AS_OF)
        return instant.astimezone(tz) if tz else instant.replace(tzinfo=None)


def catalog_time():
    return SimpleNamespace(datetime=CatalogClock, timedelta=datetime.timedelta,
                           timezone=datetime.timezone)


@pytest.fixture(autouse=True)
def _catalog_clock(monkeypatch):
    from tools.research_loop import atomize, stage_batches

    monkeypatch.setattr(atomize, "datetime", catalog_time())
    monkeypatch.setattr(stage_batches, "datetime", CatalogClock)



def _build_fixture_catalog(db_path: Path) -> Path:
    conn = sqlite3.connect(str(db_path))
    conn.executescript(
        """
        CREATE TABLE markets(
            market_id INTEGER PRIMARY KEY,
            source TEXT NOT NULL,
            market_external_id TEXT NOT NULL,
            market_title TEXT NOT NULL,
            category TEXT,
            llm_sport_category TEXT,
            market_type TEXT,
            group_id TEXT,
            mutually_exclusive TEXT,
            event_linked INTEGER NOT NULL,
            status TEXT NOT NULL,
            resolution_date TEXT,
            market_row_revision TEXT,
            volume_24h INTEGER,
            volume_updated_at TEXT
        );
        CREATE TABLE outcomes(
            market_id INTEGER NOT NULL,
            outcome_id INTEGER PRIMARY KEY,
            outcome_external_id TEXT NOT NULL,
            outcome_title TEXT NOT NULL,
            raw_probability REAL,
            outcome_row_revision TEXT,
            is_winner TEXT,
            resolution_source TEXT
        );
        CREATE TABLE coverage(
            as_of_utc TEXT, markets INTEGER, event_linked INTEGER,
            explicit_props INTEGER, outcomes INTEGER
        );
        """
    )

    markets = [
        # Longshot iconic binary (<5%, zero 24h volume) — MUST survive permissive gate
        (1, "kalshi", "KXJETS-27", "Will the Buffalo Bills win the AFC Championship?", "championship", "football", "binary", "g-bills-afc", "true", 0, "open", _FIXTURE_FUTURE, _FIXTURE_AS_OF, 0, _FIXTURE_AS_OF),
        # Civic collision partner: Buffalo snow (cross-domain geo_anchor bridge!)
        (2, "kalshi", "KXBUF-SNOW", "Will it snow in Buffalo on Christmas?", "weather", "weather", "binary", None, "true", 0, "open", _FIXTURE_FUTURE, _FIXTURE_AS_OF, 0, _FIXTURE_AS_OF),
        # Sports hierarchy entailment trap (same team: Bills Super Bowl vs AFC)
        (3, "kalshi", "KXBUFF-SB", "Will the Bills win the Super Bowl?", "championship", "football", "binary", "g-bills-sb", "true", 0, "open", _FIXTURE_FUTURE, _FIXTURE_AS_OF, 10, _FIXTURE_AS_OF),
        # Cross-venue twin of market 1
        (4, "polymarket", "pm-bills-afc", "Will the Buffalo Bills win the AFC Championship?", "championship", "football", "binary", "pm-g-1", "true", 0, "open", _FIXTURE_FUTURE, _FIXTURE_AS_OF, 5, _FIXTURE_AS_OF),
        # Persona crossroads: Anthropic bankrupt (-1) vs #1 AI model (+1)
        (5, "polymarket", "pm-anth-bankrupt", "Will Anthropic declare bankruptcy?", "business", "tech", "binary", None, "true", 0, "open", _FIXTURE_FUTURE, _FIXTURE_AS_OF, 0, _FIXTURE_AS_OF),
        (6, "polymarket", "pm-anth-best", "Will Anthropic have the best AI model?", "tech", "tech", "binary", None, "true", 0, "open", _FIXTURE_FUTURE, _FIXTURE_AS_OF, 40, _FIXTURE_AS_OF),
        # Numeric rhyme: $5/lb beef vs $5/gal gas
        (7, "kalshi", "KXBEEF-5", "Will ground beef exceed $5 per pound?", "economics", "economics", "binary", None, "true", 0, "open", _FIXTURE_FUTURE, _FIXTURE_AS_OF, 0, _FIXTURE_AS_OF),
        (8, "kalshi", "KXGAS-5", "Will gasoline exceed $5 per gallon?", "economics", "economics", "binary", None, "true", 0, "open", _FIXTURE_FUTURE, _FIXTURE_AS_OF, 25, _FIXTURE_AS_OF),
        # Short non-Will dated market
        (9, "polymarket", "pm-short-1", "Taylor Swift album release in 2027?", "music", "entertainment", "binary", None, "true", 0, "open", _FIXTURE_FUTURE, _FIXTURE_AS_OF, 0, _FIXTURE_AS_OF),
        # Parallel family: album releases (distinct entities)
        (10, "kalshi", "KXALBUM-DRAKE", "Will Drake release a new studio album?", "music", "entertainment", "binary", None, "true", 0, "open", _FIXTURE_FUTURE, _FIXTURE_AS_OF, 5, _FIXTURE_AS_OF),
        (11, "kalshi", "KXALBUM-KANYE", "Will Kendrick Lamar release a new album?", "music", "entertainment", "binary", None, "true", 0, "open", _FIXTURE_FUTURE, _FIXTURE_AS_OF, 5, _FIXTURE_AS_OF),
        # Multi-outcome field market (must emit field_market + outcome legs!)
        (12, "polymarket", "pm-halftime", "Who will perform at the Super Bowl halftime show?", "entertainment", "entertainment", "field", "pm-field-ht", "true", 0, "open", _FIXTURE_FUTURE, _FIXTURE_AS_OF, 100, _FIXTURE_AS_OF),
        # Crypto (must be rejected)
        (13, "kalshi", "KXBTC-100K", "Will Bitcoin exceed $100000?", "crypto", "crypto", "binary", None, "true", 0, "open", _FIXTURE_FUTURE, _FIXTURE_AS_OF, 500, _FIXTURE_AS_OF),
        # Severe-harm taste violation (must be rejected)
        (14, "polymarket", "pm-harm", "Will a mass shooting occur at the festival?", "politics", "politics", "binary", None, "true", 0, "open", _FIXTURE_FUTURE, _FIXTURE_AS_OF, 10, _FIXTURE_AS_OF),
        # Engagement (Ruling 623: B — MUST remain taste_valid!)
        (15, "kalshi", "KXTAYLOR-ENG", "Will Taylor Swift get engaged?", "culture", "entertainment", "binary", None, "true", 0, "open", _FIXTURE_FUTURE, _FIXTURE_AS_OF, 0, _FIXTURE_AS_OF),
    ]
    conn.executemany("INSERT INTO markets VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", markets)

    outcomes = []
    oid = 1
    probs = {
        1: [("Yes", 0.14), ("No", 0.86)],
        2: [("Yes", 0.31), ("No", 0.69)],
        3: [("Yes", 0.08), ("No", 0.92)],
        4: [("Yes", 0.15), ("No", 0.85)],
        5: [("Yes", 0.04), ("No", 0.96)],
        6: [("Yes", 0.38), ("No", 0.62)],
        7: [("Yes", 0.42), ("No", 0.58)],
        8: [("Yes", 0.39), ("No", 0.61)],
        9: [("Yes", 0.55), ("No", 0.45)],
        10: [("Yes", 0.48), ("No", 0.52)],
        11: [("Yes", 0.32), ("No", 0.68)],
        12: [("Taylor Swift", 0.35), ("Kendrick Lamar", 0.28), ("Bruno Mars", 0.22), ("Rihanna", 0.15)],
        13: [("Yes", 0.50), ("No", 0.50)],
        14: [("Yes", 0.10), ("No", 0.90)],
        15: [("Yes", 0.40), ("No", 0.60)],
    }
    for mid, legs in probs.items():
        for name, p in legs:
            outcomes.append((mid, oid, f"o-{oid}", name, p, _FIXTURE_AS_OF, None, None))
            oid += 1
    conn.executemany("INSERT INTO outcomes VALUES (?,?,?,?,?,?,?,?)", outcomes)
    conn.execute("INSERT INTO coverage VALUES (?,?,?,?,?)", (_FIXTURE_AS_OF, len(markets), 0, 0, len(outcomes)))
    conn.commit()
    conn.close()
    return db_path


def test_decode_grade_surface_bijections() -> None:
    # Critical: raw 'neither' in label_fun_choice means 'both' (NOT 'neither'!)
    assert decode_grade("label_fun_choice", "neither") == "both"
    assert decode_grade("label_fun_choice", "shareable") == "left"
    assert decode_grade("label_fun_choice", "interesting") == "right"
    assert decode_grade("label_fun_choice", "dull") == "neither"
    assert decode_grade("label_triage", "great") == "great"
    assert decode_grade("label_triage", "shareable") == "keep"
    assert decode_grade("label_triage", "interesting") == "fix"
    assert decode_grade("label_triage", "neither") == "drop"
    assert decode_grade("label_triage", "dull") == "dull"
    assert decode_grade("label_compare", "shareable") == "a"
    assert decode_grade("label_claim", "true") == "true"
    assert decode_grade("label_claim", "cant_tell") == "cant_tell"
    assert decode_grade("label_claim", "false") == "false"
    with pytest.raises(ValueError):
        decode_grade("label_claim", "shareable")


def test_atomize_permissive_fields_longshots_and_aliases(tmp_path: Path) -> None:
    cat = _build_fixture_catalog(tmp_path / "cat.sqlite")
    wh = tmp_path / "wh.sqlite"
    summary = atomize_catalog(cat, wh, as_of_iso=_FIXTURE_AS_OF)
    assert summary["total_markets"] == 15

    conn = init_warehouse(wh)
    try:
        rows = {r["external_id"]: dict(r) for r in conn.execute("SELECT * FROM market_atoms WHERE atom_kind != 'field_outcome_leg'").fetchall()}
        # <5% iconic longshot with zero 24h volume stays book_valid=1
        assert rows["pm-anth-bankrupt"]["book_valid"] == 1
        assert rows["pm-anth-bankrupt"]["old_1450_eligible"] == 0
        # Short non-Will dated market stays valid
        assert rows["pm-short-1"]["book_valid"] == 1
        assert rows["pm-short-1"]["is_short_non_will"] == 1
        # Ruling 623: B engagement market stays taste_valid=1
        assert rows["KXTAYLOR-ENG"]["taste_valid"] == 1
        # Crypto and severe harm rejected
        assert rows["KXBTC-100K"]["book_valid"] == 0
        assert rows["pm-harm"]["taste_valid"] == 0
        # Cross-venue twin & Bills alias resolve into same story_cluster_id
        assert rows["KXJETS-27"]["story_cluster_id"] == rows["pm-bills-afc"]["story_cluster_id"]
        assert rows["KXJETS-27"]["alias_subject_id"] == rows["KXBUFF-SB"]["alias_subject_id"]
        # Multi-outcome field decomposed into legs
        legs = conn.execute("SELECT * FROM market_atoms WHERE atom_kind='field_outcome_leg'").fetchall()
        assert len(legs) == 4
    finally:
        conn.close()


def test_frame_extractor_and_combo_engine_anti_redundancy(tmp_path: Path) -> None:
    cat = _build_fixture_catalog(tmp_path / "cat.sqlite")
    wh = tmp_path / "wh.sqlite"
    atomize_catalog(cat, wh, as_of_iso=_FIXTURE_AS_OF)
    populate_atom_semantics(wh)

    conn = init_warehouse(wh)
    try:
        def load_by_ext(ext: str) -> dict:
            r = conn.execute(
                """
                SELECT a.*, s.*
                FROM market_atoms a
                LEFT JOIN atom_semantics s ON s.atom_id = a.atom_id
                WHERE a.external_id = ? AND a.atom_kind != 'field_outcome_leg'
                """,
                (ext,),
            ).fetchone()
            assert r is not None
            return dict(r)

        bills_afc = load_by_ext("KXJETS-27")
        bills_sb = load_by_ext("KXBUFF-SB")
        buf_snow = load_by_ext("KXBUF-SNOW")
        anth_bank = load_by_ext("pm-anth-bankrupt")
        anth_best = load_by_ext("pm-anth-best")
        beef = load_by_ext("KXBEEF-5")
        gas = load_by_ext("KXGAS-5")

        # Team -> home metro geo bridge works
        assert buf_snow["geo_anchor"] == "us:ny:buffalo"
        assert bills_afc["geo_anchor"] == "us:ny:buffalo"
        # Stage 0 vetoes sports hierarchy entailment (Bills AFC vs Bills Super Bowl)
        vetoed, reason = forbidden_pair(bills_afc, bills_sb)
        assert vetoed is True
        assert reason in {"sports_hierarchy_entailment", "same_story_cluster", "same_entity_same_predicate"}
        # Stage 0 allows cross-domain civic collision & antipodal persona crossroads & numeric rhyme
        assert forbidden_pair(bills_afc, buf_snow)[0] is False
        assert forbidden_pair(anth_bank, anth_best)[0] is False
        assert forbidden_pair(beef, gas)[0] is False

        # Copy linter rejects leaked '%' in prompt
        prompt, headline, bridge, context = compile_combo_card("G2_persona_crossroads", [anth_bank, anth_best])
        assert "%" not in prompt
        assert not re.search(r"\b(questions?|kalshi|polymarket|venues?|traders?|betting|stale)\b", f"{prompt} {headline} {bridge}", re.I)

        w1_score, w1_vec, w1_btn = compute_w1_forecast("G2_persona_crossroads", [anth_bank, anth_best], bridge)
        assert 0 <= w1_score <= 5
        assert set(w1_vec) == {"a", "b", "c", "d", "e"}
        assert w1_btn in {"great", "keep", "dull", "drop"}

        combos = generate_and_rank_combinations(wh, max_candidates=200, top_k=20)
        assert len(combos) >= 2
        gens = {c.generator for c in combos}
        assert "G2_persona_crossroads" in gens or "G3_civic_collision" in gens or "G4_numeric_rhyme" in gens

        audit = audit_historical_combos_redundancy(conn, [{"id": "c1", "atom_ids": [bills_afc["atom_id"], bills_sb["atom_id"]], "grade": "dull"}])
        assert audit["vetoed_combos"] == 1
    finally:
        conn.close()


def test_single_engine_diversity_eval_and_metrics() -> None:
    items = []
    for i in range(60):
        is_great = i % 5 == 0
        is_keep = (i % 5 in (1, 2))
        grade = "great" if is_great else ("keep" if is_keep else "dull")
        ordinal = 2 if is_great else (1 if is_keep else 0)
        items.append(
            MarketItem(
                atom_id=f"a-{i}",
                raw_title=f"Will Celebrity {i} achieve breakthrough milestone {i}?" if is_great else f"Will quarterly revenue metric {i} exceed 4.13B?",
                canonical_proposition=f"Celebrity {i} breakthrough milestone {i}" if is_great else f"Quarterly revenue metric {i} exceeds 4.13B",
                p_market=0.35 if is_great else 0.72,
                volume_24h=0.0 if is_great else 200.0,
                story_cluster_id=f"cl-{i // 2}",
                alias_subject_id=f"subj-{i // 3}",
                familiarity_score=3.5 if is_great else 1.2,
                turning_point_score=0.9 if is_great else 0.2,
                vivid_scene_score=0.85 if is_great else 0.15,
                canonical_grade=grade,
                ordinal_target=ordinal,
            )
        )
    pairs = [PairwisePair(judgment_uid=f"p-{i}", winner=items[i * 5], loser=items[i * 5 + 1]) for i in range(8)]
    model = E1_SingleStack(mode="two_head_bt")
    model.fit(items[:45], pairs[:6])
    preds = model.predict(items[45:])
    assert len(preds) == 15
    assert all(0.0 <= p.p_playable <= 1.0 and 0.0 <= p.p_great <= 1.0 for p in preds)

    top = select_diverse_topk(preds, k=10, max_per_story_cluster=1, max_per_alias_subject=1)
    assert len({t.story_cluster_id for t in top}) == len(top)
    assert len({t.alias_subject_id for t in top if t.alias_subject_id}) == sum(1 for t in top if t.alias_subject_id)

    perm = exact_discordant_permutation_test({"a", "e", "f", "g"}, {"a", "b", "c", "d"}, {"e", "f", "g"})
    assert perm["p_value_one_sided"] <= 0.05
    assert hajek_ipw_estimate([1.0, 0.0, 1.0], [0.5, 0.5, 0.5]) == pytest.approx(2.0 / 3.0)


def test_gemini_adapter_spend_cap_and_repeatability(tmp_path: Path) -> None:
    ledger = SpendLedger(tmp_path / "spend.sqlite", per_run_cap_usd=0.0001, daily_cap_usd=0.0001)
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, json={"embedding": {"values": [1.0, 0.0, 0.0, 0.0]}})

    adapter = GeminiAdapter(ledger, api_key="test-key-only", transport=httpx.MockTransport(handler))
    with pytest.raises(SpendCapExceeded):
        asyncio.run(adapter.embed_atoms_batch(["a" * 2000] * 50))
    assert calls == 0

    blob = pack_embedding_f32([3.0, 4.0], normalize=True)
    vec = unpack_embedding_f32(blob)
    assert vec[0] == pytest.approx(0.6, abs=1e-5)
    assert vec[1] == pytest.approx(0.8, abs=1e-5)

    pass_a = [{"atom_id": f"m{i}", "familiarity_0_4": i % 5, "unaided_prior_pct": 10 + i} for i in range(40)]
    pass_b = [{"atom_id": f"m{i}", "familiarity_0_4": i % 5, "unaided_prior_pct": 11 + i} for i in range(40)]
    rep = verify_repeatability_200(pass_a, pass_b)
    assert rep["fields"]["familiarity_0_4"]["admitted"] is True
    assert rep["fields"]["unaided_prior_pct"]["admitted"] is True


def test_frame_extractor_non_sport_llm_cat_and_homonyms(tmp_path: Path) -> None:
    cat = tmp_path / "homonym_cat.sqlite"
    wh = tmp_path / "homonym_wh.sqlite"
    conn = sqlite3.connect(str(cat))
    conn.executescript(
        """
        CREATE TABLE markets(
            market_id INTEGER PRIMARY KEY,
            source TEXT NOT NULL,
            market_external_id TEXT NOT NULL,
            market_title TEXT NOT NULL,
            category TEXT,
            llm_sport_category TEXT,
            market_type TEXT,
            group_id TEXT,
            mutually_exclusive TEXT,
            event_linked INTEGER NOT NULL,
            status TEXT NOT NULL,
            resolution_date TEXT,
            market_row_revision TEXT,
            volume_24h INTEGER,
            volume_updated_at TEXT
        );
        CREATE TABLE outcomes(
            market_id INTEGER NOT NULL,
            outcome_id INTEGER PRIMARY KEY,
            outcome_external_id TEXT NOT NULL,
            outcome_title TEXT NOT NULL,
            raw_probability REAL,
            outcome_row_revision TEXT,
            is_winner TEXT,
            resolution_source TEXT
        );
        """
    )
    rows = [
        # llm_sport_category='entertainment' must NOT classify as sports
        (101, "kalshi", "KX-KIM-BAR", "Kim Kardashian: Pass the Bar Exam?", "entertainment", "entertainment", "binary", None, "true", 0, "open", _FIXTURE_FUTURE, _FIXTURE_AS_OF, 10, _FIXTURE_AS_OF),
        # College women's Tigers/Bulls must NOT map to Detroit Tigers / Chicago Bulls
        (102, "kalshi", "KX-AUB-USF", "Auburn Tigers vs. South Florida Bulls (W)", "sports", "basketball", "binary", None, "true", 0, "open", _FIXTURE_FUTURE, _FIXTURE_AS_OF, 10, _FIXTURE_AS_OF),
        # Person name Austin must NOT map to city us:tx:austin
        (103, "kalshi", "KX-SAUSTIN", "Will Shakira Austin win Defensive Player of the Year?", "sports", "basketball", "binary", None, "true", 0, "open", _FIXTURE_FUTURE, _FIXTURE_AS_OF, 10, _FIXTURE_AS_OF),
        # Explicit city Austin SHOULD map to us:tx:austin
        (104, "kalshi", "KX-ATXSNO", "Will it snow in Austin this winter?", "weather", "weather", "binary", None, "true", 0, "open", _FIXTURE_FUTURE, _FIXTURE_AS_OF, 10, _FIXTURE_AS_OF),
        # Censored slur must fail taste_valid
        (105, "polymarket", "pm-slur", 'Will "N****s in Paris" be played at the concert?', "music", "entertainment", "binary", None, "true", 0, "open", _FIXTURE_FUTURE, _FIXTURE_AS_OF, 10, _FIXTURE_AS_OF),
        # Field market with numeric/date/status legs + real named entity leg
        (106, "polymarket", "pm-fld-clean", "Who will headline the 2027 festival?", "entertainment", "entertainment", "field", "g-fest", "true", 0, "open", _FIXTURE_FUTURE, _FIXTURE_AS_OF, 50, _FIXTURE_AS_OF),
    ]
    conn.executemany("INSERT INTO markets VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
    outs = [
        (101, 1, "yes", "Yes", 0.35, _FIXTURE_AS_OF, None, None),
        (101, 2, "no", "No", 0.65, _FIXTURE_AS_OF, None, None),
        (102, 3, "yes", "Yes", 0.55, _FIXTURE_AS_OF, None, None),
        (102, 4, "no", "No", 0.45, _FIXTURE_AS_OF, None, None),
        (103, 5, "yes", "Yes", 0.12, _FIXTURE_AS_OF, None, None),
        (103, 6, "no", "No", 0.88, _FIXTURE_AS_OF, None, None),
        (104, 7, "yes", "Yes", 0.25, _FIXTURE_AS_OF, None, None),
        (104, 8, "no", "No", 0.75, _FIXTURE_AS_OF, None, None),
        (105, 9, "yes", "Yes", 0.40, _FIXTURE_AS_OF, None, None),
        (105, 10, "no", "No", 0.60, _FIXTURE_AS_OF, None, None),
        (106, 11, "l1", "Rihanna", 0.30, _FIXTURE_AS_OF, None, None),
        (106, 12, "l2", "280-299", 0.25, _FIXTURE_AS_OF, None, None),
        (106, 13, "l3", "$240", 0.20, _FIXTURE_AS_OF, None, None),
        (106, 14, "l4", "By Jan 15", 0.15, _FIXTURE_AS_OF, None, None),
        (106, 15, "l5", "Other", 0.10, _FIXTURE_AS_OF, None, None),
    ]
    conn.executemany("INSERT INTO outcomes VALUES (?,?,?,?,?,?,?,?)", outs)
    conn.commit()
    conn.close()

    atomize_catalog(cat, wh, as_of_iso=_FIXTURE_AS_OF)
    populate_atom_semantics(wh)

    wconn = sqlite3.connect(str(wh))
    wconn.row_factory = sqlite3.Row
    try:
        # 1. Non-sport llm_sport_category
        kim = wconn.execute(
            "SELECT s.macro_domain FROM market_atoms m JOIN atom_semantics s ON s.atom_id=m.atom_id WHERE m.external_id='KX-KIM-BAR'"
        ).fetchone()
        assert kim["macro_domain"] != "sports"

        # 2. College mascot guard
        aub = wconn.execute(
            "SELECT s.primary_entity, s.geo_anchor FROM market_atoms m JOIN atom_semantics s ON s.atom_id=m.atom_id WHERE m.external_id='KX-AUB-USF'"
        ).fetchone()
        assert aub["primary_entity"] not in ("Detroit Tigers", "Chicago Bulls")
        assert aub["geo_anchor"] not in ("us:mi:detroit", "us:il:chicago")

        # 3. Person-name city guard
        sa = wconn.execute(
            "SELECT s.geo_anchor FROM market_atoms m JOIN atom_semantics s ON s.atom_id=m.atom_id WHERE m.external_id='KX-SAUSTIN'"
        ).fetchone()
        assert sa["geo_anchor"] != "us:tx:austin"

        atx = wconn.execute(
            "SELECT s.geo_anchor FROM market_atoms m JOIN atom_semantics s ON s.atom_id=m.atom_id WHERE m.external_id='KX-ATXSNO'"
        ).fetchone()
        assert atx["geo_anchor"] == "us:tx:austin"

        # 4. Censored slur taste guard
        slur = wconn.execute(
            "SELECT taste_valid, taste_invalid_reason FROM market_atoms WHERE external_id='pm-slur'"
        ).fetchone()
        assert slur["taste_valid"] == 0
        assert slur["taste_invalid_reason"] == "censored_slur"

        # 5. Numeric/date legs filtered out; named leg preserved & compiled with full proposition
        legs = wconn.execute(
            "SELECT atom_id, atom_kind, raw_title, canonical_proposition FROM market_atoms WHERE atom_kind='field_outcome_leg'"
        ).fetchall()
        leg_titles = [r["raw_title"] for r in legs]
        assert leg_titles == ["Rihanna"]
        prompt, _headline, _bridge, _ctx = compile_combo_card(
            "G5a_contested_yardstick",
            [
                dict(legs[0]),
                {
                    "atom_id": "bin:kalshi:KX-ATXSNO",
                    "atom_kind": "binary_market",
                    "raw_title": "Will it snow in Austin this winter?",
                    "canonical_proposition": "Will it snow in Austin this winter?",
                    "macro_domain": "economy_weather",
                },
            ],
        )
        assert "headline the 2027 festival" in prompt.lower()
    finally:
        wconn.close()


def test_single_engine_no_cached_trait_missingness_leakage() -> None:
    def _make_items(*, attach_traits: bool) -> list[MarketItem]:
        out: list[MarketItem] = []
        for i in range(40):
            is_great = i % 4 == 0
            grade = "great" if is_great else ("keep" if i % 4 == 1 else "dull")
            ordinal = 2 if is_great else (1 if grade == "keep" else 0)
            out.append(
                MarketItem(
                    atom_id=f"lk-{i}",
                    raw_title=f"Will Artist {i} release a surprise album?" if is_great else f"Will quarterly revenue metric {i} exceed 3.7B?",
                    canonical_proposition=f"Artist {i} surprise album" if is_great else f"Quarterly revenue metric {i} exceeds 3.7B",
                    p_market=0.32 if is_great else 0.71,
                    story_cluster_id=f"lcl-{i}",
                    familiarity_score=3.2 if is_great else 1.4,
                    stakes_score=2.6 if is_great else 1.2,
                    macro_domain="entertainment_celebrity" if is_great else "economy_weather",
                    cached_8_traits_json=('{"vivid_scene": 0.9}' if (attach_traits and is_great) else None),
                    vivid_scene_score=(0.95 if (attach_traits and is_great) else None),
                    turning_point_score=(0.95 if (attach_traits and is_great) else None),
                    canonical_grade=grade,
                    ordinal_target=ordinal,
                )
            )
        return out

    tr_clean = _make_items(attach_traits=False)
    tr_leaky = _make_items(attach_traits=True)
    m_clean = E1_SingleStack(mode="two_head_bt", use_pairwise=False, use_cached_traits=False)
    m_leaky = E1_SingleStack(mode="two_head_bt", use_pairwise=False, use_cached_traits=False)
    m_clean.fit(tr_clean)
    m_leaky.fit(tr_leaky)

    p_clean = m_clean.predict(tr_clean)
    p_leaky = m_leaky.predict(tr_leaky)
    for a, b in zip(p_clean, p_leaky):
        assert a.utility_score == pytest.approx(b.utility_score, abs=1e-10)
        assert a.p_great == pytest.approx(b.p_great, abs=1e-10)


def _probe_rows(n=30):
    return [
        MarketItem(
            atom_id=f"unit-{i}", story_cluster_id=f"story-{i}",
            raw_title=f"Example event {i}", canonical_proposition=f"Example event {i}",
            canonical_grade=("dull", "keep", "great")[i % 3], ordinal_target=i % 3,
        )
        for i in range(n)
    ]


def test_b2_stack_excludes_transitive_alias_and_preference_endpoints(monkeypatch):
    from dataclasses import replace
    from tools.research_loop import single_engine as engine

    items = _probe_rows()
    items[0].alias_subject_id = "subject-1"
    items[1].alias_subject_id = "Subject 1"
    items[1].twin_equivalence_id = items[2].twin_equivalence_id = "twin"
    items[2].secondary_entity = "Subject 2"
    items[3].primary_entity = "subject-2"
    hidden = replace(items[2], atom_id="pair-only", story_cluster_id="elsewhere")
    pairs = [PairwisePair("comparison", hidden, items[6])]
    fold = engine._make_group_folds([*items, hidden])
    assert fold[0] == fold[1] == fold[2] == fold[3] == fold[-1]
    assert engine._make_group_folds(items[:3]) == [0, 0, 0]
    assert set(engine._cross_fit_b2(items[:3], []).values()) == {0.0}

    original_fit = engine.B2_FunRank_Hashed.fit
    original_logit = engine.B2_FunRank_Hashed.decision_function
    scored = set()

    def fit(self, train, preferences):
        union = [*train, *(it for p in preferences for it in (p.winner, p.loser))]
        self.seen = {token for it in union for token in engine._identity_tokens(it)}
        return original_fit(self, train, preferences)

    def score(self, item):
        assert self.seen.isdisjoint(engine._identity_tokens(item))
        scored.add(item.atom_id)
        return original_logit(self, item)

    monkeypatch.setattr(engine.B2_FunRank_Hashed, "fit", fit)
    monkeypatch.setattr(engine.B2_FunRank_Hashed, "decision_function", score)
    model = E1_SingleStack(calibrate=False).fit(items, pairs)
    assert "oof_b2_great_logit" in model.feature_names
    assert scored == {it.atom_id for it in [*items, hidden]}
    # Both the held grade and a comparison involving its alias change.
    # The held raw logit must be invariant. An in-sample fit would change.
    updated = [replace(items[0], ordinal_target=2, canonical_grade="great"), *items[1:]]
    alternate = engine._cross_fit_b2(updated, [PairwisePair("flip", items[6], hidden)])
    assert alternate[items[0].atom_id] == pytest.approx(model._b2_oof[items[0].atom_id])
    assert min(model._b2_oof.values()) < 0  # raw logits, not probabilities


def test_partial_cache_and_dense_versions_fail_closed():
    from dataclasses import replace
    from tools.research_loop.single_engine import FUN_RANK_FIELDS, complete_tier1

    rows = _probe_rows()
    cache = json.dumps(dict.fromkeys(FUN_RANK_FIELDS, 0.25))
    full = [replace(r, cached_8_traits_json=cache) for r in rows]
    model = E1_SingleStack(use_cached_traits=True, calibrate=False).fit(full)
    assert len([f for f in model.feature_names if f.startswith("cached_")]) == 8
    assert not any("missing" in f and "price" not in f for f in model.feature_names)
    with pytest.raises(ValueError, match="cached"):
        model.predict([rows[-1]])
    with pytest.raises(ValueError, match="cached"):
        model.fit(full, [PairwisePair("absent", rows[-1], full[1])])
    with pytest.raises(ValueError, match="cached"):
        model.fit([*full, replace(rows[-1], cached_8_traits_json=cache.replace("0.25", "NaN"))])
    dense = [
        replace(r, model_version=_VERSION + ":" + SLOT_MODEL, familiarity_score=0.5,
                extra_json=json.dumps({"tier1_slot_model": SLOT_MODEL, "tier1_slots_abstained": False, "tier1_admitted_fields": ["familiarity_0_4"]}),
                embedding_f32=pack_embedding_f32([1.0] * 768))
        for r in rows
    ]
    assert complete_tier1(dense)
    for bad in (dict(embedding_f32=None), dict(familiarity_score=None),
                dict(model_version="tier1:other"), dict(extra_json="{}"),
                dict(embedding_f32=pack_embedding_f32([1, 2]))):
        assert not complete_tier1([*dense[:-1], replace(dense[-1], **bad)])
    with pytest.raises(ValueError, match="Tier 1"):
        E1_SingleStack(use_tier1=True).fit([*dense, rows[-1]])
    with pytest.raises(ValueError, match="sealed"):
        E1_SingleStack().fit(rows, [PairwisePair("bad", rows[0], replace(rows[1], is_sealed_eval=1))])


def test_quarantine_transitive_vault_overlap_without_changing_originals():
    from tools.research_loop.split_guard import excluded_stories
    conn = sqlite3.connect(":memory:")
    try:
        conn.execute("CREATE TABLE market_atoms(story_cluster_id, is_sealed_eval, alias_subject_id, twin_equivalence_id)")
        rows = [("A", 1, "name X", "t1"), ("B", 0, "Name.X", "t2"),
                ("C", 0, "name Y", "t2"), ("D", 0, "name Z", "t3")]
        conn.executemany("INSERT INTO market_atoms VALUES(?,?,?,?)", rows)
        assert excluded_stories(conn) == {"A", "B", "C"}
        assert conn.execute("SELECT * FROM market_atoms").fetchall() == rows
    finally:
        conn.close()


def test_source_family_retrieval_has_equal_denominators(monkeypatch):
    from tools.research_loop import retrieval_audit as audit
    pytest.importorskip("scipy")
    rows = _probe_rows(10)
    for i, row in enumerate(rows):
        row.parent_group_id = f"family-{i // 2}"
        row.cv_fold = i // 2
        row.model_version = "embedding-only:embedding001-v1"
        row.embedding_f32 = pack_embedding_f32([float(j == i // 2) for j in range(768)])
    monkeypatch.setattr(audit, "fetch_catalog_atoms", lambda _: rows)
    summary = audit.family_retrieval(None, k=1)
    assert summary["families"] == 5
    assert summary["pool"] == 10
    assert summary["arms"]["dense"]["hits"] == 5
    assert summary["arms"]["dense_then_blend"]["first"] == 5
    assert audit.family_retrieval(None, k=2, alternate=True)["arms"]["dense_then_blend"]["hits"] == 5
    assert summary["expected_random_hits"] == pytest.approx(5 / 9)
    assert summary["arms"]["local_density"]["first"] == 5
    parts = [audit.family_retrieval(None, k=2, dev_partition=n) for n in (0, 1)]
    assert sum(part["families"] for part in parts) == 5
    for i, part in enumerate(parts):
        assert part["pool"] == 10
        assert part["families"] == audit.family_retrieval(
            None, k=2, dev_partition=i, alternate=True
        )["families"]
        if part["families"]:
            assert part["arms"]["dense"]["hits"] == part["arms"]["local_density"]["hits"]
    with pytest.raises(ValueError, match="partition"):
        audit.family_retrieval(None, dev_partition=2)
    rows.reverse()
    assert audit.family_retrieval(None, k=1) == summary
    rows[-1].model_version = "another-model"
    assert audit.family_retrieval(None, k=1)["status"] == "pending_embeddings"
    rows[-1].model_version = rows[0].model_version
    rows[-1].embedding_f32 = pack_embedding_f32([0.0, 1.0])
    assert audit.family_retrieval(None, k=1)["status"] == "pending_embeddings"
    rows[-1].embedding_f32 = None
    assert audit.family_retrieval(None, k=1)["status"] == "pending_embeddings"


def test_diversity_selector_fills_past_a_long_repeated_subject_run():
    from tools.research_loop.single_engine import ScoreOutput

    for overlap in [481, 499, 500]:
        rows = []
        for i in range(519):
            identity = str(i)
            alias = identity if overlap <= i < overlap + 19 else "repeat"
            rows.append(
                ScoreOutput(
                    atom_id=identity,
                    item_key=identity,
                    utility_score=1.0 - i / 1000,
                    p_playable=0.6,
                    p_great_given_playable=0.4,
                    p_great=0.24,
                    predicted_grade="keep",
                    blind_spot_score=0.0,
                    alias_subject_id=alias,
                )
            )
        selected = select_diverse_topk(rows)
        assert len(selected) == len({it.alias_subject_id for it in selected}) == 20


def test_uniform_tier1_scale_preserves_order_below_one():
    model = E1_SingleStack(use_tier1=True, calibrate=False)
    model._tier_fields = ("familiarity_0_4", "stakes_0_4")
    rows = _probe_rows(3)
    values = (0.5, 1.0, 1.2)
    for item, value in zip(rows, values):
        item.familiarity_score = item.stakes_score = value
        row = model._build_feature_row(item, 0, 0, [])
        for field in ("tier1_stakes", "tier1_familiarity"):
            assert row[model.feature_names.index(field)] == pytest.approx(value / 4)


def test_e1_b2_oof_stack_and_push_to_grade_schema() -> None:
    from tools.research_loop.push_to_grade import (
        build_combos_payload,
        build_singles_payload,
    )

    items = [
        MarketItem(
            atom_id=f"st-{i}",
            raw_title=(
                f"Will Celebrity {i} surprise album drop before 2028?"
                if i % 4 == 0
                else f"Will corporate EBITDA metric {i} pass 4.12B?"
            ),
            canonical_proposition=(
                f"Celebrity {i} surprise album before 2028"
                if i % 4 == 0
                else f"Corporate EBITDA metric {i} passes 4.12B"
            ),
            p_market=0.33 if i % 4 == 0 else 0.72,
            story_cluster_id=f"scl-{i}",
            familiarity_score=3.2 if i % 4 == 0 else 1.2,
            stakes_score=2.6 if i % 4 == 0 else 1.1,
            macro_domain="entertainment_celebrity" if i % 4 == 0 else "economy_weather",
            canonical_grade=("great" if i % 4 == 0 else ("keep" if i % 4 == 1 else "dull")),
            ordinal_target=(2 if i % 4 == 0 else (1 if i % 4 == 1 else 0)),
        )
        for i in range(40)
    ]
    m_stacked = E1_SingleStack(mode="two_head_bt", use_pairwise=False, use_b2_oof_stack=True)
    m_stacked.fit(items)
    assert "oof_b2_playable_logit" in m_stacked.feature_names
    assert "oof_b2_great_logit" in m_stacked.feature_names
    assert m_stacked._b2_model is not None
    preds = m_stacked.predict(items[:5])
    assert len(preds) == 5

    b1 = {
        "cards": [
            {
                "card_id": "B1-01",
                "prompt": "Will Apple acquire an AI lab before 2028? (22%)",
                "context_line": "Tech & AI", "topic":"Technology", "p_market":.22, "resolution_date":_FIXTURE_FUTURE,
            }
        ]
    }
    b2 = {
        "cards": [
            {
                "card_id": "B2-01",
                "prompt": "More likely for Apple: AI lab deal — or monopoly ruling?",
                "headline": "Apple at a crossroads", "topic":"Technology",
                "member_titles": [
                    "Will Apple acquire an AI lab before 2028? (22%)",
                    "Courts consider Apple a monopoly? (22%)",
                ],
            }
        ]
    }
    p1 = build_singles_payload(b1)
    p2 = build_combos_payload(b2)
    assert [r["percent"] for r in p1["drafts"][0]["card"]["preview_rows"]] == [22,78]
    assert "%" not in p1["drafts"][0]["card"]["prompt_text"]
    assert [r["display_value"] for r in p2["drafts"][0]["card"]["preview_rows"]] == ["Option A", "Option B"]
    assert p2["drafts"][0]["card"]["sub_text"] == ""
    assert "%" not in p2["drafts"][0]["card"]["prompt_text"]
    assert "%" not in p2["drafts"][0]["card"]["sub_text"]


def test_wave2_predicate_cap_e2_ranker_and_engagement_guard() -> None:
    from tools.research_loop.combo_engine import E2_ComboRanker
    from tools.research_loop.frame_extractor import _extract_predicate
    from tools.research_loop.single_engine import ScoreOutput

    # 1. "hours engaged" must NOT match celebrity_engagement
    pred, _ld, _pol, _mh = _extract_predicate("Roblox hours engaged in Q1 2027", None, "tech", "tech")
    assert pred != "celebrity_engagement"
    pred2, _, _, _ = _extract_predicate("Taylor Swift engaged to Travis Kelce in 2027", None, "entertainment", "entertainment")
    assert pred2 == "celebrity_engagement"

    # 2. max_per_predicate_family cap keeps narrow templates bounded
    scs = [
        ScoreOutput(
            atom_id=f"pf-{i}",
            item_key=f"pf-{i}",
            utility_score=0.99 - i * 0.01,
            p_playable=0.9,
            p_great_given_playable=0.8,
            p_great=0.72,
            predicted_grade="great",
            blind_spot_score=0.5,
            story_cluster_id=f"pfc-{i}",
            predicate_family="math_conjecture_solved" if i < 5 else f"pred_{i}",
        )
        for i in range(8)
    ]
    top = select_diverse_topk(scs, k=5, max_per_predicate_family=2)
    assert sum(1 for x in top if x.predicate_family == "math_conjecture_solved") == 2

    # 3. E2_ComboRanker learns higher score for G1/G2 great patterns vs matched control
    labeled = [
        {"generator": "G1_parallel_family", "answer": "great", "w1_score": 5, "feature_dict": {"fam_floor": 3.5, "tier2_play": 4.0}},
        {"generator": "G2_persona_crossroads", "answer": "great", "w1_score": 5, "feature_dict": {"fam_floor": 3.6, "tier2_play": 3.8}},
        {"generator": "G1_parallel_family", "answer": "keep", "w1_score": 4, "feature_dict": {"fam_floor": 3.0, "tier2_play": 3.0}},
        {"generator": "matched_random_control", "answer": "dull", "w1_score": 2, "feature_dict": {"fam_floor": 1.2, "tier2_play": 1.0}},
        {"generator": "matched_random_control", "answer": "dull", "w1_score": 2, "feature_dict": {"fam_floor": 1.0, "tier2_play": 0.5}},
        {"generator": "G3_civic_collision", "answer": "dull", "w1_score": 3, "feature_dict": {"fam_floor": 1.5, "tier2_play": 1.2}},
    ]
    ranker = E2_ComboRanker(l2=1.0)
    fit_info = ranker.fit(labeled)
    assert fit_info["status"] == "ok"
    assert ranker.weights


def test_generated_alias_and_plain_semantic_subject_quarantined():
    from tools.research_loop import single_engine as engine
    from tools.research_loop.atomize import _make_alias_subject_id
    from tools.research_loop.combo_engine import subject_tokens
    from tools.research_loop.split_guard import excluded_stories

    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE market_atoms(atom_id,story_cluster_id,is_sealed_eval,alias_subject_id)")
    conn.execute("CREATE TABLE atom_semantics(atom_id,primary_entity)")
    for i in range(256):
        suffix = chr(97 + i // 16) + chr(97 + i % 16)
        name = "Quartz Harbor" + suffix
        alias = _make_alias_subject_id(name + " opens")
        assert alias.startswith("ent_")
        held, dev = f"held{i}", f"dev{i}"
        conn.executemany("INSERT INTO market_atoms VALUES(?,?,?,?)",
            [(held,held,1,alias),(dev,dev,0,None)])
        conn.execute("INSERT INTO atom_semantics VALUES(?,?)",(dev,name.lower()))
        assert subject_tokens({"primary_entity":name}) == subject_tokens({"alias_subject_id":alias})
    assert len(excluded_stories(conn)) == 512
    conn.close()
    items = _probe_rows(3)
    items[0].alias_subject_id = "ent_quartz_harbor"
    items[1].primary_entity = "Quartz Harbor"
    assert engine._make_group_folds(items)[0] == engine._make_group_folds(items)[1]


def test_cross_venue_copy_of_linked_event_excludes_connected_story():
    from tools.research_loop.split_guard import excluded_stories

    conn = sqlite3.connect(":memory:")
    conn.execute("""CREATE TABLE market_atoms(story_cluster_id, is_sealed_eval,
        event_linked, canonical_proposition, taste_valid, book_valid, alias_subject_id)""")
    conn.executemany(
        "INSERT INTO market_atoms VALUES(?,0,?,?,1,1,?)",
        [
            ("linked", 1, "fixture 1", None),
            ("mirror", 0, "fixture 1", "subject"),
            ("other", 0, "fixture 2", "ent_subject"),
            ("clean", 0, "fixture 3", None),
        ],
    )
    assert excluded_stories(conn) == {"mirror", "other"}
    conn.close()
