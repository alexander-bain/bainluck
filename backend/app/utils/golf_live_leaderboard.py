"""Shared live golf leaderboard, cut line, movement, and headshot payload builder (#16769).

Plain domain module (Ruling 903 B): computes the unified live tournament and
leaderboard contract once on the server so Web and iPhone stay in lockstep:

- Live state classification: ``pre_tournament`` | ``in_play`` | ``delayed`` | ``settled``
  (settled always wins — no live/delayed overwrite after settlement).
- Scoring & cut-line formatting preserving ``0`` as ``"E"`` and unavailable values
  as explicit ``None`` (never ``0%``).
- Multi-finish probabilities (``win``, ``top_5``, ``top_10``, ``top_20``, ``make_cut``)
  with shared ``golf_source_mark.py`` provenance marks.
- 1-hour probability movement deltas and top movers derived from
  ``golf_blended_timeline.py`` points.
- Verified golfer headshots resolved via ``discover_image_policy.py`` with zero
  stock-photo fallback and deterministic green person monograms otherwise.
"""

from __future__ import annotations

import logging
import math
import re
from datetime import datetime, timezone
from typing import Any, Mapping, Sequence

from app.utils.discover_image_policy import (
    _fold_ascii,
    _load_verified_register,
    compute_initials,
    is_pexels_url,
)
from app.utils.golf_blended_timeline import _ensure_utc
from app.utils.golf_source_mark import golfer_finish_mark, golfer_result_mark
from app.utils.golf_status_helpers import (
    _golf_leaderboard_has_live_rows,
    _golf_leaderboard_is_fresh,
    _golf_start_in_future,
    _golf_status,
    _golf_within_play_window,
    _norm_player_name,
)
from app.utils.source_mark import no_source_mark

logger = logging.getLogger(__name__)

_DELAY_STATUS_TOKENS: frozenset[str] = frozenset(
    {
        "delayed",
        "weather_delay",
        "rain_delay",
        "lightning_delay",
        "suspended",
        "postponed",
        "halted",
        "play_suspended",
    }
)
_ACTIVE_RESUME_STATUS_TOKENS: frozenset[str] = frozenset(
    {
        "in_play",
        "in_progress",
        "active",
        "live",
        "resumed",
        "playing",
    }
)


def is_active_resume_play_status(raw: Any) -> bool:
    """True when a provider status string explicitly indicates active/resumed play."""
    return _normalize_status_token(raw) in _ACTIVE_RESUME_STATUS_TOKENS


def is_confirmed_golf_finish(raw_win_probs: Sequence[Any]) -> bool:
    """True only when every raw win prob is present, strictly 0.0 or 1.0, and one is 1.0.

    Evaluated strictly BEFORE rounding so near-finish values like 0.9996/0.0004,
    omitted values (``None``), or all-zero boards never settle an undecided event (#16769).
    """
    if not raw_win_probs:
        return False
    has_winner = False
    for raw in raw_win_probs:
        if raw is None or isinstance(raw, bool):
            return False
        if not isinstance(raw, (int, float)) or not math.isfinite(float(raw)):
            return False
        val = float(raw)
        if val == 1.0:
            has_winner = True
        elif val != 0.0:
            return False
    return has_winner

_FINISH_TYPES: tuple[str, ...] = ("win", "top_5", "top_10", "top_20", "make_cut")
_GOLFER_MONOGRAM_BG = "#14532d"
_GOLFER_MONOGRAM_ACCENT = "#16a34a"
_DISALLOWED_HEADSHOT_SEGMENTS: tuple[str, ...] = (
    "/headshots/nba/",
    "/headshots/nfl/",
    "/headshots/nhl/",
    "/headshots/mlb/",
    "/headshots/college-football/",
)
_GOLF_SUBJECT_RE = re.compile(r"\b(?:golf|golfer|pga|lpga|dp\s+world)\b", re.I)


def format_score_to_par(score: int | None) -> str | None:
    """Format an integer score-to-par (``0 -> "E"``, ``-5 -> "-5"``, ``+2 -> "+2"``)."""
    if score is None or isinstance(score, bool):
        return None
    try:
        value = int(score)
    except (TypeError, ValueError):
        return None
    if value == 0:
        return "E"
    return f"{value:+d}"


def parse_cut_line_score(raw: Any) -> int | None:
    """Parse a DataGolf cut-line value (``int``, ``0``, ``"E"``, ``"+2"``, ``"-1"``)."""
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, int):
        return raw
    if isinstance(raw, float):
        return int(raw) if math.isfinite(raw) and raw.is_integer() else None
    text = str(raw).strip().upper()
    if not text or text in {"—", "-", "TBD", "N/A", "NONE", "NULL"}:
        return None
    if text in {"E", "EVEN", "EV"}:
        return 0
    try:
        return int(text)
    except ValueError:
        return None


def _pick_first_not_none(mapping: Mapping[str, Any], *keys: str) -> Any:
    for key in keys:
        if mapping.get(key) is not None:
            return mapping.get(key)
    return None


def _normalize_status_token(raw: Any) -> str:
    return re.sub(r"[\s-]+", "_", str(raw or "").strip().lower()).strip("_")


def _extract_delay_info(
    tournament: Mapping[str, Any], live_meta: Mapping[str, Any] | None
) -> tuple[bool, str | None, str | None]:
    meta = live_meta or {}
    raw_play_status = meta.get("play_status")
    raw_sched_status = tournament.get("schedule_status")
    delay_reason = meta.get("delay_reason") or tournament.get("delay_reason")
    if isinstance(delay_reason, str):
        delay_reason = delay_reason.strip() or None
    else:
        delay_reason = None

    play_tok = _normalize_status_token(raw_play_status)
    sched_tok = _normalize_status_token(raw_sched_status)
    is_delayed = (
        meta.get("is_delayed") is True
        or play_tok in _DELAY_STATUS_TOKENS
        or sched_tok in _DELAY_STATUS_TOKENS
    )
    if not is_delayed and meta.get("is_delayed") is False:
        delay_reason = None
    play_status_out = str(raw_play_status).strip() if raw_play_status is not None and str(raw_play_status).strip() else None
    if is_delayed and play_status_out is None:
        play_status_out = sched_tok if sched_tok in _DELAY_STATUS_TOKENS else "delayed"
    return is_delayed, play_status_out, delay_reason


def resolve_golf_tournament_state(
    tournament: Mapping[str, Any],
    live_meta: Mapping[str, Any] | None = None,
    *,
    now: datetime | None = None,
) -> str:
    """Classify tournament into ``pre_tournament`` | ``in_play`` | ``delayed`` | ``settled``.

    Settlement is terminal: a tournament with ``champion``, settled schedule status,
    or past-settled status never regresses to ``in_play`` or ``delayed`` even if stale
    live metadata remains stored on a market row (#16769).
    """
    ref_now = now or datetime.now(timezone.utc)
    if ref_now.tzinfo is None:
        ref_now = ref_now.replace(tzinfo=timezone.utc)

    base_status = _golf_status(dict(tournament), ref_now)
    if base_status == "settled" or tournament.get("champion"):
        return "settled"

    is_delayed, _play_status, _delay_reason = _extract_delay_info(tournament, live_meta)
    if is_delayed:
        return "delayed"

    if base_status == "live":
        return "in_play"

    meta = live_meta or {}
    leaderboard = meta.get("leaderboard")
    start_date = tournament.get("start_date") or tournament.get("commence_time")
    end_date = tournament.get("end_date")
    updated_at = meta.get("leaderboard_updated_at")
    if (
        isinstance(leaderboard, list)
        and _golf_leaderboard_has_live_rows(leaderboard)
        and not _golf_start_in_future(str(start_date) if start_date else None, ref_now)
        and (
            _golf_within_play_window(
                str(start_date) if start_date else None,
                str(end_date) if end_date else None,
                ref_now,
            )
            or _golf_leaderboard_is_fresh(str(updated_at) if updated_at else None, ref_now)
        )
    ):
        return "in_play"

    return "pre_tournament"


def _infer_current_round(
    live_meta: Mapping[str, Any] | None,
    leaderboard: Sequence[Mapping[str, Any]] | None,
    *,
    live_state: str,
) -> int | None:
    if live_state == "pre_tournament":
        return None
    meta = live_meta or {}
    raw = meta.get("current_round")
    if raw is not None and not isinstance(raw, bool):
        try:
            r = int(raw)
            if 1 <= r <= 6:
                return r
        except (TypeError, ValueError):
            # Ignore non-integer metadata current_round values and fall back to row rounds.
            logger.debug("Ignoring non-integer metadata current_round: %r", raw)
    rounds: list[int] = []
    for entry in leaderboard or ():
        er = entry.get("current_round") if isinstance(entry, Mapping) else None
        if er is not None and not isinstance(er, bool):
            try:
                val = int(er)
                if 1 <= val <= 6:
                    rounds.append(val)
            except (TypeError, ValueError):
                # Skip entries with non-integer round values when inferring the active round.
                logger.debug("Skipping non-integer leaderboard entry current_round: %r", er)
    return max(rounds) if rounds else None


def derive_player_is_cut(
    entry: Mapping[str, Any] | None,
    *,
    cut_line_score: int | None,
    cut_line_status: str | None = None,
    current_round: int | None,
    live_state: str,
) -> bool | None:
    """Return ``True`` (missed cut), ``False`` (made/above cut), or ``None`` (unknown).

    A projected cut score is informational only: active Round 1-2 golfers below
    a projected cut line are still playing and must NOT be marked ``is_cut=True``.
    Only an explicit provider ``is_cut`` flag, a confirmed ``CUT``/``MC``
    position, Round 3+ numeric placement, or a score worse than a confirmed
    (``cut_line_status == "final"``) cut line determines ``is_cut``.
    """
    if entry is None or live_state == "pre_tournament":
        return None
    raw_cut = entry.get("is_cut")
    if isinstance(raw_cut, bool):
        return raw_cut
    pos_upper = str(entry.get("position") or "").strip().upper()
    if pos_upper in {"CUT", "MC"}:
        return True
    if current_round is not None and current_round >= 3:
        pos_clean = pos_upper.lstrip("T")
        if pos_clean.isdigit():
            return False
    if (
        cut_line_status == "final"
        and cut_line_score is not None
        and current_round in (1, 2)
        and entry.get("total_score") is not None
        and not isinstance(entry.get("total_score"), bool)
    ):
        try:
            return int(entry["total_score"]) > cut_line_score
        except (TypeError, ValueError):
            return None
    return None


def extract_cut_line_state(
    live_meta: Mapping[str, Any] | None,
    leaderboard: Sequence[Mapping[str, Any]] | None,
    *,
    current_round: int | None,
    live_state: str,
) -> dict[str, Any]:
    """Build projected/final cut-line summary without fabricating absent cut scores."""
    empty = {
        "cut_line_score": None,
        "cut_line_display": None,
        "cut_line_status": None,
        "players_making_cut": None,
        "players_missed_cut": None,
    }
    if live_state == "pre_tournament":
        return empty

    meta = live_meta or {}
    raw_score = _pick_first_not_none(
        meta,
        "cut_line_score",
        "projected_cut_score",
        "projected_cut",
        "cut_line",
        "cut_score",
        "projected_cut_line",
    )
    cut_score = parse_cut_line_score(raw_score)

    raw_status = _normalize_status_token(meta.get("cut_line_status"))
    cut_status: str | None
    if raw_status in {"final", "official", "set", "completed"}:
        cut_status = "final"
    elif raw_status in {"projected", "live", "estimated"}:
        cut_status = "projected"
    elif cut_score is not None:
        if live_state == "settled" or (current_round is not None and current_round >= 3):
            cut_status = "final"
        else:
            cut_status = "projected"
    else:
        cut_status = None

    making = 0
    missed = 0
    any_cut_flag = False
    for entry in leaderboard or ():
        if not isinstance(entry, Mapping):
            continue
        is_cut = derive_player_is_cut(
            entry,
            cut_line_score=cut_score,
            cut_line_status=cut_status,
            current_round=current_round,
            live_state=live_state,
        )
        if is_cut is True:
            any_cut_flag = True
            missed += 1
        elif is_cut is False:
            any_cut_flag = True
            making += 1

    return {
        "cut_line_score": cut_score,
        "cut_line_display": format_score_to_par(cut_score),
        "cut_line_status": cut_status,
        "players_making_cut": making if any_cut_flag else None,
        "players_missed_cut": missed if any_cut_flag else None,
    }


def _is_verified_golf_portrait(entry: Mapping[str, Any] | None) -> bool:
    if not isinstance(entry, Mapping):
        return False
    if entry.get("kind") != "person" or entry.get("presentation") != "portrait":
        return False
    url = str(entry.get("url") or "").strip()
    if not url.startswith("https://") or is_pexels_url(url):
        return False
    lower_url = url.lower()
    if any(seg in lower_url for seg in _DISALLOWED_HEADSHOT_SEGMENTS):
        return False
    player_sport = str(entry.get("player_sport") or "").strip().lower()
    if player_sport and player_sport != "golf":
        return False
    subject = str(entry.get("verified_subject") or "")
    return (
        player_sport == "golf"
        or "/headshots/golf/" in lower_url
        or bool(_GOLF_SUBJECT_RE.search(subject))
    )


def resolve_golfer_headshot(golfer_name: str | None) -> dict[str, Any]:
    """Resolve a verified golfer portrait from ``discover_image_policy`` or monogram.

    Never falls back to stock photos (Pexels) or another sport's namesake headshot
    (e.g. NBA's Scottie Barnes cannot attach to Scottie Scheffler) (#16769).
    """
    clean_name = (golfer_name or "").strip()
    norm = _fold_ascii(clean_name)
    entry = _load_verified_register().get(norm) if norm else None
    if _is_verified_golf_portrait(entry):
        return {
            "headshot_url": entry["url"],
            "headshot_presentation": "portrait",
            "headshot_monogram": None,
            "headshot_credit": entry.get("credit") or None,
        }

    return {
        "headshot_url": None,
        "headshot_presentation": "monogram",
        "headshot_monogram": (
            {
                "initials": compute_initials(clean_name, ticker_ok=False),
                "label": clean_name,
                "kind": "person",
                "bg_hex": _GOLFER_MONOGRAM_BG,
                "accent_hex": _GOLFER_MONOGRAM_ACCENT,
            }
            if clean_name
            else None
        ),
        "headshot_credit": None,
    }


def _safe_finite_prob(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        f = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    if not math.isfinite(f) or not (0.0 <= f <= 1.0):
        return None
    return f


def _parse_timeline_ts(point: Mapping[str, Any]) -> datetime | None:
    raw = point.get("timestamp") or point.get("t") or point.get("captured_at")
    if isinstance(raw, datetime):
        return _ensure_utc(raw)
    if isinstance(raw, str) and raw.strip():
        try:
            return _ensure_utc(datetime.fromisoformat(raw.replace("Z", "+00:00")))
        except ValueError:
            return None
    return None


def _point_probs_by_name(point: Mapping[str, Any]) -> dict[str, float]:
    raw_map = (
        point.get("outcomes")
        or point.get("probabilities")
        or point.get("values")
        or point.get("probs")
    )
    out: dict[str, float] = {}
    if isinstance(raw_map, Mapping):
        for name, val in raw_map.items():
            p = _safe_finite_prob(val)
            if name and p is not None:
                out[_norm_player_name(str(name))] = p
    return out


def _point_probs_by_canonical(point: Mapping[str, Any]) -> dict[str, float]:
    raw_map = (
        point.get("outcomes")
        or point.get("probabilities")
        or point.get("values")
        or point.get("probs")
    )
    out: dict[str, float] = {}
    if isinstance(raw_map, Mapping):
        for name, val in raw_map.items():
            p = _safe_finite_prob(val)
            if name and p is not None:
                canon = _canonical_player_key(str(name))
                if canon:
                    out[canon] = p
    return out


def compute_1h_movement_from_timeline(
    timeline_points: Sequence[Mapping[str, Any]] | None,
    golfers: Sequence[Mapping[str, Any]] | None,
    *,
    window_minutes: int = 60,
    min_window_minutes: int = 30,
    max_window_minutes: int = 120,
    min_abs_delta: float = 0.005,
    max_movers: int = 5,
) -> tuple[dict[str, dict[str, float | None]], list[dict[str, Any]]]:
    """Compute 1-hour probability deltas and top movers from timeline points.

    Returns ``(deltas_by_norm_name, movers_1h)``. When the timeline has no reference
    point inside ``[min_window_minutes, max_window_minutes]`` before its latest point,
    returns ``({}, [])`` so callers serve explicit ``None`` deltas rather than
    fabricating ``0.0`` (#16769).
    """
    parsed: list[tuple[datetime, dict[str, float], dict[str, float]]] = []
    for pt in timeline_points or ():
        if not isinstance(pt, Mapping):
            continue
        ts = _parse_timeline_ts(pt)
        if ts is None:
            continue
        probs = _point_probs_by_name(pt)
        canon_probs = _point_probs_by_canonical(pt)
        if probs or canon_probs:
            parsed.append((ts, probs, canon_probs))

    if len(parsed) < 2:
        return {}, []

    parsed.sort(key=lambda item: item[0])
    latest_ts, latest_probs, latest_canon = parsed[-1]
    target_ts_s = latest_ts.timestamp() - window_minutes * 60.0
    min_age_s = min_window_minutes * 60.0
    max_age_s = max_window_minutes * 60.0

    best_ref: tuple[float, dict[str, float], dict[str, float]] | None = None
    for ts, probs, canon_probs in parsed[:-1]:
        age_s = (latest_ts - ts).total_seconds()
        if min_age_s <= age_s <= max_age_s:
            dist = abs(ts.timestamp() - target_ts_s)
            if best_ref is None or dist < best_ref[0]:
                best_ref = (dist, probs, canon_probs)

    if best_ref is None:
        return {}, []

    ref_probs = best_ref[1]
    ref_canon = best_ref[2]
    deltas_by_name: dict[str, dict[str, float | None]] = {}
    movers: list[dict[str, Any]] = []

    for golfer in golfers or ():
        if not isinstance(golfer, Mapping):
            continue
        name = str(golfer.get("name") or "").strip()
        if not name:
            continue
        norm = _norm_player_name(name)
        canon = _canonical_player_key(name)
        cur_p = latest_canon.get(canon) if canon in latest_canon else latest_probs.get(norm)
        prev_p = ref_canon.get(canon) if canon in ref_canon else ref_probs.get(norm)
        if cur_p is None or prev_p is None:
            continue
        delta = round(cur_p - prev_p, 4)
        delta_pts = round(delta * 100.0, 1)
        deltas_by_name[canon or norm] = {
            "movement_1h": delta,
            "movement_1h_points": delta_pts,
        }
        if norm and norm != canon and norm not in deltas_by_name:
            deltas_by_name[norm] = deltas_by_name[canon or norm]
        if abs(delta) >= min_abs_delta:
            movers.append(
                {
                    "name": name,
                    "probability": round(cur_p, 4),
                    "win_prob": round(cur_p * 100.0, 1),
                    "movement_1h": delta,
                    "movement_1h_points": delta_pts,
                    "source_mark": golfer.get("source_mark")
                    or no_source_mark("source_evidence_incomplete"),
                }
            )

    movers.sort(key=lambda m: abs(m["movement_1h"]), reverse=True)
    return deltas_by_name, movers[:max_movers]


def _pct_to_prob(pct: Any) -> float | None:
    if pct is None or isinstance(pct, bool):
        return None
    try:
        val = float(pct) / 100.0
    except (TypeError, ValueError, OverflowError):
        return None
    return round(val, 4) if math.isfinite(val) and 0.0 <= val <= 1.0 else None


def _prob_to_pct(prob: Any) -> float | None:
    p = _safe_finite_prob(prob)
    return round(p * 100.0, 1) if p is not None else None


def extract_live_metadata_from_markets(markets: Sequence[Any] | None) -> dict[str, Any]:
    """Harvest the freshest stored DataGolf live metadata across a tournament's markets.

    Zero DB queries — reads ``market.market_metadata`` already loaded on ORM rows.
    Prefers rows with a populated ``leaderboard`` and newest ``leaderboard_updated_at``.
    """
    best_lb_meta: dict[str, Any] | None = None
    best_lb_ts: str = ""
    fallback_meta: dict[str, Any] | None = None
    fallback_ts: str = ""
    live_keys = (
        "leaderboard",
        "leaderboard_updated_at",
        "current_round",
        "cut_line_score",
        "cut_line_status",
        "projected_cut",
        "projected_cut_score",
        "cut_score",
        "cut_line",
        "play_status",
        "is_delayed",
        "delay_reason",
        "round_history",
    )
    for m in markets or ():
        if getattr(m, "source", None) != "datagolf":
            continue
        meta = getattr(m, "market_metadata", None)
        if not isinstance(meta, dict) or not meta:
            continue
        if not any(meta.get(k) is not None for k in live_keys):
            continue
        ts = str(meta.get("leaderboard_updated_at") or "")
        extracted = {k: meta[k] for k in live_keys if k in meta}
        if isinstance(meta.get("leaderboard"), list) and meta["leaderboard"]:
            if best_lb_meta is None or ts >= best_lb_ts:
                best_lb_meta = extracted
                best_lb_ts = ts
        elif fallback_meta is None or ts >= fallback_ts:
            fallback_meta = extracted
            fallback_ts = ts
    return dict(best_lb_meta or fallback_meta or {})


def _parse_finish_position(pos: Any) -> int | None:
    """Parse ``"1"`` or ``"T4"`` into an integer rank; ``None`` for CUT/WD/blank."""
    if pos is None:
        return None
    s = str(pos).strip().upper()
    if not s or s in {"CUT", "MC", "WD", "DQ", "MDF"}:
        return None
    clean = s.lstrip("T")
    if clean.isdigit():
        val = int(clean)
        return val if val >= 1 else None
    return None


def _build_champion_recap(
    *,
    champion: str | None,
    golfers: Sequence[Mapping[str, Any]],
    champion_lowest_in_play_prob: float | None,
) -> dict[str, Any] | None:
    """Build factual 'How It Was Won' summary for a settled tournament (#16771).

    Returns ``None`` whenever no historical evidence exists — never fabricates
    missing pre-tournament odds or in-play lows.
    """
    champ_name = str(champion or "").strip()
    if not champ_name:
        return None
    champ_canon = _canonical_player_key(champ_name)
    champ_norm = _norm_player_name(champ_name)
    matches = [
        g for g in golfers
        if champ_canon and _canonical_player_key(str(g.get("name") or "")) == champ_canon
    ]
    if not matches:
        matches = [
            g for g in golfers
            if _norm_player_name(str(g.get("name") or "")) == champ_norm
        ]
    champ_row: Mapping[str, Any] | None = None
    if len(matches) == 1:
        champ_row = matches[0]
    elif len(matches) > 1:
        winner_matches = [g for g in matches if g.get("is_winner") is True]
        if len(winner_matches) == 1:
            champ_row = winner_matches[0]
    pre_pct = (
        champ_row.get("pre_tournament_win_prob")
        if champ_row and champ_row.get("pre_tournament_win_prob") is not None
        else None
    )
    pre_rank = champ_row.get("pre_tournament_rank") if champ_row else None

    low_prob = _safe_finite_prob(champion_lowest_in_play_prob)
    low_raw = low_prob if low_prob is not None and 0.0 < low_prob < 1.0 else None
    low_pct = _prob_to_pct(low_raw) if low_raw is not None else None

    outperformers: list[dict[str, Any]] = []
    for g in golfers:
        pos_num = _parse_finish_position(g.get("position"))
        if pos_num is None and g.get("is_winner") is True:
            pos_num = 1
        if pos_num is None or pos_num > 10:
            continue
        g_pre = g.get("pre_tournament_win_prob")
        g_pre_rank = g.get("pre_tournament_rank")
        if g_pre is None:
            continue
        if (g_pre_rank is not None and g_pre_rank > 10) or float(g_pre) <= 5.0:
            outperformers.append(
                {
                    "name": str(g.get("name") or ""),
                    "position": str(g.get("position") or ("1" if g.get("is_winner") else pos_num)),
                    "total_score_display": g.get("total_score_display"),
                    "pre_tournament_win_prob": float(g_pre),
                    "pre_tournament_rank": g_pre_rank,
                    "_pos_num": pos_num,
                }
            )
    outperformers.sort(key=lambda item: (item["pre_tournament_win_prob"], item["_pos_num"], item["name"]))
    cleaned_outperformers = [
        {k: v for k, v in item.items() if not k.startswith("_")}
        for item in outperformers[:3]
    ]

    if pre_pct is None and low_pct is None and not cleaned_outperformers:
        return None
    return {
        "champion": champ_name,
        "pre_tournament_win_prob": pre_pct,
        "pre_tournament_rank": pre_rank,
        "lowest_in_play_win_prob": low_pct,
        "lowest_in_play_win_prob_raw": low_raw,
        "top_outperformers": cleaned_outperformers,
    }


_GENERATIONAL_SUFFIXES: frozenset[str] = frozenset({"jr", "sr", "ii", "iii", "iv"})
_DG_OUTCOME_EXT_ID_RE = re.compile(r"^dg_(\d+)$")


def parse_datagolf_player_id(external_id: str | None) -> int | None:
    """Parse a DataGolf outcome ``external_id`` like ``"dg_18417"`` into an int."""
    if not isinstance(external_id, str):
        return None
    m = _DG_OUTCOME_EXT_ID_RE.fullmatch(external_id.strip())
    if not m:
        return None
    val = int(m.group(1))
    return val if val > 0 else None


def _coerce_dg_id(raw: Any) -> int | None:
    if isinstance(raw, bool) or raw is None:
        return None
    if isinstance(raw, int):
        return raw if raw > 0 else None
    if isinstance(raw, str):
        s = raw.strip()
        if s.isdigit():
            val = int(s)
            return val if val > 0 else None
        return parse_datagolf_player_id(s)
    return None


def _format_suffix_token(tok: str) -> str:
    clean = tok.strip().rstrip(".")
    low = clean.lower()
    if low in ("jr", "sr"):
        return f"{low.capitalize()}."
    if low in ("ii", "iii", "iv"):
        return low.upper()
    return tok.strip()


def normalize_golfer_display_name_with_suffix(name: str) -> str:
    """Convert DataGolf ``"Last, First"`` / suffix forms to display form preserving suffix.

    Examples:
    - ``"Harbor Jr., Cam"`` -> ``"Cam Harbor Jr."``
    - ``"Harbor, Cam Jr."`` -> ``"Cam Harbor Jr."``
    - ``"Harbor III, Cam"`` -> ``"Cam Harbor III"``
    - ``"Harbor, Cam III"`` -> ``"Cam Harbor III"``
    - ``"Cam Harbor, Jr."`` -> ``"Cam Harbor Jr."``
    - ``"Cam Harbor Jr."`` -> ``"Cam Harbor Jr."``
    - ``"Harbor, Cam"`` -> ``"Cam Harbor"``
    """
    raw = (name or "").strip()
    raw = re.sub(r"^(?:Yes|No)\s*[-:]\s*", "", raw, flags=re.I)
    raw = re.sub(r'^"(.*)"$', r"\1", raw).strip()
    if not raw:
        return ""
    if "," in raw:
        left_raw, right_raw = [p.strip() for p in raw.split(",", 1)]
        left_parts = left_raw.split()
        right_parts = right_raw.split()
        if not left_parts:
            return right_raw
        if not right_parts:
            return left_raw
        # "Cam Harbor, Jr." — suffix alone after comma.
        if len(right_parts) == 1 and right_parts[0].rstrip(".").lower() in _GENERATIONAL_SUFFIXES:
            return f"{left_raw} {_format_suffix_token(right_parts[0])}"
        suffix: str | None = None
        if len(left_parts) >= 2 and left_parts[-1].rstrip(".").lower() in _GENERATIONAL_SUFFIXES:
            suffix = _format_suffix_token(left_parts.pop())
        elif len(right_parts) >= 2 and right_parts[-1].rstrip(".").lower() in _GENERATIONAL_SUFFIXES:
            suffix = _format_suffix_token(right_parts.pop())
        ordered = f"{' '.join(right_parts)} {' '.join(left_parts)}".strip()
        return f"{ordered} {suffix}" if suffix else ordered
    return raw


def _leaderboard_entry_identity(entry: Mapping[str, Any]) -> str:
    dg_id = _coerce_dg_id(entry.get("dg_id"))
    if dg_id is not None:
        return f"dg:{dg_id}"
    return _canonical_player_key(str(entry.get("name") or ""))


def _canonical_player_key(name: str | None) -> str:
    """Canonical ASCII player key preserving generational suffixes across comma forms.

    Normalizes ``"Harbor Jr., Cam"``, ``"Harbor, Cam Jr."``, ``"Cam Harbor, Jr."``,
    ``"Cam Harbor Jr."``, and ``"Cam Jr. Harbor"`` to ``"cam harbor jr"``, while
    keeping ``"Cam Harbor"`` distinct as ``"cam harbor"``.
    """
    raw = (name or "").strip()
    if not raw:
        return ""
    if "," in raw:
        left_raw, right_raw = [p.strip() for p in raw.split(",", 1)]
        left_tokens = _fold_ascii(left_raw).split()
        right_tokens = _fold_ascii(right_raw).split()
        if not left_tokens:
            return " ".join(right_tokens)
        if not right_tokens:
            return " ".join(left_tokens)
        # "Cam Harbor, Jr." — suffix after comma stays at end without reversing.
        if len(right_tokens) == 1 and right_tokens[0] in _GENERATIONAL_SUFFIXES:
            return " ".join(left_tokens + right_tokens)
        suffix: str | None = None
        if len(left_tokens) >= 2 and left_tokens[-1] in _GENERATIONAL_SUFFIXES:
            suffix = left_tokens.pop()
        elif len(right_tokens) >= 2 and right_tokens[-1] in _GENERATIONAL_SUFFIXES:
            suffix = right_tokens.pop()
        ordered = right_tokens + left_tokens
        if suffix:
            ordered.append(suffix)
        return " ".join(ordered)

    tokens = _fold_ascii(raw).split()
    if len(tokens) >= 3 and tokens[-1] not in _GENERATIONAL_SUFFIXES:
        for idx in range(1, len(tokens) - 1):
            if tokens[idx] in _GENERATIONAL_SUFFIXES:
                suffix = tokens.pop(idx)
                tokens.append(suffix)
                break
    return " ".join(tokens)


def _base_player_key(name: str | None) -> str:
    """Suffix-stripped canonical player key for unambiguous fallback matching."""
    tokens = _canonical_player_key(name).split()
    if len(tokens) >= 3 and tokens[-1] in _GENERATIONAL_SUFFIXES:
        tokens.pop()
    return " ".join(tokens)


def _shared_base_names(rows: Sequence[Mapping[str, Any]]) -> set[str]:
    """Suffix-stripped names that two or more of these rows share.

    Each row is one player, so two rows with one base name ("Cam Harbor Jr." and
    "Cam Harbor", or two ids both spelled "Cam Harbor") are two players. Whatever
    is still joined to those rows by NAME cannot say which of them it belongs to.
    """
    seen: dict[str, int] = {}
    for row in rows:
        if not isinstance(row, Mapping):
            continue
        base = _base_player_key(str(row.get("name") or ""))
        if base:
            seen[base] = seen.get(base, 0) + 1
    return {base for base, count in seen.items() if count > 1}


def _without_shared_name_moves(
    rows: Sequence[Mapping[str, Any]],
    deltas_1h: dict[str, dict[str, float | None]],
    movers_1h: list[dict[str, Any]],
) -> tuple[dict[str, dict[str, float | None]], list[dict[str, Any]]]:
    """Drop the one-hour move of every player who shares a base name with another.

    The move is read off the blended timeline by name, and the timeline keeps
    one line per base name. For two players who share one, that line cannot say
    whose reading it holds, so neither row carries a move and neither is a mover.
    """
    shared = _shared_base_names(rows)
    if not shared:
        return deltas_1h, movers_1h
    names = {
        str(row.get("name") or "").strip()
        for row in rows
        if isinstance(row, Mapping) and _base_player_key(str(row.get("name") or "")) in shared
    }
    norms = {_norm_player_name(name) for name in names} | {
        _canonical_player_key(name) for name in names if _canonical_player_key(name)
    }
    return (
        {norm: delta for norm, delta in deltas_1h.items() if norm not in norms},
        [m for m in movers_1h if str(m.get("name") or "").strip() not in names],
    )


def _match_leaderboard_entries(
    golfers: Sequence[Mapping[str, Any]],
    leaderboard: Sequence[Mapping[str, Any]],
) -> tuple[dict[int, Mapping[str, Any]], set[str]]:
    """Match golfers to live leaderboard rows without merging distinct namesakes.

    Pass 0 matches by exact provider identity (``dg_id``). Pass 1 matches by
    exact canonical key (preserving generational suffixes so father and son stay
    distinct when both appear) without ever cross-matching two different
    ``dg_id``s. Pass 2 falls back to the suffix-stripped base key only when
    BOTH sides are unambiguous and ``dg_id``-compatible.
    """
    lb_by_dg_id: dict[int, list[tuple[int, str, Mapping[str, Any]]]] = {}
    lb_by_exact: dict[str, list[tuple[int, int | None, str, Mapping[str, Any]]]] = {}
    lb_by_base: dict[str, list[tuple[int, int | None, str, Mapping[str, Any]]]] = {}
    seen_idents: set[str] = set()
    for lb_idx, entry in enumerate(leaderboard):
        if not isinstance(entry, Mapping) or not entry.get("name"):
            continue
        entry_name = str(entry["name"])
        dg_id = _coerce_dg_id(entry.get("dg_id"))
        exact = _canonical_player_key(entry_name)
        base = _base_player_key(entry_name)
        ident = f"dg:{dg_id}" if dg_id is not None else exact
        if not ident or ident in seen_idents:
            continue
        seen_idents.add(ident)
        if dg_id is not None:
            lb_by_dg_id.setdefault(dg_id, []).append((lb_idx, ident, entry))
        if exact:
            lb_by_exact.setdefault(exact, []).append((lb_idx, dg_id, ident, entry))
        if base:
            lb_by_base.setdefault(base, []).append((lb_idx, dg_id, ident, entry))

    golfer_base_counts: dict[str, int] = {}
    golfer_keys: list[tuple[int | None, str, str]] = []
    for g in golfers:
        g_name = str(g.get("name") or "")
        g_dg_id = _coerce_dg_id(g.get("dg_id"))
        exact = _canonical_player_key(g_name)
        base = _base_player_key(g_name)
        golfer_keys.append((g_dg_id, exact, base))
        if base:
            golfer_base_counts[base] = golfer_base_counts.get(base, 0) + 1

    matched_entry_by_idx: dict[int, Mapping[str, Any]] = {}
    matched_lb_keys: set[str] = set()
    matched_lb_indices: set[int] = set()

    # Pass 0: authoritative provider identity (dg_id).
    for idx, (g_dg_id, _exact, _base) in enumerate(golfer_keys):
        if g_dg_id is None:
            continue
        candidates = [
            (lb_idx, ident, ent)
            for lb_idx, ident, ent in lb_by_dg_id.get(g_dg_id, ())
            if lb_idx not in matched_lb_indices
        ]
        if len(candidates) == 1:
            lb_idx, ident, ent = candidates[0]
            matched_entry_by_idx[idx] = ent
            matched_lb_indices.add(lb_idx)
            matched_lb_keys.add(ident)

    # Pass 1: exact canonical key match (suffix-preserving, dg_id-safe).
    for idx, (g_dg_id, exact, _base) in enumerate(golfer_keys):
        if idx in matched_entry_by_idx or not exact:
            continue
        candidates = [
            (lb_idx, ident, ent)
            for lb_idx, e_dg_id, ident, ent in lb_by_exact.get(exact, ())
            if lb_idx not in matched_lb_indices
            and (g_dg_id is None or e_dg_id is None or g_dg_id == e_dg_id)
        ]
        if len(candidates) == 1:
            lb_idx, ident, ent = candidates[0]
            matched_entry_by_idx[idx] = ent
            matched_lb_indices.add(lb_idx)
            matched_lb_keys.add(ident)

    # Pass 2: unambiguous suffix-stripped fallback (dg_id-safe).
    for idx, (g_dg_id, _exact, base) in enumerate(golfer_keys):
        if idx in matched_entry_by_idx or not base:
            continue
        if golfer_base_counts.get(base, 0) != 1:
            continue
        candidates = [
            (lb_idx, ident, ent)
            for lb_idx, e_dg_id, ident, ent in lb_by_base.get(base, ())
            if lb_idx not in matched_lb_indices
            and (g_dg_id is None or e_dg_id is None or g_dg_id == e_dg_id)
        ]
        if len(candidates) == 1:
            lb_idx, ident, ent = candidates[0]
            matched_entry_by_idx[idx] = ent
            matched_lb_indices.add(lb_idx)
            matched_lb_keys.add(ident)

    return matched_entry_by_idx, matched_lb_keys


def enrich_tournament_live_payload(
    tournament: Mapping[str, Any],
    golfers: list[dict[str, Any]],
    *,
    live_meta: Mapping[str, Any] | None = None,
    placement_sources: Mapping[str, Mapping[str, dict[str, float]]] | None = None,
    timeline_points: Sequence[Mapping[str, Any]] | None = None,
    pre_tournament_baselines: Mapping[str, float] | None = None,
    champion_lowest_in_play_prob: float | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Enrich tournament golfers in place and return live summary metadata (#16769, #16771)."""
    meta = live_meta or {}
    leaderboard = meta.get("leaderboard") if isinstance(meta.get("leaderboard"), list) else []

    live_state = resolve_golf_tournament_state(tournament, meta, now=now)
    is_settled = live_state == "settled"
    _is_delayed, play_status, delay_reason = _extract_delay_info(tournament, meta)
    current_round = _infer_current_round(meta, leaderboard, live_state=live_state)
    cut_line = extract_cut_line_state(
        meta,
        leaderboard,
        current_round=current_round,
        live_state=live_state,
    )
    updated_at = (
        str(meta.get("leaderboard_updated_at")).strip()
        if meta.get("leaderboard_updated_at") is not None and live_state != "pre_tournament"
        else None
    )

    deltas_1h: dict[str, dict[str, float | None]] = {}
    movers_1h: list[dict[str, Any]] = []
    if not is_settled and live_state != "pre_tournament" and timeline_points:
        deltas_1h, movers_1h = compute_1h_movement_from_timeline(timeline_points, golfers)

    champion = tournament.get("champion")
    p_sources_map = placement_sources or {}
    baseline_map = pre_tournament_baselines or {}

    matched_entry_by_idx, matched_lb_keys = (
        _match_leaderboard_entries(golfers, leaderboard)
        if live_state != "pre_tournament" and leaderboard
        else ({}, set())
    )

    # Preserve live/delayed leaderboard players whose win probability was omitted
    # in the latest poll (and therefore skipped by _build_one_tournament) as
    # explicit unavailable (None) rows so detail matches /leaderboard without
    # dropping players, duplicating suffix variants, or coercing None to 0.0.
    if not is_settled and live_state != "pre_tournament" and leaderboard:
        for entry in leaderboard:
            if not isinstance(entry, Mapping):
                continue
            entry_name = str(entry.get("name") or "").strip()
            if not entry_name:
                continue
            entry_dg_id = _coerce_dg_id(entry.get("dg_id"))
            entry_key = _leaderboard_entry_identity(entry)
            if not entry_key or entry_key in matched_lb_keys:
                continue
            matched_lb_keys.add(entry_key)
            new_idx = len(golfers)
            golfers.append(
                {
                    "name": entry_name,
                    **({"dg_id": entry_dg_id} if entry_dg_id is not None else {}),
                    "probability": None,
                    "rendered_percent": None,
                    "american_odds": None,
                    "opening_probability": None,
                    "movement_24h": None,
                    "rank": None,
                    "sources": {},
                    "source_mark": no_source_mark("source_evidence_incomplete"),
                }
            )
            matched_entry_by_idx[new_idx] = entry

    # After the unpriced rows are appended, so a namesake with no reading counts.
    deltas_1h, movers_1h = _without_shared_name_moves(golfers, deltas_1h, movers_1h)

    for idx, g in enumerate(golfers):
        name = str(g.get("name") or "").strip()
        norm = _norm_player_name(name)
        lb_entry = matched_entry_by_idx.get(idx) if live_state != "pre_tournament" else None
        if g.get("dg_id") is None and lb_entry is not None:
            lb_dg_id = _coerce_dg_id(lb_entry.get("dg_id"))
            if lb_dg_id is not None:
                g["dg_id"] = lb_dg_id
        g_dg_id = _coerce_dg_id(g.get("dg_id"))

        # 1. Scoring fields (explicit None pre-tournament; no live thru/today overwrite after settlement)
        if live_state == "pre_tournament":
            position = None
            total_score = None
            today_score = None
            thru = None
            player_round = None
            is_cut = None
        elif is_settled:
            position = g.get("position") if g.get("position") is not None else (
                lb_entry.get("position") if lb_entry else None
            )
            total_score = g.get("total_score") if g.get("total_score") is not None else (
                g.get("score_to_par") if g.get("score_to_par") is not None else (
                    lb_entry.get("total_score") if lb_entry else None
                )
            )
            today_score = None
            thru = None
            player_round = current_round
            is_cut = derive_player_is_cut(
                lb_entry,
                cut_line_score=cut_line["cut_line_score"],
                cut_line_status=cut_line["cut_line_status"],
                current_round=current_round,
                live_state=live_state,
            )
        else:
            position = lb_entry.get("position") if lb_entry else g.get("position")
            total_score = (
                lb_entry.get("total_score")
                if lb_entry and lb_entry.get("total_score") is not None
                else g.get("total_score", g.get("score_to_par"))
            )
            today_score = (
                lb_entry.get("today_score")
                if lb_entry and lb_entry.get("today_score") is not None
                else g.get("today_score")
            )
            thru = lb_entry.get("thru") if lb_entry else g.get("thru")
            player_round = (
                lb_entry.get("current_round")
                if lb_entry and lb_entry.get("current_round") is not None
                else current_round
            )
            is_cut = derive_player_is_cut(
                lb_entry,
                cut_line_score=cut_line["cut_line_score"],
                cut_line_status=cut_line["cut_line_status"],
                current_round=player_round,
                live_state=live_state,
            )

        g["position"] = position
        g["total_score"] = total_score
        g["total_score_display"] = format_score_to_par(total_score)
        g["today_score"] = today_score
        g["today_score_display"] = format_score_to_par(today_score)
        g["thru"] = thru
        g["current_round"] = player_round
        g["is_cut"] = is_cut

        # 2. Multi-finish probabilities (explicit None when unavailable — never 0%)
        win_prob_01 = _safe_finite_prob(g.get("probability"))
        g["win_prob"] = _prob_to_pct(win_prob_01) if win_prob_01 is not None else None

        # 2b. Pre-tournament expectation baseline & vs-expectation delta (#16771)
        # A name two DataGolf ids share is keyed by id (`dg:<id>`), never by the
        # name, so a namesake reads his own baseline or his own row's opening.
        pre_prob_01 = _safe_finite_prob(
            baseline_map.get(f"dg:{g_dg_id}")
            if g_dg_id is not None and f"dg:{g_dg_id}" in baseline_map
            else baseline_map.get(norm)
        )
        if pre_prob_01 is None:
            pre_prob_01 = _safe_finite_prob(g.get("opening_probability"))
        g["pre_tournament_win_prob"] = _prob_to_pct(pre_prob_01) if pre_prob_01 is not None else None
        if live_state != "pre_tournament" and win_prob_01 is not None and pre_prob_01 is not None:
            g["vs_expectation_pts"] = round((win_prob_01 - pre_prob_01) * 100.0, 1)
        else:
            g["vs_expectation_pts"] = None

        finish_probs: dict[str, float | None] = {"win": win_prob_01}
        finish_marks: dict[str, dict] = {
            "win": g.get("source_mark")
            or (
                golfer_result_mark(name, champion)
                if is_settled
                else no_source_mark("source_evidence_incomplete")
            )
        }
        canon_name = _canonical_player_key(name)
        g_placement_srcs = (
            p_sources_map.get(f"dg:{g_dg_id}")
            if g_dg_id is not None and f"dg:{g_dg_id}" in p_sources_map
            else (
                p_sources_map.get(canon_name)
                if canon_name and canon_name in p_sources_map
                else p_sources_map.get(norm, {})
            )
        )

        for ft in ("top_5", "top_10", "top_20", "make_cut"):
            pct_key = f"{ft}_prob"
            prob_01 = _pct_to_prob(g.get(pct_key))
            src_dict = g_placement_srcs.get(ft)
            # Backfill from DataGolf live leaderboard metadata only when no placement
            # market supplied this column AND tournament is not settled.
            if (
                prob_01 is None
                and not is_settled
                and lb_entry is not None
                and lb_entry.get(ft) is not None
            ):
                prob_01 = _safe_finite_prob(lb_entry.get(ft))
                if prob_01 is not None:
                    g[pct_key] = _prob_to_pct(prob_01)
                    src_dict = {"datagolf": prob_01}
            if pct_key not in g:
                g[pct_key] = _prob_to_pct(prob_01) if prob_01 is not None else None
            finish_probs[ft] = prob_01
            finish_marks[ft] = golfer_finish_mark(
                src_dict,
                prob_01,
                observed_at=updated_at if src_dict == {"datagolf": prob_01} else None,
            )

        g["finish_probabilities"] = finish_probs
        g["finish_source_marks"] = finish_marks

        # 3. 1-hour movement deltas (explicit None when unavailable or settled)
        delta_key = (
            canon_name
            if canon_name and canon_name in deltas_1h
            else (norm if norm in deltas_1h else None)
        )
        if is_settled or delta_key is None:
            g["movement_1h"] = None
            g["movement_1h_points"] = None
        else:
            g["movement_1h"] = deltas_1h[delta_key]["movement_1h"]
            g["movement_1h_points"] = deltas_1h[delta_key]["movement_1h_points"]

        # 4. Verified golfer headshot (no stock-photo fallback)
        g.update(resolve_golfer_headshot(name))

    # 5. Pre-tournament expectation rank (1-indexed descending by pre_tournament_win_prob)
    ranked_pre = sorted(
        (
            (float(g["pre_tournament_win_prob"]), idx)
            for idx, g in enumerate(golfers)
            if g.get("pre_tournament_win_prob") is not None
        ),
        key=lambda item: (-item[0], item[1]),
    )
    pre_rank_by_idx: dict[int, int] = {}
    prev_val: float | None = None
    prev_rank = 0
    for pos_i, (val, g_idx) in enumerate(ranked_pre, start=1):
        if prev_val is None or val != prev_val:
            prev_rank = pos_i
            prev_val = val
        pre_rank_by_idx[g_idx] = prev_rank
    for idx, g in enumerate(golfers):
        g["pre_tournament_rank"] = pre_rank_by_idx.get(idx)

    champion_recap = (
        _build_champion_recap(
            champion=champion,
            golfers=golfers,
            champion_lowest_in_play_prob=champion_lowest_in_play_prob,
        )
        if is_settled
        else None
    )

    return {
        "live_state": live_state,
        "current_round": current_round,
        "cut_line": cut_line,
        "leaderboard_updated_at": updated_at,
        "play_status": None if is_settled else play_status,
        "delay_reason": None if is_settled else delay_reason,
        "movers_1h": movers_1h,
        "champion_recap": champion_recap,
    }


def enrich_leaderboard_payload(
    leaderboard_rows: list[dict[str, Any]],
    dg_players: Sequence[Any],
    info: Mapping[str, Any] | None,
    *,
    status: str,
    timeline_points: Sequence[Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Attach cut line, multi-finish marks, headshots, and 1h movers to ``/leaderboard``."""
    info_dict = info or {}
    play_status: str | None = None
    delay_reason: str | None = None
    if status == "completed":
        live_state = "settled"
    else:
        is_delayed, play_status, delay_reason = _extract_delay_info({}, info_dict)
        live_state = "delayed" if is_delayed else "in_play"

    raw_lb = [
        {
            "name": p.player_name,
            "position": p.position,
            "total_score": p.total_score,
            "today_score": p.today_score,
            "thru": p.thru,
            "current_round": p.current_round,
            "is_cut": getattr(p, "is_cut", None),
        }
        for p in dg_players
    ]
    current_round = _infer_current_round(info_dict, raw_lb, live_state=live_state)
    cut_line = extract_cut_line_state(
        info_dict,
        raw_lb,
        current_round=current_round,
        live_state=live_state,
    )
    observed_at = info_dict.get("last_updated") or info_dict.get("last_update")
    observed_str = str(observed_at) if observed_at is not None else None

    for row, p in zip(leaderboard_rows, dg_players):
        raw_entry = {
            "position": p.position,
            "total_score": p.total_score,
            "is_cut": getattr(p, "is_cut", None),
        }
        row["is_cut"] = derive_player_is_cut(
            raw_entry,
            cut_line_score=cut_line["cut_line_score"],
            cut_line_status=cut_line["cut_line_status"],
            current_round=p.current_round or current_round,
            live_state=live_state,
        )
        win_prob_01 = _safe_finite_prob(p.win)
        row["finish_probabilities"] = {
            "win": win_prob_01,
            "top_5": _safe_finite_prob(p.top_5),
            "top_10": _safe_finite_prob(p.top_10),
            "top_20": _safe_finite_prob(p.top_20),
            "make_cut": _safe_finite_prob(p.make_cut),
        }
        row["source_mark"] = golfer_finish_mark(
            "datagolf",
            win_prob_01,
            observed_at=observed_str,
            method="DataGolf live model",
        )
        row["finish_source_marks"] = {
            ft: golfer_finish_mark(
                "datagolf",
                row["finish_probabilities"][ft],
                observed_at=observed_str,
                method="DataGolf live model",
            )
            for ft in _FINISH_TYPES
        }
        row.update(resolve_golfer_headshot(p.player_name))

    deltas_1h: dict[str, dict[str, float | None]] = {}
    movers_1h: list[dict[str, Any]] = []
    if live_state != "settled" and timeline_points:
        deltas_1h, movers_1h = compute_1h_movement_from_timeline(timeline_points, leaderboard_rows)
        deltas_1h, movers_1h = _without_shared_name_moves(leaderboard_rows, deltas_1h, movers_1h)

    for row in leaderboard_rows:
        norm = _norm_player_name(str(row.get("name") or ""))
        if live_state == "settled" or norm not in deltas_1h:
            row["movement_1h"] = None
            row["movement_1h_points"] = None
        else:
            row["movement_1h"] = deltas_1h[norm]["movement_1h"]
            row["movement_1h_points"] = deltas_1h[norm]["movement_1h_points"]

    return {
        "live_state": live_state,
        "cut_line": cut_line,
        "play_status": play_status,
        "delay_reason": delay_reason,
        "movers_1h": movers_1h,
    }
