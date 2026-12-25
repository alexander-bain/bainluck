"""Optional art for already selected Kalshi rank and milestone rows.

Look back through the exact market and outcome IDs, never search a question
for a name. Missing art must not affect row order, admission or links.
"""

import re
from collections import Counter

from app.utils.discover_image_policy import _fold_ascii
from app.utils.discover_milestones import _HOSTS
from app.utils.film_poster_art import lookup_award_poster_art

# ESPN paths from uxp176_playoffs_ncaab_control and uxp175_playoffs_epl_stale.
# Require the venue's suffix AND the full label. Miami (OH) is a different school.
_SCHOOLS = {
    ("CONN", "UConn"): "/i/teamlogos/ncaa/500/41.png",
    ("UCLA", "UCLA"): "/i/teamlogos/ncaa/500/26.png",
    ("SJU", "St. John's"): "/i/teamlogos/ncaa/500/2599.png",
    ("MIA", "Miami (FL)"): "/i/teamlogos/ncaa/500/2390.png",
    ("TEX", "Texas"): "/i/teamlogos/ncaa/500/251.png",
    ("TTU", "Texas Tech"): "/i/teamlogos/ncaa/500/2641.png",
    ("NEB", "Nebraska"): "/i/teamlogos/ncaa/500/158.png",
    ("FLA", "Florida"): "/guid/8df51f32-296a-31ef-913b-cd0845841945/logos/default.png",
}
_CLUBS = {
    ("ARS", "Arsenal"): "/i/teamlogos/soccer/500/359.png",
    ("MCI", "Manchester City"): "/i/teamlogos/soccer/500/382.png",
    ("LFC", "Liverpool"): "/i/teamlogos/soccer/500/364.png",
    # Verified UCL images in data/groupings/machinery_subject_art.json.
    # Use Kalshi codes here. MUN means Manchester United on these contracts.
    ("BAR", "Barcelona"): "/i/teamlogos/soccer/500/83.png",
    ("RMA", "Real Madrid"): "/i/teamlogos/soccer/500/86.png",
    ("PSG", "PSG"): "/i/teamlogos/soccer/500/160.png",
    ("BMU", "Bayern Munich"): "/i/teamlogos/soccer/500/132.png",
}
# Exact WNBA slugs and logo_large in sports_series_game_order_9602 and
# sports_upcoming_imminent_mnf_9489. The same city can play in several leagues.
_WNBA = {
    ("IND", "Indiana"): "/i/teamlogos/wnba/500/ind.png",
    ("LV", "Las Vegas"): "/i/teamlogos/wnba/500/lv.png",
    ("MIN", "Minnesota"): "/i/teamlogos/wnba/500/min.png",
    ("NY", "New York"): "/i/teamlogos/wnba/500/ny.png",
}
_CRESTS = {
    "KXNCAAMBTOPAPRANK": _SCHOOLS,
    "KXNCAAMBAPRANK": _SCHOOLS,
    "KXNCAAMBKENPOMTOP": _SCHOOLS,
    "KXMARMADROUND": _SCHOOLS,
    "KXUCLROUND": _CLUBS,
}
_PLAYERS = {
    ("nba", "VWEMBANYAMA1"): "Victor Wembanyama",
    ("nba", "LDONCIC77"): "Luka Dončić",
    ("nba", "GANTETOKOUNMPO7"): "Giannis Antetokounmpo",
    ("nba", "JTATUM0"): "Jayson Tatum",
    ("nba", "SGILGEOUSALEXANDER2"): "Shai Gilgeous-Alexander",
    ("nba", "KTOWNS32"): "Karl-Anthony Towns",
    ("nhl", "MCELEBRINI71"): "Macklin Celebrini",
    ("nhl", "LDRAISAITL29"): "Leon Draisaitl",
    ("nhl", "CMCDAVID97"): "Connor McDavid",
}


def _portrait(league, code, name, register):
    if _PLAYERS.get((league, code)) != name:
        return None
    alias = _fold_ascii(name)
    entry = register.get("key:" + alias.replace(" ", "-") + "-" + league)
    if (
        not entry
        or register.get(alias) is not entry
        or entry.get("kind") != "person"
        or entry.get("presentation") != "portrait"
        or entry.get("credit") != "ESPN " + league.upper()
    ):
        return None
    match = re.fullmatch(
        rf"https://www\.espn\.com/{league}/player/_/id/([1-9][0-9]*)",
        entry.get("source_page", ""),
    )
    if (
        match
        and entry.get("url")
        == f"https://a.espncdn.com/i/headshots/{league}/players/full/{match[1]}.png"
    ):
        return {"kind": "portrait", "url": entry["url"]}
    return None


def _field_mark(row, fields, register):
    if len(row["outcome_ids"]) != len(fields):
        return None
    series = set()
    codes = set()
    for parent, oid in zip(fields, row["outcome_ids"], strict=True):
        ticker = parent.get("external_id") or ""
        series.add(ticker.partition("-")[0])
        matches = [o for o in parent["outcomes"] if str(o["id"]) == oid]
        if len(matches) != 1 or matches[0]["name"] != row["name"]:
            return None
        child = matches[0].get("external_id") or ""
        if not child.startswith(ticker + "-"):
            return None
        codes.add(child[len(ticker) + 1 :])
    if len(codes) != 1:
        return None
    code = codes.pop()
    if series in (
        {"KXNBAALLSTARS", "KXNBAASSTARTERS"},
        {"KXNBAAWARDFIN", "KXNBA1STTEAM"},
    ):
        return _portrait("nba", code, row["name"], register)
    if series == {"KXUCLROUND", "KXUCLTOP8"}:
        crests = _CLUBS
    elif len(fields) == 3 and series == {"KXWNBAPLAYOFF", "KXWNBASEMIFINAL", "KXWNBAFINAL"}:
        crests = _WNBA
    elif series == {"KXNCAAMBBIGEASTQUAL", "KXNCAAMBCONF1SEED"}:
        crests = _SCHOOLS
    elif len(series) == 1:
        family = series.pop()
        if family in {"KXNHLSEASONPPTS", "KXNHLSEASONGOALS"}:
            return _portrait("nhl", code, row["name"], register)
        crests = _CRESTS.get(family, {})
    else:
        return None
    path = crests.get((code, row["name"]))
    if path:
        return {"kind": "crest", "url": "https://a.espncdn.com" + path}
    return None


def _subject_mark(row, parent):
    ticker = parent.get("external_id") or ""
    name = row["name"]
    if match := re.fullmatch(r"KXNBAPLAYOFFHOST-[0-9]{2}([A-Z]{2,3})", ticker):
        label = _HOSTS.get(match[1])
        if (
            label
            and name == ("LA Lakers" if match[1] == "LAL" else label)
            and parent["name"] == f"{label}: Number of Home Playoff Games"
        ):
            return {"kind": "nba", "detail": label}
    # Only the January film ceremony refers to the preceding release year.
    if match := re.fullmatch(r"KXCCCOUNT-[0-9]{2}JAN([0-9]{2})[A-Z0-9]+", ticker):
        if re.fullmatch(
            rf"How many awards will {re.escape(name)} win at the [0-9]+(?:st|nd|rd|th) Critics Choice Awards\?",
            parent["name"],
        ):
            return lookup_award_poster_art(name, film_year=1999 + int(match[1]))
    return None


def add_comparison_marks(card: dict, parents: dict, register: dict) -> None:
    """Decorate a fresh table before the client can sort its rows."""
    if card["source"] != "kalshi" or card["kind"] not in {"podium", "milestones"}:
        return
    fields = [parents.get(("kalshi", mid)) for mid in card["market_ids"]]
    if not all(fields):
        return
    rows = card["rows"]
    if card.get("by_subject"):
        if len(rows) != len(fields):
            return
        marks = [_subject_mark(r, m) for r, m in zip(rows, fields, strict=True)]
    else:
        marks = [_field_mark(row, fields, register) for row in rows]
    # Two different names resolving to the same illustration are ambiguous.
    counts = Counter(mark.get("url") or mark["detail"] for mark in marks if mark)
    for row, mark in zip(rows, marks, strict=True):
        if mark and counts[mark.get("url") or mark["detail"]] == 1:
            row["mark"] = mark
