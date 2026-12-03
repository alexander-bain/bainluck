"""#14459 — searching an open market by its own displayed name finds it.

Covers two classes:
1. Markets whose reader-visible title (`futures_reader_name`) diverges from
   stored `FuturesMarket.name` (e.g., id 108326 stored as "2028 U.S.
   Presidential Election winner?" and displayed as "Who will be inaugurated U.S.
   president in 2029?").
2. Titles whose displayed form carries punctuation left behind after
   `parse_intent` extracts a trailing year (e.g., `"UEFA EURO 2028: Winner"` ->
   `"UEFA EURO : Winner"` -> pure-punctuation `":"` token) or a display colon
   rewrite.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from sqlalchemy.dialects import postgresql

from app.routes import events as events_route
from app.utils.market_display_name import (
    PRESIDENTIAL_INAUGURATION_2029_ID,
    futures_reader_name,
    matching_reader_name_overrides,
)
from app.utils.name_normalization import expand_search_terms


def _search_terms_and_expanded(q: str):
    intent = events_route.parse_intent(q)
    q_id = (
        intent.subject
        if intent is not None and intent.kind in events_route._IDENTITY_SUBSTITUTED_KINDS
        else q
    )
    terms = events_route._strip_search_scaffolding(q_id.strip().split())
    expanded = events_route._apply_search_synonyms(expand_search_terms(terms))
    return terms, expanded


def _compile(expr) -> str:
    return str(
        expr.compile(
            dialect=postgresql.dialect(),
            compile_kwargs={"literal_binds": True},
        )
    )


def _dummy_market(
    market_id: int,
    name: str,
    *,
    source: str = "kalshi",
    volume: float = 100.0,
    tier: int = 2,
):
    now = datetime.now(timezone.utc)
    return SimpleNamespace(
        id=market_id,
        name=name,
        source=source,
        volume=volume,
        market_tier=tier,
        category="politics",
        llm_sport_category="politics",
        status="open",
        resolution_date=now + timedelta(days=365),
        updated_at=now,
        outcomes=[],
    )


class TestReaderNameOverrideMatching:
    def test_matches_all_relevant_14459_queries_including_question_mark(self):
        matching_queries = (
            "Who will be inaugurated U.S. president in 2029",
            "Who will be inaugurated U.S. president in 2029?",
            "inaugurated U.S. president",
            "who will be inaugurated president",
            "inaugurated",
            "president 2029",
            "president",
        )
        for q in matching_queries:
            _terms, expanded = _search_terms_and_expanded(q)
            assert matching_reader_name_overrides(expanded) == [
                (PRESIDENTIAL_INAUGURATION_2029_ID, "kalshi")
            ], f"expected override match for {q!r}"

    def test_rejects_partial_word_and_unrelated_queries(self):
        for q in ("rat", "aug", "2028 presidential election", "fed", "nba champion"):
            _terms, expanded = _search_terms_and_expanded(q)
            assert matching_reader_name_overrides(expanded) == [], (
                f"unexpected override match for {q!r}"
            )

    def test_allow_prefix_only_matches_word_start_for_typeahead(self):
        _t, prefix_exp = _search_terms_and_expanded("inaug")
        assert matching_reader_name_overrides(prefix_exp, allow_prefix=False) == []
        assert matching_reader_name_overrides(prefix_exp, allow_prefix=True) == [
            (PRESIDENTIAL_INAUGURATION_2029_ID, "kalshi")
        ]

    def test_zero_extra_sql_on_unrelated_queries_and_pk_arm_when_matched(self):
        for unrelated in ("fed", "nba champion", "2028 presidential election"):
            _t, expanded = _search_terms_and_expanded(unrelated)
            assert events_route._reader_name_override_futures_arms(expanded) == []

        _t, expanded = _search_terms_and_expanded(
            "Who will be inaugurated U.S. president in 2029"
        )
        arms = events_route._reader_name_override_futures_arms(expanded)
        assert len(arms) == 1
        sql = _compile(arms[0])
        assert f"futures_markets.id = {PRESIDENTIAL_INAUGURATION_2029_ID}" in sql
        assert "futures_markets.source = 'kalshi'" in sql


class TestOrphanPunctuationScaffolding:
    def test_drops_pure_punctuation_after_year_extraction(self):
        for raw_title in ("UEFA EURO 2028: Winner", "PGL Major Singapore 2026: Winner"):
            terms, _expanded = _search_terms_and_expanded(raw_title)
            assert ":" not in terms
            assert terms[-1] == "Winner"

    def test_drops_standalone_em_dash_and_preserves_meaningful_tokens(self):
        terms, _ = _search_terms_and_expanded(
            "Will the game go to extra innings? — Yankees vs. Rays"
        )
        assert "—" not in terms
        assert terms == ["game", "extra", "innings?", "Yankees", "Rays"]

        # Preserves abbreviations and short queries
        us_terms, _ = _search_terms_and_expanded("inaugurated U.S. president")
        assert us_terms == ["inaugurated", "U.S.", "president"]
        assert events_route._strip_search_scaffolding(["by", "...?"]) == ["by", "...?"]


class TestReaderNameRerankAndQueryMatch:
    def test_overridden_market_stays_in_name_matches_and_leads_on_volume(self):
        inaug = _dummy_market(
            PRESIDENTIAL_INAUGURATION_2029_ID,
            "2028 U.S. Presidential Election winner?",
            volume=5_000_000.0,
            tier=1,
        )
        prior_offices = _dummy_market(
            59693442,
            "Prior offices of the President inaugurated in 2029?",
            volume=50_000.0,
            tier=2,
        )
        assert futures_reader_name(inaug) == "Who will be inaugurated U.S. president in 2029?"

        for q in (
            "inaugurated",
            "who will be inaugurated president",
            "inaugurated U.S. president",
            "Who will be inaugurated U.S. president in 2029",
        ):
            _t, expanded = _search_terms_and_expanded(q)
            assert events_route._query_name_match(inaug, expanded) is True
            reranked = events_route._rerank_search_futures(
                [prior_offices, inaug], expanded
            )
            assert reranked[0].id == PRESIDENTIAL_INAUGURATION_2029_ID


class TestFinishLineTwoEightNamedMarkets:
    """#14459 Finish Line 2: all 8 markets named by Fable must resolve in top 3
    when searched by exact name, with all 8 named explicitly in tests."""

    def test_clean_search_terms_strips_trailing_question_marks_preserving_internal_punct(self):
        # 113448: "Ukraine agrees to limit size of armed forces?" -> DB name ends in "by...?"
        cleaned_ukr = events_route._strip_search_scaffolding(
            events_route._clean_search_terms(
                "Ukraine agrees to limit size of armed forces?".split()
            )
        )
        assert cleaned_ukr == ["Ukraine", "agrees", "limit", "size", "armed", "forces"]

        # 114210: "US military action against Cuba?" -> DB name ends in "by...?"
        cleaned_cuba = events_route._strip_search_scaffolding(
            events_route._clean_search_terms("US military action against Cuba?".split())
        )
        assert cleaned_cuba == ["US", "military", "action", "against", "Cuba"]

        # Preserves internal punctuation like O/U and 2.5
        assert events_route._clean_search_terms(["Games", "Total:", "O/U", "2.5"]) == [
            "Games",
            "Total",
            "O/U",
            "2.5",
        ]
        # Empty after stripping falls back cleanly
        assert events_route._clean_search_terms(["???"]) == ["???"]

    def test_exact_name_markets_lead_higher_volume_competitors_in_top_three(self):
        # 8: "NHL Championship Winner" vs NHL awards
        nhl_champ = _dummy_market(8, "NHL Championship Winner", source="odds_api", volume=0.0, tier=1)
        nhl_pres = _dummy_market(61461622, "NHL Presidents' Trophy Winner", volume=250_000.0, tier=2)
        nhl_hart = _dummy_market(62878237, "NHL Hart Memorial Trophy Winner", volume=180_000.0, tier=2)

        # 6: "The Open Winner" vs Australian / French Open
        the_open = _dummy_market(6, "The Open Winner", source="odds_api", volume=0.0, tier=1)
        aus_open = _dummy_market(73539797, "Capital.com Australian Open Winner", volume=300_000.0, tier=2)
        french_open = _dummy_market(61064201, "French Open Men's Singles Winner", volume=200_000.0, tier=2)

        # 363886: "CPI in November" vs YoY / Core November CPI markets
        cpi_nov = _dummy_market(363886, "CPI in November", source="kalshi", volume=10_000.0, tier=2)
        cpi_yoy = _dummy_market(52756026, "Inflation in November 2026 (CPI YoY)", volume=500_000.0, tier=2)
        cpi_core = _dummy_market(52756027, "Core inflation in November 2026 (Core CPI YoY)", volume=400_000.0, tier=2)

        for target, pool in (
            (nhl_champ, [nhl_pres, nhl_hart, nhl_champ]),
            (the_open, [aus_open, french_open, the_open]),
            (cpi_nov, [cpi_yoy, cpi_core, cpi_nov]),
        ):
            terms = events_route._clean_search_terms(target.name.split())
            terms = events_route._strip_search_scaffolding(terms)
            expanded = events_route._apply_search_synonyms(expand_search_terms(terms))
            ranked = events_route._rerank_search_futures(pool, expanded, raw_query=target.name)
            assert ranked[0].id == target.id

    def test_exact_name_markets_win_dedup_slot_against_higher_volume_twins(self):
        # 109658: Dec 2026 vs 61461525 Dec 2027 (same dedup key after year strip)
        fed_2026 = _dummy_market(109658, "Fed funds rate after Dec 2026 meeting?", source="kalshi", volume=5_000.0)
        fed_2027 = _dummy_market(61461525, "Fed funds rate after Dec 2027 meeting?", source="kalshi", volume=900_000.0)

        # 113320: Polymarket vs 109490 Kalshi (same cross-venue question)
        musk_pm = _dummy_market(113320, "Musk out as Tesla CEO before 2027?", source="polymarket", volume=2_000.0)
        musk_kalshi = _dummy_market(109490, "Elon Musk out as Tesla CEO before 2027?", source="kalshi", volume=800_000.0)

        # 72106000: DataGolf ("Hero World Challenge - Winner") vs 73333060 Kalshi ("Hero World Challenge Winner")
        hero_dg = _dummy_market(72106000, "Hero World Challenge - Winner", source="datagolf", volume=0.0, tier=1)
        hero_kalshi = _dummy_market(73333060, "Hero World Challenge Winner", source="kalshi", volume=150_000.0, tier=1)
        hero_pm = _dummy_market(72434060, "PGA Tour: Hero World Challenge Winner", source="polymarket", volume=90_000.0, tier=1)

        for target, pool in (
            (fed_2026, [fed_2027, fed_2026]),
            (musk_pm, [musk_kalshi, musk_pm]),
            (hero_dg, [hero_kalshi, hero_pm, hero_dg]),
        ):
            terms = events_route._clean_search_terms(target.name.split())
            terms = events_route._strip_search_scaffolding(terms)
            expanded = events_route._apply_search_synonyms(expand_search_terms(terms))
            ranked = events_route._rerank_search_futures(pool, expanded, raw_query=target.name)
            seen_keys: set[str] = set()
            kept_sources: dict[str, set] = {}
            kept_boards: list = []
            admitted = [
                m
                for m in ranked
                if events_route._admit_search_future(m, seen_keys, kept_sources, kept_boards)
            ]
            assert admitted[0].id == target.id

