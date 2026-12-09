"""L2-87 (B6): awards adapter pure helpers — proves the "config drop" grammar over
the real KX award ticker/name shapes (verified live 2026-07-12). The adapter's
build_event is exercised via the route test (test_route_event_concept.py)."""

import ast
import inspect
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.utils import event_awards, futures_price_screen
from app.utils.event_awards import (
    CEREMONIES,
    AwardsEventAdapter,
    ceremony_end_date,
    classify_market,
    clean_category_label,
    derive_awards_concept,
    edition_year,
    grammy_nominee_fields,
    parse_awards_slug,
    prefer_grammy_nominee_fields,
)


class TestParseAwardsSlug:
    def test_bare_ceremony(self):
        cfg, yr = parse_awards_slug("oscars")
        assert cfg is not None and cfg.slug == "oscars"
        assert yr is None

    def test_four_digit_year(self):
        cfg, yr = parse_awards_slug("oscars-2027")
        assert cfg.slug == "oscars"
        assert yr == 27

    def test_two_digit_year(self):
        cfg, yr = parse_awards_slug("emmys-26")
        assert cfg.slug == "emmys"
        assert yr == 26

    def test_aliases_resolve(self):
        assert parse_awards_slug("academy-awards-2027")[0].slug == "oscars"
        assert parse_awards_slug("tony-awards")[0].slug == "tonys"
        assert parse_awards_slug("grammy")[0].slug == "grammys"

    def test_unknown_ceremony_is_none(self):
        cfg, yr = parse_awards_slug("golden-globes")
        assert cfg is None

    def test_empty(self):
        assert parse_awards_slug("") == (None, None)


class TestEditionYear:
    def test_ticker_year_token(self):
        assert edition_year("KXOSCARPIC-27") == 27
        assert edition_year("kalshi:KXOSCARPIC-26") == 26

    def test_emmy_date_token(self):
        # KXEMMYDSERIES-26SEP14 -> first -NN is the edition year, not the day.
        assert edition_year("KXEMMYDSERIES-26SEP14") == 26
        assert edition_year("KXEMMYNOMS-26-DS") == 26

    def test_tony_embedded(self):
        assert edition_year("KXTONYAWARDS-26BM") == 26

    def test_falls_back_to_resolution_date(self):
        # Grammy tickers carry no year token.
        rd = datetime(2027, 11, 1, tzinfo=timezone.utc)
        assert edition_year("KXGRAMAOTY", rd) == 27
        assert edition_year("KXGRAMAOTY", None) is None

    def test_implausible_ticker_token_is_not_a_year(self):
        # KXGRAMAOTY-69 ends in a Kalshi series id (69), NOT a 2069 edition — must
        # fall back to the resolution date (2027), never yield "The Grammys 2069".
        rd = datetime(2027, 12, 31, tzinfo=timezone.utc)
        assert edition_year("KXGRAMAOTY-69", rd) == 27
        assert edition_year("KXGRAMMYNOMAOTY-69", rd) == 27


class TestCeremonyEndDate:
    """A resolution date is a deadline; only sometimes is it a schedule. The four
    instants below are the ones production actually served on 2026-09-01."""

    def test_year_end_backstop_is_not_published(self):
        # Oscars 2027, Grammys 2027 and Tonys 2026 all carried this SAME instant —
        # a default, not three ceremonies that happen to fall on New Year's Eve.
        for year in (2026, 2027):
            rd = datetime(year, 12, 31, 15, 0, tzinfo=timezone.utc)
            assert ceremony_end_date(rd) is None

    def test_a_real_ceremony_date_survives(self):
        # THE CONTROL. The Emmys publish a genuine date and it must still reach the
        # page — without this arm the suppression above passes on a function that
        # returns None for everything.
        rd = datetime(2027, 9, 14, 14, 0, tzinfo=timezone.utc)
        assert ceremony_end_date(rd) == rd.isoformat()

    def test_missing_and_malformed_dates_are_absent_not_fatal(self):
        assert ceremony_end_date(None) is None
        assert ceremony_end_date("2027-12-31") is None

    async def test_the_backstop_is_not_a_ceremony_completion_signal(self):
        # #5349 replaces the obsolete deadline-derived status assumption with
        # the actual build_event negative, preserving date suppression coverage.
        past = datetime(2020, 12, 31, 15, 0, tzinfo=timezone.utc)
        assert ceremony_end_date(past) is None
        category = _category(
            1, "Oscar winner: Best Picture", "KXOSCARPIC-20", deadline=past
        )
        body = await _build([category], "oscars-2020")
        assert body["event"]["status"] == "unknown"
        assert body["event"]["end_date"] is None
        assert body["children"][0]["settled"] is False


class TestClassifyMarket:
    def test_winner_categories(self):
        assert classify_market("KXOSCARPIC-27", "Oscar winner: Best Picture") == "category"
        assert classify_market("KXOSCARPIC-26", "Oscar for Best Picture?") == "category"
        assert classify_market("KXEMMYDSERIES-26SEP14", "Emmy Award for Drama Series") == "category"
        assert classify_market("KXTONYAWARDS-26BM", "Tony Award for Best Musical?") == "category"
        assert classify_market("KXGRAMAOTY", "Grammy winner: Album of the Year") == "category"

    def test_nominations(self):
        assert classify_market("KXOSCARNOMPIC-27", "Oscar nominations for Best Picture?") == "nominations"
        assert classify_market("KXEMMYNOMS-26-DS", "Emmy Nominations: Outstanding Drama Series") == "nominations"
        assert classify_market("KXGRAMMYNOMAOTY", "2026 Grammy nominations for Album of the Year") == "nominations"

    def test_nominated_question_is_a_nomination_not_its_best_category(self):
        # #11336: "nominated" names no "nomination"/"nominee", and "Best" made this a
        # winner category.
        q = "Will Julianne Moore be nominated for Best Actress at the 99th Academy Awards?"
        assert classify_market("pm-1", q) == "nominations"
        assert classify_market(None, "Who will get nominated for Best Director?") == "nominations"
        assert classify_market(None, "Will Dune: Part Three be nominated?") == "nominations"
        assert classify_market(None, "Nominated for Best Picture: Wicked?") == "nominations"
        assert classify_market(None, "Will Wicked be Oscar-nominated for Best Picture?") == "nominations"

    def test_adjectival_nominated_in_a_winner_question_stays_a_category(self):
        assert classify_market(None, "Will a nominated film win Best Picture?") == "category"
        assert classify_market(None, "Will the most-nominated film win Best Picture?") == "category"
        assert classify_market(None, "Best dollar-denominated box office?") == "category"
        assert classify_market(None, "Will the most nominated film sweep?") == "novelty"
        # Post-noun "nominated for" describes the film; the question is still who wins.
        assert classify_market(
            None, "Will a film nominated for Best Picture win Best Director?") == "category"
        # A "that/which" relative clause also describes the film (#11336 root control).
        assert classify_market(
            None, "Will a film that is nominated for 10+ Oscars win Best Picture?") == "category"
        assert classify_market(
            None, "Will the film which got nominated for Best Picture win?") == "category"
        # A real nomination question beside a relative clause is still a nomination.
        assert classify_market(
            None, "Will the film that won Cannes be nominated for Best Picture?") == "nominations"

    def test_novelty(self):
        assert classify_market("KXOSCARGUESTS-26", "Who will attend the Oscars?") == "novelty"
        assert classify_market("KXMOSTWINSOSCARS", "Most Oscar wins?") == "novelty"


class TestCleanCategoryLabel:
    def test_strips_ceremony_boilerplate(self):
        assert clean_category_label("Oscar winner: Best Picture") == "Best Picture"
        assert clean_category_label("Oscar for Best Director?") == "Best Director"
        assert clean_category_label("Emmy Award for Drama Series") == "Drama Series"
        assert clean_category_label("Tony Award for Best Play?") == "Best Play"
        assert clean_category_label("Grammy winner: Album of the Year") == "Album of the Year"

    def test_strips_leading_year(self):
        assert clean_category_label("2026 Oscar for Best Music (Original Score)?") == "Best Music (Original Score)"

    def test_empty_falls_back(self):
        assert clean_category_label("") == ""


class TestDeriveAwardsConcept:
    """L2-88: the discovery-entry helper for search/typeahead + futures breadcrumb.
    Maps a matched awards MARKET to its bare ceremony concept key."""

    def test_ticker_stem_wins(self):
        assert derive_awards_concept("KXOSCARPIC-27", "anything")["key"] == "event:awards:oscars"
        assert derive_awards_concept("KXEMMYDSERIES-26SEP14", "x")["key"] == "event:awards:emmys"
        assert derive_awards_concept("KXTONYAWARDS-26BM", "x")["key"] == "event:awards:tonys"
        assert derive_awards_concept("KXGRAMAOTY-69", "x")["key"] == "event:awards:grammys"

    def test_bare_key_no_edition(self):
        # Bare slug → the adapter resolves to the latest rich edition (never a dead link).
        c = derive_awards_concept("kalshi:KXOSCARDIR-26", "Oscar for Best Director?")
        assert c["key"] == "event:awards:oscars"
        assert c["domain"] == "awards"
        assert c["name"] == "The Oscars"

    def test_name_fallback_when_no_ticker(self):
        assert derive_awards_concept(None, "Oscar winner: Best Picture")["key"] == "event:awards:oscars"
        assert derive_awards_concept("", "Emmy Award for Drama Series")["key"] == "event:awards:emmys"
        assert derive_awards_concept(None, "Tony Award for Best Play?")["key"] == "event:awards:tonys"

    def test_non_awards_is_none(self):
        assert derive_awards_concept("KXPGATOUR-GESO26", "Genesis Scottish Open Winner") is None
        assert derive_awards_concept(None, "2026 Men's Wimbledon Winner") is None
        assert derive_awards_concept(None, None) is None

    def test_sports_emmy_ticker_excluded(self):
        # KXEMMY is not a substring of KXSPORTSEMMY → the ticker path never
        # miscategorizes the Sports Emmys as the (TV) Emmys.
        assert derive_awards_concept("KXSPORTSEMMY-26", "Sports Broadcasting Award") is None


class TestCeremoniesConfig:
    def test_all_ceremonies_have_marquee(self):
        for cfg in CEREMONIES.values():
            assert cfg.marquee_re is not None
            assert cfg.ticker.startswith("KX")

    def test_emmy_ticker_excludes_sports_emmy(self):
        # KXEMMY is not a substring of KXSPORTSEMMY, so the Sports Emmys are excluded.
        assert "KXEMMY" not in "KXSPORTSEMMY"


# #5349: source-only replay of independent category announcements. Synthetic
# specimens are not ceremony-roster, calendar, provider or production acceptance.
def _category(id_, name, ticker, *, status="open", outcomes=None, deadline=None):
    return SimpleNamespace(
        id=id_,
        name=name,
        external_id=ticker,
        status=status,
        source="kalshi",
        resolution_date=deadline,
        outcomes=[
            SimpleNamespace(
                id=id_ * 100 + index,
                name=name,
                current_probability=probability,
                is_winner=won,
                resolution_source=None,
                last_updated=None,
            )
            for index, (name, probability, won) in enumerate(
                outcomes or [("Favorite", 0.55, False), ("Other nominee", 0.45, False)]
            )
        ],
    )


class _AwardsResult:
    def __init__(self, markets):
        self.markets = markets

    def scalars(self):
        return self

    def unique(self):
        return self

    def all(self):
        return self.markets


class _AwardsDB:
    def __init__(self, markets, fleet_stamp=None):
        self.markets = markets
        self.fleet_stamp = fleet_stamp
        self.queries = []

    async def execute(self, query):
        self.queries.append(query)
        if "max(futures_outcomes.last_updated)" in str(query):
            return SimpleNamespace(scalar_one_or_none=lambda: self.fleet_stamp)
        return _AwardsResult(self.markets)


async def _build(markets, slug="oscars-2027"):
    return await AwardsEventAdapter().build_event(slug, _AwardsDB(markets))


@pytest.mark.parametrize(
    "slug,tickers,names",
    [
        (
            "oscars-2027",
            ("KXOSCARPIC-27", "KXOSCARDIR-27"),
            ("Oscar winner: Best Picture", "Oscar winner: Best Director"),
        ),
        (
            "emmys-2028",
            ("KXEMMYDSERIES-28", "KXEMMYCOMEDY-28"),
            ("Emmy Award for Drama Series", "Emmy Award for Comedy Series"),
        ),
        # Held-out edition: same source/config, no calendar or edition declaration.
        (
            "oscars-2038",
            ("KXOSCARPIC-38", "KXOSCARDIR-38"),
            ("Oscar winner: Best Picture", "Oscar winner: Best Director"),
        ),
    ],
)
async def test_announced_marquee_never_settles_an_unannounced_category(
    slug, tickers, names
):
    marquee = _category(
        1,
        names[0],
        tickers[0],
        outcomes=[("Actual winner", 0.51, True), ("Runner up", 0.49, False)],
    )
    sibling = _category(2, names[1], tickers[1])
    body = await _build([marquee, sibling], slug)
    children = {c["market_id"]: c for c in body["children"]}
    assert children[1]["settled"] is True
    assert children[1]["graded_winner"] == "Actual winner"
    assert children[2]["settled"] is False
    assert children[2]["graded_winner"] is None
    assert body["event"]["status"] == "unknown"
    assert [c["name"] for c in body["primary"]["competitors"] if c["won"]] == [
        "Actual winner"
    ]


async def test_independent_non_marquee_result_does_not_settle_marquee():
    marquee = _category(1, "Oscar winner: Best Picture", "KXOSCARPIC-27")
    sibling = _category(
        2,
        "Oscar winner: Best Director",
        "KXOSCARDIR-27",
        outcomes=[("Director", None, True), ("Other director", 0.5, False)],
    )
    body = await _build([marquee, sibling])
    children = {c["market_id"]: c for c in body["children"]}
    assert children[1]["settled"] is False
    assert children[2]["settled"] is True and children[2]["graded_winner"] == "Director"
    assert body["event"]["status"] == "unknown"


async def test_nomination_grade_preserves_roster_but_does_not_announce_category_winner():
    categories = [
        _category(1, "Oscar winner: Best Picture", "KXOSCARPIC-27"),
        _category(2, "Oscar winner: Best Director", "KXOSCARDIR-27"),
    ]
    nominations = _category(
        3,
        "Oscar nominations for Best Picture?",
        "KXOSCARNOMPIC-27",
        outcomes=[("Nominee", 0.99, True), ("Other nominee", 0.7, True)],
    )
    novelty = _category(4, "Who will attend the Oscars?", "KXOSCARGUESTS-27")
    wrong_edition = _category(
        5,
        "Oscar winner: Best Actor",
        "KXOSCARACTOR-26",
        outcomes=[("Prior winner", 1.0, True), ("Prior runner", 0.0, False)],
    )
    body = await _build(categories + [nominations, novelty, wrong_edition])
    children = {c["market_id"]: c for c in body["children"]}
    assert set(children) == {1, 2, 3, 4}
    assert children[1]["settled"] is False and children[2]["settled"] is False
    assert children[3]["settled"] is True and children[3]["prop_type"] == "nominations"
    assert (
        children[3]["graded_winner"] is None
    )  # Multiple nomination results are not one award winner.
    assert all(o["won"] for o in children[3]["outcomes"])
    assert children[4]["prop_type"] == "occurrence" and children[4]["settled"] is False
    assert body["sections"] == [
        {"type": "categories", "label": "Categories", "market_ids": [1, 2]},
        {"type": "props", "label": "Nominations & props", "market_ids": [3, 4]},
    ]
    assert body["event"]["status"] == "unknown"


async def test_price_extreme_and_past_placeholder_never_complete_or_crown():
    category = _category(
        1,
        "Oscar winner: Best Picture",
        "KXOSCARPIC-20",
        deadline=datetime(2020, 12, 31, tzinfo=timezone.utc),
        outcomes=[("Favorite", 0.99, False), ("Long shot", 0.01, False)],
    )
    body = await _build([category], "oscars-2020")
    assert body["event"]["status"] == "unknown" and body["event"]["end_date"] is None
    assert (
        body["children"][0]["settled"] is False
        and body["children"][0]["graded_winner"] is None
    )
    assert not any(c["won"] for c in body["primary"]["competitors"])


@pytest.mark.parametrize("status", ["closed", "resolved", "settled"])
async def test_own_assigned_category_without_grade_stays_resolved_result_unknown(
    status,
):
    category = _category(
        1,
        "Oscar winner: Best Picture",
        "KXOSCARPIC-27",
        status=status,
        outcomes=[("Favorite", 0.99, False), ("Long shot", 0.01, False)],
    )
    sibling = _category(2, "Oscar winner: Best Director", "KXOSCARDIR-27")
    body = await _build([category, sibling])
    children = {c["market_id"]: c for c in body["children"]}
    assert children[1]["settled"] is True and children[1]["graded_winner"] is None
    assert not any(c["won"] for c in children[1]["outcomes"])
    assert children[2]["settled"] is False and body["event"]["status"] == "unknown"
    assert not any(c["won"] for c in body["primary"]["competitors"])


@pytest.mark.parametrize("winner_name", ["Actual low-priced winner", "Other"])
async def test_authoritative_winner_outside_preview_survives_child_and_marquee(
    winner_name,
):
    nominees = [(f"Unannounced nominee {i}", 0.8 - i / 100, False) for i in range(45)]
    category = _category(
        1,
        "Oscar winner: Best Picture",
        "KXOSCARPIC-27",
        outcomes=nominees + [(winner_name, None, True)],
    )
    body = await _build([category])
    child = body["children"][0]
    assert child["settled"] is True and child["graded_winner"] == winner_name
    assert [o["name"] for o in child["outcomes"] if o["won"]] == [winner_name]
    assert [o["name"] for o in body["primary"]["competitors"] if o["won"]] == [
        winner_name
    ]
    assert child["outcomes"][-1]["probability"] is None
    assert body["event"]["status"] == "unknown"


async def test_every_known_category_resolved_is_not_a_full_ceremony_signal():
    body = await _build(
        [
            _category(
                1, "Oscar winner: Best Picture", "KXOSCARPIC-27", status="resolved"
            ),
            _category(
                2, "Oscar winner: Best Director", "KXOSCARDIR-27", status="closed"
            ),
        ]
    )
    assert all(c["settled"] for c in body["children"])
    assert all(c["graded_winner"] is None for c in body["children"])
    assert body["event"]["status"] == "unknown"


async def test_wrong_edition_remains_absent_and_ceremony_identity_independent():
    markets = [
        _category(1, "Oscar winner: Best Picture", "KXOSCARPIC-27"),
        _category(
            2,
            "Oscar winner: Best Picture",
            "KXOSCARPIC-26",
            outcomes=[("Previous winner", 1.0, True), ("Previous runner", 0.0, False)],
        ),
    ]
    current = await _build(markets)
    previous = await _build(markets, "oscars-2026")
    assert current["event"]["key"] != previous["event"]["key"]
    assert [c["market_id"] for c in current["children"]] == [1]
    assert [c["market_id"] for c in previous["children"]] == [2]
    assert current["children"][0]["settled"] is False
    assert await _build(markets, "oscars-2025") is None
    assert await _build(markets, "golden-globes") is None


async def test_old_best_actor_prices_cannot_appear_in_the_awards_hero_or_rail():
    # #13114: the same 16-row prior Oscars field the market page withheld.
    old_actor = _category(
        109566,
        "Oscar for Best Actor?",
        "KXOSCARACTO-26",
        outcomes=[
            ("Michael B. Jordan", 0.45, False),
            ("Timothée Chalamet", 0.41, False),
            ("Jesse Plemons", 0.50, False),
            *((f"Nominee {i}", 0.50, False) for i in range(13)),
        ],
    )
    old_actor.updated_at = datetime(2026, 3, 12, tzinfo=timezone.utc)
    for outcome in old_actor.outcomes:
        outcome.last_updated = old_actor.updated_at

    fresh = _category(120000, "Oscar for Best Director?", "KXOSCARDIR-26")
    fleet_stamp = datetime(2026, 11, 20, tzinfo=timezone.utc)
    fresh.updated_at = fleet_stamp
    for outcome in fresh.outcomes:
        outcome.last_updated = fleet_stamp

    db = _AwardsDB([fresh, old_actor], fleet_stamp)
    body = await AwardsEventAdapter().build_event("oscars-2026", db)

    assert body["primary"]["evolution_market_id"] == fresh.id
    assert [child["market_id"] for child in body["children"]] == [fresh.id]
    assert body["sections"][0]["market_ids"] == [fresh.id]
    assert [o["probability"] for o in body["primary"]["competitors"]] == [0.55, 0.45]
    assert len(db.queries) == 2  # Selection and one shared fleet read.

    old_actor.status = "resolved"
    old_actor.outcomes[0].is_winner = True
    body = await AwardsEventAdapter().build_event("oscars-2026", db)
    result = next(child for child in body["children"] if child["market_id"] == 109566)
    assert result["graded_winner"] == "Michael B. Jordan"
    assert result["probability"] is None
    assert all(outcome["probability"] is None for outcome in result["outcomes"])


def test_awards_price_screen_has_no_route_imports():
    for module in (event_awards, futures_price_screen):
        imports = set()
        for node in ast.walk(ast.parse(inspect.getsource(module))):
            if isinstance(node, ast.Import):
                imports.update(alias.name for alias in node.names)
            if isinstance(node, ast.ImportFrom) and node.module:
                imports.update(f"{node.module}.{alias.name}" for alias in node.names)
        route_imports = sorted(
            name for name in imports
            if name == "app.routes" or name.startswith("app.routes.")
        )
        assert not route_imports, f"{module.__name__} loads routes {route_imports}"


@pytest.mark.parametrize("count,replace_nominee", [(7, False), (8, False), (9, False), (8, True)])
async def test_grammy_nominee_board_requires_the_named_field(count, replace_nominee):
    nominees = [
        "Berghain", "Choosin' Texas", "the cure", "hate that i made you love me",
        "I Knew It, I Knew You", "Man I Need", "Risk It All", "WHERE IS MY HUSBAND!",
        "An extra contender",
    ]
    if replace_nominee:
        nominees[4] = "The Fate of Ophelia"
    original = SimpleNamespace(id=58492243, source="polymarket", external_id="805158")
    candidate = SimpleNamespace(
        source="kalshi",
        status="open",
        external_id="KXGRAMMY-SOTY69",
        outcomes=[
            *(SimpleNamespace(name=name) for name in [*nominees[:count], "Tie"]),
            SimpleNamespace(
                name="An August guess",
                is_winner=False,
                resolution_source="api_settlement",
                current_probability=0.0,
            ),
        ],
    )
    db = SimpleNamespace(execute=AsyncMock(return_value=SimpleNamespace(scalars=lambda: [candidate])))
    assert await grammy_nominee_fields(db, [original]) == (
        {original.id: candidate} if count == 8 and not replace_nominee else {}
    )
    assert set(db.execute.await_args.args[0].compile().params["external_id_1"]) == {
        "KXGRAMMY-SOTY69"
    }


async def test_other_futures_do_not_read_a_grammy_replacement():
    db = SimpleNamespace(execute=AsyncMock())
    unrelated = SimpleNamespace(id=7, source="polymarket", external_id="future-grammy-edition")
    assert await grammy_nominee_fields(db, [unrelated]) == {}
    db.execute.assert_not_awaited()


async def test_cached_nominee_board_replaces_the_old_discovery_row_once():
    db = SimpleNamespace(execute=AsyncMock())
    old = SimpleNamespace(id=58492243, source="polymarket", external_id="805158")
    nominee = SimpleNamespace(
        id=100,
        source="kalshi",
        status="open",
        external_id="KXGRAMMY-SOTY69",
        outcomes=[SimpleNamespace(name=name) for name in (
            "Berghain", "Choosin' Texas", "the cure", "hate that i made you love me",
            "I Knew It, I Knew You", "Man I Need", "Risk It All", "WHERE IS MY HUSBAND!", "Tie",
        )],
    )
    other = SimpleNamespace(id=8, source="kalshi", external_id="OTHER", status="open")
    replacements = await grammy_nominee_fields(db, [old, other, nominee], available=[nominee, other])
    assert prefer_grammy_nominee_fields([old, other, nominee], replacements) == [nominee, other]
    db.execute.assert_not_awaited()


def _game_awards_lead_pair(*, now_iso: str = "2026-12-09T17:00:00+00:00") -> list[dict]:
    return [
        {
            "id": 109614,
            "name": "The Game Awards: Game of the Year",
            "status": "open",
            "source": "kalshi",
            "external_id": "KXGAMEAWARDS-2026",
            "group_id": "kalshi:KXGAMEAWARDS-2026",
            "category": "entertainment",
            "resolution_date": "2026-12-31T15:00:00+00:00",
            "newest_outcome_updated_at": now_iso,
            "outcomes": [
                {"id": 9101, "name": "Studio Alpha", "probability": 0.62, "last_updated": now_iso},
                {"id": 9102, "name": "Studio Beta", "probability": 0.22, "last_updated": now_iso},
            ],
        },
        {
            "id": 58321581,
            "name": "The Game Awards: Game of the Year",
            "status": "open",
            "source": "polymarket",
            "external_id": "797729",
            "group_id": "polymarket:797729",
            "category": "entertainment",
            "resolution_date": "2027-01-01T04:59:00+00:00",
            "newest_outcome_updated_at": now_iso,
            "outcomes": [
                {"id": 9201, "name": "Studio Alpha", "probability": 0.66, "last_updated": now_iso},
                {"id": 9202, "name": "Studio Beta", "probability": 0.18, "last_updated": now_iso},
                {"id": 9203, "name": "Studio Gamma", "probability": 0.09, "last_updated": now_iso},
            ],
        },
    ]


def _game_awards_six_categories_and_twins(
    *, now_iso: str = "2026-12-09T17:00:00+00:00", include_twins: bool = True
) -> list[dict]:
    markets = [
        {
            "id": 58399979,
            "name": "The Game Awards: Best Game Direction",
            "status": "open",
            "source": "polymarket",
            "external_id": "800697",
            "group_id": "polymarket:800697",
            "category": "entertainment",
            "newest_outcome_updated_at": now_iso,
            "outcomes": [
                {"id": 9301, "name": "Studio Alpha", "probability": 0.60, "last_updated": now_iso},
                {"id": 9302, "name": "Studio Beta", "probability": 0.30, "last_updated": now_iso},
            ],
        },
        {
            "id": 58399941,
            "name": "The Game Awards: Best Narrative",
            "status": "open",
            "source": "polymarket",
            "external_id": "800698",
            "group_id": "polymarket:800698",
            "category": "entertainment",
            "newest_outcome_updated_at": now_iso,
            "outcomes": [
                {"id": 9311, "name": "Studio Alpha", "probability": 0.56, "last_updated": now_iso},
                {"id": 9312, "name": "Studio Gamma", "probability": 0.24, "last_updated": now_iso},
            ],
        },
        {
            "id": 58399980,
            "name": "The Game Awards: Best Audio Design",
            "status": "open",
            "source": "polymarket",
            "external_id": "800688",
            "group_id": "polymarket:800688",
            "category": "entertainment",
            "newest_outcome_updated_at": now_iso,
            "outcomes": [
                {"id": 9321, "name": "Studio Alpha", "probability": 0.52, "last_updated": now_iso},
                {"id": 9322, "name": "Studio Delta", "probability": 0.18, "last_updated": now_iso},
            ],
        },
        {
            "id": 58399978,
            "name": "The Game Awards: Best Multiplayer",
            "status": "open",
            "source": "polymarket",
            "external_id": "800696",
            "group_id": "polymarket:800696",
            "category": "entertainment",
            "newest_outcome_updated_at": now_iso,
            "outcomes": [
                {"id": 9331, "name": "Indie Alpha", "probability": 0.48, "last_updated": now_iso},
                {"id": 9332, "name": "Studio Delta", "probability": 0.32, "last_updated": now_iso},
            ],
        },
        {
            "id": 58399939,
            "name": "The Game Awards: Best Mobile Game",
            "status": "open",
            "source": "polymarket",
            "external_id": "800699",
            "group_id": "polymarket:800699",
            "category": "entertainment",
            "newest_outcome_updated_at": now_iso,
            "outcomes": [
                {"id": 9341, "name": "Mobile Alpha", "probability": 0.44, "last_updated": now_iso},
                {"id": 9342, "name": "Mobile Beta", "probability": 0.26, "last_updated": now_iso},
            ],
        },
        {
            "id": 58399977,
            "name": "The Game Awards: Best Independent Game",
            "status": "open",
            "source": "polymarket",
            "external_id": "800700",
            "group_id": "polymarket:800700",
            "category": "entertainment",
            "newest_outcome_updated_at": now_iso,
            "outcomes": [
                {"id": 9351, "name": "Indie Alpha", "probability": 0.42, "last_updated": now_iso},
                {"id": 9352, "name": "Indie Beta", "probability": 0.36, "last_updated": now_iso},
            ],
        },
    ]
    if include_twins:
        markets.extend(
            [
                {
                    "id": 61484880,
                    "name": "Game Awards: Best Game Direction",
                    "status": "open",
                    "source": "kalshi",
                    "external_id": "KXGAMEAWARDSBGD-2026",
                    "group_id": "kalshi:KXGAMEAWARDSBGD-2026",
                    "category": "entertainment",
                    "newest_outcome_updated_at": now_iso,
                    "outcomes": [
                        {"id": 9401, "name": "Studio Alpha", "probability": 0.64, "last_updated": now_iso},
                        {"id": 9402, "name": "Studio Beta", "probability": 0.28, "last_updated": now_iso},
                    ],
                },
                {
                    "id": 61484876,
                    "name": "Game Awards: Best Narrative",
                    "status": "open",
                    "source": "kalshi",
                    "external_id": "KXGAMEAWARDS-BNAR",
                    "group_id": "kalshi:KXGAMEAWARDS-BNAR",
                    "category": "entertainment",
                    "newest_outcome_updated_at": now_iso,
                    "outcomes": [
                        {"id": 9411, "name": "Studio Alpha", "probability": 0.60, "last_updated": now_iso},
                        {"id": 9412, "name": "Studio Gamma", "probability": 0.22, "last_updated": now_iso},
                    ],
                },
                {
                    "id": 61484881,
                    "name": "Game Awards: Best Audio Design",
                    "status": "open",
                    "source": "kalshi",
                    "external_id": "KXGAMEAWARDS-BAD",
                    "group_id": "kalshi:KXGAMEAWARDS-BAD",
                    "category": "entertainment",
                    "newest_outcome_updated_at": now_iso,
                    "outcomes": [
                        {"id": 9421, "name": "Studio Alpha", "probability": 0.56, "last_updated": now_iso},
                        {"id": 9422, "name": "Studio Delta", "probability": 0.16, "last_updated": now_iso},
                    ],
                },
                {
                    # Unpriced twin (0.0 rows): must be covered as a twin without duplicating or failing.
                    "id": 61484877,
                    "name": "Game Awards: Best Multiplayer",
                    "status": "open",
                    "source": "kalshi",
                    "external_id": "KXGAMEAWARDS-BMUL",
                    "group_id": "kalshi:KXGAMEAWARDS-BMUL",
                    "category": "entertainment",
                    "newest_outcome_updated_at": now_iso,
                    "outcomes": [
                        {"id": 9431, "name": "Studio Delta", "probability": 0.0, "last_updated": now_iso},
                    ],
                },
                {
                    "id": 61484878,
                    "name": "Game Awards: Best Mobile Game",
                    "status": "open",
                    "source": "kalshi",
                    "external_id": "KXGAMEAWARDS-BMOB",
                    "group_id": "kalshi:KXGAMEAWARDS-BMOB",
                    "category": "entertainment",
                    "newest_outcome_updated_at": now_iso,
                    "outcomes": [
                        {"id": 9441, "name": "Mobile Alpha", "probability": 0.48, "last_updated": now_iso},
                        {"id": 9442, "name": "Mobile Beta", "probability": 0.24, "last_updated": now_iso},
                    ],
                },
                {
                    "id": 61484879,
                    "name": "Game Awards: Best Independent Game",
                    "status": "open",
                    "source": "kalshi",
                    "external_id": "KXGAMEAWARDS-BIG",
                    "group_id": "kalshi:KXGAMEAWARDS-BIG",
                    "category": "entertainment",
                    "newest_outcome_updated_at": now_iso,
                    "outcomes": [
                        {"id": 9451, "name": "Indie Alpha", "probability": 0.46, "last_updated": now_iso},
                        {"id": 9452, "name": "Indie Beta", "probability": 0.34, "last_updated": now_iso},
                    ],
                },
            ]
        )
    return markets


async def test_game_awards_lead_award_first_and_blends_both_venues_with_six_categories():
    from datetime import datetime, timezone

    from app.utils.container_machinery import (
        _compute_member_number_parity,
        build_container_machinery_producer,
        discover_machinery_candidate_paths,
        load_machinery_definition,
        produce_container_machinery,
    )
    from app.utils.discover_image_policy import sanitize_discover_feed_item
    from app.utils.roundup_containers import compose_roundup_container, compose_roundup_feed_item

    paths = {p.stem: p for p in discover_machinery_candidate_paths()}
    defn = load_machinery_definition(paths["machinery-game-awards-2026"])
    now = datetime(2026, 12, 9, 17, 5, tzinfo=timezone.utc)

    db = {
        "events": [],
        "markets": [*_game_awards_lead_pair(), *_game_awards_six_categories_and_twins()],
        "paired_sets": {},
        "market_histories": {},
    }
    prod = build_container_machinery_producer(defn)
    res = await produce_container_machinery(db, defn, now=now)

    assert len(res.sections) == 2
    lead_sec, cat_sec = res.sections
    assert lead_sec["class"] == "game_awards_2026_lead"
    assert cat_sec["class"] == "game_awards_2026"

    # Lead award produces one field from both listings with blended probabilities.
    assert len(lead_sec["members"]) == 1
    lead_items = lead_sec["visual_block"]["items"]
    assert len(lead_items) == 1
    assert lead_items[0].get("blended_sources") == ["kalshi", "polymarket"]

    outcomes_by_name = {o["name"]: o for o in lead_items[0]["outcomes"]}
    assert outcomes_by_name["Studio Alpha"]["probability"] == pytest.approx(0.64)
    assert outcomes_by_name["Studio Alpha"]["source_mark"]["state"] == "blend"
    assert outcomes_by_name["Studio Beta"]["probability"] == pytest.approx(0.20)
    assert outcomes_by_name["Studio Beta"]["source_mark"]["state"] == "blend"
    assert outcomes_by_name["Studio Gamma"]["probability"] == pytest.approx(0.09)
    assert outcomes_by_name["Studio Gamma"]["source_mark"]["state"] == "single"

    # All six categories remain present once each, and twins join without duplicating rows.
    assert len(cat_sec["members"]) == 6
    cat_ids = [int(m["id"]) for m in cat_sec["members"]]
    assert cat_ids == [58399979, 58399941, 58399980, 58399978, 58399939, 58399977]

    cat_items = {int(it["market_id"]): it for it in cat_sec["visual_block"]["items"]}
    assert cat_items[58399979]["outcomes"][0]["probability"] == pytest.approx(0.62)
    assert cat_items[58399941]["outcomes"][0]["probability"] == pytest.approx(0.58)
    assert cat_items[58399980]["outcomes"][0]["probability"] == pytest.approx(0.54)
    assert cat_items[58399978]["outcomes"][0]["probability"] == pytest.approx(0.48)
    assert cat_items[58399939]["outcomes"][0]["probability"] == pytest.approx(0.46)
    assert cat_items[58399977]["outcomes"][0]["probability"] == pytest.approx(0.44)

    # All second-venue twins (both lead and category) are tracked as covered IDs.
    covered = set(res.covered_market_ids)
    assert {61484876, 61484877, 61484878, 61484879, 61484880, 61484881}.issubset(covered)
    assert len({int(lead_items[0]["market_id"])} | covered & {109614, 58321581}) == 2

    fi = sanitize_discover_feed_item(compose_roundup_feed_item(prod, res))
    cp = compose_roundup_container(prod, res)
    card_parity, page_parity = _compute_member_number_parity(fi, cp)
    assert card_parity["passes"] is True
    assert page_parity["passes"] is True


async def test_game_awards_year_or_title_only_listing_does_not_join_ruling_048():
    from datetime import datetime, timezone

    from app.utils.container_machinery import (
        discover_machinery_candidate_paths,
        load_machinery_definition,
        produce_container_machinery,
    )
    from app.utils.event_awards import (
        awards_edition_provider_keys,
        resolve_awards_edition_listing,
    )
    from app.utils.roundup_containers import RoundupRefusal

    assert ("kalshi", "KXGAMEAWARDS-2026") in awards_edition_provider_keys("game-awards", 2026, role="lead")
    assert ("polymarket", "797729") in awards_edition_provider_keys("game-awards", 2026, role="lead")
    assert ("kalshi", "KXGAMEAWARDSBGD-2026") in awards_edition_provider_keys("game-awards", 2026, role="category")

    # Made-up listings carrying only the ceremony name or year (no valid award+edition id) must never join.
    name_only_lead = {
        "id": 9990001,
        "name": "The Game Awards 2026: Game of the Year",
        "status": "open",
        "source": "kalshi",
        "external_id": None,
        "resolution_date": "2026-12-31T15:00:00+00:00",
        "outcomes": [{"id": 9901, "name": "Fake Entry", "probability": 0.88}],
    }
    wrong_edition_lead = {
        "id": 9990002,
        "name": "The Game Awards 2026: Game of the Year",
        "status": "open",
        "source": "kalshi",
        "external_id": "KXGAMEAWARDS-2025",
        "outcomes": [{"id": 9902, "name": "Fake Prior Year", "probability": 0.89}],
    }
    made_up_cat = {
        "id": 9990003,
        "name": "2026 Game Awards: Best Narrative",
        "status": "open",
        "source": "polymarket",
        "external_id": "99999999",
        "outcomes": [{"id": 9903, "name": "Fake Category Lead", "probability": 0.91}],
    }
    assert resolve_awards_edition_listing(name_only_lead, ceremony="game-awards", edition=2026) is None
    assert resolve_awards_edition_listing(wrong_edition_lead, ceremony="game-awards", edition=2026) is None
    assert resolve_awards_edition_listing(made_up_cat, ceremony="game-awards", edition=2026) is None

    paths = {p.stem: p for p in discover_machinery_candidate_paths()}
    defn = load_machinery_definition(paths["machinery-game-awards-2026"])
    now = datetime(2026, 12, 9, 17, 5, tzinfo=timezone.utc)

    # Without true lead listings, name/year-only impostors cannot satisfy the lead section.
    refused = await produce_container_machinery(
        {
            "events": [],
            "markets": [name_only_lead, wrong_edition_lead, made_up_cat, *_game_awards_six_categories_and_twins(include_twins=False)],
            "paired_sets": {},
            "market_histories": {},
        },
        defn,
        now=now,
    )
    assert isinstance(refused, RoundupRefusal)

    # With true lead listings, made-up listings still stay completely off the page.
    built = await produce_container_machinery(
        {
            "events": [],
            "markets": [
                name_only_lead,
                wrong_edition_lead,
                made_up_cat,
                *_game_awards_lead_pair(),
                *_game_awards_six_categories_and_twins(include_twins=False),
            ],
            "paired_sets": {},
            "market_histories": {},
        },
        defn,
        now=now,
    )
    all_member_ids = {int(m["id"]) for sec in built.sections for m in sec["members"]}
    assert all_member_ids.isdisjoint({9990001, 9990002, 9990003})
    assert {int(m["id"]) for m in built.sections[1]["members"]} == {
        58399979, 58399941, 58399980, 58399978, 58399939, 58399977,
    }
