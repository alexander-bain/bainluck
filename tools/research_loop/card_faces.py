"""Compile the exact private-draft face before a forecast or display is locked."""

from __future__ import annotations

import json
import re
from datetime import datetime
from unicodedata import category as unicode_category
from unicodedata import normalize
from zoneinfo import ZoneInfo

from app.utils.daily_label_set import is_placeholder_card_text
from app.utils.graded_card import rendered_card_percents, rendered_percent

_TOPICS = {
    "Sports": "sports football nfl basketball nba baseball mlb hockey nhl soccer tennis golf mma boxing racing motorsports ncaa ncaaf ncaab wnba cricket olympics esports",
    "Culture": "culture entertainment entertainment_celebrity celebrity celebrities people music film movies movie tv television awards arts pop_culture media",
    "Politics": "politics politics_law elections government us_politics law",
    "World": "world international geopolitics global_affairs foreign_policy",
    "Business": "economy economics business finance companies financials markets stocks crypto cryptocurrency commodities",
    "Technology": "tech technology tech_ai ai",
    "Weather": "weather climate environment",
    "Science": "science space science_weird_religion health",
    "Society": "society religion social",
}
_TOPICS = {
    alias: name for name, aliases in _TOPICS.items() for alias in aliases.split()
}

# Reader vocabulary, independent of the predicate extractor. Only an exact
# recognized category is shortened. Dates, comparators and quantities survive.
_HONORS = {
    "best score soundtrack for visual media (includes film and television)": "Best Score",
    "best score soundtrack for visual media": "Best Score",
}
_META = (
    "research batch",
    "wave 2",
    "grade the pairing",
    "grade the combination",
    "grade the card",
    "as a whole",
    "combinations ·",
    "singles ·",
    "matched_random_control",
    "acquisition_arm",
    "blind research",
    "label-drafts-",
    "unresolved option",
)


# The eight BMP characters fill gaps in the mathematical script capital
# alphabet. Only these 26 capitals take the two script style selectors.
_SCRIPT_CAPITALS = frozenset("𝒜ℬ𝒞𝒟ℰℱ𝒢ℋℐ𝒥𝒦ℒℳ𝒩𝒪𝒫𝒬ℛ𝒮𝒯𝒰𝒱𝒲𝒳𝒴𝒵")


def _visible_text(value):
    # Ignore invisible treatment padding, without removing diacritics or
    # changing emoji / ideographic presentation selectors on their bases.
    chars = []
    for ch in normalize("NFC", value):
        if unicode_category(ch) == "Cf" or ch == "\u034f":
            continue
        if "\ufe00" <= ch <= "\ufe0f":
            if not chars:
                continue
            base = chars[-1]
            # Check before NFKC folds the information symbol and math
            # script letters into plain letters. The latter take VS1/2.
            category = unicode_category(base)
            if base != "ℹ" and (
                (ch in "\ufe0e\ufe0f" and category[0] in "LM")
                or (
                    category in {"Ll", "Lu", "Lt"}
                    and not (base in _SCRIPT_CAPITALS and ch in "\ufe00\ufe01")
                )
            ):
                continue
            # Preserve emoji punctuation, keycap bases, symbols and CJK
            # variants. A selector on ordinary punctuation adds no treatment.
            if base not in "#*0123456789‼⁉〰〽" and (
                base.isascii()
                or base.isspace()
                or category.startswith("P")
                or "\ufe00" <= base <= "\ufe0f"
            ):
                continue
        chars.append(ch)
    cleaned = normalize("NFKC", "".join(chars))
    return " ".join(cleaned.casefold().split())


def line(text, max_len=500, *, frozen=False):
    if (
        not isinstance(text, str)
        or not text.strip()
        or text != text.strip()
        or len(text.splitlines()) != 1
        or "\x00" in text
    ):
        raise ValueError("invalid display line")
    prefix, sep, suffix = text.rpartition(" (")
    if (
        sep
        and prefix.endswith("?")
        and suffix.endswith("%)")
        and suffix[:-2].replace(".", "", 1).isdigit()
    ):
        if frozen:
            raise ValueError("quote in frozen display")
        text = prefix
    if is_placeholder_card_text(text) or text.casefold().strip("[] ") in {
        "unknown",
        "placeholder",
    }:
        raise ValueError("placeholder display")
    if len(text) > max_len or text.endswith(("…", "...")):
        raise ValueError("overflow or clipped display")
    folded = _visible_text(text)
    if any(tag in folded for tag in _META):
        raise ValueError("internal instructions in reader copy")
    return text


def option_label(text, *, frozen=True):
    raw = line(text, 700, frozen=frozen)
    # Split the outer balanced parenthesis only. Inner award qualifiers remain
    # attached to the correct choice. Never delete a free-form condition.
    if raw.endswith(")"):
        depth = 0
        for i in range(len(raw) - 1, -1, -1):
            depth += (raw[i] == ")") - (raw[i] == "(")
            if depth == 0:
                subject = raw[:i].strip()
                award, sep, category = raw[i + 1 : -1].partition(": ")
                if subject and sep and award.endswith(" Winner"):
                    award = award.removesuffix(" Winner")
                    category = _HONORS.get(category.casefold(), category)
                    raw = f"{subject} — {award} ({category})"
                break
    return line(raw, 120, frozen=True)


def topic(record):
    for k in (
        "life_domain",
        "llm_sport_category",
        "category",
        "macro_domain",
        "context_line",
        "topic",
    ):
        key = "_".join(
            str(record.get(k) or "").strip().casefold().replace("-", " ").split()
        )
        if key in _TOPICS:
            return _TOPICS[key]
    raise ValueError("missing reader category")


# Match the grading client's calendar rule. This owner-only study freezes
# en-US/Pacific copy, independent of the Cloud machine's time zone and locale.
_READER_ZONE = ZoneInfo("America/Los_Angeles")
_MONTHS = [
    "Jan",
    "Feb",
    "Mar",
    "Apr",
    "May",
    "Jun",
    "Jul",
    "Aug",
    "Sep",
    "Oct",
    "Nov",
    "Dec",
]
_ISO_DATE = re.compile(
    r"\b[0-9]{4}-[0-9]{2}-[0-9]{2}(?:T[0-9]{2}:[0-9]{2}:[0-9]{2}"
    r"(?:\.[0-9]+)?(?:Z|[+-][0-9]{2}:[0-9]{2}))?\b"
)


def horizon(record):
    value = record.get("resolution_date")
    if not isinstance(value, str):
        raise ValueError("missing resolution horizon")
    try:
        instant = datetime.fromisoformat(value)
    except ValueError:
        raise ValueError("invalid resolution horizon") from None
    # Bare calendar dates and declared UTC midnight retain their written day.
    # An offset timestamp that merely *converts* to midnight remains an instant.
    if len(value) > 10:
        if instant.tzinfo is None:
            raise ValueError("missing resolution time zone")
        if not re.fullmatch(r"T00:00:00(?:\.0+)?(?:Z|\+00:00)", value[10:]):
            instant = instant.astimezone(_READER_ZONE)
    return f"{_MONTHS[instant.month - 1]} {instant.day}, {instant.year}"


def _visible_date(value):
    def replace(match):
        try:
            return horizon({"resolution_date": match[0]})
        except ValueError:
            return match[0]

    return _ISO_DATE.sub(replace, value or "")


def _p(p):
    if type(p) not in (float, int) or not 0 <= p <= 1:
        raise ValueError("missing or invalid price")
    return p


def _row(label, pct=None, value=None):
    return {"label": label, "percent": pct, "display_value": value}


def _presentation(category, rows):
    """Use the installed draft contract, never probe a live endpoint."""
    from app.services.private_card_drafts import Card

    if not {"source", "layout"} <= Card.model_fields.keys():
        return {}
    game = category.startswith("Daily · ")
    binary = not game and [row["label"] for row in rows] == ["Yes", "No"]
    return {
        "source": "guess" if game else "discover",
        "layout": "binary" if binary else "rows",
    }


def validate(face):
    if face["sub_text"] != "":
        raise ValueError("subtitle must be empty")
    line(face["prompt_text"], frozen=True)
    line(face["category"], 60, frozen=True)
    if face["date_line"]:
        line(face["date_line"], 80, frozen=True)
    if face["footer_note"] is not None:
        note = line(face["footer_note"], 600, frozen=True)
        if not note.startswith("At the reveal: ") or is_placeholder_card_text(
            note.removeprefix("At the reveal: ")
        ):
            raise ValueError("missing reveal")
    rows = face["preview_rows"]
    if not 2 <= len(rows) <= 12:
        raise ValueError("missing answer rows")
    seen = set()
    for row in rows:
        label = line(row["label"], 120, frozen=True)
        key = "".join(
            x
            for x in normalize("NFKC", label).casefold()
            if x.isalnum() or x in "+-<>$%"
        )
        if not key or key in seen:
            raise ValueError("duplicate option")
        seen.add(key)
        pct, value = row["percent"], row["display_value"]
        if pct is None:
            line(value, 18, frozen=True)
        elif value is not None or type(pct) is not int or not 0 <= pct <= 100:
            raise ValueError("invalid preview row")
    if "layout" in face or "source" in face:
        actual = {k: face.get(k) for k in ("source", "layout")}
        if actual != _presentation(face["category"], rows):
            raise ValueError("incorrect reader presentation")
        if actual["layout"] == "binary" and (
            any(r["percent"] is None for r in rows)
            or sum(r["percent"] for r in rows) != 100
        ):
            raise ValueError("binary display needs two complementary percentages")
    # Apply the private input schema even to the two sides of a comparison,
    # which are never flattened into separate draft assignments.
    from app.services.private_card_drafts import Card

    try:
        parsed = Card.model_validate(face)
    except ValueError:
        raise ValueError("invalid private card face") from None
    # Optional fields added by a newer importer are not part of an older
    # frozen payload. Never materialize their defaults on replay.
    if parsed.model_dump(exclude_unset=True) != face:
        raise ValueError("import would alter card face")
    return face


def compile_face(display, *, combo, frozen=True):
    """Use source facts and the supported Game or Discover presentation."""
    prompt = line(display["prompt"], frozen=frozen)
    if combo:
        members = display.get("member_titles")
        if not isinstance(members, list) or not 2 <= len(members) <= 5:
            raise ValueError("need two through five complete options")
        labels = [option_label(m, frozen=frozen) for m in members]
    elif "member_titles" in display:
        raise ValueError("unexpected choices")
    if "%" in (display.get("headline") or ""):
        raise ValueError("quote in category")
    name = "Mixed" if combo and display.get("topic") == "Mixed" else topic(display)
    footer = None
    date = ""
    if combo or display.get("play"):
        name = "Daily · " + name
        reveal = display.get("reveal")
        if reveal is not None:
            footer = "At the reveal: " + line(
                reveal.removeprefix("At the reveal: "), 585, frozen=True
            )
        if combo:
            if footer:
                prices = display.get("probabilities", [])
                if len(prices) != len(labels):
                    raise ValueError("missing ordered prices")
                rows = [
                    _row(label, rendered_percent(_p(p)))
                    for label, p in zip(labels, prices, strict=True)
                ]
            else:
                rows = [
                    _row(label, value="Option " + letter)
                    for label, letter in zip(labels, "ABCDE")
                ]
        else:
            style = display["play"]
            if style not in ("Higher or lower", "Slide 0–100%") or not footer:
                raise ValueError("incomplete single game")
            rows = [
                _row("What the player does", value=style),
                _row("The answer", rendered_percent(_p(display.get("p_market")))),
            ]
    else:
        date = horizon(display)
        if "contenders" in display:
            contenders = display["contenders"]
            percents = _board_percents(display, contenders)
            rows = [
                _row(option_label(r["label"]), pct)
                for r, pct in zip(contenders, percents, strict=True)
            ]
        else:
            pct = _binary_percents(display)
            rows = [_row("Yes", pct[0]), _row("No", pct[1])]
    return validate(
        {
            "prompt_text": prompt,
            "category": name,
            "sub_text": "",
            "date_line": date,
            "preview_rows": rows,
            "footer_note": footer,
            **_presentation(name, rows),
        }
    )


def _board_percents(spec, contenders):
    """Use the full, exclusive source board before slicing a named preview."""
    from app.utils.outcome_display import normalize_display_probs

    prices = [_p(r["p_market"]) for r in contenders]
    raw = spec.get("source_quotes_json")
    if not raw:
        return rendered_card_percents(prices)
    board = json.loads(raw)
    rows = [
        {"name": name, "probability": _p(price) if price is not None else None}
        for name, price in board["rows"]
    ]
    rows.sort(
        key=lambda r: (r["probability"] is None, -(r["probability"] or 0), r["name"])
    )
    visible = [(r["label"], p) for r, p in zip(contenders, prices, strict=True)]
    n = min(5, sum((r["probability"] or 0) >= 0.015 for r in rows))
    expected = [(r["name"], r["probability"]) for r in rows[:n]]
    if not visible or visible != expected or prices[0] != spec["p_market"]:
        raise ValueError("missing or reordered priced contender")
    # Allocate even a two-name exclusive field before card rounding. A
    # preview of two leaders may still have priced outcomes below the fold.
    normalize_display_probs(
        rows, mutually_exclusive=board["exclusive"], question=spec["raw_title"]
    )
    preview = rows[: len(visible)]
    if [r["name"] for r in preview] != [label for label, _ in visible]:
        raise ValueError("incomplete normalized preview")
    # A hidden or unpriced third option still changes two-row rounding.
    percents = _printed_percents(rows, board["exclusive"], spec["raw_title"])[: len(visible)]
    if board["exclusive"] and sum(percents) > 100:
        raise ValueError("inconsistent exclusive display")
    return percents


def _printed_percents(rows, exclusive, question):
    """Use the feed's pure rounding step, including its full-board overflow cap."""
    from app.routes.feed import _apply_card_percents

    _apply_card_percents(rows, mutually_exclusive=exclusive, question=question)
    return [row["rendered_percent"] for row in rows]


def _binary_percents(spec):
    yes = _p(spec.get("p_market"))
    raw = spec.get("source_quotes_json")
    if not raw:
        return rendered_card_percents([yes, 1 - yes])
    from app.utils.outcome_display import normalize_display_probs

    board = json.loads(raw)
    priced = {label.casefold(): _p(p) for label, p in board["rows"] if p is not None}
    if not priced or not priced.keys() <= {"yes", "no"}:
        raise ValueError("missing binary sides")
    expected = priced["yes"] if "yes" in priced else 1 - priced["no"]
    if yes != expected:
        raise ValueError("changed affirmative quote")
    if len(priced) == 1:
        return rendered_card_percents([yes, 1 - yes])
    # Match the feed's headline-first rounding, then restore Yes / No order.
    rows = [{"name": label, "probability": p} for label, p in priced.items()]
    rows.sort(key=lambda r: (-r["probability"], r["name"]))
    normalize_display_probs(
        rows, mutually_exclusive=board["exclusive"], question=spec.get("raw_title")
    )
    percents = _printed_percents(rows, board["exclusive"], spec.get("raw_title"))
    if sum(percents) != 100:
        raise ValueError("inconsistent binary quotes")
    return percents if rows[0]["name"] == "yes" else percents[::-1]


def single_face(atom, contenders):
    spec = {**atom, "prompt": atom["raw_title"]}
    if atom["atom_kind"] == "field_market":
        spec["contenders"] = contenders
    return compile_face(spec, combo=False)


def combo_face(prompt, titles, atoms):
    names = {topic(a) for a in atoms}
    return compile_face(
        {
            "prompt": prompt,
            "member_titles": list(titles),
            "topic": next(iter(names)) if len(names) == 1 else "Mixed",
        },
        combo=True,
    )


def _check_outcome_policy(conn):
    # Historical imports retained a maximum price without its outcome label.
    # Preserve their state for replay, but require a fresh source compilation
    # before any of those snapshots can supply a new display.
    if conn.execute(
        """SELECT 1 FROM catalog_snapshots s
           WHERE s.total_outcomes>0 AND NOT EXISTS (
             SELECT 1 FROM run_metadata WHERE key='atomize_summary'
               AND json_extract(value_json,'$.snapshot_id')=s.snapshot_id
               AND json_extract(value_json,'$.source_db_sha256')=s.source_db_sha256
               AND json_extract(value_json,'$.outcome_policy')='source_quotes_v2'
           ) LIMIT 1"""
    ).fetchone():
        raise ValueError("source outcome sides need verification in a fresh warehouse")


def leg_index(conn, excluded):
    """Only named, priced, unexposed legs of the exact same source field."""
    from collections import defaultdict

    _check_outcome_policy(conn)
    by_market = defaultdict(list)
    for snapshot, source, market, title, price, story in conn.execute(
        """SELECT snapshot_id,source,market_id,raw_title,p_market,story_cluster_id
        FROM market_atoms WHERE atom_kind='field_outcome_leg' AND market_id IS NOT NULL
        AND (book_valid=1 OR (book_invalid_reason='parent_display_only' AND p_market>0.95))
        AND taste_valid=1 AND cv_fold BETWEEN 0 AND 4
        AND event_linked=0 AND is_sealed_eval=0 AND p_market BETWEEN 0 AND 1
        ORDER BY p_market DESC, raw_title, atom_id"""
    ):
        key = (snapshot, source, market)
        if story and story not in excluded and len(by_market[key]) < 5:
            by_market[key].append({"label": title, "p_market": price})
    return by_market


def from_market(atom, legs):
    if atom["atom_kind"] in {"field_market", "binary_market"} and atom.get("outcome_count"):
        raw = atom.get("source_quotes_json")
        if not raw or len(json.loads(raw)["rows"]) != atom["outcome_count"]:
            raise ValueError("missing source quotes")
    key = (atom["snapshot_id"], atom["source"], atom["market_id"])
    return single_face(atom, legs.get(key, []))


def _observed_face(display, items):
    """A checked feed receipt binds the original quote, topic and horizon.

    Preserve these values exactly instead of replacing a live observation with
    prices or dates from a historical snapshot.
    """
    face = display["face"]
    rows = face["preview_rows"]
    if (
        face["category"] not in set(_TOPICS.values()) | {"Mixed"}
        or not face["date_line"]
        or face["footer_note"] is not None
        or any(r["percent"] is None for r in rows)
    ):
        raise ValueError("incomplete observed Discover card")
    if len(items) > 1:
        labels = [option_label(t) for t in display["member_titles"]]
    elif items[0]["atom_kind"] == "field_market":
        # A single field has its own observed contenders, not additional
        # standalones. Their exact labels and order are in the receipt.
        labels = [option_label(r["label"]) for r in rows]
    else:
        labels = ["Yes", "No"]
        if sum(r["percent"] for r in rows) != 100:
            raise ValueError("invalid observed binary split")
    if [r["label"] for r in rows] != labels:
        raise ValueError("changed observed choices")


def check_frozen_faces(conn, cards, excluded, batch):
    """Validate every displayed side at freeze and again at offer."""
    if batch in (1, 3, 5):
        legs = leg_index(conn, excluded)
    else:
        _check_outcome_policy(conn)
        legs = {}
    for row in cards:
        display = row["display"]
        sides = [(None, display, row["atom_ids"])]
        if row["right_atom_ids"]:
            sides = [
                ("left", display["left"], row["atom_ids"]),
                ("right", display["right"], row["right_atom_ids"]),
            ]
        for side, shown, members in sides:
            if not isinstance(shown.get("face"), dict):
                raise ValueError("missing frozen card face")
            face = validate(shown["face"])
            if face["prompt_text"] != shown["prompt"]:
                raise ValueError("frozen question changed")
            items = [
                dict(
                    conn.execute(
                        """SELECT m.*,s.life_domain,s.macro_domain
                    FROM market_atoms m LEFT JOIN atom_semantics s USING(atom_id)
                    WHERE m.atom_id=?""",
                        (key,),
                    ).fetchone()
                )
                for key in members
            ]
            if batch == 5 and side == row["discover_side"]:
                _observed_face(shown, items)
                continue
            if batch == 5 and len(items) > 1:
                from .combo_engine import _display_title

                if shown["member_titles"] != [_display_title(a) for a in items]:
                    raise ValueError("challenger options changed")
            if len(items) == 1:
                # A component reuses the parent proposition (including the
                # field question). The design checks that wording separately.
                atom = items[0]
                if batch == 3:
                    atom["raw_title"] = shown["prompt"]
                expected = from_market(atom, legs)
            else:
                expected = combo_face(shown["prompt"], shown["member_titles"], items)
            if "source" not in face and "layout" not in face:
                # A legacy face was frozen with implicit Game/rows defaults.
                # Compare its original fields without changing the payload.
                expected.pop("source", None)
                expected.pop("layout", None)
            if face != expected:
                raise ValueError("frozen card face changed")


def visible_key(display):
    """Only rendered fields distinguish duel sides. Ignore transport metadata."""
    face = display["face"]

    def text(value):
        return _visible_text(value or "")

    return (
        text(face["category"]),
        text(_visible_date(face["date_line"])),
        text(face["prompt_text"]),
        text(face["footer_note"]),
        tuple(
            (text(r["label"]), r["percent"], text(r["display_value"]))
            for r in face["preview_rows"]
        ),
    )
