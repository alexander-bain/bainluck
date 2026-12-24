"""A line's title in plain words: "at least 12 rebounds", never "O/U 11.5" (#14642).

Polymarket titles a total or a player line with the betting format, and we keep
its words as the stored name. A reader is shown these instead (Call 137):

    Dana Harlow: Rebounds O/U 11.5   -> Dana Harlow: at least 12 rebounds
    Elms vs. Oaks: O/U 1.5           -> Elms vs. Oaks: at least 2 goals
    Elms vs. Oaks: 1st Half O/U 1.5  -> Elms vs. Oaks: 1st half, at least 2 goals
    Elms vs. Oaks: Elms O/U 2.5      -> Elms vs. Oaks: Elms, at least 3 goals
    Games Total: O/U 3.5             -> At least 4 games
    Reed vs. Vale: Match O/U 21.5    -> Reed vs. Vale: more than 21.5 in the match

The rules:

* A line ending in .5 on something counted in whole things reads "at least N", N
  being the next whole number: the chance shown is the chance of the higher side
  (``plain_total_lead_id``).
* Any other line reads "more than X": exactly 7 is not a yes on a line of 7.
* What is counted comes from the venue's own words or, for a game's own score,
  from the sport (goals, runs, points). When neither says, nothing is named but
  the place ("in the match", "in set 2").

DISPLAY ONLY. The stored name goes on driving matching, grading, dedup and
ranking, so these functions are called where a title is served, never inside
``futures_reader_name``. A title without the format comes back as it went in.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence

from app.utils.final_score_margin import _SPORT_SCORING_UNIT

_TOKEN = r"(?<![A-Za-z0-9])(?:O\s?/\s?U|over\s*[/-]\s*under)(?![A-Za-z])"
_ANY_TOKEN = re.compile(_TOKEN, re.IGNORECASE)
_SHAPE = re.compile(
    rf"^(?P<before>.*?)\s*{_TOKEN}\s*(?P<line>\d+(?:\.\d+)?)(?P<after>.*)$",
    re.IGNORECASE,
)

#: A game's own score, by the first word of the sport key or by our own category.
_SCORE_UNIT = {**_SPORT_SCORING_UNIT, "football": "point", "hockey": "goal"}

#: What a line can count in WHOLE things. A noun that is not here keeps its own
#: words and its half number, so a distance or a share is never rounded up.
_COUNTED = {
    "RBIs": "RBI",
    "aces": "ace",
    "assists": "assist",
    "attempts": "attempt",
    "bases": "base",
    "birdies": "birdie",
    "blocks": "block",
    "bogeys": "bogey",
    "breaks": "break",
    "cards": "card",
    "carries": "carry",
    "catches": "catch",
    "completions": "completion",
    "corners": "corner",
    "doubles": "double",
    "faults": "fault",
    "fouls": "foul",
    "fours": "four",
    "frames": "frame",
    "games": "game",
    "goals": "goal",
    "hits": "hit",
    "interceptions": "interception",
    "kills": "kill",
    "knockdowns": "knockdown",
    "laps": "lap",
    "legs": "leg",
    "maps": "map",
    "outs": "out",
    "passes": "pass",
    "points": "point",
    "punts": "punt",
    "rebounds": "rebound",
    "receptions": "reception",
    "rounds": "round",
    "runs": "run",
    "sacks": "sack",
    "saves": "save",
    "sets": "set",
    "shots": "shot",
    "singles": "single",
    "sixes": "six",
    "steals": "steal",
    "strikeouts": "strikeout",
    "tackles": "tackle",
    "takedowns": "takedown",
    "three-pointers": "three-pointer",
    "throws": "throw",
    "touchdowns": "touchdown",
    "tries": "try",
    "triples": "triple",
    "turnovers": "turnover",
    "walks": "walk",
    "wickets": "wicket",
    "yards": "yard",
}
#: Counted in parts of one: the line keeps its number ("more than 5.5 innings").
_MEASURED = frozenset({"innings", "minutes", "seconds"})
_VENUE_NOUNS = {
    "3-pointers": "three-pointers",
    "3pointers": "three-pointers",
    "threes": "three-pointers",
    "pts": "points",
    "rebs": "rebounds",
    "asts": "assists",
    "yds": "yards",
    "tds": "touchdowns",
    "rbis": "RBIs",
}

_MATCHUP = re.compile(r"\s(?:vs\.?|v\.?|@|at)\s", re.IGNORECASE)
_PLACES = frozenset({"match", "game", "fight", "bout", "series"})
_ORDINALS = {"first": "1st", "second": "2nd", "third": "3rd", "fourth": "4th"}
_PARTS = {"h": "half", "q": "quarter", "p": "period"}
_PERIOD = re.compile(
    r"\b(?:(?P<five>(?:1st|first)\s+5(?:\s+innings)?|F5)"
    r"|(?P<nth>1st|2nd|3rd|4th|first|second|third|fourth)\s+"
    r"(?P<part>half|quarter|period|inning|set)"
    r"|(?P<no>[1-4])(?P<short>[HQP])|(?P<short2>[QP])(?P<no2>[1-4])"
    r"|(?P<stage>set|map|game)\s+(?P<stage_no>\d+)"
    r"|(?P<regulation>regulation(?:\s+time)?))\b",
    re.IGNORECASE,
)
#: "Reed vs Vale Set 2": the matchup, then what the line is about, with no colon.
_MATCHUP_THEN_LABEL = re.compile(
    r"^(?P<lead>.+?\s(?:vs\.?|v\.?|@)\s.+?)\s+"
    r"(?P<label>(?:total|match|set\s+\d|map\s+\d|game\s+\d|[1-4][HQP]\b"
    r"|(?:1st|2nd|3rd|4th|first|second|third|fourth)\s).*)$",
    re.IGNORECASE,
)
_UNIT_AFTER = re.compile(r"^(?P<unit>.*?)(?P<tail>\s*(?::|\(|-\s|\bin\b|\bat\b).*)?$")
_SHOTS_ON = re.compile(r"^(?P<what>.*\bshots) on (?P<where>goal|target)$")
_ENDINGS_DROPPED = re.compile(r"\s+(?:made|recorded|thrown|scored)$", re.IGNORECASE)
_ENDINGS_KEPT = re.compile(
    r"^(?P<what>.+?)(?P<end>\s+(?:allowed|attempted|conceded|faced|missed|taken|won))$"
)


def _lower(words: str) -> str:
    """Lower case, but an all-capitals word is a name and stays one ("RBIs", "PRA")."""
    return " ".join(
        w if len(w) > 1 and w.rstrip("s").isupper() else w.lower()
        for w in words.split()
    )


def _one_unit(words: str) -> tuple[str, str] | None:
    """``("home runs", "home run")`` for one counted thing in the venue's words."""
    text = _lower(_ENDINGS_DROPPED.sub("", words.strip()))
    shots = _SHOTS_ON.match(text)
    if shots:
        return text, f"{shots['what'][:-1]} on {shots['where']}"
    kept = _ENDINGS_KEPT.match(text)
    end = kept["end"] if kept else ""
    *front, noun = (kept["what"] if kept else text).split() or [""]
    noun = _VENUE_NOUNS.get(noun.lower(), noun)
    if noun not in _COUNTED or "fantasy" in front:
        return None
    lead = "".join(f"{w} " for w in front)
    return f"{lead}{noun}{end}", f"{lead}{_COUNTED[noun]}{end}"


def _counted_unit(words: str) -> tuple[str, str] | None:
    """What the venue's words count, many and one, or None when it is not whole things."""
    text = words.strip(" :,")
    bare = re.sub(r"^total\s+|\s+total$", "", text, flags=re.IGNORECASE)
    # "Total Bases" is the name of a statistic; "Total Sets" is a count of sets.
    if bare.lower() == "bases":
        return "total bases", "total base"
    parts = [p for p in re.split(r"\s*(?:\+|&|,|\band\b)\s*", bare) if p]
    if not parts:
        return None
    units = []
    for i, part in enumerate(parts):
        unit = _one_unit(part)
        if unit is None:
            # "Passing + Rushing Yards": the first half borrows the last one's noun.
            if i == len(parts) - 1 or not part.lower().endswith("ing"):
                return None
            unit = (part.lower(), part.lower())
        units.append(unit)
    if len(units) == 1:
        return units[0]
    many, one = zip(*units)
    return (
        f"{', '.join(many[:-1])} and {many[-1]}",
        f"{', '.join(one[:-1])} or {one[-1]}",
    )


def _take_period(label: str) -> tuple[str, str, str]:
    """``(period, "in ..." phrase, label without it)``; empty strings when none."""
    m = _PERIOD.search(label)
    if m is None:
        return "", "", label
    rest = " ".join((label[: m.start()] + " " + label[m.end() :]).split()).strip(" :,-")
    if m["five"]:
        return "first 5 innings", "in the first 5 innings", rest
    if m["stage"]:
        period = f"{m['stage'].lower()} {m['stage_no']}"
        return period, f"in {period}", rest
    if m["regulation"]:
        return "regulation", "in regulation", rest
    if m["nth"]:
        nth = _ORDINALS.get(m["nth"].lower(), m["nth"].lower())
        part = m["part"].lower()
    else:
        nth = {"1": "1st", "2": "2nd", "3": "3rd", "4": "4th"}[m["no"] or m["no2"]]
        part = _PARTS[(m["short"] or m["short2"]).lower()]
    if part == "set":
        return f"set {nth[0]}", f"in set {nth[0]}", rest
    return f"{nth} {part}", f"in the {nth} {part}", rest


def _take_side(label: str, lead: str) -> tuple[str, str]:
    """``(side, label without it)`` when the label opens with one side of the matchup."""
    sides = [s.lower() for s in _MATCHUP.split(lead.rsplit(": ", 1)[-1])]
    words = label.split()
    for size in range(len(words), 0, -1):
        side = " ".join(words[:size])
        if any(re.search(rf"\b{re.escape(side.lower())}(?!\w)", s) for s in sides):
            return side, " ".join(words[size:])
    return "", label


def _split_label(before: str) -> tuple[str, str]:
    """The matchup or person a title is about, and what its line is about."""
    text = before.strip()
    if text.endswith(":"):
        lead, label = text.rstrip(" :"), ""
    elif ": " in text:
        lead, label = text.rsplit(": ", 1)
    else:
        lead, label = "", text
    if not label and not _MATCHUP.search(f" {lead} "):
        return "", lead
    if _MATCHUP.search(label):
        joined = f"{lead}: {label}" if lead else label
        inline = _MATCHUP_THEN_LABEL.match(joined)
        if inline is None:
            return joined, ""
        return inline["lead"].rstrip(" :-\u2013\u2014"), inline["label"]
    return lead, label


def _without_token(text: str) -> str:
    """The last resort for a shape nobody has read: the words, without the format."""
    text = re.sub(rf"{_TOKEN}\s*(?=\d)", "more than ", text, flags=re.IGNORECASE)
    return " ".join(_ANY_TOKEN.sub(" ", text).split())


def plain_total_title(name: str | None, sport: str | None = None) -> str | None:
    """``name`` with a betting line said in plain words; any other name unchanged.

    ``sport`` is a sport key or our own category ("soccer_epl", "soccer"). It is
    read only for a game's own score, never for what a player or a set counts.
    """
    if not name or not _ANY_TOKEN.search(name):
        return name
    shape = _SHAPE.match(" ".join(name.split()))
    # Several lines joined by a bar are not one line: keep the venue's own order.
    if shape is None or "|" in name:
        return _without_token(name)
    line = shape["line"]
    after = shape["after"].strip().rstrip("?").strip()
    lead, label = _split_label(shape["before"])
    is_matchup = bool(_MATCHUP.search(f" {lead} "))
    period, in_period, label = _take_period(label)
    place = ""
    if label.lower() in _PLACES:
        place, label = f"in the {label.lower()}", ""
    label, team_totals = re.subn(r"\s*\bteam total\b", "", label, flags=re.IGNORECASE)
    label = label.strip(" :,")
    subject = ""
    if is_matchup and label:
        subject, label = _take_side(label, lead)

    unit = _counted_unit(label) if label else None
    if unit is None and after:
        # "O/U 9.5 Total Corners", "Over/Under 2.5 goals: Elms vs. Oaks".
        said = _UNIT_AFTER.match(after)
        unit = _counted_unit(said["unit"])
        if unit is not None:
            after = (said["tail"] or "").strip()
    if unit is None and label and not lead and label.lower() != "total":
        # "Rams O/U 27.5": a bare name, so the line is on that side's own score.
        subject, label = label, ""
    if label.lower() == "total":
        label = ""
    if unit is None and not label and not place:
        score = _SCORE_UNIT.get((sport or "").lower().split("_")[0])
        unit = (f"{score}s", score) if score else None

    last_word = label.lower().split()[-1:] or [""]
    if unit is not None:
        many, one = unit
        if line.endswith(".5"):
            count = int(line[:-2]) + 1
            claim = f"at least {count} {one if count == 1 else many}"
        else:
            claim = f"more than {line} {one if line == '1' else many}"
    elif "fantasy" in label.lower() or last_word[0] in _MEASURED:
        claim = f"more than {line} {_lower(label)}"
    elif label:
        claim = f"{_lower(label)}, more than {line}"
    else:
        where = in_period or place or ("in the match" if is_matchup else "")
        claim, period = f"more than {line} {where}".strip(), ""
    if team_totals and not subject:
        claim = f"team total, {claim}"

    about = [part for part in (subject, period) if part]
    if lead:
        title = f"{lead}: {', '.join([*about, claim])}"
    elif about:
        title = f"{', '.join(about)}: {claim}"
    else:
        title = claim
    title = f"{title}{'' if after.startswith(':') else ' '}{after}".strip()
    title = title[0].upper() + title[1:]
    return _without_token(title) if _ANY_TOKEN.search(title) else title


_CLAIM = re.compile(r"\b(?:at least|more than) \d", re.IGNORECASE)


def plain_total_lead_id(
    outcomes: Sequence[Mapping[str, object]], name: str | None
) -> int | None:
    """The row a plain title is about, when another row leads the page on price.

    "At least 12 rebounds" is what the higher side says, so the one big number a
    market's page, its shared picture or a widget prints under it is Over's. With
    Under at 59% the page used to put 59% there, which reads as the chance of 12.

    ``name`` is the stored name. None keeps the ordinary leader: the title states
    no line, the board is not one Over and one Under, Over has no number, or Over
    leads already.
    """
    if not name or not _ANY_TOKEN.search(name) or len(outcomes) != 2:
        return None
    if not _CLAIM.search(plain_total_title(name) or ""):
        return None
    sides = {
        word: row
        for row in outcomes
        for word in str(row.get("name") or "").lower().split()[:1]
    }
    over = sides.get("over")
    if over is None or "under" not in sides or over.get("probability") is None:
        return None
    leader = max(outcomes, key=lambda row: row.get("probability") or 0.0)
    return None if leader is over else over.get("id")


def total_title_sport(market) -> str | None:
    """The sport ``plain_total_title`` reads for ``market``, never a lazy load."""
    category = getattr(market, "llm_sport_category", None)
    if category:
        return category
    return getattr(getattr(market, "__dict__", {}).get("sport"), "key", None)


_PRINTED_CLAIM = re.compile(
    r"\b(?:at least (?P<count>\d{1,6})|more than (?P<line>\d{1,6}(?:\.\d{1,3})?))\b",
    re.IGNORECASE,
)
_UNIT_WORDS = frozenset(w.lower() for pair in _COUNTED.items() for w in pair)


def _printed_claim(text: str) -> tuple[str, re.Match[str]] | None:
    """What a printed title is about, and its claim. String steps: a reader typed this."""
    for claim in _PRINTED_CLAIM.finditer(text):
        before = text[: claim.start()].rstrip()
        about, mark = before[:-1], before[-1:]
        if mark == ",":
            # "Elms vs. Oaks: 1st half, at least 2": the matchup, not the part of it.
            about = about.rpartition(":")[0] or about.partition(",")[0]
        if about.strip() and mark in (":", ","):
            return about.strip(), claim
    return None


def stored_words_for_plain_total(query: str) -> tuple[str, str] | None:
    """What the stored name holds when ``query`` is a title printed above.

    ``("Dana Harlow", "11.5")`` for "Dana Harlow: at least 12 rebounds", else None.
    A market must be found by the title we print (#14459), and a tapped dropdown
    row is saved as a recent search in those words.
    """
    text = " ".join((query or "").split()).rstrip("?! ")
    printed = _printed_claim(text)
    if printed is None:
        return None
    about, claim = printed
    after = text[claim.end() :].lower().replace(",", " ").split()
    if not _UNIT_WORDS.intersection(after[:6]) and (
        claim["count"] or (after and after[0] != "in")
    ):
        return None
    segments = [part.strip() for part in re.split(r"[:,]\s", about)]
    names = [part for part in segments if part and not _PERIOD.fullmatch(part)]
    who = max(names, key=len, default="")
    if len(who) < 3:
        return None
    return who, f"{int(claim['count']) - 1}.5" if claim["count"] else claim["line"]
