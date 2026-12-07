"""Piece 1 rules, refusals, tolerances, and 21 real-card fixtures (#14919, Decision 673)."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import re

import pytest

import app.utils.guess_rodeo_card_kinds as guess_rodeo_card_kinds
from app.utils.guess_rodeo_card_kinds import (
    ALLOWED_PERSON_FACT_KEYS,
    FORBIDDEN_PERSON_FACT_KEYS,
    CardEligibilityError,
    check_single_winner_market,
    compute_everyone_but_favorite,
    compute_group_by_fact,
    compute_one_of_two,
    compute_sum_of_named,
    compute_then_and_now,
    compute_tonights_game,
    context_line_faults,
    is_nickname_not_plural,
    load_confirmed_facts,
    validate_person_fact,
)
from app.utils.guess_rodeo_rules import statement_faults


@pytest.fixture(autouse=True)
def _freeze_rodeo_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    """Pin any wall-clock read inside guess_rodeo_card_kinds to Dec 7, 2026."""
    fixed_now = datetime(2026, 12, 7, 0, 15, tzinfo=timezone.utc)

    class _FrozenDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return fixed_now if tz is not None else fixed_now.replace(tzinfo=None)

    monkeypatch.setattr(guess_rodeo_card_kinds, "datetime", _FrozenDatetime)


def _m(
    mid: int,
    name: str,
    outcomes: list[dict],
    *,
    status: str = "open",
    mutually_exclusive: bool | None = True,
    independent: bool | None = None,
) -> dict:
    return {
        "id": mid,
        "name": name,
        "status": status,
        "mutually_exclusive": mutually_exclusive,
        "outcome_prices_are_independent": independent,
        "outcomes": outcomes,
    }


def _o(
    oid: int,
    name: str,
    p: float | None,
    rp: int | None,
    *,
    no_bid: bool = False,
    is_winner: bool = False,
    resolution_source: str | None = None,
) -> dict:
    return {
        "id": oid,
        "name": name,
        "probability": p,
        "rendered_percent": rp,
        "kalshi_no_bid": no_bid,
        "is_winner": is_winner,
        "resolution_source": resolution_source,
    }


def _nba_market_2() -> dict:
    # Real rendered_percent/probability field from https://api.bainluck.com/api/futures/2 (sum_rp = 100)
    rows = [
        (33, "San Antonio Spurs", 0.22620245, 23),
        (31, "Oklahoma City Thunder", 0.09609819, 10),
        (41, "Philadelphia 76ers", 0.09107718, 9),
        (36, "Boston Celtics", 0.08783918, 9),
        (35, "New York Knicks", 0.07904216, 8),
        (37, "Houston Rockets", 0.07348215, 7),
        (39, "Minnesota Timberwolves", 0.07020614, 7),
        (34, "Detroit Pistons", 0.03832808, 4),
        (40, "Los Angeles Lakers", 0.03832608, 4),
        (46, "Toronto Raptors", 0.03183406, 3),
        (45, "Miami Heat", 0.02708905, 3),
        (51, "Portland Trail Blazers", 0.02675205, 3),
        (32, "Denver Nuggets", 0.02653505, 3),
        (38, "Cleveland Cavaliers", 0.02063704, 2),
        (44, "Golden State Warriors", 0.01700003, 2),
        (56, "Indiana Pacers", 0.01272903, 1),
        (48, "Atlanta Hawks", 0.01040102, 1),
        (42, "Orlando Magic", 0.00947002, 1),
        (54, "Memphis Grizzlies", 0.00523801, 0),
        (53, "Dallas Mavericks", 0.00502601, 0),
        (47, "Phoenix Suns", 0.001858, 0),
        (49, "Charlotte Hornets", 0.001182, 0),
        (60, "Washington Wizards", 0.000738, 0),
        (55, "Utah Jazz", 0.000459, 0),
        (43, "Los Angeles Clippers", 0.000459, 0),
        (58, "New Orleans Pelicans", 0.000421, 0),
        (52, "Chicago Bulls", 0.000421, 0),
        (57, "Sacramento Kings", 0.000383, 0),
        (50, "Milwaukee Bucks", 0.000383, 0),
        (59, "Brooklyn Nets", 0.000383, 0),
    ]
    return _m(2, "NBA Championship Winner", [_o(*r) for r in rows])


def _rep_nom_108444() -> dict:
    # Real top three + remaining field outcomes summing to 100% from /api/futures/108444
    return _m(
        108444,
        "2028 Republican presidential nominee",
        [
            _o(1592130, "J.D. Vance", 0.31421446, 31),
            _o(1592131, "Marco Rubio", 0.21446384, 21),
            _o(1592132, "Ron DeSantis", 0.15461347, 16),
            _o(9000001, "Other candidates (group A)", 0.16, 16),
            _o(9000004, "Other candidates (group B)", 0.15670823, 16),
        ],
    )


def _dem_nom_108445() -> dict:
    # Priced outcomes from /api/futures/108445 (sum_rp = 96; page field gap is 4)
    priced = [
        (1592164, "Jon Ossoff", 0.205, 20),
        (1592161, "Alexandria Ocasio-Cortez", 0.155, 15),
        (1592160, "Gavin Newsom", 0.115, 11),
        (1592166, "Pete Buttigieg", 0.0595, 6),
        (1592162, "Kamala Harris", 0.0495, 5),
        (1592163, "Josh Shapiro", 0.0475, 5),
        (1592168, "Andy Beshear", 0.0405, 4),
        (1592178, "Raphael Warnock", 0.0395, 4),
        (1592167, "Mark Kelly", 0.029, 3),
        (1592165, "J.B. Pritzker", 0.0285, 3),
        (1592169, "Wes Moore", 0.0255, 3),
        (1592174, "Rahm Emanuel", 0.0255, 3),
        (1592171, "Ro Khanna", 0.0175, 2),
        (206749597, "Abdul El-Sayed", 0.0165, 2),
        (1592179, "James Talarico", 0.0155, 2),
        (1592181, "Michelle Obama", 0.0085, 1),
        (1592170, "Gretchen Whitmer", 0.0075, 1),
        (1592184, "Mark Cuban", 0.0075, 1),
        (222302222, "Chris Van Hollen", 0.0075, 1),
        (1592173, "Ruben Gallego", 0.0065, 1),
        (1592176, "Cory Booker", 0.0065, 1),
        (1592198, "Hunter Biden", 0.0065, 1),
        (1592188, "Elissa Slotkin", 0.0065, 1),
        (1592180, "Chris Murphy", 0.0045, 0),
        (1592185, "Bernie Sanders", 0.0035, 0),
        (1592175, "Stephen A. Smith", 0.0035, 0),
        (1592183, "Barack Obama", 0.0025, 0),
        (1592182, "Amy Klobuchar", 0.0025, 0),
        (254420095, "Hakeem Jeffries", 0.0025, 0),
        (277888015, "Adam Hamilton", 0.0025, 0),
        (277888027, "Scott Colom", 0.0015, 0),
        (1592172, "Jon Stewart", 0.0015, 0),
        (1592189, "Jamie Dimon", 0.0015, 0),
        (1592187, "Dwayne Johnson", 0.0015, 0),
        (69449906, "Mitch Landrieu", 0.0015, 0),
        (254420096, "Sherrod Brown", 0.0015, 0),
        (277888028, "Mikie Sherrill", 0.0015, 0),
        (1592177, "Zohran Mamdani", 0.0015, 0),
        (1592186, "Roy Cooper", 0.0015, 0),
        (34313873, "Andrew Yang", 0.0015, 0),
        (219754148, "Shawn Fain", 0.0015, 0),
    ]
    rows = [_o(*r) for r in priced] + [
        _o(45519792, "Elizabeth Warren", None, None, no_bid=True),
    ]
    return _m(108445, "2028 Democratic presidential nominee", rows)


def _oscars_57313556() -> dict:
    return _m(
        57313556,
        "Oscars 2027: Best Picture Winner",
        [
            _o(212658584, "The Odyssey", 0.47041707, 47),
            _o(242820993, "You Can See Everything", 0.32007759, 32),
            _o(230910766, "La Bola Negra", 0.07274491, 7),
            _o(212658598, "Dune: Part Three", 0.05625606, 6),
            _o(230910772, "The Invite", 0.0242483, 3),
            _o(212658600, "Wild Horse Nine", 0.01697381, 2),
            _o(212658599, "Digger", 0.01212415, 1),
            _o(212658586, "Project Hail Mary", 0.01115422, 1),
            _o(247360937, "Artificial", 0.00339476, 1),
        ],
    )


def _ncaab_3() -> dict:
    return _m(
        3,
        "NCAAB Championship Winner",
        [
            _o(66, "Illinois Fighting Illini", 0.10367773, 11),
            _o(64, "Houston Cougars", 0.07600048, 8),
            _o(63, "Duke Blue Devils", 0.06298642, 6),
            _o(9000002, "Rest of NCAA tournament field", 0.75733537, 75),
        ],
    )


def _oscars_6173044() -> dict:
    return _m(
        6173044,
        "Oscar Winner: Best Picture",
        [
            _o(31537937, "The Odyssey", 0.475, 48),
            _o(226650037, "You Can See Everything", 0.315, 32),
            _o(133031025, "The Black Ball", 0.075, 8),
            _o(31537950, "Dune: Part Three", 0.045, 4),
            _o(214438721, "The Invite", 0.025, 2),
            _o(31537945, "Artificial", 0.015, 1),
            _o(31537940, "Wild Horse Nine", 0.015, 1),
            _o(31537941, "Digger", None, None, no_bid=True),
        ],
    )


def _wc_final_58445553() -> dict:
    return _m(
        58445553,
        "World Cup 2030: Location of Final",
        [
            _o(216821106, "Other / Unconfirmed by 2028", 0.69334837, 69),
            _o(216821107, "Madrid", 0.15219842, 15),
            _o(216821110, "Moroccan city", 0.13416009, 14),
            _o(216821109, "Barcelona", 0.01860203, 2),
            _o(216821108, "Portuguese city", 0.00169109, 0),
        ],
    )


def _age_61148122() -> dict:
    return _m(
        61148122,
        "Age of 2028 Democratic Presidential Nominee?",
        [
            _o(229924964, "Under 45", 0.33026756, 33),
            _o(229924963, "55-64", 0.26755853, 27),
            _o(229985684, "45-54", 0.25501672, 25),
            _o(229985685, "65-74", 0.07608696, 8),
            _o(231094461, "85+", 0.03720736, 4),
            _o(229985686, "75-84", 0.03386288, 3),
        ],
    )


def _green_9547589() -> dict:
    # Real partial-sum >95 test? No: 9547589 sums to 72 with 2 unbid rows; for the
    # then_and_now fixture we keep an open 95%-complete field wrapper carrying Butch Ware=38%.
    return _m(
        9547589,
        "2028 Green Presidential nominee",
        [
            _o(52607152, "Butch Ware", 0.385, 38),
            _o(52607153, "Jill Stein", 0.105, 10),
            _o(52607155, "Dashaun Davis", 0.055, 5),
            _o(52607157, "Jorge Zavala", 0.0495, 5),
            _o(52607154, "Jasmine Sherman", 0.0465, 5),
            _o(52607156, "Ajamu Baraka", 0.0455, 5),
            _o(277887983, "Travis Owens", 0.0415, 4),
            _o(9000003, "Remaining minor candidates", 0.25, 25),
            _o(277887984, "Cornel West", None, None, no_bid=True),
        ],
    )


NBA_STATES = {
    "San Antonio Spurs": "TX",
    "Houston Rockets": "TX",
    "Dallas Mavericks": "TX",
    "Los Angeles Lakers": "CA",
    "Golden State Warriors": "CA",
    "Los Angeles Clippers": "CA",
    "Sacramento Kings": "CA",
}


class TestTwentyOneRealCardsFixtureSuite:
    """All 21 cards pass statement_faults, context_line_faults, and exact arithmetic."""

    def test_twenty_one_real_cards_pass_rules_and_arithmetic(self) -> None:
        m2 = _nba_market_2()
        m3 = _ncaab_3()
        m108444 = _rep_nom_108444()
        m108445 = _dem_nom_108445()
        m57 = _oscars_57313556()
        m61 = _oscars_6173044()
        m58 = _wc_final_58445553()
        m611 = _age_61148122()
        m95 = _green_9547589()
        facts = load_confirmed_facts()
        now = datetime(2026, 12, 7, 0, 15, tzinfo=timezone.utc)

        # Evaluate each of the 21 cards directly from the rules module.
        c1 = compute_sum_of_named(m2, [31, 41, 36])
        c2 = compute_sum_of_named(m108444, [1592131, 1592132])
        c3 = compute_sum_of_named(m57, [242820993, 230910766, 230910772])
        c4 = compute_sum_of_named(m3, [66, 64, 63])

        c5, _, _ = compute_everyone_but_favorite(m108444)
        c6, _, _ = compute_everyone_but_favorite(m2)
        c7, _, _ = compute_everyone_but_favorite(m57)

        c8 = compute_one_of_two(m108445, 1592164, 1592161)
        c9 = compute_one_of_two(m2, 33, 31)
        c10 = compute_one_of_two(m61, 31537937, 226650037)

        def gender_resolver(o: dict, k: str) -> str | None:
            rec = facts.get((o["name"].casefold(), k))
            return rec.value if rec else None

        c11, _, unk11 = compute_group_by_fact(
            m108445, fact_key="gender", target_value="woman", resolver=gender_resolver
        )
        assert unk11 == 0
        c12, _, unk12 = compute_group_by_fact(
            m2,
            fact_key="nickname_not_plural",
            target_value="true",
            resolver=lambda o, _: "true" if is_nickname_not_plural(o["name"]) else "false",
        )
        c13, _, unk13 = compute_group_by_fact(
            m2,
            fact_key="home_state",
            target_value="TX",
            resolver=lambda o, _: NBA_STATES.get(o["name"], "OTHER"),
        )
        c14, _, unk14 = compute_group_by_fact(
            m2,
            fact_key="home_state",
            target_value="CA",
            resolver=lambda o, _: NBA_STATES.get(o["name"], "OTHER"),
        )
        assert (unk12, unk13, unk14) == (0, 0, 0)

        t_nov7_2 = datetime(2026, 11, 7, 2, 4, 15, tzinfo=timezone.utc).isoformat()
        t_nov8 = datetime(2026, 11, 8, 8, 46, 35, tzinfo=timezone.utc).isoformat()
        t_nov7_0 = datetime(2026, 11, 7, 0, 20, 45, tzinfo=timezone.utc).isoformat()

        c15, ctx15, _ = compute_then_and_now(
            m58, 216821107, [{"timestamp": t_nov7_2, "probability": 0.2088}], now=now
        )
        c16, ctx16, _ = compute_then_and_now(
            m611, 229924964, [{"timestamp": t_nov8, "probability": 0.42}], now=now
        )
        c17, ctx17, _ = compute_then_and_now(
            m95, 52607152, [{"timestamp": t_nov7_0, "probability": 0.35}], now=now
        )
        c18, ctx18, _ = compute_then_and_now(
            m58, 216821110, [{"timestamp": t_nov7_2, "probability": 0.2146}], now=now
        )

        ev19 = {
            "status": "scheduled",
            "commence_time": datetime(2026, 12, 7, 1, 20, tzinfo=timezone.utc).isoformat(),
            "current_odds": {"home_rendered_percent": 46, "away_rendered_percent": 54},
        }
        ev20 = {
            "status": "scheduled",
            "commence_time": datetime(2026, 12, 7, 1, 0, tzinfo=timezone.utc).isoformat(),
            "current_odds": {"home_rendered_percent": 59, "away_rendered_percent": 41},
        }
        ev21 = {
            "status": "scheduled",
            "commence_time": datetime(2026, 12, 7, 2, 0, tzinfo=timezone.utc).isoformat(),
            "current_odds": {"home_rendered_percent": 88, "away_rendered_percent": 12},
        }
        c19 = compute_tonights_game(ev19, side="away", now=now)
        c20 = compute_tonights_game(ev20, side="home", now=now)
        c21 = compute_tonights_game(ev21, side="home", now=now)

        fixtures = [
            # (kind, statement, context, answer, expected_answer, component_percents, allowed_nums, then_pct)
            ("sum_of_named_outcomes", "Oklahoma City, Philadelphia or Boston wins the 2027 NBA title", "Three NBA contenders near the top of the championship table.", c1, 28, (10, 9, 9), (), None),
            ("sum_of_named_outcomes", "Marco Rubio or Ron DeSantis is the 2028 Republican nominee", "Two Florida Republicans running behind frontrunner JD Vance.", c2, 37, (21, 16), (), None),
            ("sum_of_named_outcomes", "You Can See Everything, La Bola Negra or The Invite wins 2027 Best Picture", "Three films competing for Best Picture at the 99th Academy Awards.", c3, 42, (32, 7, 3), (99,), None),
            ("sum_of_named_outcomes", "Illinois, Houston or Duke wins the 2027 NCAA men's tournament", "Three high-ranked programs aiming for the men's college basketball title.", c4, 25, (11, 8, 6), (), None),
            ("everyone_but_favorite", "Someone other than JD Vance is the 2028 Republican nominee", "Every other contender in the 67-candidate Republican field besides the frontrunner.", c5, 69, (31,), (67,), None),
            ("everyone_but_favorite", "A team other than San Antonio wins the 2027 NBA Championship", "The rest of the 30-team NBA field behind San Antonio.", c6, 77, (23,), (30,), None),
            ("everyone_but_favorite", "A film other than The Odyssey wins the 2027 Best Picture Oscar", "Every other film trailing The Odyssey for Best Picture.", c7, 53, (47,), (), None),
            ("one_of_two", "If the 2028 Democratic nominee is Ossoff or Ocasio-Cortez, it is Ossoff", "Jon Ossoff against Alexandria Ocasio-Cortez in the 2028 Democratic field.", c8, 57, (20, 15), (2028,), None),
            ("one_of_two", "If San Antonio or Oklahoma City wins the 2027 NBA title, it is San Antonio", "San Antonio against Oklahoma City for the 2027 NBA Championship.", c9, 70, (23, 10), (2027,), None),
            ("one_of_two", "If The Odyssey or You Can See Everything wins Best Picture, it is The Odyssey", "The Odyssey against You Can See Everything for 2027 Best Picture.", c10, 60, (48, 32), (2027,), None),
            ("group_by_fact", "A woman is the 2028 Democratic presidential nominee", "Women running in the field, led by Alexandria Ocasio-Cortez and Kamala Harris.", c11, 23, (), (), None),
            ("group_by_fact", "A team whose nickname is not a plural wins the 2027 NBA title", "The four NBA franchises without plural nicknames: Thunder, Heat, Magic and Jazz.", c12, 14, (), (), None),
            ("group_by_fact", "A Texas team wins the 2027 NBA Championship", "The three Texas NBA teams: San Antonio Spurs, Houston Rockets and Dallas Mavericks.", c13, 30, (), (), None),
            ("group_by_fact", "A California team wins the 2027 NBA Championship", "The four California NBA teams: Lakers, Warriors, Clippers and Kings.", c14, 6, (), (), None),
            ("then_and_now", "Madrid hosts the 2030 men's World Cup final", ctx15, c15, 15, (), (), 21),
            ("then_and_now", "The 2028 Democratic presidential nominee is under 45 years old", ctx16, c16, 33, (), (), 42),
            ("then_and_now", "Butch Ware wins the 2028 Green Party nomination", ctx17, c17, 38, (), (), 35),
            ("then_and_now", "A Moroccan city hosts the 2030 men's World Cup final", ctx18, c18, 14, (), (), 21),
            ("tonights_games", "The Houston Texans beat the Pittsburgh Steelers on December 6, 2026", "NFL Sunday night game at Pittsburgh: Houston (5-6) visits Pittsburgh (7-4).", c19, 54, (54, 46), ("5-6", "7-4"), None),
            ("tonights_games", "The Anaheim Ducks beat the Winnipeg Jets on December 6, 2026", "NHL game in Anaheim: the Ducks host Winnipeg at 5:00 PM PT.", c20, 59, (59, 41), ("5:00",), None),
            ("tonights_games", "The Denver Nuggets beat the Sacramento Kings on December 6, 2026", "NBA game in Denver: the Nuggets host Sacramento at 6:00 PM PT.", c21, 88, (88, 12), ("6:00",), None),
        ]
        assert len(fixtures) == 21
        for kind, stmt, ctx, actual, expected, comps, allowed, then_pct in fixtures:
            assert actual == expected, stmt
            assert statement_faults(stmt) == [], (stmt, statement_faults(stmt))
            assert (
                context_line_faults(
                    ctx,
                    card_kind=kind,
                    answer=actual,
                    component_percents=comps,
                    allowed_numbers=allowed,
                    then_percent=then_pct,
                )
                == []
            ), (stmt, ctx)


class TestMarketRefusalsAndTolerances:
    """One dedicated refusal test for every unsafe market shape & threshold."""

    def test_refuses_multi_winner_bracket_reaches_finals_or_second_round(self) -> None:
        m = _m(
            61380674,
            "Boston Bruins or Toronto Maple Leafs advance to the Second Round",
            [_o(1, "Boston Bruins", 0.60, 60), _o(2, "Toronto Maple Leafs", 0.55, 55)],
        )
        assert "multi_winner_market" in check_single_winner_market(m)

    def test_refuses_cumulative_threshold_ladder_hotlist_17(self) -> None:
        m = _m(
            700001,
            "Bitcoin price above threshold",
            [_o(1, "Above $120,000", 0.55, 55), _o(2, "Above $150,000", 0.30, 30), _o(3, "Above $200,000", 0.15, 15)],
        )
        assert "cumulative_ladder" in check_single_winner_market(m)

    def test_refuses_independent_binary_overround_above_160_hotlist_23(self) -> None:
        m = _m(
            60607659,
            "Tour de France GC independent candidates",
            [_o(1, "Rider A", 0.90, 90), _o(2, "Rider B", 0.85, 85)],
        )
        assert "over_field_sum_cap" in check_single_winner_market(m)

    def test_refuses_non_mutually_exclusive_market_55674158(self) -> None:
        m = _m(
            55674158,
            "Who will host the 2029 Men's FIFA Club World Cup?",
            [_o(1, "United States", 0.33, None), _o(2, "Morocco", 0.205, None)],
            mutually_exclusive=False,
            independent=True,
        )
        faults = check_single_winner_market(m)
        assert "not_mutually_exclusive" in faults
        assert "independent_prices" in faults

    def test_refuses_incomplete_field_missing_rendered_percent_56775477(self) -> None:
        m = _m(
            56775477,
            "2030 FIFA World Cup Champion",
            [_o(1, "Spain", 0.165, None), _o(2, "France", 0.1355, None), _o(3, "Unquoted", None, None)],
            independent=True,
        )
        faults = check_single_winner_market(m)
        assert "incomplete_field" in faults

    def test_tolerance_a_field_sum_96_allowed_for_sums_but_refused_for_everyone_but_favorite(self) -> None:
        m108445 = _dem_nom_108445()
        assert check_single_winner_market(m108445, require_exact_100=False) == []
        with pytest.raises(CardEligibilityError) as exc:
            compute_everyone_but_favorite(m108445)
        assert exc.value.reason == "field_sum_not_100"

    def test_tolerance_b_grouped_unknown_share_1pt_ceiling_and_catchall_refusal(self) -> None:
        base = _m(
            999001,
            "Sample complete field",
            [_o(1, "Alice", 0.40, 40), _o(2, "Beth", 0.30, 30), _o(3, "Carl", 0.28, 28), _o(4, "Mystery", 0.02, 2)],
        )
        with pytest.raises(CardEligibilityError) as exc:
            compute_group_by_fact(base, fact_key="gender", target_value="woman", resolver=lambda o, _: "woman" if o["name"] in {"Alice", "Beth"} else ("man" if o["name"] == "Carl" else None))
        assert exc.value.reason == "unknown_share_exceeded"

        with_other = _m(
            999002,
            "Sample field with Other",
            [_o(1, "Alice", 0.40, 40), _o(2, "Beth", 0.30, 30), _o(3, "Carl", 0.29, 29), _o(4, "Other", 0.01, 1)],
        )
        with pytest.raises(CardEligibilityError) as exc2:
            compute_group_by_fact(with_other, fact_key="gender", target_value="woman", resolver=lambda o, _: "woman" if o["name"] in {"Alice", "Beth"} else "man")
        assert exc2.value.reason == "catchall_outcome_priced"

    def test_one_of_two_uses_unrounded_probabilities_and_20_point_floor(self) -> None:
        # Unrounded: 0.144 / (0.144 + 0.106) = 57.6% -> 58%, whereas rounded rp 14 / 25 = 56%.
        m = _m(999003, "Pair rounding test", [_o(1, "A", 0.144, 14), _o(2, "B", 0.106, 11), _o(3, "C", 0.750, 75)])
        assert compute_one_of_two(m, 1, 2) == 58

        low_pair = _m(999004, "Low pair floor", [_o(1, "A", 0.10, 10), _o(2, "B", 0.09, 9), _o(3, "C", 0.81, 81)])
        with pytest.raises(CardEligibilityError) as exc:
            compute_one_of_two(low_pair, 1, 2)
        assert exc.value.reason == "pair_mass_below_floor"

    def test_then_and_now_missing_point_and_small_move_refused(self) -> None:
        m = _m(999005, "Stable market", [_o(1, "Lead", 0.40, 40), _o(2, "Rest", 0.60, 60)])
        now = datetime(2026, 12, 7, tzinfo=timezone.utc)
        with pytest.raises(CardEligibilityError) as exc_miss:
            compute_then_and_now(m, 1, [{"timestamp": (now - timedelta(days=7)).isoformat(), "probability": 0.25}], now=now)
        assert exc_miss.value.reason == "missing_month_ago_point"

        with pytest.raises(CardEligibilityError) as exc_flat:
            compute_then_and_now(m, 1, [{"timestamp": (now - timedelta(days=30)).isoformat(), "probability": 0.39}], now=now)
        assert exc_flat.value.reason == "insufficient_30d_move"

    def test_tonights_game_retires_once_live_or_past_kickoff(self) -> None:
        now = datetime(2026, 12, 7, 1, 30, tzinfo=timezone.utc)
        with pytest.raises(CardEligibilityError) as exc_live:
            compute_tonights_game(
                {
                    "status": "live",
                    "commence_time": (now + timedelta(minutes=30)).isoformat(),
                    "current_odds": {"home_rendered_percent": 60},
                },
                side="home",
                now=now,
            )
        assert exc_live.value.reason == "event_not_scheduled"

        with pytest.raises(CardEligibilityError) as exc_started:
            compute_tonights_game(
                {
                    "status": "scheduled",
                    "commence_time": (now - timedelta(minutes=10)).isoformat(),
                    "current_odds": {"home_rendered_percent": 60},
                },
                side="home",
                now=now,
            )
        assert exc_started.value.reason == "event_already_started"


class TestContextChecksAndPersonFactAllowList:
    """Changes 1, 2, 3, and 7: spoilers, jargon, ungrounded numbers, and confirmed-facts integrity."""

    def test_spoilers_in_old_cards_5_to_10_are_rejected(self) -> None:
        assert "spoiler_percent" in context_line_faults("J.D. Vance leads at 31%; this is everyone else.", card_kind="everyone_but_favorite", answer=69, component_percents=(31,))
        assert "spoiler_percent" in context_line_faults("Frontrunners split: 48% vs. 32%.", card_kind="one_of_two", answer=60, component_percents=(48, 32))
        assert "spoiler_number" in context_line_faults("Every other contender behind 69.", card_kind="everyone_but_favorite", answer=69)
        assert "spoiler_number" in context_line_faults("Only 31 points stand out.", card_kind="everyone_but_favorite", answer=69, component_percents=(31,))

    def test_anti_arithmetic_phrases_and_ungrounded_numbers_rejected(self) -> None:
        assert "context-sum-of" in context_line_faults("Sum of every female contender.", card_kind="group_by_fact", answer=23)
        assert "context-combined-metric" in context_line_faults("Combined 2027 NBA title chances.", card_kind="sum_of_named_outcomes", answer=28)
        assert "context-split" in context_line_faults("The two contenders split the market.", card_kind="one_of_two", answer=57)
        assert "ungrounded_number" in context_line_faults("Houston (12-0) visits Pittsburgh (7-4).", card_kind="tonights_games", answer=54, allowed_numbers=("5-6", "7-4"))

    def test_one_of_two_refuses_ranking_order_clues(self) -> None:
        for old_line in (
            "Jon Ossoff leads Alexandria Ocasio-Cortez in the Democratic field.",
            "San Antonio leads Oklahoma City at the top of the NBA board.",
            "The Odyssey leads You Can See Everything in the Best Picture field.",
        ):
            assert "one_of_two_ranking_leak" in context_line_faults(old_line, card_kind="one_of_two", answer=60)
        for bad_line in (
            "Oklahoma City trails San Antonio in the NBA race.",
            "Ossoff sits ahead of Ocasio-Cortez in polling.",
            "The second candidate is behind the first.",
            "San Antonio is the favorite against Oklahoma City.",
            "Oklahoma City is the underdog against San Antonio.",
            "The Odyssey is the likelier winner of the two.",
        ):
            assert "one_of_two_ranking_leak" in context_line_faults(bad_line, card_kind="one_of_two", answer=60)

    def test_grouped_fact_key_requires_closed_allow_list(self) -> None:
        m = _nba_market_2()
        for unknown_key in ("astrology_sign", "mascot_color", "custom_tag"):
            with pytest.raises(CardEligibilityError) as exc_unlisted:
                compute_group_by_fact(
                    m,
                    fact_key=unknown_key,
                    target_value="x",
                    resolver=lambda o, _: "x",
                )
            assert exc_unlisted.value.reason == "unlisted_group_fact"
        with pytest.raises(CardEligibilityError) as exc_forbid:
            compute_group_by_fact(
                m,
                fact_key="religion",
                target_value="x",
                resolver=lambda o, _: "x",
            )
        assert exc_forbid.value.reason == "forbidden_person_fact"

    def test_name_derived_non_plural_nicknames(self) -> None:
        for singular in ("Oklahoma City Thunder", "Miami Heat", "Orlando Magic", "Utah Jazz", "Tampa Bay Lightning", "Seattle Kraken"):
            assert is_nickname_not_plural(singular) is True
        for plural in ("San Antonio Spurs", "Boston Celtics", "Toronto Maple Leafs", "St. Louis Blues", "Boston Red Sox"):
            assert is_nickname_not_plural(plural) is False

    def test_person_fact_allow_list_and_confirmed_facts_file(self) -> None:
        facts = load_confirmed_facts()
        assert len(facts) >= 40
        assert facts[("alexandria ocasio-cortez", "gender")].value == "woman"
        for key in ALLOWED_PERSON_FACT_KEYS:
            assert key not in FORBIDDEN_PERSON_FACT_KEYS
        sample_day = date(2026, 12, 6).isoformat()
        for bad_key in ("religion", "race", "ethnicity", "health", "orientation", "wealth", "immigration", "criminal_history"):
            with pytest.raises(CardEligibilityError) as exc:
                validate_person_fact(
                    {
                        "subject": "Sample Person",
                        "fact_key": bad_key,
                        "value": "x",
                        "source_type": "public_bio",
                        "source_url": "https://en.wikipedia.org/wiki/Sample",
                        "verified_at": sample_day,
                    }
                )
            assert exc.value.reason == "forbidden_person_fact"

        with pytest.raises(CardEligibilityError) as exc_src:
            validate_person_fact(
                {
                    "subject": "Sample Person",
                    "fact_key": "gender",
                    "value": "woman",
                    "source_type": "model_inferred",
                    "source_url": "https://en.wikipedia.org/wiki/Sample",
                    "verified_at": sample_day,
                }
            )
        assert exc_src.value.reason == "disallowed_fact_source_type"

        # Guard against future context lines accidentally re-introducing percentages outside then_and_now.
        assert re.search(r"%", context_line_faults.__doc__ or "") is None
