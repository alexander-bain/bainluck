"""Dated readings of what readers are shown, for the /evals rows that had none.

#14071 one number everywhere · #14072 settled means settled · #14076 the source's
own number · #14078 player lines graded right · #14081 the line covers the market.

One number everywhere is judged on what is printed. Every answer that a card, a member
of a grouped card, a collection's card, a chart or a browser title carries a number for
is held against the page it opens, whichever of them the card highlights. Where a set
draws rows of its own, those are read in place of its markets' cards. A number that
could not be compared is counted on its own, never passed over.

Two steps, started by hand from `backend/`. Nothing here is scheduled, writes to
the site or asks a model.

    python3 -m scripts.audit_served_surfaces collect --out DIR
    python3 -m scripts.audit_served_surfaces judge --in DIR > reading.json

`collect` makes public reads only, about eight a minute, and saves every answer as
it came. `judge` reads those files and prints the counts and the ids that failed,
so a reading can be judged again without asking again. A market is three reads, so all
of Discover and the collections behind it take hours; `--cards N` stops after the pages
of N markets and N games.

A market's whole line is built in the background when somebody asks for it. Asking
for a hundred of them fills that queue for everybody, so `collect` asks for ten.
"""

from __future__ import annotations

import argparse
import gzip
import html
import json
import math
import re
import statistics
import sys
import time
import unicodedata
import urllib.error
import urllib.request
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import NamedTuple
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.utils.agent_origin import tagged
from app.utils.graded_card import rendered_duel_percents, rendered_percent

SITE = "https://api.bainluck.com"
WEB = "https://bainluck.com"
KALSHI = "https://api.elections.kalshi.com/trade-api/v2"
#: Discover as the website asks for it. Without `machinery=1` most round-ups are not sent.
DISCOVER = f"{SITE}/api/feed?event_pct=0.15&machinery=1"
#: Two chances this close are one price. What they print can still differ: 54.49 and 54.51.
SAME = 0.0005
DAY = 86400.0
NEW_YORK = ZoneInfo("America/New_York")
#: Kalshi's code for each team, as in KXNBAGAME-26DEC23TORMEM.
NBA = {
    "Atlanta Hawks": "ATL", "Boston Celtics": "BOS", "Brooklyn Nets": "BKN",
    "Charlotte Hornets": "CHA", "Chicago Bulls": "CHI", "Cleveland Cavaliers": "CLE",
    "Dallas Mavericks": "DAL", "Denver Nuggets": "DEN", "Detroit Pistons": "DET",
    "Golden State Warriors": "GSW", "Houston Rockets": "HOU", "Indiana Pacers": "IND",
    "Los Angeles Clippers": "LAC", "Los Angeles Lakers": "LAL", "Memphis Grizzlies": "MEM",
    "Miami Heat": "MIA", "Milwaukee Bucks": "MIL", "Minnesota Timberwolves": "MIN",
    "New Orleans Pelicans": "NOP", "New York Knicks": "NYK", "Oklahoma City Thunder": "OKC",
    "Orlando Magic": "ORL", "Philadelphia 76ers": "PHI", "Phoenix Suns": "PHX",
    "Portland Trail Blazers": "POR", "Sacramento Kings": "SAC", "San Antonio Spurs": "SAS",
    "Toronto Raptors": "TOR", "Utah Jazz": "UTA", "Washington Wizards": "WAS",
}  # fmt: skip
#: What a line calls a count, and what the box score calls it.
BOX_STATS = {
    "points": "points",
    "rebounds": "rebounds",
    "assists": "assists",
    "steals": "steals",
    "blocks": "blocks",
    "three_pointers_made": "three pointers",
    "3-pointers made": "three pointers",
}


def when(stamp: str | None) -> float | None:
    if not stamp:
        return None
    parsed = datetime.fromisoformat(stamp)
    return (parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)).timestamp()


# ── the judgements: one answer in, one word or number out ────────────────────


def judge_card(card: dict, page: dict) -> str:
    """A Discover card against the page it opens: `same`, `moved` or `differs`.

    `moved`: every number that is off changed on the page after the card's numbers
    were seen. `compare` has the verdict on each number.
    """
    judged = compare(on_a_market_card(card, "card"), on_a_market_page(page))
    verdicts = {verdict for _, _, verdict in judged}
    if verdicts & {"differs", "printed differently"}:
        return "differs"
    return "moved" if "moved" in verdicts else "same"


def judge_line(line: dict, venue_start: float | None) -> dict:
    """The answer to "All" on a market's chart: is it whole, and where does it begin?

    An answer without a single point holds no line, whole or not.
    """
    starts = [
        when(o["history"][0]["timestamp"]) for o in line["outcomes"] if o["history"]
    ]
    begins = min(starts) if starts else None
    return {
        "whole": begins is not None and not line.get("preparing"),
        "from_the_start": (
            None
            if begins is None or venue_start is None
            else begins - venue_start <= DAY
        ),
    }


def line_ends_at_the_number(line: dict, page: dict) -> bool | None:
    """Does the leader's line end at the chance shown above it, within half a point?"""
    priced = [row for row in page["outcomes"] if row.get("probability") is not None]
    if not priced:
        return None
    leader = max(priced, key=lambda row: row["probability"])
    points = next(
        (o["history"] for o in line["outcomes"] if o["outcome_id"] == leader["id"]),
        None,
    )
    return (
        bool(points)
        and abs(points[-1]["probability"] - leader["probability"]) <= 0.0055
    )


def judge_game(page: dict, venue_home: dict) -> dict:
    """A finished game's page against Kalshi's settled market for the home side."""
    winner = "home" if venue_home["result"] == "yes" else "away"
    return {
        "score": venue_home.get("expiration_value")
        == f"{page['home_score']}-{page['away_score']}",
        "winner": page.get("hero_settled_result") == winner,
        "closed": page["status"] == "completed"
        and page.get("hero_probability_source") == "settled"
        and page.get("hero_probability") == (1.0 if winner == "home" else 0.0)
        and (page.get("source_mark") or {}).get("state") == "settled",
        "minutes_after_venue": (
            when(page["completed_at"]) - when(venue_home["close_time"])
        )
        / 60,
    }


def _name(text: str | None) -> str:
    plain = (
        unicodedata.normalize("NFKD", (text or "").replace("-", " "))
        .encode("ascii", "ignore")
        .decode()
        .lower()
    )
    return " ".join(
        word
        for word in re.sub(r"[^a-z ]", "", plain).split()
        if word not in ("jr", "sr", "ii", "iii", "iv")
    )


def _who_and_what(row: dict) -> tuple[str, str | None]:
    """The player and the box-score count of a line. Some lines say both only in the market's name."""
    who, stat = (row.get("player") or {}).get("name"), (row.get("stat") or {}).get(
        "key"
    )
    named = re.match(r"(.+?): (.+?) O/U\b", row.get("market_name") or "")
    if named and not (who and stat):
        who, stat = named[1], named[2].lower()
    return _name(who), BOX_STATS.get(stat or "")


def _side(row: dict) -> str:
    """The half of a line a row stands for: `over`, `under` or `no`.

    Whole words only: Noah and Underwood are players. "5+", "Yes" and "Over" all
    ask whether the number was reached.
    """
    said = (row.get("outcome_name") or "").strip().lower()
    if re.match(r"under\b", said):
        return "under"
    return "no" if said == "no" else "over"


def _reaches(row: dict) -> int | None:
    """The smallest count that wins the high half: 5 for "5+" and for "O/U 4.5"."""
    limit = row.get("threshold")
    if limit is None:
        return None
    at_least = (row.get("line") or {}).get("kind") == "count_at_least"
    return math.ceil(limit) if at_least else math.floor(limit) + 1


def _contributors(row: dict) -> list[int]:
    """Every market behind a row, by the page's own rule (`events._row_market_ids`).

    A row that joins two sources lists them all in `_market_ids`. Any other row has
    only its own market.
    """
    ids = row.get("_market_ids")
    if ids:
        return sorted(set(ids))
    market = row.get("_market_id")
    return [] if market is None else [market]


def judge_prop(row: dict, box: dict) -> str:
    """One side of a player line against the box score: `right`, `wrong` or `left open`.

    `left open`: the page gives no result though the box score has the count.
    `not checked`: the box score has no such count, as for a player who sat out.
    """
    said = row.get("hit") if row.get("hit") is not None else row.get("is_winner")
    who, stat = _who_and_what(row)
    value = ({_name(name): counts for name, counts in box.items()}.get(who) or {}).get(
        stat
    )
    limit = row.get("threshold")
    if value is None or limit is None:
        return "not checked"
    if said is None:
        return "left open"
    at_least = (row.get("line") or {}).get("kind") == "count_at_least"
    reached = value >= limit if at_least else value > limit
    # No is exactly "not Yes". An Under is not: on the number itself neither half wins.
    happened = {"over": reached, "under": value < limit, "no": not reached}[_side(row)]
    return "right" if happened == said else "wrong"


#: A primary market or a line with several sides is counted once, under its worst one.
WORST_FIRST = ("wrong", "left open", "right", "not checked")


def count_each_once(judged: list[tuple[object, str]]) -> dict[str, int]:
    worst: dict[object, str] = {}
    for thing, verdict in judged:
        worst[thing] = min(worst.get(thing, verdict), verdict, key=WORST_FIRST.index)
    return {
        verdict.replace(" ", "_"): sum(said == verdict for said in worst.values())
        for verdict in WORST_FIRST
    }


def count_props(judged: list[tuple[dict, str]]) -> dict:
    """The same verdicts in three units, because they are three different numbers.

    A `side` is one row the page was given: an Over, an Under, a No or a player's
    "5+". A `line` is what a reader sees as one: a player, a count and the number to
    reach, whichever source it came from ("5+" and "O/U 4.5" are one).

    A `primary market` is the one a row's result was read from; it holds two sides,
    or a whole board of players. The page can join two sources' markets into one row,
    and that row still has one result. So `contributing_markets` counts every market
    behind the rows and gives it no verdict: one result cannot vouch for two
    settlements.
    """
    sides, primary, contributing, lines = [], [], set(), []
    for row, verdict in judged:
        market = (row["game"], row["market"])
        # Without a player and a count there is nothing to join on but the market.
        named = row["player"] and row["count"]
        line = (row["game"], row["player"], row["count"], row["reaches"])
        sides.append((len(sides), verdict))
        lines.append((line if named else market, verdict))
        if row["market"] is not None:
            primary.append((market, verdict))
        contributing.update((row["game"], each) for each in row["contributing_markets"])
    return {
        "sides": count_each_once(sides),
        "primary_markets": count_each_once(primary),
        "contributing_markets": len(contributing),
        "lines": count_each_once(lines),
        "wrong_sides": [row for row, verdict in judged if verdict == "wrong"],
        "left_open_sides": [row for row, verdict in judged if verdict == "left open"],
    }


def _stamp(at: float | None) -> str | None:
    return (
        None
        if at is None
        else datetime.fromtimestamp(at, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    )


def middle_and_worst(values: list[float]) -> dict:
    return (
        {"middle": round(statistics.median(values), 2), "worst": round(max(values), 2)}
        if values
        else {}
    )


# ── one number everywhere: what each surface prints for one answer ───────────
#
# `contracts/one_number_surfaces.json` holds these readings and what the website draws
# together: its own test draws the real card, page and title from the same answers.

SURFACES = (
    "card",
    "grouped card",
    "collection card",
    "page ladder",
    "chart",
    "browser title",
)
#: All but the first are listed one by one.
VERDICTS = ("same", "moved", "printed differently", "differs", "not checked")
#: A game's page shows its result from here on, not a chance.
RESULT = ("completed", "closed")


class Shown(NamedTuple):
    """One answer's number, as one surface prints it."""

    surface: str
    #: The page it should agree with: ("market", 21) or ("game", 9). None for the id: it names none.
    page: tuple[str, int | None]
    #: The answer's id there, or "away" and "home". None: the surface sends only words.
    answer: int | str | None
    name: str | None
    #: None in a browser title, where only the printed text can be read.
    chance: float | None
    text: str
    #: When the number was read from its source.
    seen: float | None
    #: False for a round-up's or a set's row, whose words are its own and not the page's.
    sure: bool = True


class There(NamedTuple):
    """One answer on its own page: the number every other surface has to print."""

    answer: int | str
    name: str
    chance: float
    text: str
    changed: float | None


def printed(chance: float, whole: int | None = None) -> str:
    """A chance as the website prints it; `whole` is the whole percent served with it.

    The rule of `formatProbabilityPercent`: a number still in doubt never reads as
    0% or 100%.
    """
    whole = rendered_percent(chance) if whole is None else whole
    if whole <= 0 and chance > 0:
        return "<1%"
    if whole >= 100 and chance < 1:
        return ">99%"
    return f"{whole}%"


def _words(text: str | None) -> str:
    return " ".join((text or "").lower().split())


def on_a_market_page(page: dict) -> list[There]:
    """Every answer on a market's page. Two answers without a served percent share 100."""
    rows, share = page["outcomes"], [None, None]
    if len(rows) == 2:
        share = rendered_duel_percents(*(row.get("probability") for row in rows))
    answers = []
    for n, row in enumerate(rows):
        chance, whole = row.get("probability"), row.get("rendered_percent")
        if chance is None:
            continue
        if whole is None and len(rows) == 2:
            whole = share[n]
        text, changed = printed(chance, whole), when(row.get("price_changed_at"))
        answers.append(There(row["id"], row["name"], chance, text, changed))
    return answers


def _two_sides(
    away: float | None, home: float | None, served: tuple = (None, None)
) -> dict[str, tuple[float, str]]:
    """{side: (chance, printed)}. A served pair is used whole or not at all."""
    if away is None or home is None:
        return {}
    whole = rendered_duel_percents(away, home) if None in served else served
    return {
        "away": (away, printed(away, whole[0])),
        "home": (home, printed(home, whole[1])),
    }


def _current_pair(holder: dict) -> dict[str, tuple[float, str]]:
    odds = holder.get("current_odds") or {}
    return _two_sides(
        odds.get("away_probability"),
        odds.get("home_probability"),
        (odds.get("away_rendered_percent"), odds.get("home_rendered_percent")),
    )


def on_a_game_page(page: dict) -> list[There]:
    """The two chances at the top of a game's page; none once it shows a result."""
    if page.get("status") in RESULT:
        return []
    sides, home = _current_pair(page), page.get("hero_probability")
    if page.get("hero_probability_source") in ("blend", "opening") and home is not None:
        away = page.get("hero_probability_away")
        sides = _two_sides(1 - home if away is None else away, home)
    changed = when(page.get("hero_probability_observed_at"))
    return [
        There(side, page[f"{side}_team"], chance, text, changed)
        for side, (chance, text) in sides.items()
    ]


def on_a_market_card(card: dict, surface: str) -> list[Shown]:
    """Every answer that a market's card carries a number for.

    Which of them it highlights is settled in the reader's browser, by today's date and
    by what the title asks, so all of them are read. A ladder's rungs and a board's rows
    arrive with words only. One that is also among the three highest answers is that
    answer, and wears the whole percent served with it there. Any other wears the one on
    its own board row, where a ladder with one winner sends each amount's share of 100,
    or else that of a highest answer at the same price. Not on a race's board: each of
    its rows comes with its own share.
    """
    of, seen = ("market", card.get("id")), when(card.get("price_observed_at"))
    top, drawn = card.get("top_outcomes") or [], card.get("discover_card") or {}
    named = {_words(row["name"]): row for row in reversed(top)}
    at_price = {
        row.get("probability"): row["rendered_percent"]
        for row in reversed(top)
        if row.get("rendered_percent") is not None
    }
    on_board = {
        (_words(row["label"]), row.get("probability")): row.get("rendered_percent")
        for row in reversed(drawn.get("distribution_outcomes") or [])
    }
    rows = [*top, *(drawn.get("threshold_points") or [])]
    is_a_board = drawn.get("suggested_format") == "outcome_distribution"
    if is_a_board:
        rows += drawn.get("distribution_outcomes") or []
    is_a_races_board = is_a_board and drawn.get("field_is_a_race") is True
    numbers = []
    for row in rows:
        chance, whole = row.get("probability"), row.get("rendered_percent")
        if chance is None:
            continue
        answer = row if "name" in row else named.get(_words(row["label"]), {})
        if whole is None and not is_a_races_board:
            if answer.get("probability") == chance:
                whole = answer.get("rendered_percent")
            if whole is None and "label" in row:
                whole = on_board.get((_words(row["label"]), chance))
            if whole is None:
                whole = at_price.get(chance)
        name, text = answer.get("name") or row["label"], printed(chance, whole)
        numbers.append(Shown(surface, of, answer.get("id"), name, chance, text, seen))
    return list(dict.fromkeys(numbers))


def on_a_game_card(card: dict, surface: str, at: float) -> list[Shown]:
    """Both sides of a game's card. A finished game's card shows its result."""
    if card.get("status") in RESULT:
        return []
    seen = when(card.get("hero_probability_observed_at")) or when(
        (card.get("current_odds") or {}).get("captured_at")
    )
    of = ("game", card.get("id"))
    return [
        Shown(surface, of, side, card.get(f"{side}_team"), chance, text, seen or at)
        for side, (chance, text) in _current_pair(card).items()
    ]


def _whole(row: dict, of: str = "") -> int | None:
    """The whole percent served with a number: as it was before 0 was raised to 1, if both came."""
    exact = row.get(f"{of}unfloored_percent")
    return row.get(f"{of}rendered_percent") if exact is None else exact


def _own(
    surface: str,
    of: tuple[str, int | None],
    row: dict,
    text: str,
    at: float,
    key: str = "",
) -> Shown:
    """A number whose row has words of its own. `key`: "secondary_" for its second bar."""
    name, answer = row.get("name") or row.get("label"), row.get(f"{key}outcome_id")
    chance, seen = row.get(f"{key}probability"), when(row.get("observed_at")) or at
    return Shown(surface, of, answer, name, chance, text, seen, sure=False)


def on_award_stages(stages: dict, surface: str, at: float) -> list[Shown]:
    """Both bars of every name in an award: its chance to be nominated, and to win.

    The first turns into a tick or a cross once it is known. A cross ends the second too.
    """
    numbers = []
    for entry in stages.get("entries") or []:
        known = entry.get("stage_1_settled_state")
        for stage, drawn in (("stage_1", known is None), ("stage_2", known != "no")):
            chance = entry.get(f"{stage}_probability")
            if chance is None or not drawn:
                continue
            market = entry.get(f"{stage}_market_id") or (
                stages.get(f"{stage}_market") or {}
            ).get("id")
            row = {
                "name": entry.get(f"{stage}_outcome") or entry.get("subject"),
                "outcome_id": entry.get(f"{stage}_outcome_id"),
                "probability": chance,
            }
            text = printed(chance, _whole(entry, f"{stage}_"))
            numbers.append(_own(surface, ("market", market), row, text, at))
    return numbers


def _in_a_sets_row(row: dict) -> str | None:
    """What a set's row prints for its answer. None: words, such as "Eliminated"."""
    chance, out = row.get("probability"), row.get("settled_out")
    if chance is None:
        whole = row.get("rendered_percent")
        return None if whole is None else f"{whole}%"
    if out or (out is False and chance <= 0):
        return None
    # Only a division race says whether a team is out, and it prints no "1%" for 0.6%.
    return "<1%" if out is False and chance < 0.01 else printed(chance, _whole(row))


def on_a_set(drawn: dict, surface: str, at: float) -> list[Shown]:
    """What a set draws in place of its markets' cards, on Discover or on its own page.

    Two stages of an award; or rows, each a game with both sides, a chart of up to three
    answers, or one or more answers of a market. A row says by id which one it is about.
    """
    if stages := drawn.get("paired_metric_set"):
        return on_award_stages(stages, surface, at)
    rows = [*(drawn.get("rows") or drawn.get("items") or [])]
    if drawn.get("mini_chart") and not drawn.get("image_url"):
        rows.append(drawn["mini_chart"])
    numbers = []
    for row in rows:
        market, game = ("market", row.get("market_id")), ("game", row.get("event_id"))
        if "away_pct" in row or "home_pct" in row:
            for side in ("away", "home"):
                whole = row.get(f"{side}_pct")
                one = {
                    "name": row.get(f"{side}_team"),
                    "outcome_id": side,
                    "probability": row.get(f"{side}_prob"),
                }
                text = f"{50 if whole is None else whole}%"
                numbers.append(_own(surface, game, one, text, at))
        elif "series" in row:
            for line in (row["series"] or [])[:3]:
                numbers.append(
                    _own(surface, market, line, f"{line['current_pct']}%", at)
                )
        else:
            of = game if market[1] is None else market
            for one in row.get("outcomes") or [row]:
                if text := _in_a_sets_row(one):
                    numbers.append(_own(surface, of, one, text, at))
    return numbers


def on_a_round_up(roundup: dict, at: float) -> list[Shown]:
    """What a round-up draws: its set, or else its plain rows. A set's plain rows are not shown.

    The website draws no card that has a plain row without a page or a chance.
    """
    card, stages = roundup.get("machinery_card"), roundup.get("paired_metric_set")
    if card or stages:
        drawn = {**(card or {}), "paired_metric_set": stages}
        return on_a_set(drawn, "grouped card", at)
    numbers = []
    for row in roundup.get("rows") or []:
        market, chance = row.get("market_id"), row.get("probability")
        of = ("game", row.get("event_id")) if market is None else ("market", market)
        if of[1] is None or chance is None:
            continue
        row = {**row, "name": row.get("opponent_label") or row.get("label")}
        numbers.append(_own("grouped card", of, row, printed(chance, _whole(row)), at))
        if (second := row.get("secondary_probability")) is not None:
            of, key = ("market", row.get("secondary_market_id")), "secondary_"
            text = printed(second, _whole(row, key))
            numbers.append(_own("grouped card", of, row, text, at, key))
    return numbers


def on_a_deadline_card(members: list[dict], at: float) -> list[Shown]:
    """A row for each date of "by when", each its own yes-or-no market."""
    return [
        Shown(
            "grouped card",
            ("market", member["market_id"]),
            member.get("yes_outcome_id"),
            "Yes",
            member["yes_probability"],
            printed(member["yes_probability"], member.get("yes_rendered_percent")),
            when(member.get("price_observed_at")) or at,
        )
        for member in members
        if member.get("yes_probability") is not None
    ]


def on_a_feed_item(item: dict, at: float, surface: str = "card") -> list[Shown]:
    """Every number on one card of Discover, inside grouped cards too."""
    kind, data = item.get("type"), item.get("data") or {}
    if kind == "futures":
        return on_a_market_card(data, surface)
    if kind == "event":
        return on_a_game_card(data, surface, at)
    if kind != "bundle":
        return []
    # A round-up and a deadline card draw their own rows instead of their members' cards.
    if data.get("kind") == "roundup":
        return on_a_round_up(data.get("roundup") or {}, at)
    if data.get("deadline_family"):
        return on_a_deadline_card(data["deadline_family"].get("members") or [], at)
    return [
        number
        for member in data.get("items") or []
        for number in on_a_feed_item(member, at, "grouped card")
    ]


def in_a_collection(answer: dict, at: float) -> list[Shown]:
    """Every number on a collection's page: its cards, or what a section draws in their place."""
    surface, sections = "collection card", answer.get("sections") or []
    is_a_set = (answer.get("container") or {}).get("kind") == "roundup"
    forms = [(s.get("visual_block") or {}).get("form_id") for s in sections]
    # An award's page shows its stages above the cards, and not those two markets again.
    stages = answer.get("paired_metric_set") or {}
    if is_a_set and any(forms):
        stages = {}
    numbers = on_award_stages(stages, surface, at)
    markets = [stages.get(f"stage_{n}_market") or {} for n in (1, 2)]
    above = {m.get(key) for m in markets for key in ("id", "companion_polymarket_id")}
    for section, form in zip(sections, forms):
        # A slate's section is drawn with its games' own cards.
        if form == "leader_bars" or (is_a_set and form not in (None, "matchup_slate")):
            numbers += on_a_set(section["visual_block"], surface, at)
            continue
        for member in section.get("members") or []:
            card = member.get("card") or {}
            if member.get("type") == "event":
                numbers += on_a_game_card(card, surface, at)
            elif member.get("id") is None or member["id"] not in above:
                numbers += on_a_market_card(card, surface)
    return numbers


def on_the_pages_ladder(page: dict) -> list[Shown]:
    """The rungs a ladder's own page draws, each with the page's number for that answer."""
    rungs = on_a_market_page(page)
    ladder = page.get("market_type") == "quantity" and page.get("status") == "open"
    if not ladder or page.get("ladder_treatment_refused") or len(rungs) < 2:
        return []
    of = ("market", page["id"])
    return [
        Shown("page ladder", of, r.answer, r.name, r.chance, r.text, None)
        for r in rungs
    ]


def at_the_end_of_the_chart(of: tuple[str, int], line: dict) -> list[Shown]:
    """Where each drawn line ends."""
    if of[0] == "game":
        lines = [("home", line.get("aggregate_line"), "home_probability")]
    else:
        drawn = line.get("outcomes") or []
        lines = [(o["outcome_id"], o.get("history"), "probability") for o in drawn]
    numbers = []
    for answer, points, key in lines:
        if points and (chance := points[-1].get(key)) is not None:
            seen, text = when(points[-1]["timestamp"]), printed(chance)
            numbers.append(Shown("chart", of, answer, None, chance, text, seen))
    return numbers


def in_the_title(of: tuple[str, int], page: dict, title: str, at: float) -> list[Shown]:
    """The chances a page's browser title states. A result or a bare name states none."""
    title, percent = title.removesuffix(" | Bain Luck"), r"([<>]?\d+%)"
    found: list[tuple[str | None, str | None, re.Match | None]]
    if of[0] == "game":
        found = [
            (side, team, re.search(rf"[:,] {re.escape(team)} {percent}", title))
            for side, team in (("away", page["away_team"]), ("home", page["home_team"]))
        ]
    elif yes := re.match(rf"{percent} chance: ", title):
        found = [(None, "Yes", yes)]
    else:
        leader = re.match(rf"(?P<name>.+?) {percent} - ", title)
        found = [(None, leader["name"] if leader else None, leader)]
    return [
        Shown("browser title", of, answer, name, None, match[match.lastindex], at)
        for answer, name, match in found
        if match
    ]


def _find(number: Shown, page: list[There]) -> There | None:
    """The answer that a number is about: by its id, then by its words."""
    by_id = {there.answer: there for there in page}
    by_name = {_words(there.name): there for there in page}
    words = _words(number.name)
    there = by_id.get(number.answer) or by_name.get(words)
    if there or number.sure or number.answer is not None:
        return there
    if number.page[0] == "market":
        return by_name.get("yes")
    # A team goes by its short name. "Lakers at Suns: Suns" is about the team after the
    # colon, "vs Suns" about the other one. "Lakers at Suns" does not say.
    said = words.rsplit(": ", 1)[-1]
    against = said.startswith(("vs ", "at "))
    short = f" {said[3:] if against else said} "
    named = [side for side in page if short in f" {_words(side.name)} "]
    if len(named) != 1 or len(page) != 2:
        return None
    return page[1 - page.index(named[0])] if against else named[0]


def compare(
    numbers: list[Shown], page: list[There]
) -> list[tuple[Shown, There | None, str]]:
    """Each of a surface's numbers beside the same answer on its page, with a verdict.

    `same`: they print alike. `moved`: the page's price changed after the number was
    seen. `printed differently`: one price, two printed numbers. `differs`: two prices
    and no later change to explain them. `not checked`: the row does not say which
    answer it means.
    """
    pairs = [(number, _find(number, page)) for number in numbers]
    factors = [
        number.chance / there.chance
        for number, there in pairs
        if there and there.chance and number.chance is not None
    ]
    # Every number off by one factor: one side scaled its field and the other did not.
    # A number that stayed where it was rules that out.
    scaled = (
        len(factors) > 1
        and max(factors) - min(factors) < 0.002
        and min(abs(factor - 1) for factor in factors) > 0.002
    )
    return [(n, there, _verdict(n, there, scaled)) for n, there in pairs]


def _verdict(number: Shown, there: There | None, scaled: bool) -> str:
    if there is None:
        return "differs" if number.sure else "not checked"
    if number.text == there.text:
        return "same"
    if number.chance is None:
        # A title states a whole percent only: within a point it can be the same price.
        apart = abs(float(number.text.strip("<>%")) - there.chance * 100) / 100
        one_price, changed = apart <= 0.01, True
    else:
        apart = abs(number.chance - there.chance)
        one_price, changed = apart <= SAME, apart > 1e-9
    if number.surface == "chart" and one_price:
        return "same"  # the label at the line's end is the page's own number
    late = None not in (number.seen, there.changed) and there.changed > number.seen
    if late and changed and not scaled:
        return "moved"
    return "printed differently" if one_price else "differs"


def count_numbers(shown: list[Shown], pages: dict[tuple, list[There]]) -> dict:
    """The verdict on every number, by surface, and each one that is off.

    `pages`: what each page that was read prints; nothing for one that shows a result.
    """
    surfaces = {
        surface: {"members": 0, "members_not_read": 0, "numbers": 0}
        | dict.fromkeys(VERDICTS, 0)
        for surface in SURFACES
    }
    together: dict[tuple, list[Shown]] = {}
    for number in dict.fromkeys(shown):
        together.setdefault((number.surface, number.page), []).append(number)
    off, not_checked = [], []
    for (surface, of), numbers in together.items():
        count, page, nowhere = surfaces[surface], pages.get(of), of[1] is None
        count["members"] += not nowhere
        count["members_not_read"] += page is None and not nowhere
        judged = (
            compare(numbers, page)
            if page
            else [(n, None, "not checked") for n in numbers]
        )
        why = "its page was not read" if page is None else "its page shows no chance"
        why = "it names no page" if nowhere else why
        for number, there, verdict in judged:
            count["numbers"] += 1
            count[verdict] += 1
            name = number.name if there is None else there.name
            row = {
                "surface": surface,
                of[0]: of[1],
                "answer": there.answer if there and of[0] == "game" else name,
                "says": number.text,
            }
            if verdict == "not checked":
                row["why"] = "no such answer on its page" if page else why
                not_checked.append(row)
            elif verdict != "same":
                row |= {"page_says": there and there.text, "verdict": verdict}
                off.append(row)
    return {"surfaces": surfaces, "off": off, "not_checked": not_checked}


# ── the reading: every saved answer, counted ─────────────────────────────────


def judge(folder: Path) -> dict:
    """Counts and failing ids over one folder of saved answers."""
    cards: dict[str, list[int]] = {"same": [], "moved": [], "differs": []}
    ends: dict[bool, list[int]] = {True: [], False: []}
    lines: dict[str, list[int]] = {
        "asked": [],
        "whole": [],
        "dated": [],
        "from_the_start": [],
        "met_at_the_start": [],
    }
    read_at: list[float] = []
    shown: list[Shown] = []
    pages: dict[tuple, list[There]] = {}
    others: dict[str, int] = {}
    surfaces = _load(folder, "shown_")
    for saved in surfaces:
        read_at.append(saved["at"])
        if saved.get("collection"):
            shown += in_a_collection(saved["collection"], saved["at"])
        elif "collection" in saved:
            others["collection"] = others.get("collection", 0) + 1
        for item in saved.get("items") or []:
            shown += on_a_feed_item(item, saved["at"])
            if item["type"] not in ("futures", "event", "bundle", "collection"):
                others[item["type"]] = others.get(item["type"], 0) + 1
    for saved in _load(folder, "market_"):
        read_at.append(saved["at"])
        market = saved["page"]["id"]
        of = ("market", market)
        pages[of] = on_a_market_page(saved["page"])
        shown += on_the_pages_ladder(saved["page"])
        shown += at_the_end_of_the_chart(of, saved.get("week") or {})
        if saved.get("title"):
            shown += in_the_title(of, saved["page"], saved["title"], saved["title_at"])
        if saved.get("card"):
            cards[judge_card(saved["card"], saved["page"])].append(market)
            if not surfaces:  # a folder from before grouped cards were read
                shown += on_a_market_card(saved["card"], "card")
        if (
            saved.get("week")
            and (fits := line_ends_at_the_number(saved["week"], saved["page"]))
            is not None
        ):
            ends[fits].append(market)
        if saved.get("line"):
            answer = judge_line(saved["line"], saved.get("venue_start"))
            lines["asked"].append(market)
            if answer["whole"]:
                lines["whole"].append(market)
                if answer["from_the_start"] is not None:
                    lines["dated"].append(market)
                    if answer["from_the_start"]:
                        lines["from_the_start"].append(market)
                    met = when(saved["page"].get("created_at"))
                    if met is not None and met - saved["venue_start"] <= DAY:
                        lines["met_at_the_start"].append(market)

    for saved in _load(folder, "open_game_"):
        read_at.append(saved["at"])
        of = ("game", saved["page"]["id"])
        pages[of] = on_a_game_page(saved["page"])
        if pages[of]:
            shown += at_the_end_of_the_chart(of, saved.get("line") or {})
            if saved.get("title"):
                shown += in_the_title(
                    of, saved["page"], saved["title"], saved["title_at"]
                )

    games, minutes, wrong_games, prop_games = 0, [], [], 0
    not_judged: list[int] = []
    props: list[tuple[dict, str]] = []
    for saved in _load(folder, "game_"):
        read_at.append(saved["at"])
        page = saved["page"]
        if saved.get("venue_home"):
            answer = judge_game(page, saved["venue_home"])
            games += 1
            minutes.append(answer["minutes_after_venue"])
            if not (answer["score"] and answer["winner"] and answer["closed"]):
                wrong_games.append(page["id"])
        else:
            not_judged.append(page["id"])
        if saved.get("props") is not None:
            prop_games += 1
            box = (page.get("box_score_data") or {}).get("players") or {}
            for row in saved["props"]:
                who, count = _who_and_what(row)
                side = {
                    "game": page["id"],
                    "market": row.get("_market_id"),
                    "contributing_markets": _contributors(row),
                    "player": who,
                    "count": count,
                    "reaches": _reaches(row),
                    "side": row.get("outcome_name"),
                }
                props.append((side, judge_prop(row, box)))

    rounds = _load(folder, "live_")
    live = [check for saved in rounds for check in saved["checks"]]
    gaps = [abs(check["ours"] - check["venue"]) * 100 for check in live]
    read_at += [saved["at"] for saved in rounds]
    return {
        "read_from": _stamp(min(read_at, default=None)),
        "read_to": _stamp(max(read_at, default=None)),
        "cards": {
            "read": sum(map(len, cards.values())),
            "same": len(cards["same"]),
            "price_had_just_moved": sorted(cards["moved"]),
            "differs": sorted(cards["differs"]),
        },
        "one_number": count_numbers(shown, pages) | {"cards_not_compared": others},
        "line_ends": {
            "read": len(ends[True]) + len(ends[False]),
            "at_the_number": len(ends[True]),
            "elsewhere": sorted(ends[False]),
        },
        "whole_lines": {
            "asked": len(lines["asked"]),
            "came_at_once": len(lines["whole"]),
            "dated": len(lines["dated"]),
            "from_the_start": len(lines["from_the_start"]),
            "late_start": sorted(set(lines["dated"]) - set(lines["from_the_start"])),
            # A market we first saw weeks after it opened cannot have a line from its first day.
            "met_at_the_start": len(lines["met_at_the_start"]),
            "met_at_the_start_and_late": sorted(
                set(lines["met_at_the_start"]) - set(lines["from_the_start"])
            ),
        },
        "finished_games": {
            "read": games,
            "right": games - len(wrong_games),
            "wrong": wrong_games,
            # Kalshi gave no result to judge the page by.
            "not_judged": not_judged,
            "minutes_after_the_venue": middle_and_worst(minutes),
        },
        "player_lines": {"games": prop_games, **count_props(props)},
        "live": {
            "checks": len(live),
            "games": len({check["game"] for check in live}),
            "within_one_point": sum(gap <= 1.0001 for gap in gaps),
            "points_off": middle_and_worst(gaps),
            "seconds_old": middle_and_worst([check["age"] for check in live]),
        },
    }


# ── collecting: public reads, saved as they came ─────────────────────────────


def _load(folder: Path, prefix: str) -> list[dict]:
    return [
        json.loads(gzip.decompress(path.read_bytes()))
        for path in sorted(folder.glob(f"{prefix}*.json.gz"))
    ]


def _save(folder: Path, name: str, record: dict) -> None:
    (folder / f"{name}.json.gz").write_bytes(gzip.compress(json.dumps(record).encode()))


class Reader:
    """One public read every seven and a half seconds; a refusal ends the reading."""

    def __init__(self, pause: float = 7.5) -> None:
        self.pause, self.free_at = pause, 0.0

    def __call__(
        self, url: str, at_once: bool = False, text: bool = False
    ) -> dict | str | None:
        """`at_once`: ask now and make up the wait before the next read. `text`: a web page."""
        if not at_once:
            time.sleep(max(0.0, self.free_at - time.time()))
        self.free_at = max(time.time(), self.free_at) + self.pause
        request = urllib.request.Request(
            url, headers=tagged(url, {"User-Agent": "bainluck-surface-check/1.0"})
        )
        try:
            with urllib.request.urlopen(request, timeout=60) as answer:
                body = answer.read()
                return body.decode("utf-8", "replace") if text else json.loads(body)
        except urllib.error.HTTPError as error:
            if error.code in (403, 429):
                raise SystemExit(
                    f"{url.split('?')[0]} answered {error.code}: stop asking"
                ) from error
            return None
        except (OSError, ValueError):
            return None


def _venue_start(read: Reader, page: dict) -> float | None:
    group = page.get("group_id") or ""
    if not group.startswith("kalshi:"):
        return None
    event = (
        read(f"{KALSHI}/events/{group.split(':', 1)[1]}?with_nested_markets=true") or {}
    )
    markets = (event.get("event") or {}).get("markets") or event.get("markets") or []
    return min(
        (when(m["open_time"]) for m in markets if m.get("open_time")), default=None
    )


def venue_game(game: dict) -> str | None:
    """Kalshi's name for an NBA game: the day it starts in New York, away team, home team.

    Its list of all games of a series refused us (429) twice on Dec 23, so each
    game is asked for by its own name.
    """
    away, home = NBA.get(game["away_team"]), NBA.get(game["home_team"])
    if not away or not home:
        return None
    start = datetime.fromtimestamp(when(game["commence_time"]), NEW_YORK)
    return f"KXNBAGAME-{start.strftime('%y%b%d').upper()}{away}{home}"


def home_side(answer: dict | None, ticker: str) -> dict | None:
    """The market for the home team in Kalshi's answer about one game."""
    answer = answer or {}
    markets = (answer.get("event") or {}).get("markets") or answer.get("markets") or []
    name = f"{ticker}-{ticker[-3:]}"
    return next((side for side in markets if side.get("ticker") == name), None)


def live_check(game: dict, side: dict | None, asked: float) -> dict | None:
    """The Kalshi number we hold for a game in play beside the middle of Kalshi's own."""
    ours = (game.get("win_probability_sources") or {}).get("kalshi") or {}
    bid = (side or {}).get("yes_bid_dollars")
    ask = (side or {}).get("yes_ask_dollars")
    if ours.get("value") is None or not bid or not ask:
        return None
    return {
        "game": game["id"],
        "ours": ours["value"],
        "venue": round((float(bid) + float(ask)) / 2, 4),
        "age": round(asked - when(ours["updated_at"]), 1),
    }


def _cards_shown(items: list[dict]) -> Iterator[dict]:
    """Every market card a feed draws, on its own or as a member of a grouped card."""
    for item in items:
        data = item.get("data") or {}
        if item.get("type") == "futures":
            yield data
        elif item.get("type") == "bundle" and not (
            data.get("kind") == "roundup" or data.get("deadline_family")
        ):
            yield from _cards_shown(data.get("items") or [])


def collect(
    folder: Path,
    read: Reader,
    cards: int | None = None,
    whole_lines: int = 10,
    live_rounds: int = 10,
    titles: int | None = None,
) -> None:
    """`cards`, `titles`: the pages, or the browser titles, of only that many markets and games."""
    folder.mkdir(parents=True, exist_ok=True)

    def venue(game: dict, at_once: bool = False) -> dict | None:
        ticker = venue_game(game)
        if ticker is None:
            return None
        address = f"{KALSHI}/events/{ticker}?with_nested_markets=true"
        return home_side(read(address, at_once=at_once), ticker)

    # Games in play first: they end while the rest is read.
    for n in range(live_rounds):
        ours = read(f"{SITE}/api/events/live") or {}
        asked = time.time()
        games = [g for g in ours.get("events", []) if g["sport"] == "basketball_nba"]
        checks = [live_check(game, venue(game, True), asked) for game in games]
        if not any(checks):
            break
        _save(
            folder, f"live_{n:02d}", {"at": asked, "checks": list(filter(None, checks))}
        )

    def title(path: str, n: int) -> dict:
        """Asked before the page itself, so a price that changes in between reads as moved."""
        if titles is not None and n >= titles:
            return {}
        page, at = read(f"{WEB}{path}", text=True), time.time()
        said = re.search(r"<title[^>]*>([^<]*)</title>", page or "")
        return {"title": said and html.unescape(said[1]), "title_at": at}

    items = (read(DISCOVER) or {"items": []})["items"]
    at = time.time()
    _save(folder, "shown_00_feed", {"at": at, "items": items})
    numbers = [number for item in items for number in on_a_feed_item(item, at)]
    # A grouped card opens a collection as well.
    behind = [item["data"].get("collection_ref") or item["data"] for item in items]
    kinds = ("collection", "bundle")
    slugs = [d.get("slug") for d, item in zip(behind, items) if item["type"] in kinds]
    for n, slug in enumerate(filter(None, dict.fromkeys(slugs)), 1):
        collection, at = read(f"{SITE}/api/containers/{slug}"), time.time()
        _save(folder, f"shown_{n:02d}", {"at": at, "collection": collection})
        numbers += in_a_collection(collection or {}, at)
    wanted = dict.fromkeys(number.page for number in numbers if number.page[1])
    markets = [of for kind, of in wanted if kind == "market"]
    games = [of for kind, of in wanted if kind == "game"]
    card_of = {card["id"]: card for card in reversed(list(_cards_shown(items)))}
    for n, market in enumerate(markets[:cards]):
        address = f"{SITE}/api/futures/{market}"
        saved = title(f"/futures/{market}", n)
        page = read(f"{address}?representation=verified_title")
        if not page:
            continue
        saved |= {"at": time.time(), "card": card_of.get(market), "page": page}
        saved["week"] = read(f"{address}/history?hours=168")
        if n < whole_lines and page.get("created_at"):
            hours = (time.time() - when(page["created_at"])) / 3600 + 25
            hours = int(min(26280, max(720, hours)))
            saved["line"] = read(f"{address}/history?hours={hours}&range=full")
            saved["venue_start"] = _venue_start(read, page)
        _save(folder, f"market_{market}", saved)
    for n, game in enumerate(games[:cards]):
        address = f"{SITE}/api/events/{game}"
        saved = title(f"/events/{game}", n)
        page = read(address)
        if page:
            saved |= {"at": time.time(), "page": page}
            saved["line"] = read(f"{address}/history?hours=24")
            _save(folder, f"open_game_{game}", saved)

    done = read(
        f"{SITE}/api/events?sport=basketball_nba&status=completed&past_days=1&days=1&limit=50"
    )
    for game in (done or {}).get("events", []):
        address = f"{SITE}/api/events/{game['id']}"
        page = read(address)
        if not page or not page.get("completed_at"):
            continue
        saved = {"at": time.time(), "page": page}
        saved["props"] = (read(f"{address}/game-markets") or {}).get("player_props")
        side = venue(page)
        settled = side is not None and side.get("result") in ("yes", "no")
        saved["venue_home"] = side if settled else None
        _save(folder, f"game_{game['id']}", saved)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    steps = parser.add_subparsers(dest="step", required=True)
    step = steps.add_parser("collect")
    step.add_argument("--out", type=Path, required=True)
    step.add_argument(
        "--cards", type=int, help="read the pages of only N markets and N games"
    )
    step.add_argument(
        "--titles", type=int, help="the same for browser titles, 0 for none"
    )
    step = steps.add_parser("judge")
    step.add_argument("--in", dest="folder", type=Path, required=True)
    asked = parser.parse_args()
    if asked.step == "collect":
        collect(asked.out, Reader(), cards=asked.cards, titles=asked.titles)
    else:
        print(json.dumps(judge(asked.folder), indent=1))


if __name__ == "__main__":
    main()
