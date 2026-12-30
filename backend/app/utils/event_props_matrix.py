"""The DURING player-props matrix (#10236): one typed question, one number.

PILLARS: FORMATTING / TRUTH. During a supported game a reader compares
players' quoted chances for one count stat in a grid, opens one cell's question
and its sources, and Close/Back returns to the same stat, row and threshold.
This module builds the additive ``during_player_props`` key on
``GET /api/events/{id}/game-markets``. Every existing key on that response —
``player_props``, ``props_script``, settlement, the stream envelope — is
untouched by it.

Contract: ``10236-DURING-INPUT-CONTRACT-v1.md`` (Live) as amended once by
``10236-DURING-INPUT-CONTRACT-v1.1-AUTHORITY.md`` (Authority's typed decisions),
plus Live's accepted addendum (raw under pins, exact-union baselines and
clocks, ``actual_only`` grades carried verbatim). Section marks below (§4.4,
A2 …) point into those files.

Pure: no I/O, no provider query, no ORM. The route hands in its own rows and
its own decision functions, so every decision the old card makes is asked
through the SAME function here — window, grade, monotonicity, redundant parent,
pregame-pin gate — never re-spelled (CERT-2486 is what a second spelling
costs). What this module owns is only what the old card never decided: the
typed question key, the own-side quote, the union fold, the pin comparison and
the closed refusal coverage.

🔴 WHY THE MATRIX DOES NOT READ ``player_props``. Step 9's 0.05–0.95 band
deletes every ungraded extreme price, and 9b mutates its representative in
place and drops each contributor's own value. A grid built from that list
would lose real quotes (a finite 0.0 is a quote) and could not show which
source said what. The route therefore snapshots the candidate rows BEFORE
step 9 and hands the copy here. Nothing built here flows back into the old
lists.

🔴 WHY THE 9b KEY IS NOT THE EQUIVALENCE (v1.1 A0). 9b keys on the RAW
threshold, and the two venues write one question two ways — Kalshi
``Aaron Judge: 2+`` (2.0) and Polymarket ``Aaron Judge: Hits O/U 1.5`` /
``Over`` (1.5) are both "hits ≥ 2". The matrix folds on the typed
``question_key``, so its contributor set is equal to, or a strict superset of,
any 9b row's. The VALUE rule is 9b's own (:func:`blend_mean`, which 9b now
calls too).
"""

from __future__ import annotations

import math
import re
import unicodedata
from copy import deepcopy
from datetime import datetime, timezone
from typing import Any, Callable, Iterable, Mapping, Optional

from app.utils.latest_observation import blended_observed_at
from app.utils.odds_filtering import LIVE_BOOKMAKER_RECENCY
from app.utils.source_mark import no_source_mark, quote_source_mark, settled_source_mark

CONTRACT = "10236.v1"
COVERAGE_SCOPE = "linked_markets_loaded_for_event"
PERIOD_KEY = "full_game"
PERIOD_LABEL = "Game"

# The closed refusal set, in the order a row is tested (v1.1 "Final coverage
# spelling"): a row is counted once, under the FIRST reason it hits.
REFUSAL_REASONS = (
    "ambiguous_subject",
    "team_subject",
    "untyped_stat",
    "untyped_predicate",
    "window_closed",
    "monotonic_conflict",
    "redundant_parent",
)

# The closed comparison reasons (v1 §4.4). `contributor_set_mismatch` is part
# of the published set but this producer never emits it: the baseline is only
# ever taken over the exact contributor set the current value is taken over,
# so a member without a pin makes the cell unavailable with THAT member's
# reason instead (Live addendum, term 2).
COMPARISON_REASONS = (
    "baseline_basis_opening_line",
    "no_pregame_pin",
    "baseline_clock_unknown",
    "current_clock_unknown",
    "baseline_not_earlier",
    "contributor_set_mismatch",
    "not_quoted",
)

# A3 — THE CLOSED STAT TABLE. A row types only when its normalised stat text is
# EXACTLY one of a stat's spellings, so a period-qualified stat ("1st 5 innings
# strikeouts") can never match and `period_key` is always `full_game` in v1.
#
# Each spelling is proved against a real market name retained in the repo's
# fixtures (`tests/test_event_props_matrix_10236.py::TestEveryAdmittedSpelling`
# names the file it came from). v1.1 listed four more spellings — `goals`,
# `home run`, `rbi`, `runs scored` — and none has a real market name in the
# repo (`goals`' only hit is the placeholder "Player: 3+ Goals"), so per v1.1
# they are DELETED rather than shipped on a guess. A stat added later is one
# row here plus one fixture there.
#
#   stat_key, label, unit singular, unit plural, accepted spellings
STAT_TABLE: tuple[tuple[str, str, str, str, tuple[str, ...]], ...] = (
    ("hits", "Hits", "hit", "hits", ("hits",)),
    ("home_runs", "Home Runs", "home run", "home runs", ("home runs",)),
    ("total_bases", "Total Bases", "base", "bases", ("total bases",)),
    ("rbis", "RBIs", "RBI", "RBIs", ("rbis",)),
    ("runs", "Runs", "run", "runs", ("runs",)),
    ("strikeouts", "Strikeouts", "strikeout", "strikeouts", ("strikeouts",)),
    ("walks", "Walks", "walk", "walks", ("walks",)),
    ("stolen_bases", "Stolen Bases", "stolen base", "stolen bases", ("stolen bases",)),
    ("receptions", "Receptions", "reception", "receptions", ("receptions",)),
    ("passing_completions", "Completions", "completion", "completions", ("passing completions",)),
    ("passing_attempts", "Pass Attempts", "attempt", "attempts", ("passing attempts",)),
    ("points", "Points", "point", "points", ("points",)),
    ("rebounds", "Rebounds", "rebound", "rebounds", ("rebounds",)),
    ("assists", "Assists", "assist", "assists", ("assists",)),
    ("shots_on_goal", "Shots on Goal", "shot", "shots", ("shots on goal",)),
    ("saves", "Saves", "save", "saves", ("saves",)),
)

_STAT_BY_SPELLING = {
    spelling: row[0] for row in STAT_TABLE for spelling in row[4]
}

# A4 — the three typed shapes. Numbers are captured with their decimals so a
# non-integer count is REFUSED as `untyped_predicate` rather than silently
# failing to match (and being miscounted as some other reason).
_COUNT_PLUS_RE = re.compile(r"^\s*(\d+(?:\.\d+)?)\+\s*$")
_COUNT_PLUS_STAT_RE = re.compile(r"^\s*(\d+(?:\.\d+)?)\+\s+(?P<stat>.+?)\s*$")
_OU_LINE_RE = re.compile(r"\bO/U\s*(\d+(?:\.\d+)?)\s*$", re.IGNORECASE)
_INTEGER_RE = re.compile(r"^\d+$")
_HALF_LINE_RE = re.compile(r"^(\d+)\.5$")

_SOURCE_RANK = {"kalshi": 0, "polymarket": 1}

_GRADE_KEYS = ("actual", "hit", "is_winner", "resolution_source")


def blend_mean(values: Iterable[float]) -> float:
    """THE value rule for one number drawn from several sources' prices.

    The unweighted mean, rounded to 4 — lifted verbatim out of step 9b so the
    old card and the matrix cannot drift apart (v1.1 A1). 9b calls this for
    its fold; the matrix calls it for its own (wider) union fold and for the
    union of pregame pins. Changing it changes a published blend, which is a
    reviewed class with its own ship.
    """
    vals = list(values)
    return round(sum(vals) / len(vals), 4)


def normalize_subject(text: Optional[str]) -> str:
    """A2 — the event-local subject key: NFKD with accents stripped, `.`
    removed, whitespace collapsed, lowercase. Nothing else — no initial
    expansion, no surname matching, no roster lookup."""
    decomposed = unicodedata.normalize("NFKD", text or "")
    stripped = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return " ".join(stripped.replace(".", "").split()).lower()


def _normalize_stat(text: Optional[str]) -> str:
    return " ".join((text or "").split()).lower()


def _team_forms(*team_names: Optional[str]) -> set[str]:
    """A2 — every spelling under which a subject is the TEAM, not a player:
    the full name, the name minus its last word (the locality), and the last
    word (the nickname). `Detroit: 250+` and `New Orleans: 250+` (#6769)."""
    forms: set[str] = set()
    for name in team_names:
        norm = normalize_subject(name)
        if not norm:
            continue
        words = norm.split()
        forms.add(norm)
        forms.add(words[-1])
        if len(words) > 1:
            forms.add(" ".join(words[:-1]))
    return forms


def _parse_stamp(value: Any) -> Optional[datetime]:
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, str):
        try:
            dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    else:
        return None
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt


def _prop_outcome_id(row: dict) -> int | None:
    ids = row.get("contributor_outcome_ids") or []
    return ids[0] if len(ids) == 1 else None


def live_player_book_is_untradeable(bid: Any, ask: Any) -> bool:
    """True when an observed live player-prop book is missing a side or too wide (#16549).

    Distinguishes an **observed empty/wide book** from a **missed read**:
    - Both ``bid`` and ``ask`` ``None`` → ``False`` (no book evidence stored; do
      not exclude a source merely because its quote lacked book columns).
    - Exactly one side ``None`` → ``True`` (one-sided book observed).
    - Both numeric → ``True`` if either is non-finite/out-of-range, non-positive
      (no bid / no ask), crossed (``bid > ask``), or ``ask - bid >=
      FEED_PHANTOM_MIN_SPREAD``.
    """
    if bid is None and ask is None:
        return False
    if bid is None or ask is None:
        return True
    from app.utils.feed_market_quality import FEED_PHANTOM_MIN_SPREAD

    bid_f = _finite_probability(bid)
    ask_f = _finite_probability(ask)
    if bid_f is None or ask_f is None:
        return True
    if bid_f <= 0.0 or ask_f <= 0.0 or bid_f > ask_f:
        return True
    return round(ask_f - bid_f, 10) >= FEED_PHANTOM_MIN_SPREAD


_LIVE_NBA_VERIFIED_PROP_CACHE_MAX = 4096
_LIVE_NBA_VERIFIED_PROP_CACHE: dict[tuple, dict] = {}


def clear_live_nba_verified_prop_cache() -> None:
    """Clear the process-local live NBA verified prop cache (tests)."""
    _LIVE_NBA_VERIFIED_PROP_CACHE.clear()


def _live_nba_verified_cache_put(key: tuple, entry: dict) -> None:
    if key not in _LIVE_NBA_VERIFIED_PROP_CACHE:
        while len(_LIVE_NBA_VERIFIED_PROP_CACHE) >= _LIVE_NBA_VERIFIED_PROP_CACHE_MAX:
            _LIVE_NBA_VERIFIED_PROP_CACHE.pop(next(iter(_LIVE_NBA_VERIFIED_PROP_CACHE)))
    _LIVE_NBA_VERIFIED_PROP_CACHE[key] = entry


def resolve_live_nba_prop_books(
    player_props: list[dict],
    *,
    event_id: int,
    commence_time: Any,
    market_map: Mapping[int, Any],
    source_legs: Mapping[int, Any],
    group_key_fn: Callable[[dict, Mapping[int, Any]], Any],
) -> None:
    """Classify live NBA player-prop books and preserve last verified readings (#16549).

    For each open, ungraded row:
    - Records a verified reading (non-untradeable, non-None probability, both bid
      and ask present) into ``_LIVE_NBA_VERIFIED_PROP_CACHE``.
    - When a group currently has at least one non-untradeable row, evicts any
      untradeable sibling's cached reading so a superseded pre-drop quote from a
      dropped venue cannot later contaminate the active venue when it also drops
      its book.
    - When a row's current book is untradeable, restores its last verified
      reading and original ``observed_at`` only if the current observation time
      has not moved backward; otherwise marks it unverified so callers omit it
      (list/script) or show ``unavailable`` (grid).
    """
    commence_iso = commence_time.isoformat() if hasattr(commence_time, "isoformat") else None
    meta: list[tuple[dict, tuple | None, bool]] = []
    groups: dict[Any, list[tuple[dict, tuple | None, bool]]] = {}

    for row in player_props:
        market = market_map.get(row.get("_market_id"))
        if (
            market is None
            or market.status != "open"
            or row.get("hit") is not None
            or row.get("is_winner") is not None
        ):
            continue
        oids = row.get("contributor_outcome_ids") or ()
        leg = source_legs.get(oids[0]) if len(oids) == 1 else None
        bid = getattr(leg, "current_yes_bid", None) if leg is not None else None
        ask = getattr(leg, "current_yes_ask", None) if leg is not None else None
        untradeable = bool(row.get("_empty_live_player_book")) or (
            leg is not None and live_player_book_is_untradeable(bid, ask)
        )
        key = (
            (
                event_id,
                leg.id,
                market.id,
                market.name,
                row.get("outcome_name"),
                commence_iso,
            )
            if leg is not None
            else None
        )
        book_verified = (
            (not untradeable)
            and row.get("over_probability") is not None
            and leg is not None
            and bid is not None
            and ask is not None
        )
        if book_verified and key is not None:
            _live_nba_verified_cache_put(
                key,
                {
                    "over_probability": row.get("over_probability"),
                    "observed_at": row.get("observed_at"),
                    "movement": row.get("movement"),
                    "source_mark": deepcopy(row.get("source_mark")),
                },
            )
        item = (row, key, untradeable)
        meta.append(item)
        gkey = group_key_fn(row, market_map)
        if gkey is not None:
            groups.setdefault(gkey, []).append(item)

    for items in groups.values():
        if any(not untradeable for _, _, untradeable in items):
            for _, key, untradeable in items:
                if untradeable and key is not None:
                    _LIVE_NBA_VERIFIED_PROP_CACHE.pop(key, None)

    for row, key, untradeable in meta:
        row["_untradeable_live_player_book"] = untradeable
        if not untradeable:
            row["_verified_live_player_fallback"] = False
            continue
        cached = _LIVE_NBA_VERIFIED_PROP_CACHE.get(key) if key is not None else None
        cur_obs = _parse_stamp(row.get("observed_at"))
        cached_obs = _parse_stamp(cached.get("observed_at")) if cached is not None else None
        if cached is not None and (
            cur_obs is None or cached_obs is None or cur_obs >= cached_obs
        ):
            row["over_probability"] = cached["over_probability"]
            row["observed_at"] = cached["observed_at"]
            row["movement"] = cached["movement"]
            row["source_mark"] = deepcopy(cached["source_mark"])
            row["_empty_live_player_book"] = False
            row["_verified_live_player_fallback"] = True
        else:
            row["_verified_live_player_fallback"] = False


def recent_live_prop_readings(
    first: dict,
    second: dict,
    *,
    movements: Mapping[int, bool] | None = None,
) -> tuple[dict, ...]:
    """Use a tradeable live book first, then verified fallback, then proved movement/recency."""
    first_live = not bool(first.get("_untradeable_live_player_book"))
    second_live = not bool(second.get("_untradeable_live_player_book"))
    if first_live and not second_live:
        return (first,)
    if second_live and not first_live:
        return (second,)
    if not first_live and not second_live:
        first_fb = bool(first.get("_verified_live_player_fallback"))
        second_fb = bool(second.get("_verified_live_player_fallback"))
        if first_fb and not second_fb:
            return (first,)
        if second_fb and not first_fb:
            return (second,)
        if not first_fb and not second_fb:
            return ()

    if movements:
        first_move = movements.get(_prop_outcome_id(first))
        second_move = movements.get(_prop_outcome_id(second))
        if first_move is False and second_move is True:
            return (second,)
        if first_move is True and second_move is False:
            return (first,)

    first_at = _parse_stamp(first.get("observed_at"))
    second_at = _parse_stamp(second.get("observed_at"))
    if (
        first_at is not None
        and second_at is not None
        and abs(first_at - second_at) > LIVE_BOOKMAKER_RECENCY
    ):
        return (first if first_at > second_at else second,)
    return first, second


def _finite_probability(value: Any) -> Optional[float]:
    if isinstance(value, bool) or value is None:
        return None
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(f) or f < 0.0 or f > 1.0:
        return None
    return f


def type_prop_row(
    market_name: Optional[str],
    outcome_name: Optional[str],
    player_and_stat: Callable[[Optional[str], Optional[str]], tuple[str, str]],
    team_forms: set[str],
    *,
    additional_stats: Optional[dict[str, str]] = None,
) -> dict:
    """Type one prop leg into a question, or say why it cannot be typed.

    Returns ``{"refused": reason}`` or the typed parts. Tested in the order
    the coverage counts in: subject → stat → predicate.

    The SUBJECT is `_prop_player_and_stat`'s, passed in as ``player_and_stat``
    — the same function 9b and 9c group by. A2 admits only its three named
    branches; its fallback branch returns the outcome's own lowercased text,
    and that signature is how a fallback identity is told apart and refused
    `ambiguous_subject` instead of being grouped. The original-case label is
    read from the same span the branch read.
    """
    oname = (outcome_name or "").strip()
    mname = (market_name or "").strip()
    who, stat_text = player_and_stat(market_name, outcome_name)
    olower = oname.lower()

    colon = oname.find(":")
    if colon > 0:
        # Kalshi: "Aaron Judge: 2+" — the outcome names the player, the market
        # names the stat.
        branch = "kalshi_colon"
        subject_raw = oname[:colon].strip()
        remainder = oname[colon + 1:]
    elif olower in ("over", "under") and who != olower:
        # Polymarket O/U: "Trea Turner: Hits O/U 2.5" / "Over".
        branch = "polymarket_ou"
        subject_raw = mname.split(":", 1)[0].strip()
        remainder = ""
    elif olower in ("yes", "no") and who != olower:
        # Polymarket Yes/No (#9608): "Pierce Charles: 1+ saves" / "Yes".
        branch = "polymarket_yes_no"
        subject_raw = mname.rsplit(":", 1)[0].strip()
        remainder = stat_text
    else:
        return {"refused": "ambiguous_subject"}

    subject_key = normalize_subject(who)
    if not subject_key or normalize_subject(subject_raw) != subject_key:
        return {"refused": "ambiguous_subject"}
    if subject_key in team_forms:
        return {"refused": "team_subject"}

    # ── stat ──
    count_text: Optional[str] = None
    if branch == "polymarket_yes_no":
        m = _COUNT_PLUS_STAT_RE.match(remainder or "")
        if m is None:
            return {"refused": "untyped_stat"}
        count_text = m.group(1)
        stat_norm = _normalize_stat(m.group("stat"))
    else:
        stat_norm = _normalize_stat(stat_text)
    stat_key = _STAT_BY_SPELLING.get(stat_norm) or (additional_stats or {}).get(stat_norm)
    if stat_key is None:
        return {"refused": "untyped_stat"}

    # ── predicate ──
    if branch == "kalshi_colon":
        m = _COUNT_PLUS_RE.match(remainder)
        if m is None or not _INTEGER_RE.match(m.group(1)) or int(m.group(1)) < 1:
            return {"refused": "untyped_predicate"}
        kind, count, side = "count_at_least", int(m.group(1)), "over"
    elif branch == "polymarket_ou":
        m = _OU_LINE_RE.search(mname)
        half = _HALF_LINE_RE.match(m.group(1)) if m else None
        if half is None:
            # An integer or non-.5 line can push — not a count question.
            return {"refused": "untyped_predicate"}
        k = int(half.group(1))
        if olower == "over":
            kind, count, side = "count_at_least", k + 1, "over"
        else:
            kind, count, side = "count_at_most", k, "under"
    else:
        if not _INTEGER_RE.match(count_text or "") or int(count_text) < 1:
            return {"refused": "untyped_predicate"}
        n = int(count_text)
        if olower == "yes":
            kind, count, side = "count_at_least", n, "over"
        else:
            kind, count, side = "count_at_most", n - 1, "under"

    return {
        "subject_key": subject_key,
        "subject_label": subject_raw,
        "stat_key": stat_key,
        "kind": kind,
        "count": count,
        "side": side,
        "question_key": question_key(subject_key, stat_key, kind, count),
    }


def question_key(subject_key: str, stat_key: str, kind: str, count: int) -> str:
    """A4 — deterministic from the typed parts; never a price, clock or index."""
    if kind == "count_at_least":
        return f"s:{subject_key}|{stat_key}|{PERIOD_KEY}|ge:{count}|over"
    return f"s:{subject_key}|{stat_key}|{PERIOD_KEY}|le:{count}|under"


def _predicate_label(kind: str, count: int) -> str:
    return f"{count}+" if kind == "count_at_least" else f"{count} or fewer"


def pin_evidence(
    pregame_mark: Any,
    outcome_id: Any,
    commence_time: Any,
    is_pregame: Callable[[Any, Any], bool],
) -> dict:
    """One leg's pregame baseline as the RAW pin, or the reason there is none.

    Reads ``market_metadata["pregame_mark"]["outcomes"][str(outcome_id)]``
    through the route's own ``_pregame_mark_is_pregame`` (passed as
    ``is_pregame``) and uses the value AS STORED — the price of this
    outcome's own predicate. `_resolve_pregame_mark` is deliberately NOT
    used: it flips an under leg to ``1 − raw`` (the over axis) and falls back
    to the opening line without saying so, and either would put a different
    question's number, or a non-pregame number, under this row (Live
    addendum, term 1). That function keeps its signature and behaviour.
    """
    if not isinstance(pregame_mark, dict):
        return {"reason": "no_pregame_pin"}
    raw = (pregame_mark.get("outcomes") or {}).get(str(outcome_id))
    if raw is None:
        return {"reason": "no_pregame_pin"}
    if not is_pregame(pregame_mark, commence_time):
        # The old card would print the opening line here; that is not a pin.
        return {"reason": "baseline_basis_opening_line"}
    value = _finite_probability(raw)
    if value is None:
        return {"reason": "no_pregame_pin"}
    observed = pregame_mark.get("observed_at")
    if not isinstance(observed, str) or _parse_stamp(observed) is None:
        return {"reason": "baseline_clock_unknown"}
    return {"probability": value, "observed_at": observed}


def live_prop_movements(
    rows: Iterable[dict],
    *,
    pregame_mark_by_market_id: Mapping[int, dict],
    price_changed_at_by_outcome: Mapping[int, datetime | None],
    commence_time: datetime | None,
    is_pregame: Callable[[Any, Any], bool],
) -> dict[int, bool]:
    """Mark an outcome as moved or held, as far as its pin and clocks prove it.

    A price that changed in the game is moving, whatever it was before: a rung the
    venue listed after the tip has no pin at all, and it used to be averaged with
    the other venue's number from before the game (#14120). "Held" still needs both
    the pin and a change clock from before the tip.
    """
    tip = _parse_stamp(commence_time)
    if tip is None:
        return {}

    movements: dict[int, bool] = {}
    for row in rows:
        outcome_id = _prop_outcome_id(row)
        if outcome_id is None:
            continue
        observed = _parse_stamp(row.get("observed_at"))
        changed = _parse_stamp(price_changed_at_by_outcome.get(outcome_id))
        current = _finite_probability(row.get("over_probability"))
        if observed is None or changed is None or changed > observed or current is None:
            continue
        if changed >= tip:
            movements[outcome_id] = True
            continue
        pin = pin_evidence(
            pregame_mark_by_market_id.get(row.get("_market_id")),
            outcome_id,
            tip,
            is_pregame,
        )
        pinned_at = _parse_stamp(pin.get("observed_at"))
        baseline = pin.get("probability")
        if pinned_at is None or pinned_at > observed or baseline is None:
            continue
        if row.get("_inverted"):
            baseline = 1.0 - baseline
        # A pre-tip change clock and a different price give conflicting evidence.
        if round(abs(current - round(baseline, 4)), 4) == 0.0:
            movements[outcome_id] = False
    return movements


def _comparison(question: dict, pins: list[dict]) -> dict:
    """v1 §4.4 with the addendum: comparable only when EVERY contributor has a
    pregame pin whose own clock is known and earlier than that contributor's
    own current clock; the baseline is the same unweighted mean over the
    exact same set. The first failing member's reason names the cell."""
    unavailable = {"state": "unavailable", "baseline": None, "delta_points": None}
    current = question["current"]
    if current["state"] != "quoted":
        return {**unavailable, "reason": "not_quoted"}
    for contributor, pin in zip(question["contributors"], pins):
        if "reason" in pin:
            return {**unavailable, "reason": pin["reason"]}
        current_seen = _parse_stamp(contributor["observed_at"])
        if current_seen is None:
            return {**unavailable, "reason": "current_clock_unknown"}
        if not _parse_stamp(pin["observed_at"]) < current_seen:
            return {**unavailable, "reason": "baseline_not_earlier"}
    baseline = blend_mean(p["probability"] for p in pins)
    return {
        "state": "comparable",
        "reason": None,
        "baseline": {
            "probability": baseline,
            "observed_at": blended_observed_at(p["observed_at"] for p in pins),
            "basis": "pregame_pin",
        },
        "delta_points": round((current["probability"] - baseline) * 100, 1),
    }


def build_during_player_props(
    rows: list[dict],
    *,
    player_and_stat: Callable[[Optional[str], Optional[str]], tuple[str, str]],
    window_is_closed: Callable[[dict], bool],
    grade_is_in_hand: Callable[[dict], bool],
    enforce_monotonicity: Callable[[list[dict]], list[dict]],
    redundant_parent_ids: Callable[[list[dict]], set],
    pregame_mark_by_market_id: dict,
    is_pregame: Callable[[Any, Any], bool],
    commence_time: Any,
    home_team: Optional[str],
    away_team: Optional[str],
    sport_key: Optional[str] = None,
    live_movements: Mapping[int, bool] | None = None,
) -> Optional[dict]:
    """The ``during_player_props`` object, or ``None`` when no row types.

    ``rows`` is the route's deep copy of the prop candidates taken BEFORE
    step 9 — one row per outcome leg, construction refusals already applied,
    no interest band. The caller gates on the served status being live; this
    function does not look at the clock.

    Refusals are counted in LEGS (source rows), under the first reason each
    hits; a question refused by the monotonic or redundant-parent decision
    counts every leg it folded.
    """
    refused = {reason: 0 for reason in REFUSAL_REASONS}
    team_forms = _team_forms(home_team, away_team)

    # ── 1. type each leg; the shared window/grade decisions (§4.2) ──
    legs_by_question: dict[str, list[dict]] = {}
    typed_by_question: dict[str, dict] = {}
    for row in rows:
        typed = type_prop_row(
            row.get("market_name"), row.get("outcome_name"), player_and_stat, team_forms
        )
        if "refused" in typed:
            refused[typed["refused"]] += 1
            continue
        graded = grade_is_in_hand(row)
        # `_window_open`'s rule, asked through the same two functions: a graded
        # row is a result and stays; an ungraded row whose window is provably
        # over leaves.
        if not graded and window_is_closed(row):
            refused["window_closed"] += 1
            continue
        over = row.get("over_probability")
        if over is None:
            own = None
        else:
            # A5 / addendum term 3: the chance of THIS leg's own predicate.
            # Rows are stored over-oriented and an inverted (Under/No) leg
            # carries the complement, so its own price is 1 − over.
            own = round(1.0 - float(over), 4) if row.get("_inverted") else over
        legs_by_question.setdefault(typed["question_key"], []).append({
            "row": row,
            "typed": typed,
            "graded": graded,
            "own": _finite_probability(own),
            "source": row.get("source"),
            "market_id": row.get("_market_id"),
            "outcome_id": _prop_outcome_id(row),
        })
        typed_by_question.setdefault(typed["question_key"], typed)

    # ── 2. fold on the typed question key (A1) ──
    questions: dict[str, dict] = {}
    for qkey, legs in legs_by_question.items():
        if any(leg["own"] is not None for leg in legs):
            legs = [
                leg for leg in legs
                if leg["graded"] or not leg["row"].get("_empty_live_player_book")
            ]
        legs.sort(key=lambda l: (
            _SOURCE_RANK.get(l["source"], len(_SOURCE_RANK)),
            l["outcome_id"] if isinstance(l["outcome_id"], int) else float("inf"),
        ))
        typed = typed_by_question[qkey]
        subject_label = legs[0]["typed"]["subject_label"]
        contributors = [
            {
                "source": l["source"],
                "market_id": l["market_id"],
                "outcome_id": l["outcome_id"],
                "outcome_name": l["row"].get("outcome_name"),
                "side": typed["side"],
                "period_key": PERIOD_KEY,
                "probability": None if l["graded"] else l["own"],
                "observed_at": l["row"].get("observed_at"),
            }
            for l in legs
        ]
        market_ids = sorted({l["market_id"] for l in legs if l["market_id"] is not None})
        graded_legs = [l for l in legs if l["graded"]]
        if graded_legs:
            # A graded row never gets a live chance (§4.2); its existing
            # `_grade_settled_prop` fields ride verbatim (addendum term 4).
            source_row = graded_legs[0]["row"]
            current = {"state": "actual_only", "probability": None, "basis": None, "observed_at": None}
            result = {k: source_row[k] for k in _GRADE_KEYS if k in source_row}
        elif any(l["own"] is None for l in legs):
            current = {"state": "unavailable", "probability": None, "basis": None, "observed_at": None}
            if any(leg["row"].get("_empty_live_player_book") for leg in legs):
                current["reason"] = "no_recent_probability"
            result = None
        else:
            unavailable_live = False
            if (
                sport_key == "basketball_nba"
                and len(contributors) == 2
                and {leg["source"] for leg in contributors} == {"kalshi", "polymarket"}
            ):
                first, second = (leg["row"] for leg in legs)
                recent = recent_live_prop_readings(
                    first, second, movements=live_movements
                )
                if not recent:
                    unavailable_live = True
                elif len(recent) == 1:
                    index = 0 if recent[0] is first else 1
                    legs = [legs[index]]
                    contributors = [contributors[index]]
            elif sport_key == "basketball_nba" and all(
                leg["row"].get("_untradeable_live_player_book")
                and not leg["row"].get("_verified_live_player_fallback")
                for leg in legs
            ):
                unavailable_live = True

            if unavailable_live:
                current = {
                    "state": "unavailable",
                    "probability": None,
                    "basis": None,
                    "observed_at": None,
                    "reason": "no_recent_probability",
                }
                for contributor in contributors:
                    contributor["probability"] = None
                    contributor["observed_at"] = None
            else:
                current = {
                    "state": "quoted",
                    "probability": blend_mean(l["own"] for l in legs),
                    "basis": "single_source" if len(legs) == 1 else "blend_mean",
                    # The blend's clock is its oldest contributor's, and one
                    # unknown clock makes it unknown (#4970). `last_updated` is
                    # never read.
                    "observed_at": blended_observed_at(c["observed_at"] for c in contributors),
                }
            result = None
        if current["state"] == "quoted":
            source_mark = quote_source_mark({
                "key": contributor["source"],
                "probability": contributor["probability"],
                "observed_at": contributor["observed_at"],
            } for contributor in contributors)
        elif result is not None and (result.get("hit") is not None
                                     or result.get("is_winner") is not None):
            won = result.get("hit") if result.get("hit") is not None else result["is_winner"]
            source_mark = settled_source_mark(result.get("resolution_source"), "Won" if won else "Lost")
        else:
            source_mark = no_source_mark(current["state"])
        questions[qkey] = {
            "question_key": qkey,
            "subject": {
                "key": typed["subject_key"],
                # A2: original case from the first contributor (Kalshi, then
                # Polymarket, then ascending outcome id).
                "label": subject_label,
                "kind": "player",
            },
            "stat_key": typed["stat_key"],
            "period_key": PERIOD_KEY,
            "predicate": {
                "kind": typed["kind"],
                "count": typed["count"],
                "side": typed["side"],
                "label": _predicate_label(typed["kind"], typed["count"]),
            },
            "complement_question_key": (
                question_key(typed["subject_key"], typed["stat_key"], "count_at_least", typed["count"] + 1)
                if typed["side"] == "under" else None
            ),
            "current": current,
            "source_mark": source_mark,
            "contributors": contributors,
            "result": result,
            "_market_id": legs[0]["market_id"],
            "_market_ids": market_ids,
            "contributor_outcome_ids": sorted({
                oid for l in legs for oid in (l["row"].get("contributor_outcome_ids") or [])
            }),
            "_legs": legs,
        }

    # ── 3. the shared monotonic decision (9c's function, A5) ──
    #
    # On OVER-ORIENTED copies, grouped by (subject, stat, period, side) and
    # sorted by count, exactly as 9c groups. Only quoted questions priced above
    # zero take part: the function's own `> 0` filter is the old card's "a 0%
    # rung is a dead quote" editorial rule — the same class as the interest
    # band §4.1 refuses — and would delete a finite 0.0, which is a real quote.
    # The function CAPS a violating rung to its neighbour's price rather than
    # dropping it; a capped number is no contributor's quote, so a question it
    # caps or drops is refused `monotonic_conflict` instead of re-labelled.
    groups: dict[tuple, list[dict]] = {}
    for q in questions.values():
        cur = q["current"]
        if cur["state"] != "quoted":
            continue
        oriented = cur["probability"] if q["predicate"]["side"] == "over" else round(1.0 - cur["probability"], 4)
        if oriented <= 0:
            continue
        groups.setdefault(
            (q["subject"]["key"], q["stat_key"], q["period_key"], q["predicate"]["side"]), []
        ).append({
            "_question_key": q["question_key"],
            "over_probability": oriented,
            "threshold": q["predicate"]["count"],
            "_market_id": q["_market_id"],
            "observed_at": cur["observed_at"],
        })
    for group in groups.values():
        group.sort(key=lambda x: x["threshold"])
        kept = {
            item["_question_key"]: item["over_probability"]
            for item in enforce_monotonicity([dict(item) for item in group])
        }
        for item in group:
            qkey = item["_question_key"]
            if kept.get(qkey) != item["over_probability"]:
                refused["monotonic_conflict"] += len(questions[qkey]["_legs"])
                del questions[qkey]

    # ── 4. the shared redundant-parent decision (#4189) on this population ──
    redundant = redundant_parent_ids(list(questions.values()))
    if redundant:
        for qkey in list(questions):
            ids = set(questions[qkey]["_market_ids"])
            if ids and ids <= redundant:
                refused["redundant_parent"] += len(questions[qkey]["_legs"])
                del questions[qkey]

    if not questions:
        return None

    # ── 5. comparison (§4.4) and the served shape ──
    out_rows = []
    for q in questions.values():
        pins = [
            pin_evidence(
                pregame_mark_by_market_id.get(l["market_id"]),
                l["outcome_id"],
                commence_time,
                is_pregame,
            )
            for l in q.pop("_legs")
        ]
        q["comparison"] = _comparison(q, pins)
        out_rows.append(q)
    out_rows.sort(key=lambda q: (
        q["stat_key"], q["period_key"], q["subject"]["label"],
        q["predicate"]["count"], q["predicate"]["side"],
    ))

    present = {q["stat_key"] for q in out_rows}
    stats = [
        {
            "stat_key": stat_key,
            "label": label,
            "unit": plural,
            "unit_singular": singular,
            "period_key": PERIOD_KEY,
            "period_label": PERIOD_LABEL,
            "predicate": "count_at_least",
        }
        for stat_key, label, singular, plural, _spellings in STAT_TABLE
        if stat_key in present
    ]
    states = [q["current"]["state"] for q in out_rows]
    return {
        "contract": CONTRACT,
        "stats": stats,
        "rows": out_rows,
        "coverage": {
            "scope": COVERAGE_SCOPE,
            "subjects": len({q["subject"]["key"] for q in out_rows}),
            "questions": len(out_rows),
            "quoted": states.count("quoted"),
            "actual_only": states.count("actual_only"),
            "unavailable": states.count("unavailable"),
            "refused": refused,
        },
    }
