"""Real-catalog title, rounding and join guards for #16813.

Every contest, entrant, place and price here is invented. Event families that the
diversity budget must recognise appear only as bare names, never as card copy.
"""

from __future__ import annotations

import itertools
import json
import subprocess
import sys

import pytest

from app.utils.derived_cu_review import review_batch, series_key
from app.utils.entity_verified_facts import (
    CrossWorldCandidate,
    propose_cross_world_shared_fact_duels,
)
from app.utils.graded_card import rendered_percent
from app.utils.guess_rodeo_card_kinds import (
    contest_title,
    outcome_label_class,
    propose_derived_market_rodeo_specs,
)
from app.utils.outcome_display import normalize_display_probs
from scripts import stage_derived_cu_candidates as staging

FIELDS = {
    "country": "country",
    "alma_mater": "college",
    "handedness": "playing_hand",
    "home_state": "state",
}


def _entity(sid, name, domain, kind="person", **facts):
    return {
        "seed_id": sid,
        "domain": domain,
        "name": name,
        "kind": kind,
        "verified_facts": {
            key: {
                "value": value,
                "source": "official_roster",
                "source_id": f"fixture-{sid}",
                "source_url": "https://github.com/fixture/roster",
                "property_id": FIELDS[key],
                "verified_at": "2000-01-01",
            }
            for key, value in facts.items()
        },
    }


def _birth(sid, name, domain, value, place, qid):
    row = _entity(sid, name, domain)
    row["verified_facts"]["birth_metro"] = {
        "value": value,
        "source": "wikidata",
        "source_id": qid,
        "source_url": f"https://www.wikidata.org/wiki/{qid}#P19",
        "property_id": "P19",
        "verified_at": "2000-01-01",
        "place_id": place,
    }
    return row


def _load(tmp_path, rows):
    path = tmp_path / "catalog.json"
    path.write_text(json.dumps({"schema_version": 1, "entities": rows}))
    return staging.load_catalog(path)


def _market(mid, name, entries, domain="golf", **extra):
    rows = []
    for i, entry in enumerate(entries):
        row = {"id": mid * 100 + i, "name": entry[0], "probability": entry[1]}
        if len(entry) > 2:
            row["rendered_percent"] = entry[2]
        rows.append(row)
    return {
        "id": mid,
        "domain": domain,
        "name": name,
        "status": "open",
        "mutually_exclusive": True,
        "outcomes": rows,
        **extra,
    }


TRIO = [("Ari Vale", 0.42), ("Bea Lake", 0.33), ("Cal Finch", 0.25)]


def _stage(*markets, catalog=None, **kw):
    return staging.stage(list(markets), catalog or {}, include_rodeo=True, **kw)


def _kinds(result):
    return sorted(c["card_kind"] for c in result["cards"])


def _copy(result):
    out = []
    for card in result["cards"]:
        if card["card_kind"] == "cross_world_duel":
            out += [card["side_a"]["prompt"], card["side_b"]["prompt"], card["hook"]]
        else:
            out += [card["prompt"], card["sub"]]
    return out


# Titles ------------------------------------------------------------------

GOOD_TITLES = {
    "Harbor Cup": "the Harbor Cup",
    "The Harbor Cup": "the Harbor Cup",
    "2099 Harbor Cup": "the 2099 Harbor Cup",
    "Harbor Cup Winner": "the Harbor Cup",
    "Harbor Cup Winner?": "the Harbor Cup",
    "Harbor\u00a0Cup Winner": "the Harbor Cup",
    "Harbor Cup: Winner": "the Harbor Cup",
    "Harbor Cup - Winner": "the Harbor Cup",
    "Harbor Cup \u2013 Winner": "the Harbor Cup",
    "Harbor Cup Winner 2099": "the 2099 Harbor Cup",
    "Harbor Cup: 2099 Winner": "the 2099 Harbor Cup",
    "Winner of the Harbor Cup": "the Harbor Cup",
    "Team to win the Harbor Cup": "the Harbor Cup",
    "Who will win the 2099 Harbor Cup?": "the 2099 Harbor Cup",
    "Which team will win the Harbor League": "the Harbor League",
    "Harbor League Champion": "the Harbor League Championship",
    "Harbor Open Champion": "the Harbor Open",
    "Harbor League: 2099 Champion": "the 2099 Harbor League Championship",
    "Harbor League Champion 2099": "the 2099 Harbor League Championship",
    "Harbor League: 2099 Eastern Conference Champion": "the 2099 Harbor League Eastern Conference",
    "Harbor League - North Division - Winner": "the Harbor League North Division",
    "2098-99 Harbor League Winner": "the 2098-99 Harbor League",
    "2098\u201399 Harbor League Winner": "the 2098-99 Harbor League",
    "2098/99 Harbor League Winner": "the 2098-99 Harbor League",
    "2098-2099 Harbor League Winner": "the 2098-99 Harbor League",
    "Harbor Champions League Winner": "the Harbor Champions League",
    "Harbor Bowl LXI Winner": "the Harbor Bowl LXI",
    "61st Harbor Bowl Winner": "the 61st Harbor Bowl",
    "Harbor 500 Winner": "the Harbor 500",
    "Harbor Cup Group A Winner": "the Harbor Cup Group A",
    "Harbor League MVP": "Harbor League MVP",
    "Harbor League Most Valuable Player Winner": "Harbor League Most Valuable Player",
    "Harbor Rookie of the Year": "Harbor Rookie of the Year",
    "Best Picture": "Best Picture",
    "Laurel Awards: Best Director": "Best Director at the Laurel Awards",
    "2099 Laurel Awards: Best Director Winner": "Best Director at the 2099 Laurel Awards",
    "Laurel Awards Best Picture": "Best Picture at the Laurel Awards",
    "Who will win Best Picture at the 2099 Laurel Awards?": "Best Picture at the 2099 Laurel Awards",
    "Baking Under Lights Season 4 Winner": "Baking Under Lights Season 4",
    "Best Picture 2099": "Best Picture 2099",
    "Best Actor in a Leading Role": "Best Actor in a Leading Role",
    "Outstanding Lead Actress in a Comedy Series Winner": "Outstanding Lead Actress in a Comedy Series",
    "Laurel Awards: Album of the Year": "Album of the Year at the Laurel Awards",
    "Laurel Awards 2099: Best Sound": "Best Sound at the 2099 Laurel Awards",
    "Harbor League Defensive Player of the Year": "Harbor League Defensive Player of the Year",
    "Harbor League Most Improved Player": "Harbor League Most Improved Player",
    "Harbor League Golden Boot": "the Harbor League Golden Boot",
    "Harbor League MVP 2099": "the 2099 Harbor League MVP",
    "Harbor Cup Winner (2099)": "the 2099 Harbor Cup",
    "Harbor Cup 2099: Winner": "the 2099 Harbor Cup",
    "Champions League Winner": "the Champions League",
    "Harbor Cup: Who will win?": "the Harbor Cup",
    "What team will win the Harbor Cup?": "the Harbor Cup",
    "Who will be the 2099 Harbor Cup champion?": "the 2099 Harbor Cup",
    "Which nation will win the Harbor World Cup?": "the Harbor World Cup",
    "Winner: Harbor Cup": "the Harbor Cup",
    "Harbor Grand Prix: Race Winner": "the Harbor Grand Prix",
    "Harbor Open - Women's Singles Winner": "the Harbor Open Women's Singles",
    "Harbor Marathon Men's Winner": "the men's Harbor Marathon",
    "Harbor Games Men's Hockey Gold Medal": "the Harbor Games Men's Hockey Gold Medal",
    "Harbor 300 Winner": "the Harbor 300",
    "Tour of Harbor Winner": "the Tour of Harbor",
    "Tour de Harbor": "the Tour de Harbor",
    "NFC East Winner": "the NFC East",
    "Which team will be Harbor League champion?": "the Harbor League Championship",
    "Harbor Players Championship": "the Harbor Players Championship",
    "Harbor Time Person of the Year": "Harbor Time Person of the Year",
    "Serie A Winner": "Serie A",
    "Harborian Open": "the Harborian Open",
    "Harbor League Regular Season Champion": "the Harbor League Regular Season Championship",
    "Harbor League Playoffs Winner": "the Harbor League Playoffs",
    "Dancing with the Stars Winner": "Dancing with the Stars",
    "Top Chef Winner": "Top Chef",
    "Major League Soccer Champion": "the Major League Soccer Championship",
    "Copa del Harbor Winner": "Copa del Harbor",
    "Miss Harbor Winner": "Miss Harbor",
    "Harbor Masters 1000 Winner": "the Harbor Masters 1000",
    "Laurel Awards 2099 Best Picture": "Best Picture at the 2099 Laurel Awards",
    "The Baking Tent Winner": "the Baking Tent",
    "Harborton Men's Singles": "the Harborton Men's Singles",
    "College Football Playoff National Championship Winner": "the College Football Playoff National Championship",
    "Harbor Island Season 14 Winner": "Harbor Island Season 14",
    "Harbor Bay of Northern Lakes Invitational Cup": "the Harbor Bay of Northern Lakes Invitational Cup",
}


@pytest.mark.parametrize("raw,target", GOOD_TITLES.items())
def test_contest_titles_become_one_plain_win_target(raw, target):
    title, win_target, reason = contest_title(raw)
    assert (win_target, reason) == (target, None)
    assert win_target in (title, f"the {title}")


BAD_TITLES = {
    "multi_winner_market": (
        "Harbor League Top Four Finish",
        "Harbor League Top-4 Finish Winner",
        "Harbor Cup Finalists",
        "Harbor Cup Semi-Finalist",
        "Reach the Harbor Cup Final",
        "Harbor League To Be Relegated",
        "Harbor League Relegation",
        "Harbor League Promotion",
        "Harbor League Playoff Teams",
        "Harbor League Playoff Berth",
        "Harbor League Qualifiers",
        "Harbor League Division Winners",
        "Harbor League Champions 2099",
        "Harbor League Division Winner",
        "Harbor Cup Group Stage Winner",
        "Harbor League Medal Winner",
        "Harbor League Podium Finish",
        "Harbor League Championship Game Matchup",
        "Laurel Awards nominees",
        "Laurel Prize shortlist",
        "Which team will win a Harbor League division?",
        "Who will win both Harbor Cup and Lake Cup?",
        "Who will win the Harbor Cup and the Lake Cup?",
        "Harbor Team of the Year",
    ),
    "not_a_win_title": (
        "Harbor League Wooden Spoon Winner",
        "Harbor League Last Place",
        "Harbor Cup Runner-Up",
        "Harbor Cup Second Place Winner",
        "Harbor League First Coach Fired",
        "First Eliminated in the Harbor Cup",
    ),
    "betting_jargon_title": (
        "Harbor Cup Odds",
        "Harbor Cup \u00d6dds Winner",
        "Harbor League Futures",
        "Harbor Cup Outright Winner",
        "Harbor Cup Winner Betting",
        "Harbor Cup Winner Prop",
        "Harbor Cup Winner Market",
        "Harbor Cup Spread Winner",
        "Harbor Cup Handicap Winner",
        "Harbor Cup Each-Way Winner",
        "Harbor Cup Winner (Yes)",
        "Harbor Cup Winner Yes/No",
        "Harbor Cup Payout Winner",
    ),
    "head_to_head_title": (
        "Harbor Otters vs Lake Comets Winner",
        "Harbor Otters v Lake Comets Cup",
        "Harbor Otters versus Lake Comets Championship",
    ),
    "superlative_or_state_title": (
        "Largest company at the Harbor Open",
        "Best AI model by June",
        "Next Harbor Cup",
        "First Harbor Cup Winner",
        "Most Harbor Awards",
        "Harbor League Champion at the end of 2099",
    ),
    "interrogative_title": (
        "Will Ari Vale win the Harbor Cup?",
        "Which company has the best model in the Harbor Challenge",
        "Harbor Cup?",
    ),
    "measure_or_count_title": (
        "Margin of victory in the Harbor Cup",
        "Number of goals in the Harbor Cup",
        "Host of the Harbor Cup",
    ),
    "title_not_contest": (
        "Harbor Bank decision in January",
        "Best AI model in Harbor",
        "Harbor Cup Host",
        "Harbor Movie Title",
        "Harbor AI Race",
        "Senate Vote",
        "99th Laurel Awards",
        "2099 Winner",
        "Winner of the race",
        "Harbor",
    ),
    "unsafe_title": (
        "Harbor Cup at 50",
        "2098-30 Harbor Cup Winner",
        "2098 Harbor Cup Winner 2099",
        "\u0397arbor Cup Winner",
        "Harbor\u200b Cup Winner",
        "Harbor\nCup",
        "",
        None,
        7,
    ),
}


@pytest.mark.parametrize(
    "reason,raw", [(reason, raw) for reason, rows in BAD_TITLES.items() for raw in rows]
)
def test_titles_that_are_not_one_win_are_refused_for_the_right_reason(reason, raw):
    assert contest_title(raw) == (None, None, reason)
    if isinstance(raw, str):
        result = _stage(_market(1, raw, TRIO))
        assert result["cards"] == [] and result["rejected_markets"] == {reason: 1}


# Titles a red team got onto a card before the title grammar was closed. Each one
# would have printed a false, meaningless or many-winner statement.
RED_TEAM_TITLES = {
    "a fact about the winner": (
        "Harbor Open: Nationality of the Winner",
        "Harbor Pageant: Home State of Winner",
        "Nationality of Harbor Cup Winner",
        "Manufacturer of Harbor 500 Winner",
        "Opponent of Harbor League Champion",
        "Harbor Open: Caddie of the Winner",
        "Harbor Bowl: Color of Liquid Poured on Winner",
        "Harbor Cup First Time Winner",
        "Cover of Harbor Player of the Year",
    ),
    "the winner's group, not the winner": (
        "Which country will win the Harbor Open?",
        "Which school will win the Harbor Trophy?",
        "Which film will win Best Actress?",
        "Which actor will win Best Picture?",
        "Team to win Harbor League MVP",
    ),
    "one race or tournament, not the season": (
        "Harbor Cup Series: Race Winner",
        "Harbor Truck Series - Race Winner",
        "Harbor Conference: Tournament Winner",
        "SEC: Tournament Winner",
        "Harbor Tour: Tournament Winner",
    ),
    "an office or a vote": (
        "Harbor Leadership Winner",
        "Harbor County Winner",
        "Harbor Party Chair Winner",
        "Harbor Council Winner",
        "Harbor Conclave Winner",
        "Harbor Speakership Contest",
        "Harbor Senate Contest",
        "Harbor Mayor Contest Winner",
    ),
    "a day that will pass": (
        "Who will win this weekend's Harbor Open?",
        "Saturday's Harbor Bowl",
        "This Year's Harbor Cup",
        "Who will win tonight's Harbor Cup?",
    ),
    "several winners": (
        "Harbor Physics Prize Winner",
        "Harbor Lifetime Achievement Award",
        "Harbor Fellowship Prize",
        "Harbor League Conference Finals",
        "NBA Conference Finals Winner",
        "Harbor League Conference Championship",
        "Harbor League Division Title",
        "Harbor Cup Semi-Final",
        "Harbor Cup Quarterfinal Winner",
        "Harbor Cup Third Round Winner",
        "Harbor League Week Nine Winner",
        "Harbor League Matchday Winner",
        "Harbor League Playoff Game Winner",
        "Harbor Cup Regional Winner",
        "Harbor League Wildcard Winner",
        "Harbor Games Gold Medal",
        "Harbor Prize in Chemistry",
        "Harbor Peace Prize",
        "Harbor Gold Glove Winner",
        "Harbor League Division 2099: Winner",
        "Harbor Cup Heat 2099: Winner",
        "Harbor League Player of the Month 2099",
        "Who will win Harbor Awards?",
        "Who will win over Harbor Voters?",
        "Who will win Harbor State?",
    ),
    "a side market": (
        "Laurel Awards: Best Picture Presenter",
        "Laurel Awards: Best Picture Snub",
        "Laurel Awards: Best Director to Skip Ceremony",
        "Halftime Performer Harbor Bowl",
        "Quarterback Harbor Bowl",
        "Commissioner Harbor League",
        "Attending Harbor Bowl",
        "Boycott Harbor Cup",
        "Harborvision Jury Winner",
        "Harbor Island Immunity Winner",
        "Who will win Harborton playoffs?",
        "Halftime Performer - Harbor Bowl",
        "Top Goalscorer - Harbor Cup",
        "Broadcaster - Harbor League",
        "Host City 2099 Harbor Cup",
        "Leaving the Harbor League",
        "Harbor Cup to be cancelled",
        "Harbor Cup with most viewers",
        "Harbor Championship at Lakeside Attendance",
    ),
    "another scope or a state": (
        "Tour of Harbor Sprint Winner",
        "Tour of Harbor Mountain Classification Winner",
        "Tour of Harbor Young Rider Winner",
        "Harbor Women's Open Men's Winner",
        "Harbor 2050 Climate Prize",
        "Harbor Open Top American Winner",
        "Harbor Open American Winner",
        "Harbor Open First Round Leader Winner",
        "Harbor Grand Prix Pole Winner",
        "Harbor Grand Prix Fastest Lap Winner",
        "Harbor Cup First Half Winner",
        "Harbor Cup To Nil Winner",
        "Harbor Open Gross Winner",
        "Harbor Cup (Regular Time) Winner",
        "Harbor Cup Winner (Regular Time)",
        "Harbor Cup without Ari Vale Winner",
        "Harbor League Reigning Champion",
        "Harbor Heavyweight Champion",
        "Harbor Undisputed Champion",
        "Harbor Song Chart Winner",
        "Harbor Lawsuit Winner",
    ),
    "betting language": (
        "Harbor Cup Heavy Fav Winner",
        "Harbor Cup Dead Heat Winner",
        "Harbor Cup Double Chance Winner",
        "Harbor Cup ATS Winner",
        "Harbor Cup ML Winner",
        "Harbor Cup Trifecta Winner",
        "Harbor Cup Hedge Winner",
        "Harbor Cup Consensus Winner",
        "Harbor Cup YES Winner",
        "Harbor Cup Hand-icap Winner",
        "Harbor Cup O.d.d.s. Winner",
        "Harbor Cup \u1d0fdds Winner",
        "Harbor Cup \u00f8dds Winner",
        "Harbor Cup [YES] Winner",
        "Harbor Cup \U0001f525 Winner",
        "Odds-On Classic",
        "Longshot Stakes",
    ),
    "more or less than one contest": (
        "Who will win two Harbor Cups?",
        "Who will win just one Harbor Cup?",
        "Who will win Harbordon and Lake Open?",
        "Who will win Harborliga and Harbor Cup?",
        "Who will win Three Harbor Titles?",
    ),
    "a condition after the name": (
        "Who will win Harbordon again?",
        "Who will win Harbordon easily?",
        "Who will win Harbordon when Ari Vale retires?",
        "Who will win Harbordon if Ari Vale withdraws?",
        "Who will win Harbordon despite injury?",
    ),
    "news with a contest's noun and no winner": (
        "Buying Harbor League",
        "Relocating Harbor League",
        "Quits Harbor Tour",
        "Misses Harbor Open",
        "Enter Harbor Open",
        "Return Harbor Tour",
        "Ban Harbor League",
        "Announces Harbor Tour",
        "Sold Out Harbor Tour",
        "DJ Harbor Bowl",
        "Ad Harbor Bowl",
        "Harbor Press Conference",
        "Harbor Peace Conference",
        "2099 Harbor Earnings Conference",
        "Harbor Legal Challenge",
        "Harbor Airport Open",
        "Harbor Farewell Tour",
        "2099 Harbor Reunion Tour",
        "Harbor Drama Series",
        "2099 Harbor League Playoffs",
    ),
    "a winner of something that is not a contest": (
        "Harbor Rights Winner",
        "Harbor Merger Winner",
        "Harbor Arbitration Winner",
        "Harbor Raffle Winner",
        "Harbor Jackpot Winner",
        "Harbor Sweepstakes Winner",
        "Harbor Cut Winner",
        "Harbor Undercard Winner",
        "Harbor Front Nine Winner",
        "Harbor Fantasy MVP Winner",
        "Harbor League Unofficial MVP Winner",
    ),
}


@pytest.mark.parametrize(
    "raw", [raw for rows in RED_TEAM_TITLES.values() for raw in rows]
)
def test_titles_that_only_look_like_one_contest_are_refused(raw):
    title, target, reason = contest_title(raw)
    assert title is target is None and reason
    result = _stage(_market(1, raw, TRIO))
    assert result == {"cards": [], "rejected_markets": {reason: 1}}


@pytest.mark.parametrize("raw", GOOD_TITLES)
def test_every_supported_shape_yields_clean_cards_without_catalog_help(raw):
    result = _stage(_market(1, raw, TRIO))
    assert "everyone_but_favorite" in _kinds(result) and "one_of_two" in _kinds(result)
    for line in _copy(result):
        assert (
            ":" not in line
            and "?" not in line
            and "  " not in line
            and ".." not in line
        )
        assert "the the" not in line.lower() and "Winner" not in line


def test_year_in_the_title_no_longer_loses_cards(tmp_path):
    plain = _kinds(_stage(_market(1, "Harbor Cup", TRIO)))
    assert _kinds(_stage(_market(1, "2099 Harbor Cup", TRIO))) == plain
    assert plain == ["everyone_but_favorite", "one_of_two", "sum_of_named_outcomes"]


def test_a_title_number_that_equals_a_shown_percent_still_blocks_the_card():
    # 33 is one of the displayed values, so a season ending in 33 would leak it.
    result = _stage(_market(1, "2032-33 Harbor League Winner", TRIO))
    assert result == {"cards": [], "rejected_markets": {}}
    assert _stage(_market(1, "2033-34 Harbor League Winner", TRIO))["cards"]


@pytest.mark.parametrize(
    "title,share",
    [
        ("42nd Harbor Cup Winner", 0.42),
        ("Harbor Bowl XLII", 0.42),
        ("Forty-Two Lakes Cup", 0.42),
        ("Harbor 42K Classic", 0.42),
        ("Fiftieth Harbor Cup", 0.50),
        ("Harbor Bowl L", 0.50),
    ],
)
def test_a_number_spelled_another_way_still_blocks_the_card(title, share):
    rows = [
        ("Ari Vale", share),
        ("Bea Lake", 0.33),
        ("Cal Finch", round(0.67 - share, 2)),
    ]
    assert _stage(_market(1, title, rows))["cards"] == []
    moved = [("Ari Vale", 0.47), ("Bea Lake", 0.31), ("Cal Finch", 0.22)]
    assert contest_title(title)[2] or _stage(_market(1, title, moved))["cards"]


def test_a_tail_row_too_small_to_be_an_answer_does_not_block_a_named_number():
    rows = [
        ("Ari Vale", 0.42),
        ("Bea Lake", 0.33),
        ("Cal Finch", 0.24),
        ("Dev Bean", 0.01),
    ]
    result = _stage(_market(1, "Formula 1 Harbor Grand Prix Winner", rows))
    assert _kinds(result) == ["everyone_but_favorite", "one_of_two"]


def test_a_number_inside_a_printed_name_blocks_only_the_cards_that_print_it():
    rows = [("Harbor 49ers", 0.49), ("Bea Lake", 0.31), ("Cal Finch", 0.20)]
    lines = _copy(_stage(_market(1, "Harbor Cup", rows, domain="football")))
    assert lines and not any("49ers" in line for line in lines)


def test_long_sub_lines_use_the_sub_limit_not_the_prompt_limit():
    names = [
        ("Ariadne Valewright", 0.42),
        ("Beatrix Lakehurst", 0.33),
        ("Calliope Finchley", 0.25),
    ]
    title = "Harbor Bay of Northern Lakes Invitational Cup"
    subs = [c["sub"] for c in _stage(_market(1, title, names))["cards"]]
    assert any(90 < len(s) <= 160 for s in subs)


def test_named_sum_falls_back_to_two_names_when_three_do_not_fit():
    names = [
        ("Ariadne Valewright", 0.40),
        ("Beatrix Lakehurst", 0.25),
        ("Calliope Finchley", 0.20),
        ("Dominique Beanfield", 0.15),
    ]
    result = _stage(_market(1, "Harbor League Championship", names))
    (card,) = [c for c in result["cards"] if c["card_kind"] == "sum_of_named_outcomes"]
    assert card["formula"]["outcome_ids"] == [101, 102]
    assert len(card["prompt"]) <= 90


# Market flags ------------------------------------------------------------


@pytest.mark.parametrize(
    "patch,reason",
    [
        ({"status": "closed"}, "not_open"),
        ({"mutually_exclusive": False}, "not_mutually_exclusive"),
        ({"mutually_exclusive": None}, "not_mutually_exclusive"),
        ({"mutually_exclusive": 1}, "not_mutually_exclusive"),
        ({"outcome_prices_are_independent": True}, "independent_prices"),
        ({"outcome_prices_are_independent": 0}, "independent_prices"),
        ({"domain": ""}, "missing_domain"),
        ({"sub": "hint"}, "unexpected_market_field"),
        ({"outcomes": None}, "missing_outcomes"),
    ],
)
def test_each_market_refusal_names_its_own_reason(patch, reason):
    market = _market(1, "Harbor Cup", TRIO)
    market.update(patch)
    assert _stage(market) == {"cards": [], "rejected_markets": {reason: 1}}


def test_a_null_independence_flag_means_unknown_not_independent():
    market = _market(1, "Harbor Cup", TRIO, outcome_prices_are_independent=None)
    assert _stage(market)["cards"]


# Outcome rows ------------------------------------------------------------


@pytest.mark.parametrize(
    "name,expected",
    [
        ("Ari Vale", ""),
        ("Over the Hill Gang", ""),
        ("Harbor 49ers", ""),
        ("Other", "catchall"),
        ("Any other player", "catchall"),
        ("Another team", "catchall"),
        ("Rest of the field", "catchall"),
        ("Rest of field", "catchall"),
        ("The rest", "catchall"),
        ("Field (all others)", "catchall"),
        ("Not listed", "catchall"),
        ("Unlisted player", "catchall"),
        ("Eastland player", "catchall"),
        ("Anyone but Ari Vale", "catchall"),
        ("Write-in", "catchall"),
        ("To be announced", "catchall"),
        ("Winner of Semifinal A", "placeholder"),
        ("Qualifier 3", "placeholder"),
        ("Independent", "catchall"),
        ("Season cancelled", "no_winner"),
        ("Event cancelled", "no_winner"),
        ("Shared", "no_winner"),
        ("Co-winners", "no_winner"),
        ("Joint winners", "no_winner"),
        ("Vacant", "no_winner"),
        ("Title vacant", "no_winner"),
        ("Dead heat", "no_winner"),
        ("Two-way tie", "no_winner"),
        ("Tie for first", "no_winner"),
        ("The draw", "no_winner"),
        ("No Cup", "no_winner"),
        ("No recipient", "no_winner"),
        ("Award withheld", "no_winner"),
        ("Cup not held", "no_winner"),
        ("Undecided", "no_winner"),
        ("Unresolved", "no_winner"),
        ("Not to be awarded", "no_winner"),
        ("Won't be held", "no_winner"),
        ("Player not listed", "catchall"),
        ("No-one", "no_winner"),
        ("Noone", "no_winner"),
        ("Dead-heat", "no_winner"),
        ("It ends in a tie", "no_winner"),
        ("Joint first", "no_winner"),
        ("Shared title", "no_winner"),
        ("Two winners", "no_winner"),
        ("Both", "no_winner"),
        ("Result voided", "no_winner"),
        ("Called off", "no_winner"),
        ("Season suspended", "no_winner"),
        ("Rained out", "no_winner"),
        ("Season not completed", "no_winner"),
        ("Event does not take place", "no_winner"),
        ("Doesn't happen", "no_winner"),
        ("Award not given", "no_winner"),
        ("Never held", "no_winner"),
        ("Inconclusive", "no_winner"),
        ("No Harbor Cup", "no_winner"),
        ("No Way Out", ""),
        ("Lake City", ""),
        ("Harbor State", ""),
        ("Hana Song", ""),
        ("Harbor Boat Club", ""),
        ("A rookie", "catchall"),
        ("Player to be named", "catchall"),
        ("Top seed", "placeholder"),
        ("Bye", "placeholder"),
        ("Sam Tie", ""),
        ("Drew Drawbridge", ""),
        ("Film A", "placeholder"),
        ("Club A", "placeholder"),
        ("Driver 4", "placeholder"),
        ("Someone else", "catchall"),
        ("Tie", "no_winner"),
        ("No winner", "no_winner"),
        ("None of the above", "no_winner"),
        ("Not awarded", "no_winner"),
        ("Player A", "placeholder"),
        ("Contestant 7", "placeholder"),
        ("Team 3", "placeholder"),
        ("Yes", "range"),
        ("No", "range"),
        ("3 or more", "range"),
        ("Two to four", "range"),
        ("Before June", "range"),
        ("10-12", "range"),
        ("$5 billion", "range"),
        ("Ari Vale vs Bea Lake", "matchup"),
    ],
)
def test_outcome_labels_are_classified(name, expected):
    assert outcome_label_class(name) == expected


@pytest.mark.parametrize(
    "name", ["Yes", "3 or more", "Two to four", "Ari Vale vs Bea Lake"]
)
def test_range_and_matchup_rows_refuse_the_whole_field(name):
    result = _stage(_market(1, "Harbor Cup", [*TRIO[:2], (name, 0.25)]))
    assert result == {"cards": [], "rejected_markets": {"range_or_matchup_outcome": 1}}


@pytest.mark.parametrize(
    "name",
    [
        "Other",
        "Any other player",
        "Casey 9",
        "Mo Price",
        "Bea Lake or Cal Finch",
        "\u0410ri Moss",
    ],
)
@pytest.mark.parametrize("share", [0.05, 0.60])
def test_unnameable_rows_count_but_never_appear_in_copy(name, share):
    rest = 1 - share
    rows = [
        ("Ari Vale", rest / 2),
        ("Dev Bean", rest / 4),
        ("Ena Moss", rest / 4),
        (name, share),
    ]
    result = _stage(_market(1, "Harbor Cup", rows))
    assert result["cards"]
    assert not any(name in line for line in _copy(result))
    # When the unnameable row leads, nobody can be called "everyone but" it.
    assert ("everyone_but_favorite" in _kinds(result)) is (share < 0.5)


@pytest.mark.parametrize(
    "name",
    [
        "No winner",
        "Season cancelled",
        "Shared",
        "Two-way tie",
        "No Cup",
        "Washout",
        "Deadlock",
        "Hung",
        "Multiple",
        "Several",
        "Unawarded",
        "Forfeit",
        "Refund",
        "Push",
        "Lockout",
        "Strike",
        "Incomplete",
        "Null",
        "Ends early",
    ],
)
def test_a_possible_no_winner_blocks_someone_other_than_and_is_never_named(name):
    rows = [("Ari Vale", 0.42), ("Bea Lake", 0.33), (name, 0.25)]
    result = _stage(_market(1, "Harbor Cup", rows))
    assert _kinds(result) == ["one_of_two"]
    assert not any(name in line for line in _copy(result))


@pytest.mark.parametrize(
    "name",
    [
        "Ari Vale (eliminated)",
        "Ari Vale (WD)",
        "Ari Vale (won)",
        "Ari Vale (leader)",
        "Ari Vale (fav)",
        "Ari Vale (defending champion)",
        "Ari Vale -150",
        "Ari Vale 5/1",
        "Ari Vale has won",
        "Ari Vale by KO",
        "Ari Vale ML",
        "Ari Vale longshot",
        "Champion Ari Vale",
        "Ari Vale \u2705",
        "Ari Vale *",
        "Ari Vale fav\u0131rite",
        "Ari Vale \u1d0fdds",
        "Ari Vale O.d.d.s",
        "Not Ari Vale",
        "Ari Vale: Part Two",
        "Ari Vale DNF",
        "Ari Vale 2nd",
        "Ari Vale doubtful",
        "Ari Vale disqualified",
        "Ari Vale beats Dev Bean",
        "Ari Vale clinches",
        "Ari Vale questionable",
        "Ari Vale repeats",
        "Ari Vale seeded",
        "Ari Vale retiring",
        "Ari Vale over Dev Bean",
        "Ari Vale x Dev Bean",
        "Ari Vale MC",
        "Ari Vale CUT",
        "Ari Vale T2",
    ],
)
def test_a_status_or_hint_beside_a_name_is_counted_but_never_printed(name):
    result = _stage(
        _market(1, "Harbor Cup", [("Dev Bean", 0.36), (name, 0.31), *TRIO[1:2]])
    )
    assert not any("Ari Vale" in line for line in _copy(result))


@pytest.mark.parametrize(
    "name",
    ["Ludwig van der Vale", "Ana de la Lake", "Leonardo da Moss", "Isle of Harbor"],
)
def test_a_small_word_inside_a_name_still_prints(name):
    lines = _copy(
        _stage(_market(1, "Harbor Cup", [(name, 0.36), ("Dev Bean", 0.31), *TRIO[1:2]]))
    )
    assert any(name in line for line in lines)


@pytest.mark.parametrize("name", ["April", "August", "Seven", "Up", "1917"])
def test_one_plain_word_among_names_is_a_name_not_a_range(name):
    rows = [*TRIO[:2], (name, 0.25)]
    lines = _copy(_stage(_market(1, "Harbor Cup", rows)))
    assert lines and not any(name in line for line in lines)
    ladder = [("April", 0.42), ("May", 0.33), ("June", 0.25)]
    assert _stage(_market(1, "Harbor Cup", ladder))["rejected_markets"] == {
        "range_or_matchup_outcome": 1
    }


def test_null_columns_from_the_catalog_mean_not_supplied():
    # The verdict column is null until a market resolves, and the shown percent is optional.
    market = _market(1, "Harbor Cup", TRIO)
    for row in market["outcomes"]:
        row.update(is_winner=None, resolution_source=None, rendered_percent=None)
    assert _stage(market) == _stage(_market(1, "Harbor Cup", TRIO))


@pytest.mark.parametrize("share,ok", [(0.01, True), (0.02, False)])
def test_reserved_slots_are_tolerated_only_as_a_sliver(share, ok):
    rows = [("Ari Vale", 0.6), ("Bea Lake", 0.4 - share), ("Player A", share)]
    result = _stage(_market(1, "Harbor Cup", rows))
    assert bool(result["cards"]) is ok
    if not ok:
        assert result["rejected_markets"] == {"unnamed_outcome": 1}


@pytest.mark.parametrize(
    "name", ["Harold Vance Jr.", "J.J. Vale", "A. J. Moss", "Vale Inc."]
)
@pytest.mark.parametrize("place", [0, 1, 2])
def test_abbreviated_names_read_as_one_sentence(name, place):
    rows = [list(row) for row in TRIO]
    rows[place][0] = name
    result = _stage(_market(1, "Harbor Cup", rows))
    assert _kinds(result) == [
        "everyone_but_favorite",
        "one_of_two",
        "sum_of_named_outcomes",
    ]
    assert any(name in line for line in _copy(result))
    assert not any(".." in line for line in _copy(result))


@pytest.mark.parametrize(
    "name",
    [
        "Ari Vale. A sure thing",
        "Ari Vale. Bea is out",
        "Ari is ahead of Bea",
        "Ari Vale 50%",
        "Ari Vale, the favorite",
        "Ari Vale (likely)",
    ],
)
def test_hints_hidden_in_a_name_still_quarantine_the_field(name):
    result = _stage(_market(1, "Harbor Cup", [(name, 0.42), *TRIO[1:]]))
    assert result == {"cards": [], "rejected_markets": {"unsafe_outcome": 1}}


@pytest.mark.parametrize(
    "patch,reason",
    [
        ({"kalshi_no_bid": True}, "no_bid_outcome"),
        ({"kalshi_no_bid": None}, "no_bid_outcome"),
        ({"withheld": True}, "withheld_outcome"),
        ({"is_winner": True}, "resolved_outcome"),
        ({"resolution_source": "final"}, "resolved_outcome"),
        ({"bid": 0.4}, "unexpected_outcome_field"),
        ({"probability": None}, "invalid_probability"),
        ({"probability": float("nan")}, "invalid_probability"),
        ({"probability": "0.42"}, "invalid_probability"),
    ],
)
def test_each_row_refusal_names_its_own_reason(patch, reason):
    market = _market(1, "Harbor Cup", TRIO)
    market["outcomes"][2].update(patch)
    assert _stage(market) == {"cards": [], "rejected_markets": {reason: 1}}


def test_team_nicknames_pass_only_in_a_sports_domain():
    rows = [("Harbor Senators", 0.42), ("Lake Hurricanes", 0.33), ("Cal Finch", 0.25)]
    assert _stage(_market(1, "Harbor Cup", rows, domain="hockey"))["cards"]
    assert _stage(_market(1, "Harbor Cup", rows, domain="politics"))["cards"] == []
    # The nickname allowance never reaches the title.
    assert (
        _stage(_market(1, "Harbor Senate Race Cup", rows, domain="hockey"))["cards"]
        == []
    )


# Whole-field rounding ----------------------------------------------------


@pytest.mark.parametrize("order", list(itertools.permutations(range(3))))
def test_api_rounded_thirds_keep_the_original_allocation(order):
    rows = [
        ("Ari Vale", 0.18333333, 19),
        ("Bea Lake", 0.33333333, 33),
        ("Cal Finch", 0.48333333, 48),
    ]
    good = _market(1, "Harbor Cup", [rows[i] for i in order])
    assert _stage(good)["cards"]
    for wrong in ((18, 33, 49), (18, 34, 48), (19, 34, 47), (18, 33, 48)):
        moved = [(name, p, rp) for (name, p, _), rp in zip(rows, wrong, strict=True)]
        result = _stage(_market(1, "Harbor Cup", [moved[i] for i in order]))
        assert result == {"cards": [], "rejected_markets": {"stale_quote": 1}}


@pytest.mark.parametrize("order", list(itertools.permutations(range(3))))
@pytest.mark.parametrize(
    "prices,percents",
    [
        ((0.14563107, 0.37864078, 0.47572816), (14, 38, 48)),  # totals 1.00000001
        ((0.33333333, 0.33333333, 0.33333333), (34, 33, 33)),  # totals 0.99999999
        ((0.29, 0.29, 0.42), (29, 29, 42)),
        ((0.005, 0.495, 0.5), (1, 49, 50)),
    ],
)
def test_the_whole_field_is_allocated_once_in_any_row_order(order, prices, percents):
    names = ("Ari Vale", "Bea Lake", "Cal Finch")
    market = _market(1, "Harbor Cup", [(names[i], prices[i]) for i in order])
    field, _ = staging._field(market, {})
    shown = {row["name"]: row["rendered_percent"] for row in field["outcomes"]}
    assert shown == dict(zip(names, percents, strict=True))


def test_long_tail_fields_keep_their_full_hundred():
    # Rounding each of these rows alone shows 40 + 30 + 20 zeros, short of the 95 floor.
    rows = [
        ("Ari Vale", 0.402),
        ("Bea Lake", 0.302),
        *((f"Entrant {c}{c.lower()}n", 0.0148) for c in "CDEFGHIJKLMNOPQRSTUV"),
    ]
    field, _ = staging._field(_market(1, "Harbor Cup", rows), {})
    assert sum(row["rendered_percent"] for row in field["outcomes"]) == 100
    assert "everyone_but_favorite" in _kinds(_stage(_market(1, "Harbor Cup", rows)))


@pytest.mark.parametrize(
    "extra,ok", [(0.0, True), (0.00000001, True), (0.001, False), (0.3, False)]
)
def test_a_field_over_one_is_float_dust_or_refused(extra, ok):
    rows = [("Ari Vale", 0.42 + extra), *TRIO[1:]]
    result = _stage(_market(1, "Harbor Cup", rows))
    assert bool(result["cards"]) is ok
    assert result["rejected_markets"] == ({} if ok else {"over_round_field": 1})


def test_one_cent_floor_rows_show_zero_and_are_never_a_price(tmp_path):
    floor = 0.009999999999999998
    rows = [
        *((name, p, round(p * 100)) for name, p in TRIO),
        ("Dev Bean", floor, 0),
        ("Ena Moss", floor, 0),
    ]
    market = _market(1, "Harbor Cup", rows)
    assert _stage(market)["cards"]
    # Two unknown ceilings are more than the one point a verified group may hide.
    names = [row[0] for row in rows]
    catalog = _load(
        tmp_path,
        [
            _entity(i, n, "golf", country="Eastland" if i < 3 else "Westland")
            for i, n in enumerate(names, 1)
        ],
    )
    assert "group_by_fact" not in _kinds(_stage(market, catalog=catalog))
    market["outcomes"].pop()
    assert "group_by_fact" in _kinds(_stage(market, catalog=catalog))
    market["outcomes"][-1]["rendered_percent"] = 1
    assert _stage(market)["rejected_markets"] == {"stale_quote": 1}


def test_a_small_row_the_site_may_show_differently_never_enters_an_answer(tmp_path):
    """0.3, 0.2, 0.49 and 0.004 read 30, 20, 49, 0 alone and 30, 20, 49, 1 when scaled."""
    names = [
        ("Ari Vale", 0.3),
        ("Bea Lake", 0.2),
        ("Cal Finch", 0.49),
        ("Dev Bean", 0.004),
    ]
    places = ["Eastland", "Eastland", "Westland", "Westland"]
    catalog = _load(
        tmp_path,
        [
            _entity(i, n, "golf", country=c)
            for i, ((n, _), c) in enumerate(zip(names, places), 1)
        ],
    )
    cards = _stage(_market(1, "Harbor Cup", names), catalog=catalog)["cards"]
    groups = [
        c["formula"]["target_value"] for c in cards if c["card_kind"] == "group_by_fact"
    ]
    assert groups == ["Eastland"]
    assert not any("Dev Bean" in line for line in _copy({"cards": cards}))


PARITY_NAMES = ("Ari Vale", "Bea Lake", "Cal Finch", "Dev Bean")


@pytest.mark.parametrize(
    "prices",
    [
        (0.40, 0.30, 0.29, 0.01),
        (0.334, 0.333, 0.333, 0.01),
        (0.63, 0.34),
        (0.539, 0.451),
        (0.42, 0.33, 0.25),
        (0.5, 0.3, 0.19),
        (0.425, 0.325, 0.25, 0.01),
        (0.335, 0.335, 0.32, 0.01),
    ],
)
@pytest.mark.parametrize("flags", [None, False])
@pytest.mark.parametrize("normalized", [False, True])
def test_staged_percents_are_the_ones_the_site_shows_or_the_field_is_refused(
    prices, flags, normalized
):
    rows = [
        {"id": 100 + i, "name": n, "probability": p}
        for i, (n, p) in enumerate(zip(PARITY_NAMES, prices))
    ]
    if flags is not None:
        for row in rows:
            row["kalshi_no_bid"] = flags
    for order in itertools.permutations(rows):
        shown = [dict(row) for row in order]
        normalize_display_probs(shown)
        served = all("rendered_percent" in row for row in shown)
        # With no whole percent from the server, each client rounds the row alone.
        site = {
            r["id"]: r.pop("rendered_percent", rendered_percent(r["probability"]))
            for r in shown
        }
        given = shown if normalized else [dict(row) for row in order]
        market = _market(1, "Harbor Cup", []) | {"outcomes": given}
        try:
            field, _ = staging._field(market, {})
        except ValueError:
            assert not (normalized and served)  # The site's own form always stages.
            continue
        assert {row["id"]: row["rendered_percent"] for row in field["outcomes"]} == site


def test_a_partial_field_stages_only_when_the_percent_is_not_in_doubt():
    # The site may scale 0.63 and 0.34 to 65 and 35. Only a supplied percent settles it.
    rows = [("Ari Vale", 0.63), ("Bea Lake", 0.34)]
    assert _stage(_market(1, "Harbor Cup", rows))["rejected_markets"] == {
        "ambiguous_percents": 1
    }
    shown = [("Ari Vale", 0.63, 63), ("Bea Lake", 0.34, 34)]
    assert _stage(_market(1, "Harbor Cup", shown))["rejected_markets"] == {}


def test_float_dust_no_longer_drops_verified_groups(tmp_path):
    catalog = _load(
        tmp_path,
        [
            _entity(1, "Ari Vale", "golf", country="Eastland"),
            _entity(2, "Bea Lake", "golf", country="Eastland"),
            _entity(3, "Cal Finch", "golf", country="Westland"),
        ],
    )
    market = _market(
        1,
        "Harbor Cup",
        [("Ari Vale", 0.14563107), ("Bea Lake", 0.37864078), ("Cal Finch", 0.47572816)],
    )
    (group,) = [
        c
        for c in _stage(market, catalog=catalog)["cards"]
        if c["card_kind"] == "group_by_fact"
    ]
    assert group["answer_rp"] == 52 and group["unknown_mass"] == 0.0


def test_a_sum_that_rounding_pushed_off_by_more_than_a_point_is_dropped():
    # An incomplete field keeps row-by-row rounding: 11 + 11 + 11 against a true 31.5.
    rows = [
        ("Ari Vale", 0.645),
        ("Bea Lake", 0.105),
        ("Cal Finch", 0.105),
        ("Dev Bean", 0.105),
    ]
    assert "sum_of_named_outcomes" not in _kinds(_stage(_market(1, "Harbor Cup", rows)))


# Name matching and fact joins --------------------------------------------


@pytest.mark.parametrize(
    "seed,listed",
    [
        ("Zo\u00eb Vale", "Zoe\u0308 Vale"),
        ("Ari Vale", "ARI\u00a0 Vale"),
        ("Ari O'Vale", "Ari O\u2019Vale"),
        ("Ari Vale-Moss", "Ari Vale\u2011Moss"),
        ("Harold Vance Jr.", "Harold Vance Jr"),
    ],
)
def test_the_same_name_typed_differently_still_matches(tmp_path, seed, listed):
    catalog = _load(tmp_path, [_entity(1, seed, "golf", country="Eastland")])
    _, meta = staging._field(
        _market(1, "Harbor Cup", [(listed, 0.5), ("Bea Lake", 0.5)], domain="Golf"),
        catalog,
    )
    assert meta[100]["seed_id"] == 1


@pytest.mark.parametrize(
    "listed",
    [
        "Zoe Vale",
        "Zo\u00eb Vale Sr.",
        "Zo\u00eb",
        "Z. Vale",
        "Zo\u00eb Vale (Eastland)",
    ],
)
def test_a_similar_name_is_never_the_same_person(tmp_path, listed):
    catalog = _load(tmp_path, [_entity(1, "Zo\u00eb Vale", "golf", country="Eastland")])
    _, meta = staging._field(
        _market(1, "Harbor Cup", [(listed, 0.5), ("Bea Lake", 0.5)]), catalog
    )
    assert meta[100] is None


def test_two_spellings_of_one_name_in_a_field_are_ambiguous():
    rows = [("Zo\u00eb Vale", 0.42), ("Zoe\u0308 Vale", 0.33), ("Cal Finch", 0.25)]
    assert _stage(_market(1, "Harbor Cup", rows))["rejected_markets"] == {
        "ambiguous_entity": 1
    }


ALIASES = [
    ("Zoe Vale", "Zo\u00eb Vale"),
    ("J.J. Vale", "JJ Vale"),
    ("A. J. Vale", "A.J. Vale"),
    ("Ari Vale", "Ari Vale Jr."),
    ("Ari Vale Junior", "Ari Vale Jr"),
    ("Ari Vale-Moss", "Ari Vale Moss"),
    ("S\u00f8ren Vale", "Soren Vale"),
    ("Pawe\u0142 Vale", "Pawel Vale"),
    ("Lake Comets", "Lake Comets FC"),
    ("Ari Vale", "Ari Vale (Eastland)"),
]


@pytest.mark.parametrize("a,b", ALIASES)
def test_one_contender_listed_under_two_spellings_refuses_the_field(a, b):
    rows = [(a, 0.42), (b, 0.33), ("Cal Finch", 0.25)]
    result = _stage(_market(1, "Harbor Cup", rows, domain="football"))
    assert result == {"cards": [], "rejected_markets": {"ambiguous_entity": 1}}


@pytest.mark.parametrize(
    "a,b",
    [
        ("Harbor (OH)", "Harbor (FL)"),
        ("Harbor", "Harbor (OH)"),
        ("Loyal (Ill.)", "Loyal (Md.)"),
        ("Home (Ari Vale)", "Home (Bea Lake)"),
        ("FC Harbor", "AC Harbor"),
        ("Harbor II", "Harbor III"),
        ("Ari Vale Jr.", "Ari Vale Sr."),
    ],
)
def test_two_contenders_told_apart_by_a_note_are_both_kept(a, b):
    rows = [(a, 0.42), (b, 0.33), ("Cal Finch", 0.25)]
    assert (
        _stage(_market(1, "Harbor Cup", rows, domain="football"))["rejected_markets"]
        == {}
    )


@pytest.mark.parametrize("a,b", ALIASES)
def test_one_person_spelled_two_ways_never_duels_themselves(a, b):
    facts = {"country": "Eastland"}
    pair = [
        _candidate(1, "golf", 30, facts, name=a),
        _candidate(2, "tennis", 40, facts, name=b),
    ]
    assert propose_cross_world_shared_fact_duels(pair) == []


@pytest.mark.parametrize(
    "title,linked",
    [
        ("Laurel Awards: Best Picture", False),
        ("Harbor Album of the Year", False),
        ("Harbor Book Prize", False),
        ("Laurel Awards: Best Director", True),
        ("Laurel Awards: Best Actor in a Drama Series", True),
        ("Laurel Awards: Best Cinematography", False),
        ("Laurel Awards: Best Costume Design", False),
        ("Laurel Awards: Outstanding Drama Series", False),
        ("Harbor Artist of the Year", True),
        ("Harbor Prize", True),
    ],
)
def test_a_work_never_inherits_the_facts_of_a_person_with_its_name(
    tmp_path, title, linked
):
    catalog = _load(tmp_path, [_entity(1, "Ari Vale", "awards", country="Eastland")])
    market = _market(1, title, TRIO, domain="awards")
    if "Book" not in title:  # Banned word: the whole title is refused before any join.
        _, meta = staging._field(market, catalog)
        assert (meta[100] is not None) is linked
        market["outcomes"][0]["seed_id"] = 1
        assert staging._field(market, catalog)[1][100]["seed_id"] == 1
    else:
        assert _stage(market, catalog=catalog)["cards"] == []


def _pair_markets(p=0.32, q=0.42):
    return [
        _market(
            1, "Harbor Cup", [("Ari Vale", p), ("Unlisted One", 1 - p)], domain="golf"
        ),
        _market(
            2,
            "Laurel Prize",
            [("Dev Bean", q), ("Unlisted Two", 1 - q)],
            domain="awards",
        ),
    ]


def _duels(markets, catalog):
    return [
        c
        for c in staging.stage(markets, catalog)["cards"]
        if c["card_kind"] == "cross_world_duel"
    ]


@pytest.mark.parametrize("other,joined", [("Q900", False), ("Q800", True)])
def test_towns_that_share_a_name_are_not_the_same_birthplace(tmp_path, other, joined):
    catalog = _load(
        tmp_path,
        [
            _birth(1, "Ari Vale", "golf", "Springport", "Q800", "Q11"),
            _birth(2, "Dev Bean", "awards", "Springport", other, "Q12"),
            _birth(3, "Bea Lake", "golf", "Springport", other, "Q13"),
            _birth(4, "Cal Finch", "golf", "Westport", "Q801", "Q14"),
        ],
    )
    assert bool(_duels(_pair_markets(), catalog)) is joined
    groups = [
        c
        for c in _stage(_market(5, "Harbor Cup", TRIO), catalog=catalog)["cards"]
        if c["card_kind"] == "group_by_fact"
    ]
    assert bool(groups) is joined


@pytest.mark.parametrize("place", [None, "", "Springport", "Q0", 800])
def test_a_birthplace_needs_its_own_place_id(tmp_path, place):
    row = _birth(1, "Ari Vale", "golf", "Springport", "Q800", "Q11")
    if place is None:
        del row["verified_facts"]["birth_metro"]["place_id"]
    else:
        row["verified_facts"]["birth_metro"]["place_id"] = place
    with pytest.raises(ValueError):
        _load(tmp_path, [row])


def test_one_person_listed_in_two_worlds_never_duels_themselves(tmp_path):
    same_name = _load(
        tmp_path,
        [
            _entity(1, "Ari Vale", "golf", country="Eastland"),
            _entity(2, "Ari Vale", "awards", country="Eastland"),
        ],
    )
    markets = _pair_markets()
    markets[1]["outcomes"][0]["name"] = "Ari Vale"
    assert _duels(markets, same_name) == []
    same_id = _load(
        tmp_path,
        [
            _birth(1, "Ari Vale", "golf", "Springport", "Q800", "Q11"),
            _birth(2, "Dev Bean", "awards", "Springport", "Q800", "Q11"),
        ],
    )
    assert _duels(_pair_markets(), same_id) == []


def test_a_club_named_for_another_state_is_not_called_a_home_state_contender(tmp_path):
    rows = [
        _entity(1, "Ohio Otters", "football", "team", home_state="Indiana"),
        _entity(2, "Lake Comets", "football", "team", home_state="Indiana"),
        _entity(3, "Pine Rovers", "football", "team", home_state="Texas"),
        _entity(4, "Bay Gulls", "basketball", "team", home_state="Indiana"),
    ]
    catalog = _load(tmp_path, rows)
    club = _market(
        1,
        "Harbor Cup",
        [("Ohio Otters", 0.42), ("Lake Comets", 0.33), ("Pine Rovers", 0.25)],
        domain="football",
    )
    other = _market(
        2, "Lake Trophy", [("Bay Gulls", 0.30), ("Unlisted", 0.70)], domain="basketball"
    )
    cards = staging.stage([club, other], catalog)["cards"]
    assert [c["card_kind"] for c in cards] == ["cross_world_duel"]
    assert {cards[0]["side_a"]["seed_id"], cards[0]["side_b"]["seed_id"]} == {2, 4}


def _candidate(sid, topic, percent, facts, name=None):
    return CrossWorldCandidate(
        market_id=sid,
        outcome_id=sid,
        entity_id=sid,
        entity_name=name or f"Entrant {sid}",
        topic=topic,
        prompt=f"Entrant {sid} wins the Harbor Cup",
        percent=percent,
        entity_metadata={
            "verified_facts": {
                key: {
                    "value": value,
                    "source": "official_roster",
                    "source_id": f"{sid}-{key}",
                }
                for key, value in facts.items()
            }
        },
    )


@pytest.mark.parametrize("key", ["conference", "division"])
def test_a_conference_label_never_bridges_two_leagues(key):
    pair = [
        _candidate(1, "golf", 30, {key: "Eastern"}),
        _candidate(2, "tennis", 40, {key: "Eastern"}),
    ]
    assert propose_cross_world_shared_fact_duels(pair) == []


@pytest.mark.parametrize(
    "value,ok",
    [("0", True), ("true", True), ("3", False), ("no", False), ("false", False)],
)
def test_no_major_titles_yet_must_be_what_the_fact_says(value, ok):
    facts = {"career_titles_zero": value}
    pair = [_candidate(1, "golf", 30, facts), _candidate(2, "tennis", 40, facts)]
    assert bool(propose_cross_world_shared_fact_duels(pair)) is ok


def test_a_name_no_card_may_print_never_becomes_a_duel_side(tmp_path):
    def duels(name):
        catalog = _load(
            tmp_path,
            [
                _entity(1, name, "golf", country="Eastland"),
                _entity(2, "Dev Bean", "awards", country="Eastland"),
            ],
        )
        markets = _pair_markets()
        markets[0]["outcomes"][0]["name"] = name
        return _duels(markets, catalog)

    assert duels("Ari Vale")
    assert duels("April") == []


def test_a_contender_that_is_the_shared_place_is_skipped():
    facts = {"country": "Eastland"}
    pair = [
        _candidate(1, "golf", 30, facts, name="Eastland"),
        _candidate(2, "tennis", 40, facts),
    ]
    assert propose_cross_world_shared_fact_duels(pair) == []


def test_a_refused_fact_leaves_the_pair_free_for_its_next_fact():
    facts = {"country": "Eastland", "handedness": "left"}
    pair = [_candidate(1, "golf", 30, facts), _candidate(2, "tennis", 40, facts)]
    (best,) = propose_cross_world_shared_fact_duels(pair)
    (next_best,) = propose_cross_world_shared_fact_duels(
        pair, accept=lambda d: d.fact_key != best.fact_key
    )
    assert {best.fact_key, next_best.fact_key} == {"country", "handedness"}
    assert propose_cross_world_shared_fact_duels(pair, accept=lambda d: False) == []


@pytest.mark.parametrize(
    "a,b",
    [("table tennis", "table_tennis"), ("Golf", "golf "), ("ice-hockey", "ice hockey")],
)
def test_two_spellings_of_one_domain_are_one_world(a, b):
    facts = {"country": "Eastland"}
    pair = [_candidate(1, a, 30, facts), _candidate(2, b, 40, facts)]
    assert propose_cross_world_shared_fact_duels(pair) == []


@pytest.mark.parametrize("value", ["None", "Unknown", "N/A", "TBD", "null"])
def test_a_placeholder_is_never_a_shared_fact(tmp_path, value):
    facts = {"country": value}
    pair = [_candidate(1, "golf", 30, facts), _candidate(2, "tennis", 40, facts)]
    assert propose_cross_world_shared_fact_duels(pair) == []
    with pytest.raises(ValueError):
        _load(tmp_path, [_entity(1, "Ari Vale", "golf", country=value)])


@pytest.mark.parametrize(
    "a,b",
    [
        ("football", "American football"),
        ("ice hockey", "hockey"),
        ("awards", "entertainment"),
    ],
)
def test_two_names_for_one_domain_are_one_world(a, b):
    facts = {"country": "Eastland"}
    pair = [_candidate(1, a, 30, facts), _candidate(2, b, 40, facts)]
    assert propose_cross_world_shared_fact_duels(pair) == []


@pytest.mark.parametrize(
    "key,value",
    [
        ("country", "USA"),
        ("country", "UK"),
        ("country", "Holland"),
        ("home_state", "OH"),
    ],
)
def test_a_short_form_is_not_a_canonical_place(tmp_path, key, value):
    with pytest.raises(ValueError):
        _load(tmp_path, [_entity(1, "Ari Vale", "golf", **{key: value})])


@pytest.mark.parametrize(
    "titles",
    [
        ("Harbor Person of the Year",) * 2,
        ("2099 Harbor Cup", "Harbor Cup Winner"),
        ("Harbor League Winner", "Harbor League Champion"),
        ("Harbor Cup", "Harbor Cup Final Winner"),
    ],
)
def test_one_contest_listed_in_two_worlds_never_duels_itself(tmp_path, titles):
    catalog = _load(
        tmp_path,
        [
            _entity(1, "Ari Vale", "golf", country="Eastland"),
            _entity(2, "Dev Bean", "awards", country="Eastland"),
        ],
    )
    markets = _pair_markets()
    assert _duels(markets, catalog)
    for market, title in zip(markets, titles, strict=True):
        market["name"] = title
    assert _duels(markets, catalog) == []


@pytest.mark.parametrize(
    "key,a,b",
    [
        ("alma_mater", "Harbor State", "Harbor State University"),
        ("alma_mater", "Harbor", "University of Harbor"),
        ("alma_mater", "LSU", "Louisiana State University"),
        ("alma_mater", "Harbor St.", "Harbor State"),
        ("country", "United Kingdom", "England"),
        ("country", "Great Britain", "Scotland"),
    ],
)
def test_a_fact_written_two_ways_never_yields_a_short_group_sum(tmp_path, key, a, b):
    rows = [("Ari Vale", a), ("Bea Lake", b), ("Cal Finch", a)]
    catalog = _load(
        tmp_path,
        [_entity(i, n, "golf", **{key: v}) for i, (n, v) in enumerate(rows, 1)],
    )
    assert "group_by_fact" not in _kinds(
        _stage(_market(1, "Harbor Cup", TRIO), catalog=catalog)
    )


@pytest.mark.parametrize(
    "key,value,text",
    [
        ("country", "United Kingdom", "from the United Kingdom"),
        ("country", "Netherlands", "from the Netherlands"),
        ("country", "Eastland", "from Eastland"),
    ],
)
def test_places_read_as_plain_english(tmp_path, key, value, text):
    facts = [value, value, "Westland"]
    catalog = _load(
        tmp_path,
        [
            _entity(i, n, "golf", **{key: v})
            for i, ((n, _), v) in enumerate(zip(TRIO, facts, strict=True), 1)
        ],
    )
    (group,) = [
        c
        for c in _stage(_market(1, "Harbor Cup", TRIO), catalog=catalog)["cards"]
        if c["card_kind"] == "group_by_fact"
    ]
    assert f"A contender {text} wins" in group["prompt"]


def test_a_club_named_by_a_state_code_counts_as_named_for_that_state(tmp_path):
    rows = [
        _entity(1, "NY Otters", "football", "team", home_state="New Jersey"),
        _entity(2, "Lake Comets", "football", "team", home_state="New Jersey"),
        _entity(3, "Pine Rovers", "football", "team", home_state="Texas"),
    ]
    entries = [("NY Otters", 0.42), ("Lake Comets", 0.33), ("Pine Rovers", 0.25)]
    result = _stage(
        _market(1, "Harbor Cup", entries, domain="football"),
        catalog=_load(tmp_path, rows),
    )
    assert result["cards"] and "group_by_fact" not in _kinds(result)


# Diversity budget --------------------------------------------------------


@pytest.mark.parametrize(
    "a,b,same",
    [
        ("2099 Super Bowl Winner", "Pro Football Champion", True),
        ("NFL MVP", "Super Bowl CX", True),
        ("Harbor Cup Winner", "2099 Harbor Cup: Group A Winner", True),
        (
            "Laurel Awards: Best Director",
            "Who will win Best Picture at the 2099 Laurel Awards?",
            True,
        ),
        ("Harbor League Champion", "Harbor League North Division Winner", True),
        ("Harbor Cup", "Lake Cup", False),
        ("NBA Finals", "Super Bowl", False),
        ("Who will win Harbor Cup?", "Who will win the Harbor Cup?", True),
        ("Harborliga Winner", "Harborliga MVP", True),
        ("Harborliga Winner", "Harborliga Golden Boot", True),
        ("Best Picture", "Best Supporting Actress", True),
        ("Best Picture", "Oscars: Best Director", True),
        ("Best Original Song", "Best Animated Feature", True),
        ("Best Rap Album", "Record of the Year", True),
        ("Harbor Island Season 3 Winner", "Harbor Island Season 4", True),
        ("Harbor Women's Cup", "Harbor Cup", True),
        ("Best Drama Series", "Outstanding Comedy Series", True),
        ("Best Musical", "Tony Awards: Best Play", True),
        ("Producer of the Year", "Best New Artist", True),
        ("ATP Harbor Open", "WTA Harbor Open", True),
        ("Harbor Island UK Winner", "Harbor Island Australia Winner", True),
        ("National Football League MVP", "Super Bowl", True),
        ("UCL Winner", "Champions League Final", True),
        ("MLS Cup", "MLS MVP", True),
        ("ALCS Winner", "World Series", True),
        ("NIT Champion", "March Madness Winner", True),
        ("Harborton Men's Singles Winner", "Harborton Women's Doubles", True),
        ("AL East Winner", "NL Cy Young", True),
        ("NHL Winner", "Norris Trophy", True),
        ("Tour of Harbor", "Tour of Lakeland", False),
        ("AFC Asian Cup", "NFC East Winner", False),
        ("Harbor National League", "MLB MVP", False),
        ("Chess Open in the Eastland", "Rowing Cup in the Eastland", False),
        ("Harbor Player of the Year", "Lake Player of the Year", False),
    ],
)
def test_series_key_groups_every_market_of_one_event_family(a, b, same):
    assert (series_key(a) == series_key(b)) is same


@pytest.mark.parametrize(
    "title,domain,league_title",
    [
        ("Offensive Rookie of the Year", "football", "NFL MVP"),
        ("Coach of the Year", "football", "Super Bowl"),
        ("Eastern Conference Champion", "basketball", "NBA Finals"),
        ("Atlantic Division Winner", "hockey", "Stanley Cup"),
        ("Sun Belt Championship", "football", "College Football Playoff Champion"),
        ("Big 12 Champion", "basketball", "March Madness Winner"),
        ("Most Valuable Player", "baseball", "World Series"),
        ("King Clancy Trophy", "hockey", "Stanley Cup"),
        ("NCAA Tournament Winner", "basketball", "March Madness Winner"),
        ("National Championship", "football", "College Football Playoff Champion"),
        ("Harbor 400 Winner", "motorsport", "NASCAR Cup Series Champion"),
        ("2099 Lake 500", "auto racing", "NASCAR Cup Series Champion"),
    ],
)
def test_an_award_with_no_league_named_spends_its_sport_budget(
    title, domain, league_title
):
    assert series_key(title, domain) == series_key(league_title, domain)
    assert series_key(title, "golf") != series_key(league_title, domain)


def _wave(tmp_path, floods, others, limit):
    """One flooded event family plus separate contests, through the real CLI."""
    markets = [
        _market(i, f"{2030 + i} Harbor League Winner", TRIO)
        for i in range(1, floods + 1)
    ]
    markets += [_market(1000 + i, f"{name} Cup", TRIO) for i, name in enumerate(others)]
    return _cli_wave(tmp_path, markets, limit)


def _cli_wave(tmp_path, markets, limit):
    source, target = (
        tmp_path / "in.json",
        tmp_path / f"out{len(list(tmp_path.iterdir()))}.json",
    )
    source.write_text(json.dumps({"markets": markets}))
    subprocess.run(
        [
            sys.executable,
            staging.__file__,
            str(source),
            "--review-batch",
            "--max-derived-per-run",
            str(limit),
            "--output",
            str(target),
        ],
        check=True,
        capture_output=True,
        text=True,
        timeout=60,
    )
    cards = [row["card"] for row in json.loads(target.read_text())["drafts"]]
    return [f"{card['prompt_text']} {card['sub_text']}" for card in cards]


OTHERS = [
    "Alder",
    "Birch",
    "Cedar",
    "Drift",
    "Elm",
    "Fern",
    "Grove",
    "Hazel",
    "Ivy",
    "Juniper",
    "Kestrel",
    "Linden",
    "Maple",
    "Northwood",
    "Oak",
    "Pine",
    "Quarry",
    "Rowan",
    "Spruce",
    "Thorn",
]


def test_a_flood_from_one_series_is_capped_and_the_others_still_fill_the_wave(tmp_path):
    cards = _wave(tmp_path, 40, OTHERS, 20)
    assert (
        len(cards) == 20 and sum("Harbor League" in c for c in cards) == 3
    )  # 15% of 20
    assert sum(any(f"{name} Cup" in c for c in cards) for name in OTHERS) >= 12


def test_a_short_wave_shrinks_the_budget_with_it(tmp_path):
    # Only seven other contests exist, so eight cards allow one flooded card, not four.
    cards = _wave(tmp_path, 40, OTHERS[:7], 30)
    assert sum("Harbor League" in c for c in cards) == 1 and len(cards) == 8


def test_award_categories_that_name_no_show_share_one_budget(tmp_path):
    categories = [
        "Picture",
        "Director",
        "Actor",
        "Actress",
        "Film Editing",
        "Cinematography",
        "Original Score",
    ]
    markets = [
        _market(i, f"Best {c}", TRIO, domain="awards")
        for i, c in enumerate(categories, 1)
    ]
    markets += [_market(100 + i, f"{name} Cup", TRIO) for i, name in enumerate(OTHERS)]
    cards = _cli_wave(tmp_path, markets, 20)
    assert len(cards) == 20 and sum("Best " in c for c in cards) == 3


def test_both_sides_of_a_duel_spend_the_budget_and_defaults_are_unchanged():
    def card(i):
        return {
            "card_kind": "one_of_two",
            "market_id": i,
            "formula": {"i": i},
            "prompt": f"Card {i}",
            "sub": "Line.",
        }

    def duel(a, b):
        side = lambda m: {
            "market_id": m,
            "outcome_id": m,
            "seed_id": m,
            "citation": {},
            "prompt": f"Side {m}",
        }
        return {
            "card_kind": "cross_world_duel",
            "side_a": side(a),
            "side_b": side(b),
            "fact_key": "k",
            "fact_value": "v",
            "hook": "Both.",
        }

    cards = [duel(1, 50), duel(51, 2), *(card(i) for i in range(3, 9))]
    series = {1: "flood", 2: "flood"}
    of = lambda m: series.get(m, str(m))
    plain = review_batch(cards, max_derived_per_run=8, synthetic=False)
    assert len(plain["drafts"]) == 8
    capped = review_batch(cards, max_derived_per_run=8, synthetic=False, series_of=of)
    duels = [d for d in capped["drafts"] if d["card"]["category"] == "Shared fact duel"]
    assert len(capped["drafts"]) == 7 and len(duels) == 1


# Practice opt-out and live default ---------------------------------------


def test_only_rehearsals_may_skip_the_contest_check():
    milestone = _market(
        1, "Spring rate decisions", [("None", 0.5), ("One", 0.3), ("Two", 0.2)]
    )
    assert _stage(milestone)["cards"] == []
    field, _ = staging._field(milestone, {}, practice=True)
    assert field["name"] == "Spring rate decisions"


def test_live_defaults_of_the_shared_spec_builder_are_unchanged():
    market = _market(
        1,
        "Best Picture",
        [("Harold Vance Jr.", 0.4, 40), ("Other", 0.35, 35), ("Bea Lake", 0.25, 25)],
    )
    specs = {s.card_kind: s for s in propose_derived_market_rodeo_specs(market)}
    assert (
        specs["everyone_but_favorite"].default_prompt
        == "Someone other than Harold Vance Jr. wins the Best Picture"
    )
    assert specs["everyone_but_favorite"].default_sub.endswith("Jr..")
    assert specs["one_of_two"].formula == {"outcome_a_id": 100, "outcome_b_id": 101}
