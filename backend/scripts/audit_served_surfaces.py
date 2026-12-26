"""Dated readings of what readers are shown, for the /evals rows that had none.

#14071 one number everywhere · #14072 settled means settled · #14076 the source's
own number · #14078 player lines graded right · #14081 the line covers the market.

Two steps, started by hand from `backend/`. Nothing here is scheduled, writes to
the site or asks a model.

    python3 -m scripts.audit_served_surfaces collect --out DIR
    python3 -m scripts.audit_served_surfaces judge --in DIR > reading.json

`collect` makes public reads only, about eight a minute, and saves every answer as
it came. `judge` reads those files and prints the counts and the ids that failed,
so a reading can be judged again without asking again.

A market's whole line is built in the background when somebody asks for it. Asking
for a hundred of them fills that queue for everybody, so `collect` asks for ten.
"""

from __future__ import annotations

import argparse
import gzip
import json
import math
import re
import statistics
import sys
import time
import unicodedata
import urllib.error
import urllib.request
from datetime import UTC, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.utils.agent_origin import tagged

SITE = "https://api.bainluck.com"
KALSHI = "https://api.elections.kalshi.com/trade-api/v2"
#: Two chances that differ by less than this print as one number.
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
    were seen. Numbers that are all off by one factor are not a move: the card or
    the page scaled its field and the other did not.
    """
    by_id = {row["id"]: row for row in page["outcomes"]}
    by_name = {row["name"]: row for row in page["outcomes"]}
    seen = when(card.get("price_observed_at"))
    off, factors = [], []
    for row in card.get("top_outcomes") or []:
        if row.get("probability") is None:
            continue
        twin = by_id.get(row["id"]) or by_name.get(row["name"]) or {}
        theirs = twin.get("probability")
        factors.append(row["probability"] / theirs if theirs else None)
        if theirs is None or abs(row["probability"] - theirs) > SAME:
            off.append(
                when(twin.get("price_changed_at")) if theirs is not None else None
            )
    if not off:
        return "same"
    one_factor = (
        len(factors) > 1 and None not in factors and max(factors) - min(factors) < 0.002
    )
    later = seen is not None and all(at is not None and at > seen for at in off)
    return "moved" if later and not one_factor else "differs"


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
    for saved in _load(folder, "market_"):
        read_at.append(saved["at"])
        market = saved["page"]["id"]
        cards[judge_card(saved["card"], saved["page"])].append(market)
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

    def __call__(self, url: str, at_once: bool = False) -> dict | None:
        """`at_once`: ask now and make up the wait before the next read."""
        if not at_once:
            time.sleep(max(0.0, self.free_at - time.time()))
        self.free_at = max(time.time(), self.free_at) + self.pause
        request = urllib.request.Request(
            url, headers=tagged(url, {"User-Agent": "bainluck-surface-check/1.0"})
        )
        try:
            with urllib.request.urlopen(request, timeout=60) as answer:
                return json.loads(answer.read())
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


def collect(
    folder: Path,
    read: Reader,
    cards: int | None = None,
    whole_lines: int = 10,
    live_rounds: int = 10,
) -> None:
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

    feed = read(f"{SITE}/api/feed") or {"items": []}
    shown = [item["data"] for item in feed["items"] if item["type"] == "futures"]
    for n, card in enumerate(shown[:cards]):
        address = f"{SITE}/api/futures/{card['id']}"
        page = read(f"{address}?representation=verified_title")
        if not page:
            continue
        saved = {"at": time.time(), "card": card, "page": page}
        saved["week"] = read(f"{address}/history?hours=168")
        if n < whole_lines and page.get("created_at"):
            hours = (time.time() - when(page["created_at"])) / 3600 + 25
            hours = int(min(26280, max(720, hours)))
            saved["line"] = read(f"{address}/history?hours={hours}&range=full")
            saved["venue_start"] = _venue_start(read, page)
        _save(folder, f"market_{card['id']}", saved)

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
    step.add_argument("--cards", type=int, help="read only the first N cards")
    step = steps.add_parser("judge")
    step.add_argument("--in", dest="folder", type=Path, required=True)
    asked = parser.parse_args()
    if asked.step == "collect":
        collect(asked.out, Reader(), cards=asked.cards)
    else:
        print(json.dumps(judge(asked.folder), indent=1))


if __name__ == "__main__":
    main()
